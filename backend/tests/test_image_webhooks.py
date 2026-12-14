"""
Completion webhook (`callback_url`) on the image routes (spec 0027).

- every POST /images/* that creates a job validates `callback_url` before anything
  is written (422 INVALID_CALLBACK_URL in the image envelope) and stores it on
  the job in the creating commit;
- the event fires from the job's terminal write, whichever path makes it: the
  local vision task (success, typed failure, crash), the API failing the job
  before dispatch, the Full / face worker (completed, failed); the remote engine
  path is covered in test_remote_vision.py;
- an Idempotency-Key replay follows /upload's duplicate rule: last URL wins, a
  finished job sends its event to a new URL now, the same URL never twice, a
  replay without a URL changes nothing, and the URL is not part of the key;
- GET /jobs/{id} shows the `webhook` block for image jobs.

Same harness as test_purge_source_images.py: SQLite with the real models,
fakeredis, an in-memory object store and the real worker bodies with a stub model.
"""
import json
from uuid import uuid4

import pytest

from shared import webhooks
from shared.models import ImageAnalysisSubmission, Job, JobStatus
from workers import webhook_tasks

from tests.test_purge_source_images import (  # noqa: F401
    ALL_ROUTES, FULL_ROUTES, PNG, PNG_B64, QUEUED_ROUTES, SYNC_ROUTES, env, job, jwt, run_full_worker, status,
)

URL = "https://hooks.example.com/ingestify?token=s3cret"
OTHER = "https://other.example.com/hook"


@pytest.fixture
def queued(monkeypatch):
    """The deliveries queued so far: [(job_id, delivery_id)]"""
    calls = []
    monkeypatch.setattr(webhook_tasks.deliver_webhook, "apply_async",
                        lambda args, **kw: calls.append(tuple(args)))
    return calls


def post(env, route, callback_url=None, *, key=None, wait=None):
    """POST one image route (`route` ends in /full for mode=full); `callback_url` is sent as is"""
    headers = jwt()
    if key or route in FULL_ROUTES:
        headers["Idempotency-Key"] = key or str(uuid4())
    path = route.removesuffix("/full")
    if "/upload" in route:
        data = {"project_id": env.project.id}
        if route.endswith("/full"):
            data["mode"] = "full"
        if callback_url is not None:
            data["callback_url"] = callback_url
        if wait is not None:
            data["wait"] = "true" if wait else "false"
        return env.client.post(path, headers=headers, data=data, files={"file": ("foto.png", PNG, "image/png")})
    body = {"image_base64": PNG_B64, "filename": "foto.png", "project_id": env.project.id}
    if route.endswith("/full"):
        body["mode"] = "full"
    if callback_url is not None:
        body["callback_url"] = callback_url
    if wait is not None:
        body["wait"] = wait
    return env.client.post(path, headers=headers, json=body)


def job_id_of(response):
    body = response.json()
    return body.get("job_id") or body["detail"]["job_id"]


def state(env, job_id):
    with env.Session() as db:
        return dict(db.get(Job, job_id).webhook_state or {})


def payload(env, job_id):
    with env.Session() as db:
        found = db.get(Job, job_id)
        s = found.webhook_state
        return json.loads(webhooks.build_payload(found, s["delivery_id"], s["event"]))


# ---------------------------------------------------------------------------
# Validation and storage
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("route", ALL_ROUTES)
@pytest.mark.parametrize("bad", ["https://10.0.0.5/hook", "http://hooks.example.com/x", "https://redis/x"])
def test_every_image_route_refuses_an_unsafe_callback_url_before_writing_anything(env, queued, route, bad):
    r = post(env, route, bad, key="k-1")

    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error_code"] == "INVALID_CALLBACK_URL" and detail["message"]
    with env.Session() as db:
        assert db.query(Job).count() == 0
        assert db.query(ImageAnalysisSubmission).count() == 0, "the key must stay free for a corrected retry"
    assert not (env.tmp / "images").exists() or not any((env.tmp / "images").iterdir())
    assert env.queued == [] and queued == []


@pytest.mark.parametrize("route", [r for r in ALL_ROUTES if "/upload" not in r])
def test_a_json_callback_url_that_is_not_a_string_is_the_same_coded_422(env, route):
    headers = {**jwt(), "Idempotency-Key": str(uuid4())}
    body = {"image_base64": PNG_B64, "project_id": env.project.id, "callback_url": 123}
    if route.endswith("/full"):
        body["mode"] = "full"
    r = env.client.post(route.removesuffix("/full"), headers=headers, json=body)

    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error_code"] == "INVALID_CALLBACK_URL"


@pytest.mark.parametrize("route", ALL_ROUTES)
def test_every_image_route_stores_the_callback_url_on_the_job(env, route):
    env.run_now = False
    r = post(env, route, URL + "#frag", wait=False)

    assert r.status_code == 202, r.text
    created = job(env, r.json()["job_id"])
    assert created.callback_url == URL  # stored without the fragment
    # Not part of the requested configuration
    assert "callback_url" not in json.dumps(created.configuration_row.options)


@pytest.mark.parametrize("route", ALL_ROUTES)
def test_without_a_callback_url_nothing_is_queued(env, queued, route):
    r = post(env, route)
    job_id = job_id_of(r)
    if route in FULL_ROUTES:
        run_full_worker(job_id)  # native routes ran their task in the request (run_now)

    assert job(env, job_id).status in (JobStatus.COMPLETED, JobStatus.FAILED)  # faces: no face model here
    assert job(env, job_id).callback_url is None and queued == []


# ---------------------------------------------------------------------------
# One event per terminal transition, whichever path settles the job
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("route", SYNC_ROUTES)
def test_a_waited_request_that_completes_sends_job_completed_once(env, queued, route):
    r = post(env, route, URL)

    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    assert queued == [(job_id, state(env, job_id)["delivery_id"])]
    assert state(env, job_id)["event"] == "job.completed"
    data = payload(env, job_id)["data"]
    assert (data["job_id"], data["status"], data["type"], data["source_type"]) == \
        (job_id, "completed", "main", "image")
    assert data["total_pages"] is None and data["error"] is None
    assert data["result_url"] == f"/jobs/{job_id}/result"


@pytest.mark.parametrize("route", QUEUED_ROUTES + ["/images/describe", "/images/ocr/upload"])
def test_a_queued_job_notifies_only_when_the_local_worker_settles_it(env, queued, route):
    env.run_now = False
    r = post(env, route, URL, wait=False)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert queued == []

    env.run_task(env.queued.pop())

    assert job(env, job_id).status == JobStatus.COMPLETED
    assert [j for j, _ in queued] == [job_id]


@pytest.mark.parametrize("failure", ["typed", "crash"])
def test_a_failed_local_task_sends_job_failed(env, queued, failure):
    env.describer.fail = failure
    r = post(env, "/images/ocr/upload", URL)

    assert r.status_code in (500, 503), r.text
    job_id = job_id_of(r)
    assert job(env, job_id).status == JobStatus.FAILED
    assert queued == [(job_id, state(env, job_id)["delivery_id"])]
    assert state(env, job_id)["event"] == "job.failed"
    error = payload(env, job_id)["data"]["error"]
    assert error["message"]


def test_a_job_the_api_fails_before_dispatch_sends_job_failed(env, queued, monkeypatch):
    from api import image_routes

    def broker_down(kind, **kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(image_routes, "_dispatch_vision_task", broker_down)
    r = post(env, "/images/describe", URL)

    assert r.status_code == 503
    job_id = job_id_of(r)
    assert state(env, job_id)["event"] == "job.failed" and len(queued) == 1


@pytest.mark.parametrize("route, final, event", [
    ("/images/analyze/full", JobStatus.COMPLETED, "job.completed"),
    ("/images/analyze/upload/full", JobStatus.COMPLETED, "job.completed"),
    # The stub world has no face model: the face step fails, and with it the job
    ("/images/faces", JobStatus.FAILED, "job.failed"),
    ("/images/faces/upload", JobStatus.FAILED, "job.failed"),
])
def test_a_full_or_face_analysis_sends_one_event_when_its_worker_finishes(env, queued, route, final, event):
    r = post(env, route, URL)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert queued == []

    run_full_worker(job_id)

    assert job(env, job_id).status == final
    assert queued == [(job_id, state(env, job_id)["delivery_id"])]
    assert state(env, job_id)["event"] == event
    run_full_worker(job_id)  # a redelivered task settles nothing again
    assert len(queued) == 1


@pytest.mark.parametrize("reason, final, event", [
    ("deadline_exceeded", JobStatus.FAILED, "job.failed"),
    ("cancelled", JobStatus.CANCELLED, None),
])
def test_a_full_analysis_that_ends_early_fails_with_its_event_and_a_cancel_sends_nothing(env, queued, reason, final,
                                                                                         event):
    from shared import image_analysis as lifecycle

    job_id = post(env, "/images/analyze/full", URL).json()["job_id"]
    holder = str(uuid4())
    fence, *_ = lifecycle.claim(job_id, holder)
    lifecycle.finish(job_id, holder, fence, env.storage, reason=reason)

    assert job(env, job_id).status == final
    if event is None:
        assert queued == [] and state(env, job_id) == {}
    else:
        assert state(env, job_id)["event"] == event and len(queued) == 1


def test_a_partial_full_analysis_sends_job_partial(env, queued, monkeypatch):
    from workers.vision.errors import VisionError

    describe = env.describer.analyze

    def flaky(path, options):
        if options["task"] == "<OD>":
            raise VisionError("detector down")
        return describe(path, options)

    monkeypatch.setattr(env.describer, "analyze", flaky)
    job_id = post(env, "/images/analyze/full", URL).json()["job_id"]

    run_full_worker(job_id)

    assert job(env, job_id).status == JobStatus.PARTIAL
    assert state(env, job_id)["event"] == "job.partial" and len(queued) == 1


# ---------------------------------------------------------------------------
# Idempotency-Key replay (same rule as a duplicate /upload)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("route", ["/images/describe", "/images/ocr/upload", "/images/analyze",
                                   "/images/analyze/full"])
def test_a_replay_with_the_same_url_never_sends_again(env, queued, route):
    first = post(env, route, URL, key="radar-1")
    job_id = job_id_of(first)
    if route in FULL_ROUTES:
        run_full_worker(job_id)  # native routes ran their task in the request (run_now)
    assert len(queued) == 1

    again = post(env, route, URL, key="radar-1", wait=False)

    assert again.status_code == 202, again.text
    assert again.json()["job_id"] == job_id
    assert len(queued) == 1, "a replay with the same URL must not announce the job again"
    with env.Session() as db:
        assert db.query(Job).count() == 1


@pytest.mark.parametrize("route", ["/images/describe/upload", "/images/ocr", "/images/analyze/upload",
                                   "/images/analyze/upload/full"])
def test_a_replay_with_another_url_moves_the_job_to_it_and_sends_its_event_there_once(env, queued, route):
    first = post(env, route, URL, key="radar-2")
    job_id = job_id_of(first)
    if route in FULL_ROUTES:
        run_full_worker(job_id)  # native routes ran their task in the request (run_now)
    first_delivery = state(env, job_id)["delivery_id"]

    again = post(env, route, OTHER, key="radar-2", wait=False)

    assert again.status_code == 202, again.text  # the URL is not part of the key: no 409
    assert again.json()["job_id"] == job_id
    assert job(env, job_id).callback_url == OTHER
    # The same terminal event (same delivery id), now armed for the new URL
    assert queued == [(job_id, first_delivery), (job_id, first_delivery)]
    assert state(env, job_id)["status"] == "pending"

    post(env, route, OTHER, key="radar-2", wait=False)
    assert len(queued) == 2


@pytest.mark.parametrize("route", ["/images/faces", "/images/faces/upload", "/images/analyze/full"])
def test_a_full_or_face_replay_moves_a_pending_job_to_the_new_url(env, queued, route):
    job_id = post(env, route, URL, key="radar-7").json()["job_id"]

    again = post(env, route, OTHER, key="radar-7", wait=False)
    same = post(env, route, None, key="radar-7", wait=False)

    assert again.status_code == same.status_code == 202, (again.text, same.text)
    assert again.json()["job_id"] == same.json()["job_id"] == job_id
    assert job(env, job_id).callback_url == OTHER and queued == []
    run_full_worker(job_id)
    assert [j for j, _ in queued] == [job_id]


def test_a_replay_without_a_url_keeps_the_stored_one(env, queued):
    job_id = post(env, "/images/describe", URL, key="radar-3").json()["job_id"]

    again = post(env, "/images/describe", None, key="radar-3", wait=False)

    assert again.json()["job_id"] == job_id
    assert job(env, job_id).callback_url == URL and len(queued) == 1


def test_a_replay_that_adds_a_url_to_a_running_job_notifies_when_it_finishes(env, queued):
    env.run_now = False
    job_id = post(env, "/images/analyze", None, key="radar-4", wait=False).json()["job_id"]

    again = post(env, "/images/analyze", OTHER, key="radar-4", wait=False)

    assert again.json()["job_id"] == job_id and queued == []
    assert job(env, job_id).callback_url == OTHER
    env.run_task(env.queued.pop())
    assert [j for j, _ in queued] == [job_id]


def test_a_replay_that_waits_also_attaches_its_url(env, queued):
    job_id = post(env, "/images/describe", None, key="radar-5").json()["job_id"]
    assert queued == []

    again = post(env, "/images/describe", URL, key="radar-5", wait=True)

    assert again.status_code == 200, again.text
    assert again.json()["job_id"] == job_id
    assert job(env, job_id).callback_url == URL and len(queued) == 1


def test_a_replay_of_a_failed_attempt_is_a_new_job_with_the_new_url(env, queued):
    env.describer.fail = "typed"
    failed = job_id_of(post(env, "/images/describe", URL, key="radar-6"))
    env.describer.fail = None

    retry = post(env, "/images/describe", OTHER, key="radar-6")

    assert retry.status_code == 200, retry.text
    new = retry.json()["job_id"]
    assert new != failed and job(env, new).callback_url == OTHER
    assert [j for j, _ in queued] == [failed, new]


@pytest.mark.parametrize("route", ["/images/describe", "/images/analyze/full"])
def test_a_replay_refused_as_requires_async_leaves_the_url_alone(env, queued, route):
    env.run_now = False
    job_id = job_id_of(post(env, route, URL, key="radar-8", wait=False))
    with env.Session() as db:
        db.get(Job, job_id).service_tier = "flex"  # the job it replays runs at flex
        db.commit()

    refused = post(env, route, OTHER, key="radar-8", wait=True)

    assert refused.status_code == 422, refused.text
    assert job(env, job_id).callback_url == URL and queued == []


def test_a_url_attached_after_the_worker_loaded_the_job_is_not_lost(env, queued):
    """The worker loaded the job without a URL; a replay attaches one before the worker settles"""
    env.run_now = False
    job_id = post(env, "/images/analyze", None, wait=False).json()["job_id"]
    worker = env.Session()
    loaded = worker.get(Job, job_id)
    assert loaded.callback_url is None

    with env.Session() as replay:
        webhooks.attach_callback(replay, replay.get(Job, job_id), URL)
        replay.commit()
    loaded.status = JobStatus.COMPLETED
    worker.commit()
    worker.close()

    assert [j for j, _ in queued] == [job_id] and state(env, job_id)["event"] == "job.completed"


def test_a_job_the_worker_settled_after_the_replay_loaded_it_sends_its_event(env, queued):
    """The replay loaded the job while running; the worker settles it before the URL is attached"""
    env.run_now = False
    job_id = post(env, "/images/analyze", None, wait=False).json()["job_id"]
    replay = env.Session()
    stale = replay.get(Job, job_id)
    assert stale.status == JobStatus.PENDING

    with env.Session() as worker:
        worker.get(Job, job_id).status = JobStatus.COMPLETED
        worker.commit()
    webhooks.attach_callback(replay, stale, URL)
    replay.commit()
    replay.close()

    assert [j for j, _ in queued] == [job_id] and state(env, job_id)["event"] == "job.completed"


# ---------------------------------------------------------------------------
# GET /jobs/{id}
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("route", ["/images/describe", "/images/analyze/full"])
def test_job_status_shows_the_webhook_block_of_an_image_job(env, queued, route):
    job_id = job_id_of(post(env, route, URL))
    if route in FULL_ROUTES:
        run_full_worker(job_id)

    block = status(env, job_id)["webhook"]

    assert block["url_host"] == "hooks.example.com"
    assert (block["status"], block["attempts"]) == ("pending", 0)
    assert block["delivery_id"] == state(env, job_id)["delivery_id"]
    assert "s3cret" not in json.dumps(block)


def test_job_status_shows_the_block_after_the_cache_expired(env, queued):
    job_id = job_id_of(post(env, "/images/ocr", URL))
    env.redis.client.flushall()

    assert status(env, job_id)["webhook"]["url_host"] == "hooks.example.com"


def test_an_image_job_without_a_url_has_no_webhook_block(env):
    job_id = job_id_of(post(env, "/images/describe"))
    assert status(env, job_id)["webhook"] is None
