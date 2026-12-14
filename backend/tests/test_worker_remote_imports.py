"""
worker-remote runs a slim image (docker/Dockerfile.remote, requirements-remote.txt):
no docling, torch, faster-whisper or PyAV. Its Celery app and every module it
runs must import without them - checked here by blocking those packages in a
fresh interpreter (spec 0003, slice 4a).
"""

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

SCRIPT = r"""
import importlib.abc, sys
BLOCKED = ("docling", "torch", "torchvision", "transformers", "faster_whisper", "ctranslate2", "av",
           "playwright", "modal", "PyPDF2", "pypdf", "mediapipe", "onnxruntime", "cv2", "numpy")

class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError(f"blocked in worker-remote: {name}")
        return None

sys.meta_path.insert(0, Block())
import workers.celery_app
import workers.engines.remote_tasks
import workers.engines.remote
import workers.engines.remote_vision
# What a remote vision item loads lazily when it finishes (remote_vision.finish / release)
import workers.vision_tasks, workers.vision.image_input, workers.vision.errors, shared.vision_results
import shared.vision_capabilities
# A remote document page (docling-remote D4) and what it loads lazily when it publishes
import workers.engines.remote_docling, workers.engines.page_pipeline
import shared.error_catalog, shared.job_source, shared.elasticsearch_client, shared.minio_client
# A standalone faces run (faces-remote FC5) and what it loads lazily: the run's lifecycle,
# its source preparation and step loop, the report, the datalake export and Pillow
import workers.engines.remote_faces, workers.image_full_tasks, workers.engines.faces_core
import shared.image_analysis, shared.image_full, shared.face_analysis, shared.datalake.service, shared.schemas
import workers.engines.modal_apps.faces_protocol, workers.engines.modal_apps.apps
import PIL.Image, PIL.ImageOps
import workers.engines.modal_deploy
import workers.engines.pipeline
import workers.engines.adapters.modal
import workers.engines.modal_apps.fingerprint
# The colab engine (spec 0026): its modules import without colab_cli too (loaded lazily,
# the API and worker-dispatch images do not have it)
import workers.engines.colab_session, workers.engines.colab_executor, workers.engines.colab_runner
import workers.engines.adapters.colab, shared.engines.colab
print("ok")
"""


def test_worker_remote_modules_import_without_heavy_packages():
    done = subprocess.run([sys.executable, "-c", SCRIPT], cwd=BACKEND, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip().endswith("ok")
