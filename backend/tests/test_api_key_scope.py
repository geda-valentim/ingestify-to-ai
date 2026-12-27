"""
Authenticating API keys now that some have a scope (spec 0028): how a scoped key is
stored, what refuses it, and that any other key works as before, with or without the
column. Runs on SQLite and InnoDB, as test_key_scope.py.
"""

import hashlib
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import OperationalError

from shared import auth, database
from shared.models import APIKey
from tests.test_key_scope import OWNER, PLAIN, SCOPED, engine, world  # noqa: F401  (fixtures)
from tests.test_transcription_marker import _migrate


REVISION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "f7a60028c8e2_api_key_scope.py"


def change(world, headers, **columns):  # noqa: F811
    digest = auth.hash_api_key(headers["X-API-Key"])
    with world.engine.begin() as conn:
        for name, value in columns.items():
            conn.execute(text(f"UPDATE api_keys SET {name} = :v WHERE key_hash IN (:h, :s)"),
                         {"v": value, "h": digest, "s": f"scoped:{digest}"})


def drop_the_column(world):  # noqa: F811
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE api_keys DROP COLUMN scope"))


def status(world, headers):  # noqa: F811
    return world.get("/jobs", headers).status_code


def test_the_code_from_before_scopes_refuses_the_key(world):  # noqa: F811
    def authenticate_as_before(db, api_key):  # frozen copy; do not update it with shared/auth.py
        key_hash = hashlib.sha256(api_key.encode()).hexdigest()
        api_key_obj = db.query(APIKey).filter(
            APIKey.key_hash == key_hash,
            APIKey.is_active == True  # noqa: E712
        ).first()
        if not api_key_obj:
            return None
        if api_key_obj.expires_at and api_key_obj.expires_at < datetime.utcnow():
            return None
        return api_key_obj.user

    with world.Session() as db:
        assert authenticate_as_before(db, SCOPED["X-API-Key"]) is None
        assert authenticate_as_before(db, PLAIN["X-API-Key"]).id == OWNER
    assert status(world, SCOPED) == 200


def test_a_scoped_hash_without_a_scope_is_refused(world):  # noqa: F811
    change(world, SCOPED, scope=None)
    assert status(world, SCOPED) == 401
    with world.Session() as db:
        assert {k.last_used_at for k in db.query(APIKey)} == {None}


@pytest.mark.parametrize("active", [True, False])
def test_a_secret_stored_in_both_forms_is_never_a_full_key(world, active):  # noqa: F811
    change(world, SCOPED, is_active=active)
    with world.Session() as db:
        db.add(APIKey(user_id=OWNER, name="by hand", key_hash=auth.hash_api_key(SCOPED["X-API-Key"])))
        db.commit()
    assert world.get("/auth/me").status_code == (403 if active else 401)


def test_a_plain_hash_is_a_key_without_a_scope_whatever_the_column_says(world):  # noqa: F811
    change(world, PLAIN, scope="transcription")
    assert world.get("/jobs", PLAIN).json()["total"] == 6


@pytest.mark.parametrize("headers", [SCOPED, PLAIN], ids=["scoped", "plain"])
@pytest.mark.parametrize("columns,expected", [
    ({"expires_at": datetime.utcnow() - timedelta(minutes=1)}, 401),
    ({"expires_at": datetime.utcnow() + timedelta(days=1)}, 200),
    ({"is_active": False}, 401),
], ids=["expired", "not yet", "inactive"])
def test_an_expired_or_inactive_key_is_refused(world, headers, columns, expected):  # noqa: F811
    change(world, headers, **columns)
    assert status(world, headers) == expected


def test_expires_in_days_becomes_the_date_the_key_stops_working(world):  # noqa: F811
    created = world.request("POST", "/api-keys/", headers=PLAIN, json={"name": "n", "expires_in_days": 2}).json()
    with world.Session() as db:
        key = db.get(APIKey, created["id"])
        assert timedelta(days=1, hours=23) < key.expires_at - datetime.utcnow() <= timedelta(days=2)
        assert not key.key_hash.startswith("scoped:")
        new = {"X-API-Key": created["api_key"]}
        assert status(world, new) == 200
        key.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    assert status(world, new) == 401


def test_without_the_column_only_the_scoped_key_is_refused(world):  # noqa: F811
    drop_the_column(world)
    assert (status(world, SCOPED), status(world, PLAIN)) == (401, 200)
    # Keys are still listed and created
    assert len(world.get("/api-keys/", PLAIN).json()) == 2
    assert world.request("POST", "/api-keys/", headers=PLAIN, json={"name": "n"}).status_code == 201


def test_a_key_without_a_scope_never_names_the_column(world):  # noqa: F811
    statements = []
    event.listen(world.engine, "before_cursor_execute", lambda c, cur, statement, *a: statements.append(statement))
    assert status(world, PLAIN) == 200
    assert statements and not any("scope" in s for s in statements)
    assert status(world, SCOPED) == 200
    assert any("api_keys.scope" in s for s in statements)


def test_a_scope_that_cannot_be_read_refuses_the_key(world, monkeypatch):  # noqa: F811
    """Any failure of that read, not only a missing column: it must never become a full key"""
    asked = []

    @event.listens_for(world.engine, "before_cursor_execute")
    def _fail(_conn, _cursor, statement, *_args):
        if "api_keys.scope" in statement:
            asked.append(statement)
            raise OperationalError(statement, {}, Exception("server has gone away"))

    assert (status(world, SCOPED), status(world, PLAIN)) == (401, 200)
    assert len(asked) == 1


@pytest.mark.parametrize("how", ["boot", "alembic"])
def test_the_column_is_added_and_every_key_stays_as_it_was(world, how):  # noqa: F811
    drop_the_column(world)
    for _ in range(2):  # and running it again changes nothing
        if how == "boot":
            database._add_missing_columns(world.engine)
        else:
            _migrate(world.engine, "upgrade", REVISION)
    [column] = [c for c in inspect(world.engine).get_columns("api_keys") if c["name"] == "scope"]
    assert column["nullable"] and "VARCHAR(32)" in str(column["type"]).upper()
    assert (status(world, SCOPED), status(world, PLAIN)) == (401, 200)  # NULL: refused until written
    if how == "alembic":
        _migrate(world.engine, "downgrade", REVISION)
        assert "scope" not in {c["name"] for c in inspect(world.engine).get_columns("api_keys")}
