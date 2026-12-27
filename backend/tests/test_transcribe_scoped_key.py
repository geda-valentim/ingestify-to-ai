"""
POST /transcribe with a scoped API key (spec 0028): it creates jobs, and it changes
nothing that already exists. Same worlds as test_key_scope.py (SQLite and InnoDB).
"""

import hashlib
import json
import shutil
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from api import routes
from shared.config import get_settings
from shared.database import Base
from shared.job_source import purge_requested
from shared.models import Folder, Job, JobStatus, Project
from shared.tags import set_job_tags
from tests.test_key_scope import (  # noqa: F401  (fixtures: engine, world)
    JOB_ROUTES, OTHER, OWNER, PLAIN, SCOPED, code, engine, world,
)
from workers import tasks, webhook_tasks

AUDIO = b"ID3 the same bytes"
HOOK = "https://93.184.216.34/hook"
FULL = {"output_format": "srt", "tags": "a,b", "callback_url": HOOK, "purge_source": "true"}


@pytest.fixture
def api(world, monkeypatch, tmp_path, fake_redis):  # noqa: F811
    minio = SimpleNamespace(bucket_audio="audio", calls=[])
    minio.upload_file = lambda **kw: minio.calls.append(("upload", kw["object_name"]))
    minio.delete_file = lambda bucket, name: minio.calls.append(("delete", name)) or True
    hooks = []
    monkeypatch.setattr(routes.settings, "temp_storage_path", str(tmp_path))
    monkeypatch.setattr(routes, "get_minio_client", lambda: minio)
    monkeypatch.setattr(routes, "SessionLocal", world.Session)
    monkeypatch.setattr(tasks.process_conversion, "apply_async", lambda **kw: None)
    monkeypatch.setattr(webhook_tasks.deliver_webhook, "apply_async", lambda args, **kw: hooks.append(args))

    def ask(headers=SCOPED, location=None, **data):
        return world.request("POST", "/transcribe", headers=headers, data={**(location or {"project_id": "proj"}), **data},
                             files={"file": ("a.mp3", AUDIO, "audio/mpeg")})

    def created(**kw):
        body = ask(**kw).json()
        assert body["duplicate"] is False, body
        return body["job_id"]

    def edit(job_id, tags=None, **columns):
        with world.Session() as db:
            job = db.get(Job, job_id)
            for name, value in columns.items():
                setattr(job, name, value)
            if tags:
                set_job_tags(job, tags)
            db.commit()

    def snapshot():
        """Every row (but the keys': authenticating stamps them), Redis, MinIO and disk"""
        with world.engine.connect() as conn:
            rows = {t.name: sorted(map(str, conn.execute(select(t)))) for t in Base.metadata.sorted_tables
                    if t.name != "api_keys"}
        client = fake_redis.client
        read = {"string": client.get, "set": client.smembers, "hash": client.hgetall,
                "list": lambda k: client.lrange(k, 0, -1)}
        cache = {}
        for key in client.keys("*"):
            kind = client.type(key)
            cache[key] = read[kind.decode() if isinstance(kind, bytes) else kind](key)
        files = sorted(str(p) for p in tmp_path.rglob("*") if p.is_file())
        return rows, cache, list(minio.calls), list(hooks), files

    return SimpleNamespace(ask=ask, created=created, edit=edit, snapshot=snapshot, world=world, redis=fake_redis,
                           minio=minio.calls, hooks=hooks, local=tmp_path / "audio")


def test_the_key_creates_a_job_and_reads_it(api):
    job_id = api.created()
    with api.world.Session() as db:
        job = db.get(Job, job_id)
        assert (job.user_id, job.project_id, job.source_type) == (OWNER, "proj", "audio")
    for headers in (SCOPED, PLAIN):
        assert api.world.get(f"/jobs/{job_id}", headers).status_code == 200
    assert job_id in {j["job_id"] for j in api.world.get("/jobs").json()["jobs"]}


def test_without_the_marker_column_the_key_still_creates_and_names_no_job(api):
    first = api.created(headers=PLAIN)
    with api.world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
    answer = api.ask()
    assert answer.json()["duplicate"] is False and first not in answer.text


def test_any_other_key_works_without_the_two_columns(api):
    with api.world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
        conn.execute(text("ALTER TABLE api_keys DROP COLUMN scope"))
    job_id = api.created(headers=PLAIN)
    assert api.ask(PLAIN).json()["job_id"] == job_id
    assert api.ask().status_code == 401


# -- a file already sent ---------------------------------------------------------------


@pytest.mark.parametrize("status", [JobStatus.PENDING, JobStatus.COMPLETED])
def test_the_same_request_again_returns_the_job_and_writes_nothing(api, status):
    job_id = api.created(**FULL)
    api.edit(job_id, status=status)
    before = api.snapshot()
    again = api.ask(**FULL).json()
    assert (again["job_id"], again["duplicate"]) == (job_id, True)
    assert api.snapshot() == before
    # An unscoped key asking for something else does change it: the snapshot would show it
    assert api.ask(PLAIN, **{**FULL, "tags": "c"}).json()["job_id"] == job_id
    assert api.snapshot() != before


def test_the_same_request_from_any_other_key_updates_the_job(api):
    """Each effect on its own: what a repeated file always did, for a session and an unscoped key"""
    job_id = api.created(output_format="srt", tags="a", callback_url=HOOK)
    api.edit(job_id, status=JobStatus.COMPLETED)
    with api.world.Session() as db:
        original = db.get(Job, job_id).minio_upload_path
    assert original and list((api.local / job_id).iterdir())
    api.hooks.clear()

    asked = {"output_format": "vtt", "tags": "b", "callback_url": HOOK + "2", "purge_source": "true"}
    assert api.ask(PLAIN, **asked).json()["job_id"] == job_id
    with api.world.Session() as db:
        job = db.get(Job, job_id)
        assert set(job.tags) == {"a", "b"}
        assert job.callback_url == HOOK + "2"
        assert [(job_id, job.webhook_state["delivery_id"])] == api.hooks
        assert job.minio_upload_path is None and job.source_deleted_at is not None
    assert api.redis.get_job_output_format(job_id) == "vtt"
    assert api.minio[-1] == ("delete", original) and not (api.local / job_id).exists()


def test_a_repetition_does_not_send_again_a_webhook_that_failed(api):
    job_id = api.created(**FULL)
    api.edit(job_id, status=JobStatus.COMPLETED)
    with api.world.Session() as db:
        failed = {**db.get(Job, job_id).webhook_state, "status": "failed"}
    api.edit(job_id, webhook_state=failed)
    api.hooks.clear()
    before = api.snapshot()
    assert api.ask(**FULL).json()["job_id"] == job_id
    assert api.hooks == [] and api.snapshot() == before
    assert api.ask(PLAIN, **FULL).json()["job_id"] == job_id
    assert len(api.hooks) == 1  # any other key does


def test_a_plain_repetition_needs_only_what_it_asks_for(api):
    job_id = api.created(tags="a,b", callback_url=HOOK)
    for data in ({}, {"tags": "b"}, {"output_format": "markdown"}):
        assert api.ask(**data).json()["job_id"] == job_id, data


@pytest.mark.parametrize("change", [{"tags": "a,new"}, {"output_format": "vtt"}, {"purge_source": "true"},
                                    {"callback_url": HOOK + "2"}], ids=lambda c: next(iter(c)))
def test_a_request_that_would_change_the_job_creates_another(api, change):
    first = api.created(output_format="srt", tags="a", callback_url=HOOK)
    api.edit(first, status=JobStatus.COMPLETED)

    def stored():
        with api.world.Session() as db:
            job = db.get(Job, first)
            return ({c.name: getattr(job, c.name) for c in Job.__table__.c if c.name != "is_transcription"},
                    job.tags, api.redis.get_job_output_format(first))

    before = stored()
    asked = {"output_format": "srt", **change}
    second = api.created(**asked)
    assert second != first and stored() == before
    # The new job answers the next one: a retry does not pay for the transcription again
    assert api.ask(**asked).json()["job_id"] == second
    assert stored() == before


def test_every_candidate_is_compared_not_only_the_latest(api):
    older = api.created(output_format="srt")
    newer = api.created(output_format="vtt")
    assert api.ask(output_format="srt").json()["job_id"] == older
    assert api.ask(output_format="vtt").json()["job_id"] == newer


def test_an_unknown_format_counts_as_different(api):
    job_id = api.created()
    api.redis.client.delete(f"job:{job_id}:output_format")
    assert api.created() != job_id


def test_a_job_asked_to_delete_its_original_is_not_reused_to_keep_it(api):
    gone = api.created(**FULL)
    answer = api.ask(output_format="srt").json()
    assert answer["duplicate"] is False and gone in answer["message"]


def test_a_job_that_lost_its_original_is_not_reused_to_keep_it(api):
    """Deleted by DELETE /jobs/{id}/source: the job was never asked to delete it"""
    gone = api.created()
    shutil.rmtree(api.local / gone)
    api.edit(gone, status=JobStatus.COMPLETED, minio_upload_path=None, source_deleted_at=datetime.utcnow())
    with api.world.Session() as db:
        assert not purge_requested(db.get(Job, gone))
    answer = api.ask().json()
    assert answer["duplicate"] is False and gone in answer["message"]


@pytest.mark.parametrize("project", ["proj", None], ids=["same project", "another place"])
def test_a_job_the_key_cannot_read_is_neither_returned_nor_named(api, project):
    """What /upload left there, once an unscoped key repeated the file: only its kind excludes it"""
    hidden = api.created(headers=PLAIN, **FULL)
    api.edit(hidden, source_type="file", project_id=project, status=JobStatus.COMPLETED)
    unknown = api.world.job(JOB_ROUTES[0], "unknown")
    assert (api.world.get(f"/jobs/{hidden}").status_code, unknown.status_code) == (404, 404)
    if project:
        assert api.ask(PLAIN, **FULL).json()["job_id"] == hidden
    for asked in (FULL, {"output_format": "vtt"}):
        answer = api.ask(**asked)
        assert answer.json()["duplicate"] is False and hidden not in answer.text


@pytest.mark.parametrize("columns", [
    {"status": JobStatus.FAILED}, {"status": JobStatus.PARTIAL}, {"status": JobStatus.CANCELLED},
    {"user_id": OTHER}, {"job_type": "PAGE"}, {"transcription_profile_hash": "other"},
    {"file_checksum": hashlib.sha256(b"x").hexdigest()},
], ids=lambda c: "-".join(map(str, c.values()))[:24])
def test_a_job_that_answers_no_one_does_not_answer_the_key(api, columns):
    job_id = api.created()
    api.edit(job_id, **columns)
    answer = api.ask()
    assert answer.json()["duplicate"] is False and job_id not in answer.text


def test_a_readable_job_of_another_project_is_named(api):
    job_id = api.created()
    api.edit(job_id, project_id=None)
    answer = api.ask().json()
    assert answer["duplicate"] is False and job_id in answer["message"]


# -- projects and folders --------------------------------------------------------------


@pytest.mark.parametrize("location,expected", [
    ({"project": "Nowhere"}, 404), ({"project": "Nowhere", "folder": "F"}, 404),
    ({"project": "P", "folder": "Nowhere"}, 404), ({"project": "Nowhere", "folder_id": "fold"}, 422), ({"project_id": "proj", "folder": "Nowhere"}, 404),
], ids=json.dumps)
def test_a_name_that_does_not_exist_is_a_404_and_creates_nothing(api, location, expected):
    before = api.snapshot()
    refused = api.ask(location=location)
    assert refused.status_code == expected and isinstance(refused.json()["detail"], str if expected == 404 else dict)
    assert api.snapshot() == before
    # Any other key gets it created, when the request is valid
    assert api.ask(PLAIN, location=location).status_code == (200 if expected == 404 else 422)


def test_names_that_exist_are_found(api):
    job_id = api.created(location={"project": " p ", "folder": "f"})
    with api.world.Session() as db:
        job = db.get(Job, job_id)
        assert (job.project_id, job.folder_id) == ("proj", "fold")


def test_the_fallback_project_is_used_but_never_created(api, monkeypatch):
    nowhere = {"name": "x"}  # no location in the request
    monkeypatch.setattr(get_settings(), "upload_fallback_project", "Inbox")
    before = api.snapshot()
    assert code(api.ask(location=nowhere)) == (422, "PROJECT_REQUIRED")
    assert api.snapshot() == before
    monkeypatch.setattr(get_settings(), "upload_fallback_project", "P")
    assert api.ask(location=nowhere).json()["project"]["id"] == "proj"
    with api.world.Session() as db:
        assert (db.query(Project).count(), db.query(Folder).count()) == (1, 1)
