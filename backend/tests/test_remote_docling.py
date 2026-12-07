"""
A document page on a remote engine (docling-remote, D4), end to end with a fake
`modal`: a document_conversion backlog item placed on a Modal account runs on the
ingestify-docling app through worker-remote's executor. Only a split page file of
a job without image assets, with the docling flags recorded at the split, may
leave (dispatcher and claim check both refuse the others); the deployed docling
must be the local workers'. The page is published exactly like a local one
(page_pipeline: Redis, Elasticsearch, MinIO, MySQL, recount, merge by task name),
the MAIN job's own status is never written as if it were the subject, a page
retry that replaces the attempt discards its result (charged all the same), a
page the container cannot convert gets a catalog code without blaming the engine
(an invalid PDF fails, a docling failure goes back to the local step, counted),
and the deadline never passes the local soft time limit.
"""

import subprocess
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

import shared.minio_client
from shared import error_catalog
from shared.config import get_settings
from shared.engines import dispatch, ledger, pricing, routing, sealing
from shared.engines.capacity import Binding
from shared.models import (Engine, EngineFeatureState, EngineUsage, FeatureRoute, Job, JobConfiguration,
                           JobDispatch, JobStatus, Page)
from tests._engines_world import ALICE, ROOT, World
from tests._fake_modal import Clock, FakeModal, _Exc, docling_response_for
from workers import tasks
from workers.engines import page_pipeline, remote, remote_docling
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.modal_apps import docling_protocol, files, fingerprint, vision_files

TOKEN_ID = "ak-RemoteDoclingToken0123"
TOKEN_SECRET = "as-RemoteDoclingSecret012345678x"
T4 = {"gpu_type": "T4", "workers": 1, "executions_per_worker": 1}
MODAL = "eng-modal_1"
LOCAL = "eng-local"
FEATURE = "document_conversion"
PDF = b"%PDF-1.4\n" + b"0" * 200 + b"\n%%EOF\n"
FLAGS = {"ocr": False, "tables": True, "images": False}


class Minio:
    bucket_results = "results"
    bucket_pages = "pages"

    def __init__(self):
        self.uploads = []
        self.objects = {}

    def upload_file(self, bucket_name, object_name, file_data=None, content_type=None, file_path=None):
        self.uploads.append((bucket_name, object_name))

    def download_file(self, bucket_name, object_name, file_path=None):
        data = self.objects.get((bucket_name, object_name))
        if data is None:
            raise FileNotFoundError(object_name)
        Path(file_path).write_bytes(data)


class Elastic:
    def __init__(self):
        self.pages = []

    def store_page_result(self, job_id, page_number, markdown_content, metadata):
        self.pages.append((job_id, page_number, markdown_content))
        return True


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    public, private = sealing.generate_keypair()
    settings = get_settings()
    monkeypatch.setattr(settings, "engine_secrets_public_key", public)
    monkeypatch.setattr(settings, "engine_secrets_private_keys", private)
    monkeypatch.setattr(settings, "engine_secrets_private_keys_file", "")
    monkeypatch.setattr(settings, "temp_storage_path", str(tmp_path))
    w.minio = Minio()
    monkeypatch.setattr(shared.minio_client, "get_minio_client", lambda: w.minio)
    w.es = Elastic()
    w.public = public
    w.fake = FakeModal()
    w.clock = Clock(start=1_000_000.0)
    w.fake.account(TOKEN_ID).clock = w.clock
    w.fake.account(TOKEN_ID).behaviour = lambda request: (1, docling_response_for(request))
    monkeypatch.setattr(remote, "adapter_factory", lambda engine, creds: ModalAdapter(
        remote.snapshot(engine), creds, modal_module=w.fake, clock=w.clock))
    remote._fingerprint.cache_clear()
    with w.Session() as db:
        local = db.get(Engine, LOCAL)
        local.config = {**local.config, "features": {**local.config["features"],
                                                     FEATURE: {"gpu_ref": "gpu0", "workers": 1}}}
        db.commit()
    yield w
    w.close()


def add_modal(world, limit_usd="30", docling_version=docling_protocol.DOCLING_VERSION):
    config = {"features": {FEATURE: dict(T4)}}
    deployments = {FEATURE: {
        "binding": dict(T4), "protocol": docling_protocol.PROTOCOL_VERSION,
        "fingerprint": fingerprint.expected_fingerprint(FEATURE, config, Binding(**T4)),
        "docling_version": docling_version,
    }}
    blob, kid = sealing.seal({"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET}, world.public, MODAL)
    with world.Session() as db:
        db.add(Engine(id=MODAL, slug="modal_1", display_name="Modal 1", adapter_type="modal", config=config,
                      deployments=deployments, status="active", health="healthy",
                      credentials_sealed=blob, credentials_key_id=kid,
                      credentials_masked={"token_id": {"is_set": True, "hint": TOKEN_ID[-4:]}},
                      credentials_updated_at=datetime.utcnow() - timedelta(hours=1),
                      limit_usd=Decimal(limit_usd), min_remaining_usd=Decimal("0.5")))
        db.commit()


def route(world, *steps):
    with world.Session() as db:
        row = db.get(FeatureRoute, FEATURE) or FeatureRoute(feature=FEATURE, version=0)
        row.steps = [{"engine_ids": step, "group_strategy": "priority", "position": n}
                     for n, step in enumerate(steps, start=1)]
        row.state = "active"
        row.version = (row.version or 0) + 1
        db.merge(row)
        db.commit()
    world.dispatcher_alive()
    dispatch.reset_caches()


def add_document(world, pages=3, user=ROOT, minio=True):
    """A split MAIN job: its Page rows (PENDING) and page files, as split_pdf_task leaves them"""
    job_id = str(uuid4())
    directory = world.tmp / job_id / "pages"
    directory.mkdir(parents=True)
    with world.Session() as db:
        db.add(Job(id=job_id, user_id=user, filename="doc.pdf", name="doc.pdf", job_type="MAIN",
                   status=JobStatus.PROCESSING, source_type="file", total_pages=pages,
                   started_at=datetime.utcnow()))
        numbers = {}
        for n in range(1, pages + 1):
            (directory / f"page_{n:04d}.pdf").write_bytes(PDF)
            page_job_id = str(uuid4())
            object_name = f"pages/{job_id}/page_{n:04d}.pdf" if minio else None
            db.add(Page(id=str(uuid4()), job_id=job_id, page_number=n, page_job_id=page_job_id,
                        minio_page_path=object_name, status=JobStatus.PENDING))
            numbers[n] = page_job_id
            if minio:
                world.minio.objects[("pages", object_name)] = PDF
        db.commit()
    for page_job_id in numbers.values():
        world.redis.add_child_job(job_id, "page", page_job_id)
    world.redis.set_job_status(job_id=job_id, job_type="main", status="processing", progress=20)
    return job_id, numbers


def add_page_item(world, job_id, page_job_id, number, *, assets=False, retry=False, flags=FLAGS, user=ROOT,
                  preset=None, media_bytes=len(PDF)):
    path = world.tmp / job_id / "pages" / f"page_{number:04d}.pdf"
    payload = dispatch.page_payload(
        page_job_id=page_job_id, parent_job_id=job_id, page_number=number,
        options={"docling_preset": preset} if preset else {},
        page_file_path=None if retry else str(path), source_pdf_path=str(path) if retry else None,
        today_queue=get_settings().celery_task_default_queue, assets=assets, flags=flags)
    with world.Session() as db:
        d = JobDispatch(feature=FEATURE, subject_type="page", subject_id=page_job_id, job_id=job_id, user_id=user,
                        remote_allowed=True, state="waiting", payload=payload, exclude_engines=[],
                        media_bytes=media_bytes, enqueued_at=world.now, updated_at=world.now)
        db.add(d)
        db.commit()
        return d.id


def place_remote(world, pages=3, number=2, **kwargs):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    job_id, numbers = add_document(world, pages=pages)
    item = add_page_item(world, job_id, numbers[number], number, **kwargs)
    result = world.tick()
    assert result.placed == [(item, "modal_1", 1)]
    return item, job_id, numbers, world.item(item).usage_id


def run(world, usage_id):
    return remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=world.es)


def page_row(world, job_id, number):
    with world.Session() as db:
        page = db.query(Page).filter(Page.job_id == job_id, Page.page_number == number).one()
        db.expunge(page)
        return page


def feature_state(world):
    with world.Session() as db:
        state = db.get(EngineFeatureState, (MODAL, FEATURE))
        if state is not None:
            db.expunge(state)
        return state


# --- the payload and who may leave ---------------------------------------------------------------


def test_a_page_payload_carries_its_unit_assets_and_flags_beside_the_task_kwargs():
    payload = dispatch.page_payload(page_job_id="p1", parent_job_id="j1", page_number=3,
                                    options={"docling_preset": "fast", "image_mode": "referenced"},
                                    page_file_path="/tmp/j1/pages/page_0003.pdf", today_queue="ingestify",
                                    assets=False, flags={"ocr": 0, "tables": 1, "images": 0, "extra": 1})
    assert payload == {"kwargs": {"page_job_id": "p1", "parent_job_id": "j1", "page_number": 3,
                                  "options": {"docling_preset": "fast"},
                                  "page_file_path": "/tmp/j1/pages/page_0003.pdf"},
                       "today_queue": "ingestify", "units": {"pages": 1}, "assets": False,
                       "flags": {"ocr": False, "tables": True, "images": False}}
    assert dispatch.remote_refusal(FEATURE, payload, 33_000) is None
    assert pricing.UNITS[FEATURE] == "pages"
    # What may never leave
    assert dispatch.remote_refusal(FEATURE, {**payload, "assets": True}, 33_000) == "assets"
    assert dispatch.remote_refusal(FEATURE, {k: v for k, v in payload.items() if k != "assets"}, 33_000) == "assets"
    retry = dispatch.page_payload(page_job_id="p2", parent_job_id="j1", page_number=3, options={},
                                  source_pdf_path="/tmp/j1/doc.pdf", today_queue="ingestify", flags=FLAGS)
    assert dispatch.remote_refusal(FEATURE, retry, 33_000) == "needs_page_file"
    assert dispatch.remote_refusal(FEATURE, {k: v for k, v in payload.items() if k != "flags"}, 1) == "no_flags"
    assert dispatch.remote_refusal(FEATURE, payload, None) == "unsized"
    assert dispatch.remote_refusal(FEATURE, payload, dispatch.PAGE_MAX_REMOTE_BYTES) is None
    assert dispatch.remote_refusal(FEATURE, payload, dispatch.PAGE_MAX_REMOTE_BYTES + 1) == "too_large"
    assert dispatch.PAGE_MAX_REMOTE_BYTES == docling_protocol.MAX_PDF_BYTES
    # Other features have no such limit
    assert dispatch.remote_refusal("vision", {}, None) is None
    assert dispatch.remote_refusal("transcription", None, None) is None


@pytest.mark.parametrize("preset, settings_flags, expected", [
    ("fast", (True, True, True), {"ocr": False, "tables": True, "images": False}),
    ("balanced", (True, True, True), {"ocr": False, "tables": True, "images": True}),
    ("quality", (False, False, False), {"ocr": True, "tables": True, "images": True}),
    (None, (False, True, False), {"ocr": False, "tables": True, "images": False}),  # production today
    (None, (True, False, True), {"ocr": True, "tables": False, "images": True}),
])
def test_the_page_flags_are_what_get_converter_would_use(monkeypatch, preset, settings_flags, expected):
    ocr, tables, images = settings_flags
    monkeypatch.setattr(tasks.settings, "docling_enable_ocr", ocr)
    monkeypatch.setattr(tasks.settings, "docling_enable_table_structure", tables)
    monkeypatch.setattr(tasks.settings, "docling_enable_images", images)
    assert tasks._page_flags({"docling_preset": preset} if preset else {}) == expected


def test_a_page_wants_assets_from_its_options_or_its_stored_configuration_and_fails_closed(world):
    job_id, _ = add_document(world, pages=1)
    with world.Session() as db:
        job = db.get(Job, job_id)
        assert tasks._page_wants_assets(job, {}) is False
        assert tasks._page_wants_assets(job, {"image_mode": "referenced"}) is True
        assert tasks._page_wants_assets(job, {"describe_images": True}) is True
        db.add(JobConfiguration(job_id=job_id, operation="conversion", options={"page_images": True}, fingerprint="f" * 64))
        db.commit()
        db.refresh(job)
        assert tasks._page_wants_assets(job, {}) is True
    assert tasks._page_wants_assets(None, {}) is True
    class Broken:
        id = "x"

        @property
        def configuration_row(self):
            raise RuntimeError("db down")

    assert tasks._page_wants_assets(Broken(), {}) is True


def test_submit_page_records_assets_and_flags(world, monkeypatch):
    job_id, numbers = add_document(world, pages=2)
    seen = {}
    monkeypatch.setattr(dispatch, "submit", lambda **kwargs: seen.setdefault("payload", kwargs["payload"]))
    tasks._submit_page(numbers[1], job_id, 1, {"docling_preset": "quality", "ocr_images": True},
                       page_file_path=str(world.tmp / job_id / "pages" / "page_0001.pdf"))
    assert seen["payload"]["assets"] is True
    assert seen["payload"]["flags"] == {"ocr": True, "tables": True, "images": True}
    assert seen["payload"]["units"] == {"pages": 1}
    assert seen["payload"]["kwargs"]["options"] == {"docling_preset": "quality"}


@pytest.mark.parametrize("kwargs, reason", [
    ({"assets": True}, "assets"),
    ({"retry": True}, "needs_page_file"),
    ({"flags": None}, "no_flags"),
    ({"media_bytes": None}, "unsized"),
    ({"media_bytes": docling_protocol.MAX_PDF_BYTES + 1}, "too_large"),
])
def test_the_dispatcher_never_places_a_local_only_page_on_a_remote_engine(world, kwargs, reason):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    job_id, numbers = add_document(world, pages=2)
    item = add_page_item(world, job_id, numbers[1], 1, **kwargs)
    with world.Session() as db:
        d = db.get(JobDispatch, item)
        assert dispatch.remote_refusal(FEATURE, d.payload, d.media_bytes) == reason
    result = world.tick()
    assert result.placed == [(item, "local", 2)]  # the local step takes it
    assert world.fake.account(TOKEN_ID).spawned == []


def test_a_local_only_page_waits_for_the_local_worker_and_is_not_counted_as_skipped(world):
    add_modal(world)
    route(world, [LOCAL], [MODAL])
    job_id, numbers = add_document(world, pages=3)
    first = add_page_item(world, job_id, numbers[1], 1)
    assets = add_page_item(world, job_id, numbers[2], 2, assets=True)
    assert world.tick().placed == [(first, "local", 1)]
    # The local slot is busy; the Modal step has no condition here, yet the assets page never goes there
    assert world.tick().placed == []
    assert world.item(assets).state == "waiting" and world.item(assets).skip_count in (None, 0)


# --- a page on Modal ----------------------------------------------------------------------------


def test_a_page_runs_on_modal_and_is_published_like_a_local_one(world):
    item, job_id, numbers, usage_id = place_remote(world, pages=3, number=2)
    assert run(world, usage_id) == "succeeded"

    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["pdf"] == PDF
    assert request["options"] == {**FLAGS, "picture_images": False, "images_scale": None,
                                  "num_threads": get_settings().docling_num_threads, "document_timeout": None,
                                  "filename": "page_0002.pdf"}
    page = page_row(world, job_id, 2)
    assert page.status == JobStatus.COMPLETED and "Hello from Modal" in page.markdown_content
    assert page.has_elasticsearch_result is True
    assert world.es.pages == [(job_id, 2, page.markdown_content)]
    assert ("results", f"results/{job_id}/page_0002.md") in world.minio.uploads
    result = world.redis.get_job_result(numbers[2])
    assert result["metadata"]["title"] == "page_0002" and result["metadata"]["format"] == "pdf"
    assert world.redis.get_job_status(numbers[2])["status"] == "completed"
    # The MAIN job is never written as the subject: still PROCESSING, progress from the page count
    parent = world.redis.get_job_status(job_id)
    assert parent["status"] == "processing" and parent["progress"] == 20 + int(1 / 3 * 70)
    assert world.job(job_id).status == JobStatus.PROCESSING and world.job(job_id).pages_completed == 1
    assert world.celery.named(page_pipeline.MERGE_TASK_NAME) == []  # pages 1 and 3 are still due

    usage = world.usage(usage_id)
    assert usage.status == "settled" and usage.outcome == "succeeded" and usage.actual_usd > 0
    assert usage.units["pages"] == 1 and usage.units["docling_version"] == docling_protocol.DOCLING_VERSION
    assert world.item(item).state == "done"
    assert feature_state(world) is None or feature_state(world).consecutive_failures == 0


def test_the_last_page_on_modal_queues_the_merge_by_name_on_the_default_queue(world):
    add_modal(world)
    route(world, [MODAL], [LOCAL])
    job_id, numbers = add_document(world, pages=1)
    item = add_page_item(world, job_id, numbers[1], 1)
    world.tick()
    assert run(world, world.item(item).usage_id) == "succeeded"
    [merge] = world.celery.named(page_pipeline.MERGE_TASK_NAME)
    assert merge.kwargs["parent_job_id"] == job_id and merge.queue is None


def test_a_page_file_gone_from_the_temp_volume_is_fetched_back_from_minio(world):
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    (world.tmp / job_id / "pages" / "page_0001.pdf").unlink()
    assert run(world, usage_id) == "succeeded"
    assert world.fake.account(TOKEN_ID).spawned[0]["pdf"] == PDF


def test_a_page_file_gone_everywhere_fails_the_page_with_its_catalog_code(world):
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    (world.tmp / job_id / "pages" / "page_0001.pdf").unlink()
    world.minio.objects.clear()
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    page = page_row(world, job_id, 1)
    assert page.status == JobStatus.FAILED and page.error_message.startswith("INPUT_REJECTED: PAGE_FILE_MISSING: ")
    assert world.fake.account(TOKEN_ID).spawned == []
    assert world.redis.get_job_status(numbers[1])["status"] == "failed"


def test_a_page_outside_its_job_directory_is_refused(world):
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    with world.Session() as db:
        d = db.get(JobDispatch, item)
        d.payload = {**d.payload, "kwargs": {**d.payload["kwargs"], "page_file_path": "/etc/passwd.pdf"}}
        db.commit()
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    assert world.fake.account(TOKEN_ID).spawned == []


def test_an_invalid_pdf_fails_the_page_with_its_catalog_code_and_never_blames_the_engine(world):
    code = "PAGE_PDF_INVALID"
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, docling_response_for(
        request, error=("INVALID_PDF", "broken xref table")))
    item, job_id, numbers, usage_id = place_remote(world, pages=1, number=1)
    assert run(world, usage_id) == f"failed:{code}"

    page = page_row(world, job_id, 1)
    expected = error_catalog.describe(code, page=1)[0]
    assert page.status == JobStatus.FAILED and page.error_message == f"{code}: {expected} (broken xref table)"
    status = world.redis.get_job_status(numbers[1])
    assert status["status"] == "failed" and status["error"].startswith(code)
    # The only page failed for good: the MAIN job is PARTIAL (as a local failure would leave it)
    assert world.job(job_id).status == JobStatus.PARTIAL
    usage = world.usage(usage_id)
    assert usage.error_code == code and usage.actual_usd > 0 and usage.counts_toward_attempts is False
    assert world.item(item).state == "failed"
    assert feature_state(world) is None or feature_state(world).consecutive_failures == 0
    with world.Session() as db:
        assert db.get(Engine, MODAL).consecutive_failures in (None, 0)


def _feature_failures(world, n):
    with world.Session() as db:
        db.merge(EngineFeatureState(engine_id=MODAL, feature=FEATURE, consecutive_failures=n))
        db.commit()


def test_a_page_docling_failed_on_in_the_container_goes_back_to_the_local_step_counted(world):
    """
    CONVERSION_FAILED may be the container's converter, not the PDF: as a local
    conversion failure the attempt counts, the page is not failed, and it is
    requeued for the local step only (every Modal account runs the same image).
    It neither blames the engine nor clears the feature's failure count.
    """
    code = "PAGE_CONVERSION_FAILED"
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, docling_response_for(
        request, error=("CONVERSION_FAILED", "RapidOCR could not start")))
    item, job_id, numbers, usage_id = place_remote(world, pages=1, number=1)
    _feature_failures(world, 2)
    assert run(world, usage_id) == f"failed:{code}"

    d = world.item(item)
    assert d.state == "waiting" and d.remote_allowed is False and d.job_failures == 1
    assert [e["engine_id"] for e in d.exclude_engines] == [MODAL]
    assert page_row(world, job_id, 1).status == JobStatus.PENDING
    assert world.redis.get_job_status(numbers[1])["status"] != "failed"
    assert world.job(job_id).status == JobStatus.PROCESSING
    usage = world.usage(usage_id)
    assert usage.error_code == code and usage.actual_usd > 0 and usage.counts_toward_attempts is True
    assert feature_state(world).consecutive_failures == 2  # neither cleared nor raised by a page
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert engine.health == "healthy" and engine.consecutive_failures in (None, 0)
    # The next placement (after the backoff) is the local step's, never Modal's
    later = world.now + timedelta(minutes=5)
    assert world.tick(at=later).placed == [(item, "local", 2)]
    assert len(world.fake.account(TOKEN_ID).spawned) == 1


def test_a_page_that_fails_on_its_last_attempt_ends_with_its_catalog_code(world):
    code = "PAGE_CONVERSION_FAILED"
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, docling_response_for(
        request, error=("CONVERSION_FAILED", "broken xref table")))
    item, job_id, numbers, usage_id = place_remote(world, pages=1, number=1)
    with world.Session() as db:
        db.get(JobDispatch, item).job_failures = ledger.max_attempts_for(db, FEATURE) - 1
        db.commit()
    assert run(world, usage_id) == f"failed:{code}"

    assert world.item(item).state == "failed"
    page = page_row(world, job_id, 1)
    expected = error_catalog.describe(code, page=1)[0]
    assert page.status == JobStatus.FAILED and page.error_message == f"{code}: {expected} (broken xref table)"
    assert world.redis.get_job_status(numbers[1])["status"] == "failed"
    assert world.job(job_id).status == JobStatus.PARTIAL


def test_vision_item_errors_keep_their_terminal_policy():
    for code in ("PAGE_CONVERSION_FAILED", "INFERENCE_FAILED", "IMAGE_INVALID"):
        assert remote.strategy_for("vision").item_error_policy(code) == remote.ITEM_ERROR_TERMINAL
        assert remote.strategy_for("transcription").item_error_policy(code) == remote.ITEM_ERROR_TERMINAL
    assert remote.ITEM_ERROR_TERMINAL == remote.ItemErrorPolicy(counts=False, terminal=True, exclude_minutes=None,
                                                                remote_allowed=None)
    docling = remote.strategy_for(FEATURE)
    assert docling.item_error_policy("PAGE_PDF_INVALID") == remote.ITEM_ERROR_TERMINAL
    assert docling.item_error_policy("PAGE_CONVERSION_FAILED").remote_allowed is False
    assert docling.blames_engine("PAGE_CONVERSION_FAILED") and not docling.blames_engine("PAGE_PDF_INVALID")


def test_a_container_failure_counts_on_the_features_own_health_not_the_account(world):
    world.fake.account(TOKEN_ID).behaviour = lambda request: (1, RuntimeError("CUDA error: out of memory"))
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    outcome = run(world, usage_id)
    assert outcome.startswith("failed:")
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert engine.health == "healthy" and engine.consecutive_failures in (None, 0)
    assert feature_state(world).consecutive_failures == 1
    assert world.item(item).state == "waiting"  # back in the backlog, the page is not failed
    assert page_row(world, job_id, 1).status == JobStatus.PENDING


def _retry_page(world, job_id, number):
    """POST /jobs/{id}/pages/{n}/retry gave the page a new attempt"""
    with world.Session() as db:
        db.query(Page).filter(Page.job_id == job_id, Page.page_number == number).one().page_job_id = "retry-attempt"
        db.commit()


def test_a_page_retried_before_the_claim_is_cancelled_by_the_claim(world):
    item, job_id, numbers, usage_id = place_remote(world, number=2)
    _retry_page(world, job_id, 2)
    assert run(world, usage_id) == "cancelled"  # ledger.claim_remote: the subject is closed
    assert world.fake.account(TOKEN_ID).spawned == []
    assert world.usage(usage_id).actual_usd == 0


def test_a_page_retried_between_the_claim_and_the_spawn_is_settled_as_superseded_without_a_call(world,
                                                                                               monkeypatch):
    item, job_id, numbers, usage_id = place_remote(world, number=2)
    resolve = remote_docling.resolve_page

    def resolve_then_retry(page, session_factory=None, minio_factory=None):
        path = resolve(page, session_factory, minio_factory)
        _retry_page(world, job_id, 2)
        return path

    monkeypatch.setattr(remote_docling, "resolve_page", resolve_then_retry)
    assert run(world, usage_id) == "superseded"
    assert world.fake.account(TOKEN_ID).spawned == []
    usage = world.usage(usage_id)
    assert usage.status == "settled" and usage.outcome == "cancelled" and usage.actual_usd == 0
    assert world.item(item).state == "done"
    assert page_row(world, job_id, 2).page_job_id == "retry-attempt"


def test_a_page_retried_while_the_call_ran_publishes_nothing_but_is_charged(world):
    item, job_id, numbers, usage_id = place_remote(world, number=2)
    answer = world.fake.account(TOKEN_ID).behaviour

    def behaviour(request):
        _retry_page(world, job_id, 2)
        return answer(request)

    world.fake.account(TOKEN_ID).behaviour = behaviour
    assert run(world, usage_id) == "superseded"
    assert world.es.pages == [] and not [u for u in world.minio.uploads if u[0] == "results"]
    assert world.redis.get_job_result(numbers[2]) is None
    usage = world.usage(usage_id)
    assert usage.outcome == "cancelled" and usage.counts_toward_attempts is False
    # Charged like any finished call: max(reported, measured) x rate, from the call's own usage
    assert float(usage.reported_seconds) == pytest.approx(0.6)
    assert usage.actual_usd == pricing.settle_usd(float(usage.reported_seconds), float(usage.measured_seconds),
                                                  usage.rate_usd_per_s)
    assert Decimal("0") < usage.actual_usd < Decimal("0.01")
    assert world.item(item).state == "done"
    assert page_row(world, job_id, 2).status == JobStatus.PROCESSING  # the live attempt's, untouched


def test_a_page_of_a_cancelled_job_is_discarded(world):
    item, job_id, numbers, usage_id = place_remote(world, number=2)
    answer = world.fake.account(TOKEN_ID).behaviour

    def behaviour(request):
        with world.Session() as db:
            db.get(Job, job_id).status = JobStatus.CANCELLED
            db.commit()
        return answer(request)

    world.fake.account(TOKEN_ID).behaviour = behaviour
    assert run(world, usage_id) == "cancelled"
    assert world.es.pages == [] and world.job(job_id).status == JobStatus.CANCELLED
    assert world.usage(usage_id).outcome == "cancelled"


def test_the_deadline_never_passes_the_local_soft_time_limit(world, monkeypatch):
    monkeypatch.setattr(get_settings(), "conversion_timeout_seconds", 100)
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    usage = world.usage(usage_id)
    budget = pricing.deadline_seconds(usage.reserved_usd, usage.rate_usd_per_s)
    assert budget > 70  # the reservation alone would allow more (90 s cold start + 5 s + 15 s)
    assert run(world, usage_id) == "succeeded"
    usage = world.usage(usage_id)
    assert (usage.deadline_at - usage.spawned_at).total_seconds() == pytest.approx(70, abs=1)
    assert remote_docling.deadline_seconds(30.0) == 30.0  # a smaller reservation stays as it is


# --- the claim check: what the dispatcher saw may have changed ------------------------------------


def test_the_claim_refuses_a_page_that_became_local_only(world):
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    with world.Session() as db:
        d = db.get(JobDispatch, item)
        d.payload = {**d.payload, "assets": True}
        db.commit()
    assert run(world, usage_id) == f"refused:{remote_docling.REFUSED_LOCAL_ONLY}"
    assert world.item(item).state == "waiting"
    with world.Session() as db:  # the same for a page whose size became unknown
        d = db.get(JobDispatch, item)
        d.payload, d.media_bytes = {**d.payload, "assets": False}, None
        db.commit()
    assert remote_docling.refusal(world.item(item).payload, None) == "unsized"
    assert world.fake.account(TOKEN_ID).spawned == []
    assert world.item(item).state == "waiting" and world.usage(usage_id).status == "released"
    assert len(remote_docling.REFUSED_LOCAL_ONLY) <= 32 and len(remote_docling.REFUSED_VERSION) <= 32


def test_an_engine_deployed_with_another_docling_is_refused_at_claim_placement_and_routing(world):
    item, job_id, numbers, usage_id = place_remote(world, number=1)
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.deployments = {FEATURE: {**engine.deployments[FEATURE], "docling_version": "2.87.0"}}
        db.commit()
    assert run(world, usage_id) == f"refused:{remote_docling.REFUSED_VERSION}"
    assert world.fake.account(TOKEN_ID).spawned == []
    # The dispatcher no longer places there (needs_redeploy), the local step takes it
    assert world.tick().placed == [(item, "local", 2)]
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        assert remote.engine_deploy_state(engine, FEATURE, Binding(**T4)) == "needs_redeploy"
        problems = routing.remote_problems(engine, FEATURE, remote.expected_fingerprint)
    assert any("docling is 2.87.0, the local workers run " + docling_protocol.DOCLING_VERSION in p for p in problems)


def test_a_deploy_entry_without_a_docling_version_is_not_trusted():
    engine = SimpleNamespace(deployments={FEATURE: {"fingerprint": "x"}})
    assert "unknown" in remote_docling.version_problem(engine)
    engine = SimpleNamespace(deployments={FEATURE: {"docling_version": docling_protocol.DOCLING_VERSION}})
    assert remote_docling.version_problem(engine) is None
    assert remote_docling.local_docling_version() == docling_protocol.DOCLING_VERSION


# --- guards ---------------------------------------------------------------------------------------


def test_every_code_a_remote_page_ends_with_is_bilingual():
    for code in remote_docling.CATALOG_CODES:
        templates, _ = error_catalog.CATALOG[code]
        assert {"en", "pt"} <= set(templates), code
        assert "{page}" in templates["en"] and "{page}" in templates["pt"]
    assert set(remote_docling.ITEM_ERROR_CODES) == set(docling_protocol.ERROR_CODES)


def test_whisper_and_vision_deploys_are_byte_identical():
    """D4/D5 add nothing to the Whisper or vision images, and their fingerprints are the pinned ones"""
    from tests.test_remote_feature_specs import GOLDEN
    from workers.engines.modal_apps.fingerprint import deploy_spec

    for feature, config, binding, pinned, *_ in GOLDEN:
        assert deploy_spec(feature, config, binding)["fingerprint"] == pinned
    shipped = {str(p) for p in list(files.SOURCE_FILES) + list(vision_files.SOURCE_FILES)}
    for module in ("remote_docling.py", "page_pipeline.py", "remote.py", "dispatcher.py"):
        assert not any(path.endswith(module) for path in shipped), module


def test_the_remote_page_path_imports_nothing_heavy():
    script = r"""
import importlib.abc, sys
BLOCKED = ("docling", "torch", "pypdf", "PyPDF2", "pypdfium2", "modal")
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError(name)
        return None
sys.meta_path.insert(0, Block())
import workers.engines.remote_docling, workers.engines.remote
import shared.error_catalog, shared.job_source, shared.elasticsearch_client, shared.minio_client
for name in ("workers.tasks", "workers.converter", "shared.pdf_splitter"):
    assert name not in sys.modules, name
print("ok")
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parent.parent,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and done.stdout.strip().endswith("ok"), done.stderr[-2000:]
