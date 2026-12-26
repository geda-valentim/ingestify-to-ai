"""What a route declares, and the request context every declaration decides with."""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from api import deps
from api.iam_deps.key_scope import request_key_scope
from shared.config import get_settings
from shared.database import get_db
from shared.iam.decide import Decider, Decision, Principal, principal_for_user, report_divergence
from shared.models import AdminAudit, User

# The package name, not the module's: it is printed in every log line.
logger = logging.getLogger("api.iam_deps")


# ============================================
# Declarations (read by the coverage test)
# ============================================

@dataclass(frozen=True)
class Declaration:
    kind: str  # require | authorized | visible | engine_access | iam_or_engine_access | authenticated
    permission: Optional[str] = None
    model: Optional[type] = None
    session: bool = False


def declaration_of(call: Any) -> Optional[Declaration]:
    """The authorization a dependency callable declares, if any."""
    return getattr(call, "__iam__", None)


def _declare(fn: Callable, decl: Declaration, name: str) -> Callable:
    fn.__iam__ = decl
    fn.__name__ = fn.__qualname__ = name
    return fn


# ============================================
# Per-request context
# ============================================

def request_decider(request: Request, db: Session = Depends(get_db)) -> Decider:
    """One `Decider` per request, shared by every IAM dependency of that request."""
    decider = getattr(request.state, "iam_decider", None)
    if decider is None or decider.db is not db:
        decider = Decider(
            db,
            # Through `api.deps`, so the Redis fallbacks stay patchable in one place.
            job_access=lambda s, job_id, user_id: deps.job_access(s, job_id, user_id),
            audit_ip=request.client.host if request.client else None,
        )
        request.state.iam_decider = decider
    return decider


def request_principal(request: Request, user: User) -> Principal:
    """The authenticated user; an API key acts as its owner (0014 §2), within its scope (0028)."""
    state = getattr(request, "state", None)
    credential = "api_key" if getattr(state, "api_key", None) is not None else "session"
    return principal_for_user(user, credential=credential, key_scope=request_key_scope(request))


def _route_label(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None) or request.url.path
    return f"{request.method} {path}"


def is_login_session(request: Request) -> bool:
    """The rule of `require_admin_session`: a Bearer JWT and no X-API-Key."""
    return not request.headers.get("x-api-key") and request.headers.get(
        "authorization", ""
    ).lower().startswith("bearer ")


def _mode() -> str:
    return get_settings().iam_mode


def _shadow(request: Request, principal: Principal, permission: str, legacy: bool, evaluate: Callable[[], Decision]) -> None:
    """
    Shadow: evaluate the new decision *after* the legacy one and compare. The legacy
    answer never depends on the new path: if it raises (e.g. `iam_bindings` missing
    on a host where the migration has not run), it is logged and ignored.
    """
    route = _route_label(request)
    try:
        new = evaluate()
    except Exception:
        logger.exception(f"iam_shadow_error route={route} permission={permission}")
        return
    if legacy != new.allow:
        report_divergence(permission, principal, legacy=legacy, iam=new.allow, route=route)


def _flush_audit(db: Session) -> None:
    """
    CA8: a bootstrap mutation leaves an AdminAudit row. Written before the handler
    runs, so the use is recorded even if the handler then fails.
    """
    if any(isinstance(obj, AdminAudit) for obj in db.new):
        db.commit()
