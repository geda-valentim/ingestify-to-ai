"""
Service tiers, slice F1 (spec 0025): data and contract, no behaviour change.

- resolution: auto -> the API key's default -> standard; CA5 (SERVICE_TIER_INVALID),
  CA6 (SERVICE_TIER_NOT_ALLOWED), CA7 (SERVICE_TIER_REQUIRES_ASYNC), each in its
  endpoint family's envelope (`error_code` under /images/*, `detail.code` elsewhere);
- the flag off (CA1/CA3): any valid tier is accepted and processed as standard;
- job_dispatches records the tier and its priority (3/5/7) through submit, the
  fallback reservation and the maintenance branch;
- children inherit jobs.service_tier at submit (CA13b), never through kwargs;
- GET /jobs/{id} and GET /jobs show the tier (CA13);
- API keys: default_service_tier on create and PATCH;
- the migration (CA4), the boot patcher, the permission and the compose flag.
"""

import base64
import importlib.util
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from api import apikey_routes, face_routes
from shared import service_tiers
from shared.config import get_settings
from shared.engines import dispatch
from shared.iam import catalog
from shared.models import APIKey, Job, JobDispatch, JobStatus, Page, User
from tests._engines_world import ALICE as W_ALICE, ROOT as W_ROOT, World
from tests.test_upload_projects import (  # noqa: F401  (fixtures)
    ALICE, PNG, _unique, add_key, api_key, db, env, job_of, jwt, post,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
ADMIN = "user-admin"
FLEX_KEY = "doc2md_sk_flex-default"
PRIORITY_KEY = "doc2md_sk_priority-default"


@pytest.fixture
def tiers_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)


@pytest.fixture
def tiers_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", False)


@pytest.fixture
def admin(db):  # noqa: F811
    db.add(User(id=ADMIN, email="admin@example.com", username="admin", hashed_password="x", is_admin=True))
    db.commit()
    return ADMIN


@pytest.fixture
def client(env):  # noqa: F811
    """The routes of test_upload_projects plus /api-keys and /images/faces"""
    env.client.app.include_router(apikey_routes.router, prefix="/api-keys")
    env.client.app.include_router(face_routes.router)
    return env


def code(response):
    detail = response.json()["detail"]
    return detail.get("error_code") or detail.get("code")


# --- resolution (unit) -------------------------------------------------------------------


@pytest.mark.parametrize("flag", [False, True])
@pytest.mark.parametrize("value", ["bogus", "AUTO", "Priority", "batch", "0"])
def test_ca5_an_unknown_tier_is_refused_whatever_the_flag(monkeypatch, flag, value):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", flag)
    with pytest.raises(service_tiers.ServiceTierError) as refused:
        service_tiers.resolve(value)
    assert (refused.value.code, refused.value.status_code) == ("SERVICE_TIER_INVALID", 422)


@pytest.mark.parametrize("sent", [None, "", "  ", "auto"])
def test_ca1_nothing_or_auto_without_a_key_default_is_standard(tiers_on, sent):
    assert service_tiers.resolve(sent) == service_tiers.Resolution("auto", "standard")


def test_auto_takes_the_keys_default(tiers_on):
    key = SimpleNamespace(default_service_tier="flex")
    assert service_tiers.resolve("auto", api_key=key) == service_tiers.Resolution("auto", "flex")
    # an explicit tier wins over the key's default
    assert service_tiers.resolve("standard", api_key=key).applied == "standard"
    # a value written behind the API's back is never trusted
    assert service_tiers.resolve(None, api_key=SimpleNamespace(default_service_tier="turbo")).applied == "standard"


@pytest.mark.parametrize("sent,wait", [("priority", False), ("flex", True), ("standard", True)])
def test_ca3_flag_off_accepts_any_valid_tier_as_standard(tiers_off, sent, wait):
    resolution = service_tiers.resolve(sent, wait=wait, allowed=lambda: pytest.fail("not consulted while off"))
    assert resolution == service_tiers.Resolution(sent, "standard")


def test_ca6_priority_needs_the_permission_and_is_never_downgraded(tiers_on):
    with pytest.raises(service_tiers.ServiceTierError) as refused:
        service_tiers.resolve("priority", allowed=False)
    assert (refused.value.code, refused.value.status_code) == ("SERVICE_TIER_NOT_ALLOWED", 403)
    assert service_tiers.resolve("priority", allowed=lambda: True).applied == "priority"
    # a key default of priority is checked again at use
    with pytest.raises(service_tiers.ServiceTierError):
        service_tiers.resolve("auto", api_key=SimpleNamespace(default_service_tier="priority"), allowed=False)


def test_ca7_flex_needs_wait_false_also_through_a_key_default(tiers_on):
    for sent, key in (("flex", None), ("auto", SimpleNamespace(default_service_tier="flex"))):
        with pytest.raises(service_tiers.ServiceTierError) as refused:
            service_tiers.resolve(sent, api_key=key, wait=True)
        assert (refused.value.code, refused.value.status_code) == ("SERVICE_TIER_REQUIRES_ASYNC", 422)
        assert service_tiers.resolve(sent, api_key=key, wait=False).applied == "flex"


def test_the_stored_tier_reads_as_standard_when_null_and_maps_to_its_priority():
    assert service_tiers.of(None) == "standard" and service_tiers.of("weird") == "standard"
    assert [service_tiers.priority_of(t) for t in ("priority", "standard", "flex", None)] == [3, 5, 7, 5]


def test_the_codes_have_both_languages():
    from shared.error_catalog import render
    for code_ in ("SERVICE_TIER_INVALID", "SERVICE_TIER_NOT_ALLOWED", "SERVICE_TIER_REQUIRES_ASYNC"):
        assert render(code_, lang="en") != code_ and render(code_, lang="pt") != code_


# --- /images/* (error_code envelope) ---------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["/images/describe", "/images/ocr", "/images/describe/upload",
                                      "/images/ocr/upload", "/images/analyze/upload"])
def test_ca5_images_answer_error_code_and_write_nothing(client, endpoint):
    response = post(client, endpoint, {"project": "P", "service_tier": "bogus"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["error_code"] == "SERVICE_TIER_INVALID"
    assert client.db.query(Job).count() == 0 and client.enqueued == []


def test_ca5_analyze_and_faces_json_answer_error_code(client):
    image = base64.b64encode(_unique(PNG)).decode()
    for path, body in (("/images/analyze", {"task": "<CAPTION>"}), ("/images/analyze", {"mode": "full"}),
                       ("/images/faces", {})):
        response = client.client.post(path, headers={**jwt(), "Idempotency-Key": "k1"},
                                      json={"image_base64": image, "project": "P", "service_tier": "bogus", **body})
        assert response.status_code == 422, (path, response.text)
        assert response.json()["detail"]["error_code"] == "SERVICE_TIER_INVALID"
    assert client.db.query(Job).count() == 0


@pytest.mark.parametrize("value", [5, True, ["flex"], {"tier": "flex"}])
def test_ca5_a_non_string_tier_in_json_is_service_tier_invalid(client, value):
    """Not pydantic's generic validation error: the family's envelope with SERVICE_TIER_INVALID"""
    image = base64.b64encode(_unique(PNG)).decode()
    for path, body in (("/images/describe", {}), ("/images/ocr", {}), ("/images/analyze", {"task": "<CAPTION>"}),
                       ("/images/analyze", {"mode": "full"}), ("/images/faces", {})):
        response = client.client.post(path, headers={**jwt(), "Idempotency-Key": "k1"},
                                      json={"image_base64": image, "project": "P", "service_tier": value, **body})
        assert response.status_code == 422, (path, response.text)
        assert response.json()["detail"]["error_code"] == "SERVICE_TIER_INVALID", path
    bad = client.client.post("/api-keys/", headers=jwt(), json={"name": "x", "default_service_tier": value})
    assert (bad.status_code, bad.json()["detail"]["code"]) == (422, "SERVICE_TIER_INVALID")
    assert client.db.query(Job).count() == 0 and client.db.query(APIKey).count() == 0


def test_the_multipart_full_and_faces_forms_accept_the_field(client):
    files = {"file": ("foto.png", _unique(PNG), "image/png")}
    full = client.client.post("/images/analyze/upload", headers=jwt(), files=files,
                              data={"mode": "full", "project": "P", "service_tier": "standard"})
    assert code(full) == "IMAGE_IDEMPOTENCY_KEY_REQUIRED"  # past the allow-list, not IMAGE_FIELDS_INCOMPATIBLE_FULL
    faces = client.client.post("/images/faces/upload", headers={**jwt(), "Idempotency-Key": "k"}, files=files,
                               data={"project": "P", "service_tier": "standard"})
    assert code(faces) != "FACE_UPLOAD_FIELDS_INVALID"


def test_ca7_flex_with_the_default_wait_is_refused_before_any_write(client, tiers_on):
    response = post(client, "/images/describe", {"project": "P", "service_tier": "flex"})  # wait defaults to true
    assert response.status_code == 422
    assert response.json()["detail"]["error_code"] == "SERVICE_TIER_REQUIRES_ASYNC"
    assert client.db.query(Job).count() == 0 and list(client.tmp.rglob("*.png")) == []


WAIT_ENDPOINTS = [  # every endpoint that accepts `wait` (CA7): (path, JSON body or None, form or None)
    ("/images/describe", {}, None), ("/images/ocr", {}, None),
    ("/images/analyze", {"task": "<CAPTION>"}, None), ("/images/analyze", {"mode": "full"}, None),
    ("/images/faces", {}, None),
    ("/images/describe/upload", None, {}), ("/images/ocr/upload", None, {}),
    ("/images/analyze/upload", None, {}), ("/images/analyze/upload", None, {"mode": "full"}),
    ("/images/faces/upload", None, {}),
]


@pytest.mark.parametrize("path,body,form", WAIT_ENDPOINTS)
def test_ca7_every_endpoint_with_wait_refuses_flex_with_wait_true(client, tiers_on, path, body, form):
    headers = {**jwt(), "Idempotency-Key": "k-ca7"}
    if body is not None:
        response = client.client.post(path, headers=headers, json={
            "image_base64": base64.b64encode(_unique(PNG)).decode(), "project": "P",
            "service_tier": "flex", "wait": True, **body})
    else:
        response = client.client.post(path, headers=headers, files={"file": ("foto.png", _unique(PNG), "image/png")},
                                      data={"project": "P", "service_tier": "flex", "wait": "true", **form})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["error_code"] == "SERVICE_TIER_REQUIRES_ASYNC"
    assert client.db.query(Job).count() == 0


def test_flex_without_wait_is_queued_at_flex(client, tiers_on):
    response = post(client, "/images/describe", {"project": "P", "service_tier": "flex", "wait": False})
    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["service_tier_requested"], body["service_tier"]) == ("flex", "flex")
    assert job_of(client, response).service_tier == "flex"


def test_ca6_priority_without_permission_is_403_with_permission_runs_at_priority(client, tiers_on, admin):
    refused = post(client, "/images/ocr/upload", {"project": "P", "service_tier": "priority"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["error_code"] == "SERVICE_TIER_NOT_ALLOWED"
    assert client.db.query(Job).count() == 0

    allowed = post(client, "/images/ocr/upload", {"project": "P", "service_tier": "priority"}, headers=jwt(ADMIN))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["service_tier"] == "priority"
    assert job_of(client, allowed).service_tier == "priority"


def test_ca3_images_with_the_flag_off_echo_the_request_and_run_standard(client, tiers_off):
    response = post(client, "/images/describe", {"project": "P", "service_tier": "flex"})  # wait=true: no 422
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["service_tier_requested"], body["service_tier"]) == ("flex", "standard")
    assert job_of(client, response).service_tier == "standard"


def test_a_flex_key_default_with_wait_true_is_422_and_with_wait_false_is_flex(client, tiers_on):
    key = add_key(client.db, FLEX_KEY)
    key.default_service_tier = "flex"
    client.db.commit()
    refused = post(client, "/images/describe", {"project": "P"}, headers=api_key(FLEX_KEY))
    assert code(refused) == "SERVICE_TIER_REQUIRES_ASYNC"
    queued = post(client, "/images/describe", {"project": "P", "wait": False}, headers=api_key(FLEX_KEY))
    assert queued.status_code == 202, queued.text
    assert (queued.json()["service_tier_requested"], queued.json()["service_tier"]) == ("auto", "flex")


def test_a_priority_key_default_is_checked_again_at_use(client, tiers_on):
    key = add_key(client.db, PRIORITY_KEY)
    key.default_service_tier = "priority"  # e.g. written while the owner still had the permission
    client.db.commit()
    response = post(client, "/images/describe", {"project": "P", "wait": False}, headers=api_key(PRIORITY_KEY))
    assert response.status_code == 403 and code(response) == "SERVICE_TIER_NOT_ALLOWED"


# --- /upload, /convert, /transcribe (detail.code envelope) --------------------------------------


@pytest.mark.parametrize("endpoint", ["/upload", "/convert", "/transcribe"])
def test_ca5_job_routes_answer_detail_code_and_write_nothing(client, endpoint):
    response = post(client, endpoint, {"project": "P", "service_tier": "bogus"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "SERVICE_TIER_INVALID"
    assert client.db.query(Job).count() == 0 and client.enqueued == []


@pytest.mark.parametrize("endpoint", ["/upload", "/convert", "/transcribe"])
def test_ca6_job_routes_refuse_priority_without_permission(client, tiers_on, endpoint):
    response = post(client, endpoint, {"project": "P", "service_tier": "priority"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "SERVICE_TIER_NOT_ALLOWED"
    assert client.db.query(Job).count() == 0


@pytest.mark.parametrize("endpoint", ["/upload", "/convert", "/transcribe"])
def test_job_routes_store_the_applied_tier(client, tiers_on, endpoint):
    response = post(client, endpoint, {"project": "P", "service_tier": "flex"})  # no wait here: flex is fine
    assert response.status_code == 200, response.text
    assert (response.json()["service_tier_requested"], response.json()["service_tier"]) == ("flex", "flex")
    assert job_of(client, response).service_tier == "flex"


def test_the_api_side_transcription_submits_carry_the_applied_tier(client, tiers_on, monkeypatch):
    """
    CA13b's first submit: /transcribe and an audio /upload hand the applied tier to
    dispatch.submit (which stores it with its priority: test_submit_records_the_tier_and_its_priority)
    """
    from api import routes

    seen = []
    monkeypatch.setattr(routes.engine_dispatch, "submit",
                        lambda **kw: seen.append((kw["feature"], kw["job_id"], kw.get("service_tier"))))
    transcribe = post(client, "/transcribe", {"project": "P", "service_tier": "flex"})
    upload = client.client.post("/upload", headers=jwt(), data={"project": "P", "service_tier": "flex"},
                                files={"file": ("talk.mp3", _unique(b"ID3audio"), "audio/mpeg")})
    assert transcribe.status_code == 200 and upload.status_code == 200, (transcribe.text, upload.text)
    assert seen == [("transcription", str(r.json()["job_id"]), "flex") for r in (transcribe, upload)]


@pytest.mark.parametrize("endpoint", ["/upload", "/convert", "/transcribe"])
def test_ca1_ca3_without_a_tier_or_with_the_flag_off_the_job_is_standard(client, tiers_off, endpoint):
    plain = post(client, endpoint, {"project": "P"})
    assert (plain.json()["service_tier_requested"], plain.json()["service_tier"]) == ("auto", "standard")
    asked = post(client, endpoint, {"project": "P", "service_tier": "priority"})
    assert asked.status_code == 200, asked.text
    assert (asked.json()["service_tier_requested"], asked.json()["service_tier"]) == ("priority", "standard")
    assert {job_of(client, plain).service_tier, job_of(client, asked).service_tier} == {"standard"}


def test_a_duplicate_reports_the_existing_jobs_tier(client, tiers_on):
    content = _unique(b"%PDF-1.4 same")
    first = post(client, "/upload", {"project": "P", "service_tier": "flex"}, content=content)
    again = post(client, "/upload", {"project": "P", "service_tier": "standard"}, content=content)
    assert again.json()["duplicate"] is True
    assert (again.json()["service_tier_requested"], again.json()["service_tier"]) == ("standard", "flex")
    assert again.json()["job_id"] == first.json()["job_id"]


def test_ca13_job_status_and_list_show_the_tier(client, tiers_on):
    flex = post(client, "/upload", {"project": "P", "service_tier": "flex"}).json()["job_id"]
    old = post(client, "/upload", {"project": "P"}).json()["job_id"]
    client.db.get(Job, old).service_tier = None  # a job from before spec 0025
    client.db.commit()

    assert client.client.get(f"/jobs/{flex}", headers=jwt()).json()["service_tier"] == "flex"
    assert client.client.get(f"/jobs/{old}", headers=jwt()).json()["service_tier"] == "standard"
    listed = {j["job_id"]: j["service_tier"] for j in client.client.get("/jobs", headers=jwt()).json()["jobs"]}
    assert listed == {flex: "flex", old: "standard"}


# --- API keys --------------------------------------------------------------------------------


def test_api_key_default_tier_on_create(client, admin):
    created = client.client.post("/api-keys/", headers=jwt(), json={"name": "bulk", "default_service_tier": "flex"})
    assert created.status_code == 201, created.text
    assert created.json()["default_service_tier"] == "flex"
    assert client.db.query(APIKey).filter_by(name="bulk").one().default_service_tier == "flex"

    for value in ("auto", "bogus"):
        bad = client.client.post("/api-keys/", headers=jwt(), json={"name": "x", "default_service_tier": value})
        assert (bad.status_code, bad.json()["detail"]["code"]) == (422, "SERVICE_TIER_INVALID")
    denied = client.client.post("/api-keys/", headers=jwt(), json={"name": "x", "default_service_tier": "priority"})
    assert (denied.status_code, denied.json()["detail"]["code"]) == (403, "SERVICE_TIER_NOT_ALLOWED")
    assert client.db.query(APIKey).filter_by(name="x").count() == 0
    # writing priority needs the permission whatever the flag says
    ok = client.client.post("/api-keys/", headers=jwt(ADMIN), json={"name": "fast", "default_service_tier": "priority"})
    assert ok.status_code == 201 and ok.json()["default_service_tier"] == "priority"


def test_api_key_patch_changes_only_what_is_sent(client):
    key = client.client.post("/api-keys/", headers=jwt(), json={"name": "k", "project": "Inbox"}).json()
    project = key["project"]

    tier_only = client.client.patch(f"/api-keys/{key['id']}", headers=jwt(), json={"default_service_tier": "flex"})
    assert tier_only.status_code == 200, tier_only.text
    assert (tier_only.json()["default_service_tier"], tier_only.json()["project"]) == ("flex", project)

    project_only = client.client.patch(f"/api-keys/{key['id']}", headers=jwt(), json={"project_id": None})
    assert (project_only.json()["default_service_tier"], project_only.json()["project"]) == ("flex", None)

    cleared = client.client.patch(f"/api-keys/{key['id']}", headers=jwt(), json={"default_service_tier": None})
    assert cleared.json()["default_service_tier"] is None

    assert client.client.patch(f"/api-keys/{key['id']}", headers=jwt(), json={}).status_code == 422
    denied = client.client.patch(f"/api-keys/{key['id']}", headers=jwt(), json={"default_service_tier": "priority"})
    assert (denied.status_code, denied.json()["detail"]["code"]) == (403, "SERVICE_TIER_NOT_ALLOWED")
    listed = client.client.get("/api-keys/", headers=jwt()).json()
    assert [k["default_service_tier"] for k in listed] == [None]


# --- dispatch rows ---------------------------------------------------------------------------


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    yield w
    w.close()


def _item_of(world, job_id):
    with world.Session() as s:
        d = s.query(JobDispatch).filter(JobDispatch.job_id == job_id).one()
        s.expunge(d)
        return d


@pytest.mark.parametrize("tier,priority", [(None, 5), ("standard", 5), ("priority", 3), ("flex", 7)])
def test_submit_records_the_tier_and_its_priority(world, tier, priority):
    world.set_route(["eng-local"])
    world.dispatcher_alive()
    job_id = world.add_job()
    payload = dispatch.transcription_payload(job_id, "/x.mp3", {}, "ingestify-audio")
    assert dispatch.submit(feature="transcription", job_id=job_id, user_id=W_ALICE, payload=payload, today=None,
                           celery=world.celery, session_factory=world.Session, service_tier=tier) == "queued"
    d = _item_of(world, job_id)
    assert (d.service_tier, d.priority) == (tier or "standard", priority)
    assert "service_tier" not in d.payload["kwargs"]


def test_the_fallback_reservation_records_the_tier(world):
    world.set_route(["eng-local"])  # dispatcher never seen: down, local_direct
    job_id = world.add_job()
    payload = dispatch.transcription_payload(job_id, "/x.mp3", {}, "ingestify-audio")
    assert dispatch.submit(feature="transcription", job_id=job_id, user_id=W_ALICE, payload=payload, today=None,
                           celery=world.celery, session_factory=world.Session, service_tier="flex") == "fallback"
    d = _item_of(world, job_id)
    assert (d.state, d.service_tier, d.priority) == ("bypassed", "flex", 7)
    assert world.usage(d.usage_id).service_tier == "flex"


def test_the_fallback_under_maintenance_records_the_tier(world, monkeypatch):
    from shared.engine_control import admission
    monkeypatch.setattr(admission, "placement_blocked", lambda db, engine, feature: True)
    world.set_route(["eng-local"])
    job_id = world.add_job()
    payload = dispatch.transcription_payload(job_id, "/x.mp3", {}, "ingestify-audio")
    assert dispatch.submit(feature="transcription", job_id=job_id, user_id=W_ALICE, payload=payload, today=None,
                           celery=world.celery, session_factory=world.Session, service_tier="priority") == "queued"
    d = _item_of(world, job_id)
    assert (d.state, d.service_tier, d.priority) == ("probing", "priority", 3)


def test_without_a_route_the_tier_changes_nothing(world):
    called = []
    assert dispatch.submit(feature="transcription", job_id="j", user_id=W_ALICE, payload={},
                           today=lambda: called.append(1), celery=world.celery, session_factory=world.Session,
                           service_tier="flex") == "today"
    assert called == [1] and world.count(JobDispatch) == 0


# --- inheritance (CA13b) -----------------------------------------------------------------------


def _set_tier(world, job_id, tier):
    with world.Session() as s:
        s.get(Job, job_id).service_tier = tier
        s.commit()


def test_ca13b_pages_inherit_the_main_jobs_tier(world):
    from shared.models import FeatureRoute
    from workers import tasks
    with world.Session() as s:
        s.add(FeatureRoute(feature="document_conversion", steps=[{"position": 1, "engine_ids": ["eng-local"],
                                                                  "group_strategy": "priority"}], version=1))
        s.commit()
    world.dispatcher_alive()
    job_id = world.add_job(name="doc.pdf")
    _set_tier(world, job_id, "flex")
    tasks._submit_page("page-1", job_id, 1, {}, page_file_path=str(world.tmp / "nope.pdf"))
    with world.Session() as s:
        d = s.query(JobDispatch).filter(JobDispatch.subject_id == "page-1").one()
        assert (d.subject_type, d.service_tier, d.priority) == ("page", "flex", 7)
        assert "service_tier" not in d.payload["kwargs"]


def test_ca13b_the_transcription_after_a_download_inherits_the_tier(world):
    from workers import tasks
    world.set_route(["eng-local"])
    world.dispatcher_alive()
    job_id = world.add_job()
    _set_tier(world, job_id, "priority")
    diverted, _path = tasks._divert_audio_to_backlog(job_id, world.tmp / "audio" / job_id / "aula.mp3",
                                                     {"is_audio": True}, world.redis)
    assert diverted
    d = _item_of(world, job_id)
    assert (d.service_tier, d.priority) == ("priority", 3)
    assert "service_tier" not in d.payload["kwargs"]


def test_ca13b_a_page_retry_inherits_the_tier(db, monkeypatch):  # noqa: F811
    from shared import page_retry
    seen = []
    monkeypatch.setattr(page_retry, "retry_source_pdf", lambda job, **kw: "/tmp/original.pdf")
    monkeypatch.setattr(page_retry.engine_dispatch, "submit", lambda **kw: seen.append(kw) or "queued")
    job = Job(id="main-1", user_id=ALICE, job_type="MAIN", status=JobStatus.PARTIAL, service_tier="flex")
    db.add(job)
    db.add(Page(job_id="main-1", page_number=2, page_job_id="old", status=JobStatus.FAILED))
    db.commit()
    pages = page_retry.locked_failed_pages(db, "main-1")
    queued, failed = page_retry.requeue_pages(
        db, job, pages, user_id=ALICE, remote_use=False, enqueue=lambda **kw: None, celery=None,
        minio_factory=lambda: None, temp_root="/tmp", today_queue="q")
    assert len(queued) == 1 and not failed
    assert seen[0]["service_tier"] == "flex"
    assert "service_tier" not in seen[0]["payload"]["kwargs"]


def test_faces_submits_at_the_jobs_tier(db, monkeypatch):  # noqa: F811
    from workers import image_full_tasks
    seen = []
    monkeypatch.setattr(image_full_tasks, "SessionLocal", lambda: db)
    monkeypatch.setattr(image_full_tasks, "_open_item", lambda db_, job_id: None)
    monkeypatch.setattr(dispatch, "submit", lambda **kw: seen.append(kw) or "queued")
    job = SimpleNamespace(user_id=ALICE, service_tier="flex")
    run = SimpleNamespace(dispatch_after=None, dispatch_attempts=0)
    then = image_full_tasks._dispatch_faces(db, job, run, "job-faces", datetime.utcnow())
    then()
    assert seen[0]["feature"] == "faces" and seen[0]["service_tier"] == "flex"


# --- the flex image stays on disk while it waits (§6, image_path) ----------------------------------


def test_the_handoff_of_a_waiting_item_survives_the_orphan_sweep_for_twelve_hours(world, monkeypatch):
    from workers import monitoring
    from workers.vision.image_input import image_handoff_dir, sweep_image_handoffs
    monkeypatch.setattr(monitoring, "SessionLocal", world.Session)
    waiting, orphan = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    with world.Session() as s:
        s.add(JobDispatch(feature="vision", subject_type="job", subject_id=waiting, job_id=waiting, state="waiting",
                          service_tier="flex", priority=7, payload={}, exclude_engines=[],
                          enqueued_at=world.now - timedelta(hours=12), updated_at=world.now))
        s.commit()
    twelve_hours_ago = time.time() - 12 * 3600 - 60
    for job_id in (waiting, orphan):
        directory = image_handoff_dir(world.tmp, job_id)
        directory.mkdir(parents=True)
        (directory / "foto.png").write_bytes(PNG)
        os.utime(directory, (twelve_hours_ago, twelve_hours_ago))

    assert sweep_image_handoffs(world.tmp, 3600, keep=monitoring._queued_vision_jobs()) == 1
    assert image_handoff_dir(world.tmp, waiting).is_dir() and not image_handoff_dir(world.tmp, orphan).exists()


# --- schema, boot, permission, compose --------------------------------------------------------------


def _migration():
    path = ROOT_DIR / "alembic" / "versions" / "c3f30030a1b2_service_tiers.py"
    spec = importlib.util.spec_from_file_location("rev_service_tiers", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    return revision


OLD_TABLES = {
    "job_dispatches": "CREATE TABLE job_dispatches (id INTEGER PRIMARY KEY, feature VARCHAR(40) NOT NULL, "
                      "state VARCHAR(16) NOT NULL, priority SMALLINT NOT NULL DEFAULT 5)",
    "engine_usage": "CREATE TABLE engine_usage (id INTEGER PRIMARY KEY, container_id VARCHAR(128), "
                    "exec_ended_at DATETIME, actual_usd NUMERIC(12, 6))",
    "jobs": "CREATE TABLE jobs (id VARCHAR(36) PRIMARY KEY)",
    "api_keys": "CREATE TABLE api_keys (id VARCHAR(36) PRIMARY KEY)",
    "feature_routes": "CREATE TABLE feature_routes (feature VARCHAR(40) PRIMARY KEY)",
}
NEW_COLUMNS = {("job_dispatches", "service_tier"), ("engine_usage", "service_tier"), ("engine_usage", "cap_weight"),
               ("jobs", "service_tier"), ("api_keys", "default_service_tier"), ("feature_routes", "tiers")}
NEW_INDEXES = {("job_dispatches", "ix_dispatch_feature_state_tier"), ("engine_usage", "ix_usage_container_exec_end")}


def _old_schema():
    engine = sa.create_engine("sqlite://", poolclass=sa.pool.StaticPool)
    with engine.begin() as conn:
        for ddl in OLD_TABLES.values():
            conn.execute(sa.text(ddl))
    return engine


def _shape(engine):
    inspector = sa.inspect(engine)
    columns = {(t, c["name"]) for t in OLD_TABLES for c in inspector.get_columns(t)}
    indexes = {(t, i["name"]) for t in OLD_TABLES for i in inspector.get_indexes(t)}
    return columns & NEW_COLUMNS, indexes & NEW_INDEXES


def test_ca4_the_migration_is_additive_reversible_and_old_inserts_still_work():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    revision = _migration()
    assert (revision.revision, revision.down_revision) == ("c3f30030a1b2", "b2e20029d0a6")

    def run(engine, fn):
        with engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                getattr(revision, fn)()

    engine = _old_schema()
    run(engine, "upgrade")
    run(engine, "upgrade")  # idempotent (the boot patcher may have run first)
    assert _shape(engine) == (NEW_COLUMNS, NEW_INDEXES)
    with engine.begin() as conn:
        # INSERTs as an image older than this revision writes them: no new column named
        conn.execute(sa.text("INSERT INTO job_dispatches (id, feature, state) VALUES (1, 'vision', 'waiting')"))
        conn.execute(sa.text("INSERT INTO engine_usage (id, actual_usd) VALUES (1, 0.5)"))
        conn.execute(sa.text("INSERT INTO jobs (id) VALUES ('j')"))
        assert conn.execute(sa.text("SELECT service_tier, priority FROM job_dispatches")).one() == ("standard", 5)
        tier, weight = conn.execute(sa.text("SELECT service_tier, cap_weight FROM engine_usage")).one()
        assert (tier, float(weight)) == ("standard", 1.0)
        assert conn.execute(sa.text("SELECT service_tier FROM jobs")).scalar() is None
    run(engine, "downgrade")
    assert _shape(engine) == (set(), set())
    with engine.begin() as conn:  # the rows survive the downgrade
        assert conn.execute(sa.text("SELECT count(*) FROM job_dispatches")).scalar() == 1


def test_the_boot_patcher_adds_the_same_columns_and_indexes():
    from shared.database import _ADDED_COLUMNS, _ADDED_INDEXES, _add_missing_columns

    engine = _old_schema()
    _add_missing_columns(engine)
    _add_missing_columns(engine)  # idempotent
    assert _shape(engine) == (NEW_COLUMNS, NEW_INDEXES)
    for table, column in NEW_COLUMNS:
        assert column in _ADDED_COLUMNS[table]
        model = {"job_dispatches": JobDispatch, "jobs": Job, "api_keys": APIKey}.get(table)
        if model is not None:
            assert column in model.__table__.columns
    assert {name for _t, name in NEW_INDEXES} <= set(_ADDED_INDEXES)
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO job_dispatches (id, feature, state) VALUES (1, 'vision', 'waiting')"))
        assert conn.execute(sa.text("SELECT service_tier FROM job_dispatches")).scalar() == "standard"


def test_the_priority_permission_is_platform_level_and_only_platform_admin_holds_it():
    permission = catalog.PERMISSIONS["engines.service_tier.priority"]
    assert (permission.level, permission.mutation) == (catalog.PLATFORM, False)
    holders = {key for key, role in catalog.ROLES.items() if "engines.service_tier.priority" in role.permissions}
    assert holders == {"platform_admin"}


def test_iam_off_grants_priority_to_admins_only(db, admin):  # noqa: F811
    assert service_tiers.can_request_priority(db, db.get(User, ADMIN)) is True
    assert service_tiers.can_request_priority(db, db.get(User, ALICE)) is False
    assert service_tiers.can_request_priority(db, None) is False


def test_the_flag_is_off_by_default_and_reaches_every_process_that_needs_it():
    from shared.config import Settings
    assert Settings.model_fields["engine_service_tiers_enabled"].default is False
    yaml = pytest.importorskip("yaml")
    services = yaml.safe_load((ROOT_DIR / "docker-compose.yml").read_text())["services"]
    flag = "ENGINE_SERVICE_TIERS_ENABLED=${ENGINE_SERVICE_TIERS_ENABLED:-false}"
    for name in ("api", "worker-dispatch", "worker-remote", "beat"):
        assert flag in services[name]["environment"], name



def test_the_openapi_documents_the_tier_errors_of_the_image_face_and_api_key_routes():
    """A client generated from the OpenAPI learns the 403 and the SERVICE_TIER_* codes of every route taking a tier"""
    from api.main import app

    paths = app.openapi()["paths"]
    image_routes_ = ["/images/describe", "/images/describe/upload", "/images/ocr", "/images/ocr/upload",
                     "/images/analyze", "/images/analyze/upload", "/images/faces", "/images/faces/upload"]
    for path in image_routes_:
        responses = paths[path]["post"]["responses"]
        assert "SERVICE_TIER_NOT_ALLOWED" in responses["403"]["description"], path
        assert all(c in responses["422"]["description"]
                   for c in ("SERVICE_TIER_INVALID", "SERVICE_TIER_REQUIRES_ASYNC")), path
        assert "$ref" in str(responses["422"].get("content"))  # pydantic's validation body is still documented
    for path, method in (("/api-keys/", "post"), ("/api-keys/{key_id}", "patch")):
        responses = paths[path][method]["responses"]
        assert "SERVICE_TIER_NOT_ALLOWED" in responses["403"]["description"]
        assert "SERVICE_TIER_INVALID" in responses["422"]["description"]
