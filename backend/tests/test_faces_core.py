"""
faces_core: the face analysis pass shared by the local worker and the remote faces app (FC1).

    - the core imports only the standard library (it ships into a container with no shared/)
    - shared.face_analysis re-exports the planning helpers from the core: one source
    - model_info() is FaceModelInfo's dump, the value a run records in options['face_models']
    - the local FacePipeline is the core's FaceEngine: same outputs, same failures
    - with the native runtimes and weights present (worker-faces image), a real image gives
      identical results through FacePipeline and FaceEngine (skipped elsewhere)
"""

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from shared import face_analysis
from shared.face_analysis import FaceModelInfo, FaceOptions, FaceRequestOptions
from workers.engines import faces_core
from workers.vision import faces

BACKEND = Path(__file__).resolve().parents[1]


def test_the_core_imports_the_standard_library_only():
    code = ("import sys, workers.engines.faces_core as c; "
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
            "('shared', 'pydantic', 'numpy', 'cv2', 'mediapipe', 'onnxruntime', 'PIL', 'sqlalchemy', 'redis')); "
            "print(bad)")
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True,
                         env={**os.environ, "PYTHONPATH": str(BACKEND)}, check=True)
    assert out.stdout.strip() == "[]"


def test_shared_re_exports_the_cores_planning_helpers():
    for name in ("select_faces", "dependent_steps", "facial_step", "provider"):
        assert getattr(face_analysis, name) is getattr(faces_core, name)
    assert tuple(face_analysis.FACIAL_TASKS) == faces_core.FACE_OPERATIONS
    assert faces.FaceFailure is faces_core.FaceFailure


def test_model_info_is_the_recorded_face_model_info():
    manifest = face_analysis.manifest()
    for entry in manifest["models"]:
        assert faces_core.model_info(entry) == FaceModelInfo.model_validate(entry).model_dump()
    assert faces_core.models_info(manifest) == [FaceModelInfo.model_validate(e).model_dump()
                                                for e in manifest["models"]]
    assert faces_core.read_manifest(BACKEND / "shared" / "face_models.json") == manifest
    with pytest.raises(ValueError, match="no sha256"):
        faces_core.model_info({k: v for k, v in manifest["models"][0].items() if k != "sha256"})


def test_dependent_steps_plan_per_face_or_mark_why_not():
    options = FaceOptions().effective()
    face = {"face_id": "face-001"}
    planned = faces_core.dependent_steps({"status": "succeeded", "output": {"faces": [face]}}, options)
    assert [(s["task"], s["face_id"], s["provider"]) for s in planned] == [
        ("face_movements", "face-001", "mediapipe"), ("face_expression_classification", "face-001", "emotiefflib")]
    empty = faces_core.dependent_steps({"status": "succeeded", "output": {"faces": []}}, options)
    assert {(s["status"], s["reason_code"]) for s in empty} == {("not_applicable", "no_faces")}
    failed = faces_core.dependent_steps({"status": "failed", "output": {}}, options)
    assert {(s["status"], s["reason_code"]) for s in failed} == {("skipped", "dependency_failed")}
    assert faces_core.dependent_steps({"status": "succeeded", "output": {"faces": [face]}},
                                      FaceOptions(mode="detection").effective()) == []


# --- the native pass with deterministic fakes of mediapipe and onnxruntime -------------------


class _Point:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


def _detection(x, y, w, h, score, nose):
    box = types.SimpleNamespace(origin_x=x, origin_y=y, width=w, height=h)
    points = [_Point(0.1, 0.1), _Point(0.2, 0.1), _Point(*nose), _Point(0.3, 0.3), _Point(0.4, 0.4), _Point(0.5, 0.5)]
    return types.SimpleNamespace(bounding_box=box, categories=[types.SimpleNamespace(score=score)], keypoints=points)


class _Detector:
    created = []

    def __init__(self, options):
        self.options = options
        self.closed = False

    def detect(self, image):
        assert image.data.shape == (100, 200, 3)
        # one clear face, one below the threshold, one far away (its nose stays an "other nose")
        return types.SimpleNamespace(detections=[
            _detection(20, 10, 40, 40, 0.9, (0.2, 0.3)),
            _detection(120, 20, 30, 30, 0.8, (0.67, 0.35)),
            _detection(0, 0, 5, 5, 0.1, (0.01, 0.01)),
        ])

    def close(self):
        self.closed = True


class _Landmarker(_Detector):
    def detect(self, image):
        h, w = image.data.shape[:2]
        # the mesh's nose (index 1) lands on the detector's nose keypoint of the crop's face
        points = [_Point(0.5, 0.5, 0.01 * i) for i in range(478)]
        target = self.nose
        points[1] = _Point((target[0] - self.crop[0]) / w, (target[1] - self.crop[1]) / h)
        shapes = [types.SimpleNamespace(category_name=f"shape{i}", score=i / 100) for i in range(52)]
        return types.SimpleNamespace(face_landmarks=[points], face_blendshapes=[shapes])


class _Session:
    def __init__(self, path, sess_options=None, providers=None):
        self.path, self.providers = path, providers

    def get_inputs(self):
        return [types.SimpleNamespace(name="input")]

    def run(self, outputs, feeds):
        assert feeds["input"].shape == (1, 3, 224, 224) and feeds["input"].dtype == np.float32
        return [np.array([[0.1, 0.2, 0.3, 0.4, 3.0, 0.5, 0.6, 0.7]], dtype=np.float32)]


@pytest.fixture
def native(monkeypatch):
    mp = types.ModuleType("mediapipe")
    mp.ImageFormat = types.SimpleNamespace(SRGB="srgb")
    mp.Image = lambda image_format, data: types.SimpleNamespace(format=image_format, data=data)
    tasks = types.ModuleType("mediapipe.tasks")
    python = types.ModuleType("mediapipe.tasks.python")
    python.BaseOptions = lambda model_asset_path: {"model_asset_path": model_asset_path}
    vision = types.ModuleType("mediapipe.tasks.python.vision")
    vision.RunningMode = types.SimpleNamespace(IMAGE="image")
    vision.FaceDetectorOptions = lambda **kw: kw
    vision.FaceLandmarkerOptions = lambda **kw: kw
    vision.FaceDetector = types.SimpleNamespace(create_from_options=_Detector)
    vision.FaceLandmarker = types.SimpleNamespace(create_from_options=_Landmarker)
    python.vision = vision
    tasks.python = python
    mp.tasks = tasks
    ort = types.ModuleType("onnxruntime")
    ort.SessionOptions = lambda: types.SimpleNamespace()
    ort.InferenceSession = _Session
    for name, module in {"mediapipe": mp, "mediapipe.tasks": tasks, "mediapipe.tasks.python": python,
                         "mediapipe.tasks.python.vision": vision, "onnxruntime": ort}.items():
        monkeypatch.setitem(sys.modules, name, module)
    return mp


def _entries():
    return {m["operation"]: m for m in face_analysis.manifest()["models"]}


def _bitmap():
    data = (np.arange(100 * 200 * 3) % 251).astype("uint8").reshape(100, 200, 3)
    return Image.fromarray(data, "RGB")


def _run(engine, bitmap):
    detection = engine.analyze(bitmap, {"task": "face_detection", "input": {}})
    steps = faces_core.dependent_steps({"status": "succeeded", **detection}, engine.options)
    outputs = []
    for step in steps:
        face = step["input"]["face"]
        if step["task"] == "face_movements":
            engine.landmarker = engine.landmarker or _Landmarker({})
            engine.landmarker.nose = (face["keypoints"][2]["x"], face["keypoints"][2]["y"])
            engine.landmarker.crop = face["crop"]
        try:
            outputs.append((step["step_id"], engine.analyze(bitmap, step)["output"]))
        except faces_core.FaceFailure as exc:
            outputs.append((step["step_id"], exc.error_code))
    return detection["output"], outputs


def test_the_engine_runs_detection_movements_and_expression(native, tmp_path):
    options = FaceRequestOptions(max_faces=1).effective()
    engine = faces_core.FaceEngine(tmp_path, _entries(), options)
    detection, outputs = _run(engine, _bitmap())
    assert detection["detected_count"] == 2 and detection["selected_count"] == 1
    assert detection["selection_limited"] and detection["omission_reason"] == "max_faces"
    face = detection["faces"][0]
    assert face["face_id"] == "face-001" and face["bbox"] == [20.0, 10.0, 60.0, 50.0]
    assert face["crop"] == [10, 0, 70, 60]
    # the excluded candidates' noses stay, to reject ambiguous associations
    assert sorted(face["other_noses"]) == [[2.0, 1.0], [134.0, 35.0]]
    assert engine.detector.options["base_options"]["model_asset_path"] == str(tmp_path / "detector.tflite")
    (movement_id, movements), (expression_id, expression) = outputs
    assert movement_id == "face_movements-face-001" and movements["landmark_count"] == 478
    assert len(movements["blendshapes"]) == 52 and movements["landmarks"][0]["z_unit"] == "crop_width_relative"
    assert expression_id == "face_expression_classification-face-001"
    logits = np.array([0.1, 0.2, 0.3, 0.4, 3.0, 0.5, 0.6, 0.7], dtype=np.float32)
    softmax = np.exp(logits - logits.max()) / np.exp(logits - logits.max()).sum()
    assert expression["best_class"] == "Happiness" and expression["decision"] == "estimated"
    assert expression["score"] == pytest.approx(float(softmax.max()))
    assert [s["label"] for s in expression["scores"]] == _entries()["face_expression_classification"]["labels"]
    detector, landmarker = engine.detector, engine.landmarker
    engine.close()
    assert detector.closed and landmarker.closed and engine.classifier is None


def test_an_ambiguous_face_fails_its_steps_with_the_local_codes(native, tmp_path):
    options = FaceRequestOptions(max_faces=2).effective()
    engine = faces_core.FaceEngine(tmp_path, _entries(), options)
    bitmap = _bitmap()
    face = engine.detection(bitmap)["faces"][0]
    face = {**face, "other_noses": [[face["keypoints"][2]["x"], face["keypoints"][2]["y"]]]}
    with pytest.raises(faces_core.FaceFailure) as failure:
        engine.expression(bitmap, face)
    assert failure.value.error_code == "face_association_ambiguous"
    engine.landmarker = _Landmarker({})
    engine.landmarker.detect = lambda image: types.SimpleNamespace(face_landmarks=[], face_blendshapes=[])
    with pytest.raises(faces_core.FaceFailure, match="face_landmarks_unavailable"):
        engine.movements(bitmap, face)


def test_the_local_pipeline_is_the_cores_engine(native, tmp_path, monkeypatch):
    models = [FaceModelInfo.model_validate(e).model_dump() for e in face_analysis.manifest()["models"]]
    ready = {"enabled": True, "ready": True, "models": models,
             "stages": {op: {"ready": True, "reason": None} for op in faces_core.FACE_OPERATIONS}}
    monkeypatch.setattr(faces, "capabilities", lambda: ready)
    from shared.config import get_settings
    monkeypatch.setattr(get_settings(), "face_model_cache_dir", str(tmp_path))
    options = FaceRequestOptions(max_faces=2).effective()
    pipeline = faces.FacePipeline(options, models)
    assert isinstance(pipeline.engine, faces_core.FaceEngine) and pipeline.engine.root == tmp_path
    local = _run(pipeline.engine, _bitmap())
    remote = _run(faces_core.FaceEngine(tmp_path, _entries(), options), _bitmap())
    assert json.dumps(local, sort_keys=True) == json.dumps(remote, sort_keys=True)
    with pytest.raises(faces.FaceFailure, match="face_model_configuration_changed"):
        faces.FacePipeline(options, models[:1])
    monkeypatch.setattr(faces, "capabilities", lambda: {**ready, "stages": {
        **ready["stages"], "face_movements": {"ready": False, "reason": "weights_missing"}}})
    with pytest.raises(faces.FaceFailure, match="face_provider_unavailable"):
        faces.FacePipeline(options, models)
    faces.FacePipeline(FaceRequestOptions(mode="detection").effective(), models)  # detection needs only its stage


# --- real runtimes (worker-faces image with FACE_MODEL_CACHE_DIR mounted) --------------------


def test_real_runtimes_give_identical_results_locally_and_through_the_core(monkeypatch):
    pytest.importorskip("mediapipe")
    pytest.importorskip("onnxruntime")
    root = Path(os.environ.get("FACE_MODEL_CACHE_DIR", "/models/faces"))
    fixture = os.environ.get("FACE_FIXTURE_IMAGE")
    if not fixture or not all((root / m["filename"]).is_file() for m in face_analysis.manifest()["models"]):
        pytest.skip("needs FACE_FIXTURE_IMAGE and the pinned face weights")
    from shared.config import get_settings
    monkeypatch.setattr(get_settings(), "face_analysis_enabled", True)
    monkeypatch.setattr(get_settings(), "face_model_cache_dir", str(root))
    faces.runtime_usable.cache_clear()
    available = faces.capabilities()
    assert available["ready"], available
    options = FaceRequestOptions().effective()
    with Image.open(fixture) as opened:
        bitmap = opened.convert("RGB")

    def run(analyzer):
        detection = analyzer.analyze(bitmap, {"task": "face_detection", "input": {}})
        results = [detection["output"]]
        for step in faces_core.dependent_steps({"status": "succeeded", **detection}, options):
            if step["status"] != "pending":
                continue
            try:
                results.append(analyzer.analyze(bitmap, step)["output"])
            except faces_core.FaceFailure as exc:
                results.append(exc.error_code)
        analyzer.close()
        return results

    local = run(faces.FacePipeline(options, available["models"]))
    core = run(faces_core.FaceEngine(root, _entries(), options))
    assert local[0]["detected_count"] >= 1
    assert json.dumps(local, sort_keys=True) == json.dumps(core, sort_keys=True)
