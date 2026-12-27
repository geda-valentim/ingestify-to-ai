"""
adapters.modal_errors.classify_error (spec 0003, Appendix J): where an exception comes
from decides which codes it can give. The SDK is not in the test image, so its types are
rebuilt here by name and module, as of the version pinned in requirements-remote.txt; the
last test compares them with the real ones where the SDK is installed.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from tests._fake_modal import tripped
from tests.test_modal_adapter import TOKEN_ID, adapter, context
from workers.engines.adapters.modal_errors import (
    classify_error,
    from_provider,
    is_a_lost_connection,
    proves_the_call_ended,
)
from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import docling_runner, faces_runner, protocol
from workers.engines.whisperx_core import WhisperXError


def _sdk(name, text="", module="modal.exception", base=Exception):
    return type(name, (base,), {"__module__": module})(text)


def _from_container(exc):
    exc.__line_cache__ = {}  # what the SDK leaves on an exception it rebuilt
    return exc


# (SDK type, text, code): the types a call can raise, whatever they say...
BY_TYPE = [
    ("AuthError", "", ErrorCode.AUTH),
    ("PermissionDeniedError", "", ErrorCode.AUTH),
    ("NotFoundError", "", ErrorCode.NOT_DEPLOYED),
    ("ResourceExhaustedError", "", ErrorCode.CAPACITY),
    ("ServiceError", "", ErrorCode.TRANSIENT),
    ("ConnectionError", "", ErrorCode.TRANSIENT),
    ("ClientClosed", "", ErrorCode.TRANSIENT),
    ("FunctionTimeoutError", "Task's current input hit its timeout of 300s", ErrorCode.TIMEOUT),
    ("OutputExpiredError", "", ErrorCode.LOST),
    ("RequestSizeError", "", ErrorCode.INPUT_REJECTED),
    ("InvalidError", "", ErrorCode.INTERNAL),
    ("ConflictError", "", ErrorCode.INTERNAL),
    ("AlreadyExistsError", "", ErrorCode.INTERNAL),
    ("DataLossError", "", ErrorCode.INTERNAL),
    ("UnimplementedError", "", ErrorCode.INTERNAL),
    ("InternalError", "", ErrorCode.INTERNAL),
    ("InternalFailure", "", ErrorCode.INTERNAL),
    ("RemoteError", "", ErrorCode.INTERNAL),
    ("ExecutionError", "", ErrorCode.INTERNAL),
]
# ...and the signals the SDK has no type for: only its text tells them
BY_TEXT = [
    ("ResourceExhaustedError", "Workspace spending limit reached for this billing cycle", ErrorCode.QUOTA_EXHAUSTED),
    ("ConflictError", "Workspace acme is disabled", ErrorCode.QUOTA_EXHAUSTED),
    ("PermissionDeniedError", "Payment required", ErrorCode.QUOTA_EXHAUSTED),
    ("Error", "Token ak-1 is invalid", ErrorCode.AUTH),
    ("InvalidError", "App 'x' has not been deployed", ErrorCode.NOT_DEPLOYED),
    ("ExecutionError", "the function does not exist", ErrorCode.NOT_DEPLOYED),
    ("Error", "too many requests", ErrorCode.CAPACITY),
    ("ServiceError", "temporarily unavailable, try again", ErrorCode.TRANSIENT),
    ("Error", "deadline exceeded", ErrorCode.TIMEOUT),
]


@pytest.mark.parametrize("name, text, code", BY_TYPE + BY_TEXT, ids=lambda v: str(v)[:40])
def test_the_provider_s_errors(name, text, code):
    error = _sdk(name, text)
    assert classify_error(error) == code


@pytest.mark.parametrize("spawned", [False, True])
@pytest.mark.parametrize("name, text, base", [
    ("ClientConnectorError", "Cannot connect to host x:443 ssl:default [Name or service not known]", OSError),
    ("ClientOSError", "[Errno 32] Broken pipe", OSError),
    ("ClientConnectionResetError", "Cannot write to closing transport", ConnectionResetError),
    ("ConnectionTimeoutError", "Connection timeout to host https://x", TimeoutError),
])
def test_the_transport_s_connection_errors_are_transient(name, text, base, spawned):
    error = _sdk(name, text, "aiohttp.client_exceptions", base)
    assert classify_error(error, spawned=spawned) == ErrorCode.TRANSIENT


@pytest.mark.parametrize("name, module", [
    ("ServerDisconnectedError", "aiohttp.client_exceptions"), ("ClientPayloadError", "aiohttp.client_exceptions"),
    ("StreamTerminatedError", "grpclib.exceptions"), ("ClientConnectionError", "aiohttp.client_exceptions"),
])
def test_a_connection_the_transport_lost_is_transient_unless_the_container_s(name, module):
    assert classify_error(_sdk(name, "x", module)) == ErrorCode.TRANSIENT
    assert classify_error(_from_container(_sdk(name, "x", module)), spawned=True) == ErrorCode.INTERNAL


def test_the_transport_s_other_errors_are_read_as_the_provider_s():
    for module in ("grpclib.exceptions", "aiohttp.client_exceptions"):
        assert classify_error(_sdk("ClientError", "connection closed", module)) == ErrorCode.TRANSIENT


def test_a_connection_that_is_closing_trips_the_transport_with_errors_that_are_not_its_own():
    for error in (AttributeError("x"), AssertionError("x")):
        for spawned in (False, True):
            assert classify_error(tripped(error), spawned=spawned) == ErrorCode.TRANSIENT
        for modules in (("grpclib.protocol", "asyncio.sslproto"), ("grpclib.protocol", "h2.connection")):
            assert classify_error(tripped(type(error)("x"), *modules)) == ErrorCode.TRANSIENT
        for modules in (("workers.engines.adapters.modal",), ("grpclib.client", "modal._utils.grpc_utils")):
            assert classify_error(tripped(type(error)("x"), *modules)) == ErrorCode.INTERNAL
        assert classify_error(type(error)("x"), spawned=True) == ErrorCode.INTERNAL
        assert classify_error(_from_container(tripped(type(error)("x"))), spawned=True) == ErrorCode.INTERNAL
    assert classify_error(tripped(TypeError("x"))) == ErrorCode.INTERNAL  # a message it cannot encode: not the network
    assert classify_error(_sdk("ProtocolError", "x", "h2.exceptions")) == ErrorCode.TRANSIENT
    assert classify_error(_from_container(_sdk("ProtocolError", "x", "h2.exceptions"))) == ErrorCode.INTERNAL


def test_a_file_removed_while_the_item_waited_is_transient():
    engine, fake = adapter()
    with pytest.raises(EngineError) as raised:
        engine.execute(media=Path("/nowhere/a.mp3").read_bytes, suffix=".mp3", options={}, ctx=context()[0],
                       budget_seconds=100)
    assert raised.value.code == ErrorCode.TRANSIENT and raised.value.on_settled is None
    assert fake.account(TOKEN_ID).spawned == []


@pytest.mark.parametrize("where", ["media", "container"])
def test_a_file_that_cannot_be_read_is_internal_on_both_sides_of_the_spawn(where):
    def fail(*_):
        raise PermissionError(13, "Permission denied", "/x/a.mp3")

    engine, fake = adapter()
    fake.account(TOKEN_ID).behaviour = lambda request: (0, FileNotFoundError(2, "No such file or directory"))
    with pytest.raises(EngineError) as raised:
        engine.execute(media=fail if where == "media" else b"a", suffix=".mp3", options={}, ctx=context()[0],
                       budget_seconds=100)
    assert raised.value.code == ErrorCode.INTERNAL
    assert len(fake.account(TOKEN_ID).spawned) == (0 if where == "media" else 1)


@pytest.mark.parametrize("name, code", [
    ("FunctionTimeoutError", ErrorCode.TIMEOUT), ("NotFoundError", ErrorCode.NOT_DEPLOYED),
    ("OutputExpiredError", ErrorCode.LOST), ("InternalFailure", ErrorCode.INTERNAL),
])
def test_a_type_that_says_it_all_is_not_read(name, code):
    assert {classify_error(_sdk(name, text)) for _, text, _ in BY_TEXT} == {code}


TEXTS = sorted({text for _, text, _ in BY_TEXT})


@pytest.mark.parametrize("text", TEXTS, ids=range(len(TEXTS)))
def test_the_container_s_errors_are_classified_by_origin(text):
    packed = f"Could not deserialize remote exception due to local error:\nx\nHere is the remote traceback:\n{text}"
    for error in (
        ValueError(text),
        FileNotFoundError(2, text),
        _from_container(ValueError(text)),
        _from_container(RuntimeError(text)),
        _from_container(ConnectionError(text)),
        _from_container(protocol.ProtocolError(text)),
        _from_container(_sdk("ClientError", text, "aiohttp.client_exceptions")),
        _from_container(WhisperXError("DIARIZATION_MODEL_UNAVAILABLE", text)),
        _from_container(docling_runner.DeviceUnavailable(text)),
        _from_container(faces_runner.ImageRejected(text)),
        _sdk("RemoteError", f"ValueError({text!r})"),
        _sdk("SerializationError", f"Failed to serialize exception {text}"),
        _sdk("ExecutionError", packed),
    ):
        assert not from_provider(error)
        assert classify_error(error, spawned=True) == ErrorCode.INTERNAL, repr(error)


@pytest.mark.parametrize("error", [
    _from_container(protocol.InputRejected("the media could not be decoded")),
    _sdk("RemoteError", repr(protocol.InputRejected("the media could not be decoded"))),
    _sdk("ExecutionError", f"Could not deserialize remote exception due to\n{protocol.InputRejected('x')}"),
], ids=["rebuilt", "text", "packed"])
def test_a_refused_input_is_one_however_it_arrives(error):
    assert classify_error(error) == ErrorCode.INPUT_REJECTED


@pytest.mark.parametrize("spawned", [False, True])
def test_this_process_s_own_socket_errors_are_transient(spawned):
    refused = _sdk("MaxRetryError", "Max retries exceeded", "urllib3.exceptions")
    for error in (ConnectionResetError("reset"), refused):
        assert classify_error(error, spawned=spawned) == ErrorCode.TRANSIENT


def test_an_os_error_before_the_spawn_is_a_socket_s():
    error = OSError(113, "No route to host")
    assert classify_error(error) == ErrorCode.TRANSIENT and classify_error(error, spawned=True) == ErrorCode.INTERNAL


def test_a_timeout_of_the_container_ends_the_wait():
    engine, fake = adapter()
    fake.account(TOKEN_ID).behaviour = lambda request: (2, _from_container(TimeoutError("x")))
    beats = []

    def heartbeat():
        beats.append(1)
        assert len(beats) <= 2, "still waiting for a call that has ended"
        return True

    with pytest.raises(EngineError) as raised:
        engine.execute(media=b"a", suffix=".mp3", options={}, ctx=context(heartbeat=heartbeat)[0], budget_seconds=100)
    assert raised.value.code == ErrorCode.INTERNAL and len(beats) == 2  # one per poll without an output


@pytest.mark.parametrize("name", ["AuthError", "NotFoundError", "ServiceError", "ConnectionError"])
def test_an_sdk_type_raised_in_the_container_is_the_container_s(name):
    assert classify_error(_from_container(_sdk(name, "x")), spawned=True) == ErrorCode.INTERNAL


@pytest.mark.parametrize("opening, code", [
    ("Get from url failed with status 404", ErrorCode.INTERNAL),
    ("Get from url failed with status 503", ErrorCode.TRANSIENT),
    ("Put to url https://x failed with status 403", ErrorCode.INTERNAL),
    ("Put to url https://x failed with status 429", ErrorCode.TRANSIENT),
    ("Error when completing multipart upload: 500", ErrorCode.TRANSIENT),
    ("Error when completing multipart upload: 400", ErrorCode.INTERNAL),
])
def test_only_the_status_of_the_blob_storage_is_read(opening, code):
    texts = [*TEXTS, "failed with status 503", "failed with status 404"]
    assert {classify_error(_sdk("ExecutionError", f"{opening}\n{text}")) for text in texts} == {code}


def test_which_errors_prove_that_the_call_ended():
    packed = "Could not deserialize remote exception due to x"
    for error in (_from_container(ValueError("x")), _from_container(_sdk("AuthError")), _sdk("RemoteError"),
                  _sdk("ExecutionError", packed), _sdk("FunctionTimeoutError"), _sdk("OutputExpiredError"),
                  _sdk("InternalFailure")):
        assert proves_the_call_ended(error), repr(error)
    for error in (_sdk("AuthError"), _sdk("NotFoundError"), _sdk("InternalError"), _sdk("ExecutionError", "x"),
                  _sdk("ServiceError"), ValueError("x")):
        assert not proves_the_call_ended(error), repr(error)


def test_which_errors_are_about_reaching_the_provider():
    def lost(error):
        return is_a_lost_connection(error, classify_error(error, spawned=True))

    for error in (_sdk("ServiceError"), _sdk("InternalError"), _sdk("InternalError", "deadline exceeded"),
                  _sdk("ResourceExhaustedError"), _sdk("Error", "too many requests"), ConnectionResetError("x")):
        assert lost(error), repr(error)
    for error in (_sdk("ResourceExhaustedError", "Workspace spending limit reached"), _sdk("InternalFailure"),
                  _from_container(_sdk("InternalError")), _from_container(ConnectionError("x")), _sdk("AuthError"),
                  _sdk("FunctionTimeoutError"), ValueError("x")):
        assert not lost(error), repr(error)


def test_an_engine_error_keeps_its_code():
    assert classify_error(EngineError(ErrorCode.LOST, "x")) == ErrorCode.LOST


_REAL_SDK = """
import aiohttp, asyncio, modal
from modal._serialization import serialize
from modal._traceback import extract_traceback
from modal._utils.function_utils import _process_result
from modal_proto import api_pb2
from workers.engines.adapters.modal_errors import classify_error

names = {names!r}
assert not [n for n in names if getattr(modal.exception, n).__module__ != "modal.exception"]
for name in ("ClientConnectorError", "ClientOSError", "ClientConnectionResetError", "ConnectionTimeoutError"):
    assert issubclass(getattr(aiohttp, name, None) or getattr(aiohttp.client_exceptions, name), OSError), name

def arrive(exc, data, traceback):
    result = api_pb2.GenericResult(status=api_pb2.GenericResult.GENERIC_STATUS_FAILURE, exception=repr(exc))
    if data:
        result.data = serialize(exc)
    if traceback:
        try:
            raise exc
        except Exception as raised:
            tb, lines = extract_traceback(raised, "task")
        result.serialized_tb, result.tb_line_cache = serialize(tb), serialize(lines)
    try:
        asyncio.run(_process_result(result, api_pb2.DATA_FORMAT_PICKLE, None, None))
    except Exception as error:
        return error

for data, traceback in ((True, True), (True, False), (False, False)):
    error = arrive(ValueError("too many requests"), data, traceback)
    assert classify_error(error, spawned=True) == "INTERNAL", repr(error)
    assert hasattr(error, "__line_cache__") is traceback
unknown = api_pb2.GenericResult(status=api_pb2.GenericResult.GENERIC_STATUS_FAILURE, traceback="too many requests",
                                data=b"\\x80\\x04cnot_here.mod\\nBoom\\n.")
try:
    asyncio.run(_process_result(unknown, api_pb2.DATA_FORMAT_PICKLE, None, None))
except modal.exception.ExecutionError as error:
    assert "too many requests" in str(error) and classify_error(error, spawned=True) == "INTERNAL", str(error)
print("ok")
"""


@pytest.mark.skipif(importlib.util.find_spec("modal") is None, reason="the provider's SDK is not installed")
def test_the_real_sdk_raises_what_these_tests_assume():
    code = _REAL_SDK.format(names=sorted({name for name, *_ in BY_TYPE + BY_TEXT}))
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "ok", done.stderr[-2000:]
