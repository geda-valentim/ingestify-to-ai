"""
The kind of file a transcription finds (spec 0003, R5): a container no engine accepts
fails the job at once, in the dispatcher's probe and in the local worker; a file the
probe cannot measure stays in the backlog.
"""

import json

import pytest

pytest.importorskip("av")

from shared import error_catalog, webhooks
from shared.models import JobStatus
from tests._engines_world import World
from workers import tasks
from workers.audio import factory
from workers.engines import dispatcher
from workers.engines.tasks import probe

LOCAL = "eng-local"


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    yield w
    w.close()


def _probe(world, path):
    """The real measurement of `path`, as the source of an item"""
    item = world.add_item(state="probing")
    with world.Session() as db:
        d = db.get(dispatcher.JobDispatch, item)
        d.payload = {**d.payload, "kwargs": {**d.payload["kwargs"], "source": str(path)}}
        db.commit()
    return item, probe(item, session_factory=world.Session, celery=world.celery, redis_client=world.redis)


@pytest.mark.parametrize("remote_only", [False, True])
def test_a_container_no_engine_accepts_fails_the_job_for_good(world, tmp_path, remote_only, caplog):
    world.set_route([world.add_remote("fake_1") if remote_only else LOCAL])
    path = tmp_path / "a.mp3"
    path.write_text("ffconcat version 1.0\nfile tone.mp3\n")

    item, outcome = _probe(world, path)

    d = world.item(item)
    assert (outcome, d.state, d.error_code) == ("failed", "failed", "AUDIO_CONTAINER_UNSUPPORTED")
    job = world.job(d.job_id)
    assert job.status == JobStatus.FAILED
    message = error_catalog.describe("AUDIO_CONTAINER_UNSUPPORTED")[0]
    assert job.error_message == f"AUDIO_CONTAINER_UNSUPPORTED: {message}"
    assert json.loads(webhooks.build_payload(job, "delivery", "job.failed"))["data"]["error"] == {
        "code": "AUDIO_CONTAINER_UNSUPPORTED", "message": message}
    # The log names the container found, to tell which ones people do send, and not the file
    [line] = [r.getMessage() for r in caplog.records if "AUDIO_CONTAINER_UNSUPPORTED" in r.getMessage()]
    assert d.job_id in line and "(concat)" in line and path.name not in line


@pytest.mark.parametrize("content", [b"", b"ID3", b"not media at all " * 50])
def test_a_file_it_cannot_measure_stays_in_the_backlog(world, tmp_path, content):
    world.set_route([LOCAL])
    path = tmp_path / "a.mp3"
    path.write_bytes(content)

    item, outcome = _probe(world, path)

    d = world.item(item)
    assert (outcome, d.state, d.media_seconds) == ("waiting", "waiting", None)
    assert world.job(d.job_id).status == JobStatus.PENDING


@pytest.fixture
def local_worker(monkeypatch):
    """The local worker with a real transcriber and no model behind it"""
    from workers.audio.faster_whisper_transcriber import FasterWhisperTranscriber

    transcriber = FasterWhisperTranscriber.__new__(FasterWhisperTranscriber)
    monkeypatch.setattr(factory, "get_audio_transcriber", lambda *a, **k: transcriber)
    monkeypatch.setattr(tasks, "get_es_client", lambda: None)
    monkeypatch.setattr(tasks.process_conversion, "retry", lambda **kw: pytest.fail("the same file again"))


def _unaccepted_upload(world, job_id):
    path = world.tmp / "audio" / job_id / "aula.mp3"
    path.write_text("ffconcat version 1.0\nfile tone.mp3\n")
    return path


def test_the_local_worker_fails_the_job_without_a_retry(world, local_worker, caplog):
    job_id = world.add_job()
    path = _unaccepted_upload(world, job_id)

    outcome = tasks.process_conversion.run(job_id=job_id, source_type="file", source=str(path),
                                           options={"is_audio": True})

    message = "AUDIO_CONTAINER_UNSUPPORTED: " + error_catalog.describe("AUDIO_CONTAINER_UNSUPPORTED")[0]
    assert (outcome["status"], outcome["error"]) == ("failed", message)
    assert (world.job(job_id).status, world.job(job_id).error_message) == (JobStatus.FAILED, message)
    assert any("AUDIO_CONTAINER_UNSUPPORTED" in line and "(concat)" in line and path.name not in line
               for line in caplog.messages)


def test_a_routed_local_attempt_fails_the_item_and_does_not_return_it_to_the_backlog(world, local_worker):
    world.set_route([LOCAL])
    item = world.add_item()
    world.tick()
    [run] = world.celery.local_runs()
    _unaccepted_upload(world, run.kwargs["job_id"])

    tasks.process_conversion.run(**run.kwargs)

    d, usage = world.item(item), world.usage(run.kwargs["usage_id"])
    assert (d.state, d.error_code) == ("failed", "AUDIO_CONTAINER_UNSUPPORTED")
    assert (usage.status, usage.outcome, usage.error_code) == ("settled", "failed", "AUDIO_CONTAINER_UNSUPPORTED")
    assert world.job(d.job_id).status == JobStatus.FAILED
    assert world.tick().placed == []
