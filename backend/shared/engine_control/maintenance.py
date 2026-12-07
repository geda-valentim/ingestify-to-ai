"""Paid warm overrides ("maintenance") and the reservations that cover them.

An operation's `handles.maintenance` records a paid warm override: a policy that keeps
containers alive (`min_replicas > 0`) or that must be undone at a deadline (`warm_until`).
While `cleanup_required` is true the override is open: the watchdog owns its expiry, the
credentials cannot be rotated and the operation keeps its budget reservation.

`ControlResource.maintenance_operation_id` names the one operation whose open override
governs that pool now. Any later policy that replaces the override in the provider ends it
here (`end_overrides`), so the watchdog never restores an old policy over a newer one.

Releasing a reservation is not a cost confirmation: `cost_confirmed` and `actual_usd` are
only written from provider evidence. The provider's report (`provider_reported_usd`) still
bounds the period's spend through `budget.spent`.
"""

from datetime import datetime

from shared.engine_control.models import ControlResource, EngineOperation

# Terminal states whose effect is known. `needs_attention` is terminal but uncertain.
FINISHED = ("succeeded", "failed", "cancelled")
WATCHDOG = "watchdog"


def executor_settled(op) -> bool:
    """No executor of `op` can still change the provider after this moment.

    True when the operation finished (only its own executor writes a terminal state, after
    its last provider call), or when its executor recorded `executor_exited`. An expired
    lease is NOT enough: losing the heartbeat neither stops the executor nor an SDK call it
    already made (`runner.Context._renew` only sets `lost`), so a delayed request could
    still re-apply the paid minimum. `request_recovery` uses the same rule
    (`EXECUTOR_NOT_NEUTRALIZED`). A `needs_attention` operation is uncertain about its OWN
    effect, but once its executor exited nothing applies a new one (a recovery only
    observes), so a provider call made now is the last word on the pool.
    """
    if op.state in FINISHED:
        return True
    if op.state == "queued":
        return False
    return bool((op.handles or {}).get("executor_exited"))


def is_warm(maintenance) -> bool:
    """A paid warm override: a minimum pool or a warm deadline."""
    m = maintenance or {}
    return bool(m) and (bool(m.get("min_replicas")) or bool(m.get("warm_until")))


def is_open(maintenance) -> bool:
    return bool((maintenance or {}).get("cleanup_required"))


def holds_override(op) -> bool:
    return is_open((op.handles or {}).get("maintenance"))


def release_reservation(op, reason) -> bool:
    """Stop counting `op.reserved_usd` in the budget, keeping the amount in handles."""
    if op.cost_confirmed or not op.reserved_usd:
        return False
    op.handles = dict(
        op.handles or {},
        reservation_released={
            "usd": str(op.reserved_usd),
            "reason": reason,
            "at": datetime.utcnow().isoformat(),
        },
    )
    op.reserved_usd = 0
    return True


def end_maintenance(op, reason, **extra) -> bool:
    """Close the open override recorded on `op`; release its reservation when finished."""
    m = (op.handles or {}).get("maintenance")
    changed = False
    if is_open(m):
        op.handles = dict(
            op.handles or {},
            maintenance=dict(
                m,
                cleanup_required=False,
                stopped_at=datetime.utcnow().isoformat(),
                ended_reason=reason,
                **extra,
            ),
        )
        changed = True
    if op.state in FINISHED:
        changed = release_reservation(op, reason) or changed
    return changed


def operation_feature(db, op) -> str:
    """The feature whose pool `op` scaled (its plan's); transcription for older plans."""
    from shared.engine_control.models import OperationPlan

    plan = db.get(OperationPlan, op.plan_id)
    return ((plan.body if plan is not None else None) or {}).get("feature") or "transcription"


def end_overrides(db, engine_id, *, keep=None, reason, superseded_by=None, feature=None, keys=None):
    """A newer policy replaced every older override of this pool in the provider.

    Clears their `cleanup_required`, points the pool's resources at `keep` (the new warm
    owner, or nobody) and releases the reservations of finished operations. Call it only
    after the newer policy was applied (or, for a warm owner, durably claimed).

    One engine may run one pool per feature (a Modal app each: Whisper, vision). `feature`
    and `keys` scope the call to that pool: overrides of operations on another feature and
    resources outside `keys` are left alone, because the newer policy never reached them.
    Without them the whole engine is treated as one pool.
    """
    extra = {"superseded_by": superseded_by} if superseded_by else {}
    for op in (
        db.query(EngineOperation)
        .filter(EngineOperation.engine_id == engine_id, EngineOperation.id != keep)
        .with_for_update()
    ):
        if holds_override(op) and (feature is None or operation_feature(db, op) == feature):
            end_maintenance(op, reason, **extra)
    resources = (
        db.query(ControlResource)
        .filter_by(owner_engine_id=engine_id)
        .filter(ControlResource.maintenance_operation_id.isnot(None))
    )
    if keys is not None:
        resources = resources.filter(ControlResource.key.in_(list(keys)))
    for r in resources.with_for_update():
        if r.maintenance_operation_id != keep:
            r.maintenance_operation_id = None


def live_lock(db, resource):
    """True while an operation that may still publish holds this pool (queued or leased)."""
    if not resource.operation_id:
        return False
    op = db.get(EngineOperation, resource.operation_id)
    if op is None or op.state not in ("queued", "running", "reconciling"):
        return False
    # Leases run on the wall clock, whatever `now` a caller evaluates deadlines at.
    return op.state == "queued" or bool(op.lease_until and op.lease_until > datetime.utcnow())


def audit(db, engine_id, action, before, after):
    """An automatic change by the watchdog. `cli` is the enum value system actors use."""
    from shared.models import AdminAudit

    db.add(
        AdminAudit(
            actor_user_id=None,
            auth_method="cli",
            action=action,
            target_type="engine",
            target_id=engine_id,
            before=before,
            after=dict(after, actor=WATCHDOG),
        )
    )
