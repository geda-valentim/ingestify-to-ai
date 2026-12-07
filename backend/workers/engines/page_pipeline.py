"""
What happens to one PDF page around its conversion, wherever the page ran.

The local page task (workers.tasks.convert_page_task) and, later, the remote
document_conversion attempt (worker-remote) both go through here, so a page is
claimed, published and counted the same way whichever engine converted it:

    begin_page    MySQL row(s) -> PROCESSING, unless a newer attempt superseded this one
    (convert)     engine specific: docling in the local worker, a Modal call remotely
    publish_page  Redis result + status, Elasticsearch, MinIO results/{parent}/page_NNNN.md,
                  MySQL COMPLETED, parent recount, progress, merge trigger

No docling, pypdf, workers.tasks or workers.converter import here (worker-remote
is slim and must not load them). Every store comes in through PageStores, so the
local path keeps resolving its patched module globals at call time.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Optional
from uuid import uuid4

from shared.models import Job, JobStatus, Page

logger = logging.getLogger(__name__)

MERGE_TASK_NAME = "workers.tasks.merge_pages_task"


@dataclass
class PageStores:
    """The collaborators of the page pipeline (resolved by the caller, at call time)."""

    session_factory: Callable[[], Any]
    redis_client: Any
    es_client: Any
    minio_factory: Callable[[], Any]
    # (db, parent_job_id) -> settled; recounts AND commits
    recount: Callable[[Any, str], bool]
    # (job_id) -> None; never raises
    purge_source: Callable[[str], None]
    # (merge_job_id, parent_job_id) -> None
    trigger_merge: Callable[[str, str], None]


def superseded_result(page_job_id: str, page_number: int) -> dict:
    return {"page_job_id": page_job_id, "page_number": page_number, "status": "superseded"}


def recount_parent_pages(db, parent_job_id: str) -> bool:
    """pages_completed / pages_failed recounted on the parent job, committed. True when it settled it (PARTIAL)."""
    from shared.engines.ledger import recount_parent_pages as recount

    settled = recount(db, parent_job_id)
    db.commit()
    return settled


def attempt_rows(db, parent_job_id: str, page_number: int, page_job_id: str, lock: bool = False):
    """
    (rows this attempt owns, whether it was superseded) for one page.

    A page retry swaps the Page row's page_job_id for a new attempt's. Only the
    attempt named by the row may write the page's outcome: a late result (or failure)
    of the superseded one is ignored, it must not overwrite the live attempt.
    A row without a page_job_id yet belongs to whoever starts first.
    """
    query = db.query(Page).filter(Page.job_id == parent_job_id, Page.page_number == page_number)
    if lock:
        # the parent's lock first, the page after: the order page retry, the ledger and the recount take
        db.query(Job.id).filter(Job.id == parent_job_id).with_for_update().first()
        query = query.with_for_update().populate_existing()
    rows = query.all()
    mine = [r for r in rows if not r.page_job_id or r.page_job_id == page_job_id]
    return mine, bool(rows) and not mine


def page_counts(parent_job_id: str, *, session_factory):
    """(total_pages, pages completed) of a split job from its MySQL rows; (None, 0) when unreadable"""
    db = session_factory()
    try:
        job = db.query(Job).filter(Job.id == parent_job_id).first()
        total = job.total_pages if job else None
        done = db.query(Page).filter(Page.job_id == parent_job_id, Page.status == JobStatus.COMPLETED).count()
        return (total or None), done
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Could not count the pages of job {parent_job_id}: {e}")
        return None, 0
    finally:
        db.close()


def all_pages_completed(db, parent_job_id: str) -> Optional[bool]:
    """
    Every page number of the split job has a COMPLETED row. None when MySQL cannot say
    (no job, or total_pages never stored): the caller falls back to the cache.
    """
    from sqlalchemy import func

    job = db.query(Job).filter(Job.id == parent_job_id).first()
    total = (job.total_pages if job else None) or 0
    if not total:
        return None
    done = db.query(func.count(func.distinct(Page.page_number))).filter(
        Page.job_id == parent_job_id, Page.status == JobStatus.COMPLETED).scalar() or 0
    return done >= total


def attempt_superseded(parent_job_id: str, page_number: int, page_job_id: str, *, session_factory) -> bool:
    db = session_factory()
    try:
        return attempt_rows(db, parent_job_id, page_number, page_job_id)[1]
    except Exception as e:  # noqa: BLE001 - the authoritative check is the one under the write
        logger.warning(f"Could not check whether page job {page_job_id} was superseded: {e}")
        return False
    finally:
        db.close()


def begin_page(page_job_id: str, parent_job_id: str, page_number: int, *, session_factory) -> bool:
    """
    Mark this attempt's Page row(s) PROCESSING. Returns False (and writes nothing)
    when a newer attempt replaced this one. A MySQL error is logged, never raised:
    the conversion still runs, as it always did.
    """
    log_prefix = f"[PAGE JOB {page_job_id}]"
    db = session_factory()
    try:
        # Every row of this page (uq_pages_job_page keeps it to one; a database
        # not migrated yet may still hold an old split retry's duplicate)
        pages, superseded = attempt_rows(db, parent_job_id, page_number, page_job_id, lock=True)
        if superseded:
            db.rollback()
            logger.info(f"{log_prefix} Page {page_number} skipped: a newer attempt replaced this one")
            return False
        for page in pages:
            page.status = JobStatus.PROCESSING
            page.page_job_id = page_job_id
        if pages:
            db.commit()
    except Exception as e:
        logger.error(f"{log_prefix} MySQL update error: {e}")
    finally:
        db.close()
    return True


def mark_page_processing(redis_client, page_job_id: str, parent_job_id: str, page_number: int) -> None:
    redis_client.set_job_status(
        job_id=page_job_id,
        job_type="page",
        status="processing",
        parent_job_id=parent_job_id,
        page_number=page_number,
        started_at=datetime.utcnow(),
    )


def publish_page(result: dict, *, page_job_id: str, parent_job_id: str, page_number: int,
                 stores: PageStores) -> dict:
    """
    Publish a converted page (its public result: no figure markers) and trigger the
    merge when it was the last one. Returns the task's result dict (`completed`, or
    `superseded` when a page retry replaced this attempt; then nothing is stored).

    Raises what the Redis / Elasticsearch writes raise: the caller fails the attempt.
    """
    log_prefix = f"[PAGE JOB {page_job_id}]"
    redis_client = stores.redis_client

    if attempt_superseded(parent_job_id, page_number, page_job_id, session_factory=stores.session_factory):
        # A retry replaced this attempt while it ran: its result must not reach the
        # stores the live attempt writes (ES / MinIO are keyed by page number)
        logger.info(f"{log_prefix} Page {page_number} result discarded: a newer attempt replaced this one")
        return superseded_result(page_job_id, page_number)

    # Store page result in Redis
    redis_client.set_job_result(page_job_id, result)

    # Store page result in Elasticsearch
    markdown_content = result.get("markdown", "")
    metadata = result.get("metadata", {})

    es_success = stores.es_client.store_page_result(
        job_id=parent_job_id,
        page_number=page_number,
        markdown_content=markdown_content,
        metadata=metadata
    )

    # Store page markdown in MinIO
    try:
        minio_client = stores.minio_factory()
        minio_object_name = f"results/{parent_job_id}/page_{page_number:04d}.md"
        minio_client.upload_file(
            bucket_name=minio_client.bucket_results,
            object_name=minio_object_name,
            file_data=markdown_content.encode('utf-8'),
            content_type="text/markdown",
        )
        logger.info(f"{log_prefix} Page {page_number} markdown uploaded to MinIO: {minio_object_name}")
    except Exception as e:
        logger.error(f"{log_prefix} Failed to upload page {page_number} markdown to MinIO: {e}")

    # Update MySQL: Mark page as completed with markdown content
    settled = False
    superseded = False
    all_completed = None  # MySQL's verdict on the merge; None = could not be read
    db = stores.session_factory()
    try:
        # Every row of this page (uq_pages_job_page keeps it to one; a database
        # not migrated yet may still hold an old split retry's duplicate), but only
        # while this is still the page's live attempt
        pages, superseded = attempt_rows(db, parent_job_id, page_number, page_job_id, lock=True)
        for page in pages:
            page.status = JobStatus.COMPLETED
            page.markdown_content = markdown_content
            page.char_count = len(markdown_content)
            page.has_elasticsearch_result = es_success
            page.error_message = None
            page.completed_at = datetime.utcnow()
        if pages:
            db.commit()

        if not superseded:
            settled = stores.recount(db, parent_job_id)
            all_completed = all_pages_completed(db, parent_job_id)
    except Exception as e:
        logger.error(f"{log_prefix} MySQL completion error: {e}")
    finally:
        db.close()
    if superseded:
        logger.info(f"{log_prefix} Page {page_number} result ignored: a newer attempt replaced this one")
        return superseded_result(page_job_id, page_number)
    if settled:
        # The last page to settle was this completion and an earlier page failed
        # for good: the MAIN job is PARTIAL now, purge_source applies
        stores.purge_source(parent_job_id)

    # Mark page job as completed in Redis
    redis_client.set_job_status(
        job_id=page_job_id,
        job_type="page",
        status="completed",
        parent_job_id=parent_job_id,
        page_number=page_number,
        completed_at=datetime.utcnow(),
    )

    logger.info(f"{log_prefix} Page {page_number} completed")

    # Update main job progress: MySQL counts the live attempts; the Redis child
    # list is only the fallback when MySQL could not be read
    total_pages, completed_pages = page_counts(parent_job_id, session_factory=stores.session_factory)
    if not total_pages:
        total_pages = redis_client.get_job_pages_total(parent_job_id)
        completed_pages = redis_client.count_completed_page_jobs(parent_job_id)

    if total_pages and completed_pages:
        # Progress: 20% (download) + 70% (pages) + 10% (merge)
        pages_progress = int((completed_pages / total_pages) * 70)
        main_progress = 20 + pages_progress
        redis_client.update_job_progress(parent_job_id, main_progress)

        logger.info(f"{log_prefix} Main job progress: {main_progress}% ({completed_pages}/{total_pages} pages)")

    # Check if all pages completed - trigger merge. MySQL decides (the cached
    # child list can be expired or name a superseded attempt)
    if all_completed is None:
        all_completed = redis_client.all_page_jobs_completed(parent_job_id)
    if all_completed:
        logger.info(f"{log_prefix} All pages completed - creating merge job")

        merge_job_id = str(uuid4())
        stores.trigger_merge(merge_job_id, parent_job_id)

        redis_client.add_child_job(parent_job_id, "merge", merge_job_id)

    return {"page_job_id": page_job_id, "page_number": page_number, "status": "completed"}


def mark_page_failed(log_prefix: str, page_job_id: str, parent_job_id: str, page_number: int, error_msg: str,
                     *, stores: PageStores, retrying: bool = False) -> None:
    """
    Record a page failure in Redis and MySQL.

    `retrying`: Celery will run the page again, so it waits as PENDING (queued)
    with the error instead of FAILED; the MAIN job is not settled and its original
    cannot be deleted meanwhile. The last attempt marks it FAILED, and once every
    page is terminal the MAIN job becomes PARTIAL (ledger.recount_parent_pages).
    """
    stores.redis_client.set_job_status(
        job_id=page_job_id,
        job_type="page",
        status="queued" if retrying else "failed",
        parent_job_id=parent_job_id,
        page_number=page_number,
        error=error_msg,
        completed_at=None if retrying else datetime.utcnow(),
    )

    db = stores.session_factory()
    try:
        # Every row of this page (uq_pages_job_page keeps it to one; a database
        # not migrated yet may still hold an old split retry's duplicate)
        pages, superseded = attempt_rows(db, parent_job_id, page_number, page_job_id, lock=True)
        if superseded:
            # Nothing to write, and no recount: page -> job is the inverse of the lock order
            # page retry and the ledger take (job -> page)
            db.rollback()
            logger.info(f"{log_prefix} Page {page_number} failure ignored: a newer attempt replaced this one")
            return
        for page in pages:
            page.status = JobStatus.PENDING if retrying else JobStatus.FAILED
            page.error_message = error_msg
        if pages:
            db.commit()

        stores.recount(db, parent_job_id)
    except Exception as e:
        logger.error(f"{log_prefix} MySQL failure update error: {e}")
    finally:
        db.close()
    if not retrying:
        # The last page to settle may have made the MAIN job PARTIAL
        stores.purge_source(parent_job_id)


def send_merge(celery) -> Callable[[str, str], None]:
    """A trigger_merge that queues merge_pages_task by name (no workers.tasks import)."""
    def trigger(merge_job_id: str, parent_job_id: str) -> None:
        celery.send_task(MERGE_TASK_NAME, kwargs={"merge_job_id": merge_job_id, "parent_job_id": parent_job_id})
    return trigger


def default_stores(celery=None, *, redis_client=None, es_client=None, session_factory=None) -> PageStores:
    """
    The stores of a process that is not the local docling worker (worker-remote):
    the shared clients, the ledger recount and a merge queued by name.
    """
    from shared.elasticsearch_client import get_es_client
    from shared.job_source import purge_source_if_requested
    from shared.minio_client import get_minio_client
    from shared.redis_client import get_redis_client

    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    if celery is None:
        from workers.celery_app import celery_app as celery

    def purge(job_id: str) -> None:
        purge_source_if_requested(job_id, session_factory=session_factory, minio_factory=get_minio_client)

    return PageStores(
        session_factory=session_factory,
        redis_client=redis_client or get_redis_client(),
        es_client=es_client or get_es_client(),
        minio_factory=get_minio_client,
        recount=recount_parent_pages,
        purge_source=purge,
        trigger_merge=send_merge(celery),
    )
