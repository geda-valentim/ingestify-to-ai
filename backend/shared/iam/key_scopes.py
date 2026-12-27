"""
API key scopes (spec 0028): a closed catalog that narrows what a key can do.

A key acts as its owner (0014 §2). With a scope, it holds the owner's permissions
*and* the scope's, never one the owner lacks. A null scope narrows nothing; a value
outside the catalog permits nothing.

Which routes a scoped key may call is decided apart (api/iam_deps/key_scope.py):
several routes the key must not reach share a permission it holds.
"""

from dataclasses import dataclass
from typing import Dict, FrozenSet, Iterable, Optional

TRANSCRIPTION = "transcription"


@dataclass(frozen=True)
class KeyScope:
    name: str
    permissions: FrozenSet[str]


# `transcription`: `jobs.read` covers transcription jobs only (shared/transcription_jobs.py)
SCOPES: Dict[str, KeyScope] = {
    TRANSCRIPTION: KeyScope(TRANSCRIPTION, frozenset({"audio.transcribe", "jobs.read"})),
}

_NOTHING = KeyScope("", frozenset())


def permits(scope: Optional[str], permission: str) -> bool:
    """Whether a key with `scope` may hold `permission` at all (the owner must hold it too)"""
    return scope is None or permission in SCOPES.get(scope, _NOTHING).permissions


def narrow(scope: Optional[str], permissions: Iterable[str]) -> FrozenSet[str]:
    """The permissions a key with `scope` keeps, out of its owner's"""
    return frozenset(p for p in permissions if permits(scope, p))
