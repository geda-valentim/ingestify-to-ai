"""
What the Modal Docling container does with one request (docling-remote, D3).

Kept apart from docling_app.py so it can be tested without `modal`: the deployed
class only builds and warms a converter and hands each request here, with the
account's state Dict and its own container id. It mirrors vision_runner.py:

    1. validate the request (docling_protocol.py), refuse a second spawn of the same
       attempt (put-if-absent of attempt:{key} -> container id)
    2. stop if the request's deadline passed or the worker set cancel:{key}
    3. write the PDF to a temp file named like the local page file (page_0001.pdf),
       take the converter of the request's flags (built once per container and key)
       and convert it with docling_pipeline_core - the local worker's own code path,
       so markdown and metadata match a local conversion of the same page
    4. a PDF docling cannot convert answers ok=False (CONVERSION_FAILED); CUDA and
       memory failures fail the call (they are the engine's), and so does a converter
       the container cannot build (its models are loaded when it is built)
    5. answer the result plus usage: exec interval, cold start (first input of the
       container only), container id, GPU, model, fingerprint, pages, docling version
"""

import os
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from workers.engines import docling_pipeline_core as core
from workers.engines.modal_apps import docling_protocol as protocol

# Converters kept per container (one per flag set), like DOCLING_CONVERTER_CACHE_SIZE locally
CONVERTER_CACHE_SIZE = 3


_ENGINE_WORDS = ("out of memory", "cuda", "cublas", "cudnn", "nccl", "device-side")


class Cancelled(RuntimeError):
    """Stopped on purpose: the deadline passed or the worker asked to stop"""


class DeviceUnavailable(RuntimeError):
    """The container has no usable GPU: docling would silently convert on the CPU"""


def is_engine_failure(exc: BaseException) -> bool:
    """
    CUDA or memory trouble: the call fails (blames the engine) instead of the PDF.
    docling wraps a pipeline failure in a ConversionError whose text carries the
    page errors ("... Errors: CUDA out of memory"), and may chain the original
    exception: the whole chain is read.
    """
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, MemoryError):
            return True
        text = f"{type(exc).__name__} {exc}".lower()
        if any(word in text for word in _ENGINE_WORDS):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def require_cuda(torch_module=None) -> str:
    """
    The local worker treats an unsatisfiable DEVICE=cuda as a hard error; docling
    itself falls back to the CPU with a log line. The container refuses to start
    instead, so a broken GPU never answers `ready` while converting on the CPU.
    """
    if torch_module is None:
        import torch as torch_module
    if not torch_module.cuda.is_available():
        raise DeviceUnavailable("CUDA is not available in this container: refusing to convert on the CPU")
    return torch_module.cuda.get_device_name(0)


class ConverterCache:
    """At most `size` docling converters, keyed by docling_protocol.converter_key (LRU)"""

    def __init__(self, build: Callable[[Dict[str, Any]], Any], size: int = CONVERTER_CACHE_SIZE):
        self._build, self._size = build, size
        self._items: "OrderedDict[tuple, Any]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, options: Dict[str, Any]):
        key = protocol.converter_key(options)
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
            converter = self._build(options)
            self._items[key] = converter
            while len(self._items) > self._size:
                self._items.popitem(last=False)
            return converter

    def __len__(self) -> int:
        return len(self._items)


def build_converter(options: Dict[str, Any], *, device: str = "cuda"):
    """The DocumentConverter for one request's flags, as docling_pipeline_core builds it"""
    converter, _pdf_format, _backend, accelerator = core.build_converter(
        ocr=options["ocr"], tables=options["tables"], images=options["images"], device=device,
        num_threads=options["num_threads"], picture_images=options["picture_images"],
        images_scale=options["images_scale"], document_timeout=options["document_timeout"])
    if accelerator == "default":
        # docling could not take the device: it would pick its own (maybe the CPU)
        raise DeviceUnavailable(f"docling did not accept device={device}")
    # docling builds its pipeline (and loads the layout, table and OCR models) on the
    # first convert: load them here, so a model that cannot load fails the build (the
    # engine's failure) and not the conversion of a page (RapidOCR still opens its
    # ONNX sessions on first use; the image build checks those, docling_weights)
    initialize = getattr(converter, "initialize_pipeline", None)
    if initialize is not None:
        from docling.datamodel.base_models import InputFormat
        initialize(InputFormat.PDF)
    return converter


def warm_options(num_threads: int = protocol.DEFAULT_NUM_THREADS) -> Dict[str, Any]:
    """The request options of the warm-up and the control probe (the `balanced` preset)"""
    return protocol.clean_options(dict(protocol.WARM_FLAGS, num_threads=num_threads, filename="warmup.pdf"))


def page_count(result) -> int:
    pages = getattr(result, "pages", None)
    if pages is not None:
        try:
            return len(pages)
        except TypeError:
            pass
    document = getattr(result, "document", None)
    try:
        return int(document.num_pages())
    except Exception:  # noqa: BLE001 - a count is telemetry, never a failure
        return 0


def convert_file(converter, path: Path) -> Dict[str, Any]:
    """docling_pipeline_core.convert_to_markdown, plus the page count of the result"""
    result = core.convert(converter, path)
    markdown = core.markdown_of(result.document)
    return {
        "markdown": markdown,
        "metadata": core.build_metadata(markdown, doc_format=core.detect_format(path),
                                        size_bytes=path.stat().st_size, title=path.stem),
        "page_count": page_count(result),
    }


def handle(request_raw: Any, *, converters: ConverterCache, state, container_id: str, call_id: Optional[str],
           cold_start_seconds: float, gpu: str, fingerprint: str, convert: Optional[Callable] = None,
           docling_version: Optional[str] = None, clock: Callable[[], float] = time.time,
           tmp_dir: Optional[str] = None) -> Dict[str, Any]:
    request = protocol.parse_request(request_raw)
    key = request["attempt_key"]
    options = request["options"]
    started = clock()

    if state is not None:
        entry = {"container_id": container_id, "call_id": call_id, "started_unix": started}
        if not state.put(protocol.attempt_entry(key), entry, skip_if_exists=True):
            existing = state.get(protocol.attempt_entry(key)) or {}
            if existing.get("call_id") != call_id:
                raise RuntimeError(f"{protocol.DUPLICATE_PREFIX} attempt {key} already ran in "
                                   f"{existing.get('container_id')}")

    if started >= request["deadline_unix"]:
        raise Cancelled("CANCELLED: the deadline passed before the conversion")
    if state is not None:
        try:
            cancelled = bool(state.get(protocol.cancel_entry(key)))
        except Exception:  # noqa: BLE001 - the provider's own cancel() still applies
            cancelled = False
        if cancelled:
            raise Cancelled("CANCELLED: the worker asked to stop before the conversion")

    convert = convert or convert_file
    version = docling_version or core.docling_version()
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        path = Path(work) / options["filename"]
        path.write_bytes(request.pop("pdf"))
        # Outside the try: a converter this container cannot build (a model it cannot
        # load, an OCR runtime that fails to start) is the engine's failure, never the
        # page's - the call fails, the worker counts it against the engine and requeues
        # the page
        converter = converters.get(options)
        try:
            converted = convert(converter, path)
            result = {"ok": True, "markdown": converted["markdown"], "metadata": converted["metadata"],
                      "page_count": int(converted.get("page_count") or 0)}
        except Exception as exc:  # noqa: BLE001 - sorted below
            if is_engine_failure(exc):
                raise
            result = {"ok": False, "page_count": 0,
                      "error": {"code": "CONVERSION_FAILED",
                                "message": f"{type(exc).__name__}: {exc}"[:protocol.MAX_ERROR_CHARS]}}
        finally:
            path.unlink(missing_ok=True)

    ended = clock()
    result["docling_version"] = version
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
        "docling_version": version,
        "pages": result["page_count"],
        "protocol": protocol.PROTOCOL_VERSION,
    }
    return protocol.build_response(result, usage)


def warmup_pdf(text: str = "Ingestify Docling warm-up page") -> bytes:
    """A valid one-page PDF with one line of text (no dependency): the warm-up and probe input"""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 18 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def container_id() -> str:
    """The Modal task (container) id, or a stand-in outside Modal"""
    return os.environ.get("MODAL_TASK_ID") or f"local-{os.getpid()}"
