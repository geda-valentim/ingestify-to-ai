"""
Standalone faces through the backlog (faces-remote FC4).

With an active `faces` route, a POST /images/faces run is one backlog item
(subject "job", one row per job): the dispatcher places it on the route's engines and
the local executor sends run_full_image_task to FACES_QUEUE with the reservation. The
run stays the authority of its job: the backlog never resets or fails the job row
itself. Every way the run ends closes its item, and every way the item closes ends the
run:

- completed / partial / failed report -> the item is done, never requeued;
- the backlog gives the item up (no engine, wait exceeded, attempts spent) -> the run
  ends now with that reason (ledger hook -> image_analysis.abandon), reconcile as the
  safety net; a wait=true caller gets the report;
- deadline / cancel (reconcile) -> the open item fails, a reservation is released;
- a task that cannot take the run (leased elsewhere, report written) settles its
  reservation without running;
- a drained route hands the item back to today's path; set again, the run is queued
  again on its own row.
"""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from shared import image_analysis as lifecycle
from shared.config import get_settings
from shared.engines import dispatch, ledger, routing
from shared.models import (Engine, EngineUsage, FeatureRoute, ImageAnalysisRun as Run, Job, JobDispatch,
                           JobStatus)
from tests._engines_world import ALICE, ROOT, World
from tests.test_face_analysis import Pipeline, facial_seed
from tests.test_image_full_analysis import Storage

TASK = dispatch.FULL_IMAGE_TASK


@pytest.fixture
def world(monkeypatch, tmp_path):
    w = World(monkeypatch, tmp_path)
    from workers import image_full_tasks
    from workers.vision import faces
    from shared.datalake import service
    storage = Storage()
    for module in (image_full_tasks, lifecycle):
        monkeypatch.setattr(module, 'SessionLocal', w.Session)
        monkeypatch.setattr(module, 'get_minio_client', lambda: storage)
    monkeypatch.setattr(image_full_tasks, 'celery_app', w.celery)
    monkeypatch.setattr(service, 'enqueue_export', lambda *args, **kwargs: None)
    monkeypatch.setattr(faces, 'FacePipeline', Pipeline)
    direct = []
    monkeypatch.setattr(image_full_tasks.run_full_image_task, 'apply_async', lambda **kw: direct.append(kw))
    with w.Session() as db:
        engine = db.get(Engine, 'eng-local')
        engine.config = {**engine.config, 'features': {**engine.config['features'], 'faces': {'workers': 1}}}
        db.commit()
    w.storage, w.direct, w.tasks = storage, direct, image_full_tasks
    w.memory = (w.Session, storage, SimpleNamespace(id=ALICE))
    yield w
    w.close()


def set_faces_route(w, state='active', **values):
    with w.Session() as db:
        route = db.get(FeatureRoute, 'faces') or FeatureRoute(feature='faces', version=0)
        route.steps = [{'engine_ids': ['eng-local'], 'position': 1, 'group_strategy': 'priority'}]
        route.state = state
        for key, value in values.items():
            setattr(route, key, value)
        route.version = (route.version or 0) + 1
        db.merge(route)
        db.commit()
    w.dispatcher_alive(datetime.utcnow())
    dispatch.reset_caches()


def new_run(w, **changes):
    job_id = facial_seed(w.memory)
    with w.Session() as db:
        run = db.get(Run, job_id)
        for key, value in changes.items():
            setattr(run, key, value)
        db.commit()
    return job_id


def row(w, job_id):
    with w.Session() as db:
        d = db.query(JobDispatch).filter_by(subject_type='job', subject_id=job_id).one_or_none()
        if d is not None:
            db.expunge(d)
        return d


def run_of(w, job_id):
    with w.Session() as db:
        run, job = db.get(Run, job_id), db.get(Job, job_id)
        db.expunge(run), db.expunge(job)
        return run, job


def placed(w, job_id):
    """Tick the dispatcher; the local task it published for the job"""
    w.tick(at=datetime.utcnow() + timedelta(seconds=1))
    sent = [s for s in w.celery.named(TASK) if s.kwargs.get('job_id') == job_id]
    assert sent, w.celery.sent
    return sent[-1]


def run_task(w, sent):
    w.tasks.run_full_image_task.run(**sent.kwargs)


def reconcile_dispatch(w, job_id):
    """What the reconcile beat does for a live run: dispatch() once dispatch_after passed"""
    with w.Session() as db:
        db.get(Run, job_id).dispatch_after = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    w.tasks.dispatch(job_id)


# --- the gate ---------------------------------------------------------------------------------


def test_faces_routes_on_local_engines_only_until_its_remote_executor_ships(world):
    assert 'faces' in routing.ROUTABLE_FEATURES and 'faces' not in routing.REMOTE_ROUTABLE_FEATURES
    assert dispatch.local_task('faces', dispatch.faces_payload(job_id='j', today_queue='q')) == TASK
    with world.Session() as db:
        steps, _ = routing.validate(db, 'faces', routing.RouteSpec(steps=[routing.parse_step('local')]))
        assert steps[0]['engine_ids'] == ['eng-local']
        db.add(Engine(id='eng-m', slug='modal_1', display_name='m', adapter_type='modal', status='active',
                      config={'features': {'faces': {'workers': 1}}}, deployments={}, credentials_masked={}))
        db.commit()
        with pytest.raises(routing.RouteError, match='faces runs on local engines only'):
            routing.validate(db, 'faces', routing.RouteSpec(steps=[routing.parse_step('local'),
                                                                   routing.parse_step('modal_1')]))


def test_without_a_faces_route_the_run_goes_straight_to_the_faces_queue(world):
    job_id = new_run(world, usage_id=999)  # an earlier backlog attempt's reservation
    world.tasks.dispatch(job_id)
    assert [(c['queue'], c['kwargs']) for c in world.direct] == [
        (get_settings().faces_queue, {'job_id': job_id, 'usage_id': None})]
    assert row(world, job_id) is None and run_of(world, job_id)[0].usage_id is None


# --- the happy path -----------------------------------------------------------------------------


def test_a_faces_run_is_queued_placed_on_the_faces_lane_and_completes(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    d = row(world, job_id)
    assert (d.feature, d.state, d.payload['kwargs'], d.remote_allowed) == ('faces', 'waiting', {'job_id': job_id}, False)
    assert world.direct == []  # never today's path while the route is active
    sent = placed(world, job_id)
    assert sent.queue == get_settings().faces_queue and sent.kwargs['usage_id']
    run_task(world, sent)
    run, job = run_of(world, job_id)
    assert run.status == 'completed' and job.status == JobStatus.COMPLETED and job.minio_result_path
    assert run.usage_id == sent.kwargs['usage_id']
    usage = world.usage(sent.kwargs['usage_id'])
    assert (usage.status, usage.outcome, usage.feature, usage.subject_type) == ('settled', 'succeeded', 'faces', 'job')
    assert row(world, job_id).state == 'done'
    reconcile_dispatch(world, job_id)  # terminal: nothing more
    assert world.count(JobDispatch) == 1 and world.count(EngineUsage) == 1


def test_an_admin_faces_item_never_reaches_a_remote_engine_yet(world):
    set_faces_route(world)
    job_id = facial_seed((world.Session, world.storage, SimpleNamespace(id=ROOT)))
    world.tasks.dispatch(job_id)
    assert row(world, job_id).remote_allowed is False


def test_a_second_reconcile_pass_never_queues_the_run_twice(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    reconcile_dispatch(world, job_id)
    reconcile_dispatch(world, job_id)
    assert world.count(JobDispatch) == 1 and world.direct == []


# --- the run ends: its item closes ------------------------------------------------------------------


@pytest.mark.parametrize('failed, status', [('face_movements', 'partial'), ('face_detection', 'failed')])
def test_a_partial_or_failed_report_closes_the_item_and_never_resets_the_job(world, monkeypatch, failed, status):
    set_faces_route(world)
    monkeypatch.setattr(Pipeline, 'failed', failed)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    run_task(world, sent)
    run, job = run_of(world, job_id)
    assert run.status == status and job.status == JobStatus(status) and job.completed_at and job.minio_result_path
    usage = world.usage(sent.kwargs['usage_id'])
    assert (usage.status, usage.outcome) == ('settled', 'failed')
    d = row(world, job_id)
    assert d.state == 'done' and d.job_failures == 0
    reconcile_dispatch(world, job_id)
    world.tick(at=datetime.utcnow() + timedelta(seconds=5))
    assert run_of(world, job_id)[1].status == JobStatus(status)  # never PENDING again
    assert world.count(EngineUsage) == 1


@pytest.mark.parametrize('status', ['partial', 'failed', 'cancelled', 'completed'])
def test_the_ledger_reads_an_image_run_with_its_report_as_settled(world, status):
    job_id = new_run(world)
    with world.Session() as db:
        assert ledger.subject_state(db, 'job', job_id, job_id) == ('open', None)
        run, job = db.get(Run, job_id), db.get(Job, job_id)
        run.status, job.status, job.minio_result_path = status, JobStatus(status), 'images/x/report.json'
        job.completed_at = datetime.utcnow()
        db.commit()
        assert ledger.subject_state(db, 'job', job_id, job_id)[0] == ('completed' if status == 'completed' else 'closed')


def test_a_task_that_finds_the_report_written_settles_its_reservation_without_running(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    world.tasks.run_full_image_task.run(job_id=job_id)  # today's copy got there first
    assert run_of(world, job_id)[0].status == 'completed'
    run_task(world, sent)
    usage = world.usage(sent.kwargs['usage_id'])
    assert (usage.status, usage.outcome) == ('settled', 'succeeded')
    assert row(world, job_id).state == 'done'


def test_a_task_that_finds_the_run_leased_gives_way_and_the_run_is_queued_again_later(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    assert lifecycle.claim(job_id, 'someone-else')  # a live holder (30 s lease)
    run_task(world, sent)
    usage = world.usage(sent.kwargs['usage_id'])
    assert (usage.status, usage.outcome, usage.counts_toward_attempts) == ('settled', 'cancelled', False)
    assert row(world, job_id).state == 'done'
    # The holder dies: once its lease is over the reconcile places the run again
    with world.Session() as db:
        db.get(Run, job_id).lease_until = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    reconcile_dispatch(world, job_id)
    d = row(world, job_id)
    assert (d.state, d.priority) == ('waiting', 0)
    run_task(world, placed(world, job_id))
    assert run_of(world, job_id)[0].status == 'completed'


def test_a_worker_lost_after_the_report_closes_the_item(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    usage_id = sent.kwargs['usage_id']
    assert ledger.claim(usage_id, 'h', session_factory=world.Session)[0] == ledger.CLAIMED
    with world.Session() as db:  # the report is written, then the worker dies before settling
        run, job = db.get(Run, job_id), db.get(Job, job_id)
        run.status, job.status, job.minio_result_path = 'partial', JobStatus.PARTIAL, 'images/x/report.json'
        job.completed_at = datetime.utcnow()
        db.commit()
    outcome, change = ledger.mark_lost(usage_id, stale_before=datetime.utcnow() + timedelta(minutes=1),
                                       session_factory=world.Session)
    assert outcome == 'failed' and change is None
    assert row(world, job_id).state == 'done' and world.job(job_id).status == JobStatus.PARTIAL


# --- the item ends: the run ends --------------------------------------------------------------------


def test_an_item_the_backlog_gives_up_ends_the_run_and_a_waiting_caller_gets_the_report(world):
    from api.image_full_routes import _terminal_job
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    with world.Session() as db:
        d = db.query(JobDispatch).filter_by(subject_id=job_id).one()
        change = ledger.fail_dispatch(db, d, 'no_engine', 'no_engine: nothing can run it', datetime.utcnow())
        db.commit()
    assert change.status == ledger.IMAGE_RUN_FAILED and change.error == 'no_engine'
    assert world.job(job_id).status != JobStatus.FAILED  # the backlog never writes the run's job
    ledger.apply_job_change(world.redis, change)
    run, job = run_of(world, job_id)
    assert run.status == 'failed' and job.status == JobStatus.FAILED and job.minio_result_path
    report = json.loads(world.storage.objects[job.minio_result_path])
    assert report['image']['reason_code'] == 'no_engine'
    assert _terminal_job(world.engine, job_id) == ('failed', job.minio_result_path)


def test_the_reconcile_ends_a_run_whose_item_failed_when_the_hook_did_not_run(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    with world.Session() as db:
        d = db.query(JobDispatch).filter_by(subject_id=job_id).one()
        ledger.fail_dispatch(db, d, 'QUEUE_WAIT_EXCEEDED', 'waited too long', datetime.utcnow())
        db.commit()
    reconcile_dispatch(world, job_id)
    run, job = run_of(world, job_id)
    assert run.status == 'failed' and job.minio_result_path
    assert json.loads(world.storage.objects[job.minio_result_path])['image']['reason_code'] == 'queue_wait_exceeded'
    assert world.count(JobDispatch) == 1  # never resubmitted


def test_attempts_spent_end_the_run(world, monkeypatch):
    """An attempt that ends without its report goes back to the backlog; the last one ends the run"""
    set_faces_route(world, max_attempts=1)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    # The task could not write the report (abandon, in the ledger hook, still can)
    monkeypatch.setattr(world.tasks, 'finish', lambda *a, **k: None)
    run_task(world, sent)
    assert row(world, job_id).state == 'failed'
    run, job = run_of(world, job_id)  # the steps it ran stand: partial, with the backlog's reason
    assert run.status == 'partial' and job.minio_result_path
    assert json.loads(world.storage.objects[job.minio_result_path])['image']['reason_code'] == 'engine_error'


def test_the_deadline_closes_the_waiting_item_and_releases_a_reservation(world):
    set_faces_route(world)
    waiting, assigned = new_run(world), new_run(world)
    world.tasks.dispatch(waiting)
    world.tasks.dispatch(assigned)
    # capacity 1 (one faces worker): one is placed, the other waits
    world.tick(at=datetime.utcnow() + timedelta(seconds=1))
    states = {job_id: row(world, job_id).state for job_id in (waiting, assigned)}
    assert sorted(states.values()) == ['assigned', 'waiting']
    with world.Session() as db:
        for job_id in (waiting, assigned):
            db.get(Run, job_id).deadline_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    world.tasks.reconcile()
    for job_id in (waiting, assigned):
        run, job = run_of(world, job_id)
        assert run.status == 'failed' and job.minio_result_path
        assert row(world, job_id).state == 'failed'
    assert world.count(EngineUsage, status='reserved') == 0


# --- drained and set again -----------------------------------------------------------------------


def test_a_drained_route_hands_the_run_to_today_and_a_new_route_queues_it_again(world):
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    set_faces_route(world, state='draining')
    world.tick(at=datetime.utcnow() + timedelta(seconds=1))
    today = [s for s in world.celery.named(TASK) if s.kwargs == {'job_id': job_id}]
    assert [s.queue for s in today] == [get_settings().faces_queue]
    assert row(world, job_id) is None
    # today's copy never ran (worker restarted); the route is set again
    set_faces_route(world)
    reconcile_dispatch(world, job_id)
    assert row(world, job_id).state == 'waiting'
    run_task(world, placed(world, job_id))
    assert run_of(world, job_id)[0].status == 'completed'


def test_a_drained_run_never_keeps_an_earlier_attempts_reservation(world):
    """Today's copy of a drained item carries no reservation; the run's stale one is
    refused (accounting_claim_lost), and the next dispatch clears it before resending"""
    set_faces_route(world)
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    sent = placed(world, job_id)
    assert ledger.claim(sent.kwargs['usage_id'], 'h', session_factory=world.Session)[0] == ledger.CLAIMED
    with world.Session() as db:  # attempt 1 took the run, then was lost: the item waits again
        db.get(Run, job_id).usage_id = sent.kwargs['usage_id']
        db.commit()
    assert ledger.mark_lost(sent.kwargs['usage_id'], stale_before=datetime.utcnow() + timedelta(minutes=1),
                            session_factory=world.Session)[0] == 'lost'
    assert row(world, job_id).state == 'waiting'
    set_faces_route(world, state='draining')
    world.tick(at=datetime.utcnow() + timedelta(seconds=1))
    today = [s for s in world.celery.named(TASK) if s.kwargs == {'job_id': job_id}]
    assert len(today) == 1
    assert world.tasks.run_full_image_task.run(**today[0].kwargs)['reason_code'] == 'accounting_claim_lost'
    with world.Session() as db:  # the drained route is gone
        assert db.get(FeatureRoute, 'faces') is None
    dispatch.reset_caches()
    reconcile_dispatch(world, job_id)
    assert world.direct[-1]['kwargs'] == {'job_id': job_id, 'usage_id': None}
    assert run_of(world, job_id)[0].usage_id is None
    world.tasks.run_full_image_task.run(**world.direct[-1]['kwargs'])
    assert run_of(world, job_id)[0].status == 'completed'


def test_the_dispatcher_failing_the_item_ends_the_run(world):
    """on_no_engine=fail: the tick fails the item and its mirror ends the run (the real caller)"""
    set_faces_route(world, on_no_engine='fail', fail_after_seconds=0)
    with world.Session() as db:
        db.get(Engine, 'eng-local').status = 'paused'
        db.commit()
    job_id = new_run(world)
    world.tasks.dispatch(job_id)
    result = world.tick(at=datetime.utcnow() + timedelta(seconds=1))
    assert result.failed == [row(world, job_id).id] and row(world, job_id).state == 'failed'
    run, job = run_of(world, job_id)
    assert run.status == 'failed' and job.status == JobStatus.FAILED and job.minio_result_path
    assert json.loads(world.storage.objects[job.minio_result_path])['image']['reason_code'] == 'no_engine'


def test_the_sweeper_failing_a_long_wait_ends_the_run(world):
    from workers.engines import sweeper
    set_faces_route(world, max_wait_seconds=300)
    job_id = new_run(world, deadline_at=datetime.utcnow() + timedelta(hours=1))
    world.tasks.dispatch(job_id)
    with world.Session() as db:
        db.query(JobDispatch).filter_by(subject_id=job_id).one().enqueued_at = datetime.utcnow() - timedelta(minutes=10)
        db.commit()
    counts = sweeper.sweep(celery=world.celery, session_factory=world.Session, redis_client=world.redis)
    assert counts['wait_exceeded'] == 1 and row(world, job_id).state == 'failed'
    run, job = run_of(world, job_id)
    assert run.status == 'failed' and job.minio_result_path
    assert json.loads(world.storage.objects[job.minio_result_path])['image']['reason_code'] == 'queue_wait_exceeded'
