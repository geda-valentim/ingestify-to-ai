"""workers.media_download (spec 0029, 4.5): failures, attempts and waiting; the world is that of its sibling"""

import errno
import json
import logging
import socket
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.exceptions import Retry, SoftTimeLimitExceeded
from sqlalchemy.exc import OperationalError

pytest.importorskip("av")

from shared import error_catalog, webhooks  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.models import Job, JobStatus  # noqa: E402
from shared.user_lock import UserLockUnavailable, user_lock  # noqa: E402
from tests.test_media_download import (  # noqa: F401,E402
    JOB, OPTIONS, ORIGINAL, clean, engine, keep_original, server, world,
)
from workers import media_download, media_turn, public_http  # noqa: E402
from workers.celery_app import celery_app  # noqa: E402


# --- failures -----------------------------------------------------------------------------

def failed(world, code, **params):
    job = world.job()
    return (job.status == JobStatus.FAILED and job.error_message == f"{code}: {error_catalog.render(code, **params)}"
            and job.completed_at is not None and world.mirror()["status"] == "failed" and world.sent == [])


@pytest.mark.parametrize("path", [
    "/status/404?sig=SECRET", "/moved?sig=SECRET", "/status/403?sig=SECRET", "/packed.mp3?sig=SECRET",
])
def test_an_address_that_gives_no_file_fails_at_once_and_is_not_shown(world, caplog, path):  # noqa: F811
    caplog.set_level(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.INFO)
    world.add(path=path)
    assert world.run() == "failed" and world.retries == []
    assert failed(world, "MEDIA_URL_UNAVAILABLE") and clean(world)
    # The log filter of the workers would mask this query: what matters is that nobody logs it
    assert [r.getMessage() for r in caplog.records if r.name.startswith(("httpx", "httpcore"))] == []
    assert "?" not in "".join(r.getMessage() for r in caplog.records if r.name.startswith("workers."))
    assert "SECRET" not in caplog.text + world.job().error_message and "Traceback" not in caplog.text


@pytest.mark.parametrize("path", ["/page", "/page.mp3"])
def test_a_page_is_not_a_recording(world, path):  # noqa: F811
    world.add(path=path)
    assert world.run() == "failed" and failed(world, "MEDIA_URL_NOT_MEDIA") and clean(world)


@pytest.mark.parametrize("private", [True, False])
def test_a_private_address_and_a_name_that_does_not_exist_say_the_same(world, monkeypatch, private):  # noqa: F811
    def no_such_name(*args, **kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    if private:
        monkeypatch.setattr(public_http, "is_public_ip", lambda ip: False)
    else:
        monkeypatch.setattr(socket, "getaddrinfo", no_such_name)
    world.add()
    assert world.run() == "failed" and failed(world, "MEDIA_URL_UNAVAILABLE") and world.server.seen == []


@pytest.mark.parametrize("path, setting", [
    ("/talk.mp3", "max_audio_file_size_mb"),  # declared audio: refused while downloading
    ("/untyped.mp3", "max_audio_file_size_mb"),  # only the file says it is audio
    ("/untyped.mp3", "max_video_file_size_mb"),
])
def test_a_file_over_the_limit_says_the_limit(world, monkeypatch, path, setting):  # noqa: F811
    monkeypatch.setattr(get_settings(), setting, 0)
    world.add(path=path)
    assert world.run() == "failed" and failed(world, "FILE_TOO_LARGE", max_size_mb=0) and clean(world)


def test_an_expired_url_fails_the_job(world):  # noqa: F811
    world.add(url=False)
    assert world.run() == "failed" and failed(world, "MEDIA_URL_UNAVAILABLE")


def test_a_busy_server_is_tried_twice_more_with_the_job_waiting(world):  # noqa: F811
    world.add(path="/status/503?sig=SECRET")
    for attempt, countdown in ((1, 30), (2, 120)):
        assert world.run(attempt=attempt) is None
        assert (world.job().status, world.job().started_at) == (JobStatus.PENDING, None)
        assert world.retries[-1].countdown == countdown
        assert world.retries[-1].kwargs == {"job_id": JOB, "options": OPTIONS, "attempt": attempt + 1}
        assert world.url() and world.mirror()["status"] == "queued"
    assert world.run(attempt=3) == "failed"
    assert failed(world, "MEDIA_URL_UNAVAILABLE") and clean(world) and len(world.retries) == 2


def test_storage_down_is_tried_again_and_then_fails_the_job(world, caplog):  # noqa: F811
    world.add()
    world.minio.down = True
    assert world.run() is None and world.job().status == JobStatus.PENDING and world.url()
    assert world.run(attempt=3) == "failed" and failed(world, "QUEUE_UNAVAILABLE")
    assert world.url() is None and "minio down" not in caplog.text


def test_redis_down_is_tried_again_and_is_not_an_expired_url(world, monkeypatch):  # noqa: F811
    world.add()

    def down(*args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(media_download, "load_media_url", down)
    assert world.run() is None and world.job().status == JobStatus.PENDING and world.server.seen == []


def test_a_hand_over_that_fails_keeps_the_original_and_resumes_from_it(world, monkeypatch):  # noqa: F811
    world.add()
    submit = media_download.engine_dispatch.submit

    def down(**values):
        raise ConnectionError("broker down")

    monkeypatch.setattr(media_download.engine_dispatch, "submit", down)
    assert world.run() is None
    assert (world.job().status, world.job().minio_upload_path) == (JobStatus.PENDING, ORIGINAL)
    monkeypatch.setattr(media_download.engine_dispatch, "submit", submit)
    assert world.run(attempt=2) == "done"
    assert len(world.sent) == 1 and world.server.seen == ["/talk.mp3"]


@pytest.mark.parametrize("broker_down", [True, False])
def test_a_job_handed_over_is_not_failed_when_redis_does_not_answer(world, monkeypatch, broker_down):  # noqa: F811
    world.add()
    assert world.run() == "done"

    def down(*args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(media_download, "load_media_url", down)
    world.broker_down = broker_down  # else the third attempt
    world.run(attempt=1 if broker_down else 3)
    assert world.job().status == JobStatus.PENDING and world.job().error_message is None
    assert world.minio.names() == [ORIGINAL] and world.files() == ["source.mp3"]


def test_a_hand_over_that_never_works_fails_the_job_and_keeps_the_original(world, monkeypatch):  # noqa: F811
    world.add(minio_upload_path=ORIGINAL)
    keep_original(world)
    world.broker_down = True
    assert world.run() == "failed" and failed(world, "QUEUE_UNAVAILABLE")
    assert world.minio.names() == [ORIGINAL] and world.url() is None and not world.folder.exists()


def test_an_original_that_does_not_fit_on_disk_leaves_no_partial_file(world, monkeypatch):  # noqa: F811
    world.add(minio_upload_path=ORIGINAL)

    def fill(bucket_name, object_name, file_path):
        Path(f"{file_path}.etag.part.minio").write_bytes(b"half")  # as MinIO's client does
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(world.minio, "download_file", fill)
    assert world.run() is None and world.files() == [] and world.retries[-1].kwargs["attempt"] == 1


def test_cleaning_up_after_a_deleted_job_has_an_end_too(world):  # noqa: F811
    world.add()
    world.change(lambda db: db.delete(db.get(Job, JOB)))
    world.minio.down = True
    for attempt in (1, 2):
        assert world.run(attempt=attempt) is None and world.retries[-1].kwargs["attempt"] == attempt + 1
    assert world.run(attempt=3) == "failed" and len(world.retries) == 2
    world.minio.down = False
    assert world.run(attempt=2) == "done" and clean(world)


@pytest.mark.parametrize("error", [SoftTimeLimitExceeded(), OperationalError("SELECT", {}, Exception("gone away"))])
def test_what_goes_wrong_after_the_hand_over_is_not_a_failed_attempt(world, monkeypatch, error):  # noqa: F811
    world.add()

    def fail(job_id):
        raise error

    monkeypatch.setattr(media_download, "exists", fail)
    monkeypatch.setattr(media_download, "drop_media_url", lambda *a: None)  # Redis is down as well
    assert world.run(attempt=3) == "done" and world.retries == []
    assert world.job().status == JobStatus.PENDING and world.files() == ["source.mp3"] and len(world.sent) == 1


def test_a_job_with_its_original_stored_does_not_fail_for_how_long_it_waited(world, monkeypatch):  # noqa: F811
    world.add(minio_upload_path=ORIGINAL, created_at=datetime.utcnow() - timedelta(hours=4))
    keep_original(world)

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    download = world.minio.download_file
    monkeypatch.setattr(world.minio, "download_file", full)
    assert world.run() is None and world.job().status == JobStatus.PENDING
    monkeypatch.setattr(world.minio, "download_file", download)
    assert world.run() == "done" and len(world.sent) == 1


def test_a_job_deleted_while_it_fails_leaves_no_status(world, monkeypatch):  # noqa: F811
    world.add(minio_upload_path=ORIGINAL)
    keep_original(world)
    mirror = media_download._mirror

    def deleted_first(redis_client, job_id, status, *args, **values):
        if status == "failed":
            world.change(lambda db: db.delete(db.get(Job, JOB)))
            world.redis.delete_job(JOB)
        mirror(redis_client, job_id, status, *args, **values)

    monkeypatch.setattr(media_download, "_mirror", deleted_first)
    monkeypatch.setattr(world.minio, "download_file", lambda **k: (_ for _ in ()).throw(ConnectionError("down")))
    assert world.run(attempt=3) == "failed"
    assert world.mirror() == {} and clean(world)


def test_a_database_that_is_down_brings_the_same_attempt_back(world, monkeypatch, caplog):  # noqa: F811
    world.add()

    def down(*args):
        raise OperationalError("SELECT", {"url": "SECRET"}, Exception("gone away"))

    monkeypatch.setattr(media_download, "run_txn", down)
    monkeypatch.setattr(media_turn, "run_txn", down)
    monkeypatch.setattr(media_turn, "user_lock", down)
    for attempt in (1, 3):
        assert world.run(attempt=attempt) is None
        assert world.retries[-1].kwargs["attempt"] == attempt
    assert world.server.seen == [] and "SECRET" not in caplog.text


def test_running_out_of_time_is_a_failed_attempt(world, monkeypatch):  # noqa: F811
    world.add()

    def slow(*args):
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(media_download.media_file, "inspect", slow)
    assert world.run() is None and world.job().status == JobStatus.PENDING


def test_the_download_has_a_total_time_which_is_final(world, monkeypatch):  # noqa: F811
    async def late(*args, total_seconds, **kwargs):
        assert total_seconds == get_settings().media_download_timeout_seconds
        raise public_http.FetchDeadline("Download took longer than 480s")

    monkeypatch.setattr(media_download, "fetch_to_file", late)
    world.add()
    assert world.run() == "failed" and failed(world, "MEDIA_URL_UNAVAILABLE")


# --- waiting for a turn -------------------------------------------------------------------

def downloading(world, job_id="other", **values):
    world.add(job_id, status=JobStatus.PROCESSING, **{"started_at": datetime.utcnow(), **values})


def test_a_user_downloads_one_at_a_time_and_waiting_is_not_an_attempt(world):  # noqa: F811
    downloading(world)
    world.add()
    world.redis.client.expire(f"job:{JOB}:media_url", 60)
    assert world.run(attempt=3) is None
    assert world.retries[-1].kwargs["attempt"] == 3 and world.retries[-1].countdown == 30
    assert world.job().status == JobStatus.PENDING and world.server.seen == []
    assert world.redis.client.ttl(f"job:{JOB}:media_url") > 3600


@pytest.mark.parametrize("other", [
    {"user": "user-bob"}, {"minio_upload_path": "audio/other/source.mp3"}, {"url": True, "status": JobStatus.PENDING},
    {"started_at": datetime.utcnow() - timedelta(hours=1)},
])
def test_what_does_not_hold_the_turn(world, other):  # noqa: F811
    if other.get("status") == JobStatus.PENDING:
        world.add("other", **other)
    else:
        downloading(world, **other)
    world.add()
    assert world.run() == "done"


def test_a_full_disk_waits_too_and_nothing_waits_for_ever(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(media_download.media_file, "disk_has_room", lambda downloads: False)
    world.add()
    assert world.run() is None and world.server.seen == []
    world.change(lambda db: setattr(db.get(Job, JOB), "created_at", datetime.utcnow() - timedelta(hours=2, minutes=1)))
    assert world.run() == "failed" and failed(world, "QUEUE_UNAVAILABLE") and clean(world)


def test_a_disk_that_fills_up_waits_without_counting_an_attempt(world, monkeypatch):  # noqa: F811
    async def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(media_download, "fetch_to_file", full)
    world.add()
    assert world.run(attempt=3) is None and world.job().status == JobStatus.PENDING
    assert (world.retries[-1].kwargs["attempt"], world.retries[-1].countdown) == (3, 30)
    world.change(lambda db: setattr(db.get(Job, JOB), "created_at", datetime.utcnow() - timedelta(hours=2, minutes=1)))
    assert world.run() == "failed" and failed(world, "QUEUE_UNAVAILABLE") and clean(world)


def test_a_lock_that_does_not_come_waits_without_counting_an_attempt(world, monkeypatch):  # noqa: F811
    def busy(*args):
        raise UserLockUnavailable("the lock of the user did not come in time")

    monkeypatch.setattr(media_turn, "user_lock", busy)
    world.add()
    assert world.run(attempt=3) is None and world.job().status == JobStatus.PENDING and world.server.seen == []
    assert (world.retries[-1].kwargs["attempt"], world.retries[-1].countdown) == (3, 30)
    world.change(lambda db: setattr(db.get(Job, JOB), "created_at", datetime.utcnow() - timedelta(hours=2, minutes=1)))
    assert world.run() == "failed" and failed(world, "QUEUE_UNAVAILABLE") and clean(world)


def test_the_webhook_of_a_failed_job_carries_the_code(world):  # noqa: F811
    world.add(path="/page.mp3")
    world.change(lambda db: setattr(db.get(Job, JOB), "callback_url", "https://client.example/hook"))
    assert world.run() == "failed"
    job = world.job()
    error = json.loads(webhooks.build_payload(job, webhooks.delivery_id_for(job), "job.failed"))["data"]["error"]
    assert error == {"code": "MEDIA_URL_NOT_MEDIA", "message": error_catalog.render("MEDIA_URL_NOT_MEDIA")}


def test_an_error_after_the_state_was_written_does_not_keep_the_turn(world, monkeypatch):  # noqa: F811
    @contextmanager
    def answer_lost(*args):
        with user_lock(*args) as session:
            yield session
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    seen = []
    back = media_download._back_to_pending
    monkeypatch.setattr(media_download, "_back_to_pending",
                        lambda *args: seen.append(world.job().status) or back(*args))
    monkeypatch.setattr(media_turn, "user_lock", answer_lost)
    world.add()
    assert world.run() is None and world.server.seen == []
    assert seen == [JobStatus.PROCESSING] and world.job().status == JobStatus.PENDING
    assert world.job().started_at is None and world.retries[-1].kwargs["attempt"] == 2
    monkeypatch.setattr(media_turn, "user_lock", user_lock)
    assert world.run(attempt=2) == "done"


def test_a_disk_that_fails_is_a_failed_attempt(world, monkeypatch):  # noqa: F811
    async def broken(*args, **kwargs):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(media_download, "fetch_to_file", broken)
    world.add()
    assert world.run() is None and world.retries[-1].kwargs["attempt"] == 2
    assert world.run(attempt=3) == "failed" and failed(world, "QUEUE_UNAVAILABLE")


def test_the_disk_must_hold_a_video_in_every_slot(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "temp_storage_path", str(tmp_path))
    need = 2 * get_settings().max_video_file_size_mb * 1024 * 1024
    for free, room in ((need, False), (need + 1, True)):
        monkeypatch.setattr(media_download.media_file.shutil, "disk_usage", lambda path: SimpleNamespace(free=free))
        assert media_download.media_file.disk_has_room(media_turn.DOWNLOADS_AT_ONCE) is room


# --- the task -----------------------------------------------------------------------------

def test_the_task_is_registered_on_its_own_queue_with_its_own_limits():
    task = celery_app.tasks["workers.media_download.download_media"]
    assert celery_app.amqp.router.route({}, task.name)["queue"].name == get_settings().media_queue
    assert (task.soft_time_limit, task.time_limit) == (600, 660)
    assert get_settings().celery_visibility_timeout_seconds > task.time_limit


def test_another_attempt_is_published_on_the_same_queue_without_the_url(monkeypatch):
    """Celery's own retry(), with only the broker replaced; the first message had positional arguments"""
    published, queue, task = [], get_settings().media_queue, media_download.download_media
    monkeypatch.setattr(media_download, "_attempt", lambda *args: media_download._Outcome("wait"))
    monkeypatch.setattr(celery_app, "send_task", lambda name, args=None, kwargs=None, **options: published.append(
        (name, tuple(args or ()), kwargs, options)))
    task.push_request(id="t-1", retries=7, called_directly=False, args=[JOB, OPTIONS], kwargs={},
                      delivery_info={"exchange": "", "routing_key": queue})
    try:
        with pytest.raises(Retry):
            task.run(JOB, OPTIONS)
    finally:
        task.pop_request()
    [(name, args, kwargs, options)] = published
    assert (name, args, options["countdown"]) == (task.name, (), media_download.WAIT_COUNTDOWN)
    assert kwargs == {"job_id": JOB, "options": OPTIONS, "attempt": 1} and next(iter(kwargs)) == "job_id"
    assert queue in (options.get("queue"), options.get("routing_key"))
