"""Independent of the runner: expires paid overrides even when no jobs exist.

The work list is the pools that have a maintenance owner (`maintenance_operation_id`),
plus older operations that still hold a reservation and an open override nobody owns.
A pass that changes nothing writes nothing: no engine version bump, no audit row.
"""

import time
from datetime import datetime
from shared.database import SessionLocal
from shared.engine_control.models import EngineOperation, ControlResource
from shared.engine_control import registry, maintenance
from shared.engine_control.contracts import utc_deadline
from shared.models import Engine
from shared.engines.redact import install_log_redaction


def _live_lock(db, resource):
    """True while an operation that may still publish holds this pool (queued or leased)."""
    if not resource.operation_id:
        return False
    op = db.get(EngineOperation, resource.operation_id)
    if op is None or op.state not in ("queued", "running", "reconciling"):
        return False
    # Leases run on the wall clock, whatever `now` a caller evaluates deadlines at.
    return op.state == "queued" or bool(op.lease_until and op.lease_until > datetime.utcnow())


def _budget_exhausted(db, engine, now):
    if engine.limit_usd is None:
        return False
    from shared.engines import budget

    room = budget.headroom(
        db, engine, budget.period_start(engine, now), include_reserved=False
    )
    return room is None or room <= 0


def _release_orphans(session_factory, owned):
    """Open overrides nobody owns were replaced by a newer policy: never undo it."""
    with session_factory() as db:
        ids = [
            op.id
            for op in db.query(EngineOperation).filter(EngineOperation.reserved_usd > 0)
            if op.id not in owned and maintenance.holds_override(op)
        ]
    for op_id in ids:
        with session_factory() as db:
            op = db.query(EngineOperation).filter_by(id=op_id).with_for_update().one()
            claimed = (
                db.query(ControlResource)
                .filter_by(maintenance_operation_id=op_id)
                .with_for_update()
                .first()
            )
            if claimed is None and maintenance.end_maintenance(op, "superseded"):
                db.commit()


def round_(session_factory=SessionLocal, now=None):
    from shared.redis_client import get_redis_client

    get_redis_client().client.set("engine-control:watchdog", str(time.time()), ex=30)
    now = now or datetime.utcnow()
    with session_factory() as db:
        owners = sorted(
            {
                r.maintenance_operation_id
                for r in db.query(ControlResource).filter(
                    ControlResource.maintenance_operation_id.isnot(None)
                )
            }
        )
    _release_orphans(session_factory, set(owners))
    for op_id in owners:
        with session_factory() as db:
            # Lock order of finish/end_overrides: the operation, then its resources.
            op = db.query(EngineOperation).filter_by(id=op_id).with_for_update().first()
            m = (op.handles or {}).get("maintenance") if op else None
            if not maintenance.is_open(m):
                # The override already ended (or never existed): drop the stale pointer.
                for r in (
                    db.query(ControlResource)
                    .filter_by(maintenance_operation_id=op_id)
                    .with_for_update()
                ):
                    r.maintenance_operation_id = None
                if op is not None:
                    maintenance.end_maintenance(op, "ended")
                db.commit()
                continue
            if m.get("stopped_at") and not maintenance.executor_settled(op):
                # Stopped while an executor could still act. Re-checked (stop or restore
                # re-sent and confirmed) once it settles: finished, or its executor
                # recorded `executor_exited`. An expired lease does not count: a request
                # the executor already sent may still land after our stop.
                continue
            engine = db.get(Engine, op.engine_id)
            busy = any(
                _live_lock(db, r)
                for r in db.query(ControlResource).filter_by(maintenance_operation_id=op_id)
            )
            until = m.get("warm_until")
            # No warm_until: a profile minimum without a deadline. Only the budget ends it.
            expired = bool(until) and utc_deadline(until) <= now
            if _budget_exhausted(db, engine, now):
                reason = "budget"  # Money first, even while an operation is publishing.
            elif expired and not busy:
                reason = "expired"
            else:
                continue
            db.expunge(engine)
        # Cleanup does not claim the operator's execution lease or repeat a deploy.
        driver = registry.create(engine.adapter_type)
        try:
            driver.expire_maintenance(engine, op_id, session_factory, reason=reason)
        except Exception:
            # The existing catalog code for "the paid override's end is unconfirmed" (stop
            # or restore alike); the reason stays in the maintenance record when it ends.
            code = "BUDGET_STOP_UNCONFIRMED"
            with session_factory() as db:
                op = (
                    db.query(EngineOperation)
                    .filter_by(id=op_id)
                    .with_for_update()
                    .one()
                )
                op.error = {
                    "code": code,
                    "message": "Override pago não confirmado; exposição preservada.",
                }
                db.commit()


def loop():
    install_log_redaction()
    while True:
        try:
            round_()
        except Exception:
            pass  # Remains visible as stale watchdog health; no log of credentials.
        time.sleep(5)


if __name__ == "__main__":
    loop()
