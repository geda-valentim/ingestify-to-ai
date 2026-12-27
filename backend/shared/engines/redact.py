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
from numbers import Number
from typing import Optional, Set

MASK = "[REDACTED]"

# Where a word starts, also right after a character that repr() or JSON escaped ("\nsk-...")
_START = r"(?:\b|(?<=\\[abfnrtv])|(?<=\\x[0-9a-fA-F]{2})|(?<=\\u[0-9a-fA-F]{4}))"
_QUOTES = r"""(?:\\*["'])?+(?:\\+u0022){0,2}+"""  # before a value, as they are or escaped
_NAME = r"(?:token|secret|api[_-]?key|password)"
_NAME_END = r"""(?:\\*["']|\\+(?:u002|x2)[27]|%2[27]|&quot;|&#3[49];){0,2}+\s*+[:=]\s*+"""
_NAMED = _NAME + _NAME_END + _QUOTES + r"(?:bearer\s++)?"
# A value ends before a quote, and before the backslashes that escape one: JSON stays JSON
_CHAR = r"""(?:[^\s"',}\\]|\\+(?!["'\\]|u0022))"""
# Short, only next to an escaped quote, and not the punctuation between two strings of JSON
_ENOUGH = rf"""(?={_CHAR}{{6}}|(?![\[\]{{:]){_CHAR}{{1,5}}\\+(?:["']|u0022)|(?<=u0022)(?![\[\]{{:]){_CHAR})"""
# Another name (or "Bearer") inside it takes its own value along, unless a quote ends that name: a key of JSON
_KEY = _NAME + r"""(?:\\*["']|\\+u0022)++\s*+[:=]"""
_VALUE = rf"{_ENOUGH}(?:(?!{_KEY})(?:(?:{_NAMED}|bearer\s++){_ENOUGH}|{_CHAR}))++"
_BEARER = "[A-Za-z0-9._~+/=-]"
_PATTERNS = [
    re.compile(rf"(?i)({_NAMED}){_VALUE}"),
    re.compile(rf"(?i)({_START}bearer\s+)(?={_BEARER}{{12}})(?:bearer\s++(?={_BEARER}{{6}})|{_BEARER})++"),
    # A signed parameter of a path logged without its host
    re.compile(r"(?i)((?:[?&]|\\u0026)(?:[a-z-]*(?:signature|credential)|sig)=)[^\s&\"'<>\\]{6,}"),
    re.compile(_START + r"(?:ak|as|wk|ws)-[A-Za-z0-9]{10,}"),  # Modal token id / secret
    re.compile(_START + r"sk-[A-Za-z0-9_-]{16,}"),  # OpenAI-style API keys
]
# A JWT, or (without group 1) a word that only starts like one, taken whole so that it is read once
_JWT = re.compile(_START + r"eyJ[A-Za-z0-9_-]{8,}+(\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+)?+")

# A whole http(s) URL, so every character is read once however many URLs a line holds. It
# ends at a space, a double quote or a control character; at an apostrophe unless the URL
# goes on after it, maybe past some punctuation; and at a backslash unless that is an escaped
# character of JSON (\u0026 is "&", \u0027 the apostrophe) other than \" or "<>". The text
# around it stays readable. Possessive: a long URL costs no memory
_URL = re.compile(r"""https?://(?:[^\s"'<>\\\x00-\x1f]|\\+u(?!002[27]|003[ce])[0-9a-f]{4}"""
                  r"""|(?:'|\\+u0027)(?=[).;:!*('\[\]]{0,3}(?:[\w%&=/$?+-]|\\+u0026)))*+""", re.IGNORECASE)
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
    masked = query.rstrip(").,;:")  # what the sentence around the URL left at its end
    return url + question + (masked and MASK) + query[len(masked):]


def _mask_credentials(text: str) -> str:
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + MASK, text)
        else:
            text = pattern.sub(MASK, text)
    return _JWT.sub(lambda m: MASK if m.group(1) else m.group(), text)


def redact(text) -> str:
    if text is None:
        return text
    text = str(text)
    for secret in list(_registered):
        if secret in text:
            text = text.replace(secret, MASK)
    # Before the URLs too: a query that ends early takes along the name that tells what follows it
    text = _USERINFO.sub(f"://{MASK}@", _URL.sub(_bare_url, _mask_credentials(text)))
    return _mask_credentials(text)


def _redact_arg(value):
    if value is None or isinstance(value, Number):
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
        message = _formatted(template, args)
        if message is None:  # a placeholder was masked with the text around it
            message = _formatted(record.msg, args)
        if message is None:  # a format that needs the argument itself
            message = _formatted(record.msg, record.args)
        if message is not None:  # None: a wrong call, the handler reports it
            message = redact(message)
            if message != _formatted(template, args):
                template, args = message, ()
    record.msg, record.args = template, args


def _formatted(template: str, args) -> Optional[str]:
    try:
        return template % args
    except Exception:
        return None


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
