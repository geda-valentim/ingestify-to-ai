"""
State of a forced refresh of one user's statistics ("Forçar atualização" on the
admin user page): POST /admin/users/{user_id}/stats/refresh enqueues
workers.user_stats_tasks.refresh_user, GET .../refresh and GET .../stats read it.

Redis key `user:{user_id}:stats:refresh`, JSON {state, requested_at, started_at,
task_id, error_code}. Written once with SET NX, task id included (generated before
the task is published, so nothing rewrites the key after the worker may have
started): a second click while one is queued or running enqueues nothing (dedup).
TTL REFRESH_TTL while queued/running, FAILED_TTL once failed; deleted on success.
Absent means idle. What must last (computed_at) lives in the database, never here.

A task that will never report is shown as failed (STATS_REFRESH_TIMEOUT) and can be
asked again (`effective`): still queued QUEUE_GRACE after its message expired
(TASK_EXPIRES after it was published; a Celery retry keeps that absolute expiry, so
it covers the wait for the beat too), when the worker drops it without running it;
or still running QUEUE_GRACE past the task's hard time limit (worker killed).
"""

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

KEY = "user:{user_id}:stats:refresh"
REFRESH_TTL = 900
FAILED_TTL = 300
TASK = "workers.user_stats_tasks.refresh_user"
TASK_EXPIRES = 600
TASK_TIME_LIMIT = 330  # hard time limit of workers.user_stats_tasks.refresh_user
QUEUE_GRACE = 60  # between publishing and requested_at, popping and mark_running, a kill and its TTL
STATES = ("idle", "queued", "running", "failed")
TIMEOUT_CODE = "STATS_REFRESH_TIMEOUT"


def _key(user_id: str) -> str:
    return KEY.format(user_id=user_id)


def _now() -> str:
    return datetime.utcnow().isoformat()


def read(redis, user_id: str) -> Optional[Dict[str, Any]]:
    raw = redis.get(_key(user_id))
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (ValueError, AttributeError):
        return None
    return value if isinstance(value, dict) and value.get("state") in STATES else None


def _since(instant: Optional[str], now: datetime) -> Optional[float]:
    try:
        return (now - datetime.fromisoformat(instant)).total_seconds() if instant else None
    except (TypeError, ValueError):
        return None


def effective(value: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """
    The stored value as it really stands: a queued refresh whose message has expired,
    or a running one past its hard time limit, never reports again, so it is failed
    (STATS_REFRESH_TIMEOUT) instead of holding the button until the key's TTL.
    """
    if not value or value.get("state") not in ("queued", "running"):
        return value
    now = now or datetime.utcnow()
    if value["state"] == "queued":
        age = _since(value.get("requested_at"), now)
        dead = age is not None and age > TASK_EXPIRES + QUEUE_GRACE
    else:
        age = _since(value.get("started_at"), now)
        dead = age is not None and age > TASK_TIME_LIMIT + QUEUE_GRACE
    return {**value, "state": "failed", "error_code": TIMEOUT_CODE} if dead else value


def view(value: Optional[Dict[str, Any]], computed_at: Optional[str]) -> Dict[str, Any]:
    """The public StatsRefreshState of a stored value (None: idle)"""
    value = effective(value) or {}
    return {"state": value.get("state", "idle"), "requested_at": value.get("requested_at"),
            "started_at": value.get("started_at"), "error_code": value.get("error_code"),
            "computed_at": computed_at}


def request(redis, user_id: str, send: Callable[[str], Any]) -> Tuple[Dict[str, Any], bool]:
    """
    Enqueue one refresh unless one is already queued or running: (stored value,
    already_queued). `send(task_id)` publishes the task under that id; when it raises,
    the key is removed and the error propagates (503 for the caller). A failed
    refresh, or one that will never report (`effective`), can be requested again at once.
    """
    task_id = uuid.uuid4().hex
    value = {"state": "queued", "requested_at": _now(), "started_at": None, "task_id": task_id, "error_code": None}
    current = effective(read(redis, user_id))
    if current is not None and current.get("state") == "failed":
        redis.delete(_key(user_id))
    if not redis.set(_key(user_id), json.dumps(value), nx=True, ex=REFRESH_TTL):
        current = read(redis, user_id)
        if current is not None:
            return current, True
        # expired between the two calls: try once more
        if not redis.set(_key(user_id), json.dumps(value), nx=True, ex=REFRESH_TTL):
            return read(redis, user_id) or value, True
    try:
        send(task_id)
    except BaseException:
        redis.delete(_key(user_id))
        raise
    # The key is never written again here: the worker may already have marked it running or failed
    return value, False


def _update(redis, user_id: str, ttl: int, **fields) -> None:
    value = read(redis, user_id) or {"requested_at": None, "task_id": None}
    value.update(fields)
    redis.set(_key(user_id), json.dumps(value), ex=ttl)


def mark_running(redis, user_id: str) -> None:
    _update(redis, user_id, REFRESH_TTL, state="running", started_at=_now(), error_code=None)


def mark_queued(redis, user_id: str) -> None:
    """Waiting for another writer of the same user (the beat or the backfill) to finish"""
    _update(redis, user_id, REFRESH_TTL, state="queued")


def mark_failed(redis, user_id: str, code: str) -> None:
    _update(redis, user_id, FAILED_TTL, state="failed", error_code=code)


def clear(redis, user_id: str) -> None:
    redis.delete(_key(user_id))
