"""
The wire contract between worker-remote and the deployed Modal vision app,
ingestify-vision (vision-remote, F3). It mirrors protocol.py (the Whisper app's):

    - plain dicts of primitives, validated on both sides with hard size limits;
      the worker never trusts the container's output beyond what is checked here
    - the container writes `attempt:{attempt_key}` into the account's state Dict
      (put-if-absent) before it starts, so a second spawn of the same attempt
      refuses to run, and the container is known even when the call dies
    - the worker sets `cancel:{attempt_key}`; the container checks it, and the
      request's deadline, between images

One call carries a batch of images (up to MAX_IMAGES), so one cold start is
paid for all of them. Each image names its operation (describe or ocr). A bad
image does not fail the call: its entry in the result carries the error code
of florence_core (the same codes the local worker reports), and the other
images are still processed. There are no live captions.

Both sides import this file, so it depends on the standard library and
florence_core (itself standard library only at import).
"""

from typing import Any, Dict, List, Optional, Tuple, Union

from workers.engines import florence_core

PROTOCOL_VERSION = 1

APP_NAME = "ingestify-vision"
CLS_NAME = "VisionRunner"
METHOD = "run"
META_FUNCTION = "meta"
STATE_DICT = "ingestify-vision-state"
DEPLOYMENT_KEY = "deployment"

# The model is exactly the local worker's: the same repository at the same commit
# (florence_core is the one source; tests/test_modal_vision_app.py checks both
# against shared.config.DEFAULT_VISION_MODEL_ID / DEFAULT_VISION_MODEL_REVISION).
MODEL_REPO = florence_core.MODEL_ID
MODEL_REVISION = florence_core.MODEL_REVISION
MODEL_NAME = "florence-2-base-ft"
# The Hugging Face cache baked into the image; loaded by repo id + revision, offline
MODEL_CACHE_DIR = "/models/huggingface"
COMPUTE_TYPE = "float16"  # what the local worker resolves `auto` to on CUDA (shared.device)

OPERATIONS = ("describe", "ocr")

# Limits. Pricing (feature_settings.vision.max_images, default 10) is what keeps a
# call small; these are the hard bounds of the wire format.
MAX_IMAGES = 1000
MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_MEDIA_BYTES = 512 * 1024 * 1024  # all images of one call
MAX_SUFFIX_CHARS = 10
MAX_ID_CHARS = 128
MAX_TEXT_CHARS = 200_000
MAX_OCR_LINES = 10_000
MAX_LINE_TEXT_CHARS = 20_000
MAX_ERROR_CHARS = 2_000
ERROR_CODES = (
    florence_core.UnsupportedTask.code,
    florence_core.ImageTooLarge.code,
    florence_core.InvalidImage.code,
    florence_core.InferenceFailed.code,
)

# What a request may set; everything else is dropped. Bounds are inclusive.
_OPTIONS = {
    "operation": (str,),  # the default operation of images that do not name one
    "caption_task": (str,),
    "max_new_tokens": (int,),
    "num_beams": (int,),
    "max_image_pixels": (int,),
}
_BOUNDS = {"max_new_tokens": (1, 4096), "num_beams": (1, 10), "max_image_pixels": (1, 200_000_000)}

# Same prefix as protocol.py: classify_error() matches it in the provider's error text
DUPLICATE_PREFIX = "DUPLICATE_ATTEMPT:"

ImageInput = Dict[str, Any]


class ProtocolError(ValueError):
    """A message that does not follow the contract (wrong version, shape or size)"""


def attempt_entry(attempt_key: str) -> str:
    return f"attempt:{attempt_key}"


def cancel_entry(attempt_key: str) -> str:
    return f"cancel:{attempt_key}"


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ProtocolError(message)


def _number(value, name: str, low: float = 0.0, high: float = 10 ** 9) -> float:
    _check(isinstance(value, (int, float)) and not isinstance(value, bool), f"{name} must be a number")
    _check(low <= float(value) <= high, f"{name} out of range")
    return float(value)


def _integer(value, name: str, low: int = 0, high: int = 10 ** 9) -> int:
    _check(isinstance(value, int) and not isinstance(value, bool), f"{name} must be an integer")
    _check(low <= value <= high, f"{name} out of range")
    return value


def _text(value, name: str, limit: int, optional: bool = False) -> Optional[str]:
    if value is None and optional:
        return None
    _check(isinstance(value, str), f"{name} must be a string")
    _check(len(value) <= limit, f"{name} is longer than {limit} characters")
    return value


def _suffix(value) -> str:
    suffix = _text(value or "", "suffix", MAX_SUFFIX_CHARS)
    _check(suffix == "" or (suffix.startswith(".") and suffix[1:].isalnum()), "suffix must look like .png")
    return suffix


def clean_options(options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The Florence-2 options of a request, allowlisted and bounded"""
    clean: Dict[str, Any] = {}
    for name, types in _OPTIONS.items():
        value = (options or {}).get(name)
        if value is None:
            continue
        _check(isinstance(value, types) and not isinstance(value, bool), f"option {name} has the wrong type")
        clean[name] = value
    if "operation" in clean:
        _check(clean["operation"] in OPERATIONS, f"operation must be one of {', '.join(OPERATIONS)}")
    if "caption_task" in clean:
        # An arbitrary prompt never reaches the model (florence_core.CAPTION_TASKS)
        _check(clean["caption_task"] in florence_core.CAPTION_TASKS, "unsupported caption_task")
    for name, (low, high) in _BOUNDS.items():
        if name in clean:
            _integer(clean[name], name, low, high)
    return clean


# --- request: worker -> container -------------------------------------------------------


def _image(raw: Any, index: int, default_operation: Optional[str], max_image_bytes: int) -> ImageInput:
    _check(isinstance(raw, dict), f"image {index} must be a dict")
    image_id = _text(raw.get("id"), f"image {index} id", MAX_ID_CHARS)
    _check(bool(image_id), f"image {index} id is empty")
    operation = raw.get("operation") or default_operation
    _check(operation in OPERATIONS, f"image {index} operation must be one of {', '.join(OPERATIONS)}")
    data = raw.get("data")
    _check(isinstance(data, (bytes, bytearray)), f"image {index} data must be bytes")
    _check(0 < len(data) <= max_image_bytes, f"image {index} must be 1..{max_image_bytes} bytes")
    return {"id": image_id, "operation": operation, "suffix": _suffix(raw.get("suffix")),
            "data": data if isinstance(data, bytes) else bytes(data)}


def build_request(*, attempt_key: str, media: Union[bytes, List[ImageInput]], suffix: str = "",
                  options: Optional[Dict[str, Any]] = None, deadline_unix: float,
                  max_media_bytes: int = MAX_MEDIA_BYTES, live: bool = False) -> Dict[str, Any]:
    """
    The request of one call. `media` is the batch: a list of {id, operation?, suffix?,
    data}; plain bytes are one image with id "0", `suffix` and options["operation"].
    The signature is the Whisper protocol's, so ModalAdapter.execute() sends either.
    """
    if isinstance(media, (bytes, bytearray)):
        media = [{"id": "0", "suffix": suffix, "data": media}]
    request = {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": attempt_key,
        "options": clean_options(options),
        "deadline_unix": float(deadline_unix),
        "live": bool(live),
        "images": list(media) if isinstance(media, (list, tuple)) else media,
    }
    parse_request(request, max_media_bytes=max_media_bytes)
    return request


def parse_request(raw: Any, max_media_bytes: int = MAX_MEDIA_BYTES) -> Dict[str, Any]:
    _check(isinstance(raw, dict), "the request must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION,
           f"protocol {raw.get('protocol')!r} is not {PROTOCOL_VERSION}: redeploy the app")
    key = _text(raw.get("attempt_key"), "attempt_key", MAX_ID_CHARS)
    _check(bool(key), "attempt_key is empty")
    _check(raw.get("live", False) is False, "the vision app has no live output")
    options = clean_options(raw.get("options"))
    images = raw.get("images")
    _check(isinstance(images, list) and 0 < len(images) <= MAX_IMAGES, f"images must be a list of 1..{MAX_IMAGES}")
    limit = min(int(max_media_bytes), MAX_MEDIA_BYTES)
    clean = [_image(image, i, options.get("operation"), min(MAX_IMAGE_BYTES, limit)) for i, image in enumerate(images)]
    _check(len({image["id"] for image in clean}) == len(clean), "image ids must be unique")
    _check(sum(len(image["data"]) for image in clean) <= limit, f"the images must add up to at most {limit} bytes")
    return {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": key,
        "options": options,
        "deadline_unix": _number(raw.get("deadline_unix"), "deadline_unix", 0, 10 ** 11),
        "live": False,
        "images": clean,
    }


# --- response: container -> worker ------------------------------------------------------

_USAGE_NUMBERS = ("exec_started_unix", "exec_ended_unix", "exec_seconds", "cold_start_seconds")


def build_response(result: Dict[str, Any], usage: Dict[str, Any]) -> Dict[str, Any]:
    return {"protocol": PROTOCOL_VERSION, "result": result, "usage": usage}


def _coordinates(raw: Any, name: str, limit: int) -> List[float]:
    _check(isinstance(raw, list) and len(raw) <= limit, f"{name} must be a list of at most {limit} numbers")
    return [_number(v, name, -10 ** 7, 10 ** 7) for v in raw]


def _size(raw: Dict[str, Any], prefix: str) -> Dict[str, int]:
    return {
        "width": _integer(raw.get("width"), f"{prefix} width", 0, 10 ** 6),
        "height": _integer(raw.get("height"), f"{prefix} height", 0, 10 ** 6),
        "duration_ms": _integer(raw.get("duration_ms"), f"{prefix} duration_ms", 0, 10 ** 8),
    }


def _describe_output(raw: Any, prefix: str) -> Dict[str, Any]:
    _check(isinstance(raw, dict), f"{prefix} output must be a dict")
    task = _text(raw.get("task"), f"{prefix} task", 64)
    _check(task in florence_core.CAPTION_TASKS, f"{prefix} task is not a caption task")
    return {"description": _text(raw.get("description"), f"{prefix} description", MAX_TEXT_CHARS),
            "task": task, **_size(raw, prefix)}


def _ocr_output(raw: Any, prefix: str) -> Dict[str, Any]:
    _check(isinstance(raw, dict), f"{prefix} output must be a dict")
    lines = raw.get("lines")
    _check(isinstance(lines, list) and len(lines) <= MAX_OCR_LINES, f"{prefix} lines")
    clean_lines = []
    for i, line in enumerate(lines):
        _check(isinstance(line, dict), f"{prefix} line {i} must be a dict")
        clean_lines.append({
            "text": _text(line.get("text"), f"{prefix} line {i} text", MAX_LINE_TEXT_CHARS),
            "quad_box": _coordinates(line.get("quad_box"), f"{prefix} line {i} quad_box", 16),
            "bbox": _coordinates(line.get("bbox"), f"{prefix} line {i} bbox", 4),
        })
    return {"text": _text(raw.get("text"), f"{prefix} text", MAX_TEXT_CHARS), "lines": clean_lines,
            **_size(raw, prefix)}


def _image_result(raw: Any, index: int) -> Dict[str, Any]:
    prefix = f"image {index}"
    _check(isinstance(raw, dict), f"{prefix} must be a dict")
    image_id = _text(raw.get("id"), f"{prefix} id", MAX_ID_CHARS)
    operation = raw.get("operation")
    _check(operation in OPERATIONS, f"{prefix} operation")
    ok = raw.get("ok")
    _check(isinstance(ok, bool), f"{prefix} ok must be a boolean")
    if not ok:
        error = raw.get("error")
        _check(isinstance(error, dict), f"{prefix} error must be a dict")
        _check(error.get("code") in ERROR_CODES, f"{prefix} error code {error.get('code')!r}")
        return {"id": image_id, "operation": operation, "ok": False,
                "error": {"code": error["code"],
                          "message": _text(error.get("message"), f"{prefix} error message", MAX_ERROR_CHARS)}}
    output = (_describe_output if operation == "describe" else _ocr_output)(raw.get("output"), prefix)
    return {"id": image_id, "operation": operation, "ok": True, "output": output}


def parse_response(raw: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(result, usage) of a finished call; raises ProtocolError on anything unexpected"""
    _check(isinstance(raw, dict), "the response must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION, f"response protocol {raw.get('protocol')!r}")
    result, usage = raw.get("result"), raw.get("usage")
    _check(isinstance(result, dict) and isinstance(usage, dict), "result and usage must be dicts")

    images = result.get("images")
    _check(isinstance(images, list) and 0 < len(images) <= MAX_IMAGES, "images")
    clean_images = [_image_result(image, i) for i, image in enumerate(images)]
    _check(len({image["id"] for image in clean_images}) == len(clean_images), "image ids must be unique")
    clean_result = {
        "images": clean_images,
        "model": _text(result.get("model"), "model", 128),
        "revision": _text(result.get("revision"), "revision", 64),
    }

    clean_usage: Dict[str, Any] = {name: _number(usage.get(name), name, 0, 10 ** 11) for name in _USAGE_NUMBERS}
    _check(clean_usage["exec_ended_unix"] >= clean_usage["exec_started_unix"], "exec_ended before exec_started")
    clean_usage["container_id"] = _text(usage.get("container_id"), "container_id", MAX_ID_CHARS)
    for name in ("gpu", "model", "compute_type", "fingerprint"):
        clean_usage[name] = _text(usage.get(name), name, 128, optional=True)
    clean_usage["images"] = _integer(usage.get("images"), "usage images", 0, MAX_IMAGES)
    _check(usage.get("protocol") == PROTOCOL_VERSION, "usage protocol")
    clean_usage["protocol"] = PROTOCOL_VERSION
    return clean_result, clean_usage
