"""
Waiting for the output of a spawned Modal call (spec 0003, 4.11).

The call runs whether or not we can reach the provider, and its output is kept there.
So once a call exists a lost connection never ends the attempt: the same call is asked
again, after a pause, until the attempt's deadline_at. There, or on any other error that
leaves the call running, the EngineError carries what stops it (on_settled).
"""

import logging
from datetime import datetime

from shared.engines.redact import redact
from workers.engines.adapters.modal_errors import (
    classify_error,
    is_a_lost_connection,
    is_wait_timeout,
    proves_the_call_ended,
)
from workers.engines.base import EngineError, ErrorCode, ExecutionContext

logger = logging.getLogger(__name__)

FIRST_PAUSE_SECONDS = 1.0
MAX_PAUSE_SECONDS = 10.0  # under the heartbeat's cadence: a pause never makes the row look abandoned


def wait_for_output(adapter, call, call_id: str, ctx: ExecutionContext, spawned_at: datetime):
    """The call's raw output, or an EngineError. `call` None: attach by id (a resumed attempt)"""
    live = ctx.on_segments is not None
    slice_seconds = min(ctx.live_poll_seconds, ctx.poll_seconds) if live else ctx.poll_seconds
    beat_at = adapter._clock()
    pause = FIRST_PAUSE_SECONDS
    while True:
        now = datetime.utcfromtimestamp(adapter._clock())
        remaining = (ctx.deadline_at - now).total_seconds() if ctx.deadline_at else slice_seconds
        if remaining <= 0:
            raise EngineError(ErrorCode.TIMEOUT, "deadline_at passed",
                              adapter._partial_usage(ctx, spawned_at), adapter.stopper(ctx.attempt_key, call_id))
        lost = asked = False
        try:
            if call is None:
                call = adapter._call(call_id)
            asked = True
            return call.get(timeout=max(min(slice_seconds, remaining), 0.01))
        except Exception as e:
            if not (asked and is_wait_timeout(e)):
                code = classify_error(e, spawned=asked)
                lost = ctx.deadline_at is not None and is_a_lost_connection(e, code)  # never without an end
                if not lost:
                    stop = None if proves_the_call_ended(e) else adapter.stopper(ctx.attempt_key, call_id)
                    raise EngineError(code, redact(str(e))[:500], adapter._partial_usage(ctx, spawned_at),
                                      stop) from None
                logger.warning(f"[ENGINES] Usage {ctx.usage_id}: connection lost while waiting for call {call_id} "
                               f"({type(e).__name__}); asking again in {pause:.0f}s")
                if type(e).__name__ == "ClientClosed":
                    adapter.drop_client()
                    call = None
        if live and not lost:
            adapter.drain_live(ctx.attempt_key, ctx.on_segments)
        # A whole slice is one beat; with live captions, or while the connection is lost, the
        # turns are shorter and the heartbeat keeps its cadence
        if not (live or lost) or adapter._clock() - beat_at >= ctx.poll_seconds - slice_seconds / 2:
            beat_at = adapter._clock()
            if not ctx.heartbeat():
                logger.warning(f"[ENGINES] Usage {ctx.usage_id} is no longer ours; still waiting "
                               f"for the call so its output is not lost")
            if ctx.on_progress:
                ctx.on_progress((now - spawned_at).total_seconds())
        if lost:  # after the beat; a failed poll may have taken long, so the time left is read again
            left = (ctx.deadline_at - datetime.utcfromtimestamp(adapter._clock())).total_seconds()
            adapter._sleep(max(min(pause, left), 0.0))
            pause = min(pause * 2, MAX_PAUSE_SECONDS)
        else:
            pause = FIRST_PAUSE_SECONDS
