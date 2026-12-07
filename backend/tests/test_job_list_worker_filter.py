"""
GET /jobs filtered by where a job ran (engine_usage), its `ran_on` field, and
GET /admin/engines/workers (the filter's options).

Decision pinned here: `engine` / `worker` need `platform.routing.read` (the
permission of the other engine_usage reads; admins outside IAM_MODE=enforce).
Without it they are refused with 403 JOB_FILTER_FORBIDDEN, not ignored: an
ignored filter would answer an unfiltered list that looks filtered. The filter
only narrows: by default the list stays the caller's own jobs.

`owner=all` (same permission, same 403) is the one explicit widening: every
user's jobs, each with `owner: {id, email}`. It is a metadata listing for
platform operators; the detail/result routes stay owner-only (404 for others).
"""

from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import event

import workers.celery_app  # noqa: F401  (import order used by the worker; avoids a circular import)
from api import routes, routing_admin_routes
from shared.auth import get_current_active_user
from shared.database import get_db
from shared.engines import usage_stats
from shared.i18n import LanguageMiddleware
from shared.models import Job, JobStatus, Project
from tests.test_engine_usage_stats import _engines, _usage
from tests.test_iam_admin_routes import (  # noqa: F401  (pytest fixtures)
    call, db, job_1, outside_world, people, settings,
)


@pytest.fixture
def client(db, fake_redis, monkeypatch):
    monkeypatch.setattr(routes, "get_redis_client", lambda: fake_redis)
    app = FastAPI()
    app.add_middleware(LanguageMiddleware)

    def current_user(request: Request):
        if "x-test-user" not in request.headers:
            raise HTTPException(status_code=401, detail="Not authenticated")
        from shared.models import User
        request.state.api_key = object() if request.headers.get("x-api-key") else None
        return db.get(User, request.headers["x-test-user"])

    app.dependency_overrides[get_current_active_user] = current_user
    app.dependency_overrides[get_db] = lambda: db
    app.include_router(routing_admin_routes.router)
    app.include_router(routes.router)
    return TestClient(app)


def _job(db, job_id, user, day, status=JobStatus.COMPLETED):
    db.add(Job(id=job_id, user_id=user.id, name=job_id, filename=f"{job_id}.mp3", source_type="audio",
               status=status, job_type="MAIN", created_at=datetime(2026, 1, day)))
    db.commit()


@pytest.fixture
def world(db, people):
    """root's jobs ran on local and modal_1; alice's job ran on modal_1 too."""
    _engines(db)
    root = people.root
    _job(db, "r-local", root, 1)
    _usage(db, container_id="ingestify-audio@aaa111", job_id="r-local", subject_type="page")
    _job(db, "r-modal", root, 2, status=JobStatus.FAILED)
    _usage(db, "eng-m1", outcome="failed", error_code="TIMEOUT", container_id="ta-1", job_id="r-modal",
           ago=timedelta(hours=2))
    _usage(db, container_id="ingestify-audio@aaa111", job_id="r-modal", ago=timedelta(hours=1))  # retried locally
    _job(db, "r-old-local", root, 3)
    _usage(db, holder="bbb222:66", job_id="r-old-local")  # older local row: host from the holder
    # a queued retry: reserved on modal_1, newer, not claimed yet: it has not run there
    _usage(db, "eng-m1", status="reserved", holder=None, job_id="r-old-local", ago=timedelta(minutes=1))
    _job(db, "r-direct", root, 4)  # today's direct path: no attempt
    # a reservation nobody claimed, newer than r-local's real attempt: it never ran there
    _usage(db, "eng-m1", status="released", holder=None, job_id="r-local", ago=timedelta(minutes=1))
    _job(db, "a-modal", people.alice, 5)
    _usage(db, "eng-m1", container_id="ta-9", job_id="a-modal")
    return db


def ids(response):
    assert response.status_code == 200, response.text
    return [j["job_id"] for j in response.json()["jobs"]]


def test_the_filter_matches_by_engine(world, people, client):
    assert ids(call(client, "GET", "/jobs?engine=local", people.root)) == ["r-old-local", "r-modal", "r-local"]
    # alice's modal_1 job stays hers: the list is never widened
    assert ids(call(client, "GET", "/jobs?engine=modal_1", people.root)) == ["r-modal"]
    assert ids(call(client, "GET", "/jobs?engine=modal_4", people.root)) == []
    assert "r-local" not in ids(call(client, "GET", "/jobs?engine=modal_1", people.root))  # released only


def test_the_filter_matches_by_worker_label(world, people, client):
    assert ids(call(client, "GET", "/jobs?worker=ingestify-audio@aaa111", people.root)) == ["r-modal", "r-local"]
    assert ids(call(client, "GET", "/jobs?worker=ta-1", people.root)) == ["r-modal"]
    assert ids(call(client, "GET", "/jobs?worker=bbb222", people.root)) == ["r-old-local"]
    assert ids(call(client, "GET", "/jobs?worker=ta-9", people.root)) == []  # alice's container


def test_engine_and_worker_hold_on_the_same_attempt(world, people, client):
    assert ids(call(client, "GET", "/jobs?engine=modal_1&worker=ta-1", people.root)) == ["r-modal"]
    # r-modal ran on ta-1 (modal_1) and on a local node, but never on ta-1 as local
    assert ids(call(client, "GET", "/jobs?engine=local&worker=ta-1", people.root)) == []


def test_filter_keeps_counts_total_and_pagination(world, people, client):
    body = call(client, "GET", "/jobs?engine=local&limit=1&offset=1", people.root).json()
    assert body["total"] == 3
    assert [j["job_id"] for j in body["jobs"]] == ["r-modal"]
    assert (body["counts"]["all"], body["counts"]["completed"], body["counts"]["failed"]) == (3, 2, 1)
    body = call(client, "GET", "/jobs?engine=local&status=failed", people.root).json()
    assert body["total"] == 1 and body["counts"]["all"] == 3


def test_admins_get_where_each_job_last_ran(world, people, client):
    jobs = {j["job_id"]: j for j in call(client, "GET", "/jobs", people.root).json()["jobs"]}
    assert set(jobs) == {"r-local", "r-modal", "r-old-local", "r-direct"}
    last = jobs["r-modal"]["ran_on"]
    assert (last["engine"], last["adapter_type"], last["worker"]) == ("local", "local", "ingestify-audio@aaa111")
    assert (jobs["r-old-local"]["ran_on"]["engine"], jobs["r-old-local"]["ran_on"]["worker"]) == ("local", "bbb222")  # not the unclaimed retry
    assert jobs["r-direct"]["ran_on"] is None
    assert jobs["r-local"]["ran_on"]["engine"] == "local"  # the newer released reservation never ran


@pytest.mark.parametrize("who", ["alice", "aud_off"])
def test_without_the_permission_the_filter_is_refused(world, people, client, settings, monkeypatch, who):
    if who == "aud_off":
        # A platform_auditor binding counts only under enforce: in `off` only admins hold it
        monkeypatch.setattr(settings, "iam_mode", "off")
    user = people.alice if who == "alice" else people.aud
    for query in ("engine=local", "worker=ta-1", "engine=modal_1&worker=ta-1"):
        r = call(client, "GET", f"/jobs?{query}", user)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "JOB_FILTER_FORBIDDEN"
    # The plain list is unchanged for them and carries no `ran_on`
    r = call(client, "GET", "/jobs", people.alice)
    assert ids(r) == ["a-modal"] and "ran_on" not in r.json()["jobs"][0]
    # Blank values are no filter at all
    assert ids(call(client, "GET", "/jobs?engine=&worker=%20", people.alice)) == ["a-modal"]


def test_a_bound_operator_may_filter_under_enforce(world, people, client):
    # op has no job of their own: the filter narrows their (empty) list, never widens it
    r = call(client, "GET", "/jobs?engine=modal_1", people.op)
    assert r.status_code == 200 and r.json()["total"] == 0


def test_admin_in_off_mode_is_the_bootstrap_rule(world, people, client, settings, monkeypatch):
    monkeypatch.setattr(settings, "iam_mode", "off")
    assert ids(call(client, "GET", "/jobs?engine=modal_1", people.root)) == ["r-modal"]


@pytest.mark.parametrize("mode", ["off", "enforce"])
def test_the_list_runs_a_fixed_number_of_queries(db, people, client, settings, monkeypatch, mode):
    monkeypatch.setattr(settings, "iam_mode", mode)
    _engines(db)

    def run(query, user):
        statements = []
        listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
        event.listen(db.get_bind(), "before_cursor_execute", listener)
        try:
            assert call(client, "GET", f"/jobs?{query}", user).status_code == 200
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", listener)
        # The test's own user loader (the header lookup) is not the route's work
        return [s for s in statements if not s.lstrip().startswith("SELECT users.")]

    def ledger_reads(statements):
        return [s for s in statements if "engine_usage" in s and "EXISTS" not in s]

    _job(db, "j-0", people.root, 1)
    _usage(db, container_id="w@0", job_id="j-0")
    _job(db, "a-0", people.alice, 1)
    _usage(db, container_id="w@0", job_id="a-0")
    one = {q: run(q, people.root) for q in ("", "engine=local", "worker=w@0")}
    plain = run("", people.alice)
    for n in range(1, 8):
        _job(db, f"j-{n}", people.root, 1 + n)
        _usage(db, container_id=f"w@{n}", job_id=f"j-{n}")
        _usage(db, "eng-m1", container_id=f"ta-{n}", job_id=f"j-{n}")
    many = {q: run(q, people.root) for q in ("", "engine=local", "worker=w@0")}

    # Fixed: the same number of queries for 1 job and for 8, filtered or not
    assert {q: len(s) for q, s in one.items()} == {q: len(s) for q, s in many.items()}
    assert len(one[""]) == len(one["engine=local"]) == len(one["worker=w@0"])
    # `ran_on` is one grouped query for the page; a user without the permission pays nothing
    assert all(len(ledger_reads(s)) == 1 for s in many.values())
    assert ledger_reads(plain) == [] and len(plain) == len(one[""]) - 1


# -- GET /admin/engines/workers -------------------------------------------------------


def test_workers_lists_every_engine_and_its_workers(db):
    _engines(db)
    now = datetime(2026, 12, 6, 12, 0, 0)
    _usage(db, container_id="ingestify-audio@aaa111", job_id="j1")
    _usage(db, container_id="ingestify-audio@aaa111", job_id="j1", subject_type="page")
    _usage(db, holder="bbb222:66", job_id="j2")
    _usage(db, "eng-m1", holder="remote:1:9", job_id="j3")  # no container yet: engine count only
    _usage(db, container_id="ingestify-audio@old", job_id="j4", ago=timedelta(days=8))  # outside 7d
    _usage(db, kind="benchmark", container_id="bench@x", job_id="j5")
    out = usage_stats.workers(db, period="7d", now=now)
    by = {e["engine"]: e for e in out["engines"]}
    assert [e["engine"] for e in out["engines"]] == ["local", "modal_1"]
    assert (by["local"]["attempts"], by["local"]["jobs"]) == (3, 2)
    assert [(w["worker"], w["attempts"], w["jobs"]) for w in by["local"]["workers"]] == \
        [("bbb222", 1, 1), ("ingestify-audio@aaa111", 2, 1)]
    assert (by["modal_1"]["attempts"], by["modal_1"]["jobs"], by["modal_1"]["workers"]) == (1, 1, [])
    assert out["truncated"] is False


def test_workers_keep_the_busiest_and_say_so(db, monkeypatch):
    _engines(db)
    monkeypatch.setattr(usage_stats, "MAX_WORKERS", 1)
    now = datetime(2026, 12, 6, 12, 0, 0)
    for n in range(3):
        _usage(db, "eng-m1", container_id="ta-busy", job_id=f"b{n}")
    _usage(db, container_id="w@quiet", job_id="q")
    statements = []
    listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
    event.listen(db.get_bind(), "before_cursor_execute", listener)
    try:
        out = usage_stats.workers(db, period="24h", now=now)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", listener)
    assert len(statements) == 3
    by = {e["engine"]: e for e in out["engines"]}
    assert out["truncated"] is True
    assert [w["worker"] for w in by["modal_1"]["workers"]] == ["ta-busy"]
    assert by["local"]["workers"] == [] and by["local"]["attempts"] == 1


def test_workers_route_needs_routing_read(db, people, client):
    _engines(db)
    _usage(db, container_id="w@1", job_id="j1", at=datetime.utcnow())
    r = call(client, "GET", "/admin/engines/workers?period=24h", people.op)
    assert r.status_code == 200, r.text
    local = [e for e in r.json()["engines"] if e["engine"] == "local"][0]
    assert local["workers"][0]["worker"] == "w@1"
    assert call(client, "GET", "/admin/engines/workers", people.alice).status_code == 403
    assert call(client, "GET", "/admin/engines/workers?period=1y", people.op).status_code == 422


def test_enforce_reads_the_bindings_once_per_list(db, people, client, settings, monkeypatch):
    """The cost of the permission check for a plain user: one bindings read under enforce, none in off."""
    def count(mode):
        monkeypatch.setattr(settings, "iam_mode", mode)
        statements = []
        listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
        event.listen(db.get_bind(), "before_cursor_execute", listener)
        try:
            assert call(client, "GET", "/jobs", people.alice).status_code == 200
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", listener)
        return [s for s in statements if not s.lstrip().startswith("SELECT users.")]

    off, enforce = count("off"), count("enforce")
    extra = [s for s in enforce if s not in off]
    assert len(enforce) == len(off) + 1 and len(extra) == 1 and "iam_bindings" in extra[0]


# -- owner=all: every user's jobs (platform.routing.read) ---------------------------


def test_owner_all_lists_every_users_jobs_with_their_owner(world, people, client):
    r = call(client, "GET", "/jobs?owner=all", people.root)
    # job-1 (the shared fixture's, no owner) is the newest
    assert ids(r) == ["job-1", "a-modal", "r-direct", "r-old-local", "r-modal", "r-local"]
    jobs = {j["job_id"]: j for j in r.json()["jobs"]}
    assert jobs["a-modal"]["owner"] == {"id": people.alice.id, "email": "alice@example.com"}
    assert jobs["r-local"]["owner"] == {"id": people.root.id, "email": "root@example.com"}
    assert jobs["a-modal"]["ran_on"]["worker"] == "ta-9"
    body = r.json()
    # total and counts are platform-wide
    assert body["total"] == 6 and body["counts"]["all"] == 6 and body["counts"]["failed"] == 1


def test_owner_me_is_the_default_and_unchanged(world, people, client):
    default = call(client, "GET", "/jobs", people.root).json()
    assert call(client, "GET", "/jobs?owner=me", people.root).json() == default
    assert call(client, "GET", "/jobs?owner=%20", people.root).json() == default  # blank: the default
    assert "a-modal" not in [j["job_id"] for j in default["jobs"]]
    assert all("owner" not in j for j in default["jobs"])


def test_owner_all_combines_with_the_other_filters(world, people, client):
    assert ids(call(client, "GET", "/jobs?owner=all&engine=modal_1", people.root)) == ["a-modal", "r-modal"]
    assert ids(call(client, "GET", "/jobs?owner=all&worker=ta-9", people.root)) == ["a-modal"]
    assert ids(call(client, "GET", "/jobs?owner=all&status=failed", people.root)) == ["r-modal"]
    assert ids(call(client, "GET", "/jobs?owner=all&q=a-mod", people.root)) == ["a-modal"]
    body = call(client, "GET", "/jobs?owner=all&limit=2&offset=1", people.root).json()
    assert [j["job_id"] for j in body["jobs"]] == ["a-modal", "r-direct"] and body["total"] == 6


def test_owner_all_keeps_project_and_folder_owner_checked(world, people, client, db):
    project = Project(user_id=people.alice.id, name="alice's", name_key="alice's")
    db.add(project)
    db.commit()
    r = call(client, "GET", f"/jobs?owner=all&project_id={project.id}", people.root)
    assert r.status_code == 404


def test_owner_all_shows_an_orphaned_job_with_no_owner(world, people, client):
    # job-1 (autouse fixture) has user_id NULL, as after its owner's deletion (SET NULL)
    jobs = {j["job_id"]: j for j in call(client, "GET", "/jobs?owner=all", people.root).json()["jobs"]}
    assert jobs["job-1"]["owner"] is None


def test_a_bound_operator_sees_every_job_under_enforce(world, people, client):
    r = call(client, "GET", "/jobs?owner=all", people.op)
    assert r.status_code == 200 and r.json()["total"] == 6


@pytest.mark.parametrize("who", ["alice", "aud_off"])
def test_owner_all_without_the_permission_is_refused(world, people, client, settings, monkeypatch, who):
    if who == "aud_off":
        monkeypatch.setattr(settings, "iam_mode", "off")
    user = people.alice if who == "alice" else people.aud
    r = call(client, "GET", "/jobs?owner=all", user)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "JOB_FILTER_FORBIDDEN"
    assert call(client, "GET", "/jobs?owner=me", people.alice).status_code == 200


@pytest.mark.parametrize("value", ["everyone", "ALL", "me,all"])
def test_an_unknown_owner_value_is_422(world, people, client, value):
    r = call(client, "GET", f"/jobs?owner={value}", people.root)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "JOB_OWNER_INVALID"


def test_owner_all_runs_the_same_number_of_queries(world, people, client):
    def run(query):
        statements = []
        listener = lambda *a, **k: statements.append(a[2])  # noqa: E731
        event.listen(world.get_bind(), "before_cursor_execute", listener)
        try:
            assert call(client, "GET", f"/jobs?{query}", people.root).status_code == 200
        finally:
            event.remove(world.get_bind(), "before_cursor_execute", listener)
        return statements

    run("owner=me")  # warm the session: the fixture's commits expired the caller's row
    mine, everyone = run("owner=me"), run("owner=all")
    # The same statements, users included: the owners of 6 rows cost no lookup of their own
    assert len(everyone) == len(mine)
    assert len([s for s in everyone if "FROM users" in s.split("JOIN")[0]]) == \
        len([s for s in mine if "FROM users" in s.split("JOIN")[0]])
    page = [s for s in everyone if "ORDER BY jobs.created_at DESC" in s]
    assert len(page) == 1 and "LEFT OUTER JOIN users" in page[0]
