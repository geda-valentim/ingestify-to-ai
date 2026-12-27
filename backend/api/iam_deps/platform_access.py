"""Declarations without an owned resource: platform/IAM permissions, engines, the session."""

import logging
from dataclasses import dataclass
from typing import Optional, Tuple

from fastapi import Depends, Request

from api.admin_errors import refusal
from api.iam_deps.declaration import (
    Declaration,
    _declare,
    _flush_audit,
    _mode,
    _shadow,
    is_login_session,
    request_decider,
    request_principal,
)
from api.iam_deps.key_scope import caller
from shared.iam import catalog
from shared.iam.decide import PLATFORM, Decider, Principal, legacy_allows
from shared.models import User

# The package name, not the module's: it is printed in every log line.
logger = logging.getLogger("api.iam_deps")

# The 403s are catalog codes rendered per request (P-13): ADMIN_REQUIRED, the same
# refusal as `admin_routes.require_admin`, and LOGIN_SESSION_REQUIRED.


# ============================================
# require(permission)
# ============================================

def _check_require_permission(permission: str) -> catalog.Permission:
    if catalog.is_engine_permission(permission):
        raise ValueError(f"{permission} is a 0009 engine permission: declare engine_access()")
    perm = catalog.permission(permission)  # KeyError outside the closed catalog
    if perm.level == catalog.OWNER and not perm.self_service:
        raise ValueError(f"{permission} needs a resource: use authorized() or visible()")
    return perm


def require(permission: str, *, session: bool = False):
    """
    A platform/IAM permission (decided on PLATFORM), or a self-service data
    permission such as `documents.convert`. `session=True` additionally demands a
    login session, as `require_admin_session` does; the permission is checked
    first, so a non-admin still gets the permission 403.

    Returns the current user, like `require_admin`.
    """
    perm = _check_require_permission(permission)

    # Plain `def`, like `require_admin`: the bindings query and the audit commit
    # are blocking DB I/O, so FastAPI runs it in the threadpool.
    def dependency(
        request: Request,
        user: User = Depends(caller),
        decider: Decider = Depends(request_decider),
    ) -> User:
        principal = request_principal(request, user)
        mode = _mode()
        db = decider.db

        if mode == "enforce":
            decision = decider.decide(principal, permission, PLATFORM)
            allowed, status = decision.allow, decision.status
        else:
            allowed = legacy_allows(db, principal, permission, PLATFORM, decider=decider)
            status = 200 if allowed else 403
            if mode == "shadow":
                _shadow(request, principal, permission, allowed, lambda: decider.decide(principal, permission, PLATFORM))
            if allowed and principal.bootstrap and perm.mutation and perm.level != catalog.OWNER:
                # CA8 does not depend on the mode (same as `decide.can`), nor on the
                # shadow evaluation succeeding. Deduplicated per request.
                decider._audit_bootstrap(principal, permission)

        if not allowed:
            if perm.level == catalog.OWNER:
                # Only an absent/inactive principal is refused a self-service permission.
                raise refusal(status if status in (401, 403) else 403, "USER_INACTIVE")
            logger.warning(f"[IAM] {permission} denied for user {user.id}")
            raise refusal(403, "ADMIN_REQUIRED")

        if session and not is_login_session(request):
            raise refusal(403, "LOGIN_SESSION_REQUIRED")

        _flush_audit(db)
        return user

    suffix = "_session" if session else ""
    return _declare(dependency, Declaration("require", permission, session=session), f"require[{permission}]{suffix}")


# ============================================
# engine_access() — 0009 routes
# ============================================

def engine_access(note: str = "0009"):
    """
    Marks a 0009 engine/profile/access route in the inventory (0014 §2, §4.7).

    It refuses a scoped API key (spec 0028) and decides nothing else: those routes
    stay under `access_session` / `require_admin_session` and `shared.access.policy.authorize`, unchanged. The
    coverage test checks that a marked route still has one of those guards.
    """

    async def dependency(_user: User = Depends(caller)) -> None:
        return None

    return _declare(dependency, Declaration("engine_access", note), f"engine_access[{note}]")


# ============================================
# binding_admin() — /admin/iam/bindings (0018 §4.5)
# ============================================

@dataclass(frozen=True)
class BindingAdmin:
    """Who reached the unified bindings API, and through which family's authority."""

    user: User
    principal: Principal
    platform: bool
    engines: bool


def binding_admin(*, write: bool):
    """
    The one declaration of `/admin/iam/bindings*` (kind `iam_or_engine_access`):
    an active user holding the administration of **some** family —

    - `platform`: `iam.bindings.manage` (writes) / `iam.bindings.read` (list), as
      IAM_MODE decides it (`decide.can`: bootstrap only outside `enforce`);
    - `engines`: bootstrap or `access.grants.manage` (0009), while
      `engine_access_enabled`.

    Writes also need a login session (JWT; an API key is a 403), checked after
    the permission, as `require(..., session=True)` does. The engines family
    needs one on reads too (0009's `access_session`): an API key is admitted
    only on platform authority and lists platform rows only. Refusals keep the
    plain-string `detail` of `require`. The handler then decides per family (the
    role on a grant, the target binding on a revoke, each row on a list):
    passing here never lets one family's authority act on the other.
    """
    permission = "iam.bindings.manage" if write else "iam.bindings.read"
    _check_require_permission(permission)

    def dependency(
        request: Request,
        user: User = Depends(caller),
        decider: Decider = Depends(request_decider),
    ) -> BindingAdmin:
        from shared.iam import bindings

        principal = request_principal(request, user)
        db = decider.db
        # `can` honours IAM_MODE, reports a shadow divergence and audits a
        # bootstrap mutation in every mode (CA8), like `require`.
        platform = bindings.platform_authority(db, principal, permission, decider)
        # Commit that audit row now: the engines check below autoflushes it out
        # of `db.new`, where `_flush_audit` looks for it.
        _flush_audit(db)
        engines = bindings.engines_authority(db, principal)
        if not (platform or engines):
            logger.warning(f"[IAM] {permission} / access.grants.manage denied for user {user.id}")
            raise refusal(403, "ADMIN_REQUIRED")
        session = is_login_session(request)
        if write and not session:
            raise refusal(403, "LOGIN_SESSION_REQUIRED")
        # The engines administration opens to a login session only, reads
        # included, as 0009's `access_session` did (CA8/CA13): an API key is
        # admitted on platform authority alone and never sees an engines row.
        engines = engines and session
        if not (platform or engines):
            logger.warning(f"[IAM] access.grants.manage needs a login session for user {user.id}")
            raise refusal(403, "ADMIN_REQUIRED")
        return BindingAdmin(user, principal, platform, engines)

    suffix = "_session" if write else ""
    return _declare(
        dependency,
        Declaration("iam_or_engine_access", permission, session=write),
        f"binding_admin[{permission}]{suffix}",
    )


# ============================================
# authenticated() — "sessão" (0014 §4.9)
# ============================================

def authenticated():
    """
    Any active user, for routes that only describe the caller to themselves
    (`/auth/me`, `/iam/permissions`, `/iam/check`). It reads no one else's data
    and grants nothing, so there is no permission to decide. Returns the user.
    """

    async def dependency(user: User = Depends(caller)) -> User:
        return user

    return _declare(dependency, Declaration("authenticated"), "authenticated")


@dataclass(frozen=True)
class PlatformView:
    """What the caller holds at platform level right now, as IAM_MODE answers it."""

    bootstrap: bool
    roles: Tuple[str, ...]
    permissions: frozenset


def platform_view(decider: Decider, principal: Principal, mode: Optional[str] = None) -> PlatformView:
    """
    The platform permissions and roles that *count* under the current mode.

    - `enforce`: bootstrap or the active bindings (`Decider.platform_permissions`).
    - `off` / `shadow`: the legacy rule answers, so only bootstrap holds platform
      power and bindings are inert: reported roles are empty, never misleading.

    Never audits: describing a permission is not exercising it (CA8 audits uses).
    """
    mode = mode or _mode()
    if principal is None or not principal.active or principal.key_scope is not None:
        # No scope holds a platform permission (spec 0028): `owner=all` stays closed.
        return PlatformView(False, (), frozenset())
    if mode == "enforce":
        return PlatformView(
            principal.bootstrap,
            tuple(decider.platform_roles(principal)),
            decider.platform_permissions(principal),
        )
    held = catalog.ROLES[catalog.BOOTSTRAP_ROLE].permissions if principal.bootstrap else frozenset()
    return PlatformView(principal.bootstrap, (), held)
