"""
Slice 8 of spec 0003: document conversion routed per PDF page and vision placed
synchronously, both on the local engine, plus the S-01 fix that had to come first
(no user JWT, no provider token in Celery messages or backlog payloads).

Zero-config parity: without a document_conversion route the split fans out with
convert_page_task.delay and the page retry with process_page.delay, exactly as
before (tests/test_tasks_page_conversion.py and the contract tests pin those);
without a vision route the API never reserves anything.
"""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from api import image_routes, routes
from api.projects_api import LocationFields
from shared.engines import dispatch, ledger
from shared.models import Engine, EngineUsage, FeatureRoute, Job, JobDispatch, JobStatus, Page
from tests._engines_world import ALICE, World
from workers import tasks, vision_tasks
from workers.engines import sweeper

LOCAL = "eng-local"
PARENT = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    with w.Session() as db:
        local = db.get(Engine, LOCAL)
        local.config = {**local.config, "features": {**local.config["features"],
                                                     "document_conversion": {"workers": 2},
                                                     "vision": {"gpu_ref": "gpu0", "workers": 1}}}
        db.commit()
    yield w
    w.close()


def route(world, feature, *steps, **values):
    raw = []
    for position, step in enumerate(steps, start=1):
        raw.append({"engine_ids": step, "group_strategy": "priority", "position": position})
    with world.Session() as db:
        row = db.get(FeatureRoute, feature) or FeatureRoute(feature=feature, version=0)
        row.steps = raw
        row.state = values.pop("state", "active")
        for k, v in values.items():
            setattr(row, k, v)
        row.version = (row.version or 0) + 1
        db.merge(row)
        db.commit()
    world.dispatcher_alive()
    dispatch.reset_caches()


# --- document_conversion: pages through the backlog --------------------------------------


@pytest.fixture
def pages(world, monkeypatch, tmp_path):
    """A parent job of 3 pages, a fake converter/ES/MinIO, and split_pdf_task ready to run"""
    with world.Session() as db:
        db.add(Job(id=PARENT, user_id=ALICE, filename="doc.pdf", name="doc.pdf", job_type="MAIN",
                   status=JobStatus.PROCESSING, source_type="file"))
        db.commit()
    world.redis.set_job_status(job_id=PARENT, job_type="main", status="processing", progress=20)
    page_dir = tmp_path / PARENT / "pages"
    page_dir.mkdir(parents=True)
    page_files = []
    for n in (1, 2, 3):
        path = page_dir / f"page_{n:04d}.pdf"
        path.write_bytes(b"%PDF-1.4 page")
        page_files.append((n, path, f"pages/{PARENT}/page_{n:04d}.pdf"))
    splitter = MagicMock(name="PDFSplitter")
    splitter.return_value.split_pdf.return_value = page_files
    monkeypatch.setattr(tasks, "PDFSplitter", splitter)

    state = SimpleNamespace(fail=None, converted=[], merges=[], delayed=[])

    class Converter:
        def convert_to_markdown(self, path, options=None):
            if state.fail:
                raise state.fail
            state.converted.append(path)
            return {"markdown": f"# {path.name}", "metadata": {"words": 1, "pages": 1}}

    es = MagicMock(name="es")
    es.store_page_result.return_value = True
    minio = MagicMock(name="minio")
    monkeypatch.setattr(tasks, "get_converter", lambda *a, **k: Converter())
    monkeypatch.setattr(tasks, "get_es_client", lambda: es)
    monkeypatch.setattr(tasks, "get_minio_client", lambda: minio)
    monkeypatch.setattr(tasks.merge_pages_task, "delay", lambda **kw: state.merges.append(kw))
    monkeypatch.setattr(tasks.convert_page_task, "delay", lambda **kw: state.delayed.append(kw))
    return state


def split(world):
    tasks.split_pdf_task.push_request(retries=0)
    try:
        return tasks.split_pdf_task.run(split_job_id="split-1", parent_job_id=PARENT,
                                        file_path=str(world.tmp / "doc.pdf"),
                                        options={"docling_preset": "fast", "auth_token": "eyJ-should-not-travel"})
    finally:
        tasks.split_pdf_task.pop_request()


def page_runs(world):
    return [s for s in world.celery.named(dispatch.CONVERT_PAGE) if "usage_id" in s.kwargs]


def run_page(kwargs):
    tasks.convert_page_task.push_request(retries=0)
    try:
        return tasks.convert_page_task.run(**kwargs)
    finally:
        tasks.convert_page_task.pop_request()


def test_without_a_route_the_split_fans_out_exactly_as_today(world, pages):
    split(world)
    assert [d["page_number"] for d in pages.delayed] == [1, 2, 3]
    assert "usage_id" not in pages.delayed[0]
    assert world.count(JobDispatch) == 0 and world.count(EngineUsage) == 0 and world.celery.sent == []


def test_with_a_route_each_page_joins_the_backlog_without_a_probe(world, pages):
    route(world, "document_conversion", [LOCAL])
    split(world)

    assert pages.delayed == []  # nothing on today's path
    assert len(world.redis.get_page_jobs(PARENT)) == 3
    with world.Session() as db:
        rows = db.query(JobDispatch).order_by(JobDispatch.id).all()
        assert [(d.feature, d.subject_type, d.state, d.job_id) for d in rows] == \
            [("document_conversion", "page", "waiting", PARENT)] * 3
        kwargs = rows[0].payload["kwargs"]
        assert kwargs["page_number"] == 1 and kwargs["parent_job_id"] == PARENT
        assert kwargs["options"] == {"docling_preset": "fast"}  # allowlisted: no token rides along
        assert "eyJ" not in str(rows[0].payload)
    assert world.celery.named(dispatch.PROBE_TASK) == []


def test_with_the_dispatcher_down_pages_go_straight_to_the_local_workers(world, pages):
    route(world, "document_conversion", [LOCAL])
    world.dispatcher_alive(at=world.now - timedelta(hours=1))
    split(world)
    runs = page_runs(world)
    assert len(runs) == 3 and all(r.queue == "ingestify" for r in runs)  # fallback rows count in flight
    assert world.count(JobDispatch, state="bypassed") == 3
    assert run_page(runs[0].kwargs)["status"] == "completed"


def test_pages_are_placed_up_to_the_local_capacity_and_run_with_their_reservation(world, pages):
    route(world, "document_conversion", [LOCAL])
    split(world)
    result = world.tick()
    assert len(result.placed) == 2  # document_conversion workers=2
    first, second = page_runs(world)
    assert first.queue == "ingestify" and first.kwargs["usage_id"]

    assert run_page(first.kwargs)["status"] == "completed"
    usage = world.usage(first.kwargs["usage_id"])
    assert usage.status == "settled" and usage.outcome == "succeeded" and usage.subject_type == "page"
    with world.Session() as db:
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.COMPLETED
        assert db.query(JobDispatch).filter(JobDispatch.subject_id == first.kwargs["page_job_id"]).one().state == "done"
    assert world.job(PARENT).pages_completed == 1

    # The slot freed: the third page goes out on the next tick; the last page triggers the merge
    world.tick()
    third = page_runs(world)[2]
    run_page(second.kwargs)
    assert pages.merges == []
    run_page(third.kwargs)
    assert len(pages.merges) == 1
    assert world.job(PARENT).status == JobStatus.PROCESSING  # the merge completes it, as today


@pytest.fixture
def node(monkeypatch):
    from workers.engines import local

    monkeypatch.setenv("CELERY_WORKER_NAME", "ingestify")
    monkeypatch.setattr(local.socket, "gethostname", lambda: "6f3ca0f6d19b")
    return "ingestify@6f3ca0f6d19b"


def test_a_routed_page_records_the_worker_that_ran_it(world, pages, node):
    route(world, "document_conversion", [LOCAL])
    split(world)
    world.tick()
    first = page_runs(world)[0]
    run_page(first.kwargs)
    usage = world.usage(first.kwargs["usage_id"])
    assert (usage.outcome, usage.container_id) == ("succeeded", node)
    assert usage.measured_seconds is not None


def test_a_redelivered_page_message_is_acknowledged_without_running(world, pages):
    route(world, "document_conversion", [LOCAL])
    split(world)
    world.tick()
    first = page_runs(world)[0]
    run_page(first.kwargs)
    converted = len(pages.converted)
    assert run_page(first.kwargs)["status"] == ledger.LOST
    assert len(pages.converted) == converted


def test_a_failed_page_goes_back_to_the_backlog_and_never_fails_the_document(world, pages):
    route(world, "document_conversion", [LOCAL], max_attempts=2)
    split(world)
    world.tick()
    first = page_runs(world)[0]
    pages.fail = RuntimeError("docling exploded")

    assert run_page(first.kwargs)["status"] == "queued"  # no task.retry: the backlog decides
    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.subject_id == first.kwargs["page_job_id"]).one()
        assert d.state == "waiting" and d.job_failures == 1 and d.not_before is not None and d.priority == 4
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.PENDING
    assert world.redis.get_job_status(first.kwargs["page_job_id"])["status"] == "queued"
    assert world.job(PARENT).status == JobStatus.PROCESSING

    # Second counted failure: the page - only the page - fails for good
    world.tick(at=world.now + timedelta(minutes=5))
    retry = [r for r in page_runs(world) if r.kwargs["page_number"] == 1][-1]
    assert run_page(retry.kwargs)["status"] == "failed"
    with world.Session() as db:
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.FAILED and "docling exploded" in page.error_message
    parent = world.job(PARENT)
    assert parent.status == JobStatus.PROCESSING and parent.pages_failed == 1
    status = world.redis.get_job_status(retry.kwargs["page_job_id"])
    assert status["status"] == "failed" and status["type"] == "page"


def test_a_routed_page_of_a_deleted_job_is_cancelled_at_its_claim(world, pages):
    route(world, "document_conversion", [LOCAL])
    split(world)
    world.tick()
    first = page_runs(world)[0]
    with world.Session() as db:
        db.query(Page).filter(Page.job_id == PARENT).delete()
        db.delete(db.get(Job, PARENT))
        db.commit()
    assert run_page(first.kwargs)["status"] == ledger.CANCELLED
    assert pages.converted == []


def supersede(world, number, new_id="newer-attempt"):
    """A page retry replaced the attempt: the row names another page job id"""
    with world.Session() as db:
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == number).one()
        page.page_job_id = new_id
        page.status = JobStatus.PENDING
        db.commit()


def test_a_superseded_routed_attempt_settles_its_usage_and_leaves_the_live_row(world, pages, monkeypatch):
    route(world, "document_conversion", [LOCAL])
    split(world)
    world.tick()
    first = page_runs(world)[0]

    class Converter:  # the retry lands while this attempt converts
        def convert_to_markdown(self, path, options=None):
            supersede(world, 1)
            return {"markdown": "# stale", "metadata": {"words": 1, "pages": 1}}

    monkeypatch.setattr(tasks, "get_converter", lambda *a, **k: Converter())

    assert run_page(first.kwargs)["status"] == "superseded"

    usage = world.usage(first.kwargs["usage_id"])
    assert usage.status == "settled" and usage.outcome == "cancelled" and usage.counts_toward_attempts is False
    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.subject_id == first.kwargs["page_job_id"]).one()
        assert d.state == "done"
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.PENDING and page.page_job_id == "newer-attempt"
        assert page.markdown_content is None
    assert pages.merges == []


def test_the_ledger_never_touches_the_live_row_of_a_superseded_subject(world, pages):
    route(world, "document_conversion", [LOCAL], max_attempts=1)
    split(world)
    world.tick()
    first = page_runs(world)[0]
    supersede(world, 1)

    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.subject_id == first.kwargs["page_job_id"]).one()
        assert ledger.subject_state(db, "page", d.subject_id, PARENT, 1) == ("closed", None)
        ledger._job_failed(db, d, "boom", world.now)
        ledger._job_pending(db, d)
        db.commit()
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.PENDING and page.error_message is None

    assert run_page(first.kwargs)["status"] == ledger.CANCELLED  # closed at the claim, nothing converted
    assert pages.converted == []
    with world.Session() as db:
        page = db.query(Page).filter(Page.job_id == PARENT, Page.page_number == 1).one()
        assert page.status == JobStatus.PENDING and page.page_job_id == "newer-attempt"


def test_the_page_retry_endpoint_goes_through_the_route(world, monkeypatch, tmp_path):
    route(world, "document_conversion", [LOCAL])
    monkeypatch.setattr(routes, "SessionLocal", world.Session)
    monkeypatch.setattr(routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(routes, "_engine_celery", lambda: world.celery)
    monkeypatch.setattr(routes.settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(routes.get_settings(), "temp_storage_path", str(tmp_path))
    delayed = []
    monkeypatch.setattr(tasks.process_page, "delay", lambda **kw: delayed.append(kw))
    with world.Session() as db:
        db.add(Job(id=PARENT, user_id=ALICE, filename="doc.pdf", job_type="MAIN", status=JobStatus.PROCESSING))
        db.add(Page(id="p7", job_id=PARENT, page_number=7, page_job_id="old", status=JobStatus.FAILED))
        db.commit()
    (tmp_path / "uploads" / PARENT).mkdir(parents=True)
    (tmp_path / "uploads" / PARENT / "doc.pdf").write_bytes(b"%PDF-1.4")

    db = world.Session()
    try:
        alice = db.get(routes.User, ALICE)
        body = asyncio.run(routes.retry_failed_page(PARENT, 7, current_user=alice, owned_job=db.get(Job, PARENT),
                                                    db_page=db.get(Page, "p7"), db=db))
    finally:
        db.close()

    assert delayed == []
    with world.Session() as s:
        d = s.query(JobDispatch).one()
        assert d.subject_type == "page" and d.subject_id == body["new_page_job_id"] and d.state == "waiting"
        assert d.payload["kwargs"]["source_pdf_path"].endswith("doc.pdf")
        assert d.payload["kwargs"]["page_number"] == 7


def test_stuck_detection_ignores_a_job_whose_pages_wait_in_the_backlog(world, pages, monkeypatch):
    import shared.queries as queries

    route(world, "document_conversion", [LOCAL])
    split(world)
    with world.Session() as db:
        db.get(Job, PARENT).started_at = world.now - timedelta(hours=2)
        db.commit()
    assert PARENT not in {j.id for j in queries.get_stuck_jobs(threshold_minutes=30)}


# --- vision: placed inline, no backlog ---------------------------------------------------


def place(world, job_id="vision-job-1", user=ALICE, is_admin=False):
    return dispatch.place_now(feature="vision", subject_id=job_id, job_id=job_id, user_id=user,
                              is_admin=is_admin, session_factory=world.Session, now=world.now)


def test_without_a_vision_route_nothing_is_reserved(world):
    assert place(world).outcome == "today"
    assert world.count(EngineUsage) == 0


def test_a_vision_route_reserves_a_local_slot_and_falls_back_to_the_queue_when_full(world):
    route(world, "vision", [LOCAL])
    first = place(world, "v-1")
    assert first.outcome == "placed" and first.engine_slug == "local"
    usage = world.usage(first.usage_id)
    assert (usage.subject_type, usage.feature, usage.status) == ("vision_request", "vision", "reserved")
    assert world.count(JobDispatch) == 0  # no backlog for a synchronous feature

    second = place(world, "v-2")  # vision workers=1: full -> today's queue, never refused
    assert second.outcome == "today" and "full" in second.reason


def test_a_vision_route_without_a_local_step_answers_unavailable(world):
    world.add_remote("fake_v", config={"features": {"vision": {"gpu_type": "L4", "workers": 1}}})
    route(world, "vision", ["eng-fake_v"])
    placement = place(world, is_admin=True)
    assert placement.outcome == "unavailable" and placement.retry_after == dispatch.SYNC_RETRY_AFTER_SECONDS
    assert world.count(EngineUsage) == 0


PNG = __import__("base64").b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture
def vision_api(world, monkeypatch, tmp_path):
    monkeypatch.setattr(image_routes, "SessionLocal", world.Session)
    monkeypatch.setattr(image_routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(image_routes.settings, "temp_storage_path", str(tmp_path))
    sent = []

    monkeypatch.setattr(image_routes, "_engine_celery", lambda: world.celery)
    monkeypatch.setattr(vision_tasks, "celery_app", world.celery)

    class Result:
        def ready(self):
            return True

        result = {"ok": True, "description": "d", "text": "t", "width": 1, "height": 1, "model": {}}

    def dispatch_task(kind, **kwargs):
        sent.append(kwargs)
        return Result()

    monkeypatch.setattr(image_routes, "_dispatch_vision_task", dispatch_task)
    return sent


def run_vision(world, kind="describe", wait=True):
    db = world.Session()
    try:
        alice = db.get(routes.User, ALICE)
        return asyncio.run(image_routes._run_vision(kind, PNG, "x.png", None, alice, db, wait=wait))
    finally:
        db.close()


def test_the_vision_api_hands_its_reservation_to_the_worker(world, vision_api):
    route(world, "vision", [LOCAL])
    run_vision(world, "analyze")
    [kwargs] = vision_api
    usage = world.usage(kwargs["usage_id"])
    assert usage.status == "reserved" and usage.published_at is not None


def test_the_vision_api_without_a_route_sends_no_usage_id(world, vision_api):
    for kind in ("describe", "ocr", "analyze"):
        assert run_vision(world, kind)["status"] == "completed"
    assert all("usage_id" not in kwargs for kwargs in vision_api) and len(vision_api) == 3
    assert world.count(EngineUsage) == 0 and world.count(JobDispatch) == 0
    assert world.celery.sent == []


def test_the_vision_api_answers_503_with_retry_after_when_nothing_can_take_it(world, vision_api):
    world.add_remote("fake_v", config={"features": {"vision": {"gpu_type": "L4", "workers": 1}}})
    route(world, "vision", ["eng-fake_v"])
    with pytest.raises(HTTPException) as exc:
        run_vision(world, "analyze")
    assert exc.value.status_code == 503 and exc.value.headers["Retry-After"] == "30"
    assert exc.value.detail["error_code"] == "VISION_ENGINE_UNAVAILABLE"
    assert vision_api == []


def test_the_vision_worker_claims_and_settles_its_reservation(world, monkeypatch, node):
    route(world, "vision", [LOCAL])
    placement = place(world, "v-9")
    payload = {"ok": True, "description": "x", "width": 1, "height": 1}
    monkeypatch.setattr(vision_tasks, "_run_inner", lambda *a: payload)
    monkeypatch.setattr(vision_tasks, "_set_status", lambda *a, **k: None)
    monkeypatch.setattr(vision_tasks, "discard_image_handoff", lambda *a: None)

    assert vision_tasks._run("describe", "v-9", "/tmp/x.png", None, usage_id=placement.usage_id) == payload
    usage = world.usage(placement.usage_id)
    assert usage.status == "settled" and usage.outcome == "succeeded"
    assert usage.container_id == node  # the worker that ran it

    # A redelivery (or a lapsed reservation) still answers - outside the accounting
    assert vision_tasks._run("describe", "v-9", "/tmp/x.png", None, usage_id=placement.usage_id) == payload


def test_the_vision_worker_settles_a_typed_failure(world, monkeypatch):
    route(world, "vision", [LOCAL])
    placement = place(world, "v-10")
    failure = {"ok": False, "error_code": "VISION_MODEL_MISSING", "http_status": 503, "detail": "no weights"}
    monkeypatch.setattr(vision_tasks, "_run_inner", lambda *a: failure)
    monkeypatch.setattr(vision_tasks, "_set_status", lambda *a, **k: None)
    monkeypatch.setattr(vision_tasks, "discard_image_handoff", lambda *a: None)
    assert vision_tasks._run("ocr", "v-10", "/tmp/x.png", None, usage_id=placement.usage_id) == failure
    usage = world.usage(placement.usage_id)
    assert usage.status == "settled" and usage.outcome == "failed" and usage.error_code == "VISION_MODEL_MISSING"
    assert usage.measured_seconds is not None and usage.container_id is not None


def test_the_sweeper_gives_back_a_vision_slot_that_was_never_sent(world):
    route(world, "vision", [LOCAL])
    placement = place(world, "v-11")
    counts = sweeper.sweep(celery=world.celery, session_factory=world.Session, now=world.now + timedelta(seconds=90),
                           redis_client=world.redis)
    assert counts["released"] == 1 and world.usage(placement.usage_id).status == "released"
    assert world.celery.named("workers.vision_tasks.describe_image_task") == []


# --- vision-remote F4: /images/describe and /images/ocr through the vision backlog ---------

DESCRIBE_TASK = dispatch.VISION_TASKS["describe"]
OCR_TASK = dispatch.VISION_TASKS["ocr"]


def vision_items(world):
    with world.Session() as db:
        rows = db.query(JobDispatch).filter(JobDispatch.feature == "vision").order_by(JobDispatch.id).all()
        for row in rows:
            db.expunge(row)
        return rows


def vision_runs(world):
    return [s for s in world.celery.sent if s.name in (DESCRIBE_TASK, OCR_TASK)]


def queue(world, kind="describe"):
    """One request through the route with wait=false: (its response, its backlog row)"""
    response = run_vision(world, kind, wait=False)
    item = next(d for d in vision_items(world) if d.job_id == response["job_id"])
    return response, item


def run_task(kwargs, monkeypatch, outcome=None):
    """The vision task on a message, with the model replaced by `outcome` (the real result path)"""
    ran = []

    def inner(operation, job_id, image_path, options):
        ran.append(job_id)
        result = outcome or {"ok": True, "description": "a cat", "text": "", "width": 1, "height": 1,
                             "model": {}, "job_id": job_id}
        if result.get("ok") is False:
            vision_tasks._set_status(job_id, "failed", error=result["detail"],
                                     details={"error_code": result["error_code"],
                                              "http_status": result["http_status"]})
        else:
            vision_tasks._set_status(job_id, "completed", progress=100)
        return result

    monkeypatch.setattr(vision_tasks, "_run_inner", inner)
    monkeypatch.setattr(vision_tasks, "_purge_source_if_requested", lambda job_id: None)
    operation = "describe" if "task" in kwargs else "ocr"
    return vision_tasks._run(operation, kwargs["job_id"], kwargs["image_path"],
                             {"task": kwargs["task"]} if kwargs.get("task") else None,
                             usage_id=kwargs.get("usage_id")), ran


@pytest.fixture
def vision_worker(world, monkeypatch):
    monkeypatch.setattr(vision_tasks, "SessionLocal", world.Session)
    monkeypatch.setattr(vision_tasks, "celery_app", world.celery)
    monkeypatch.setattr(vision_tasks.settings, "temp_storage_path", str(world.tmp))


def test_with_a_vision_route_describe_and_ocr_join_the_backlog(world, vision_api):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "describe")
    assert response["status"] == "queued" and vision_api == []  # nothing on the vision queue directly
    assert (item.subject_type, item.subject_id, item.state, item.user_id) == ("job", response["job_id"], "waiting", ALICE)
    assert item.payload["operation"] == "describe" and item.payload["units"] == {"images": 1}
    assert item.payload["kwargs"]["task"] is None or item.payload["kwargs"]["task"].startswith("<")
    assert "data" not in str(item.payload) and item.media_bytes == len(PNG)
    assert item.payload["today_queue"] == image_routes.settings.vision_queue
    assert world.celery.named(dispatch.TICK_TASK)  # kicked, no probe
    assert world.count(EngineUsage) == 0  # placed by the dispatcher, with its checks, not here

    _, ocr = queue(world, "ocr")
    assert ocr.payload["operation"] == "ocr" and "task" not in ocr.payload["kwargs"]
    assert world.job(response["job_id"]).status == JobStatus.PENDING


def test_the_dispatcher_places_vision_items_up_to_the_local_capacity_plus_its_queue_ahead(world, vision_api):
    route(world, "vision", [LOCAL])
    queue(world, "describe")
    queue(world, "ocr")
    queue(world, "describe")
    result = world.tick()
    # vision workers=1: one Florence at a time, plus one item waiting on the vision queue
    # (queue-ahead 1 per worker) so the worker takes it the moment it finishes
    assert len(result.placed) == 2
    runs = vision_runs(world)
    assert [r.name for r in runs] == [DESCRIBE_TASK, OCR_TASK]
    assert all(r.queue == image_routes.settings.vision_queue for r in runs)
    assert world.usage(runs[0].kwargs["usage_id"]).subject_type == "job"
    assert world.count(JobDispatch, feature="vision", state="waiting") == 1


def test_without_queue_ahead_vision_is_placed_up_to_the_running_slots_only(world, vision_api, monkeypatch):
    from shared.config import get_settings
    monkeypatch.setattr(get_settings(), "engines_local_queue_ahead_per_worker", {})
    route(world, "vision", [LOCAL])
    queue(world, "describe")
    queue(world, "ocr")
    assert len(world.tick().placed) == 1
    assert world.count(JobDispatch, feature="vision", state="waiting") == 1


def test_a_placed_vision_item_runs_settles_and_frees_its_slot(world, vision_api, vision_worker, monkeypatch):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "describe")
    queue(world, "ocr")
    queue(world, "ocr")
    world.tick()
    [run, _queued] = vision_runs(world)  # the second one waits on the vision queue (queue-ahead)
    world.redis.client.delete(dispatch.KICK_KEY)  # the kick dedup window of the submits
    kicks = len(world.celery.named(dispatch.TICK_TASK))

    payload, ran = run_task(run.kwargs, monkeypatch)
    assert payload["ok"] is True and ran == [response["job_id"]]
    usage = world.usage(run.kwargs["usage_id"])
    assert usage.status == "settled" and usage.outcome == "succeeded"
    assert world.item(item.id).state == "done"
    assert len(world.celery.named(dispatch.TICK_TASK)) == kicks + 1  # the worker asked for the next placement
    assert not (world.tmp / "images" / response["job_id"]).exists()  # the handoff is gone

    world.tick()
    assert [r.name for r in vision_runs(world)] == [DESCRIBE_TASK, OCR_TASK, OCR_TASK]


def test_a_redelivered_vision_message_does_not_run_twice_nor_lose_the_image(world, vision_api, vision_worker,
                                                                            monkeypatch):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "describe")
    world.tick()
    [run] = vision_runs(world)
    with world.Session() as db:  # another attempt holds it (a redelivery racing the first)
        db.get(EngineUsage, run.kwargs["usage_id"]).status = "running"
        db.commit()
    status_before = world.redis.get_job_status(response["job_id"])["status"]

    result, ran = run_task(run.kwargs, monkeypatch)
    assert result == {"job_id": response["job_id"], "status": ledger.LOST} and ran == []
    assert (world.tmp / "images" / response["job_id"]).is_dir()  # kept for the attempt that runs
    assert world.redis.get_job_status(response["job_id"])["status"] == status_before


def test_a_cancelled_vision_job_is_settled_at_its_claim_and_its_image_dropped(world, vision_api, vision_worker,
                                                                             monkeypatch):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "describe")
    world.tick()
    [run] = vision_runs(world)
    with world.Session() as db:
        db.get(Job, response["job_id"]).status = JobStatus.CANCELLED
        db.commit()
    result, ran = run_task(run.kwargs, monkeypatch)
    assert result["status"] == ledger.CANCELLED and ran == []
    assert world.usage(run.kwargs["usage_id"]).outcome == "cancelled"
    assert not (world.tmp / "images" / response["job_id"]).exists()


def test_a_typed_vision_failure_fails_the_item_for_good_and_keeps_its_code(world, vision_api, vision_worker,
                                                                         monkeypatch):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "ocr")
    world.tick()
    [run] = vision_runs(world)
    failure = {"ok": False, "error_code": "VISION_IMAGE_TOO_LARGE", "http_status": 413, "detail": "too big"}
    run_task(run.kwargs, monkeypatch, outcome=failure)
    assert world.item(item.id).state == "failed"
    assert world.usage(run.kwargs["usage_id"]).error_code == "VISION_IMAGE_TOO_LARGE"
    assert world.job(response["job_id"]).status == JobStatus.FAILED

    # The waiting route reads the same answer the task returned on the direct path
    outcome = image_routes._job_outcome(response["job_id"])
    assert outcome == {"ok": False, "error_code": "VISION_IMAGE_TOO_LARGE", "http_status": 413, "detail": "too big"}
    with pytest.raises(HTTPException) as exc:
        image_routes._unwrap_task_payload(outcome, response["job_id"], ("text",))
    assert exc.value.status_code == 413


def test_a_waiting_request_gets_the_result_of_its_backlog_item(world, vision_api, monkeypatch):
    route(world, "vision", [LOCAL])
    answers = iter([None, None, {"ok": True, "description": "a cat", "task": "<CAPTION>", "width": 3, "height": 2,
                                 "model": {"model_id": "m"}}])
    monkeypatch.setattr(image_routes, "_job_outcome", lambda job_id: next(answers))
    monkeypatch.setattr(image_routes, "POLL_INTERVAL_SECONDS", 0)
    common = run_vision(world, "describe")
    assert common["status"] == "completed" and common["_payload"]["description"] == "a cat"
    assert (common["width"], common["height"]) == (3, 2) and vision_api == []


def test_a_backlog_item_that_is_not_done_in_time_answers_504_with_its_job(world, vision_api, monkeypatch):
    route(world, "vision", [LOCAL])
    monkeypatch.setattr(image_routes.settings, "vision_request_timeout_seconds", 0)
    with pytest.raises(HTTPException) as exc:
        run_vision(world, "ocr")
    assert exc.value.status_code == 504
    assert world.count(JobDispatch, feature="vision", state="waiting") == 1  # still queued, never revoked


def test_the_job_outcome_reads_completed_failed_and_open_jobs(world, monkeypatch):
    monkeypatch.setattr(image_routes, "get_redis_client", lambda: world.redis)
    world.redis.set_job_status(job_id="j1", job_type="main", status="queued")
    assert image_routes._job_outcome("j1") is None
    world.redis.set_job_status(job_id="j1", job_type="main", status="completed")
    assert image_routes._job_outcome("j1") is None  # completed but no result yet: keep waiting
    world.redis.set_job_result("j1", {"ok": True, "text": "x"})
    assert image_routes._job_outcome("j1") == {"ok": True, "text": "x"}
    world.redis.set_job_status(job_id="j2", job_type="main", status="failed", error="no_engine: nothing")
    assert isinstance(image_routes._job_outcome("j2"), RuntimeError)  # 500, like a task that raised
    assert image_routes._job_outcome("missing") is None


def test_with_the_dispatcher_down_vision_goes_straight_to_the_local_worker(world, vision_api):
    route(world, "vision", [LOCAL])
    world.dispatcher_alive(at=world.now - timedelta(hours=1))
    response, item = queue(world, "ocr")
    [run] = vision_runs(world)
    assert run.name == OCR_TASK and run.kwargs["usage_id"] and item.state == "bypassed"


def test_a_draining_vision_route_hands_its_backlog_back_to_the_vision_queue(world, vision_api):
    route(world, "vision", [LOCAL])
    response, item = queue(world, "describe")
    route(world, "vision", [LOCAL], state="draining")
    result = world.tick()
    assert result.drained == [item.id]
    [run] = vision_runs(world)
    assert run.name == DESCRIBE_TASK and "usage_id" not in run.kwargs
    assert run.queue == image_routes.settings.vision_queue


def test_a_vision_payload_names_only_known_operations():
    with pytest.raises(ValueError):
        dispatch.vision_payload(job_id="j", operation="analyze", image_path="/x", task=None, today_queue="q")
    with pytest.raises(ValueError):
        dispatch.local_task("vision", {"operation": "workers.tasks.anything"})
    assert dispatch.local_task("transcription", {}) == dispatch.PROCESS_CONVERSION


def test_wait_false_answers_202_with_the_job_for_describe_and_ocr(world, vision_api):
    route(world, "vision", [LOCAL])
    for kind, build in (("describe", lambda c: image_routes._describe_response(c, "<CAPTION>", "markdown", False)),
                        ("ocr", lambda c: image_routes._ocr_response(c, "markdown", False))):
        response = build(run_vision(world, kind, wait=False))
        assert response.status_code == 202 and response.media_type == "application/json"
        assert b'"status":"queued"' in response.body


def test_the_orphan_sweep_keeps_the_image_of_a_queued_vision_item(world, vision_api, monkeypatch):
    from workers import monitoring
    from workers.vision.image_input import image_handoff_root

    route(world, "vision", [LOCAL])
    response, _ = queue(world, "describe")
    gone = image_handoff_root(world.tmp) / "abandoned"
    gone.mkdir(parents=True)
    old = __import__("time").time() - 10 * 3600
    for path in (gone, image_handoff_root(world.tmp) / response["job_id"]):
        __import__("os").utime(path, (old, old))
    monkeypatch.setattr(monitoring, "SessionLocal", world.Session)
    monkeypatch.setattr(monitoring.settings, "temp_storage_path", str(world.tmp))
    assert monitoring.sweep_orphaned_vision_images() == 1
    assert not gone.exists() and (image_handoff_root(world.tmp) / response["job_id"]).is_dir()


# --- S-01: no user JWT, no provider token in Celery messages ------------------------------


@pytest.fixture
def convert(world, monkeypatch, tmp_path):
    enqueued = []
    monkeypatch.setattr(routes, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(routes.settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(tasks.process_conversion, "delay", lambda **kw: enqueued.append(kw))

    def call(source_type, source, **headers):
        db = world.Session()
        try:
            alice = db.get(routes.User, ALICE)
            return asyncio.run(routes.convert_document(
                source_type=source_type, source=source, file=None, name=None, tags=None,
                authorization=headers.get("authorization"), source_token=headers.get("source_token"),
                location=LocationFields(project="Engines"), current_user=alice, db=db))
        finally:
            db.close()

    call.enqueued = enqueued
    return call


def test_the_ingestify_jwt_never_reaches_the_task(convert):
    convert("url", "https://example.com/a.pdf", authorization="Bearer eyJ.user.jwt")
    [kwargs] = convert.enqueued
    assert "auth_token" not in kwargs and "eyJ" not in str(kwargs)


def test_a_cloud_source_needs_its_own_token_header(convert):
    with pytest.raises(HTTPException) as exc:
        convert("gdrive", "file-id", authorization="Bearer eyJ.user.jwt")
    assert exc.value.status_code == 400 and exc.value.detail["code"] == "SOURCE_TOKEN_REQUIRED"
    assert convert.enqueued == []


def test_the_provider_token_goes_out_of_band_and_is_dropped_after_the_download(world, convert, monkeypatch):
    response = convert("dropbox", "/docs/a.pdf", authorization="Bearer eyJ.user.jwt", source_token="sl.provider")
    [kwargs] = convert.enqueued
    job_id = str(response.job_id)
    assert "auth_token" not in kwargs and "sl.provider" not in str(kwargs) and "eyJ" not in str(kwargs)
    assert world.redis.get_source_token(job_id) == "sl.provider"

    seen = {}

    class Handler:
        async def download(self, source, temp_path, auth_token=None):
            seen["token"] = auth_token
            raise RuntimeError("stop after the download")

    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Handler())
    monkeypatch.setattr(tasks, "get_es_client", lambda: SimpleNamespace())
    monkeypatch.setattr(tasks.process_conversion, "retry", lambda **kw: RuntimeError("retry"))
    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert seen["token"] == "sl.provider"
    assert world.redis.get_source_token(job_id) == "sl.provider"  # a failed download keeps it for the retry

    class Good:
        async def download(self, source, temp_path, auth_token=None):
            path = temp_path / "a.pdf"
            path.write_bytes(b"%PDF-1.4")
            seen["token2"] = auth_token
            return path

    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Good())
    monkeypatch.setattr(tasks, "should_split_pdf", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert seen["token2"] == "sl.provider"
    assert world.redis.get_source_token(job_id) is None


def test_a_provider_file_over_the_limit_fails_once_without_retry_and_cleans_up(world, convert, monkeypatch, tmp_path):
    from workers.sources import SourceFileTooLarge

    response = convert("dropbox", "/docs/a.pdf", authorization="Bearer eyJ.user.jwt", source_token="sl.provider")
    [kwargs] = convert.enqueued
    job_id = str(response.job_id)
    monkeypatch.setattr(tasks.settings, "temp_storage_path", str(tmp_path))

    class Huge:
        async def download(self, source, temp_path, auth_token=None):
            (temp_path / "partial.bin").write_bytes(b"x")
            raise SourceFileTooLarge(1)

    def no_retry(**kw):
        raise AssertionError("a file over the limit must not be retried")

    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Huge())
    monkeypatch.setattr(tasks, "get_es_client", lambda: SimpleNamespace())
    monkeypatch.setattr(tasks.process_conversion, "retry", no_retry)

    result = tasks.process_conversion.run(**kwargs)

    assert result["status"] == "failed"
    assert result["error"] == "FILE_TOO_LARGE: The file is too large. Maximum size: 1 MB."
    with world.Session() as db:
        job = db.get(Job, job_id)
        assert job.status == JobStatus.FAILED and job.error_message == result["error"]
    assert world.redis.get_source_token(job_id) is None
    assert not (tmp_path / job_id).exists()


def _cloud_retry_setup(world, convert, monkeypatch, tmp_path):
    response = convert("gdrive", "file-id", authorization="Bearer eyJ.user.jwt", source_token="ya29.provider")
    [kwargs] = convert.enqueued
    job_id = str(response.job_id)
    monkeypatch.setattr(tasks.settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(tasks, "get_es_client", lambda: SimpleNamespace())
    monkeypatch.setattr(tasks.process_conversion, "retry", lambda **kw: RuntimeError("retry"))
    calls = []

    class Drive:
        async def download(self, source, temp_path, auth_token=None):
            calls.append(auth_token)
            if auth_token is None:
                raise RuntimeError("401: the provider needs its credential")
            path = temp_path / "a.pdf"
            path.write_bytes(b"%PDF-1.4")
            (temp_path / "stale-output.md").write_text("half done")
            return path

    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Drive())
    return kwargs, job_id, calls


def test_a_retry_reuses_the_provider_download_without_the_token(world, convert, monkeypatch, tmp_path):
    kwargs, job_id, calls = _cloud_retry_setup(world, convert, monkeypatch, tmp_path)
    monkeypatch.setattr(tasks, "_will_retry", lambda task: True)
    monkeypatch.setattr(tasks, "should_split_pdf", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("convert failed")))

    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert calls == ["ya29.provider"]
    assert world.redis.get_source_token(job_id) is None  # dropped right after the download
    assert (tmp_path / job_id / "a.pdf").is_file()  # the retry's source survives
    assert not (tmp_path / job_id / "stale-output.md").exists()

    converted = []
    monkeypatch.setattr(tasks, "should_split_pdf", lambda *a, **k: False)
    monkeypatch.setattr(tasks, "_converter_for", lambda *a, **k: object())
    monkeypatch.setattr(tasks, "_convert", lambda converter, path, *a, **k: converted.append(path)
                        or (_ for _ in ()).throw(RuntimeError("stop")))
    monkeypatch.setattr(tasks, "_will_retry", lambda task: False)
    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert calls == ["ya29.provider"]  # the provider was not called again
    assert converted == [tmp_path / job_id / "a.pdf"]
    assert not (tmp_path / job_id).exists()  # the last attempt cleans everything


def test_a_failed_download_still_retries_with_the_token(world, convert, monkeypatch, tmp_path):
    kwargs, job_id, calls = _cloud_retry_setup(world, convert, monkeypatch, tmp_path)
    monkeypatch.setattr(tasks, "_will_retry", lambda task: True)

    class Flaky:
        async def download(self, source, temp_path, auth_token=None):
            calls.append(auth_token)
            (temp_path / "partial.bin").write_bytes(b"x")
            raise RuntimeError("network")

    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Flaky())
    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert world.redis.get_source_token(job_id) == "ya29.provider"
    assert not (tmp_path / job_id).exists()  # no finished download: nothing to reuse
    with pytest.raises(RuntimeError):
        tasks.process_conversion.run(**kwargs)
    assert calls == ["ya29.provider", "ya29.provider"]


def test_an_unscheduled_retry_settles_and_removes_the_kept_download(world, convert, monkeypatch, tmp_path):
    kwargs, job_id, calls = _cloud_retry_setup(world, convert, monkeypatch, tmp_path)
    monkeypatch.setattr(tasks, "_will_retry", lambda task: True)
    monkeypatch.setattr(tasks, "should_split_pdf", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("convert failed")))

    def broker_down(**kw):
        raise OSError("broker down")

    monkeypatch.setattr(tasks.process_conversion, "retry", broker_down)
    with pytest.raises(OSError):
        tasks.process_conversion.run(**kwargs)
    with world.Session() as db:
        assert db.get(Job, job_id).status == JobStatus.FAILED
    assert world.redis.get_source_token(job_id) is None
    assert not (tmp_path / job_id).exists()


def test_a_marker_without_its_file_is_not_a_reusable_source(tmp_path):
    (tmp_path / ".source_ready").write_text("gone.pdf")
    assert tasks._reusable_source(tmp_path) is None
    (tmp_path / ".source_ready").write_text("../escape.pdf")
    assert tasks._reusable_source(tmp_path) is None


def test_a_truncated_download_is_not_reused(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    tasks._mark_source_ready(tmp_path, tmp_path / "a.pdf")
    assert tasks._reusable_source(tmp_path) == tmp_path / "a.pdf"
    (tmp_path / "a.pdf").write_bytes(b"%PDF")
    assert tasks._reusable_source(tmp_path) is None


def test_a_provider_file_named_like_the_marker_is_renamed(tmp_path):
    for name in (".source_ready", ".source_ready.tmp"):
        (tmp_path / name).write_bytes(b"%PDF-1.4")
        path = tasks._mark_source_ready(tmp_path, tmp_path / name)
        assert path.name == "source.bin" and path.read_bytes() == b"%PDF-1.4"
        assert tasks._reusable_source(tmp_path) == path
        path.unlink()


def test_a_retry_of_a_settled_job_removes_the_kept_download(world, convert, monkeypatch, tmp_path):
    kwargs, job_id, calls = _cloud_retry_setup(world, convert, monkeypatch, tmp_path)
    work = tmp_path / job_id
    work.mkdir()
    (work / "a.pdf").write_bytes(b"%PDF-1.4")
    tasks._mark_source_ready(work, work / "a.pdf")
    with world.Session() as db:
        db.get(Job, job_id).status = JobStatus.CANCELLED
        db.commit()
    assert tasks.process_conversion.run(**kwargs)["status"] == "discarded"
    assert not work.exists() and calls == []
