"""
A document page on a remote engine (docling-remote, D4): what worker-remote does
for a document_conversion backlog item placed on the ingestify-docling Modal app.
remote._execute keeps the money (claim, deadline, settle, ledger, engine health);
this module keeps the page:

    eligible     only a split page file whose job wants no image assets or figure
                 texts, with the docling flags recorded at the split
                 (dispatch.remote_refusal: assets | needs_page_file | no_flags, and
                 unsized | too_large against the app's 32 MiB request limit);
                 the dispatcher and the claim check both refuse the others, which
                 stay on the local worker
    version      the deployed app must run the local workers' docling (the version
                 requirements-base.txt pins, docling_protocol.DOCLING_VERSION):
                 worker-remote has no docling to ask, and the deploy records what
                 the container announced (meta() -> deployments[...].docling_version)
    begin        page_pipeline.begin_page (MySQL PROCESSING; a superseded attempt
                 stops here) and the page's Redis status; the MAIN job's own status
                 and progress are never touched (they are the split's and the merge's)
    request      the page file's bytes (read from the shared temp volume, fetched back
                 from MinIO's pages bucket when gone), the page's docling flags, the
                 worker's thread count and no document_timeout: the local converter
                 sets none either, and a fixed key keeps the container's converter cache
    deadline     the reservation, but never past the local soft time limit
                 (CONVERSION_TIMEOUT_SECONDS - 30): a page waits no longer remotely
                 than it would on the local worker
    finish       a converted page is published exactly like a local one
                 (page_pipeline.publish_page: Redis, Elasticsearch, MinIO, MySQL,
                 recount, merge trigger by task name); a page the container could not
                 convert (ok=False) gets a catalog code without blaming the engine:
                 PAGE_CONVERSION_FAILED is counted and goes back to the local step
                 (RETRIED_LOCALLY), PAGE_PDF_INVALID fails the page

Imports nothing heavy: no docling, pypdf, workers.tasks or workers.converter.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from shared.config import get_settings
from shared.engines import dispatch
from workers.engines import page_pipeline
from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import docling_protocol

logger = logging.getLogger(__name__)

FEATURE = "document_conversion"
# The local page task's soft time limit is CONVERSION_TIMEOUT_SECONDS - 30 (convert_page_task)
DEADLINE_MARGIN_SECONDS = 30
MIN_DEADLINE_SECONDS = 30
# A page the container reports as not convertible (docling_protocol.ERROR_CODES) -> the
# page's catalog code (shared/error_catalog.py, pt + en)
ITEM_ERROR_CODES = {
    "CONVERSION_FAILED": "PAGE_CONVERSION_FAILED",
    "INVALID_PDF": "PAGE_PDF_INVALID",
}
DEFAULT_ITEM_ERROR = "PAGE_CONVERSION_FAILED"
# docling failed on the page inside the container: as a local conversion failure, the
# attempt counts toward max_attempts and the page goes back to the backlog for the
# local step only (the container's converter may be what failed, not the PDF).
# PAGE_PDF_INVALID stays terminal.
RETRIED_LOCALLY = frozenset({"PAGE_CONVERSION_FAILED"})
FAILED_PAGE_EXCLUDE_MINUTES = 24 * 60
PAGE_FILE_MISSING = "PAGE_FILE_MISSING"
# Catalog codes a remote page can end with (tests check each is bilingual)
CATALOG_CODES = tuple(sorted(set(ITEM_ERROR_CODES.values()) | {DEFAULT_ITEM_ERROR, PAGE_FILE_MISSING}))
# The claim check's refusal reasons (engine_usage.error_code, at most 32 characters)
REFUSED_LOCAL_ONLY = "LOCAL_ONLY_PAGE"
REFUSED_VERSION = "DOCLING_VERSION_MISMATCH"


class Superseded(Exception):
    """A page retry replaced this attempt: nothing of it may be published"""


@dataclass(frozen=True)
class PageItem:
    page_job_id: str
    parent_job_id: str
    page_number: int
    page_file_path: str
    preset: Optional[str]
    flags: Dict[str, bool]

    @property
    def log_prefix(self) -> str:
        return f"[PAGE JOB {self.page_job_id}]"


# --- eligibility --------------------------------------------------------------------------


def local_docling_version() -> str:
    """
    The docling the local workers run: requirements-base.txt's pin, which
    docling_protocol.DOCLING_VERSION mirrors (tests/test_modal_docling_app.py checks it).
    worker-remote has no docling of its own to ask.
    """
    return docling_protocol.DOCLING_VERSION


def version_problem(engine) -> Optional[str]:
    """Why the engine's deployed Docling app does not match the local workers (None when it does)"""
    entry = (getattr(engine, "deployments", None) or {}).get(FEATURE)
    deployed = entry.get("docling_version") if isinstance(entry, dict) else None
    local = local_docling_version()
    if deployed != local:
        return f"its deployed docling is {deployed or 'unknown'}, the local workers run {local}"
    return None


def refusal(payload: Optional[Dict[str, Any]], media_bytes) -> Optional[str]:
    return dispatch.remote_refusal(FEATURE, payload, media_bytes)


def page_of(payload: Optional[Dict[str, Any]]) -> PageItem:
    """The page an item names; a page that only the local worker can run is refused"""
    why = dispatch.page_refusal(payload)
    if why:
        raise EngineError(ErrorCode.INPUT_REJECTED, f"this page runs on local engines only ({why})")
    kwargs = payload["kwargs"]
    try:
        number = int(kwargs["page_number"])
        item = PageItem(page_job_id=str(kwargs["page_job_id"]), parent_job_id=str(kwargs["parent_job_id"]),
                        page_number=number, page_file_path=str(kwargs["page_file_path"]),
                        preset=(kwargs.get("options") or {}).get("docling_preset"),
                        flags={name: bool(payload["flags"][name]) for name in dispatch.PAGE_FLAGS})
    except (KeyError, TypeError, ValueError):
        raise EngineError(ErrorCode.INPUT_REJECTED, "the page item is incomplete") from None
    if number < 1 or not item.page_job_id or not item.parent_job_id:
        raise EngineError(ErrorCode.INPUT_REJECTED, "the page item is incomplete")
    return item


# --- the page's input ---------------------------------------------------------------------


def _missing(page: PageItem) -> EngineError:
    from shared import error_catalog

    message = error_catalog.describe(PAGE_FILE_MISSING, page=page.page_number)[0]
    return EngineError(ErrorCode.INPUT_REJECTED, f"{PAGE_FILE_MISSING}: {message}")


def resolve_page(page: PageItem, session_factory=None, minio_factory=None) -> Path:
    """
    The page file, which must sit in its own job's temp directory. A file gone from
    the temp volume is fetched back from the pages bucket the split uploaded it to.
    """
    base = (Path(get_settings().temp_storage_path) / page.parent_job_id).resolve()
    path = Path(page.page_file_path).resolve()
    if not path.is_relative_to(base) or path.suffix.lower() != ".pdf":
        raise EngineError(ErrorCode.INPUT_REJECTED, "the page file is not in its job directory")
    if path.is_file():
        return path
    object_name = _minio_page_path(page, session_factory)
    if not object_name:
        raise _missing(page)
    if minio_factory is None:
        from shared.minio_client import get_minio_client as minio_factory
    minio = minio_factory()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        minio.download_file(minio.bucket_pages, object_name, file_path=str(path))
    except Exception as e:  # noqa: BLE001 - the object is gone too: as if never uploaded
        logger.warning(f"{page.log_prefix} Page file not in MinIO either: {type(e).__name__}")
        raise _missing(page) from None
    if not path.is_file():
        raise _missing(page)
    return path


def _minio_page_path(page: PageItem, session_factory=None) -> Optional[str]:
    from shared.models import Page

    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    db = session_factory()
    try:
        row = db.query(Page).filter(Page.job_id == page.parent_job_id, Page.page_number == page.page_number) \
            .order_by(Page.created_at).first()
        return row.minio_page_path if row is not None else None
    finally:
        db.close()


def media(path: Path):
    """The page's bytes, loaded inside the adapter's upload slot"""
    return path.read_bytes


def filename(page: PageItem) -> str:
    """The page file's own name (the metadata title is its stem, as the local converter's)"""
    name = Path(page.page_file_path).name
    if docling_protocol._FILENAME.match(name) and len(name) <= docling_protocol.MAX_FILENAME_CHARS:
        return name
    return f"page_{page.page_number:04d}.pdf"


def request_options(page: PageItem) -> Dict[str, Any]:
    """
    What the container converts with: the page's flags (decided at the split, like
    get_converter), no picture images (refused above), docling's own images_scale,
    the local worker's thread count and no document_timeout (the local converter sets
    none). num_threads and document_timeout are part of the container's converter
    key, so both stay fixed for every page.
    """
    threads = min(max(int(get_settings().docling_num_threads or docling_protocol.DEFAULT_NUM_THREADS), 1),
                  docling_protocol.MAX_THREADS)
    return {**page.flags, "picture_images": False, "images_scale": None, "num_threads": threads,
            "document_timeout": None, "filename": filename(page)}


def spawn_extra(engine) -> Dict[str, Any]:
    configured = int((getattr(engine, "config", None) or {}).get("max_input_bytes") or 0)
    limit = min(configured, docling_protocol.MAX_PDF_BYTES) if configured else docling_protocol.MAX_PDF_BYTES
    return {"max_media_bytes": limit}


def deadline_seconds(budget_seconds: float) -> float:
    """The reservation's time, never past the local soft time limit of a page"""
    ceiling = max(float(get_settings().conversion_timeout_seconds) - DEADLINE_MARGIN_SECONDS, MIN_DEADLINE_SECONDS)
    return min(float(budget_seconds), ceiling)


# --- begin / finish -----------------------------------------------------------------------


def begin(page: PageItem, *, session_factory, redis_client) -> None:
    """MySQL PROCESSING (raises Superseded when a page retry replaced this attempt) and the page's Redis status"""
    if session_factory is None:
        from shared.database import SessionLocal as session_factory
    if not page_pipeline.begin_page(page.page_job_id, page.parent_job_id, page.page_number,
                                    session_factory=session_factory):
        raise Superseded(page.page_job_id)
    try:
        page_pipeline.mark_page_processing(redis_client, page.page_job_id, page.parent_job_id, page.page_number)
    except Exception as e:  # noqa: BLE001 - Redis is a cache
        logger.warning(f"{page.log_prefix} Could not mirror processing: {e}")


def stores(*, celery, session_factory, redis_client, es_client) -> page_pipeline.PageStores:
    return page_pipeline.default_stores(celery, redis_client=redis_client, es_client=es_client,
                                        session_factory=session_factory)


def item_error(page: PageItem, output: Dict[str, Any]) -> Tuple[str, str]:
    """(catalog code, message) of a page the container could not convert"""
    from shared import error_catalog

    error = output.get("error") or {}
    code = ITEM_ERROR_CODES.get(error.get("code"), DEFAULT_ITEM_ERROR)
    message = error_catalog.describe(code, page=page.page_number)[0]
    detail = (error.get("message") or "").strip()
    return code, (f"{message} ({detail[:300]})" if detail else message)


def finish(page: PageItem, output: Dict[str, Any], page_stores: page_pipeline.PageStores) -> Optional[Tuple[str, str]]:
    """
    Publish the converted page like the local task. None when it completed;
    (code, message) when the container reported the page as not convertible (the
    caller settles it through the backlog: RETRIED_LOCALLY codes go back to the
    local step, the others fail the page). Raises Superseded when a page retry
    replaced this attempt while it ran: nothing was published.
    """
    if not output.get("ok"):
        return item_error(page, output)
    if output.get("docling_version") != local_docling_version():
        # The deploy and the claim checked it; a container that answers another version is broken
        raise EngineError(ErrorCode.INTERNAL, f"the container converted with docling {output.get('docling_version')}, "
                                              f"not {local_docling_version()}")
    result = {"markdown": output["markdown"], "metadata": dict(output["metadata"])}
    published = page_pipeline.publish_page(result, page_job_id=page.page_job_id, parent_job_id=page.parent_job_id,
                                           page_number=page.page_number, stores=page_stores)
    if (published or {}).get("status") == "superseded":
        raise Superseded(page.page_job_id)
    return None
