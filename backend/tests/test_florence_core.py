"""
workers.engines.florence_core: the Florence-2 describe/OCR pass shared by the
local vision worker and the remote (Modal) vision app.

It must import without Ingestify's settings (a remote image has none), give the
local describer exactly the outputs it gave before the extraction, and pin the
same model and commit as the local worker.
"""

import re
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from workers.vision.errors import (
    VisionImageTooLargeError,
    VisionInferenceError,
    VisionInvalidImageError,
    VisionUnsupportedTaskError,
)
from workers.vision.florence2_describer import Florence2Describer

BACKEND = Path(__file__).resolve().parents[1]

OCR_PARSED = {
    "<OCR_WITH_REGION>": {
        # Three labels, two quads: the unpaired tail is dropped. The second quad
        # is unreadable and keeps its text with empty geometry.
        "labels": ["</s>Hello ", " world", "tail"],
        "quad_boxes": [[1.234, 2.0, 10.0, 2.0, 10.0, 8.555, 1.234, 8.555], ["x", None]],
    }
}

OCR_EXPECTED = {
    "text": "Hello\nworld",
    "lines": [
        {"text": "Hello", "quad_box": [1.23, 2.0, 10.0, 2.0, 10.0, 8.55, 1.23, 8.55], "bbox": [1.23, 2.0, 10.0, 8.55]},
        {"text": "world", "quad_box": [], "bbox": []},
    ],
    "width": 64,
    "height": 48,
}


class _Inputs(dict):
    def to(self, *args):
        self.moved_to = args
        return self


class FakeProcessor:
    """Records the prompt and answers post_process_generation from a fixed dict."""

    def __init__(self, parsed, calls):
        self.parsed = parsed
        self.calls = calls

    def __call__(self, *, text, images, return_tensors):
        self.calls["prompt"] = text
        self.calls["images"] = images
        return _Inputs(pixel_values="pixels")

    def batch_decode(self, ids, skip_special_tokens):
        self.calls["skip_special_tokens"] = skip_special_tokens
        return ["decoded"]

    def post_process_generation(self, text, *, task, image_size):
        self.calls["parsed_task"] = task
        self.calls["image_size"] = image_size
        return self.parsed


class FakeModel:
    def __init__(self, calls, fail=None):
        self.calls = calls
        self.fail = fail

    def generate(self, **kwargs):
        if self.fail:
            raise self.fail
        self.calls["generation"] = kwargs
        return [[0, 1, 2]]


class FakeImage:
    def __init__(self, size):
        self.size = size

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def convert(self, mode):
        return FakeImage(self.size)


def fake_image_module(size=(64, 48), fail=None):
    def open_(path):
        if fail:
            raise fail
        return FakeImage(size)

    return SimpleNamespace(open=open_, MAX_IMAGE_PIXELS=None)


def fake_backend(image_module=None):
    return SimpleNamespace(
        torch=SimpleNamespace(inference_mode=nullcontext, float16="f16", float32="f32"),
        image_module=image_module or fake_image_module(),
        auto_processor=None,
        model_cls=None,
    )


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(b"not decoded by the fake")
    return path


def loaded_describer(parsed, calls, *, fail=None, image_module=None, **kwargs):
    """A Florence2Describer with fakes already loaded: load() returns at once."""
    describer = Florence2Describer("fixture/model", "rev", "cpu", "float32", "/unused", **kwargs)
    describer._backend = fake_backend(image_module)
    describer._processor = FakeProcessor(parsed, calls)
    describer._model = FakeModel(calls, fail)
    describer._torch_dtype = "f32"
    return describer


def without_duration(result):
    assert isinstance(result.pop("duration_ms"), int)
    return result


# ---------------------------------------------------------------------------
# The local describer: outputs pinned so the extraction cannot change them
# ---------------------------------------------------------------------------


def test_describer_describe_output(image):
    calls = {}
    describer = loaded_describer({"<CAPTION>": " </s>A red car. "}, calls)

    result = describer.describe(image, {"task": "<CAPTION>"})

    assert without_duration(result) == {
        "description": "A red car.", "task": "<CAPTION>", "width": 64, "height": 48,
    }
    assert calls["prompt"] == "<CAPTION>"
    assert calls["parsed_task"] == "<CAPTION>"
    assert calls["image_size"] == (64, 48)
    assert calls["skip_special_tokens"] is False
    assert calls["generation"] == {
        "pixel_values": "pixels", "max_new_tokens": 1024, "num_beams": 3, "do_sample": False,
    }


def test_describer_describe_with_a_non_string_or_missing_caption(image):
    assert loaded_describer({"<CAPTION>": None}, {}).describe(image, {"task": "<CAPTION>"})["description"] == ""
    assert loaded_describer({"<CAPTION>": 42}, {}).describe(image, {"task": "<CAPTION>"})["description"] == "42"
    assert loaded_describer("raw text", {}).describe(image, {"task": "<CAPTION>"})["description"] == "raw text"


def test_describer_describe_defaults_to_the_configured_caption_task(image, monkeypatch):
    calls = {}
    describer = loaded_describer({"<MORE_DETAILED_CAPTION>": "x"}, calls)
    monkeypatch.setattr(describer, "_default_caption_task", lambda: "<MORE_DETAILED_CAPTION>")

    assert describer.describe(image)["task"] == "<MORE_DETAILED_CAPTION>"
    assert calls["prompt"] == "<MORE_DETAILED_CAPTION>"


def test_describer_ocr_output(image):
    calls = {}
    describer = loaded_describer(OCR_PARSED, calls, max_new_tokens=256, num_beams=1)

    result = describer.ocr(image)

    assert without_duration(result) == OCR_EXPECTED
    assert calls["prompt"] == "<OCR_WITH_REGION>"
    assert calls["generation"]["max_new_tokens"] == 256
    assert calls["generation"]["num_beams"] == 1


def test_describer_ocr_with_no_region_output(image):
    result = loaded_describer({"<OCR_WITH_REGION>": "not a dict"}, {}).ocr(image)
    assert without_duration(result) == {"text": "", "lines": [], "width": 64, "height": 48}


def test_describer_refuses_a_task_outside_the_caption_set(image):
    with pytest.raises(VisionUnsupportedTaskError) as error:
        loaded_describer({}, {}).describe(image, {"task": "<OD>"})
    assert str(error.value) == (
        "Unsupported caption task '<OD>'. "
        "Accepted values: <CAPTION>, <DETAILED_CAPTION>, <MORE_DETAILED_CAPTION>."
    )


def test_describer_wraps_an_inference_failure(image):
    with pytest.raises(VisionInferenceError) as error:
        loaded_describer({}, {}, fail=RuntimeError("boom")).ocr(image)
    assert str(error.value) == (
        "Florence-2 inference failed for task <OCR_WITH_REGION> on a 64x48 image: RuntimeError: boom"
    )


def test_describer_reports_a_missing_image(tmp_path):
    with pytest.raises(VisionInferenceError) as error:
        loaded_describer({}, {}).describe(tmp_path / "missing.png", {"task": "<CAPTION>"})
    assert str(error.value).startswith(f"Image file not found at {tmp_path / 'missing.png'}.")


def test_describer_maps_image_rejections(image):
    too_big = loaded_describer({}, {}, image_module=fake_image_module(size=(100, 100)), max_image_pixels=99)
    with pytest.raises(VisionImageTooLargeError) as error:
        too_big.describe(image, {"task": "<CAPTION>"})
    assert str(error.value) == (
        "Image is 100x100 = 10000 pixels, over the 99 limit (VISION_MAX_IMAGE_PIXELS)."
    )

    broken = loaded_describer({}, {}, image_module=fake_image_module(fail=ValueError("bad header")))
    with pytest.raises(VisionInvalidImageError) as error:
        broken.ocr(image)
    assert str(error.value) == f"Could not decode the image at {image}: ValueError: bad header"

    class DecompressionBombError(Exception):
        pass

    bomb = loaded_describer({}, {}, image_module=fake_image_module(fail=DecompressionBombError()), max_image_pixels=7)
    with pytest.raises(VisionImageTooLargeError) as error:
        bomb.ocr(image)
    assert str(error.value) == "Image exceeds the 7 pixel limit (VISION_MAX_IMAGE_PIXELS)."


# ---------------------------------------------------------------------------
# The core itself: what a remote engine runs
# ---------------------------------------------------------------------------

from workers.engines import florence_core  # noqa: E402


def core_kwargs(**overrides):
    return {"device": "cpu", "torch_dtype": "f32", **overrides}


def test_core_describe_gives_the_local_describer_output(image):
    local = without_duration(
        loaded_describer({"<DETAILED_CAPTION>": "</s> A dog. "}, {}).describe(image, {"task": "<DETAILED_CAPTION>"})
    )
    calls = {}
    remote = florence_core.describe(
        fake_backend(), FakeProcessor({"<DETAILED_CAPTION>": "</s> A dog. "}, calls), FakeModel(calls),
        image, "<DETAILED_CAPTION>", **core_kwargs(),
    )
    assert without_duration(remote) == local
    assert calls["generation"] == {
        "pixel_values": "pixels", "max_new_tokens": 1024, "num_beams": 3, "do_sample": False,
    }


def test_core_ocr_gives_the_local_describer_output(image):
    local = without_duration(loaded_describer(OCR_PARSED, {}).ocr(image))
    calls = {}
    remote = florence_core.ocr(
        fake_backend(), FakeProcessor(OCR_PARSED, calls), FakeModel(calls), image,
        **core_kwargs(max_new_tokens=512, num_beams=2),
    )
    assert without_duration(remote) == local == OCR_EXPECTED
    assert calls["prompt"] == "<OCR_WITH_REGION>"
    assert (calls["generation"]["max_new_tokens"], calls["generation"]["num_beams"]) == (512, 2)


def test_core_failures_carry_the_local_codes_and_messages(image, tmp_path):
    from workers.vision import errors

    with pytest.raises(florence_core.UnsupportedTask) as error:
        florence_core.describe(fake_backend(), None, None, image, "<OD>", **core_kwargs())
    assert error.value.code == errors.VisionUnsupportedTaskError.error_code

    with pytest.raises(florence_core.InferenceFailed) as error:
        florence_core.ocr(fake_backend(), FakeProcessor({}, {}), FakeModel({}, RuntimeError("boom")), image, **core_kwargs())
    assert error.value.code == errors.VisionInferenceError.error_code
    assert str(error.value).endswith("on a 64x48 image: RuntimeError: boom")

    with pytest.raises(florence_core.InferenceFailed):
        florence_core.ocr(fake_backend(), None, None, tmp_path / "missing.png", **core_kwargs())

    with pytest.raises(florence_core.ImageTooLarge) as error:
        florence_core.ocr(fake_backend(fake_image_module(size=(10, 10))), None, None, image,
                          **core_kwargs(max_image_pixels=99))
    assert error.value.code == errors.VisionImageTooLargeError.error_code

    with pytest.raises(florence_core.InvalidImage) as error:
        florence_core.ocr(fake_backend(fake_image_module(fail=OSError("truncated"))), None, None, image, **core_kwargs())
    assert error.value.code == errors.VisionInvalidImageError.error_code


def test_generation_args_drop_controls_that_do_not_apply():
    assert florence_core.generation_args(10, 1, {"temperature": 0.5, "length_penalty": 2.0}) == {
        "max_new_tokens": 10, "num_beams": 1, "do_sample": False,
    }
    assert florence_core.generation_args(10, 3, {"do_sample": True, "top_p": 0.9}) == {
        "max_new_tokens": 10, "num_beams": 3, "do_sample": True, "top_p": 0.9,
    }


def test_load_model_pins_the_revision_on_processor_and_weights():
    calls = []

    class Loaded:
        def to(self, device):
            calls.append(("to", device))
            return self

        def eval(self):
            return self

    class Loader:
        def __init__(self, name):
            self.name = name

        def from_pretrained(self, model_id, **kwargs):
            calls.append((self.name, model_id, kwargs))
            return Loaded()

    backend = florence_core.Backend(
        torch=SimpleNamespace(float16="f16"), image_module=None,
        auto_processor=Loader("processor"), model_cls=Loader("model"),
    )
    _, _, dtype = florence_core.load_model(
        backend, florence_core.MODEL_ID, florence_core.MODEL_REVISION, device="cuda", dtype_name="float16",
    )

    assert dtype == "f16"
    common = {"revision": florence_core.MODEL_REVISION, "cache_dir": None,
              "trust_remote_code": False, "local_files_only": False}
    assert calls == [
        ("processor", "florence-community/Florence-2-base-ft", common),
        ("model", "florence-community/Florence-2-base-ft", {"dtype": "f16", **common}),
        ("to", "cuda"),
    ]
    with pytest.raises(ValueError):
        florence_core.load_model(backend, "m", "r", device="cpu", dtype_name="auto")


def test_local_and_remote_engines_load_the_same_pinned_model():
    """Owner decision: remote vision runs exactly the local model and commit."""
    from shared.config import DEFAULT_VISION_MODEL_ID, DEFAULT_VISION_MODEL_REVISION, Settings

    assert florence_core.MODEL_ID == DEFAULT_VISION_MODEL_ID == "florence-community/Florence-2-base-ft"
    assert florence_core.MODEL_REVISION == DEFAULT_VISION_MODEL_REVISION
    assert re.fullmatch(r"[0-9a-f]{40}", florence_core.MODEL_REVISION)
    assert not florence_core.MODEL_ID.lower().startswith("microsoft/")
    fields = Settings.model_fields
    assert fields["vision_model_id"].default == florence_core.MODEL_ID
    assert fields["vision_model_revision"].default == florence_core.MODEL_REVISION
    assert fields["vision_trust_remote_code"].default is False
    assert fields["vision_max_new_tokens"].default == florence_core.DEFAULT_MAX_NEW_TOKENS
    assert fields["vision_num_beams"].default == florence_core.DEFAULT_NUM_BEAMS
    assert fields["vision_max_image_pixels"].default == florence_core.DEFAULT_MAX_IMAGE_PIXELS
    assert fields["vision_caption_task"].default == florence_core.DEFAULT_CAPTION_TASK
    assert florence_core.DEFAULT_CAPTION_TASK in florence_core.CAPTION_TASKS


def test_the_core_runs_without_ingestify_or_heavy_modules(tmp_path):
    """A fresh interpreter where shared, api, workers.vision, torch, transformers
    and PIL cannot be imported still imports the core and runs describe/ocr."""
    image = tmp_path / "a.png"
    image.write_bytes(b"x")
    code = f"""
import builtins, sys
from contextlib import nullcontext
from types import SimpleNamespace
BLOCKED = ("shared", "api", "workers.vision", "torch", "transformers", "PIL", "huggingface_hub")
real = builtins.__import__
def guard(name, *args, **kwargs):
    if any(name == b or name.startswith(b + ".") for b in BLOCKED):
        raise ImportError(name + " is blocked")
    return real(name, *args, **kwargs)
builtins.__import__ = guard
from workers.engines import florence_core as fc
class Img:
    size = (4, 3)
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def convert(self, mode): return Img()
class Inputs(dict):
    def to(self, *a): return self
class Proc:
    def __call__(self, **k): return Inputs()
    def batch_decode(self, ids, skip_special_tokens): return ["x"]
    def post_process_generation(self, text, task, image_size):
        return {{"<CAPTION>": "cat", "<OCR_WITH_REGION>": {{"labels": ["hi"], "quad_boxes": [[0, 0, 1, 0, 1, 1, 0, 1]]}}}}
backend = fc.Backend(SimpleNamespace(inference_mode=nullcontext), SimpleNamespace(open=lambda p: Img()), None, None)
model = SimpleNamespace(generate=lambda **k: [[0]])
assert fc.describe(backend, Proc(), model, {str(image)!r}, "<CAPTION>", device="cpu", torch_dtype=None)["description"] == "cat"
assert fc.ocr(backend, Proc(), model, {str(image)!r}, device="cpu", torch_dtype=None)["text"] == "hi"
loaded = [m for m in sys.modules if m.split(".")[0] in ("shared", "api", "torch", "transformers", "PIL")]
assert not loaded, loaded
assert "workers.vision" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=True)
