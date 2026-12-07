"""
The Modal faces app, ingestify-faces (faces-remote, FC2).

Nothing here talks to Modal: the deploy runs with a fake `modal` module and a
recorded subprocess. What these tests hold:

    - a fourth app, CPU only: own names, protocol, shipped files and fingerprint;
      registering it moves nothing the Whisper, vision or Docling app ships or hashes
    - the image installs worker-faces' runtimes from a fully hashed lock and bakes the
      local manifest's weights, checked by sha256; the container start re-checks them
    - its wire protocol carries one PNG and the run's face options and model list, and
      validates every step answer; the worker trusts nothing else
    - the runner runs the local worker's plan with faces_core: same outputs, the local
      reason codes, a model mismatch fails every step as FacePipeline does locally
    - LGPD mitigation: no image bytes or face data in the state Dict, on disk or in
      an error; only {container_id, call_id, started_unix} is stored per attempt
    - deploy records the verified model list; engine control's test checks the
      operation's app; pricing, catalog and seed treat faces as CPU only
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from shared.config import get_settings
from shared.engines import capacity, features, pricing
from shared.engines.capacity import Binding, CapacityError, validate_engine_config
from shared.face_analysis import FaceModelInfo, FaceOptions, FaceRequestOptions, manifest
from workers.engines import faces_core, remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.base import ExecutionContext
from workers.engines.modal_apps import apps, docling_files, faces_files, faces_runner, faces_weights, files, \
    fingerprint, vision_files
from workers.engines.modal_apps import faces_protocol as fp
from tests.test_faces_core import _bitmap, _entries, native  # noqa: F401  (fixture)
from tests.test_modal_docling_app import FAKE_MODAL, _FakeModal

FEATURE = "faces"
CPU = Binding(workers=1)
T4 = Binding(gpu_type="T4", workers=1)
BACKEND = files.BACKEND_DIR
FACES_SOURCES = [
    "workers/__init__.py",
    "workers/engines/__init__.py",
    "workers/engines/faces_core.py",
    "workers/engines/modal_apps/__init__.py",
    "workers/engines/modal_apps/files.py",
    "workers/engines/modal_apps/faces_files.py",
    "workers/engines/modal_apps/faces_protocol.py",
    "workers/engines/modal_apps/faces_weights.py",
    "workers/engines/modal_apps/faces_runner.py",
    "workers/engines/modal_apps/faces_image.py",
    "workers/engines/modal_apps/faces_app.py",
    "shared/face_models.json",
]
# Captured on the tree before faces-remote (API 1.19.0, c62e790): an empty-config deploy of each
GOLDEN = {
    ("transcription", "T4"): "990c411708b7f3a04b87fd13e97a832af536236bac78ff5ec340315caacbe30f",
    ("vision", "T4"): "12763ccaa7b2983a35ad623c73cd120c093350c70b07658e824cc1f527cfc728",
    ("document_conversion", "T4"): "9311d6bebc8e737c77538bd9ac4c4c13c087a3dd7f132adc18c69af114ee797a",
}
MODELS = [FaceModelInfo.model_validate(e).model_dump() for e in manifest()["models"]]
OPTIONS = FaceRequestOptions().effective()


def _rel(paths):
    return [Path(p).relative_to(BACKEND).as_posix() for p in paths]


def _png(size=(32, 24), mode="RGB"):
    buffer = io.BytesIO()
    Image.new(mode, size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


PNG = _png()


@pytest.fixture
def faces_feature(monkeypatch):
    """faces as an engine feature (FC3 adds it for real): what a binding and a deploy need"""
    monkeypatch.setitem(features.FEATURES, FEATURE, features.Feature(
        FEATURE, "Faces (MediaPipe + EmotiEffLib)", 0.0, "worker-faces", "faces_queue", ""))


# --- a fourth app, CPU only: nothing of the other three moves ---------------------------------


def test_faces_is_a_separate_app_with_its_own_names_files_and_lock():
    app = apps.app_for(FEATURE)
    assert app is apps.FACES and app.feature == FEATURE
    assert (app.app_name, app.cls_name, app.method, app.module) == (
        "ingestify-faces", "FacesRunner", "run", "workers.engines.modal_apps.faces_app")
    assert (app.state_dict, app.live_queue, app.meta_function, app.deployment_key) == (
        "ingestify-faces-state", None, "meta", "deployment")
    assert app.protocol is fp and fp.PROTOCOL_VERSION == 1
    assert _rel(faces_files.SOURCE_FILES) == FACES_SOURCES
    assert set(_rel(faces_files.BAKE_FILES)) <= set(FACES_SOURCES)
    assert _rel(app.fingerprint_files) == FACES_SOURCES + [
        "workers/engines/modal_apps/requirements-faces-modal.in",
        "workers/engines/modal_apps/requirements-faces-modal.lock"]
    assert app.lock_file == faces_files.LOCK_FILE and files.lock_is_hashed(faces_files.LOCK_FILE)
    assert app.model == {"profile": "image-faces-v1", "manifest": "face-models-v1", "compute_type": "float32"}
    assert app.meta_expect == {"manifest_version": "face-models-v1", "face_models": MODELS}
    assert app.meta_record == ("manifest_version", "face_models", "versions")
    for other in (apps.WHISPER, apps.VISION, apps.DOCLING):
        assert not {p for p in _rel(other.fingerprint_files) if "face" in p}


@pytest.mark.parametrize("feature,gpu", sorted(GOLDEN))
def test_whisper_vision_and_docling_fingerprints_are_byte_identical(feature, gpu):
    binding = Binding(gpu_type=gpu, workers=1)
    assert fingerprint.expected_fingerprint(feature, {}, binding) == GOLDEN[(feature, gpu)]
    # A faces binding and section on the same account never move another app's deploy
    config = {"features": {feature: binding.model_dump(exclude_none=True), FEATURE: {"workers": 2}},
              "feature_settings": {FEATURE: {"memory_mb": 4096, "cold_start_seconds": 60, "scaledown_window": 30}}}
    assert fingerprint.expected_fingerprint(feature, config, binding) == GOLDEN[(feature, gpu)]
    assert fingerprint.expected_fingerprint(feature, pricing.control_config({}, FEATURE, 4096), binding) == \
        GOLDEN[(feature, gpu)]


def test_the_faces_deploy_spec_is_cpu_only_and_starts_at_fingerprint_version_2():
    spec = fingerprint.deploy_spec(FEATURE, {}, CPU)
    assert spec["app"] == "ingestify-faces" and spec["feature"] == FEATURE and spec["protocol"] == 1
    assert spec["capabilities"] == ["image-faces-v1"] and spec["fingerprint_version"] == 2
    assert spec["decorator"] == {"gpu": None, "cpu": 2.0, "memory_mib": 2048, "timeout": 420,
                                 "scaledown_window": 60, "max_containers": 1, "max_inputs": 1, "min_containers": 0}
    assert fingerprint.expected_fingerprint(FEATURE, {}, Binding(workers=4)) == spec["fingerprint"]
    assert fingerprint.expected_fingerprint(FEATURE, {}, Binding(workers=1, cpu=1)) != spec["fingerprint"]
    assert spec["fingerprint"] not in GOLDEN.values()


def test_a_manifest_change_moves_the_faces_fingerprint_only(monkeypatch):
    before = {f: fingerprint.expected_fingerprint(f, {}, CPU if f == FEATURE else T4) for f in apps.APPS}
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: real(self) + (b" " if self == faces_files.MANIFEST_FILE else b""))
    after = {f: fingerprint.expected_fingerprint(f, {}, CPU if f == FEATURE else T4) for f in apps.APPS}
    assert after[FEATURE] != before[FEATURE]
    assert {f: v for f, v in after.items() if f != FEATURE} == {f: v for f, v in before.items() if f != FEATURE}


# --- the image: worker-faces' runtimes, the local manifest's weights ------------------------


def _pins(path: Path) -> dict:
    pins = {}
    for line in path.read_text().splitlines():
        match = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s\\]+)", line.strip())
        if match:
            pins[match.group(1).lower()] = match.group(2)
    return pins


def test_the_lock_pins_worker_faces_runtimes_and_the_manifest_versions():
    lock = _pins(faces_files.LOCK_FILE)
    local = _pins(BACKEND / "requirements-faces.txt")
    for runtime in ("mediapipe", "onnxruntime"):
        assert lock[runtime] == local[runtime]
        assert {m["runtime_version"] for m in manifest()["models"] if m["runtime"] == runtime} == {lock[runtime]}
    # cv2 is opencv-contrib-python's in worker-faces (mediapipe's dependency wins the cv2 package);
    # one cv2 wheel only, so a --no-deps install has one owner of cv2/
    assert lock["opencv-contrib-python"] == "5.1.0.95" and "opencv-python-headless" not in lock
    assert lock["numpy"] == "2.2.6" and lock["pillow"] == "11.3.0"
    assert "torch" not in lock and "--index-url" not in faces_files.LOCK_FILE.read_text()
    assert _pins(faces_files.REQUIREMENTS_IN).items() <= lock.items()


def test_verify_accepts_the_pinned_blobs_and_runtimes_only(tmp_path):
    blobs = {m["filename"]: f"weights of {m['model_id']}".encode() for m in manifest()["models"]}
    pinned = {"models": [dict(m, sha256=hashlib.sha256(blobs[m["filename"]]).hexdigest())
                         for m in manifest()["models"]], "manifest_version": "face-models-v1"}
    for name, blob in blobs.items():
        (tmp_path / name).write_bytes(blob)
    versions = {"mediapipe": "1.1.0", "onnxruntime": "1.30.0"}
    assert faces_weights.verify(str(tmp_path), pinned, versions) == faces_core.models_info(pinned)
    with pytest.raises(faces_weights.WeightsError, match="onnxruntime 1.32.0 is installed, the manifest pins 1.30.0"):
        faces_weights.verify(str(tmp_path), pinned, {**versions, "onnxruntime": "1.32.0"})
    (tmp_path / "expression.onnx").write_bytes(b"another blob")
    with pytest.raises(faces_weights.WeightsError, match="expression.onnx is not the pinned blob"):
        faces_weights.verify(str(tmp_path), pinned, versions)
    (tmp_path / "detector.tflite").unlink()
    with pytest.raises(faces_weights.WeightsError, match="detector.tflite is missing"):
        faces_weights.verify(str(tmp_path), pinned, versions)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_the_bake_downloads_the_pinned_urls_and_refuses_another_blob(tmp_path, monkeypatch):
    blobs = {m["source_url"]: f"weights of {m['model_id']}".encode() for m in manifest()["models"]}
    pinned = {"manifest_version": "face-models-v1",
              "models": [dict(m, sha256=hashlib.sha256(blobs[m["source_url"]]).hexdigest())
                         for m in manifest()["models"]]}
    asked = []
    opener = lambda url, timeout: asked.append(url) or _Response(blobs[url])  # noqa: E731
    monkeypatch.setattr(faces_weights, "check_runtimes", lambda manifest, versions=None: None)
    monkeypatch.setattr(faces_weights, "smoke", lambda model_dir, manifest: {"face_detection": 0})
    models = faces_weights.bake(str(tmp_path / "faces"), pinned, opener)
    assert asked == [m["source_url"] for m in manifest()["models"]]
    assert sorted(p.name for p in (tmp_path / "faces").iterdir()) == sorted(m["filename"] for m in manifest()["models"])
    assert models == faces_core.models_info(pinned)
    blobs[pinned["models"][2]["source_url"]] = b"tampered"
    with pytest.raises(faces_weights.WeightsError, match="Checksum mismatch"):
        faces_weights.bake(str(tmp_path / "other"), pinned, opener)
    assert not [p for p in (tmp_path / "other").iterdir() if p.name.startswith(".download-")]


def test_the_shipped_manifest_is_the_local_one():
    assert fp.MANIFEST_PATH == faces_files.MANIFEST_FILE
    assert fp.manifest() == manifest()
    from shared.config import Settings

    assert fp.MODEL_DIR == Settings.model_fields["face_model_cache_dir"].default == "/models/faces"


# --- the wire protocol --------------------------------------------------------------------------


def _request(**updates):
    raw = {"attempt_key": "k1", "media": PNG, "options": {"face_options": OPTIONS, "expected_models": MODELS},
           "deadline_unix": 1000.0}
    raw.update(updates)
    return fp.build_request(**raw)


def test_a_request_carries_one_png_the_face_options_and_the_model_list():
    request = _request()
    assert request["image"] == PNG and request["face_options"] == OPTIONS and request["expected_models"] == MODELS
    assert request["max_image_pixels"] == fp.DEFAULT_MAX_IMAGE_PIXELS and request["live"] is False
    parsed = fp.parse_request(request)
    # the run's deadline_seconds is not an analysis option: the call carries its own deadline
    assert "deadline_seconds" in OPTIONS and parsed["face_options"] == {
        k: v for k, v in OPTIONS.items() if k != "deadline_seconds"} == FaceOptions().effective()
    detection = FaceOptions(mode="detection").effective()
    assert fp.parse_request(_request(options={"face_options": detection, "expected_models": []}))[
        "face_options"] == detection


@pytest.mark.parametrize("updates,message", [
    ({"media": b"GIF89a" + b"\0" * 40}, "must be a PNG"),
    ({"media": b""}, "must be 1.."),
    ({"media": _png((300, 200)), "options": {"face_options": OPTIONS, "expected_models": MODELS,
                                             "max_image_pixels": 50_000}}, "more than 50000 pixels"),
    ({"suffix": ".jpg"}, "takes a PNG"),
    ({"live": True}, "no live output"),
    ({"options": {"face_options": {**OPTIONS, "extra": 1}, "expected_models": MODELS}}, "unexpected keys"),
    ({"options": {"face_options": {**OPTIONS, "max_faces": 11}, "expected_models": MODELS}}, "out of range"),
    ({"options": {"face_options": {**OPTIONS, "min_expression_score": float("nan")}, "expected_models": MODELS}},
     "out of range"),
    ({"options": {"face_options": {**FaceOptions(mode="detection").effective(), "min_expression_score": .5},
                  "expected_models": []}}, "unexpected keys"),
    ({"options": {"face_options": OPTIONS, "expected_models": [{"x": float("inf")}]}}, "must be JSON"),
    ({"options": {"face_options": OPTIONS, "expected_models": MODELS * 3}}, "at most 8"),
    ({"max_media_bytes": 10}, "must be 1..10 bytes"),
])
def test_a_malformed_request_is_refused_before_the_spawn(updates, message):
    with pytest.raises(fp.ProtocolError, match=message):
        _request(**updates)


def test_a_request_of_another_protocol_is_refused_by_the_container():
    request = _request()
    with pytest.raises(fp.ProtocolError, match="redeploy"):
        fp.parse_request(dict(request, protocol=2))


def _face(n=1):
    return {"bbox": [1.0, 2.0, 20.0, 22.0], "detection_confidence": 0.9,
            "keypoints": [{"index": i, "x": 10.0, "y": 12.0, "x_normalized": 0.3, "y_normalized": 0.5}
                          for i in range(6)],
            "face_id": f"face-{n:03d}", "crop": [0, 0, 25, 24], "bbox_normalized": [0.03, 0.08, 0.6, 0.9],
            "other_noses": [[30.0, 12.0]]}


def _movements():
    return {"landmarks": [{"index": i, "x": 1.0, "y": 2.0, "x_normalized": .1, "y_normalized": .2, "z": -.01,
                           "z_unit": "crop_width_relative"} for i in range(478)],
            "landmark_count": 478, "blendshapes": [{"name": "mouthSmileLeft", "score": .75}]}


def _expression():
    labels = _entries()["face_expression_classification"]["labels"]
    return {"decision": "inconclusive", "label": None, "best_class": "Neutral", "score": .4,
            "scores": [{"label": label, "score": 1 / len(labels)} for label in labels],
            "score_kind": "softmax", "calibrated": False, "threshold": .5}


def _detection(faces=1, omitted=0):
    return {"faces": [_face(n + 1) for n in range(faces)], "detected_count": faces + omitted,
            "selected_count": faces, "omitted_count": omitted, "selection_limited": bool(omitted),
            "omission_reason": "max_faces" if omitted else None}


def _usage(**updates):
    return dict({"exec_started_unix": 1000.0, "exec_ended_unix": 1001.0, "exec_seconds": 1.0,
                 "cold_start_seconds": 0.0, "container_id": "ta-1", "gpu": None, "cpu": 2.0,
                 "model": "image-faces-v1", "compute_type": "float32", "fingerprint": "f" * 64, "images": 1,
                 "protocol": 1}, **updates)


def _ok(output, ms=7):
    return {"status": "succeeded", "reason_code": None, "output": output, "duration_ms": ms}


def _result(**updates):
    steps = [{"task": "face_movements", "face_id": "face-001", **_ok(_movements(), 24)},
             {"task": "face_expression_classification", "face_id": "face-001", "status": "failed",
              "reason_code": "face_association_ambiguous", "output": {}, "duration_ms": 1}]
    return dict({"width": 32, "height": 24, "detection": _ok(_detection(), 10), "steps": steps,
                 "models": MODELS}, **updates)


def test_a_replayed_output_serializes_exactly_as_the_local_one():
    """ints stay ints (a box clamped to the edge, a threshold of 1): stored JSON is byte-identical"""
    detection = _detection()
    detection["faces"][0]["bbox"] = [0, 2.5, 32, 24]
    detection["faces"][0]["keypoints"][0]["x"] = 3
    expression = dict(_expression(), threshold=1)
    result = _result(detection=_ok(detection), steps=[
        {"task": "face_movements", "face_id": "face-001", **_ok(_movements())},
        {"task": "face_expression_classification", "face_id": "face-001", **_ok(expression)}])
    parsed = fp.parse_response(fp.build_response(result, _usage()))[0]
    assert json.dumps(parsed["detection"]["output"]) == json.dumps(detection)
    assert json.dumps(parsed["steps"][1]["output"]) == json.dumps(expression)
    assert json.dumps(parsed["steps"][0]["output"]) == json.dumps(_movements())


def test_a_response_is_validated_and_unknown_keys_are_dropped():
    raw = fp.build_response(dict(_result(), secret="x"), dict(_usage(), extra="y"))
    raw["result"]["detection"]["output"]["faces"][0]["extra"] = "z"
    result, usage = fp.parse_response(raw)
    assert "secret" not in result and "extra" not in usage
    assert "extra" not in result["detection"]["output"]["faces"][0]
    assert result["detection"]["output"] == _detection()
    assert [s["step_id"] for s in result["steps"]] == ["face_movements-face-001",
                                                       "face_expression_classification-face-001"]
    assert result["steps"][0]["output"] == _movements() and result["steps"][1]["reason_code"] == \
        "face_association_ambiguous"
    assert usage["gpu"] is None and usage["cpu"] == 2.0 and usage["images"] == 1
    failed = fp.parse_response(fp.build_response(_result(
        detection={"status": "failed", "reason_code": "face_model_configuration_changed", "output": {},
                   "duration_ms": 0}, steps=[]), _usage()))[0]
    assert failed["detection"]["reason_code"] == "face_model_configuration_changed" and failed["steps"] == []


@pytest.mark.parametrize("result,usage,message", [
    ({"detection": {"status": "failed", "reason_code": "boom", "output": {}, "duration_ms": 0}, "steps": []}, {},
     "reason_code 'boom'"),
    ({"steps": [{"task": "face_movements", "face_id": "face-002", **_ok(_movements())}]}, {},
     "did not select"),
    ({"steps": [{"task": "face_movements", "face_id": "face-001", **_ok(_movements())}]}, {},
     "cover every selected face"),
    ({"steps": [{"task": "face_detection", "face_id": "face-001", **_ok({})}]}, {}, "step 0 task"),
    ({"detection": _ok(dict(_detection(), selected_count=2))}, {}, "selected_count"),
    ({"detection": _ok(dict(_detection(), faces=[dict(_face(), bbox=[1, 2, 3])]))}, {}, "bbox must be 4"),
    ({"detection": _ok(dict(_detection(), faces=[dict(_face(), detection_confidence=1.5)]))}, {}, "out of range"),
    ({"detection": _ok(dict(_detection(), faces=[dict(_face(), face_id="../x")]))}, {}, "face_id"),
    ({"steps": [{"task": "face_movements", "face_id": "face-001", **_ok(dict(_movements(), landmark_count=3))},
                {"task": "face_expression_classification", "face_id": "face-001", **_ok(_expression())}]}, {},
     "landmark_count"),
    ({"steps": [{"task": "face_movements", "face_id": "face-001", **_ok(_movements())},
                {"task": "face_expression_classification", "face_id": "face-001",
                 **_ok(dict(_expression(), calibrated=True))}]}, {}, "score kind"),
    ({}, {"gpu": "T4"}, "CPU only"),
    ({}, {"images": 2}, "out of range"),
    ({}, {"exec_ended_unix": 10.0}, "exec_ended before"),
])
def test_an_unexpected_response_is_refused(result, usage, message):
    with pytest.raises(fp.ProtocolError, match=message):
        fp.parse_response(fp.build_response(_result(**result), _usage(**usage)))


# --- the runner -----------------------------------------------------------------------------------


class _State(dict):
    def put(self, key, value, skip_if_exists=False):
        if skip_if_exists and key in self:
            return False
        self[key] = value
        return True


class _Engine:
    """Answers like FaceEngine.analyze; records the steps asked, in order"""

    def __init__(self, options, fail=None):
        self.options, self.fail, self.asked, self.closed = options, fail or {}, [], False

    def analyze(self, bitmap, item):
        assert bitmap.mode == "RGB" and bitmap.size == (32, 24)
        self.asked.append(item["step_id"])
        error = self.fail.get(item["task"])
        if error:
            raise error
        if item["task"] == "face_detection":
            return {"output": _detection(), "duration_ms": 10}
        return {"output": _movements() if item["task"] == "face_movements" else _expression(), "duration_ms": 20}

    def close(self):
        self.closed = True


def _handle(request=None, *, state=None, fail=None, models=MODELS, clock=None, built=None, engines=None):
    built = built if built is not None else []

    def factory(options):
        built.append(_Engine(options, fail))
        return built[-1]

    return faces_runner.handle(request or _request(), engines=engines or faces_runner.EngineCache(factory),
                               models=models, state=state if state is not None else _State(),
                               container_id="ta-1", call_id="fc-1", cold_start_seconds=3.0, cpu=2.0,
                               fingerprint="f" * 64, clock=clock or (lambda: 500.0))


def test_the_runner_answers_every_step_of_the_local_plan_in_order():
    built, state = [], _State()
    response = _handle(state=state, built=built)
    result, usage = fp.parse_response(response)
    (engine,) = built
    assert engine.options == FaceOptions().effective()
    assert engine.asked == ["face_detection", "face_movements-face-001", "face_expression_classification-face-001"]
    assert result["detection"]["output"] == _detection() and result["models"] == MODELS
    assert [s["status"] for s in result["steps"]] == ["succeeded", "succeeded"]
    assert (result["width"], result["height"]) == (32, 24)
    assert usage["cold_start_seconds"] == 3.0 and usage["gpu"] is None and usage["cpu"] == 2.0
    # LGPD: the only state an attempt leaves is who ran it
    assert state == {"attempt:k1": {"container_id": "ta-1", "call_id": "fc-1", "started_unix": 500.0}}


def test_detection_only_runs_no_dependent_step():
    built = []
    options = FaceOptions(mode="detection").effective()
    result = fp.parse_response(_handle(_request(options={"face_options": options, "expected_models": MODELS}),
                                       built=built))[0]
    assert built[0].asked == ["face_detection"] and result["steps"] == []


@pytest.mark.parametrize("error,code", [
    (faces_core.FaceFailure("face_landmarks_unavailable"), "face_landmarks_unavailable"),
    (RuntimeError("detail with private data"), "inference_failed"),
    (faces_core.FaceFailure("not_a_known_code"), "inference_failed"),
])
def test_a_failed_step_answers_the_local_code_and_the_plan_goes_on(error, code):
    built = []
    result = fp.parse_response(_handle(fail={"face_movements": error}, built=built))[0]
    movement, expression = result["steps"]
    assert (movement["status"], movement["reason_code"], movement["output"]) == ("failed", code, {})
    assert expression["status"] == "succeeded"
    assert "private" not in json.dumps(result)


def test_a_failed_detection_skips_the_dependent_steps():
    result = fp.parse_response(_handle(fail={"face_detection": faces_core.FaceFailure("inference_failed")}))[0]
    assert result["detection"]["status"] == "failed" and result["steps"] == []


def test_a_model_mismatch_fails_every_step_like_the_local_pipeline():
    built = []
    result = fp.parse_response(_handle(models=MODELS[:2], built=built))[0]
    assert built == []  # no model was loaded for a run recorded with other models
    assert result["detection"]["reason_code"] == "face_model_configuration_changed" and result["steps"] == []
    assert result["models"] == MODELS[:2]


def test_a_memory_error_fails_the_call():
    with pytest.raises(MemoryError):
        _handle(fail={"face_expression_classification": MemoryError()})


def test_a_second_spawn_of_the_same_attempt_refuses_to_run():
    state = _State({"attempt:k1": {"container_id": "ta-0", "call_id": "fc-0", "started_unix": 1.0}})
    with pytest.raises(RuntimeError, match="DUPLICATE_ATTEMPT"):
        _handle(state=state)
    state = _State({"attempt:k1": {"container_id": "ta-0", "call_id": "fc-1", "started_unix": 1.0}})
    _handle(state=state)  # the same call re-delivered runs


def test_the_runner_stops_at_the_deadline_or_on_cancel():
    with pytest.raises(faces_runner.Cancelled, match="before decoding"):
        _handle(clock=lambda: 2000.0)
    times = iter([500.0, 500.0, 500.0, 506.0, 506.0])
    state = _State({"cancel:k1": True})
    built = []
    with pytest.raises(faces_runner.Cancelled, match="face_movements-face-001"):
        _handle(state=state, clock=lambda: next(times), built=built)
    assert built[0].asked == ["face_detection"]


def test_the_engines_are_kept_per_face_options_set():
    built = []
    engines = faces_runner.EngineCache(lambda options: built.append(_Engine(options)) or built[-1], size=2)
    for threshold in (.5, .5, .6, .7):
        engines.get({**OPTIONS, "min_detection_confidence": threshold})
    assert len(built) == 3 and built[0].closed and not built[1].closed


def test_the_image_is_decoded_from_memory_with_its_pixel_count_checked_first(monkeypatch, tmp_path):
    opened = []
    real_open = Image.open
    monkeypatch.setattr(Image, "open", lambda *a, **kw: opened.append(a) or real_open(*a, **kw))
    with pytest.raises(faces_runner.ImageRejected, match="too many pixels"):
        faces_runner.decode(_png((300, 200)), 50_000)
    assert opened == []  # refused from the header, before decoding
    bitmap = faces_runner.decode(_png(mode="RGBA"), 1000)
    assert bitmap.mode == "RGB" and bitmap.size == (32, 24)
    forged = bytearray(PNG)
    forged[16:24] = (64).to_bytes(4, "big") + (64).to_bytes(4, "big")
    with pytest.raises(faces_runner.ImageRejected):
        faces_runner.decode(bytes(forged), 1_000_000)
    with pytest.raises(faces_runner.ImageRejected, match="not a decodable PNG"):
        faces_runner.decode(PNG[:40], 1_000_000)


def test_the_runner_writes_nothing_to_disk(monkeypatch, tmp_path):
    import builtins
    import tempfile

    monkeypatch.setattr(tempfile, "mkstemp", lambda *a, **k: pytest.fail("the runner wrote a temp file"))
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda *a, **k: pytest.fail("the runner made a temp dir"))
    real_open = builtins.open

    def guarded(path, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            pytest.fail(f"the runner opened {path} for writing")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded)
    _handle()


def test_the_runner_matches_the_local_engine_on_the_native_pass(native, tmp_path):
    """The container's answers, replayed through the protocol, are what FaceEngine gives locally"""
    from tests.test_faces_core import _Landmarker

    bitmap = _bitmap()
    buffer = io.BytesIO()
    bitmap.save(buffer, format="PNG")
    options = FaceRequestOptions(max_faces=2).effective()

    def engine(options):
        made = faces_core.FaceEngine(tmp_path, _entries(), options)
        made.landmarker = _Landmarker({})
        original = made.movements

        def movements(bitmap, face):
            made.landmarker.nose = (face["keypoints"][2]["x"], face["keypoints"][2]["y"])
            made.landmarker.crop = face["crop"]
            return original(bitmap, face)

        made.movements = movements
        return made

    request = fp.build_request(attempt_key="k1", media=buffer.getvalue(), deadline_unix=1000.0,
                               options={"face_options": options, "expected_models": MODELS})
    remote_result = fp.parse_response(faces_runner.handle(
        request, engines=faces_runner.EngineCache(engine), models=MODELS, state=None, container_id="ta-1",
        call_id="fc-1", cold_start_seconds=0, cpu=2.0, fingerprint="f" * 64, clock=lambda: 500.0))[0]
    local = engine(options)
    detection = local.analyze(bitmap, faces_core.facial_step("face_detection"))
    assert remote_result["detection"]["output"] == detection["output"]
    planned = [s for s in faces_core.dependent_steps({"status": "succeeded", **detection}, options)]
    assert [s["step_id"] for s in remote_result["steps"]] == [s["step_id"] for s in planned]
    for step, answer in zip(planned, remote_result["steps"]):
        assert answer["output"] == local.analyze(bitmap, step)["output"]


# --- the shipped files are enough --------------------------------------------------------------


def _run_shipped(tmp_path, script):
    """Import the faces app in a fresh interpreter from the shipped files only, with a fake `modal`"""
    root = tmp_path / "root"
    for path in faces_files.SOURCE_FILES + [faces_files.REQUIREMENTS_IN, faces_files.LOCK_FILE]:
        target = root / path.relative_to(BACKEND)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    (root / "modal.py").write_text(FAKE_MODAL)
    spec = fingerprint.deploy_spec(FEATURE, {}, CPU)
    preamble = "import json, sys, types\nimport modal\n"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(root),
           files.DEPLOY_ENV: json.dumps(spec, sort_keys=True)}
    done = subprocess.run([sys.executable, "-c", preamble + textwrap.dedent(script)], cwd=str(root), env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_app_imports_from_its_shipped_files_alone(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines.modal_apps import faces_app, faces_weights
        faces_weights.verify = lambda model_dir, manifest=None, versions=None: [{"model_id": "m"}]
        faces_weights.installed_versions = lambda names=None: {"mediapipe": "1.1.0"}
        print(json.dumps({"app": faces_app.app.name,
                          "functions": {n: {k: v for k, v in o.items() if k != "image"}
                                        for n, o in faces_app.app.functions.items()},
                          "classes": [[n, {k: v for k, v in o.items() if k != "image"}]
                                      for n, o in faces_app.app.classes],
                          "meta": faces_app.meta(), "steps": modal.IMAGE.steps,
                          "requirements": modal.IMAGE.requirements, "python": modal.IMAGE.python,
                          "envs": modal.IMAGE.envs,
                          "modules": sorted(m for m in sys.modules if m.split(".")[0] in
                                            ("shared", "api", "mediapipe", "onnxruntime", "cv2", "numpy", "PIL"))
                                     + sorted(m for m in sys.modules if m.endswith((".apps", ".protocol", ".image",
                                              ".runner", "whisper_app", "vision_app", "docling_app",
                                              "florence_core", "docling_pipeline_core")))}))
    """)
    spec = fingerprint.deploy_spec(FEATURE, {}, CPU)
    assert out["app"] == "ingestify-faces" and out["modules"] == []  # the runtimes load lazily
    assert out["meta"] == {"app": "ingestify-faces", "protocol": 1, "fingerprint": spec["fingerprint"],
                           "decorator": spec["decorator"], "model": "image-faces-v1",
                           "capabilities": ["image-faces-v1"], "manifest_version": "face-models-v1",
                           "face_models": [{"model_id": "m"}], "versions": {"mediapipe": "1.1.0"}}
    assert out["functions"]["meta"]["min_containers"] == 0 and "gpu" not in out["functions"]["meta"]
    assert out["classes"] == [["FacesRunner", {"gpu": None, "cpu": 2.0, "memory": 2048, "timeout": 420,
                                               "scaledown_window": 60, "max_containers": 1, "min_containers": 0,
                                               "retries": 0}]]
    assert out["python"] == "3.13"
    assert out["requirements"] == [[str(Path(tmp_path / "root" / "workers/engines/modal_apps/"
                                              "requirements-faces-modal.lock")), "--require-hashes --no-deps"]]
    bake = [f"/root/{p}" for p in _rel(faces_files.BAKE_FILES)]
    later = [f"/root/{p}" for p in FACES_SOURCES if f"/root/{p}" not in bake] + [
        "/root/workers/engines/modal_apps/requirements-faces-modal.in",
        "/root/workers/engines/modal_apps/requirements-faces-modal.lock"]
    # apt, the hashed lock, the bake's files (the manifest among them), the bake, then the sources last
    assert out["steps"] == ([["apt", ["libgl1", "libegl1", "libgles2", "libglib2.0-0"]], ["pip"]]
                            + [["copy", p] for p in bake]
                            + [["env", ["OMP_NUM_THREADS", "PYTHONPATH"]],
                               ["run", ["python -m workers.engines.modal_apps.faces_weights bake"]],
                               ["env", [files.DEPLOY_ENV]]]
                            + [["mount", p] for p in later])
    assert "/root/shared/face_models.json" in bake
    assert json.loads(out["envs"][-1][files.DEPLOY_ENV]) == spec


def test_the_container_verifies_warms_up_and_probes(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines.modal_apps import faces_app, faces_weights
        calls = []
        faces_weights.verify = lambda model_dir, manifest=None, versions=None: calls.append(["verify", model_dir]) or ["m"]
        faces_weights.smoke = lambda model_dir, manifest=None: calls.append(["smoke", model_dir]) or {
            "face_detection": 0, "face_movements": "face_landmarks_unavailable", "face_expression_classification": 8}
        runner = faces_app.FacesRunner()
        runner.load()
        import time
        time.sleep = lambda seconds: None
        probe = runner.control_probe()
        print(json.dumps({"calls": calls, "models": runner.models, "probe": probe,
                          "state": runner.state, "first": runner.first_input}))
    """)
    assert out["calls"] == [["verify", "/models/faces"], ["smoke", "/models/faces"], ["smoke", "/models/faces"]]
    assert out["models"] == ["m"] and out["first"] is True
    assert out["probe"]["ready"] is True and out["probe"]["fingerprint"] == \
        fingerprint.deploy_spec(FEATURE, {}, CPU)["fingerprint"]
    assert out["state"] == {"name": "ingestify-faces-state"}


# --- pricing, capacity, the adapter and deploy ---------------------------------------------------


def test_faces_is_priced_per_image_on_a_cpu_container():
    spec = pricing.spec_for(FEATURE)
    assert pricing.UNITS[FEATURE] == "images" and spec.sectioned and spec.cpu_only
    assert (spec.default_unit_seconds, spec.default_max_unit_seconds, spec.default_max_units,
            spec.default_cold_start_seconds, spec.min_memory_gib) == (5.0, 120.0, 1, 30.0, 2.0)
    price = pricing.prices({"prices": {"gpu_usd_per_s": 0.001}}, CPU, FEATURE)
    assert price["gpu_usd_per_s"] == "0" and price["gpu_type"] is None and price["cpu"] == 2.0
    rate = pricing.rate_usd_per_s({}, CPU, FEATURE)
    assert rate == Decimal(2) * pricing.MODAL_CPU_USD_PER_CORE_S + Decimal(2) * pricing.MODAL_MEM_USD_PER_GIB_S
    assert pricing.hold_usd({}, CPU, 1, feature=FEATURE) == pricing.round_up(
        Decimal(5 + 15 + 30) * rate * Decimal("1.2"))
    with pytest.raises(ValueError, match="2 images exceed max_images of the faces function"):
        pricing.hold_usd({}, CPU, 2, feature=FEATURE)
    with pytest.raises(ValueError, match="feature_settings.faces.max_images must be a number in \\[1, 1\\]"):
        pricing.validate_feature_settings({"feature_settings": {FEATURE: {"max_images": 2}}})
    with pytest.raises(ValueError, match="at least 2048 MiB"):
        pricing.memory_gib({"feature_settings": {FEATURE: {"memory_mb": 1024}}}, CPU, FEATURE)
    assert pricing.function_timeout({}, FEATURE) == 420


def test_a_faces_binding_is_cpu_only_and_waits_for_the_engine_feature(faces_feature):
    assert FEATURE in capacity.ADAPTER_FEATURES["modal"]
    validate_engine_config("modal", {"account_max_gpus": 1, "features": {
        "vision": T4.model_dump(exclude_none=True), FEATURE: {"workers": 4}}})
    with pytest.raises(CapacityError, match="faces runs on CPU only"):
        validate_engine_config("modal", {"features": {FEATURE: T4.model_dump(exclude_none=True)}})


def test_faces_is_an_engine_feature_and_a_cpu_binding_validates_on_both_adapters():
    """FC3: faces is an engine feature (VRAM 0, worker-faces, FACES_QUEUE); its bindings name no GPU"""
    assert features.get_feature(FEATURE) is features.FACES
    assert features.default_vram_gb(FEATURE) == 0.0
    validate_engine_config("modal", {"features": {FEATURE: {"workers": 1}}})
    validate_engine_config("local", {"features": {FEATURE: {"workers": 2}}})
    with pytest.raises(CapacityError, match="faces runs on CPU only"):
        validate_engine_config("local", {"gpus": [{"ref": "gpu0", "vram_gb": 16}],
                                         "features": {FEATURE: {"workers": 1, "gpu_ref": "gpu0"}}})


def test_the_adapter_runs_an_image_on_the_faces_app():
    response = fp.build_response(_result(), _usage(exec_started_unix=1000.0, exec_ended_unix=1001.0,
                                                   cold_start_seconds=25.0))
    fake = _FakeModal(response)
    adapter = remote.for_feature(ModalAdapter({"slug": "modal_1", "config": {}}, {"token_id": "t", "token_secret": "s"},
                                              modal_module=fake, clock=lambda: 990.0), FEATURE)
    ctx = ExecutionContext(usage_id=1, attempt_key="k1", record_call_id=lambda *a: None, heartbeat=lambda: True)
    result = adapter.execute(media=PNG, suffix=".png", options={"face_options": OPTIONS, "expected_models": MODELS},
                             ctx=ctx, budget_seconds=60, max_media_bytes=fp.MAX_MEDIA_BYTES)
    assert fake.names == [("cls", "ingestify-faces", "FacesRunner")]
    assert fake.requests[0]["image"] == PNG and fake.requests[0]["deadline_unix"] == 1050.0
    assert result.output["device"] == "modal:cpu" and result.output["detection"]["output"] == _detection()
    assert result.usage.units == {"images": 1, "gpu": None, "cpu": 2.0, "model": "image-faces-v1",
                                  "compute_type": "float32", "fingerprint": "f" * 64}
    assert result.usage.cold_start_seconds == 10.0  # capped at spawn -> start


@pytest.fixture
def deploy_world(monkeypatch, faces_feature):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from shared.database import Base
    from shared.models import Engine

    sql = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(sql)
    Session = sessionmaker(bind=sql)
    monkeypatch.setattr(get_settings(), "engine_access_enabled", False)
    with Session() as db:
        db.add(Engine(id="e1", slug="modal_1", display_name="Modal 1", adapter_type="modal", status="paused",
                      config={"features": {FEATURE: CPU.model_dump(exclude_none=True)}}, deployments={}))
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

    return SimpleNamespace(Session=Session, fake=fake, runs=runs, run=run)


def _meta(spec, **updates):
    return dict({"fingerprint": spec["fingerprint"], "protocol": 1, "capabilities": ["image-faces-v1"],
                 "manifest_version": "face-models-v1", "face_models": MODELS,
                 "versions": {"mediapipe": "1.1.0", "onnxruntime": "1.30.0"}}, **updates)


def test_deploying_faces_builds_verifies_and_records_the_model_list(deploy_world):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    w.fake.meta = _meta(fingerprint.deploy_spec(FEATURE, {}, CPU))
    entry = modal_deploy.deploy("modal_1", FEATURE, session_factory=w.Session, run=w.run, out=lambda line: None)
    (command, env), = w.runs
    assert command[1:] == ["-m", "modal", "deploy", "--name", "ingestify-faces", "-m",
                           "workers.engines.modal_apps.faces_app"]
    assert json.loads(env[files.DEPLOY_ENV])["decorator"]["gpu"] is None
    assert ("function", "ingestify-faces", "meta") in w.fake.names
    assert entry["face_models"] == MODELS and entry["manifest_version"] == "face-models-v1"
    assert entry["versions"]["onnxruntime"] == "1.30.0" and entry["binding"] == {"workers": 1,
                                                                                  "executions_per_worker": 1}
    with w.Session() as db:
        assert db.get(Engine, "e1").deployments[FEATURE]["face_models"] == MODELS


def test_a_deploy_serving_other_face_models_is_not_recorded(deploy_world):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    w.fake.meta = _meta(fingerprint.deploy_spec(FEATURE, {}, CPU), face_models=MODELS[:2])
    with pytest.raises(modal_deploy.DeployError, match="serves face_models .* not recorded"):
        modal_deploy.deploy("modal_1", FEATURE, session_factory=w.Session, run=w.run, out=lambda line: None)
    with w.Session() as db:
        assert FEATURE not in (db.get(Engine, "e1").deployments or {})


def test_the_lock_command_compiles_the_faces_lock_from_pypi(monkeypatch):
    import importlib.util as iu

    spec = iu.spec_from_file_location("engines_cli", BACKEND.parent / "scripts" / "engines.py")
    cli = iu.module_from_spec(spec)
    monkeypatch.setattr(sys, "argv", ["engines.py"])
    spec.loader.exec_module(cli)
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, env=None: commands.append(command) or
                        SimpleNamespace(returncode=0))
    assert cli._remote(SimpleNamespace(command="modal-lock", feature=FEATURE)) == 0
    (command,) = commands
    assert command[3] == str(faces_files.REQUIREMENTS_IN) and command[-1] == str(faces_files.LOCK_FILE)
    assert "--generate-hashes" in command and "--emit-index-url" not in command


# --- engine control, the catalog and the seed ----------------------------------------------------


def test_the_catalog_approves_faces_modal_only_where_face_analysis_is_enabled(monkeypatch):
    """FC3 made faces an engine feature: the boot seed plans the CPU profile only with FACE_ANALYSIS_ENABLED"""
    from shared.access import seed
    from shared.engine_control import catalog

    monkeypatch.setattr(seed, "installation_environment", lambda: "production")
    monkeypatch.setattr(seed, "_provider_settings", lambda db, adapter, report, key, feature: {})
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", False)
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("faces-modal", "modal", FEATURE)
    skipped = []
    plans = seed.catalog_plans(None, SimpleNamespace(skip=lambda key, code: skipped.append((key, code))))
    assert ("catalog:faces-modal:modal", "MODEL_NOT_APPROVED") in skipped
    assert "catalog:faces-modal:modal" not in {p["key"] for p in plans}
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    plans = seed.catalog_plans(None, SimpleNamespace(skip=lambda key, code: None))
    assert "catalog:faces-modal:modal" in {p["key"] for p in plans}


def test_the_modal_descriptor_catalog_and_seed_offer_faces_on_cpu(monkeypatch, faces_feature):
    from shared.access import seed
    from shared.engine_control import catalog, registry
    from workers.engine_control.modal import ModalControlAdapter

    assert registry.descriptor("modal")["features"] == ["transcription", "vision", "document_conversion", FEATURE]
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", False)
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("faces-modal", "modal", FEATURE)
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    profile = catalog.get("faces-modal", "modal", FEATURE)
    assert (profile["model"], profile["revision"], profile["device"], profile["footprint_gb"]) == (
        "image-faces-v1", "face-models-v1", "cpu", 0.0)
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("faces-modal", "local", FEATURE)
    assert FEATURE not in seed.MODAL_FEATURE_GPU and pricing.is_cpu_only(FEATURE)
    engine = SimpleNamespace(id="e1", config={"control_identity": "ws-1"})
    assert ModalControlAdapter().resource_keys(engine, FEATURE, {}) == ["modal:ws-1:main:ingestify-faces"]


def test_the_seed_gives_a_cpu_only_catalog_binding_no_gpu(monkeypatch, faces_feature):
    from shared.access import seed

    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    monkeypatch.setattr(seed, "installation_environment", lambda: "production")
    monkeypatch.setattr(seed, "_provider_settings", lambda db, adapter, report, key, feature: {})
    report = SimpleNamespace(skip=lambda key, code: None)
    plans = {p["key"]: p for p in seed.catalog_plans(None, report)}
    faces_plan = plans["catalog:faces-modal:modal"]
    docling_plan = plans["catalog:docling-modal:modal"]
    assert "gpu_type" not in faces_plan["settings"]["binding"]
    assert docling_plan["settings"]["binding"]["gpu_type"] == "T4"


def test_the_seeded_faces_settings_pass_the_modal_driver_validation(monkeypatch, faces_feature):
    from shared.access import seed
    from workers.engine_control.modal import ModalControlAdapter

    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    raw = seed._runtime({"workers": 1, "executions_per_worker": 1}, "faces-modal", {})
    engine = SimpleNamespace(id="e1", adapter_type="modal", config={"control_identity": "ws-1"})
    checked = ModalControlAdapter().validate(engine, FEATURE, raw, None)
    assert checked["binding"] == {"workers": 1, "executions_per_worker": 1}
    assert checked["model"]["id"] == "faces-modal"
    with pytest.raises(CapacityError, match="faces runs on CPU only"):
        ModalControlAdapter().validate(engine, FEATURE, dict(raw, binding={"workers": 1, "gpu_type": "T4"}), None)


# --- engine control's test checks the operation's app (it always checked Whisper's) --------------


class _Probe:
    def __init__(self, feature="transcription"):
        self.feature, self.app = feature, apps.app_for(feature)

    def for_feature(self, feature):
        return _Probe(feature)

    def test_connection(self):
        from workers.engines.base import HealthReport

        return HealthReport(True, None, f"checked {self.app.app_name}", deployed=True,
                            deployed_fingerprint=self.feature)


@pytest.mark.parametrize("feature,app", [(None, "ingestify-whisper"), ("document_conversion", "ingestify-docling"),
                                         (FEATURE, "ingestify-faces"), ("live-transcription", "ingestify-whisper")])
def test_the_connection_test_checks_the_requested_features_app(deploy_world, monkeypatch, feature, app):
    from shared.models import Engine
    from workers.engines import remote_tasks

    monkeypatch.setattr(remote, "adapter_factory", lambda engine, credentials: _Probe())
    result = remote_tasks.test_engine_now("e1", session_factory=deploy_world.Session, feature=feature)
    assert result["ok"] and result["detail"] == f"checked {app}"
    with deploy_world.Session() as db:
        assert db.get(Engine, "e1").config["last_test"]["detail"] == f"checked {app}"


def test_the_control_test_operation_passes_its_feature(deploy_world, monkeypatch):
    from workers.engine_control.modal import ModalControlAdapter
    from workers.engines import remote_tasks

    seen = []

    def connection(engine_id, **kwargs):
        seen.append(kwargs.get("feature"))
        return {"ok": False, "code": "NOT_DEPLOYED"}

    monkeypatch.setattr(remote_tasks, "test_engine_now", connection)
    ctx = SimpleNamespace(Session=deploy_world.Session, op_id="op", generation=1, admit_effect=lambda step: None)
    with pytest.raises(RuntimeError, match="NOT_DEPLOYED"):
        ModalControlAdapter().apply({"type": "test", "feature": "document_conversion", "engine_id": "e1"}, ctx)
    assert seen == ["document_conversion"]


def test_the_modal_connection_test_names_the_app_it_checked():
    class _Dict:
        @staticmethod
        def from_name(name, **kwargs):
            return SimpleNamespace(hydrate=lambda client=None: {"deployment": {"fingerprint": "abc"}})

    class _Function:
        @staticmethod
        def from_name(app, name, **kwargs):
            return SimpleNamespace(hydrate=lambda client=None: None)

    fake = SimpleNamespace(Client=SimpleNamespace(from_credentials=lambda a, b: "client"), Dict=_Dict,
                           Function=_Function)
    adapter = ModalAdapter({"slug": "modal_1", "config": {}}, {"token_id": "t", "token_secret": "s"},
                           modal_module=fake)
    assert adapter.for_feature(FEATURE).test_connection().detail == \
        "credentials and workspace ok; app ingestify-faces deployed"
    assert adapter.test_connection().detail == "credentials and workspace ok; app ingestify-whisper deployed"
