"""
What a remote attempt costs and how its function is sized (spec 0003, 4.6.6 and 4.7).

    rate   = P_gpu + cpu x P_cpu + memory_GiB x P_mem          (US$ per second of container)
    hold   = (D / speed + 15 + max(cold_s, configured cold)) x rate x (1 + margin)
             reserved at placement; with E = 1 it is also the attempt's ceiling:
             deadline_at = spawned_at + reserved / rate
    actual = max(reported_seconds, measured_seconds) x rate     (settle, E = 1)

The decorator values (cpu, memory, timeout, scaledown_window, max_containers)
live in the deployed Modal function, so they are part of the deploy fingerprint:
changing any of them needs a redeploy. Prices are the table in gpus.py
(`prices_as_of`, to verify - gate T5) unless the engine's config overrides them
(`prices: {gpu_usd_per_s, cpu_usd_per_core_s, mem_usd_per_gib_s}`).

The unit of work is per feature (vision-remote, F1): transcription reserves by
the media's duration in seconds, vision by the number of images in the call.
Transcription reads the engine's top-level config keys, exactly as before;
vision reads its own section, `config["feature_settings"]["vision"]`
(feature_config), so one account can serve both with different cold starts,
timeouts and memory:

    vision hold = (N x image_seconds x E + 15 + cold) x rate x (1 + margin)
    vision timeout = max_image_seconds x max_images + 300
    vision memory = memory_mb, at least VISION_MIN_MEMORY_GIB

Pure arithmetic on Decimal: no database, no provider, importable anywhere.
"""

import math
from decimal import ROUND_CEILING, Decimal
from typing import Dict, Optional

from shared.engines.gpus import MODAL_GPUS, PRICES_AS_OF

# Modal's CPU and memory prices (per physical core and per GiB, per second);
# together with cpu=2 and 6 GiB about US$ 0.144/h (spec 0003, Appendix G)
MODAL_CPU_USD_PER_CORE_S = Decimal("0.0000131")
MODAL_MEM_USD_PER_GIB_S = Decimal("0.00000222")

# Defaults of an engine's config (Appendix A); all overridable per engine
DEFAULT_MAX_MEDIA_SECONDS = 4 * 3600  # remote admission limit: longer items stay local
DEFAULT_SPEED = 10.0  # x real time per item, until measured (benchmark or 50 ledger rows)
DEFAULT_MIN_SPEED = 3.0  # worst case for the function timeout
DEFAULT_COLD_START_SECONDS = 30.0
DEFAULT_SCALEDOWN_WINDOW = 60
DEFAULT_MARGIN = Decimal("0.2")
FIXED_OVERHEAD_SECONDS = 15  # upload, model warm path, result download
TIMEOUT_SLACK_SECONDS = 300
MICRO = Decimal("0.000001")

TRANSCRIPTION = "transcription"
VISION = "vision"
# What one remote attempt of a feature is measured in
UNITS = {TRANSCRIPTION: "media_seconds", VISION: "images"}

# Vision defaults (Florence-2-base on a T4; backend/docs/vision-remote-measurements.md)
DEFAULT_VISION_IMAGE_SECONDS = 4.0  # slow end per image, for the hold and the deadline
DEFAULT_VISION_MAX_IMAGE_SECONDS = 30.0  # worst single image (dense OCR), for the function timeout
DEFAULT_VISION_MAX_IMAGES = 10  # images per call
DEFAULT_VISION_COLD_START_SECONDS = 45.0
VISION_MIN_MEMORY_GIB = 4.0
# Keys of the vision section; the engine-wide ones below apply unless it overrides them
VISION_KEYS = {"cold_start_seconds": (1, 600), "image_seconds": (0.05, 120), "max_image_seconds": (1, 600),
               "max_images": (1, 1000), "memory_mb": (1024, 65536), "scaledown_window": (2, 3600),
               "margin": (0, 5)}
ENGINE_WIDE_KEYS = ("prices", "prices_as_of", "margin", "scaledown_window")


def _dec(value) -> Decimal:
    return Decimal(str(value))


def round_up(value: Decimal) -> Decimal:
    """Money is reserved rounded up to the micro-dollar"""
    return value.quantize(MICRO, rounding=ROUND_CEILING)


def _check_feature(feature: str) -> None:
    if feature not in UNITS:
        raise ValueError(f"No remote pricing for {feature!r}; expected one of {', '.join(UNITS)}")


def feature_config(config: dict, feature: str = TRANSCRIPTION) -> dict:
    """
    The config a feature's arithmetic reads. Transcription: the engine's config as
    is (its keys predate per-feature settings). Others: the engine-wide keys
    (prices, margin, scaledown window) overlaid by the feature's own section.
    """
    _check_feature(feature)
    if feature == TRANSCRIPTION:
        return config
    own = ((config or {}).get("feature_settings") or {}).get(feature) or {}
    return {**{k: config[k] for k in ENGINE_WIDE_KEYS if k in (config or {})}, **own}


def validate_feature_settings(config: dict) -> None:
    """Raise ValueError if `feature_settings` is malformed (only vision has a section today)"""
    sections = (config or {}).get("feature_settings")
    if sections is None:
        return
    if not isinstance(sections, dict):
        raise ValueError("feature_settings must be an object keyed by feature")
    for feature, section in sections.items():
        if feature != VISION:
            raise ValueError(f"feature_settings has no section for {feature!r}; only {VISION!r}")
        if not isinstance(section, dict):
            raise ValueError(f"feature_settings.{feature} must be an object")
        for key, value in section.items():
            if key not in VISION_KEYS:
                raise ValueError(f"feature_settings.{feature}.{key} is not a setting; "
                                 f"expected one of {', '.join(VISION_KEYS)}")
            low, high = VISION_KEYS[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"feature_settings.{feature}.{key} must be a number in [{low:g}, {high:g}]")


def control_config(config: dict, feature: str, memory_mb) -> dict:
    """
    The engine config a control-profile deploy of `feature` is priced and
    fingerprinted with (and, once applied, stored). Transcription keeps its
    engine-wide keys (control_fingerprint_version, control_memory_mb), exactly as
    before; vision puts the profile's memory in its own section, so a vision
    deploy never changes the Whisper app's expected fingerprint. Any other
    feature (an extension adapter's) keeps the engine-wide keys it always had.
    """
    config = dict(config or {})
    if feature != VISION:
        config["control_fingerprint_version"] = 2
        config["control_memory_mb"] = memory_mb
        return config
    if memory_mb is not None:
        sections = dict(config.get("feature_settings") or {})
        sections[feature] = dict(sections.get(feature) or {}, memory_mb=memory_mb)
        config["feature_settings"] = sections
    return config


def cpu_for(binding) -> float:
    """cpu of the decorator: the binding's, or 1 + E (spec 0003, R20)"""
    return float(binding.cpu) if binding.cpu else float(1 + binding.executions_per_worker)


def memory_gib(config: dict, binding, feature: str = TRANSCRIPTION) -> float:
    """
    Transcription: 4 + E x (0.5 + 0.45 x max_h) GiB, max_h the longest admissible
    media in hours. Vision: the section's memory_mb, at least VISION_MIN_MEMORY_GIB.
    """
    if feature != TRANSCRIPTION:
        settings = feature_config(config, feature)
        declared = settings.get("memory_mb")
        if declared is None:
            return VISION_MIN_MEMORY_GIB
        if float(declared) / 1024 < VISION_MIN_MEMORY_GIB:
            raise ValueError(f"Memory must be at least {int(VISION_MIN_MEMORY_GIB * 1024)} MiB for {feature}")
        return float(declared) / 1024
    max_h = float(config.get("max_media_seconds") or DEFAULT_MAX_MEDIA_SECONDS) / 3600
    minimum=round(4 + binding.executions_per_worker * (0.5 + 0.45 * max_h), 2)
    declared=config.get('control_memory_mb') if config.get('control_fingerprint_version')==2 else None
    if declared is not None:
        if float(declared)/1024<minimum:
            raise ValueError(f'Memory must be at least {int(math.ceil(minimum*1024))} MiB for this binding')
        return float(declared)/1024
    return minimum


def function_timeout(config: dict, feature: str = TRANSCRIPTION) -> int:
    """The Modal function's own timeout: the second barrier after deadline_at"""
    if feature != TRANSCRIPTION:
        settings = feature_config(config, feature)
        worst = float(settings.get("max_image_seconds") or DEFAULT_VISION_MAX_IMAGE_SECONDS)
        images = int(settings.get("max_images") or DEFAULT_VISION_MAX_IMAGES)
        return int(math.ceil(worst * images)) + TIMEOUT_SLACK_SECONDS
    max_media = float(config.get("max_media_seconds") or DEFAULT_MAX_MEDIA_SECONDS)
    min_speed = float(config.get("min_speed") or DEFAULT_MIN_SPEED)
    return int(math.ceil(max_media / min_speed)) + TIMEOUT_SLACK_SECONDS


def modal_decorator(config: dict, binding, feature: str = TRANSCRIPTION) -> Dict[str, object]:
    """Everything the deployed function's decorator holds; part of the fingerprint"""
    settings = feature_config(config, feature)
    return {
        "gpu": binding.gpu_type,
        "cpu": cpu_for(binding),
        "memory_mib": int(math.ceil(memory_gib(config, binding, feature) * 1024)),
        "timeout": function_timeout(config, feature),
        "scaledown_window": int(settings.get("scaledown_window") or DEFAULT_SCALEDOWN_WINDOW),
        "max_containers": binding.workers,
        "max_inputs": binding.executions_per_worker,
        "min_containers": 0,
    }


def prices(config: dict, binding, feature: str = TRANSCRIPTION) -> Dict[str, object]:
    """The price snapshot a reservation records (`price_snapshot`)"""
    _check_feature(feature)
    override = config.get("prices") or {}
    option = MODAL_GPUS.get(binding.gpu_type or "")
    gpu = override.get("gpu_usd_per_s")  # the price of the binding's GPU, when it differs from the table
    return {
        "gpu_type": binding.gpu_type,
        "gpu_usd_per_s": str(_dec(gpu if gpu is not None else (option.usd_per_second if option else 0))),
        "cpu_usd_per_core_s": str(_dec(override.get("cpu_usd_per_core_s", MODAL_CPU_USD_PER_CORE_S))),
        "mem_usd_per_gib_s": str(_dec(override.get("mem_usd_per_gib_s", MODAL_MEM_USD_PER_GIB_S))),
        "cpu": cpu_for(binding),
        "memory_gib": memory_gib(config, binding, feature),
        "prices_as_of": config.get("prices_as_of") or PRICES_AS_OF,
    }


def rate_usd_per_s(config: dict, binding, feature: str = TRANSCRIPTION) -> Decimal:
    p = prices(config, binding, feature)
    rate = (_dec(p["gpu_usd_per_s"]) + _dec(p["cpu"]) * _dec(p["cpu_usd_per_core_s"])
            + _dec(p["memory_gib"]) * _dec(p["mem_usd_per_gib_s"]))
    return rate.quantize(Decimal("0.0000000001"), rounding=ROUND_CEILING)


def hold_usd(config: dict, binding, media_seconds: Optional[float], stats=None,
             feature: str = TRANSCRIPTION) -> Decimal:
    """
    The reservation of one attempt (spec 0003, 4.6.6).

    Worst case, while the key (engine, feature, gpu, E) has fewer than 50 settled
    successful job rows - every item assumed cold, at the slow end of the speed:

        (D / s_p20 + 15 + max(cold_s_p80, configured cold)) x rate x (1 + margin)

    with s_p20 / cold_s_p80 from the key's ledger rows, else its latest benchmark,
    else default_speed / E; the cold start is never below the configured one (see
    cold_start_floor). From 50 rows on, the learned cost, which includes sharing:

        max(D x q95(actual_usd / D), (15 + cold floor) x rate) x (1 + margin)

    With E = 1 the hold is also the attempt's deadline, so the floor is what lets a
    container that starts from zero finish a short item instead of being cancelled.

    `stats` is a speed.SpeedStats (or None: the defaults).

    For vision `media_seconds` is the number of images in the call (UNITS) and
    there is no learned cost yet: always the worst case, see vision_hold_usd.
    """
    if feature != TRANSCRIPTION:
        return vision_hold_usd(config, binding, media_seconds, feature)
    if media_seconds is None:
        raise ValueError("A remote reservation needs the media duration")
    margin = _dec(config.get("margin", DEFAULT_MARGIN))
    if stats is not None and getattr(stats, "learned", False):
        learned = _dec(float(media_seconds)) * _dec(stats.usd_per_s_q95)
        floor = _dec(FIXED_OVERHEAD_SECONDS + cold_start_floor(config)) * rate_usd_per_s(config, binding)
        return round_up(max(learned, floor) * (1 + margin))
    speed, cold = worst_case_speed(config, binding, stats)
    seconds = _dec(float(media_seconds) / speed + FIXED_OVERHEAD_SECONDS + cold)
    return round_up(seconds * rate_usd_per_s(config, binding) * (1 + margin))


def vision_hold_usd(config: dict, binding, images, feature: str = VISION) -> Decimal:
    """(N x image_seconds x E + 15 + cold) x rate x (1 + margin), every call assumed cold"""
    if images is None or isinstance(images, bool) or int(images) != images or int(images) < 1:
        raise ValueError("A remote vision reservation needs the number of images (1 or more)")
    settings = feature_config(config, feature)
    if int(images) > int(settings.get("max_images") or DEFAULT_VISION_MAX_IMAGES):
        raise ValueError(f"{int(images)} images exceed max_images of the {feature} function")
    margin = _dec(settings.get("margin", DEFAULT_MARGIN))
    per_image = float(settings.get("image_seconds") or DEFAULT_VISION_IMAGE_SECONDS) * binding.executions_per_worker
    seconds = _dec(int(images) * per_image + FIXED_OVERHEAD_SECONDS + cold_start_floor(config, feature))
    return round_up(seconds * rate_usd_per_s(config, binding, feature) * (1 + margin))


def cold_start_floor(config: dict, feature: str = TRANSCRIPTION) -> float:
    """
    The configured cold start, the least any attempt is given for one.

    The cold start the ledger learns is what the container reports: the model load in
    its @enter (about 2 s). The provider scheduling and booting the container from
    zero happens before that code runs, so it is never measured, and a deadline built
    on the learned value alone cancels every attempt that lands on a cold container.
    """
    if feature != TRANSCRIPTION:
        return float(feature_config(config, feature).get("cold_start_seconds") or DEFAULT_VISION_COLD_START_SECONDS)
    return float(config.get("cold_start_seconds") or DEFAULT_COLD_START_SECONDS)


def worst_case_speed(config: dict, binding, stats=None):
    """(speed x real time per item, cold start seconds) the worst case uses"""
    speed = getattr(stats, "s_p20", None) if stats is not None else None
    if not speed or speed <= 0:
        speed = float(config.get("default_speed") or DEFAULT_SPEED) / binding.executions_per_worker
    learned = getattr(stats, "cold_s_p80", None) if stats is not None else None
    cold = max(float(learned or 0), cold_start_floor(config))
    return float(speed), float(cold)


def deadline_seconds(reserved_usd: Decimal, rate: Decimal) -> float:
    """With E = 1 the reservation is the attempt's ceiling: it may run reserved / rate seconds"""
    if rate <= 0:
        raise ValueError("A remote attempt needs a positive rate")
    return float(_dec(reserved_usd) / _dec(rate))


def settle_usd(reported_seconds: Optional[float], measured_seconds: float, rate: Decimal) -> Decimal:
    """actual = max(reported, measured) x rate: the container cannot make itself cheaper (S7)"""
    seconds = max(float(reported_seconds or 0), float(measured_seconds or 0))
    return round_up(_dec(seconds) * _dec(rate))
