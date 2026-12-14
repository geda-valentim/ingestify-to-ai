"""
colab_runner (spec 0026): what the Colab kernel runs, with florence_core's describe/ocr
replaced by fakes (as test_vision_runner does for the Modal app). Per-item isolation
(CA9), the result format (CA14), the envelope, and nothing printed (CA16).
"""

import base64
import subprocess
import sys
from pathlib import Path

import pytest

from workers.engines import colab_runner, florence_core
from workers.engines.modal_apps import vision_protocol

MODEL = {"backend": None, "processor": None, "model": None, "torch_dtype": "fp16", "device": "cuda",
         "info": {"gpu": "Tesla T4", "torch": "2.9.0", "compute_type": "float16"}}


def describe(backend, processor, model, path, task, **common):
    data = Path(path).read_bytes()
    if data.startswith(b"BOOM"):
        raise RuntimeError("cuda: out of memory while reading SECRET TEXT")
    return {"description": f"a {data.decode()}", "task": task, "width": 4, "height": 3, "duration_ms": 470}


def ocr(backend, processor, model, path, **common):
    data = Path(path).read_bytes()
    if data.startswith(b"BIG"):
        raise florence_core.ImageTooLarge("Image exceeds maximum pixels: 1 > 0")
    assert common["num_beams"] == 3 and common["max_new_tokens"] == 1024
    return {"text": "HELLO", "lines": [{"text": "HELLO", "quad_box": [0, 0, 4, 0, 4, 1, 0, 1], "bbox": [0, 0, 4, 1]}],
            "width": 4, "height": 3, "duration_ms": 470}


def item(item_id, operation, data, **options):
    return {"id": item_id, "operation": operation, "suffix": ".png", "data": base64.b64encode(data).decode(),
            "options": {"max_new_tokens": 1024, "num_beams": 3, **options}}


def run(block, **kwargs):
    ticks = iter(range(1000))
    return colab_runner.process_block(block, model=MODEL, describe=describe, ocr=ocr,
                                      clock=lambda: float(next(ticks)), **kwargs)


def test_a_block_runs_every_image_and_isolates_failures(tmp_path):
    """CA9: an image that fails is that image's error; the others are delivered"""
    block = {"protocol": 1, "block_id": "ingestify-colab_1-x#1", "items": [
        item("1", "describe", b"cat", caption_task="<CAPTION>"),
        item("2", "ocr", b"BIG"),
        item("3", "ocr", b"page"),
        item("4", "describe", b"BOOM"),
        item("5", "nope", b"x"),
    ]}
    result = run(block, tmp_dir=str(tmp_path))
    by_id = {r["id"]: r for r in result["items"]}
    assert result["block_id"] == block["block_id"] and len(result["items"]) == 5
    assert by_id["1"]["ok"] and by_id["1"]["output"]["description"] == "a cat"
    assert by_id["1"]["output"]["task"] == "<CAPTION>"
    assert by_id["2"] == {"id": "2", "operation": "ocr", "ok": False, "duration_ms": by_id["2"]["duration_ms"],
                          "error": {"code": "IMAGE_TOO_LARGE", "message": "Image exceeds maximum pixels: 1 > 0"}}
    assert by_id["3"]["ok"] and by_id["3"]["output"]["text"] == "HELLO"
    # Any other exception: an inference failure of that image, named by class only (no content)
    assert by_id["4"]["error"] == {"code": "VISION_INFERENCE_FAILED", "message": "inference failed (RuntimeError)"}
    assert by_id["5"]["ok"] is False
    assert all(r["duration_ms"] >= 0 for r in result["items"])
    assert not list(tmp_path.iterdir())  # the temp files are gone
    assert result["usage"]["model"] == florence_core.MODEL_ID and result["usage"]["revision"] == florence_core.MODEL_REVISION
    assert result["usage"]["images"] == 5 and result["usage"]["gpu"] == "Tesla T4"


def test_ca14_the_entries_pass_the_modal_protocol_checks():
    """CA14: the same shape as the local worker and Modal (florence_core's dicts), so vision_protocol accepts them"""
    result = run({"protocol": 1, "block_id": "b", "items": [item("1", "describe", b"cat"), item("2", "ocr", b"page"),
                                                            item("3", "ocr", b"BIG")]})
    for index, entry in enumerate(result["items"]):
        clean = vision_protocol._image_result({k: v for k, v in entry.items() if k != "duration_ms"}, index)
        assert clean["id"] == entry["id"]


def test_a_block_with_another_protocol_or_no_items_is_refused():
    with pytest.raises(ValueError, match="protocol"):
        run({"protocol": 2, "items": [item("1", "ocr", b"x")]})
    with pytest.raises(ValueError, match="items"):
        run({"protocol": 1, "items": []})


def test_the_envelope_round_trips_and_is_not_plain_text():
    value = {"items": [{"text": "SECRET OCR TEXT"}]}
    encoded = colab_runner.encode(value)
    assert "SECRET" not in encoded and colab_runner.decode(encoded) == value
    assert colab_runner.run_encoded(colab_runner.encode({"protocol": 1, "block_id": "b",
                                                         "items": [item("1", "ocr", b"p")]}),
                                    model=MODEL, describe=describe, ocr=ocr)["items"][0]["ok"]


def test_ca16_emit_prints_nothing_in_kernel_mode(monkeypatch, capsys):
    shown = []
    fake = type(sys)("IPython.display")
    fake.display = lambda data, raw=False: shown.append((data, raw))
    monkeypatch.setitem(sys.modules, "IPython", type(sys)("IPython"))
    monkeypatch.setitem(sys.modules, "IPython.display", fake)
    colab_runner.emit({"items": [{"text": "SECRET OCR TEXT"}]})
    assert capsys.readouterr().out == ""
    [(data, raw)] = shown
    assert raw is True and colab_runner.decode(data[colab_runner.MIME_TYPE])["items"][0]["text"] == "SECRET OCR TEXT"
    # transport=cli: one marker line, still encoded
    colab_runner.emit({"items": [{"text": "SECRET OCR TEXT"}]}, cli=True)
    out = capsys.readouterr().out
    assert out.startswith(colab_runner.CLI_MARKER) and "SECRET" not in out


def test_load_records_what_was_loaded_without_printing(capsys):
    class Torch:
        __version__ = "2.9.0+cu126"

        class cuda:
            @staticmethod
            def is_available():
                return True

            @staticmethod
            def get_device_name(index):
                return "Tesla T4"

    class Core:
        MODEL_ID, MODEL_REVISION = florence_core.MODEL_ID, florence_core.MODEL_REVISION

        @staticmethod
        def import_backend():
            return florence_core.Backend(Torch, None, None, None)

        @staticmethod
        def load_model(backend, model_id, revision, **kwargs):
            assert (model_id, revision, kwargs["device"], kwargs["dtype_name"]) == (
                florence_core.MODEL_ID, florence_core.MODEL_REVISION, "cuda", "float16")
            return "processor", "model", "fp16"

    info = colab_runner.load(core=Core)
    assert info["loaded"] and info["gpu"] == "Tesla T4" and info["torch"] == "2.9.0+cu126"
    assert colab_runner.loaded() and capsys.readouterr().out == ""
    colab_runner._STATE.clear()


def test_the_runner_imports_with_the_standard_library_only():
    """It is sent to the Colab kernel as a flat file, next to florence_core.py"""
    script = ("import importlib.abc, sys\n"
              "class B(importlib.abc.MetaPathFinder):\n"
              "    def find_spec(self, name, path=None, target=None):\n"
              "        if name.split('.')[0] in ('torch','transformers','PIL','shared','workers','IPython'):\n"
              "            raise ImportError(name)\n"
              "sys.meta_path.insert(0, B())\n"
              "import colab_runner, florence_core\nprint('ok')\n")
    here = Path(colab_runner.__file__).parent
    done = subprocess.run([sys.executable, "-c", script], cwd=here, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-1000:]
