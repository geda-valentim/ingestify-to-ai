"""
FastAPI dependencies that declare and decide authorization (spec 0014 §4.1, §4.5).

Every HTTP/WS route declares **exactly one** of these (CA1, enforced by
`tests/test_iam_route_coverage.py`):

    require("platform.stats.read")            platform/IAM permission, or a
    require("p", session=True)                 self-service data permission
                                               ("create in my own space")
    authorized(Job, "jobs.read")               loads the resource named by the path
                                               and decides on it; returns what the
                                               legacy `get_owned_*` returned
    visible(Job, "jobs.read")                  a `Scope` whose `.predicate` the
                                               listing applies to its query
    engine_access()                            refuses a scoped key; a 0009 route, still
                                               decided by `access_session` /
                                               `require_admin_session` and
                                               `shared.access.policy`
    binding_admin(write=...)                   `/admin/iam/bindings*` only (0018
                                               §4.5): the authority of either
                                               role family; the handler decides
                                               per family
    authenticated()                            any active user, about themselves
                                               only (`/auth/me`, `/iam/*`): the
                                               "sessão" of 0014 §4.9

## IAM_MODE (0014 §4.11)

- `off`     — exactly the legacy rule (`is_effective_admin`, `api.deps` owner
              checks); bindings are inert.
- `shadow`  — `require` and `authorized` evaluate both; the **legacy** decision
              answers and a divergence logs `iam_shadow_divergence`. `visible`
              has no shadow: its predicate *is* the legacy filter (§4.5, §5).
- `enforce` — `shared.iam.decide` answers.

The mode is read per request, so tests (and an operator) can switch it without
re-importing the routes.

Every declaration takes its user from `key_scope.caller`, which refuses a scoped API
key outside its routes (spec 0028) before the mode is looked at.

Decisions share one `Decider` per request (`request.state`), so bindings are
read at most once per request and never cached across requests (0013 §4 rule 8).
"""

from api.iam_deps.declaration import (
    Declaration,
    declaration_of,
    is_login_session,
    request_decider,
    request_principal,
)
from api.iam_deps.owned_resources import Scope, authorized, owned_page, visible
from api.iam_deps.platform_access import (
    BindingAdmin,
    PlatformView,
    authenticated,
    binding_admin,
    engine_access,
    platform_view,
    require,
)

__all__ = [
    "BindingAdmin",
    "Declaration",
    "PlatformView",
    "Scope",
    "authenticated",
    "authorized",
    "binding_admin",
    "declaration_of",
    "engine_access",
    "is_login_session",
    "owned_page",
    "platform_view",
    "request_decider",
    "request_principal",
    "require",
    "visible",
]
