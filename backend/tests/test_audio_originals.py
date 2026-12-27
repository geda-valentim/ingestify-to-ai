"""
The original of a transcription goes with its job, even when no row ever pointed to it: a
worker stores it before recording `Job.minio_upload_path`, and may die in between.

The bucket is a dict, so the tests read what is left in it and not which calls were made.
"""

import socket
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from billiard.exceptions import SoftTimeLimitExceeded
from sqlalchemy.orm import Query

from api import routes
from shared import audio_originals
from shared.audio_originals import delete_audio_original
from shared.job_source import SourceDeleteError
from shared.models import Job, JobStatus
from tests.test_purge_source import ALICE, BOB, JOB_ID, FakeMinio, Session, add_job, api, jwt, local_copy  # noqa: F401
from workers import monitoring

AUDIO = "ingestify-audio"
OTHER_JOB = "11111111-2222-4333-8444-555555555556"
ORIGINAL = f"audio/{JOB_ID}/source.mp3"
OTHERS = {(AUDIO, f"audio/{OTHER_JOB}/source.mp3"), (AUDIO, f"transcripts/{OTHER_JOB}/transcript.txt"),
          (AUDIO, f"audio/{JOB_ID}x/source.mp3"), ("ingestify-uploads", f"audio/{JOB_ID}/source.mp3")}

REAL_CLEANUP_CLIENT = audio_originals.cleanup_client  # the fixture replaces it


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
    monkeypatch.setattr(audio_originals, "cleanup_client", lambda: stored)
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


def test_a_prefix_that_is_refused_neither_undoes_the_delete_nor_skips_the_others(client, bucket, Session):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    bucket.answers[f"audio/{JOB_ID}/"] = False

    assert _delete(client).status_code == 200

    with Session() as db:
        assert db.get(Job, JOB_ID) is None
    assert bucket.objects == OTHERS | {(AUDIO, ORIGINAL)}


@pytest.mark.parametrize("down", [ConnectionError("minio down"), TimeoutError("no answer")])
@pytest.mark.parametrize("since, asked", [("audio", ["audio"]), ("pages", ["audio", "transcripts", "uploads", "pages"])])
def test_a_storage_that_does_not_answer_is_asked_once(client, bucket, Session, down, since, asked):  # noqa: F811
    """The route waits for each request, and the API with it"""
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    areas = ("audio", "transcripts", "uploads", "pages", "results", "datalake")
    bucket.answers = {f"{area}/{JOB_ID}/": down for area in areas[areas.index(since):]}
    calls = []
    bucket.before_folder_delete = lambda prefix: calls.append(prefix.split("/")[0])

    assert _delete(client).status_code == 200

    with Session() as db:
        assert db.get(Job, JOB_ID) is None
    assert [area for area in calls if area in areas] == asked


@pytest.mark.parametrize("path, gone", [(None, set()), (ORIGINAL, {(AUDIO, ORIGINAL)})])
def test_what_stays_when_the_delete_could_not_be_committed(  # noqa: F811
        api, client, bucket, Session, monkeypatch, path, gone):
    """A recorded original goes before the commit, and the row says so; the transcripts stay"""
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=path)
    bucket.objects |= {PAGE_TEXT, DATALAKE_COPY}
    before = set(bucket.objects)
    commit = api.db.commit

    def fail_the_delete():
        if any(isinstance(row, Job) for row in api.db.deleted):
            api.db.flush()  # the statement ran: only the commit is lost
            raise RuntimeError("connection lost")
        commit()

    monkeypatch.setattr(api.db, "commit", fail_the_delete)

    assert _delete(client).status_code == 500

    assert bucket.objects == before - gone


@pytest.mark.parametrize("source_type", ["file", "url", "gdrive", "dropbox", None])
def test_every_kind_of_upload_uses_the_same_prefixes(client, bucket, Session, source_type):  # noqa: F811
    """/upload and /convert create the job with the kind of its source, whatever the file turns out to be"""
    add_job(Session, source_type=source_type, status=JobStatus.COMPLETED, filename="aula.mp3", path=None)

    assert _delete(client).status_code == 200

    assert bucket.objects == OTHERS


PAGE_TEXT = ("ingestify-results", f"results/{JOB_ID}/page_0001.md")
DATALAKE_COPY = ("ingestify-results", f"datalake/{JOB_ID}/result.json")


def _with_neighbour(bucket, stored):  # noqa: F811
    """`stored`, and the same object of another job"""
    neighbour = (stored[0], stored[1].replace(JOB_ID, OTHER_JOB))
    bucket.objects |= {stored, neighbour}
    return neighbour


@pytest.mark.parametrize("stored, pages", [
    (PAGE_TEXT, {1: JobStatus.COMPLETED}),
    (("ingestify-pages", f"pages/{JOB_ID}/page_0001.pdf"), None),  # split, before the rows of the pages
    (("ingestify-uploads", f"uploads/{JOB_ID}/a.pdf"), None),
])
def test_the_files_of_a_document_go_with_it(client, bucket, Session, stored, pages):  # noqa: F811
    add_job(Session, status=JobStatus.COMPLETED, filename="a.pdf", path=None, pages=pages)
    neighbour = _with_neighbour(bucket, stored)

    assert _delete(client).status_code == 200

    assert bucket.objects == OTHERS | {neighbour}


def test_the_copy_for_the_datalake_goes_after_the_row(client, bucket, Session):  # noqa: F811
    """So a delivery that is waiting never finds the job without its copy"""
    add_job(Session, status=JobStatus.COMPLETED, filename="a.pdf", path=None)
    neighbour, rows = _with_neighbour(bucket, DATALAKE_COPY), []

    def look(prefix):
        with Session() as db:
            rows.append((prefix, db.get(Job, JOB_ID)))

    bucket.before_folder_delete = look
    assert _delete(client).status_code == 200

    assert bucket.objects == OTHERS | {neighbour}
    assert [row for prefix, row in rows if prefix.startswith("datalake/")] == [None]


def test_an_image_job_does_not_touch_the_audio_bucket(client, bucket, Session):  # noqa: F811
    add_job(Session, source_type="image", status=JobStatus.COMPLETED, path=None)
    before = set(bucket.objects)

    assert _delete(client).status_code == 200

    assert bucket.objects == before


def test_another_user_deletes_nothing(client, bucket, Session):  # noqa: F811
    add_job(Session, source_type="audio", status=JobStatus.COMPLETED, path=None)
    before = set(bucket.objects)

    assert _delete(client, BOB).status_code == 404

    assert bucket.objects == before


@pytest.mark.parametrize("answer", [True, ConnectionError("minio down")])
def test_a_local_copy_made_during_the_delete_goes_too(api, client, bucket, Session, tmp_path, answer):  # noqa: F811
    """The route deletes the local copies first, and a worker may download the original again before the commit"""
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=None)
    other = local_copy(tmp_path, OTHER_JOB, "audio", "source.mp3")
    bucket.answers[f"transcripts/{JOB_ID}/"] = answer
    copies = []

    def download_again(prefix):
        copies.append(local_copy(tmp_path, JOB_ID, "audio", "source.mp3"))

    bucket.before_folder_delete = download_again
    assert _delete(client).status_code == 200

    assert copies and not copies[-1].parent.exists() and other.exists()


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
    _stuck(Session, source_type="audio", path=None)
    steps, lock = [], Query.with_for_update

    def lock_and_note(query, **options):
        if not options.get("skip_locked"):
            return lock(query, **options)
        steps.append("lock")
        rollback = query.session.rollback
        monkeypatch.setattr(query.session, "rollback", lambda: (steps.append("release"), rollback()))
        return lock(query, **options)

    monkeypatch.setattr(Query, "with_for_update", lock_and_note)
    bucket.before_folder_delete = steps.append
    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 1

    assert steps == ["lock", f"audio/{JOB_ID}/", "release"]


def test_a_job_that_did_not_fail_keeps_its_original(bucket, Session):  # noqa: F811
    """A worker may have taken the job again since the monitor failed it"""
    add_job(Session, source_type="audio", status=JobStatus.PROCESSING, path=None)
    before = set(bucket.objects)

    audio_originals.delete_unrecorded_originals([JOB_ID, "gone"], Session)

    assert bucket.objects == before


def test_an_orphaned_pending_job_with_no_path_recorded_loses_its_original(  # noqa: F811
        monitor, bucket, Session, monkeypatch):
    add_job(Session, source_type="audio", status=JobStatus.PENDING, path=None)
    with Session() as db:
        db.get(Job, JOB_ID).updated_at = datetime.utcnow() - timedelta(hours=30)
        db.commit()
    monkeypatch.setattr(monitoring, "_orphaned_pending_jobs", lambda: [JOB_ID])
    monkeypatch.setattr("shared.broker_unacked.broker_client", lambda: None)
    monkeypatch.setattr("shared.broker_unacked.job_ids_in_broker", lambda *a: set())

    assert monitor.detect_stuck_jobs()["orphaned_pending_detected"] == 1

    assert (AUDIO, ORIGINAL) not in bucket.objects and OTHERS < bucket.objects


# --- the monitor with the storage down ----------------------------------------------------


@pytest.fixture
def three_stuck_jobs(monitor, Session, monkeypatch):  # noqa: F811
    """And what the round still has to do after failing them"""
    ids = [f"{JOB_ID[:-1]}{n}" for n in "789"]
    for job_id in ids:
        add_job(Session, job_id=job_id, source_type="audio", status=JobStatus.PROCESSING, path=None)
    with Session() as db:
        db.query(Job).update({"started_at": datetime.utcnow() - timedelta(hours=3)})
        db.commit()
    later = []
    monkeypatch.setattr("workers.figure_tasks.sweep", lambda **kw: later.append("figures"))
    monkeypatch.setattr(monitoring, "get_stuck_pages", lambda **kw: later.append("pages") or [])
    return later


@pytest.mark.parametrize("answer", [False, ConnectionError("minio down"), RuntimeError("bucket not private")])
def test_the_first_failure_ends_the_cleanup_after_the_rest_of_the_round(
        monitor, bucket, Session, three_stuck_jobs, answer, caplog):  # noqa: F811
    def refuse(prefix):
        three_stuck_jobs.append(prefix)
        bucket.answers[prefix] = answer

    bucket.before_folder_delete = refuse
    assert monitor.detect_stuck_jobs()["stuck_jobs_detected"] == 3

    assert three_stuck_jobs[:2] == ["figures", "pages"] and len(three_stuck_jobs) == 3
    with Session() as db:
        assert {status for status, in db.query(Job.status)} == {JobStatus.FAILED}
        ids = sorted(job_id for job_id, in db.query(Job.id))
    assert all(job_id in caplog.text.split("Unrecorded originals not checked", 1)[1] for job_id in ids)


def test_a_slow_storage_does_not_take_more_than_the_budget(monitor, bucket, three_stuck_jobs, monkeypatch):
    clock = iter(range(0, 1000, 15))
    monkeypatch.setattr(audio_originals, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    bucket.before_folder_delete = three_stuck_jobs.append

    monitor.detect_stuck_jobs()

    assert len([step for step in three_stuck_jobs if step.startswith("audio/")]) == 1


def test_the_time_limit_of_the_task_is_not_taken_for_a_storage_failure(monitor, bucket, three_stuck_jobs):
    def interrupt(prefix):
        three_stuck_jobs.append(prefix)
        raise SoftTimeLimitExceeded()

    bucket.before_folder_delete = interrupt
    with pytest.raises(SoftTimeLimitExceeded):
        monitor.detect_stuck_jobs()
    assert len(three_stuck_jobs) == 3  # figures, pages and one attempt


@pytest.mark.parametrize("accepts", [True, False], ids=["mute", "refused"])
def test_the_real_client_gives_up_at_the_first_attempt(Session, monkeypatch, caplog, accepts):  # noqa: F811
    """Against a socket: the default client waits 300 s and repeats"""
    add_job(Session, source_type="audio", status=JobStatus.FAILED, path=None)
    monkeypatch.setattr(audio_originals, "CLEANUP_TIMEOUT", audio_originals.urllib3.Timeout(connect=1, read=1))
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setattr(audio_originals.get_settings(), "minio_endpoint", "127.0.0.1:%d" % server.getsockname()[1])
        if not accepts:
            server.close()
        started = time.monotonic()

        audio_originals.delete_unrecorded_originals([JOB_ID, JOB_ID], Session, REAL_CLEANUP_CLIENT)

        assert time.monotonic() - started < 5
        assert f"MinIO did not delete audio/{JOB_ID}/" in caplog.text
        if accepts:
            server.settimeout(1)
            server.accept()[0].close()
            with pytest.raises(TimeoutError):  # one connection: nothing was repeated
                server.accept()


def test_building_the_real_client_makes_no_request(monkeypatch):
    """It is built with a job's row locked"""
    monkeypatch.setattr(audio_originals.urllib3.PoolManager, "urlopen",
                        lambda *a, **kw: pytest.fail("a request"))
    assert REAL_CLEANUP_CLIENT().bucket_audio == audio_originals.get_settings().minio_bucket_audio


def test_the_real_client_waits_a_few_seconds_at_most():
    timeout = audio_originals.CLEANUP_TIMEOUT
    assert timeout.connect_timeout + timeout.read_timeout <= 10 and audio_originals.CLEANUP_BUDGET_SECONDS <= 30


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
