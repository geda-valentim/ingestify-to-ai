"""
The Docling PDF conversion, shared by every engine that runs Docling.

The local converter (workers.converter.DoclingConverter) and the remote
document_conversion app both build their DocumentConverter and turn its result
into markdown + metadata here, so a page converted locally or remotely gives the
same output. Standard library only at import: docling is imported inside the
functions that need it, and nothing here reads Ingestify's settings, database or
Redis, so it runs inside a remote container as is. Callers pass every setting
explicitly (flags, device, threads, images_scale, document_timeout).

ImportError propagates when docling is missing: the caller decides what that means
(the local converter keeps `converter is None` and fails the conversion).
"""

import logging
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# preset -> (ocr, images, table structure); the names are shared.schemas.DOCLING_PRESETS.
PRESET_FLAGS = {
    "fast": (False, False, True),
    "balanced": (False, True, True),
    "quality": (True, True, True),
}

FORMAT_MAP = {
    '.pdf': 'pdf',
    '.docx': 'docx',
    '.doc': 'doc',
    '.html': 'html',
    '.htm': 'html',
    '.pptx': 'pptx',
    '.ppt': 'ppt',
    '.xlsx': 'xlsx',
    '.xls': 'xls',
    '.rtf': 'rtf',
    '.odt': 'odt',
    '.md': 'markdown',
}

# Under whichever name this docling has. docling >= 2.9x calls it
# ThreadedDoclingParseDocumentBackend (its default); the old DoclingParseDocumentBackend
# name is now a deprecated alias that warns on every document and that PdfFormatOption's
# validators do not recognise. docling 2.87 only has the old name.
_PARSE_BACKENDS = ("ThreadedDoclingParseDocumentBackend", "DoclingParseDocumentBackend",
                   "DoclingParseV2DocumentBackend")


def detect_format(file_path: Path) -> str:
    """Document format from the file extension ('unknown' otherwise)."""
    return FORMAT_MAP.get(Path(file_path).suffix.lower(), 'unknown')


def count_words(text: str) -> int:
    return len(text.split())


def build_metadata(markdown: str, *, doc_format: str, size_bytes: int, title: str) -> Dict[str, Any]:
    """The `metadata` of a conversion result (the same keys local and remote)."""
    return {
        "pages": None,  # Docling may provide this
        "words": count_words(markdown),
        "format": doc_format,
        "size_bytes": size_bytes,
        "title": title,
        "author": None,
    }


def docling_version() -> Optional[str]:
    """The installed docling distribution version, None when it is not installed."""
    try:
        from importlib.metadata import version

        return version("docling")
    except Exception:  # noqa: BLE001
        return None


def import_docling() -> None:
    """Raise ImportError now when docling (its converter module) cannot be imported."""
    from docling.document_converter import DocumentConverter  # noqa: F401


def parse_backend() -> Tuple[Any, str]:
    """(docling-parse backend class or None, its short name or 'default')."""
    import importlib

    try:
        module = importlib.import_module("docling.backend.docling_parse_backend")
    except ImportError:
        module = None  # docling's own default backend
    for name in _PARSE_BACKENDS:
        backend = getattr(module, name, None)
        if backend is not None:
            return backend, name.removesuffix("DocumentBackend")
    return None, "default"


def pipeline_options(*, ocr: bool, tables: bool, images: bool, picture_images: bool = False,
                     images_scale: Optional[float] = None, document_timeout: Optional[float] = None):
    """
    PdfPipelineOptions for these flags. `images_scale` is applied only with
    picture_images (image_mode=referenced): without it docling keeps its own scale,
    so image_mode=none costs and converts exactly as before. None for
    `document_timeout` keeps docling's default.
    """
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    options = PdfPipelineOptions()
    options.do_ocr = ocr  # Disable OCR for speed (digital PDFs only)
    options.do_table_structure = tables  # Disable if no tables
    options.generate_picture_images = images or picture_images  # Disable image extraction for speed
    if picture_images and images_scale is not None:
        # Resolution of the stored picture assets (image_mode=referenced only)
        options.images_scale = float(images_scale)
    if document_timeout is not None:
        options.document_timeout = float(document_timeout)
    return options


def apply_accelerator(options, *, device: str, num_threads: int, log: Optional[logging.Logger] = None) -> str:
    """
    Set options.accelerator_options to (device, num_threads); returns "device/threads",
    or "default" when this docling cannot take them (it then keeps its own device
    default). A docling failure here never stops the conversion: an older docling
    without AcceleratorOptions still converts.
    """
    log = log or logger
    try:
        try:
            from docling.datamodel.accelerator_options import AcceleratorOptions
        except ImportError:
            # Older docling re-exports it from pipeline_options.
            from docling.datamodel.pipeline_options import AcceleratorOptions

        options.accelerator_options = AcceleratorOptions(device=device, num_threads=num_threads)
        log.info("Docling accelerator: device=%s num_threads=%s", device, num_threads)
        return f"{device}/{num_threads}"
    except Exception as e:
        log.warning("Could not set docling accelerator options (%s); docling will use its own device default", e)
        return "default"


def document_converter(options) -> Tuple[Any, Any, str]:
    """(DocumentConverter for PDFs with `options`, InputFormat.PDF, parse backend name)."""
    from docling.document_converter import DocumentConverter, InputFormat, PdfFormatOption

    backend, backend_name = parse_backend()
    if backend:
        format_option = PdfFormatOption(pipeline_options=options, backend=backend)
    else:
        # Fallback: use default backend with pipeline options
        format_option = PdfFormatOption(pipeline_options=options)
    return DocumentConverter(format_options={InputFormat.PDF: format_option}), InputFormat.PDF, backend_name


def build_converter(*, ocr: bool, tables: bool, images: bool, device: str, num_threads: int,
                    picture_images: bool = False, images_scale: Optional[float] = None,
                    document_timeout: Optional[float] = None, log: Optional[logging.Logger] = None):
    """
    One call for an engine that has every setting at hand (the remote app):
    -> (DocumentConverter, InputFormat.PDF, backend name, accelerator).
    """
    import_docling()
    options = pipeline_options(ocr=ocr, tables=tables, images=images, picture_images=picture_images,
                               images_scale=images_scale, document_timeout=document_timeout)
    accelerator = apply_accelerator(options, device=device, num_threads=num_threads, log=log)
    converter, pdf_format, backend_name = document_converter(options)
    return converter, pdf_format, backend_name, accelerator


def markdown_of(document) -> str:
    """The markdown of a DoclingDocument (no image assets: placeholders, as the local default)."""
    return document.export_to_markdown()


def document_to_dict(document) -> Dict[str, Any]:
    return document.export_to_dict()


def document_from_dict(data: Dict[str, Any]):
    """A DoclingDocument back from document_to_dict (what a remote engine may ship)."""
    from docling_core.types.doc import DoclingDocument

    return DoclingDocument.model_validate(data)


def convert(converter, file_path: Path):
    """Run docling on one file -> its ConversionResult (raises what docling raises)."""
    return converter.convert(str(file_path))


def convert_to_markdown(converter, file_path: Path) -> Dict[str, Any]:
    """
    Convert one file without image assets -> {"markdown", "metadata"}, exactly
    what the local converter answers for a job without image_mode / figures.
    """
    file_path = Path(file_path)
    result = convert(converter, file_path)
    markdown = markdown_of(result.document)
    return {
        "markdown": markdown,
        "metadata": build_metadata(markdown, doc_format=detect_format(file_path),
                                   size_bytes=file_path.stat().st_size, title=file_path.stem),
    }
