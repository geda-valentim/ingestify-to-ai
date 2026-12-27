"""
What a scoped API key may call (spec 0028), checked by every declaration.

The check runs before the IAM_MODE branch: under `off` and `shadow` the legacy rule
answers, and it knows nothing about scopes. It also runs before the route looks for
its resource, so the 403 is the same whether or not the id exists.
"""

import logging
from typing import Dict, FrozenSet, Optional

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from api.admin_errors import refusal
from api.iam_deps import api_key_limits
from shared import transcription_jobs
from shared.auth import get_current_active_user
from shared.iam import key_scopes
from shared.models import Job, User

# The package name, not the module's: it is printed in every log line.
logger = logging.getLogger("api.iam_deps")

# "METHOD path", one by one: a new route is refused until it is listed here, even
# when the scope holds the permission it declares.
ROUTES: Dict[str, FrozenSet[str]] = {
    key_scopes.TRANSCRIPTION: frozenset({
        "POST /transcribe",
        "POST /transcribe/url",
        "GET /jobs/{job_id}",
        "GET /jobs/{job_id}/result",
        "GET /jobs/{job_id}/transcript/partial",
        "GET /jobs",
        "GET /tags",
        "GET /api-keys/current",
    }),
}


def request_key_scope(request: Request) -> Optional[str]:
    """The scope of the request's API key; None for a session or a key without one."""
    return getattr(getattr(request, "state", None), "api_key_scope", None)


def scope_denied() -> HTTPException:
    return refusal(403, "API_KEY_SCOPE_DENIED")


async def caller(request: Request, user: User = Depends(get_current_active_user)) -> User:
    """
    The authenticated user, once their key's scope allows this route. Every
    declaration takes its user from here, never from `get_current_active_user`.
    """
    scope = request_key_scope(request)
    if scope is not None:
        path = getattr(request.scope.get("route"), "path", None)
        route = f"{request.method} {path}"
        if route not in ROUTES.get(scope, frozenset()):
            key_id = getattr(request.state.api_key, "id", None)  # which one to revoke, if it leaked
            logger.warning(f"[IAM] {route} denied by its scope to API key {key_id} of user {user.id}")
            raise scope_denied()
        await run_in_threadpool(api_key_limits.count, request.state.api_key.id, route)
    return user


def readable_job(db: Session, job: Optional[Job]) -> bool:
    """
    Whether a scoped key may read a job its owner may read: transcriptions only.
    `job` is the row that authorized the request (the MAIN job of a child); None is
    a job known only to Redis, whose kind nothing proves.
    """
    return job is not None and transcription_jobs.is_transcription_row(db, job)


def readable_jobs_clause(db: Session):
    """The same rule for a listing. 403 when this database cannot tell the jobs apart."""
    if not transcription_jobs.marker_available(db):
        raise scope_denied()
    return transcription_jobs.transcription_jobs_clause()
