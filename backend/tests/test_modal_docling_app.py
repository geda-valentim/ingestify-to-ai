"""
The Modal Docling app, ingestify-docling (docling-remote, D3).

Nothing here talks to Modal: the deploy runs with a fake `modal` module and a
recorded subprocess. What these tests hold:

    - the app installs exactly the local worker's docling (requirements-base.txt)
      and torch (requirements-cuda.txt), from a fully hashed lock
    - the models are pinned by commit and by sha256; the bake and the container
      start refuse anything else
    - it is a third app: own names, protocol, shipped files and fingerprint, and
      registering it changes nothing the Whisper or vision app ships or hashes
    - its wire protocol validates both ways and refuses picture images
    - the container runner converts with the local worker's code path, keeps a
      converter per flag set, and tells a bad PDF from a broken engine
    - the files it ships are enough to import the app (no shared/, no apps.py)
    - deploy records the docling version; engine control and the catalog offer it
    - no document_conversion item can reach the remote executor yet
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from decimal import Decimal
from importlib import util as importlib_util
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.config import get_settings
from shared.engines import pricing
from shared.engines.capacity import Binding, CapacityError, validate_engine_config
from workers.engines import docling_pipeline_core as core
from workers.engines import remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.base import ExecutionContext
from workers.engines.modal_apps import (apps, docling_files, docling_runner, docling_weights, files, fingerprint,
                                        vision_files)
from workers.engines.modal_apps import docling_protocol as dp

T4 = Binding(gpu_type="T4", workers=1)
L4 = Binding(gpu_type="L4", workers=1)
BACKEND = files.BACKEND_DIR
FEATURE = "document_conversion"
DOCLING_SOURCES = [
    "workers/__init__.py",
    "workers/engines/__init__.py",
    "workers/engines/docling_pipeline_core.py",
    "workers/engines/modal_apps/__init__.py",
    "workers/engines/modal_apps/files.py",
    "workers/engines/modal_apps/docling_files.py",
    "workers/engines/modal_apps/docling_protocol.py",
    "workers/engines/modal_apps/docling_weights.py",
    "workers/engines/modal_apps/docling_runner.py",
    "workers/engines/modal_apps/docling_image.py",
    "workers/engines/modal_apps/docling_app.py",
]
# The fingerprints pinned by tests/test_remote_feature_specs.py (captured before any
# docling-remote change); an empty-config T4 deploy of each
WHISPER_T4 = "990c411708b7f3a04b87fd13e97a832af536236bac78ff5ec340315caacbe30f"
VISION_T4 = "12763ccaa7b2983a35ad623c73cd120c093350c70b07658e824cc1f527cfc728"


def _rel(paths):
    return [Path(p).relative_to(BACKEND).as_posix() for p in paths]


def _pins(path: Path) -> dict:
    pins = {}
    for line in path.read_text().splitlines():
        match = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s\\]+)", line.strip())
        if match:
            pins[re.sub(r"[-_.]+", "-", match.group(1)).lower()] = match.group(2)
    return pins


# --- versions: exactly the local worker's ----------------------------------------------------------


def test_the_docling_pins_are_the_local_workers():
    base = _pins(BACKEND / "requirements-base.txt")
    assert {name: base[name] for name in dp.DOCLING_VERSIONS} == dp.DOCLING_VERSIONS
    assert dp.DOCLING_VERSION == base["docling"] == "2.156.0"
    lock = _pins(docling_files.LOCK_FILE)
    wanted = _pins(docling_files.REQUIREMENTS_IN)
    for name, version in dp.DOCLING_VERSIONS.items():
        assert lock[name] == wanted[name] == version
    # torch is pinned by the CUDA set, not by base (base names no torch on purpose)
    cuda = _pins(BACKEND / "requirements-cuda.txt")
    assert lock["torch"] == f"{cuda['torch']}+cu129" and lock["torchvision"] == f"{cuda['torchvision']}+cu129"
    # The hub/transformers caps of requirements-base.txt hold in the lock too
    assert lock["huggingface-hub"].startswith("1.") and lock["pillow"].split(".")[0] < "13"
    # Every .in pin is what the lock resolved
    assert {name: lock[name] for name in wanted} == wanted


def test_the_docling_lock_is_hashed_and_takes_torch_from_the_cuda_index():
    text = docling_files.LOCK_FILE.read_text()
    assert text.startswith("--index-url https://download.pytorch.org/whl/cu129\n")
    assert files.lock_is_hashed(docling_files.LOCK_FILE)
    assert "\nrapidocr==3.10.0 \\" in text and "\nonnxruntime==1.32.0 \\" in text


def test_the_installed_docling_is_the_pinned_one_where_it_is_installed():
    if core.docling_version() is None:
        pytest.skip("docling is not installed in this image")
    assert core.docling_version() == dp.DOCLING_VERSION


# --- models: pinned by commit and sha256 -----------------------------------------------------------


def test_the_models_are_pinned_by_commit_and_sha256():
    assert [m["repo"] for m in dp.MODELS] == ["docling-project/docling-layout-heron", "docling-project/docling-models"]
    assert [m["ref"] for m in dp.MODELS] == ["main", "v2.3.0"]  # what docling 2.156 asks for
    for model in dp.MODELS:
        assert re.fullmatch(r"[0-9a-f]{40}", model["revision"])
        assert model["files"] and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in model["files"].values())
    assert dp.MODEL_REVISION.startswith("8f39ad3c") and dp.MODELS[1]["revision"].startswith("fc0f2d45")
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in dp.RAPIDOCR_MODELS.values())


def test_the_rapidocr_pins_are_the_wheels_own_hashes():
    """rapidocr's RECORD lists its bundled models with their sha256 (urlsafe base64)"""
    spec = importlib_util.find_spec("rapidocr")
    if spec is None:
        pytest.skip("rapidocr is not installed in this image")
    from importlib.metadata import distribution

    record = {}
    for line in (distribution("rapidocr").read_text("RECORD") or "").splitlines():
        name, digest, _size = line.rsplit(",", 2)
        if name.startswith("rapidocr/models/") and digest.startswith("sha256="):
            record[name.split("/")[-1]] = base64.urlsafe_b64decode(digest[7:] + "=").hex()
    assert {name: record[name] for name in dp.RAPIDOCR_MODELS} == dp.RAPIDOCR_MODELS


def _fake_cache(tmp_path, models=None, corrupt=None):
    """A Hugging Face cache like the bake's: blobs named by sha256, snapshot symlinks, refs"""
    hub = tmp_path / "hf" / "hub"
    for model in models or dp.MODELS:
        root = docling_weights.repo_dir(hub, model["repo"])
        (root / "blobs").mkdir(parents=True, exist_ok=True)
        (root / "refs").mkdir(parents=True, exist_ok=True)
        (root / "refs" / model["ref"]).write_text(model["revision"])
        for name, sha in model["files"].items():
            blob = root / "blobs" / (sha if name != corrupt else "0" * 64)
            blob.write_bytes(b"weights")
            link = root / "snapshots" / model["revision"] / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(os.path.relpath(blob, link.parent))
    return str(tmp_path / "hf")


def test_a_container_start_checks_the_refs_and_blobs_without_hashing(tmp_path):
    cache = _fake_cache(tmp_path)
    found = docling_weights.verify(cache, check_rapidocr=False)
    assert [m["revision"] for m in found["models"]] == [m["revision"] for m in dp.MODELS]
    # The content is not the pinned weights: only hashing (the bake) can tell
    with pytest.raises(docling_weights.WeightsError, match="has sha256"):
        docling_weights.verify(cache, hash_files=True, check_rapidocr=False)


@pytest.mark.parametrize("damage, message", [
    (lambda hub: (docling_weights.repo_dir(hub, dp.MODELS[0]["repo"]) / "refs" / "main").write_text("f" * 40),
     "does not name"),
    (lambda hub: shutil.rmtree(docling_weights.repo_dir(hub, dp.MODELS[1]["repo"]) / "snapshots"),
     "snapshot .* is missing"),
    (lambda hub: (docling_weights.repo_dir(hub, dp.MODELS[0]["repo"]) / "snapshots" / dp.MODELS[0]["revision"]
                  / "model.safetensors").unlink(), "is missing from"),
])
def test_a_changed_cache_is_refused_at_start(tmp_path, damage, message):
    cache = _fake_cache(tmp_path)
    damage(Path(cache) / "hub")
    with pytest.raises(docling_weights.WeightsError, match=message):
        docling_weights.verify(cache, check_rapidocr=False)


def test_another_blob_behind_a_pinned_name_is_refused(tmp_path):
    cache = _fake_cache(tmp_path, corrupt="model.safetensors")
    with pytest.raises(docling_weights.WeightsError, match="model.safetensors has sha256 0000"):
        docling_weights.verify(cache, check_rapidocr=False)


def _real_pins(monkeypatch, tmp_path):
    """Pins whose hashes match content the test can write: the bake hashes for real"""
    import hashlib

    content = {"model.safetensors": b"heron", "model_artifacts/tableformer/fast/x.safetensors": b"tf"}
    models = (
        dict(dp.MODELS[0], files={"model.safetensors": hashlib.sha256(b"heron").hexdigest()}),
        dict(dp.MODELS[1], files={"model_artifacts/tableformer/fast/x.safetensors": hashlib.sha256(b"tf").hexdigest()}),
    )
    monkeypatch.setattr(dp, "MODELS", models)
    ocr_dir = tmp_path / "rapidocr" / "models"
    ocr_dir.mkdir(parents=True)
    (ocr_dir / "det.onnx").write_bytes(b"det")
    monkeypatch.setattr(dp, "RAPIDOCR_MODELS", {"det.onnx": hashlib.sha256(b"det").hexdigest()})
    return models, content, ocr_dir


def test_the_bake_downloads_the_pinned_commits_points_the_refs_and_writes_a_manifest(tmp_path, monkeypatch):
    models, content, ocr_dir = _real_pins(monkeypatch, tmp_path)
    calls = []

    def download(repo, revision, cache_dir):
        calls.append((repo, revision, cache_dir))
        model = next(m for m in models if m["repo"] == repo)
        snapshot = docling_weights.repo_dir(Path(cache_dir), repo) / "snapshots" / revision
        for name in model["files"]:
            (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
            (snapshot / name).write_bytes(content[name])
        return str(snapshot)

    cache, manifest_path = str(tmp_path / "hf"), tmp_path / "manifest.json"
    checked = []
    manifest = docling_weights.bake(cache, str(manifest_path), download=download, rapidocr_dir=ocr_dir,
                                    versions=lambda: dict(dp.DOCLING_VERSIONS, torch="2.13.0+cu129"),
                                    ocr_check=lambda d: checked.append(d) or {"det.onnx": str(d / "det.onnx")})
    assert checked == [ocr_dir] and manifest["ocr_loaded"] == ["det.onnx"]
    assert calls == [(m["repo"], m["revision"], str(Path(cache) / "hub")) for m in models]
    for model in models:
        ref = docling_weights.repo_dir(Path(cache) / "hub", model["repo"]) / "refs" / model["ref"]
        assert ref.read_text() == model["revision"]
    assert manifest["docling_version"] == dp.DOCLING_VERSION and manifest["protocol"] == 1
    assert manifest["rapidocr"] == dp.RAPIDOCR_MODELS
    assert docling_weights.read_manifest(str(manifest_path)) == manifest
    assert docling_weights.read_manifest(str(tmp_path / "absent.json")) == {}


def test_the_bake_fails_on_another_commit_another_blob_or_another_docling(tmp_path, monkeypatch):
    models, content, ocr_dir = _real_pins(monkeypatch, tmp_path)

    def download(repo, revision, cache_dir, *, sha=None, data=None):
        model = next(m for m in models if m["repo"] == repo)
        snapshot = docling_weights.repo_dir(Path(cache_dir), repo) / "snapshots" / (sha or revision)
        for name in model["files"]:
            (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
            (snapshot / name).write_bytes(data or content[name])
        return str(snapshot)

    versions = lambda: dict(dp.DOCLING_VERSIONS)  # noqa: E731
    kwargs = dict(rapidocr_dir=ocr_dir, versions=versions)
    with pytest.raises(docling_weights.WeightsError, match="downloaded"):
        docling_weights.bake(str(tmp_path / "a"), str(tmp_path / "a.json"),
                             download=lambda r, revision, cache_dir: download(r, revision, cache_dir, sha="e" * 40),
                             **kwargs)
    with pytest.raises(docling_weights.WeightsError, match="has sha256"):
        docling_weights.bake(str(tmp_path / "b"), str(tmp_path / "b.json"),
                             download=lambda r, revision, cache_dir: download(r, revision, cache_dir, data=b"evil"),
                             **kwargs)
    with pytest.raises(docling_weights.WeightsError, match="docling 2.87.0 is installed"):
        docling_weights.bake(str(tmp_path / "c"), str(tmp_path / "c.json"), download=download, rapidocr_dir=ocr_dir,
                             versions=lambda: dict(dp.DOCLING_VERSIONS, docling="2.87.0"))
    def ocr_elsewhere(models_dir):
        raise docling_weights.WeightsError("docling's OCR loaded ['/root/.cache/rec.onnx']")

    with pytest.raises(docling_weights.WeightsError, match="OCR loaded"):
        docling_weights.bake(str(tmp_path / "e"), str(tmp_path / "e.json"), download=download,
                             ocr_check=ocr_elsewhere, **kwargs)
    assert not (tmp_path / "e.json").exists()
    (ocr_dir / "det.onnx").write_bytes(b"other")
    with pytest.raises(docling_weights.WeightsError, match="rapidocr: det.onnx has sha256"):
        docling_weights.bake(str(tmp_path / "d"), str(tmp_path / "d.json"), download=download, **kwargs)
    assert not (tmp_path / "d.json").exists()


def _needs_docling_ocr():
    if core.docling_version() is None or importlib_util.find_spec("rapidocr") is None \
            or importlib_util.find_spec("onnxruntime") is None:
        pytest.skip("docling, rapidocr or onnxruntime is not installed in this image")


def test_docling_ocr_loads_exactly_the_bundled_rapidocr_models_offline():
    """
    The real check the image build runs: docling 2.156's default OCR (the `quality`
    preset's) on a bitmap, every connection refused, loads the three pinned ONNX
    files of the rapidocr wheel and nothing else (no download of its own)
    """
    _needs_docling_ocr()
    models_dir = docling_weights.rapidocr_models_dir()
    loaded = docling_weights.check_ocr_offline()
    assert loaded == {name: str(models_dir / name) for name in dp.RAPIDOCR_MODELS}


def test_the_ocr_check_fails_when_docling_loads_other_models(monkeypatch):
    _needs_docling_ocr()
    monkeypatch.setattr(dp, "RAPIDOCR_MODELS", {"PP-OCRv6_det_small.onnx": "0" * 64, "other_rec.onnx": "0" * 64})
    with pytest.raises(docling_weights.WeightsError, match="OCR loaded"):
        docling_weights.check_ocr_offline()


# --- a third app: nothing of Whisper or vision moves ----------------------------------------------


def test_docling_is_a_separate_app_with_its_own_names_files_and_lock():
    app = apps.app_for(FEATURE)
    assert app is apps.DOCLING and app.feature == FEATURE
    assert (app.app_name, app.cls_name, app.method, app.module) == (
        "ingestify-docling", "DoclingRunner", "run", "workers.engines.modal_apps.docling_app")
    assert (app.state_dict, app.live_queue, app.meta_function, app.deployment_key) == (
        "ingestify-docling-state", None, "meta", "deployment")
    assert app.protocol is dp and dp.PROTOCOL_VERSION == 1
    assert _rel(docling_files.SOURCE_FILES) == DOCLING_SOURCES
    assert set(_rel(docling_files.BAKE_FILES)) <= set(DOCLING_SOURCES)
    assert _rel(app.fingerprint_files) == DOCLING_SOURCES + [
        "workers/engines/modal_apps/requirements-docling-modal.in",
        "workers/engines/modal_apps/requirements-docling-modal.lock"]
    assert app.lock_file == docling_files.LOCK_FILE
    assert app.model == {"repo": "docling-project/docling-layout-heron", "revision": dp.MODEL_REVISION,
                         "compute_type": "float32", "docling_version": "2.156.0",
                         "tableformer": f"docling-project/docling-models@{dp.MODELS[1]['revision']}"}
    for other in (apps.WHISPER, apps.VISION):
        assert not {p for p in _rel(other.fingerprint_files) if "docling" in p}
    assert "workers/engines/docling_pipeline_core.py" not in _rel(vision_files.SOURCE_FILES)


def test_whisper_and_vision_fingerprints_are_byte_identical():
    """The D3 config of an account (a Docling binding and section) never moves another app's deploy"""
    assert fingerprint.expected_fingerprint("transcription", {}, T4) == WHISPER_T4
    assert fingerprint.expected_fingerprint("vision", {}, T4) == VISION_T4
    config = {"features": {"transcription": T4.model_dump(exclude_none=True), "vision": T4.model_dump(exclude_none=True),
                           FEATURE: T4.model_dump(exclude_none=True)},
              "feature_settings": {FEATURE: {"memory_mb": 12288, "page_seconds": 2, "cold_start_seconds": 120,
                                             "scaledown_window": 30}}}
    assert fingerprint.expected_fingerprint("transcription", config, T4) == WHISPER_T4
    assert fingerprint.expected_fingerprint("vision", config, T4) == VISION_T4
    controlled = pricing.control_config({}, FEATURE, 8192)
    assert controlled == {"feature_settings": {FEATURE: {"memory_mb": 8192}}}
    assert fingerprint.expected_fingerprint("transcription", controlled, T4) == WHISPER_T4
    assert fingerprint.expected_fingerprint("vision", controlled, T4) == VISION_T4
    assert pricing.hold_usd(config, T4, 600.0) == pricing.hold_usd({}, T4, 600.0)
    assert pricing.hold_usd(config, T4, 2, feature="vision") == pricing.hold_usd({}, T4, 2, feature="vision")


def test_the_docling_deploy_spec_is_its_own_and_starts_at_fingerprint_version_2():
    spec = fingerprint.deploy_spec(FEATURE, {}, T4)
    assert spec["app"] == "ingestify-docling" and spec["feature"] == FEATURE and spec["protocol"] == 1
    assert spec["capabilities"] == ["docling"] and spec["fingerprint_version"] == 2
    assert spec["model"]["docling_version"] == "2.156.0"
    assert spec["decorator"] == {"gpu": "T4", "cpu": 2.0, "memory_mib": 6144, "timeout": 420,
                                 "scaledown_window": 60, "max_containers": 1, "max_inputs": 1, "min_containers": 0}
    assert fingerprint.expected_fingerprint(FEATURE, {}, Binding(gpu_type="T4", workers=4)) == spec["fingerprint"]
    assert spec["fingerprint"] not in (WHISPER_T4, VISION_T4, fingerprint.expected_fingerprint(FEATURE, {}, L4))


# --- pricing: one page per call -------------------------------------------------------------------


def test_docling_is_priced_per_page_with_its_cold_start_memory_and_timeout():
    assert pricing.UNITS[FEATURE] == "pages" and pricing.is_sectioned(FEATURE) and not pricing.is_cpu_only(FEATURE)
    rate = pricing.rate_usd_per_s({}, T4, FEATURE)
    assert pricing.memory_gib({}, T4, FEATURE) == 6.0
    assert pricing.function_timeout({}, FEATURE) == 120 + 300
    assert pricing.cold_start_floor({}, FEATURE) == 90.0
    hold = pricing.hold_usd({}, T4, 1, feature=FEATURE)
    assert hold == pricing.round_up(Decimal(str(5 + 15 + 90)) * rate * Decimal("1.2"))
    assert pricing.deadline_seconds(hold, rate) == pytest.approx(132, abs=0.01)
    with pytest.raises(ValueError, match="exceed max_pages"):
        pricing.hold_usd({}, T4, 2, feature=FEATURE)
    config = {"feature_settings": {FEATURE: {"max_pages": 3, "page_seconds": 2, "max_page_seconds": 60,
                                             "memory_mb": 8192, "cold_start_seconds": 60}}, "margin": 0.5}
    assert pricing.function_timeout(config, FEATURE) == 3 * 60 + 300
    assert pricing.modal_decorator(config, T4, FEATURE)["memory_mib"] == 8192
    assert pricing.hold_usd(config, T4, 3, feature=FEATURE) == pricing.round_up(
        Decimal(str(3 * 2 + 15 + 60)) * pricing.rate_usd_per_s(config, T4, FEATURE) * Decimal("1.5"))
    with pytest.raises(ValueError, match="at least 6144 MiB"):
        pricing.memory_gib({"feature_settings": {FEATURE: {"memory_mb": 4096}}}, T4, FEATURE)


@pytest.mark.parametrize("settings, message", [
    ({FEATURE: {"image_seconds": 2}}, "is not a setting"),
    ({FEATURE: {"max_pages": 0}}, "must be a number"),
    ({FEATURE: {"cold_start_seconds": True}}, "must be a number"),
])
def test_a_malformed_docling_section_is_refused(settings, message):
    config = {"features": {FEATURE: T4.model_dump(exclude_none=True)}, "feature_settings": settings}
    with pytest.raises(CapacityError, match=message):
        validate_engine_config("modal", config)


def test_an_account_can_bind_all_three_features():
    """Three GPU features, one container each, within the default account_max_gpus"""
    config = {"features": {name: T4.model_dump(exclude_none=True) for name in ("transcription", "vision", FEATURE)},
              "feature_settings": {FEATURE: {"cold_start_seconds": 90, "page_seconds": 5, "max_pages": 1,
                                             "max_page_seconds": 120, "memory_mb": 6144}}}
    validate_engine_config("modal", config)


def test_a_docling_page_has_its_executor_and_a_priced_feature_without_one_is_still_refused(monkeypatch):
    """D4/D5 opened the gate D3 kept shut: one page is held at the per-page worst case, routing accepts it"""
    from shared.engines import routing

    engine = SimpleNamespace(config={}, slug="modal_1", id="e1")
    item = SimpleNamespace(feature=FEATURE, payload={"units": {"pages": 1}}, media_seconds=None)
    assert isinstance(remote.REMOTE_FEATURES[FEATURE], remote.DocumentConversionRemote)
    assert remote.RemoteExecutor().estimate(engine, T4, item) == pricing.units_hold_usd({}, T4, 1, FEATURE)
    assert FEATURE in routing.REMOTE_ROUTABLE_FEATURES
    # The guard D3 added still holds for any priced feature that has no strategy
    monkeypatch.delitem(remote.REMOTE_FEATURES, FEATURE)
    with pytest.raises(ValueError, match="No remote executor for 'document_conversion'"):
        remote.RemoteExecutor().estimate(engine, T4, item)


# --- the wire protocol ----------------------------------------------------------------------------

PDF = docling_runner.warmup_pdf()
FLAGS = {"ocr": False, "tables": True, "images": True}


def _request(**options):
    return dp.build_request(attempt_key="k1", media=PDF, suffix=".pdf",
                            options={**FLAGS, "filename": "page_0007.pdf", **options}, deadline_unix=2000.0)


def test_a_request_carries_one_pdf_and_the_presets_flags():
    request = _request(num_threads=2, document_timeout=60, junk=1)
    parsed = dp.parse_request(request)
    assert parsed["pdf"] == PDF and parsed["suffix"] == ".pdf" and parsed["live"] is False
    assert parsed["options"] == {"ocr": False, "tables": True, "images": True, "picture_images": False,
                                 "images_scale": None, "num_threads": 2, "document_timeout": 60.0,
                                 "filename": "page_0007.pdf"}
    defaults = dp.parse_request(dp.build_request(attempt_key="k", media=bytearray(PDF), options=FLAGS,
                                                 deadline_unix=1.0))["options"]
    assert defaults["num_threads"] == 4 and defaults["filename"] == "document.pdf"
    assert dp.converter_key(parsed["options"]) != dp.converter_key(defaults)


@pytest.mark.parametrize("media, options, kwargs, message", [
    (PDF, {"picture_images": True}, {}, "picture_images needs the image assets"),
    (PDF, {"ocr": None}, {}, "ocr must be a boolean"),
    (PDF, {"tables": 1}, {}, "tables must be a boolean"),
    (PDF, {"num_threads": 0}, {}, "out of range"),
    (PDF, {"num_threads": 2.5}, {}, "must be an integer"),
    (PDF, {"document_timeout": 0}, {}, "out of range"),
    (PDF, {"images_scale": 50}, {}, "out of range"),
    (PDF, {"filename": "../../etc/x.pdf"}, {}, "filename must look like"),
    (PDF, {"filename": "page.png"}, {}, "filename must look like"),
    (b"", {}, {}, "must be 1.."),
    (b"PK\x03\x04docx", {}, {}, "does not start with %PDF-"),
    ("text", {}, {}, "pdf must be bytes"),
    (PDF, {}, {"suffix": ".docx"}, "PDFs only"),
    (PDF, {}, {"live": True}, "no live output"),
    (PDF, {}, {"max_media_bytes": 10}, "must be 1..10 bytes"),
])
def test_a_malformed_request_is_refused_before_the_spawn(media, options, kwargs, message):
    with pytest.raises(dp.ProtocolError, match=message):
        dp.build_request(attempt_key="k1", media=media, options={**FLAGS, **options}, deadline_unix=2000.0,
                         **kwargs)


def test_a_request_of_another_protocol_is_refused_by_the_container():
    with pytest.raises(dp.ProtocolError, match="redeploy the app"):
        dp.parse_request(dict(_request(), protocol=2))


METADATA = {"pages": None, "words": 4, "format": "pdf", "size_bytes": len(PDF), "title": "page_0007", "author": None}


def _usage(**updates):
    return dict({"exec_started_unix": 1000.0, "exec_ended_unix": 1002.0, "exec_seconds": 2.0,
                 "cold_start_seconds": 0.0, "container_id": "c1", "gpu": "T4", "model": dp.MODEL_NAME,
                 "compute_type": "float32", "fingerprint": "f" * 64, "docling_version": "2.156.0", "pages": 1,
                 "protocol": 1}, **updates)


def _response(result=None, **usage):
    result = result if result is not None else {"ok": True, "markdown": "# Hi", "metadata": dict(METADATA, extra=1),
                                                 "page_count": 1}
    return dp.build_response(dict({"docling_version": "2.156.0"}, **result), _usage(**usage))


def test_a_response_is_validated_and_unknown_keys_are_dropped():
    result, usage = dp.parse_response(_response())
    assert result == {"ok": True, "docling_version": "2.156.0", "page_count": 1, "markdown": "# Hi",
                      "metadata": METADATA}
    assert usage["pages"] == 1 and usage["docling_version"] == "2.156.0" and usage["gpu"] == "T4"
    failed, _ = dp.parse_response(_response({"ok": False, "page_count": 0,
                                             "error": {"code": "CONVERSION_FAILED", "message": "broken xref"}}))
    assert failed["error"] == {"code": "CONVERSION_FAILED", "message": "broken xref"} and "markdown" not in failed


@pytest.mark.parametrize("result, usage, message", [
    ({"ok": "yes", "page_count": 1}, {}, "ok must be a boolean"),
    ({"ok": True, "page_count": 1, "markdown": 3, "metadata": METADATA}, {}, "markdown must be a string"),
    ({"ok": True, "page_count": 1, "markdown": "x", "metadata": dict(METADATA, format="docx")}, {}, "format"),
    ({"ok": True, "page_count": 1, "markdown": "x", "metadata": dict(METADATA, size_bytes=0)}, {}, "out of range"),
    ({"ok": False, "page_count": 0, "error": {"code": "OOPS", "message": "x"}}, {}, "error code"),
    ({"ok": True, "page_count": -1, "markdown": "x", "metadata": METADATA}, {}, "page_count"),
    (None, {"protocol": 4}, "usage protocol"),
    (None, {"exec_ended_unix": 999.0}, "exec_ended"),
    (None, {"pages": "1"}, "usage pages"),
])
def test_an_unexpected_response_is_refused(result, usage, message):
    with pytest.raises(dp.ProtocolError, match=message):
        dp.parse_response(_response(result, **usage))


# --- the container runner -------------------------------------------------------------------------


class _State(dict):
    def put(self, key, value, skip_if_exists=False):
        if skip_if_exists and key in self:
            return False
        self[key] = value
        return True


class _Clock:
    def __init__(self, now=1000.0, step=0.0):
        self.now, self.step = now, step

    def __call__(self):
        value = self.now
        self.now += self.step
        return value


def _converters(built):
    return docling_runner.ConverterCache(lambda options: built.append(dp.converter_key(options)) or
                                         f"converter-{len(built)}")


def _handle(request, *, state=None, convert=None, call_id="fc-1", clock=None, built=None, converters=None,
            **kwargs):
    seen = []

    def fake_convert(converter, path):
        seen.append((converter, path.name, path.read_bytes()))
        return {"markdown": "Ingestify", "metadata": core.build_metadata(
            "Ingestify", doc_format=core.detect_format(path), size_bytes=path.stat().st_size, title=path.stem),
            "page_count": 1}

    response = docling_runner.handle(
        request, converters=converters if converters is not None else _converters(built if built is not None else []),
        state=state if state is not None else _State(), container_id="ta-1", call_id=call_id,
        cold_start_seconds=30.5, gpu="T4", fingerprint="f" * 64, convert=convert or fake_convert,
        docling_version="2.156.0", clock=clock or _Clock(step=1.0), **kwargs)
    return response, seen


def test_the_runner_converts_the_page_like_the_local_worker(tmp_path):
    response, seen = _handle(_request(), tmp_dir=str(tmp_path))
    result, usage = dp.parse_response(response)
    assert seen == [("converter-1", "page_0007.pdf", PDF)]
    # The local page file is page_NNNN.pdf, so the metadata title is the same
    assert result["metadata"] == dict(METADATA, words=1) and result["markdown"] == "Ingestify"
    assert result["page_count"] == 1
    assert usage["cold_start_seconds"] == 30.5 and usage["container_id"] == "ta-1" and usage["pages"] == 1
    assert usage["exec_seconds"] == 1.0 and usage["docling_version"] == "2.156.0"
    assert list(tmp_path.iterdir()) == []  # the PDF does not outlive the call
    assert apps.DOCLING.units(result, usage) == {"pages": 1, "gpu": "T4", "model": "docling-2.156.0",
                                                 "compute_type": "float32", "fingerprint": "f" * 64,
                                                 "docling_version": "2.156.0"}


def test_the_runner_keeps_one_converter_per_flag_set():
    built = []
    converters = _converters(built)
    for options in ({}, {}, {"ocr": True}, {"num_threads": 2}, {"ocr": True}, {"document_timeout": 30}):
        _handle(_request(**options), converters=converters)
    assert len(built) == 4 and len(converters) == 3  # LRU of 3, like the local cache


def test_a_second_spawn_of_the_same_attempt_refuses_to_run():
    state = _State()
    _handle(_request(), state=state, call_id="fc-1")
    assert state["attempt:k1"]["container_id"] == "ta-1"
    _handle(_request(), state=state, call_id="fc-1")  # the same call retried by the provider runs
    with pytest.raises(RuntimeError, match="DUPLICATE_ATTEMPT"):
        _handle(_request(), state=state, call_id="fc-2")


def test_the_runner_stops_at_the_deadline_or_on_cancel():
    with pytest.raises(docling_runner.Cancelled, match="deadline"):
        _handle(_request(), clock=_Clock(now=3000.0))
    state = _State()
    state["cancel:k1"] = True
    with pytest.raises(docling_runner.Cancelled, match="asked to stop"):
        _handle(_request(), state=state)


def test_a_pdf_docling_cannot_convert_fails_the_page_not_the_engine():
    def broken(converter, path):
        raise ValueError("Input document page_0007.pdf is not valid.")

    result, usage = dp.parse_response(_handle(_request(), convert=broken)[0])
    assert result["ok"] is False and result["error"]["code"] == "CONVERSION_FAILED"
    assert "not valid" in result["error"]["message"] and usage["pages"] == 0


@pytest.mark.parametrize("error", [FileNotFoundError("The following RapidOCR paths do not exist"),
                                   ImportError("onnxruntime"), RuntimeError("LocalEntryNotFoundError: offline")])
def test_a_converter_the_container_cannot_build_fails_the_call_not_the_page(error):
    """
    Not ok=False CONVERSION_FAILED: the page is not at fault, the call fails (the
    worker counts it against the engine and requeues the page)
    """
    def cannot_build(options):
        raise error

    converted = []
    with pytest.raises(type(error)):
        _handle(_request(ocr=True), converters=docling_runner.ConverterCache(cannot_build),
                convert=lambda converter, path: converted.append(path))
    assert converted == []


def test_building_a_converter_loads_its_pipeline(monkeypatch):
    """docling loads its models on the first convert: the build does it, so a model that cannot load fails it"""
    if core.docling_version() is None:
        pytest.skip("docling is not installed in this image")
    calls = []
    converter = SimpleNamespace(initialize_pipeline=lambda fmt: calls.append(fmt))
    monkeypatch.setattr(core, "build_converter", lambda **kwargs: (converter, "pdf", "dlparse_v4", "cuda/4"))
    options = dp.clean_options(dict(dp.WARM_FLAGS, ocr=True, num_threads=4, filename="page_0001.pdf"))
    assert docling_runner.build_converter(options) is converter
    assert [getattr(fmt, "value", fmt) for fmt in calls] == ["pdf"]

    def missing(fmt):
        raise FileNotFoundError("model.safetensors")

    converter.initialize_pipeline = missing
    with pytest.raises(FileNotFoundError):
        docling_runner.build_converter(options)


@pytest.mark.parametrize("error", [MemoryError("oom"), RuntimeError("CUDA out of memory. Tried to allocate"),
                                   RuntimeError("cuDNN error: CUDNN_STATUS_INTERNAL_ERROR")])
def test_cuda_and_memory_failures_fail_the_call(error):
    def broken(converter, path):
        raise error

    with pytest.raises(type(error)):
        _handle(_request(), convert=broken)


def test_a_wrapped_cuda_failure_still_fails_the_call():
    """docling's ConversionError carries the page errors in its text, or chains the cause"""
    class ConversionError(Exception):
        pass

    def wrapped_text(converter, path):
        raise ConversionError("Conversion failed for: page_0007.pdf with status: failure. "
                              "Errors: CUDA out of memory. Tried to allocate 20.00 MiB")

    def chained(converter, path):
        try:
            raise RuntimeError("CUBLAS_STATUS_ALLOC_FAILED")
        except RuntimeError as cause:
            raise ConversionError("Conversion failed for: page_0007.pdf with status: failure.") from cause

    for broken in (wrapped_text, chained):
        with pytest.raises(ConversionError):
            _handle(_request(), convert=broken)
    assert not docling_runner.is_engine_failure(ConversionError("Input document page_0007.pdf is not valid."))


def test_no_gpu_refuses_to_start_instead_of_converting_on_the_cpu(monkeypatch):
    no_gpu = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False))
    with pytest.raises(docling_runner.DeviceUnavailable, match="refusing to convert on the CPU"):
        docling_runner.require_cuda(no_gpu)
    gpu = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True, get_device_name=lambda i: "Tesla T4"))
    assert docling_runner.require_cuda(gpu) == "Tesla T4"
    # docling that cannot take the device keeps its own choice: refused as well
    monkeypatch.setattr(core, "build_converter", lambda **kw: ("conv", "pdf", "b", "default"))
    with pytest.raises(docling_runner.DeviceUnavailable, match="did not accept device=cuda"):
        docling_runner.build_converter(dp.parse_request(_request())["options"])


def test_the_warm_up_pdf_is_one_valid_page():
    pypdf = pytest.importorskip("PyPDF2")  # requirements-base.txt (the split/merge library)
    import io

    reader = pypdf.PdfReader(io.BytesIO(PDF))
    assert len(reader.pages) == 1 and "Ingestify Docling warm-up page" in reader.pages[0].extract_text()
    assert docling_runner.warm_options()["ocr"] is False and docling_runner.warm_options()["images"] is True
    assert (dp.WARM_FLAGS["ocr"], dp.WARM_FLAGS["images"], dp.WARM_FLAGS["tables"]) == core.PRESET_FLAGS["balanced"]


def test_the_converter_is_built_by_the_local_workers_core(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "build_converter", lambda **kw: calls.append(kw) or ("conv", "pdf", "b", "a"))
    options = dp.parse_request(_request(num_threads=3, document_timeout=45))["options"]
    assert docling_runner.build_converter(options) == "conv"
    assert calls == [{"ocr": False, "tables": True, "images": True, "device": "cuda", "num_threads": 3,
                      "picture_images": False, "images_scale": None, "document_timeout": 45.0}]


# --- the shipped files are enough -----------------------------------------------------------------

FAKE_MODAL = '''
import types

class _Image:
    def __init__(self):
        self.steps, self.files, self.envs, self.requirements = [], [], [], []
    def apt_install(self, *packages):
        self.steps.append(["apt", list(packages)]); return self
    def pip_install_from_requirements(self, path, extra_options=""):
        self.requirements.append((path, extra_options)); self.steps.append(["pip"]); return self
    def run_commands(self, *commands):
        self.steps.append(["run", list(commands)]); return self
    def env(self, values):
        self.envs.append(values); self.steps.append(["env", sorted(values)]); return self
    def add_local_file(self, local, remote, copy=False):
        self.files.append([remote, copy]); self.steps.append(["copy" if copy else "mount", remote]); return self

IMAGE = _Image()

class Image:
    @staticmethod
    def debian_slim(python_version=None):
        IMAGE.python = python_version
        return IMAGE

class App:
    def __init__(self, name, include_source=True):
        self.name, self.functions, self.classes = name, {}, []
    def function(self, **options):
        def wrap(fn):
            self.functions[fn.__name__] = options
            return fn
        return wrap
    def cls(self, **options):
        def wrap(cls):
            self.classes.append((cls.__name__, options))
            return cls
        return wrap

class Dict:
    @staticmethod
    def from_name(name, create_if_missing=False):
        return {"name": name}

def is_local():
    return True

def enter():
    return lambda fn: fn

def method():
    return lambda fn: fn

def concurrent(max_inputs):
    return lambda cls: cls

def current_function_call_id():
    return "fc-1"
'''


def _run_shipped(tmp_path, script):
    """Import the Docling app in a fresh interpreter from the shipped files only, with a fake `modal`"""
    root = tmp_path / "root"
    for path in docling_files.SOURCE_FILES + [docling_files.REQUIREMENTS_IN, docling_files.LOCK_FILE]:
        target = root / path.relative_to(BACKEND)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    (root / "modal.py").write_text(FAKE_MODAL)
    spec = fingerprint.deploy_spec(FEATURE, {}, T4)
    preamble = "import json, sys, types\nimport modal\n"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(root),
           files.DEPLOY_ENV: json.dumps(spec, sort_keys=True)}
    done = subprocess.run([sys.executable, "-c", preamble + textwrap.dedent(script)], cwd=str(root), env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_app_imports_from_its_shipped_files_alone(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines.modal_apps import docling_app, docling_weights
        docling_weights.read_manifest = lambda: {"versions": {"docling": "2.156.0"},
                                                 "models": [{"repo": "r"}], "rapidocr": {"a": "b"}}
        from workers.engines import docling_pipeline_core as core
        core.docling_version = lambda: "2.156.0"
        print(json.dumps({"app": docling_app.app.name,
                          "functions": {n: {k: v for k, v in o.items() if k != "image"}
                                        for n, o in docling_app.app.functions.items()},
                          "classes": [[n, {k: v for k, v in o.items() if k != "image"}]
                                      for n, o in docling_app.app.classes],
                          "meta": docling_app.meta(), "steps": modal.IMAGE.steps,
                          "requirements": modal.IMAGE.requirements, "python": modal.IMAGE.python,
                          "envs": modal.IMAGE.envs,
                          "modules": sorted(m for m in sys.modules if m.split(".")[0] in ("shared", "api", "docling"))
                                     + sorted(m for m in sys.modules if m.endswith((".apps", ".protocol", ".image",
                                              ".runner", "whisper_app", "vision_app", "florence_core")))}))
    """)
    spec = fingerprint.deploy_spec(FEATURE, {}, T4)
    assert out["app"] == "ingestify-docling" and out["modules"] == []  # docling itself loads lazily
    assert out["meta"] == {"app": "ingestify-docling", "protocol": 1, "fingerprint": spec["fingerprint"],
                           "decorator": spec["decorator"], "model": dp.MODEL_REPO, "model_revision": dp.MODEL_REVISION,
                           "capabilities": ["docling"], "docling_version": "2.156.0",
                           "versions": {"docling": "2.156.0"},
                           "models": {"models": [{"repo": "r"}], "rapidocr": {"a": "b"}}}
    assert out["functions"]["meta"]["min_containers"] == 0 and "gpu" not in out["functions"]["meta"]
    assert out["classes"] == [["DoclingRunner", {"gpu": "T4", "cpu": 2.0, "memory": 6144, "timeout": 420,
                                                 "scaledown_window": 60, "max_containers": 1, "min_containers": 0,
                                                 "retries": 0}]]
    assert out["python"] == "3.13"
    assert out["requirements"] == [[str(Path(tmp_path / "root" / "workers/engines/modal_apps/"
                                              "requirements-docling-modal.lock")), "--require-hashes --no-deps"]]
    bake = [f"/root/{p}" for p in _rel(docling_files.BAKE_FILES)]
    later = [f"/root/{p}" for p in DOCLING_SOURCES if f"/root/{p}" not in bake] + [
        "/root/workers/engines/modal_apps/requirements-docling-modal.in",
        "/root/workers/engines/modal_apps/requirements-docling-modal.lock"]
    # apt, the hashed lock, the bake's files, the bake (with network), offline, then the sources last
    assert out["steps"] == ([["apt", ["libgl1", "libglib2.0-0"]], ["pip"]] + [["copy", p] for p in bake]
                            + [["env", ["HF_HOME", "PYTHONPATH"]],
                               ["run", ["python -m workers.engines.modal_apps.docling_weights bake"]],
                               ["env", sorted(["HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", files.DEPLOY_ENV])]]
                            + [["mount", p] for p in later])
    assert out["envs"][0]["HF_HOME"] == dp.MODEL_CACHE_DIR
    assert out["envs"][1]["HF_HUB_OFFLINE"] == "1" and json.loads(out["envs"][1][files.DEPLOY_ENV]) == spec


def test_the_container_verifies_warms_up_and_probes_on_the_balanced_converter(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines import docling_pipeline_core as core
        from workers.engines.modal_apps import docling_app, docling_runner, docling_weights
        seen = {"verify": 0, "built": [], "converted": []}
        docling_weights.verify = lambda: seen.__setitem__("verify", seen["verify"] + 1)
        docling_runner.require_cuda = lambda: "Tesla T4"
        core.docling_version = lambda: "2.156.0"
        docling_runner.build_converter = lambda options: seen["built"].append(
            [options["ocr"], options["images"], options["tables"], options["num_threads"]]) or "conv"
        def convert_file(converter, path):
            seen["converted"].append([converter, path.name, path.read_bytes()[:5].decode()])
            return {"markdown": "x", "metadata": {}, "page_count": 1}
        docling_runner.convert_file = convert_file
        docling_app.time.sleep = lambda seconds: None
        runner = docling_app.DoclingRunner()
        runner.load()
        probe = runner.control_probe()
        print(json.dumps({"seen": seen, "probe": probe, "cold": runner.cold_start_seconds >= 0,
                          "first": runner.first_input, "state": runner.state}))
    """)
    spec = fingerprint.deploy_spec(FEATURE, {}, T4)
    assert out["seen"]["verify"] == 1
    assert out["seen"]["built"] == [[False, True, True, 4]]  # balanced, built once for warm-up and probe
    assert out["seen"]["converted"] == [["conv", "warmup.pdf", "%PDF-"]] * 2
    assert out["probe"]["ready"] is True and out["probe"]["fingerprint"] == spec["fingerprint"]
    assert out["probe"]["docling_version"] == "2.156.0" and out["first"] is True and out["cold"] is True
    assert out["state"] == {"name": "ingestify-docling-state"}


def test_a_container_without_cuda_refuses_to_start(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines.modal_apps import docling_app, docling_runner, docling_weights
        docling_weights.verify = lambda: None
        sys.modules["torch"] = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
        built = []
        docling_runner.build_converter = lambda options: built.append(1)
        try:
            docling_app.DoclingRunner().load()
            print(json.dumps({"error": None}))
        except docling_runner.DeviceUnavailable as e:
            print(json.dumps({"error": str(e), "built": built}))
    """)
    assert out == {"error": "CUDA is not available in this container: refusing to convert on the CPU", "built": []}


def test_a_container_with_another_docling_refuses_to_start(tmp_path):
    out = _run_shipped(tmp_path, """
        from workers.engines import docling_pipeline_core as core
        from workers.engines.modal_apps import docling_app, docling_weights
        docling_weights.verify = lambda: None
        from workers.engines.modal_apps import docling_runner
        docling_runner.require_cuda = lambda: "Tesla T4"
        core.docling_version = lambda: "2.87.0"
        try:
            docling_app.DoclingRunner().load()
            print(json.dumps({"error": None}))
        except RuntimeError as e:
            print(json.dumps({"error": str(e)}))
    """)
    assert out["error"] == "docling 2.87.0 is installed, pinned 2.156.0"


# --- worker side: the adapter view and the deploy -------------------------------------------------


class _FakeModal:
    """The `modal` surface the adapter and the deploy use, recording which names they ask for"""

    def __init__(self, response=None):
        self.names, self.requests, self.state = [], [], {}
        fake = self

        class Client:
            @staticmethod
            def from_credentials(token_id, token_secret):
                return "client"

        class _StateDict(dict):
            def put(self, key, value, **kwargs):
                fake.state[key] = value

            def get(self, key, default=None):
                return fake.state.get(key, default)

        class Dict:
            @staticmethod
            def from_name(name, **kwargs):
                fake.names.append(("dict", name))
                return _StateDict()

        class _Call:
            object_id = "fc-1"

            def get(self, timeout=None):
                return fake.response

        class _Method:
            def spawn(self, request):
                fake.requests.append(request)
                return _Call()

        class Cls:
            @staticmethod
            def from_name(app, name, **kwargs):
                fake.names.append(("cls", app, name))
                return lambda: SimpleNamespace(run=_Method())

        class Function:
            @staticmethod
            def from_name(app, name, **kwargs):
                fake.names.append(("function", app, name))
                return SimpleNamespace(remote=lambda: fake.meta)

        self.Client, self.Dict, self.Cls, self.Function = Client, Dict, Cls, Function
        self.meta, self.response = None, response


def test_the_adapter_runs_a_page_on_the_docling_app():
    fake = _FakeModal(_response(exec_started_unix=1000.0, exec_ended_unix=1002.0, cold_start_seconds=80.0))
    adapter = remote.for_feature(ModalAdapter({"slug": "modal_1", "config": {}}, {"token_id": "t", "token_secret": "s"},
                                              modal_module=fake, clock=lambda: 990.0), FEATURE)
    ctx = ExecutionContext(usage_id=1, attempt_key="k1", record_call_id=lambda *a: None, heartbeat=lambda: True)
    result = adapter.execute(media=PDF, suffix=".pdf", options={**FLAGS, "filename": "page_0003.pdf"}, ctx=ctx,
                             budget_seconds=132)
    assert fake.names == [("cls", "ingestify-docling", "DoclingRunner")]
    assert fake.requests[0]["pdf"] == PDF and fake.requests[0]["deadline_unix"] == 1122.0
    assert fake.requests[0]["options"]["filename"] == "page_0003.pdf"
    assert result.output["markdown"] == "# Hi" and result.output["device"] == "modal:T4"
    assert result.usage.units["pages"] == 1 and result.usage.units["docling_version"] == "2.156.0"
    assert result.usage.cold_start_seconds == 10.0  # capped at spawn -> start
    assert adapter.ensure_ready(FEATURE, "x") == "not_deployed"


@pytest.fixture
def deploy_world(monkeypatch):
    from shared.database import Base
    from shared.models import Engine

    sql = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(sql)
    Session = sessionmaker(bind=sql)
    monkeypatch.setattr(get_settings(), "engine_access_enabled", False)
    whisper_deploy = {"fingerprint": "w" * 64, "protocol": 4, "app": "ingestify-whisper"}
    with Session() as db:
        db.add(Engine(id="e1", slug="modal_1", display_name="Modal 1", adapter_type="modal", status="paused",
                      config={"features": {"transcription": L4.model_dump(exclude_none=True),
                                           FEATURE: T4.model_dump(exclude_none=True)}},
                      deployments={"transcription": whisper_deploy}))
        db.commit()
    fake = _FakeModal()
    monkeypatch.setattr(remote, "open_credentials", lambda engine: {"token_id": "t", "token_secret": "s"})
    monkeypatch.setattr(remote, "adapter_factory",
                        lambda engine, credentials: ModalAdapter({"slug": engine.slug, "config": engine.config},
                                                                 credentials, modal_module=fake))
    runs = []

    def run(command, env=None, **kwargs):
        runs.append((command, env))
        return SimpleNamespace(returncode=0, stdout="App deployed", stderr="")

    return SimpleNamespace(Session=Session, fake=fake, runs=runs, run=run, whisper_deploy=whisper_deploy)


def _meta(spec, **updates):
    return dict({"fingerprint": spec["fingerprint"], "protocol": 1, "capabilities": ["docling"],
                 "docling_version": "2.156.0", "versions": {"docling": "2.156.0", "torch": "2.13.0+cu129"},
                 "models": {"models": [{"repo": dp.MODEL_REPO, "revision": dp.MODEL_REVISION}], "rapidocr": {}}},
                **updates)


def test_deploying_docling_builds_verifies_and_records_its_version(deploy_world):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    spec = fingerprint.deploy_spec(FEATURE, {"features": {}}, T4)
    w.fake.meta = _meta(spec)
    lines = []
    entry = modal_deploy.deploy("modal_1", FEATURE, session_factory=w.Session, run=w.run, out=lines.append)
    (command, env), = w.runs
    assert command[1:] == ["-m", "modal", "deploy", "--name", "ingestify-docling", "-m",
                           "workers.engines.modal_apps.docling_app"]
    assert json.loads(env[files.DEPLOY_ENV])["app"] == "ingestify-docling" and "WHISPERX_MODEL_DIR" not in env
    assert ("function", "ingestify-docling", "meta") in w.fake.names
    assert ("dict", "ingestify-docling-state") in w.fake.names and ("dict", "ingestify-whisper-state") not in w.fake.names
    assert w.fake.state["deployment"]["docling_version"] == "2.156.0"
    assert entry["app"] == "ingestify-docling" and entry["hashed"] is True and entry["docling_version"] == "2.156.0"
    assert entry["versions"]["torch"] == "2.13.0+cu129" and entry["models"]["models"][0]["repo"] == dp.MODEL_REPO
    assert any(dp.MODEL_REVISION[:12] in line for line in lines)
    with w.Session() as db:
        engine = db.get(Engine, "e1")
        assert engine.deployments[FEATURE]["docling_version"] == "2.156.0"
        assert engine.deployments["transcription"] == w.whisper_deploy  # untouched


def test_a_deploy_serving_another_docling_is_not_recorded(deploy_world):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    spec = fingerprint.deploy_spec(FEATURE, {"features": {}}, T4)
    w.fake.meta = _meta(spec, docling_version="2.87.0")
    with pytest.raises(modal_deploy.DeployError, match="docling_version '2.87.0', expected '2.156.0'"):
        modal_deploy.deploy("modal_1", FEATURE, session_factory=w.Session, run=w.run, out=lambda line: None)
    assert "deployment" not in w.fake.state
    with w.Session() as db:
        assert FEATURE not in (db.get(Engine, "e1").deployments or {})


def test_a_docling_dry_run_and_a_plan_name_the_docling_lock(deploy_world, monkeypatch):
    from shared.models import Engine
    from workers.engines import modal_deploy

    w = deploy_world
    lines = []
    assert modal_deploy.deploy("modal_1", FEATURE, dry_run=True, session_factory=w.Session, run=w.run,
                               out=lines.append) is None
    assert w.runs == [] and "modal_apps.docling_app" in lines[-1]
    checked = []
    monkeypatch.setattr(modal_deploy, "lock_is_hashed", lambda path: checked.append(path) or False)
    with w.Session() as db:
        plan = modal_deploy.plan(db.get(Engine, "e1"), FEATURE)
    assert checked == [docling_files.LOCK_FILE] and plan["hashed"] is False
    with pytest.raises(modal_deploy.DeployError, match="requirements-docling-modal.lock .*--feature document_conversion"):
        modal_deploy.deploy("modal_1", FEATURE, session_factory=w.Session, run=w.run, out=lines.append)


def test_the_lock_command_compiles_the_docling_lock(monkeypatch):
    import importlib.util as iu

    spec = iu.spec_from_file_location("engines_cli", BACKEND.parent / "scripts" / "engines.py")
    cli = iu.module_from_spec(spec)
    monkeypatch.setattr(sys, "argv", ["engines.py"])
    spec.loader.exec_module(cli)
    commands = []
    monkeypatch.setattr(subprocess, "run", lambda command, env=None: commands.append(command) or
                        SimpleNamespace(returncode=0))
    assert cli._remote(SimpleNamespace(command="modal-lock", feature=FEATURE)) == 0
    (command,) = commands
    assert command[3] == str(docling_files.REQUIREMENTS_IN) and command[-1] == str(docling_files.LOCK_FILE)
    assert "--generate-hashes" in command and "--emit-index-url" in command


# --- engine control and the catalog ---------------------------------------------------------------


def test_the_modal_descriptor_catalog_and_seed_offer_docling_on_a_t4():
    from shared.access import seed
    from shared.engine_control import catalog, registry
    from workers.engine_control.modal import ModalControlAdapter

    assert registry.descriptor("modal")["features"][:3] == ["transcription", "vision", FEATURE]
    profile = catalog.get("docling-modal", "modal", FEATURE)
    assert (profile["model"], profile["revision"], profile["backend"]) == (dp.MODEL_REPO, dp.MODEL_REVISION, "docling")
    assert profile["title"] == "Docling 2.156.0 / Modal" and profile["footprint_gb"] == 1.5
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("docling-modal", "local", FEATURE)
    with pytest.raises(ValueError, match="MODEL_PROFILE_UNAVAILABLE"):
        catalog.get("docling-modal", "modal", "vision")
    assert seed.MODAL_FEATURE_GPU[FEATURE] == "T4"
    engine = SimpleNamespace(id="e1", config={"control_identity": "ws-1"})
    assert ModalControlAdapter().resource_keys(engine, FEATURE, {}) == ["modal:ws-1:main:ingestify-docling"]


def test_a_docling_control_profile_puts_its_memory_in_its_own_section():
    config = {"features": {"transcription": L4.model_dump(exclude_none=True)}}
    controlled = pricing.control_config(config, FEATURE, 8192)
    assert controlled["feature_settings"] == {FEATURE: {"memory_mb": 8192}}
    assert "control_memory_mb" not in controlled
    assert fingerprint.deploy_spec(FEATURE, controlled, T4)["decorator"]["memory_mib"] == 8192
    with pytest.raises(ValueError, match="at least 6144 MiB"):
        pricing.modal_decorator(pricing.control_config({}, FEATURE, 4096), T4, FEATURE)
