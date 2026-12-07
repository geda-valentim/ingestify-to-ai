"""
A standalone faces run on a remote engine (faces-remote, FC5): what worker-remote
does for a POST /images/faces backlog item placed on the ingestify-faces Modal app.
remote._execute keeps the money (claim, deadline from pricing, settle, ledger, engine
health); this module keeps the image run, which stays the authority of its job,
exactly as with the local worker-faces (workers/image_full_tasks.py):

    claim       the run's lease, under its own holder (a uuid, as the local task) and
                without the run's usage_id: the accounting claim stays the remote
                attempt's, beaten by the run's guard thread (Control) from the claim on
    slot        one of remote_faces_max_prepared slots, taken after the claim (the guard
                thread beats the usage while the attempt waits) and held until the call
                is spawned: worker-remote never decodes or holds more images at once
    prepare     prepare_source(), the local task's own: download the durable source,
                checksum, decode the normalized bitmap (EXIF-transposed RGB, pixel
                limit), persist it as the run's preview. Nothing is written to disk.
                An image the run can never analyse (checksum, pixels, undecodable)
                ends the run with the local reason code before any spawn
    request     ONE call per image: the preview's PNG, the run's face options and the
                model list it recorded; the deadline is the reservation, never past
                the run's own deadline_at, taken inside the upload slot right before
                the spawn (spawn_budget: a run that ended while the attempt waited is
                never spawned). A run whose deadline leaves no room for a cold start
                is never spawned: refused at the claim (local step only), or requeued
                uncounted when the slot waits used the room up. The PNG and the slot
                go as soon as the call is spawned
    finish      the local step loop (drive_steps) replays the container's answers
                (RemoteFacePipeline: each step's output, or its reason code, with the
                container's duration), then the run's report as the local task writes it
    end         stop the guard thread; a run this attempt did not end gives its lease
                back at once (the item went back to the backlog)

How an attempt ends, beyond remote._execute's own paths:
    completed report               finish() returns None: settled succeeded
    partial/failed/cancelled report RunClosed: settled closed, the row done (FC4)
    run held elsewhere, or lost    GaveWay: settled superseded, the row done (the run's
                                   reconcile queues it again if that holder dies)

LGPD (accepted debt, docs/runbooks/faces-remote.md): the image leaves the host in the
call; the container keeps only attempt metadata in its state Dict, and nothing here
logs image bytes or face data.
"""

import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

from shared.config import get_settings
from shared.engines import pricing
from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import faces_protocol

logger = logging.getLogger(__name__)

FEATURE = "faces"
PROFILE = faces_protocol.PROFILE
# The claim check's refusal (engine_usage.error_code, at most 32 characters): the run
# recorded other face models than the account serves. Requeued for the local step only,
# where the local worker reports face_model_configuration_changed like any such run
REFUSED_MODELS = "FACE_MODEL_CONFIGURATION_CHANGED"
# The claim check's refusal: the run's own deadline leaves no room for a cold start, so a
# call would only time out (counted on the account's faces health) at a cold start's cost.
# Requeued for the local step only, which can still finish it or ends it with `deadline`
REFUSED_DEADLINE = "FACES_RUN_DEADLINE_TOO_CLOSE"
# The spawn's suffix (the request carries the normalized PNG, never the original file)
MEDIA_PATH = Path("normalized.png")
# The attempt never runs into the run's own deadline (its reconcile ends the run then)
DEADLINE_MARGIN_SECONDS = 2.0


class GaveWay(Exception):
    """The run is held by another holder, or this attempt lost it: nothing of it is published here"""


class RunClosed(Exception):
    """The run ended with a report other than completed (partial, failed, cancelled)"""

    def __init__(self, status: str, reason: Optional[str], completed_at: Optional[datetime] = None):
        self.status, self.reason, self.completed_at = status, reason, completed_at
        self.code = (reason or status or "failed").upper()[:32]
        self.outcome = "cancelled" if status == "cancelled" else "failed"
        self.counts = status != "cancelled"  # as the local task (image_full_tasks: settle_closed)
        super().__init__(f"the run ended {status}" + (f" ({reason})" if reason else ""))


class FaceRun:
    """One remote attempt's hold on the image run"""

    def __init__(self, job_id: str, holder: str, fence: int, options: Dict[str, Any], source: str,
                 deadline_at: datetime, control, storage, session_factory):
        self.job_id, self.holder, self.fence = job_id, holder, fence
        self.options, self.source, self.deadline_at = options, source, deadline_at
        self.control, self.storage, self.session_factory = control, storage, session_factory
        self.preview_path: Optional[str] = None
        self.png: Optional[bytes] = None
        self.width = self.height = 0
        self.slot = False  # holds one of the prepare slots (hold() .. spawned()/end())


def _factory(session_factory):
    if session_factory is not None:
        return session_factory
    from shared.database import SessionLocal
    return SessionLocal


def _storage():
    from shared.minio_client import get_minio_client
    return get_minio_client()


_prepared: Optional[threading.BoundedSemaphore] = None
_prepared_lock = threading.Lock()


def _prepare_slots() -> threading.BoundedSemaphore:
    global _prepared
    with _prepared_lock:
        if _prepared is None:
            _prepared = threading.BoundedSemaphore(max(1, int(get_settings().remote_faces_max_prepared)))
    return _prepared


# --- the run's deadline ---------------------------------------------------------------------


def room_needed(config: Optional[dict]) -> float:
    """The least time a call needs before the run's deadline: the fixed overhead and the configured cold start"""
    return pricing.FIXED_OVERHEAD_SECONDS + pricing.cold_start_floor(config or {}, FEATURE)


def time_left(deadline_at: Optional[datetime], now: Optional[datetime] = None) -> float:
    """What the call may use of the run's deadline (its margin taken)"""
    if deadline_at is None:
        return float("inf")
    return (deadline_at - (now or datetime.utcnow())).total_seconds() - DEADLINE_MARGIN_SECONDS


def too_close(deadline_at: Optional[datetime], config: Optional[dict], now: Optional[datetime] = None) -> bool:
    return time_left(deadline_at, now) < room_needed(config)


# --- eligibility --------------------------------------------------------------------------


def local_models():
    """The model list the local workers record on a run (the shipped manifest's)"""
    from workers.engines.modal_apps import apps
    return apps.FACES.meta_expect["face_models"]


def version_problem(engine) -> Optional[str]:
    """Why the engine's deployed faces app serves other models than the local workers (None when it does not)"""
    entry = (getattr(engine, "deployments", None) or {}).get(FEATURE)
    if not isinstance(entry, dict):
        return None  # not deployed: deploy_state says so
    if entry.get("face_models") != local_models():
        return "its deployed face models are not the local workers' manifest"
    return None


def refusal(db, d, engine, now: Optional[datetime] = None) -> Optional[str]:
    """
    CHECK 2 for one faces item: the run's recorded models must be the ones the account
    serves, and its deadline must leave room for a cold start (else the call only times
    out, and the timeout counts on the account's faces health though the run caused it)
    """
    from shared.models import ImageAnalysisRun

    run = db.get(ImageAnalysisRun, d.job_id) if d is not None and d.job_id else None
    if run is None:
        return None  # nothing to compare; the claim of the run decides
    deployed = ((engine.deployments or {}).get(FEATURE) or {}).get("face_models")
    if (run.options or {}).get("face_models") != deployed:
        return REFUSED_MODELS
    if too_close(run.deadline_at, engine.config, now):
        return REFUSED_DEADLINE
    return None


# --- the attempt ---------------------------------------------------------------------------


def claim(job_id: str, usage_id: int, usage_holder: str, *, session_factory=None, storage=None) -> FaceRun:
    """
    Take the run's lease under a fresh holder; the guard thread starts at once and
    beats the remote attempt's accounting claim too. Raises GaveWay when the run is
    leased elsewhere or already reported.
    """
    from shared import image_analysis
    from shared.engines import ledger
    from workers.image_full_tasks import Control

    factory = _factory(session_factory)
    holder = str(uuid4())
    claimed = image_analysis.claim(job_id, holder, factory, usage_id=None)
    if not claimed:
        raise GaveWay("the run is held elsewhere or already has its report")
    fence, options, source, deadline_at, _ = claimed

    def beat() -> bool:
        return ledger.heartbeat(usage_id, usage_holder, session_factory=session_factory)

    control = Control(job_id, holder, fence, session_factory=factory, beat=beat)
    run = FaceRun(job_id, holder, fence, options, source, deadline_at, control, storage or _storage(), factory)
    from shared import face_analysis as facial
    if facial.profile(options) != PROFILE:
        _give_back(run)
        raise EngineError(ErrorCode.INPUT_REJECTED, "not a standalone faces run")
    if not control.check(True):
        _give_back(run)
        raise GaveWay(control.reason or "lost_lease")
    control.thread.start()
    return run


def hold(run: FaceRun) -> None:
    """
    Wait for a prepare slot (the run's guard thread keeps beating meanwhile). A run lost
    while waiting ends as prepare() would end it.
    """
    slots = _prepare_slots()
    while not slots.acquire(timeout=1.0):
        if not run.control.check():
            _end_run(run, run.control.reason or "lost_lease")  # raises RunClosed or GaveWay
    run.slot = True


def release(run: Optional[FaceRun]) -> None:
    """The call is spawned (or never will be): the PNG and the slot go (idempotent, never raises)"""
    if run is None:
        return
    run.png = None
    if run.slot:
        run.slot = False
        _prepare_slots().release()


def check_room(run: FaceRun, config: Optional[dict], now: Optional[datetime] = None) -> None:
    """
    Right before the spawn: the slot wait and the prepare may have used the run's room up.
    TRANSIENT requeues the item uncounted and uncharged; the next claim refuses it for the
    local step only (REFUSED_DEADLINE)
    """
    if too_close(run.deadline_at, config, now):
        raise EngineError(ErrorCode.TRANSIENT, "the run's deadline leaves no room for a cold start")


def prepare(run: FaceRun) -> None:
    """
    The local task's prepare_source() without a disk copy: the normalized PNG is what
    the container analyses. An image the run can never analyse ends the run now
    (RunClosed); storage or database trouble is transient (the item is requeued).
    """
    from shared.image_analysis import LostLease
    from workers.image_full_tasks import SourceUnavailable, prepare_source

    try:
        prepared = prepare_source(run.job_id, run.holder, run.fence, run.options, run.source, run.storage,
                                  check=run.control.check, session_factory=run.session_factory)
    except SourceUnavailable as exc:
        raise EngineError(ErrorCode.TRANSIENT, f"the run's source is unreadable now: {exc}") from None
    except LostLease as exc:
        _end_run(run, str(exc))  # raises RunClosed or GaveWay
        raise  # unreachable
    except Exception as exc:  # noqa: BLE001 - preview upload, database: try again later
        raise EngineError(ErrorCode.TRANSIENT, f"the run's preview could not be written: {type(exc).__name__}") \
            from None
    prepared.bitmap.close()  # the container decodes the PNG; nothing here needs the pixels again
    run.preview_path, run.png = prepared.preview_path, prepared.preview_png
    run.width, run.height = prepared.width, prepared.height


def deadline_seconds(run: FaceRun, budget_seconds: float, now: Optional[datetime] = None) -> float:
    """The reservation, never past the run's own deadline"""
    return max(min(float(budget_seconds), time_left(run.deadline_at, now)), 1.0)


def spawn_budget(run: FaceRun, budget_seconds: float, config: Optional[dict],
                 now: Optional[datetime] = None) -> float:
    """
    Inside the upload slot, right before the spawn: a run that ended or was lost while the
    attempt waited ends here (RunClosed or GaveWay, nothing spawned, nothing charged); a
    run without room left for a cold start requeues the item (check_room). Else the call's
    budget against run.deadline_at now, so the slot wait never extends it
    """
    if not run.control.check(True):
        _end_run(run, run.control.reason or "lost_lease")  # raises RunClosed or GaveWay
    now = now or datetime.utcnow()
    check_room(run, config, now)
    return deadline_seconds(run, budget_seconds, now)


def media(run: FaceRun):
    def load() -> bytes:
        if run.png is None:
            raise EngineError(ErrorCode.INTERNAL, "the normalized image is gone")
        return run.png
    return load


def request_options(run: FaceRun) -> Dict[str, Any]:
    """What the container needs besides the image: the run's face options and recorded models"""
    from shared import face_analysis as facial

    return {
        "face_options": dict(facial.face_options(run.options)),
        "expected_models": list(run.options.get("face_models") or []),
        "max_image_pixels": min(int(get_settings().vision_max_image_pixels), faces_protocol.MAX_IMAGE_PIXELS),
    }


class RemoteFacePipeline:
    """FacePipeline's analyze(), answered from the call's precomputed outputs"""

    def __init__(self, output: Dict[str, Any]):
        self.detection = output["detection"]
        self.steps = {s["step_id"]: s for s in output.get("steps") or []}

    def answer(self, item: Dict[str, Any]) -> Dict[str, Any]:
        if item["task"] == "face_detection":
            return self.detection
        return self.steps.get(item["step_id"]) or {"status": "failed", "reason_code": "inference_failed",
                                                   "output": {}, "duration_ms": 0}

    def analyze(self, bitmap, item: Dict[str, Any]) -> Dict[str, Any]:
        from workers.engines.faces_core import FaceFailure

        answer = self.answer(item)
        if answer["status"] != "succeeded":
            failure = FaceFailure(answer["reason_code"])
            failure.replayed_duration_ms = answer["duration_ms"]
            raise failure
        return {"output": answer["output"], "duration_ms": answer["duration_ms"]}


def finish(run: FaceRun, output: Dict[str, Any]) -> None:
    """
    Replay the call through the local step loop and write the run's report. None when the
    run completed; RunClosed for any other report, GaveWay when the run is no longer ours.
    """
    from shared import image_analysis
    from shared.image_analysis import LostLease
    from workers.image_full_tasks import drive_steps

    pipeline = RemoteFacePipeline(output)
    try:
        drive_steps(run.job_id, run.holder, run.fence, run.storage, run.control,
                    lambda item: pipeline.analyze(None, item), session_factory=run.session_factory)
        payload = image_analysis.finish(run.job_id, run.holder, run.fence, run.storage,
                                        session_factory=run.session_factory)
    except LostLease as exc:
        _end_run(run, str(exc))
        return None  # unreachable: _end_run raises
    except Exception as exc:  # noqa: BLE001 - as the local task: the run ends interrupted
        logger.warning("Remote faces replay failed: job=%s type=%s", run.job_id, type(exc).__name__)
        _end_run(run, "execution_interrupted")
        return None
    return _outcome(run, payload)


def _end_run(run: FaceRun, reason: str) -> None:
    """The run stops with `reason`, as the local task's except clause: always raises"""
    from shared import image_analysis

    if reason == "accounting_claim_lost":
        # Another worker-remote thread took the attempt over: it finishes the run
        raise GaveWay(reason)
    payload = None
    try:
        payload = image_analysis.finish(run.job_id, run.holder, run.fence, run.storage, reason=reason,
                                        session_factory=run.session_factory)
    except Exception:  # noqa: BLE001
        logger.exception("Remote faces run awaits durable recovery: job=%s", run.job_id)
    _outcome(run, payload)
    raise GaveWay(reason)  # completed after all (not expected with a reason)


def _outcome(run: FaceRun, payload: Optional[Dict[str, Any]]) -> None:
    """None for a completed report; RunClosed for another report; GaveWay when nobody's report is ours"""
    if payload is not None:
        status, reason = payload["image"]["analysis_status"], payload["image"].get("reason_code")
        if status == "completed":
            return None
        raise RunClosed(status, reason, _completed_at(run))
    # Fenced out (the reconcile's deadline or cancel, the backlog's abandon): its report stands
    status, reason, completed_at = _terminal(run)
    if status is None:
        raise GaveWay("lost_lease")
    if status == "completed":
        raise GaveWay("completed_elsewhere")
    raise RunClosed(status, reason, completed_at)


def _terminal(run: FaceRun):
    from shared.image_full import TERMINAL
    from shared.models import ImageAnalysisRun, Job

    with run.session_factory() as db:
        row, job = db.get(ImageAnalysisRun, run.job_id), db.get(Job, run.job_id)
        if row is None or job is None or row.status not in TERMINAL or not job.minio_result_path:
            return None, None, None
        reason = None
        try:
            import json
            reason = json.loads(run.storage.download_file(run.storage.bucket_results, job.minio_result_path)
                                )["image"].get("reason_code")
        except Exception:  # noqa: BLE001 - the code is informative only
            pass
        return row.status, reason, job.completed_at


def _completed_at(run: FaceRun) -> Optional[datetime]:
    from shared.models import Job
    with run.session_factory() as db:
        job = db.get(Job, run.job_id)
        return job.completed_at if job else None


def _give_back(run: FaceRun) -> None:
    """A run this attempt did not end: its lease goes now, so the next attempt claims it at once"""
    from shared.image_analysis import locked
    from shared.image_full import TERMINAL

    with run.session_factory() as db:
        job, row = locked(db, run.job_id)
        if row is not None and row.holder == run.holder and row.fence == run.fence and row.status not in TERMINAL:
            row.holder, row.lease_until = None, None
            row.dispatch_after = datetime.utcnow() + timedelta(seconds=5)
            db.commit()


def end(run: Optional[FaceRun]) -> None:
    """The attempt is over, whatever happened (never raises)"""
    if run is None:
        return
    from workers.image_full_tasks import clean_after_holder

    release(run)
    try:
        run.control.stop.set()
        if run.control.thread.is_alive():
            run.control.thread.join(timeout=2)
        _give_back(run)
        clean_after_holder(run.job_id, run.preview_path, run.storage, run.session_factory)
    except Exception as exc:  # noqa: BLE001 - the lease expires in 30 s; the reconcile cleans the rest
        logger.warning("Remote faces attempt cleanup deferred: job=%s type=%s", run.job_id, type(exc).__name__)
