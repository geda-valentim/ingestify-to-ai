"""
What went wrong in a Modal call: exception -> ErrorCode (spec 0003, Appendix J).

Where the exception comes from decides which codes it can give:

- the provider (the SDK's own types and its transport's): every code. The type decides;
  the text only tells apart what the SDK has no type for, such as a spending limit;
- our code in the container: INPUT_REJECTED or INTERNAL. It arrives with its original
  type, or as text in a RemoteError / ExecutionError when the SDK cannot rebuild it;
- this process: a socket is TRANSIENT (the media file is read, and refused, by the adapter).
"""

import re
import traceback

from workers.engines.base import EngineError, ErrorCode
from workers.engines.modal_apps import protocol

_QUOTA = re.compile(r"spending limit|billing cycle|budget|workspace\b.*\bdisabled|is disabled|out of credit|"
                    r"payment (?:required|failed)|plan limit", re.I)
_AUTH = re.compile(r"invalid token|token .{0,40}(?:invalid|revoked|expired|not found)|unauthenticated|"
                   r"unauthori[sz]ed|authentication failed|bad credentials|token_id|token secret", re.I)
_NOT_DEPLOYED = re.compile(r"not found|no such app|has not been deployed|not deployed|does not exist", re.I)
_CAPACITY = re.compile(r"rate.?limit|too many requests|capacity|no (?:available )?gpus?|resource exhausted", re.I)
_TIMEOUT = re.compile(r"timed? ?out|deadline exceeded|timeout", re.I)
_TRANSIENT = re.compile(r"unavailable|connection (?:reset|refused|error|closed)|temporarily|try again", re.I)

# These types need no text
_BY_TYPE = {
    "FunctionTimeoutError": ErrorCode.TIMEOUT,
    "OutputExpiredError": ErrorCode.LOST,
    "NotFoundError": ErrorCode.NOT_DEPLOYED,
    "InternalFailure": ErrorCode.INTERNAL,
    # The transport's own ways to lose a connection that are not an OSError
    "ServerDisconnectedError": ErrorCode.TRANSIENT,
    "ClientPayloadError": ErrorCode.TRANSIENT,
    "StreamTerminatedError": ErrorCode.TRANSIENT,
    "ClientConnectionError": ErrorCode.TRANSIENT,
}
# SDK types that stand for a container's exception and carry its text
_CONTAINER_TEXT = ("RemoteError", "SerializationError")
_PROVIDER_PACKAGES = ("modal", "grpclib", "aiohttp")
# How modal._utils.function_utils._process_result opens the text of a packed exception
_PACKED = ("Could not deserialize remote exception", "Got remote exception of incorrect type")
# How modal._utils.blob_utils opens a refusal of the blob storage: the rest is the storage's answer
_BLOB_STORAGE = ("Get from url failed", "Put to url", "Error when completing multipart upload")
_BLOB_BUSY = re.compile(r"(?:(?:Get from url|Put to url \S+) failed with status"
                        r"|Error when completing multipart upload:) (?:429|5\d\d)\b")


def _package(exc: BaseException) -> str:
    return (type(exc).__module__ or "").partition(".")[0]


def _rebuilt(exc: BaseException) -> bool:
    return hasattr(exc, "__line_cache__")  # set by the SDK on a container's exception (append_modal_tb)


def from_provider(exc: BaseException) -> bool:
    """Raised here by the SDK or its transport, and not a container's exception packed in one of its types"""
    if _rebuilt(exc) or _package(exc) not in _PROVIDER_PACKAGES:
        return False
    name = type(exc).__name__
    return name not in _CONTAINER_TEXT and not (name == "ExecutionError" and str(exc).startswith(_PACKED))


def _transport_tripped(exc: BaseException) -> bool:
    """
    The transport used a connection that was already closing: h2 refuses with its own types,
    and grpclib runs into a bare error, its own or of the TLS transport it writes to
    """
    if _rebuilt(exc):
        return False
    if _package(exc) == "h2":
        return True
    raised_in = [str(frame.f_globals.get("__name__")).partition(".")[0]
                 for frame, _ in traceback.walk_tb(exc.__traceback__)]
    return (type(exc) in (AttributeError, AssertionError) and "grpclib" in raised_in
            and raised_in[-1] in ("grpclib", "h2", "asyncio"))


def classify_error(exc: BaseException, *, spawned: bool = False) -> str:
    """`spawned`: raised while waiting for the call, so it may be the container's"""
    if isinstance(exc, EngineError):
        return exc.code
    name = type(exc).__name__
    if protocol.INPUT_REJECTED_PREFIX in str(exc) or name in ("InputRejected", "RequestSizeError"):
        return ErrorCode.INPUT_REJECTED
    if _transport_tripped(exc):
        return ErrorCode.TRANSIENT
    if from_provider(exc):
        if isinstance(exc, OSError):  # the transport's connection errors (media and results travel as blobs)
            return ErrorCode.TRANSIENT
        if name == "ExecutionError" and str(exc).startswith(_BLOB_STORAGE):
            return ErrorCode.TRANSIENT if _BLOB_BUSY.match(str(exc)) else ErrorCode.INTERNAL
        return _BY_TYPE.get(name) or _by_text(name, f"{name}: {exc}")
    own_io = ConnectionError if spawned else OSError
    if not _rebuilt(exc) and (isinstance(exc, own_io) or _package(exc) == "urllib3"):
        return ErrorCode.TRANSIENT
    return ErrorCode.INTERNAL


def _by_text(name: str, text: str) -> str:
    if _QUOTA.search(text):
        return ErrorCode.QUOTA_EXHAUSTED
    if name in ("AuthError", "PermissionDeniedError") or _AUTH.search(text):
        return ErrorCode.AUTH
    if name in ("InvalidError", "ExecutionError") and _NOT_DEPLOYED.search(text):
        return ErrorCode.NOT_DEPLOYED
    if name == "ResourceExhaustedError" or _CAPACITY.search(text):
        return ErrorCode.CAPACITY
    if name in ("ConnectionError", "ClientClosed", "ServiceError") or _TRANSIENT.search(text):
        return ErrorCode.TRANSIENT
    if _TIMEOUT.search(text):
        return ErrorCode.TIMEOUT
    return ErrorCode.INTERNAL


def is_a_lost_connection(exc: BaseException, code: str) -> bool:
    """`exc`, classified as `code`, is about reaching the provider: it says nothing about the call"""
    if code in (ErrorCode.TRANSIENT, ErrorCode.CAPACITY):  # CAPACITY: too many requests
        return True
    return (type(exc).__name__ == "InternalError" and from_provider(exc)
            and code in (ErrorCode.INTERNAL, ErrorCode.TIMEOUT))


def proves_the_call_ended(exc: BaseException) -> bool:
    """The container's own error, or what the SDK raises for a finished call; anything else may leave it running"""
    name = type(exc).__name__
    return (_rebuilt(exc) or name in _CONTAINER_TEXT
            or name in ("FunctionTimeoutError", "OutputExpiredError", "InternalFailure")
            or (name == "ExecutionError" and str(exc).startswith(_PACKED)))


def is_wait_timeout(exc: BaseException) -> bool:
    """FunctionCall.get(timeout=...) found no output yet: neither the function's own timeout nor its answer"""
    name = type(exc).__name__
    if _rebuilt(exc) or name in ("FunctionTimeoutError", "OutputExpiredError"):
        return False
    return isinstance(exc, TimeoutError) or name == "TimeoutError"
