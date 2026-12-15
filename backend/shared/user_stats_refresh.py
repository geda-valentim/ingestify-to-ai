"""
State of a forced refresh of one user's statistics ("Forçar atualização" on the
admin user page): POST /admin/users/{user_id}/stats/refresh enqueues
workers.user_stats_tasks.refresh_user, GET .../refresh and GET .../stats read it.

Redis key `user:{user_id}:stats:refresh`, JSON {state, requested_at, started_at,
task_id, error_code}. Written with SET NX, so a second click while one is queued or
running enqueues nothing (dedup). TTL REFRESH_TTL while queued/running (a lost task
frees the button after it), FAILED_TTL once failed; deleted on success. Absent
means idle. What must last (computed_at) lives in the database, never here.
"""

import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

KEY = "user:{user_id}:stats:refresh"
REFRESH_TTL = 900
FAILED_TTL = 300
TASK = "workers.user_stats_tasks.refresh_user"
TASK_EXPIRES = 600
STATES = ("idle", "queued", "running", "failed")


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


def view(value: Optional[Dict[str, Any]], computed_at: Optional[str]) -> Dict[str, Any]:
    """The public StatsRefreshState of a stored value (None: idle)"""
    value = value or {}
    return {"state": value.get("state", "idle"), "requested_at": value.get("requested_at"),
            "started_at": value.get("started_at"), "error_code": value.get("error_code"),
            "computed_at": computed_at}


def request(redis, user_id: str, send: Callable[[], Any]) -> Tuple[Dict[str, Any], bool]:
    """
    Enqueue one refresh unless one is already queued or running: (stored value,
    already_queued). `send()` publishes the task and returns its result (with .id);
    when it raises, the key is removed and the error propagates (503 for the caller).
    A failed refresh can be requested again at once.
    """
    value = {"state": "queued", "requested_at": _now(), "started_at": None, "task_id": None, "error_code": None}
    current = read(redis, user_id)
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
        result = send()
    except BaseException:
        redis.delete(_key(user_id))
        raise
    task_id = getattr(result, "id", None)
    if task_id:
        value["task_id"] = task_id
        redis.set(_key(user_id), json.dumps(value), xx=True, keepttl=True)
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
