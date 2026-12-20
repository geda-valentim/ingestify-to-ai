"""GET /jobs/{id}/result after the Redis status expired (24 h): the MySQL row answers.

A client that reuses an old job (e.g. by tag) used to get completed from GET /jobs/{id}
and then 404 JOB_NOT_FOUND_OR_EXPIRED from /result, with the Markdown still in
Elasticsearch.
"""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import workers.celery_app  # noqa: F401  (import order used by the worker; avoids a circular import)
from api import routes
from shared.models import JobStatus

JOB_ID = "3f1c9a2e-0000-4000-8000-0000000000aa"
USER = SimpleNamespace(id="user-1")


class ExpiredRedis:
    def get_job_status(self, job_id):
        return None

    def get_job_output_format(self, job_id):
        return None

    def get_job_result(self, job_id):
        return None


class FakeDB:
    def query(self, model):
        return self

    def filter(self, *args):
        return self

    def first(self):
        return None

    def get(self, model, key):
        return None


def job(status, error=None):
    return SimpleNamespace(
        id=JOB_ID, status=status, job_type="MAIN", progress=0, error_message=error,
        source_type="file", configuration_row=None, transcription_profile=None,
        completed_at=None, minio_result_path=None,
    )


@pytest.fixture
def backend(monkeypatch):
    def setup(es_result):
        monkeypatch.setattr(routes, "get_redis_client", lambda: ExpiredRedis())
        monkeypatch.setattr(routes, "get_es_client",
                            lambda: SimpleNamespace(get_job_result=lambda job_id: es_result))
        monkeypatch.setattr(routes, "_image_result_kind", lambda owned: None)
        import shared.live.lifecycle as lifecycle
        monkeypatch.setattr(lifecycle, "available", lambda db: False)
    return setup


def get_result(owned):
    return asyncio.run(routes.get_job_result(JOB_ID, format_=None, current_user=USER,
                                             owned_job=owned, db=FakeDB()))


def test_completed_job_serves_markdown_from_elasticsearch_after_redis_expiry(backend):
    backend({"markdown_content": "# Edital", "metadata": {"format": "pdf", "size_bytes": 10}})
    response = get_result(job(JobStatus.COMPLETED))
    body = response if isinstance(response, dict) else response.model_dump()
    assert body["result"]["markdown"] == "# Edital"
    assert body["status"] == "completed"


def test_completed_job_without_any_stored_result_is_result_not_found(backend):
    backend(None)
    with pytest.raises(HTTPException) as err:
        get_result(job(JobStatus.COMPLETED))
    assert err.value.status_code == 404
    assert err.value.detail["code"] == "RESULT_NOT_FOUND"


def test_failed_job_reports_its_error_after_redis_expiry(backend):
    backend(None)
    with pytest.raises(HTTPException) as err:
        get_result(job(JobStatus.FAILED, error="boom"))
    assert err.value.status_code == 500
    assert err.value.detail["code"] == "JOB_FAILED"


def test_unknown_job_is_still_not_found_or_expired(backend):
    backend(None)
    with pytest.raises(HTTPException) as err:
        get_result(None)
    assert err.value.status_code == 404
