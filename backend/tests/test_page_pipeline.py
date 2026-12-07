"""
workers.engines.page_pipeline: the page tail shared by the local and the remote
document_conversion paths (begin_page / publish_page / mark_page_failed).

The local path's behaviour is pinned by test_tasks_page_conversion.py,
test_engine_pages_and_vision.py, test_page_retry_merge.py and
test_merge_expired_page_results.py; here: the pipeline runs on its own (no
workers.tasks), queues the merge by name, and imports nothing heavy.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from shared.database import Base
from shared.models import Job, JobStatus, Page
from workers.engines import page_pipeline

PARENT = "job-parent"
BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture
def Session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def redis_client(fake_redis):
    return fake_redis


def _seed(Session, pages=2, done=()):
    with Session() as db:
        db.add(Job(id=PARENT, user_id=None, job_type="main", status=JobStatus.PROCESSING,
                   source_type="file", total_pages=pages))
        for n in range(1, pages + 1):
            db.add(Page(id=f"row-{n}", job_id=PARENT, page_number=n, page_job_id=f"page-{n}",
                        status=JobStatus.COMPLETED if n in done else JobStatus.PENDING))
        db.commit()


def _stores(Session, redis_client, merges, minio=None):
    minio = minio or SimpleNamespace(bucket_results="results", upload_file=MagicMock())
    es = SimpleNamespace(store_page_result=MagicMock(return_value=True))
    return page_pipeline.PageStores(
        session_factory=Session, redis_client=redis_client, es_client=es, minio_factory=lambda: minio,
        recount=page_pipeline.recount_parent_pages, purge_source=lambda job_id: None,
        trigger_merge=lambda merge_job_id, parent_job_id: merges.append((merge_job_id, parent_job_id)),
    ), es, minio


def test_the_last_page_publishes_everywhere_and_triggers_the_merge(Session, redis_client):
    _seed(Session, pages=2, done=(1,))
    merges = []
    stores, es, minio = _stores(Session, redis_client, merges)

    assert page_pipeline.begin_page("page-2", PARENT, 2, session_factory=Session) is True
    with Session() as db:
        assert db.get(Page, "row-2").status == JobStatus.PROCESSING

    out = page_pipeline.publish_page({"markdown": "# two", "metadata": {"words": 1}}, page_job_id="page-2",
                                     parent_job_id=PARENT, page_number=2, stores=stores)

    assert out == {"page_job_id": "page-2", "page_number": 2, "status": "completed"}
    assert redis_client.get_job_result("page-2")["markdown"] == "# two"
    assert redis_client.get_job_status("page-2")["status"] == "completed"
    es.store_page_result.assert_called_once_with(job_id=PARENT, page_number=2, markdown_content="# two",
                                                 metadata={"words": 1})
    assert minio.upload_file.call_args.kwargs["object_name"] == f"results/{PARENT}/page_0002.md"
    with Session() as db:
        row = db.get(Page, "row-2")
        assert (row.status, row.markdown_content, row.char_count) == (JobStatus.COMPLETED, "# two", 5)
        assert db.get(Job, PARENT).pages_completed == 2
    assert [parent for _, parent in merges] == [PARENT]


def test_a_superseded_attempt_writes_nothing(Session, redis_client):
    _seed(Session, pages=2)
    merges = []
    stores, es, minio = _stores(Session, redis_client, merges)

    assert page_pipeline.begin_page("stale", PARENT, 1, session_factory=Session) is False
    out = page_pipeline.publish_page({"markdown": "x"}, page_job_id="stale", parent_job_id=PARENT,
                                     page_number=1, stores=stores)

    assert out["status"] == "superseded"
    assert redis_client.get_job_result("stale") is None
    es.store_page_result.assert_not_called()
    minio.upload_file.assert_not_called()
    assert merges == []


def test_the_merge_is_queued_by_name_on_the_default_route():
    sent = []
    celery = SimpleNamespace(send_task=lambda name, kwargs: sent.append((name, kwargs)))

    page_pipeline.send_merge(celery)("m-1", PARENT)

    assert sent == [("workers.tasks.merge_pages_task", {"merge_job_id": "m-1", "parent_job_id": PARENT})]
    import workers.tasks as tasks
    assert tasks.merge_pages_task.name == page_pipeline.MERGE_TASK_NAME
    from workers.celery_app import celery_app
    # No explicit route: send_task and .delay both land on the default queue
    assert all(not (pattern == page_pipeline.MERGE_TASK_NAME or (
        pattern.endswith("*") and page_pipeline.MERGE_TASK_NAME.startswith(pattern[:-1])))
        for pattern in (celery_app.conf.task_routes or {}))


def test_tasks_keeps_the_old_names():
    import workers.tasks as tasks

    assert tasks._attempt_rows is page_pipeline.attempt_rows
    assert tasks._all_pages_completed is page_pipeline.all_pages_completed
    for name in ("_page_counts", "_attempt_superseded", "_mark_page_failed", "_recount_parent_pages",
                 "_live_pages", "_run_page_conversion", "_convert_page", "_page_stores"):
        assert callable(getattr(tasks, name))


def test_the_pipeline_imports_no_docling_pdf_library_nor_the_tasks_module():
    probe = (
        "import json, sys\n"
        "import workers.engines.page_pipeline\n"
        "import workers.engines.remote_tasks\n"
        "heavy = ('workers.tasks', 'workers.converter', 'docling', 'pypdf', 'PyPDF2', 'pypdfium2',\n"
        "         'shared.pdf_splitter', 'torch')\n"
        "print(json.dumps([m for m in heavy if m in sys.modules]))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    out = subprocess.run([sys.executable, "-c", probe], cwd=BACKEND, env=env, capture_output=True, text=True,
                         timeout=120)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == []
