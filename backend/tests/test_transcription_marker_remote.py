"""
`jobs.is_transcription` of a remote transcription, and the document with an audio MIME
type that never gets it (spec 0028).

Every test runs on SQLite and, when ENGINE_CONTROL_TEST_DATABASE_URL names a disposable
`engine_control_test_*` database, on InnoDB: with whisperx the captions callback holds
the job's row FOR UPDATE, which SQLite ignores.
"""

import subprocess
import sys
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url

from shared.models import EngineUsage, Job, JobDispatch, JobStatus
from shared.transcription_jobs import IS_TRANSCRIPTION, is_transcription_job, transcription_jobs_clause
from tests._fake_modal import response_for
from tests.test_execution_profiles_migration import mysql_url
from tests.test_purge_source_mysql import _drop_every_table
from tests.test_remote_engine import TOKEN_ID, place_remote, run, world  # noqa: F401  (fixture)
from workers import tasks
from workers.audio import factory
from workers.engines import pipeline, remote, transcription_marker, whisper_core, whisperx_core
from workers.engines.modal_apps import protocol

PROVIDERS = ("faster-whisper", "whisperx")
PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


@pytest.fixture(params=["sqlite", "mysql"], autouse=True)
def database(request, monkeypatch):
    """Where `world` (built after this) keeps its tables; a lock wait fails in 2 s, not InnoDB's 50"""
    if request.param == "sqlite":
        monkeypatch.delenv("ENGINES_TEST_DATABASE_URL", raising=False)
        yield
        return
    url = make_url(mysql_url()).update_query_dict({"init_command": "SET SESSION innodb_lock_wait_timeout = 2"})
    sql = create_engine(url)
    _drop_every_table(sql)
    monkeypatch.setenv("ENGINES_TEST_DATABASE_URL", url.render_as_string(hide_password=False))
    yield
    _drop_every_table(sql)
    sql.dispose()


@pytest.fixture
def writes(world):  # noqa: F811
    seen = []

    @event.listens_for(world.engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, *_args):
        if statement.startswith("UPDATE jobs SET is_transcription"):
            seen.append(statement)
    return seen


def marker(world, job_id):  # noqa: F811
    with world.Session() as db:
        return db.execute(text("SELECT is_transcription FROM jobs WHERE id = :i"), {"i": job_id}).scalar()


def as_upload(world, item, provider, data=None):  # noqa: F811
    """Make the item what /upload creates: a `file` with the client's audio MIME type"""
    with world.Session() as db:
        d = db.get(JobDispatch, item)
        payload = dict(d.payload)
        payload["kwargs"] = dict(payload["kwargs"],
                                 options=dict(payload["kwargs"]["options"], transcriber_provider=provider,
                                              language="pt"))
        d.payload = payload
        job = db.get(Job, d.job_id)
        job.source_type, job.mime_type = "file", "audio/mpeg"
        db.commit()
        if data is not None:
            (world.tmp / "audio" / d.job_id / "aula.mp3").write_bytes(data)
        return d.job_id


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_remote_attempt_marks_at_the_first_captions_and_again_before_finishing(world, writes, provider):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, provider)
    account = world.fake.account(TOKEN_ID)
    account.behaviour = lambda request: (20, response_for(request))  # long enough for estimated progress
    seen = []

    def poll(call):
        n = len(call.gets)
        seen.append((n, marker(world, job_id), len(writes)))
        if n == 12:  # the estimated progress did run, and proved nothing
            assert world.redis.get_job_status(job_id)["progress"] > 30
        if n in (12, 13):
            account.queues.setdefault(protocol.live_partition(account.spawned[-1]["attempt_key"]), []).append(
                protocol.live_batch([{"start": n, "end": n + 1, "text": f"live {n}"}]))

    account.on_poll = poll
    assert run(world, usage_id) == "succeeded"
    by_poll = {n: (m, w) for n, m, w in seen}
    assert by_poll[12] == (None, 0)
    assert by_poll[13] == (1, 1) and by_poll[max(by_poll)] == (1, 1)
    assert marker(world, job_id) == 1 and len(writes) == 2


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_remote_result_without_captions_is_marked_before_the_job_completes(world, writes, provider):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, provider)
    world.fake.account(TOKEN_ID).behaviour = lambda request: (0, response_for(request))
    seen = []

    def finish(job_id, _result, **_kwargs):
        seen.append(marker(world, job_id))

    assert remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                      es_client=None, finish=finish) == "succeeded"
    assert seen == [1] and len(writes) == 1


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_remote_result_of_no_audio_is_marked_false(world, writes, provider):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, provider)

    def empty(request):
        raw = response_for(request)
        raw["result"].update(duration=0.0, segments=[], text="", word_count=0, char_count=0)
        return 0, raw

    world.fake.account(TOKEN_ID).behaviour = empty
    assert run(world, usage_id) == "succeeded"
    assert marker(world, job_id) == 0 and len(writes) == 1


def push_captions(account, n):
    account.queues.setdefault(protocol.live_partition(account.spawned[-1]["attempt_key"]), []).append(
        protocol.live_batch([{"start": n, "end": n + 1, "text": f"live {n}"}]))


def test_captions_of_a_superseded_remote_attempt_mark_nothing(world, writes):  # noqa: F811
    """The real fence of whisperx: the job went to another attempt before the first captions"""
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, "whisperx")
    account = world.fake.account(TOKEN_ID)
    account.behaviour = lambda request: (20, response_for(request))
    seen = []

    def poll(call):
        seen.append((marker(world, job_id), len(writes)))
        if len(call.gets) == 5:
            with world.Session() as db:
                db.get(Job, job_id).transcript_attempt_id = "another"
                db.commit()
            push_captions(account, 5)

    account.on_poll = poll
    run(world, usage_id)
    assert len(seen) > 6 and set(seen) == {(None, 0)}


def test_an_empty_batch_of_captions_marks_nothing(monkeypatch):
    marked = []
    monkeypatch.setattr(transcription_marker, "mark", lambda job_id, **_k: marked.append(job_id))
    captions = transcription_marker.on_segments("j", lambda segments: None)
    captions([])
    assert marked == []
    captions([{"text": "a"}])
    assert marked == ["j"]


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_resumed_remote_attempt_marks_again_from_its_own_captions(world, writes, provider):  # noqa: F811
    """A worker died before any caption arrived: the one that resumes the call writes the marker"""
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, provider)
    account = world.fake.account(TOKEN_ID)
    account.behaviour = lambda request: (20, response_for(request))

    class Died(BaseException):
        pass

    def die(call):
        raise Died()

    account.on_poll = die
    with pytest.raises(Died):
        run(world, usage_id)
    with world.Session() as db:
        row = db.get(EngineUsage, usage_id)
        assert (row.status, bool(row.provider_call_id)) == ("running", True)
        row.heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        row.deadline_at = datetime.utcnow() + timedelta(minutes=30)  # the fake clock lives in 1970
        db.commit()
    seen = []

    def poll(call):
        seen.append(len(writes))
        if len(seen) == 2:
            push_captions(account, 2)

    account.on_poll = poll
    assert run(world, usage_id) == "succeeded"
    assert len(account.spawned) == 1  # resumed, not sent again
    assert seen[1] == 0 and seen[-1] == 1  # at the captions, before the end
    assert marker(world, job_id) == 1 and len(writes) == 2


# --- a PDF sent as audio/mpeg ------------------------------------------------------------------


@pytest.fixture
def decoders(world, monkeypatch):  # noqa: F811
    """The real decoding of both providers, with a model that finds no speech behind it"""
    pytest.importorskip("av")
    monkeypatch.setitem(sys.modules, "whisperx", SimpleNamespace())
    runtime = object.__new__(whisperx_core.WhisperXRuntime)
    runtime.lock, runtime.max_audio_seconds, runtime.manifest = threading.RLock(), 7200, {"asr": {}, "vad": {}}
    runtime.device, runtime.compute_type, runtime.batch_size = "cpu", "int8", 1
    runtime._load_asr = lambda: None
    monkeypatch.setattr(whisperx_core, "iter_asr_segments", lambda *a, **k: iter(()))
    # The test image has no ffmpeg. 6.1 fails on a stream without packets, which ends the job
    # in an error; a build that exits 0 with no samples is the case the marker must survive.
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=b""))
    opened = []

    def no_speech(audio, **_options):
        return iter(()), SimpleNamespace(duration=len(audio) / 16000, language="pt", language_probability=0.0)

    class Transcriber:
        device = "cpu"

        def __init__(self, provider):
            self.provider = provider

        def transcribe(self, path, options, on_progress=None):
            opened.append(path.read_bytes()[:5])
            if self.provider == "whisperx":
                return runtime.transcribe(path, options, on_progress=on_progress)
            return whisper_core.transcribe(SimpleNamespace(transcribe=no_speech), path, options, model_name="turbo", on_progress=on_progress)

    monkeypatch.setattr(factory, "get_audio_transcriber", lambda force_provider=None: Transcriber(force_provider))
    monkeypatch.setattr(tasks, "get_es_client", lambda: None)
    monkeypatch.setattr(pipeline, "SessionLocal", world.Session)
    return opened


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("routed", [False, True], ids=["no-route", "route"])
def test_a_pdf_declared_as_audio_is_never_marked(world, writes, decoders, monkeypatch, provider, routed):  # noqa: F811
    if routed:
        world.set_route(["eng-local"], max_attempts=1)
    item = world.add_item()
    if routed:
        world.tick()
    job_id = as_upload(world, item, provider, PDF)  # after the placement: whisperx needs a qualified host
    if routed:
        [placed] = world.celery.local_runs()
        kwargs = dict(placed.kwargs, options=world.item(item).payload["kwargs"]["options"])
    else:
        kwargs = dict(world.item(item).payload["kwargs"], job_id=job_id)
        with world.Session() as db:
            db.delete(db.get(JobDispatch, item))
            db.commit()
        # The last attempt: nothing left to retry
        monkeypatch.setattr(tasks.process_conversion, "max_retries", 0)
    try:
        tasks.process_conversion.run(**kwargs)
    except Exception:  # noqa: BLE001 - the task re-raises its last failure
        pass
    assert decoders == [b"%PDF-"]  # the worker did try to decode it
    assert world.job(job_id).status == JobStatus.FAILED
    assert marker(world, job_id) is None and writes == []


def rule(world, job_id):  # noqa: F811
    """What the authorization rule answers for the job, in Python and in SQL"""
    with world.Session() as db:
        job, mark = db.query(Job, IS_TRANSCRIPTION).filter(Job.id == job_id).one()
        sql = db.query(Job.id).filter(Job.id == job_id, transcription_jobs_clause()).count() == 1
        assert is_transcription_job(job, mark) is sql
        return sql


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("where", ["local", "remote"])
def test_a_document_named_flac_never_becomes_a_transcription(world, decoders, monkeypatch, provider, where):  # noqa: F811
    """The decoder opens it and finds no samples; the job completes, and the rule still refuses it"""
    minio = MagicMock(bucket_audio="audio")
    es = MagicMock()
    es.store_job_result.return_value = True
    monkeypatch.setattr(pipeline, "get_minio_client", lambda: minio)
    monkeypatch.setattr(tasks, "get_es_client", lambda: es)
    if where == "remote":
        item, usage_id = place_remote(world)
    else:
        item = world.add_item()
    job_id = as_upload(world, item, provider)
    path = world.tmp / "audio" / job_id / "contrato.flac"
    path.write_bytes(PDF)

    if where == "remote":  # what the container answers for this file
        result = factory.get_audio_transcriber(force_provider=provider).transcribe(path, {"language": "pt"})
        assert result["duration"] == 0
        usage = response_for(None)["usage"]
        world.fake.account(TOKEN_ID).behaviour = lambda request: (0, protocol.build_response(result, usage))
        assert remote.run(usage_id, session_factory=world.Session, celery=world.celery, redis_client=world.redis,
                          es_client=es) == "succeeded"
    else:
        kwargs = dict(world.item(item).payload["kwargs"], job_id=job_id, source=str(path))
        tasks.process_conversion.run(**kwargs)

    job = world.job(job_id)
    assert decoders == [b"%PDF-"] and job.status == JobStatus.COMPLETED
    assert bool(job.transcript_attempt_id) is (provider == "whisperx")
    assert marker(world, job_id) == 0 and rule(world, job_id) is False


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_pdf_refused_by_a_remote_engine_is_never_marked(world, writes, provider):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = as_upload(world, item, provider, PDF)
    world.fake.account(TOKEN_ID).behaviour = lambda request: (6, protocol.InputRejected("bad media"))
    assert run(world, usage_id) == "failed:INPUT_REJECTED"
    with world.Session() as db:
        assert db.get(EngineUsage, usage_id).outcome == "failed"
    assert world.job(job_id).status == JobStatus.FAILED
    assert marker(world, job_id) is None and writes == []
