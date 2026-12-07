"""
The Modal apps, one per feature that runs remotely (vision-remote, F1).

Each feature has its own deployed app, wire protocol and fingerprint inputs, so
adding one never changes what another ships: the Whisper app's names, protocol
and SOURCE_FILES below are exactly what was deployed before this registry
existed (tests/test_modal_app_registry.py pins them).

This module is not shipped into any image (it is in no app's source files) and
does not import `modal`; the API, the dispatcher and worker-remote may import it.
"""

from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict, List, Optional

from workers.engines.modal_apps import files, protocol


@dataclass(frozen=True)
class ModalApp:
    feature: str
    app_name: str  # `modal deploy --name`
    cls_name: str  # the GPU class
    method: str  # the class method one attempt spawns
    module: str  # the deploy target, `modal deploy -m`
    protocol: ModuleType  # build_request / parse_response / attempt_entry / cancel_entry / PROTOCOL_VERSION
    state_dict: str  # attempt and cancel entries, the recorded deploy
    live_queue: Optional[str]  # live captions; None = the feature has none
    model: Dict[str, str]  # what the deploy spec records as the model
    # Hashed by the fingerprint, in this order: the shipped sources, then the requirements
    fingerprint_files: List[Path] = field(default_factory=list)
    # Usage.units of a finished attempt, from the validated (result, reported usage)
    units: Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]] = lambda result, reported: {}
    capabilities: tuple = ()  # what meta() announces, unless the deploy spec says more (WhisperX)
    meta_function: str = "meta"
    deployment_key: str = "deployment"


def _whisper_units(result: Dict[str, Any], reported: Dict[str, Any]) -> Dict[str, Any]:
    return {"media_seconds": result["duration"], "gpu": reported["gpu"], "model": reported["model"],
            "compute_type": reported["compute_type"], "fingerprint": reported["fingerprint"]}


WHISPER = ModalApp(
    feature="transcription",
    app_name=protocol.APP_NAME,
    cls_name=protocol.CLS_NAME,
    method="transcribe",
    module="workers.engines.modal_apps.whisper_app",
    protocol=protocol,
    state_dict=protocol.STATE_DICT,
    live_queue=protocol.LIVE_QUEUE,
    model={"repo": protocol.MODEL_REPO, "revision": protocol.MODEL_REVISION, "compute_type": protocol.COMPUTE_TYPE},
    fingerprint_files=list(files.SOURCE_FILES) + [files.REQUIREMENTS_IN, files.LOCK_FILE, files.WHISPERX_LOCK],
    units=_whisper_units,
    capabilities=("faster-whisper",),
    meta_function=protocol.META_FUNCTION,
    deployment_key=protocol.DEPLOYMENT_KEY,
)

# The vision app ("ingestify-vision", T4) is registered here by the slice that ships it
APPS: Dict[str, ModalApp] = {WHISPER.feature: WHISPER}


def app_for(feature: str) -> ModalApp:
    try:
        return APPS[feature]
    except KeyError:
        raise ValueError(f"No Modal app serves {feature!r}; Modal apps exist for {', '.join(sorted(APPS))}") from None
