"""
Health of one feature on a remote engine (vision-remote review).

A Modal account serves transcription (the Whisper app) and vision (the
ingestify-vision app). The account-level health on `engines` (health,
consecutive_failures) is transcription's, as it always was, plus what is true for
the whole account: AUTH and QUOTA_EXHAUSTED. Any other feature keeps its own
failure count and its own timed block on `engine_feature_state`, so:

- a vision timeout or a missing vision app never takes the account out of the
  transcription route;
- vision successes never reset transcription's failure count (and the reverse).

What remains shared on purpose: an account that is unhealthy for transcription
(or for AUTH/QUOTA) is refused for every feature, as before.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from shared.engines import pricing
from shared.models import EngineFeatureState

# Features whose health is the engine row's own (the account's primary app)
ENGINE_WIDE = frozenset({pricing.TRANSCRIPTION})


def has_own_health(feature: Optional[str]) -> bool:
    return bool(feature) and feature not in ENGINE_WIDE


def blocked_until(state: Optional[EngineFeatureState], now: datetime) -> Optional[datetime]:
    """The end of the feature's block, when it is still in force"""
    if state is None or state.unhealthy_until is None or state.unhealthy_until <= now:
        return None
    return state.unhealthy_until


def problem(db: Session, engine_id: str, feature: str, now: datetime) -> Optional[str]:
    """Why the feature is refused on this engine now (None when it is not blocked)"""
    if not has_own_health(feature):
        return None
    state = db.get(EngineFeatureState, (engine_id, feature))
    if blocked_until(state, now) is None:
        return None
    return state.unhealthy_reason or "unhealthy"


def state_for_update(db: Session, engine_id: str, feature: str, now: datetime) -> EngineFeatureState:
    """The feature's row, created if missing; a concurrent creation never discards the caller's work"""
    state = db.get(EngineFeatureState, (engine_id, feature))
    if state is not None:
        return state
    try:
        with db.begin_nested():
            state = EngineFeatureState(engine_id=engine_id, feature=feature, consecutive_failures=0,
                                       capacity_penalty=0, updated_at=now)
            db.add(state)
    except IntegrityError:
        state = db.get(EngineFeatureState, (engine_id, feature))
    return state


def clear(db: Session, engine_id: str) -> None:
    """Admin reset / new credentials: every feature of the engine starts clean"""
    db.execute(update(EngineFeatureState).where(EngineFeatureState.engine_id == engine_id)
               .values(consecutive_failures=0, unhealthy_until=None, unhealthy_reason=None)
               .execution_options(synchronize_session=False))
