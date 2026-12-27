"""
API keys with a scope (spec 0028): what each route answers, over the real app.

The keys are real, with their scope written in the database by the test. Runs on SQLite and, when ENGINE_CONTROL_TEST_DATABASE_URL
names a disposable `engine_control_test_*` database, on InnoDB.
"""

import asyncio
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi import Depends, Request
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

import workers.celery_app  # noqa: F401  (import order used by the worker; avoids a circular import)
from api import deps, routes
from api.iam_deps import key_scope, visible
from api.main import app
from shared import auth, rate_limit
from shared.config import get_settings
from shared.database import get_db
from shared.iam import catalog, key_scopes
from shared.iam.decide import Decider, can, principal_for_user
from shared.iam.models import IamBinding
from shared.models import APIKey, Folder, Job, JobStatus, Page, Project, User
from shared.redis_client import RedisClient
from shared.tags import set_job_tags
from tests.test_iam_route_coverage import _calls, _inventory, _public
from tests.test_transcription_marker import engine  # noqa: F401  (fixture: sqlite, mysql)

MODES = ("off", "shadow", "enforce")
OWNERS = ("column", "binding")  # how the key's owner is an administrator
OWNER, OTHER = "user-owner", "user-other"
SCOPED, PLAIN = {"X-API-Key": "doc2md_sk_scoped"}, {"X-API-Key": "doc2md_sk_plain"}
DONE = {"status": JobStatus.COMPLETED, "completed_at": datetime(2026, 1, 2)}
# id -> (owner, columns, is_transcription)
JOBS = {
    "by-transcribe": (OWNER, {"source_type": "audio"}, None),
    "marked": (OWNER, {"source_type": "file", "project_id": "proj", "folder_id": "fold"}, True),
    "old-whisperx": (OWNER, {"source_type": "url", "project_id": "proj", "transcript_attempt_id": "a"}, None),
    "document": (OWNER, {"source_type": "file", "project_id": "proj", "folder_id": "fold"}, None),
    "pdf-sent-as-audio": (OWNER, {"source_type": "file", "mime_type": "audio/mpeg"}, None),
    "no-audio-in-it": (OWNER, {"source_type": "file", "transcript_attempt_id": "b"}, False),
    "someone-elses": (OTHER, {"source_type": "audio"}, None),
}
READABLE = ("by-transcribe", "marked", "old-whisperx")
# These have no row of their own: the children of a document, a job only Redis knows, nothing
CHILDREN = ("document-page", "document-split", "document-merge")
HIDDEN = ("document", "pdf-sent-as-audio", "no-audio-in-it", "someone-elses", *CHILDREN, "redis-only", "unknown")


def job_id_of(name):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


KEY_ID = job_id_of("scoped key")
JOB_ROUTES = ("/jobs/{}", "/jobs/{}/result", "/jobs/{}/transcript/partial")


@pytest.fixture
def world(engine, monkeypatch, fake_redis):  # noqa: F811
    Session = sessionmaker(bind=engine)
    with Session() as db:
        for uid in (OWNER, OTHER):
            db.add(User(id=uid, username=uid, email=f"{uid}@example.com", hashed_password="x", is_active=True))
        db.flush()
        digest = {k["X-API-Key"]: auth.hash_api_key(k["X-API-Key"]) for k in (SCOPED, PLAIN)}
        db.add(APIKey(id=KEY_ID, user_id=OWNER, name="k", key_hash="scoped:" + digest[SCOPED["X-API-Key"]]))
        db.add(APIKey(id=job_id_of("plain key"), user_id=OWNER, name="k", key_hash=digest[PLAIN["X-API-Key"]]))
        db.add(Project(id="proj", user_id=OWNER, name="P", name_key="p"))
        db.flush()
        db.add(Folder(id="fold", user_id=OWNER, project_id="proj", name="F", name_key="f"))
        db.flush()
        for name, (user_id, columns, marker) in JOBS.items():
            job = Job(id=job_id_of(name), user_id=user_id, name=name, filename=name, job_type="MAIN", **DONE,
                      **columns)
            db.add(job)
            db.flush()
            set_job_tags(job, ["all", name])
            db.execute(Job.__table__.update().where(Job.__table__.c.id == job.id).values(is_transcription=marker))
        db.add(Page(id="p1", job_id=job_id_of("document"), page_number=1,
                    page_job_id=job_id_of("document-page")))
        db.commit()

    settings = get_settings()
    monkeypatch.setattr(settings, "admin_user_ids", "")
    # Every job has something to read, the hidden ones too: only the scope hides it
    for name in {*READABLE, *HIDDEN} - {"unknown"}:
        fake_redis.set_job_status(job_id=job_id_of(name), job_type="main", status="completed", progress=100)
        fake_redis.append_partial_transcript(job_id_of(name), [{"start": 0.0, "end": 1.0, "text": name}])
    monkeypatch.setattr(routes, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(routes, "get_es_client", lambda: SimpleNamespace(
        get_job_result=lambda job_id: {"markdown_content": f"text of {job_id}",
                                       "metadata": {"format": "mp3", "size_bytes": 3}}))
    monkeypatch.setattr(deps, "_redis_job_status", lambda job_id: (
        {"parent_job_id": job_id_of("document")} if job_id in map(job_id_of, CHILDREN[1:]) else None))
    monkeypatch.setattr(deps, "_redis_owner_matches", lambda job_id, user_id: job_id == job_id_of("redis-only"))

    # The per-key limits count somewhere else, and never get in the way here
    counters = RedisClient(client=fakeredis.FakeRedis(decode_responses=True))
    monkeypatch.setattr(rate_limit, "get_redis_client", lambda: counters)
    for name in ("api_key_requests_per_minute", "api_key_jobs_per_hour"):
        monkeypatch.setattr(settings, name, 10 ** 6)

    def set_scope(value):
        with engine.begin() as conn:
            conn.execute(text("UPDATE api_keys SET scope = :v WHERE id = :i"), {"v": value, "i": KEY_ID})

    set_scope(key_scopes.TRANSCRIPTION)
    state = SimpleNamespace(set_scope=set_scope, authentications=0, Session=Session, engine=engine)

    def database():
        with Session() as db:
            yield db

    def authenticate(request: Request, bearer=Depends(auth.bearer_scheme), key=Depends(auth.api_key_scheme),
                     db=Depends(get_db)):
        state.authentications += 1
        return auth.get_current_user(request, bearer, key, db)

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    monkeypatch.setitem(app.dependency_overrides, auth.get_current_user, authenticate)
    client = TestClient(app, raise_server_exceptions=False)

    def administrator(mode, how="column"):
        monkeypatch.setattr(settings, "iam_mode", mode)
        with Session() as db:
            if how == "column":
                db.get(User, OWNER).is_admin = True
            else:
                db.add(IamBinding(subject_type="user", subject_id=OWNER, role="platform_admin", scope_type="platform",
                                  granted_by=OTHER, expires_at=datetime.utcnow() + timedelta(days=1)))
            db.commit()

    state.get = lambda path, headers=SCOPED, **kw: client.get(path, headers=headers, **kw)
    state.job = lambda route, name, headers=SCOPED: state.get(route.format(job_id_of(name)), headers)
    state.request, state.administrator = client.request, administrator
    return state


@pytest.fixture(params=[(m, o) for m in MODES for o in OWNERS], ids=lambda p: "-".join(p))
def admin(request, world):
    world.administrator(*request.param)
    return request.param


def answer(response):
    return response.status_code, response.json()


def code(response):
    detail = response.json().get("detail")
    return response.status_code, detail.get("code") if isinstance(detail, dict) else detail


def session_of(user_id):
    return {"Authorization": f"Bearer {auth.create_access_token({'sub': user_id})}"}


# -- the routes a key may call ---------------------------------------------------------


def _authenticated_routes():
    inventory, _, _ = _inventory()
    return sorted(key for key in inventory if not _public(key))


def _call(world, key, headers):
    method, path = key.split(" ", 1)
    return world.request(method, path.replace("{", "").replace("}", ""), headers=headers)


def test_every_route_outside_the_list_refuses_the_key(world, admin):
    allowed = key_scope.ROUTES[key_scopes.TRANSCRIPTION]
    wrong = {}
    for key in _authenticated_routes():
        got = code(_call(world, key, SCOPED))
        if (got == (403, "API_KEY_SCOPE_DENIED")) is (key in allowed):
            wrong[key] = got
    assert not wrong


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("scope", ["conversion", "", " ", "TRANSCRIPTION", "transcription "])
def test_an_unknown_scope_is_refused_everywhere(world, mode, scope):
    world.administrator(mode)
    world.set_scope(scope)
    wrong = {key: got for key in _authenticated_routes()
             if (got := code(_call(world, key, SCOPED))) != (403, "API_KEY_SCOPE_DENIED")}
    assert not wrong


def test_the_list_names_real_routes_whose_permission_the_scope_holds():
    inventory, _, _ = _inventory()
    assert set(key_scope.ROUTES) == set(key_scopes.SCOPES)
    for scope, listed in key_scope.ROUTES.items():
        assert not listed - set(inventory), "routes that do not exist"
        for key in listed:
            if key == "GET /api-keys/current":  # describes the key to itself: no permission to hold
                assert [d.permission for d in inventory[key]] == [None]
                continue
            assert [key_scopes.permits(scope, d.permission) for d in inventory[key]] == [True], key


def test_scope_permissions_are_in_the_catalog():
    for scope in key_scopes.SCOPES.values():
        assert all(catalog.permission(p).level == catalog.OWNER for p in scope.permissions)


def test_a_refusal_names_the_key_to_revoke_and_never_the_secret(world, caplog):
    with caplog.at_level("WARNING", logger="api.iam_deps"):
        assert world.get("/auth/me").status_code == 403
    [message] = [r.getMessage() for r in caplog.records if r.name == "api.iam_deps"]
    assert KEY_ID in message and OWNER in message and "GET /auth/me" in message
    assert SCOPED["X-API-Key"] not in message and auth.hash_api_key(SCOPED["X-API-Key"]) not in message


# -- reading jobs ----------------------------------------------------------------------


@pytest.mark.parametrize("route", JOB_ROUTES)
def test_a_transcription_reads_as_it_does_without_a_scope(world, admin, route):
    for name in READABLE:
        scoped = answer(world.job(route, name))
        assert scoped[0] == 200, (name, scoped)
        assert scoped == answer(world.job(route, name, PLAIN)), name


@pytest.mark.parametrize("route", JOB_ROUTES)
def test_any_other_job_is_the_same_404(world, admin, route):
    answers = {name: answer(world.job(route, name)) for name in HIDDEN}
    assert set(map(str, answers.values())) == {str(answers["unknown"])}, answers
    assert answers["unknown"][0] == 404
    # They exist for the owner: it is the scope that hides them
    assert {world.job(route, name, PLAIN).status_code for name in ("document", *CHILDREN, "redis-only")} == {200}


def test_the_list_and_the_tags_count_only_transcriptions(world, admin):
    listed = world.get("/jobs").json()
    assert {j["name"] for j in listed["jobs"]} == set(READABLE)
    assert listed["total"] == listed["counts"]["all"] == listed["counts"]["completed"] == len(READABLE)
    assert world.get("/jobs", PLAIN).json()["total"] == 6
    assert {t["tag"]: t["count"] for t in world.get("/tags").json()["tags"]} == {"all": 3, **{j: 1 for j in READABLE}}


def test_filters_only_narrow(world, admin):
    in_folder = {"marked"}
    for query, expected in [
        ({"project_id": "proj"}, {"marked", "old-whisperx"}), ({"folder_id": "fold"}, in_folder),
        ({"project_id": "proj", "folder_id": "fold"}, in_folder),
        ({"project_id": "proj", "folder_id": "root"}, {"old-whisperx"}),
        ({"kind": "document"}, {"marked", "old-whisperx"}), ({"kind": "transcription"}, {"by-transcribe"}),
        ({"tag": "document"}, set()), ({"q": "document"}, set()), ({"q": "mark", "tag": "all"}, {"marked"}),
        ({"status": "completed", "job_type": "all"}, set(READABLE)), ({"status": "failed"}, set()),
    ]:
        listed = world.get("/jobs", params=query).json()
        assert {j["name"] for j in listed["jobs"]} == expected and listed["total"] == len(expected), query


def test_the_related_view_of_jobs_is_narrowed_too(world):
    """`Scope.of(Job)`, what a listing of another model counts"""
    listing = visible(Project, "projects.read")
    with world.Session() as db:
        def names(scope):
            request = SimpleNamespace(state=SimpleNamespace(api_key_scope=scope))
            view = asyncio.run(listing(request, db.get(User, OWNER), db))
            return {name for name, in db.query(Job.name).filter(view.of(Job))}

        assert names(key_scopes.TRANSCRIPTION) == set(READABLE)
        assert names(None) == {name for name, (owner, _, _) in JOBS.items() if owner == OWNER}


# -- the owner's powers ----------------------------------------------------------------


def test_an_administrators_key_sees_no_platform_data(world, admin):
    for query in ({"owner": "all"}, {"engine": "e"}, {"worker": "w"}):
        assert code(world.get("/jobs", params=query)) == (403, "JOB_FILTER_FORBIDDEN"), query
    assert all("ran_on" not in j for j in world.get("/jobs").json()["jobs"])
    if admin != ("off", "binding") and admin != ("shadow", "binding"):  # bindings are inert there
        assert "ran_on" in world.get("/jobs", PLAIN).json()["jobs"][0]


@pytest.mark.parametrize("tiers", [True, False])
def test_priority_is_refused_even_for_an_administrator(world, admin, monkeypatch, tiers):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", tiers)

    def ask(headers):
        return code(world.request("POST", "/transcribe", headers=headers, data={"service_tier": "priority"},
                                  files={"file": ("a.mp3", b"ID3", "audio/mpeg")}))

    past_the_tier = (422, "PROJECT_REQUIRED")  # what is checked next: nothing was refused
    scoped, plain = ask(SCOPED), ask(PLAIN)
    refused = (403, "SERVICE_TIER_NOT_ALLOWED")
    assert scoped == (refused if tiers else past_the_tier)
    if not tiers or admin[1] == "column" or admin[0] == "enforce":
        assert plain == past_the_tier


@pytest.mark.parametrize("how", OWNERS)
def test_the_decider_intersects_the_scope_with_the_owner(world, how):
    world.administrator("enforce", how)
    with world.Session() as db:
        user, decider = db.get(User, OWNER), Decider(db)
        plain = principal_for_user(user, "api_key")
        scoped = principal_for_user(user, "api_key", key_scopes.TRANSCRIPTION)
        for permission in sorted(decider.platform_permissions(plain)):
            assert decider.decide(plain, permission).allow, permission
            assert not decider.decide(scoped, permission).allow, permission
            assert not any(can(db, scoped, permission, decider=decider, mode=m) for m in MODES), permission
        assert decider.platform_permissions(plain) and not decider.platform_permissions(scoped)
        assert decider.decide(scoped, "audio.transcribe").allow
        assert not decider.decide(scoped, "documents.convert").allow
        # Never more than the owner has
        user.is_active = False
        inactive = principal_for_user(user, "api_key", key_scopes.TRANSCRIPTION)
        assert not decider.decide(inactive, "audio.transcribe").allow


# -- a database without the column ------------------------------------------------------


def test_without_the_marker_column_a_scoped_key_reads_nothing(world, admin):
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
    for name in (*READABLE, *HIDDEN):
        for route in JOB_ROUTES:
            assert answer(world.job(route, name)) == answer(world.job(route, "unknown")), (route, name)
            assert world.job(route, name).status_code == 404
    for path in ("/jobs", "/tags"):
        assert code(world.get(path)) == (403, "API_KEY_SCOPE_DENIED")


@pytest.mark.parametrize("mode", MODES)
def test_a_session_and_a_key_without_a_scope_never_name_the_column(world, mode):
    world.administrator(mode)
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
    statements = []
    event.listen(world.engine, "before_cursor_execute", lambda c, cur, statement, *a: statements.append(statement))
    for headers in (PLAIN, session_of(OWNER)):
        assert world.get("/jobs", headers).json()["total"] == 6
        assert world.job("/jobs/{}", "document", headers).status_code == 200
        assert world.get("/tags", headers).status_code == 200
    assert statements and not any("is_transcription" in s for s in statements)


def test_another_database_error_is_not_a_missing_column(world):
    with world.engine.begin() as conn:
        conn.execute(text("DROP TABLE job_tags"))
        conn.execute(text("ALTER TABLE jobs RENAME TO jobs_gone"))
    assert world.get("/jobs").status_code == 500


# -- engine_access() authenticates now --------------------------------------------------


def test_the_engine_routes_answer_as_when_the_declaration_was_a_marker(world, monkeypatch):
    world.administrator("off")
    declared = {}
    for route in app.routes:
        for call in _calls(route.dependant) if hasattr(route, "dependant") else ():
            if getattr(getattr(call, "__iam__", None), "kind", None) == "engine_access":
                declared.setdefault(call, set()).update(f"{m} {route.path}" for m in route.methods)
    keys = sorted(set().union(*declared.values()))
    assert len(keys) > 40
    plain_user_key, expired, inactive = ({"X-API-Key": f"doc2md_sk_{name}"} for name in ("other", "expired", "inactive"))
    with world.Session() as db:
        db.add(User(id="user-gone", username="g", email="g@example.com", hashed_password="x", is_active=False))
        db.flush()
        for headers, owner, days in ((plain_user_key, OTHER, 1), (expired, OTHER, -1), (inactive, "user-gone", 1)):
            db.add(APIKey(user_id=owner, name="k", key_hash=auth.hash_api_key(headers["X-API-Key"]),
                          expires_at=datetime.utcnow() + timedelta(days=days)))
        db.commit()
    credentials = {"none": {}, "bad token": {"Authorization": "Bearer x"}, "session": session_of(OTHER),
                   "admin session": session_of(OWNER), "key": plain_user_key, "admin key": PLAIN,
                   "expired key": expired, "inactive user": session_of("user-gone"), "inactive user's key": inactive}

    def ask():
        out = {}
        for key in keys:
            for name, headers in credentials.items():
                world.authentications = 0
                response = _call(world, key, headers)
                out[key, name] = (response.status_code, response.text)
                assert world.authentications == 1, (key, name)
        return out

    now = ask()
    for call in declared:
        monkeypatch.setitem(app.dependency_overrides, call, lambda: None)
    before = ask()
    assert {k: (before[k], now[k]) for k in before if before[k] != now[k]} == {}
    assert {status for (_, name), (status, _) in now.items() if name == "none"} == {401}
