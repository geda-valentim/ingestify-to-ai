"""Standalone faces on its own local queue (vision-remote F7).

Faces (image-faces-v1) runs on worker-faces (FACES_QUEUE), never on the one
Florence-2 slot of worker-vision and never on a vision engine slot. It is the faces
engine feature (faces-remote FC3); with a faces route it goes through the backlog
(FC4, tests/test_faces_backlog.py), and a faces route may overflow it to the ingestify-faces
Modal app (FC5-FC6, tests/test_remote_faces.py, tests/test_faces_overflow.py).
"""
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from shared.config import get_settings
from shared.models import EngineUsage
from tests.test_image_full_analysis import memory, seed  # noqa: F401 (fixture)
from tests.test_face_analysis import facial_seed

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def sent(monkeypatch):
    from workers import image_full_tasks
    calls = []
    monkeypatch.setattr(image_full_tasks.run_full_image_task, 'apply_async',
                        lambda **kwargs: calls.append(kwargs))
    return calls


@pytest.fixture
def vision_route(monkeypatch):
    """An active vision route; place_now records every call and places locally."""
    from shared.engines import dispatch as engine_dispatch, routing
    placements = []
    # Only vision has a route here (faces through its own route: tests/test_faces_backlog.py)
    monkeypatch.setattr(routing, 'get_route', lambda feature, *args, **kwargs:
                        SimpleNamespace(active=True) if feature == 'vision' else None)

    def place_now(**kwargs):
        placements.append(kwargs)
        return engine_dispatch.Placement('placed', usage_id=None)
    monkeypatch.setattr(engine_dispatch, 'place_now', place_now)
    return placements


def test_the_faces_queue_is_the_faces_engine_lane():
    """faces-remote FC3: worker-faces is the local lane of the faces feature (heartbeat, capacity)"""
    from shared.engines.features import feature_for_queue, has_own_lane
    from shared.engines.dispatch import local_queue
    settings = get_settings()
    assert settings.faces_queue == 'ingestify-faces'
    assert settings.faces_queue != settings.vision_queue
    assert feature_for_queue(settings.faces_queue, settings) == 'faces'
    assert feature_for_queue(settings.vision_queue, settings) == 'vision'
    assert has_own_lane('faces', settings) and local_queue('faces') == settings.faces_queue


def test_in_the_rollback_the_shared_queue_is_vision_and_faces_has_no_lane(monkeypatch):
    """FACES_QUEUE=VISION_QUEUE: worker-vision never announces a faces lane, whatever the order"""
    from shared.engines import features
    settings = get_settings()
    monkeypatch.setattr(settings, 'faces_queue', settings.vision_queue)
    assert features.has_own_lane('faces', settings) is False
    assert features.feature_for_queue(settings.vision_queue, settings) == 'vision'
    # faces listed before vision changes nothing
    reordered = {'faces': features.FACES, **{k: v for k, v in features.FEATURES.items() if k != 'faces'}}
    monkeypatch.setattr(features, 'FEATURES', reordered)
    assert features.feature_for_queue(settings.vision_queue, settings) == 'vision'
    assert features.feature_for_queue('ingestify-faces', settings) is None


def test_the_faces_heartbeat_lane_is_published_by_worker_faces_only():
    from shared.engines.features import feature_for_queue
    settings = get_settings()
    lanes = lambda queues: sorted({f for f in (feature_for_queue(q, settings) for q in queues) if f})
    assert lanes(['ingestify-faces']) == ['faces']
    assert lanes([settings.vision_queue]) == ['vision']


def test_a_faces_usage_is_admitted_on_the_faces_lane(monkeypatch):
    """run_full_image_task carries a vision_tasks name; a faces attempt is admitted as faces"""
    from shared.engine_control import admission
    from shared.engine_control.local_services import admission_services
    from workers.engine_control import task_base
    from workers.image_full_tasks import run_full_image_task
    import shared.database as database
    acquired = []
    monkeypatch.setattr(get_settings(), 'engine_control_enabled', True)

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, model, key):
            return SimpleNamespace(engine_id='local-1', feature='faces')
    monkeypatch.setattr(database, 'SessionLocal', lambda: Session())
    monkeypatch.setattr(admission, 'acquire', lambda feature, holder, engine_id: acquired.append((feature, engine_id)) or [])
    monkeypatch.setattr(admission, 'release', lambda tickets: None)
    monkeypatch.setattr('workers.engine_control.readiness.ensure', lambda: None)
    monkeypatch.setattr(task_base.orphan_tickets, 'task_holder', lambda *a: 'h')
    monkeypatch.setattr(run_full_image_task, 'run', lambda job_id, usage_id=None: 'ran')
    assert run_full_image_task(job_id='j', usage_id=7) == 'ran'
    assert acquired == [('faces', 'local-1')]
    assert admission_services('faces') == {'worker-faces'}


@pytest.mark.parametrize('profile', ['faces', 'full-v1', 'full-v2'])
def test_dispatch_picks_the_queue_by_profile(memory, sent, profile):
    from workers import image_full_tasks
    job_id = seed(memory) if profile == 'full-v1' else facial_seed(memory, full=profile == 'full-v2')
    image_full_tasks.dispatch(job_id)
    settings = get_settings()
    expected = settings.faces_queue if profile == 'faces' else settings.vision_queue
    assert [call['queue'] for call in sent] == [expected]
    assert sent[0]['kwargs'] == {'job_id': job_id, 'usage_id': None}


def test_faces_never_takes_an_engine_slot_on_a_routed_install(memory, sent, vision_route):
    """A vision route (even one with Modal steps) never places a faces job."""
    from workers import image_full_tasks
    job_id = facial_seed(memory)
    image_full_tasks.dispatch(job_id)
    assert vision_route == []
    assert [call['queue'] for call in sent] == [get_settings().faces_queue]
    with memory[0]() as db:
        assert db.query(EngineUsage).count() == 0


@pytest.mark.parametrize('full_v2', [False, True])
def test_full_keeps_its_local_only_placement_on_the_vision_queue(memory, sent, vision_route, full_v2):
    from workers import image_full_tasks
    job_id = facial_seed(memory, full=True) if full_v2 else seed(memory)
    image_full_tasks.dispatch(job_id)
    assert len(vision_route) == 1
    assert vision_route[0]['feature'] == 'vision' and vision_route[0]['allow_remote'] is False
    assert [call['queue'] for call in sent] == [get_settings().vision_queue]


@pytest.mark.parametrize('operation', ['faces', 'face_detection', 'analyze', 'full'])
def test_no_remote_or_backlog_path_accepts_a_face_operation(operation):
    from shared.engines import dispatch
    from workers.engines.modal_apps import vision_protocol
    with pytest.raises(ValueError):
        dispatch.vision_payload(job_id='j', operation=operation, image_path='/tmp/x', task=None, today_queue='q')
    with pytest.raises(ValueError):
        dispatch.local_task('vision', {'operation': operation})
    with pytest.raises(vision_protocol.ProtocolError):
        vision_protocol.build_request(attempt_key='a', media=b'img', suffix='.png',
                                      options={'operation': operation}, deadline_unix=time.time() + 60)


def test_only_a_process_on_the_faces_queue_publishes_the_faces_heartbeat(monkeypatch):
    import workers.vision_tasks as vision_tasks
    from workers.celery_app import celery_app
    settings = get_settings()
    published = []
    monkeypatch.setattr(vision_tasks, 'publish_faces_heartbeat', lambda: published.append(1) or True)
    queues = celery_app.amqp.queues
    previous = queues._consume_from
    try:
        queues.select([settings.vision_queue])
        assert vision_tasks.consumes_faces_queue() is False
        assert vision_tasks.start_faces_heartbeat() is None
        assert published == []

        queues.select([settings.faces_queue])
        assert vision_tasks.consumes_faces_queue() is True
        # worker-faces neither preloads Florence nor states the vision heartbeat
        assert vision_tasks.consumes_vision_queue() is False
        thread, stop = vision_tasks.start_faces_heartbeat(interval=60)
        stop.set(); thread.join(1)
        assert published == [1]
    finally:
        queues._consume_from = previous


def test_the_faces_heartbeat_goes_to_its_own_key(monkeypatch):
    import workers.vision_tasks as vision_tasks
    from shared import redis_client
    from workers.vision import faces
    written = {}

    class Redis:
        def set_faces_heartbeat(self, payload, ttl):
            written.update(payload=payload, ttl=ttl)
            return True

        def set_vision_heartbeat(self, payload, ttl):  # pragma: no cover - must not happen
            raise AssertionError('the faces worker must not write the vision heartbeat')
    monkeypatch.setattr(redis_client, 'get_redis_client', lambda: Redis())
    monkeypatch.setattr(faces, 'capabilities', lambda: {'enabled': True, 'ready': True, 'stages': {}, 'models': []})
    assert vision_tasks.publish_faces_heartbeat() is True
    assert written['payload']['faces']['ready'] is True
    assert written['payload']['queue'] == get_settings().faces_queue
    assert written['ttl'] == vision_tasks.HEARTBEAT_TTL_SECONDS
    assert redis_client.FACES_HEARTBEAT_KEY != redis_client.VISION_HEARTBEAT_KEY


def _beat(ready):
    stage = {'ready': ready, 'reason': None if ready else 'dependency_missing'}
    return {'published_at': time.time(), 'faces': {'ready': ready, 'models': [],
            'stages': {'face_detection': stage, 'face_movements': stage, 'face_expression_classification': stage}}}


@pytest.mark.parametrize('shared_queue', [False, True])
def test_readiness_reads_the_worker_that_runs_the_job(monkeypatch, shared_queue):
    from api import face_routes, image_routes
    settings = get_settings()
    monkeypatch.setattr(settings, 'face_analysis_enabled', True)
    if shared_queue:  # the rollback: FACES_QUEUE=VISION_QUEUE
        monkeypatch.setattr(settings, 'faces_queue', settings.vision_queue)

    class Redis:
        # worker-vision lacks the facial runtimes; worker-faces has them
        def get_vision_heartbeat(self):
            return _beat(False)

        def get_faces_heartbeat(self):
            return _beat(True)
    monkeypatch.setattr(image_routes, 'get_redis_client', lambda: Redis())
    assert face_routes.face_capabilities('vision')['ready'] is False
    assert face_routes.face_capabilities('faces')['ready'] is (not shared_queue)
    if shared_queue:
        with pytest.raises(Exception) as refused:
            face_routes.require_faces('detection')
        assert refused.value.status_code == 503
    else:
        assert face_routes.require_faces('expressions')['ready'] is True
        with pytest.raises(Exception) as refused:
            face_routes.require_faces('expressions', 'vision')
        assert refused.value.status_code == 503


def test_no_faces_worker_means_faces_unavailable(monkeypatch):
    from api import face_routes, image_routes
    monkeypatch.setattr(get_settings(), 'face_analysis_enabled', True)

    class Redis:
        def get_vision_heartbeat(self):
            return _beat(True)

        def get_faces_heartbeat(self):
            return None
    monkeypatch.setattr(image_routes, 'get_redis_client', lambda: Redis())
    capabilities = face_routes.face_capabilities()
    assert capabilities['ready'] is False and capabilities['reason'] == 'worker_unavailable'
    with pytest.raises(Exception) as refused:
        face_routes.require_faces('detection')
    assert refused.value.status_code == 503


def test_compose_runs_faces_on_its_own_capped_cpu_worker():
    yaml = pytest.importorskip('yaml')
    services = yaml.safe_load((ROOT / 'docker-compose.yml').read_text())['services']
    faces = services['worker-faces']
    command = faces['command']
    # A fixed queue: a rollback (FACES_QUEUE=ingestify-vision) never turns it into a Florence consumer
    assert '--concurrency=1' in command and '-Q ingestify-faces ' in command and 'FACES_QUEUE' not in command
    assert 'DEVICE=cpu' in faces['environment']
    assert faces['mem_limit'] == faces['memswap_limit'] == '${FACES_WORKER_MEM_LIMIT:-2g}'
    assert faces['cpus'] == '${FACES_WORKER_CPUS:-1.0}'
    assert faces['deploy']['replicas'] == '${FACES_WORKER_REPLICAS:-1}'
    assert faces['build']['args']['REQUIREMENTS_FILE'] == 'requirements-vision.txt'
    assert 'resources' not in faces.get('deploy', {})  # no GPU reservation
    assert 'ingestify-faces' not in services['worker-vision']['command']
    # Every process that dispatches or reads face readiness agrees on the queue
    for name in ('api', 'worker', 'worker-vision', 'beat'):
        assert 'FACES_QUEUE=${FACES_QUEUE:-ingestify-faces}' in services[name]['environment'], name


def test_every_engine_process_sees_the_face_analysis_flag():
    # The faces-modal catalog profile is approved only when FACE_ANALYSIS_ENABLED is on.
    # worker-control (deploy), worker-remote (claim/execute), worker-dispatch (placement) and
    # beat resolve that profile too: without the flag a faces deploy failed with
    # MODEL_METADATA_CHANGED (production, 1.20.0). worker-control/-watchdog extend worker-remote
    # and worker-dispatch extends worker.
    yaml = pytest.importorskip('yaml')
    services = yaml.safe_load((ROOT / 'docker-compose.yml').read_text())['services']
    flag = 'FACE_ANALYSIS_ENABLED=${FACE_ANALYSIS_ENABLED:-false}'
    for name in ('api', 'worker', 'worker-vision', 'worker-faces', 'worker-remote', 'beat'):
        assert flag in services[name]['environment'], name
    assert services['worker-dispatch']['extends']['service'] == 'worker'
    control = yaml.safe_load((ROOT / 'docker-compose.engine-control.yml').read_text())['services']
    for name in ('worker-control', 'worker-control-watchdog'):
        assert control[name]['extends']['service'] == 'worker-remote', name
