from celery import Celery
from celery.schedules import crontab
from shared.config import get_settings, redis_url_with_password
from shared.engines.redact import install_log_redaction
from workers.engine_control.task_base import ManagedTask

# No provider token or JWT in any log line or traceback (spec 0003); the record
# factory is process-wide, so it covers the forked pool children too
install_log_redaction()

settings = get_settings()

# Create Celery app
celery_app = Celery(
    "doc2md",
    task_cls=ManagedTask,
    broker=redis_url_with_password(settings.celery_broker_url, settings.redis_password),
    backend=redis_url_with_password(settings.celery_result_backend, settings.redis_password),
)


def _subscribe_on_demand(self, producer, task_id):
    """
    Do not SUBSCRIBE to a task's result channel when it is sent.

    The stock Redis backend subscribes the process's single result pubsub to
    `celery-task-meta-<id>` on every send_task/apply_async outside a worker. The API
    and beat never read that pubsub (the API polls results with GETs), so the
    published results pile up unread until Redis drops the connection at the pubsub
    output-buffer limit. Meanwhile the next SUBSCRIBE blocks in sendall() on the
    event loop: the API froze for exactly 120 s ~10 times a day (2026-12, py-spy
    dump: dispatch.kick -> send_task -> RedisBackend.on_task_call -> PubSub.subscribe).
    AsyncResult.get() still works: it subscribes on demand (_add_pending_result)
    and first reads the stored meta, so a result published before it is not lost.
    Workers are unaffected: there task_join_will_block() already skips this.
    """
    return None


from celery.backends.redis import RedisBackend  # noqa: E402

RedisBackend.on_task_call = _subscribe_on_demand

# Configure Celery
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=settings.conversion_timeout_seconds,
    task_soft_time_limit=settings.conversion_timeout_seconds - 30,
    broker_connection_retry_on_startup=True,
    # Above every task time limit, so a long task is never redelivered while it runs;
    # a message whose worker died is caught sooner by workers.monitoring.check_broker_unacked
    #
    # priority_steps: with the Redis transport each queue is one list per priority step
    # and a worker always pops the lowest step first (0 = first). Batch work on a
    # shared queue goes at a high number: the figures of describe_images /
    # ocr_images run at 9 on the vision queue, so an interactive /images/* request
    # (no priority = 0) waits at most for the one figure in flight (prefetch 1,
    # acks_late). queue_order_strategy stays round_robin: it only orders *different*
    # queues of a multi-queue worker, and "priority" there would let the first queue
    # starve the others.
    broker_transport_options={"visibility_timeout": settings.celery_visibility_timeout_seconds,
                              "priority_steps": list(range(10))},
    # Isolation settings
    task_default_queue=settings.celery_task_default_queue,  # Fila isolada
    worker_name=settings.celery_worker_name,  # Hostname único
)

# Configure Celery Beat periodic tasks schedule
if settings.monitoring_enabled:
    celery_app.conf.beat_schedule = {
        'detect-stuck-jobs': {
            'task': 'workers.monitoring.detect_stuck_jobs',
            'schedule': crontab(minute=f'*/{settings.monitoring_check_interval_minutes}'),  # Every N minutes
            'options': {'expires': settings.monitoring_check_interval_minutes * 60}
        },
        'auto-retry-failed-pages': {
            'task': 'workers.monitoring.auto_retry_failed_pages',
            'schedule': crontab(minute=f'*/{settings.monitoring_check_interval_minutes}'),  # Every N minutes
            'options': {'expires': settings.monitoring_check_interval_minutes * 60}
        },
        'cleanup-old-jobs': {
            'task': 'workers.monitoring.cleanup_old_jobs',
            'schedule': crontab(hour='2', minute='0'),  # Daily at 2 AM UTC
            'options': {'expires': 3600}  # Expire after 1 hour if not picked up
        },
        'cleanup-stale-files': {
            'task': 'workers.monitoring.cleanup_stale_files',
            'schedule': crontab(hour='3', minute='0'),  # Daily at 3 AM UTC
            'options': {'expires': 3600}
        },
        'check-broker-unacked': {
            'task': 'workers.monitoring.check_broker_unacked',
            'schedule': crontab(minute=f'*/{settings.monitoring_check_interval_minutes}'),
            'options': {'expires': settings.monitoring_check_interval_minutes * 60}
        },
        'check-docling-cold-starts': {
            'task': 'workers.monitoring.check_docling_cold_starts',
            'schedule': crontab(minute=f'*/{settings.monitoring_check_interval_minutes}'),
            'options': {'expires': settings.monitoring_check_interval_minutes * 60}
        },
        'health-check': {
            'task': 'workers.monitoring.health_check',
            'schedule': crontab(minute='*/1'),  # Every minute (verify beat is running)
            'options': {'expires': 60}
        },
    }
    if settings.user_stats_enabled:
        # Per-user statistics rollup (workers/user_stats_tasks.py): off the :00/:05 marks
        # the monitoring tasks use; a round left waiting longer than 25 min is dropped
        _stats_minutes = sorted({(7 + m) % 60 for m in range(0, 60, max(1, min(60, settings.user_stats_interval_minutes)))})
        _stats_queue = {'queue': settings.user_stats_queue} if settings.user_stats_queue else {}
        celery_app.conf.beat_schedule.update({
            'user-stats-rollup': {
                'task': 'workers.user_stats_tasks.rollup_dirty',
                'schedule': crontab(minute=','.join(str(m) for m in _stats_minutes)),
                'options': {'expires': max(60, settings.user_stats_interval_minutes * 60 - 300), **_stats_queue},
            },
            'user-stats-reconcile': {
                'task': 'workers.user_stats_tasks.reconcile',
                'schedule': crontab(hour='7', minute='17'),  # 04:17 in São Paulo
                'options': {'expires': 3600, **_stats_queue},
            },
        })

# Auto-discover tasks
celery_app.autodiscover_tasks(["workers"])

# autodiscover_tasks() only finds modules literally named `tasks`, so the vision
# tasks must be imported explicitly. Unconditional on purpose: importing them is
# free (the vision package pulls in no torch, transformers or PIL until a model
# is actually loaded), and an unregistered task name under task_acks_late +
# task_reject_on_worker_lost is redelivered forever rather than failing once.
import workers.vision_tasks  # noqa: F401,E402
# The describe stage of a conversion (describe_images / ocr_images): its vision task is
# named workers.vision_tasks.* (vision queue), its finalize workers.tasks.* (default queue)
import workers.figure_tasks  # noqa: F401,E402
# Delivery of the completion webhook of a job (callback_url)
import workers.webhook_tasks  # noqa: F401,E402
# The download of a transcription asked by URL
import workers.media_download  # noqa: F401,E402
# Per-user statistics rollup (beat round, daily reconcile, forced refresh)
import workers.user_stats_tasks  # noqa: F401,E402

# Local workers announce which feature lane they serve and the GPU they see
# (spec 0003); signal handlers only, nothing runs at import
import workers.engines.heartbeat  # noqa: F401,E402

# The vision endpoints answer synchronously, so they cannot queue behind the
# general work: `ingestify` has 10 slots that multi-minute PDF page jobs can all
# occupy, and a 60s request behind those would time out for reasons that have
# nothing to do with vision.
celery_app.conf.task_routes = {
    "workers.engine_control.tasks.*": {"queue": settings.engine_control_queue},
    # Figures of a conversion: batch work, behind every interactive vision task
    "workers.vision_tasks.describe_figure_task": {"queue": settings.vision_queue, "priority": 9},
    "workers.vision_tasks.*": {"queue": settings.vision_queue},
    "workers.media_download.*": {"queue": settings.media_queue},
    # The dispatcher's own tasks (spec 0003): only published once a feature has a route
    "workers.engines.tasks.*": {"queue": settings.dispatch_queue},
    # worker-remote (spec 0003, slice 4a): attempts on one queue, control on another,
    # so a test or a cancel never waits behind long remote transcriptions
    "workers.engines.remote_tasks.execute_remote": {"queue": settings.remote_queue},
    "workers.engines.remote_tasks.*": {"queue": settings.remote_ctl_queue},
}
if settings.user_stats_queue:
    celery_app.conf.task_routes["workers.user_stats_tasks.*"] = {"queue": settings.user_stats_queue}

# Dispatcher tasks (probe, tick, sweeper); importing them loads no media library
import workers.engines.tasks  # noqa: F401,E402

# Remote engine tasks (worker-remote); importing them loads no provider SDK
import workers.engines.remote_tasks  # noqa: F401,E402

import workers.engine_control.tasks  # noqa: F401,E402
from workers.engine_control.readiness import install as install_runtime_readiness
install_runtime_readiness()


from celery.signals import worker_init  # noqa: E402


@worker_init.connect(weak=False)
def reconcile_engine_grants_on_boot(**_):
    """
    Spec 0018 §4.2.3 in every worker, not only at API boot: workers admit engine
    effects from iam_bindings, so a revocation the pre-0018 code wrote only to
    access_role_grants during a rollback must be brought back before this worker
    decides anything, whether or not an api process has booted yet. Idempotent and
    serialized by the 0009 epoch lock. Runs in the parent, before the pool forks.
    """
    if not get_settings().engine_access_enabled:
        return
    from shared.database import engine
    from shared.iam.migration import reconcile_on_boot

    try:
        reconcile_on_boot(engine)
    except Exception as exc:
        # Celery logs and swallows a handler's Exception: refuse to boot instead,
        # like init_db does for the api, rather than decide on unreconciled grants
        raise SystemExit(f"engine grant reconciliation failed: {exc!r}") from exc
    finally:
        engine.dispose()  # no pooled connection crosses into the forked children

if settings.engine_control_enabled and settings.engine_control_beat:
    celery_app.conf.beat_schedule = {
        **(celery_app.conf.beat_schedule or {}),
        'engine-control-outbox': {'task': 'workers.engine_control.tasks.sweep', 'schedule': 5.0,
                                'options': {'queue': settings.engine_control_queue}},
    }

# Only worker-dispatch (compose profile `engines`) runs these, with its embedded
# beat (`celery worker -B`, ENGINES_DISPATCH_BEAT=true): the shared beat must not
# fill a queue that installs without the profile never consume
if settings.engines_dispatch_beat:
    celery_app.conf.beat_schedule = {
        **(celery_app.conf.beat_schedule or {}),
        'engines-dispatch-tick': {
            'task': 'workers.engines.tasks.dispatch_tick',
            'schedule': 5.0,
            'options': {'queue': settings.dispatch_queue, 'expires': 5},
        },
        'engines-sweep-usage': {
            'task': 'workers.engines.tasks.sweep_usage',
            'schedule': 30.0,
            'options': {'queue': settings.dispatch_queue, 'expires': 30},
        },
        # Learned speed per (engine, feature, gpu, E), cached 1 h for the estimate (slice 4b)
        'engines-refresh-speed': {
            'task': 'workers.engines.tasks.refresh_speed',
            'schedule': 600.0,
            'options': {'queue': settings.dispatch_queue, 'expires': 600},
        },
    }

# Only worker-remote (ENGINES_REMOTE_BEAT=true, embedded beat): the provider's own
# spend report and the accounts' cheap health probe, every 10 minutes (spec 0003, 4.8)
if settings.engines_remote_beat:
    celery_app.conf.beat_schedule = {
        **(celery_app.conf.beat_schedule or {}),
        'engines-reconcile-spend': {
            'task': 'workers.engines.remote_tasks.reconcile_spend',
            'schedule': 600.0,
            'options': {'queue': settings.remote_ctl_queue, 'expires': 600},
        },
        # Cheap health of the accounts used in the last 24 h: no container, no GPU (slice 4c)
        'engines-probe': {
            'task': 'workers.engines.remote_tasks.probe_engines',
            'schedule': 600.0,
            'options': {'queue': settings.remote_ctl_queue, 'expires': 600},
        },
    }

# Explicitly import monitoring tasks to ensure they're registered
# This is needed because Beat scheduler needs to see these tasks
if settings.monitoring_enabled:
    import workers.monitoring  # noqa: F401



from celery.signals import worker_init, worker_process_init, worker_process_shutdown  # noqa: E402


@worker_process_init.connect(weak=False)
def count_pool_process_start(**_):
    """Pool child started: with --max-memory-per-child each one is a docling cold start."""
    from shared import docling_coldstart

    docling_coldstart.record_process_start()  # swallows Redis failures


@worker_init.connect(weak=False)
def keep_pool_recycle_limits(sender=None, **_):
    """Parent, before the pool forks: children inherit the limits billiard enforces."""
    from shared import docling_coldstart

    docling_coldstart.set_recycle_limits(
        getattr(sender, "max_memory_per_child", None), getattr(sender, "max_tasks_per_child", None)
    )


@worker_process_shutdown.connect(weak=False)
def count_pool_process_shutdown(pid=None, exitcode=None, **_):
    """Pool child exiting (recycled or stopped): count it, say why, and keep its RSS."""
    from shared import docling_coldstart

    docling_coldstart.record_process_shutdown(exitcode)

# Durable image/facial batches and storage delivery.
import workers.image_full_tasks  # noqa: E402,F401
import workers.datalake_tasks  # noqa: E402,F401
celery_app.conf.beat_schedule.update({
    "image-analysis-reconcile": {"task": "workers.image_full_tasks.reconcile", "schedule": 5.0},
    "datalake-delivery-reconcile": {"task": "workers.datalake_tasks.reconcile", "schedule": 60.0},
})
