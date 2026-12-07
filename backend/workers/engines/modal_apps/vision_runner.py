"""
What the Modal vision container does with one request (vision-remote, F3).

Kept apart from vision_app.py so it can be tested without `modal`: the deployed
class only loads Florence-2 and hands each request here, with the account's
state Dict and its own container id. It mirrors runner.py (the Whisper app's):

    1. validate the request (vision_protocol.py), refuse a second spawn of the same
       attempt (put-if-absent of attempt:{key} -> container id)
    2. for each image, in order: stop if the request's deadline passed or the worker
       set cancel:{key}; write the bytes to a temp file and run florence_core's
       describe or ocr - the same pass as the local worker
    3. a FlorenceError on one image becomes that image's error entry; the batch goes on
    4. answer the results plus usage: exec interval, cold start (first input of the
       container only), container id, GPU, model, compute type, fingerprint, images
"""

import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from workers.engines import florence_core
from workers.engines.modal_apps import vision_protocol as protocol

# How often the cooperative cancel flag is read from the Dict (a network round trip)
CANCEL_POLL_SECONDS = 5.0


class Cancelled(RuntimeError):
    """Stopped on purpose: the deadline passed or the worker asked to stop"""


def _run_image(image: Dict[str, Any], path: Path, loaded: Dict[str, Any], options: Dict[str, Any],
               describe: Callable, ocr: Callable, device: str) -> Dict[str, Any]:
    common = {
        "device": device,
        "torch_dtype": loaded["torch_dtype"],
        "max_new_tokens": options.get("max_new_tokens", florence_core.DEFAULT_MAX_NEW_TOKENS),
        "num_beams": options.get("num_beams", florence_core.DEFAULT_NUM_BEAMS),
        "max_image_pixels": options.get("max_image_pixels", florence_core.DEFAULT_MAX_IMAGE_PIXELS),
    }
    entry = {"id": image["id"], "operation": image["operation"]}
    try:
        if image["operation"] == "describe":
            output = describe(loaded["backend"], loaded["processor"], loaded["model"], path,
                              options.get("caption_task", florence_core.DEFAULT_CAPTION_TASK), **common)
        else:
            output = ocr(loaded["backend"], loaded["processor"], loaded["model"], path, **common)
    except florence_core.FlorenceError as exc:
        return {**entry, "ok": False, "error": {"code": exc.code, "message": str(exc)[:protocol.MAX_ERROR_CHARS]}}
    return {**entry, "ok": True, "output": output}


def handle(request_raw: Any, *, model: Dict[str, Any], state, container_id: str, call_id: Optional[str],
           cold_start_seconds: float, gpu: str, fingerprint: str, describe: Optional[Callable] = None,
           ocr: Optional[Callable] = None, clock: Callable[[], float] = time.time, tmp_dir: Optional[str] = None,
           device: str = "cuda") -> Dict[str, Any]:
    """
    `model` is what the container loaded once: {backend, processor, model, torch_dtype}
    (florence_core.import_backend / load_model).
    """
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

    def should_cancel() -> bool:
        now = clock()
        if now >= deadline:
            return True
        if state is not None and now - polled["at"] >= CANCEL_POLL_SECONDS:
            polled["at"] = now
            try:
                return bool(state.get(protocol.cancel_entry(key)))
            except Exception:
                return False  # the provider's own cancel() still applies
        return False

    describe = describe or florence_core.describe
    ocr = ocr or florence_core.ocr
    results = []
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        for index, image in enumerate(request["images"]):
            if should_cancel():
                raise Cancelled(f"CANCELLED: stopped before image {index + 1} of {len(request['images'])}")
            path = Path(work) / f"image-{index}{image['suffix'] or '.bin'}"
            path.write_bytes(image.pop("data"))
            try:
                results.append(_run_image(image, path, model, request["options"], describe, ocr, device))
            finally:
                path.unlink(missing_ok=True)

    ended = clock()
    usage = {
        "exec_started_unix": started,
        "exec_ended_unix": ended,
        "exec_seconds": max(ended - started, 0.0),
        "cold_start_seconds": max(float(cold_start_seconds or 0), 0.0),
        "container_id": container_id,
        "gpu": gpu,
        "model": protocol.MODEL_NAME,
        "compute_type": protocol.COMPUTE_TYPE,
        "fingerprint": fingerprint,
        "images": len(results),
        "protocol": protocol.PROTOCOL_VERSION,
    }
    result = {"images": results, "model": protocol.MODEL_REPO, "revision": protocol.MODEL_REVISION}
    return protocol.build_response(result, usage)


def container_id() -> str:
    """The Modal task (container) id, or a stand-in outside Modal"""
    return os.environ.get("MODAL_TASK_ID") or f"local-{os.getpid()}"
