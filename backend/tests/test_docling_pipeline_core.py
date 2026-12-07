"""
workers.engines.docling_pipeline_core: the Docling build + convert shared by the
local converter and the remote document_conversion app.

- the module imports nothing of Ingestify (shared.*) nor docling at import time;
- the local DoclingConverter builds exactly the pipeline options the core builds
  from the same flags (every preset, with and without picture images);
- with docling models available (opt-in, as test_conversion_assets.py's
  real-docling test): the local markdown equals the core's, and equals the
  markdown of the document after export_to_dict -> model_validate, on PDFs with
  a table and pictures.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from shared.config import get_settings
from tests import _pdf_samples
from tests.test_conversion_assets import _docling_models_available
from workers import converter as converter_module
from workers.converter import DoclingConverter
from workers.engines import docling_pipeline_core as core

BACKEND = Path(__file__).resolve().parents[1]


def test_the_core_imports_neither_ingestify_nor_docling():
    probe = (
        "import json, sys\n"
        "import workers.engines.docling_pipeline_core\n"
        "print(json.dumps(sorted(m for m in sys.modules if m == 'shared' or m.startswith('shared.')\n"
        "      or m.split('.')[0] in ('docling', 'docling_core', 'torch', 'redis', 'sqlalchemy', 'celery'))))\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=BACKEND, env={**os.environ, "PYTHONPATH": str(BACKEND)},
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []


def test_presets_and_formats_are_the_local_ones():
    assert converter_module._PRESET_FLAGS is core.PRESET_FLAGS
    assert core.PRESET_FLAGS == {"fast": (False, False, True), "balanced": (False, True, True),
                                 "quality": (True, True, True)}
    assert core.detect_format(Path("a.PDF")) == "pdf" and core.detect_format(Path("a.xyz")) == "unknown"
    assert DoclingConverter.detect_format(None, Path("x.htm")) == "html"


class _FakeDocling:
    def __init__(self, markdown):
        self.markdown = markdown

    def convert(self, source):
        assert isinstance(source, str)
        return SimpleNamespace(status=SimpleNamespace(value="success"), input=SimpleNamespace(page_count=1),
                               errors=[], document=SimpleNamespace(export_to_markdown=lambda: self.markdown))


def test_local_and_core_answer_the_same_result_for_a_plain_page(tmp_path):
    source = tmp_path / "page_0001.pdf"
    source.write_bytes(_pdf_samples.table_and_picture_pdf())
    fake = _FakeDocling("# Relatorio\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n<!-- image -->")
    local = DoclingConverter.__new__(DoclingConverter)
    local.converter, local.import_error, local._pdf_format = fake, None, "pdf"

    assert local.convert_to_markdown(source, {}) == core.convert_to_markdown(fake, source)
    assert core.convert_to_markdown(fake, source)["metadata"] == {
        "pages": None, "words": 16, "format": "pdf", "size_bytes": source.stat().st_size,
        "title": "page_0001", "author": None}


def _options(document_converter):
    from docling.document_converter import InputFormat

    return document_converter.format_to_options[InputFormat.PDF]


@pytest.mark.parametrize("preset", sorted(core.PRESET_FLAGS))
@pytest.mark.parametrize("picture_images", [False, True])
def test_the_local_converter_builds_what_the_core_builds(preset, picture_images, monkeypatch):
    pytest.importorskip("docling")
    monkeypatch.setenv("DEVICE", "cpu")
    get_settings.cache_clear()
    try:
        ocr, images, tables = core.PRESET_FLAGS[preset]
        local = DoclingConverter(enable_ocr=ocr, enable_table_structure=tables, enable_images=images,
                                 picture_images=picture_images)
        settings = get_settings()
        remote, pdf_format, backend_name, accelerator = core.build_converter(
            ocr=ocr, tables=tables, images=images, picture_images=picture_images,
            images_scale=settings.conversion_images_scale if picture_images else None,
            device="cpu", num_threads=settings.docling_num_threads)
    finally:
        get_settings.cache_clear()

    assert local.converter is not None and local._pdf_format == pdf_format
    assert local.accelerator == accelerator
    assert type(_options(local.converter).backend) is type(_options(remote).backend)
    assert _options(local.converter).backend == _options(remote).backend
    assert backend_name != "default"
    assert (_options(local.converter).pipeline_options.model_dump()
            == _options(remote).pipeline_options.model_dump())


def test_document_timeout_and_scale_are_left_to_docling_unless_given():
    pytest.importorskip("docling")
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    default = PdfPipelineOptions()
    plain = core.pipeline_options(ocr=False, tables=True, images=True, images_scale=4.0)
    assert plain.images_scale == default.images_scale  # only picture_images changes the scale
    assert plain.document_timeout == default.document_timeout
    tuned = core.pipeline_options(ocr=False, tables=True, images=False, picture_images=True, images_scale=1.5,
                                  document_timeout=90)
    assert (tuned.images_scale, tuned.document_timeout, tuned.generate_picture_images) == (1.5, 90.0, True)


def test_docling_version_is_the_installed_distribution():
    pytest.importorskip("docling")
    from importlib.metadata import version

    assert core.docling_version() == version("docling")


@pytest.mark.skipif(not _docling_models_available(), reason="docling models not available (opt-in test)")
@pytest.mark.parametrize("sample,preset", [
    ("table_and_picture_pdf", "balanced"),
    ("table_and_picture_pdf", "fast"),
    ("course_pdf", "balanced"),
])
def test_real_docling_markdown_survives_the_document_round_trip(sample, preset, tmp_path, monkeypatch):
    monkeypatch.setenv("DEVICE", os.environ.get("DEVICE", "cpu"))
    get_settings.cache_clear()
    try:
        source = tmp_path / f"{sample}.pdf"
        source.write_bytes(getattr(_pdf_samples, sample)())
        ocr, images, tables = core.PRESET_FLAGS[preset]
        local = DoclingConverter(enable_ocr=ocr, enable_table_structure=tables, enable_images=images)
        assert local.converter is not None

        local_result = local.convert_to_markdown(source, {})
        result = core.convert(local.converter, source)
    finally:
        get_settings.cache_clear()

    document = result.document
    if sample == "table_and_picture_pdf":
        # Otherwise the parity below would be vacuous
        assert len(document.tables) >= 1 and len(document.pictures) >= 1
        assert "Caderno" in local_result["markdown"] and "48.00" in local_result["markdown"]
    else:
        assert len(document.pictures) >= 1

    markdown = core.markdown_of(document)
    assert markdown == local_result["markdown"]
    restored = core.document_from_dict(json.loads(json.dumps(core.document_to_dict(document))))
    assert core.markdown_of(restored) == markdown
