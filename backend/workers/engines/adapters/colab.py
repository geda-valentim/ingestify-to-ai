"""
The Colab adapter (spec 0026): worker-remote's only door to Google Colab.

Built per engine with its opened credentials (client_id, client_secret,
refresh_token of an authorized_user login), held only in this object. Two
transports, picked by config["colab"]["transport"]:

    kernel (default)  colab_cli.client.Client for the session (assign, unassign,
                      list, ccu-info) and colab_cli.runtime.ColabRuntime for code: one
                      Jupyter websocket kept open for the whole session, one execution
                      per block (§4.4). The credentials are built in memory (never a
                      file). Only these two classes are used: colab_cli.common,
                      commands/* and auth.get_credentials exit the process, use the
                      keyring, write ~/.config and read process-wide variables
    cli (plan B)      the `colab` CLI per call (new, exec -f, stop, usage) with
                      `--auth adc`: the authorized_user JSON is written to a 0600 file
                      in a 0700 directory for the length of each call only, and the
                      CLI's session state lives in a private directory of the engine

Both import colab_cli lazily: the API and worker-dispatch images do not have it.
Session names always start with ingestify-<slug>- and only sessions this engine
recorded are ever stopped (CA8); nothing here can stop every session (`--all`).

Also the engine's view for the shared remote tasks: test_connection() (no
session), provider_spend() (what the manager last attributed from `colab usage`),
cancel() (a block stops on its own deadline: nothing to send), lookup_attempt().
"""

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from shared.engines import colab
from shared.engines.redact import redact, register_secret
from workers.engines import colab_runner
from workers.engines.base import EngineError, ErrorCode, HealthReport

logger = logging.getLogger(__name__)

# What the session installs on top of the Colab torch (measured 2026-12-14: 4 s on a T4)
PINS = ("transformers==5.24.1", "tokenizers==0.23.3", "safetensors==0.8.0", "huggingface_hub==1.33.0")
TOKEN_URI = "https://oauth2.googleapis.com/token"
CREDENTIAL_FIELDS = ("client_id", "client_secret", "refresh_token")
# A proxy token this close to its expiry is renewed (and the websocket reopened) before a block
TOKEN_REFRESH_MARGIN_SECONDS = 300
BOOTSTRAP_TIMEOUT_SECONDS = 900
PING_TIMEOUT_SECONDS = 60
_HERE = Path(__file__).resolve().parent.parent


def _source(name: str) -> bytes:
    return (_HERE / name).read_bytes()


def fingerprint() -> str:
    """What a session runs: florence_core + colab_runner + the pins (as a Modal app's fingerprint)"""
    digest = hashlib.sha256()
    for name in ("florence_core.py", "colab_runner.py"):
        digest.update(name.encode() + b"\0" + _source(name) + b"\0")
    digest.update(json.dumps({"pins": PINS, "protocol": colab_runner.PROTOCOL_VERSION}).encode())
    return digest.hexdigest()


class RemoteCellError(RuntimeError):
    """The cell ran and raised (its class name and a bounded message, never the output)"""


class SessionLost(RuntimeError):
    """The websocket or the kernel went away mid-execution"""


@dataclass
class Handle:
    """One open session, as the manager holds it (the token is never persisted)"""
    name: str
    nbh: str
    endpoint: str
    url: str = ""
    token: str = ""
    token_expires_unix: float = 0.0
    kernel_id: Optional[str] = None
    runtime: Any = None
    extra: Dict[str, Any] = field(default_factory=dict)


def classify(exc: BaseException) -> Tuple[str, str]:
    """(ErrorCode, bounded detail) of a Colab failure"""
    name = type(exc).__name__
    detail = redact(f"{name}: {exc}")[:300]
    if name == "TooManyAssignmentsError":
        return ErrorCode.CAPACITY, detail
    if name == "RefreshError":
        return ErrorCode.AUTH, detail
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return ErrorCode.AUTH, detail
    if status == 400:
        return ErrorCode.CAPACITY, detail  # accelerator refused: no entitlement or quota right now
    if status in (412, 429, 502, 503, 504) or name in ("ReadTimeout", "ConnectTimeout", "ConnectionError"):
        return ErrorCode.CAPACITY, detail
    if isinstance(exc, (SessionLost, TimeoutError)):
        return ErrorCode.TRANSIENT, detail
    if isinstance(exc, EngineError):
        return exc.code, exc.detail
    return ErrorCode.INTERNAL, detail


def _payload(outputs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The emitted result among a cell's outputs; an error output raises RemoteCellError"""
    for out in outputs:
        if out.get("output_type") == "error":
            raise RemoteCellError(f"{out.get('ename', 'Error')}: {redact(str(out.get('evalue', '')))[:300]}")
    for out in outputs:
        data = out.get("data") or {}
        if colab_runner.MIME_TYPE in data:
            return colab_runner.decode(data[colab_runner.MIME_TYPE])
    raise RemoteCellError("the cell emitted no result")


def bootstrap_code(cli: bool = False) -> str:
    """The session's first cell: the two files, the pins, the model - and nothing printed"""
    files = {name: base64.b64encode(_source(name)).decode()
             for name in ("florence_core.py", "colab_runner.py")}
    return "\n".join([
        "import base64 as _b, json as _j, os as _o, subprocess as _s, sys as _y",
        f"_d = {colab_runner.install_dir()!r}",
        "_o.makedirs(_d, exist_ok=True)",
        # No progress bars on stdout; no lookup of an HF_TOKEN in the Colab UI vault (it times
        # out outside the UI: seen in the live smoke of 2026-12-14); the model is public
        "_o.environ.update(HF_HUB_DISABLE_PROGRESS_BARS='1', HF_HUB_DISABLE_IMPLICIT_TOKEN='1', "
        "TRANSFORMERS_VERBOSITY='error')",
        f"for _n, _c in {files!r}.items():",
        "    open(_o.path.join(_d, _n), 'wb').write(_b.b64decode(_c))",
        f"_p = _s.run([_y.executable, '-m', 'pip', 'install', '-q', *{list(PINS)!r}], capture_output=True, text=True)",
        "if _p.returncode:",
        "    raise RuntimeError('pip install failed: ' + _p.stderr[-400:])",
        "_y.path.insert(0, _d) if _d not in _y.path else None",
        "import colab_runner as _icr",
        "_info = _icr.load()",
        f"_info['fingerprint'] = {fingerprint()!r}",
        "_icr.FINGERPRINT = _info['fingerprint']",
        f"_icr.emit({{'bootstrap': _info}}, cli={cli!r})",
    ])


NOT_LOADED = "INGESTIFY_NOT_LOADED"


def ping_code(cli: bool = False) -> str:
    """Is this engine's runner still loaded in the kernel (a reconnect, an adoption)? Raises NOT_LOADED if not"""
    return "\n".join([
        "import sys as _y",
        f"_d = {colab_runner.install_dir()!r}",
        "try:",
        "    _y.path.insert(0, _d) if _d not in _y.path else None",
        "    import colab_runner as _icr",
        "except ImportError:",
        f"    raise RuntimeError({NOT_LOADED!r})",
        f"_icr.emit({{'loaded': _icr.loaded(), 'fingerprint': getattr(_icr, 'FINGERPRINT', None)}}, cli={cli!r})",
    ])


def block_code(block: Dict[str, Any], cli: bool = False) -> str:
    return "\n".join([
        "import colab_runner as _icr",
        f"_icr.emit(_icr.run_encoded({colab_runner.encode(block)!r}), cli={cli!r})",
    ])


# --- kernel transport --------------------------------------------------------------------------


class KernelTransport:
    """colab_cli.client.Client + colab_cli.runtime.ColabRuntime (the pinned 0.8.1 internals)"""
    cli = False

    def __init__(self, credentials: Dict[str, str]):
        self._credentials = credentials
        self._client = None

    def client(self):
        if self._client is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2.credentials import Credentials
            from colab_cli.client import Client, Prod

            # No scopes on the refresh: the token gets exactly what the owner consented to
            creds = Credentials(token=None, refresh_token=self._credentials["refresh_token"],
                                client_id=self._credentials["client_id"],
                                client_secret=self._credentials["client_secret"], token_uri=TOKEN_URI)
            self._client = Client(Prod(), AuthorizedSession(creds), use_public_api=False, settings_store=None)
        return self._client

    @staticmethod
    def _enums(gpu: str):
        from colab_cli.client import Accelerator, Shape, Variant
        return Variant.GPU, Accelerator(gpu), Shape.STANDARD

    def assign(self, name: str, nbh: str, gpu: str) -> Handle:
        variant, accelerator, shape = self._enums(gpu)
        res = self.client().assign(uuid.UUID(nbh), variant=variant, accelerator=accelerator, shape=shape)
        info = res.runtime_proxy_info
        register_secret(info.token)
        return Handle(name=name, nbh=nbh, endpoint=res.endpoint, url=info.url, token=info.token,
                      token_expires_unix=time.time() + float(info.token_expires_in_seconds or 0))

    def find(self, nbh: str, gpu: str) -> Optional[str]:
        """The endpoint already assigned to this notebook hash (a crash between assign and record), or None"""
        from colab_cli.client import Assignment
        variant, accelerator, shape = self._enums(gpu)
        res = self.client()._get_assignment(uuid.UUID(nbh), variant, accelerator, shape)  # a GET: never assigns
        return res.endpoint if isinstance(res, Assignment) else None

    def assigned(self) -> Optional[Set[str]]:
        return {a.endpoint for a in self.client().list_assignments()}

    def refresh(self, handle: Handle) -> bool:
        """A fresh proxy token for the session; False when its assignment is gone"""
        for a in self.client().list_assignments():
            if a.endpoint == handle.endpoint:
                info = a.runtime_proxy_info
                register_secret(info.token)
                handle.url, handle.token = info.url, info.token
                handle.token_expires_unix = time.time() + float(info.token_expires_in_seconds or 0)
                return True
        return False

    def connect(self, handle: Handle) -> None:
        from colab_cli.runtime import ColabRuntime

        if handle.runtime is not None:
            self.disconnect(handle)
        if handle.token_expires_unix and handle.token_expires_unix - time.time() < TOKEN_REFRESH_MARGIN_SECONDS:
            if not self.refresh(handle):
                raise SessionLost("the session's assignment is gone")

        def started(kernel_id):
            handle.kernel_id = kernel_id

        handle.runtime = ColabRuntime(handle.url, handle.token, session_name=handle.name, history=None,
                                      kernel_id=handle.kernel_id, on_kernel_started=started)
        handle.runtime.kernel_client  # opens the websocket (and the kernel, on a new session)

    def execute(self, handle: Handle, code: str, timeout: float) -> Dict[str, Any]:
        if handle.runtime is None or (handle.token_expires_unix
                                      and handle.token_expires_unix - time.time() < TOKEN_REFRESH_MARGIN_SECONDS):
            self.connect(handle)
        try:
            outputs = handle.runtime.execute_code(code, timeout=timeout)
        except TimeoutError:
            raise
        except RuntimeError as e:  # "Connection was lost." / "Kernel dead before the code finished."
            raise SessionLost(str(e)[:200]) from None
        return _payload(outputs)

    def disconnect(self, handle: Handle) -> None:
        runtime, handle.runtime = handle.runtime, None
        if runtime is not None:
            try:
                runtime.stop(shutdown_kernel=False)
            except Exception:
                pass

    def unassign(self, handle_or_endpoint) -> None:
        endpoint = handle_or_endpoint.endpoint if isinstance(handle_or_endpoint, Handle) else handle_or_endpoint
        if isinstance(handle_or_endpoint, Handle):
            self.disconnect(handle_or_endpoint)
        self.client().unassign(endpoint)

    def usage(self) -> Tuple[float, float, int]:
        info = self.client().get_consumption_user_info()
        return float(info.paid_compute_units_balance), float(info.consumption_rate_hourly), int(info.assignments_count)


# --- CLI transport (plan B) -------------------------------------------------------------------


class CliTransport:
    """The `colab` CLI per call, `--auth adc` with a short-lived 0600 credentials file"""
    cli = True
    BALANCE = re.compile(r"Current balance:\s*([\d.]+)")
    RATE = re.compile(r"Usage rate:\s*([\d.]+)")
    COUNT = re.compile(r"Active assignments:\s*(\d+)")

    def __init__(self, credentials: Dict[str, str], state_dir: str, runner=subprocess.run):
        self._credentials = credentials
        self._state_dir = state_dir  # HOME of the CLI: its sessions.json (0700)
        self._run = runner

    def _call(self, args: List[str], timeout: float) -> str:
        os.makedirs(self._state_dir, mode=0o700, exist_ok=True)
        secret_dir = tempfile.mkdtemp(prefix="colab-adc-")  # 0700
        try:
            path = os.path.join(secret_dir, "adc.json")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump({"type": "authorized_user", **{k: self._credentials[k] for k in CREDENTIAL_FIELDS}}, f)
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self._state_dir,
                   "GOOGLE_APPLICATION_CREDENTIALS": path, "LANG": "C.UTF-8"}
            done = self._run([sys.executable, "-m", "colab_cli.cli", "--auth", "adc", *args], env=env,
                             capture_output=True, text=True, timeout=timeout)
        finally:
            shutil.rmtree(secret_dir, ignore_errors=True)
        if done.returncode != 0:
            raise RemoteCellError(f"colab {args[0]} exited {done.returncode}: {redact(done.stderr or '')[-300:]}")
        return done.stdout or ""

    def _sessions(self) -> Dict[str, Any]:
        try:
            return json.loads(Path(self._state_dir, ".config/colab-cli/sessions.json").read_text())
        except (OSError, ValueError):
            return {}

    def assign(self, name: str, nbh: str, gpu: str) -> Handle:
        self._call(["new", "-s", name, "--gpu", gpu], timeout=900)
        entry = self._sessions().get(name) or {}
        if not entry.get("endpoint"):
            raise RemoteCellError("colab new left no session record")
        return Handle(name=name, nbh=nbh, endpoint=entry["endpoint"])

    def find(self, nbh: str, gpu: str) -> Optional[str]:
        return None  # the CLI names its own notebook hash: the session record is the only trace

    def assigned(self) -> Optional[Set[str]]:
        return None  # unknown: stop() of a recorded endpoint is tried anyway

    def refresh(self, handle: Handle) -> bool:
        return True  # the CLI refreshes its own tokens

    def connect(self, handle: Handle) -> None:
        """Nothing kept open: every execution is a CLI call"""

    def execute(self, handle: Handle, code: str, timeout: float) -> Dict[str, Any]:
        work = tempfile.mkdtemp(prefix="colab-cell-")
        try:
            cell = os.path.join(work, "cell.py")
            Path(cell).write_text(code)
            out = self._call(["exec", "-s", handle.name, "--timeout", str(int(timeout)), "-f", cell],
                             timeout=timeout + 60)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        for line in out.splitlines():
            if line.startswith(colab_runner.CLI_MARKER):
                return colab_runner.decode(line[len(colab_runner.CLI_MARKER):].strip())
        raise RemoteCellError("the cell emitted no result")

    def disconnect(self, handle: Handle) -> None:
        pass

    def unassign(self, handle_or_endpoint) -> None:
        target = handle_or_endpoint.name if isinstance(handle_or_endpoint, Handle) else handle_or_endpoint
        self._call(["stop", "-s", target], timeout=120)  # one session, by name or endpoint: never --all

    def usage(self) -> Tuple[float, float, int]:
        out = self._call(["usage"], timeout=60)
        balance, rate, count = self.BALANCE.search(out), self.RATE.search(out), self.COUNT.search(out)
        if not (balance and rate and count):
            raise RemoteCellError("colab usage: unexpected output")
        return float(balance.group(1)), float(rate.group(1)), int(count.group(1))


# --- the adapter ---------------------------------------------------------------------------------


def state_dir(engine_id: str) -> str:
    return os.path.join(tempfile.gettempdir(), "ingestify-colab", re.sub(r"[^A-Za-z0-9_-]", "_", engine_id))


class ColabAdapter:
    type_name = "colab"

    def __init__(self, snapshot: Dict[str, Any], credentials: Dict[str, str]):
        missing = [k for k in CREDENTIAL_FIELDS if not (credentials or {}).get(k)]
        if missing:
            raise EngineError(ErrorCode.AUTH, f"the colab credentials lack {', '.join(missing)}")
        self.snapshot = snapshot
        self.engine_id = snapshot.get("id")
        self.slug = snapshot.get("slug") or ""
        self.config = snapshot.get("config") or {}
        self.settings = colab.settings(self.config)
        if self.settings.transport == "cli":
            self.transport = CliTransport(credentials, state_dir(self.engine_id or self.slug))
        else:
            self.transport = KernelTransport(credentials)

    def for_feature(self, feature: str):
        return self

    # --- session names (CA8) -------------------------------------------------------------

    def new_name(self, now: Optional[datetime] = None) -> str:
        # Seconds and a random suffix: the name identifies the session in the ledger (container_id),
        # and two sessions may open in the same minute
        return f"{colab.session_prefix(self.slug)}{(now or datetime.utcnow()):%Y%m%d%H%M%S}-{uuid.uuid4().hex[:4]}"

    def owns(self, name: Optional[str]) -> bool:
        return colab.owns(self.slug, name)

    # --- the shared remote tasks -----------------------------------------------------------

    def test_connection(self) -> HealthReport:
        """Credentials and account, without opening a session: the assignments and the CU balance"""
        checked = datetime.utcnow().isoformat()
        try:
            balance, rate, count = self.transport.usage()
            if self.transport.assigned() is None and not self.transport.cli:
                raise EngineError(ErrorCode.INTERNAL, "the assignments could not be listed")
        except Exception as e:  # noqa: BLE001
            code, detail = classify(e)
            return HealthReport(False, code, detail, checked_at=checked)
        if balance <= 0:
            return HealthReport(False, ErrorCode.QUOTA_EXHAUSTED, "the account has no compute units left",
                                checked_at=checked)
        return HealthReport(True, None, f"balance {balance:.1f} CU, account rate {rate:.2f} CU/h, "
                                        f"{count} active session(s) on the account", checked_at=checked)

    def provider_spend(self, start: date, end: date) -> Decimal:
        """
        What the manager attributed to this engine from `colab usage` in the period (CA13):
        the account's balance moves with other projects and the monthly top-up, so only
        the drops seen while this engine's session ran count (workers/engines/colab_session.py)
        """
        tracked = (self.config.get("colab_usage") or {})
        if tracked.get("period") != start.isoformat():
            return Decimal("0")
        consumed = Decimal(str(tracked.get("consumed_cu") or 0))
        return colab.round_down(consumed * self.settings.usd_per_cu)

    def cancel(self, call_id: Optional[str], attempt_key: Optional[str]) -> None:
        """A block runs under its own deadline in the session: there is no call to cancel"""
        logger.info(f"[ENGINES] colab {self.slug}: cancel of {call_id} ignored (the block's deadline stops it)")

    def lookup_attempt(self, attempt_key: str) -> Dict[str, Any]:
        return {}
