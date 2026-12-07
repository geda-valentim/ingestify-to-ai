"""
The Modal app `ingestify-faces` (faces-remote, FC2) - the deploy target of the
faces feature (standalone POST /images/faces, profile image-faces-v1), separate
from ingestify-whisper, ingestify-vision and ingestify-docling, so deploying one
never touches another's image, fingerprint or containers.

Deployed only by the CLI or engine control, from worker-remote, with the
engine's credentials in a from-scratch environment:

    python scripts/engines.py modal-deploy --engine modal_1 --feature faces

which runs `python -m modal deploy -m workers.engines.modal_apps.faces_app`
with INGESTIFY_MODAL_DEPLOY set to the deploy spec (fingerprint.deploy_spec):
the binding's decorator (CPU only: no GPU, cpu, memory, timeout, scaledown
window, max containers) and the fingerprint.

    meta()                      protocol, fingerprint, the verified model list and the
                                installed runtime versions, to verify a deploy
    FacesRunner.run             one image -> every step of image-faces-v1 + usage
    FacesRunner.control_probe   the three models once on a synthetic image (warm pool check)

@enter hashes the baked weights against the manifest, checks the runtime
versions and runs the three models once (faces_weights.smoke), so the first real
image does not pay the model load. Never min_containers > 0 in the decorator,
retries=0 (the backlog decides what a failure means), one input per container
(E=1).

Biometric data (LGPD, accepted as technical debt by the owner): the image and
its face data exist only in this container's memory for the call; nothing is
written to disk, logged, or put in the state Dict besides the attempt's
{container_id, call_id, started_unix}.
"""

import json
import os
import time

import modal

from workers.engines import faces_core
from workers.engines.modal_apps import faces_protocol as protocol
from workers.engines.modal_apps import faces_runner, faces_weights
from workers.engines.modal_apps.faces_image import build_image
from workers.engines.modal_apps.files import ALLOW_UNHASHED_ENV, DEPLOY_ENV

SPEC = json.loads(os.environ[DEPLOY_ENV])
DECORATOR = SPEC["decorator"]
FINGERPRINT = SPEC["fingerprint"]

app = modal.App(protocol.APP_NAME, include_source=False)
image = build_image(SPEC, allow_unhashed=os.environ.get(ALLOW_UNHASHED_ENV) == "1"
                    or not modal.is_local())


@app.function(image=image, cpu=0.25, memory=512, timeout=60, max_containers=1, min_containers=0, retries=0)
def meta() -> dict:
    """What is deployed: the verified models and runtimes (the deploy CLI records them)"""
    manifest = protocol.manifest()
    return {
        "app": protocol.APP_NAME,
        "protocol": protocol.PROTOCOL_VERSION,
        "fingerprint": FINGERPRINT,
        "decorator": DECORATOR,
        "model": protocol.MODEL_NAME,
        "capabilities": SPEC.get("capabilities", []),
        # What is installed and verified, not what was asked: the claim check compares it
        "manifest_version": manifest["manifest_version"],
        "face_models": faces_weights.verify(protocol.MODEL_DIR, manifest),
        "versions": faces_weights.installed_versions(),
    }


def _cls_options() -> dict:
    return {
        "image": image,
        "gpu": DECORATOR["gpu"],  # None: the faces binding is CPU only
        "cpu": DECORATOR["cpu"],
        "memory": DECORATOR["memory_mib"],
        "timeout": DECORATOR["timeout"],
        "scaledown_window": DECORATOR["scaledown_window"],
        "max_containers": DECORATOR["max_containers"],
        "min_containers": 0,
        "retries": 0,
    }


def engine_factory(options: dict):
    manifest = protocol.manifest()
    return faces_core.FaceEngine(protocol.MODEL_DIR, faces_core.entries_by_operation(manifest), options)


class FacesRunner:
    """The verified models, an engine per face-options set; one input at a time (E=1)"""

    @modal.enter()
    def load(self):
        started = time.time()
        self.models = faces_weights.verify(protocol.MODEL_DIR)  # sha256 + runtime versions, offline
        faces_weights.smoke(protocol.MODEL_DIR)  # the native libraries load; the page cache is warm
        self.engines = faces_runner.EngineCache(engine_factory)
        self.cold_start_seconds = time.time() - started
        self.first_input = True
        self.container_id = faces_runner.container_id()
        self.state = modal.Dict.from_name(protocol.STATE_DICT, create_if_missing=True)

    @modal.method()
    def control_probe(self) -> dict:
        """Approved inference fixture; readiness is per actual model container."""
        outcome = faces_weights.smoke(protocol.MODEL_DIR)
        # Parallel probes hold the instance briefly so one container cannot answer all N.
        time.sleep(2)
        return {"ready": outcome.get("face_expression_classification") == len(
                    faces_core.entries_by_operation(protocol.manifest())["face_expression_classification"]["labels"]),
                "container_id": self.container_id, "fingerprint": FINGERPRINT}

    @modal.method()
    def run(self, request: dict) -> dict:
        cold = self.cold_start_seconds if self.first_input else 0.0
        self.first_input = False
        return faces_runner.handle(
            request, engines=self.engines, models=self.models, state=self.state, container_id=self.container_id,
            call_id=modal.current_function_call_id(), cold_start_seconds=cold, cpu=DECORATOR["cpu"],
            fingerprint=FINGERPRINT,
        )


if DECORATOR.get("max_inputs", 1) > 1:  # refused by validation until concurrent inputs are verified safe
    FacesRunner = modal.concurrent(max_inputs=DECORATOR["max_inputs"])(FacesRunner)
FacesRunner = app.cls(**_cls_options())(FacesRunner)
