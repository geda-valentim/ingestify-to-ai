"""One-off repair of maintenance records written before the silent-pause fix.

Before it, every paid deploy/apply_profile/restart/start recorded a maintenance with
`cleanup_required=True` even without a warm override, claimed the pool's
`maintenance_operation_id` forever and kept its `reserved_usd` for the whole period.

    python -m shared.engine_control.repair --dry-run   # print the plan, write nothing
    python -m shared.engine_control.repair             # apply it (idempotent)

What it changes, SQL only (no provider call, no engine status or version change):
- `cleanup_required` on finished operations without a warm override (min 0, no warm_until);
- `maintenance_operation_id` pointing to a missing operation or to one whose override ended;
- `reserved_usd` of finished operations that hold no open override (kept in
  `handles.reservation_released`; `cost_confirmed` stays false).

Open warm overrides (min > 0 or warm_until, still `cleanup_required`) are left to the
watchdog, even when already expired: ending them needs a provider call. Operations in
`needs_attention` keep their reservation. `restore_autoscaler` lists the engines where the
old `expire_maintenance` sent max=0/scaledown_window=2 to the provider: run `apply_profile`
(or a deploy) on them to restore the decorator's autoscaler.
"""

import argparse
import json

from shared.engine_control import maintenance
from shared.engine_control.models import ControlResource, EngineOperation


def _stale_cleanup(op):
    m = (op.handles or {}).get("maintenance")
    return (
        op.state in maintenance.FINISHED
        and maintenance.is_open(m)
        and not maintenance.is_warm(m)
    )


def _open_override(op):
    m = (op.handles or {}).get("maintenance")
    return maintenance.is_open(m) and maintenance.is_warm(m)


def plan(db):
    ops = {op.id: op for op in db.query(EngineOperation)}
    cleanup = sorted(op.id for op in ops.values() if _stale_cleanup(op))
    pointers = []
    for r in db.query(ControlResource).filter(
        ControlResource.maintenance_operation_id.isnot(None)
    ):
        op = ops.get(r.maintenance_operation_id)
        if op is None or not (_open_override(op) or op.state not in maintenance.FINISHED):
            pointers.append({"resource": r.key, "operation_id": r.maintenance_operation_id})
    reservations = sorted(
        (
            {"operation_id": op.id, "engine_id": op.engine_id, "usd": str(op.reserved_usd)}
            for op in ops.values()
            if op.state in maintenance.FINISHED
            and op.reserved_usd
            and not op.cost_confirmed
            and not _open_override(op)
        ),
        key=lambda x: x["operation_id"],
    )
    # The last policy each engine applied; the old expire_maintenance stopped it (max=0)
    # when it left `stopped_at` without `ended_reason` on a min-0 maintenance.
    latest = {}
    for op in ops.values():
        if op.state == "succeeded" and (op.result or {}).get("policy") and op.finished_at:
            if op.engine_id not in latest or op.finished_at > latest[op.engine_id].finished_at:
                latest[op.engine_id] = op
    restore = sorted(
        engine_id
        for engine_id, op in latest.items()
        if ((op.handles or {}).get("maintenance") or {}).get("stopped_at")
        and not ((op.handles or {}).get("maintenance") or {}).get("ended_reason")
        and not maintenance.is_warm((op.handles or {}).get("maintenance"))
    )
    return {
        "clear_cleanup_required": cleanup,
        "clear_maintenance_owner": pointers,
        "release_reservation": reservations,
        "restore_autoscaler": restore,
    }


def apply(db):
    """Apply `plan(db)` in one transaction; returns the plan that was applied."""
    todo = plan(db)
    for op_id in todo["clear_cleanup_required"]:
        op = db.query(EngineOperation).filter_by(id=op_id).with_for_update().one()
        m = (op.handles or {}).get("maintenance") or {}
        op.handles = dict(
            op.handles or {},
            maintenance=dict(m, cleanup_required=False, repaired="no_warm_override"),
        )
    for item in todo["clear_maintenance_owner"]:
        r = db.query(ControlResource).filter_by(key=item["resource"]).with_for_update().one()
        if r.maintenance_operation_id == item["operation_id"]:
            r.maintenance_operation_id = None
    for item in todo["release_reservation"]:
        op = db.query(EngineOperation).filter_by(id=item["operation_id"]).with_for_update().one()
        maintenance.release_reservation(op, "repair")
    db.commit()
    return todo


def main(argv=None, session_factory=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    args = parser.parse_args(argv)
    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    with session_factory() as db:
        result = plan(db) if args.dry_run else apply(db)
    print(json.dumps(dict(result, dry_run=args.dry_run), indent=2, sort_keys=True))
    return result


if __name__ == "__main__":
    main()
