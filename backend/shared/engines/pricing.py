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

The unit of work is per feature, declared in FEATURE_SPECS (vision-remote, F1):
transcription reserves by the media's duration in seconds, vision by the number
of images in the call. Transcription reads the engine's top-level config keys,
exactly as before; a sectioned feature (vision) reads its own section,
`config["feature_settings"][feature]` (feature_config), so one account can serve
several features with different cold starts, timeouts and memory:

    hold    = (N x unit_seconds x E + 15 + cold) x rate x (1 + margin)
    timeout = max_unit_seconds x max_units + 300
    memory  = memory_mb, at least the spec's min_memory_gib

(vision: unit_seconds = image_seconds, max_units = max_images, min 4 GiB;
document_conversion: page_seconds, max_pages = 1, min 6 GiB, cold start 90 s;
faces: image_seconds, max_images = 1, min 2 GiB, cold start 30 s, CPU only).

Pure arithmetic on Decimal: no database, no provider, importable anywhere.
"""

import math
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal
from typing import Dict, Optional, Tuple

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
DOCUMENT_CONVERSION = "document_conversion"
FACES = "faces"

# Vision defaults (Florence-2-base on a T4; backend/docs/vision-remote-measurements.md)
DEFAULT_VISION_IMAGE_SECONDS = 4.0  # slow end per image, for the hold and the deadline
DEFAULT_VISION_MAX_IMAGE_SECONDS = 30.0  # worst single image (dense OCR), for the function timeout
DEFAULT_VISION_MAX_IMAGES = 10  # images per call
DEFAULT_VISION_COLD_START_SECONDS = 45.0
VISION_MIN_MEMORY_GIB = 4.0

# Docling defaults (one page per call on a T4; docling-remote X0 measurements: 0.53-0.70 s
# per page locally on an RTX 5060 Ti, a T4 is slower and `quality` adds OCR). None of
# these is measured on Modal yet: they are the slow end, for the hold and the deadline.
DEFAULT_DOCLING_PAGE_SECONDS = 5.0  # per page, for the hold and the deadline
DEFAULT_DOCLING_MAX_PAGE_SECONDS = 120.0  # worst single page (OCR, dense tables), for the function timeout
DEFAULT_DOCLING_MAX_PAGES = 1  # the unit of remote work is one page of a split PDF
DEFAULT_DOCLING_COLD_START_SECONDS = 90.0  # container + docling import + model load + warm-up page
DOCLING_MIN_MEMORY_GIB = 6.0  # the local worker reached 6.1 GB RSS at its 6 GiB limit

# Faces defaults (image-faces-v1 on a CPU-only container; one image per call). Measured on the
# local worker-faces: ~10 ms detection, ~24 ms movements and ~77 ms expression per face, so even
# 10 faces stay near 1 s; the slow end covers decoding a 50 MP PNG on Modal's CPU. The cold
# start (container + mediapipe/onnxruntime import + sha256 of ~20 MB + one smoke pass) is not
# measured on Modal yet.
DEFAULT_FACES_IMAGE_SECONDS = 5.0  # per image, for the hold and the deadline
DEFAULT_FACES_MAX_IMAGE_SECONDS = 120.0  # worst single image (50 MP, 10 faces), for the function timeout
DEFAULT_FACES_MAX_IMAGES = 1  # one call per image
DEFAULT_FACES_COLD_START_SECONDS = 30.0
FACES_MIN_MEMORY_GIB = 2.0  # the local worker-faces limit; a 50 MP RGB bitmap alone is 150 MB
ENGINE_WIDE_KEYS = ("prices", "prices_as_of", "margin", "scaledown_window")


@dataclass(frozen=True)
class FeatureSpec:
    """
    How one feature's remote attempt is measured, sized and priced.

    `sectioned` features read `config["feature_settings"][name]` overlaid on the
    engine-wide keys and are priced per unit:

        hold    = (N x unit_seconds x E + 15 + cold) x rate x (1 + margin)
        timeout = max_unit_seconds x max_units + 300
        memory  = memory_mb, at least min_memory_gib

    Transcription is not sectioned: its keys are the engine's top-level config
    (they predate per-feature settings) and its hold learns from the ledger.

    `cpu_only`: the feature runs without a GPU; its remote binding names no
    gpu_type, takes no VRAM and does not count toward account_max_gpus.
    """
    name: str
    unit: str  # what one remote attempt is measured in (payload["units"][unit])
    sectioned: bool = True
    # The section's keys and their bounds; the per-unit names below must be among them
    keys: Dict[str, Tuple[float, float]] = field(default_factory=dict)
    unit_seconds_key: str = ""
    max_unit_seconds_key: str = ""
    max_units_key: str = ""
    default_unit_seconds: float = 0.0
    default_max_unit_seconds: float = 0.0
    default_max_units: int = 1
    default_cold_start_seconds: float = DEFAULT_COLD_START_SECONDS
    min_memory_gib: float = 0.0
    cpu_only: bool = False


FEATURE_SPECS: Dict[str, FeatureSpec] = {
    TRANSCRIPTION: FeatureSpec(TRANSCRIPTION, "media_seconds", sectioned=False),
    VISION: FeatureSpec(
        VISION, "images",
        keys={"cold_start_seconds": (1, 600), "image_seconds": (0.05, 120), "max_image_seconds": (1, 600),
              "max_images": (1, 1000), "memory_mb": (1024, 65536), "scaledown_window": (2, 3600),
              "margin": (0, 5)},
        unit_seconds_key="image_seconds", max_unit_seconds_key="max_image_seconds", max_units_key="max_images",
        default_unit_seconds=DEFAULT_VISION_IMAGE_SECONDS,
        default_max_unit_seconds=DEFAULT_VISION_MAX_IMAGE_SECONDS,
        default_max_units=DEFAULT_VISION_MAX_IMAGES,
        default_cold_start_seconds=DEFAULT_VISION_COLD_START_SECONDS,
        min_memory_gib=VISION_MIN_MEMORY_GIB,
    ),
    DOCUMENT_CONVERSION: FeatureSpec(
        DOCUMENT_CONVERSION, "pages",
        keys={"cold_start_seconds": (1, 600), "page_seconds": (0.05, 600), "max_page_seconds": (1, 3600),
              "max_pages": (1, 1000), "memory_mb": (1024, 65536), "scaledown_window": (2, 3600),
              "margin": (0, 5)},
        unit_seconds_key="page_seconds", max_unit_seconds_key="max_page_seconds", max_units_key="max_pages",
        default_unit_seconds=DEFAULT_DOCLING_PAGE_SECONDS,
        default_max_unit_seconds=DEFAULT_DOCLING_MAX_PAGE_SECONDS,
        default_max_units=DEFAULT_DOCLING_MAX_PAGES,
        default_cold_start_seconds=DEFAULT_DOCLING_COLD_START_SECONDS,
        min_memory_gib=DOCLING_MIN_MEMORY_GIB,
    ),
    FACES: FeatureSpec(
        FACES, "images",
        keys={"cold_start_seconds": (1, 600), "image_seconds": (0.05, 120), "max_image_seconds": (1, 600),
              "max_images": (1, 1), "memory_mb": (1024, 65536), "scaledown_window": (2, 3600),
              "margin": (0, 5)},
        unit_seconds_key="image_seconds", max_unit_seconds_key="max_image_seconds", max_units_key="max_images",
        default_unit_seconds=DEFAULT_FACES_IMAGE_SECONDS,
        default_max_unit_seconds=DEFAULT_FACES_MAX_IMAGE_SECONDS,
        default_max_units=DEFAULT_FACES_MAX_IMAGES,
        default_cold_start_seconds=DEFAULT_FACES_COLD_START_SECONDS,
        min_memory_gib=FACES_MIN_MEMORY_GIB,
        cpu_only=True,
    ),
}


# What one remote attempt of a feature is measured in
UNITS = {name: spec.unit for name, spec in FEATURE_SPECS.items()}
# Keys of the vision section; the engine-wide ones apply unless it overrides them
VISION_KEYS = FEATURE_SPECS[VISION].keys


def _dec(value) -> Decimal:
    return Decimal(str(value))


def round_up(value: Decimal) -> Decimal:
    """Money is reserved rounded up to the micro-dollar"""
    return value.quantize(MICRO, rounding=ROUND_CEILING)


def spec_for(feature: str) -> FeatureSpec:
    """The feature's pricing spec; ValueError for a feature with no remote pricing"""
    try:
        return FEATURE_SPECS[feature]
    except KeyError:
        raise ValueError(f"No remote pricing for {feature!r}; expected one of {', '.join(FEATURE_SPECS)}") from None


def _check_feature(feature: str) -> None:
    spec_for(feature)


def is_sectioned(feature: Optional[str]) -> bool:
    """Does the feature keep its settings in its own `feature_settings` section?"""
    spec = FEATURE_SPECS.get(feature or "")
    return spec is not None and spec.sectioned


def is_cpu_only(feature: Optional[str]) -> bool:
    spec = FEATURE_SPECS.get(feature or "")
    return spec is not None and spec.cpu_only


def feature_config(config: dict, feature: str = TRANSCRIPTION) -> dict:
    """
    The config a feature's arithmetic reads. Transcription: the engine's config as
    is (its keys predate per-feature settings). Others: the engine-wide keys
    (prices, margin, scaledown window) overlaid by the feature's own section.
    """
    if not spec_for(feature).sectioned:
        return config
    own = ((config or {}).get("feature_settings") or {}).get(feature) or {}
    return {**{k: config[k] for k in ENGINE_WIDE_KEYS if k in (config or {})}, **own}


def validate_feature_settings(config: dict) -> None:
    """Raise ValueError if `feature_settings` is malformed (sections exist for the sectioned features)"""
    sections = (config or {}).get("feature_settings")
    if sections is None:
        return
    if not isinstance(sections, dict):
        raise ValueError("feature_settings must be an object keyed by feature")
    sectioned = [name for name, spec in FEATURE_SPECS.items() if spec.sectioned]
    for feature, section in sections.items():
        if feature not in sectioned:
            raise ValueError(f"feature_settings has no section for {feature!r}; only "
                             f"{', '.join(repr(name) for name in sectioned)}")
        if not isinstance(section, dict):
            raise ValueError(f"feature_settings.{feature} must be an object")
        keys = FEATURE_SPECS[feature].keys
        for key, value in section.items():
            if key not in keys:
                raise ValueError(f"feature_settings.{feature}.{key} is not a setting; "
                                 f"expected one of {', '.join(keys)}")
            low, high = keys[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"feature_settings.{feature}.{key} must be a number in [{low:g}, {high:g}]")


def control_config(config: dict, feature: str, memory_mb) -> dict:
    """
    The engine config a control-profile deploy of `feature` is priced and
    fingerprinted with (and, once applied, stored). Transcription keeps its
    engine-wide keys (control_fingerprint_version, control_memory_mb), exactly as
    before; a sectioned feature (vision) puts the profile's memory in its own
    section, so its deploy never changes the Whisper app's expected fingerprint.
    Any other feature (an extension adapter's) keeps the engine-wide keys it
    always had.
    """
    config = dict(config or {})
    if not is_sectioned(feature):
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
    media in hours. A sectioned feature (vision): the section's memory_mb, at least
    the spec's min_memory_gib.
    """
    spec = spec_for(feature)
    if spec.sectioned:
        declared = feature_config(config, feature).get("memory_mb")
        if declared is None:
            return spec.min_memory_gib
        if float(declared) / 1024 < spec.min_memory_gib:
            raise ValueError(f"Memory must be at least {int(spec.min_memory_gib * 1024)} MiB for {feature}")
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
    spec = spec_for(feature)
    if spec.sectioned:
        settings = feature_config(config, feature)
        worst = float(settings.get(spec.max_unit_seconds_key) or spec.default_max_unit_seconds)
        units = int(settings.get(spec.max_units_key) or spec.default_max_units)
        return int(math.ceil(worst * units)) + TIMEOUT_SLACK_SECONDS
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
    spec = spec_for(feature)
    override = config.get("prices") or {}
    option = MODAL_GPUS.get(binding.gpu_type or "")
    gpu = override.get("gpu_usd_per_s")  # the price of the binding's GPU, when it differs from the table
    if spec.cpu_only and not binding.gpu_type:
        gpu = 0  # a CPU-only container pays no GPU, whatever the override says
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
             feature: str = TRANSCRIPTION, queue_ahead: int = 0) -> Decimal:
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

    For a sectioned feature `media_seconds` is the number of units in the call
    (UNITS: vision's images) and there is no learned cost yet: always the worst
    case, see units_hold_usd. `queue_ahead` (a flex burst's Q, spec 0025 CA15b) exists
    for those features only.
    """
    if spec_for(feature).sectioned:
        return units_hold_usd(config, binding, media_seconds, feature, queue_ahead=queue_ahead)
    if queue_ahead:
        raise ValueError(f"{feature} has no per-unit price: a flex burst cannot queue ahead on it")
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


def units_hold_usd(config: dict, binding, units, feature: str = VISION, queue_ahead: int = 0) -> Decimal:
    """
    ((N + Q) x unit_seconds x E + 15 + cold) x rate x (1 + margin), every call assumed cold.

    Q (`queue_ahead`) is a flex burst's remote_queue_ahead (spec 0025 CA15b): the item
    may wait in the account's input queue behind Q items already sent, and the deadline
    is reserved / rate, so the reservation holds that wait too - otherwise a queued item
    would be cancelled for the wait the burst itself planned. 0 for every other item.
    """
    spec = spec_for(feature)
    if isinstance(queue_ahead, bool) or int(queue_ahead) != queue_ahead or int(queue_ahead) < 0:
        raise ValueError(f"queue_ahead must be 0 or more, got {queue_ahead!r}")
    if units is None or isinstance(units, bool) or int(units) != units or int(units) < 1:
        raise ValueError(f"A remote {feature} reservation needs the number of {spec.unit} (1 or more)")
    settings = feature_config(config, feature)
    if int(units) > int(settings.get(spec.max_units_key) or spec.default_max_units):
        raise ValueError(f"{int(units)} {spec.unit} exceed {spec.max_units_key} of the {feature} function")
    margin = _dec(settings.get("margin", DEFAULT_MARGIN))
    per_unit = float(settings.get(spec.unit_seconds_key) or spec.default_unit_seconds) * binding.executions_per_worker
    seconds = _dec((int(units) + int(queue_ahead)) * per_unit + FIXED_OVERHEAD_SECONDS
                   + cold_start_floor(config, feature))
    return round_up(seconds * rate_usd_per_s(config, binding, feature) * (1 + margin))


vision_hold_usd = units_hold_usd  # the name the vision slices used


def cold_start_floor(config: dict, feature: str = TRANSCRIPTION) -> float:
    """
    The configured cold start, the least any attempt is given for one.

    The cold start the ledger learns is what the container reports: the model load in
    its @enter (about 2 s). The provider scheduling and booting the container from
    zero happens before that code runs, so it is never measured, and a deadline built
    on the learned value alone cancels every attempt that lands on a cold container.
    """
    spec = spec_for(feature)
    if spec.sectioned:
        return float(feature_config(config, feature).get("cold_start_seconds") or spec.default_cold_start_seconds)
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


def shared_seconds(reported_seconds: Optional[float], measured_seconds: float, spawned_at,
                   exec_ended_at, previous_ended_at) -> float:
    """
    The seconds a flex item of a burst is charged (spec 0025 CA15): the interval the
    container worked for it, from the later of its spawn and the end of the previous
    item on the same container, to its own end:

        max(reported, exec_ended - max(spawned_at, previous exec_ended))

    With Q items queued in the account, `measured` (spawn -> result) also counts the
    time the container spent on the items ahead, which those items already pay for.
    Never below `reported` (exec + cold, S7). Never above what settle_usd charges
    today: spawned_at is the worker's clock and exec_ended the container's, so a skew
    between them could otherwise charge the item more than measuring it would.
    """
    reported = float(reported_seconds or 0)
    start = max(spawned_at, previous_ended_at)
    worked = max((exec_ended_at - start).total_seconds(), 0.0)
    return min(max(reported, worked), max(reported, float(measured_seconds or 0)))


def seconds_usd(seconds: float, rate: Decimal) -> Decimal:
    """seconds x rate, rounded up to the micro-dollar like every charge"""
    return round_up(_dec(float(seconds)) * _dec(rate))
