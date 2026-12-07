"""
What the Modal faces container does with one request (faces-remote, FC2).

Kept apart from faces_app.py so it can be tested without `modal`: the deployed
class only verifies and warms the models and hands each request here, with the
account's state Dict and its own container id. It mirrors vision_runner.py:

    1. validate the request (faces_protocol.py), refuse a second spawn of the same
       attempt (put-if-absent of attempt:{key} -> {container_id, call_id, started_unix})
    2. decode the PNG from memory - its pixel count is bounded from the header
       before a pixel is decoded - into the RGB bitmap the local worker analyses;
       nothing is written to disk
    3. run the plan of image-faces-v1 with faces_core, the local worker's own pass:
       detection, then (mode=expressions) movements and expression of each selected
       face, in the local worker's order. A step that raises answers the reason
       code the local worker records (FaceFailure.error_code, else inference_failed);
       the other steps still run. When the run's recorded models are not the ones
       this container loaded, every step answers face_model_configuration_changed
    4. stop between steps if the request's deadline passed or the worker set
       cancel:{key}; a MemoryError fails the call (the engine's, not the image's)
    5. answer every step plus usage: exec interval, cold start (first input of the
       container only), container id, cpu, model, fingerprint

No image bytes, face data or exception text ever reach a log, the state Dict or
an error message: only codes and counts (LGPD mitigation of faces-remote).
"""

import io
import os
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional

from workers.engines import faces_core
from workers.engines.modal_apps import faces_protocol as protocol

# FaceEngines kept per container, one per face-options set (detector thresholds are model options)
ENGINE_CACHE_SIZE = 4
# How often the cooperative cancel flag is read from the Dict (a network round trip)
CANCEL_POLL_SECONDS = 5.0


class Cancelled(RuntimeError):
    """Stopped on purpose: the deadline passed or the worker asked to stop"""


class ImageRejected(ValueError):
    """The request's image is not a decodable PNG within its pixel bound (the call fails)"""


class EngineCache:
    """FaceEngine per face-options set, least recently used closed first"""

    def __init__(self, factory: Callable[[Dict[str, Any]], Any], size: int = ENGINE_CACHE_SIZE):
        self.factory, self.size = factory, size
        self.engines: "OrderedDict[tuple, Any]" = OrderedDict()

    def get(self, options: Dict[str, Any]):
        key = tuple(sorted(options.items()))
        if key in self.engines:
            self.engines.move_to_end(key)
            return self.engines[key]
        engine = self.factory(dict(options))
        self.engines[key] = engine
        while len(self.engines) > self.size:
            _, old = self.engines.popitem(last=False)
            old.close()
        return engine


def decode(data: bytes, max_pixels: int):
    """The RGB bitmap of a PNG, its size checked before decoding; ImageRejected otherwise"""
    from PIL import Image

    width, height = protocol.png_size(data[:33])
    if width * height > max_pixels:
        raise ImageRejected("the image has too many pixels")
    Image.MAX_IMAGE_PIXELS = max_pixels  # the bound above is the one that applies, not PIL's default
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as opened:
            if opened.size != (width, height):
                raise ImageRejected("the PNG header and image disagree")
            opened.load()
            return opened.convert("RGB")
    except ImageRejected:
        raise
    except Exception:
        raise ImageRejected("the image is not a decodable PNG") from None


def _answer(engine, bitmap, item: Dict[str, Any], refused: Optional[str]) -> Dict[str, Any]:
    started = time.monotonic()
    try:
        if refused:
            raise faces_core.FaceFailure(refused)
        answer = engine.analyze(bitmap, item)
        return {"status": "succeeded", "reason_code": None, "output": answer["output"],
                "duration_ms": answer["duration_ms"]}
    except MemoryError:
        raise
    except Exception as exc:  # the local worker's rule: the step fails with a code, the run goes on
        code = getattr(exc, "error_code", "inference_failed")
        return {"status": "failed", "reason_code": code if code in protocol.REASON_CODES else "inference_failed",
                "output": {}, "duration_ms": round((time.monotonic() - started) * 1000)}


def handle(request_raw: Any, *, engines: EngineCache, models: List[Dict[str, Any]], state, container_id: str,
           call_id: Optional[str], cold_start_seconds: float, cpu: float, fingerprint: str,
           clock: Callable[[], float] = time.time) -> Dict[str, Any]:
    """`models` is the model list this container verified at start (faces_weights.verify)"""
    request = protocol.parse_request(request_raw)
    key = request["attempt_key"]
    started = clock()

    if state is not None:
        entry = {"container_id": container_id, "call_id": call_id, "started_unix": started}
        if not state.put(protocol.attempt_entry(key), entry, skip_if_exists=True):
            existing = state.get(protocol.attempt_entry(key)) or {}
            if existing.get("call_id") != call_id:
                raise RuntimeError(f"{protocol.DUPLICATE_PREFIX} attempt {key} already ran in "
                                   f"{existing.get('container_id')}")

    deadline = request["deadline_unix"]
    polled = {"at": started}

    def stop_if_asked(where: str) -> None:
        now = clock()
        cancelled = now >= deadline
        if not cancelled and state is not None and now - polled["at"] >= CANCEL_POLL_SECONDS:
            polled["at"] = now
            try:
                cancelled = bool(state.get(protocol.cancel_entry(key)))
            except Exception:
                cancelled = False  # the provider's own cancel() still applies
        if cancelled:
            raise Cancelled(f"CANCELLED: stopped before {where}")

    options = request["face_options"]
    refused = None if request["expected_models"] == models else "face_model_configuration_changed"
    stop_if_asked("decoding")
    bitmap = decode(request.pop("image"), request["max_image_pixels"])
    try:
        engine = None if refused else engines.get(options)
        stop_if_asked("face_detection")
        detection = _answer(engine, bitmap, faces_core.facial_step("face_detection"), refused)
        steps = []
        planned = faces_core.dependent_steps(detection, options)
        for item in (s for s in planned if s["status"] == "pending"):
            stop_if_asked(item["step_id"])
            steps.append({"task": item["task"], "face_id": item["face_id"], **_answer(engine, bitmap, item, refused)})
        width, height = bitmap.size
    finally:
        bitmap.close()

    ended = clock()
    usage = {
        "exec_started_unix": started,
        "exec_ended_unix": ended,
        "exec_seconds": max(ended - started, 0.0),
        "cold_start_seconds": max(float(cold_start_seconds or 0), 0.0),
        "container_id": container_id,
        "gpu": None,
        "cpu": float(cpu),
        "model": protocol.MODEL_NAME,
        "compute_type": protocol.COMPUTE_TYPE,
        "fingerprint": fingerprint,
        "images": 1,
        "protocol": protocol.PROTOCOL_VERSION,
    }
    result = {"width": width, "height": height, "detection": detection, "steps": steps, "models": models}
    return protocol.build_response(result, usage)


def container_id() -> str:
    """The Modal task (container) id, or a stand-in outside Modal"""
    return os.environ.get("MODAL_TASK_ID") or f"local-{os.getpid()}"
