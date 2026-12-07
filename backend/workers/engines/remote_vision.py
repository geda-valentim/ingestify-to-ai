"""
A vision backlog item on a remote engine (vision-remote, F5): what worker-remote
does for a /images/describe or /images/ocr item placed on the ingestify-vision
Modal app. remote._execute keeps the money (claim, deadline from pricing, settle,
ledger, engine health); this module keeps the image and the job:

    request      the item's image, read from its handoff directory, sent as a batch
                 (the item's images: one per backlog row today) with the local
                 worker's Florence-2 settings
    finish       a successful image ends exactly like the local task
                 (vision_tasks.complete_job): result stored, job completed
    image error  an image the container reports with a Florence code (IMAGE_TOO_LARGE,
                 UNSUPPORTED_IMAGE_FORMAT...) fails the job with that same code and its
                 HTTP status, as the local worker does. The call itself worked, so the
                 engine is not blamed and the item is not retried
    release      the handoff directory goes once the item is settled for good, never
                 when it goes back to the backlog (the next attempt may run locally)

Imports nothing heavy: worker-remote has no torch or transformers (its only image library,
Pillow, is for standalone faces: remote_faces.py).
"""

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from shared.config import get_settings
from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import vision_protocol

_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,9}$")
INFERENCE_FAILED = "VISION_INFERENCE_FAILED"  # florence_core.InferenceFailed.code


def operation_of(payload: Optional[Dict[str, Any]]) -> str:
    operation = (payload or {}).get("operation")
    if operation not in vision_protocol.OPERATIONS:
        raise EngineError(ErrorCode.INPUT_REJECTED, f"unknown vision operation {operation!r}")
    return operation


def resolve_image(job_id: str, payload: Optional[Dict[str, Any]]) -> Path:
    """The item's image, which must sit in its own job's handoff directory"""
    from workers.vision.image_input import image_handoff_dir

    try:
        directory = image_handoff_dir(get_settings().temp_storage_path, job_id).resolve()
    except ValueError:
        raise EngineError(ErrorCode.INPUT_REJECTED, "the job id is not a plain identifier") from None
    source = ((payload or {}).get("kwargs") or {}).get("image_path")
    path = Path(source).resolve() if source else None
    if path is None or not path.is_relative_to(directory):
        raise EngineError(ErrorCode.INPUT_REJECTED, "the item's image is not in its job directory")
    if not path.is_file():
        # The API keeps the image only on the temp volume; a local attempt would fail the same way
        raise EngineError(ErrorCode.INPUT_REJECTED, "the item's image is gone from the temp volume")
    return path


def _bounded(name: str, value: int) -> int:
    low, high = vision_protocol._BOUNDS[name]
    return min(max(int(value), low), high)


def request_options(operation: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The local worker's Florence-2 settings (shared.config), within the wire format's bounds"""
    settings = get_settings()
    options: Dict[str, Any] = {
        "operation": operation,
        "max_new_tokens": _bounded("max_new_tokens", settings.vision_max_new_tokens),
        "num_beams": _bounded("num_beams", settings.vision_num_beams),
        "max_image_pixels": _bounded("max_image_pixels", settings.vision_max_image_pixels),
    }
    if operation == "describe":
        options["caption_task"] = ((payload or {}).get("kwargs") or {}).get("task") or settings.vision_caption_task
    return options


def media(job_id: str, operation: str, path: Path) -> Callable[[], List[Dict[str, Any]]]:
    """
    The call's batch, loaded inside the adapter's upload slot. One backlog item is
    one request with one image (payload units {"images": 1}); the batch format lets
    the one cold start of a call serve every image the item carries.
    """
    suffix = path.suffix.lower()

    def load() -> List[Dict[str, Any]]:
        return [{"id": job_id, "operation": operation, "suffix": suffix if _SUFFIX.match(suffix) else "",
                 "data": path.read_bytes()}]
    return load


def _entry(output: Dict[str, Any], job_id: str, operation: str) -> Dict[str, Any]:
    images = output.get("images") or []
    if len(images) != 1 or images[0].get("id") != job_id or images[0].get("operation") != operation:
        raise EngineError(ErrorCode.INTERNAL, "invalid response: the images do not match the request")
    return images[0]


def _http_status(code: str) -> int:
    from workers.vision.errors import (
        VisionImageTooLargeError,
        VisionInferenceError,
        VisionInvalidImageError,
        VisionUnsupportedTaskError,
    )

    for error in (VisionUnsupportedTaskError, VisionImageTooLargeError, VisionInvalidImageError,
                  VisionInferenceError):
        if error.error_code == code:
            return error.http_status
    return VisionInferenceError.http_status


def finish(job_id: str, operation: str, path: Path, output: Dict[str, Any],
           units: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """
    Record the call's answer on the job. None when the job completed; (code, message)
    when the container reported the image with a Florence error code, which is then
    the job's error code, unwrapped (the protocol only lets the four Florence codes
    through, the same codes the local worker reports).
    """
    from workers import vision_tasks

    entry = _entry(output, job_id, operation)
    if not entry["ok"]:
        code, message = entry["error"]["code"], entry["error"]["message"]
        vision_tasks.fail_job(job_id, code, _http_status(code), message)
        return code, message
    info = {"model_id": output.get("model"), "revision": output.get("revision"), "device": output.get("device"),
            "dtype": (units or {}).get("compute_type")}
    vision_tasks.complete_job(operation, job_id, str(path), entry["output"], info)
    return None


def release(job_id: str) -> None:
    """The item settled for good: its image goes, then purge_source applies (never raises)"""
    from workers import vision_tasks

    vision_tasks.release_job(job_id)
