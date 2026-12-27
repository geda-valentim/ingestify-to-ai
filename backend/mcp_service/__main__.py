"""python -m mcp_service"""

import uvicorn

from mcp_service.app import create_app
from mcp_service.config import settings_from
from mcp_service.logs import configure_logging, logger

PORT = 8000
# log_config=None keeps uvicorn from installing handlers that print its messages in full
UVICORN = {
    "log_config": None, "access_log": False, "server_header": False,
    # Connections and requests at once; more get a 503. Each may hold a whole transcript in memory.
    "limit_concurrency": 64,
    # A submission in progress has its answer by then (TimeLimits.answer)
    "timeout_graceful_shutdown": 30,
}


def main() -> None:
    try:
        settings = settings_from()
    except ValueError as error:
        raise SystemExit(str(error)) from None
    configure_logging(settings.log_level)
    logger.info("listening on port %d", PORT)
    uvicorn.run(create_app(settings), host="0.0.0.0", port=PORT, **UVICORN)


if __name__ == "__main__":
    main()
