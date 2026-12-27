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
from typing import Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from shared.models import APIKey

logger = logging.getLogger(__name__)

PREFIX = "scoped:"
SCOPE = APIKey.__table__.c.scope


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
