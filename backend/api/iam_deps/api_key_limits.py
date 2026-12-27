"""
Request limits of a scoped API key (spec 0028), per key.

They grant nothing: they run after the authentication and the scope check, and count
every request that reaches the route, also one refused later. With Redis down reading
goes on, and creating jobs stops: a leaked key must not fill the queue meanwhile.
"""

from shared import rate_limit
from shared.config import get_settings

# "METHOD path" of the routes that create a job
CREATES_JOB = frozenset({"POST /transcribe", "POST /transcribe/url"})


def count(key_id: str, route: str) -> None:
    """Raises 429 past a limit, and 503 when a job creation cannot be counted"""
    settings = get_settings()
    creates = route in CREATES_JOB
    # Required here too: a Redis that hangs is waited for once, not once per counter
    rate_limit.hit("apikey:req", key_id, settings.api_key_requests_per_minute, 60, required=creates)
    if creates:
        rate_limit.hit("apikey:jobs", key_id, settings.api_key_jobs_per_hour, 3600, required=True)
