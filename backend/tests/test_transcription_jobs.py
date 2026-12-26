"""
The transcription-job rule (spec 0028): the same answer in Python and in SQL, on the
same rows, on SQLite and (ENGINE_CONTROL_TEST_DATABASE_URL, disposable) on InnoDB.
"""

import itertools

import pytest
from sqlalchemy import not_, select
from sqlalchemy.orm import sessionmaker

from shared.models import Job, JobStatus
from shared.transcription_jobs import IS_TRANSCRIPTION, is_transcription_job, transcription_jobs_clause
from tests.test_transcription_marker import engine  # noqa: F401  (fixture: sqlite, mysql)

SOURCES = ("audio", "file", "url", None)
MARKERS = (True, False, None)
ATTEMPTS = ("attempt-1", None)


@pytest.fixture
def db(engine):  # noqa: F811
    with sessionmaker(bind=engine)() as session:
        for n, (source, marker, attempt, status) in enumerate(
                itertools.product(SOURCES, MARKERS, ATTEMPTS, JobStatus)):
            job = Job(id=f"j{n}", source_type=source, transcript_attempt_id=attempt, status=status,
                      mime_type="audio/mpeg")  # declared by the client: never counts
            session.add(job)
            session.flush()
            session.execute(Job.__table__.update().where(Job.__table__.c.id == job.id).values(is_transcription=marker))
        session.commit()
        yield session


def test_python_and_sql_agree_on_every_combination(db):
    rows = db.execute(select(Job, IS_TRANSCRIPTION)).all()
    assert len(rows) == len(SOURCES) * len(MARKERS) * len(ATTEMPTS) * len(JobStatus)
    python = {job.id for job, marker in rows if is_transcription_job(job, marker)}
    clause = transcription_jobs_clause()
    assert {i for (i,) in db.query(Job.id).filter(clause)} == python
    # Total: a NULL source or marker is a "no", also when negated
    assert {i for (i,) in db.query(Job.id).filter(not_(clause))} == {job.id for job, _ in rows} - python


@pytest.mark.parametrize("source,marker,attempt,status,expected", [
    ("audio", None, None, JobStatus.PENDING, True),
    ("file", True, None, JobStatus.PROCESSING, True),
    ("file", None, "a", JobStatus.COMPLETED, True),
    ("file", True, "a", JobStatus.COMPLETED, True),
    ("file", False, "a", JobStatus.COMPLETED, False),  # the new worker found no audio in it
    ("file", None, "a", JobStatus.PROCESSING, False),  # set before the file is decoded
    ("file", None, "a", JobStatus.FAILED, False),
    ("file", None, None, JobStatus.COMPLETED, False),
    ("file", False, None, JobStatus.COMPLETED, False),
])
def test_the_rule(source, marker, attempt, status, expected):
    job = Job(source_type=source, transcript_attempt_id=attempt, status=status, mime_type="audio/mpeg")
    assert is_transcription_job(job, marker) is expected


def test_the_marker_is_in_the_table_but_not_mapped(db):
    assert "is_transcription" in Job.__table__.c
    assert "is_transcription" not in Job.__mapper__.attrs
    assert "is_transcription" not in str(select(Job))
    with pytest.raises(TypeError):
        Job(is_transcription=True)
