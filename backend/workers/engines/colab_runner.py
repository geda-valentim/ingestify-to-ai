"""
What the Colab kernel runs for the `colab` engine (spec 0026, §4.4).

Sent to the session as is, next to florence_core.py, when the session opens; the
manager (workers/engines/colab_session.py) then sends one cell per block that calls
process_block() and emit(). Standard library only at import, like florence_core:
torch, transformers and PIL are imported by florence_core inside load().

    load()           florence_core.import_backend + load_model, once per session (the
                     same repository and revision as the local worker and Modal)
    process_block()  every image of the block, one after the other: a FlorenceError
                     (or any other exception) of one image becomes that image's error
                     entry and the block goes on (CA9); each entry has its duration_ms,
                     which the worker uses to share the block's time (CA11)
    emit()           the result goes back as a display message of its own MIME type,
                     zlib + base64: nothing is printed, so no OCR text reaches the
                     session's stdout (CA16). transport=cli prints one marker line
                     with the same encoded payload instead

The block (decode()) and the result (encode()) use the same envelope: JSON, zlib,
base64. Image bytes inside a block are base64 strings.
"""

import base64
import json
import os
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, Optional

PROTOCOL_VERSION = 1
MIME_TYPE = "application/x-ingestify-colab"
CLI_MARKER = "INGESTIFY-COLAB:"
OPERATIONS = ("describe", "ocr")
INFERENCE_FAILED = "VISION_INFERENCE_FAILED"  # florence_core.InferenceFailed.code
COMPUTE_TYPE = "float16"

_STATE: Dict[str, Any] = {}


def _core():
    """florence_core: the package's inside Ingestify (tests), the flat file inside the Colab kernel"""
    try:
        from workers.engines import florence_core
    except ImportError:
        import florence_core  # noqa: F401  (sent to the kernel next to this file)
    return florence_core


def encode(value: Dict[str, Any]) -> str:
    return base64.b64encode(zlib.compress(json.dumps(value, separators=(",", ":")).encode(), 6)).decode()


def decode(text: str) -> Dict[str, Any]:
    value = json.loads(zlib.decompress(base64.b64decode(text)).decode())
    if not isinstance(value, dict):
        raise ValueError("the envelope must hold an object")
    return value


def load(*, cache_dir: str = "/content/hf", device: str = "cuda", dtype: str = COMPUTE_TYPE,
         core=None) -> Dict[str, Any]:
    """Load Florence-2 once; what was loaded (versions, GPU, seconds) is returned, never printed"""
    core = core or _core()
    started = time.time()
    backend = core.import_backend()
    processor, model, torch_dtype = core.load_model(backend, core.MODEL_ID, core.MODEL_REVISION, device=device,
                                                    dtype_name=dtype, cache_dir=cache_dir)
    _STATE.update(backend=backend, processor=processor, model=model, torch_dtype=torch_dtype, device=device)
    info = {"loaded": True, "load_seconds": round(time.time() - started, 3), "model": core.MODEL_ID,
            "revision": core.MODEL_REVISION, "compute_type": dtype, "device": device}
    torch = getattr(backend, "torch", None)
    info["torch"] = str(getattr(torch, "__version__", ""))
    try:
        info["gpu"] = torch.cuda.get_device_name(0) if torch is not None and torch.cuda.is_available() else ""
    except Exception:
        info["gpu"] = ""
    try:
        import transformers
        info["transformers"] = transformers.__version__
    except Exception:
        pass
    _STATE["info"] = info
    return info


def loaded() -> bool:
    return "model" in _STATE


def _run_one(item: Dict[str, Any], path: Path, model: Dict[str, Any], options: Dict[str, Any], core,
             describe: Callable, ocr: Callable) -> Dict[str, Any]:
    common = {
        "device": model["device"],
        "torch_dtype": model["torch_dtype"],
        "max_new_tokens": int(options.get("max_new_tokens", core.DEFAULT_MAX_NEW_TOKENS)),
        "num_beams": int(options.get("num_beams", core.DEFAULT_NUM_BEAMS)),
        "max_image_pixels": int(options.get("max_image_pixels", core.DEFAULT_MAX_IMAGE_PIXELS)),
    }
    if item["operation"] == "describe":
        return describe(model["backend"], model["processor"], model["model"], path,
                        options.get("caption_task", core.DEFAULT_CAPTION_TASK), **common)
    return ocr(model["backend"], model["processor"], model["model"], path, **common)


def process_block(block: Dict[str, Any], *, model: Optional[Dict[str, Any]] = None, core=None,
                  describe: Optional[Callable] = None, ocr: Optional[Callable] = None,
                  clock: Callable[[], float] = time.time, tmp_dir: Optional[str] = None) -> Dict[str, Any]:
    """
    One block: {protocol, block_id, items: [{id, operation, suffix, data (base64), options}]}.
    Returns {protocol, block_id, items: [{id, operation, ok, output | error, duration_ms}], usage}.
    """
    core = core or _core()
    model = model if model is not None else _STATE
    if block.get("protocol") != PROTOCOL_VERSION:
        raise ValueError(f"block protocol {block.get('protocol')!r} is not {PROTOCOL_VERSION}")
    items = block.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("a block needs items")
    describe = describe or core.describe
    ocr = ocr or core.ocr
    started = clock()
    results = []
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        for index, item in enumerate(items):
            entry = {"id": str(item.get("id")), "operation": item.get("operation")}
            began = clock()
            try:
                if entry["operation"] not in OPERATIONS:
                    raise ValueError("unknown operation")
                suffix = item.get("suffix") or ".bin"
                if not (suffix.startswith(".") and suffix[1:].isalnum() and len(suffix) <= 10):
                    suffix = ".bin"
                path = Path(work) / f"image-{index}{suffix}"
                path.write_bytes(base64.b64decode(item["data"]))
                try:
                    output = _run_one(entry, path, model, item.get("options") or {}, core, describe, ocr)
                finally:
                    path.unlink(missing_ok=True)
                entry.update(ok=True, output=output)
            except core.FlorenceError as exc:
                entry.update(ok=False, error={"code": exc.code, "message": str(exc)[:2000]})
            except Exception as exc:  # noqa: BLE001 - one image never fails the block (CA9)
                # The class name only: an exception's text may quote the image's content
                entry.update(ok=False, error={"code": INFERENCE_FAILED,
                                              "message": f"inference failed ({type(exc).__name__})"})
            entry["duration_ms"] = max(int((clock() - began) * 1000), 0)
            results.append(entry)
    ended = clock()
    info = model.get("info") or {}
    return {
        "protocol": PROTOCOL_VERSION,
        "block_id": block.get("block_id"),
        "items": results,
        "usage": {"exec_started_unix": started, "exec_ended_unix": ended,
                  "exec_seconds": max(ended - started, 0.0), "images": len(results),
                  "model": core.MODEL_ID, "revision": core.MODEL_REVISION,
                  "compute_type": info.get("compute_type", COMPUTE_TYPE), "gpu": info.get("gpu", ""),
                  "torch": info.get("torch", ""), "transformers": info.get("transformers", "")},
    }


def run_encoded(text: str, **kwargs) -> Dict[str, Any]:
    return process_block(decode(text), **kwargs)


def emit(value: Dict[str, Any], *, cli: bool = False) -> None:
    """Hand the result back without printing it (a display message of MIME_TYPE); cli: one marker line"""
    payload = encode(value)
    if cli:
        sys.stdout.write(CLI_MARKER + payload + "\n")
        sys.stdout.flush()
        return
    from IPython.display import display  # inside the kernel only

    display({MIME_TYPE: payload}, raw=True)


def install_dir() -> str:
    return os.environ.get("INGESTIFY_COLAB_DIR", "/content/ingestify")
