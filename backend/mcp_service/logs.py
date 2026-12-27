"""
Logs without content.

A request carries an API key, media URLs signed in their query and transcribed text, and the
libraries log what they handle: httpx2 the URL, the MCP SDK the message of a tool error, any
of them a traceback. So the text of a record is printed only when this service wrote it. Of
the others, and of every exception, the log says where and which type.
"""

import logging
import os
import sys
from typing import TextIO

SERVICE = "mcp_service"

logger = logging.getLogger(SERVICE)


def _root_cause(error: BaseException) -> BaseException:
    while error.__cause__ is not None:
        error = error.__cause__
    return error


def describe(error: BaseException) -> str:
    """The type of the exception that started it and the line that raised it, never its text."""
    error = _root_cause(error)
    trace = error.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    where = f" at {os.path.basename(trace.tb_frame.f_code.co_filename)}:{trace.tb_lineno}" if trace else ""
    return f"{type(error).__name__}{where}"


class ContentFreeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = record.getMessage() if record.name == SERVICE else f"({record.filename}:{record.lineno})"
        line = f"{self.formatTime(record)} {record.levelname} {record.name} {text}"
        if record.exc_info and record.exc_info[1] is not None:
            line += f" {describe(record.exc_info[1])}"
        return line


def configure_logging(level: str, stream: TextIO | None = None) -> None:
    """One handler for the whole process. Libraries speak from WARNING up, or at DEBUG when asked."""
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(ContentFreeFormatter())
    logging.captureWarnings(True)
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel("DEBUG" if level == "DEBUG" else "WARNING")
    logger.setLevel(level)
