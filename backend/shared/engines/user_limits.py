"""
Per-user ceiling of remote (paid) engine spend.

    effective limit = users.remote_spend_limit_usd   when set (every feature of the user)
                      else the route's user_period_limit_usd
                      (None: no per-user ceiling on that route)

0 means the user never runs remote: the dispatcher treats the remote engines as
ineligible for that user's items (refusal `user_cap`), so the local steps take them,
or `on_no_engine` decides. The override only lowers or raises the money ceiling: it
never grants remote use (`remote_allowed_for` and `engines.remote.use` still decide
who may go remote) and applies to admins and the bootstrap user too (spec 0014 CA10).

The period is the budget period of the engine (period_anchor_day, period_tz; monthly),
not a fixed calendar month: the dispatcher compares the user's settled + reserved
ledger rows whose `period_start` is the placing engine's current period (budget.py).
With anchor day 1 that is the calendar month in the engine's time zone.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from shared import service_tiers
from shared.engines import budget
from shared.models import AdminAudit, Engine, FeatureRoute, User

ZERO = Decimal("0")


def _dec(value) -> Optional[Decimal]:
    return None if value is None else Decimal(str(value))


def _money(value) -> Optional[float]:
    return None if value is None else float(value)


def read_override(db: Session, user_id: str) -> Optional[Decimal]:
    """The user's override (one primary-key read of one column), None when unset or no such user"""
    row = db.query(User.remote_spend_limit_usd).filter(User.id == user_id).first()
    return _dec(row[0]) if row is not None else None


def effective_limit(override, route_limit) -> Optional[Decimal]:
    """override when set, else the route's limit; None means no per-user ceiling"""
    if override is not None:
        return _dec(override)
    return _dec(route_limit)


def blocks_remote(limit: Optional[Decimal]) -> bool:
    """A limit of 0 keeps the user off remote engines whatever the estimate (a 0-estimate item too)"""
    return limit is not None and limit <= ZERO


def over_limit(limit: Optional[Decimal], committed: Decimal, estimate: Decimal) -> bool:
    if limit is None:
        return False
    return blocks_remote(limit) or committed + estimate > limit


# --- the view: GET /admin/users/{id}/remote-spend and GET /auth/me/remote-spend ----------


def _remote_engines(db: Session) -> List[Engine]:
    return [e for e in db.query(Engine) if not budget.is_local(e)]


def current_period(db: Session, now: datetime) -> Tuple[date, datetime]:
    """
    (period_start, period_end as naive UTC) of the spend shown to people. It is the
    period of the remote engines: the active one first, then by slug. Engines whose
    anchor day or time zone differ keep separate periods (the dispatcher compares the
    one of the engine it places on); the view shows the first one. Without any remote
    engine: the calendar month in UTC.
    """
    engines = sorted(_remote_engines(db), key=lambda e: (e.status != "active", e.slug or ""))
    if engines:
        engine = engines[0]
        return budget.period_start(engine, now), budget.period_end(engine, now)
    start = date(now.year, now.month, 1)
    nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, datetime(nxt.year, nxt.month, nxt.day)


def _route_limits(db: Session) -> List[Tuple[str, Optional[Decimal]]]:
    """(feature, user_period_limit_usd) of every active route with at least one remote engine"""
    remote_ids = {e.id for e in _remote_engines(db)}
    rows = []
    for route in db.query(FeatureRoute).filter(FeatureRoute.state == "active").order_by(FeatureRoute.feature):
        ids = {i for step in (route.steps or []) for i in (step.get("engine_ids") or [])}
        if ids & remote_ids:
            rows.append((route.feature, _dec(route.user_period_limit_usd)))
    return rows


def view(db: Session, user: User, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The user's spend in the current period, the override and the effective limit of each remote route"""
    now = now or datetime.utcnow()
    start, end = current_period(db, now)
    settled = budget.user_settled(db, user.id, start)
    reserved = budget.user_reserved(db, user.id, start)
    committed = settled + reserved
    weighted = budget.user_committed_weighted(db, user.id, start)
    # remaining_usd is what still fits under the limit, so it subtracts what the
    # dispatcher compares with it: the weighted total with service tiers on (CA11)
    against_limit = weighted if service_tiers.enabled() else committed
    override = _dec(user.remote_spend_limit_usd)
    features = []
    for feature, route_limit in _route_limits(db):
        limit = effective_limit(override, route_limit)
        features.append({
            "feature": feature,
            "route_limit_usd": _money(route_limit),
            "limit_usd": _money(limit),
            "limit_source": "user" if override is not None else ("route" if route_limit is not None else "none"),
            "remaining_usd": _money(max(ZERO, limit - against_limit)) if limit is not None else None,
        })
    return {
        "user_id": user.id,
        "override_usd": _money(override),
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "settled_usd": float(settled),
        "reserved_usd": float(reserved),
        "committed_usd": float(committed),
        # What the dispatcher compares with the limit while service tiers are on (spec 0025 CA11)
        "committed_weighted_usd": float(weighted),
        "features": features,
    }


def period_spend(db: Session, user_ids: Optional[List[str]], now: Optional[datetime] = None
                 ) -> Tuple[date, Dict[str, Decimal]]:
    """
    settled + reserved per user in the current period, one GROUP BY whatever the
    number of users (the directory list). `user_ids=None`: every user.
    """
    from sqlalchemy import case, func

    from shared.models import EngineUsage

    start, _end = current_period(db, now or datetime.utcnow())
    amount = case(
        (EngineUsage.status == "settled", func.coalesce(EngineUsage.actual_usd, 0)),
        (EngineUsage.status.in_(budget.IN_FLIGHT), func.coalesce(EngineUsage.reserved_usd, 0)),
        else_=0,
    )
    q = db.query(EngineUsage.user_id, func.sum(amount)).filter(
        EngineUsage.period_start == start, EngineUsage.user_id.isnot(None))
    if user_ids is not None:
        q = q.filter(EngineUsage.user_id.in_(list(user_ids)))
    return start, {uid: Decimal(str(total or 0)) for uid, total in q.group_by(EngineUsage.user_id)}


# --- the write ------------------------------------------------------------------------


def _audit_value(value: Optional[Decimal]) -> Optional[str]:
    """The column's own scale (6 places), so before and after compare as written"""
    return None if value is None else str(value.quantize(Decimal("0.000001")))


def set_override(db: Session, user: User, value, *, actor_user_id: Optional[str], auth_method: str,
                 ip: Optional[str] = None) -> User:
    """Set (a value >= 0) or clear (None) the user's override; audited, committed by the caller"""
    new = _dec(value)
    if new is not None and new < ZERO:
        raise ValueError("remote_spend_limit_usd must be >= 0")
    old = _dec(user.remote_spend_limit_usd)
    user.remote_spend_limit_usd = new
    db.add(AdminAudit(actor_user_id=actor_user_id, auth_method=auth_method, ip=ip,
                      action="user.set_remote_spend_limit", target_type="user", target_id=str(user.id),
                      before={"remote_spend_limit_usd": _audit_value(old)},
                      after={"remote_spend_limit_usd": _audit_value(new)}))
    return user
