"""
The container image of the Modal vision app, ingestify-vision (vision-remote, F3).
Built like the Whisper image (image.py):

    debian_slim, Python 3.13 (the local worker's version, for parity)
    + requirements-vision-modal.lock: every pin with its sha256, torch from the
      cu129 index, installed with pip --require-hashes --no-deps (an unhashed
      install needs --allow-unhashed)
    + the Florence-2 weights downloaded at build time into a Hugging Face cache at
      the pinned revision (vision_protocol.MODEL_REVISION, the local worker's), so
      a container never downloads anything at start and loads the model by repo
      id + revision offline - the revision is checked at load, not only at build
    + the deploy spec (binding, fingerprint) as an environment variable, so the
      container's import of vision_app.py rebuilds the same decorator
    + the few source files the container runs (vision_files.SOURCE_FILES), last,
      so a code change does not rebuild the dependency and weight layers

The weights are baked into the image, not kept in a Modal Volume: the image is
immutable and covered by the fingerprint, and filling a Volume would need a paid
run after each deploy. What is NOT pinned by hash is the same as for Whisper:
the debian_slim base, the apt packages Modal installs and pip as Modal ships it.

Imports `modal`: only the deploy (worker-remote's CLI) and the container load it.
"""

import json
from typing import Dict

import modal

from workers.engines.modal_apps import vision_protocol as protocol
from workers.engines.modal_apps.files import BACKEND_DIR, DEPLOY_ENV, lock_is_hashed
from workers.engines.modal_apps.vision_files import LOCK_FILE, REQUIREMENTS_IN, SOURCE_FILES

PYTHON_VERSION = "3.13"
REMOTE_ROOT = "/root"


def weights_command() -> str:
    return (
        "python -c \"from huggingface_hub import snapshot_download; "
        f"snapshot_download('{protocol.MODEL_REPO}', revision='{protocol.MODEL_REVISION}', "
        f"cache_dir='{protocol.MODEL_CACHE_DIR}')\""
    )


def build_image(spec: Dict[str, object], *, allow_unhashed: bool = False) -> "modal.Image":
    image = modal.Image.debian_slim(python_version=PYTHON_VERSION)
    if lock_is_hashed(LOCK_FILE):
        image = image.pip_install_from_requirements(str(LOCK_FILE), extra_options="--require-hashes --no-deps")
    elif allow_unhashed:
        image = image.pip_install_from_requirements(str(REQUIREMENTS_IN))
    else:
        raise RuntimeError(f"{LOCK_FILE.name} is missing or not fully hashed: run "
                           "`scripts/engines.py modal-lock --feature vision` first "
                           "(or deploy with --allow-unhashed, recorded on the engine)")
    image = image.run_commands(weights_command()).env({
        "HF_HUB_OFFLINE": "1",
        "PYTHONPATH": REMOTE_ROOT,
        DEPLOY_ENV: json.dumps(spec, sort_keys=True),
    })
    for path in SOURCE_FILES + [REQUIREMENTS_IN] + ([LOCK_FILE] if LOCK_FILE.exists() else []):
        image = image.add_local_file(path, f"{REMOTE_ROOT}/{path.relative_to(BACKEND_DIR).as_posix()}")
    return image
