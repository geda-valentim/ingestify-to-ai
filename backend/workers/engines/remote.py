"""
The remote executor (spec 0003, 4.7): what happens to an item the dispatcher
placed on a remote engine.

Dispatcher side (worker-dispatch, API watchdog) - RemoteExecutor, no provider code:

    estimate   worst-case hold for the item (pricing.hold_usd), reserved at placement
    publish    execute_remote(usage_id) on `ingestify-remote`, after the commit

worker-remote side - run(usage_id), one thread per in-flight item:

    CHECK 2  claim reserved -> spawning under the engine's lock; refused (paused,
             unhealthy, redeploy pending, budget formula broken) -> released, requeued
    open the engine's sealed credentials (only here), build the adapter
    read the media from the shared temp volume (or MinIO), send it with the spawn
    record the call id and deadline_at = spawned_at + reserved / rate, then wait in
    15 s slices with a heartbeat; past the deadline: settle, then cancel
    validate the output -> finish_transcription(), exactly like a local item
    CHECK 3  settle: actual = max(reported, measured) x rate, output_persisted_at
    failure  classify -> settle what was used, mark the engine (Appendix J), and
             requeue at the head of the backlog off this engine (engine errors do not
             count toward max_attempts)

What differs per feature is a RemoteFeature strategy (REMOTE_FEATURES): where the
input comes from, what the request carries, how a result ends the job, whether
the input is released once settled, and whether an item error blames the engine.
The money (claim, deadline, settle, ledger, health) is the same for all of them.
A vision item (vision-remote, F5) runs on the ingestify-vision app: remote_vision.py
reads its image, builds the batch and ends the job like the local vision task; an
image the container reports with a Florence code fails the job with that code,
settled without blaming the engine. A document page (docling-remote, D4) runs on the
ingestify-docling app: remote_docling.py checks that the page may leave (no image
assets, a split page file) and that the deployed docling is the local workers', and
publishes the page through page_pipeline like the local task; the MAIN job's own
status is never touched (the backlog subject is the page, job_id its parent). A
standalone faces run (faces-remote FC5) runs on the ingestify-faces app:
remote_faces.py holds the image run's lease, sends its normalized PNG in one call
and replays the answers through the local step loop; the run writes its own report,
and a report other than completed settles the item closed (never requeued).

A redelivered or republished message finds its row out of `reserved`: with a live
holder it is acknowledged; with a dead one it is taken over and the recorded call
resumed (or, before the call id was recorded, spawned again under the same
attempt_key - the container refuses a second run of one attempt).
"""

import functools
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from uuid import uuid4

from shared import service_tiers
from shared.config import get_settings
from shared.engines import alerts, budget, budget_watch, dispatch, feature_health, ledger, pricing, speed
from shared.engines.capacity import Binding, bindings, deploy_state
from shared.engines.redact import redact, register_secret
from shared.models import Engine, EngineUsage, Job, JobDispatch, JobStatus
from shared.transcription_language import TranscriptionLanguageInvalid
from workers.engines import remote_docling, remote_faces, remote_transcription, remote_vision, transcription_marker
from workers.engines.base import EngineError, ErrorCode, ExecutionContext

logger = logging.getLogger(__name__)

EXECUTE_TASK = "workers.engines.remote_tasks.execute_remote"
CANCEL_TASK = "workers.engines.remote_tasks.cancel_remote"
LIVE_HOLDER_SECONDS = 60
BAD_HEALTH = ("unhealthy", "exhausted", "degraded")

# What each engine error does to the engine and to the item (spec 0003, Appendix J):
# (counts toward max_attempts, terminal, minutes the item stays off this engine)
ERROR_POLICY: Dict[str, Tuple[bool, bool, Optional[int]]] = {
    ErrorCode.AUTH: (False, False, 15),
    ErrorCode.QUOTA_EXHAUSTED: (False, False, 15),
    ErrorCode.CAPACITY: (False, False, 5),
    ErrorCode.RATE_LIMITED: (False, False, 5),
    ErrorCode.NOT_DEPLOYED: (False, False, 15),
    ErrorCode.COLD_START_FAILED: (False, False, 15),
    ErrorCode.TRANSIENT: (False, False, 1),
    ErrorCode.LOST: (False, False, None),
    ErrorCode.TIMEOUT: (True, False, None),
    ErrorCode.INTERNAL: (True, False, 15),
    ErrorCode.INPUT_REJECTED: (False, True, None),
    TranscriptionLanguageInvalid.code: (False, True, None),
}
UNHEALTHY_AFTER_FAILURES = 3
UNHEALTHY_MINUTES = 10


def _session(session_factory):
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


@functools.lru_cache(maxsize=64)
def _fingerprint(feature: str, config_json: str, binding_json: str) -> str:
    import json

    from workers.engines.modal_apps.fingerprint import expected_fingerprint
    return expected_fingerprint(feature, json.loads(config_json), Binding(**json.loads(binding_json)))


def expected_fingerprint(engine: Engine, feature: str, binding: Binding) -> str:
    """What a deploy of the engine's current binding would record (cached per configuration)"""
    import json
    if engine.adapter_type == "colab":
        # No deploy (spec 0026): what every session sends up - florence_core, colab_runner, the pins
        from workers.engines.colab_executor import fingerprint
        return fingerprint()
    return _fingerprint(feature, json.dumps(engine.config or {}, sort_keys=True, default=str),
                        json.dumps(binding.model_dump(exclude_none=True), sort_keys=True))


def engine_deploy_state(engine: Engine, feature: str, binding: Binding) -> str:
    """
    deployed | not_deployed | needs_redeploy - binding and code both as recorded by the
    last deploy. A Docling app whose recorded docling differs from the local workers'
    needs a redeploy too (remote_docling.version_problem), so the dispatcher never
    places a page there.
    """
    state = deploy_state(engine.adapter_type, engine.deployments, feature, binding,
                         expected_fingerprint=expected_fingerprint(engine, feature, binding))
    if state == "deployed" and feature == pricing.DOCUMENT_CONVERSION and remote_docling.version_problem(engine):
        return "needs_redeploy"
    if state == "deployed" and feature == pricing.FACES and remote_faces.version_problem(engine):
        return "needs_redeploy"  # it serves other face models than the local manifest
    return state


class RemoteExecutor:
    """The dispatcher's view of a remote adapter type: money and publication, no provider code"""
    remote = True

    wants_db = True  # the estimate reads the key's learned speed (shared/engines/speed.py)
    # Takes flex bursts (spec 0025 §4.7): the account's input queue holds Q items beyond
    # its capacity, and the estimate reserves the wait behind them (queue_ahead)
    queues_ahead = True

    def estimate(self, engine: Engine, binding: Binding, item: JobDispatch, db=None, queue_ahead: int = 0) -> Decimal:
        """
        The item's reservation. `queue_ahead` is the flex burst's Q (spec 0025 CA15b): the
        dispatcher passes it, above 0, only for a flex item on a step that queues ahead
        """
        strategy = REMOTE_FEATURES.get(item.feature)
        if strategy is None:
            if item.feature in pricing.FEATURE_SPECS:
                # Priced (its Modal app exists) but no executor yet: never placed remotely
                raise ValueError(f"No remote executor for {item.feature!r} yet; it runs on local engines only")
            # no remote strategy: pricing refuses the feature
            return pricing.hold_usd(engine.config or {}, binding, units_of(item), feature=item.feature)
        if queue_ahead:
            return strategy.estimate(engine, binding, item, db, queue_ahead=queue_ahead)
        return strategy.estimate(engine, binding, item, db)

    def reservation_values(self, engine: Engine, binding: Binding, feature: str) -> Dict[str, Any]:
        config = engine.config or {}
        return {
            "rate_usd_per_s": pricing.rate_usd_per_s(config, binding, feature),
            "price_snapshot": pricing.prices(config, binding, feature),
            "fingerprint": expected_fingerprint(engine, feature, binding),
        }

    def deploy_state(self, engine: Engine, feature: str, binding: Binding) -> str:
        return engine_deploy_state(engine, feature, binding)

    def publish(self, celery, engine: Engine, item: JobDispatch, usage_id: int) -> None:
        celery.send_task(EXECUTE_TASK, args=[usage_id], queue=get_settings().remote_queue)


def units_of(item: JobDispatch):
    """
    How much work one backlog item is, in its feature's unit (pricing.UNITS):
    transcription the media's seconds, vision the images in `payload["units"]["images"]`.
    """
    if item.feature == pricing.TRANSCRIPTION:
        return float(item.media_seconds) if item.media_seconds is not None else None
    return ((item.payload or {}).get("units") or {}).get(pricing.UNITS.get(item.feature, ""))


def for_feature(adapter, feature: str):
    """The adapter's view of `feature`'s app; adapters with one app (and test fakes) are used as they are"""
    view = getattr(adapter, "for_feature", None)
    return view(feature) if view is not None else adapter


# --- per-feature strategy ----------------------------------------------------------------


class Attempt:
    """What a strategy knows about the attempt in flight (one per _execute)"""

    def __init__(self, *, usage: EngineUsage, engine: Engine, item: JobDispatch, holder: str, rate: Decimal,
                 session_factory, redis_client, es_client, finish: Optional[Callable], celery=None):
        self.usage, self.engine, self.item, self.holder, self.rate = usage, engine, item, holder, rate
        self.usage_id, self.job_id, self.payload = usage.id, usage.job_id, item.payload
        self.kwargs = self.payload.get("kwargs") or {}
        self.options = self.kwargs.get("options") or {}
        self.session_factory, self.redis_client, self.es_client, self.finish = (
            session_factory, redis_client, es_client, finish)
        self.celery = celery
        self.operation: Optional[str] = None  # vision: describe | ocr
        self.page: Optional[remote_docling.PageItem] = None  # document_conversion
        self.faces: Optional[remote_faces.FaceRun] = None  # faces: the image run's lease

    def budget_seconds(self) -> float:
        return pricing.deadline_seconds(self.usage.reserved_usd, self.rate)


class RemoteFeature:
    """
    How one feature's item runs on a remote engine; remote._execute keeps the money.
    The default is a feature priced per unit (pricing.FEATURE_SPECS) at its worst case.
    """
    feature: str = ""
    releases_input = False  # the input goes once the item is settled for good (never when it is requeued)
    check_divergence = True  # compare the executor's clock with the container's (E = 1)
    # finish() already wrote the item's failure to Redis (vision); False: the ledger's change is mirrored
    mirrors_item_error = True

    def estimate(self, engine: Engine, binding: Binding, item: JobDispatch, db=None, queue_ahead: int = 0) -> Decimal:
        # Units per feature (pricing.UNITS); no learned speed yet: the worst case. A flex
        # burst's Q adds the wait behind the items queued ahead (spec 0025 CA15b)
        return pricing.hold_usd(engine.config or {}, binding, units_of(item), feature=item.feature,
                                queue_ahead=queue_ahead)

    def begin(self, a: Attempt, ctx: ExecutionContext) -> None:
        """Read the request and wire progress, before the job is loaded"""

    def with_job(self, a: Attempt, ctx: ExecutionContext, job_row: Job) -> None:
        """Adjust the request with what the job row says (profile...)"""

    def resolve_input(self, a: Attempt, job_row: Job) -> Path:
        raise NotImplementedError

    def mark_processing(self, a: Attempt) -> None:
        """The subject is being worked on (the job row and its Redis status), once its input is resolved"""
        _set_processing(a.session_factory, a.redis_client, a.job_id)

    def deadline_seconds(self, a: Attempt) -> float:
        """How long the attempt may run: the reservation (E = 1)"""
        return a.budget_seconds()

    def before_spawn(self, a: Attempt) -> None:
        """A fresh spawn is about to go out"""

    def spawn_budget(self, a: Attempt) -> float:
        """
        The call's deadline, taken inside the upload slot right before the spawn (the slot
        wait never extends it); raising here ends the attempt with nothing spawned
        """
        return self.deadline_seconds(a)

    def after_spawn(self, a: Attempt) -> None:
        """The call exists (spawned, or found and resumed): what was held only for the spawn can go"""

    def media(self, a: Attempt, path: Path):
        """The bytes sent with the spawn, or a callable loading them inside the upload slot"""
        return path.read_bytes

    def options(self, a: Attempt) -> Dict[str, Any]:
        return dict(a.options)

    def spawn_extra(self, a: Attempt) -> Dict[str, Any]:
        """Extra keyword arguments of adapter.execute"""
        return {}

    def finish(self, a: Attempt, path: Path, result) -> Optional[Tuple[str, str]]:
        """End the job with the result: None when it completed, (code, message) when the item itself failed"""
        raise NotImplementedError

    def release(self, job_id: str) -> None:
        """The item settled for good: its input goes (never raises)"""

    def blames_engine(self, code: str) -> bool:
        """Can an item error with this code be the container's fault (then it never clears the failure count)?"""
        return False

    def item_error_policy(self, code: str) -> "ItemErrorPolicy":
        """What an item error with this code does to the backlog row (default: the item fails for good)"""
        return ITEM_ERROR_TERMINAL

    def end(self, a: "Attempt") -> None:
        """The attempt is over, however it ended (never raises)"""


@dataclass(frozen=True)
class ItemErrorPolicy:
    """settle_failed's arguments for an item the container reported with an error code"""
    counts: bool = False  # toward the route's max_attempts
    terminal: bool = True  # the item fails now
    exclude_minutes: Optional[int] = None  # keep it off this engine (when requeued)
    remote_allowed: Optional[bool] = None  # False: requeued for the local step only


ITEM_ERROR_TERMINAL = ItemErrorPolicy()


class TranscriptionRemote(RemoteFeature):
    """Whisper on the ingestify-whisper app: the media, live captions, finish_transcription"""
    feature = pricing.TRANSCRIPTION

    def estimate(self, engine: Engine, binding: Binding, item: JobDispatch, db=None) -> Decimal:
        stats = None
        profile = ((((item.payload or {}).get('kwargs') or {}).get('options') or {}).get('transcription_profile') or {})
        if db is not None and profile.get('provider') != 'whisperx':
            try:
                stats = speed.get_stats(db, engine.id, item.feature, binding.gpu_type, binding.executions_per_worker)
            except Exception as e:  # never block placement on the cache: the defaults are the worst case
                logger.warning(f"[ENGINES] Speed of {engine.slug} unavailable, using the defaults: {type(e).__name__}")
        return pricing.hold_usd(engine.config or {}, binding, float(item.media_seconds), stats)

    def begin(self, a: Attempt, ctx: ExecutionContext) -> None:
        expected = float(a.item.media_seconds or 0) / float((a.engine.config or {}).get("default_speed") or
                                     pricing.DEFAULT_SPEED) + pricing.DEFAULT_COLD_START_SECONDS
        ctx.on_progress = _progress(a.redis_client, a.job_id, expected)
        ctx.on_segments = _live_captions(a.redis_client, a.job_id)

    def with_job(self, a: Attempt, ctx: ExecutionContext, job_row: Job) -> None:
        job_id, options = a.job_id, remote_transcription.options_of(job_row, a.options)
        if options.get('transcriber_provider') == 'whisperx':
            from workers.engines.pipeline import begin_transcription_attempt, with_transcription_attempt
            options = dict(options, _usage_id=a.usage_id, _usage_holder=a.holder)
            # Provider idempotency survives takeover; publication ownership does
            # not. Each holder writes a fresh immutable object prefix so an old
            # holder's cleanup cannot delete a resumed holder's successful output.
            begin_transcription_attempt(job_id, options, session_factory=a.session_factory)
            raw_progress, raw_segments = ctx.on_progress, ctx.on_segments
            ctx.on_progress = lambda *args: with_transcription_attempt(job_id, options,
                lambda: raw_progress(*args), session_factory=a.session_factory)
            ctx.on_segments = lambda *args: with_transcription_attempt(job_id, options,
                lambda: raw_segments(*args), session_factory=a.session_factory)
        a.options = options
        ctx.on_segments = transcription_marker.on_segments(job_id, ctx.on_segments, session_factory=a.session_factory)

    def resolve_input(self, a: Attempt, job_row: Job) -> Path:
        return _resolve_media(job_row, a.kwargs.get("source"))

    def before_spawn(self, a: Attempt) -> None:
        # A fresh spawn: whatever live text an earlier attempt left is not this one's
        _drop_live_text(a.redis_client, a.job_id)

    def options(self, a: Attempt) -> Dict[str, Any]:
        # The configured duration limit travels with the request (whisper_core enforces it while decoding)
        return {**a.options, "max_audio_seconds": get_settings().max_audio_duration_seconds}

    def spawn_extra(self, a: Attempt) -> Dict[str, Any]:
        max_bytes = int((a.engine.config or {}).get("max_input_bytes") or 0) or None
        return {"max_media_bytes": max_bytes} if max_bytes else {}

    def finish(self, a: Attempt, path: Path, result) -> Optional[Tuple[str, str]]:
        transcription_marker.mark_finished(a.job_id, result.output, session_factory=a.session_factory)
        (a.finish or _finish)(a.job_id, result.output, options=a.options, file_path=path, es_client=a.es_client,
                              processing_seconds=round(result.usage.measured_seconds, 1),
                              compute_type=result.usage.units.get("compute_type"), redis_client=a.redis_client)
        return None


class VisionRemote(RemoteFeature):
    """Florence-2 on the ingestify-vision app: remote_vision.py reads the image and ends the job"""
    feature = pricing.VISION
    releases_input = True
    # Vision's measured time is spawn -> result (boot, upload, RPC) against a
    # reported exec of a fraction of a second: the ratio always "diverges"
    check_divergence = False

    def begin(self, a: Attempt, ctx: ExecutionContext) -> None:
        a.operation = remote_vision.operation_of(a.payload)
        # No live text: the vision app refuses live requests
        ctx.on_progress = _progress(a.redis_client, a.job_id, a.budget_seconds())

    def resolve_input(self, a: Attempt, job_row: Job) -> Path:
        return remote_vision.resolve_image(a.job_id, a.payload)

    def media(self, a: Attempt, path: Path):
        return remote_vision.media(a.job_id, a.operation, path)

    def options(self, a: Attempt) -> Dict[str, Any]:
        return remote_vision.request_options(a.operation, a.payload)

    def finish(self, a: Attempt, path: Path, result) -> Optional[Tuple[str, str]]:
        return remote_vision.finish(a.job_id, a.operation, path, result.output, result.usage.units)

    def release(self, job_id: str) -> None:
        remote_vision.release(job_id)  # before the change: purge_source runs once the image is gone

    def blames_engine(self, code: str) -> bool:
        # A generation failure may be the container's (GPU memory)
        return code == remote_vision.INFERENCE_FAILED


class DocumentConversionRemote(RemoteFeature):
    """One PDF page on the ingestify-docling app: remote_docling.py checks, sends and publishes it"""
    feature = pricing.DOCUMENT_CONVERSION
    # The page files belong to the split: the merge removes them
    releases_input = False
    # The measured time is spawn -> result (boot, upload, RPC) against a reported exec
    # of about half a second per page: the ratio always "diverges"
    check_divergence = False
    mirrors_item_error = False  # the page's failure reaches Redis through the ledger's change

    def begin(self, a: Attempt, ctx: ExecutionContext) -> None:
        a.page = remote_docling.page_of(a.payload)
        # No progress estimate: the MAIN job's progress is the pages' count (publish_page)

    def resolve_input(self, a: Attempt, job_row: Job) -> Path:
        return remote_docling.resolve_page(a.page, a.session_factory)

    def mark_processing(self, a: Attempt) -> None:
        remote_docling.begin(a.page, session_factory=a.session_factory, redis_client=a.redis_client)

    def deadline_seconds(self, a: Attempt) -> float:
        return remote_docling.deadline_seconds(a.budget_seconds())

    def media(self, a: Attempt, path: Path):
        return remote_docling.media(path)

    def options(self, a: Attempt) -> Dict[str, Any]:
        return remote_docling.request_options(a.page)

    def spawn_extra(self, a: Attempt) -> Dict[str, Any]:
        return remote_docling.spawn_extra(a.engine)

    def blames_engine(self, code: str) -> bool:
        # docling failed inside the container: the page may be fine (the local worker
        # retries it), so it never clears the feature's failure count
        return code in remote_docling.RETRIED_LOCALLY

    def item_error_policy(self, code: str) -> ItemErrorPolicy:
        if code in remote_docling.RETRIED_LOCALLY:
            # As a local conversion failure: counted, not terminal, and back to the local
            # step only (every remote engine runs the same image)
            return ItemErrorPolicy(counts=True, terminal=False,
                                   exclude_minutes=remote_docling.FAILED_PAGE_EXCLUDE_MINUTES, remote_allowed=False)
        return ITEM_ERROR_TERMINAL

    def finish(self, a: Attempt, path: Path, result) -> Optional[Tuple[str, str]]:
        stores = remote_docling.stores(celery=a.celery, session_factory=a.session_factory,
                                       redis_client=a.redis_client, es_client=a.es_client)
        return remote_docling.finish(a.page, result.output, stores)


class FacesRemote(RemoteFeature):
    """A standalone faces run on the ingestify-faces app: remote_faces.py holds the run and replays the call"""
    feature = pricing.FACES
    releases_input = False  # the run's durable source is the run's (purge_source, retention)
    # The measured time is spawn -> result (boot, upload, RPC) against a reported exec of
    # about 0.1 s: the ratio always "diverges"
    check_divergence = False

    def begin(self, a: Attempt, ctx: ExecutionContext) -> None:
        """No progress estimate: the run's checkpoints are its progress"""

    def resolve_input(self, a: Attempt, job_row: Job) -> Path:
        a.faces = remote_faces.claim(a.job_id, a.usage_id, a.holder, session_factory=a.session_factory)
        remote_faces.hold(a.faces)  # bounded decode: until after_spawn (or end)
        remote_faces.prepare(a.faces)
        return remote_faces.MEDIA_PATH

    def mark_processing(self, a: Attempt) -> None:
        """The run's claim did (job PROCESSING); the run never mirrors a main-job status to Redis"""

    def deadline_seconds(self, a: Attempt) -> float:
        return remote_faces.deadline_seconds(a.faces, a.budget_seconds())

    def before_spawn(self, a: Attempt) -> None:
        # The prepare slot wait and the prepare may have used the run's room for a cold start up
        remote_faces.check_room(a.faces, a.engine.config)

    def spawn_budget(self, a: Attempt) -> float:
        # Again inside the upload slot: the run may have ended (cancel, deadline, lease) and
        # its room gone while the attempt waited; the call never outlives run.deadline_at
        return remote_faces.spawn_budget(a.faces, a.budget_seconds(), a.engine.config)

    def after_spawn(self, a: Attempt) -> None:
        remote_faces.release(a.faces)  # the PNG went with the spawn; a resumed call never needs it

    def media(self, a: Attempt, path: Path):
        return remote_faces.media(a.faces)

    def options(self, a: Attempt) -> Dict[str, Any]:
        return remote_faces.request_options(a.faces)

    def spawn_extra(self, a: Attempt) -> Dict[str, Any]:
        from workers.engines.modal_apps import faces_protocol
        return {"max_media_bytes": faces_protocol.MAX_MEDIA_BYTES}

    def finish(self, a: Attempt, path: Path, result) -> Optional[Tuple[str, str]]:
        return remote_faces.finish(a.faces, result.output)  # None, or RunClosed / GaveWay

    def end(self, a: Attempt) -> None:
        remote_faces.end(a.faces)


REMOTE_FEATURES: Dict[str, RemoteFeature] = {
    s.feature: s for s in (TranscriptionRemote(), VisionRemote(), DocumentConversionRemote(), FacesRemote())}
# Claim refusals after which the item waits for the local step only (the account can never run it)
LOCAL_ONLY_REFUSALS = frozenset({remote_faces.REFUSED_MODELS, remote_faces.REFUSED_DEADLINE})


def strategy_for(feature: str) -> RemoteFeature:
    """The feature's strategy; a feature without one (an extension adapter's) runs the transcription path"""
    return REMOTE_FEATURES.get(feature) or REMOTE_FEATURES[pricing.TRANSCRIPTION]


# --- worker-remote ------------------------------------------------------------------------


def open_credentials(engine: Engine) -> Dict[str, str]:
    """The engine's credentials, opened with this process's private keys (worker-remote only)"""
    from shared.engines.sealing import open_sealed

    if not engine.credentials_sealed:
        raise EngineError(ErrorCode.AUTH, f"engine {engine.slug} has no credentials")
    try:
        credentials = open_sealed(engine.credentials_sealed, get_settings().engine_private_keys(), engine.id,
                                  engine.credentials_key_id or "")
    except Exception as e:  # SealingError, unreadable key file: never the key itself
        raise EngineError(ErrorCode.AUTH, f"credentials of {engine.slug} cannot be opened: {type(e).__name__}: {e}")
    for value in credentials.values():
        register_secret(str(value))
    return credentials


def snapshot(engine: Engine) -> Dict[str, Any]:
    return {"id": engine.id, "slug": engine.slug, "config": dict(engine.config or {}),
            "deployments": dict(engine.deployments or {})}


def default_adapter_factory(engine: Engine, credentials: Dict[str, str]):
    from shared.engine_control.registry import remote_adapter
    try:
        return remote_adapter(engine.adapter_type, snapshot(engine), credentials)
    except ValueError as exc:
        raise EngineError(ErrorCode.INTERNAL,str(exc)) from None


# Replaced in tests (a ModalAdapter over a fake `modal` module)
adapter_factory: Callable = default_adapter_factory

_uploads: Optional[threading.BoundedSemaphore] = None
_uploads_lock = threading.Lock()


def _upload_slot() -> threading.BoundedSemaphore:
    global _uploads
    with _uploads_lock:
        if _uploads is None:
            _uploads = threading.BoundedSemaphore(max(1, get_settings().remote_max_concurrent_uploads))
    return _uploads


def claim_check(feature: str, now: datetime) -> Callable:
    """CHECK 2, run by ledger.claim_remote under the engine's row lock"""
    def check(db, usage: EngineUsage, engine: Engine) -> Optional[str]:
        if engine.status != "active":
            return "ENGINE_PAUSED"
        if engine.health in BAD_HEALTH and (engine.health_until is None or engine.health_until > now):
            return "ENGINE_UNHEALTHY"
        if feature_health.problem(db, engine.id, feature, now):
            return "ENGINE_UNHEALTHY"  # this feature's app on the account, not the account
        if feature == pricing.DOCUMENT_CONVERSION:
            d = ledger.dispatch_of(db, usage)
            if d is None or remote_docling.refusal(d.payload, d.media_bytes):
                return remote_docling.REFUSED_LOCAL_ONLY  # image assets, a page retry: the local worker's
            if remote_docling.version_problem(engine):
                return remote_docling.REFUSED_VERSION
        binding = bindings(engine.config or {}).get(feature)
        if binding is None or engine_deploy_state(engine, feature, binding) != "deployed":
            return "NEEDS_REDEPLOY"
        if feature == pricing.FACES:
            # After the deploy check: only a current deploy's models say a run is the local step's
            refused = remote_faces.refusal(db, ledger.dispatch_of(db, usage), engine, now)
            if refused:
                return refused  # other models than the account's, or no room for a cold start: the local step's
        if engine.limit_usd is None:
            return "NO_BUDGET"
        room = budget.headroom(db, engine, usage.period_start)  # this reservation included
        if room is None or room < 0:
            return "BUDGET"
        return None
    return check


def _resolve_media(job: Job, source: str) -> Path:
    """The item's media on the shared temp volume, fetched back from MinIO if it is gone"""
    settings = get_settings()
    base = Path(settings.temp_storage_path).resolve()
    allowed = [base / "audio" / job.id, base / "uploads" / job.id]
    path = Path(source).resolve() if source else None
    if path is None or not any(path.is_relative_to(d) for d in allowed):
        raise EngineError(ErrorCode.INPUT_REJECTED, "the item's media is not in its job directory")
    if path.exists():
        return path
    if not job.minio_upload_path:
        raise EngineError(ErrorCode.INTERNAL, "the media is gone from the temp volume and not in MinIO")
    from shared.minio_client import get_minio_client

    minio = get_minio_client()
    bucket = minio.bucket_audio if job.minio_upload_path.startswith("audio/") else minio.bucket_uploads
    path.parent.mkdir(parents=True, exist_ok=True)
    minio.download_file(bucket, job.minio_upload_path, file_path=str(path))
    return path


def _mark_engine(session_factory, engine_id: str, code: Optional[str], detail: str, now: datetime,
                 period_end: Optional[datetime] = None, feature: Optional[str] = None) -> None:
    """
    The engine's health after an attempt (spec 0003, Appendix J); success clears the
    failure count. AUTH and QUOTA_EXHAUSTED are the account's; anything else of a
    feature with its own health (vision) is counted and blocked on that feature only
    (shared.engines.feature_health), never on the account transcription relies on.
    """
    def work(db):
        engine = db.query(Engine).filter(Engine.id == engine_id).with_for_update().one()
        if feature_health.has_own_health(feature) and code not in (ErrorCode.AUTH, ErrorCode.QUOTA_EXHAUSTED):
            _mark_feature(db, engine_id, feature, code, detail, now)
            return
        if code is None:
            engine.consecutive_failures = 0
            if engine.health in ("unknown", "degraded") or (engine.health_until and engine.health_until <= now):
                engine.health, engine.health_reason, engine.health_until = "healthy", None, None
            return
        reason = redact(f"{code}: {detail}")[:1000]
        if code == ErrorCode.AUTH:
            engine.health, engine.health_reason, engine.health_until = "unhealthy", reason, None
        elif code == ErrorCode.QUOTA_EXHAUSTED:
            engine.health, engine.health_reason, engine.health_until = "exhausted", reason, period_end
        elif code in (ErrorCode.NOT_DEPLOYED, ErrorCode.COLD_START_FAILED):
            engine.health, engine.health_reason = "unhealthy", reason
            engine.health_until = now + timedelta(minutes=UNHEALTHY_MINUTES)
        elif code in ErrorCode.COUNTED:
            engine.consecutive_failures = (engine.consecutive_failures or 0) + 1
            if engine.consecutive_failures >= UNHEALTHY_AFTER_FAILURES:
                engine.health, engine.health_reason = "unhealthy", reason
                engine.health_until = now + timedelta(minutes=UNHEALTHY_MINUTES)
    try:
        ledger.run_txn(session_factory, work)
    except Exception as e:
        logger.warning(f"[ENGINES] Could not record the health of engine {engine_id}: {e}")


def _mark_feature(db, engine_id: str, feature: str, code: Optional[str], detail: str, now: datetime) -> None:
    """The same rules as the account's, on the feature's own row (run under the engine's row lock)"""
    state = feature_health.state_for_update(db, engine_id, feature, now)
    if code is None:
        state.consecutive_failures = 0
        if state.unhealthy_until is not None and state.unhealthy_until <= now:
            state.unhealthy_until, state.unhealthy_reason = None, None
        return
    reason = redact(f"{code}: {detail}")[:1000]
    if code in (ErrorCode.NOT_DEPLOYED, ErrorCode.COLD_START_FAILED):
        state.unhealthy_until, state.unhealthy_reason = now + timedelta(minutes=UNHEALTHY_MINUTES), reason
    elif code in ErrorCode.COUNTED:
        state.consecutive_failures = (state.consecutive_failures or 0) + 1
        if state.consecutive_failures >= UNHEALTHY_AFTER_FAILURES:
            state.unhealthy_until, state.unhealthy_reason = now + timedelta(minutes=UNHEALTHY_MINUTES), reason


def _period_end(engine: Engine, now: datetime) -> datetime:
    return budget.period_end(engine, now)


def _set_processing(session_factory, redis_client, job_id: str) -> None:
    def work(db):
        job = db.query(Job).filter(Job.id == job_id).with_for_update().first()
        if job is not None and job.status in (JobStatus.PENDING, JobStatus.PROCESSING):
            job.status = JobStatus.PROCESSING
            job.started_at = job.started_at or datetime.utcnow()
            try:
                redis_client.set_job_status(job_id=job_id, job_type="main", status="processing", progress=10,
                                            started_at=job.started_at)
            except Exception as exc:
                logger.warning(f"[MAIN JOB {job_id}] Could not mirror processing: {exc}")
    ledger.run_txn(session_factory, work)


def _job_open(session_factory, job_id: str) -> bool:
    def work(db):
        job = db.get(Job, job_id)
        return job is not None and job.status in (JobStatus.PENDING, JobStatus.PROCESSING)
    return ledger.run_txn(session_factory, work)


def _live_captions(redis_client, job_id: str) -> Callable[[list], None]:
    """
    Live captions of a remote attempt (spec 0003, slice 7): segments the container
    pushed to its Queue partition, drained by the adapter between waits, go to the
    same Redis list the local path writes (job:{id}:transcript:partial), so
    GET /jobs/{id}/transcript/partial and the job page work the same for both.
    """
    def on_segments(segments: list) -> None:
        redis_client.append_partial_transcript(job_id, segments)
    return on_segments


def _drop_live_text(redis_client, job_id: str) -> None:
    try:
        redis_client.delete_partial_transcript(job_id)
    except Exception:
        pass


def _progress(redis_client, job_id: str, expected_seconds: float) -> Callable[[float], None]:
    """Estimated progress while the remote call runs (the live text comes separately, _live_captions)"""
    def on_progress(elapsed: float) -> None:
        share = min(elapsed / max(expected_seconds, 1.0), 0.95)
        try:
            redis_client.update_job_progress(job_id, 30 + int(40 * share))
        except Exception:
            pass
    return on_progress


def run(usage_id: int, *, session_factory=None, celery=None, redis_client=None, es_client=None,
        finish: Optional[Callable] = None, now: Optional[Callable[[], datetime]] = None) -> str:
    """Execute (or take over) one remote attempt; returns what happened, for the task result and tests"""
    clock = now or datetime.utcnow
    holder = f"{ledger.holder_id()}:{threading.get_ident()}"
    if redis_client is None:
        from shared.redis_client import get_redis_client
        redis_client = get_redis_client()

    def read():
        db = _session(session_factory)
        try:
            usage = db.get(EngineUsage, usage_id)
            if usage is None:
                return None, None, None
            engine = db.get(Engine, usage.engine_id)
            d = ledger.dispatch_of(db, usage)
            for row in (usage, engine, d):
                if row is not None:
                    db.expunge(row)
            return usage, engine, d
        finally:
            db.close()

    usage, engine, d = read()
    if usage is None or usage.status in ("settled", "released"):
        return "skipped"
    if engine is not None and engine.adapter_type == "colab":
        # A colab item is run by its engine's session manager, in a block (spec 0026): a
        # message here is the sweeper's, for a reservation nobody claimed or a holder gone silent
        from workers.engines import colab_session
        return colab_session.on_execute_message(usage, engine, session_factory=session_factory, celery=celery,
                                                redis_client=redis_client, clock=clock)
    feature = usage.feature
    mode = "spawn"
    if usage.status == "reserved":
        attempt_key = str(uuid4())
        outcome, reason, change = ledger.claim_remote(usage_id, holder, attempt_key, claim_check(feature, clock()),
                                                     session_factory=session_factory, now=clock(),
                                                     local_only=LOCAL_ONLY_REFUSALS)
        if outcome != ledger.CLAIMED:
            ledger.apply_job_change(redis_client, change)
            if outcome != ledger.LOST and celery is not None:
                dispatch.kick(celery, redis_client)
            if reason:
                logger.info(f"[ENGINES] Usage {usage_id} refused at claim on {engine.slug}: {reason}; requeued")
            return outcome if not reason else f"refused:{reason}"
    else:
        age = (clock() - usage.heartbeat_at).total_seconds() if usage.heartbeat_at else None
        if age is not None and age < LIVE_HOLDER_SECONDS:
            return "busy"  # another worker-remote thread is on it
        if not ledger.take_over(usage_id, holder, usage.heartbeat_at, session_factory=session_factory, now=clock()):
            return "busy"
        mode = "resume" if usage.status == "running" and usage.provider_call_id else "respawn"
        logger.warning(f"[ENGINES] Usage {usage_id}: taking over a {usage.status} attempt ({mode})")
    usage, engine, d = read()
    return _execute(usage, engine, d, holder, mode, session_factory=session_factory, celery=celery,
                    redis_client=redis_client, es_client=es_client, finish=finish, clock=clock)


def _execute(usage: EngineUsage, engine: Engine, d: Optional[JobDispatch], holder: str, mode: str, *,
             session_factory, celery, redis_client, es_client, finish, clock) -> str:
    usage_id, job_id, feature = usage.id, usage.job_id, usage.feature
    strategy = strategy_for(feature)  # the input and the job; the money is the same for every feature
    released = False  # settled for good here: an input the strategy releases goes
    binding = bindings(engine.config or {}).get(feature)
    rate = Decimal(str(usage.rate_usd_per_s or 0))
    if rate <= 0 and binding is not None:
        rate = pricing.rate_usd_per_s(engine.config or {}, binding, feature)
    spawned_at: Optional[datetime] = usage.spawned_at
    started = time.monotonic()
    change = result = attempt = error = None
    try:
        if d is None or not d.payload:
            raise EngineError(ErrorCode.INTERNAL, "the backlog row of this attempt is gone")
        attempt = Attempt(usage=usage, engine=engine, item=d, holder=holder, rate=rate,
                          session_factory=session_factory, redis_client=redis_client, es_client=es_client,
                          finish=finish, celery=celery)
        adapter = for_feature(adapter_factory(engine, open_credentials(engine)), feature)

        def record(call_id: str, at: datetime, deadline_at: datetime) -> None:
            nonlocal spawned_at
            spawned_at = at
            strategy.after_spawn(attempt)
            if not ledger.record_call(usage_id, holder, call_id, at, deadline_at, session_factory=session_factory):
                logger.warning(f"[ENGINES] Usage {usage_id}: call {call_id} recorded after the row was given up")

        ctx = ExecutionContext(
            usage_id=usage_id, attempt_key=usage.attempt_key, record_call_id=record,
            heartbeat=lambda: ledger.heartbeat(usage_id, holder, session_factory=session_factory),
            deadline_at=usage.deadline_at,
        )
        strategy.begin(attempt, ctx)

        job_row = ledger.run_txn(session_factory, lambda db: _detached(db, Job, job_id))
        if job_row is None:
            raise EngineError(ErrorCode.INTERNAL, "the job is gone")
        strategy.with_job(attempt, ctx, job_row)
        file_path = strategy.resolve_input(attempt, job_row)
        strategy.mark_processing(attempt)

        if mode == "respawn":
            entry = adapter.lookup_attempt(usage.attempt_key) or {}
            if entry.get("call_id"):
                mode = "resume"
                spawned_at = datetime.utcfromtimestamp(float(entry.get("started_unix") or time.time()))
                ctx.deadline_at = spawned_at + timedelta(seconds=strategy.deadline_seconds(attempt))
                record(entry["call_id"], spawned_at, ctx.deadline_at)
                usage.provider_call_id = entry["call_id"]
        if mode == "resume":
            strategy.after_spawn(attempt)
            result = adapter.resume(usage.provider_call_id, ctx, spawned_at or clock())
        else:
            strategy.before_spawn(attempt)
            # The deadline is the reservation (pricing.hold_usd: the configured cold start included)
            result = adapter.execute(media=strategy.media(attempt, file_path), suffix=file_path.suffix.lower(),
                                     options=strategy.options(attempt), ctx=ctx,
                                     budget_seconds=strategy.deadline_seconds(attempt), spawn_guard=_upload_slot,
                                     at_spawn=lambda: strategy.spawn_budget(attempt),
                                     **strategy.spawn_extra(attempt))

        actual, shared = _charge(usage, result.usage, spawned_at, rate, session_factory)
        basis = {"cost_basis": "shared"} if shared else {}
        if not _job_open(session_factory, job_id):
            logger.warning(f"[MAIN JOB {job_id}] The job is no longer open; the remote result is discarded")
            ledger.settle_failed(usage_id, holder, error_code="CANCELLED", detail="job no longer open", counts=False,
                                 terminal=True, outcome="cancelled", session_factory=session_factory,
                                 actual_usd=actual, container_id=result.usage.container_id,
                                 measured_seconds=result.usage.measured_seconds, **basis)
            released = True
            return "cancelled"

        item_error = strategy.finish(attempt, file_path, result)
        released = True
        if item_error is not None:
            return _settle_item_error(usage_id, engine, holder, item_error, actual, result.usage, strategy,
                                      session_factory, clock, redis_client=redis_client, **basis)
        if strategy.check_divergence:
            _check_divergence(usage_id, result.usage)
        settled = ledger.settle_succeeded(
            usage_id, holder, measured_seconds=round(result.usage.measured_seconds, 3), session_factory=session_factory,
            actual_usd=actual, reported_seconds=round(result.usage.reported_seconds or 0, 3),
            cost_basis="shared" if shared else (
                "measured" if result.usage.measured_seconds >= (result.usage.reported_seconds or 0) else "reported"),
            container_id=result.usage.container_id, cold_start_seconds=result.usage.cold_start_seconds,
            exec_started_at=result.usage.exec_started_at, exec_ended_at=result.usage.exec_ended_at,
            units=result.usage.units,
        )
        if not settled:
            logger.warning(f"[ENGINES] Usage {usage_id} was given up while running; its output is persisted anyway")
        _mark_engine(session_factory, engine.id, None, "", clock(), feature=feature)
        logger.info(f"[ENGINES] Usage {usage_id} on {engine.slug}: succeeded, US$ {actual} "
                    f"(reported {result.usage.reported_seconds:.1f}s, measured {result.usage.measured_seconds:.1f}s)")
        return "succeeded"
    except remote_faces.RunClosed as closed:
        # A faces run ended with a report other than completed (partial, failed, cancelled),
        # before the spawn (an image it can never analyse) or after the call: the item is
        # done, never requeued; what ran is charged, and the call itself worked
        values: Dict[str, Any] = {"actual_usd": Decimal("0")}
        if result is not None:
            values = dict(actual_usd=pricing.settle_usd(result.usage.reported_seconds, result.usage.measured_seconds,
                                                        rate),
                          measured_seconds=round(result.usage.measured_seconds, 3),
                          reported_seconds=round(result.usage.reported_seconds or 0, 3),
                          container_id=result.usage.container_id, cold_start_seconds=result.usage.cold_start_seconds,
                          exec_started_at=result.usage.exec_started_at, exec_ended_at=result.usage.exec_ended_at,
                          units=result.usage.units)
        ledger.settle_closed(usage_id, holder, outcome=closed.outcome, counts=closed.counts,
                             session_factory=session_factory, error_code=closed.code, error_detail=str(closed),
                             output_persisted_at=closed.completed_at, **values)
        released = True
        if result is not None:
            _mark_engine(session_factory, engine.id, None, "", clock(), feature=feature)
        logger.info(f"[ENGINES] Usage {usage_id} on {engine.slug}: {closed}, US$ {values['actual_usd']}")
        return f"closed:{closed.code}"
    except (remote_docling.Superseded, remote_faces.GaveWay) as gave_way:
        # A page retry replaced this attempt, or another holder has the faces run (before
        # the spawn, or while the call ran): nothing was published; what ran is still charged
        if result is None and usage.provider_call_id:
            try:  # a taken-over call of the replaced attempt may still be running
                adapter.cancel(usage.provider_call_id, usage.attempt_key)
            except Exception as e:  # noqa: BLE001 - its deadline stops it anyway
                logger.warning(f"[ENGINES] Usage {usage_id}: could not cancel the superseded call: {e}")
        if result is not None:  # the call finished: what it reported, as every settle
            measured, reported = result.usage.measured_seconds, result.usage.reported_seconds
        else:  # before the spawn (nothing), or a resumed call cancelled above (until now)
            measured, reported = (clock() - spawned_at).total_seconds() if spawned_at else 0.0, None
        actual = pricing.settle_usd(reported, measured, rate) if (spawned_at or result is not None) else Decimal("0")
        ledger.settle_superseded(usage_id, holder, session_factory=session_factory, actual_usd=actual,
                                 measured_seconds=round(measured, 3),
                                 reported_seconds=round(reported or 0, 3),
                                 container_id=result.usage.container_id if result is not None else None)
        released = True
        logger.info(f"[ENGINES] Usage {usage_id} on {engine.slug}: superseded "
                    f"({type(gave_way).__name__}: {gave_way}), US$ {actual}")
        return "superseded"
    except Exception as exc:
        error = exc if isinstance(exc, EngineError) else EngineError(ErrorCode.INTERNAL, f"{type(exc).__name__}: {exc}")
        if not isinstance(exc, EngineError):
            logger.error(f"[ENGINES] Usage {usage_id} failed: {redact(str(exc))}", exc_info=True)
        change = _fail(usage, engine, holder, error, spawned_at, rate, started, session_factory, clock)
        return f"failed:{error.code}"
    finally:
        try:
            if attempt is not None:
                try:
                    strategy.end(attempt)
                except Exception as e:  # noqa: BLE001 - never in the way of the settle's mirror
                    logger.warning(f"[ENGINES] Usage {usage_id}: attempt cleanup failed: {type(e).__name__}")
            if strategy.releases_input and (released or (change is not None and change.status == "failed")):
                strategy.release(job_id)
            ledger.apply_job_change(redis_client, change)
            budget_watch.check(engine.id, session_factory=session_factory, now=clock())  # soft/hard alerts, exhausted
            if celery is not None:
                dispatch.kick(celery, redis_client)
        finally:  # last: the item is free, and whoever takes it next writes the job's state too
            if error is not None:
                error.finish_at_provider()


def _settle_item_error(usage_id: int, engine: Engine, holder: str, item_error, actual: Decimal, usage,
                       strategy: RemoteFeature, session_factory, clock, redis_client=None, **basis) -> str:
    """
    The call worked but the container reported the item itself with an error code
    (a vision image with a Florence code; strategy.finish already failed the job with
    it, as the local worker does; a document page docling could not convert).
    strategy.item_error_policy decides: by default terminal for the item, not
    counted; a page docling failed on goes back to the local step, counted. Charged
    what ran either way, and not the engine's fault.
    """
    code, message = item_error
    policy = strategy.item_error_policy(code)
    _, change = ledger.settle_failed(usage_id, holder, error_code=code[:32], detail=message, counts=policy.counts,
                                     terminal=policy.terminal, exclude_minutes=policy.exclude_minutes,
                                     remote_allowed=policy.remote_allowed,
                                     session_factory=session_factory, actual_usd=actual,
                                     measured_seconds=round(usage.measured_seconds, 3),
                                     reported_seconds=round(usage.reported_seconds or 0, 3),
                                     container_id=usage.container_id, cold_start_seconds=usage.cold_start_seconds,
                                     units=usage.units, **basis)
    if not strategy.mirrors_item_error:
        # A page: the ledger failed it (MySQL, parent recount); its Redis status follows
        ledger.apply_job_change(redis_client, change)
    # Vision: the job's typed failure (code, HTTP status, bare message) is already in Redis:
    # the ledger's change ("CODE: message", no code) is not mirrored over it. An error that
    # may be the container's (strategy.blames_engine) never clears the engine's failure count
    if not strategy.blames_engine(code):
        _mark_engine(session_factory, engine.id, None, "", clock(), feature=strategy.feature)
    logger.info(f"[ENGINES] Usage {usage_id} on {engine.slug}: the item failed with {code}, US$ {actual}"
                + ("" if policy.terminal else " (back in the backlog)"))
    return f"failed:{code}"


_settle_image_error = _settle_item_error  # the name the vision slices used


def _charge(usage: EngineUsage, used, spawned_at: Optional[datetime], rate: Decimal,
            session_factory) -> Tuple[Decimal, bool]:
    """
    What a finished call costs, and whether it was split by container (spec 0025 CA15).

    Today's rule, max(reported, measured) x rate, unless the item is flex with service
    tiers on and the ledger already holds the previous item of the same container: then
    only the interval the container worked for this item (pricing.shared_seconds), as the
    items ahead in a burst already pay for the time this one waited behind them. The flag
    is checked here too: a flex row left from a period with tiers on is charged as today
    once they are off. A failed lookup never blocks the settle: it charges as measured.
    """
    measured = pricing.settle_usd(used.reported_seconds, used.measured_seconds, rate)
    if (service_tiers.of(getattr(usage, "service_tier", None)) != service_tiers.FLEX or not service_tiers.enabled()
            or spawned_at is None or used.exec_ended_at is None):
        return measured, False
    try:
        previous = ledger.previous_exec_end(usage.id, used.container_id, used.exec_started_at,
                                            session_factory=session_factory)
    except Exception as e:  # noqa: BLE001 - the money of a finished call must still settle
        logger.warning(f"[ENGINES] Usage {usage.id}: previous item of the container unreadable, "
                       f"charged as measured: {type(e).__name__}")
        return measured, False
    if previous is None:
        return measured, False
    seconds = pricing.shared_seconds(used.reported_seconds, used.measured_seconds, spawned_at,
                                     used.exec_ended_at, previous)
    return pricing.seconds_usd(seconds, rate), True


def _detached(db, model, key):
    row = db.get(model, key)
    if row is not None:
        db.expunge(row)
    return row


def _finish(job_id, result, **kwargs) -> None:
    from workers.engines.pipeline import finish_transcription
    finish_transcription(job_id, result, **kwargs)


def _check_divergence(usage_id: int, usage) -> None:
    """With E = 1 the executor's clock and the container's should roughly agree (spec 0003, 4.7)"""
    if usage.reported_seconds and usage.reported_seconds > 0:
        ratio = usage.measured_seconds / usage.reported_seconds
        if abs(ratio - 1) > 0.3:
            alerts.alert(alerts.COST_DIVERGENCE, None,
                         f"usage {usage_id}: measured {usage.measured_seconds:.1f}s vs reported "
                         f"{usage.reported_seconds:.1f}s (x{ratio:.2f}); billed the larger",
                         {"usage_id": usage_id, "ratio": round(ratio, 3)})


def bare_detail(code: str, detail: str) -> str:
    """
    The detail without its own code in front: the ledger and the engine's health
    reason write "CODE: detail" themselves, and a provider error often already starts
    with the code (InputRejected -> "INPUT_REJECTED: ..."), which read
    "INPUT_REJECTED: INPUT_REJECTED: ..." in the job's error
    """
    prefix = f"{code}:"
    detail = (detail or "").strip()
    while detail.startswith(prefix):
        detail = detail[len(prefix):].strip()
    return detail


def _fail(usage: EngineUsage, engine: Engine, holder: str, error: EngineError, spawned_at: Optional[datetime],
          rate: Decimal, started: float, session_factory, clock):
    counts, terminal, exclude = ERROR_POLICY.get(error.code, ERROR_POLICY[ErrorCode.INTERNAL])
    detail = bare_detail(error.code, error.detail)
    now = clock()
    measured = error.usage.measured_seconds or ((now - spawned_at).total_seconds() if spawned_at else 0.0)
    actual = pricing.settle_usd(error.usage.reported_seconds, measured, rate) if spawned_at else Decimal("0")
    if error.code == ErrorCode.LOST:
        outcome, change = ledger.settle_remote_lost(usage.id, session_factory=session_factory, now=now,
                                                    error_code="OUTPUT_EXPIRED")
        logger.warning(f"[ENGINES] Usage {usage.id}: the call's output expired at the provider -> {outcome}")
        return change
    error.settled, change = ledger.settle_failed(
        usage.id, holder, error_code=error.code, detail=detail, counts=counts, terminal=terminal,
        exclude_minutes=exclude, session_factory=session_factory, now=now, actual_usd=actual,
        measured_seconds=round(measured, 3), container_id=error.usage.container_id)
    _mark_engine(session_factory, engine.id, error.code, detail, now, period_end=_period_end(engine, now),
                 feature=usage.feature)
    if error.code == ErrorCode.QUOTA_EXHAUSTED:
        budget_watch.quota_exhausted(engine.id, redact(detail), session_factory=session_factory, now=now)
    logger.warning(f"[ENGINES] Usage {usage.id} on {engine.slug}: {error.code} ({redact(detail)[:200]}); "
                   f"charged US$ {actual}, " + ("job failed" if terminal else "item back in the backlog"))
    return change
