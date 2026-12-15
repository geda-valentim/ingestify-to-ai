"""
GET /admin/users/{user_id}/stats: the aggregated usage of one user over a period.

The endpoint reads the rollup (shared/user_stats_read.py) that
shared/user_stats_rollup.py computes; the live aggregation (shared/admin_user_stats.py)
is the reference. Every `stats()` call below computes the rollup of the user, reads
it, and checks it against the live aggregation of the same period (every field;
p50/p90 within one histogram bucket): each scenario of this file is a parity test.

The real router is mounted on a small app, authentication replaced as in
test_admin_users.py. The database is SQLite unless ADMIN_STATS_TEST_DB_URL points
at a disposable MariaDB/MySQL (the dialect branch of the time helpers and the JSON
reads only run there), e.g. mysql+pymysql://root:pw@host:3306/stats_test. Every
table of that database is dropped, so its name must contain "test".
"""

import json
import os
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import workers.celery_app  # noqa: F401  (import order used by the worker; avoids a circular import)
from api import admin_users_routes
from shared import admin_user_stats, admin_users, user_stats_read, user_stats_rollup
from shared.auth import get_current_active_user
from shared.config import get_settings
from shared.database import Base, get_db
from shared.i18n import LanguageMiddleware
from shared.iam.models import IamBinding
from shared.models import (ROOT_SLOT, AdminAudit, APIKey, Engine, EngineUsage, Job, JobConfiguration, JobDispatch,
                           JobStatus, LiveSession, Project, User)

JWT = {"authorization": "Bearer t"}
KEY = {"x-api-key": "k"}
SP = "America/Sao_Paulo"
DB_URL = os.environ.get("ADMIN_STATS_TEST_DB_URL")
# A June in São Paulo (UTC-3): local midnight is 03:00 UTC
JUNE = {"from": "2026-06-01", "to": "2026-06-30", "tz": SP}


def utc(day: str, hour: int = 12, minute: int = 0, second: int = 0) -> datetime:
    return datetime.fromisoformat(day) + timedelta(hours=hour, minutes=minute, seconds=second)


@pytest.fixture(scope="module")
def engine():
    if DB_URL:
        # The fixture drops every table: never point it at a database that is not a test one
        if "test" not in (make_url(DB_URL).database or ""):
            pytest.exit("ADMIN_STATS_TEST_DB_URL must name a test database (its name contains 'test')")
        engine = create_engine(DB_URL, pool_pre_ping=True)
        Base.metadata.drop_all(bind=engine)
    else:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    yield engine
    if DB_URL:
        Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture
def db(engine):
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        with engine.begin() as conn:
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(table.delete())


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "admin_user_ids", "")
    monkeypatch.setattr(s, "iam_mode", "enforce")
    return s


def _user(db, name, *, is_admin=False, root=False):
    u = User(id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"user/{name}")), email=f"{name}@example.com", username=name,
             hashed_password="x", is_active=True, is_admin=is_admin, root_slot=ROOT_SLOT if root else None,
             created_at=datetime(2025, 1, 1))
    db.add(u)
    db.commit()
    return u


def _bind(db, user, role, granted_by):
    db.add(IamBinding(subject_type="user", subject_id=user.id, role=role, scope_type="platform",
                      granted_by=granted_by.id, expires_at=datetime.utcnow() + timedelta(days=30), version=0))
    db.commit()


def _job(db, user, status=JobStatus.COMPLETED, *, created=None, size=None, pages=None, source="file", mime=None,
         tier=None, project=None, job_type="MAIN", started=None, completed=None, attempt=None, config=None,
         dispatch=None, live=None, **extra):
    job = Job(id=str(uuid.uuid4()), user_id=user.id if user else None, job_type=job_type, status=status,
              file_size_bytes=size, total_pages=pages, source_type=source, mime_type=mime, service_tier=tier,
              created_at=created or utc("2026-06-10"), started_at=started, completed_at=completed,
              project_id=project.id if project else None, transcript_attempt_id=attempt, **extra)
    db.add(job)
    db.flush()
    if config is not None:
        operation, options = config
        db.add(JobConfiguration(job_id=job.id, operation=operation, options=options, fingerprint="f" * 64))
    if dispatch is not None:
        feature, media = dispatch
        db.add(JobDispatch(feature=feature, subject_type="job", subject_id=job.id, job_id=job.id,
                           user_id=job.user_id, media_seconds=media))
    if live is not None:
        samples, rate = live
        db.add(LiveSession(job_id=job.id, backend="faster_whisper", model="m", language="pt", sample_rate=rate,
                           worker_id="w", generation=1, audio_samples=samples))
    db.commit()
    return job


def _engine(db, slug, adapter):
    e = Engine(id=f"eng-{slug}", slug=slug, display_name=slug, adapter_type=adapter)
    db.add(e)
    db.commit()
    return e


def _usage(db, user, engine, *, feature="transcription", status="settled", outcome="succeeded", actual=None,
           reserved=0, created=None, tier="standard", kind="job", error_code=None):
    created = created or utc("2026-06-10")
    u = EngineUsage(kind=kind, engine_id=engine.id, feature=feature, user_id=user.id if user else None,
                    period_start=created.date().replace(day=1), status=status, outcome=outcome,
                    actual_usd=actual, reserved_usd=reserved, created_at=created, service_tier=tier,
                    error_code=error_code, subject_type="job" if kind == "job" else None,
                    subject_id=str(uuid.uuid4()) if kind == "job" else None, attempt=1)
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def people(db, settings):
    """root (root user), admin/op/aud: one platform binding each, alice and bob: nothing."""
    root = _user(db, "root", is_admin=True, root=True)
    people = SimpleNamespace(root=root, alice=_user(db, "alice"), bob=_user(db, "bob"))
    for name, role in (("admin", "platform_admin"), ("op", "platform_operator"), ("aud", "platform_auditor")):
        user = _user(db, name)
        _bind(db, user, role, granted_by=root)
        setattr(people, name, user)
    return people


@pytest.fixture
def redis(monkeypatch):
    import fakeredis

    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(admin_users_routes, "get_redis_client", lambda: SimpleNamespace(client=client))
    return client


@pytest.fixture
def client(db, redis):
    app = FastAPI()
    app.add_middleware(LanguageMiddleware)

    def current_user(request: Request):
        if "x-test-user" not in request.headers:
            raise HTTPException(status_code=401, detail="Not authenticated")
        request.state.api_key = object() if request.headers.get("x-api-key") else None
        return db.get(User, request.headers["x-test-user"])

    app.dependency_overrides[get_current_active_user] = current_user
    app.dependency_overrides[get_db] = lambda: db
    app.include_router(admin_users_routes.router)
    return TestClient(app)


def call(client, user, viewer, params=None, headers=JWT):
    return client.get(f"/admin/users/{user.id}/stats", params=JUNE if params is None else params,
                      headers={"x-test-user": viewer.id, **headers})


def roll(db, user_id):
    """Every local day of the user's MAIN jobs and ledger rows into the rollup; history complete"""
    db.commit()
    days = {user_stats_rollup.local_day(c) for (c,) in
            db.query(Job.created_at).filter(Job.user_id == user_id, Job.job_type == "MAIN")}
    days |= {user_stats_rollup.local_day(c) for (c,) in
             db.query(EngineUsage.created_at).filter(EngineUsage.user_id == user_id)}
    db.rollback()
    factory = sessionmaker(bind=db.get_bind())
    user_stats_rollup.recompute_days(factory, user_id, days, statement_seconds=None)
    with factory() as session:
        user_stats_rollup.save_user_state(session, user_id, now=datetime.utcnow(), window_start=date(2000, 1, 1),
                                          computed_at=datetime.utcnow())
        session.commit()


def _bucket_width(seconds):
    b = user_stats_rollup.duration_bucket(seconds)
    bounds = user_stats_rollup.DURATION_BOUNDS
    return (bounds[b + 1] - bounds[b]) if b + 1 < len(bounds) else seconds


def _strip_percentiles(value):
    if isinstance(value, dict):
        return {k: _strip_percentiles(v) for k, v in value.items() if k not in ("p50_seconds", "p90_seconds")}
    if isinstance(value, list):
        return [_strip_percentiles(v) for v in value]
    return value


def _percentiles(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ("p50_seconds", "p90_seconds"):
                yield f"{path}.{k}", v
            else:
                yield from _percentiles(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _percentiles(v, f"{path}[{i}]")


def assert_parity(rolled, live):
    """The rollup answers what the live aggregation answers (p50/p90: within one bucket)"""
    skip = {"tz", "utc_offset_minutes", "generated_at", "computed_at", "history_complete"}
    a = {k: v for k, v in rolled.items() if k not in skip}
    b = {k: v for k, v in live.items() if k not in skip}
    assert _strip_percentiles(a) == _strip_percentiles(b)
    for (path, x), (_, y) in zip(_percentiles(a), _percentiles(b)):
        assert (x is None) == (y is None), path
        if y is not None:
            assert abs(x - y) <= _bucket_width(y), (path, x, y)


def stats(db, user, **kw):
    params = {"start": date(2026, 6, 1), "end": date(2026, 6, 30), **kw}
    roll(db, user.id)
    rolled = user_stats_read.read_stats(db, user.id, **params)
    assert_parity(rolled, admin_user_stats.stats(db, user.id, tz=SP, **params))
    return rolled


# -- authorization and errors ------------------------------------------------------------


def test_who_may_read(people, client):
    for viewer in (people.root, people.admin):
        assert call(client, people.alice, viewer).status_code == 200
    assert call(client, people.alice, people.admin, headers={**JWT, **KEY}).status_code == 200
    for viewer in (people.op, people.aud, people.alice):
        assert call(client, people.alice, viewer).status_code == 403
    assert client.get(f"/admin/users/{people.alice.id}/stats").status_code == 401


def test_unknown_user_is_404(people, client):
    r = client.get("/admin/users/nobody/stats", headers={"x-test-user": people.root.id, **JWT})
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "USER_NOT_FOUND")


@pytest.mark.parametrize("params", [
    {"from": "2026-06-30", "to": "2026-06-01"},
    {"from": "2025-05-31", "to": "2026-06-01"},  # 366 days apart: 367 local days
    {"from": "9999-12-30", "to": "9999-12-31"},
    {"to": "0001-01-10"},
    {"from": "0001-01-01", "to": "0001-01-02", "tz": "Asia/Tokyo"},
    {"from": "0001-01-20", "to": "0001-01-25", "tz": "UTC"},
    {"from": "1999-12-31", "to": "2000-01-05"},
])
def test_invalid_period_is_422(people, client, params):
    r = call(client, people.alice, people.root, params)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "INVALID_STATS_RANGE"
    assert r.json()["detail"]["next_steps"] == ["fix_input"]


def test_invalid_granularity_is_422(people, client):
    assert call(client, people.alice, people.root, {**JUNE, "granularity": "week"}).status_code == 422


def test_a_whole_year_fits(people, client):
    r = call(client, people.alice, people.root, {"from": "2025-06-02", "to": "2026-06-02", "tz": SP})
    assert r.status_code == 200
    assert len(r.json()["series"]) == 366


def test_defaults_are_the_last_30_local_days(people, client):
    r = client.get(f"/admin/users/{people.alice.id}/stats", headers={"x-test-user": people.root.id, **JWT})
    assert r.status_code == 200
    body = r.json()
    assert (body["tz"], body["granularity"], len(body["series"])) == (SP, "day", 30)
    assert date.fromisoformat(body["to"]) - date.fromisoformat(body["from"]) == timedelta(days=29)
    assert body["series"][0]["bucket"] == body["from"] and body["series"][-1]["bucket"] == body["to"]


# -- isolation ---------------------------------------------------------------------------


def test_only_the_users_own_main_jobs_count(people, db):
    parent = _job(db, people.alice, pages=3)
    for job_type in ("SPLIT", "PAGE", "PAGE", "MERGE", "DOWNLOAD"):
        _job(db, people.alice, job_type=job_type, parent_job_id=parent.id, pages=1)
    _job(db, people.bob, size=999)
    _job(db, None, size=999)  # orphan: its user was deleted
    local = _engine(db, "local", "local")
    _usage(db, people.bob, local, actual=5)
    s = stats(db, people.alice)
    assert s["totals"]["jobs"] == 1
    assert s["totals"]["pages"] == 3
    assert s["lifetime"]["jobs_total"] == 1
    assert s["remote"]["attempts"] == 0 and s["remote"]["settled_usd"] == 0


def test_lifetime_matches_the_directory(people, db):
    _job(db, people.alice, created=utc("2024-01-05"))
    _job(db, people.alice, created=utc("2026-06-10"))
    _job(db, people.alice, created=utc("2026-11-01"))
    _job(db, people.alice, job_type="PAGE", created=utc("2023-01-01"))
    s = stats(db, people.alice)
    detail = admin_users.get_user(db, people.alice.id)
    assert s["lifetime"]["jobs_total"] == detail["jobs_total"] == 3
    assert s["lifetime"]["first_job_at"].startswith("2024-01-05")
    assert s["lifetime"]["last_job_at"].startswith("2026-11-01")
    assert s["totals"]["jobs"] == 1


# -- period edges in the requested time zone ----------------------------------------------


def test_days_are_local_and_the_upper_limit_is_exclusive(people, db):
    _job(db, people.alice, created=utc("2026-06-01", 2, 59))   # 2026-05-31 23:59 local: before the period
    _job(db, people.alice, created=utc("2026-06-01", 3, 0))    # 2026-06-01 00:00 local: first day
    _job(db, people.alice, created=utc("2026-06-02", 2, 0))    # 2026-06-01 23:00 local: still day one
    _job(db, people.alice, created=utc("2026-07-01", 2, 59))   # 2026-06-30 23:59 local: last day
    _job(db, people.alice, created=utc("2026-07-01", 3, 0))    # 2026-07-01 00:00 local: after
    s = stats(db, people.alice)
    assert s["tz"] == SP
    assert s["totals"]["jobs"] == 3
    days = {p["bucket"]: p["jobs"] for p in s["series"]}
    assert days["2026-06-01"] == 2 and days["2026-06-30"] == 1
    assert sum(days.values()) == 3


def test_the_zone_is_always_sao_paulo(people, client, db):
    _job(db, people.alice, created=utc("2026-06-02", 2, 0))  # 2026-06-01 23:00 local
    roll(db, people.alice.id)
    body = call(client, people.alice, people.root, {**JUNE, "tz": "UTC"}).json()
    assert body["tz"] == SP
    assert {p["bucket"]: p["jobs"] for p in body["series"]}["2026-06-01"] == 1


def test_sao_paulo_days_with_daylight_saving_2018(people, db):
    # DST began at 00:00 on 2018-11-04 (that day starts at 01:00 -02, 03:00 UTC) and
    # ended at 00:00 on 2019-02-17 (2019-02-16 lasts 25 h: 23:00-23:59 twice)
    a = people.alice
    _job(db, a, created=utc("2018-11-04", 2, 59))  # 2018-11-03 23:59 -03
    _job(db, a, created=utc("2018-11-04", 3, 0))   # 2018-11-04 01:00 -02
    _job(db, a, created=utc("2018-11-05", 1, 59))  # 2018-11-04 23:59 -02
    _job(db, a, created=utc("2018-11-05", 2, 0))   # 2018-11-05 00:00 -02
    _job(db, a, created=utc("2019-02-17", 1, 30))  # 2019-02-16 23:30 -02
    _job(db, a, created=utc("2019-02-17", 2, 30))  # 2019-02-16 23:30 -03 (the repeated hour)
    _job(db, a, created=utc("2019-02-17", 3, 0))   # 2019-02-17 00:00 -03
    roll(db, a.id)
    s = user_stats_read.read_stats(db, a.id, start=date(2018, 11, 3), end=date(2018, 11, 5))
    assert {p["bucket"]: p["jobs"] for p in s["series"]} == {"2018-11-03": 1, "2018-11-04": 2, "2018-11-05": 1}
    s = user_stats_read.read_stats(db, a.id, start=date(2019, 2, 16), end=date(2019, 2, 17))
    assert {p["bucket"]: p["jobs"] for p in s["series"]} == {"2019-02-16": 2, "2019-02-17": 1}


# -- kind of work ------------------------------------------------------------------------


def _kinds(s):
    return {k["kind"]: k["jobs"] for k in s["by_kind"]}


def _ops(s):
    return {(o["kind"], o["operation"]): o["jobs"] for o in s["by_operation"]}


def test_kind_classification(people, db):
    a = people.alice
    _job(db, a, source="image", mime="image/png")
    _job(db, a, source="audio", mime="audio/wav")
    _job(db, a, source="file", mime="audio/mpeg")
    _job(db, a, source="file", mime="video/mp4")
    _job(db, a, source="url", attempt=str(uuid.uuid4()))
    _job(db, a, source="gdrive", dispatch=("transcription", 30))
    _job(db, a, source="audio", filename="live.pcm", live=(16000 * 90, 16000))
    _job(db, a, source="file", mime="application/pdf")
    _job(db, a, source="url")
    s = stats(db, a)
    assert _kinds(s) == {"document": 2, "transcription": 6, "image": 1}
    ops = _ops(s)
    assert ops[("transcription", "live")] == 1 and ops[("transcription", "file")] == 5
    assert s["totals"]["transcription_jobs"] == 6


def test_document_figure_options(people, db):
    a = people.alice
    _job(db, a, config=("conversion", {"describe_images": True, "ocr_images": False}))
    _job(db, a, config=("conversion", {"describe_images": False, "ocr_images": True}))
    _job(db, a, config=("conversion", {"describe_images": True, "ocr_images": True}))
    _job(db, a, config=("conversion", {"describe_images": False}))
    _job(db, a)
    ops = _ops(stats(db, a))
    assert ops == {("document", "describe_images"): 1, ("document", "ocr_images"): 1,
                   ("document", "describe_ocr_images"): 1, ("document", "plain"): 2}


IMAGE_CONFIGS = [
    None,
    {"task": "<MORE_DETAILED_CAPTION>"},
    {"task": "<OCR_WITH_REGION>"},
    {"generation": {"max_new_tokens": 64}, "task": "<OCR_WITH_REGION>"},
    {"generation": None},
    {"mode": "full", "generation": {"num_beams": 1}},
    {"mode": "faces"},
    {"mode": "other"},
]


def test_image_operations_match_the_result_endpoint(people, db):
    from api.routes import _image_result_kind

    expected = {}
    for options in IMAGE_CONFIGS:
        job = _job(db, people.alice, source="image", config=("image", options) if options is not None else None)
        db.refresh(job)
        kind = _image_result_kind(job)
        expected[("image", kind)] = expected.get(("image", kind), 0) + 1
    assert _ops(stats(db, people.alice)) == expected
    assert set(k for _, k in expected) == {"describe", "ocr", "analyze", "full", "faces"}


@pytest.mark.parametrize("raw, truthy", [("true", True), ("1", True), (1, True), (True, True),
                                         ("false", False), ("0", False), (0, False), (None, False)])
def test_json_booleans_of_both_dialects(raw, truthy):
    op = admin_user_stats.classify_operation("document", describe_images=raw)
    assert op == ("describe_images" if truthy else "plain")


# -- names and nulls ---------------------------------------------------------------------


def test_api_names_and_null_defaults(people, db):
    a = people.alice
    _job(db, a, status=JobStatus.PENDING)
    _job(db, a, status=JobStatus.PROCESSING, tier="priority")
    _job(db, a, status=JobStatus.FAILED, tier="flex", source=None)
    _job(db, a, status=JobStatus.CANCELLED)
    _job(db, a, status=JobStatus.PARTIAL)
    _job(db, a, status=JobStatus.COMPLETED, source="dropbox")
    s = stats(db, a)
    assert s["totals"]["by_status"] == {"completed": 1, "failed": 1, "cancelled": 1, "partial": 1,
                                        "processing": 1, "queued": 1}
    assert s["by_service_tier"] == {"standard": 4, "priority": 1, "flex": 1}
    assert s["by_source_type"]["unknown"] == 1 and s["by_source_type"]["dropbox"] == 1
    assert s["by_source_type"]["file"] == 4
    assert s["totals"]["success_rate"] == 0.25


def test_an_empty_period(people, db):
    s = stats(db, people.alice)
    assert s["totals"]["jobs"] == 0 and s["totals"]["success_rate"] is None
    assert s["totals"]["duration"]["total"] == {"n": 0, "avg_seconds": None, "p50_seconds": None,
                                                "p90_seconds": None}
    assert [k["kind"] for k in s["by_kind"]] == ["document", "transcription", "image"]
    assert s["lifetime"] == {"jobs_total": 0, "first_job_at": None, "last_job_at": None}
    assert len(s["series"]) == 30 and all(p["jobs"] == 0 for p in s["series"])


# -- volume ------------------------------------------------------------------------------


def test_bytes_pages_and_media(people, db):
    a = people.alice
    project = Project(id=str(uuid.uuid4()), user_id=a.id, name="p", name_key="p")
    db.add(project)
    db.commit()
    _job(db, a, size=1000, pages=4, project=project)
    _job(db, a, size=500, pages=None, project=project)
    _job(db, a, source="url", size=None)
    _job(db, a, source="audio", size=2000, dispatch=("transcription", 120.5))
    _job(db, a, source="audio", size=10)  # direct path: no backlog row, no known duration
    _job(db, a, source="audio", live=(16000 * 30 + 8000, 16000))
    s = stats(db, a)
    t = s["totals"]
    assert (t["bytes"], t["bytes_known_jobs"], t["pages"]) == (3510, 4, 4)
    assert (t["media_seconds"], t["media_seconds_known_jobs"], t["transcription_jobs"]) == (120.5, 1, 3)
    assert t["live_seconds"] == 30.5
    transcription = next(k for k in s["by_kind"] if k["kind"] == "transcription")
    assert transcription["media_seconds"] == 151.0
    assert {p["project_id"]: p["jobs"] for p in s["by_project"]} == {project.id: 2, None: 4}


# -- series ------------------------------------------------------------------------------


def test_monthly_series(people, db):
    a = people.alice
    _job(db, a, created=utc("2026-01-20"), size=10)
    _job(db, a, created=utc("2026-01-31", 23), size=10)  # 20:00 local: still January
    _job(db, a, created=utc("2026-03-01", 2), status=JobStatus.FAILED)  # 23:00 local, Feb 28
    _job(db, a, created=utc("2026-03-10"), source="image")
    s = stats(db, a, start=date(2026, 1, 15), end=date(2026, 3, 10), granularity="month")
    assert [p["bucket"] for p in s["series"]] == ["2026-01", "2026-02", "2026-03"]
    assert [p["jobs"] for p in s["series"]] == [2, 1, 1]
    assert [p["failed"] for p in s["series"]] == [0, 1, 0]
    assert s["series"][2]["by_kind"] == {"document": 0, "transcription": 0, "image": 1}
    assert sum(p["jobs"] for p in s["series"]) == s["totals"]["jobs"]
    assert sum(p["bytes"] for p in s["series"]) == s["totals"]["bytes"] == 20


def test_daily_series_is_filled_with_zeros(people, db):
    _job(db, people.alice, created=utc("2026-06-15"))
    s = stats(db, people.alice)
    assert len(s["series"]) == 30
    assert [p["bucket"] for p in s["series"]][:2] == ["2026-06-01", "2026-06-02"]
    assert sum(p["jobs"] for p in s["series"]) == 1


# -- durations ---------------------------------------------------------------------------


def test_durations_by_nearest_rank(people, db):
    a = people.alice
    for i in range(1, 11):  # 10, 20 .. 100 s in total, started 5 s after creation
        created = utc("2026-06-10", 10, i)
        _job(db, a, created=created, started=created + timedelta(seconds=5),
             completed=created + timedelta(seconds=10 * i))
    created = utc("2026-06-11")
    _job(db, a, created=created, completed=created + timedelta(seconds=1000))  # no started_at
    _job(db, a, status=JobStatus.FAILED, created=created, started=created, completed=created + timedelta(hours=1))
    _job(db, a, source="image", created=created, started=created, completed=created + timedelta(seconds=7))
    s = stats(db, a)
    doc = next(k for k in s["by_kind"] if k["kind"] == "document")["duration"]
    assert doc["total"] == {"n": 11, "avg_seconds": 140.9, "p50_seconds": 60.0, "p90_seconds": 100.0}
    assert doc["execution"] == {"n": 10, "avg_seconds": 50.0, "p50_seconds": 45.0, "p90_seconds": 85.0}
    image = next(k for k in s["by_kind"] if k["kind"] == "image")["duration"]
    assert image["total"]["p50_seconds"] == image["total"]["p90_seconds"] == 7.0
    overall = s["totals"]["duration"]
    assert overall["total"]["n"] == 12 and overall["execution"]["n"] == 11
    assert overall["total"]["p50_seconds"] == 50.0 and overall["total"]["p90_seconds"] == 100.0


def test_durations_of_ten_values(people, db):
    for i in range(1, 11):
        created = utc("2026-06-10", 10, i)
        _job(db, people.alice, created=created, started=created, completed=created + timedelta(seconds=10 * i))
    d = stats(db, people.alice)["totals"]["duration"]["total"]
    assert d == {"n": 10, "avg_seconds": 55.0, "p50_seconds": 50.0, "p90_seconds": 90.0}


# -- remote spend ------------------------------------------------------------------------


def test_remote_spend(people, db):
    a = people.alice
    local, modal = _engine(db, "local", "local"), _engine(db, "modal_1", "modal")
    _usage(db, a, modal, feature="transcription", actual="0.40")
    _usage(db, a, modal, feature="vision", actual="0.10", tier="priority", created=utc("2026-06-20"))
    _usage(db, a, modal, feature="vision", actual="0.05", tier="flex", outcome="failed", error_code="OOM")
    _usage(db, a, modal, feature="vision", status="running", outcome=None, reserved="0.25")
    _usage(db, a, modal, feature="vision", status="released", outcome=None, reserved="9")
    _usage(db, a, local, feature="transcription", actual="0", outcome="lost")
    _usage(db, a, modal, kind="idle_tail", actual="3")
    _usage(db, a, modal, actual="7", created=utc("2026-05-31"))  # 09:00 local, May 31: outside
    r = stats(db, a)["remote"]
    assert r["settled_usd"] == 0.55 and r["in_flight_usd"] == 0.25
    assert (r["attempts"], r["in_flight"], r["succeeded"], r["failed"]) == (4, 1, 2, 2)
    assert r["failed_by_code"] == {"OOM": 1, "UNKNOWN": 1}
    assert r["by_feature"] == [{"feature": "transcription", "settled_usd": 0.4, "attempts": 2},
                               {"feature": "vision", "settled_usd": 0.15, "attempts": 2}]
    assert r["by_engine"][0] == {"engine": "modal_1", "adapter_type": "modal", "settled_usd": 0.55, "attempts": 3}
    assert r["by_engine"][1]["engine"] == "local"
    assert r["by_service_tier"] == {"standard": 0.4, "priority": 0.1, "flex": 0.05}
    series = {p["bucket"]: p["remote_usd"] for p in stats(db, a)["series"]}
    assert series["2026-06-10"] == 0.45 and series["2026-06-20"] == 0.1
    assert round(sum(series.values()), 6) == 0.55


# -- keys --------------------------------------------------------------------------------


def test_keys_used_in_the_period(people, db):
    for i, used in enumerate([utc("2026-06-05"), utc("2026-05-01"), None]):
        db.add(APIKey(id=f"k{i}", user_id=people.alice.id, key_hash=f"h{i}", last_used_at=used))
    db.add(APIKey(id="kb", user_id=people.bob.id, key_hash="hb", last_used_at=utc("2026-06-05")))
    db.commit()
    assert stats(db, people.alice)["api_keys"] == {"used_in_period": 1}


# -- fixed query count, privacy and no writes ---------------------------------------------


def _statements(engine, full=False):
    seen = []

    def listen(conn, cursor, statement, *args):
        seen.append(statement if full else statement.lstrip().split()[0].upper())

    event.listen(engine, "before_cursor_execute", listen)
    return seen


def _reads_jobs(statement):
    sql = " ".join(statement.lower().split())
    return any(f"{word} jobs" in sql for word in ("from", "join"))


def test_reading_is_a_fixed_number_of_rollup_queries(engine, people, db):
    modal = _engine(db, "modal_1", "modal")
    _job(db, people.alice, created=utc("2026-06-10"))
    alice = SimpleNamespace(id=people.alice.id)  # no reload of the expired ORM object in the count
    roll(db, alice.id)
    seen = _statements(engine, full=True)
    user_stats_read.read_stats(db, alice.id, start=date(2025, 7, 1), end=date(2026, 6, 30))
    few = len(seen)
    assert not [q for q in seen if _reads_jobs(q)]
    start = utc("2025-07-01")
    rows = [Job(id=str(uuid.uuid4()), user_id=people.alice.id, job_type="MAIN", status=JobStatus.COMPLETED,
                source_type=("file", "audio", "image")[i % 3], created_at=start + timedelta(hours=17 * i),
                started_at=start + timedelta(hours=17 * i), completed_at=start + timedelta(hours=17 * i, seconds=i),
                file_size_bytes=i) for i in range(500)]
    db.add_all(rows)
    db.commit()
    for i in range(20):
        _usage(db, people.alice, modal, actual="0.01", created=start + timedelta(days=15 * i))
    roll(db, alice.id)
    seen.clear()
    s = user_stats_read.read_stats(db, alice.id, start=date(2025, 7, 1), end=date(2026, 6, 30))
    assert len(seen) == few == 9  # 9 queries on the rollup, whatever the jobs or days; never on jobs
    assert not [q for q in seen if _reads_jobs(q)]
    assert s["totals"]["jobs"] == 501 and len(s["series"]) == 365
    assert_parity(s, admin_user_stats.stats(db, alice.id, start=date(2025, 7, 1), end=date(2026, 6, 30), tz=SP))


SENTINEL = "SENTINEL-c0ffee"


def test_no_free_text_leaves(people, db, client):
    job = _job(db, people.alice, filename=f"{SENTINEL}.pdf", name=SENTINEL, source="url",
               source_url=f"https://x/{SENTINEL}", error_message=SENTINEL, callback_url=f"https://x/{SENTINEL}",
               status=JobStatus.FAILED, config=("conversion", {"describe_images": True, "prompt": SENTINEL}))
    from shared.models import JobTag
    db.add(JobTag(job_id=job.id, tag=SENTINEL.lower()))
    db.commit()
    roll(db, people.alice.id)
    r = call(client, people.alice, people.root)
    assert r.json()["totals"]["jobs"] == 1
    assert r.status_code == 200
    assert SENTINEL.lower() not in r.text.lower()


def test_reading_writes_nothing_and_never_reads_jobs(engine, people, db, client):
    _job(db, people.alice)
    roll(db, people.alice.id)
    before = db.query(AdminAudit).count()
    seen = _statements(engine, full=True)
    r = call(client, people.alice, people.root)
    assert r.status_code == 200 and r.json()["totals"]["jobs"] == 1
    assert not [s for s in seen if s.lstrip().split()[0].upper() in ("INSERT", "UPDATE", "DELETE")]
    assert not [s for s in seen if _reads_jobs(s)]
    assert db.query(AdminAudit).count() == before


def test_the_response_shape(people, db, client):
    _job(db, people.alice)
    body = call(client, people.alice, people.root, {**JUNE, "granularity": "month"}).json()
    assert body["from"] == "2026-06-01" and body["to"] == "2026-06-30" and "from_" not in body
    assert [p["bucket"] for p in body["series"]] == ["2026-06"]
    assert set(body) == {"user_id", "from", "to", "granularity", "tz", "computed_at", "history_complete",
                         "interval_minutes", "refresh", "lifetime", "totals", "by_kind", "by_operation",
                         "by_source_type", "by_service_tier", "by_project", "series", "remote", "api_keys"}
    # Not computed yet for this user: zeros, no date, the refresh idle
    assert body["computed_at"] is None and body["history_complete"] is False and body["totals"]["jobs"] == 0
    assert body["refresh"] == {"state": "idle", "requested_at": None, "started_at": None, "error_code": None,
                               "computed_at": None}
    assert body["interval_minutes"] == 30


# -- dialect -----------------------------------------------------------------------------


def _sql(expr, dialect):
    return str(expr.compile(dialect=dialect, compile_kwargs={"literal_binds": True})).upper()


def test_time_helpers_compile_for_mysql_and_sqlite():
    sql = _sql(admin_user_stats.seconds_between("mysql", Job.created_at, Job.completed_at), mysql.dialect())
    assert "TIMESTAMPDIFF(SECOND" in sql
    sql = _sql(admin_user_stats.bucket_expr("mariadb", Job.created_at, -180), mysql.dialect())
    assert "DATE(TIMESTAMPADD(MINUTE, -180" in sql
    assert "JULIANDAY" in _sql(admin_user_stats.seconds_between("sqlite", Job.created_at, Job.completed_at),
                               sqlite.dialect())
    assert "'-180 MINUTES'" in _sql(admin_user_stats.bucket_expr("sqlite", Job.created_at, -180), sqlite.dialect())
