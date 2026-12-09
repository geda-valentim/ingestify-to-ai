"""
Document pages overflow to Modal (docling-remote, D5): a document_conversion
route accepts remote engines with vision's rules (a local step is required, local
and remote engines never share a step, a remote step without conditions overflows
at `min_backlog=260`). End to end with a fake `modal`: the split hands its pages
to the backlog (tasks._submit_page, the real entry), the local worker is busy,
only the page that finds the backlog at the threshold goes to modal_1, and it is
published like a local page. Only users allowed remote work (remote_allowed_for=
admins: ROOT) overflow, a page whose job wants image assets never does, and the
user's US$ 5 limit counts what every feature already spent.
"""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import routing_admin_routes
from shared.engines import budget, dispatch, routing
from shared.models import Engine, EngineUsage, JobConfiguration, JobDispatch, JobStatus, User
from tests._engines_world import ALICE, ROOT
from tests.test_remote_docling import (FEATURE, LOCAL, MODAL, T4, TOKEN_ID, add_document, add_modal,  # noqa: F401
                                       page_row, world)
from workers import tasks
from workers.engines import remote
from workers.engines.modal_apps import docling_protocol, fingerprint

THRESHOLD = routing.DOCLING_OVERFLOW_MIN_BACKLOG


def save_route(world, *steps, **values):  # noqa: F811
    """The route as the admin API saves it: CLI-parsed steps, full validation (deploy fingerprint included), audited"""
    values.setdefault("user_period_limit_usd", Decimal("5"))
    spec = routing.RouteSpec(steps=[routing.parse_step(text) for text in steps], **values)
    with world.Session() as db:
        route, warnings = routing.put_route(db, FEATURE, spec, version=None, actor_user_id=None, auth_method="cli",
                                            fingerprint_of=remote.expected_fingerprint,
                                            remote_worker_alive=lambda: True)
        saved = route.steps
    world.dispatcher_alive(datetime.utcnow())
    dispatch.reset_caches()
    return saved, warnings


def tick(world):  # noqa: F811
    # Items are enqueued at the wall clock by the split; place them a moment later
    return world.tick(at=datetime.utcnow() + timedelta(seconds=1))


def on_modal(world):  # noqa: F811
    return world.count(EngineUsage, engine_id=MODAL, feature=FEATURE)


def submit(world, job_id, numbers, which, options=None):  # noqa: F811
    """What split_pdf_task does for each page of a routed document"""
    for n in which:
        tasks._submit_page(numbers[n], job_id, n, options or {},
                           page_file_path=str(world.tmp / job_id / "pages" / f"page_{n:04d}.pdf"))


def item_of(world, page_job_id):  # noqa: F811
    with world.Session() as db:
        d = db.query(JobDispatch).filter(JobDispatch.subject_id == page_job_id).one()
        db.expunge(d)
        return d


def run_remote(world, usage_id):  # noqa: F811
    return remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=world.es)


# --- validation ----------------------------------------------------------------------------------


def test_a_remote_page_step_without_conditions_overflows_at_the_default_threshold(world):  # noqa: F811
    add_modal(world)
    steps, warnings = save_route(world, "local", "modal_1")
    assert THRESHOLD == 260  # 90 s cold start / (0.70 s per page / 2 local slots)
    assert steps[0]["engine_ids"] == [LOCAL] and "when" not in steps[0]
    assert steps[1]["engine_ids"] == [MODAL] and steps[1]["when"] == {"min_backlog": THRESHOLD}
    assert warnings == []
    steps, _ = save_route(world, "local", "modal_1 min_backlog=40")  # the operator's own threshold
    assert steps[1]["when"] == {"min_backlog": 40}
    steps, _ = save_route(world, "local", "modal_1 min_wait=120")  # min_wait is accepted as given
    assert steps[1]["when"] == {"min_wait_seconds": 120}
    # Vision keeps its own default
    assert routing.OVERFLOW_MIN_BACKLOG == {"vision": routing.VISION_OVERFLOW_MIN_BACKLOG, FEATURE: THRESHOLD,
                                            "faces": routing.FACES_OVERFLOW_MIN_BACKLOG}  # faces-remote FC6
    assert routing.VISION_OVERFLOW_MIN_BACKLOG == 15


def test_a_page_route_refuses_mixed_steps_and_a_remote_only_route(world):  # noqa: F811
    add_modal(world)
    with pytest.raises(routing.RouteError, match="A document_conversion step cannot mix local and remote"):
        save_route(world, "local,modal_1")
    with pytest.raises(routing.RouteError, match="page retries run on local engines only"):
        save_route(world, "modal_1", remote_allowed_for="all", remote_data_notice="pages go to Modal")
    with pytest.raises(routing.RouteError, match="needs a local step"):
        save_route(world, "modal_1")


def test_vision_keeps_its_refusal_texts():
    """The generalised rules say exactly what vision's said (clients and the admin UI match them)"""
    assert routing._LOCAL_STEP_REQUIRED["vision"] == ("A vision route with a remote step needs a local step: "
                                                      "/images/analyze runs on local engines only")


def test_a_modal_account_with_another_docling_or_without_the_app_is_refused(world):  # noqa: F811
    add_modal(world, docling_version="2.87.0")
    with pytest.raises(routing.RouteError, match="deployed docling is 2.87.0") as exc:
        save_route(world, "local", "modal_1")
    assert exc.value.status == 409
    with world.Session() as db:
        db.get(Engine, MODAL).deployments = {}
        db.commit()
    with pytest.raises(routing.RouteError, match="document_conversion is not_deployed"):
        save_route(world, "local", "modal_1")


def test_four_accounts_with_all_three_features_fit_worker_remote(world):  # noqa: F811
    """REMOTE_WORKER_CONCURRENCY 32 (G1; 24 before spec 0025): 4 accounts x (transcription + vision + pages) x 1 slot = 12 <= 30"""
    add_modal(world)
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        steps = [{"engine_ids": [MODAL]}] * 4
        config = {"features": {name: dict(T4) for name in ("transcription", "vision", FEATURE)}}
        assert routing.remote_capacity(db, steps, overrides={MODAL: config}) == 12
    assert routing.remote_threads_available() >= 12


def test_the_admin_api_applies_the_same_rules(world, monkeypatch):  # noqa: F811
    add_modal(world)
    monkeypatch.setattr(routing_admin_routes, "fingerprint_of", remote.expected_fingerprint)
    monkeypatch.setattr(routing_admin_routes, "_remote_worker_alive", lambda: True)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))

    def put(*steps):
        body = routing_admin_routes.RouteUpdate(steps=[{"engine_ids": list(s)} for s in steps],
                                                user_period_limit_usd=5)
        with world.Session() as db:
            return asyncio.run(routing_admin_routes.put_route(FEATURE, body, request, db.get(User, ROOT), db))

    with pytest.raises(HTTPException) as exc:
        put(["local", "modal_1"])
    assert exc.value.status_code == 422
    view = put(["local"], ["modal_1"])
    assert view["steps"][1]["when"] == {"min_backlog": THRESHOLD}
    assert view["user_period_limit_usd"] == 5 and view["remote_allowed_for"] == "admins"


def test_routing_pages_keeps_the_accounts_whisper_and_vision_deploys_current():
    """Runbook step `set-capacity modal_N document_conversion`: the other apps must not turn needs_redeploy"""
    from shared.engines.capacity import Binding

    whisper = {"gpu_type": "L4", "workers": 1, "executions_per_worker": 1, "vram_override_gb": 3.0}  # production
    vision = {"gpu_type": "T4", "workers": 1}
    before = {"features": {"transcription": dict(whisper), "vision": dict(vision)}}
    after = {"features": {**before["features"], FEATURE: dict(T4)},
             "feature_settings": {FEATURE: {"cold_start_seconds": 90, "page_seconds": 5}}}
    for name, binding in (("transcription", whisper), ("vision", vision)):
        assert fingerprint.expected_fingerprint(name, after, Binding(**binding)) == \
            fingerprint.expected_fingerprint(name, before, Binding(**binding))


# --- end to end: local saturated -> overflow to Modal -> the page is published -------------------


def _document(world, user=ROOT, extra=2):  # noqa: F811
    """A document with THRESHOLD + extra pages, split; the local engine has one slot"""
    return add_document(world, pages=THRESHOLD + extra, user=user, minio=False)


def test_pages_overflow_to_modal_only_at_the_threshold_and_are_published(world):  # noqa: F811
    add_modal(world)
    save_route(world, "local", "modal_1")
    job_id, numbers = _document(world)

    submit(world, job_id, numbers, [1])
    assert tick(world).placed == [(item_of(world, numbers[1]).id, "local", 1)]  # the local worker is busy

    submit(world, job_id, numbers, range(2, THRESHOLD + 1))  # THRESHOLD - 1 pages wait
    second = item_of(world, numbers[2])
    assert second.remote_allowed is True and second.state == "waiting"
    assert second.payload["assets"] is False and second.payload["units"] == {"pages": 1}
    assert tick(world).placed == [] and on_modal(world) == 0  # threshold - 1 waiting: the local worker's turn

    submit(world, job_id, numbers, [THRESHOLD + 1])  # the threshold: the oldest waiting page overflows
    assert tick(world).placed == [(second.id, "modal_1", 2)]
    assert world.count(JobDispatch, feature=FEATURE, state="waiting") == THRESHOLD - 1

    usage_id = item_of(world, numbers[2]).usage_id
    assert run_remote(world, usage_id) == "succeeded"
    [request] = world.fake.account(TOKEN_ID).spawned
    assert request["options"]["filename"] == "page_0002.pdf"
    page = page_row(world, job_id, 2)
    assert page.status == JobStatus.COMPLETED and "Hello from Modal" in page.markdown_content
    assert item_of(world, numbers[2]).state == "done"
    assert world.job(job_id).pages_completed == 1 and world.job(job_id).status == JobStatus.PROCESSING
    usage = world.usage(usage_id)
    assert usage.user_id == ROOT and Decimal("0") < usage.actual_usd < Decimal("5")


def test_a_user_without_remote_use_never_overflows(world):  # noqa: F811
    add_modal(world)
    save_route(world, "local", "modal_1")
    job_id, numbers = _document(world, user=ALICE)
    submit(world, job_id, numbers, range(1, THRESHOLD + 3))
    assert item_of(world, numbers[2]).remote_allowed is False
    assert len(tick(world).placed) == 1 and on_modal(world) == 0
    assert world.fake.account(TOKEN_ID).spawned == []


def test_a_page_whose_job_wants_image_assets_never_overflows(world):  # noqa: F811
    add_modal(world)
    save_route(world, "local", "modal_1")
    job_id, numbers = _document(world)
    with world.Session() as db:
        db.add(JobConfiguration(job_id=job_id, operation="conversion", options={"image_mode": "referenced"},
                                fingerprint="f" * 64))
        db.commit()
    submit(world, job_id, numbers, range(1, THRESHOLD + 3))
    assert item_of(world, numbers[2]).payload["assets"] is True
    assert len(tick(world).placed) == 1 and on_modal(world) == 0


def test_local_only_pages_never_hide_an_eligible_page_from_the_overflow(world):  # noqa: F811
    """
    A long document with image assets is split first, then one without: the backlog
    is past the threshold and the local worker is busy. The assets pages are refused
    on Modal for good, so they are submitted without remote_allowed and stay out of
    the dispatcher's remote window (its head rows); the eligible page overflows.
    """
    from workers.engines import dispatcher

    add_modal(world)
    save_route(world, "local", "modal_1")
    first, first_numbers = _document(world)
    with world.Session() as db:
        db.add(JobConfiguration(job_id=first, operation="conversion", options={"image_mode": "referenced"},
                                fingerprint="f" * 64))
        db.commit()
    submit(world, first, first_numbers, [1])
    assert len(tick(world).placed) == 1  # the local worker is busy
    submit(world, first, first_numbers, range(2, THRESHOLD + 3))
    assert THRESHOLD + 1 > dispatcher.HEAD
    assert item_of(world, first_numbers[2]).remote_allowed is False
    second, second_numbers = add_document(world, pages=1, minio=False)
    submit(world, second, second_numbers, [1])
    eligible = item_of(world, second_numbers[1])
    assert eligible.remote_allowed is True
    assert tick(world).placed == [(eligible.id, "modal_1", 2)]


def test_a_page_retry_is_queued_without_remote_allowed(world):  # noqa: F811
    """page_retry submits the whole PDF (needs_page_file): never remote, so never in the remote window"""
    add_modal(world)
    save_route(world, "local", "modal_1")
    job_id, numbers = add_document(world, pages=1, minio=False)
    payload = dispatch.page_payload(page_job_id=numbers[1], parent_job_id=job_id, page_number=1, options={},
                                    source_pdf_path=str(world.tmp / job_id / "doc.pdf"), today_queue="ingestify")
    assert dispatch.submit(feature=FEATURE, job_id=job_id, subject_type="page", subject_id=numbers[1], user_id=ROOT,
                           remote_use=True, payload=payload, today=None, celery=world.celery,
                           session_factory=world.Session) == "queued"
    assert item_of(world, numbers[1]).remote_allowed is False


def test_the_users_us5_limit_counts_what_every_feature_already_spent(world):  # noqa: F811
    add_modal(world)
    save_route(world, "local", "modal_1")
    with world.Session() as db:  # US$ 5 of transcription already settled this period
        db.add(EngineUsage(kind="job", engine_id=MODAL, feature="transcription", subject_type="job",
                           subject_id="earlier", attempt=1, user_id=ROOT, status="settled",
                           actual_usd=Decimal("5"), heartbeat_at=world.now,
                           period_start=budget.period_start(db.get(Engine, MODAL), datetime.utcnow())))
        db.commit()
    job_id, numbers = _document(world)
    submit(world, job_id, numbers, range(1, THRESHOLD + 3))
    assert len(tick(world).placed) == 1 and on_modal(world) == 0
    assert world.fake.account(TOKEN_ID).spawned == []


def test_a_deployed_docling_that_differs_from_the_local_one_never_takes_a_page(world):  # noqa: F811
    add_modal(world)
    save_route(world, "local", "modal_1")
    with world.Session() as db:
        engine = db.get(Engine, MODAL)
        engine.deployments = {FEATURE: {**engine.deployments[FEATURE], "docling_version": "9.9.9"}}
        db.commit()
    job_id, numbers = _document(world)
    submit(world, job_id, numbers, range(1, THRESHOLD + 3))
    assert len(tick(world).placed) == 1 and on_modal(world) == 0
    assert docling_protocol.DOCLING_VERSION != "9.9.9"
