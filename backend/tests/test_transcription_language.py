"""The language of a transcription: checked where a request enters and again where a worker takes the job."""
import json
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from api import live_routes
from shared import webhooks
from shared.error_catalog import describe, render
from shared.engines import ledger
from shared.models import Engine, EngineFeatureState, EngineUsage, Job, JobDispatch, JobStatus, Project
from shared.transcription_language import LANGUAGES, REFUSED, TranscriptionLanguageInvalid, language_of, normalized
from tests._fake_modal import response_for
from tests.test_remote_engine import MODAL, TOKEN_ID, TOKEN_SECRET, place_remote, run, world  # noqa: F401  (fixture)
from tests.test_upload_projects import db, env, jwt  # noqa: F401  (fixtures)
from workers import tasks
from workers.audio import factory
from workers.engines import pipeline, remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.modal_apps import protocol

CODE = "AUDIO_LANGUAGE_INVALID"
ENDPOINTS = ["/upload", "/transcribe", "/convert"]
INVALID = ["xx", "portuguese", "pt-BR", "p" * 300]
PROVIDERS = ["faster-whisper", "whisperx"]


# --- the check -------------------------------------------------------------------------------


def test_the_list_is_the_decoder_s():
    tokenizer = pytest.importorskip("faster_whisper.tokenizer")
    assert LANGUAGES == set(tokenizer._LANGUAGE_CODES)


@pytest.mark.parametrize("value, expected", [("pt", "pt"), ("PT", "pt"), (" En ", "en"), ("yue", "yue"),
                                             ("", None), ("  ", None), (None, None)])
def test_case_is_ignored_and_empty_means_detect(value, expected):
    assert normalized(value) == expected


@pytest.mark.parametrize("value", [*INVALID, REFUSED, 7, ["pt"]])
def test_anything_else_is_refused_without_repeating_it(value):
    with pytest.raises(TranscriptionLanguageInvalid) as refused:
        normalized(value)
    assert refused.value.code == CODE and str(refused.value) == f"{CODE}: not an accepted language code"


def test_the_older_option_name_wins_and_is_checked_too():
    assert language_of({"audio_language": "ES", "language": "pt"}) == "es"
    assert language_of({"audio_language": "", "language": "pt"}) == "pt"
    assert language_of({}) is None
    with pytest.raises(TranscriptionLanguageInvalid):
        language_of({"audio_language": "xx", "language": "pt"})


# --- the routes ------------------------------------------------------------------------------


def post(env, endpoint, name="meeting.mp4", data=b"video-fixture-bytes", mime="video/mp4", **fields):  # noqa: F811
    source = {"source_type": "file"} if endpoint == "/convert" else {}
    return env.client.post(endpoint, headers=jwt(), files={"file": (name, data, mime)},
                           data={"project": "Meetings", **source, **fields})


def refused(env, response):  # noqa: F811
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": CODE, "message": render(CODE)}
    assert env.db.query(Job).count() == 0 and env.enqueued == []
    assert env.db.query(Project).count() == 0 and [p for p in env.tmp.rglob("*") if p.is_file()] == []


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("value", INVALID)
def test_a_route_refuses_an_unknown_language_before_creating_anything(env, endpoint, value):  # noqa: F811
    refused(env, post(env, endpoint, language=value))


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_the_kind_is_read_from_the_name_that_is_stored(env, endpoint):  # noqa: F811
    refused(env, post(env, endpoint, "aula.mp3 ", b"ID3", "application/octet-stream", language="klingon"))


@pytest.mark.parametrize("endpoint", ["/upload", "/convert"])
@pytest.mark.parametrize("name", ["notes.pdf", "notes.pdf "])
def test_a_document_ignores_the_language(env, endpoint, name):  # noqa: F811
    response = post(env, endpoint, name, b"%PDF-test", "application/octet-stream", language="pt-BR")
    assert response.status_code == 200, response.text
    assert env.db.get(Job, response.json()["job_id"]).transcription_profile is None
    assert "language" not in (env.enqueued[-1]["options"] or {})


@pytest.mark.parametrize("source_type", ["url", "gdrive", "dropbox"])
@pytest.mark.parametrize("value, stored", [("klingon", REFUSED), ("PT", "pt"), ("", None)])
def test_a_source_of_unknown_kind_is_accepted_without_the_value(env, caplog, source_type, value, stored):  # noqa: F811
    response = env.client.post("/convert", headers={**jwt(), "X-Source-Token": "t"}, data={
        "project": "Meetings", "source_type": source_type, "source": "https://example.com/a", "language": value})
    assert response.status_code == 200, response.text
    job = env.db.get(Job, response.json()["job_id"])
    assert job.transcription_profile["language"] == stored
    assert env.enqueued[-1]["options"].get("language") == stored
    everywhere = response.text + str(job.transcription_profile) + str(env.enqueued) + caplog.text
    assert "klingon" not in everywhere


@pytest.mark.parametrize("endpoint", ["/upload", "/convert"])
def test_a_file_of_unknown_kind_is_accepted_without_the_value(env, caplog, endpoint):  # noqa: F811
    response = post(env, endpoint, "recording.bin", b"\0" * 16, "application/octet-stream", language="klingon")
    assert response.status_code == 200, response.text
    job = env.db.get(Job, response.json()["job_id"])
    assert job.transcription_profile["language"] == REFUSED
    assert env.enqueued[-1]["options"]["language"] == REFUSED
    assert "klingon" not in response.text + str(job.transcription_profile) + str(env.enqueued) + caplog.text


@pytest.mark.parametrize("endpoint", ENDPOINTS)
@pytest.mark.parametrize("value, expected", [("PT", "pt"), ("", None)])
def test_a_route_stores_the_normalized_language(env, endpoint, value, expected):  # noqa: F811
    response = post(env, endpoint, language=value)
    assert response.status_code == 200, response.text
    assert env.db.get(Job, response.json()["job_id"]).transcription_profile["language"] == expected
    queued = env.enqueued[-1]
    assert queued.get("kwargs", queued)["options"].get("language") == expected


def test_the_case_of_the_language_does_not_make_another_job(env):  # noqa: F811
    first, second = post(env, "/transcribe", language="pt"), post(env, "/transcribe", language="PT")
    assert second.json()["job_id"] == first.json()["job_id"] and len(env.enqueued) == 1


@pytest.mark.parametrize("value", ["xx", "en", "PT", ""])
def test_a_live_session_takes_portuguese_only(value):
    assert live_routes.CreateSession().language == "pt"
    with pytest.raises(ValueError):
        live_routes.CreateSession(language=value)


# --- jobs queued before the check ------------------------------------------------------------


def queued_with(world, item, provider, stored, filename="aula.mp3", mime="audio/mpeg"):  # noqa: F811
    """Give a queued item the language "xx", in the job's profile or only in the message's options"""
    from shared.config import get_settings
    from shared.models import JobDispatch
    from shared.transcription import make_profile
    with world.Session() as db_:
        d = db_.get(JobDispatch, item)
        options = dict(d.payload["kwargs"]["options"], transcriber_provider=provider)
        job = db_.get(Job, d.job_id)
        job.source_type, job.filename, job.mime_type = "file", filename, mime
        if stored == "profile":
            job.transcription_profile = dict(make_profile(get_settings(), options), language="xx")
        else:
            options[stored] = "xx"
        d.payload = dict(d.payload, kwargs=dict(d.payload["kwargs"], options=options))
        db_.commit()
        return d.job_id


def engine_states(world):  # noqa: F811
    with world.Session() as db_:
        return ([(e.id, e.status, e.health, e.health_reason, e.health_until, e.consecutive_failures)
                 for e in db_.query(Engine).order_by(Engine.id)], db_.query(EngineFeatureState).count())


def failed_for_good(world, item, job_id):  # noqa: F811
    job = world.job(job_id)
    assert job.status == JobStatus.FAILED and describe(CODE)[0] in job.error_message
    assert "xx" not in job.error_message
    error = json.loads(webhooks.build_payload(job, "delivery", "job.failed"))["data"]["error"]
    assert error == {"code": CODE, "message": describe(CODE)[0]}
    if item is not None:
        assert world.item(item).state == "failed"
        with world.Session() as db_:
            [usage] = db_.query(EngineUsage).all()
            assert usage.outcome == "failed" and usage.error_code == CODE and not usage.actual_usd
            assert usage.counts_toward_attempts is False and world.item(item).job_failures == 0


@pytest.fixture
def no_engine(world, monkeypatch):  # noqa: F811
    """The local model may not even be asked for, and nothing may be retried"""
    load = MagicMock(side_effect=AssertionError("the local engine was opened"))
    monkeypatch.setattr(factory, "get_audio_transcriber", load)
    retry = MagicMock(side_effect=AssertionError("the job was retried"))
    monkeypatch.setattr(tasks.process_conversion, "retry", retry)
    es = MagicMock()
    es.store_job_result.return_value = True
    monkeypatch.setattr(tasks, "get_es_client", lambda: es)
    monkeypatch.setattr(pipeline, "SessionLocal", world.Session)
    yield
    load.assert_not_called()
    retry.assert_not_called()


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("stored", ["profile", "language", "audio_language"])
@pytest.mark.parametrize("declared", [("aula.mp3", "audio/mpeg"), ("notes.pdf", "application/pdf")])
def test_a_queued_job_without_a_route_fails_before_the_local_engine(world, no_engine, provider, stored, declared):  # noqa: F811
    """Also when the job was taken for a document and a worker transcribes it all the same"""
    item = world.add_item()
    job_id = queued_with(world, item, provider, stored, *declared)
    kwargs = dict(world.item(item).payload["kwargs"], job_id=job_id)
    with world.Session() as db_:
        db_.delete(db_.get(type(world.item(item)), item))
        db_.commit()
    before = engine_states(world)
    assert tasks.process_conversion.run(**kwargs)["status"] == "failed"
    failed_for_good(world, None, job_id)
    assert engine_states(world) == before


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("stored", ["profile", "language", "audio_language"])
def test_a_queued_job_on_the_local_step_fails_before_the_engine(world, no_engine, provider, stored):  # noqa: F811
    world.set_route(["eng-local"])
    item = world.add_item()
    world.tick()
    job_id = queued_with(world, item, provider, stored)
    [placed] = world.celery.local_runs()
    before = engine_states(world)
    result = tasks.process_conversion.run(**dict(placed.kwargs, options=world.item(item).payload["kwargs"]["options"]))
    assert result["status"] == "failed"
    failed_for_good(world, item, job_id)
    assert engine_states(world) == before


@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize("stored", ["profile", "language", "audio_language"])
def test_a_queued_job_on_a_remote_engine_sends_nothing_and_leaves_it_as_it_was(world, provider, stored):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = queued_with(world, item, provider, stored)
    sent = []
    world.fake.account(TOKEN_ID).behaviour = lambda request: sent.append(request) or (0, response_for(request))
    before = engine_states(world)
    assert MODAL in [engine[0] for engine in before[0]]
    assert run(world, usage_id) == f"failed:{CODE}"
    failed_for_good(world, item, job_id)
    assert sent == [] and engine_states(world) == before


def test_a_resumed_remote_call_is_refused_and_nothing_is_sent_again(world):  # noqa: F811
    item, usage_id = place_remote(world)
    job_id = queued_with(world, item, "faster-whisper", "profile")
    account = world.fake.account(TOKEN_ID)
    # A worker without the check sent the call, recorded it and died
    ledger.claim_remote(usage_id, "dead:1", "attempt-x", lambda db, u, e: None, session_factory=world.Session)
    adapter = ModalAdapter({"slug": "modal_1"}, {"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET},
                           modal_module=world.fake, clock=world.clock)
    call = adapter._runner().transcribe.spawn(protocol.build_request(
        attempt_key="attempt-x", media=b"ID3", suffix=".mp3", options={}, deadline_unix=world.clock.now + 600))
    spawned = datetime.utcnow() - timedelta(minutes=5)
    ledger.record_call(usage_id, "dead:1", call.object_id, spawned, spawned + timedelta(minutes=30),
                       session_factory=world.Session)
    with world.Session() as db_:
        db_.get(EngineUsage, usage_id).heartbeat_at = datetime.utcnow() - timedelta(minutes=3)
        db_.commit()
    assert run(world, usage_id) == f"failed:{CODE}"
    assert len(account.spawned) == 1
    job = world.job(job_id)
    assert job.status == JobStatus.FAILED and job.error_message == f"{CODE}: {describe(CODE)[0]}"
    assert world.item(item).state == "failed" and world.item(item).job_failures == 0


def downloads(monkeypatch, name, data):
    class Handler:
        async def download(self, source, temp_path, auth_token=None):
            path = temp_path / name
            path.write_bytes(data)
            return path
    monkeypatch.setattr(tasks, "get_source_handler", lambda source_type: Handler())


def test_a_downloaded_recording_with_a_refused_language_fails_before_the_engine(world, no_engine, monkeypatch):  # noqa: F811
    downloads(monkeypatch, "episode.mp3", b"ID3" + b"\0" * 64)
    job_id = world.add_job()
    before = engine_states(world)
    result = tasks.process_conversion.run(job_id=job_id, source_type="url", source="https://example.com/a",
                                          options={"language": REFUSED})
    assert result["status"] == "failed"
    failed_for_good(world, None, job_id)
    assert engine_states(world) == before


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_downloaded_recording_with_a_refused_language_never_joins_the_backlog(  # noqa: F811
        world, no_engine, monkeypatch, provider):
    """With a route it would wait for an engine, and hold budget, only to be refused"""
    downloads(monkeypatch, "episode.mp3", b"ID3" + b"\0" * 64)
    world.set_route(["eng-local"])
    world.dispatcher_alive()
    job_id = world.add_job()
    result = tasks.process_conversion.run(job_id=job_id, source_type="url", source="https://example.com/a",
                                          options={"language": REFUSED, "transcriber_provider": provider})
    assert result["status"] == "failed"
    failed_for_good(world, None, job_id)
    with world.Session() as db_:
        assert db_.query(JobDispatch).count() == 0 and db_.query(EngineUsage).count() == 0


def test_a_downloaded_document_converts_whatever_the_language(world, no_engine, monkeypatch):  # noqa: F811
    downloads(monkeypatch, "notes.html", b"<p>ok</p>")
    monkeypatch.setattr(tasks, "_converter_for", lambda *a, **k: object())
    monkeypatch.setattr(tasks, "_convert", lambda *a, **k: {"markdown": "ok", "metadata": {}})
    job_id = world.add_job()
    tasks.process_conversion.run(job_id=job_id, source_type="url", source="https://example.com/a",
                                 options={"language": REFUSED})
    assert world.job(job_id).status == JobStatus.COMPLETED


def test_the_refusal_is_final_and_never_counted():
    counted, terminal, off_minutes = remote.ERROR_POLICY[CODE]
    assert (counted, terminal, off_minutes) == (False, True, None)


def test_a_remote_call_carries_the_normalized_language(world):  # noqa: F811
    item, usage_id = place_remote(world)
    queued_with(world, item, "faster-whisper", "language")
    from shared.models import JobDispatch
    with world.Session() as db_:
        d = db_.get(JobDispatch, item)
        options = dict(d.payload["kwargs"]["options"], language="PT")
        d.payload = dict(d.payload, kwargs=dict(d.payload["kwargs"], options=options))
        db_.commit()
    sent = []
    world.fake.account(TOKEN_ID).behaviour = lambda request: sent.append(request) or (0, response_for(request))
    assert run(world, usage_id) == "succeeded"
    assert sent[0]["options"]["language"] == "pt"
