"""
The dispatcher's view of a `colab` engine (spec 0026): money and placement, no
Colab code. The items themselves are run by the session manager of worker-remote
(workers/engines/colab_session.py), which claims the engine's reservations in
blocks: publishing sends nothing (the reservation's published_at is still stamped
by the dispatcher, so the sweeper treats an unclaimed one as it treats Modal's).
"""

import functools
from decimal import Decimal
from typing import Any, Dict

from shared.engines import colab
from shared.engines.capacity import Binding
from shared.models import Engine, JobDispatch


@functools.lru_cache(maxsize=1)
def fingerprint() -> str:
    from workers.engines.adapters.colab import fingerprint as compute
    return compute()


def images_of(item: JobDispatch) -> int:
    return int(((item.payload or {}).get("units") or {}).get("images") or 1)


class ColabExecutor:
    remote = True
    wants_db = False
    queues_ahead = False  # a block holds its capacity, never more (flex bursts are Modal's, 0025 §4.7)
    # An image travels base64 inside the block's cell: a larger one stays on the other steps
    max_input_bytes = 16 * 1024 * 1024

    def estimate(self, engine: Engine, binding: Binding, item: JobDispatch) -> Decimal:
        return colab.estimate(engine.config, images_of(item))

    def reservation_values(self, engine: Engine, binding: Binding, feature: str) -> Dict[str, Any]:
        s = colab.settings(engine.config)
        return {
            "rate_usd_per_s": colab.rate_usd_per_s(engine.config),
            "price_snapshot": {"usd_per_cu": str(s.usd_per_cu), "cu_per_hour": str(colab.cu_per_hour(engine.config)),
                               "gpu": binding.gpu_type},
            "fingerprint": fingerprint(),
        }

    def deploy_state(self, engine: Engine, feature: str, binding: Binding) -> str:
        return "deployed"  # nothing to deploy: the code goes up with every session

    def publish(self, celery, engine: Engine, item: JobDispatch, usage_id: int) -> None:
        """Nothing to send: the engine's session manager claims its reservations in blocks"""


_EXECUTOR = ColabExecutor()


def executor() -> ColabExecutor:
    return _EXECUTOR
