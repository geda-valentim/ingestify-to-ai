"""
The scope of an API key, as stored (spec 0028).

A key with a scope is stored under `scoped:<sha256>`, never under the plain hash. Code
from before scopes looks for the plain hash, so it refuses the key instead of taking it
for one that can do everything its owner can.

`api_keys.scope` is not mapped on APIKey: the API may run before the column exists, and
a mapped column would then break every key. Only a `scoped:` row reads it.

The value is returned as stored. Whether it names a known scope is decided where it is
used (shared/iam/key_scopes.py), and an unknown one permits nothing.
"""

import logging
from typing import Dict, Iterable, Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from shared.models import APIKey

logger = logging.getLogger(__name__)

PREFIX = "scoped:"
UNREADABLE = "unknown"  # permits nothing, and such a key is refused
SCOPE = APIKey.__table__.c.scope


def write(db, key: APIKey, scope: str) -> None:
    """Give a key just added to the session its scope, in the same transaction (no commit)"""
    db.flush()
    db.execute(update(APIKey.__table__).where(APIKey.__table__.c.id == key.id).values(scope=scope))


def available(db) -> bool:
    """Whether the column can be read: without it no scoped key can be created"""
    try:
        db.execute(select(SCOPE).limit(0))
        return True
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error(f"Could not read api_keys.scope: {getattr(exc, 'orig', None) or exc}")
        return False


def scopes_of(db, keys: Iterable[APIKey]) -> Dict[str, str]:
    """
    {key id: scope} of the scoped keys among `keys`; the others are not in it. A scope
    that is null or cannot be read is UNREADABLE, never absent: absent means a full key.
    """
    ids = [key.id for key in keys if key.key_hash.startswith(PREFIX)]
    if not ids:
        return {}
    found = {}
    if available(db):
        found = dict(db.execute(select(APIKey.id, SCOPE).where(APIKey.id.in_(ids))).all())
    return {key_id: found.get(key_id) or UNREADABLE for key_id in ids}


def scoped_hash(key_hash: str) -> str:
    return f"{PREFIX}{key_hash}"


def stored_scope(db, key: APIKey) -> Tuple[bool, Optional[str]]:
    """
    (the key is usable, its scope). A plain hash has no scope. A `scoped:` one whose
    scope is NULL, or cannot be read, is not usable: it must never pass for a full key.
    """
    if not key.key_hash.startswith(PREFIX):
        return True, None
    key_id = key.id
    try:
        scope = db.execute(select(SCOPE).where(APIKey.id == key_id)).scalar()
    except SQLAlchemyError as exc:  # the column does not exist yet, or any other failure
        db.rollback()
        logger.error(f"Could not read api_keys.scope, API key {key_id} refused: {getattr(exc, 'orig', None) or exc}")
        return False, None
    if scope is None:
        logger.warning(f"API key {key_id} refused: it is stored as scoped and has no scope")
    return scope is not None, scope
