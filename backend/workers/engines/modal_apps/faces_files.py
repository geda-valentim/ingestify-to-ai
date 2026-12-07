"""
Which files the Modal faces app (ingestify-faces) ships into its image, and the
requirements it installs (faces-remote, FC2).

Kept apart from files.py, vision_files.py and docling_files.py on purpose: they
are shipped sources of their apps, so any edit to them changes those
fingerprints and puts every account in needs_redeploy. This module reuses their
paths and lock_is_hashed() without changing them.

The face model manifest (shared/face_models.json) ships as a DATA file: the
container imports nothing from shared/, but it reads the same manifest the local
worker reads, so the weights it bakes and verifies, and the model list it
announces, are the local ones. It is part of the fingerprint: a manifest change
puts the app in needs_redeploy.

Standard library only: imported by the deploy (faces_image.py), by the
fingerprint (API, dispatcher) and by the container itself.
"""

from pathlib import Path
from typing import List

from workers.engines.modal_apps.files import BACKEND_DIR, MODAL_APPS_DIR, WORKERS_DIR

REQUIREMENTS_IN = MODAL_APPS_DIR / "requirements-faces-modal.in"
LOCK_FILE = MODAL_APPS_DIR / "requirements-faces-modal.lock"
MANIFEST_FILE = BACKEND_DIR / "shared" / "face_models.json"

# What the image build needs before the weights layer (faces_weights bake): copied
# into the image early, so the bake can run them. Also shipped as SOURCE_FILES.
BAKE_FILES: List[Path] = [
    WORKERS_DIR / "__init__.py",
    WORKERS_DIR / "engines" / "__init__.py",
    WORKERS_DIR / "engines" / "faces_core.py",
    MODAL_APPS_DIR / "__init__.py",
    MODAL_APPS_DIR / "faces_protocol.py",
    MODAL_APPS_DIR / "faces_weights.py",
    MANIFEST_FILE,
]

# Shipped into the image under /root/<path relative to the backend>, in this order.
# Everything the container imports or reads, and nothing else: no shared/ module,
# no apps.py, no Whisper, vision or Docling code (tests/test_modal_faces_app.py
# imports the app from exactly these). faces_core is the local worker's own pass.
SOURCE_FILES: List[Path] = [
    WORKERS_DIR / "__init__.py",
    WORKERS_DIR / "engines" / "__init__.py",
    WORKERS_DIR / "engines" / "faces_core.py",
    MODAL_APPS_DIR / "__init__.py",
    MODAL_APPS_DIR / "files.py",
    MODAL_APPS_DIR / "faces_files.py",
    MODAL_APPS_DIR / "faces_protocol.py",
    MODAL_APPS_DIR / "faces_weights.py",
    MODAL_APPS_DIR / "faces_runner.py",
    MODAL_APPS_DIR / "faces_image.py",
    MODAL_APPS_DIR / "faces_app.py",
    MANIFEST_FILE,
]
