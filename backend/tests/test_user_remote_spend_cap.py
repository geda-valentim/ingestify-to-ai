"""
The per-user monthly remote spend cap (`users.remote_spend_limit_usd`).

    effective limit = the user's override when set (every feature), else the route's
                      user_period_limit_usd; 0 = the user never runs remote

Dispatcher: precedence (override > route default, NULL falls back), 0 blocks remote
whatever the estimate (the item runs on a local step, or holds/fails per
`on_no_engine`), the cap binds admins and the bootstrap user too and never grants
remote use, a 0-limit item neither collects skips nor keeps a reservation, and the
override is read once per user per tick (fail closed when it cannot be read).

API: GET/PUT /admin/users/{id}/remote-spend (platform.users.read / platform.users.update
with a login session; every change audited), the directory fields, and the caller's
own view GET /auth/me/remote-spend.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from shared.engines import user_limits
from shared.models import AdminAudit, EngineUsage, Engine, FeatureRoute, JobDispatch, User
from tests._engines_world import ALICE, ROOT
from tests.test_iam_remote_engine import (  # noqa: F401  (world is a fixture)
    BOB, LOCAL, _backlog, add_remote, bind, mode, world,
)


def set_override(world, user_id, value):
    with world.Session() as db:
        db.get(User, user_id).remote_spend_limit_usd = None if value is None else Decimal(value)
        db.commit()


def placed_on(result):
    return {p[0]: p[1] for p in result.placed}


# --- precedence ------------------------------------------------------------------------


@pytest.mark.parametrize("override,expected", [
    (None, "local"),      # NULL: the route's 0.05 applies, US$ 0.10 does not fit
    ("1", "fake_1"),      # a higher override replaces the route's limit
    ("0.09", "local"),    # a lower one too
])
def test_override_replaces_the_route_limit_and_null_falls_back(world, monkeypatch, override, expected):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL], remote_allowed_for="all", user_period_limit_usd=Decimal("0.05"))
    set_override(world, ALICE, override)
    item = world.add_item(user=ALICE, remote_allowed=True, media=100)  # US$ 0.10
    assert placed_on(world.tick())[item] == expected


def test_a_lower_override_binds_below_a_generous_route(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL], remote_allowed_for="all", user_period_limit_usd=Decimal("100"))
    set_override(world, ALICE, "0.05")
    big = world.add_item(user=ALICE, remote_allowed=True, media=100, wait=10)  # 0.10 > 0.05
    small = world.add_item(user=ALICE, remote_allowed=True, media=40, wait=5)  # 0.04
    placed = placed_on(world.tick())
    assert placed[big] == "local" and placed[small] == "fake_1"


def test_the_override_applies_on_a_route_without_a_user_limit(world, monkeypatch):
    mode(monkeypatch, "off")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL])  # 'admins', user_period_limit_usd NULL: no per-user cap
    set_override(world, ROOT, "0.05")
    item = world.add_item(user=ROOT, remote_allowed=True, media=100)
    assert placed_on(world.tick())[item] == "local"


def test_the_override_counts_what_the_user_already_committed(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("100"))
    set_override(world, ALICE, "0.05")
    with world.Session() as db:
        db.add(EngineUsage(kind="job", engine_id=fake, feature="document_conversion", subject_type="job",
                           subject_id="earlier", attempt=1, user_id=ALICE, status="settled",
                           actual_usd=Decimal("0.04"), period_start=_period(db, fake, world.now),
                           heartbeat_at=world.now))
        db.commit()
    item = world.add_item(user=ALICE, remote_allowed=True, media=20)  # 0.04 (another feature) + 0.02 > 0.05
    assert world.tick().placed == []
    assert world.item(item).state == "waiting"


def _period(db, engine_id, now):
    from shared.engines import budget
    return budget.period_start(db.get(Engine, engine_id), now)


# --- 0: never remote --------------------------------------------------------------------


@pytest.mark.parametrize("media", [100, 0])  # a 0-estimate item is refused too
def test_zero_keeps_the_user_on_the_local_step(world, monkeypatch, media):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL], remote_allowed_for="all", user_period_limit_usd=Decimal("5"))
    set_override(world, ALICE, "0")
    item = world.add_item(user=ALICE, remote_allowed=True, media=media)
    assert placed_on(world.tick())[item] == "local"
    assert world.remote.published == []


def test_zero_on_a_remote_only_route_holds_the_item_as_unplaceable(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("5"), on_no_engine="hold")
    set_override(world, ALICE, "0")
    item = world.add_item(user=ALICE, remote_allowed=True, media=10)
    assert world.tick().placed == []
    d = world.item(item)
    assert d.state == "waiting" and d.unplaceable_since is not None  # not a transient wait for capacity


def test_zero_on_a_remote_only_route_fails_the_item_when_the_route_says_fail(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("5"), on_no_engine="fail",
                    fail_after_seconds=0)
    set_override(world, ALICE, "0")
    item = world.add_item(user=ALICE, remote_allowed=True, media=10)
    result = world.tick()
    assert result.failed == [item]
    assert world.item(item).state == "failed"


def test_zero_is_refused_before_the_engine_is_full(world, monkeypatch):
    """Even with the remote engine busy, the item is not 'waiting for capacity': it goes local"""
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("5"), on_no_engine="hold")
    from tests.test_iam_remote_engine import occupy
    occupy(world, fake, "transcription", 1)
    set_override(world, ALICE, "0")
    item = world.add_item(user=ALICE, remote_allowed=True, media=10)
    world.tick()
    assert world.item(item).unplaceable_since is not None


# --- admins, bootstrap, no grant --------------------------------------------------------


@pytest.mark.parametrize("iam_mode", ["off", "enforce"])
def test_the_override_binds_the_bootstrap_admin(world, monkeypatch, iam_mode):
    mode(monkeypatch, iam_mode)
    fake = add_remote(world)
    world.set_route([fake], [LOCAL], user_period_limit_usd=Decimal("100"))  # 'admins'
    set_override(world, ROOT, "0")
    item = world.add_item(user=ROOT, remote_allowed=True, media=10)
    assert placed_on(world.tick())[item] == "local"


def test_the_override_binds_a_remote_engine_user_on_an_admins_route(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    bind(world)
    world.set_route([fake], [LOCAL], user_period_limit_usd=Decimal("100"))
    set_override(world, BOB, "0.05")
    item = world.add_item(user=BOB, remote_allowed=True, media=100)
    assert placed_on(world.tick())[item] == "local"


def test_a_large_override_never_grants_remote_use(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL])  # 'admins': alice holds no engines.remote.use
    set_override(world, ALICE, "1000")
    item = world.add_item(user=ALICE, remote_allowed=True, media=10)
    assert placed_on(world.tick())[item] == "local"


# --- the skip rule (R7) -----------------------------------------------------------------


def test_a_zero_limit_item_collects_no_skip(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("5"))
    set_override(world, ALICE, "0")
    earlier = world.add_item(user=ALICE, remote_allowed=True, media=10, wait=10)
    later = world.add_item(user=ROOT, remote_allowed=True, media=10, wait=5)
    assert placed_on(world.tick()) == {later: "fake_1"}
    d = world.item(earlier)
    assert d.skip_count == 0 and d.blocked_engine_id is None


def test_a_reservation_does_not_survive_a_zero_limit(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("5"))
    item = world.add_item(user=ALICE, remote_allowed=True, media=10, skip_count=10, blocked_engine_id=fake)
    set_override(world, ALICE, "0")
    world.tick()
    d = world.item(item)
    assert d.blocked_engine_id is None and d.skip_count == 0


# --- the hot path -----------------------------------------------------------------------


def test_the_override_is_read_once_per_user_per_tick(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    bind(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("100"))
    _backlog(world, [BOB, ROOT], 200)
    calls = []
    real = user_limits.read_override
    monkeypatch.setattr(user_limits, "read_override", lambda db, uid: calls.append(uid) or real(db, uid))
    assert len(world.tick().placed) == 1
    assert sorted(calls) == sorted([BOB, ROOT])


def test_an_override_that_cannot_be_read_means_no_remote(world, monkeypatch):
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], [LOCAL], remote_allowed_for="all", user_period_limit_usd=Decimal("5"))

    def broken(*a, **k):
        raise RuntimeError("database went away")

    monkeypatch.setattr(user_limits, "read_override", broken)
    item = world.add_item(user=ALICE, remote_allowed=True, media=10)
    assert placed_on(world.tick())[item] == "local"


# --- the helpers ------------------------------------------------------------------------


def test_effective_limit_and_blocks():
    assert user_limits.effective_limit(None, None) is None
    assert user_limits.effective_limit(None, Decimal("5")) == Decimal("5")
    assert user_limits.effective_limit(Decimal("0"), Decimal("5")) == Decimal("0")
    assert user_limits.effective_limit(Decimal("7"), None) == Decimal("7")
    assert user_limits.blocks_remote(Decimal("0")) and not user_limits.blocks_remote(None)
    assert user_limits.over_limit(Decimal("0"), Decimal("0"), Decimal("0"))
    assert not user_limits.over_limit(None, Decimal("99"), Decimal("99"))
    assert not user_limits.over_limit(Decimal("1"), Decimal("0.5"), Decimal("0.5"))
    assert user_limits.over_limit(Decimal("1"), Decimal("0.5"), Decimal("0.6"))


# --- the API ----------------------------------------------------------------------------

from tests.test_admin_users import (  # noqa: E402,F401  (fixtures)
    JWT, KEY, _user, db, engine, people, settings,
)


@pytest.fixture
def client(db):
    from api import admin_users_routes, auth_routes
    from shared.auth import get_current_active_user
    from shared.database import get_db
    from shared.i18n import LanguageMiddleware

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
    app.include_router(auth_routes.router, prefix="/auth")
    return TestClient(app)


@pytest.fixture
def spend(db, people):
    """A remote engine, a route with a 5 USD user limit and alice's spend in the current period"""
    from datetime import datetime

    from shared.engines import budget

    now = datetime.utcnow()
    eng = Engine(id="eng-modal", slug="modal", display_name="Modal", adapter_type="modal", config={},
                 deployments={}, status="active", health="healthy", credentials_masked={},
                 limit_usd=Decimal("30"), min_remaining_usd=Decimal("0.5"))
    db.add(eng)
    db.add(FeatureRoute(feature="transcription", steps=[{"position": 1, "engine_ids": ["eng-modal"]}],
                        remote_allowed_for="all", user_period_limit_usd=Decimal("5"), version=1))
    period = budget.period_start(eng, now)
    common = dict(kind="job", engine_id="eng-modal", feature="transcription", subject_type="job", attempt=1,
                  user_id=people.alice.id, period_start=period, heartbeat_at=now)
    db.add(EngineUsage(subject_id="a", status="settled", actual_usd=Decimal("1.25"), **common))
    db.add(EngineUsage(subject_id="b", status="running", reserved_usd=Decimal("0.5"), **common))
    db.add(EngineUsage(subject_id="c", status="settled", actual_usd=Decimal("9"),
                       **{**common, "period_start": period - timedelta(days=40)}))  # another period
    db.commit()
    return people


def _put(client, actor, target, value, headers=JWT):
    return client.put(f"/admin/users/{target.id}/remote-spend", headers={"x-test-user": actor.id, **headers},
                      json={"remote_spend_limit_usd": value})


def _get(client, actor, path, headers=JWT):
    return client.get(path, headers={"x-test-user": actor.id, **headers})


def test_admin_reads_a_users_spend_and_limit(spend, client):
    r = _get(client, spend.root, f"/admin/users/{spend.alice.id}/remote-spend")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["settled_usd"], body["reserved_usd"], body["committed_usd"]) == (1.25, 0.5, 1.75)
    assert body["override_usd"] is None
    assert body["features"] == [{"feature": "transcription", "route_limit_usd": 5.0, "limit_usd": 5.0,
                                 "limit_source": "route", "remaining_usd": 3.25}]
    assert body["period_start"] < body["period_end"]


def test_admin_sets_and_clears_the_override_and_each_change_is_audited(spend, client, db):
    r = _put(client, spend.root, spend.alice, 2)
    assert r.status_code == 200, r.text
    assert r.json()["override_usd"] == 2.0
    assert r.json()["features"][0] == {"feature": "transcription", "route_limit_usd": 5.0, "limit_usd": 2.0,
                                       "limit_source": "user", "remaining_usd": 0.25}
    r = _put(client, spend.root, spend.alice, 0)
    assert r.json()["features"][0]["limit_usd"] == 0.0 and r.json()["features"][0]["remaining_usd"] == 0.0
    r = _put(client, spend.root, spend.alice, None)
    assert r.json()["override_usd"] is None and r.json()["features"][0]["limit_source"] == "route"
    db.expire_all()
    assert db.get(User, spend.alice.id).remote_spend_limit_usd is None
    rows = (db.query(AdminAudit).filter_by(action="user.set_remote_spend_limit", target_type="user",
                                           target_id=spend.alice.id).order_by(AdminAudit.id).all())
    assert [(a.before, a.after, a.actor_user_id, a.auth_method) for a in rows] == [
        ({"remote_spend_limit_usd": None}, {"remote_spend_limit_usd": "2.000000"}, spend.root.id, "jwt"),
        ({"remote_spend_limit_usd": "2.000000"}, {"remote_spend_limit_usd": "0.000000"}, spend.root.id, "jwt"),
        ({"remote_spend_limit_usd": "0.000000"}, {"remote_spend_limit_usd": None}, spend.root.id, "jwt"),
    ]


def test_a_platform_admin_binding_may_set_it(spend, client):
    assert _put(client, spend.admin, spend.alice, 1).status_code == 200


@pytest.mark.parametrize("who", ["op", "aud", "alice"])
def test_non_admins_are_refused(spend, client, db, who):
    r = _put(client, getattr(spend, who), spend.alice, 100)
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "ADMIN_REQUIRED")
    r = _get(client, getattr(spend, who), f"/admin/users/{spend.alice.id}/remote-spend")
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "ADMIN_REQUIRED")
    db.expire_all()
    assert db.get(User, spend.alice.id).remote_spend_limit_usd is None
    assert db.query(AdminAudit).filter_by(action="user.set_remote_spend_limit").count() == 0


def test_an_api_key_cannot_change_it(spend, client):
    r = _put(client, spend.root, spend.alice, 1, headers=KEY)
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "LOGIN_SESSION_REQUIRED")


def test_unauthenticated_is_401(spend, client):
    assert client.put(f"/admin/users/{spend.alice.id}/remote-spend", json={}).status_code == 401
    assert client.get("/auth/me/remote-spend").status_code == 401


def test_a_negative_limit_is_refused_with_its_code(spend, client, db):
    r = _put(client, spend.root, spend.alice, -1)
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "INVALID_REMOTE_SPEND_LIMIT")
    assert db.query(AdminAudit).filter_by(action="user.set_remote_spend_limit").count() == 0


def test_the_refusal_speaks_the_request_language(spend, client):
    r = client.put(f"/admin/users/{spend.alice.id}/remote-spend", json={"remote_spend_limit_usd": -1},
                   headers={"x-test-user": spend.root.id, "accept-language": "pt-BR", **JWT})
    assert "teto de gasto remoto" in r.json()["detail"]["message"]


def test_unknown_user_is_404(spend, client):
    r = _put(client, spend.root, type("U", (), {"id": "nobody"}), 1)
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "USER_NOT_FOUND")
    r = _get(client, spend.root, "/admin/users/nobody/remote-spend")
    assert r.status_code == 404


def test_the_directory_shows_spend_and_override(spend, client, db):
    db.get(User, spend.alice.id).remote_spend_limit_usd = Decimal("3")
    db.commit()
    items = {i["username"]: i for i in _get(client, spend.root, "/admin/users").json()["items"]}
    assert (items["alice"]["remote_spend_usd"], items["alice"]["remote_spend_limit_usd"]) == (1.75, 3.0)
    assert (items["op"]["remote_spend_usd"], items["op"]["remote_spend_limit_usd"]) == (0.0, None)
    detail = _get(client, spend.root, f"/admin/users/{spend.alice.id}").json()
    assert detail["remote_spend"]["committed_usd"] == 1.75 and detail["remote_spend_limit_usd"] == 3.0


def test_a_user_reads_only_their_own_spend(spend, client):
    r = _get(client, spend.alice, "/auth/me/remote-spend", headers=KEY)  # an API key is fine: a read of oneself
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == spend.alice.id and r.json()["committed_usd"] == 1.75
    other = _get(client, spend.op, "/auth/me/remote-spend").json()
    assert other["user_id"] == spend.op.id and other["committed_usd"] == 0.0
    assert other["features"][0]["remaining_usd"] == 5.0


def test_a_body_without_the_field_clears_nothing(spend, client, db):
    db.get(User, spend.alice.id).remote_spend_limit_usd = Decimal("0")
    db.commit()
    r = client.put(f"/admin/users/{spend.alice.id}/remote-spend", json={"remote_spend_limt_usd": None},
                   headers={"x-test-user": spend.root.id, **JWT})
    assert r.status_code == 422
    db.expire_all()
    assert db.get(User, spend.alice.id).remote_spend_limit_usd == Decimal("0")
    assert db.query(AdminAudit).filter_by(action="user.set_remote_spend_limit").count() == 0


# --- items without a user ---------------------------------------------------------------


def test_an_item_without_a_user_has_no_per_user_cap(world, monkeypatch):
    """As before the override existed: even a route limit of 0 charges no one"""
    mode(monkeypatch, "enforce")
    fake = add_remote(world)
    world.set_route([fake], remote_allowed_for="all", user_period_limit_usd=Decimal("0"))
    item = world.add_item(user=None, remote_allowed=True, media=10)
    assert placed_on(world.tick())[item] == "fake_1"


# --- schema: boot upgrade and alembic f6d10027b8e4 -------------------------------------


def _old_users_table():
    import sqlalchemy as sa
    from sqlalchemy.pool import StaticPool

    engine = sa.create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id VARCHAR(36) PRIMARY KEY, email VARCHAR(255))"))
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('a', 'a@x.io')"))
    return engine


def _has_column(engine):
    import sqlalchemy as sa
    return "remote_spend_limit_usd" in {c["name"] for c in sa.inspect(engine).get_columns("users")}


def test_boot_upgrade_adds_the_column_to_an_old_users_table():
    import sqlalchemy as sa

    from shared.database import _add_missing_columns

    engine = _old_users_table()
    _add_missing_columns(engine)
    _add_missing_columns(engine)  # idempotent
    assert _has_column(engine)
    with engine.begin() as conn:
        assert conn.execute(sa.text("SELECT remote_spend_limit_usd FROM users")).scalar() is None
        conn.execute(sa.text("UPDATE users SET remote_spend_limit_usd = 2.5"))


def test_migration_round_trip_from_an_old_users_table():
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "f6d10027b8e4_users_remote_spend_limit.py"
    spec = importlib.util.spec_from_file_location("rev_remote_spend", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)

    def run(engine, fn):
        with engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                getattr(revision, fn)()

    engine = _old_users_table()
    run(engine, "upgrade")
    run(engine, "upgrade")  # idempotent
    assert _has_column(engine)
    run(engine, "downgrade")
    assert not _has_column(engine)
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT email FROM users")).scalar() == "a@x.io"
    run(engine, "downgrade")  # nothing left to drop
    run(engine, "upgrade")
    assert _has_column(engine)
