"""
Money an engine may still commit, from the ledger (spec 0003, section 4.7).

    admits <=> max(ledger, provider_reported) + reserved + estimate <= limit - min_remaining
               and spend_cap of the step: settled + reserved in the window + estimate <= usd
               and (remote engine and the user's limit set => the user's settled + reserved + estimate
                    <= their limit; any remote_allowed_for, bootstrap included: spec 0014 CA10)

The user's limit is `users.remote_spend_limit_usd` when set (every feature), else the
route's `user_period_limit_usd` (shared.engines.user_limits). 0 means never remote.

The local engine costs nothing, so only capacity limits it. Values are Decimal;
every sum is read under the engine's row lock by the caller.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlalchemy.orm import Session

from shared.models import Engine, EngineUsage

ZERO = Decimal("0")
IN_FLIGHT = ("reserved", "spawning", "running")


def is_local(engine: Engine) -> bool:
    return engine.adapter_type == "local"


def period_start(engine: Engine, now: datetime) -> date:
    """First day of the engine's budget period containing `now` (UTC naive), in its own time zone"""
    try:
        tz = ZoneInfo(engine.period_tz or "UTC")
    except Exception:
        tz = ZoneInfo("UTC")
    local = now.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    anchor = min(max(int(engine.period_anchor_day or 1), 1), 28)
    if local.day >= anchor:
        return date(local.year, local.month, anchor)
    previous = date(local.year, local.month, 1) - timedelta(days=1)
    return date(previous.year, previous.month, anchor)


def next_period_start(engine: Engine, start: date) -> date:
    """The first day of the period after the one starting at `start`"""
    month = start.month % 12 + 1
    return date(start.year + (1 if month == 1 else 0), month, start.day)


def period_end(engine: Engine, now: datetime) -> datetime:
    """When the engine's current period ends: midnight of the next anchor day in its zone, as naive UTC"""
    try:
        tz = ZoneInfo(engine.period_tz or "UTC")
    except Exception:
        tz = ZoneInfo("UTC")
    nxt = next_period_start(engine, period_start(engine, now))
    local_midnight = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz)
    return local_midnight.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def _dec(value) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def settled(db: Session, engine_id: str, period: date) -> Decimal:
    total = _dec(db.query(func.sum(EngineUsage.actual_usd)).filter(
        EngineUsage.engine_id == engine_id, EngineUsage.period_start == period,
        EngineUsage.status == "settled").scalar())
    from shared.config import get_settings
    if get_settings().engine_control_enabled:
        from shared.engine_control.models import EngineOperation
        total += _dec(db.query(func.sum(EngineOperation.actual_usd)).filter(
            EngineOperation.engine_id == engine_id, EngineOperation.period_start == period,
            EngineOperation.cost_confirmed.is_(True)).scalar())
    return total


def reserved(db: Session, engine_id: str, period: date) -> Decimal:
    total = _dec(db.query(func.sum(EngineUsage.reserved_usd)).filter(
        EngineUsage.engine_id == engine_id, EngineUsage.period_start == period,
        EngineUsage.status.in_(IN_FLIGHT)).scalar())
    from shared.config import get_settings
    if get_settings().engine_control_enabled:
        from shared.engine_control.models import EngineOperation
        total += _dec(db.query(func.sum(EngineOperation.reserved_usd)).filter(
            EngineOperation.engine_id == engine_id, EngineOperation.period_start == period,
            EngineOperation.cost_confirmed.is_(False)).scalar())
    return total


def spent(db: Session, engine: Engine, period: date) -> Decimal:
    """What counts as already spent: the larger of our ledger and what the provider reports"""
    ledger = settled(db, engine.id, period)
    reported = _dec(engine.provider_reported_usd) if engine.provider_reported_period == period else ZERO
    return max(ledger, reported)


def headroom(db: Session, engine: Engine, period: date, *, include_reserved: bool = True) -> Optional[Decimal]:
    """limit - min_remaining - spent [- reserved]; None for a remote engine without a limit (never admits)"""
    if engine.limit_usd is None:
        return None
    room = _dec(engine.limit_usd) - _dec(engine.min_remaining_usd) - spent(db, engine, period)
    if include_reserved:
        room -= reserved(db, engine.id, period)
    return room


def admits(db: Session, engine: Engine, estimate: Decimal, period: date) -> bool:
    if is_local(engine):
        return True
    room = headroom(db, engine, period)
    return room is not None and estimate <= room


def could_ever_admit(db: Session, engine: Engine, estimate: Decimal, period: date) -> bool:
    """Would fit once the engine's in-flight work settled (the skip rule, R7)"""
    if is_local(engine):
        return True
    room = headroom(db, engine, period, include_reserved=False)
    return room is not None and estimate <= room


def window_start(window: str, engine: Engine, now: datetime) -> datetime:
    if window == "day":
        return datetime(now.year, now.month, now.day)
    start = period_start(engine, now)
    return datetime(start.year, start.month, start.day)


def committed_in_window(db: Session, engine: Engine, feature: str, since: datetime, *,
                        include_reserved: bool = True) -> Decimal:
    """settled [+ reserved] of this engine and feature since a moment"""
    total = _dec(db.query(func.sum(EngineUsage.actual_usd)).filter(
        EngineUsage.engine_id == engine.id, EngineUsage.feature == feature,
        EngineUsage.status == "settled", EngineUsage.created_at >= since).scalar())
    if include_reserved:
        total += _dec(db.query(func.sum(EngineUsage.reserved_usd)).filter(
            EngineUsage.engine_id == engine.id, EngineUsage.feature == feature,
            EngineUsage.status.in_(IN_FLIGHT), EngineUsage.created_at >= since).scalar())
    return total


def spend_cap_ok(db: Session, engine: Engine, feature: str, cap: Optional[dict], estimate: Decimal,
                 now: datetime, *, include_reserved: bool = True) -> bool:
    """A step's spend_cap counts reservations too (R10); without them it is the skip rule's "once settled" view"""
    if not cap or is_local(engine):
        return True
    since = window_start(cap["window"], engine, now)
    committed = committed_in_window(db, engine, feature, since, include_reserved=include_reserved)
    return committed + estimate <= _dec(cap["usd"])


def user_settled(db: Session, user_id: str, period: date) -> Decimal:
    """What the user's remote work already cost in the period: settled ledger rows of every engine and feature"""
    return _dec(db.query(func.sum(EngineUsage.actual_usd)).filter(
        EngineUsage.user_id == user_id, EngineUsage.period_start == period, EngineUsage.status == "settled").scalar())


def user_reserved(db: Session, user_id: str, period: date) -> Decimal:
    """The user's reservations still in flight in the period"""
    return _dec(db.query(func.sum(EngineUsage.reserved_usd)).filter(
        EngineUsage.user_id == user_id, EngineUsage.period_start == period,
        EngineUsage.status.in_(IN_FLIGHT)).scalar())


def user_committed(db: Session, user_id: str, period: date) -> Decimal:
    """settled + reserved: the figure the dispatcher compares with the user's limit"""
    return user_settled(db, user_id, period) + user_reserved(db, user_id, period)


def user_committed_weighted(db: Session, user_id: str, period: date, *, include_reserved: bool = True) -> Decimal:
    """
    The user's spend as it weighs on their remote cap (spec 0025 CA11): each ledger
    row's settled `actual_usd` [and in-flight `reserved_usd`] times the `cap_weight`
    its tier had at reservation. Only the dispatcher's user_cap check (with service
    tiers on) reads it; every figure shown in dollars (user_settled, user_reserved,
    user_committed, the spend view) stays unweighted.

    Summed per weight and multiplied here in Decimal: a product in SQL is a float on
    SQLite and could flip a comparison right at the limit. Few distinct weights exist
    (1 to 10), so the grouped reads stay small. `include_reserved=False` is the skip
    rule's "once its in-flight work settled" view (R7), as user_settled is today.
    """
    total = ZERO
    for weight, amount in (db.query(EngineUsage.cap_weight, func.sum(EngineUsage.actual_usd))
                           .filter(EngineUsage.user_id == user_id, EngineUsage.period_start == period,
                                   EngineUsage.status == "settled")
                           .group_by(EngineUsage.cap_weight)):
        total += _dec(amount) * _weight(weight)
    if include_reserved:
        for weight, amount in (db.query(EngineUsage.cap_weight, func.sum(EngineUsage.reserved_usd))
                               .filter(EngineUsage.user_id == user_id, EngineUsage.period_start == period,
                                       EngineUsage.status.in_(IN_FLIGHT))
                               .group_by(EngineUsage.cap_weight)):
            total += _dec(amount) * _weight(weight)
    return total


def _weight(value) -> Decimal:
    """A stored cap_weight; NULL (impossible with the column's default, but never trusted) weighs 1"""
    return Decimal("1") if value is None else Decimal(str(value))
