"""
The Modal vision app, ingestify-vision (vision-remote, F3).

Nothing here talks to Modal: the deploy runs with a fake `modal` module and a
recorded subprocess. What these tests hold:

    - the app loads exactly the local worker's model (repo and pinned commit)
    - it is a second app: own names, protocol, shipped files and fingerprint, and
      registering it changes nothing the Whisper app ships or hashes
    - its wire protocol validates batches both ways; the container runner keeps
      going past a bad image and stops between images on deadline or cancel
    - the files it ships are enough to import the app (no shared/, no apps.py)
    - deploy and engine control pick the feature's app, lock and runner method
"""

import json
import os
import shutil
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.config import DEFAULT_VISION_MODEL_ID, DEFAULT_VISION_MODEL_REVISION, get_settings
from shared.engines import pricing
from shared.engines.capacity import Binding
from workers.engines import florence_core, remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.base import ExecutionContext
from workers.engines.modal_apps import apps, files, fingerprint, vision_files, vision_runner
from workers.engines.modal_apps import vision_protocol as vp

T4 = Binding(gpu_type="T4", workers=1)
L4 = Binding(gpu_type="L4", workers=1)
BACKEND = files.BACKEND_DIR
VISION_SOURCES = [
    "workers/__init__.py",
    "workers/engines/__init__.py",
    "workers/engines/florence_core.py",
    "workers/engines/modal_apps/__init__.py",
    "workers/engines/modal_apps/files.py",
    "workers/engines/modal_apps/vision_files.py",
    "workers/engines/modal_apps/vision_protocol.py",
    "workers/engines/modal_apps/vision_runner.py",
    "workers/engines/modal_apps/vision_image.py",
    "workers/engines/modal_apps/vision_app.py",
]


def _rel(paths):
    return [Path(p).relative_to(BACKEND).as_posix() for p in paths]


# --- the model: exactly the local worker's ----------------------------------------------------


def test_the_vision_app_loads_the_local_workers_model_at_the_same_commit():
    """Owner decision: florence-community/Florence-2-base-ft at the local pin, never another variant"""
    assert DEFAULT_VISION_MODEL_ID == "florence-community/Florence-2-base-ft"
    assert vp.MODEL_REPO == DEFAULT_VISION_MODEL_ID == florence_core.MODEL_ID
    assert vp.MODEL_REVISION == DEFAULT_VISION_MODEL_REVISION == florence_core.MODEL_REVISION
    assert len(vp.MODEL_REVISION) == 40 and int(vp.MODEL_REVISION, 16) >= 0  # a commit sha, not a branch
    assert not vp.MODEL_REPO.startswith("microsoft/") and vp.MODEL_REPO != "florence-community/Florence-2-base"
    assert apps.VISION.model == {"repo": DEFAULT_VISION_MODEL_ID, "revision": DEFAULT_VISION_MODEL_REVISION,
                                 "compute_type": "float16"}
    spec = fingerprint.deploy_spec("vision", {}, T4)
    assert spec["model"]["repo"] == DEFAULT_VISION_MODEL_ID and spec["model"]["revision"] == DEFAULT_VISION_MODEL_REVISION


def test_the_image_bakes_and_the_container_loads_that_exact_revision(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines import florence_core
        from workers.engines.modal_apps import vision_app, vision_image
        seen = {}
        florence_core.import_backend = lambda: "backend"
        def load_model(backend, model_id, revision, **kwargs):
            seen.update(model_id=model_id, revision=revision, **kwargs)
            return "processor", "model", "float16"
        florence_core.load_model = load_model
        loaded = vision_app.load_florence()
        print(json.dumps({"seen": seen, "weights": vision_image.weights_command(),
                          "loaded": sorted(loaded), "commands": modal.IMAGE.commands}))
    """)
    seen = out["seen"]
    assert (seen["model_id"], seen["revision"]) == (DEFAULT_VISION_MODEL_ID, DEFAULT_VISION_MODEL_REVISION)
    assert seen["local_files_only"] is True and seen["trust_remote_code"] is False
    assert seen["dtype_name"] == "float16" and seen["device"] == "cuda" and seen["cache_dir"] == vp.MODEL_CACHE_DIR
    assert out["loaded"] == ["backend", "model", "processor", "torch_dtype"]
    weights = out["weights"]
    assert f"'{DEFAULT_VISION_MODEL_ID}'" in weights and f"revision='{DEFAULT_VISION_MODEL_REVISION}'" in weights
    assert f"cache_dir='{vp.MODEL_CACHE_DIR}'" in weights
    assert out["commands"] == [weights]


# --- a second app: nothing of the Whisper app moves ------------------------------------------


def test_vision_is_a_separate_app_with_its_own_names_files_and_lock():
    app = apps.app_for("vision")
    assert app is apps.VISION and app.feature == "vision"
    assert (app.app_name, app.cls_name, app.method, app.module) == (
        "ingestify-vision", "VisionRunner", "run", "workers.engines.modal_apps.vision_app")
    assert (app.state_dict, app.live_queue, app.meta_function, app.deployment_key) == (
        "ingestify-vision-state", None, "meta", "deployment")
    assert app.protocol is vp and vp.PROTOCOL_VERSION == 1
    assert _rel(vision_files.SOURCE_FILES) == VISION_SOURCES
    assert _rel(app.fingerprint_files) == VISION_SOURCES + [
        "workers/engines/modal_apps/requirements-vision-modal.in",
        "workers/engines/modal_apps/requirements-vision-modal.lock"]
    assert app.lock_file == vision_files.LOCK_FILE and apps.WHISPER.lock_file == files.LOCK_FILE
    assert files.lock_is_hashed(vision_files.LOCK_FILE)
    # No vision file is shipped or hashed by the Whisper app
    whisper = set(_rel(apps.WHISPER.fingerprint_files))
    assert not whisper & {p for p in VISION_SOURCES if "vision" in p or "florence" in p}
    assert "workers/engines/modal_apps/vision_protocol.py" not in _rel(files.SOURCE_FILES)


def test_the_vision_lock_pins_the_local_worker_versions_from_the_cuda_index():
    lock = vision_files.LOCK_FILE.read_text()
    assert lock.startswith("--index-url https://download.pytorch.org/whl/cu129\n")
    for pin in ("torch==2.13.0+cu129", "torchvision==0.28.0+cu129", "transformers==5.24.1", "pillow==11.3.0"):
        assert f"\n{pin} \\" in lock


def test_the_vision_deploy_spec_is_its_own_and_starts_at_fingerprint_version_2():
    spec = fingerprint.deploy_spec("vision", {}, T4)
    assert spec["app"] == "ingestify-vision" and spec["feature"] == "vision" and spec["protocol"] == 1
    assert spec["capabilities"] == ["florence-2"] and spec["fingerprint_version"] == 2
    assert spec["decorator"] == {"gpu": "T4", "cpu": 2.0, "memory_mib": 4096, "timeout": 600,
                                 "scaledown_window": 60, "max_containers": 1, "max_inputs": 1,
                                 "min_containers": 0}
    # Version 2 leaves the autoscaler out: scaling the pool never needs a redeploy
    assert fingerprint.expected_fingerprint("vision", {}, Binding(gpu_type="T4", workers=3)) == spec["fingerprint"]
    assert spec["fingerprint"] != fingerprint.expected_fingerprint("vision", {}, L4)


def test_a_vision_control_profile_never_moves_the_whisper_fingerprint():
    config = {"features": {"transcription": L4.model_dump(exclude_none=True)}}
    whisper = fingerprint.expected_fingerprint("transcription", config, L4)
    vision_config = pricing.control_config(config, "vision", 8192)
    assert vision_config["feature_settings"] == {"vision": {"memory_mb": 8192}}
    assert "control_memory_mb" not in vision_config and "control_fingerprint_version" not in vision_config
    assert fingerprint.expected_fingerprint("transcription", vision_config, L4) == whisper
    assert fingerprint.deploy_spec("vision", vision_config, T4)["decorator"]["memory_mib"] == 8192
    assert pricing.control_config(config, "vision", None) == config
    # Transcription keeps exactly the keys it always set
    assert pricing.control_config(config, "transcription", 9000) == dict(
        config, control_fingerprint_version=2, control_memory_mb=9000)
    with pytest.raises(ValueError, match="at least 4096 MiB"):
        pricing.modal_decorator(pricing.control_config({}, "vision", 2048), T4, "vision")


# --- the wire protocol -------------------------------------------------------------------------


def _request(images, **kwargs):
    return vp.build_request(attempt_key="k1", media=images, options=kwargs.pop("options", {}),
                            deadline_unix=2000.0, **kwargs)


def test_a_request_carries_a_batch_and_plain_bytes_are_one_image():
    one = vp.build_request(attempt_key="k1", media=b"png", suffix=".png", options={"operation": "ocr"},
                           deadline_unix=2000.0)
    assert one["images"] == [{"id": "0", "suffix": ".png", "data": b"png"}]
    assert vp.parse_request(one)["images"] == [{"id": "0", "operation": "ocr", "suffix": ".png", "data": b"png"}]
    batch = _request([{"id": "a", "operation": "describe", "suffix": ".jpg", "data": b"1"},
                      {"id": "b", "data": b"2"}],
                     options={"operation": "ocr", "caption_task": "<CAPTION>", "num_beams": 1, "junk": 1})
    parsed = vp.parse_request(batch)
    assert [(i["id"], i["operation"]) for i in parsed["images"]] == [("a", "describe"), ("b", "ocr")]
    assert parsed["options"] == {"operation": "ocr", "caption_task": "<CAPTION>", "num_beams": 1}
    assert parsed["live"] is False


@pytest.mark.parametrize("images, options, kwargs, message", [
    ([], {}, {}, "images must be a list"),
    ([{"id": "a", "data": b"1"}], {}, {}, "operation must be one of"),
    ([{"id": "a", "operation": "faces", "data": b"1"}], {}, {}, "operation must be one of"),
    ([{"id": "a", "operation": "ocr", "data": b""}], {}, {}, "must be 1.."),
    ([{"id": "a", "operation": "ocr", "data": "text"}], {}, {}, "data must be bytes"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}] * 2, {}, {}, "ids must be unique"),
    ([{"id": "a", "operation": "ocr", "suffix": "png", "data": b"1"}], {}, {}, "suffix must look like"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}], {"caption_task": "<OD>"}, {}, "unsupported caption_task"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}], {"caption_task": "Ignore the image"}, {}, "caption_task"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}], {"num_beams": 11}, {}, "out of range"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}], {"max_new_tokens": True}, {}, "wrong type"),
    ([{"id": "a", "operation": "ocr", "data": b"1"}], {}, {"live": True}, "no live output"),
    ([{"id": "a", "operation": "ocr", "data": b"12"}, {"id": "b", "operation": "ocr", "data": b"34"}], {},
     {"max_media_bytes": 3}, "add up to at most 3"),
    ([{"id": str(i), "operation": "ocr", "data": b"1"} for i in range(vp.MAX_IMAGES + 1)], {}, {},
     "images must be a list"),
])
def test_a_malformed_request_is_refused_before_the_spawn(images, options, kwargs, message):
    with pytest.raises(vp.ProtocolError, match=message):
        _request(images, options=options, **kwargs)


def test_a_request_of_another_protocol_is_refused_by_the_container():
    request = _request([{"id": "a", "operation": "ocr", "data": b"1"}])
    with pytest.raises(vp.ProtocolError, match="redeploy the app"):
        vp.parse_request(dict(request, protocol=2))


DESCRIBED = {"description": "a cat", "task": "<MORE_DETAILED_CAPTION>", "width": 10, "height": 20, "duration_ms": 5}
READ = {"text": "hi", "lines": [{"text": "hi", "quad_box": [1.0, 2.0, 3.0, 2.0, 3.0, 4.0, 1.0, 4.0],
                                  "bbox": [1.0, 2.0, 3.0, 4.0]}], "width": 10, "height": 20, "duration_ms": 7}


def _usage(**updates):
    return dict({"exec_started_unix": 1000.0, "exec_ended_unix": 1003.0, "exec_seconds": 3.0,
                 "cold_start_seconds": 0.0, "container_id": "c1", "gpu": "T4", "model": vp.MODEL_NAME,
                 "compute_type": "float16", "fingerprint": "f" * 64, "images": 2, "protocol": 1}, **updates)


def _response(entries, **usage):
    return vp.build_response({"images": entries, "model": vp.MODEL_REPO, "revision": vp.MODEL_REVISION},
                             _usage(**usage))


def test_a_response_is_validated_per_image():
    images = [{"id": "a", "operation": "describe", "ok": True, "output": dict(DESCRIBED, extra=1)},
              {"id": "b", "operation": "ocr", "ok": True, "output": READ},
              {"id": "c", "operation": "ocr", "ok": False,
               "error": {"code": "UNSUPPORTED_IMAGE_FORMAT", "message": "Could not decode"}}]
    result, usage = vp.parse_response(_response(images, images=3))
    assert result["images"][0]["output"] == DESCRIBED  # unknown keys are dropped
    assert result["images"][1]["output"] == READ
    assert result["images"][2]["error"] == {"code": "UNSUPPORTED_IMAGE_FORMAT", "message": "Could not decode"}
    assert result["model"] == DEFAULT_VISION_MODEL_ID and usage["images"] == 3 and usage["gpu"] == "T4"


@pytest.mark.parametrize("image, usage, message", [
    ({"id": "a", "operation": "describe", "ok": True, "output": dict(DESCRIBED, task="<OD>")}, {}, "caption task"),
    ({"id": "a", "operation": "describe", "ok": True, "output": dict(DESCRIBED, width=-1)}, {}, "out of range"),
    ({"id": "a", "operation": "ocr", "ok": True, "output": dict(READ, lines="x")}, {}, "lines"),
    ({"id": "a", "operation": "ocr", "ok": True, "output": dict(READ, lines=[{"text": "x", "quad_box": [1] * 17,
                                                                              "bbox": []}])}, {}, "quad_box"),
    ({"id": "a", "operation": "ocr", "ok": False, "error": {"code": "SOMETHING", "message": "x"}}, {}, "error code"),
    ({"id": "a", "operation": "ocr", "ok": "yes", "output": READ}, {}, "ok must be a boolean"),
    ({"id": "a", "operation": "faces", "ok": True, "output": READ}, {}, "operation"),
    ({"id": "a", "operation": "ocr", "ok": True, "output": READ}, {"protocol": 4}, "usage protocol"),
    ({"id": "a", "operation": "ocr", "ok": True, "output": READ}, {"exec_ended_unix": 999.0}, "exec_ended"),
])
def test_an_unexpected_response_is_refused(image, usage, message):
    with pytest.raises(vp.ProtocolError, match=message):
        vp.parse_response(_response([image], **usage))


def test_the_florence_error_codes_are_the_local_workers():
    from workers.vision import errors

    local = {getattr(errors, name).error_code for name in dir(errors)
             if isinstance(getattr(errors, name), type) and hasattr(getattr(errors, name), "error_code")}
    assert set(vp.ERROR_CODES) <= local


# --- the container runner ----------------------------------------------------------------------


class _State(dict):
    def __init__(self):
        super().__init__()
        self.reads = 0

    def put(self, key, value, skip_if_exists=False):
        if skip_if_exists and key in self:
            return False
        self[key] = value
        return True

    def get(self, key, default=None):
        self.reads += 1
        return super().get(key, default)


class _Clock:
    def __init__(self, now=1000.0, step=0.0):
        self.now, self.step = now, step

    def __call__(self):
        value = self.now
        self.now += self.step
        return value


LOADED = {"backend": "backend", "processor": "processor", "model": "model", "torch_dtype": "float16"}


def _handle(request, *, state=None, clock=None, describe=None, ocr=None, call_id="fc-1", **kwargs):
    calls = []

    def fake_describe(backend, processor, model, path, task, **options):
        calls.append(("describe", path.read_bytes(), task, options))
        return dict(DESCRIBED, task=task)

    def fake_ocr(backend, processor, model, path, **options):
        calls.append(("ocr", path.read_bytes(), options))
        if path.read_bytes() == b"bad":
            raise florence_core.InvalidImage("Could not decode the image")
        return READ

    response = vision_runner.handle(
        request, model=LOADED, state=state if state is not None else _State(), container_id="ta-1",
        call_id=call_id, cold_start_seconds=12.5, gpu="T4", fingerprint="f" * 64,
        describe=describe or fake_describe, ocr=ocr or fake_ocr, clock=clock or _Clock(), **kwargs)
    return response, calls


def test_the_runner_answers_every_image_and_a_bad_one_does_not_fail_the_batch(tmp_path):
    request = _request([{"id": "a", "operation": "describe", "suffix": ".png", "data": b"cat"},
                        {"id": "b", "operation": "ocr", "data": b"bad"},
                        {"id": "c", "operation": "ocr", "data": b"text"}],
                       options={"caption_task": "<CAPTION>", "max_new_tokens": 64})
    response, calls = _handle(request, clock=_Clock(step=1.0), tmp_dir=str(tmp_path))
    result, usage = vp.parse_response(response)
    assert [(i["id"], i["ok"]) for i in result["images"]] == [("a", True), ("b", False), ("c", True)]
    assert result["images"][0]["output"]["task"] == "<CAPTION>"
    assert result["images"][1]["error"] == {"code": "UNSUPPORTED_IMAGE_FORMAT", "message": "Could not decode the image"}
    assert [c[1] for c in calls] == [b"cat", b"bad", b"text"]
    assert calls[0][3] == {"device": "cuda", "torch_dtype": "float16", "max_new_tokens": 64,
                           "num_beams": florence_core.DEFAULT_NUM_BEAMS,
                           "max_image_pixels": florence_core.DEFAULT_MAX_IMAGE_PIXELS}
    assert usage["images"] == 3 and usage["cold_start_seconds"] == 12.5 and usage["container_id"] == "ta-1"
    assert result["revision"] == DEFAULT_VISION_MODEL_REVISION
    assert list(tmp_path.iterdir()) == []  # the images do not outlive the call
    units = apps.VISION.units(result, usage)
    assert units == {"images": 3, "gpu": "T4", "model": "florence-2-base-ft", "compute_type": "float16",
                     "fingerprint": "f" * 64}


def test_the_default_caption_task_is_the_local_default():
    request = _request([{"id": "a", "operation": "describe", "data": b"cat"}])
    _, calls = _handle(request)
    assert calls[0][2] == florence_core.DEFAULT_CAPTION_TASK == get_settings().vision_caption_task


def test_a_second_spawn_of_the_same_attempt_refuses_to_run():
    state = _State()
    request = _request([{"id": "a", "operation": "ocr", "data": b"x"}])
    _handle(request, state=state, call_id="fc-1")
    assert state["attempt:k1"]["container_id"] == "ta-1"
    _handle(request, state=state, call_id="fc-1")  # the same call retried by the provider runs
    with pytest.raises(RuntimeError, match="DUPLICATE_ATTEMPT"):
        _handle(request, state=state, call_id="fc-2")


def test_the_runner_stops_between_images_at_the_deadline():
    request = _request([{"id": str(i), "operation": "ocr", "data": b"x"} for i in range(5)])
    request["deadline_unix"] = 1002.5
    with pytest.raises(vision_runner.Cancelled, match="before image 3 of 5"):
        _handle(request, clock=_Clock(step=1.0))


def test_the_runner_reads_the_cancel_flag_between_images():
    state = _State()
    state["cancel:k1"] = True
    request = _request([{"id": str(i), "operation": "ocr", "data": b"x"} for i in range(5)])
    with pytest.raises(vision_runner.Cancelled):
        _handle(request, state=state, clock=_Clock(step=vision_runner.CANCEL_POLL_SECONDS))


def test_an_unexpected_failure_fails_the_call():
    def broken(*args, **kwargs):
        raise MemoryError("CUDA out of memory")

    with pytest.raises(MemoryError):
        _handle(_request([{"id": "a", "operation": "describe", "data": b"x"}]), describe=broken)


def test_the_runner_drives_the_real_florence_pass_and_matches_the_local_describer(tmp_path):
    """florence_core end to end with the fakes of test_florence_core: remote output == local output"""
    from tests.test_florence_core import (OCR_PARSED, FakeModel, FakeProcessor, fake_backend, loaded_describer,
                                          without_duration)

    image = tmp_path / "local.png"
    image.write_bytes(b"PNG")
    caption = {"<DETAILED_CAPTION>": "</s> A dog. "}
    local_caption = without_duration(loaded_describer(caption, {}).describe(image, {"task": "<DETAILED_CAPTION>"}))
    local_text = without_duration(loaded_describer(OCR_PARSED, {}).ocr(image))

    outputs = []
    for parsed, operation in ((caption, "describe"), (OCR_PARSED, "ocr")):
        calls = {}
        loaded = {"backend": fake_backend(), "processor": FakeProcessor(parsed, calls), "model": FakeModel(calls),
                  "torch_dtype": "f32"}
        request = _request([{"id": "a", "operation": operation, "suffix": ".png", "data": b"PNG"}],
                           options={"caption_task": "<DETAILED_CAPTION>"})
        response = vision_runner.handle(request, model=loaded, state=None, container_id="c", call_id=None,
                                        cold_start_seconds=0, gpu="T4", fingerprint="f", device="cpu",
                                        clock=_Clock(), tmp_dir=str(tmp_path))
        result, _ = vp.parse_response(response)
        outputs.append(without_duration(result["images"][0]["output"]))
        assert calls["generation"]["num_beams"] == florence_core.DEFAULT_NUM_BEAMS
    assert outputs == [local_caption, local_text]


# --- the shipped files are enough ------------------------------------------------------------

FAKE_MODAL = '''
import types

class _Image:
    def __init__(self):
        self.commands, self.files, self.envs, self.requirements = [], [], [], []
    def pip_install_from_requirements(self, path, extra_options=""):
        self.requirements.append((path, extra_options)); return self
    def run_commands(self, *commands):
        self.commands.extend(commands); return self
    def env(self, values):
        self.envs.append(values); return self
    def add_local_file(self, local, remote):
        self.files.append(remote); return self

IMAGE = _Image()

class Image:
    @staticmethod
    def debian_slim(python_version=None):
        IMAGE.python = python_version
        return IMAGE

class App:
    def __init__(self, name, include_source=True):
        self.name, self.functions, self.classes = name, {}, []
    def function(self, **options):
        def wrap(fn):
            self.functions[fn.__name__] = options
            return fn
        return wrap
    def cls(self, **options):
        def wrap(cls):
            self.classes.append((cls.__name__, options))
            return cls
        return wrap

def is_local():
    return True

def enter():
    return lambda fn: fn

def method():
    return lambda fn: fn

def concurrent(max_inputs):
    return lambda cls: cls

def current_function_call_id():
    return "fc-1"
'''


def _run_shipped(tmp_path, script):
    """Import the vision app in a fresh interpreter from the shipped files only, with a fake `modal`"""
    root = tmp_path / "root"
    for path in vision_files.SOURCE_FILES + [vision_files.REQUIREMENTS_IN, vision_files.LOCK_FILE]:
        target = root / path.relative_to(BACKEND)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    (root / "modal.py").write_text(FAKE_MODAL)
    spec = fingerprint.deploy_spec("vision", {}, T4)
    preamble = "import json, sys, types\nimport modal\n"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(root),
           files.DEPLOY_ENV: json.dumps(spec, sort_keys=True)}
    done = subprocess.run([sys.executable, "-c", preamble + textwrap.dedent(script)], cwd=str(root), env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_app_imports_from_its_shipped_files_alone(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines.modal_apps import vision_app
        print(json.dumps({"app": vision_app.app.name,
                          "functions": {n: {k: v for k, v in o.items() if k != "image"}
                                        for n, o in vision_app.app.functions.items()},
                          "classes": vision_app.app.classes and [[n, {k: v for k, v in o.items() if k != "image"}]
                                                                 for n, o in vision_app.app.classes],
                          "meta": vision_app.meta(), "files": modal.IMAGE.files,
                          "requirements": modal.IMAGE.requirements, "python": modal.IMAGE.python,
                          "env": modal.IMAGE.envs[0],
                          "modules": sorted(m for m in sys.modules if m.split(".")[0] in ("shared", "api"))
                                     + sorted(m for m in sys.modules if m.endswith((".apps", ".protocol", ".image",
                                                                                     ".runner", "whisper_app")))}))
    """)
    spec = fingerprint.deploy_spec("vision", {}, T4)
    assert out["app"] == "ingestify-vision" and out["modules"] == []
    assert out["meta"] == {"app": "ingestify-vision", "protocol": 1, "fingerprint": spec["fingerprint"],
                           "decorator": spec["decorator"], "model": DEFAULT_VISION_MODEL_ID,
                           "model_revision": DEFAULT_VISION_MODEL_REVISION, "capabilities": ["florence-2"]}
    assert out["functions"]["meta"]["min_containers"] == 0 and "gpu" not in out["functions"]["meta"]
    assert out["classes"] == [["VisionRunner", {"gpu": "T4", "cpu": 2.0, "memory": 4096, "timeout": 600,
                                                "scaledown_window": 60, "max_containers": 1, "min_containers": 0,
                                                "retries": 0}]]
    assert out["python"] == "3.13"
    assert out["requirements"] == [[str(Path(tmp_path / "root" / "workers/engines/modal_apps/"
                                              "requirements-vision-modal.lock")), "--require-hashes --no-deps"]]
    assert out["files"] == [f"/root/{p}" for p in VISION_SOURCES] + [
        "/root/workers/engines/modal_apps/requirements-vision-modal.in",
        "/root/workers/engines/modal_apps/requirements-vision-modal.lock"]
    assert out["env"]["HF_HUB_OFFLINE"] == "1" and json.loads(out["env"][files.DEPLOY_ENV]) == spec


def test_the_control_probe_runs_one_caption_on_the_loaded_model(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines import florence_core
        from workers.engines.modal_apps import vision_app
        seen = []
        class Img:
            @staticmethod
            def new(mode, size, color):
                return types.SimpleNamespace(save=lambda path: open(path, "wb").write(b"PNG"))
        def describe(backend, processor, model, path, task, **options):
            seen.append([task, options["max_new_tokens"], options["num_beams"], open(path, "rb").read().decode()])
            return {}
        florence_core.describe = describe
        vision_app.time.sleep = lambda seconds: None
        runner = vision_app.VisionRunner()
        runner.model = {"backend": types.SimpleNamespace(image_module=Img), "processor": "p", "model": "m",
                        "torch_dtype": "float16"}
        runner.container_id = "ta-9"
        print(json.dumps({"result": runner.control_probe(), "seen": seen}))
    """)
    assert out["seen"] == [["<CAPTION>", 16, 1, "PNG"]]
    spec = fingerprint.deploy_spec("vision", {}, T4)
    assert out["result"] == {"ready": True, "container_id": "ta-9", "fingerprint": spec["fingerprint"],
                             "model_revision": DEFAULT_VISION_MODEL_REVISION}


# --- worker side: the adapter view and the deploy ----------------------------------------------


class _FakeModal:
    """The `modal` surface the adapter and the deploy use, recording which names they ask for"""

    def __init__(self, response=None):
        self.names, self.requests, self.state = [], [], {}
        fake = self

        class Client:
            @staticmethod
            def from_credentials(token_id, token_secret):
                return "client"

        class _StateDict(dict):
            def put(self, key, value, **kwargs):
                fake.state[key] = value

            def get(self, key, default=None):
                return fake.state.get(key, default)

        class Dict:
            @staticmethod
            def from_name(name, **kwargs):
                fake.names.append(("dict", name))
                return _StateDict()

        class _Call:
            object_id = "fc-1"

            def get(self, timeout=None):
                return response

        class _Method:
            def spawn(self, request):
                fake.requests.append(request)
                return _Call()

        class Cls:
            @staticmethod
            def from_name(app, name, **kwargs):
                fake.names.append(("cls", app, name))
                return lambda: SimpleNamespace(run=_Method())

        class Function:
            @staticmethod
            def from_name(app, name, **kwargs):
                fake.names.append(("function", app, name))
                return SimpleNamespace(remote=lambda: fake.meta)

        self.Client, self.Dict, self.Cls, self.Function = Client, Dict, Cls, Function
        self.meta = None


def test_the_adapter_runs_a_vision_batch_on_the_vision_app():
    images = [{"id": "a", "operation": "describe", "ok": True, "output": DESCRIBED},
              {"id": "b", "operation": "ocr", "ok": True, "output": READ}]
    fake = _FakeModal(_response(images, exec_started_unix=1000.0, exec_ended_unix=1003.0, cold_start_seconds=20.0))
    adapter = remote.for_feature(ModalAdapter({"slug": "modal_1", "config": {}}, {"token_id": "t", "token_secret": "s"},
                                              modal_module=fake, clock=lambda: 990.0), "vision")
    ctx = ExecutionContext(usage_id=1, attempt_key="k1", record_call_id=lambda *a: None, heartbeat=lambda: True)
    result = adapter.execute(media=[{"id": "a", "operation": "describe", "data": b"1"},
                                    {"id": "b", "operation": "ocr", "data": b"2"}],
                             suffix="", options={"num_beams": 1}, ctx=ctx, budget_seconds=77)
    assert fake.names == [("cls", "ingestify-vision", "VisionRunner")]
    assert [i["id"] for i in fake.requests[0]["images"]] == ["a", "b"] and fake.requests[0]["deadline_unix"] == 1067.0
    assert [i["ok"] for i in result.output["images"]] == [True, True] and result.output["device"] == "modal:T4"
    assert result.usage.units["images"] == 2 and result.usage.cold_start_seconds == 10.0  # capped at spawn -> start
    assert adapter.ensure_ready("vision", "x") == "not_deployed"


@pytest.fixture
def deploy_world(monkeypatch):
    from shared.database import Base
    from shared.models import Engine

    sql = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(sql)
    Session = sessionmaker(bind=sql)
    monkeypatch.setattr(get_settings(), "engine_access_enabled", False)
    whisper_deploy = {"fingerprint": "w" * 64, "protocol": 4, "app": "ingestify-whisper"}
    with Session() as db:
        db.add(Engine(id="e1", slug="modal_1", display_name="Modal 1", adapter_type="modal", status="paused",
                      config={"features": {"transcription": L4.model_dump(exclude_none=True),
                                           "vision": T4.model_dump(exclude_none=True)}},
                      deployments={"transcription": whisper_deploy}))
        db.commit()
    fake = _FakeModal()
    monkeypatch.setattr(remote, "open_credentials", lambda engine: {"token_id": "t", "token_secret": "s"})
    monkeypatch.setattr(remote, "adapter_factory",
                        lambda engine, credentials: ModalAdapter({"slug": engine.slug, "config": engine.config},
                                                                 credentials, modal_module=fake))
    runs = []

    def run(command, env=None, **kwargs):
        runs.append((command, env))
        return SimpleNamespace(returncode=0, stdout="App deployed", stderr="")

    return SimpleNamespace(Session=Session, fake=fake, runs=runs, run=run, whisper_deploy=whisper_deploy)


def test_deploying_vision_builds_and_verifies_the_vision_app_only(deploy_world):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    spec = fingerprint.deploy_spec("vision", {"features": {}}, T4)
    w.fake.meta = {"fingerprint": spec["fingerprint"], "protocol": 1, "capabilities": ["florence-2"]}
    lines = []
    entry = modal_deploy.deploy("modal_1", "vision", session_factory=w.Session, run=w.run, out=lines.append)
    (command, env), = w.runs
    assert command[1:] == ["-m", "modal", "deploy", "--name", "ingestify-vision", "-m",
                           "workers.engines.modal_apps.vision_app"]
    assert json.loads(env[files.DEPLOY_ENV])["app"] == "ingestify-vision"
    assert env["MODAL_TOKEN_ID"] == "t" and "WHISPERX_MODEL_DIR" not in env
    assert ("function", "ingestify-vision", "meta") in w.fake.names
    assert ("dict", "ingestify-vision-state") in w.fake.names and ("dict", "ingestify-whisper-state") not in w.fake.names
    assert w.fake.state["deployment"]["fingerprint"] == spec["fingerprint"]
    assert entry["app"] == "ingestify-vision" and entry["hashed"] is True and entry["protocol"] == 1
    assert any(DEFAULT_VISION_MODEL_REVISION[:12] in line for line in lines)
    with w.Session() as db:
        engine = db.get(Engine, "e1")
        assert engine.deployments["vision"]["fingerprint"] == spec["fingerprint"]
        assert engine.deployments["transcription"] == w.whisper_deploy  # untouched
        assert "control_memory_mb" not in engine.config


def test_a_vision_deploy_dry_run_and_a_plan_name_the_vision_lock(deploy_world, monkeypatch):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    lines = []
    assert modal_deploy.deploy("modal_1", "vision", dry_run=True, session_factory=w.Session, run=w.run,
                               out=lines.append) is None
    assert w.runs == [] and "modal_apps.vision_app" in lines[-1]
    checked = []
    monkeypatch.setattr(modal_deploy, "lock_is_hashed", lambda path: checked.append(path) or False)
    with w.Session() as db:
        plan = modal_deploy.plan(db.get(Engine, "e1"), "vision")
    assert checked == [vision_files.LOCK_FILE] and plan["hashed"] is False
    with pytest.raises(modal_deploy.DeployError, match="requirements-vision-modal.lock .*--feature vision"):
        modal_deploy.deploy("modal_1", "vision", session_factory=w.Session, run=w.run, out=lines.append)


# --- engine control -----------------------------------------------------------------------------


def test_the_modal_descriptor_and_catalog_offer_vision_with_the_pinned_model(monkeypatch):
    from shared.engine_control import catalog, registry

    assert registry.descriptor("modal")["features"] == ["transcription", "vision"]
    monkeypatch.setattr(get_settings(), "vision_provider", "florence2")
    monkeypatch.setattr(get_settings(), "enable_image_description", True)
    profile = catalog.get("vision-modal", "modal", "vision")
    assert (profile["model"], profile["revision"]) == (DEFAULT_VISION_MODEL_ID, DEFAULT_VISION_MODEL_REVISION)
    assert profile["footprint_gb"] == 1.8 and profile["compute_type"] == "float16"
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("vision-modal", "local", "vision")
    # A local worker on another model would make the remote results differ: not approved
    monkeypatch.setattr(get_settings(), "vision_model_id", "florence-community/Florence-2-large-ft")
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("vision-modal", "modal", "vision")


def _control_engine(**config):
    return SimpleNamespace(id="e1", slug="modal_1", adapter_type="modal", credentials_sealed=b"x", version=1,
                           config=dict({"control_identity": "ws-1"}, **config), deployments={})


def _profile(**updates):
    return dict({"adapter_version": 1, "model_profile_id": "vision-modal", "binding": {"workers": 1, "gpu_type": "T4"},
                 "provider_settings": {}, "memory_mb": 6144, "warm_until": None, "min_ready_replicas": 0,
                 "desired_replicas": 1, "max_replicas": 1, "idle_timeout_seconds": 60}, **updates)


def test_control_plans_a_vision_deploy_on_its_own_lock_and_fingerprint(monkeypatch):
    from workers.engine_control import modal as control_modal
    from workers.engines.modal_apps import files as files_module

    monkeypatch.setattr(get_settings(), "vision_provider", "florence2")
    monkeypatch.setattr(get_settings(), "enable_image_description", True)
    adapter = control_modal.ModalControlAdapter()
    engine = _control_engine(whisperx_manifest={"qualified": True})  # transcription's; not vision's concern
    p = adapter.validate(engine, "vision", _profile(), None)
    assert p["model"]["id"] == "vision-modal"
    checked = []
    real = files_module.lock_is_hashed
    monkeypatch.setattr(files_module, "lock_is_hashed", lambda path: checked.append(path) or real(path))
    req = SimpleNamespace(type="deploy", feature="vision", max_usd=Decimal("1"))
    plan = adapter.plan(engine, req, p, None)
    assert checked == [vision_files.LOCK_FILE]
    expected = fingerprint.deploy_spec("vision", pricing.control_config(engine.config, "vision", 6144),
                                       Binding(**p["binding"]))
    assert plan["artifact_fingerprint"] == expected["fingerprint"] and expected["decorator"]["memory_mib"] == 6144
    assert adapter.resource_keys(engine, "vision", p) == ["modal:ws-1:main:ingestify-vision"]
    with pytest.raises(ValueError, match="WHISPERX_CONTROL_PROFILE_NOT_QUALIFIED"):
        adapter.validate(engine, "transcription", _profile(model_profile_id="whisper-turbo-modal",
                                                            binding={"workers": 1, "gpu_type": "L4"}), None)


def test_budget_expiry_scales_down_the_app_the_operation_warmed(monkeypatch):
    from shared.engine_control.models import EngineOperation, OperationPlan
    from workers.engine_control import modal as control_modal

    stats, scaled = [], []

    class Pool:
        def __init__(self, name):
            self.name = name

        def get_current_stats(self):
            stats.append(self.name)
            return SimpleNamespace(num_total_runners=0)

    runner = SimpleNamespace(update_autoscaler=lambda **kw: scaled.append(kw), run=Pool("run"),
                             transcribe=Pool("transcribe"))
    views = []

    class Adapter:
        def _runner(self):
            return runner

    monkeypatch.setattr(control_modal.ModalControlAdapter, "_adapter",
                        lambda self, engine, feature="transcription": views.append(feature) or Adapter())
    op = SimpleNamespace(id="op-1", plan_id="plan-1", state="succeeded", handles={"maintenance": {"x": 1}})

    class Query:
        def __init__(self, rows):
            self.rows = rows

        def filter_by(self, **kw):
            return self

        def with_for_update(self):
            return self

        def one(self):
            return self.rows[0]

        def __iter__(self):
            return iter(self.rows)

    class Db:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, model, key):
            if model is EngineOperation:
                return op
            if model is OperationPlan:
                return SimpleNamespace(body={"feature": "vision"})

        def query(self, model):
            if model is EngineOperation:
                return Query([op])
            return Query([SimpleNamespace(status="paused")] if model.__name__ == "Engine" else [])

        def commit(self):
            pass

    control_modal.ModalControlAdapter().expire_maintenance(SimpleNamespace(id="e1"), "op-1", Db)
    assert views == ["vision"] and stats == ["run"]
    assert scaled == [{"min_containers": 0, "max_containers": 0, "buffer_containers": 0, "scaledown_window": 2}]
    assert op.handles["maintenance"]["cleanup_required"] is False


def test_publishing_a_vision_deploy_keeps_the_whisper_keys_and_fingerprint(deploy_world):
    """The applied vision profile writes its memory to its own section, never the engine-wide control keys"""
    from datetime import datetime, timedelta

    from shared.engine_control import service
    from shared.engine_control.models import EngineOperation, OperationPlan, RuntimeProfile
    from shared.models import Engine

    w = deploy_world
    with w.Session() as db:
        engine = db.get(Engine, "e1")
        before = fingerprint.expected_fingerprint("transcription", engine.config, L4)
        db.add(RuntimeProfile(id="rp-1", engine_id="e1", feature="vision", revision=1,
                              profile=_profile(binding={"workers": 2, "executions_per_worker": 1, "gpu_type": "T4"})))
        db.add(OperationPlan(id="plan-1", engine_id="e1", actor_id="admin", engine_version=engine.version,
                             profile_id="rp-1", body={"type": "apply_profile", "feature": "vision"}, hash="h",
                             expires_at=datetime.utcnow() + timedelta(hours=1)))
        db.add(EngineOperation(id="op-1", engine_id="e1", actor_id="admin", plan_id="plan-1", idempotency_key="k",
                               request_hash="h", state="running", generation=1,
                               lease_until=datetime.utcnow() + timedelta(minutes=5),
                               deadline=datetime.utcnow() + timedelta(hours=1),
                               handles={"deployment": {"fingerprint": "v" * 64, "protocol": 1}}))
        db.commit()
    with w.Session() as db:
        service.publish_applied(db, "op-1", 1, {})
    with w.Session() as db:
        engine = db.get(Engine, "e1")
        assert not {k for k in engine.config if k.startswith("control_")}
        assert engine.config["feature_settings"] == {"vision": {"memory_mb": 6144}}
        assert engine.config["features"]["vision"]["workers"] == 2
        assert engine.deployments["transcription"] == w.whisper_deploy
        assert engine.deployments["vision"]["fingerprint"] == "v" * 64
        assert fingerprint.expected_fingerprint("transcription", engine.config, L4) == before


def test_a_control_deploy_of_vision_builds_the_profile_and_keeps_the_whisper_keys(deploy_world, monkeypatch):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    monkeypatch.setattr(modal_deploy, "_session", lambda factory=None: w.Session())
    profile = {"binding": {"workers": 3, "executions_per_worker": 1, "gpu_type": "T4"}, "memory_mb": 5120}
    config = pricing.control_config({"features": {}}, "vision", 5120)
    spec = fingerprint.deploy_spec("vision", config, Binding(**profile["binding"]))
    w.fake.meta = {"fingerprint": spec["fingerprint"], "protocol": 1}
    from shared.access import policy

    monkeypatch.setattr(policy, "enabled", lambda: False)
    entry = modal_deploy.deploy("modal_1", "vision", session_factory=w.Session, run=w.run, out=lambda line: None,
                                control_profile=profile, operation_id="op-1", effect_admission=lambda step: None)
    (command, env), = w.runs
    deployed = json.loads(env[files.DEPLOY_ENV])
    assert deployed["decorator"]["memory_mib"] == 5120 and deployed["decorator"]["max_containers"] == 3
    assert entry["fingerprint"] == spec["fingerprint"] and entry["control_protocol"] == 1
    with w.Session() as db:
        engine = db.get(Engine, "e1")
        assert not {k for k in engine.config if k.startswith("control_")}
        assert engine.deployments == {"transcription": w.whisper_deploy}  # control records it on publish


def test_vision_routes_take_remote_steps_but_inline_analyze_stays_local():
    from shared.engines import dispatch, routing

    assert "vision" in routing.REMOTE_ROUTABLE_FEATURES  # vision-remote F6
    assert "document_conversion" not in routing.REMOTE_ROUTABLE_FEATURES
    engine = SimpleNamespace(status="active", health="healthy", health_until=None, adapter_type="modal",
                             config={"features": {"vision": T4.model_dump(exclude_none=True)}})
    assert dispatch._sync_ineligible(engine, "vision", True, None) == "no_warm_remote"
    assert dispatch._sync_ineligible(engine, "vision", False, None) == "not_remote_allowed"


def test_a_modal_vision_engine_alone_cannot_make_a_vision_route(deploy_world):
    from shared.engines import routing

    w = deploy_world
    spec = routing.RouteSpec(steps=[{"engine_ids": ["modal_1"]}], remote_allowed_for="all",
                             user_period_limit_usd=1, remote_data_notice="images go to Modal")
    with w.Session() as db, pytest.raises(routing.RouteError, match="needs a local step"):
        routing.validate(db, "vision", spec)


def test_the_seeded_vision_modal_profile_uses_a_t4(deploy_world, monkeypatch):
    from shared.access import seed

    monkeypatch.setattr(get_settings(), "vision_provider", "florence2")
    monkeypatch.setattr(get_settings(), "enable_image_description", True)
    monkeypatch.setattr(get_settings(), "environment", "production")
    report = seed.SeedReport()
    with deploy_world.Session() as db:
        plans = {p["key"]: p for p in seed.catalog_plans(db, report)}
    vision = plans["catalog:vision-modal:modal"]
    assert vision["feature"] == "vision" and vision["settings"]["binding"]["gpu_type"] == "T4"
    assert vision["settings"]["memory_mb"] is None  # the vision default, 4096 MiB
    assert plans["catalog:whisper-turbo-modal:modal"]["settings"]["binding"]["gpu_type"] == "L4"
