"""What the service reads from its environment, and its time limits."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class TimeLimits:
    """Seconds. `answer` and `work` are deadlines of the whole request, counted from its arrival."""

    answer: float = 28.0           # the client has an HTTP answer by then, whatever happens
    work: float = 27.0             # every API call ends by then, leaving time to say what went wrong
    read: float = 12.0             # one attempt at a read; there is one more
    pause: float = 1.0             # before that second attempt
    submit: float = 20.0           # the only attempt at a submission
    submit_needs: float = 10.0     # with less than this left, a submission is not sent


@dataclass(frozen=True)
class Settings:
    api_url: str
    allowed_hosts: list[str]
    allowed_origins: list[str] = field(default_factory=list)
    log_level: str = "INFO"
    limits: TimeLimits = TimeLimits()


def _listed(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def settings_from(environ: Mapping[str, str] = os.environ) -> Settings:
    """Raises ValueError, naming the variable, for a value the service cannot start with."""
    api_url = environ.get("INGESTIFY_API_URL", "").strip().rstrip("/")
    parts = urlsplit(api_url)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc or parts.query:
        raise ValueError("INGESTIFY_API_URL must be the http(s) address of the API, without credentials or query")
    allowed_hosts = _listed(environ.get("MCP_ALLOWED_HOSTS", ""))
    if not allowed_hosts:
        raise ValueError("MCP_ALLOWED_HOSTS must list the Host values the service answers to, separated by commas")
    log_level = environ.get("MCP_LOG_LEVEL", "").strip().upper() or "INFO"
    if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        raise ValueError("MCP_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
    return Settings(api_url, allowed_hosts, _listed(environ.get("MCP_ALLOWED_ORIGINS", "")), log_level)
