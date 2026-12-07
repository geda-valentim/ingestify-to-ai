"""
The container image of the Modal faces app, ingestify-faces (faces-remote, FC2).
Built like the Docling image (docling_image.py), on the CPU only:

    debian_slim, Python 3.13 (the local worker-faces version, for parity)
    + libgl1 / libegl1 / libgles2 / libglib2.0-0 (what the local worker image
      installs; MediaPipe's native library and opencv-contrib link against them)
    + requirements-faces-modal.lock: every pin with its sha256, installed with pip
      --require-hashes --no-deps (an unhashed install needs --allow-unhashed). The
      same mediapipe, onnxruntime, numpy, Pillow and cv2 as worker-faces
    + the bake (faces_weights.py): the three models of the local manifest
      (shared/face_models.json, shipped as data) downloaded from their pinned
      source URLs, checked by sha256, the runtimes checked against the manifest's
      versions and the models run once on a synthetic image. A container never
      downloads anything
    + the deploy spec (binding, fingerprint) as an environment variable, so the
      container's import of faces_app.py rebuilds the same decorator
    + the few source files the container runs (faces_files.SOURCE_FILES), last,
      so a code change does not rebuild the dependency and weight layers

The weights are baked into the image, not kept in a Modal Volume: the image is
immutable and covered by the fingerprint (the manifest is a fingerprinted file).
What is NOT pinned by hash: the debian_slim base, the apt packages and pip as
Modal ships them.

Imports `modal`: only the deploy (worker-remote's CLI) and the container load it.
"""

import json
from typing import Dict

import modal

from workers.engines.modal_apps.faces_files import BAKE_FILES, LOCK_FILE, REQUIREMENTS_IN, SOURCE_FILES
from workers.engines.modal_apps.files import BACKEND_DIR, DEPLOY_ENV, lock_is_hashed

PYTHON_VERSION = "3.13"
REMOTE_ROOT = "/root"
APT_PACKAGES = ("libgl1", "libegl1", "libgles2", "libglib2.0-0")


def _remote(path) -> str:
    return f"{REMOTE_ROOT}/{path.relative_to(BACKEND_DIR).as_posix()}"


def weights_command() -> str:
    return "python -m workers.engines.modal_apps.faces_weights bake"


def build_image(spec: Dict[str, object], *, allow_unhashed: bool = False) -> "modal.Image":
    image = modal.Image.debian_slim(python_version=PYTHON_VERSION).apt_install(*APT_PACKAGES)
    if lock_is_hashed(LOCK_FILE):
        image = image.pip_install_from_requirements(str(LOCK_FILE), extra_options="--require-hashes --no-deps")
    elif allow_unhashed:
        image = image.pip_install_from_requirements(str(REQUIREMENTS_IN))
    else:
        raise RuntimeError(f"{LOCK_FILE.name} is missing or not fully hashed: run "
                           "`scripts/engines.py modal-lock --feature faces` first "
                           "(or deploy with --allow-unhashed, recorded on the engine)")
    # The bake needs its modules (and their packages) and the manifest inside a build layer
    for path in BAKE_FILES:
        image = image.add_local_file(path, _remote(path), copy=True)
    image = image.env({"PYTHONPATH": REMOTE_ROOT, "OMP_NUM_THREADS": "1"})
    image = image.run_commands(weights_command()).env({DEPLOY_ENV: json.dumps(spec, sort_keys=True)})
    # The rest last (the bake's files are already in the image, at the same paths)
    for path in SOURCE_FILES + [REQUIREMENTS_IN] + ([LOCK_FILE] if LOCK_FILE.exists() else []):
        if path not in BAKE_FILES:
            image = image.add_local_file(path, _remote(path))
    return image
