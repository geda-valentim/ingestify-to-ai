"""
The wire contract between worker-remote and the deployed Modal Docling app,
ingestify-docling (docling-remote, D3). It mirrors protocol.py (Whisper's) and
vision_protocol.py:

    - plain dicts of primitives, validated on both sides with hard size limits;
      the worker never trusts the container's output beyond what is checked here
    - the container writes `attempt:{attempt_key}` into the account's state Dict
      (put-if-absent) before it starts, so a second spawn of the same attempt
      refuses to run, and the container is known even when the call dies
    - the worker sets `cancel:{attempt_key}`; the container checks it, and the
      request's deadline, before it converts

One call carries one PDF (a page of a split document: pricing's max_pages is 1).
The request names the docling flags of the job's preset; picture images (the
image assets of image_mode=referenced) are refused, because the response has no
channel for them - such pages stay on the local worker. A PDF docling cannot
convert is answered with ok=False and an error code, so the worker fails the
page without blaming the engine; anything else (CUDA, out of memory) fails the
call.

Standard library only: both sides import it, and the image build runs it
before anything else is installed (docling_weights.py reads the pins below).
"""

import re
from typing import Any, Dict, Optional, Tuple, Union

PROTOCOL_VERSION = 1

APP_NAME = "ingestify-docling"
CLS_NAME = "DoclingRunner"
METHOD = "run"
META_FUNCTION = "meta"
STATE_DICT = "ingestify-docling-state"
DEPLOYMENT_KEY = "deployment"

# The docling the image installs: exactly requirements-base.txt's (the local worker's).
# tests/test_modal_docling_app.py checks these against requirements-base.txt and the lock.
DOCLING_VERSION = "2.156.0"
DOCLING_VERSIONS = {
    "docling": DOCLING_VERSION,
    "docling-core": "2.109.0",
    "docling-parse": "7.28.0",
    "docling-ibm-models": "4.0.5",
}

# The models docling loads for a PDF, at the snapshots the local worker's Hugging Face
# cache holds (refs/<ref> -> revision). docling asks the layout model at `main` and
# TableFormer at `v2.3.0`; the image downloads the pinned commit and points the ref at
# it, so docling's own lookup (offline) resolves to exactly this commit. `files`: the
# weight files and their sha256 (the LFS object id), checked when the image is built
# and when a container starts.
MODELS = (
    {
        "repo": "docling-project/docling-layout-heron",
        "ref": "main",
        "revision": "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
        "files": {
            "model.safetensors": "00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c",
        },
    },
    {
        "repo": "docling-project/docling-models",
        "ref": "v2.3.0",
        "revision": "fc0f2d45e2218ea24bce5045f58a389aed16dc23",
        "files": {
            "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors":
                "2a7d6c924b3cd12fb99a09280ca9c33a89c5d60b93253617d2e088c1a40374d9",
            "model_artifacts/tableformer/fast/tableformer_fast.safetensors":
                "3119563aab5a7c96fda4d621119b63fd8806272b86c30936d15507616422f718",
        },
    },
)
# RapidOCR (the `quality` preset's OCR, on onnxruntime): the models ship inside the
# rapidocr wheel (hash-pinned by the lock); their sha256 are rapidocr's own
# default_models.yaml values, checked again when the image is built.
RAPIDOCR_MODELS = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
}

# What the deploy spec records as the model (apps.DOCLING.model): the layout model,
# plus the docling version the fingerprint covers
MODEL_REPO = MODELS[0]["repo"]
MODEL_REVISION = MODELS[0]["revision"]
MODEL_NAME = f"docling-{DOCLING_VERSION}"
COMPUTE_TYPE = "float32"  # docling's own default on CUDA; the local worker sets none either
# HF_HOME of the image: the cache docling's snapshot_download reads, offline
MODEL_CACHE_DIR = "/models/huggingface"
# What the bake wrote: pinned models, file hashes, installed versions (meta() returns it)
MANIFEST_PATH = "/models/docling-manifest.json"

# The `balanced` preset (docling_pipeline_core.PRESET_FLAGS): what @enter builds and warms.
# A converter is built per converter_key, which includes num_threads and document_timeout:
# a caller that varies either per page (e.g. a timeout from the remaining budget) reloads
# the models on every page. Send DEFAULT_NUM_THREADS and a fixed document_timeout.
WARM_FLAGS = {"ocr": False, "tables": True, "images": True}
DEFAULT_NUM_THREADS = 4  # DOCLING_NUM_THREADS of the local worker

# Limits. Pricing (feature_settings.document_conversion.max_pages, default 1) keeps a
# call to one page; these are the hard bounds of the wire format.
MAX_PDF_BYTES = 32 * 1024 * 1024  # page PDFs: p50 33 KB, p95 269 KB, p99 717 KB
MAX_PAGES = 1000
MAX_FILENAME_CHARS = 64
MAX_ID_CHARS = 128
MAX_MARKDOWN_CHARS = 4_000_000
MAX_ERROR_CHARS = 2_000
MAX_THREADS = 64
MAX_DOCUMENT_TIMEOUT = 3600.0

# The error codes of a PDF the container could not convert (ok=False): never the
# engine's fault. Anything else fails the call.
ERROR_CODES = ("CONVERSION_FAILED", "INVALID_PDF")

_FLAGS = ("ocr", "tables", "images", "picture_images")
_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$")
METADATA_FORMATS = ("pdf",)

# Same prefix as protocol.py: classify_error() matches it in the provider's error text
DUPLICATE_PREFIX = "DUPLICATE_ATTEMPT:"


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


def _flag(value, name: str) -> bool:
    _check(isinstance(value, bool), f"{name} must be a boolean")
    return value


def clean_options(options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    The conversion options of a request, allowlisted and bounded:

        ocr, tables, images     the preset's docling flags (required)
        picture_images          must be false: image assets stay local
        images_scale            None (docling's default) or 0.1..10 (only with picture_images)
        num_threads             docling's CPU threads, 1..64 (default 4)
        document_timeout        None (docling's default) or 1..3600 seconds
        filename                the page file's name (title of the metadata), page_0001.pdf
    """
    raw = options or {}
    clean: Dict[str, Any] = {name: _flag(raw.get(name), name) for name in ("ocr", "tables", "images")}
    clean["picture_images"] = _flag(raw.get("picture_images", False), "picture_images")
    _check(not clean["picture_images"], "picture_images needs the image assets: such a page stays local")
    scale = raw.get("images_scale")
    clean["images_scale"] = None if scale is None else _number(scale, "images_scale", 0.1, 10.0)
    clean["num_threads"] = _integer(raw.get("num_threads", DEFAULT_NUM_THREADS), "num_threads", 1, MAX_THREADS)
    timeout = raw.get("document_timeout")
    clean["document_timeout"] = None if timeout is None else _number(timeout, "document_timeout", 1,
                                                                     MAX_DOCUMENT_TIMEOUT)
    name = _text(raw.get("filename", "document.pdf"), "filename", MAX_FILENAME_CHARS)
    _check(bool(_FILENAME.match(name)) and ".." not in name, "filename must look like page_0001.pdf")
    clean["filename"] = name
    return clean


def converter_key(options: Dict[str, Any]) -> Tuple:
    """What makes two converters differ (the container caches one per key)"""
    return (options["ocr"], options["tables"], options["images"], options["picture_images"],
            options["images_scale"], options["num_threads"], options["document_timeout"])


# --- request: worker -> container -------------------------------------------------------


def build_request(*, attempt_key: str, media: Union[bytes, bytearray], suffix: str = ".pdf",
                  options: Optional[Dict[str, Any]] = None, deadline_unix: float,
                  max_media_bytes: int = MAX_PDF_BYTES, live: bool = False) -> Dict[str, Any]:
    """
    The request of one call: `media` is the PDF's bytes. The signature is the
    Whisper protocol's, so ModalAdapter.execute() sends either.
    """
    request = {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": attempt_key,
        "options": clean_options(options),
        "deadline_unix": float(deadline_unix),
        "live": bool(live),
        "suffix": suffix,
        "pdf": bytes(media) if isinstance(media, bytearray) else media,
    }
    parse_request(request, max_media_bytes=max_media_bytes)
    return request


def parse_request(raw: Any, max_media_bytes: int = MAX_PDF_BYTES) -> Dict[str, Any]:
    _check(isinstance(raw, dict), "the request must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION,
           f"protocol {raw.get('protocol')!r} is not {PROTOCOL_VERSION}: redeploy the app")
    key = _text(raw.get("attempt_key"), "attempt_key", MAX_ID_CHARS)
    _check(bool(key), "attempt_key is empty")
    _check(raw.get("live", False) is False, "the Docling app has no live output")
    _check(raw.get("suffix", ".pdf") == ".pdf", "the Docling app converts PDFs only")
    data = raw.get("pdf")
    _check(isinstance(data, (bytes, bytearray)), "pdf must be bytes")
    limit = min(int(max_media_bytes), MAX_PDF_BYTES)
    _check(0 < len(data) <= limit, f"pdf must be 1..{limit} bytes")
    _check(bytes(data[:5]) == b"%PDF-", "pdf does not start with %PDF-")
    return {
        "protocol": PROTOCOL_VERSION,
        "attempt_key": key,
        "options": clean_options(raw.get("options")),
        "deadline_unix": _number(raw.get("deadline_unix"), "deadline_unix", 0, 10 ** 11),
        "live": False,
        "suffix": ".pdf",
        "pdf": data if isinstance(data, bytes) else bytes(data),
    }


# --- response: container -> worker ------------------------------------------------------

_USAGE_NUMBERS = ("exec_started_unix", "exec_ended_unix", "exec_seconds", "cold_start_seconds")


def build_response(result: Dict[str, Any], usage: Dict[str, Any]) -> Dict[str, Any]:
    return {"protocol": PROTOCOL_VERSION, "result": result, "usage": usage}


def _metadata(raw: Any) -> Dict[str, Any]:
    """docling_pipeline_core.build_metadata's keys, exactly"""
    _check(isinstance(raw, dict), "metadata must be a dict")
    pages = raw.get("pages")
    _check(raw.get("format") in METADATA_FORMATS, "metadata format")
    return {
        "pages": None if pages is None else _integer(pages, "metadata pages", 0, MAX_PAGES),
        "words": _integer(raw.get("words"), "metadata words", 0, MAX_MARKDOWN_CHARS),
        "format": raw["format"],
        "size_bytes": _integer(raw.get("size_bytes"), "metadata size_bytes", 1, MAX_PDF_BYTES),
        "title": _text(raw.get("title"), "metadata title", MAX_FILENAME_CHARS),
        "author": _text(raw.get("author"), "metadata author", 512, optional=True),
    }


def parse_response(raw: Any) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """(result, usage) of a finished call; raises ProtocolError on anything unexpected"""
    _check(isinstance(raw, dict), "the response must be a dict")
    _check(raw.get("protocol") == PROTOCOL_VERSION, f"response protocol {raw.get('protocol')!r}")
    result, usage = raw.get("result"), raw.get("usage")
    _check(isinstance(result, dict) and isinstance(usage, dict), "result and usage must be dicts")

    ok = result.get("ok")
    _check(isinstance(ok, bool), "ok must be a boolean")
    clean: Dict[str, Any] = {
        "ok": ok,
        "docling_version": _text(result.get("docling_version"), "docling_version", 32),
        "page_count": _integer(result.get("page_count"), "page_count", 0, MAX_PAGES),
    }
    if ok:
        clean["markdown"] = _text(result.get("markdown"), "markdown", MAX_MARKDOWN_CHARS)
        clean["metadata"] = _metadata(result.get("metadata"))
    else:
        error = result.get("error")
        _check(isinstance(error, dict), "error must be a dict")
        _check(error.get("code") in ERROR_CODES, f"error code {error.get('code')!r}")
        clean["error"] = {"code": error["code"],
                          "message": _text(error.get("message"), "error message", MAX_ERROR_CHARS)}

    clean_usage: Dict[str, Any] = {name: _number(usage.get(name), name, 0, 10 ** 11) for name in _USAGE_NUMBERS}
    _check(clean_usage["exec_ended_unix"] >= clean_usage["exec_started_unix"], "exec_ended before exec_started")
    clean_usage["container_id"] = _text(usage.get("container_id"), "container_id", MAX_ID_CHARS)
    for name in ("gpu", "model", "compute_type", "fingerprint", "docling_version"):
        clean_usage[name] = _text(usage.get(name), name, 128, optional=True)
    clean_usage["pages"] = _integer(usage.get("pages"), "usage pages", 0, MAX_PAGES)
    _check(usage.get("protocol") == PROTOCOL_VERSION, "usage protocol")
    clean_usage["protocol"] = PROTOCOL_VERSION
    return clean, clean_usage
