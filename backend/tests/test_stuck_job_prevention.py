"""
Stuck-job prevention (incident of 2026-12-06): two transcription jobs stayed
`pending` for 1 h 30 although engines had room.

- gap 3: a backlog row re-created for a subject that already had attempts (route
  drained, then the job came back) could never be placed - every placement hit the
  ledger's unique (subject, attempt) - and its reservation of an engine did not hold
  against requeued (priority 0) items;
- the reservation safety net;
- the maximum wait in the backlog (QUEUE_WAIT_EXCEEDED);
- the monitor for orphaned `pending` jobs;
- the alert for a backlog that stopped moving.
"""

import json
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import fakeredis
import pytest
from pydantic import ValidationError
from sqlalchemy import update

from shared import broker_unacked
from shared.engines import alerts, dispatch, routing
from shared.models import AdminAudit, EngineUsage, FeatureRoute, Job, JobDispatch, JobStatus, LiveSession
from tests._engines_world import ROOT, World
from workers.engines import dispatcher, sweeper

LOCAL = "eng-local"


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    yield w
    w.close()


def placed_on(world, dispatch_id):
    d = world.item(dispatch_id)
    return d.engine_id if d.state in ("assigned", "running") else None


def _earlier_attempts(world, dispatch_id, attempts=(1, 2), finished_at=None):
    """Settled, failed usage rows of the item's subject left by a previous backlog row of the same job"""
    d = world.item(dispatch_id)
    with world.Session() as db:
        for attempt in attempts:
            db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type=d.subject_type,
                               subject_id=d.subject_id, attempt=attempt, job_id=d.job_id, user_id=d.user_id,
                               period_start=world.now.date(), status="settled", outcome="failed",
                               error_code="INTERNAL", actual_usd=0, heartbeat_at=world.now,
                               created_at=world.now - timedelta(minutes=10), finished_at=finished_at))
        db.commit()


# --- A. gap 3: the reproduction -----------------------------------------------------------


def test_a_recreated_backlog_row_is_placed_after_the_attempts_of_the_row_it_replaces(world):
    """
    Production, items 13 and 14: a route drain deleted the backlog rows of two jobs
    that had already failed attempts 1 and 2; the jobs came back with new rows
    (placements=0). Every placement inserted attempt=1, hit uq_usage_subject_attempt,
    was rolled back as a transient "conflict" and retried on the next tick - for 1 h 30.
    """
    fake = world.add_remote("fake_1")
    world.set_route([LOCAL], [fake])
    item = world.add_item(user=ROOT, remote_allowed=True, media=15.4)
    _earlier_attempts(world, item)

    for second in range(0, 30, 5):
        world.tick(world.now + timedelta(seconds=second))

    d = world.item(item)
    assert d.state == "assigned", "the item was never placed"
    usage = world.usage(d.usage_id)
    assert usage.attempt == 3  # after the two attempts of the row it replaces
    assert d.placements == 1


def test_a_reservation_holds_its_engine_against_requeued_items(world):
    """
    Production: items 13 and 14 reserved modal_1 at 18:57:33, yet modal_1 then ran
    25+ items requeued at priority 0. Those sort ahead of the reserving item, so they
    were tried before the tick knew of the reservation.
    """
    fake = world.add_remote("fake_1")  # one slot
    world.set_route([fake], [LOCAL])
    patient = world.add_item(user=ROOT, remote_allowed=True, media=10, wait=600, blocked_engine_id=fake,
                             skip_count=10, exclude_engines=[{"engine_id": LOCAL, "until": None}])
    requeued = world.add_item(user=ROOT, remote_allowed=True, media=10, wait=60, priority=0)

    world.tick()

    assert placed_on(world, patient) == fake
    assert placed_on(world, requeued) == LOCAL


def test_a_recreated_row_placed_by_the_fallback_continues_the_attempt_numbers(world):
    """The dispatcher-down fallback reserves the local engine itself; it numbered attempts from 1 too"""
    world.set_route([LOCAL])  # dispatcher never seen: down, fallback local_direct
    job_id = world.add_job()
    with world.Session() as db:
        db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                           subject_id=job_id, attempt=1, job_id=job_id, period_start=world.now.date(),
                           status="settled", outcome="failed", actual_usd=0, heartbeat_at=world.now))
        db.commit()
    payload = dispatch.transcription_payload(job_id, "/x.mp3", {}, "ingestify-audio")

    assert dispatch.submit(feature="transcription", job_id=job_id, user_id=ROOT, is_admin=True, payload=payload,
                           today=None, celery=world.celery, session_factory=world.Session) == "fallback"

    with world.Session() as db:
        attempts = sorted(a for a, in db.query(EngineUsage.attempt).filter(EngineUsage.subject_id == job_id))
    assert attempts == [1, 2]


def test_a_failing_reservation_insert_is_logged(world, monkeypatch, caplog):
    world.set_route([LOCAL])
    item = world.add_item()
    _earlier_attempts(world, item, attempts=(1,))
    monkeypatch.setattr(dispatcher, "_next_attempt", lambda db, cand: 1)  # the old numbering

    with caplog.at_level(logging.WARNING, logger="workers.engines.dispatcher"):
        world.tick()

    assert world.item(item).state == "waiting"
    assert any("could not be reserved on local" in r.getMessage() for r in caplog.records)


# --- A. the reservation safety net -------------------------------------------------------


def _account_with_money_in_flight(world):
    """fake_1 keeps 0.60 of its 1.50 in flight (a probe, not a job slot): an item of 1.00 does not fit"""
    fake = world.add_remote("fake_1", limit_usd="2")
    with world.Session() as db:
        db.add(EngineUsage(kind="probe", engine_id=fake, feature="transcription",
                           period_start=world.now.date().replace(day=1), status="running",
                           reserved_usd=Decimal("0.60"), estimated_usd=Decimal("0.60")))
        db.commit()
    world.set_route([fake], [LOCAL])
    return fake


def _patient_that_does_not_fit(world, **extra):
    """
    An item holding a reservation of fake_1 that it cannot use, kept off the local
    engine (the shape of items 13 and 14: reserved, never placed).
    """
    fake = _account_with_money_in_flight(world)
    patient = world.add_item(user=ROOT, remote_allowed=True, media=1000, wait=3600, blocked_engine_id=fake,
                             exclude_engines=[{"engine_id": LOCAL, "until": None}], **extra)
    return fake, patient


def test_a_reservation_that_places_nothing_idles_its_engine_until_the_safety_net_releases_it(world):
    fake, patient = _patient_that_does_not_fit(world, skip_count=10, blocked_at=world.now)
    later = world.add_item(user=ROOT, remote_allowed=True, media=10, priority=0)

    world.tick()
    assert placed_on(world, later) == LOCAL  # fake_1 stays reserved for the patient one
    assert world.item(patient).blocked_engine_id == fake

    # 30 minutes later the reservation has placed nothing: released and audited
    other = world.add_item(user=ROOT, remote_allowed=True, media=10, priority=0)
    world.tick(world.now + timedelta(seconds=dispatcher.RESERVATION_MAX_SECONDS))
    d = world.item(patient)
    assert (d.blocked_engine_id, d.blocked_at, d.skip_count, d.state) == (None, None, 0, "waiting")
    assert placed_on(world, other) == fake  # fake_1 is open to everyone again
    with world.Session() as db:
        audit = db.query(AdminAudit).filter(AdminAudit.action == "dispatch.reservation_released").one()
    assert (audit.target_type, audit.target_id, audit.actor_user_id) == ("job_dispatch", str(patient), None)
    assert audit.before["blocked_engine_id"] == fake
    assert audit.after["engine"] == "fake_1" and audit.after["actor"] == "dispatcher"
    assert audit.after["held_seconds"] == dispatcher.RESERVATION_MAX_SECONDS


def test_the_safety_net_also_releases_after_thirty_more_skips(world, caplog):
    skips = dispatcher.SKIP_LIMIT + dispatcher.RESERVATION_MAX_SKIPS
    fake, patient = _patient_that_does_not_fit(world, skip_count=skips, blocked_at=world.now)

    with caplog.at_level(logging.WARNING, logger="workers.engines.dispatcher"):
        world.tick()

    d = world.item(patient)
    assert (d.blocked_engine_id, d.skip_count) == (None, 0)
    assert any("released, it may go to any engine" in r.getMessage() for r in caplog.records)


def test_a_reservation_held_before_blocked_at_existed_is_judged_by_its_skips(world):
    # Production rows 13 and 14: reserved before the column existed, 594 skips later
    fake, patient = _patient_that_does_not_fit(world, skip_count=594)
    world.tick()
    assert world.item(patient).blocked_engine_id is None


def test_a_young_reservation_is_kept(world):
    fake, patient = _patient_that_does_not_fit(world, skip_count=25, blocked_at=world.now - timedelta(minutes=29))
    world.tick()
    d = world.item(patient)
    assert (d.blocked_engine_id, d.skip_count) == (fake, 25)
    with world.Session() as db:
        assert db.query(AdminAudit).count() == 0


def test_the_skip_that_earns_a_reservation_stamps_it(world):
    fake = _account_with_money_in_flight(world)
    patient = world.add_item(user=ROOT, remote_allowed=True, media=1000, wait=100, skip_count=9,
                             exclude_engines=[{"engine_id": LOCAL, "until": None}])
    world.add_item(user=ROOT, remote_allowed=True, media=100, wait=50)  # 0.10: fits next to the 0.60

    world.tick()

    d = world.item(patient)
    assert (d.blocked_engine_id, d.blocked_at) == (fake, world.now)


def test_one_engine_is_reserved_by_one_item_at_a_time(world):
    """Items 13 and 14 both reserved modal_1 in the same tick; a second item now only counts its skip"""
    fake = _account_with_money_in_flight(world)
    off_local = [{"engine_id": LOCAL, "until": None}]
    first = world.add_item(user=ROOT, remote_allowed=True, media=1000, wait=100, skip_count=9,
                           exclude_engines=off_local)
    second = world.add_item(user=ROOT, remote_allowed=True, media=1000, wait=90, skip_count=9,
                            exclude_engines=off_local)
    world.add_item(user=ROOT, remote_allowed=True, media=100, wait=50)

    world.tick()

    assert world.item(first).blocked_engine_id == fake
    assert (world.item(second).blocked_engine_id, world.item(second).skip_count) == (None, 10)


def test_an_item_over_its_users_remote_limit_earns_no_reservation(world):
    """It cannot run on the remote engine this period: passing it over is not a skip"""
    fake = world.add_remote("fake_1")
    world.set_route([fake], [LOCAL], remote_allowed_for="all", user_period_limit_usd=Decimal("0.05"),
                    remote_data_notice="n")
    with world.Session() as db:  # ROOT already settled 0.04 this period
        db.add(EngineUsage(kind="job", engine_id=fake, feature="transcription", subject_type="job",
                           subject_id="spent", attempt=1, user_id=ROOT, period_start=world.now.date().replace(day=1),
                           status="settled", outcome="succeeded", actual_usd=Decimal("0.04"),
                           heartbeat_at=world.now))
        db.commit()
    over = world.add_item(user=ROOT, remote_allowed=True, media=20, wait=100, skip_count=9,  # 0.04 + 0.02 > 0.05
                          exclude_engines=[{"engine_id": LOCAL, "until": None}])
    later = world.add_item(user=None, remote_allowed=True, media=10, wait=50)  # no user: no per-user limit

    world.tick()

    assert placed_on(world, later) == fake  # passed `over` on an engine it may use ...
    d = world.item(over)
    assert (d.blocked_engine_id, d.skip_count) == (None, 9)


# --- B. the maximum wait in the backlog --------------------------------------------------


def _sweep(world, at=None, redis_client=None):
    return sweeper.sweep(celery=world.celery, session_factory=world.Session, now=at or world.now,
                         redis_client=redis_client or world.redis)


@pytest.fixture
def no_alerts(monkeypatch):
    monkeypatch.setattr(alerts, "sent", [])
    return alerts.sent


def test_an_item_waiting_longer_than_six_hours_fails_with_its_own_code(world, no_alerts):
    world.set_route([LOCAL])
    item = world.add_item(wait=routing.DEFAULT_MAX_WAIT_SECONDS)

    counts = _sweep(world)

    d = world.item(item)
    assert counts["wait_exceeded"] == 1
    assert (d.state, d.error_code) == ("failed", "QUEUE_WAIT_EXCEEDED")
    job = world.job(d.job_id)
    assert job.status == JobStatus.FAILED and "6 h" in job.error_message and job.completed_at is not None
    status = world.redis.get_job_status(d.job_id)
    assert status["status"] == "failed" and status["error"] == job.error_message


def test_an_item_just_under_the_limit_keeps_waiting(world, no_alerts):
    world.set_route([LOCAL])
    item = world.add_item(wait=routing.DEFAULT_MAX_WAIT_SECONDS - 60)
    assert _sweep(world)["wait_exceeded"] == 0
    assert world.item(item).state == "waiting"


def test_the_route_sets_its_own_limit_whatever_kept_the_item(world, no_alerts):
    # The item could run (local has room) but nothing ever placed it: the reason does not matter
    world.set_route([LOCAL], max_wait_seconds=600)
    stuck = world.add_item(wait=601, state="probing")
    fresh = world.add_item(wait=599)

    _sweep(world)

    assert (world.item(stuck).state, world.item(stuck).error_code) == ("failed", "QUEUE_WAIT_EXCEEDED")
    assert world.item(fresh).state == "waiting"
    assert "10 min" in world.job(world.item(stuck).job_id).error_message


def test_a_requeued_item_waits_from_the_end_of_its_last_attempt(world, no_alerts):
    # A 7 h old item whose attempt ran until 10 minutes ago is back in the queue, not stuck
    world.set_route([LOCAL])
    item = world.add_item(wait=7 * 3600, placements=1, job_failures=1, priority=0)
    _earlier_attempts(world, item, attempts=(1,), finished_at=world.now - timedelta(minutes=10))
    assert _sweep(world)["wait_exceeded"] == 0
    assert world.item(item).state == "waiting"


def test_an_item_requeued_while_earlier_ones_fail_keeps_waiting(world, no_alerts, monkeypatch):
    """
    Codex P2 (PR #146): both items are selected past the limit; while the first one
    fails, the second starts an attempt and is requeued (version bumped, wait restarted).
    The commit after the first failure expires the selected rows, so the second one is
    refreshed with its new version: the failure must use the version selected, not that one.
    """
    from shared.engines import ledger

    world.set_route([LOCAL])
    first = world.add_item(wait=8 * 3600)
    second = world.add_item(wait=7 * 3600)
    real_fail = ledger.fail_dispatch
    raced = []

    def fail_while_second_is_requeued(db, d, *args, **kwargs):
        if not raced:
            raced.append(d.id)
            with world.Session() as other:  # the attempt: placed, ran, failed, requeued
                row = other.get(JobDispatch, second)
                other.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                                      subject_id=row.subject_id, attempt=1, job_id=row.job_id,
                                      period_start=world.now.date(), status="settled", outcome="failed",
                                      actual_usd=0, heartbeat_at=world.now,
                                      created_at=world.now - timedelta(minutes=5), finished_at=world.now))
                other.execute(update(JobDispatch).where(JobDispatch.id == second).values(
                    version=JobDispatch.version + 2, placements=1, job_failures=1, priority=0))
                other.commit()
        return real_fail(db, d, *args, **kwargs)

    monkeypatch.setattr(ledger, "fail_dispatch", fail_while_second_is_requeued)

    assert _sweep(world)["wait_exceeded"] == 1
    assert raced == [first]
    assert world.item(first).error_code == "QUEUE_WAIT_EXCEEDED"
    assert (world.item(second).state, world.item(second).error_code) == ("waiting", None)


def test_reservations_released_unclaimed_never_reset_the_clock(world, no_alerts):
    # Placed, never claimed by a worker, released, placed again...: still waiting all along
    world.set_route([LOCAL])
    item = world.add_item(wait=7 * 3600, placements=3)
    d = world.item(item)
    with world.Session() as db:
        for attempt in (1, 2, 3):
            db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                               subject_id=d.subject_id, attempt=attempt, job_id=d.job_id,
                               period_start=world.now.date(), status="released", heartbeat_at=world.now,
                               created_at=world.now - timedelta(minutes=attempt), finished_at=world.now))
        db.commit()
    assert _sweep(world)["wait_exceeded"] == 1
    assert world.item(item).error_code == "QUEUE_WAIT_EXCEEDED"


def test_an_item_in_backoff_is_not_waiting_yet(world, no_alerts):
    world.set_route([LOCAL])
    item = world.add_item(wait=7 * 3600, not_before=world.now + timedelta(minutes=5))
    assert _sweep(world)["wait_exceeded"] == 0
    assert world.item(item).state == "waiting"


def test_a_draining_route_hands_its_backlog_back_instead(world, no_alerts):
    world.set_route([LOCAL], state="draining")
    item = world.add_item(wait=7 * 3600)
    assert _sweep(world)["wait_exceeded"] == 0
    assert world.item(item).state == "waiting"


def test_max_wait_seconds_is_validated_stored_and_shown(world):
    with pytest.raises(ValidationError):
        routing.RouteSpec(steps=[{"engine_ids": ["local"]}], max_wait_seconds=60)
    with world.Session() as db:
        route, _ = routing.put_route(db, "transcription",
                                     routing.RouteSpec(steps=[{"engine_ids": ["local"]}], max_wait_seconds=3600),
                                     version=None, actor_user_id=None, auth_method="cli")
        assert route.max_wait_seconds == 3600
        assert routing.describe(route, {}, "transcription")["max_wait_seconds"] == 3600
        assert routing.load_route(db, "transcription").wait_limit_seconds == 3600
        audit = db.query(AdminAudit).filter(AdminAudit.action == "route.set").one()
        assert audit.after["max_wait_seconds"] == 3600

        route, _ = routing.put_route(db, "transcription", routing.RouteSpec(steps=[{"engine_ids": ["local"]}]),
                                     version=None, actor_user_id=None, auth_method="cli")
        assert route.max_wait_seconds is None
        assert routing.load_route(db, "transcription").wait_limit_seconds == 21600


# --- D. the backlog alert ------------------------------------------------------------------


def test_a_backlog_older_than_thirty_minutes_alerts_once_per_hour(world, no_alerts):
    world.set_route([LOCAL])
    world.add_item(wait=31 * 60)
    world.add_item(wait=60)

    assert _sweep(world)["backlog_alerts"] == 1
    assert _sweep(world, world.now + timedelta(seconds=30))["backlog_alerts"] == 0  # deduplicated

    [alert] = no_alerts
    assert alert["event"] == "backlog_stalled" and alert["engine"] is None
    assert alert["details"] == {"feature": "transcription", "oldest_wait_seconds": 31 * 60, "waiting": 2,
                                "alert_after_seconds": 1800, "max_wait_seconds": 21600}
    ttl = world.redis.client.ttl("engines:backlog_alert:transcription")
    assert 3500 < ttl <= 3600


def test_a_younger_backlog_does_not_alert(world, no_alerts):
    world.set_route([LOCAL])
    world.add_item(wait=29 * 60)
    assert _sweep(world)["backlog_alerts"] == 0 and no_alerts == []


def test_without_redis_the_alert_is_skipped_not_repeated(world, no_alerts, caplog):
    class Down:
        def set(self, *a, **k):
            raise ConnectionError("down")

    world.set_route([LOCAL])
    world.add_item(wait=31 * 60)
    broken = SimpleNamespace(client=Down(), set_job_status=lambda **k: None)
    with caplog.at_level(logging.WARNING, logger="workers.engines.sweeper"):
        assert _sweep(world, redis_client=broken)["backlog_alerts"] == 0
    assert no_alerts == []
    assert any("the oldest backlog item has waited 31 min" in r.getMessage() for r in caplog.records)


# --- C. orphaned pending jobs ----------------------------------------------------------------


@pytest.fixture
def monitor(world, monkeypatch):
    from workers import figure_tasks, monitoring

    broker, purged = fakeredis.FakeRedis(), []
    monkeypatch.setattr("shared.audio_originals.delete_unrecorded_originals", lambda *a: None)  # no storage here
    monkeypatch.setattr(monitoring, "SessionLocal", world.Session)
    monkeypatch.setattr(monitoring, "get_redis_client", lambda: world.redis)
    monkeypatch.setattr(monitoring, "_purge_source_if_requested", purged.append)
    monkeypatch.setattr(monitoring, "get_stuck_jobs", lambda **kw: [])
    monkeypatch.setattr(monitoring, "get_stuck_pages", lambda **kw: [])
    monkeypatch.setattr(figure_tasks, "sweep", lambda **kw: None)
    monkeypatch.setattr(monitoring.settings, "monitoring_enabled", True)
    monkeypatch.setattr(broker_unacked, "broker_client", lambda: broker)
    return SimpleNamespace(m=monitoring, broker=broker, purged=purged)


def _pending_since(world, job_id, minutes):
    at = datetime.utcnow() - timedelta(minutes=minutes)
    with world.Session() as db:
        db.execute(update(Job).where(Job.id == job_id).values(created_at=at, updated_at=at))
        db.commit()


def _seen_before(world, *job_ids, seconds_ago=3600):
    """An earlier run of the monitor already found these jobs without a broker message"""
    import time

    world.redis.client.set("monitoring:pending_orphan_suspects",
                           json.dumps({j: time.time() - seconds_ago for j in job_ids}))


def test_a_job_pending_for_two_hours_with_nothing_to_run_it_fails(world, monitor):
    job_id = world.add_job()
    _pending_since(world, job_id, 121)

    # One run without a broker message is not enough (P1): it may be in a worker's hands
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 0
    assert world.job(job_id).status == JobStatus.PENDING
    sightings = json.loads(world.redis.client.get("monitoring:pending_orphan_suspects"))
    assert list(sightings) == [job_id]

    _seen_before(world, job_id, seconds_ago=monitor.m.PENDING_ORPHAN_CONFIRM_SECONDS)  # a run later
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 1

    job = world.job(job_id)
    assert job.status == JobStatus.FAILED and "2 h" in job.error_message and job.completed_at is not None
    assert world.redis.get_job_status(job_id)["status"] == "failed"
    assert monitor.purged == [job_id]


def test_orphans_are_still_found_on_a_database_without_the_live_sessions_table(world, monitor):
    """An existing deployment that never enabled live transcription has no live_sessions table (init_db)"""
    from shared.queries import get_orphaned_pending_jobs

    with world.Session() as db:
        LiveSession.__table__.drop(db.get_bind())
    job_id = world.add_job()
    _pending_since(world, job_id, 180)

    assert [j for j, _ in get_orphaned_pending_jobs(threshold_minutes=120)] == [job_id]
    _seen_before(world, job_id)
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 1
    assert world.job(job_id).status == JobStatus.FAILED


@pytest.mark.parametrize("case", ["young", "backlog_row", "attempt_in_flight", "live_session", "queued_in_broker",
                                  "delivered_unacked", "requeued_since"])
def test_a_pending_job_that_something_still_holds_is_left_alone(world, monitor, case):
    job_id = world.add_job()
    _pending_since(world, job_id, 30 if case == "young" else 180)
    with world.Session() as db:
        if case == "backlog_row":
            db.add(JobDispatch(feature="transcription", subject_type="job", subject_id=job_id, job_id=job_id,
                               state="waiting", payload={}, exclude_engines=[], enqueued_at=world.now,
                               updated_at=world.now))
        elif case == "attempt_in_flight":  # its heartbeat stopped long ago: the sweeper owns it, not this
            db.add(EngineUsage(kind="job", engine_id=LOCAL, feature="transcription", subject_type="job",
                               subject_id=job_id, attempt=1, job_id=job_id, period_start=world.now.date(),
                               status="running", heartbeat_at=world.now - timedelta(hours=3)))
        elif case == "live_session":
            db.add(LiveSession(job_id=job_id, state="created", backend="b", model="m", language="pt",
                               worker_id="w", generation=1))
        elif case == "requeued_since":
            db.execute(update(Job).where(Job.id == job_id).values(updated_at=datetime.utcnow()))
        db.commit()
    message = json.dumps({"headers": {"id": "t1", "task": "workers.tasks.process_conversion",
                                      "kwargsrepr": repr({"job_id": job_id})}})
    if case == "queued_in_broker":
        monitor.broker.lpush("ingestify-audio", message)  # today's path: a long Celery queue
    elif case == "delivered_unacked":
        monitor.broker.hset("unacked", "tag-1", json.dumps([json.loads(message), "", "ingestify-audio"]))
    _seen_before(world, job_id)

    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 0
    assert world.job(job_id).status == JobStatus.PENDING


def test_an_unreadable_broker_judges_nothing(world, monitor, monkeypatch):
    job_id = world.add_job()
    _pending_since(world, job_id, 180)

    def down():
        raise ConnectionError("broker down")

    monkeypatch.setattr(broker_unacked, "broker_client", down)
    _seen_before(world, job_id)
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 0
    assert world.job(job_id).status == JobStatus.PENDING


def test_a_job_placed_between_the_query_and_the_lock_is_left_alone(world, monitor):
    job_id = world.add_job()
    _pending_since(world, job_id, 180)
    with world.Session() as db:
        db.add(JobDispatch(feature="transcription", subject_type="job", subject_id=job_id, job_id=job_id,
                           state="assigned", payload={}, exclude_engines=[], enqueued_at=world.now,
                           updated_at=world.now))
        db.commit()
    assert monitor.m._fail_orphaned_pending_job(job_id, world.redis, 120) is False
    assert world.job(job_id).status == JobStatus.PENDING


def test_job_ids_in_broker_finds_queued_and_unacked_messages():
    client = fakeredis.FakeRedis()
    client.lpush("ingestify", json.dumps({"headers": {"argsrepr": "('aaaa-1', 'file')"}}))
    client.hset("unacked", "t", json.dumps([{"headers": {"kwargsrepr": "{'job_id': 'bbbb-2'}"}}, "", "q"]))
    client.sadd("_kombu.binding.ingestify", "x")  # not a queue
    assert broker_unacked.job_ids_in_broker(client, ["aaaa-1", "bbbb-2", "cccc-3"]) == {"aaaa-1", "bbbb-2"}
    assert broker_unacked.job_ids_in_broker(client, []) == set()


# --- schema: boot upgrade and alembic a1e20028c9f5 ----------------------------------------


def _old_tables():
    import sqlalchemy as sa
    from sqlalchemy.pool import StaticPool

    engine = sa.create_engine("sqlite://", poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE job_dispatches (id INTEGER PRIMARY KEY, blocked_engine_id VARCHAR(36))"))
        conn.execute(sa.text("CREATE TABLE feature_routes (feature VARCHAR(40) PRIMARY KEY)"))
        conn.execute(sa.text("INSERT INTO job_dispatches (id) VALUES (1)"))
        conn.execute(sa.text("INSERT INTO feature_routes (feature) VALUES ('transcription')"))
    return engine


def _columns(engine):
    import sqlalchemy as sa

    inspector = sa.inspect(engine)
    return ({c["name"] for c in inspector.get_columns("job_dispatches")} >= {"blocked_at"},
            {c["name"] for c in inspector.get_columns("feature_routes")} >= {"max_wait_seconds"})


def test_boot_upgrade_adds_both_columns():
    import sqlalchemy as sa

    from shared.database import _add_missing_columns

    engine = _old_tables()
    _add_missing_columns(engine)
    _add_missing_columns(engine)  # idempotent
    assert _columns(engine) == (True, True)
    with engine.begin() as conn:
        assert conn.execute(sa.text("SELECT blocked_at FROM job_dispatches")).scalar() is None
        assert conn.execute(sa.text("SELECT max_wait_seconds FROM feature_routes")).scalar() is None


def test_migration_round_trip():
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "a1e20028c9f5_stuck_job_prevention.py"
    spec = importlib.util.spec_from_file_location("rev_stuck_jobs", path)
    revision = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(revision)
    assert revision.down_revision == "a8e20028c9f5"

    def run(engine, fn):
        with engine.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                getattr(revision, fn)()

    engine = _old_tables()
    run(engine, "upgrade")
    run(engine, "upgrade")  # idempotent
    assert _columns(engine) == (True, True)
    run(engine, "downgrade")
    assert _columns(engine) == (False, False)


def test_the_model_matches_the_boot_upgrade():
    from shared.database import _ADDED_COLUMNS

    assert "blocked_at" in JobDispatch.__table__.columns and "blocked_at" in _ADDED_COLUMNS["job_dispatches"]
    assert "max_wait_seconds" in FeatureRoute.__table__.columns
    assert "max_wait_seconds" in _ADDED_COLUMNS["feature_routes"]


# --- review of PR #146 -------------------------------------------------------------------


class _RacingBroker(fakeredis.FakeRedis):
    """A worker takes the queued message into `unacked` right after `unacked` is first read"""

    def __init__(self, message, **kw):
        super().__init__(**kw)
        self.message = message
        self.lpush("ingestify-audio", message)
        self.moved = False

    def hvals(self, name):
        values = super().hvals(name)
        if not self.moved:
            self.moved = True
            self.lrem("ingestify-audio", 0, self.message)
            self.hset("unacked", "tag-1", json.dumps([json.loads(self.message), "", "ingestify-audio"]))
        return values


def test_p1_a_message_taken_by_a_worker_during_the_scan_is_still_found():
    message = json.dumps({"headers": {"kwargsrepr": repr({"job_id": "dddd-4"})}})
    assert broker_unacked.job_ids_in_broker(_RacingBroker(message), ["dddd-4"]) == {"dddd-4"}


def test_p1_the_broker_is_read_again_under_the_row_lock(world, monitor, monkeypatch):
    job_id = world.add_job()
    _pending_since(world, job_id, 180)
    _seen_before(world, job_id)
    looks = []

    def owned(client, job_ids):  # absent at the scan; a worker has it by the time the row is locked
        looks.append(list(job_ids))
        return set() if len(looks) == 1 else {job_id}

    monkeypatch.setattr(broker_unacked, "job_ids_in_broker", owned)
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 0
    assert world.job(job_id).status == JobStatus.PENDING and looks == [[job_id], [job_id]]
    assert monitor.purged == []


def test_p1_a_broker_unreadable_under_the_lock_leaves_the_job(world, monitor, monkeypatch):
    job_id = world.add_job()
    _pending_since(world, job_id, 180)
    _seen_before(world, job_id)
    calls = []

    def flaky(client, job_ids):
        calls.append(1)
        if len(calls) > 1:
            raise ConnectionError("broker down")
        return set()

    monkeypatch.setattr(broker_unacked, "job_ids_in_broker", flaky)
    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 0
    assert world.job(job_id).status == JobStatus.PENDING


def test_p2_old_candidates_a_broker_message_owns_never_hide_newer_orphans(world, monitor, monkeypatch):
    monkeypatch.setattr(monitor.m.settings, "monitoring_batch_size", 2)
    owned = [world.add_job() for _ in range(2)]
    orphan = world.add_job()
    for minutes, job_id in zip((300, 290, 280), owned + [orphan]):
        _pending_since(world, job_id, minutes)
    for job_id in owned:
        monitor.broker.lpush("ingestify-audio", json.dumps({"headers": {"kwargsrepr": repr({"job_id": job_id})}}))
    _seen_before(world, orphan)

    assert monitor.m.detect_stuck_jobs()["orphaned_pending_detected"] == 1
    assert world.job(orphan).status == JobStatus.FAILED
    assert all(world.job(j).status == JobStatus.PENDING for j in owned)


def _restarted(world, n, wait):
    """`n` rows enqueued `wait` s ago whose last attempt ended 5 minutes ago: waiting again"""
    items = [world.add_item(wait=wait + i, placements=1, job_failures=1, priority=0) for i in range(n)]
    for item in items:
        _earlier_attempts(world, item, attempts=(1,), finished_at=world.now - timedelta(minutes=5))
    return items


def test_p2_rows_whose_wait_restarted_never_hide_later_rows_past_the_limit(world, no_alerts, monkeypatch):
    monkeypatch.setattr(sweeper, "WAIT_BATCH", 2)
    world.set_route([LOCAL])
    restarted = _restarted(world, 2, 8 * 3600)
    stuck = world.add_item(wait=7 * 3600)

    assert _sweep(world)["wait_exceeded"] == 1
    assert world.item(stuck).error_code == "QUEUE_WAIT_EXCEEDED"
    assert all(world.item(i).state == "waiting" for i in restarted)


def test_p2_rows_whose_wait_restarted_never_hide_a_stalled_backlog(world, no_alerts, monkeypatch):
    monkeypatch.setattr(sweeper, "WAIT_BATCH", 2)
    world.set_route([LOCAL])
    _restarted(world, 2, 3 * 3600)
    world.add_item(wait=40 * 60)

    assert _sweep(world)["backlog_alerts"] == 1
    assert no_alerts[0]["details"]["oldest_wait_seconds"] == 40 * 60
