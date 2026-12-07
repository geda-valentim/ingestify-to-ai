"""
The face models baked into the ingestify-faces image (faces-remote, FC2).

    python -m workers.engines.modal_apps.faces_weights bake     (image build, with network)
    verify(model_dir)                                            (container start, offline)

The manifest is the local worker's (shared/face_models.json, shipped as data). The
bake downloads each model from its pinned source_url, checks its sha256 against
the manifest, writes it under MODEL_DIR with the manifest's filename, checks that
the installed runtimes are the manifest's runtime_version (mediapipe, onnxruntime)
and runs the three models once on a synthetic image (smoke), so an image whose
native libraries do not load never deploys. Any mismatch fails the image build -
exactly what scripts/download_face_models.py checks for the local worker.

At start the container runs verify(): every file is hashed again (about 20 MB)
and the runtimes are checked; the model list it returns is what meta() announces
and what each response carries.

Standard library only at import.
"""

import os
import sys
import tempfile
import urllib.request
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from workers.engines import faces_core
from workers.engines.modal_apps import faces_protocol as protocol

# The distributions whose versions meta() reports (the runtimes are also checked)
REPORTED = ("mediapipe", "onnxruntime", "opencv-contrib-python", "opencv-python-headless", "numpy", "pillow")


class WeightsError(RuntimeError):
    """The baked models or the installed runtimes are not the pinned ones"""


def installed_versions(names=REPORTED) -> Dict[str, Optional[str]]:
    found: Dict[str, Optional[str]] = {}
    for name in names:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


def check_runtimes(manifest: Dict[str, Any], versions: Optional[Dict[str, Optional[str]]] = None) -> None:
    pinned = {m["runtime"]: m["runtime_version"] for m in manifest["models"]}
    versions = versions if versions is not None else installed_versions(tuple(pinned))
    for runtime, version in pinned.items():
        if versions.get(runtime) != version:
            raise WeightsError(f"{runtime} {versions.get(runtime)} is installed, the manifest pins {version}")


def verify(model_dir: str = protocol.MODEL_DIR, manifest: Optional[Dict[str, Any]] = None,
           versions: Optional[Dict[str, Optional[str]]] = None) -> List[Dict[str, Any]]:
    """The baked models are the manifest's (sha256) and the runtimes its versions; their model list"""
    manifest = manifest or protocol.manifest()
    for model in manifest["models"]:
        path = Path(model_dir) / model["filename"]
        if not path.is_file():
            raise WeightsError(f"{model['model_id']}: {model['filename']} is missing")
        if faces_core.sha256_file(path) != model["sha256"]:
            raise WeightsError(f"{model['model_id']}: {model['filename']} is not the pinned blob")
    check_runtimes(manifest, versions)
    return faces_core.models_info(manifest)


def _download(url: str, target: Path, sha256: str, opener: Callable = urllib.request.urlopen) -> None:
    import hashlib

    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".download-")
    try:
        digest = hashlib.sha256()
        with os.fdopen(fd, "wb") as output, opener(url, timeout=120) as response:
            while chunk := response.read(1024 * 1024):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != sha256:
            raise WeightsError(f"Checksum mismatch: {url}")
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def smoke(model_dir: str = protocol.MODEL_DIR, manifest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Load and run the three models once on a synthetic image (no face): detection,
    the landmarker on a made-up crop and the classifier on a made-up box. Proves
    the native libraries load in this image; used by the bake and as the
    container's warm-up. Returns what each step answered (codes, no image data).
    """
    from PIL import Image

    manifest = manifest or protocol.manifest()
    options = {"mode": "expressions", "max_faces": 1, "min_detection_confidence": 0.5,
               "min_suppression_threshold": 0.3, "min_face_presence_confidence": 0.5, "min_expression_score": 0.5}
    engine = faces_core.FaceEngine(model_dir, faces_core.entries_by_operation(manifest), options)
    face = {"face_id": "face-001", "bbox": [16.0, 16.0, 48.0, 48.0], "crop": [8, 8, 56, 56], "other_noses": [],
            "keypoints": [{"index": i, "x": 32.0, "y": 32.0, "x_normalized": 0.5, "y_normalized": 0.5}
                          for i in range(6)]}
    outcome = {}
    with Image.new("RGB", (64, 64), "white") as bitmap:
        try:
            outcome["face_detection"] = engine.detection(bitmap)["detected_count"]
            try:
                outcome["face_movements"] = engine.movements(bitmap, face)["landmark_count"]
            except faces_core.FaceFailure as exc:  # a blank crop has no mesh: the model still loaded
                outcome["face_movements"] = exc.error_code
            outcome["face_expression_classification"] = len(engine.expression(bitmap, face)["scores"])
        finally:
            engine.close()
    return outcome


def bake(model_dir: str = protocol.MODEL_DIR, manifest: Optional[Dict[str, Any]] = None,
         opener: Callable = urllib.request.urlopen) -> List[Dict[str, Any]]:
    manifest = manifest or protocol.manifest()
    root = Path(model_dir)
    root.mkdir(parents=True, exist_ok=True)
    for model in manifest["models"]:
        _download(model["source_url"], root / model["filename"], model["sha256"], opener)
    models = verify(model_dir, manifest)
    outcome = smoke(model_dir, manifest)
    print(f"Baked and verified {len(models)} face models in {model_dir}: {outcome}")
    return models


if __name__ == "__main__":
    if sys.argv[1:] != ["bake"]:
        sys.exit("usage: python -m workers.engines.modal_apps.faces_weights bake")
    bake()
