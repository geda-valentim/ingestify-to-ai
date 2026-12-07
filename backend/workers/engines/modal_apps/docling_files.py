"""
Which files the Modal Docling app (ingestify-docling) ships into its image, and
the requirements it installs (docling-remote, D3).

Kept apart from files.py and vision_files.py on purpose: both are shipped sources
of their apps, so any edit to them changes those fingerprints and puts every
account in needs_redeploy. This module reuses their paths and lock_is_hashed()
without changing them.

Standard library only: imported by the deploy (docling_image.py), by the
fingerprint (API, dispatcher) and by the container itself.
"""

from pathlib import Path
from typing import List

from workers.engines.modal_apps.files import MODAL_APPS_DIR, WORKERS_DIR

REQUIREMENTS_IN = MODAL_APPS_DIR / "requirements-docling-modal.in"
LOCK_FILE = MODAL_APPS_DIR / "requirements-docling-modal.lock"

# What the image build needs before the weights layer (docling_weights bake):
# copied into the image early, so the bake can run them. Also part of SOURCE_FILES.
BAKE_FILES: List[Path] = [
    WORKERS_DIR / "__init__.py",
    WORKERS_DIR / "engines" / "__init__.py",
    MODAL_APPS_DIR / "__init__.py",
    MODAL_APPS_DIR / "docling_protocol.py",
    MODAL_APPS_DIR / "docling_weights.py",
]

# Shipped into the image under /root/<path relative to the backend>, in this order.
# Everything the container imports, and nothing else: no shared/, no apps.py, no
# Whisper or vision code (tests/test_modal_docling_app.py imports the app from
# exactly these). docling_pipeline_core is the local worker's own conversion code.
SOURCE_FILES: List[Path] = [
    WORKERS_DIR / "__init__.py",
    WORKERS_DIR / "engines" / "__init__.py",
    WORKERS_DIR / "engines" / "docling_pipeline_core.py",
    MODAL_APPS_DIR / "__init__.py",
    MODAL_APPS_DIR / "files.py",
    MODAL_APPS_DIR / "docling_files.py",
    MODAL_APPS_DIR / "docling_protocol.py",
    MODAL_APPS_DIR / "docling_weights.py",
    MODAL_APPS_DIR / "docling_runner.py",
    MODAL_APPS_DIR / "docling_image.py",
    MODAL_APPS_DIR / "docling_app.py",
]
