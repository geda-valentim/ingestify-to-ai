"""
Creating and describing API keys with a scope, and their request limits (spec 0028).
Same world as test_key_scope.py (SQLite and InnoDB).
"""

import pytest
from sqlalchemy import text

from api.iam_deps import api_key_limits
from shared import api_key_scope, rate_limit, service_tiers
from shared.config import Settings, get_settings
from shared.iam import key_scopes
from shared.models import APIKey, Project
from tests.test_key_scope import (  # noqa: F401  (fixtures: admin, engine, world)
    KEY_ID, OTHER, OWNER, PLAIN, SCOPED, admin, code, engine, job_id_of, session_of, world,
)

PLAIN_ID = job_id_of("plain key")


def create(world, headers=PLAIN, **body):  # noqa: F811
    return world.request("POST", "/api-keys/", headers=headers, json={"name": "n", **body})


def patch(world, key_id, **body):  # noqa: F811
    return world.request("PATCH", f"/api-keys/{key_id}", headers=PLAIN, json=body)


def listed(world):  # noqa: F811
    return {k["id"]: k["scope"] for k in world.get("/api-keys/", PLAIN).json()}


@pytest.fixture
def limits(monkeypatch, fake_redis):
    """A Redis of its own for the counters, and small limits"""
    monkeypatch.setattr(rate_limit, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(get_settings(), "api_key_requests_per_minute", 4)
    monkeypatch.setattr(get_settings(), "api_key_jobs_per_hour", 2)
    return fake_redis.client


def test_a_key_created_with_a_scope_is_limited_by_it(world):  # noqa: F811
    created = create(world, scope="transcription", project="P", expires_in_days=3)
    assert created.status_code == 201 and created.json()["scope"] == "transcription"
    key = {"X-API-Key": created.json()["api_key"]}
    assert world.get("/jobs", key).json()["total"] == 3
    assert code(world.get("/auth/me", key)) == (403, "API_KEY_SCOPE_DENIED")
    assert code(create(world, key)) == (403, "API_KEY_SCOPE_DENIED")
    assert listed(world)[created.json()["id"]] == "transcription"
    with world.Session() as db:
        assert db.get(APIKey, created.json()["id"]).key_hash.startswith("scoped:")


@pytest.mark.parametrize("body", [{}, {"scope": None}])
def test_without_a_scope_the_key_is_what_it_always_was(world, body):  # noqa: F811
    created = create(world, **body).json()
    assert created["scope"] is None and listed(world)[created["id"]] is None
    assert world.get("/jobs", {"X-API-Key": created["api_key"]}).json()["total"] == 6
    with world.Session() as db:
        assert len(db.get(APIKey, created["id"]).key_hash) == 64


@pytest.mark.parametrize("scope", ["", "conversion", "TRANSCRIPTION", 1])
def test_an_invalid_scope_is_a_422_and_creates_nothing(world, scope):  # noqa: F811
    assert create(world, scope=scope, project="New").status_code == 422
    with world.Session() as db:
        assert (db.query(APIKey).count(), db.query(Project).count()) == (2, 1)


@pytest.mark.parametrize("name", ["scopes", "Scope", "SCOPE", "Scopes"])
def test_a_misspelt_scope_does_not_create_a_full_key(world, name):  # noqa: F811
    for extra in ({}, {"scope": "transcription"}):
        refused = create(world, project="New", **{name: "transcription"}, **extra)
        assert refused.status_code == 422 and "called `scope`" in refused.text
    with world.Session() as db:
        assert (db.query(APIKey).count(), db.query(Project).count()) == (2, 1)


def test_any_other_unknown_field_is_still_ignored(world):  # noqa: F811
    assert create(world, scop="transcription", note="x").status_code == 201


def test_the_scope_cannot_be_changed(world):  # noqa: F811
    for key_id in (KEY_ID, PLAIN_ID):
        for scope in (None, "transcription"):
            assert patch(world, key_id, scope=scope, project_id="proj",
                         default_service_tier="flex").status_code == 422
    with world.Session() as db:  # nor was the rest of the request applied
        assert {(k.project_id, k.default_service_tier) for k in db.query(APIKey)} == {(None, None)}
    assert listed(world) == {KEY_ID: "transcription", PLAIN_ID: None}
    changed = patch(world, KEY_ID, project_id="proj", default_service_tier="flex").json()
    assert (changed["scope"], changed["project"]["id"], changed["default_service_tier"]) == ("transcription", "proj", "flex")


@pytest.mark.parametrize("tiers", [True, False])
def test_no_scoped_key_stores_priority(world, admin, monkeypatch, tiers):  # noqa: F811
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", tiers)
    refused = (403, "SERVICE_TIER_NOT_ALLOWED")
    priority = {"default_service_tier": service_tiers.PRIORITY}
    assert code(create(world, scope="transcription", project="New", **priority)) == refused
    assert code(patch(world, KEY_ID, **priority)) == refused
    with world.Session() as db:
        assert (db.query(APIKey).count(), db.query(Project).count()) == (2, 1)
        assert db.get(APIKey, KEY_ID).default_service_tier is None
    if admin[1] == "column" or admin[0] == "enforce":  # the owner may, in a key without a scope
        assert create(world, **priority).status_code == 201
        assert patch(world, PLAIN_ID, **priority).status_code == 200


def test_without_the_column_only_scoped_keys_cannot_be_created(world):  # noqa: F811
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE api_keys DROP COLUMN scope"))
    assert create(world, scope="transcription", project="New").status_code == 503
    with world.Session() as db:
        assert (db.query(APIKey).count(), db.query(Project).count()) == (2, 1)
    full = create(world, project="New")
    assert full.status_code == 201
    assert listed(world) == {KEY_ID: "unknown", PLAIN_ID: None, full.json()["id"]: None}  # null is a full key
    assert code(patch(world, KEY_ID, default_service_tier="priority")) == (403, "SERVICE_TIER_NOT_ALLOWED")
    assert patch(world, PLAIN_ID, project_id="proj").status_code == 200


def test_a_key_whose_scope_was_lost_is_not_shown_nor_edited_as_a_full_one(world, admin):  # noqa: F811
    world.set_scope(None)
    assert listed(world) == {KEY_ID: "unknown", PLAIN_ID: None}
    assert code(patch(world, KEY_ID, default_service_tier="priority")) == (403, "SERVICE_TIER_NOT_ALLOWED")


def test_no_scope_may_be_called_like_an_unreadable_one():
    assert api_key_scope.UNREADABLE not in key_scopes.SCOPES


# -- GET /api-keys/current -------------------------------------------------------------


def test_a_key_describes_itself_without_its_secret(world):  # noqa: F811
    patch(world, KEY_ID, project_id="proj")
    current = world.get("/api-keys/current")
    assert current.json() == {"id": KEY_ID, "name": "k", "scope": "transcription",
                              "project": {"id": "proj", "name": "P"}, "expires_at": None}
    plain = world.get("/api-keys/current", PLAIN).json()
    assert (plain["id"], plain["scope"], plain["project"]) == (PLAIN_ID, None, None)


def test_a_key_says_when_it_expires(world):  # noqa: F811
    created = create(world, scope="transcription", expires_in_days=3).json()
    current = world.get("/api-keys/current", {"X-API-Key": created["api_key"]}).json()
    assert current["id"] == created["id"]
    assert current["expires_at"] == created["expires_at"] is not None


def test_a_session_has_no_current_key(world):  # noqa: F811
    for headers in (session_of(OWNER), {**session_of(OWNER), **SCOPED}):  # with both, it is a session
        assert code(world.get("/api-keys/current", headers)) == (400, "API_KEY_REQUIRED")
    assert world.get("/api-keys/current", {}).status_code == 401


def test_a_project_the_owner_lost_is_not_shown(world):  # noqa: F811
    with world.Session() as db:
        db.get(APIKey, KEY_ID).project_id = "proj"
        db.get(Project, "proj").user_id = OTHER
        db.commit()
    assert world.get("/api-keys/current").json()["project"] is None


# -- limits ----------------------------------------------------------------------------


def transcribe(world, headers=SCOPED):  # noqa: F811
    """Counted and then refused: no project was named"""
    return world.request("POST", "/transcribe", headers=headers, files={"file": ("a.mp3", b"ID3", "audio/mpeg")})


def test_past_the_limit_a_key_gets_a_429_and_no_other_key_does(world, limits):  # noqa: F811
    other = {"X-API-Key": create(world, scope="transcription").json()["api_key"]}
    assert [world.get("/tags").status_code for _ in range(5)] == [200] * 4 + [429]
    refused = world.get(f"/jobs/{KEY_ID}")  # the same before the route looks for its resource
    assert code(refused) == (429, "REQUEST_RATE_LIMITED")
    assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert world.get("/tags", other).status_code == 200
    assert {world.get("/tags", PLAIN).status_code for _ in range(8)} == {200}
    assert 0 < limits.ttl(f"ratelimit:apikey:req:{KEY_ID}") <= 60


def test_creating_jobs_has_its_own_limit(world, limits):  # noqa: F811
    assert [transcribe(world).status_code for _ in range(3)] == [422, 422, 429]
    assert int(transcribe(world).headers["Retry-After"]) > 60
    assert limits.get(f"ratelimit:apikey:jobs:{KEY_ID}") is not None
    limits.delete(f"ratelimit:apikey:req:{KEY_ID}")
    assert world.get("/jobs").status_code == 200  # reading goes on


def test_a_route_outside_the_scope_is_refused_and_not_counted(world, limits):  # noqa: F811
    assert world.get("/auth/me").status_code == 403
    assert limits.keys("ratelimit:*") == []


def test_with_redis_down_reading_goes_on_and_creating_stops(world, monkeypatch):  # noqa: F811
    asked = []

    def down():
        asked.append(1)
        raise ConnectionError("no Redis")

    monkeypatch.setattr(rate_limit, "get_redis_client", down)
    assert world.get("/jobs").status_code == 200
    assert code(transcribe(world)) == (503, "QUEUE_UNAVAILABLE")
    assert len(asked) == 2  # one wait per request, also when it hangs instead of failing
    assert transcribe(world, PLAIN).status_code == 422  # as before


def test_the_default_limits():
    defaults = {name: Settings.model_fields[name].default for name in
                ("api_key_requests_per_minute", "api_key_jobs_per_hour")}
    assert defaults == {"api_key_requests_per_minute": 120, "api_key_jobs_per_hour": 60}


def test_every_route_of_the_scope_that_creates_a_job_is_counted_as_such():
    from api.iam_deps.key_scope import ROUTES

    assert api_key_limits.CREATES_JOB == {r for routes in ROUTES.values() for r in routes if r.startswith("POST ")}
