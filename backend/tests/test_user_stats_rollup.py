"""
Per-user statistics rollup (shared/user_stats_rollup.py, user_stats_backfill.py,
user_stats_refresh.py, migration_user_stats.py, workers/user_stats_tasks.py) and the
refresh endpoints of api/admin_users_routes.py.

Same database as test_admin_user_stats.py: SQLite, or the disposable MariaDB/MySQL
of ADMIN_STATS_TEST_DB_URL. Redis is fakeredis; nothing is published to a broker.
"""

import importlib.util
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from celery.exceptions import Retry
from sqlalchemy import literal, select
from sqlalchemy.orm import sessionmaker

from shared import admin_user_stats, admin_users, user_stats_backfill as backfill
from shared import user_stats_read, user_stats_refresh, user_stats_rollup as rollup
from shared.engines import ledger
from shared.migration_user_stats import apply_ddl, downgrade, missing_schema, sql_create_index, sql_drop_index
from shared.models import (Job, JobDispatch, JobStatus, UserStatsDay, UserStatsDaily, UserStatsDurationDaily,
                           UserStatsEngineDaily, UserStatsState)
from tests.test_admin_user_stats import (JWT, SP, _engine, _job, _reads_jobs, _statements, _usage,  # noqa: F401
                                         assert_parity, client, db, engine, people, redis, roll, settings, utc)

ROOT_DIR = Path(__file__).resolve().parents[2]
# 2026-06-15 12:00 in São Paulo: today is the 15th, yesterday the 14th
NOW = datetime(2026, 6, 15, 15, 0)


@pytest.fixture
def factory(engine):
    return sessionmaker(bind=engine)


@pytest.fixture
def fake(redis):
    return redis


def clock(start=NOW):
    state = {"now": start}

    def now():
        state["now"] += timedelta(milliseconds=1)
        return state["now"]

    return now


def full_backfill(factory, user_id, now=NOW):
    return backfill.backfill_user(factory, user_id, now_fn=clock(now), pause=0, out=lambda _m: None)


def run_round(factory, fake, now=NOW, **kw):
    return rollup.run_round(factory, fake, now_fn=clock(now), statement_seconds=None, **kw)


def fresh(db):
    """End the test session's transaction: on MariaDB (REPEATABLE READ) its snapshot hides later writes"""
    db.rollback()
    return db


def state_of(db, user_id):
    return fresh(db).get(UserStatsState, user_id)


def rows(db, user_id=None):
    fresh(db)
    out = []
    for model in (UserStatsDaily, UserStatsDurationDaily, UserStatsEngineDaily):
        q = db.query(model)
        if user_id:
            q = q.filter(model.user_id == user_id)
        cols = [c.name for c in model.__table__.columns]
        out.extend(sorted((model.__tablename__,) + tuple(str(getattr(r, c)) for c in cols) for r in q))
    db.rollback()
    return out


def day_row(db, user_id, day):
    fresh(db)
    row = db.get(UserStatsDay, (user_id, day))
    return row


def rolled(db, user_id, day):
    fresh(db)
    s = user_stats_read.read_stats(db, user_id, start=day, end=day)
    db.rollback()
    return s


# -- duration histogram -------------------------------------------------------------------


def test_duration_bounds_and_the_sql_case_agree(engine):
    bounds = rollup.DURATION_BOUNDS
    assert len(bounds) == 78 and bounds[:12] == tuple(range(11)) + (12,) and bounds[-1] == 2 ** 20
    assert all(a < b for a, b in zip(bounds, bounds[1:]))
    values = {-5, -1, 0, 10, 11, 12, 10 ** 9} | {b for b in bounds} | {b - 1 for b in bounds} | {b + 1 for b in bounds}
    with engine.connect() as conn:
        for v in sorted(values):
            assert conn.execute(select(rollup.bucket_case(literal(v)))).scalar() == rollup.duration_bucket(v), v
    assert rollup.duration_bucket(-1) == 0 and rollup.duration_bucket(10 ** 9) == len(bounds) - 1


def test_percentiles_are_exact_up_to_ten_seconds_and_within_a_bucket_above():
    rnd = random.Random(20261214)
    for trial in range(200):
        n = rnd.randint(1, 400)
        values = sorted(int(rnd.lognormvariate(3, 1.5)) for _ in range(n))
        hist = {}
        for v in values:
            b = hist.setdefault(rollup.duration_bucket(v), [0, 0, v, v])
            b[0] += 1
            b[1] += v
            b[2], b[3] = min(b[2], v), max(b[3], v)
        buckets = [(k, *v) for k, v in hist.items()]
        for pct in (50, 90):
            exact = values[-(-n * pct // 100) - 1]
            approx = rollup.percentile(buckets, pct)
            if exact <= 10:
                assert approx == exact
            b = rollup.duration_bucket(exact)
            width = rollup.DURATION_BOUNDS[b + 1] - rollup.DURATION_BOUNDS[b] if b + 1 < 78 else exact
            assert abs(approx - exact) <= width, (trial, pct, exact, approx)
    assert rollup.percentile([], 50) is None


# -- local days ----------------------------------------------------------------------------


def test_runs_split_where_the_utc_offset_changes():
    runs = rollup.day_runs([date(2018, 11, 2) + timedelta(days=i) for i in range(5)])
    assert [(r.first, r.last, r.offset_minutes) for r in runs] == [
        (date(2018, 11, 2), date(2018, 11, 3), -180),
        (date(2018, 11, 4), date(2018, 11, 4), None),  # 23 h: starts at 01:00 -02
        (date(2018, 11, 5), date(2018, 11, 6), -120)]
    assert runs[1].start_utc == datetime(2018, 11, 4, 3) and runs[1].end_utc == datetime(2018, 11, 5, 2)
    assert runs[0].end_utc == runs[1].start_utc and runs[1].end_utc == runs[2].start_utc
    june = rollup.day_runs([date(2026, 5, 1) + timedelta(days=i) for i in range(40)] + [date(2026, 7, 1)])
    assert [(r.first, r.last) for r in june] == [(date(2026, 5, 1), date(2026, 5, 31)),
                                                 (date(2026, 6, 1), date(2026, 6, 9)),
                                                 (date(2026, 7, 1), date(2026, 7, 1))]
    assert june[0].start_utc == datetime(2026, 5, 1, 3) and june[0].offset_minutes == -180


# -- the beat round: which days are recomputed ----------------------------------------------


def test_the_round_recomputes_the_window_and_never_closed_history(people, db, factory, fake):
    a = people.alice
    old = _job(db, a, created=utc("2026-05-01"), size=10)
    _job(db, a, created=utc("2026-06-14"), size=20)
    assert full_backfill(factory, a.id).completed
    # A change no path marks (manual SQL on a closed job): the round does not see it
    db.query(Job).filter(Job.id == old.id).update({Job.file_size_bytes: 999})
    _job(db, a, created=utc("2026-06-15", 14), size=30)
    db.commit()
    result = run_round(factory, fake)
    assert result.ran and result.users == 1 and result.user_days == 2  # yesterday and today only
    assert rolled(db, a.id, date(2026, 5, 1))["totals"]["bytes"] == 10
    assert rolled(db, a.id, date(2026, 6, 15))["totals"]["jobs"] == 1
    state = state_of(db, a.id)
    assert state.computed_at is not None and state.computed_at >= NOW and state.last_job_at == utc("2026-06-15", 14)
    # bob, root and the others have no job: their state is complete at once (nothing to backfill)
    assert state_of(db, people.bob.id).backfill_completed_at is not None


def test_an_open_day_is_revisited_until_it_closes(people, db, factory, fake):
    a = people.alice
    job = _job(db, a, status=JobStatus.PROCESSING, created=utc("2026-06-05"))
    full_backfill(factory, a.id)
    assert day_row(db, a.id, date(2026, 6, 5)).open_jobs == 1
    db.query(Job).filter(Job.id == job.id).update({Job.status: JobStatus.COMPLETED,
                                                   Job.completed_at: utc("2026-06-05", 13)})
    db.commit()
    assert run_round(factory, fake).user_days == 1  # the open day only: nothing in the window
    assert day_row(db, a.id, date(2026, 6, 5)).open_jobs == 0
    assert rolled(db, a.id, date(2026, 6, 5))["totals"]["by_status"]["completed"] == 1
    assert run_round(factory, fake, now=NOW + timedelta(minutes=30)).user_days == 0  # closed: left alone


def test_a_retried_or_deleted_closed_job_marks_its_day(people, db, factory, fake):
    a = people.alice
    retried = _job(db, a, status=JobStatus.FAILED, created=utc("2026-04-10"))
    deleted = _job(db, a, created=utc("2026-04-20"), size=5)
    full_backfill(factory, a.id)
    # Retry through the ledger requeue (a closed job back to pending): marked in its transaction
    fresh(db)  # a new request: its snapshot starts after the backfill wrote the rollup
    dispatch = JobDispatch(feature="transcription", subject_type="job", subject_id=retried.id, job_id=retried.id)
    db.add(dispatch)
    db.flush()
    ledger._job_pending(db, dispatch)
    db.commit()
    assert day_row(db, a.id, date(2026, 4, 10)).dirty_at is not None
    # Delete (DELETE /jobs/{id} marks the day, then deletes, in one transaction)
    rollup.mark_job_day(db, a.id, deleted.created_at)
    db.delete(db.get(Job, deleted.id))
    db.commit()
    result = run_round(factory, fake, now=datetime.utcnow() + timedelta(seconds=1))  # the marks used the real clock
    assert result.users == 1
    assert rolled(db, a.id, date(2026, 4, 10))["totals"]["by_status"]["queued"] == 1
    assert day_row(db, a.id, date(2026, 4, 10)).open_jobs == 1 and day_row(db, a.id, date(2026, 4, 10)).dirty_at is None
    assert rolled(db, a.id, date(2026, 4, 20))["totals"]["jobs"] == 0
    assert day_row(db, a.id, date(2026, 4, 20)) is None  # nothing left that day


def test_a_mark_made_while_reading_survives_the_write(people, db, factory):
    a = people.alice
    _job(db, a, created=utc("2026-06-01"))
    run = rollup.day_runs([date(2026, 6, 1)])[0]
    now = datetime(2026, 6, 15, 12)
    with factory() as s:
        data = rollup.read_run(s, a.id, run)
        s.rollback()
    assert data.marks == {}
    marked = now + timedelta(microseconds=123457)
    rollup.mark_job_day(db, a.id, utc("2026-06-01"), now=marked)
    db.commit()
    with factory() as s:
        rollup.write_run(s, a.id, run, data, now=now)
        s.commit()
    assert day_row(db, a.id, date(2026, 6, 1)).dirty_at == marked and day_row(db, a.id, date(2026, 6, 1)).jobs == 1
    with factory() as s:
        data = rollup.read_run(s, a.id, run)  # sees the mark: its write clears it
        s.rollback()
    assert data.marks == {date(2026, 6, 1): marked}
    with factory() as s:
        rollup.write_run(s, a.id, run, data, now=now)
        s.commit()
    assert day_row(db, a.id, date(2026, 6, 1)).dirty_at is None


def test_a_mark_committed_after_the_read_survives_even_when_written_before_it(people, db, factory, fake, monkeypatch):
    """
    A retry marks the day (dirty_at = t0) inside its transaction, a round starts
    reading at t1 > t0 and its snapshot still sees the job closed, then the retry
    commits at t2 > t1: the write must keep the mark, or the day stays wrong for good.
    The same for a delete (the day's row would be dropped).
    """
    a = people.alice
    job = _job(db, a, status=JobStatus.FAILED, created=utc("2026-04-10"))
    other = _job(db, a, created=utc("2026-04-20"))
    full_backfill(factory, a.id)
    real = rollup.read_run
    done = []
    earlier = NOW - timedelta(hours=1)

    def read_then_commit_the_change(s, user_id, run):
        data = real(s, user_id, run)
        if not done:
            done.append(True)
            with factory() as w:  # the retry's and the delete's transaction, marked before this read began
                w.query(Job).filter(Job.id == job.id).update({Job.status: JobStatus.PROCESSING,
                                                              Job.completed_at: None})
                rollup.mark_job_day(w, a.id, job.created_at, now=earlier)
                rollup.mark_job_day(w, a.id, other.created_at, now=earlier)
                w.query(Job).filter(Job.id == other.id).delete()
                w.commit()
        return data

    monkeypatch.setattr(rollup, "read_run", read_then_commit_the_change)
    days = [date(2026, 4, 10) + timedelta(days=i) for i in range(11)]  # one run: both days
    rollup.recompute_days(factory, a.id, days, statement_seconds=None, now_fn=clock())
    assert done
    # The write's read saw neither mark: both stay, the stale numbers wait for the next round
    assert day_row(db, a.id, date(2026, 4, 10)).dirty_at == earlier
    assert day_row(db, a.id, date(2026, 4, 20)).dirty_at == earlier
    monkeypatch.setattr(rollup, "read_run", real)
    assert run_round(factory, fake).users == 1
    assert rolled(db, a.id, date(2026, 4, 10))["totals"]["by_status"]["processing"] == 1
    assert day_row(db, a.id, date(2026, 4, 10)).dirty_at is None and day_row(db, a.id, date(2026, 4, 10)).open_jobs == 1
    assert rolled(db, a.id, date(2026, 4, 20))["totals"]["jobs"] == 0
    assert day_row(db, a.id, date(2026, 4, 20)) is None


def test_an_attempt_in_flight_keeps_its_day_open_and_idle_tails_stay_out(people, db, factory, fake):
    a = people.alice
    modal = _engine(db, "modal_1", "modal")
    usage = _usage(db, a, modal, status="running", outcome=None, reserved="0.25", created=utc("2026-06-03"))
    _usage(db, a, modal, kind="idle_tail", actual="3", created=utc("2026-06-03"))
    full_backfill(factory, a.id)
    assert day_row(db, a.id, date(2026, 6, 3)).open_attempts == 1
    assert rolled(db, a.id, date(2026, 6, 3))["remote"]["in_flight_usd"] == 0.25
    db.query(type(usage)).filter_by(id=usage.id).update({"status": "settled", "outcome": "succeeded",
                                                          "actual_usd": "0.30"})
    db.commit()
    assert run_round(factory, fake).user_days == 1
    r = rolled(db, a.id, date(2026, 6, 3))["remote"]
    assert (r["settled_usd"], r["in_flight_usd"], r["attempts"], r["in_flight"]) == (0.3, 0, 1, 0)
    assert day_row(db, a.id, date(2026, 6, 3)).open_attempts == 0


def test_the_rollup_is_idempotent(people, db, factory):
    a = people.alice
    modal = _engine(db, "modal_1", "modal")
    for i in range(40):
        created = utc("2026-05-01") + timedelta(hours=13 * i)
        _job(db, a, created=created, started=created, completed=created + timedelta(seconds=i * 7),
             size=i, source=("file", "audio", "image")[i % 3])
        _usage(db, a, modal, actual="0.01", created=created)
    days = [date(2026, 5, 1) + timedelta(days=i) for i in range(25)]
    rollup.recompute_days(factory, a.id, days, statement_seconds=None)
    first = rows(db)
    rollup.recompute_days(factory, a.id, days, statement_seconds=None)
    rollup.recompute_days(factory, a.id, days[5:15], statement_seconds=None)  # overlapping
    rollup.recompute_days(factory, a.id, days[3:4], statement_seconds=None)
    assert rows(db) == first and len(first) > 40


# -- locks ----------------------------------------------------------------------------------


def test_one_round_at_a_time(people, db, factory, fake):
    fake.set(rollup.ROUND_LOCK_KEY, "someone", px=60_000)
    result = run_round(factory, fake)
    assert (result.ran, result.reason) == (False, "busy")


def test_without_redis_there_is_no_round(people, db, factory):
    class Down:
        def set(self, *a, **k):
            raise ConnectionError("down")

    result = run_round(factory, Down())
    assert result.ran is False and result.reason.startswith("redis")


def test_a_locked_user_is_skipped_and_keeps_its_date(people, db, factory, fake):
    a, b = people.alice, people.bob
    _job(db, a, created=utc("2026-06-15", 13))
    _job(db, b, created=utc("2026-06-15", 13))
    run_round(factory, fake, now=NOW - timedelta(hours=1))
    before = state_of(db, a.id).computed_at
    fake.set(rollup.LOCK_KEY.format(user_id=a.id), "refresh", px=60_000)
    result = run_round(factory, fake)
    assert a.id in result.skipped and result.users == 1
    assert state_of(db, a.id).computed_at == before
    assert state_of(db, b.id).computed_at > before


def test_the_lock_is_released_only_by_its_holder(fake):
    mine = rollup.Lock(fake, "k", 60_000)
    assert mine.acquire() and not rollup.Lock(fake, "k", 60_000).acquire()
    fake.delete("k")
    other = rollup.Lock(fake, "k", 60_000)
    assert other.acquire()
    assert mine.renew() is False  # lost: someone else holds it now
    mine.release()
    assert fake.get("k") == other.token


# -- forced refresh: endpoints and task ------------------------------------------------------


def _post(client, user, viewer):
    return client.post(f"/admin/users/{user.id}/stats/refresh", headers={"x-test-user": viewer.id, **JWT})


def _get(client, user, viewer):
    return client.get(f"/admin/users/{user.id}/stats/refresh", headers={"x-test-user": viewer.id, **JWT})


@pytest.fixture
def broker(monkeypatch):
    from workers.celery_app import celery_app

    sent = []

    def send_task(name, args=None, **options):
        sent.append((name, args, options))
        return SimpleNamespace(id=f"task-{len(sent)}")

    monkeypatch.setattr(celery_app, "send_task", send_task)
    return sent


def test_two_clicks_enqueue_one_refresh(people, client, broker, redis):
    first = _post(client, people.alice, people.root)
    assert first.status_code == 202
    assert first.json()["state"] == "queued" and first.json()["already_queued"] is False
    second = _post(client, people.alice, people.admin)
    assert second.status_code == 202 and second.json()["already_queued"] is True
    assert len(broker) == 1
    name, args, options = broker[0]
    assert name == "workers.user_stats_tasks.refresh_user" and args == [people.alice.id]
    assert options["expires"] == 600 and options["queue"] == "ingestify"
    assert _get(client, people.alice, people.root).json()["state"] == "queued"
    # The task id is chosen before publishing and stored by the SET NX itself
    stored = user_stats_refresh.read(redis, people.alice.id)
    assert stored["task_id"] == options["task_id"] and len(options["task_id"]) == 32


def test_the_api_never_overwrites_what_the_worker_wrote(people, client, monkeypatch, redis):
    """The worker pops the message and fails before the API thread returns from send_task"""
    from workers.celery_app import celery_app

    def instant_failure(name, args=None, **options):
        user_stats_refresh.mark_running(redis, args[0])
        user_stats_refresh.mark_failed(redis, args[0], "STATS_REFRESH_FAILED")
        return SimpleNamespace(id=options["task_id"])

    monkeypatch.setattr(celery_app, "send_task", instant_failure)
    _post(client, people.alice, people.root)
    state = _get(client, people.alice, people.root).json()
    assert (state["state"], state["error_code"]) == ("failed", "STATS_REFRESH_FAILED")
    assert redis.ttl(user_stats_refresh.KEY.format(user_id=people.alice.id)) <= user_stats_refresh.FAILED_TTL


def test_a_refresh_that_will_never_report_is_failed_and_can_be_asked_again(people, client, broker, redis):
    """Behind a backlog longer than TASK_EXPIRES the worker drops the message without running it"""
    key = user_stats_refresh.KEY.format(user_id=people.alice.id)
    _post(client, people.alice, people.root)
    stored = user_stats_refresh.read(redis, people.alice.id)

    def store(**fields):
        redis.set(key, json.dumps({**stored, **fields}), keepttl=True)

    expired = datetime.utcnow() - timedelta(seconds=user_stats_refresh.TASK_EXPIRES)
    store(requested_at=expired.isoformat())
    assert _get(client, people.alice, people.root).json()["state"] == "queued"  # within the grace
    assert _post(client, people.alice, people.root).json()["already_queued"] is True
    store(requested_at=(expired - timedelta(seconds=user_stats_refresh.QUEUE_GRACE + 1)).isoformat())
    state = _get(client, people.alice, people.root).json()
    assert (state["state"], state["error_code"]) == ("failed", "STATS_REFRESH_TIMEOUT")
    again = _post(client, people.alice, people.root).json()
    assert again["state"] == "queued" and again["already_queued"] is False and len(broker) == 2
    # A worker killed past the hard time limit: the same
    stored = user_stats_refresh.read(redis, people.alice.id)
    killed = datetime.utcnow() - timedelta(seconds=user_stats_refresh.TASK_TIME_LIMIT
                                           + user_stats_refresh.QUEUE_GRACE + 1)
    store(state="running", started_at=killed.isoformat())
    assert _get(client, people.alice, people.root).json()["error_code"] == "STATS_REFRESH_TIMEOUT"
    assert _post(client, people.alice, people.root).json()["already_queued"] is False and len(broker) == 3


def test_a_broker_failure_is_503_and_frees_the_button(people, client, monkeypatch, redis):
    from workers.celery_app import celery_app

    def down(*a, **k):
        raise ConnectionError("broker down")

    monkeypatch.setattr(celery_app, "send_task", down)
    r = _post(client, people.alice, people.root)
    assert (r.status_code, r.json()["detail"]["code"]) == (503, "QUEUE_UNAVAILABLE")
    assert redis.get(user_stats_refresh.KEY.format(user_id=people.alice.id)) is None
    assert _get(client, people.alice, people.root).json()["state"] == "idle"


def test_who_may_refresh(people, client, broker):
    for viewer in (people.op, people.aud, people.alice):
        assert _post(client, people.alice, viewer).status_code == 403
        assert _get(client, people.alice, viewer).status_code == 403
    assert client.post(f"/admin/users/{people.alice.id}/stats/refresh").status_code == 401
    r = client.post("/admin/users/nobody/stats/refresh", headers={"x-test-user": people.root.id, **JWT})
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "USER_NOT_FOUND")
    assert not broker


def test_the_refresh_task_goes_queued_running_idle(people, db, client, broker, redis, factory, monkeypatch):
    from workers import user_stats_tasks

    a = people.alice
    _job(db, a, created=datetime.utcnow() - timedelta(minutes=5))
    monkeypatch.setattr(user_stats_tasks, "SessionLocal", factory)
    monkeypatch.setattr(user_stats_tasks, "_redis", lambda: redis)
    seen = []
    real = rollup.refresh_user

    def spy(*args, **kwargs):
        seen.append(user_stats_refresh.read(redis, a.id)["state"])
        return real(*args, statement_seconds=None, **{k: v for k, v in kwargs.items() if k != "statement_seconds"})

    monkeypatch.setattr(rollup, "refresh_user", spy)
    assert _post(client, a, people.root).json()["computed_at"] is None
    result = user_stats_tasks.refresh_user.run(a.id)
    assert result["ok"] is True and seen == ["running"]
    fresh(db)
    state = _get(client, a, people.root).json()
    assert state["state"] == "idle" and state["computed_at"] is not None
    body = client.get(f"/admin/users/{a.id}/stats", headers={"x-test-user": people.root.id, **JWT}).json()
    assert body["totals"]["jobs"] == 1 and body["computed_at"] == state["computed_at"]
    assert body["history_complete"] is True


def test_a_failed_refresh_says_so_and_can_be_asked_again(people, client, broker, redis, factory, monkeypatch):
    from workers import user_stats_tasks

    monkeypatch.setattr(user_stats_tasks, "SessionLocal", factory)
    monkeypatch.setattr(user_stats_tasks, "_redis", lambda: redis)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(rollup, "refresh_user", boom)
    _post(client, people.alice, people.root)
    assert user_stats_tasks.refresh_user.run(people.alice.id)["error_code"] == "STATS_REFRESH_FAILED"
    state = _get(client, people.alice, people.root).json()
    assert (state["state"], state["error_code"]) == ("failed", "STATS_REFRESH_FAILED")
    assert redis.ttl(user_stats_refresh.KEY.format(user_id=people.alice.id)) <= user_stats_refresh.FAILED_TTL
    again = _post(client, people.alice, people.root).json()
    assert again["state"] == "queued" and again["already_queued"] is False and len(broker) == 2


def test_a_refresh_waits_for_the_round_holding_the_user(people, redis, factory, monkeypatch):
    from workers import user_stats_tasks

    monkeypatch.setattr(user_stats_tasks, "SessionLocal", factory)
    monkeypatch.setattr(user_stats_tasks, "_redis", lambda: redis)
    redis.set(rollup.LOCK_KEY.format(user_id=people.alice.id), "beat", px=60_000)
    with pytest.raises(Retry):
        user_stats_tasks.refresh_user.run(people.alice.id)
    assert user_stats_refresh.read(redis, people.alice.id)["state"] == "queued"


# -- backfill --------------------------------------------------------------------------------


def _history(db, user, days=60):
    modal = _engine(db, "modal_1", "modal")
    for i in range(days * 2):
        created = utc("2026-04-01") + timedelta(hours=12 * i, minutes=i)
        _job(db, user, created=created, started=created, completed=created + timedelta(seconds=3 * i),
             size=i, status=(JobStatus.COMPLETED, JobStatus.FAILED)[i % 5 == 0])
        if i % 7 == 0:
            _usage(db, user, modal, actual="0.02", created=created)


def test_an_interrupted_backfill_resumes_to_the_same_rows(people, db, factory):
    a = people.alice
    _history(db, a)
    first = backfill.backfill_user(factory, a.id, now_fn=clock(), pause=0, chunk_days=5, target_jobs=8,
                                   max_chunks=3, out=lambda _m: None)
    assert first.chunks == 3 and not first.completed
    cursor = state_of(db, a.id).backfill_cursor
    assert cursor is not None and state_of(db, a.id).backfill_completed_at is None
    db.rollback()
    second = backfill.backfill_user(factory, a.id, now_fn=clock(), pause=0, chunk_days=5, target_jobs=8,
                                    out=lambda _m: None)
    assert second.completed and second.chunks > 0
    resumed = rows(db)
    state = state_of(db, a.id)
    assert state.backfill_completed_at is not None and state.computed_at is not None
    db.rollback()
    # A full run from scratch writes exactly the same rows
    for model in (UserStatsDaily, UserStatsDurationDaily, UserStatsEngineDaily, UserStatsDay, UserStatsState):
        db.query(model).delete()
    db.commit()
    assert full_backfill(factory, a.id).completed
    assert rows(db) == resumed
    s = user_stats_read.read_stats(db, a.id, start=date(2026, 4, 1), end=date(2026, 6, 15))
    assert_parity(s, admin_user_stats.stats(db, a.id, start=date(2026, 4, 1), end=date(2026, 6, 15), tz=SP))
    assert backfill.backfill_user(factory, a.id, now_fn=clock(), out=lambda _m: None).skipped == "already complete"


def test_chunks_shrink_to_the_target(people, db, factory):
    a = people.alice
    for i in range(30):
        _job(db, a, created=utc("2026-05-10") + timedelta(minutes=i))
    _job(db, a, created=utc("2026-05-01"))
    out = []
    result = backfill.backfill_user(factory, a.id, now_fn=clock(), pause=0, chunk_days=14, target_jobs=10,
                                    out=out.append)
    assert result.completed and result.jobs == 31
    assert any("2026-05-10 .. 2026-05-10" in line for line in out)


def test_a_dry_run_writes_nothing(people, db, factory):
    _history(db, people.alice, days=10)
    out = []
    result = backfill.backfill_user(factory, people.alice.id, now_fn=clock(), dry_run=True, out=out.append)
    assert result.skipped == "dry run" and "20 MAIN jobs" in out[0]
    assert rows(db) == [] and db.query(UserStatsState).count() == 0


def test_verify_compares_a_day_with_the_live_aggregation(people, db, factory):
    _history(db, people.alice, days=5)
    full_backfill(factory, people.alice.id)
    assert backfill.compare_day(db, people.alice.id, date(2026, 4, 2)) == []
    db.query(UserStatsDaily).filter(UserStatsDaily.day == date(2026, 4, 2)).update({UserStatsDaily.bytes: 0})
    db.commit()
    assert any("bytes" in d for d in backfill.compare_day(db, people.alice.id, date(2026, 4, 2)))


# -- the detail page reads the rollup too (phase B) ----------------------------------------------


def test_the_detail_reads_the_rollup_once_the_history_is_complete(engine, people, db, monkeypatch):
    from shared.models import Project

    a = people.alice
    project = Project(id="p1", user_id=a.id, name="p", name_key="p")
    db.add(project)
    db.commit()
    _job(db, a, created=datetime.utcnow() - timedelta(days=2), size=10, pages=2, project=project)
    _job(db, a, created=datetime.utcnow() - timedelta(days=90), size=5, source="url", status=JobStatus.FAILED)
    live = admin_users.get_user(db, a.id)
    roll(db, a.id)
    seen = _statements(engine, full=True)
    detail = admin_users.get_user(db, a.id)
    assert not [q for q in seen if _reads_jobs(q)]  # a million jobs or one: the same few rollup rows
    for key in ("jobs_total", "jobs_by_status", "bytes_uploaded", "pages_total", "last_job_at", "usage"):
        assert detail[key] == live[key], key
    assert [p["jobs_total"] for p in detail["projects"]] == [p["jobs_total"] for p in live["projects"]] == [1]


# -- marks never break the caller ----------------------------------------------------------------


def test_a_mark_without_the_tables_is_ignored():
    from shared.database import Base
    from shared.models import User

    plain = sa.create_engine("sqlite://")
    Base.metadata.create_all(plain, tables=[User.__table__])
    with sessionmaker(bind=plain)() as s:
        s.add(User(id="u", email="u@example.com", username="u", hashed_password="x"))
        rollup.mark_job_day(s, "u", datetime(2026, 1, 1))
        s.commit()
        assert s.get(User, "u") is not None


# -- schema: migration script and alembic --------------------------------------------------------


def test_the_index_is_built_online_on_mariadb():
    assert sql_create_index(True) == ("CREATE INDEX ix_jobs_user_type_created ON jobs (user_id, job_type, created_at) "
                                      "WAIT 5 ALGORITHM=INPLACE LOCK=NONE")
    assert "ALGORITHM=INPLACE LOCK=NONE" in sql_drop_index(True)
    assert "ALGORITHM" not in sql_create_index(False)


def _old_jobs_engine():
    plain = sa.create_engine("sqlite://", poolclass=sa.pool.StaticPool)
    with plain.begin() as conn:
        conn.execute(sa.text("CREATE TABLE jobs (id VARCHAR(36) PRIMARY KEY, user_id VARCHAR(36), "
                             "job_type VARCHAR(20), created_at DATETIME)"))
    return plain


def test_the_migration_is_idempotent_and_reversible():
    plain = _old_jobs_engine()
    assert len(missing_schema(plain)) == 6
    applied = apply_ddl(plain, out=lambda _m: None)
    assert applied[0].startswith("CREATE INDEX ix_jobs_user_type_created") and len(applied) == 6
    assert missing_schema(plain) == [] and apply_ddl(plain, out=lambda _m: None) == []
    assert len(downgrade(plain, out=lambda _m: None)) == 6
    assert len(missing_schema(plain)) == 6


def test_the_alembic_revision_follows_the_chain():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = ROOT_DIR / "alembic" / "versions" / "d4a30031b2c3_user_stats_rollup.py"
    spec = importlib.util.spec_from_file_location("rev_user_stats", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    assert (revision.revision, revision.down_revision) == ("d4a30031b2c3", "c3f30030a1b2")
    plain = _old_jobs_engine()

    def run(fn):
        with plain.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                getattr(revision, fn)()

    run("upgrade")
    run("upgrade")
    assert missing_schema(plain) == []
    run("downgrade")
    assert len(missing_schema(plain)) == 6


def test_the_index_is_on_the_model_and_never_created_at_boot():
    from shared import database

    assert "ix_jobs_user_type_created" in {i.name for i in Job.__table__.indexes}
    assert all(table != "jobs" for table, _ in database._ADDED_INDEXES.values())


def test_the_backfill_starts_at_the_local_day_of_the_oldest_attempt(people, db, factory):
    """An attempt at 01:00 UTC on June 1 has period_start June 1 but is a São Paulo May 31:
    with no older MAIN job left, the backfill must still start on May 31 and keep its spend."""
    a = people.alice
    modal = _engine(db, "modal_1", "modal")
    _job(db, a, created=utc("2026-06-10"), started=utc("2026-06-10"), completed=utc("2026-06-10") + timedelta(seconds=5))
    _usage(db, a, modal, actual="0.05", created=utc("2026-06-01", hour=1))
    assert backfill.user_range(db, a.id, NOW) == (date(2026, 5, 31), date(2026, 6, 15))
    assert full_backfill(factory, a.id).completed
    days = {r.day for r in fresh(db).query(UserStatsEngineDaily).filter(UserStatsEngineDaily.user_id == a.id)}
    assert date(2026, 5, 31) in days


# -- Codex review of e56e49e ---------------------------------------------------------------------


def test_a_surviving_old_ledger_row_keeps_the_history_incomplete(people, db, factory, fake):
    """The old jobs were deleted, their attempts stayed: neither the round nor a refresh may
    declare the history complete, so the backfill still writes the old spend."""
    a, b = people.alice, people.bob
    modal = _engine(db, "modal_1", "modal")
    _job(db, a, created=utc("2026-06-15", 13))
    _usage(db, a, modal, actual="0.05", created=utc("2026-05-01"))
    _usage(db, b, modal, actual="0.07", created=utc("2026-05-02"))  # bob: no recent activity at all
    assert run_round(factory, fake).ran
    assert state_of(db, a.id).backfill_completed_at is None
    assert state_of(db, b.id) is None or state_of(db, b.id).backfill_completed_at is None
    # The forced refresh of a user never computed takes the same decision
    db.query(UserStatsState).delete()
    db.commit()
    rollup.refresh_user(factory, fake, a.id, now_fn=clock(), statement_seconds=None)
    assert state_of(db, a.id).backfill_completed_at is None
    for user, day, usd in ((a, date(2026, 5, 1), 0.05), (b, date(2026, 5, 2), 0.07)):
        result = full_backfill(factory, user.id)
        assert result.completed and result.skipped == ""
        assert rolled(db, user.id, day)["remote"]["settled_usd"] == usd


def test_a_long_outage_is_caught_up_in_slices_without_losing_days(people, db, factory, fake):
    """Back after more than MAX_RUN_DAYS days: each round covers at most MAX_RUN_DAYS days from
    where the user stopped, and computed_at only moves through the days actually covered."""
    a = people.alice
    _job(db, a, created=utc("2026-03-30"), size=1)
    assert full_backfill(factory, a.id, now=utc("2026-04-01")).completed
    gap = [utc("2026-04-05"), utc("2026-04-25"), utc("2026-05-10"), utc("2026-06-14")]
    for created in gap:
        _job(db, a, created=created, size=10)
    now = NOW
    for _ in range(6):
        result = run_round(factory, fake, now=now)
        assert result.user_days <= rollup.MAX_RUN_DAYS
        if state_of(db, a.id).computed_at >= now:
            break
        assert result.user_days > 0
        now += timedelta(minutes=30)
    else:
        pytest.fail("the catch-up never reached today")
    for created in gap:
        assert rolled(db, a.id, rollup.local_day(created))["totals"]["bytes"] == 10, created


def test_the_first_catch_up_round_does_not_claim_today(people, db, factory, fake):
    a = people.alice
    _job(db, a, created=utc("2026-03-30"))
    full_backfill(factory, a.id, now=utc("2026-04-01"))
    _job(db, a, created=utc("2026-04-20"), size=7)
    _job(db, a, created=utc("2026-05-20"), size=8)
    run_round(factory, fake)
    computed = state_of(db, a.id).computed_at
    assert computed < NOW and rollup.local_day(computed) <= date(2026, 5, 1)
    assert rolled(db, a.id, date(2026, 4, 20))["totals"]["bytes"] == 7
    # A forced refresh advances by the same slices
    rollup.refresh_user(factory, fake, a.id, now_fn=clock(), statement_seconds=None)
    later = state_of(db, a.id).computed_at
    assert computed < later < NOW
    assert rolled(db, a.id, date(2026, 5, 20))["totals"]["bytes"] == 8
    # Nothing left after the slice: the next refresh is valid up to its first read
    rollup.refresh_user(factory, fake, a.id, now_fn=clock(), statement_seconds=None)
    assert state_of(db, a.id).computed_at >= NOW


def test_users_deferred_by_the_budget_go_first_next_round(people, db, factory, fake):
    """A budget smaller than the work: the next round starts with the users this one deferred,
    the never completed ones included, so nobody waits forever."""
    users = sorted([people.alice, people.bob, people.admin, people.op], key=lambda u: u.id)
    for user in users:
        _job(db, user, created=utc("2026-06-15", 13))
    for user in users[:3]:
        full_backfill(factory, user.id)
    db.query(UserStatsState).filter(UserStatsState.user_id == users[3].id).delete()  # never complete
    db.commit()
    seen = set()
    for i in range(len(users)):
        ticks = iter(range(10 ** 6))
        result = rollup.run_round(factory, fake, now_fn=clock(NOW + timedelta(minutes=30 * i)),
                                  clock=lambda: next(ticks), budget_seconds=2, statement_seconds=None)
        assert result.users == 1  # the budget lets one user through per round
        seen |= {u.id for u in users} - set(result.skipped)
    assert seen == {u.id for u in users}
