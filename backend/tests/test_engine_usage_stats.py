"""
Execution statistics of the ledger (shared.engines.usage_stats) and their admin
routes: GET /admin/engines/usage-stats and GET /admin/engines/usage?job_id=.

Aggregation is checked on SQLite with hand-made engine_usage rows; who may call
the routes is pinned in test_iam_admin_routes (READS) and test_iam_route_coverage.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.database import Base
from shared.engines import usage_stats
from shared.models import Engine, EngineUsage, JobDispatch
from tests.test_iam_admin_routes import (  # noqa: F401  (pytest fixtures)
    call, client, job_1, outside_world, people, settings,
)

NOW = datetime(2026, 12, 6, 12, 0, 0)
JOB = "aaaaaaaa-0000-4000-8000-000000000001"


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _engines(db):
    for engine_id, slug, adapter in (("eng-local", "local", "local"), ("eng-m1", "modal_1", "modal")):
        db.add(Engine(id=engine_id, slug=slug, display_name=slug.title(), adapter_type=adapter, config={},
                      deployments={}, status="active", health="unknown", is_system=adapter == "local",
                      credentials_masked={}))
    db.commit()


_seq = iter(range(1, 10_000))


def _usage(db, engine_id="eng-local", *, outcome="succeeded", status="settled", measured=None, reported=None,
           cold=None, media=None, dispatch_media=None, usd="0", error_code=None, container_id=None,
           holder="h0:1", feature="transcription", job_id=None, subject_type="job", ago=timedelta(hours=1),
           kind="job", at=None):
    n = next(_seq)
    subject = f"subject-{n}"
    created = (at or NOW) - ago
    db.add(EngineUsage(
        kind=kind, engine_id=engine_id, feature=feature, subject_type=subject_type, subject_id=subject, attempt=1,
        job_id=job_id or subject, period_start=created.date(), status=status,
        outcome=outcome if status == "settled" else None, measured_seconds=measured, reported_seconds=reported,
        cold_start_seconds=cold, units={"media_seconds": media} if media is not None else None,
        actual_usd=Decimal(usd), error_code=error_code, container_id=container_id, holder=holder,
        created_at=created, exec_started_at=created + timedelta(seconds=2),
        exec_ended_at=created + timedelta(seconds=2 + (measured or 0)), finished_at=created + timedelta(seconds=9),
    ))
    if dispatch_media is not None:
        db.add(JobDispatch(feature=feature, subject_type=subject_type, subject_id=subject, job_id=job_id or subject,
                           state="done", payload={}, media_seconds=dispatch_media))
    db.commit()


@pytest.fixture
def ledger(db):
    _engines(db)
    # local: two workers; the first has a node name (new rows), the second only a holder (older rows)
    for seconds, media in ((1.0, 30.0), (2.0, 60.0), (3.0, 90.0), (10.0, 300.0)):
        _usage(db, measured=seconds, media=media, container_id="ingestify-audio@aaa111")
    _usage(db, measured=4.0, dispatch_media=120.0, holder="bbb222:66")  # media from the backlog row
    _usage(db, outcome="failed", measured=0.5, error_code="INTERNAL", container_id="ingestify-audio@aaa111")
    _usage(db, outcome="lost", error_code="LOST", holder="bbb222:66")
    _usage(db, status="running", container_id="ingestify-audio@aaa111")
    # remote: two containers
    _usage(db, "eng-m1", measured=8.0, reported=3.0, cold=1.0, media=60.0, usd="0.010000",
           container_id="ta-1", holder="remote:1:9")
    _usage(db, "eng-m1", measured=6.0, reported=2.0, cold=0.0, media=40.0, usd="0.006000",
           container_id="ta-2", holder="remote:1:9")
    _usage(db, "eng-m1", outcome="failed", measured=12.0, error_code="TIMEOUT", usd="0.004000", holder="remote:1:9")
    # outside the period, another feature, or not a job attempt: never counted
    _usage(db, measured=99.0, media=1.0, ago=timedelta(days=2))
    _usage(db, measured=99.0, media=1.0, feature="vision", subject_type="vision_request")
    _usage(db, kind="benchmark", measured=99.0, media=1.0)
    return db


def _by(rows, **match):
    [row] = [r for r in rows if all(r[k] == v for k, v in match.items())]
    return row


def test_stats_per_engine(ledger):
    out = usage_stats.stats(ledger, period="24h", feature="transcription", now=NOW)
    assert (out["feature"], out["group_by"], out["period"]) == ("transcription", "engine", "24h")
    assert [r["engine"] for r in out["rows"]] == ["local", "modal_1"]  # local first

    local = _by(out["rows"], engine="local")
    assert (local["attempts"], local["succeeded"], local["failed"], local["cancelled"], local["in_flight"]) == \
        (7, 5, 2, 0, 1)
    assert local["failed_by_code"] == {"INTERNAL": 1, "LOST": 1}
    assert local["avg_measured_seconds"] == 4.0  # (1 + 2 + 3 + 10 + 4) / 5, successes only
    assert (local["p50_measured_seconds"], local["p95_measured_seconds"]) == (3.0, 10.0)  # nearest rank
    assert local["media_seconds"] == 600.0  # 480 from units + 120 from the backlog row
    assert local["speed"] == 30.0 and local["exec_speed"] == 30.0  # 600 s of media in 20 s
    assert local["avg_reported_seconds"] is None and local["worker"] is None
    assert local["actual_usd"] == "0.000000"

    remote = _by(out["rows"], engine="modal_1")
    assert (remote["attempts"], remote["succeeded"], remote["failed"]) == (3, 2, 1)
    assert remote["failed_by_code"] == {"TIMEOUT": 1}
    assert (remote["avg_measured_seconds"], remote["avg_reported_seconds"], remote["avg_cold_start_seconds"]) == \
        (7.0, 2.5, 0.5)
    assert remote["speed"] == 7.14  # 100 s of media over 14 s spawn -> result
    assert remote["exec_speed"] == 20.0  # over the 5 s the containers reported
    assert remote["actual_usd"] == "0.020000"  # failed attempts cost too


def test_stats_per_worker(ledger):
    rows = usage_stats.stats(ledger, period="24h", feature="transcription", group_by="worker", now=NOW)["rows"]
    assert [(r["engine"], r["worker"]) for r in rows] == [
        ("local", "bbb222"),  # an older row: the holder's hostname
        ("local", "ingestify-audio@aaa111"),
        ("modal_1", None),  # failed before a container answered
        ("modal_1", "ta-1"),
        ("modal_1", "ta-2"),
    ]
    node = _by(rows, worker="ingestify-audio@aaa111")
    assert (node["attempts"], node["succeeded"], node["failed"], node["in_flight"]) == (5, 4, 1, 1)
    assert node["failed_by_code"] == {"INTERNAL": 1}
    assert (node["p50_measured_seconds"], node["p95_measured_seconds"]) == (2.0, 10.0)
    old = _by(rows, worker="bbb222")
    assert (old["succeeded"], old["failed"], old["failed_by_code"], old["media_seconds"]) == \
        (1, 1, {"LOST": 1}, 120.0)


def test_stats_without_a_feature_and_over_longer_periods(ledger):
    day = usage_stats.stats(ledger, period="24h", now=NOW)["rows"]
    assert _by(day, engine="local")["attempts"] == 8  # the vision attempt joins
    week = usage_stats.stats(ledger, period="7d", now=NOW)["rows"]
    assert _by(week, engine="local")["attempts"] == 9  # and the one from two days ago


def test_stats_run_a_fixed_number_of_queries(db):
    _engines(db)
    statements = []
    listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
    event.listen(db.get_bind(), "before_cursor_execute", listener)
    try:
        _usage(db, measured=1.0, media=10.0, container_id="w@1")
        statements.clear()
        one = usage_stats.stats(db, group_by="worker", now=NOW)
        few = len(statements)
        for n in range(30):
            _usage(db, measured=1.0 + n, media=10.0, container_id=f"w@{n % 10}", error_code=None)
            _usage(db, "eng-m1", outcome="failed", measured=2.0, error_code=f"E{n % 4}", container_id=f"ta-{n}")
        statements.clear()
        many = usage_stats.stats(db, group_by="worker", now=NOW)
        assert len(statements) == few == 3
        assert len(one["rows"]) == 1 and len(many["rows"]) == 40
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", listener)


def test_stats_keep_the_busiest_groups_and_say_so(db, monkeypatch):
    _engines(db)
    monkeypatch.setattr(usage_stats, "MAX_GROUPS", 2)
    for worker, attempts in (("w@quiet", 1), ("w@busy", 4), ("w@mid", 2)):
        for n in range(attempts):
            _usage(db, measured=1.0 + n, media=10.0, container_id=worker)
    _usage(db, "eng-m1", outcome="failed", error_code="TIMEOUT", holder="remote:1:9")  # worker '' -> None
    _usage(db, "eng-m1", outcome="failed", error_code="TIMEOUT", holder="remote:1:9")
    _usage(db, "eng-m1", outcome="failed", error_code="INTERNAL", holder="remote:1:9")
    statements = []
    listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
    event.listen(db.get_bind(), "before_cursor_execute", listener)
    try:
        out = usage_stats.stats(db, group_by="worker", now=NOW)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", listener)
    assert len(statements) == 3
    assert out["truncated"] is True and out["max_groups"] == 2
    assert [(r["engine"], r["worker"], r["attempts"]) for r in out["rows"]] == \
        [("local", "w@busy", 4), ("modal_1", None, 3)]
    assert out["rows"][1]["failed_by_code"] == {"TIMEOUT": 2, "INTERNAL": 1}
    assert out["rows"][0]["p95_measured_seconds"] == 4.0
    assert usage_stats.stats(db, group_by="engine", now=NOW)["truncated"] is False


def test_stats_reject_an_unknown_period_or_grouping(db):
    with pytest.raises(ValueError):
        usage_stats.stats(db, period="1y")
    with pytest.raises(ValueError):
        usage_stats.stats(db, group_by="user")


def test_job_attempts_lists_the_job_and_its_pages_oldest_first(ledger):
    _usage(ledger, "eng-m1", outcome="failed", measured=12.0, error_code="TIMEOUT", job_id=JOB,
           container_id="ta-9", ago=timedelta(minutes=30))
    _usage(ledger, measured=2.5, media=50.0, job_id=JOB, holder="ccc333:7", ago=timedelta(minutes=20))
    _usage(ledger, feature="document_conversion", subject_type="page", measured=1.0, job_id=JOB,
           container_id="ingestify@ddd444", ago=timedelta(minutes=10))
    attempts = usage_stats.job_attempts(ledger, JOB)["attempts"]
    assert [(a["engine"], a["worker"], a["outcome"]) for a in attempts] == [
        ("modal_1", "ta-9", "failed"), ("local", "ccc333", "succeeded"), ("local", "ingestify@ddd444", "succeeded")]
    first = attempts[0]
    assert (first["error_code"], first["measured_seconds"], first["wait_seconds"]) == ("TIMEOUT", 12.0, 2.0)
    assert attempts[1]["media_seconds"] == 50.0 and attempts[1]["holder"] == "ccc333:7"

    # Given a page job id, that page's attempts
    page = attempts[2]["subject_id"]
    assert [a["usage_id"] for a in usage_stats.job_attempts(ledger, page)["attempts"]] == [attempts[2]["usage_id"]]
    assert usage_stats.job_attempts(ledger, "nobody") == \
        {"attempts": [], "total": 0, "has_more": False, "next_cursor": None}


def test_a_job_with_more_attempts_than_one_page_is_reachable_to_the_last(db, people, client):
    """A 230-page document: the newest attempts (the last retries) were cut at 200, silently"""
    _engines(db)
    for n in range(230):
        _usage(db, feature="document_conversion", subject_type="page", measured=1.0, job_id=JOB,
               outcome="failed" if n == 229 else "succeeded", error_code="TIMEOUT" if n == 229 else None,
               ago=timedelta(minutes=300 - n))
    seen, cursor, pages = [], None, 0
    while True:
        query = f"/admin/engines/usage?job_id={JOB}&limit=100" + (f"&cursor={cursor}" if cursor is not None else "")
        r = call(client, "GET", query, people.op)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == 230
        seen += body["attempts"]
        pages += 1
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
    assert pages == 3 and len(seen) == 230 == len({a["usage_id"] for a in seen})
    assert [a["usage_id"] for a in seen] == sorted(a["usage_id"] for a in seen)
    assert seen[-1]["error_code"] == "TIMEOUT"  # the last retry, past the old cut

    assert call(client, "GET", f"/admin/engines/usage?job_id={JOB}&limit=201", people.op).status_code == 422


def test_boot_adds_the_period_index_to_an_existing_ledger():
    from sqlalchemy import inspect, text

    from shared.database import _add_missing_columns

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("DROP INDEX ix_usage_created_feature"))
    _add_missing_columns(engine)
    _add_missing_columns(engine)  # idempotent
    assert "ix_usage_created_feature" in {i["name"] for i in inspect(engine).get_indexes("engine_usage")}
    engine.dispose()


# --- the routes ---------------------------------------------------------------------------


def test_the_stats_route_answers_the_operator(db, people, client):
    _engines(db)
    # The route reads the period up to the real clock
    _usage(db, measured=2.0, media=60.0, container_id="ingestify-audio@aaa111", ago=timedelta(minutes=5),
           job_id=JOB, at=datetime.utcnow())
    r = call(client, "GET", "/admin/engines/usage-stats?feature=transcription&period=30d&group_by=worker", people.op)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["feature"], body["period"], body["group_by"]) == ("transcription", "30d", "worker")
    [row] = body["rows"]
    assert (row["engine"], row["worker"], row["succeeded"], row["speed"]) == \
        ("local", "ingestify-audio@aaa111", 1, 30.0)

    r = call(client, "GET", f"/admin/engines/usage?job_id={JOB}", people.op)
    assert r.status_code == 200, r.text
    assert [a["worker"] for a in r.json()["attempts"]] == ["ingestify-audio@aaa111"]


@pytest.mark.parametrize("query", ["period=1y", "group_by=user", "feature=nope"])
def test_the_stats_route_validates_its_parameters(people, client, query):
    r = call(client, "GET", f"/admin/engines/usage-stats?{query}", people.op)
    assert r.status_code == 422


def test_the_attempts_route_needs_a_job_id(people, client):
    assert call(client, "GET", "/admin/engines/usage", people.op).status_code == 422


def test_a_user_without_a_platform_role_reads_no_stats(people, client):
    for path in ("/admin/engines/usage-stats", f"/admin/engines/usage?job_id={JOB}"):
        r = call(client, "GET", path, people.alice)
        assert (r.status_code, r.json()["detail"]["code"]) == (403, "ADMIN_REQUIRED")
