"""
Conditional transitions of the ledger (engine_usage) and the backlog (job_dispatches).

Every change is `UPDATE ... WHERE id=? AND <expected state> [AND version=?]`; zero
rows means someone else moved the row first and nothing is written. A usage row
and its backlog row always change in the same transaction, so a subject is never
left without an owner (spec 0003, section 4.7 and Appendix E):

    claim     reserved -> running            assigned|bypassed -> running
    settle    running  -> settled(succeeded)  running -> done
    failure   running  -> settled(failed)     running -> waiting (backoff) | failed
    lost      running  -> settled(lost|succeeded)   (sweeper, stale heartbeat)
    release   reserved -> released            assigned|bypassed -> waiting (claim timeout)

Workers only claim and settle; they never create, reopen or extend a reservation.
Job state follows Appendix J: PENDING with started_at NULL while in the backlog,
FAILED only on a terminal settle. The Redis mirror is written by the caller with
apply_job_change(), after the commit.
"""

import logging
import os
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional, Tuple

from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from shared import service_tiers
from shared.engines.redact import redact
from shared.models import FeatureRoute, Job, JobDispatch, JobStatus, EngineUsage, Page

logger = logging.getLogger(__name__)

IN_FLIGHT = ("reserved", "spawning", "running")
OPEN_DISPATCH = ("probing", "waiting", "assigned", "running", "bypassed")
DEFAULT_MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 60  # the backoff process_conversion's self.retry has always used

# claim() outcomes
CLAIMED = "claimed"
LOST = "lost_claim"  # the row was not `reserved`: someone else has it, or it was released
ALREADY_DONE = "already_done"  # the job completed in an attempt given up as lost
CANCELLED = "cancelled"  # the job is gone, cancelled or failed for good


@dataclass
class JobChange:
    """What the job (or the page job) became, for the Redis mirror (written after the commit)"""
    job_id: str
    status: str  # queued | failed | unchanged | image_run_failed (see apply_job_change)
    error: Optional[str] = None
    name: Optional[str] = None
    job_type: str = "main"  # "page" for a routed PDF page (subject_type=page)
    parent_job_id: Optional[str] = None
    page_number: Optional[int] = None


# An image run (POST /images/faces through the faces backlog, faces-remote FC4) is its
# own authority: the backlog never writes its job row. UNCHANGED: nothing to mirror.
# IMAGE_RUN_FAILED: the backlog gave the item up for good; apply_job_change ends the run
# with its terminal report (shared.image_analysis.abandon) once the change is committed.
UNCHANGED = "unchanged"
IMAGE_RUN_FAILED = "image_run_failed"
IMAGE_RUN_TERMINAL = ('completed', 'partial', 'failed', 'cancelled')  # shared.image_full.TERMINAL


def holder_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.utcnow()


def _session(session_factory) -> Session:
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


def _retryable(e: OperationalError) -> bool:
    code = getattr(getattr(e, "orig", None), "args", [None])[0]
    return code in (1205, 1213)  # lock wait timeout, deadlock


def run_txn(session_factory, work: Callable[[Session], object], attempts: int = 3):
    """Run `work` in its own transaction, committing on return; retried on deadlock or lock timeout"""
    for attempt in range(1, attempts + 1):
        db = _session(session_factory)
        try:
            result = work(db)
            db.commit()
            return result
        except OperationalError as e:
            db.rollback()
            if attempt == attempts or not _retryable(e):
                raise
            time.sleep(0.05 * attempt)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


def cas_dispatch(db: Session, d: JobDispatch, from_states: Iterable[str], now: Optional[datetime] = None,
                 *, version: Optional[int] = None, **values) -> bool:
    """
    Move a backlog row if it is still in one of `from_states` at the version read
    (`version` when given: the one the caller selected, not a refreshed `d.version`)
    """
    values.setdefault("updated_at", _now(now))
    expected = d.version if version is None else version
    n = db.execute(
        update(JobDispatch)
        .where(JobDispatch.id == d.id, JobDispatch.state.in_(tuple(from_states)), JobDispatch.version == expected)
        .values(version=JobDispatch.version + 1, **values)
        .execution_options(synchronize_session=False)
    ).rowcount
    return n == 1


def dispatch_of(db: Session, usage: EngineUsage) -> Optional[JobDispatch]:
    return db.query(JobDispatch).filter(JobDispatch.subject_type == usage.subject_type,
                                        JobDispatch.subject_id == usage.subject_id).populate_existing().first()


def max_attempts_for(db: Session, feature: str) -> int:
    route = db.query(FeatureRoute).filter(FeatureRoute.feature == feature).first()
    return (route.max_attempts if route else None) or DEFAULT_MAX_ATTEMPTS


# --- subjects: a whole job, one page of a split PDF, or a synchronous vision request ---------


def page_number_of(d: Optional[JobDispatch]) -> Optional[int]:
    try:
        return int(((d.payload or {}).get("kwargs") or {}).get("page_number")) if d is not None else None
    except (TypeError, ValueError):
        return None


def _page(db: Session, parent_job_id: Optional[str], subject_id: str, page_number: Optional[int]) -> Optional[Page]:
    """
    The Page row of a routed page: by number (a retry runs under a new page job id), else by page job id.
    None for a superseded attempt (the row names another page job id): callers treat it as closed and
    never touch the live row (no requeue, no failure, no pending).
    """
    if parent_job_id and page_number is not None:
        page = db.query(Page).filter(Page.job_id == parent_job_id, Page.page_number == page_number).first()
        if page is not None:
            if page.page_job_id and page.page_job_id != subject_id:
                return None  # superseded by a page retry: the live attempt's row is not this subject's
            return page
    return db.query(Page).filter(Page.page_job_id == subject_id).first()


def subject_state(db: Session, subject_type: Optional[str], subject_id: Optional[str], job_id: Optional[str],
                  page_number: Optional[int] = None) -> Tuple[str, Optional[datetime]]:
    """
    ("completed", when) | ("closed", None) | ("open", None) for the thing an attempt
    works on. A job is closed when deleted, cancelled or failed; a page when its
    parent job is. A vision request is always open (it has no backlog to return to).
    """
    if subject_type == "vision_request":
        return _image_run_state(db, job_id)
    job = db.get(Job, job_id) if job_id else None
    if job is None:
        return "closed", None
    if subject_type == "job" and _run_of(db, job_id) is not None:
        # A faces run's job reads PARTIAL once its report is written: closed, never open
        return _image_run_state(db, job_id)
    if job.status in (JobStatus.CANCELLED, JobStatus.FAILED):
        return "closed", None
    if subject_type == "page":
        page = _page(db, job_id, subject_id, page_number)
        if page is None:
            return "closed", None
        if page.status == JobStatus.COMPLETED:
            return "completed", page.completed_at
        return "open", None
    if job.status == JobStatus.COMPLETED:
        return "completed", job.completed_at
    return "open", None


def _run_of(db: Session, job_id: Optional[str]):
    """The image run of a job (full or faces analysis), None for every other job"""
    if not job_id:
        return None
    from shared.models import ImageAnalysisRun
    return db.get(ImageAnalysisRun, job_id)


def _image_run_state(db: Session, job_id: Optional[str]) -> Tuple[str, Optional[datetime]]:
    """An image run is completed or closed only once its terminal report is written"""
    run = _run_of(db, job_id)
    job = db.get(Job, job_id) if run else None
    if job and job.minio_result_path and run.status == 'completed':
        return 'completed', job.completed_at
    if job and job.minio_result_path and run.status in ('partial', 'failed', 'cancelled'):
        return 'closed', job.completed_at
    return "open", None


def _image_run(db: Session, d: JobDispatch):
    """The image run behind a backlog item (a faces job), None for every other item"""
    return _run_of(db, d.job_id) if d.subject_type == "job" else None


def recount_parent_pages(db: Session, parent_job_id: str) -> bool:
    """
    pages_completed / pages_failed of a split job, recounted from its Page rows (no commit).
    Returns True when this recount settled the MAIN job (PARTIAL): the caller lets
    purge_source apply once it committed, whichever page settled last (a failure or
    a completion).

    When every page has settled and some failed for good, the MAIN job is settled
    too: PARTIAL (the converted pages are kept, the failed ones can be retried),
    instead of PROCESSING forever. A page retry opens it again (PROCESSING); the
    merge completes it once every page is COMPLETED.

    Concurrent recounts (two pages settling at once) serialize on the parent's row
    lock (SELECT ... FOR UPDATE), and the pages are read with a locking read after
    it, so each recount sees every page change committed before it: the last
    writer's counts are correct (a plain read could return an older snapshot).
    """
    parent = db.query(Job).filter(Job.id == parent_job_id).with_for_update().populate_existing().first()
    if parent is None:
        return False
    statuses = [status for (status,) in db.query(Page.status).filter(Page.job_id == parent_job_id)
                .with_for_update().all()]
    parent.pages_completed = sum(1 for status in statuses if status == JobStatus.COMPLETED)
    parent.pages_failed = sum(1 for status in statuses if status == JobStatus.FAILED)
    return settle_parent_with_failed_pages(db, parent, page_count=len(statuses))


def settle_parent_with_failed_pages(db: Session, parent: Job, page_count: Optional[int] = None) -> bool:
    """MAIN job -> PARTIAL once all its pages are terminal and some failed (no commit)."""
    total = parent.total_pages or 0
    if not total or not parent.pages_failed or parent.status not in (JobStatus.PENDING, JobStatus.PROCESSING):
        return False
    pages = page_count if page_count is not None else db.query(Page).filter(Page.job_id == parent.id).count()
    if pages < total or parent.pages_completed + parent.pages_failed < pages:
        return False  # still splitting, or some page is queued / running / waiting for a retry
    from shared import error_catalog

    parent.status = JobStatus.PARTIAL
    parent.completed_at = datetime.utcnow()
    parent.error_message = error_catalog.describe("PAGES_FAILED", failed=parent.pages_failed, total=total)[0]
    return True


def _page_change(d: JobDispatch, status: str, error: Optional[str] = None) -> JobChange:
    return JobChange(d.subject_id, status, error=error, job_type="page", parent_job_id=d.job_id,
                     page_number=page_number_of(d))


def _job_pending(db: Session, d: JobDispatch) -> Optional[JobChange]:
    if _image_run(db, d) is not None:
        # The run says where it is (pending / processing, or its terminal report): the
        # job row is never reset, its completed_at and result stay
        return JobChange(d.job_id, UNCHANGED)
    if d.subject_type == "page":
        page = _page(db, d.job_id, d.subject_id, page_number_of(d))
        if page is not None:
            page.status = JobStatus.PENDING
        return _page_change(d, "queued")
    job = db.get(Job, d.job_id) if d.job_id else None
    if job is None:
        return None
    if job.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.PARTIAL):
        # A closed job reopens: the statistics rollup no longer revisits its day on its own
        from shared import user_stats_rollup

        user_stats_rollup.mark_job_day(db, job.user_id, job.created_at)
    job.status = JobStatus.PENDING
    job.started_at = None
    job.completed_at = None
    return JobChange(d.job_id, "queued", name=job.name)


def _job_failed(db: Session, d: JobDispatch, message: str, now: datetime,
                code: Optional[str] = None) -> Optional[JobChange]:
    run = _image_run(db, d)
    if run is not None:
        if run.status in IMAGE_RUN_TERMINAL:
            return JobChange(d.job_id, UNCHANGED)
        # The run's report is written outside this transaction (object storage), once it
        # committed: apply_job_change -> image_analysis.abandon
        return JobChange(d.job_id, IMAGE_RUN_FAILED, error=(code or message.split(":", 1)[0]).strip())
    if d.subject_type == "page":
        # One page failing for good fails that page, never the whole document (as today).
        # The parent's row lock first, the page after: the order every purge, page
        # retry and recount takes them in
        if d.job_id:
            db.query(Job).filter(Job.id == d.job_id).with_for_update().first()
        page = _page(db, d.job_id, d.subject_id, page_number_of(d))
        if page is not None:
            page.status = JobStatus.FAILED
            page.error_message = message
            db.flush()
            recount_parent_pages(db, d.job_id)
        return _page_change(d, "failed", error=message)
    job = db.get(Job, d.job_id) if d.job_id else None
    if job is None:
        return None
    job.status = JobStatus.FAILED
    job.error_message = message
    job.completed_at = now
    return JobChange(d.job_id, "failed", error=message, name=job.name)


def fail_dispatch(db: Session, d: JobDispatch, error_code: str, message: str, now: datetime,
                  from_states: Iterable[str] = OPEN_DISPATCH, *, version: Optional[int] = None) -> Optional[JobChange]:
    """Terminal failure of a backlog item (no_engine, budget_exhausted, engine_error...)"""
    if not cas_dispatch(db, d, from_states, now, version=version, state="failed", error_code=error_code):
        return None
    return _job_failed(db, d, message, now, error_code) or JobChange(d.job_id or d.subject_id, "failed", error=message)


def excluding(d: JobDispatch, engine_id: str, now: datetime, minutes: int) -> list:
    """The item's exclusions with this engine added for `minutes` (expired ones dropped)"""
    kept = [e for e in (d.exclude_engines or [])
            if e.get("engine_id") != engine_id and (e.get("until") is None or datetime.fromisoformat(e["until"]) > now)]
    return kept + [{"engine_id": engine_id, "until": (now + timedelta(minutes=minutes)).isoformat()}]


def requeue(db: Session, d: JobDispatch, from_states: Iterable[str], now: datetime, *, job_failures: int,
            not_before: Optional[datetime] = None, exclude_engines: Optional[list] = None,
            remote_allowed: Optional[bool] = None) -> Optional[JobChange]:
    """
    Back to the head of its tier in the backlog (the tier's priority minus 1: 2, 4
    or 6, spec 0025 CA8b; never ahead of a faster tier); the job reads PENDING again.
    `remote_allowed` (when given) replaces the row's flag in the same update.
    """
    extra = {"exclude_engines": exclude_engines} if exclude_engines is not None else {}
    if remote_allowed is not None:
        extra["remote_allowed"] = bool(remote_allowed)
    priority = service_tiers.requeue_priority_of(d.service_tier)
    if not cas_dispatch(db, d, from_states, now, state="waiting", priority=priority, job_failures=job_failures,
                        not_before=not_before, usage_id=None, engine_id=None, assigned_at=None, **extra):
        return None
    return _job_pending(db, d) or JobChange(d.job_id or d.subject_id, "queued")


def after_failed_attempt(db: Session, d: JobDispatch, *, counts: bool, terminal: bool, error_code: str,
                         message: str, now: datetime, from_states: Iterable[str] = ("running",),
                         exclude_engines: Optional[list] = None,
                         remote_allowed: Optional[bool] = None) -> Optional[JobChange]:
    """
    The backlog decides what a failed attempt means: back to the queue with the
    backoff process_conversion always had (60 * 2^(n-1) s), or - after
    max_attempts counted failures, or a terminal error - failed for good.
    """
    failures = d.job_failures + (1 if counts else 0)
    if terminal or failures >= max_attempts_for(db, d.feature):
        code = error_code if terminal else "engine_error"
        if not cas_dispatch(db, d, from_states, now, state="failed", error_code=code, job_failures=failures):
            return None
        return _job_failed(db, d, message, now, code) or JobChange(d.job_id or d.subject_id, "failed", error=message)
    not_before = now + timedelta(seconds=BACKOFF_BASE_SECONDS * 2 ** (failures - 1)) if counts else None
    return requeue(db, d, from_states, now, job_failures=failures, not_before=not_before,
                   exclude_engines=exclude_engines, remote_allowed=remote_allowed)


# --- claim, heartbeat, settle (executors and local workers) -------------------------


def claim(usage_id: int, holder: str, *, to_status: str = "running", session_factory=None,
          now: Optional[datetime] = None, worker: Optional[str] = None) -> Tuple[str, Optional[JobChange]]:
    """
    Take a reservation before doing any work. Only `reserved` can be claimed;
    anything else (already running elsewhere, released, settled) means: do not
    run, acknowledge the message and leave.

    `worker` (local executors): the Celery node that runs the attempt, kept in
    container_id - a remote attempt's container fills it at settle instead.
    """
    now = _now(now)
    identity = {"container_id": worker[:128]} if worker else {}

    def work(db: Session):
        n = db.execute(
            update(EngineUsage)
            .where(EngineUsage.id == usage_id, EngineUsage.status == "reserved")
            .values(status=to_status, holder=holder, heartbeat_at=now, exec_started_at=now, **identity)
            .execution_options(synchronize_session=False)
        ).rowcount
        if n == 0:
            return LOST, None
        usage = db.get(EngineUsage, usage_id)
        if usage.subject_type == "vision_request":
            return CLAIMED, None  # synchronous: placed inline by the API, no backlog row (spec 0003, 4.14)
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id or not cas_dispatch(db, d, ("assigned", "bypassed"), now, state="running"):
            db.rollback()
            return LOST, None
        d = dispatch_of(db, usage)
        state, completed_at = subject_state(db, usage.subject_type, usage.subject_id, usage.job_id, page_number_of(d))
        if state == "completed":
            # An earlier attempt, given up as lost, finished after all: its output stands
            _settle(db, usage, "succeeded", now, output_persisted_at=completed_at or now)
            cas_dispatch(db, d, ("running",), now, state="done")
            return ALREADY_DONE, None
        if state == "closed":
            _settle(db, usage, "cancelled", now, counts=False)
            cas_dispatch(db, d, ("running",), now, state="failed", error_code="cancelled")
            return CANCELLED, None
        return CLAIMED, None

    return run_txn(session_factory, work)


def heartbeat(usage_id: int, holder: str, *, session_factory=None, now: Optional[datetime] = None) -> bool:
    """Renew a claimed row; False once it is no longer ours (the sweeper gave it up)"""
    now = _now(now)

    def work(db: Session):
        return db.execute(
            update(EngineUsage)
            .where(EngineUsage.id == usage_id, EngineUsage.status.in_(("spawning", "running")),
                   EngineUsage.holder == holder)
            .values(heartbeat_at=now)
            .execution_options(synchronize_session=False)
        ).rowcount == 1

    return run_txn(session_factory, work)


def _settle(db: Session, usage: EngineUsage, outcome: str, now: datetime, *, counts: bool = True,
            expected: Iterable[str] = ("reserved", "spawning", "running"), holder: Optional[str] = None,
            **values) -> bool:
    conditions = [EngineUsage.id == usage.id, EngineUsage.status.in_(tuple(expected))]
    if holder is not None:
        conditions.append(EngineUsage.holder == holder)
    values.setdefault("actual_usd", 0)
    values.setdefault("cost_basis", "measured")
    values.setdefault("exec_ended_at", now)
    return db.execute(
        update(EngineUsage).where(*conditions)
        .values(status="settled", outcome=outcome, counts_toward_attempts=counts, finished_at=now, **values)
        .execution_options(synchronize_session=False)
    ).rowcount == 1


def settle_succeeded(usage_id: int, holder: str, *, measured_seconds: Optional[float] = None,
                     session_factory=None, now: Optional[datetime] = None, **values) -> bool:
    """
    Close an attempt whose output is already persisted (finish_* ran). False if the
    sweeper had given the row up meanwhile: the output stands anyway, and the next
    attempt sees the job COMPLETED at its claim and settles without running.
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or not _settle(db, usage, "succeeded", now, expected=("spawning", "running"), holder=holder,
                                        output_persisted_at=now, measured_seconds=measured_seconds, **values):
            return False
        d = dispatch_of(db, usage)
        if d is not None and d.usage_id == usage.id:
            cas_dispatch(db, d, ("running",), now, state="done")
        return True

    return run_txn(session_factory, work)


def settle_superseded(usage_id: int, holder: str, *, session_factory=None, now: Optional[datetime] = None,
                      **values) -> bool:
    """
    A page attempt finished after a page retry replaced it: it did nothing. The usage settles
    cancelled (counts=False) and its backlog row is done, never requeued. A remote attempt
    passes what its call cost (`actual_usd`, `measured_seconds`...): it was spent all the same.
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or not _settle(db, usage, "cancelled", now, counts=False, expected=("spawning", "running"),
                                        holder=holder, **values):
            return False
        d = dispatch_of(db, usage)
        if d is not None and d.usage_id == usage.id:
            cas_dispatch(db, d, ("running",), now, state="done")
        return True

    return run_txn(session_factory, work)


def settle_closed(usage_id: int, holder: str, *, outcome: str, counts: bool = True, session_factory=None,
                  now: Optional[datetime] = None, **values) -> bool:
    """
    The attempt ended its subject for good and wrote what it ended with: an image run's
    partial, failed or cancelled report (faces backlog, FC4). The usage settles with
    `outcome` and the backlog row is done - never requeued: a run with its report is not
    run again, and the backlog must not reset its job.
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or not _settle(db, usage, outcome, now, counts=counts, expected=("spawning", "running"),
                                        holder=holder, **values):
            return False
        d = dispatch_of(db, usage)
        if d is not None and d.usage_id == usage.id:
            cas_dispatch(db, d, ("running",), now, state="done")
        return True

    return run_txn(session_factory, work)


def settle_failed(usage_id: int, holder: str, *, error_code: str, detail: str = "", counts: bool = True,
                  terminal: bool = False, outcome: str = "failed", exclude_minutes: Optional[int] = None,
                  remote_allowed: Optional[bool] = None, session_factory=None, now: Optional[datetime] = None,
                  **values) -> Tuple[bool, Optional[JobChange]]:
    """
    Close a failed attempt and let the backlog decide: retry later, or fail the
    job. A remote engine error also keeps the item off that engine for a while
    (`exclude_minutes`), so the next placement walks the route to another one.
    `remote_allowed=False` keeps a requeued item off every remote engine (the
    local step retries it).
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or not _settle(db, usage, outcome, now, counts=counts, expected=("spawning", "running"),
                                        holder=holder, error_code=error_code, error_detail=redact(detail)[:2000],
                                        **values):
            return False, None
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id:
            return True, None
        message = f"{error_code}: {redact(detail)[:500]}" if detail else error_code
        exclude = excluding(d, usage.engine_id, now, exclude_minutes) if exclude_minutes else None
        return True, after_failed_attempt(db, d, counts=counts, terminal=terminal, error_code=error_code,
                                          message=message, now=now, exclude_engines=exclude,
                                          remote_allowed=remote_allowed)

    return run_txn(session_factory, work)


def release(usage_id: int, *, error_code: str = "CLAIM_TIMEOUT", session_factory=None,
            now: Optional[datetime] = None) -> Tuple[bool, Optional[JobChange]]:
    """
    Give back a reservation nobody claimed (claim timeout, drained route): nothing
    was charged and no attempt is counted; the subject goes back to the head of
    the backlog, where any step - this engine included - may take it again.
    """
    now = _now(now)

    def work(db: Session):
        n = db.execute(
            update(EngineUsage).where(EngineUsage.id == usage_id, EngineUsage.status == "reserved")
            .values(status="released", finished_at=now, error_code=error_code, actual_usd=0)
            .execution_options(synchronize_session=False)
        ).rowcount
        if n == 0:
            return False, None
        usage = db.get(EngineUsage, usage_id)
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id:
            return True, None
        return True, requeue(db, d, ("assigned", "bypassed"), now, job_failures=d.job_failures)

    return run_txn(session_factory, work)


def mark_lost(usage_id: int, *, stale_before: datetime, session_factory=None,
              now: Optional[datetime] = None) -> Tuple[Optional[str], Optional[JobChange]]:
    """
    A local attempt whose worker stopped heartbeating (process killed, container
    removed): `succeeded` if the job completed after all, otherwise `lost` - US$ 0,
    counted toward max_attempts so an item that kills its worker cannot loop
    forever - and the subject goes back to the backlog, in the same transaction.
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or usage.status != "running" or (usage.heartbeat_at and usage.heartbeat_at >= stale_before):
            return None, None
        heartbeat_read = usage.heartbeat_at
        conditions = [EngineUsage.id == usage_id, EngineUsage.status == "running"]
        conditions.append(EngineUsage.heartbeat_at == heartbeat_read if heartbeat_read is not None
                          else EngineUsage.heartbeat_at.is_(None))
        state, completed_at = subject_state(db, usage.subject_type, usage.subject_id, usage.job_id,
                                            page_number_of(dispatch_of(db, usage)))
        completed = state == "completed"
        from shared.models import ImageAnalysisRun
        full = db.get(ImageAnalysisRun, usage.job_id) if usage.subject_type in ('vision_request', 'job') and usage.job_id else None
        durable_full = full and full.status in IMAGE_RUN_TERMINAL and completed_at
        outcome = ('succeeded' if full.status == 'completed' else 'cancelled' if full.status == 'cancelled' else 'failed') if durable_full else ('succeeded' if completed else 'lost')
        values = dict(status="settled", outcome=outcome, counts_toward_attempts=outcome not in ('succeeded', 'cancelled'),
                      finished_at=now, actual_usd=0, cost_basis="measured",
                      error_code=None if completed else "LOST")
        if completed or durable_full:
            values["output_persisted_at"] = completed_at or now
        if full and (usage.subject_type == 'vision_request' or durable_full):
            # Hardkill has no observed stop time. Keep duration unknown; for a
            # priced lane retain its reservation instead of claiming a free run.
            values.update(error_code='MEASUREMENT_MISSING', units={'measurement': 'unavailable'},
                          actual_usd=usage.reserved_usd if usage.rate_usd_per_s else 0,
                          cost_basis='reserved' if usage.rate_usd_per_s else 'measured')
        n = db.execute(update(EngineUsage).where(*conditions).values(**values)
                       .execution_options(synchronize_session=False)).rowcount
        if n == 0:
            return None, None
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id:
            return values["outcome"], None
        if completed or durable_full:
            # A run whose report is written (faces backlog): done, never placed again
            cas_dispatch(db, d, ("running",), now, state="done")
            return values["outcome"], None
        return "lost", after_failed_attempt(db, d, counts=True, terminal=False, error_code="LOST",
                                            message="LOST: the worker running this item stopped", now=now)

    return run_txn(session_factory, work)


# --- remote attempts (worker-remote; spec 0003, 4.7 and Appendix E) ---------------------

REFUSED = "refused"  # claim_remote: the engine can no longer take it; released and requeued


def claim_remote(usage_id: int, holder: str, attempt_key: str, check: Callable[[Session, EngineUsage, object], Optional[str]],
                 *, session_factory=None, now: Optional[datetime] = None,
                 local_only: Iterable[str] = ()) -> Tuple[str, Optional[str], Optional[JobChange]]:
    """
    Take a remote reservation: reserved -> spawning with a fresh attempt_key, under
    the engine's row lock, and re-check the engine (CHECK 2: paused, unhealthy,
    redeploy pending, or the budget formula no longer holding with this very
    reservation). A refusal releases the reservation and puts the subject back at
    the head of the backlog in the same transaction; a reason in `local_only` (the
    item can never run on a remote engine) also takes it off every remote engine.
    Returns (outcome, refusal reason, job change to mirror).
    """
    from shared.models import Engine

    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or usage.status != "reserved":
            return LOST, None, None
        engine = db.query(Engine).filter(Engine.id == usage.engine_id).with_for_update().one()
        n = db.execute(
            update(EngineUsage)
            .where(EngineUsage.id == usage_id, EngineUsage.status == "reserved")
            .values(status="spawning", holder=holder, heartbeat_at=now, attempt_key=attempt_key)
            .execution_options(synchronize_session=False)
        ).rowcount
        if n == 0:
            return LOST, None, None
        usage = db.get(EngineUsage, usage_id)
        db.refresh(usage)
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id:
            db.rollback()
            return LOST, None, None
        state, completed_at = subject_state(db, usage.subject_type, usage.subject_id, usage.job_id, page_number_of(d))
        if state == "completed":
            cas_dispatch(db, d, ("assigned",), now, state="running")
            d = dispatch_of(db, usage)
            _settle(db, usage, "succeeded", now, output_persisted_at=completed_at or now)
            cas_dispatch(db, d, ("running",), now, state="done")
            return ALREADY_DONE, None, None
        if state == "closed":
            cas_dispatch(db, d, ("assigned",), now, state="running")
            d = dispatch_of(db, usage)
            _settle(db, usage, "cancelled", now, counts=False)
            cas_dispatch(db, d, ("running",), now, state="failed", error_code="cancelled")
            return CANCELLED, None, None
        reason = check(db, usage, engine)
        if reason:
            db.execute(update(EngineUsage).where(EngineUsage.id == usage_id)
                       .values(status="released", finished_at=now, error_code=reason[:32], actual_usd=0)
                       .execution_options(synchronize_session=False))
            return REFUSED, reason, requeue(db, d, ("assigned",), now, job_failures=d.job_failures,
                                            remote_allowed=False if reason in set(local_only) else None)
        if not cas_dispatch(db, d, ("assigned",), now, state="running"):
            db.rollback()
            return LOST, None, None
        return CLAIMED, None, None

    return run_txn(session_factory, work)


def take_over(usage_id: int, holder: str, heartbeat_read: Optional[datetime], *, session_factory=None,
              now: Optional[datetime] = None) -> bool:
    """Become the holder of a spawning/running row whose holder stopped heartbeating (conditional on the beat read)"""
    now = _now(now)

    def work(db: Session):
        conditions = [EngineUsage.id == usage_id, EngineUsage.status.in_(("spawning", "running"))]
        conditions.append(EngineUsage.heartbeat_at == heartbeat_read if heartbeat_read is not None
                          else EngineUsage.heartbeat_at.is_(None))
        return db.execute(update(EngineUsage).where(*conditions).values(holder=holder, heartbeat_at=now)
                          .execution_options(synchronize_session=False)).rowcount == 1

    return run_txn(session_factory, work)


def record_call(usage_id: int, holder: str, call_id: str, spawned_at: datetime, deadline_at: datetime, *,
                session_factory=None) -> bool:
    """spawning -> running with the provider's call id and the deadline, before anyone waits on the call"""
    def work(db: Session):
        return db.execute(
            update(EngineUsage)
            .where(EngineUsage.id == usage_id, EngineUsage.status.in_(("spawning", "running")),
                   EngineUsage.holder == holder)
            .values(status="running", provider_call_id=call_id[:128], spawned_at=spawned_at, deadline_at=deadline_at,
                    heartbeat_at=datetime.utcnow())
            .execution_options(synchronize_session=False)
        ).rowcount == 1

    return run_txn(session_factory, work)


def previous_exec_end(usage_id: int, container_id: Optional[str], exec_started_at: Optional[datetime], *,
                      session_factory=None) -> Optional[datetime]:
    """
    The end of the item the same container ran before this one (spec 0025 CA15): the
    latest exec_ended_at of another job row on `container_id` at or before this item's
    exec_started_at, both the container's clock. Only succeeded rows: their times are
    the container's own report, while a failed settle may stamp the worker's clock.
    None (no such row yet, or nothing to compare) means "charge as measured".
    One read on ix_usage_container_exec_end.
    """
    if not container_id or exec_started_at is None:
        return None
    from sqlalchemy import func

    def work(db: Session):
        return (db.query(func.max(EngineUsage.exec_ended_at))
                .filter(EngineUsage.container_id == container_id[:128], EngineUsage.kind == "job",
                        EngineUsage.id != usage_id, EngineUsage.outcome == "succeeded",
                        EngineUsage.exec_ended_at <= exec_started_at)
                .scalar())

    return run_txn(session_factory, work)


def settle_remote_lost(usage_id: int, *, session_factory=None, now: Optional[datetime] = None,
                       error_code: str = "LOST") -> Tuple[Optional[str], Optional[JobChange]]:
    """
    A remote attempt nobody could finish (worker-remote kept dying, the call's
    output expired): charged its whole reservation - conservative, the provider's
    report reconciles - and the subject goes back to the backlog without counting
    an attempt; `succeeded` instead if the job completed after all.
    """
    now = _now(now)

    def work(db: Session):
        usage = db.get(EngineUsage, usage_id)
        if usage is None or usage.status not in ("spawning", "running"):
            return None, None
        state, completed_at = subject_state(db, usage.subject_type, usage.subject_id, usage.job_id,
                                            page_number_of(dispatch_of(db, usage)))
        completed = state == "completed"
        values = dict(status="settled", outcome="succeeded" if completed else "lost", counts_toward_attempts=False,
                      finished_at=now, actual_usd=usage.reserved_usd, cost_basis="reserved",
                      error_code=None if completed else error_code[:32])
        if completed:
            values["output_persisted_at"] = completed_at or now
        n = db.execute(update(EngineUsage).where(EngineUsage.id == usage_id,
                                                 EngineUsage.status.in_(("spawning", "running")),
                                                 EngineUsage.heartbeat_at == usage.heartbeat_at)
                       .values(**values).execution_options(synchronize_session=False)).rowcount
        if n == 0:
            return None, None
        d = dispatch_of(db, usage)
        if d is None or d.usage_id != usage.id:
            return values["outcome"], None
        if completed:
            cas_dispatch(db, d, ("running",), now, state="done")
            return "succeeded", None
        return "lost", requeue(db, d, ("running", "assigned"), now, job_failures=d.job_failures)

    return run_txn(session_factory, work)


def apply_job_change(redis_client, change: Optional[JobChange]) -> None:
    """Mirror a job's backlog state into its Redis status (best effort, like every Redis write)"""
    if change is None or change.status == UNCHANGED:
        return
    if change.status == IMAGE_RUN_FAILED:
        _abandon_image_run(change.job_id, change.error)
        return
    if redis_client is None:
        return
    extra = {}
    if change.job_type == "page":
        extra = {"parent_job_id": change.parent_job_id, "page_number": change.page_number}
    else:
        extra = {"name": change.name}
    try:
        if change.status == "failed":
            redis_client.set_job_status(job_id=change.job_id, job_type=change.job_type, status="failed", progress=0,
                                        error=change.error, completed_at=datetime.utcnow(), **extra)
        else:
            redis_client.set_job_status(job_id=change.job_id, job_type=change.job_type, status="queued", progress=0,
                                        **extra)
    except Exception as e:
        logger.warning(f"[ENGINES] Could not mirror job {change.job_id} state to Redis: {e}")
    if change.status == "failed":
        _purge_after_terminal_failure(change.parent_job_id if change.job_type == "page" else change.job_id)


def _abandon_image_run(job_id: str, code: Optional[str]) -> None:
    """The backlog gave an image run's item up for good: the run ends now with its report
    (job, Redis, datalake and purge_source follow from it). Never raises: the run's
    reconcile (workers.image_full_tasks) does the same on its next pass."""
    try:
        from shared.image_analysis import abandon

        abandon(job_id, (code or "dispatch_failed").lower()[:64])
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ENGINES] Image run {job_id} awaits its reconcile: {type(e).__name__}")


def _purge_after_terminal_failure(job_id: Optional[str]) -> None:
    """A backlog item failed for good (after the commit): purge_source applies once the
    MAIN job is settled (FAILED, or PARTIAL when this was its last page). Never raises."""
    if not job_id:
        return
    try:
        from shared.database import SessionLocal
        from shared.job_source import purge_source_if_requested
        from shared.minio_client import get_minio_client

        purge_source_if_requested(job_id, session_factory=SessionLocal, minio_factory=get_minio_client)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ENGINES] purge_source check for job {job_id} failed: {e}")
