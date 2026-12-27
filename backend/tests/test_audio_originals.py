"""
The original of a transcription goes with its job, even when no row ever pointed to it: a
worker stores it before recording `Job.minio_upload_path`, and may die in between.

The bucket is a dict, so the tests read what is left in it and not which calls were made.
"""

from datetime import datetime, timedelta

import pytest

from api import routes
from shared.audio_originals import delete_audio_original
from shared.job_source import SourceDeleteError
from shared.models import Job, JobStatus
from tests.test_purge_source import ALICE, BOB, JOB_ID, FakeMinio, Session, add_job, api, jwt  # noqa: F401
from workers import monitoring

AUDIO = "ingestify-audio"
OTHER_JOB = "11111111-2222-4333-8444-555555555556"
ORIGINAL = f"audio/{JOB_ID}/source.mp3"
OTHERS = {(AUDIO, f"audio/{OTHER_JOB}/source.mp3"), (AUDIO, f"transcripts/{OTHER_JOB}/transcript.txt"),
          (AUDIO, f"audio/{JOB_ID}x/source.mp3"), ("ingestify-uploads", f"audio/{JOB_ID}/source.mp3")}


class Bucket(FakeMinio):
    """Objects by (bucket, name). `answers` replaces what a folder delete does, by prefix."""

    def __init__(self, *names):
        super().__init__()
        self.objects = OTHERS | {(AUDIO, name) for name in names}
        self.before_folder_delete = lambda prefix: None
        self.answers = {}

    def delete_file(self, bucket_name, object_name):
        self.objects.discard((bucket_name, object_name))
        return True

    def delete_folder(self, bucket_name, folder_prefix):
        self.before_folder_delete(folder_prefix)
        answer = self.answers.get(folder_prefix, True)
        if isinstance(answer, Exception):
            raise answer
        if answer:
            self.objects = {(b, n) for b, n in self.objects if not (b == bucket_name and n.startswith(folder_prefix))}
        return answer


@pytest.fixture
def bucket(monkeypatch):
    stored = Bucket(ORIGINAL, f"transcripts/{JOB_ID}/transcript.txt")
    monkeypatch.setattr("shared.minio_client.get_minio_client", lambda: stored)
    return stored


@pytest.fixture
def client(api, bucket, monkeypatch):  # noqa: F811
    monkeypatch.setattr(routes, "get_minio_client", lambda: bucket)
    monkeypatch.setattr(routes, "get_es_client", lambda: (_ for _ in ()).throw(RuntimeError("no es")))
    return api.client


def _delete(client, user=ALICE):
    return client.delete(f"/jobs/{JOB_ID}", headers=jwt(user))


# --- DELETE /jobs/{id} -----------------------------------------------------------------


@pytest.mark.parametrize("path", [None, ORIGINAL])
def test_deleting_a_transcription_leaves_none_of_its_objects(client, bucket, Session, path):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=path)

    assert _delete(client).status_code == 200

    assert bucket.objects == OTHERS


def test_the_prefix_is_deleted_only_once_the_row_is_gone(client, bucket, Session):  # noqa: F811
    """A worker that stores the original after this delete reads the row next, and must find none"""
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=None)
    rows = []

    def look(prefix):
        with Session() as db:
            rows.append((prefix, db.get(Job, JOB_ID)))

    bucket.before_folder_delete = look
    assert _delete(client).status_code == 200

    assert (f"audio/{JOB_ID}/", None) in rows
    assert [prefix for prefix, row in rows if row is not None and prefix.startswith("audio/")] == []


def test_an_original_stored_while_the_job_is_being_deleted_goes_too(client, bucket, Session, monkeypatch):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=None)
    bucket.objects.discard((AUDIO, ORIGINAL))
    read_the_job = routes.delete_source

    def then_the_worker_stores_it(*args):
        found = read_the_job(*args)
        bucket.objects.add((AUDIO, ORIGINAL))
        return found

    monkeypatch.setattr(routes, "delete_source", then_the_worker_stores_it)
    assert _delete(client).status_code == 200

    assert bucket.objects == OTHERS


@pytest.mark.parametrize("answer", [False, ConnectionError("minio down")])
def test_a_storage_failure_neither_undoes_the_delete_nor_skips_the_transcripts(client, bucket, Session, answer):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    bucket.answers[f"audio/{JOB_ID}/"] = answer

    assert _delete(client).status_code == 200

    with Session() as db:
        assert db.get(Job, JOB_ID) is None
    assert bucket.objects == OTHERS | {(AUDIO, ORIGINAL)}


def test_the_objects_stay_when_the_delete_could_not_be_committed(api, client, bucket, Session, monkeypatch):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    before = set(bucket.objects)
    commit = api.db.commit

    def fail_the_delete():
        if any(isinstance(row, Job) for row in api.db.deleted):
            api.db.flush()  # the statement ran: only the commit is lost
            raise RuntimeError("connection lost")
        commit()

    monkeypatch.setattr(api.db, "commit", fail_the_delete)

    assert _delete(client).status_code == 500

    assert bucket.objects == before


def test_the_audio_bucket_is_left_alone_for_a_document(client, bucket, Session):  # noqa: F811
    add_job(Session, source_type="file", status=JobStatus.COMPLETED)
    before = set(bucket.objects)

    assert _delete(client).status_code == 200

    assert bucket.objects == before


def test_another_user_deletes_nothing(client, bucket, Session):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    before = set(bucket.objects)

    assert _delete(client, BOB).status_code == 404

    assert bucket.objects == before


# --- the monitor ------------------------------------------------------------------------


@pytest.fixture
def monitor(Session, bucket, fake_redis, monkeypatch):  # noqa: F811
    monkeypatch.setattr(monitoring, "SessionLocal", Session)
    monkeypatch.setattr("shared.queries.SessionLocal", Session)
    monkeypatch.setattr(monitoring.settings, "monitoring_enabled", True)
    monkeypatch.setattr("workers.figure_tasks.SessionLocal", Session, raising=False)
    monkeypatch.setattr("workers.figure_tasks.sweep", lambda **kw: None)
    monkeypatch.setattr(monitoring, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(monitoring, "_orphaned_pending_jobs", lambda: [])
    return monitoring


def _stuck(Session, **columns):  # noqa: F811
    add_job(Session, status=JobStatus.PROCESSING, **columns)
    with Session() as db:
        db.get(Job, JOB_ID).started_at = datetime.utcnow() - timedelta(hours=3)
        db.commit()


def _status(Session):  # noqa: F811
    with Session() as db:
        return db.get(Job, JOB_ID).status


def test_a_stuck_job_with_no_path_recorded_loses_its_original(monitor, bucket, Session):  # noqa: F811
    _stuck(Session, source_type="audio", path=None)

    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 1

    assert _status(Session) == JobStatus.FAILED
    assert (AUDIO, ORIGINAL) not in bucket.objects and OTHERS < bucket.objects


@pytest.mark.parametrize("columns", [{"source_type": "audio", "path": ORIGINAL}, {"source_type": "url", "path": None}])
def test_a_recorded_original_and_other_kinds_of_job_are_left_alone(monitor, bucket, Session, columns):  # noqa: F811
    _stuck(Session, **columns)
    before = set(bucket.objects)

    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 1

    assert bucket.objects == before


def test_the_monitor_deletes_under_the_row_lock(monitor, bucket, Session, monkeypatch):  # noqa: F811
    """So that no worker records the path of an object that is about to go"""
    from shared import audio_originals

    _stuck(Session, source_type="audio", path=None)
    steps, lock_job = [], audio_originals.lock_job

    def lock(db, job_id):
        steps.append("lock")
        rollback = db.rollback
        monkeypatch.setattr(db, "rollback", lambda: (steps.append("release"), rollback()))
        return lock_job(db, job_id)

    monkeypatch.setattr(audio_originals, "lock_job", lock)
    bucket.before_folder_delete = steps.append
    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 1

    assert steps == ["lock", f"audio/{JOB_ID}/", "release"]


def test_a_job_that_did_not_fail_keeps_its_original(monitor, bucket, Session):  # noqa: F811
    """The hook also runs for a job that a worker took again meanwhile"""
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=None)
    before = set(bucket.objects)

    monitor._purge_source_if_requested(JOB_ID)

    assert bucket.objects == before


def test_an_orphaned_pending_job_with_no_path_recorded_loses_its_original(  # noqa: F811
        monitor, bucket, Session, fake_redis, monkeypatch):
    add_job(Session, source_type="audio", status=JobStatus.PENDING, path=None)
    with Session() as db:
        db.get(Job, JOB_ID).updated_at = datetime.utcnow() - timedelta(hours=3)
        db.commit()
    monkeypatch.setattr("shared.broker_unacked.broker_client", lambda: None)
    monkeypatch.setattr("shared.broker_unacked.job_ids_in_broker", lambda *a: set())

    assert monitor._fail_orphaned_pending_job(JOB_ID, fake_redis, 120) is True

    assert (AUDIO, ORIGINAL) not in bucket.objects


def test_a_storage_failure_does_not_stop_the_monitor(monitor, bucket, Session):  # noqa: F811
    _stuck(Session, source_type="audio", path=None)
    bucket.answers[f"audio/{JOB_ID}/"] = ConnectionError("minio down")

    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 1
    assert _status(Session) == JobStatus.FAILED


# --- the function the workers use ---------------------------------------------------------


def test_nothing_under_the_prefix_is_not_an_error():
    empty = Bucket()
    delete_audio_original(JOB_ID, lambda: empty)
    assert empty.objects == OTHERS


@pytest.mark.parametrize("answer", [False, ConnectionError("minio down")])
def test_an_original_that_was_not_deleted_is_an_error(bucket, answer):
    bucket.answers[f"audio/{JOB_ID}/"] = answer
    with pytest.raises(SourceDeleteError):
        delete_audio_original(JOB_ID, lambda: bucket)
