"""
Metrics of a colab engine (spec 0026, PR3), from the ledger and the session record:
what `scripts/engines.py colab-status` prints and the admin engine view shows.

    session   the live record (state, age, items) - engines:colab:{id}:session
    period    sessions (idle_tail rows) and their billed seconds, the seconds spent in
              blocks, the items settled by outcome, US$ of the items and of the idle
              tails, utilization (block seconds / billed seconds), and the CU the
              manager attributed from `colab usage` (config["colab_usage"])

One grouped read of the items and one read of the period's idle_tail rows (one per
session); nothing per item.
"""

import time
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from shared.engines import budget, colab
from shared.models import Engine, EngineUsage


def _dec(value) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal("0")


def period_stats(db: Session, engine: Engine, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.utcnow()
    start = budget.period_start(engine, now)
    items: Dict[str, Any] = {}
    items_usd = Decimal("0")
    for outcome, count, usd in (db.query(EngineUsage.outcome, func.count(EngineUsage.id),
                                         func.sum(EngineUsage.actual_usd))
                                .filter(EngineUsage.engine_id == engine.id, EngineUsage.period_start == start,
                                        EngineUsage.kind == "job", EngineUsage.status == "settled")
                                .group_by(EngineUsage.outcome)):
        items[outcome or "unknown"] = int(count or 0)
        items_usd += _dec(usd)
    sessions = billed = blocks = 0.0
    idle_usd = Decimal("0")
    for units, usd in (db.query(EngineUsage.units, EngineUsage.actual_usd)
                       .filter(EngineUsage.engine_id == engine.id, EngineUsage.period_start == start,
                               EngineUsage.kind == "idle_tail")):
        units = units or {}
        sessions += 1
        billed += float(units.get("session_seconds") or 0)
        blocks += float(units.get("block_seconds") or 0)
        idle_usd += _dec(usd)
    tracked = (engine.config or {}).get("colab_usage") or {}
    reported_cu = tracked.get("consumed_cu") if tracked.get("period") == start.isoformat() else None
    return {
        "period_start": start.isoformat(),
        "sessions": int(sessions),
        "session_seconds": round(billed, 1),
        "block_seconds": round(blocks, 1),
        "utilization": round(blocks / billed, 3) if billed else None,
        "items": items,
        "items_usd": str(items_usd),
        "idle_tail_usd": str(idle_usd),
        "spent_usd": str(items_usd + idle_usd),
        "limit_usd": str(engine.limit_usd) if engine.limit_usd is not None else None,
        "reported_cu": reported_cu,
        "reported_usd": str(engine.provider_reported_usd) if engine.provider_reported_period == start else None,
        "balance_cu": tracked.get("last_balance"),
        "cu_per_hour": str(colab.cu_per_hour(engine.config)),
        "usage_read_at": tracked.get("last_at"),
    }


def session_view(record: Optional[Dict[str, Any]], now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The live session record as the admin sees it (no secret is ever in it)"""
    if not record:
        return None
    now = now or time.time()
    return {"name": record.get("name"), "state": record.get("state"), "warm": colab.warm(record, now),
            "started_at": record.get("started_at"), "items": record.get("items"),
            "heartbeat_age_seconds": round(now - float(record.get("heartbeat") or now), 1)}


def view(db: Session, engine: Engine, redis=None, now: Optional[datetime] = None) -> Dict[str, Any]:
    if redis is None:
        try:
            from shared.redis_client import get_redis_client
            redis = get_redis_client().client
        except Exception:
            redis = None
    record = colab.read_session(redis, engine.id) if redis is not None else None
    return {"session": session_view(record), "period": period_stats(db, engine, now),
            "settings": colab.settings(engine.config).model_dump(mode="json")}
