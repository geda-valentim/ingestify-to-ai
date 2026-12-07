"""
The wire contract between worker-remote and the deployed Modal faces app,
ingestify-faces (faces-remote, FC2). It mirrors vision_protocol.py:

    - plain dicts of primitives, validated on both sides with hard size limits;
      the worker never trusts the container's output beyond what is checked here
    - the container writes `attempt:{attempt_key}` into the account's state Dict
      (put-if-absent) before it starts, so a second spawn of the same attempt
      refuses to run, and the container is known even when the call dies. That
      entry holds {container_id, call_id, started_unix} and nothing else: no image
      bytes, no face data, ever (LGPD mitigation of faces-remote)
    - the worker sets `cancel:{attempt_key}`; the container checks it, and the
      request's deadline, between steps

One call carries ONE image: the normalized bitmap the local worker would analyse
(EXIF-transposed RGB), as a PNG. The container runs the whole plan of
image-faces-v1 on it - detection, then per selected face movements and
expression (mode=expressions) - with faces_core, the local worker's own pass,
and answers every step: its output, or the reason code the local worker would
have recorded (faces_core.REASON_CODES), with its duration. A failed step never
fails the call. The worker replays those answers through its own step loop.

`expected_models` is the model list the run recorded (options['face_models']);
when it differs from what the container loaded, every step fails with
face_model_configuration_changed, as FacePipeline does locally.

Both sides import this file, so it depends on the standard library and faces_core
(itself standard library only at import).
"""

import json
import math
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from workers.engines import faces_core

PROTOCOL_VERSION = 1

APP_NAME = "ingestify-faces"
CLS_NAME = "FacesRunner"
METHOD = "run"
META_FUNCTION = "meta"
STATE_DICT = "ingestify-faces-state"
DEPLOYMENT_KEY = "deployment"

PROFILE = "image-faces-v1"
MODEL_NAME = PROFILE  # what usage reports as the model: the profile's pinned manifest
COMPUTE_TYPE = "float32"  # MediaPipe and ONNX Runtime on the CPU, as the local worker-faces
# The manifest the local worker reads (shared/face_models.json), shipped as data next to the code:
# /root/shared/face_models.json in the container, backend/shared/face_models.json here
MANIFEST_PATH = Path(__file__).resolve().parents[3] / "shared" / "face_models.json"
# Where the image bakes the weights (the local worker's FACE_MODEL_CACHE_DIR default)
MODEL_DIR = "/models/faces"

# Limits. Pricing (feature_settings.faces.max_images = 1) keeps one image per call.
MAX_IMAGE_BYTES = 192 * 1024 * 1024  # a 50 MP PNG fits; a larger one is refused before the spawn
MAX_MEDIA_BYTES = MAX_IMAGE_BYTES
DEFAULT_MAX_IMAGE_PIXELS = 50_000_000  # the local VISION_MAX_IMAGE_PIXELS default
MAX_IMAGE_PIXELS = 200_000_000
MAX_FACES = 10  # FaceOptions.max_faces bound
MAX_DETECTIONS = 1000  # raw detector candidates (other_noses keeps them all)
MAX_KEYPOINTS = 16
MAX_LANDMARKS = 1000
MAX_BLENDSHAPES = 128
MAX_LABELS = 32
MAX_MODELS = 8
MAX_MODELS_JSON = 64 * 1024
MAX_ID_CHARS = 128
MAX_TEXT_CHARS = 256
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

STEP_TASKS = faces_core.DEPENDENT_OPERATIONS
REASON_CODES = faces_core.REASON_CODES

# The face options of image-faces-v1, as FaceOptions.effective() gives them
_THRESHOLDS = ("min_detection_confidence", "min_suppression_threshold")
_EXPRESSION_THRESHOLDS = ("min_face_presence_confidence", "min_expression_score")

# Same prefix as protocol.py: classify_error() matches it in the provider's error text
DUPLICATE_PREFIX = "DUPLICATE_ATTEMPT:"


class ProtocolError(ValueError):
    """A message that does not follow the contract (wrong version, shape or size)"""


def attempt_entry(attempt_key: str) -> str:
    return f"attempt:{attempt_key}"


def cancel_entry(attempt_key: str) -> str:
    return f"cancel:{attempt_key}"


def manifest() -> Dict[str, Any]:
    return faces_core.read_manifest(MANIFEST_PATH)


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ProtocolError(message)


def _number(value, name: str, low: float = -10 ** 9, high: float = 10 ** 9) -> float:
    """The value itself, checked: an int stays an int, so a replayed output serializes as the local one"""
    _check(isinstance(value, (int, float)) and not isinstance(value, bool), f"{name} must be a number")
    _check(math.isfinite(float(value)) and low <= float(value) <= high, f"{name} out of range")
    return value


def _integer(value, name: str, low: int = 0, high: int = 10 ** 9) -> int:
    _check(isinstance(value, int) and not isinstance(value, bool), f"{name} must be an integer")
    _check(low <= value <= high, f"{name} out of range")
    return value


def _text(value, name: str, limit: int = MAX_TEXT_CHARS, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    _check(isinstance(value, str), f"{name} must be a string")
    _check(len(value) <= limit, f"{name} is longer than {limit} characters")
    return value


def _list(value, name: str, limit: int) -> list:
    _check(isinstance(value, list) and len(value) <= limit, f"{name} must be a list of at most {limit}")
    return value


# --- request: worker -> container -------------------------------------------------------


def clean_face_options(raw: Any) -> Dict[str, Any]:
    """
    FaceOptions.effective() of the run, exactly: mode, max_faces and the mode's thresholds.
    The run's options also carry deadline_seconds (FaceRequestOptions); the call has its
    own deadline, so that key is accepted and dropped.
    """
    _check(isinstance(raw, dict), "face_options must be a dict")
    mode = raw.get("mode")
    _check(mode in ("detection", "expressions"), "face_options.mode must be detection or expressions")
    names = _THRESHOLDS + (_EXPRESSION_THRESHOLDS if mode == "expressions" else ())
    _check(set(raw) - {"deadline_seconds"} == {"mode", "max_faces", *names},
           "face_options has missing or unexpected keys")
    clean = {"mode": mode, "max_faces": _integer(raw["max_faces"], "face_options.max_faces", 1, MAX_FACES)}
    for name in names:
        clean[name] = _number(raw[name], f"face_options.{name}", 0, 1)
    return clean


def clean_models(raw: Any, name: str = "expected_models") -> List[Dict[str, Any]]:
    """A model list (FaceModelInfo dumps): JSON primitives only, bounded"""
    models = _list(raw, name, MAX_MODELS)
    try:
        encoded = json.dumps(models, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        raise ProtocolError(f"{name} must be JSON") from None
    _check(len(encoded) <= MAX_MODELS_JSON, f"{name} is larger than {MAX_MODELS_JSON} bytes")
    _check(all(isinstance(m, dict) for m in models), f"{name} entries must be dicts")
    return json.loads(encoded)


def png_size(data: bytes) -> Tuple[int, int]:
    """(width, height) from the PNG header, without decoding a pixel"""
    _check(len(data) >= 33 and data[:8] == PNG_SIGNATURE and data[12:16] == b"IHDR", "the image must be a PNG")
    width, height = struct.unpack(">II", data[16:24])
    _check(width > 0 and height > 0, "the PNG has no pixels")
    return width, height


def _image(data: Any, max_image_bytes: int, max_pixels: int) -> bytes:
    _check(isinstance(data, (bytes, bytearray)), "image must be bytes")
    _check(0 < len(data) <= max_image_bytes, f"image must be 1..{max_image_bytes} bytes")
    width, height = png_size(bytes(data[:33]))
    _check(width * height <= max_pixels, f"the image has more than {max_pixels} pixels")
    return data if isinstance(data, bytes) else bytes(data)


def build_request(*, attempt_key: str, media: bytes, suffix: str = ".png", options: Optional[Dict[str, Any]] = None,
                  deadline_unix: float, max_media_bytes: int = MAX_MEDIA_BYTES, live: bool = False) -> Dict[str, Any]:
    """
    The request of one call: `media` is the PNG of the normalized bitmap; `options`
    carries face_options (FaceOptions.effective()), expected_models (the run's
    face_models) and optionally max_image_pixels. The signature is the Whisper
    protocol's, so ModalAdapter.execute() sends it as any other.
    """
    options = options or {}
    _check(suffix in ("", ".png"), "the faces app takes a PNG")
    request = {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": attempt_key,
        "deadline_unix": float(deadline_unix),
        "live": bool(live),
        "image": media,
        "face_options": options.get("face_options"),
        "expected_models": options.get("expected_models"),
        "max_image_pixels": options.get("max_image_pixels", DEFAULT_MAX_IMAGE_PIXELS),
    }
    parse_request(request, max_media_bytes=max_media_bytes)
    return request


def parse_request(raw: Any, max_media_bytes: int = MAX_MEDIA_BYTES) -> Dict[str, Any]:
    _check(isinstance(raw, dict), "the request must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION,
           f"protocol {raw.get('protocol')!r} is not {PROTOCOL_VERSION}: redeploy the app")
    key = _text(raw.get("attempt_key"), "attempt_key", MAX_ID_CHARS)
    _check(bool(key), "attempt_key is empty")
    _check(raw.get("live", False) is False, "the faces app has no live output")
    pixels = _integer(raw.get("max_image_pixels", DEFAULT_MAX_IMAGE_PIXELS), "max_image_pixels", 1, MAX_IMAGE_PIXELS)
    return {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": key,
        "deadline_unix": _number(raw.get("deadline_unix"), "deadline_unix", 0, 10 ** 11),
        "live": False,
        "image": _image(raw.get("image"), min(int(max_media_bytes), MAX_IMAGE_BYTES), pixels),
        "face_options": clean_face_options(raw.get("face_options")),
        "expected_models": clean_models(raw.get("expected_models")),
        "max_image_pixels": pixels,
    }


# --- response: container -> worker ------------------------------------------------------

_USAGE_NUMBERS = ("exec_started_unix", "exec_ended_unix", "exec_seconds", "cold_start_seconds")


def build_response(result: Dict[str, Any], usage: Dict[str, Any]) -> Dict[str, Any]:
    return {"protocol": PROTOCOL_VERSION, "result": result, "usage": usage}


def step_id(task: str, face_id: Optional[str] = None) -> str:
    return task + ("-" + face_id if face_id else "")


def _point(raw: Any, name: str, extra: Tuple[str, ...] = ()) -> Dict[str, Any]:
    _check(isinstance(raw, dict), f"{name} must be a dict")
    point = {"index": _integer(raw.get("index"), f"{name} index", 0, MAX_LANDMARKS)}
    for key in ("x", "y", "x_normalized", "y_normalized") + extra:
        point[key] = _number(raw.get(key), f"{name} {key}")
    return point


def _box(raw: Any, name: str, integers: bool = False) -> list:
    _check(isinstance(raw, list) and len(raw) == 4, f"{name} must be 4 numbers")
    return [_integer(v, name, 0, 10 ** 7) if integers else _number(v, name) for v in raw]


def _nose(raw: Any, name: str) -> list:
    _check(isinstance(raw, list) and len(raw) == 2, f"{name} must be [x, y]")
    return [_number(raw[0], name), _number(raw[1], name)]


def _face_id(value: Any, name: str) -> str:
    face_id = _text(value, name, 16)
    _check(face_id.startswith("face-") and face_id[5:].isdigit() and len(face_id) == 8, f"{name} {face_id!r}")
    return face_id


def _detection_output(raw: Any) -> Dict[str, Any]:
    _check(isinstance(raw, dict), "detection output must be a dict")
    faces = []
    for i, face in enumerate(_list(raw.get("faces"), "detection faces", MAX_FACES)):
        name = f"face {i}"
        _check(isinstance(face, dict), f"{name} must be a dict")
        faces.append({
            "bbox": _box(face.get("bbox"), f"{name} bbox"),
            "detection_confidence": _number(face.get("detection_confidence"), f"{name} detection_confidence", 0, 1),
            "keypoints": [_point(p, f"{name} keypoint") for p in
                          _list(face.get("keypoints"), f"{name} keypoints", MAX_KEYPOINTS)],
            "face_id": _face_id(face.get("face_id"), f"{name} face_id"),
            "crop": _box(face.get("crop"), f"{name} crop", integers=True),
            "bbox_normalized": _box(face.get("bbox_normalized"), f"{name} bbox_normalized"),
            "other_noses": [_nose(n, f"{name} other nose") for n in
                            _list(face.get("other_noses"), f"{name} other_noses", MAX_DETECTIONS)],
        })
    _check(len({f["face_id"] for f in faces}) == len(faces), "face ids must be unique")
    selected = _integer(raw.get("selected_count"), "selected_count", 0, MAX_FACES)
    _check(selected == len(faces), "selected_count must count the faces")
    detected = _integer(raw.get("detected_count"), "detected_count", 0, MAX_DETECTIONS)
    omitted = _integer(raw.get("omitted_count"), "omitted_count", 0, MAX_DETECTIONS)
    _check(detected == selected + omitted, "detected_count must be selected + omitted")
    limited = raw.get("selection_limited")
    _check(limited is bool(omitted), "selection_limited")
    reason = raw.get("omission_reason")
    _check(reason == ("max_faces" if omitted else None), "omission_reason")
    return {"faces": faces, "detected_count": detected, "selected_count": selected, "omitted_count": omitted,
            "selection_limited": limited, "omission_reason": reason}


def _movements_output(raw: Any, name: str) -> Dict[str, Any]:
    _check(isinstance(raw, dict), f"{name} output must be a dict")
    landmarks = []
    for p in _list(raw.get("landmarks"), f"{name} landmarks", MAX_LANDMARKS):
        point = _point(p, f"{name} landmark", ("z",))
        _check(p.get("z_unit") == "crop_width_relative", f"{name} landmark z_unit")
        point["z_unit"] = "crop_width_relative"
        landmarks.append(point)
    _check(_integer(raw.get("landmark_count"), f"{name} landmark_count", 0, MAX_LANDMARKS) == len(landmarks),
           f"{name} landmark_count")
    shapes = []
    for s in _list(raw.get("blendshapes"), f"{name} blendshapes", MAX_BLENDSHAPES):
        _check(isinstance(s, dict), f"{name} blendshape must be a dict")
        shapes.append({"name": _text(s.get("name"), f"{name} blendshape name", 64),
                       "score": _number(s.get("score"), f"{name} blendshape score")})
    return {"landmarks": landmarks, "landmark_count": len(landmarks), "blendshapes": shapes}


def _expression_output(raw: Any, name: str) -> Dict[str, Any]:
    _check(isinstance(raw, dict), f"{name} output must be a dict")
    decision = raw.get("decision")
    _check(decision in ("estimated", "inconclusive"), f"{name} decision")
    scores = []
    for s in _list(raw.get("scores"), f"{name} scores", MAX_LABELS):
        _check(isinstance(s, dict), f"{name} score must be a dict")
        scores.append({"label": _text(s.get("label"), f"{name} label", 64),
                       "score": _number(s.get("score"), f"{name} score", 0, 1)})
    _check(raw.get("score_kind") == "softmax" and raw.get("calibrated") is False, f"{name} score kind")
    return {"decision": decision, "label": _text(raw.get("label"), f"{name} label", 64, optional=True),
            "best_class": _text(raw.get("best_class"), f"{name} best_class", 64),
            "score": _number(raw.get("score"), f"{name} score", 0, 1), "scores": scores,
            "score_kind": "softmax", "calibrated": False,
            "threshold": _number(raw.get("threshold"), f"{name} threshold", 0, 1)}


def _answer(raw: Any, name: str, parse_output) -> Dict[str, Any]:
    """{status, reason_code, output, duration_ms} of one step"""
    _check(isinstance(raw, dict), f"{name} must be a dict")
    status = raw.get("status")
    _check(status in ("succeeded", "failed"), f"{name} status")
    answer = {"status": status, "duration_ms": _integer(raw.get("duration_ms"), f"{name} duration_ms", 0, 10 ** 8)}
    if status == "failed":
        _check(raw.get("reason_code") in REASON_CODES, f"{name} reason_code {raw.get('reason_code')!r}")
        answer.update(reason_code=raw["reason_code"], output={})
    else:
        _check(raw.get("reason_code") is None, f"{name} reason_code of a success")
        answer.update(reason_code=None, output=parse_output(raw.get("output"), name))
    return answer


def parse_response(raw: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(result, usage) of a finished call; raises ProtocolError on anything unexpected"""
    _check(isinstance(raw, dict), "the response must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION, f"response protocol {raw.get('protocol')!r}")
    result, usage = raw.get("result"), raw.get("usage")
    _check(isinstance(result, dict) and isinstance(usage, dict), "result and usage must be dicts")

    detection = _answer(result.get("detection"), "detection", lambda output, name: _detection_output(output))
    faces = {f["face_id"]: f for f in detection["output"].get("faces", [])}
    steps = []
    for i, entry in enumerate(_list(result.get("steps"), "steps", 2 * MAX_FACES)):
        _check(isinstance(entry, dict), f"step {i} must be a dict")
        task = entry.get("task")
        _check(task in STEP_TASKS, f"step {i} task")
        face_id = _face_id(entry.get("face_id"), f"step {i} face_id")
        _check(face_id in faces, f"step {i} names a face the detection did not select")
        parse = _movements_output if task == "face_movements" else _expression_output
        steps.append({"step_id": step_id(task, face_id), "task": task, "face_id": face_id,
                      **_answer(entry, f"step {i}", parse)})
    ids = [s["step_id"] for s in steps]
    _check(len(set(ids)) == len(ids), "step ids must be unique")
    # Either detection only, or both dependent steps of every selected face
    _check(not steps or set(ids) == {step_id(t, f) for f in faces for t in STEP_TASKS},
           "steps must cover every selected face")
    clean_result = {
        "width": _integer(result.get("width"), "width", 1, 10 ** 6),
        "height": _integer(result.get("height"), "height", 1, 10 ** 6),
        "detection": detection,
        "steps": steps,
        "models": clean_models(result.get("models"), "models"),
    }

    clean_usage: Dict[str, Any] = {name: _number(usage.get(name), name, 0, 10 ** 11) for name in _USAGE_NUMBERS}
    _check(clean_usage["exec_ended_unix"] >= clean_usage["exec_started_unix"], "exec_ended before exec_started")
    clean_usage["container_id"] = _text(usage.get("container_id"), "container_id", MAX_ID_CHARS)
    _check(usage.get("gpu") is None, "the faces app runs on CPU only")
    clean_usage["gpu"] = None
    clean_usage["cpu"] = _number(usage.get("cpu"), "cpu", 0, 64)
    for name in ("model", "compute_type", "fingerprint"):
        clean_usage[name] = _text(usage.get(name), name, 128, optional=True)
    _check(_integer(usage.get("images"), "usage images", 1, 1) == 1, "usage images")
    clean_usage["images"] = 1
    _check(usage.get("protocol") == PROTOCOL_VERSION, "usage protocol")
    clean_usage["protocol"] = PROTOCOL_VERSION
    return clean_result, clean_usage
