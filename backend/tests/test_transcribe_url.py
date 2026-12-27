"""
POST /transcribe/url (spec 0029): the job it creates, the one it gives back, and where the
query of the URL may be. Same worlds as test_key_scope.py (SQLite and InnoDB); what only
InnoDB can show, two requests at the same time, is in test_transcribe_url_lock.py.
"""

import json
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from api import transcribe_url_routes as url_routes
from shared.config import get_settings
from shared.database import Base
from shared.models import APIKey, Folder, Job, JobStatus, Project
from shared.redis_client import RedisClient
from tests.test_key_scope import OTHER, OWNER, PLAIN, SCOPED, code, engine, world  # noqa: F401

SECRET = "sig-0123456789"
URL = f"https://media.example.com/aulas/Aula%203.mp4?X-Signature={SECRET}#t={SECRET}"
BARE = "https://media.example.com/aulas/Aula%203.mp4"
HOOK = "https://93.184.216.34/hook"


@pytest.fixture
def api(world, monkeypatch, fake_redis):  # noqa: F811
    published = []
    monkeypatch.setattr(url_routes, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr("workers.celery_app.celery_app.send_task",
                        lambda name, **message: published.append((name, message)))

    def ask(headers=PLAIN, **body):
        # json.dumps escapes half of an emoji; the client's own encoder refuses it
        return world.request("POST", "/transcribe/url", headers={**headers, "Content-Type": "application/json"},
                             content=json.dumps({"url": URL, "project_id": "proj", **body}))

    def created(**kw):
        answer = ask(**kw)
        assert answer.status_code == 200 and answer.json()["duplicate"] is False, answer.text
        return answer.json()["job_id"]

    def edit(job_id, **columns):
        with world.Session() as db:
            for name, value in columns.items():
                setattr(db.get(Job, job_id), name, value)
            db.commit()

    def rows():
        with world.engine.connect() as conn:
            return {t.name: sorted(map(str, conn.execute(select(t)))) for t in Base.metadata.sorted_tables
                    if t.name != "api_keys"}  # authenticating stamps them

    return SimpleNamespace(ask=ask, created=created, edit=edit, rows=rows, published=published, world=world,
                           redis=fake_redis)


def _job(api, job_id):
    with api.world.Session() as db:
        job = db.get(Job, job_id)
        assert job is not None
        job.configuration_row, job.tags
        return job


# --- the job ----------------------------------------------------------------------------


@pytest.mark.parametrize("headers", [PLAIN, SCOPED])
def test_the_job_is_a_transcription_from_its_creation(api, headers):
    job_id = api.created(headers=headers, tags=["Aula"], purge_source=True, output_format="SRT")

    job = _job(api, job_id)
    assert (job.user_id, job.project_id, job.source_type, job.status) == (OWNER, "proj", "audio", JobStatus.PENDING)
    assert (job.name, job.filename, job.source_url) == ("Aula 3.mp4", "Aula 3.mp4", BARE)
    assert (job.minio_upload_path, job.file_checksum, job.file_size_bytes, job.mime_type) == (None,) * 4
    assert job.transcription_profile and job.transcription_profile_hash
    assert job.purge_source is True and list(job.tags) == ["aula"]
    assert job.configuration_row.options == {"output_format": "srt", "purge_source": True}
    assert api.world.get(f"/jobs/{job_id}", headers).status_code == 200
    assert job_id in {j["job_id"] for j in api.world.get("/jobs?kind=transcription", headers).json()["jobs"]}


def test_the_worker_gets_the_job_and_the_options_without_the_url(api):
    job_id = api.created(language="pt", include_timestamps=False)

    [(name, message)] = api.published
    assert name == "workers.media_download.download_media"
    assert message["queue"] == get_settings().media_queue
    assert set(message) == {"queue", "kwargs"} and set(message["kwargs"]) == {"job_id", "options"}
    assert message["kwargs"]["job_id"] == job_id
    options = message["kwargs"]["options"]
    assert (options["is_audio"], options["media_kind"], options["language"], options["include_timestamps"]) == (
        True, "audio", "pt", False)
    assert api.redis.client.get(f"job:{job_id}:media_url") in (URL, URL.encode())
    assert 0 < api.redis.client.ttl(f"job:{job_id}:media_url") <= 6 * 3600


@pytest.mark.parametrize("url, filename", [
    ("https://media.example.com/", "media.example.com"), ("https://media.example.com?file=a.mp3", "media.example.com"),
    ("https://media.example.com/a/b%2F..%2Fc.mp3", "c.mp3"), ("https://media.example.com/dir/", "dir"),
])
def test_the_name_comes_from_the_path_or_the_host(api, url, filename):
    assert _job(api, api.created(url=url)).filename == filename
    assert _job(api, api.created(url=url, name="Minha aula", include_timestamps=False)).name == "Minha aula"


def test_a_url_of_the_longest_length_fits_the_columns(api):
    url = "https://media.example.com/" + "a" * (2048 - 26)
    job = _job(api, api.created(url=url))
    assert len(url) == 2048 and job.source_url == url and len(job.filename) == 255


def test_the_query_stays_out_of_everything_but_its_key(api, caplog):
    with caplog.at_level(logging.DEBUG):
        first = api.ask()
        answers = [first, api.ask(), api.world.get(f"/jobs/{first.json()['job_id']}", PLAIN),
                   api.world.get("/jobs", PLAIN)]
    assert all(a.status_code == 200 and SECRET not in a.text for a in answers)
    assert SECRET not in str(api.rows()) and SECRET not in json.dumps(api.published)
    assert SECRET not in caplog.text
    kept = [k for k in map(lambda k: k.decode() if isinstance(k, bytes) else k, api.redis.client.keys("*"))
            if api.redis.client.type(k) in ("string", b"string") and SECRET in str(api.redis.client.get(k))]
    assert kept == [f"job:{first.json()['job_id']}:media_url"]


# --- refusals ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "", "aula.mp3", "ftp://media.example.com/a.mp3", "file:///etc/passwd", "https://", "https:///a.mp3",
    "https://user:pass@media.example.com/a.mp3", "https://:pass@media.example.com/a.mp3", "https://media:port/a.mp3",
    "https://[::1/a.mp3", "https://media.example.com/a b.mp3", "https://media.example.com/a\n.mp3",
    "https://media.example.com/" + "a" * (2049 - 26),
])
def test_an_invalid_url_is_refused_and_nothing_is_written(api, url):
    before = api.rows()
    answer = api.ask(url=url, project_id=None, project="Projeto novo")
    assert code(answer) == (422, "INVALID_MEDIA_URL")
    assert api.rows() == before and api.published == []


@pytest.mark.parametrize("body, expected", [
    ({"output_format": "pdf"}, "INVALID_OUTPUT_FORMAT"), ({"language": "xx"}, "AUDIO_LANGUAGE_INVALID"),
    ({"callback_url": "http://redis"}, "INVALID_CALLBACK_URL"), ({"tags": ["x" * 51]}, "INVALID_TAGS"),
    ({"service_tier": "fast"}, "SERVICE_TIER_INVALID"),
])
def test_a_refused_option_does_not_create_the_project(api, body, expected):
    before = api.rows()
    answer = api.ask(project_id=None, project="Projeto novo", **body)
    assert code(answer) == (422, expected)
    assert api.rows() == before


@pytest.mark.parametrize("body", [
    {"unknown": 1}, {"tags": ["\ud83d"]}, {"output_format": "\ud83d"}, {"name": "a\ud83d"},
    {"min_speakers": 0}, {"name": "x" * 1001}, {"diarize": {"a": 1}}, {"url": [URL]},
])
def test_a_validation_error_does_not_repeat_the_body(api, body, caplog):
    with caplog.at_level(logging.DEBUG):
        answer = api.ask(**body)
    assert answer.status_code == 422 and answer.json()["code"] == "VALIDATION_ERROR"
    assert answer.json()["detail"][0]["loc"][0] == "body" and answer.json()["detail"][0]["msg"]
    assert SECRET not in answer.text and SECRET not in caplog.text


def test_a_body_without_the_url_does_not_come_back(api):
    answer = api.world.request("POST", "/transcribe/url", headers=PLAIN, json={"urll": URL})
    assert answer.status_code == 422 and SECRET not in answer.text


@pytest.mark.parametrize("body, expected", [
    ({"project_id": "nope"}, "PROJECT_NOT_FOUND"), ({"folder_id": "nope"}, "FOLDER_NOT_FOUND"),
])
@pytest.mark.parametrize("headers", [PLAIN, SCOPED])
def test_an_unknown_place_is_a_404_with_a_code(api, headers, body, expected):
    answer = api.ask(headers=headers, **body)
    assert code(answer) == (404, expected)


def test_a_scoped_key_creates_no_project_and_another_user_reaches_none(api):
    before = api.rows()
    answer = api.ask(headers=SCOPED, project_id=None, project="Projeto novo")
    assert code(answer) == (404, "PROJECT_NOT_FOUND")
    with api.world.Session() as db:
        db.get(Project, "proj").user_id = OTHER
        db.commit()
    assert code(api.ask()) == (404, "PROJECT_NOT_FOUND")
    assert api.published == [] and api.rows()["jobs"] == before["jobs"]


def test_refusals_that_are_plain_text_elsewhere_have_a_code(api, monkeypatch):
    answer = api.world.request("POST", "/transcribe/url", content='{"url": "Reuni\u00f5es"}'.encode("latin-1"),
                               headers={**PLAIN, "Content-Type": "application/json"})
    assert code(answer) == (400, "VALIDATION_ERROR")

    def database_down(*a, **kw):
        raise HTTPException(status_code=503, detail="Banco de dados indisponível")

    monkeypatch.setattr(url_routes, "resolve_upload_location", database_down)
    assert code(api.ask(project_id=None, project="Projeto novo")) == (503, "DATABASE_UNAVAILABLE")


def test_a_url_sent_as_the_name_of_a_field_does_not_come_back(api):
    answer = api.ask(**{URL: 1, "unknown": 1})
    assert answer.status_code == 422 and SECRET not in answer.text
    assert sorted(error["loc"][-1] for error in answer.json()["detail"]) == ["?", "unknown"]


def test_the_place_of_a_request_without_one(api):
    assert code(api.ask(project_id=None)) == (422, "PROJECT_REQUIRED")
    with api.world.Session() as db:
        for key in db.query(APIKey):
            key.project_id = "proj"
        db.commit()
    for headers in (PLAIN, SCOPED):
        assert _job(api, api.created(headers=headers, project_id=None, language="pt" if headers is PLAIN else "en")
                    ).project_id == "proj"


def test_a_folder_of_another_user_is_not_found(api):
    with api.world.Session() as db:
        db.add(Project(id="theirs", user_id=OTHER, name="T", name_key="t"))
        db.flush()
        db.add(Folder(id="their-folder", project_id="theirs", user_id=OTHER, name="F", name_key="f"))
        db.commit()
    assert code(api.ask(folder_id="their-folder")) == (404, "FOLDER_NOT_FOUND")
    assert api.published == []


def test_an_empty_output_format_is_the_default(api):
    assert _job(api, api.created(output_format="")).configuration_row.options["output_format"] == "markdown"


def test_without_a_credential_or_with_transcription_off(api, monkeypatch):
    answer = api.ask(headers={})
    assert code(answer) == (401, "NOT_AUTHENTICATED")
    monkeypatch.setattr(get_settings(), "enable_audio_transcription", False)
    answer = api.ask()
    assert code(answer) == (503, "TRANSCRIPTION_DISABLED")


def test_the_requests_of_a_scoped_key_count_against_its_jobs_per_hour(api, monkeypatch, fake_redis):
    """Also the one that got its job back; the owner's other key is not limited"""
    monkeypatch.setattr("shared.rate_limit.get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(get_settings(), "api_key_jobs_per_hour", 2)
    job_id = api.created(headers=SCOPED)
    assert api.ask(headers=SCOPED).json()["job_id"] == job_id

    refused = api.ask(headers=SCOPED, language="pt")

    assert code(refused) == (429, "REQUEST_RATE_LIMITED") and int(refused.headers["Retry-After"]) > 0
    assert len(api.published) == 1
    assert api.ask(language="pt").status_code == 200


# --- the same request again -----------------------------------------------------------------

FULL = {"output_format": "srt", "tags": ["a", "b"], "callback_url": HOOK, "purge_source": True}


@pytest.mark.parametrize("headers", [PLAIN, SCOPED])
@pytest.mark.parametrize("asked", [{}, FULL])
def test_the_same_request_gets_the_job_back_untouched(api, headers, asked):
    job_id = api.created(**asked)
    api.redis.client.flushall()  # nothing of the answer may depend on it
    before = api.rows()

    answer = api.ask(headers=headers, **asked).json()

    assert (answer["job_id"], answer["duplicate"]) == (job_id, True)
    assert api.rows() == before and len(api.published) == 1 and api.redis.client.keys("*") == []


@pytest.mark.parametrize("other", [
    {"url": URL.replace(SECRET + "#", "another#")}, {"language": "pt"}, {"include_timestamps": False},
    {"include_word_timestamps": True}, {"output_format": "vtt"}, {"tags": ["new"]}, {"callback_url": HOOK},
    {"purge_source": True},
])
def test_a_request_for_something_else_gets_its_own_job(api, other):
    job_id = api.created()
    assert api.created(**other) != job_id


def test_the_name_the_folder_and_the_tier_do_not_make_another_request(api, monkeypatch):
    monkeypatch.setattr(get_settings(), "engine_service_tiers_enabled", True)
    with api.world.Session() as db:
        db.add(Folder(id="new-folder", project_id="proj", user_id=OWNER, name="N", name_key="n"))
        db.commit()
    job_id = api.created(service_tier="flex", folder_id="new-folder", name="Primeiro")
    job = _job(api, job_id)
    assert (job.service_tier, job.folder_id, job.name) == ("flex", "new-folder", "Primeiro")

    answer = api.ask(name="Segundo", service_tier="standard").json()

    assert (answer["job_id"], answer["duplicate"]) == (job_id, True)
    job = _job(api, job_id)
    assert (job.service_tier, job.folder_id, job.name) == ("flex", "new-folder", "Primeiro")


def test_a_request_that_keeps_the_original_is_not_answered_by_a_job_that_deletes_it(api):
    assert api.created(purge_source=True) != api.created()


@pytest.mark.parametrize("status, minutes, answers", [
    (JobStatus.PENDING, 90, True), (JobStatus.PROCESSING, 90, True), (JobStatus.COMPLETED, 9, True),
    (JobStatus.COMPLETED, 11, False), (JobStatus.FAILED, 0, False), (JobStatus.CANCELLED, 0, False),
])
def test_which_jobs_still_answer(api, status, minutes, answers):
    job_id = api.created()
    api.edit(job_id, status=status, created_at=datetime.utcnow() - timedelta(minutes=minutes))
    answer = api.ask().json()
    assert (answer["job_id"] == job_id, answer["duplicate"]) == (answers, answers)


def test_a_job_of_another_project_does_not_answer(api):
    with api.world.Session() as db:
        db.add(Project(id="proj2", user_id=OWNER, name="Q", name_key="q"))
        db.commit()
    assert api.created() != api.created(project_id="proj2")


# --- the queue or Redis is down ----------------------------------------------------------------


@pytest.mark.parametrize("broken", ["save", "publish"])
def test_a_job_that_could_not_be_queued_fails_and_the_next_request_creates_another(api, monkeypatch, broken, caplog):
    with monkeypatch.context() as down:
        if broken == "save":
            down.setattr(url_routes, "save_media_url", lambda *a: False)
        else:
            def refuse(*a, **kw):
                raise ConnectionError(f"broker down {SECRET}")
            down.setattr("workers.celery_app.celery_app.send_task", refuse)
        answer = api.ask()

    assert code(answer) == (503, "QUEUE_UNAVAILABLE")
    with api.world.Session() as db:
        [job] = db.query(Job).filter(Job.operation_key.isnot(None)).all()
        assert job.status == JobStatus.FAILED and job.error_message and job.completed_at
        assert api.redis.client.get(f"job:{job.id}:media_url") is None
    assert SECRET not in caplog.text
    assert api.created() != job.id


@pytest.mark.parametrize("taken", [
    {"status": JobStatus.PROCESSING}, {"status": JobStatus.PENDING, "minio_upload_path": "audio/x/source.mp3"}])
def test_a_job_a_worker_already_took_goes_on(api, monkeypatch, taken):
    """The publication reported an error, and the message was delivered all the same"""
    def deliver_and_break(name, kwargs, **kw):
        api.edit(kwargs["job_id"], **taken)
        raise ConnectionError("lost while waiting for the answer")

    monkeypatch.setattr("workers.celery_app.celery_app.send_task", deliver_and_break)
    job_id = api.created()

    assert api.redis.client.get(f"job:{job_id}:media_url") in (URL, URL.encode())
    seen = api.world.get(f"/jobs/{job_id}", PLAIN).json()
    assert seen["status"] != "failed" and not seen["error"]


def test_a_redis_that_does_not_answer_is_waited_for_once(api, monkeypatch):
    calls = []

    class Down:
        def __getattr__(self, name):
            def call(*a, **kw):
                calls.append(name)
                raise ConnectionError("timed out")
            return call

    monkeypatch.setattr(url_routes, "get_redis_client", lambda: RedisClient(client=Down()))
    assert code(api.ask()) == (503, "QUEUE_UNAVAILABLE")
    assert len(calls) == 1 and api.published == []
    with api.world.Session() as db:
        assert db.query(Job.status).filter(Job.operation_key.isnot(None)).scalar() == JobStatus.FAILED
