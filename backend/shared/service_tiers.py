"""
Per-request service tiers (spec 0025): `service_tier` = auto | standard | priority | flex.

The API resolves the tier once, at the door, and stores the *applied* tier on the
job (`jobs.service_tier`). Everything downstream (the first `dispatch.submit`, the
children a worker submits later, a page retry) reads that stored value and never
looks at ENGINE_SERVICE_TIERS_ENABLED again. That is why the local workers do not
need the flag (§4.8): with it off the API stores `standard`, so nothing else can
see another tier.

    resolve(requested, api_key=..., wait=..., allowed=...):
      not one of auto|standard|priority|flex  -> 422 SERVICE_TIER_INVALID (always)
      auto -> the API key's default_service_tier, else standard
      flag off -> applied = standard (CA3: CA6/CA7 never fire)
      flag on  -> priority without engines.service_tier.priority -> 403 SERVICE_TIER_NOT_ALLOWED
                  flex with wait=true                         -> 422 SERVICE_TIER_REQUIRES_ASYNC

The tier is never downgraded silently: a refused tier is an error, not `standard`.
The errors carry a code and a status only; each endpoint family wraps them in its
own envelope (`error_code` under /images/*, `detail.code` elsewhere).
"""

from dataclasses import dataclass
from typing import Callable, Optional, Union

from shared.config import get_settings

AUTO = "auto"
STANDARD = "standard"
PRIORITY = "priority"
FLEX = "flex"

# What a job, a backlog item or a ledger row can carry (never "auto")
TIERS = (PRIORITY, STANDARD, FLEX)
# What a client may send
REQUESTABLE = (AUTO,) + TIERS

# job_dispatches.priority per tier (§4.2): lower runs first; standard is today's 5
TIER_PRIORITY = {PRIORITY: 3, STANDARD: 5, FLEX: 7}

PRIORITY_PERMISSION = "engines.service_tier.priority"

INVALID = "SERVICE_TIER_INVALID"
NOT_ALLOWED = "SERVICE_TIER_NOT_ALLOWED"
REQUIRES_ASYNC = "SERVICE_TIER_REQUIRES_ASYNC"

# OpenAPI text of the request parameter (pt-BR, as the rest of the API docs)
DESCRIPTION = (
    "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da "
    "API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão "
    "`engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera "
    "(`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 "
    "`SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é "
    "processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em "
    "`service_tier`."
)
# Read-side text (job status, job list)
APPLIED_DESCRIPTION = "Nível de serviço aplicado ao job: `standard`, `priority` ou `flex` (`standard` nos jobs antigos)."


class ServiceTierError(Exception):
    """A refused tier: the endpoint turns it into its own error envelope"""

    def __init__(self, code: str, status_code: int):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class Resolution:
    requested: str  # what the client sent ("auto" when it sent nothing)
    applied: str  # what the job is processed as


def enabled() -> bool:
    return bool(get_settings().engine_service_tiers_enabled)


def normalize(value) -> Optional[str]:
    """
    The requested value as a string, or None when nothing was sent. A non-string
    (a route function called directly in tests gets FastAPI's `Form()` default
    object) counts as not sent, like `_checked_callback_url` does.
    """
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def validate_stored(value) -> Optional[str]:
    """
    An API key's `default_service_tier` as written by a client: None clears it,
    otherwise one of the concrete tiers. `auto` is not storable: it means "use the
    key's default", which would be circular.
    """
    if value is None:
        return None
    if not isinstance(value, str) or value.strip() not in TIERS:
        raise ServiceTierError(INVALID, 422)
    return value.strip()


Allowed = Union[bool, Callable[[], bool]]


def resolve(requested, *, api_key=None, wait: bool = False, allowed: Allowed = False) -> Resolution:
    """
    The tier of one request. `api_key` is the APIKey row of an API-key call
    (`request.state.api_key`), None for a session. `allowed` is the caller's
    `engines.service_tier.priority`, a bool or a callable evaluated only when the
    resolved tier is priority and the flag is on.
    """
    value = normalize(requested)
    requested_value = value or AUTO
    if requested_value not in REQUESTABLE:
        raise ServiceTierError(INVALID, 422)
    tier = requested_value
    if tier == AUTO:
        tier = getattr(api_key, "default_service_tier", None) or STANDARD
        if tier not in TIERS:  # a value written behind the API's back: never trust it
            tier = STANDARD
    if not enabled():
        return Resolution(requested_value, STANDARD)
    if tier == PRIORITY and not (allowed() if callable(allowed) else allowed):
        raise ServiceTierError(NOT_ALLOWED, 403)
    if tier == FLEX and wait is True:
        raise ServiceTierError(REQUIRES_ASYNC, 422)
    return Resolution(requested_value, tier)


def of(value) -> str:
    """A stored tier as it reads: NULL (jobs from before spec 0025) and anything unknown are standard"""
    return value if value in TIERS else STANDARD


def priority_of(tier) -> int:
    """job_dispatches.priority of a stored tier (3/5/7)"""
    return TIER_PRIORITY[of(tier)]


def requeue_priority_of(tier) -> int:
    """
    job_dispatches.priority of an item handed back to the backlog (CA8b): its tier's
    priority minus 1 (2/4/6). It goes ahead of its own tier, never of a faster one.
    Read from the row's own tier, never from the flag: with the flag off every row is
    standard and comes back with 4, ahead of every 5 - the order the old 0 gave.
    """
    return priority_of(tier) - 1


# Faster first (CA8, CA10): rank 0 is the fastest tier
RANK = {PRIORITY: 0, STANDARD: 1, FLEX: 2}


def rank_of(tier) -> int:
    return RANK[of(tier)]


def can_request_priority(db, principal) -> bool:
    """
    `engines.service_tier.priority`, honouring IAM_MODE (off: admins only). `principal`
    is a user or a Principal: a request passes its Principal, which carries the key's scope.
    """
    if principal is None:
        return False
    from shared.iam.decide import can
    return can(db, principal, PRIORITY_PERMISSION)
