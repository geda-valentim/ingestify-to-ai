"""
A fake `modal` module for the remote engine tests (spec 0003, slice 4a): the
surface ModalAdapter uses (Client.from_credentials, Cls/Function/Dict.from_name
with client=, FunctionCall.from_id/get/cancel, the exception classes), per
account and without any network. Each account has its own state Dict, deploy
flag and calls; a call's behaviour is scripted by `account.behaviour(request)`.
"""

from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

from workers.engines.modal_apps import docling_protocol, faces_protocol, protocol, vision_protocol


class _Exc:
    class Error(Exception):
        pass

    class AuthError(Error):
        pass

    class NotFoundError(Error):
        pass

    class ResourceExhaustedError(Error):
        pass

    class FunctionTimeoutError(Error):
        pass

    class OutputExpiredError(Error):
        pass

    class ConflictError(Error):
        pass


for _cls in vars(_Exc).values():
    if isinstance(_cls, type):
        _cls.__module__ = "modal.exception"  # the adapter tells the SDK's errors by where they are defined


def response_for(request, *, exec_seconds=100.0, cold=12.0, container="ta-container-1", started=None, text="olá mundo"):
    started = started if started is not None else 1_000.0
    result = {
        "text": text, "segments": [{"start": 0.0, "end": 2.0, "text": text}], "language": "pt",
        "language_probability": 0.98, "duration": 600.0, "word_count": len(text.split()), "char_count": len(text),
        "model": "turbo", "provider": "faster-whisper",
    }
    usage = {"exec_started_unix": started, "exec_ended_unix": started + exec_seconds, "exec_seconds": exec_seconds,
             "cold_start_seconds": cold, "container_id": container, "gpu": "L4", "model": "turbo",
             "compute_type": "float16", "fingerprint": "f" * 64, "protocol": protocol.PROTOCOL_VERSION}
    return protocol.build_response(result, usage)


def vision_response_for(request, *, exec_seconds=3.0, cold=2.0, container="ta-vision-1", started=None,
                        error=None, description="a cat on a mat"):
    """A finished ingestify-vision call answering every image of `request`; `error` = (code, message)"""
    started = started if started is not None else 1_000.0
    images = []
    for image in request["images"]:
        entry = {"id": image["id"], "operation": image["operation"]}
        if error is not None:
            entry.update(ok=False, error={"code": error[0], "message": error[1]})
        elif image["operation"] == "describe":
            entry.update(ok=True, output={"description": description, "task": request["options"].get(
                "caption_task", "<MORE_DETAILED_CAPTION>"), "width": 4, "height": 3, "duration_ms": 900})
        else:
            entry.update(ok=True, output={"text": "HELLO", "lines": [
                {"text": "HELLO", "quad_box": [0, 0, 4, 0, 4, 1, 0, 1], "bbox": [0, 0, 4, 1]}],
                "width": 4, "height": 3, "duration_ms": 900})
        images.append(entry)
    result = {"images": images, "model": vision_protocol.MODEL_REPO, "revision": vision_protocol.MODEL_REVISION}
    usage = {"exec_started_unix": started, "exec_ended_unix": started + exec_seconds, "exec_seconds": exec_seconds,
             "cold_start_seconds": cold, "container_id": container, "gpu": "T4", "model": vision_protocol.MODEL_NAME,
             "compute_type": "float16", "fingerprint": "v" * 64, "images": len(images),
             "protocol": vision_protocol.PROTOCOL_VERSION}
    return vision_protocol.build_response(result, usage)


def docling_response_for(request, *, exec_seconds=0.6, cold=0.0, container="ta-docling-1", started=None,
                         error=None, markdown=None, version=docling_protocol.DOCLING_VERSION):
    """A finished ingestify-docling call for the request's page; `error` = (code, message)"""
    started = started if started is not None else 1_000.0
    parsed = docling_protocol.parse_request(request)
    title = parsed["options"]["filename"][:-len(".pdf")]
    if error is not None:
        result = {"ok": False, "page_count": 1, "docling_version": version,
                  "error": {"code": error[0], "message": error[1]}}
    else:
        text = markdown if markdown is not None else f"## {title}\n\nHello from Modal"
        result = {"ok": True, "page_count": 1, "docling_version": version, "markdown": text,
                  "metadata": {"pages": None, "words": len(text.split()), "format": "pdf",
                               "size_bytes": len(parsed["pdf"]), "title": title, "author": None}}
    usage = {"exec_started_unix": started, "exec_ended_unix": started + exec_seconds, "exec_seconds": exec_seconds,
             "cold_start_seconds": cold, "container_id": container, "gpu": "T4", "model": docling_protocol.MODEL_NAME,
             "compute_type": docling_protocol.COMPUTE_TYPE, "fingerprint": "d" * 64, "docling_version": version,
             "pages": 1, "protocol": docling_protocol.PROTOCOL_VERSION}
    return docling_protocol.build_response(result, usage)


def faces_response_for(request, *, exec_seconds=0.2, cold=1.0, container="ta-faces-1", started=None, faces=1,
                       failed=None, models=None):
    """
    A finished ingestify-faces call for the request's PNG: `faces` selected faces, and per
    face movements and expression in mode=expressions; `failed` = {task: reason_code}
    answers those steps with the local reason code instead. `models` is what the
    container loaded (default: the shipped manifest's, as the deploy recorded it).
    """
    import io

    from PIL import Image

    from workers.engines import faces_core

    started = started if started is not None else 1_000.0
    parsed = faces_protocol.parse_request(request)
    width, height = Image.open(io.BytesIO(parsed["image"])).size
    failed = dict(failed or {})
    manifest = faces_protocol.manifest()
    labels = next(m for m in manifest["models"] if m["operation"] == "face_expression_classification")["labels"]

    def answer(task, output, ms):
        if task in failed:
            return {"status": "failed", "reason_code": failed[task], "output": {}, "duration_ms": 1}
        return {"status": "succeeded", "reason_code": None, "output": output, "duration_ms": ms}

    selected = [{"bbox": [1.0, 2.0, 20.0, 22.0], "detection_confidence": 0.9,
                 "keypoints": [{"index": i, "x": 10.0, "y": 12.0, "x_normalized": 0.3, "y_normalized": 0.5}
                               for i in range(6)],
                 "face_id": f"face-{n + 1:03d}", "crop": [0, 0, 25, 24], "bbox_normalized": [0.03, 0.08, 0.6, 0.9],
                 "other_noses": []} for n in range(faces)]
    detection = answer("face_detection", {"faces": selected, "detected_count": faces, "selected_count": faces,
                                          "omitted_count": 0, "selection_limited": False, "omission_reason": None}, 10)
    steps = []
    if parsed["face_options"]["mode"] == "expressions" and detection["status"] == "succeeded":
        for face in selected:
            steps.append({"task": "face_movements", "face_id": face["face_id"], **answer("face_movements", {
                "landmarks": [{"index": i, "x": 1.0, "y": 2.0, "x_normalized": .1, "y_normalized": .2, "z": -.01,
                               "z_unit": "crop_width_relative"} for i in range(478)],
                "landmark_count": 478, "blendshapes": [{"name": "mouthSmileLeft", "score": .75}]}, 24)})
            steps.append({"task": "face_expression_classification", "face_id": face["face_id"],
                          **answer("face_expression_classification", {
                              "decision": "estimated", "label": labels[0], "best_class": labels[0], "score": .9,
                              "scores": [{"label": label, "score": (.9 if i == 0 else .1 / (len(labels) - 1))}
                                         for i, label in enumerate(labels)],
                              "score_kind": "softmax", "calibrated": False, "threshold": .5}, 77)})
    result = {"width": width, "height": height, "detection": detection, "steps": steps,
              "models": models if models is not None else faces_core.models_info(manifest)}
    usage = {"exec_started_unix": started, "exec_ended_unix": started + exec_seconds, "exec_seconds": exec_seconds,
             "cold_start_seconds": cold, "container_id": container, "gpu": None, "cpu": 2.0,
             "model": faces_protocol.MODEL_NAME, "compute_type": faces_protocol.COMPUTE_TYPE, "fingerprint": "c" * 64,
             "images": 1, "protocol": faces_protocol.PROTOCOL_VERSION}
    return faces_protocol.build_response(result, usage)


class Account:
    def __init__(self, token_id: str):
        self.token_id = token_id
        self.state: Dict[Any, Any] = {}
        self.deployed = True
        self.calls: Dict[str, "FakeCall"] = {}
        self.spawned: List[dict] = []
        self.auth_error: Optional[str] = None
        self.spawn_error: Optional[Exception] = None
        self.spawn_lost: Optional[Exception] = None  # raised once, by a spawn whose call was created
        # request -> (polls before the result, result or exception); None = never finishes
        self.behaviour: Callable[[dict], Any] = lambda request: (1, response_for(request))
        self.meta = None
        self.clock: Optional["Clock"] = None  # waiting on a call moves it forward by the timeout
        self.queues: Dict[str, List[Any]] = {}  # the live Queue, by partition (protocol 3)
        self.cleared: List[str] = []
        self.queue_error: Optional[Exception] = None
        # call -> None, run on every wait that times out: lets a test push live batches mid-call
        self.on_poll: Optional[Callable[["FakeCall"], None]] = None


class FakeCall:
    def __init__(self, account: Account, call_id: str, polls: Optional[int], outcome):
        self.account = account
        self.object_id = call_id
        self.polls_left = polls
        self.outcome = outcome
        self.cancelled = False
        self.gets: List[float] = []

    def get(self, timeout=None):
        self.gets.append(timeout)
        if self.cancelled:
            raise _Exc.Error("the call was cancelled")
        if self.polls_left is None or self.polls_left > 0:
            if self.polls_left:
                self.polls_left -= 1
            if self.account.clock is not None:
                self.account.clock.now += timeout or 0
            if self.account.on_poll is not None:
                self.account.on_poll(self)
            raise TimeoutError()
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def cancel(self, terminate_containers=False):
        self.cancelled = True


class FakeModal:
    """Stands in for the `modal` package; `accounts` is keyed by token id"""

    def __init__(self):
        self.accounts: Dict[str, Account] = {}
        self.clients: List[tuple] = []
        self.exception = _Exc
        fake = self

        class Client:
            def __init__(self, account):
                self.account = account

            @classmethod
            def from_credentials(cls, token_id, token_secret):
                fake.clients.append((token_id, token_secret))
                return cls(fake.account(token_id))

        def _check(client):
            if client.account.auth_error:
                raise _Exc.AuthError(client.account.auth_error)

        class _Dict:
            def __init__(self, client):
                self.client = client

            def hydrate(self, client=None):
                _check(self.client)
                return self

            def get(self, key, default=None):
                _check(self.client)
                return self.client.account.state.get(key, default)

            def put(self, key, value, *, skip_if_exists=False):
                _check(self.client)
                if skip_if_exists and key in self.client.account.state:
                    return False
                self.client.account.state[key] = value
                return True

        class Dict:
            @staticmethod
            def from_name(name, *, environment_name=None, create_if_missing=False, client=None):
                return _Dict(client)

        class _Method:
            def __init__(self, client, wire=protocol):
                self.client = client
                self.wire = wire  # the app's protocol: Whisper's, or ingestify-vision's

            def spawn(self, request):
                _check(self.client)
                account = self.client.account
                if not account.deployed:
                    raise _Exc.NotFoundError(f"App '{self.wire.APP_NAME}' not found")
                if account.spawn_error is not None:
                    raise account.spawn_error
                self.wire.parse_request(request)
                account.spawned.append(request)
                polls, outcome = account.behaviour(request) or (None, None)
                call = FakeCall(account, f"fc-{len(account.spawned)}", polls, outcome)
                account.calls[call.object_id] = call
                account.state.setdefault(protocol.attempt_entry(request["attempt_key"]),
                                         {"container_id": "ta-container-1", "call_id": call.object_id,
                                          "started_unix": 1_000.0})
                lost, account.spawn_lost = account.spawn_lost, None
                if lost is not None:
                    raise lost
                return call

        class _Queue:
            def __init__(self, client):
                self.client = client

            def _account(self):
                _check(self.client)
                if self.client.account.queue_error is not None:
                    raise self.client.account.queue_error
                return self.client.account

            def put(self, v, block=True, timeout=None, *, partition=None, partition_ttl=86400):
                self._account().queues.setdefault(partition, []).append(v)

            def get_many(self, n_values, block=True, timeout=None, *, partition=None):
                items = self._account().queues.get(partition, [])
                taken = items[:n_values]
                del items[:n_values]
                return taken

            def clear(self, *, partition=None, all=False):
                account = self._account()
                account.cleared.append(partition)
                account.queues.pop(partition, None)

        class Queue:
            @staticmethod
            def from_name(name, *, environment_name=None, create_if_missing=False, client=None):
                return _Queue(client)

        class Cls:
            @staticmethod
            def from_name(app, name, *, environment_name=None, client=None):
                if app == vision_protocol.APP_NAME:
                    return lambda: SimpleNamespace(run=_Method(client, vision_protocol))
                if app == docling_protocol.APP_NAME:
                    return lambda: SimpleNamespace(run=_Method(client, docling_protocol))
                if app == faces_protocol.APP_NAME:
                    return lambda: SimpleNamespace(run=_Method(client, faces_protocol))
                return lambda: SimpleNamespace(transcribe=_Method(client))

        class _Function:
            def __init__(self, client):
                self.client = client

            def hydrate(self, client=None):
                _check(self.client)
                if not self.client.account.deployed:
                    raise _Exc.NotFoundError("Function 'meta' not found")
                return self

            def remote(self):
                self.hydrate()
                return self.client.account.meta

        class Function:
            @staticmethod
            def from_name(app, name, *, environment_name=None, client=None):
                return _Function(client)

        class FunctionCall:
            @staticmethod
            def from_id(call_id, client=None):
                return client.account.calls[call_id]

        self.Client, self.Dict, self.Cls, self.Function, self.FunctionCall = Client, Dict, Cls, Function, FunctionCall
        self.Queue = Queue

    def account(self, token_id: str) -> Account:
        return self.accounts.setdefault(token_id, Account(token_id))


def tripped(error, *modules):
    """`error` with the traceback of a call through `modules`, raised in the last one (default: in grpclib)"""
    call = None
    for module in reversed(modules or ("grpclib.protocol",)):
        scope = {"__name__": module, "error": error, "call": call}
        exec("def write():\n    if call:\n        call()\n    raise error", scope)
        call = scope["write"]
    try:
        call()
    except type(error) as raised:
        return raised


class Clock:
    """time.time() stand-in that moves forward on every read"""

    def __init__(self, start=1_000.0, step=0.0):
        self.now = start
        self.step = step

    def __call__(self):
        value = self.now
        self.now += self.step
        return value
