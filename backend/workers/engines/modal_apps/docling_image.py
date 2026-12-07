"""
The container image of the Modal Docling app, ingestify-docling (docling-remote, D3).
Built like the vision image (vision_image.py):

    debian_slim, Python 3.13 (the local worker's version, for parity)
    + libgl1 / libglib2.0-0 (what the local worker image installs for docling's
      image stack)
    + requirements-docling-modal.lock: every pin with its sha256, torch from the
      cu129 index, installed with pip --require-hashes --no-deps (an unhashed
      install needs --allow-unhashed). The same docling, docling-core,
      docling-parse, docling-ibm-models and torch as the local worker.
    + the bake (docling_weights.py): the layout (heron) and TableFormer weights
      downloaded at their pinned commits into a Hugging Face cache, docling's refs
      pointed at them, every weight file and RapidOCR's bundled models checked
      against their sha256, and a manifest written. A container never downloads
      anything: HF_HUB_OFFLINE=1, and docling's own lookup resolves the pinned
      commits.
    + the deploy spec (binding, fingerprint) as an environment variable, so the
      container's import of docling_app.py rebuilds the same decorator
    + the few source files the container runs (docling_files.SOURCE_FILES), last,
      so a code change does not rebuild the dependency and weight layers

The weights are baked into the image, not kept in a Modal Volume: the image is
immutable and covered by the fingerprint (the pins live in docling_protocol.py,
a fingerprinted file). What is NOT pinned by hash: the debian_slim base, the apt
packages and pip as Modal ships them.

Imports `modal`: only the deploy (worker-remote's CLI) and the container load it.
"""

import json
from typing import Dict

import modal

from workers.engines.modal_apps import docling_protocol as protocol
from workers.engines.modal_apps.docling_files import BAKE_FILES, LOCK_FILE, REQUIREMENTS_IN, SOURCE_FILES
from workers.engines.modal_apps.files import BACKEND_DIR, DEPLOY_ENV, lock_is_hashed

PYTHON_VERSION = "3.13"
REMOTE_ROOT = "/root"
APT_PACKAGES = ("libgl1", "libglib2.0-0")


def _remote(path) -> str:
    return f"{REMOTE_ROOT}/{path.relative_to(BACKEND_DIR).as_posix()}"


def weights_command() -> str:
    return "python -m workers.engines.modal_apps.docling_weights bake"


def build_image(spec: Dict[str, object], *, allow_unhashed: bool = False) -> "modal.Image":
    image = modal.Image.debian_slim(python_version=PYTHON_VERSION).apt_install(*APT_PACKAGES)
    if lock_is_hashed(LOCK_FILE):
        image = image.pip_install_from_requirements(str(LOCK_FILE), extra_options="--require-hashes --no-deps")
    elif allow_unhashed:
        image = image.pip_install_from_requirements(str(REQUIREMENTS_IN))
    else:
        raise RuntimeError(f"{LOCK_FILE.name} is missing or not fully hashed: run "
                           "`scripts/engines.py modal-lock --feature document_conversion` first "
                           "(or deploy with --allow-unhashed, recorded on the engine)")
    # The bake needs its two modules (and their packages) inside a build layer
    for path in BAKE_FILES:
        image = image.add_local_file(path, _remote(path), copy=True)
    image = image.env({"HF_HOME": protocol.MODEL_CACHE_DIR, "PYTHONPATH": REMOTE_ROOT})
    image = image.run_commands(weights_command()).env({
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        DEPLOY_ENV: json.dumps(spec, sort_keys=True),
    })
    # The rest last (the bake's files are already in the image, at the same paths)
    for path in SOURCE_FILES + [REQUIREMENTS_IN] + ([LOCK_FILE] if LOCK_FILE.exists() else []):
        if path not in BAKE_FILES:
            image = image.add_local_file(path, _remote(path))
    return image
