"""A refusal of the API as the error of a tool: the same `code`, and whether trying again helps."""

import re
from typing import Any

import httpx2
from mcp.server.mcpserver.exceptions import ToolError

from mcp_service.logs import logger

_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")

TEMPORARY = frozenset({502, 503, 504})

HINTS = {
    "PROJECT_REQUIRED": "Pass `project` with the name of an existing project, or link a default project to this "
                        "API key on the API keys page of Ingestify.",
    "INTERNAL_ERROR": "Try again in a minute.",
}


def json_object(response: httpx2.Response) -> dict[str, Any]:
    """The JSON object of the body, or an empty one."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _invalid_fields(errors: list[Any]) -> str:
    """FastAPI's validation errors without `input`, which repeats what was sent."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error.get('loc') or ())}: {error.get('msg')}"
        for error in errors if isinstance(error, dict)
    )


def error_of(response: httpx2.Response, not_found: str = "NOT_FOUND") -> tuple[str, str]:
    """(code, message). `not_found` names a 404 that the API answers in plain text."""
    body = json_object(response)
    detail = body.get("detail")
    code, message = body.get("code"), ""
    if isinstance(detail, dict):
        code, message = detail.get("code"), detail.get("message")
    elif isinstance(detail, list):
        message = _invalid_fields(detail)
    elif isinstance(detail, str):
        message = detail
    elif isinstance(body.get("error"), dict):  # an unhandled exception: its text may describe the server
        code = body["error"].get("code")
    if not isinstance(code, str) or not _CODE.fullmatch(code):
        code = not_found if response.status_code == 404 else f"HTTP_{response.status_code}"
    if not isinstance(message, str) or not message:
        message = f"The Ingestify API answered with status {response.status_code}."
    return code, message


def retry_after(response: httpx2.Response) -> int:
    """The seconds the API asked to wait, one minute when it did not say."""
    value = response.headers.get("retry-after", "")
    return int(value) if re.fullmatch(r"[0-9]{1,6}", value) else 60


def tool_error(code: str, message: str, advice: str) -> ToolError:
    logger.info("tool error %s", code)
    return ToolError(f"{code}: {message} {advice}")


def refusal(response: httpx2.Response, not_found: str = "NOT_FOUND") -> ToolError:
    code, message = error_of(response, not_found)
    if response.status_code == 429:
        advice = f"Try again in {retry_after(response)} seconds."
    elif response.status_code in TEMPORARY:
        advice = "This is temporary: try again in a few seconds."
    else:
        advice = HINTS.get(code, "Trying again with the same input will not help.")
    return tool_error(code, message, advice)
