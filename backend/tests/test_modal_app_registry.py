"""
Per-feature Modal apps, pricing and config (vision-remote, F1).

The Whisper app must be byte-for-byte what was deployed before the registry
existed: any change to its files, names or deploy spec changes the fingerprint
and puts every Modal account in needs_redeploy, which stops remote
transcription until each one is redeployed. The tests below pin its inputs, not
a content hash, so a deliberate edit to whisper_core still passes here.
"""

import hashlib
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from shared.engines import pricing
from shared.engines.capacity import Binding, CapacityError, validate_engine_config
from workers.engines import remote
from workers.engines.adapters.modal import ModalAdapter
from workers.engines.base import ExecutionContext
from workers.engines.modal_apps import apps, fingerprint, protocol
from workers.engines.modal_apps.files import BACKEND_DIR, LOCK_FILE, REQUIREMENTS_IN, SOURCE_FILES, WHISPERX_LOCK

L4 = Binding(gpu_type="L4", workers=1)
T4 = Binding(gpu_type="T4", workers=1)

WHISPER_SOURCES = [
    "workers/__init__.py",
    "workers/audio/__init__.py",
    "workers/audio/feature_extractor.py",
    "workers/engines/__init__.py",
    "workers/engines/whisper_core.py",
    "workers/engines/whisperx_core.py",
    "workers/engines/transcript_schema.py",
    "workers/engines/modal_apps/__init__.py",
    "workers/engines/modal_apps/files.py",
    "workers/engines/modal_apps/protocol.py",
    "workers/engines/modal_apps/runner.py",
    "workers/engines/modal_apps/image.py",
    "workers/engines/modal_apps/whisper_app.py",
]
WHISPER_REQUIREMENTS = [
    "workers/engines/modal_apps/requirements-whisper-modal.in",
    "workers/engines/modal_apps/requirements-whisper-modal.lock",
    "requirements-whisperx-cuda.lock",
]
WHISPER_MODEL = {"compute_type": "float16", "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                 "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"}
# The deploy spec of an L4 binding with an empty config, as deployed before F1
WHISPER_SPEC_EMPTY = {
    "app": "ingestify-whisper", "capabilities": ["faster-whisper"], "feature": "transcription",
    "decorator": {"cpu": 2.0, "gpu": "L4", "max_containers": 1, "max_inputs": 1, "memory_mib": 6452,
                  "min_containers": 0, "scaledown_window": 60, "timeout": 5100},
    "model": WHISPER_MODEL, "protocol": 4,
}


def _rel(paths):
    return [p.relative_to(BACKEND_DIR).as_posix() for p in paths]


def _fingerprint_before_f1(spec):
    """fingerprint.fingerprint() as it was before the registry, copied verbatim"""
    digest = hashlib.sha256()
    body = {k: v for k, v in spec.items() if k != "fingerprint"}
    if body.get('fingerprint_version') == 2:
        body['decorator'] = {k: v for k, v in body['decorator'].items()
                             if k not in ('max_containers', 'min_containers', 'scaledown_window', 'buffer_containers')}
    digest.update(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    for path in SOURCE_FILES + [REQUIREMENTS_IN, LOCK_FILE, WHISPERX_LOCK]:
        digest.update(path.relative_to(BACKEND_DIR).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() if path.exists() else b"<missing>")
        digest.update(b"\0")
    return digest.hexdigest()


# --- the Whisper app is unchanged ----------------------------------------------------------------


def test_whisper_ships_and_hashes_the_same_files_in_the_same_order():
    assert _rel(SOURCE_FILES) == WHISPER_SOURCES
    assert _rel(apps.WHISPER.fingerprint_files) == WHISPER_SOURCES + WHISPER_REQUIREMENTS
    # The registry is not shipped, so adding an app never changes the Whisper image
    assert "workers/engines/modal_apps/apps.py" not in WHISPER_SOURCES


def test_whisper_names_and_protocol_are_the_deployed_ones():
    app = apps.app_for("transcription")
    assert app is apps.WHISPER
    assert (app.app_name, app.cls_name, app.method, app.module) == (
        "ingestify-whisper", "WhisperRunner", "transcribe", "workers.engines.modal_apps.whisper_app")
    assert (app.state_dict, app.live_queue, app.meta_function, app.deployment_key) == (
        "ingestify-whisper-state", "ingestify-whisper-live", "meta", "deployment")
    assert app.protocol is protocol and protocol.PROTOCOL_VERSION == 4
    assert app.model == WHISPER_MODEL


@pytest.mark.parametrize("config, extra", [
    ({}, {}),
    ({"control_fingerprint_version": 2, "control_memory_mb": 8192},
     {"fingerprint_version": 2, "decorator": dict(WHISPER_SPEC_EMPTY["decorator"], memory_mib=8192)}),
    ({"whisperx_manifest": {"qualified": True, "models": {"asr": "x"}}},
     {"whisperx_manifest": {"qualified": True, "models": {"asr": "x"}},
      "capabilities": ["whisperx", "diarization", "transcript_schema_2"]}),
])
def test_whisper_deploy_spec_and_fingerprint_are_unchanged(config, extra):
    spec = fingerprint.deploy_spec("transcription", config, L4)
    assert {k: v for k, v in spec.items() if k != "fingerprint"} == {**WHISPER_SPEC_EMPTY, **extra}
    assert spec["fingerprint"] == _fingerprint_before_f1(spec)


def test_vision_settings_never_change_the_whisper_deploy():
    base = fingerprint.expected_fingerprint("transcription", {}, L4)
    vision = {"feature_settings": {"vision": {"cold_start_seconds": 60, "memory_mb": 8192, "scaledown_window": 5}}}
    assert fingerprint.expected_fingerprint("transcription", vision, L4) == base
    assert pricing.rate_usd_per_s(vision, L4) == pricing.rate_usd_per_s({}, L4)
    assert pricing.hold_usd(vision, L4, 1980) == pricing.hold_usd({}, L4, 1980)


# --- the registry --------------------------------------------------------------------------------


def test_a_feature_without_an_app_is_refused_everywhere():
    # document_conversion has its app since docling-remote D3; live-transcription never had one
    with pytest.raises(ValueError, match="No Modal app serves 'live-transcription'"):
        apps.app_for("live-transcription")
    with pytest.raises(ValueError, match="No Modal app"):
        fingerprint.deploy_spec("live-transcription", {}, T4)
    a = ModalAdapter({"slug": "modal_1"}, {"token_id": "t", "token_secret": "s"}, modal_module=object())
    assert a.for_feature("transcription") is a
    with pytest.raises(ValueError):
        a.for_feature("live-transcription")


class _Recorder:
    """A `modal` stand-in that records which names the adapter asks for"""

    def __init__(self):
        self.names = []
        self.requests = []
        recorder = self

        class Client:
            @staticmethod
            def from_credentials(token_id, token_secret):
                return "client"

        class _State(dict):
            def put(self, key, value, **kwargs):
                self[key] = value

        state = _State()

        class Dict:
            @staticmethod
            def from_name(name, **kwargs):
                recorder.names.append(("dict", name))
                return state

        class _Call:
            object_id = "fc-1"

            def get(self, timeout=None):
                return {"ok": True}

        class _Method:
            def spawn(self, request):
                recorder.requests.append(request)
                return _Call()

        class Cls:
            @staticmethod
            def from_name(app, name, **kwargs):
                recorder.names.append(("cls", app, name))
                return lambda: SimpleNamespace(describe=_Method())

        self.Client, self.Dict, self.Cls, self.state = Client, Dict, Cls, state


def _fake_vision_app():
    proto = SimpleNamespace(
        PROTOCOL_VERSION=1, ProtocolError=ValueError,
        build_request=lambda **kw: {"attempt_key": kw["attempt_key"], "media": kw["media"]},
        parse_response=lambda raw: ({"captions": ["a cat"]}, {
            "exec_started_unix": 1000.0, "exec_ended_unix": 1001.0, "exec_seconds": 1.0,
            "cold_start_seconds": 0.0, "container_id": "c1", "gpu": "T4"}),
        attempt_entry=lambda key: f"attempt:{key}", cancel_entry=lambda key: f"cancel:{key}",
    )
    return apps.ModalApp(feature="vision", app_name="ingestify-vision", cls_name="VisionRunner", method="describe",
                         module="x", protocol=proto, state_dict="ingestify-vision-state", live_queue=None,
                         model={"repo": "florence", "revision": "r", "compute_type": "float16"},
                         fingerprint_files=[REQUIREMENTS_IN], units=lambda result, reported: {"images": 1})


def test_an_adapter_view_talks_to_its_features_app_only(monkeypatch):
    monkeypatch.setitem(apps.APPS, "vision", _fake_vision_app())
    fake = _Recorder()
    whisper = ModalAdapter({"slug": "modal_1", "config": {}}, {"token_id": "t", "token_secret": "s"},
                           modal_module=fake, clock=lambda: 1000.0)
    vision = remote.for_feature(whisper, "vision")
    assert vision is not whisper and vision.app.app_name == "ingestify-vision" and whisper.app is apps.WHISPER

    ctx = ExecutionContext(usage_id=1, attempt_key="k1", record_call_id=lambda *a: None, heartbeat=lambda: True)
    result = vision.execute(media=b"png", suffix=".png", options={}, ctx=ctx, budget_seconds=77)
    assert fake.names == [("cls", "ingestify-vision", "VisionRunner")]
    assert fake.requests == [{"attempt_key": "k1", "media": b"png"}]
    assert result.output["captions"] == ["a cat"] and result.usage.units == {"images": 1}

    vision.cancel(None, "k1")
    assert fake.names[-1] == ("dict", "ingestify-vision-state") and fake.state["cancel:k1"] is True
    whisper.cancel(None, "k2")
    assert fake.names[-1] == ("dict", "ingestify-whisper-state")


def test_a_registered_app_hashes_only_its_own_files(monkeypatch):
    monkeypatch.setitem(apps.APPS, "vision", _fake_vision_app())
    spec = fingerprint.deploy_spec("vision", {}, T4)
    assert spec["app"] == "ingestify-vision" and spec["protocol"] == 1 and spec["capabilities"] == []
    assert spec["decorator"]["memory_mib"] == 4096 and spec["decorator"]["timeout"] == 600
    # The engine's WhisperX manifest belongs to transcription and never enters another app's spec
    other = fingerprint.deploy_spec("vision", {"whisperx_manifest": {"qualified": True}}, T4)
    assert "whisperx_manifest" not in other and other["fingerprint"] == spec["fingerprint"]
    assert spec["fingerprint"] != fingerprint.expected_fingerprint("transcription", {}, T4)


def test_a_provider_without_feature_views_is_used_as_is():
    plain = SimpleNamespace(cancel=lambda *a: None)
    assert remote.for_feature(plain, "vision") is plain


# --- pricing per unit ----------------------------------------------------------------------------


def test_vision_is_priced_per_image_with_its_own_cold_start_memory_and_timeout():
    rate = pricing.rate_usd_per_s({}, T4, "vision")
    assert Decimal("0.00019") < rate < Decimal("0.00021")  # about US$ 0.72/h (F0)
    # T4 + 2 cores + 4 GiB: the audio formula's 6.3 GiB floor does not apply
    assert pricing.memory_gib({}, T4, "vision") == 4.0
    assert rate < pricing.rate_usd_per_s({}, T4)
    assert pricing.function_timeout({}, "vision") == 30 * 10 + 300
    hold = pricing.hold_usd({}, T4, 1, feature="vision")
    assert hold == pricing.round_up(Decimal(str(4 + 15 + 45)) * rate * Decimal("1.2"))
    assert pricing.deadline_seconds(hold, rate) == pytest.approx(76.8, abs=0.01)
    assert pricing.hold_usd({}, T4, 10, feature="vision") == pricing.round_up(
        Decimal(str(40 + 15 + 45)) * rate * Decimal("1.2"))
    assert pricing.UNITS == {"transcription": "media_seconds", "vision": "images", "document_conversion": "pages",
                             "faces": "images"}


@pytest.mark.parametrize("images", [None, 0, -1, 1.5, True, 11])
def test_a_vision_hold_needs_a_whole_number_of_images_within_the_call_limit(images):
    with pytest.raises(ValueError):
        pricing.hold_usd({}, T4, images, feature="vision")


def test_vision_reads_its_section_and_the_engine_wide_keys_only():
    config = {"cold_start_seconds": 5, "max_media_seconds": 600, "margin": "0.5",
              "prices": {"gpu_usd_per_s": "0.0001"}, "scaledown_window": 30,
              "feature_settings": {"vision": {"image_seconds": 2, "max_images": 4, "max_image_seconds": 20,
                                              "memory_mb": 6144}}}
    settings = pricing.feature_config(config, "vision")
    assert "cold_start_seconds" not in settings and "max_media_seconds" not in settings  # transcription's keys
    assert pricing.cold_start_floor(config, "vision") == 45.0
    assert pricing.cold_start_floor(config) == 5.0
    assert pricing.function_timeout(config, "vision") == 4 * 20 + 300
    decorator = pricing.modal_decorator(config, T4, "vision")
    assert decorator["memory_mib"] == 6144 and decorator["scaledown_window"] == 30
    rate = pricing.rate_usd_per_s(config, T4, "vision")
    assert pricing.prices(config, T4, "vision")["gpu_usd_per_s"] == "0.0001"
    assert pricing.hold_usd(config, T4, 3, feature="vision") == pricing.round_up(
        Decimal(str(3 * 2 + 15 + 45)) * rate * Decimal("1.5"))
    with pytest.raises(ValueError, match="at least 4096 MiB"):
        pricing.memory_gib({"feature_settings": {"vision": {"memory_mb": 2048}}}, T4, "vision")
    with pytest.raises(ValueError, match="No remote pricing"):
        pricing.rate_usd_per_s({}, T4, "live-transcription")


def test_the_executor_reserves_in_the_items_unit():
    engine = SimpleNamespace(config={}, slug="modal_1", id="e1")
    item = SimpleNamespace(feature="vision", payload={"units": {"images": 2}}, media_seconds=None)
    assert remote.units_of(item) == 2
    assert remote.RemoteExecutor().estimate(engine, T4, item) == pricing.hold_usd({}, T4, 2, feature="vision")
    with pytest.raises(ValueError):
        remote.RemoteExecutor().estimate(engine, T4, SimpleNamespace(feature="vision", payload={}, media_seconds=None))
    audio = SimpleNamespace(feature="transcription", payload={}, media_seconds=Decimal("1980"))
    assert remote.units_of(audio) == 1980.0
    assert remote.RemoteExecutor().estimate(engine, L4, audio) == pricing.hold_usd({}, L4, 1980)


# --- engine config validation --------------------------------------------------------------------


@pytest.mark.parametrize("settings, message", [
    ([], "must be an object keyed by feature"),
    ({"transcription": {}}, "no section for 'transcription'"),
    ({"vision": 3}, "must be an object"),
    ({"vision": {"gpu": "T4"}}, "is not a setting"),
    ({"vision": {"cold_start_seconds": 0}}, "must be a number"),
    ({"vision": {"max_images": True}}, "must be a number"),
])
def test_malformed_feature_settings_are_refused(settings, message):
    config = {"features": {"transcription": L4.model_dump(exclude_none=True)}, "feature_settings": settings}
    with pytest.raises(CapacityError, match=message):
        validate_engine_config("modal", config)


def test_valid_feature_settings_pass_and_modal_runs_transcription_and_vision_only(monkeypatch):
    config = {"features": {"transcription": L4.model_dump(exclude_none=True)},
              "feature_settings": {"vision": {"cold_start_seconds": 45, "image_seconds": 4, "memory_mb": 4096}}}
    validate_engine_config("modal", config)
    # Vision on Modal is switched on by F3, which ships the ingestify-vision app, and
    # document_conversion by docling-remote D3 (ingestify-docling)
    validate_engine_config("modal", {"features": {"vision": T4.model_dump(exclude_none=True)}})
    validate_engine_config("modal", {"features": {"document_conversion": T4.model_dump(exclude_none=True)}})
    # What the Modal descriptor does not list stays refused
    from shared.engine_control import registry
    narrowed = dict(registry.descriptor("modal"), features=["transcription", "vision"])
    monkeypatch.setitem(registry._registry, ("modal", 1), (narrowed, registry._registry[("modal", 1)][1]))
    with pytest.raises(CapacityError, match="cannot run document_conversion"):
        validate_engine_config("modal", {"features": {"document_conversion": T4.model_dump(exclude_none=True)}})


# --- the Florence footprint (catalog) ------------------------------------------------------------


@pytest.mark.parametrize("model_id, footprint", [
    ("florence-community/Florence-2-base-ft", 1.8),
    ("microsoft/Florence-2-base", 1.8),
    ("florence-community/Florence-2-large-ft", 3.8),
    ("microsoft/Florence-2-large", 3.8),
])
def test_the_vision_profile_reserves_the_models_vram(monkeypatch, model_id, footprint):
    from shared.config import get_settings
    from shared.engine_control import catalog

    monkeypatch.setattr(get_settings(), "vision_model_id", model_id)
    profile = next(p for p in catalog.profiles() if p["id"] == "vision-local")
    assert profile["footprint_gb"] == footprint


def test_control_resource_keys_name_the_features_app_and_keep_whisper_otherwise(monkeypatch):
    from workers.engine_control.modal import ModalControlAdapter

    engine = SimpleNamespace(id="e1", config={"control_identity": "ws-1"})
    keys = ModalControlAdapter().resource_keys
    assert keys(engine, "transcription", {}) == ["modal:ws-1:main:ingestify-whisper"]
    assert keys(engine, "live-transcription", {}) == ["modal:ws-1:main:ingestify-whisper"]
    monkeypatch.setitem(apps.APPS, "vision", _fake_vision_app())
    assert keys(engine, "vision", {}) == ["modal:ws-1:main:ingestify-vision"]
