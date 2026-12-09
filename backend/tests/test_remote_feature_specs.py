"""
Per-feature specs (pricing.FEATURE_SPECS) and remote strategies (remote.REMOTE_FEATURES).

Generalising the vision special cases must not move a cent or a fingerprint: the
Whisper and ingestify-vision deploy fingerprints, decorators, rates and holds below
were captured on the tree before the refactor (API 1.18.0, a273435) and are pinned
byte for byte. A change here puts every Modal account in needs_redeploy.
"""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from shared.config import Settings
from shared.engines import capacity, pricing
from shared.engines.capacity import Binding, CapacityError
from workers.engines import remote, remote_vision
from workers.engines.modal_apps.fingerprint import deploy_spec

T4 = Binding(gpu_type="T4", workers=1)
L4 = Binding(gpu_type="L4", workers=2, executions_per_worker=1, cpu=3)

CTL = {"control_fingerprint_version": 2, "control_memory_mb": 9000, "cold_start_seconds": 5,
       "max_media_seconds": 7200}
VISION_MEM = {"feature_settings": {"vision": {"memory_mb": 6144, "image_seconds": 2, "max_images": 20,
                                              "cold_start_seconds": 60}},
              "margin": 0.3, "prices": {"gpu_usd_per_s": 0.0002}}
LEARNED = SimpleNamespace(learned=True, usd_per_s_q95=0.00009, s_p20=20, cold_s_p80=8)
WORST = SimpleNamespace(learned=False, s_p20=12, cold_s_p80=40)

# (feature, config, binding) -> (fingerprint, decorator, rate, holds), captured before the refactor
GOLDEN = [
    ("transcription", {}, T4, "990c411708b7f3a04b87fd13e97a832af536236bac78ff5ec340315caacbe30f",
     {"cpu": 2.0, "gpu": "T4", "max_containers": 1, "max_inputs": 1, "memory_mib": 6452, "min_containers": 0,
      "scaledown_window": 60, "timeout": 5100}, "0.0002041860", ["0.025728", "0.064800", "0.025728"]),
    ("transcription", CTL, T4, "408c96e2dc9c3c6ae5aea33808406c39a8a12b06ca3fff3b0ab8850ddc814b74",
     {"cpu": 2.0, "gpu": "T4", "max_containers": 1, "max_inputs": 1, "memory_mib": 9000, "min_containers": 0,
      "scaledown_window": 60, "timeout": 2700}, "0.0002097118", ["0.020133", "0.064800", "0.026424"]),
    ("transcription", {}, L4, "9dc0b926af5238c6da599087ad2a0c196ed17b10c7cef1293278d1c69b033c8f",
     None, None, ["0.034687", "0.064800", "0.034687"]),
    ("vision", {}, T4, "12763ccaa7b2983a35ad623c73cd120c093350c70b07658e824cc1f527cfc728",
     {"cpu": 2.0, "gpu": "T4", "max_containers": 1, "max_inputs": 1, "memory_mib": 4096, "min_containers": 0,
      "scaledown_window": 60, "timeout": 600}, "0.0001990800", ["0.015290", "0.017201"]),
    ("vision", VISION_MEM, L4, "fefd93906ac590c4a747708fa3226af06992a09b076a68e13cdba3139bbbce37",
     {"cpu": 3.0, "gpu": "L4", "max_containers": 2, "max_inputs": 1, "memory_mib": 6144, "min_containers": 0,
      "scaledown_window": 60, "timeout": 900}, "0.0002526200", ["0.025288", "0.026601"]),
    ("vision", VISION_MEM, T4, "a89817fc3b60cca422beaaa78cfa0c33652333de3ecca611b7d3308f2897ad8d",
     None, None, ["0.023976", "0.025222"]),
]


@pytest.mark.parametrize("feature,config,binding,fp,decorator,rate,holds", GOLDEN)
def test_whisper_and_vision_fingerprints_and_holds_are_unchanged(feature, config, binding, fp, decorator, rate,
                                                                 holds):
    spec = deploy_spec(feature, config, binding)
    assert spec["fingerprint"] == fp
    if decorator is not None:
        assert spec["decorator"] == decorator
        assert str(pricing.rate_usd_per_s(config, binding, feature)) == rate
    if feature == "transcription":
        got = [str(pricing.hold_usd(config, binding, 600.0, s)) for s in (None, LEARNED, WORST)]
    else:
        got = [str(pricing.hold_usd(config, binding, n, feature=feature)) for n in (1, 3)]
    assert got == holds


def test_vision_spec_keeps_the_legacy_names_and_values():
    spec = pricing.FEATURE_SPECS["vision"]
    # docling-remote D3 adds document_conversion; the two older units are unchanged
    assert {k: pricing.UNITS[k] for k in ("transcription", "vision")} == {"transcription": "media_seconds",
                                                                          "vision": "images"}
    assert spec.sectioned and not spec.cpu_only and spec.min_memory_gib == pricing.VISION_MIN_MEMORY_GIB == 4.0
    assert pricing.VISION_KEYS is spec.keys
    assert (spec.default_unit_seconds, spec.default_max_unit_seconds, spec.default_max_units,
            spec.default_cold_start_seconds) == (4.0, 30.0, 10, 45.0)
    assert pricing.vision_hold_usd is pricing.units_hold_usd
    assert not pricing.FEATURE_SPECS["transcription"].sectioned
    with pytest.raises(ValueError, match="needs the number of images"):
        pricing.hold_usd({}, T4, None, feature="vision")
    with pytest.raises(ValueError, match="11 images exceed max_images of the vision function"):
        pricing.hold_usd({}, T4, 11, feature="vision")
    with pytest.raises(ValueError, match="No remote pricing"):
        pricing.spec_for("live-transcription")  # document_conversion is priced since docling-remote D3
    # an extension adapter's feature keeps the engine-wide control keys
    assert pricing.control_config({}, "custom", 5000) == {"control_fingerprint_version": 2,
                                                          "control_memory_mb": 5000}


@pytest.fixture
def cpu_feature(monkeypatch):
    """A CPU-only feature (faces, later): the specs are what the mechanism reads"""
    spec = pricing.FeatureSpec(
        "faces", "images", keys={"memory_mb": (1024, 65536), "cold_start_seconds": (1, 600)},
        unit_seconds_key="image_seconds", max_unit_seconds_key="max_image_seconds", max_units_key="max_images",
        default_unit_seconds=1.0, default_max_unit_seconds=10.0, default_max_units=8,
        default_cold_start_seconds=20.0, min_memory_gib=2.0, cpu_only=True)
    monkeypatch.setitem(pricing.FEATURE_SPECS, "faces", spec)
    monkeypatch.setitem(pricing.UNITS, "faces", "images")
    return spec


def test_cpu_only_feature_binds_without_a_gpu(cpu_feature):
    cpu = Binding(workers=3, cpu=2)
    uses = capacity._validate_modal({"account_max_gpus": 1}, {"faces": cpu, "vision": T4}, None)
    assert [u.gpu for u in uses] == ["vision on T4"]  # no VRAM budget for the CPU binding; 3 workers hold no GPU
    with pytest.raises(CapacityError, match="runs on CPU only"):
        capacity._validate_modal({}, {"faces": Binding(gpu_type="T4", workers=1)}, None)
    price = pricing.prices({"prices": {"gpu_usd_per_s": 0.001}}, cpu, "faces")
    assert price["gpu_usd_per_s"] == "0" and price["gpu_type"] is None and price["memory_gib"] == 2.0
    rate = pricing.rate_usd_per_s({}, cpu, "faces")
    assert rate > 0 and rate == (Decimal(2) * pricing.MODAL_CPU_USD_PER_CORE_S
                                 + Decimal(2) * pricing.MODAL_MEM_USD_PER_GIB_S)
    assert pricing.modal_decorator({}, cpu, "faces")["gpu"] is None
    assert pricing.function_timeout({}, "faces") == 80 + pricing.TIMEOUT_SLACK_SECONDS
    assert pricing.hold_usd({}, cpu, 2, feature="faces") > 0
    pricing.validate_feature_settings({"feature_settings": {"faces": {"memory_mb": 2048}}})


def test_gpu_feature_without_gpu_type_is_still_refused():
    with pytest.raises(CapacityError, match="gpu_type must be one of"):
        capacity._validate_modal({}, {"vision": Binding(workers=1)}, None)
    with pytest.raises(CapacityError, match="account_max_gpus=1"):
        capacity._validate_modal({"account_max_gpus": 1}, {"vision": T4, "transcription": T4}, None)


def test_remote_strategies_per_feature():
    assert isinstance(remote.strategy_for("transcription"), remote.TranscriptionRemote)
    vision = remote.strategy_for("vision")
    assert isinstance(vision, remote.VisionRemote)
    assert vision.releases_input and not vision.check_divergence
    assert vision.blames_engine(remote_vision.INFERENCE_FAILED) and not vision.blames_engine("IMAGE_TOO_LARGE")
    transcription = remote.strategy_for("transcription")
    assert not transcription.releases_input and transcription.check_divergence
    # an extension adapter's feature runs the transcription path, as before
    assert remote.strategy_for("custom") is transcription


def test_remote_worker_defaults_fit_three_remote_features():
    # 32 since spec 0025 (F3): flex bursts add remote_queue_ahead items per account
    assert Settings.model_fields["remote_worker_concurrency"].default == 32
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    assert "${REMOTE_WORKER_CONCURRENCY:-32}" in compose and "${REMOTE_WORKER_MEM_LIMIT:-4g}" in compose
    assert "${REMOTE_WORKER_CONCURRENCY:-24}" not in compose
