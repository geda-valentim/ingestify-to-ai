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

from workers.engines import faces_core
from workers.engines.modal_apps import (docling_files, docling_protocol, faces_files, faces_protocol, files, protocol,
                                         vision_files, vision_protocol)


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
    # The hashed requirements lock the image installs (a deploy refuses an unhashed one)
    lock_file: Optional[Path] = None
    # meta() keys a deploy must find with exactly these values (else it is not recorded)
    meta_expect: Dict[str, Any] = field(default_factory=dict)
    # meta() keys copied into the engine's deployment entry (what later checks compare)
    meta_record: tuple = ()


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
    lock_file=files.LOCK_FILE,
)


def _vision_units(result: Dict[str, Any], reported: Dict[str, Any]) -> Dict[str, Any]:
    return {"images": len(result["images"]), "gpu": reported["gpu"], "model": reported["model"],
            "compute_type": reported["compute_type"], "fingerprint": reported["fingerprint"]}


# Florence-2 describe/OCR on a T4 by default (F3); its own image, protocol and fingerprint
VISION = ModalApp(
    feature="vision",
    app_name=vision_protocol.APP_NAME,
    cls_name=vision_protocol.CLS_NAME,
    method=vision_protocol.METHOD,
    module="workers.engines.modal_apps.vision_app",
    protocol=vision_protocol,
    state_dict=vision_protocol.STATE_DICT,
    live_queue=None,
    model={"repo": vision_protocol.MODEL_REPO, "revision": vision_protocol.MODEL_REVISION,
           "compute_type": vision_protocol.COMPUTE_TYPE},
    fingerprint_files=list(vision_files.SOURCE_FILES) + [vision_files.REQUIREMENTS_IN, vision_files.LOCK_FILE],
    units=_vision_units,
    capabilities=("florence-2",),
    meta_function=vision_protocol.META_FUNCTION,
    deployment_key=vision_protocol.DEPLOYMENT_KEY,
    lock_file=vision_files.LOCK_FILE,
)

def _docling_units(result: Dict[str, Any], reported: Dict[str, Any]) -> Dict[str, Any]:
    return {"pages": result["page_count"], "gpu": reported["gpu"], "model": reported["model"],
            "compute_type": reported["compute_type"], "fingerprint": reported["fingerprint"],
            "docling_version": reported["docling_version"]}


# Docling (the local worker's version and models) on a T4 by default (docling-remote, D3)
DOCLING = ModalApp(
    feature="document_conversion",
    app_name=docling_protocol.APP_NAME,
    cls_name=docling_protocol.CLS_NAME,
    method=docling_protocol.METHOD,
    module="workers.engines.modal_apps.docling_app",
    protocol=docling_protocol,
    state_dict=docling_protocol.STATE_DICT,
    live_queue=None,
    model={"repo": docling_protocol.MODEL_REPO, "revision": docling_protocol.MODEL_REVISION,
           "compute_type": docling_protocol.COMPUTE_TYPE, "docling_version": docling_protocol.DOCLING_VERSION,
           "tableformer": f"{docling_protocol.MODELS[1]['repo']}@{docling_protocol.MODELS[1]['revision']}"},
    fingerprint_files=list(docling_files.SOURCE_FILES) + [docling_files.REQUIREMENTS_IN, docling_files.LOCK_FILE],
    units=_docling_units,
    capabilities=("docling",),
    meta_function=docling_protocol.META_FUNCTION,
    deployment_key=docling_protocol.DEPLOYMENT_KEY,
    lock_file=docling_files.LOCK_FILE,
    meta_expect={"docling_version": docling_protocol.DOCLING_VERSION},
    meta_record=("docling_version", "versions", "models"),
)

def _faces_units(result: Dict[str, Any], reported: Dict[str, Any]) -> Dict[str, Any]:
    return {"images": 1, "gpu": None, "cpu": reported["cpu"], "model": reported["model"],
            "compute_type": reported["compute_type"], "fingerprint": reported["fingerprint"]}


_FACE_MANIFEST = faces_protocol.manifest()

# Standalone faces (image-faces-v1: MediaPipe + EmotiEffLib, the local manifest's models) on
# a CPU-only container (faces-remote, FC2). A deploy is recorded only when the container
# verified exactly the local model list; that list is kept for the claim check.
FACES = ModalApp(
    feature="faces",
    app_name=faces_protocol.APP_NAME,
    cls_name=faces_protocol.CLS_NAME,
    method=faces_protocol.METHOD,
    module="workers.engines.modal_apps.faces_app",
    protocol=faces_protocol,
    state_dict=faces_protocol.STATE_DICT,
    live_queue=None,
    model={"profile": faces_protocol.PROFILE, "manifest": _FACE_MANIFEST["manifest_version"],
           "compute_type": faces_protocol.COMPUTE_TYPE},
    fingerprint_files=list(faces_files.SOURCE_FILES) + [faces_files.REQUIREMENTS_IN, faces_files.LOCK_FILE],
    units=_faces_units,
    capabilities=("image-faces-v1",),
    meta_function=faces_protocol.META_FUNCTION,
    deployment_key=faces_protocol.DEPLOYMENT_KEY,
    lock_file=faces_files.LOCK_FILE,
    meta_expect={"manifest_version": _FACE_MANIFEST["manifest_version"],
                 "face_models": faces_core.models_info(_FACE_MANIFEST)},
    meta_record=("manifest_version", "face_models", "versions"),
)

APPS: Dict[str, ModalApp] = {WHISPER.feature: WHISPER, VISION.feature: VISION, DOCLING.feature: DOCLING,
                             FACES.feature: FACES}


def app_for(feature: str) -> ModalApp:
    try:
        return APPS[feature]
    except KeyError:
        raise ValueError(f"No Modal app serves {feature!r}; Modal apps exist for {', '.join(sorted(APPS))}") from None
