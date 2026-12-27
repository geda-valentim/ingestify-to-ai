"""
Engine credentials (spec 0003, slice 2): sealed at rest, redacted in logs, imported safely.

The API and the import CLI only hold the public key, so they can seal but never
open; only worker-remote holds the private key. A sealed blob is bound to its
engine, so it cannot be moved onto another engine's row. No token ever reaches
a log line, a traceback or the CLI's output.
"""

import io
import itertools
import json
import logging
import re
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from shared.database import Base
from shared.engines import importer, redact, sealing
from shared.models import AdminAudit, Engine

TOKEN_ID = "ak-AbCdEfGh1234567890"
TOKEN_SECRET = "as-ZyXwVuTs0987654321QwErTy"


@pytest.fixture
def keys():
    public, private = sealing.generate_keypair()
    return public, private


# --- sealing --------------------------------------------------------------------------


def test_sealed_credentials_open_only_with_the_private_key(keys):
    public, private = keys
    blob, kid = sealing.seal({"token_id": TOKEN_ID, "token_secret": TOKEN_SECRET}, public, "engine-1")

    assert TOKEN_SECRET.encode() not in blob and TOKEN_ID.encode() not in blob
    assert kid == sealing.key_id(public)
    assert sealing.open_sealed(blob, [private], "engine-1", kid) == {
        "token_id": TOKEN_ID, "token_secret": TOKEN_SECRET,
    }


def test_each_seal_is_different(keys):
    public, _ = keys
    first, _ = sealing.seal({"a": "b"}, public, "engine-1")
    second, _ = sealing.seal({"a": "b"}, public, "engine-1")
    assert first != second  # fresh ephemeral key and nonce every time


def test_a_blob_moved_to_another_engine_does_not_open(keys):
    public, private = keys
    blob, kid = sealing.seal({"token_id": TOKEN_ID}, public, "engine-1")

    with pytest.raises(sealing.SealingError, match="wrong engine, or tampered"):
        sealing.open_sealed(blob, [private], "engine-2", kid)


def test_a_tampered_blob_does_not_open(keys):
    public, private = keys
    blob, kid = sealing.seal({"token_id": TOKEN_ID}, public, "engine-1")
    tampered = blob[:-1] + bytes([blob[-1] ^ 1])

    with pytest.raises(sealing.SealingError):
        sealing.open_sealed(tampered, [private], "engine-1", kid)


def test_rotation_finds_the_matching_private_key(keys):
    public, private = keys
    _, other_private = sealing.generate_keypair()
    blob, kid = sealing.seal({"x": "y"}, public, "e")

    assert sealing.open_sealed(blob, [other_private, private], "e", kid) == {"x": "y"}
    with pytest.raises(sealing.SealingError, match="No configured private key"):
        sealing.open_sealed(blob, [other_private], "e", kid)


def test_no_public_key_means_nothing_can_be_stored():
    with pytest.raises(sealing.SealingError, match="ENGINE_SECRETS_PUBLIC_KEY is not set"):
        sealing.seal({"x": "y"}, "", "e")


def test_mask_shows_at_most_the_last_four():
    assert sealing.mask(TOKEN_ID, "last4") == {"is_set": True, "hint": "7890"}
    assert sealing.mask(TOKEN_SECRET, "none") == {"is_set": True, "hint": None}
    assert sealing.mask("", "last4") == {"is_set": False, "hint": None}


# --- redaction ----------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    f"modal error for token {TOKEN_ID}",
    f"secret={TOKEN_SECRET} rejected",
    "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
    "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    '{"api_key": "sk-proj-abcdefghijklmnop1234"}',
])
def test_credential_shapes_are_redacted(text):
    out = redact.redact(text)
    assert redact.MASK in out
    for secret in (TOKEN_ID, TOKEN_SECRET, "abcdefghijklmnopqrstuvwxyz", "sk-proj-abcdefghijklmnop1234"):
        assert secret not in out


def test_registered_values_are_redacted_whatever_their_shape():
    redact.register_secret("plain-looking-value-123")
    assert redact.redact("got plain-looking-value-123 back") == f"got {redact.MASK} back"


@pytest.mark.parametrize("url, kept", [
    ("https://b.example/k?X-Amz-Credential=AAAA%2F2026&X-Amz-Signature=0123456789", "https://b.example/k?[REDACTED]"),
    ("https://b.example/k?Expires=1&Signature=0123456789&Key-Pair-Id=K1", "https://b.example/k?[REDACTED]"),
    ("HTTPS://b.example/k?sv=1&sig=0123456789#part", "HTTPS://b.example/k?[REDACTED]"),
    (r"https://b.example/k?a=1\u0026sig=0123456789", "https://b.example/k?[REDACTED]"),
    ("https://b.example?next=https://c.example/?sig=0123456789", "https://b.example?[REDACTED]"),
    ("https://b.example/k?email=a@c.example&sig=0123456789", "https://b.example/k?[REDACTED]"),
    ("http://user:0123456789@b.example:8000/k", "http://[REDACTED]@b.example:8000/k"),
    ("http://user:p@0123456789@b.example/k?a=1", "http://[REDACTED]@b.example/k?[REDACTED]"),
    ("https://b.example/a@b/k", "https://b.example/a@b/k"),
    ("https://b.example/O'Brien.pdf?sig=0123456789", "https://b.example/O'Brien.pdf?[REDACTED]"),
    ("https://b.example/k?name=it's&sig=0123456789", "https://b.example/k?[REDACTED]"),
    ("https://b.example/f('a.pdf')/$value?key=0123456789", "https://b.example/f('a.pdf')/$value?[REDACTED]"),
    ("https://b.example/k?filter=has(name,'x')&key=0123456789", "https://b.example/k?[REDACTED]"),
    ("https://b.example/k?f['a']=1&key=0123456789", "https://b.example/k?[REDACTED]"),
    (r"https://b.example/k?filter=has(name,'x')\u0026key=0123456789", "https://b.example/k?[REDACTED]"),
    (r"https://b.example/O\u0027Brien.pdf?key=0123456789", r"https://b.example/O\u0027Brien.pdf?[REDACTED]"),
    ("https://b.example/k?filter=eq(token='0123456789')&key=0123456789", "https://b.example/k?[REDACTED]"),
    ("https://b.example/O'?key=0123456789", "https://b.example/O'?[REDACTED]"),
    ("http://user:p'0123456789@b.example/k", "http://[REDACTED]@b.example/k"),
    ("redis://:0123456789@b.example:6379/0", "redis://[REDACTED]@b.example:6379/0"),
    ("mysql+pymysql://user:0123456789@b.example/db", "mysql+pymysql://[REDACTED]@b.example/db"),
    ("redis://b.example:6379/0", "redis://b.example:6379/0"),
])
def test_a_url_loses_its_query_and_its_userinfo(url, kept):
    for text, expected in ((f"Put to {url} failed: x", f"Put to {kept} failed: x"), (f"<{url}>", f"<{kept}>"),
                           (f"for url '{url}' failed", f"for url '{kept}' failed"),
                           (f"ValueError('{url}')", f"ValueError('{kept}')")):
        assert redact.redact(text) == expected
        assert redact.redact(expected) == expected  # an error is redacted again when it is stored


def test_a_name_inside_a_signed_parameter_keeps_its_own_value_masked():
    assert redact.redact('/k?sig=token:"0123456789"') == '/k?sig=[REDACTED]"[REDACTED]"'


def test_json_that_holds_a_url_is_still_json():
    record = {"url": "https://b.example/k?sig=0123456789", "note": 'see "https://b.example/?a=1"\nthen', "n": 2}
    for text in (json.dumps(record), json.dumps(record, separators=(",", ":"))):
        out = json.loads(redact.redact(text))
        assert out == {"url": "https://b.example/k?[REDACTED]", "note": 'see "https://b.example/?[REDACTED]"\nthen',
                       "n": 2}


# The credential shapes as they were before URLs were redacted: what they mask must stay masked
_CREDENTIALS = [
    re.compile(r"\b(?:ak|as|wk|ws)-[A-Za-z0-9]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)((?:token|secret|api[_-]?key|password)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]{6,}"),
]
_SECRET = "Zz0123456789abcdefghij"
_SHAPES = [
    f"ak-{_SECRET}", f"sk-{_SECRET}", f"eyJ{_SECRET}.{_SECRET}.{_SECRET}", f"Bearer {_SECRET}", f"token={_SECRET}",
    f"password: {_SECRET}", f'token="{_SECRET}"', f"token='{_SECRET}'", f'"api_key": "{_SECRET}"',
    f"secret=ab\\{_SECRET}",
    f"token=ab<{_SECRET}>", f"token=ab\\xc3\\xa7{_SECRET}", f"token=ab\\/{_SECRET}",
    f"token=\\u0022{_SECRET}\\u0022", f"password: \\\\u0022{_SECRET}", f'"password": "\\u0022{_SECRET}"',
    f'token=\\"password:{_SECRET}', f"token=(Bearer {_SECRET})", f"Bearer abcdefgh.Bearer {_SECRET}",
]
_AROUND = ["%s", "https://b.example/k?%s", "https://b.example/k?a=1&%s", "https://b.example/%s",
           "http://u:p@b.example/?%s",
           "GET /k?%s HTTP/1.1", "for url 'https://b.example/k?%s' failed", "<https://b.example/k?a=%s>", "x\n%s\ny",
           "redis://%s@b.example/0", "a: https://b.example/k?a='%s', b"]


def _hides(mask, text):
    return _SECRET[-10:] not in mask(text)


def _as_before(text):
    for pattern in _CREDENTIALS:
        text = pattern.sub(lambda m: (m.group(1) if pattern.groups else "") + redact.MASK, text)
    return text


@pytest.mark.parametrize("around", _AROUND)
@pytest.mark.parametrize("shape", _SHAPES)
def test_what_was_masked_before_the_urls_were_stays_masked(shape, around):
    redact.install_log_redaction()
    text = around % shape

    def logged(template, *args):
        return logging.getLogger("tests.kept").makeRecord(
            "tests.kept", logging.INFO, __file__, 1, template, args, None).getMessage()

    for form in (text, repr(text), json.dumps(text), json.dumps({"a": json.dumps({"b": text})}), str({"a": text})):
        assert _hides(redact.redact, form) or not _hides(_as_before, form), redact.redact(form)
    if _hides(_as_before, text):  # each argument was masked before it was formatted
        for template, args in (("%s", (text,)), ("%r", (text,)), ("%r", (RuntimeError(text),)), ("%s", ({"a": text},)),
                               ("%s %.1f", (RuntimeError(text), Decimal("1.5"))), ("%(a)r", ({"a": text},))):
            assert _SECRET[-10:] not in logged(template, *args), logged(template, *args)


_QUOTES = ["", '"', "'", '\\"', "\\'", '\\\\"', "\\u0022", "\\\\u0022", "\\u0027", "\\x22", "\\x27",
           "%22", "%27", "&quot;", "&#39;"]


@pytest.mark.parametrize("quote", _QUOTES)
@pytest.mark.parametrize("secret", [_SECRET, "Zz123"])
def test_no_form_of_a_quote_shows_what_was_masked(secret, quote):
    for name_end, start, end in itertools.product(_QUOTES, [quote], _QUOTES):
        text = '{"m":"token' + f'{name_end}:{start}{secret}{end} x"}}'
        masked = redact.redact(text)
        assert secret not in masked or secret in _as_before(text) and secret != _SECRET, masked
        try:
            json.loads(text)
        except ValueError:
            continue
        json.loads(masked)


@pytest.mark.parametrize("key", ["password", "Password:", "secret:db_password", "token:password", "token="])
@pytest.mark.parametrize("value", [
    ["This field is required."], {"name": "x"}, [], ["[", [":"]], "", "12345", _SECRET, f"token={_SECRET}",
    [_SECRET, "a, b"],
])
@pytest.mark.parametrize("separators", [(",", ":"), None])
def test_nested_json_stays_json_whatever_a_credential_key_holds(separators, value, key):
    text, levels = json.dumps({key: value, "n": "abcdefgh"}, separators=separators), 3
    for level in range(levels):
        masked = redact.redact(text)
        for _ in range(level):
            masked = json.loads(masked)["body"]
        assert json.loads(masked)["n"] == "abcdefgh"
        text = json.dumps({"body": text}, separators=separators)


def test_an_empty_quoted_value_leaves_what_follows():
    assert redact.redact('password="";host=db1;port=5432 failed') == 'password="";host=db1;port=5432 failed'


@pytest.mark.parametrize("value", ["it's-my-pass", "a b 0123456789", "12345"])
def test_a_named_placeholder_after_a_credential_name_is_masked_whatever_its_value(value):
    redact.install_log_redaction()
    record = logging.getLogger("tests.named").makeRecord(
        "tests.named", logging.INFO, __file__, 1, "password=%(password)s", ({"password": value},), None)
    assert record.getMessage() == "password=[REDACTED]"


@pytest.mark.parametrize("text", [
    "ctx {'err': 'x\\nsk-0123456789abcdefghij'}", r"x RuntimeError('d:\tsk-0123456789abcdefghij')",
    r'{"a": "{\"token\": \"0123456789abcdefghij\"}"}', r"\x1bak-0123456789abcdefghij",
])
def test_a_credential_after_an_escaped_character_is_masked(text):
    assert "0123456789abcdefghij" not in redact.redact(text)


def test_the_text_around_a_url_is_kept():
    assert redact.redact("(https://b.example/k?a=1): disk full") == "(https://b.example/k?[REDACTED]): disk full"
    assert redact.redact("see https://b.example/k?a=1.") == "see https://b.example/k?[REDACTED]."


@pytest.mark.parametrize("value", [
    "https://b.example/k?a=1&token=0123456789",
    "https://b.example/k?a=1&sig=0123456789", "http://user:0123456789@b.example/k", "redis://:0123456789@b.example",
    "/k?a=1&sig=0123456789", "/k?a=1&token=0123456789", "password=\u00e90123456789", "password: '\u00e90123456789'",
])
def test_json_inside_json_is_still_json(value):
    text = json.dumps({"value": value, "n": 2})
    for depth in range(1, 4):
        text = json.dumps({"inner": text.replace("&", r"\u0026")})  # the escapes are escaped again
        out = redact.redact(text)
        assert "0123456789" not in out
        for _ in range(depth):
            out = json.loads(out)["inner"]
        assert json.loads(out)["n"] == 2


def test_an_escaped_quote_ends_a_url():
    for query in ("a=1", "token=1234567"):
        text = r'{\u0022url\u0022:\u0022https://b.example/k?%s\u0022,\u0022n\u0022:2}'
        assert redact.redact(text % query) == text % redact.MASK


def test_a_signed_path_without_its_host_loses_the_signature():
    out = redact.redact("GET /k?a=1&X-Amz-Signature=0123456789 HTTP/1.1")
    assert out == "GET /k?a=1&X-Amz-Signature=[REDACTED] HTTP/1.1"


@pytest.mark.parametrize("start, piece", [
    ("", "http://"), ("", "http://a@"), ("", "http://a?"), ("", "http://a:b@c/?x "), ("", "https://?http://@"),
    ("", "h"), ("", "://"), ("", "x://a"), ("", "http://a'"), ("", "http://" + "\\" * 3),
    ("", "?a-"), ("", "http://'(."),
    ("", "password=\\"), ("", r"\n"), ("", "bearer "), ("password=", "\\"), ("token", " "),
    ("", "eyJ-"), ("", "token="),
    ("", "token&quot;"), ("", "token=abcdefbearer "), ("http://a?", "'"),
])
def test_a_long_line_is_redacted_in_linear_time(start, piece):
    def seconds(size):
        text = start + piece * (size // len(piece))
        best = float("inf")
        for _ in range(3):
            started = time.process_time()
            redact.redact(text)
            best = min(best, time.process_time() - started)
        return best

    small, large = seconds(100_000), seconds(800_000)  # 8 times the text; 64 times the work if quadratic
    assert large < max(small, 0.002) * 30


def test_ordinary_text_is_left_alone():
    text = "Transcribed 3726.0s with max_tokens=448, token_type=bearer, 85 segments"
    assert redact.redact(text) == text
    text = '"GET /jobs?page=2 HTTP/1.1" 200, see https://b.example/docs/a?'
    assert redact.redact(text) == text
    assert redact.redact(None) is None


@pytest.mark.parametrize("template, args, message", [
    ("get https://b.example/k?page=%s took %d ms", ("0123456789", 5), "get https://b.example/k?[REDACTED] took 5 ms"),
    ("get https://b.example/k?page=%(p)s now", ({"p": "0123456789"},), "get https://b.example/k?[REDACTED] now"),
    ("get https://b.example/%s took %d ms", ("k?sig=0123456789", 5), "get https://b.example/k?[REDACTED] took 5 ms"),
    ("%s?%s", ("https://b.example/k", "sig=0123456789"), "https://b.example/k?[REDACTED]"),
    ("failed: %r after %.1f s", (ValueError("x"), Decimal("1.25")), "failed: 'x' after 1.2 s"),
    ("get %s took %d ms", ("https://b.example/k?sig=0123456789", 5), "get https://b.example/k?[REDACTED] took 5 ms"),
    ("100% of https://b.example/k?a=1", (), "100% of https://b.example/k?[REDACTED]"),
])
def test_a_template_whose_url_holds_a_placeholder_still_formats(template, args, message):
    redact.install_log_redaction()
    record = logging.getLogger("tests.urls").makeRecord("tests.urls", logging.INFO, __file__, 1, template, args, None)
    assert record.getMessage() == message


@pytest.mark.parametrize("template, args", [
    ("get https://b.example/k?a=%d now", ("x",)), ("took %d s", (float("inf"),)), ("got %s and %s", ("x",)),
    (5, ("https://b.example/k?key=0123456789",)),
])
def test_a_wrong_logging_call_does_not_reach_its_caller(template, args, capsys, monkeypatch):
    redact.install_log_redaction()
    logger = logging.getLogger("tests.wrong")
    monkeypatch.setattr(logger, "propagate", False)  # pytest's own handler raises what it cannot format
    handler = logging.StreamHandler()
    logger.addHandler(handler)
    try:
        logger.warning(template, *args)
    finally:
        logger.removeHandler(handler)
    reported = capsys.readouterr().err
    assert "--- Logging error ---" in reported and "0123456789" not in reported  # as without the redaction


def test_a_template_with_a_url_keeps_its_arguments():
    # uvicorn's startup lines are formatted from a second, coloured template with the same arguments
    redact.install_log_redaction()
    record = logging.getLogger("tests.start").makeRecord(
        "tests.start", logging.INFO, __file__, 1, "Running on %s://%s:%d", ("http", "b.example", 80), None)
    assert record.args == ("http", "b.example", 80) and record.getMessage() == "Running on http://b.example:80"


def test_the_live_transcription_service_redacts_its_logs():
    code = ("import logging, workers.live.server\n"
            "print(logging.getLogger('x').makeRecord('x', 20, 'f', 1, 'to %s', "
            "('https://b.example/k?sig=0123456789',), None).getMessage())")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                          cwd=Path(__file__).resolve().parent.parent)
    assert done.stdout.strip().endswith("to https://b.example/k?[REDACTED]"), done.stderr[-2000:]


@pytest.mark.parametrize("path", [f"/x?key={TOKEN_SECRET}", "/x?token=", "/x?password=", "/x?api_key="])
def test_formatters_that_unpack_args_still_work(path):
    # uvicorn's access log does `client, method, path, version, status = record.args`
    redact.install_log_redaction()
    record = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", path, "1.1", 200), None,
    )
    client, method, path, version, status = record.args
    assert (client, method, version, status) == ("127.0.0.1:5000", "GET", "1.1", 200)
    assert TOKEN_SECRET not in path
    assert record.getMessage().endswith('HTTP/1.1" 200')


def test_an_object_that_cannot_be_printed_does_not_reach_the_caller():
    class Unprintable:
        def __str__(self):
            raise RuntimeError("x")

    redact.install_log_redaction()
    logger = logging.getLogger("tests.unprintable")
    for message, args in (("%s", (Unprintable(),)), (Unprintable(), ())):
        assert logger.makeRecord("tests.unprintable", logging.INFO, __file__, 1, message, args, None)


def test_an_exception_logged_as_the_message_is_redacted():
    redact.install_log_redaction()
    record = logging.getLogger("tests.msg").makeRecord(
        "tests.msg", logging.ERROR, __file__, 1, ValueError("https://b.example/k?sig=0123456789"), (), None)
    assert record.getMessage() == "https://b.example/k?[REDACTED]"


def test_an_exception_passed_as_an_argument_is_redacted():
    redact.install_log_redaction()
    record = logging.getLogger("tests.args").makeRecord(
        "tests.args", logging.ERROR, __file__, 1, "deploy failed: %s", (RuntimeError(f"bad {TOKEN_ID}"),), None,
    )
    assert TOKEN_ID not in record.getMessage()


def test_log_records_and_tracebacks_are_redacted(caplog):
    redact.install_log_redaction()
    logger = logging.getLogger("tests.redaction")

    with caplog.at_level(logging.INFO, logger="tests.redaction"):
        logger.info("calling modal with %s", TOKEN_ID)
        try:
            raise RuntimeError(f"auth failed for {TOKEN_SECRET}")
        except RuntimeError:
            logger.exception("deploy failed")

    text = caplog.text
    assert TOKEN_ID not in text and TOKEN_SECRET not in text
    assert redact.MASK in text and "deploy failed" in text


# --- import ---------------------------------------------------------------------------------


ENV = f"""
OTHER_SETTING=1
MODAL_ACCOUNT_1_NAME=main
MODAL_ACCOUNT_1_ID={TOKEN_ID}
MODAL_ACCOUNT_1_SECRET={TOKEN_SECRET}
MODAL_ACCOUNT_3_NAME=spare
MODAL_ACCOUNT_3_ID=ak-SecondAccount00001
MODAL_ACCOUNT_3_SECRET=as-SecondSecret0000000001
"""


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _accounts(env=ENV):
    from dotenv import dotenv_values

    return importer.accounts_from_env(dotenv_values(stream=io.StringIO(env)), "MODAL_ACCOUNT_")


def test_accounts_are_read_by_number_with_gaps():
    accounts = _accounts()
    assert [(a.slug, a.display_name) for a in accounts] == [("modal_1", "Modal 1 (main)"), ("modal_3", "Modal 3 (spare)")]


def test_an_account_missing_its_secret_is_refused():
    with pytest.raises(SystemExit, match="both MODAL_ACCOUNT_2_ID and MODAL_ACCOUNT_2_SECRET"):
        _accounts("MODAL_ACCOUNT_2_ID=ak-only00000000001\n")


def test_dry_run_writes_nothing(db, keys):
    rows = importer.plan_and_apply(db, _accounts(), keys[0], 30, apply=False)

    assert [r["action"] for r in rows] == ["create", "create"]
    assert db.query(Engine).count() == 0


def test_import_creates_paused_engines_with_sealed_credentials(db, keys):
    public, private = keys
    rows = importer.plan_and_apply(db, _accounts(), public, 30, apply=True)

    assert [r["token_id"] for r in rows] == ["…7890", "…0001"]  # never more than the last 4
    engine = db.query(Engine).filter_by(slug="modal_1").one()
    assert engine.status == "paused" and engine.adapter_type == "modal"
    assert engine.limit_usd == Decimal("30")
    assert engine.credentials_masked["token_secret"] == {"is_set": True, "hint": None}
    assert sealing.open_sealed(engine.credentials_sealed, [private], engine.id, engine.credentials_key_id) == {
        "token_id": TOKEN_ID, "token_secret": TOKEN_SECRET,
    }
    audits = db.query(AdminAudit).all()
    assert {a.action for a in audits} == {"engine.import.create"} and all(a.auth_method == "cli" for a in audits)
    assert TOKEN_SECRET not in str([a.after for a in audits]) and TOKEN_ID not in str([a.after for a in audits])


def test_import_is_idempotent_and_rotates_changed_credentials(db, keys):
    public, private = keys
    importer.plan_and_apply(db, _accounts(), public, 30, apply=True)

    assert [r["action"] for r in importer.plan_and_apply(db, _accounts(), public, 30, apply=True)] == [
        "unchanged", "unchanged",
    ]

    rotated = ENV.replace(TOKEN_SECRET, "as-RotatedSecret00000000009")
    assert importer.plan_and_apply(db, _accounts(rotated), public, None, apply=True)[0]["action"] == "update-credentials"
    engine = db.query(Engine).filter_by(slug="modal_1").one()
    assert sealing.open_sealed(engine.credentials_sealed, [private], engine.id, engine.credentials_key_id)[
        "token_secret"
    ] == "as-RotatedSecret00000000009"


def test_reimport_never_reactivates_an_engine(db, keys):
    importer.plan_and_apply(db, _accounts(), keys[0], 30, apply=True)
    engine = db.query(Engine).filter_by(slug="modal_1").one()
    engine.status = "active"
    db.commit()

    importer.plan_and_apply(db, _accounts(ENV.replace(TOKEN_SECRET, "as-Another0000000000000005")), keys[0], 30, apply=True)

    assert db.query(Engine).filter_by(slug="modal_1").one().status == "paused"
