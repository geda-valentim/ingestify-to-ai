"""
The Modal app `ingestify-vision` (vision-remote, F3) - the deploy target of the
vision feature, separate from `ingestify-whisper` so deploying one never touches
the other's image, fingerprint or containers.

Deployed only by the CLI or engine control, from worker-remote, with the
engine's credentials in a from-scratch environment:

    python scripts/engines.py modal-deploy --engine modal_1 --feature vision

which runs `python -m modal deploy -m workers.engines.modal_apps.vision_app`
with INGESTIFY_MODAL_DEPLOY set to the deploy spec (fingerprint.deploy_spec):
the binding's decorator (GPU - a T4 by default -, cpu, memory, timeout,
scaledown window, max containers) and the fingerprint.

    meta()                 CPU only, no GPU: protocol and fingerprint, to verify a deploy
    VisionRunner.run       one batch of images (describe / ocr) -> results + usage
    VisionRunner.control_probe  one real caption on the loaded model (warm pool check)

The model is the local worker's Florence-2, the same repository at the same
pinned commit (vision_protocol.MODEL_REPO / MODEL_REVISION), loaded natively
with trust_remote_code off. Never min_containers > 0 in the decorator (an idle
GPU is billed), retries=0 (the backlog decides what a failure means), one input
per container (E=1).
"""

import json
import os
import time

import modal

from workers.engines import florence_core
from workers.engines.modal_apps import vision_protocol as protocol
from workers.engines.modal_apps import vision_runner
from workers.engines.modal_apps.files import ALLOW_UNHASHED_ENV, DEPLOY_ENV
from workers.engines.modal_apps.vision_image import build_image

SPEC = json.loads(os.environ[DEPLOY_ENV])
DECORATOR = SPEC["decorator"]
FINGERPRINT = SPEC["fingerprint"]

app = modal.App(protocol.APP_NAME, include_source=False)
image = build_image(SPEC, allow_unhashed=os.environ.get(ALLOW_UNHASHED_ENV) == "1"
                    or not modal.is_local())


@app.function(image=image, cpu=0.25, memory=512, timeout=60, max_containers=1, min_containers=0, retries=0)
def meta() -> dict:
    """What is deployed, without touching a GPU (the deploy CLI verifies it)"""
    return {
        "app": protocol.APP_NAME,
        "protocol": protocol.PROTOCOL_VERSION,
        "fingerprint": FINGERPRINT,
        "decorator": DECORATOR,
        "model": protocol.MODEL_REPO,
        "model_revision": protocol.MODEL_REVISION,
        "capabilities": SPEC.get("capabilities", []),
    }


def _cls_options() -> dict:
    return {
        "image": image,
        "gpu": DECORATOR["gpu"],
        "cpu": DECORATOR["cpu"],
        "memory": DECORATOR["memory_mib"],
        "timeout": DECORATOR["timeout"],
        "scaledown_window": DECORATOR["scaledown_window"],
        "max_containers": DECORATOR["max_containers"],
        "min_containers": 0,
        "retries": 0,
    }


def load_florence() -> dict:
    """The pinned Florence-2 from the image's cache: repo id + revision, offline"""
    backend = florence_core.import_backend()
    processor, model, torch_dtype = florence_core.load_model(
        backend, protocol.MODEL_REPO, protocol.MODEL_REVISION, device="cuda", dtype_name=protocol.COMPUTE_TYPE,
        cache_dir=protocol.MODEL_CACHE_DIR, trust_remote_code=False, local_files_only=True,
    )
    return {"backend": backend, "processor": processor, "model": model, "torch_dtype": torch_dtype}


class VisionRunner:
    """One Florence-2 per container, loaded once; one input at a time (E=1)"""

    @modal.enter()
    def load(self):
        started = time.time()
        self.model = load_florence()
        self.cold_start_seconds = time.time() - started
        self.first_input = True
        self.container_id = vision_runner.container_id()
        self.state = modal.Dict.from_name(protocol.STATE_DICT, create_if_missing=True)

    @modal.method()
    def control_probe(self) -> dict:
        """Approved inference fixture; readiness is per actual model container."""
        import tempfile
        from pathlib import Path

        loaded = self.model
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "readiness.png"
            loaded["backend"].image_module.new("RGB", (64, 64), "white").save(path)
            florence_core.describe(loaded["backend"], loaded["processor"], loaded["model"], path, "<CAPTION>",
                                   device="cuda", torch_dtype=loaded["torch_dtype"], max_new_tokens=16,
                                   num_beams=1)
        # Parallel probes hold the instance briefly so one container cannot answer all N.
        time.sleep(2)
        return {"ready": True, "container_id": self.container_id, "fingerprint": FINGERPRINT,
                "model_revision": protocol.MODEL_REVISION}

    @modal.method()
    def run(self, request: dict) -> dict:
        cold = self.cold_start_seconds if self.first_input else 0.0
        self.first_input = False
        return vision_runner.handle(
            request, model=self.model, state=self.state, container_id=self.container_id,
            call_id=modal.current_function_call_id(), cold_start_seconds=cold, gpu=DECORATOR["gpu"],
            fingerprint=FINGERPRINT,
        )


if DECORATOR.get("max_inputs", 1) > 1:  # refused by validation until concurrent inputs are verified safe
    VisionRunner = modal.concurrent(max_inputs=DECORATOR["max_inputs"])(VisionRunner)
VisionRunner = app.cls(**_cls_options())(VisionRunner)
