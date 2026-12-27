"""
`jobs.is_transcription` written by a local transcription (spec 0028), end to end
through process_conversion.

Every test runs on SQLite and, when ENGINE_CONTROL_TEST_DATABASE_URL names a
disposable `engine_control_test_*` database, on InnoDB. **Only the InnoDB run proves
the locking**: SQLite ignores FOR UPDATE, so a marker written while the attempt still
holds the job's row would pass here and wait on itself in production.
"""

import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import fakeredis
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

import workers.audio as audio_pkg
from shared.database import Base, _add_missing_columns
from shared.models import Job, JobStatus, User
from shared.redis_client import RedisClient
from shared.transcription_jobs import is_transcription_row
from tests.test_execution_profiles_migration import mysql_url
from tests.test_finish_transcription import RESULT, FakeMinio
from tests.test_purge_source_mysql import _drop_every_table
from tests.test_whisperx_contract import sample
from workers import tasks
from workers.audio import factory
from workers.engines import pipeline, transcription_marker

JOB_ID = "11111111-2222-4333-8444-555555555555"
LOCK_WAIT_SECONDS = 2
SEGMENT = {"start": 0.0, "end": 1.0, "text": "olá"}
NO_SPEECH = {"text": "", "segments": [], "word_count": 0, "char_count": 0}
PROVIDERS = ("faster-whisper", "whisperx")
MIGRATION = next((Path(__file__).resolve().parents[2] / "alembic" / "versions").glob("e6f50028b7d1_*.py"))


@pytest.fixture(params=["sqlite", "mysql"])
def engine(request, tmp_path):
    if request.param == "sqlite":
        sql = create_engine(f"sqlite:///{tmp_path}/jobs.db")
    else:
        sql = create_engine(mysql_url(), pool_pre_ping=True)

        @event.listens_for(sql, "connect")
        def _short_lock_wait(dbapi_connection, _record):
            cursor = dbapi_connection.cursor()
            cursor.execute(f"SET SESSION innodb_lock_wait_timeout = {LOCK_WAIT_SECONDS}")
            cursor.close()

        _drop_every_table(sql)
    Base.metadata.create_all(sql)
    yield sql
    if request.param == "mysql":
        _drop_every_table(sql)
    sql.dispose()


@pytest.fixture
def world(engine, monkeypatch, tmp_path):
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)  # as shared.database
    with Session() as db:
        db.add(User(id="u1", username="u", email="u@example.com", hashed_password="x"))
        db.commit()
        db.add(Job(id=JOB_ID, user_id="u1", filename="aula.mp3", job_type="MAIN", source_type="file",
                   mime_type="audio/mpeg", status=JobStatus.PENDING, minio_upload_path=f"audio/{JOB_ID}/aula.mp3"))
        db.commit()
    audio = tmp_path / "audio" / JOB_ID / "aula.mp3"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"ID3" + b"\0" * 97)

    redis_client = RedisClient(client=fakeredis.FakeRedis(decode_responses=True))
    es = MagicMock()
    es.store_job_result.return_value = True
    monkeypatch.setattr(tasks.settings, "temp_storage_path", str(tmp_path))
    for module in (tasks, pipeline):
        monkeypatch.setattr(module, "SessionLocal", Session)
    minio = FakeMinio()
    minio.upload_file = lambda **kwargs: kwargs["object_name"]
    monkeypatch.setattr(pipeline, "get_minio_client", lambda: minio)
    monkeypatch.setattr(tasks, "get_redis_client", lambda: redis_client)
    monkeypatch.setattr(tasks, "get_es_client", lambda: es)
    monkeypatch.setattr(tasks.process_conversion, "retry", MagicMock(side_effect=RuntimeError("RETRY")))

    writes = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record(_conn, _cursor, statement, *_args):
        if statement.startswith("UPDATE jobs SET is_transcription"):
            writes.append(statement)

    def marker():
        with Session() as db:
            return db.execute(text("SELECT is_transcription FROM jobs WHERE id = :i"), {"i": JOB_ID}).scalar()

    def transcribe_as(provider, body, **overrides):
        """Run process_conversion with `body(on_progress)` in the place of the model"""
        def fake(_path, _options, force_provider=None, on_progress=None):
            body(on_progress)
            result = sample() if provider == "whisperx" else dict(RESULT)
            return {**result, **overrides}, SimpleNamespace(compute_type="int8")
        if body is not None:  # None: the real one, over the transcriber the test installed
            monkeypatch.setattr(audio_pkg, "transcribe_with_gpu_fallback", fake)
        return tasks.process_conversion.run(
            job_id=JOB_ID, source_type="file", source=str(audio),
            options={"is_audio": True, "media_kind": "audio", "transcriber_provider": provider})

    def status():
        with Session() as db:
            return db.get(Job, JOB_ID).status

    return SimpleNamespace(Session=Session, engine=engine, es=es, writes=writes, marker=marker, status=status,
                           run=transcribe_as)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_marked_at_the_first_segment_once_and_again_before_completion(world, provider):
    seen = []

    def body(on_progress):
        on_progress(0.0, 60.0)
        seen.append(("0 s", world.marker(), len(world.writes)))
        on_progress(1.0, 60.0, SEGMENT)
        seen.append(("first", world.marker(), len(world.writes)))
        on_progress(2.0, 60.0, segment=SEGMENT)
        seen.append(("second", world.marker(), len(world.writes)))

    world.run(provider, body)

    # On InnoDB the write at the first segment needs the job's row: this fails if it is still locked
    assert seen == [("0 s", None, 0), ("first", 1, 1), ("second", 1, 1)]
    assert world.status() == JobStatus.COMPLETED and world.marker() == 1 and len(world.writes) == 2


@pytest.mark.parametrize("provider", PROVIDERS)
def test_audio_without_speech_is_marked_before_completed_is_published(world, provider):
    seen = []

    def store(**_kwargs):  # whisperx indexes while it holds the row to publish COMPLETED
        seen.append((world.marker(), world.status()))
        return True

    world.es.store_job_result.side_effect = store
    world.run(provider, lambda on_progress: on_progress(0.0, 60.0), **NO_SPEECH)
    assert len(seen) == 1 and seen[0][0] == 1 and seen[0][1] != JobStatus.COMPLETED
    assert world.status() == JobStatus.COMPLETED and len(world.writes) == 1


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_file_that_decodes_to_nothing_is_marked_false(world, provider):
    """Text named .flac opens and yields zero samples: an empty transcription, not proof of media"""
    seen = []
    world.es.store_job_result.side_effect = lambda **_kwargs: seen.append(world.marker()) or True

    def body(on_progress):
        on_progress(0.0, 0.0)
        on_progress(0.0, 0.0, SEGMENT)  # a model may still invent text over no audio

    diarization = {"diarization": {"status": "disabled", "speaker_count": None, "turns": []}, "speakers": []}
    world.run(provider, body, duration=0, **NO_SPEECH, **(diarization if provider == "whisperx" else {}))
    assert world.status() == JobStatus.COMPLETED
    assert world.marker() == 0 and len(world.writes) == 1 and seen == [0]  # before COMPLETED


@pytest.mark.parametrize("missing", [{}, {"duration": None}], ids=["absent", "none"])
def test_an_unknown_duration_leaves_the_marker_as_it_is(world, missing):
    assert transcription_marker.mark_finished(JOB_ID, missing, session_factory=world.Session) is False
    assert world.marker() is None and world.writes == []


def test_a_duration_that_is_not_a_number_marks_nothing_and_does_not_raise(world):
    assert transcription_marker.mark_finished(JOB_ID, {"duration": "12.5"}, session_factory=world.Session) is False
    calls = []
    wrapped = transcription_marker.on_progress(JOB_ID, lambda *args: calls.append(args), session_factory=world.Session)
    for total in (None, "60"):
        wrapped(1.0, total, SEGMENT)
    assert len(calls) == 2 and world.marker() is None and world.writes == []


@pytest.mark.parametrize("provider", PROVIDERS)
def test_an_ending_without_audio_overrules_the_first_segment(world, provider):
    diarization = {"diarization": {"status": "disabled", "speaker_count": None, "turns": []}, "speakers": []}
    seen = []

    def body(on_progress):
        on_progress(1.0, 60.0, SEGMENT)
        seen.append(world.marker())

    world.run(provider, body, duration=0, **NO_SPEECH, **(diarization if provider == "whisperx" else {}))
    assert seen == [1] and world.marker() == 0 and len(world.writes) == 2


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_fallback_to_the_cpu_is_the_same_attempt(world, monkeypatch, provider):
    """The GPU fails after the first segment: the CPU run writes nothing until it ends"""
    devices, seen = ["cuda", "cpu"], []

    class Transcriber:
        compute_type = "int8"

        def __init__(self):
            self.device = devices.pop(0)

        def transcribe(self, _path, _options, on_progress=None):
            on_progress(1.0, 60.0, SEGMENT)
            seen.append((self.device, world.marker(), len(world.writes)))
            if self.device == "cuda":
                raise RuntimeError("CUDA out of memory")
            return sample() if provider == "whisperx" else dict(RESULT)

    monkeypatch.setattr(factory, "get_audio_transcriber", lambda force_provider=None: Transcriber())
    for name in ("mark_gpu_unavailable", "reset_audio_transcriber"):
        monkeypatch.setattr(factory, name, lambda *args: None)
    world.run(provider, None)
    assert seen == [("cuda", 1, 1), ("cpu", 1, 1)]
    assert world.status() == JobStatus.COMPLETED and world.marker() == 1 and len(world.writes) == 2


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_failure_before_any_segment_leaves_no_marker(world, provider):
    def body(on_progress):
        on_progress(0.0, 60.0)
        raise ValueError("decoder")

    with pytest.raises(RuntimeError, match="RETRY"):
        world.run(provider, body)
    assert world.marker() is None and world.writes == []


def test_a_document_sent_with_an_audio_type_is_converted_and_never_marked(world, monkeypatch, tmp_path):
    """Without a route the worker goes by the name: contrato.pdf reaches the document converter"""
    path = tmp_path / "uploads" / JOB_ID / "contrato.pdf"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"%PDF-1.4")
    converted = []
    monkeypatch.setattr(tasks, "should_split_pdf", lambda *a, **k: False)
    monkeypatch.setattr(tasks, "_converter_for", lambda *a, **k: None)
    monkeypatch.setattr(tasks, "_convert", lambda _c, file_path, *a: converted.append(file_path.name) or {
        "markdown": "the contract", "metadata": {"format": "pdf", "size_bytes": 8, "words": 2}})
    tasks.process_conversion.run(job_id=JOB_ID, source_type="file", source=str(path), options={})
    assert converted == ["contrato.pdf"] and world.status() == JobStatus.COMPLETED
    assert world.marker() is None and world.writes == []
    with world.Session() as db:  # its declared type is audio/mpeg (see `world`)
        assert not is_transcription_row(db, db.get(Job, JOB_ID))


def test_a_superseded_attempt_marks_nothing(world):
    def body(on_progress):
        with world.Session() as db:
            job = db.get(Job, JOB_ID)
            job.status, job.transcript_attempt_id = JobStatus.CANCELLED, "other"
            db.commit()
        on_progress(1.0, 60.0, SEGMENT)
        pytest.fail("a superseded attempt must stop")

    world.run("whisperx", body)
    assert world.marker() is None and world.writes == []


@pytest.mark.parametrize("provider", PROVIDERS)
def test_without_the_column_the_transcription_completes_with_a_warning(world, provider, caplog):
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
    with caplog.at_level(logging.WARNING, logger=transcription_marker.__name__):
        world.run(provider, lambda on_progress: on_progress(1.0, 60.0, SEGMENT))
    assert world.status() == JobStatus.COMPLETED
    warnings = [r.getMessage() for r in caplog.records if r.name == transcription_marker.__name__]
    assert len(warnings) == 2 and all("no such column" in w or "Unknown column" in w for w in warnings)


def test_the_orm_reads_and_writes_jobs_without_naming_the_column(world):
    with world.engine.begin() as conn:
        conn.execute(text("ALTER TABLE jobs DROP COLUMN is_transcription"))
    statements = []
    event.listen(world.engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    with world.Session() as db:
        db.add(Job(id="new", user_id="u1", status=JobStatus.PENDING))
        db.commit()
        job = db.query(Job).filter(Job.id == "new").with_for_update().one()
        job.name = "renamed"
        db.commit()
        db.query(Job).filter(Job.id == "new").update({"progress": 5})
        db.commit()
        db.refresh(job)
        assert (job.name, job.progress) == ("renamed", 5)
        db.delete(job)
        db.commit()
    assert {s.split()[0] for s in statements} >= {"SELECT", "INSERT", "UPDATE", "DELETE"}
    assert not [s for s in statements if "is_transcription" in s]


def test_the_marker_does_not_move_updated_at_nor_touch_another_job(world):
    with world.Session() as db:
        db.add(Job(id="other", user_id="u1", status=JobStatus.PENDING))
        db.commit()
        before = db.get(Job, JOB_ID).updated_at
    assert transcription_marker.mark(JOB_ID, session_factory=world.Session) is True
    with world.Session() as db:
        assert db.get(Job, JOB_ID).updated_at == before
        assert db.execute(text("SELECT is_transcription FROM jobs WHERE id = 'other'")).scalar() is None


def test_the_task_time_limit_is_not_swallowed():
    def expired():
        raise SoftTimeLimitExceeded()

    with pytest.raises(SoftTimeLimitExceeded):
        transcription_marker.mark(JOB_ID, session_factory=expired)


def test_an_unreachable_database_is_a_warning_only(caplog):
    def down():
        raise ConnectionError("mysql is down")

    assert transcription_marker.mark(JOB_ID, session_factory=down) is False
    assert "mysql is down" in caplog.text


def test_innodb_a_marker_written_inside_the_attempt_waits_on_itself(world):
    """Why the write goes after the fenced callback: this is what the lock does to it"""
    if world.engine.dialect.name != "mysql":
        pytest.skip("SQLite ignores FOR UPDATE")
    options = {}
    pipeline.begin_transcription_attempt(JOB_ID, options, session_factory=world.Session)
    inside = []
    assert pipeline.with_transcription_attempt(
        JOB_ID, options, lambda: inside.append(transcription_marker.mark(JOB_ID, session_factory=world.Session)),
        session_factory=world.Session)
    assert inside == [False] and world.marker() is None
    assert transcription_marker.mark(JOB_ID, session_factory=world.Session) is True and world.marker() == 1


def _columns(engine):
    return {c["name"] for c in inspect(engine).get_columns("jobs")}


def _migrate(engine, direction, migration=MIGRATION):
    spec = importlib.util.spec_from_file_location("migration", migration)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(revision, direction)()


@pytest.mark.parametrize("add", [lambda e: _migrate(e, "upgrade"), _add_missing_columns], ids=["alembic", "boot"])
def test_the_column_is_added_to_an_existing_table_and_keeps_its_rows(world, add):
    _migrate(world.engine, "downgrade")
    _migrate(world.engine, "downgrade")
    assert "is_transcription" not in _columns(world.engine)
    add(world.engine)
    add(world.engine)
    assert "is_transcription" in _columns(world.engine)
    assert world.marker() is None  # not proven: no backfill


def test_innodb_adds_the_column_without_copying_the_table(world):
    if world.engine.dialect.name != "mysql":
        pytest.skip("ALGORITHM is InnoDB's")
    _migrate(world.engine, "downgrade")
    statements = []
    event.listen(world.engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    _migrate(world.engine, "upgrade")
    [ddl] = [s for s in statements if s.startswith("ALTER TABLE")]
    _migrate(world.engine, "downgrade")
    with world.engine.begin() as conn:  # the server refuses it if the table had to be rebuilt
        conn.execute(text(f"{ddl}, ALGORITHM=INSTANT"))
    assert "is_transcription" in _columns(world.engine)
