"""
Which files the Modal vision app (ingestify-vision) ships into its image, and
the requirements it installs (vision-remote, F3).

Kept apart from files.py on purpose: files.py is one of the Whisper app's
shipped sources, so any edit to it changes the Whisper fingerprint and puts
every account in needs_redeploy. This module reuses its paths and its
lock_is_hashed() without changing it.

Standard library only: imported by the deploy (vision_image.py), by the
fingerprint (API, dispatcher) and by the container itself.
"""

from pathlib import Path
from typing import List

from workers.engines.modal_apps.files import MODAL_APPS_DIR, WORKERS_DIR

REQUIREMENTS_IN = MODAL_APPS_DIR / "requirements-vision-modal.in"
LOCK_FILE = MODAL_APPS_DIR / "requirements-vision-modal.lock"

# Shipped into the image under /root/<path relative to the backend>, in this order.
# Everything the container imports, and nothing else: no shared/, no apps.py, no
# Whisper code (tests/test_modal_vision_app.py imports the app from exactly these).
SOURCE_FILES: List[Path] = [
    WORKERS_DIR / "__init__.py",
    WORKERS_DIR / "engines" / "__init__.py",
    WORKERS_DIR / "engines" / "florence_core.py",
    MODAL_APPS_DIR / "__init__.py",
    MODAL_APPS_DIR / "files.py",
    MODAL_APPS_DIR / "vision_files.py",
    MODAL_APPS_DIR / "vision_protocol.py",
    MODAL_APPS_DIR / "vision_runner.py",
    MODAL_APPS_DIR / "vision_image.py",
    MODAL_APPS_DIR / "vision_app.py",
]
