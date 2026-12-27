"""
Keep provider tokens out of logs and persisted error messages.

`redact(text)` masks anything shaped like a credential (Modal token ids and
secrets, OpenAI-style keys, bearer tokens, JWTs) plus any exact value registered
with `register_secret` - e.g. the credentials an engine just opened. An http(s) URL
also loses its query, and any URL its user:password.
`install_log_redaction()` applies it to every log record of the process, through
the record factory, so it covers records from every logger, their arguments and
their tracebacks, whatever handlers Celery or uvicorn install later.
"""

import logging
import re
import threading
from typing import Set

MASK = "[REDACTED]"

_PATTERNS = [
    re.compile(r"\b(?:ak|as|wk|ws)-[A-Za-z0-9]{10,}"),  # Modal token id / secret
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),  # OpenAI-style API keys
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWT
    re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{12,}"),
    # A signed parameter of a path logged without its host
    re.compile(r"(?i)((?:[?&]|\\u0026)(?:[a-z-]*(?:signature|credential)|sig)=)[^\s&\"'\\]{6,}"),
    re.compile(r"(?i)((?:token|secret|api[_-]?key|password)[\"']?\s*[:=]\s*[\"']?)(?:[^\s\"',}\\]|\\+(?![\"'\\])){6,}"),
]  # a value never takes the backslash that escapes the quote after it: JSON stays JSON

# A whole http(s) URL, so every character is read once however many URLs a line holds. It
# ends at a space, a double quote or a control character; at an apostrophe unless the URL
# goes on after it, maybe past some punctuation; and at a backslash unless that is an escaped
# character of JSON (\u0026 is "&", \u0027 the apostrophe) other than \" or "<>". The text around it stays readable
_URL = re.compile(r"""https?://(?:[^\s"'<>\\\x00-\x1f]|\\+u(?!002[27]|003[ce])[0-9a-f]{4}"""
                  r"""|(?:'|\\+u0027)(?=[).;:!*('\]]{0,3}(?:[\w%&=/$?+-]|\\+u0026)))*""", re.IGNORECASE)
_USERINFO = re.compile(r"""://[^\s/"<>]*@""")  # of any scheme

_registered: Set[str] = set()
_lock = threading.Lock()
_installed = False


def register_secret(value: str) -> None:
    """Redact this exact value from now on (ignored when too short to be a secret)"""
    if value and len(value) >= 8:
        with _lock:
            _registered.add(value)


def _bare_url(match) -> str:
    url, question, query = match.group().partition("?")
    return url + question + (query and MASK)


def redact(text) -> str:
    if text is None:
        return text
    text = str(text)
    for secret in list(_registered):
        if secret in text:
            text = text.replace(secret, MASK)
    text = _USERINFO.sub(f"://{MASK}@", _URL.sub(_bare_url, text))
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + MASK, text)
        else:
            text = pattern.sub(MASK, text)
    return text


def _redact_arg(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value  # keeps %d / %f working
    if isinstance(value, str):
        return redact(value)
    try:
        return redact(str(value))  # exceptions, dicts, objects: what %s would print
    except Exception:
        return value  # it cannot be printed: the handler reports it


def _redact_args(args):
    if isinstance(args, tuple):
        return tuple(_redact_arg(a) for a in args)
    if isinstance(args, dict):
        return {k: _redact_arg(v) for k, v in args.items()}
    return args


def _redact_record(record) -> None:
    """
    Redact the template and each argument in place, keeping their structure: formatters such as
    uvicorn's unpack record.args themselves. What only shows once they are together (a URL split
    between them, a placeholder inside its query) is redacted in the message, formatted now
    """
    template, args = redact(record.msg), _redact_args(record.args)
    if args and record.name != "uvicorn.access":  # its formatter needs the five arguments, one of them the whole path
        try:
            message = redact(record.getMessage())
        except Exception:
            pass  # a wrong call: the handler reports it
        else:
            try:
                same = template % args == message
            except Exception:
                same = False
            if not same:
                template, args = message, ()
    record.msg, record.args = template, args


def install_log_redaction() -> None:
    """Redact every log record created in this process from now on (idempotent)"""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True

    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        if not isinstance(record.msg, str):
            record.msg = _redact_arg(record.msg)  # logger.error(exc)
        if isinstance(record.msg, str):
            _redact_record(record)
        else:
            record.args = _redact_args(record.args)
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        return record

    logging.setLogRecordFactory(factory)
