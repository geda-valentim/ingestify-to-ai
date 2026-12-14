"""
The `colab` engine (spec 0026): vision items of the flex tier, run in blocks inside a
short-lived Google Colab session paid with the plan's monthly compute units (CU).

This module is what every service may import (API, worker-dispatch, worker-remote):
settings, money, the session record in Redis and the placement limit. It never
imports the Colab client (`colab_cli`, worker-remote only). The session itself is
run by workers/engines/colab_session.py.

    settings      config["colab"] of the engine, validated (ColabConfig), with the
                  spec's defaults; the binding of `vision` names the GPU (T4 | L4)
    money         rate = cu_per_hour x usd_per_cu / 3600 (cu_per_hour as learned from
                  `colab usage` while the session was alone on the account, else the
                  configured one); limit_usd = monthly_cu x usd_per_cu (set by the CLI)
    session       engines:colab:{engine_id}:session  {name, state, heartbeat, ...}
                  (TTL 15 min, renewed by the manager)
    owned         engines:colab:{engine_id}:owned    HASH name -> the sessions this
                  engine opened (TTL 36 h): the only ones it may ever stop (CA8)
    capacity      block_max_items x blocks_in_flight while a session is `ready` and its
                  heartbeat is fresh, else 0 (the item waits in the backlog, CA4/CA5)
"""

import json
import re
import time
from decimal import ROUND_UP, Decimal
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ADAPTER = "colab"
FEATURE = "vision"
GPU_OPTIONS = ("T4", "L4")

SESSION_KEY = "engines:colab:{engine_id}:session"
OWNED_KEY = "engines:colab:{engine_id}:owned"
LEASE_KEY = "engines:colab:{engine_id}:lease"
BACKOFF_KEY = "engines:colab:{engine_id}:backoff"
SESSION_TTL_SECONDS = 15 * 60
# A Colab assignment lives 24 h at most: an owned entry outlives any session it names
OWNED_TTL_SECONDS = 36 * 3600
# A `ready` record whose manager stopped writing for this long is not capacity: the
# dispatcher stops reserving at once, instead of for the key's whole TTL
HEARTBEAT_FRESH_SECONDS = 60

# Session names: ingestify-<slug>-<yyyymmddHHMMSS>-<4 hex>. Only names with the engine's own
# prefix are ever stopped (the Colab account is shared with other projects)
_SLUG = re.compile(r"[^a-z0-9_-]+")

MICRO = Decimal("0.000001")


class ColabConfig(BaseModel):
    """config["colab"]: every value optional, the spec's defaults otherwise (§4.3, §9)"""
    model_config = ConfigDict(extra="forbid")

    block_max_items: int = Field(64, ge=1, le=500)
    blocks_in_flight: int = Field(1, ge=1, le=1)  # one block at a time: one kernel, one GPU
    start_min_items: int = Field(50, ge=1, le=10_000)
    start_max_wait_seconds: int = Field(900, ge=0, le=12 * 3600)
    idle_stop_seconds: int = Field(120, ge=10, le=3600)
    max_session_seconds: int = Field(39_600, ge=600, le=23 * 3600)
    cu_per_hour: Decimal = Field(Decimal("1.32"), gt=0, le=100, max_digits=8, decimal_places=4)
    usd_per_cu: Decimal = Field(Decimal("0.10"), gt=0, le=10, max_digits=8, decimal_places=4)
    monthly_cu: Decimal = Field(Decimal("200"), gt=0, le=100_000, max_digits=10, decimal_places=2)
    # Reservation per image (the measured p90 was 0.71 s on a T4) and the session's
    # opening (new + install + model load, about 35 s) shared by start_min_items
    image_seconds: float = Field(1.0, gt=0, le=60)
    open_seconds: float = Field(35.0, ge=0, le=900)
    # Longest a single image may take inside a block (the block's deadline adds them up)
    max_image_seconds: float = Field(30.0, gt=0, le=600)
    # A block's images travel inside the cell (base64): bounded
    # Kept small (the spec estimates ~1 MB for 64 images): one cell, one websocket frame; larger
    # frames are not verified live
    max_block_bytes: int = Field(8 * 1024 * 1024, ge=1024 * 1024, le=64 * 1024 * 1024)
    margin: Decimal = Field(Decimal("0.2"), ge=0, le=5, max_digits=5, decimal_places=3)
    # kernel: one Jupyter websocket kept open for the whole session (colab_cli.runtime);
    # cli: the CLI's exec per block (plan B, spec §4.4), when the internal API breaks
    transport: str = Field("kernel", pattern=r"^(kernel|cli)$")

    @model_validator(mode="after")
    def _a_session_fits_a_block(self):
        # The manager stops a session that has no room left for a whole block (CA7): a limit
        # below the opening plus one full block would open paid sessions that never serve
        need = self.open_seconds + 60 + self.block_max_items * self.max_image_seconds
        if self.max_session_seconds <= need:
            raise ValueError(f"max_session_seconds must exceed the opening plus one full block "
                             f"({need:.0f}s with block_max_items={self.block_max_items} and "
                             f"max_image_seconds={self.max_image_seconds:g})")
        return self


DEFAULTS = ColabConfig()


def settings(config: Optional[dict]) -> ColabConfig:
    """The engine's colab settings; an invalid stored value falls back to the defaults (never fails a read)"""
    try:
        return ColabConfig(**((config or {}).get("colab") or {}))
    except (ValidationError, TypeError):
        return DEFAULTS


def validate(config: dict) -> ColabConfig:
    """Raise ValueError with a readable message when config["colab"] is invalid"""
    try:
        return ColabConfig(**((config or {}).get("colab") or {}))
    except ValidationError as e:
        first = e.errors()[0]
        raise ValueError(f"colab.{'.'.join(str(p) for p in first['loc'])}: {first['msg']}") from None


def cu_per_hour(config: Optional[dict]) -> Decimal:
    """The CU rate of the session: as read from `colab usage` while ours was alone on the account, else configured"""
    learned = ((config or {}).get("colab_usage") or {}).get("cu_per_hour")
    try:
        if learned is not None and Decimal(str(learned)) > 0:
            return Decimal(str(learned))
    except Exception:
        pass
    return settings(config).cu_per_hour


def rate_usd_per_s(config: Optional[dict]) -> Decimal:
    s = settings(config)
    return (cu_per_hour(config) * s.usd_per_cu / Decimal(3600)).quantize(Decimal("0.0000000001"), ROUND_UP)


def round_up(value: Decimal) -> Decimal:
    return value.quantize(MICRO, rounding=ROUND_UP)


def round_down(value: Decimal) -> Decimal:
    return value.quantize(MICRO)


def limit_usd(config: Optional[dict]) -> Decimal:
    """monthly_cu x usd_per_cu: the engine's budget per period (§4.3)"""
    s = settings(config)
    return round_down(s.monthly_cu * s.usd_per_cu)


def estimate(config: Optional[dict], images) -> Decimal:
    """
    The reservation of one item (§4.6): its images at image_seconds each, plus its share
    of a session opening (open_seconds / start_min_items), at the session's rate, plus
    the margin. A few millionths of a dollar: the settle charges the measured share.
    """
    s = settings(config)
    n = max(int(images or 1), 1)
    seconds = Decimal(str(n * s.image_seconds)) + Decimal(str(s.open_seconds)) / Decimal(s.start_min_items)
    return max(round_up(seconds * rate_usd_per_s(config) * (1 + s.margin)), MICRO)


def block_deadline_seconds(config: Optional[dict], images: int) -> float:
    """How long one block may run: every image at its worst, plus a minute of slack"""
    return 60.0 + max(int(images), 1) * settings(config).max_image_seconds


def block_capacity(config: Optional[dict]) -> int:
    s = settings(config)
    return s.block_max_items * s.blocks_in_flight


def session_prefix(slug: str) -> str:
    """ingestify-<slug>-: what every session of this engine is named with (CA8)"""
    clean = _SLUG.sub("-", (slug or "").lower()).strip("-") or "engine"
    return f"ingestify-{clean}-"


def owns(slug: str, name: Optional[str]) -> bool:
    return bool(name) and name.startswith(session_prefix(slug))


# --- the session record (Redis) --------------------------------------------------------------


def _decode(raw) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        return value if isinstance(value, dict) else None
    except (ValueError, AttributeError):
        return None


def read_session(redis, engine_id: str) -> Optional[Dict[str, Any]]:
    """The live session record of the engine, or None (no session, or Redis unreadable)"""
    try:
        return _decode(redis.get(SESSION_KEY.format(engine_id=engine_id)))
    except Exception:
        return None


def write_session(redis, engine_id: str, record: Dict[str, Any]) -> None:
    record = dict(record, heartbeat=time.time())
    redis.set(SESSION_KEY.format(engine_id=engine_id), json.dumps(record, default=str), ex=SESSION_TTL_SECONDS)


def drop_session(redis, engine_id: str) -> None:
    redis.delete(SESSION_KEY.format(engine_id=engine_id))


def warm(record: Optional[Dict[str, Any]], now: Optional[float] = None) -> bool:
    """A session that takes items: `ready`, and its manager wrote within HEARTBEAT_FRESH_SECONDS"""
    if not record or record.get("state") != "ready":
        return False
    try:
        return (now or time.time()) - float(record.get("heartbeat") or 0) <= HEARTBEAT_FRESH_SECONDS
    except (TypeError, ValueError):
        return False


def placement_limit(engine_id: str, config: Optional[dict], redis=None) -> int:
    """
    In-flight rows at which the engine is full (capacity.placement_limit): the block
    capacity while a session is warm, else 0 - so nothing is reserved without a session.
    Fails closed: without Redis, 0.
    """
    if redis is None:
        try:
            from shared.redis_client import get_redis_client
            redis = get_redis_client().client
        except Exception:
            return 0
    return block_capacity(config) if warm(read_session(redis, engine_id)) else 0


def read_owned(redis, engine_id: str) -> Dict[str, Dict[str, Any]]:
    """name -> {nbh, endpoint, started_at, ...} of every session this engine opened and has not stopped"""
    try:
        raw = redis.hgetall(OWNED_KEY.format(engine_id=engine_id)) or {}
    except Exception:
        return {}
    out = {}
    for name, value in raw.items():
        name = name.decode() if isinstance(name, bytes) else name
        entry = _decode(value)
        if entry is not None:
            out[name] = entry
    return out


def write_owned(redis, engine_id: str, name: str, entry: Dict[str, Any]) -> None:
    key = OWNED_KEY.format(engine_id=engine_id)
    pipe = redis.pipeline()
    pipe.hset(key, name, json.dumps(entry, default=str))
    pipe.expire(key, OWNED_TTL_SECONDS)
    pipe.execute()


def drop_owned(redis, engine_id: str, name: str) -> None:
    redis.hdel(OWNED_KEY.format(engine_id=engine_id), name)
