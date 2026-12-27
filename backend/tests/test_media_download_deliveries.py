"""workers.media_download (spec 0029, 4.5): a message delivered again while its download may be alive"""

import errno
from datetime import datetime, timedelta

import pytest
from sqlalchemy.exc import OperationalError

pytest.importorskip("av")

from shared.models import Job, JobStatus  # noqa: E402
from shared.user_lock import UserLockUnavailable  # noqa: E402
from tests.test_media_download import JOB, clean, engine, server, world  # noqa: F401,E402
from workers import media_download, media_turn  # noqa: E402


class Killed(BaseException):
    """The process is gone: nothing of the task runs after it"""


def older(world, seconds):  # noqa: F811
    def work(db):
        job = db.get(Job, JOB)
        job.started_at -= timedelta(seconds=seconds)
    world.change(work)


def state(world):  # noqa: F811
    job = world.job()
    return (job.status, job.started_at, job.error_message, job.minio_upload_path, world.url(),
            sorted((p.name, p.stat().st_size) for p in world.folder.glob("*")))


def test_an_interrupted_download_is_a_failed_attempt(world, monkeypatch):  # noqa: F811
    def killed(*args):
        raise Killed()

    monkeypatch.setattr(media_download.media_file, "inspect", killed)
    world.add()
    for attempt in (1, 2, 3):
        with pytest.raises(Killed):
            world.run(attempt=attempt)
        # The same message again, with the number it had: it waits, for the other may be alive
        before = state(world)
        assert world.run(attempt=attempt) is None and state(world) == before
        assert world.retries[-1].kwargs["attempt"] == attempt and 650 < world.retries[-1].countdown <= 661
        older(world, 661)
        result = world.run(attempt=attempt)
        if attempt < 3:
            assert result is None and world.job().status == JobStatus.PENDING
            assert world.retries[-1].kwargs["attempt"] == attempt + 1
    assert result == "failed" and len(world.server.seen) == 3
    assert world.job().error_message.startswith("QUEUE_UNAVAILABLE: ") and clean(world)


def down(*args, **kwargs):
    raise ConnectionError("down")


def no_lock(*args):
    raise UserLockUnavailable("the lock of the user did not come in time")


def no_database(*args):
    raise OperationalError("SELECT", {}, Exception("gone away"))


def no_space(*args):
    raise OSError(errno.ENOSPC, "No space left on device")


TROUBLES = {
    "none": None, "redis": (media_download, "load_media_url", down), "lock": (media_turn, "user_lock", no_lock),
    "database": (media_turn, "user_lock", no_database), "disk": (media_download.media_file, "disk_has_room", no_space),
    "expired": (media_download, "load_media_url", lambda *args: None),
}


@pytest.mark.parametrize("attempt", [1, 3])
@pytest.mark.parametrize("trouble", TROUBLES)
def test_a_second_delivery_leaves_the_download_of_the_first_alone(world, monkeypatch, trouble, attempt):  # noqa: F811
    world.add(created_at=datetime.utcnow() - timedelta(hours=3))  # no wait of its own is left
    fetch, seen = media_download.fetch_to_file, []

    async def delivered_twice(*args, **kwargs):
        response = await fetch(*args, **kwargs)
        before = state(world)
        with monkeypatch.context() as patch:
            if TROUBLES[trouble]:
                patch.setattr(*TROUBLES[trouble])
            seen.append(world.run(attempt=attempt))
        assert state(world) == before and before[0] == JobStatus.PROCESSING and before[-1]
        return response

    monkeypatch.setattr(media_download, "fetch_to_file", delivered_twice)
    assert world.run() == "done" and len(seen) == 1 and len(world.sent) == 1 and world.files() == ["source.mp3"]
    # It comes back, with the number it had, when the time of the other one is over
    assert seen == [None] and world.retries[-1].kwargs["attempt"] == attempt
    assert 600 < world.retries[-1].countdown <= 661


def test_the_mark_of_a_download_is_what_the_column_keeps(world):  # noqa: F811
    """MariaDB drops the fraction of a second: with one, a delivery would not know its own download"""
    world.add()
    turn = media_turn.Turn()
    assert media_turn.next_step(JOB, turn, has_url=True) == media_turn.DOWNLOAD
    assert turn.started_at.microsecond == 0 and turn.started_at == world.job().started_at


@pytest.mark.parametrize("trouble", TROUBLES)
def test_waiting_does_not_fail_the_job_when_the_broker_is_down(world, monkeypatch, trouble):  # noqa: F811
    if TROUBLES[trouble]:
        monkeypatch.setattr(*TROUBLES[trouble])
    world.add(status=JobStatus.PROCESSING, started_at=datetime.utcnow() - timedelta(minutes=5))
    before = state(world)
    world.broker_down = True
    assert world.run() == "busy" and state(world) == before


def test_nor_when_the_other_one_gives_the_job_back_meanwhile(world, monkeypatch):  # noqa: F811
    world.add(status=JobStatus.PROCESSING, started_at=datetime.utcnow())

    def given_back(*args, **kwargs):
        world.change(lambda db: setattr(db.get(Job, JOB), "status", JobStatus.PENDING))
        raise ConnectionError("broker down")

    monkeypatch.setattr(media_download.download_media, "retry", given_back)
    assert world.run() == "busy" and world.job().status == JobStatus.PENDING and world.url()


def test_a_job_given_back_is_no_longer_of_the_delivery_that_gave_it(world, monkeypatch):  # noqa: F811
    started = []
    mirror = media_download._mirror

    def taken_in_the_same_second(*args, **kwargs):
        world.change(lambda db: db.query(Job).update({"status": JobStatus.PROCESSING, "started_at": started[0]}))
        raise ConnectionError("broker down")

    monkeypatch.setattr(media_download, "_mirror", lambda *a, **k: (
        started.append(world.job().started_at), mirror(*a, **k)))
    monkeypatch.setattr(media_download.download_media, "retry", taken_in_the_same_second)
    world.add(path="/status/503")
    assert world.run() == "busy" and started[0]
    assert (world.job().status, world.job().error_message) == (JobStatus.PROCESSING, None) and world.url()


def test_an_original_is_not_recorded_over_the_download_of_another(world):  # noqa: F811
    world.add()
    world.minio.after_upload = lambda: world.change(lambda db: (
        setattr(db.get(Job, JOB), "started_at", datetime.utcnow() + timedelta(seconds=5))))
    assert world.run() is None and world.sent == [] and world.url()
    assert (world.job().status, world.job().minio_upload_path) == (JobStatus.PROCESSING, None)


def test_a_delivery_that_finds_the_job_over_does_nothing(world):  # noqa: F811
    world.add()
    assert world.run() == "done"
    before = state(world)
    assert world.run() == "done" and state(world) == before and len(world.sent) == 1
