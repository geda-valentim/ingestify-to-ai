"""
Tasks of the per-user statistics rollup (shared/user_stats_rollup.py).

    rollup_dirty   shared beat, every 30 min (crontab minutes 7 and 37): the days that
                   may have changed, every user, one round at a time (stats:rollup:lock)
    reconcile      shared beat, daily 07:17 UTC (04:17 in São Paulo): marks the last
                   USER_STATS_RECONCILE_DAYS days and every open day for the next round
    refresh_user   POST /admin/users/{user_id}/stats/refresh ("Forçar atualização")

They run on USER_STATS_QUEUE (empty: the default queue, as workers.monitoring.*).
celery_app imports this module unconditionally: an unregistered task name under
acks_late + reject_on_worker_lost would be redelivered forever.
"""

import logging

from celery.exceptions import SoftTimeLimitExceeded

from shared.config import get_settings
from shared.database import SessionLocal
from shared.redis_client import get_redis_client
from shared import user_stats_refresh, user_stats_rollup as rollup
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)

ROLLUP_TIME_LIMIT = 960
REFRESH_TIME_LIMIT = user_stats_refresh.TASK_TIME_LIMIT  # the API reads it to spot a killed task
RECONCILE_TIME_LIMIT = 300


def _redis():
    return get_redis_client().client


@celery_app.task(name="workers.user_stats_tasks.rollup_dirty", time_limit=ROLLUP_TIME_LIMIT,
                 soft_time_limit=ROLLUP_TIME_LIMIT - 60)
def rollup_dirty():
    settings = get_settings()
    if not settings.user_stats_enabled:
        return {"ran": False, "reason": "disabled"}
    try:
        result = rollup.run_round(SessionLocal, _redis(), budget_seconds=settings.user_stats_run_budget_seconds)
    except Exception as e:
        if rollup.table_missing(e):
            logger.warning("[USER_STATS] rollup tables missing: run scripts/migrate_user_stats.py")
            return {"ran": False, "reason": "tables missing"}
        raise
    if not result.ran:
        logger.info(f"[USER_STATS] round skipped: {result.reason}")
    else:
        logger.info(f"[USER_STATS] run ok users={result.users} user_days={result.user_days} rows={result.rows} "
                    f"skipped={len(result.skipped)} failed={len(result.failed)} deferred={result.deferred} "
                    f"s={result.seconds}")
    return {"ran": result.ran, "users": result.users, "user_days": result.user_days, "rows": result.rows,
            "skipped": len(result.skipped), "failed": len(result.failed), "seconds": result.seconds}


@celery_app.task(name="workers.user_stats_tasks.reconcile", time_limit=RECONCILE_TIME_LIMIT,
                 soft_time_limit=RECONCILE_TIME_LIMIT - 30)
def reconcile():
    settings = get_settings()
    if not settings.user_stats_enabled:
        return 0
    try:
        with SessionLocal() as db:
            marked = rollup.mark_reconcile(db, now=rollup.utcnow(), days=settings.user_stats_reconcile_days)
            db.commit()
    except Exception as e:
        if rollup.table_missing(e):
            logger.warning("[USER_STATS] rollup tables missing: run scripts/migrate_user_stats.py")
            return 0
        raise
    logger.info(f"[USER_STATS] reconcile marked {marked} user-days")
    return marked


@celery_app.task(bind=True, name="workers.user_stats_tasks.refresh_user", time_limit=REFRESH_TIME_LIMIT,
                 soft_time_limit=REFRESH_TIME_LIMIT - 30, max_retries=60)
def refresh_user(self, user_id: str):
    redis = _redis()
    try:
        user_stats_refresh.mark_running(redis, user_id)
        result = rollup.refresh_user(SessionLocal, redis, user_id)
    except SoftTimeLimitExceeded:
        user_stats_refresh.mark_failed(redis, user_id, user_stats_refresh.TIMEOUT_CODE)
        logger.warning(f"[USER_STATS] refresh of user {user_id} timed out")
        return {"ok": False, "error_code": "STATS_REFRESH_TIMEOUT"}
    except Exception as e:
        user_stats_refresh.mark_failed(redis, user_id, "STATS_REFRESH_FAILED")
        logger.warning(f"[USER_STATS] refresh of user {user_id} failed: {type(e).__name__}: {e}")
        return {"ok": False, "error_code": "STATS_REFRESH_FAILED"}
    if result is None:
        # The beat or the backfill is writing this user: wait for it, still queued
        if self.request.retries >= self.max_retries:
            user_stats_refresh.mark_failed(redis, user_id, user_stats_refresh.TIMEOUT_CODE)
            return {"ok": False, "error_code": "STATS_REFRESH_TIMEOUT"}
        user_stats_refresh.mark_queued(redis, user_id)
        raise self.retry(countdown=5)
    user_stats_refresh.clear(redis, user_id)
    logger.info(f"[USER_STATS] refresh of user {user_id}: days={result.days} rows={result.rows}")
    return {"ok": True, "days": result.days, "rows": result.rows}
