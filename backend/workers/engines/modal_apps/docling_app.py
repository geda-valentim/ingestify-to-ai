"""
The Modal app `ingestify-docling` (docling-remote, D3) - the deploy target of the
document_conversion feature, separate from `ingestify-whisper` and
`ingestify-vision`, so deploying one never touches another's image, fingerprint
or containers.

Deployed only by the CLI or engine control, from worker-remote, with the
engine's credentials in a from-scratch environment:

    python scripts/engines.py modal-deploy --engine modal_1 --feature document_conversion

which runs `python -m modal deploy -m workers.engines.modal_apps.docling_app`
with INGESTIFY_MODAL_DEPLOY set to the deploy spec (fingerprint.deploy_spec):
the binding's decorator (GPU - a T4 by default -, cpu, memory, timeout,
scaledown window, max containers) and the fingerprint.

    meta()                       CPU only, no GPU: protocol, fingerprint, docling version
                                 and the model manifest, to verify a deploy
    DoclingRunner.run            one PDF (a page) -> markdown + metadata + usage
    DoclingRunner.control_probe  one real conversion on the warm converter (warm pool check)

@enter checks the baked models against their pins, refuses a container without
CUDA (docling would fall back to the CPU silently), builds the `balanced`
converter (docling_pipeline_core, the local worker's code) and converts a
one-page PDF, so the first real page does not pay the model load. Never
min_containers > 0 in the decorator (an idle GPU is billed), retries=0 (the
backlog decides what a failure means), one input per container (E=1).
"""

import json
import os
import time

import modal

from workers.engines import docling_pipeline_core as core
from workers.engines.modal_apps import docling_protocol as protocol
from workers.engines.modal_apps import docling_runner, docling_weights
from workers.engines.modal_apps.docling_image import build_image
from workers.engines.modal_apps.files import ALLOW_UNHASHED_ENV, DEPLOY_ENV

SPEC = json.loads(os.environ[DEPLOY_ENV])
DECORATOR = SPEC["decorator"]
FINGERPRINT = SPEC["fingerprint"]

app = modal.App(protocol.APP_NAME, include_source=False)
image = build_image(SPEC, allow_unhashed=os.environ.get(ALLOW_UNHASHED_ENV) == "1"
                    or not modal.is_local())


@app.function(image=image, cpu=0.25, memory=1024, timeout=60, max_containers=1, min_containers=0, retries=0)
def meta() -> dict:
    """What is deployed, without touching a GPU (the deploy CLI verifies it)"""
    manifest = docling_weights.read_manifest()
    return {
        "app": protocol.APP_NAME,
        "protocol": protocol.PROTOCOL_VERSION,
        "fingerprint": FINGERPRINT,
        "decorator": DECORATOR,
        "model": protocol.MODEL_REPO,
        "model_revision": protocol.MODEL_REVISION,
        "capabilities": SPEC.get("capabilities", []),
        # What is installed, not what was asked: the claim check compares it with local
        "docling_version": core.docling_version(),
        "versions": manifest.get("versions") or {},
        "models": {"models": manifest.get("models") or [], "rapidocr": manifest.get("rapidocr") or {}},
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


def warm_up(converters: docling_runner.ConverterCache, tmp_dir=None) -> dict:
    """Build the balanced converter and convert the one-page warm-up PDF on it"""
    import tempfile
    from pathlib import Path

    options = docling_runner.warm_options()
    converter = converters.get(options)
    with tempfile.TemporaryDirectory(dir=tmp_dir) as work:
        path = Path(work) / options["filename"]
        path.write_bytes(docling_runner.warmup_pdf())
        return docling_runner.convert_file(converter, path)


class DoclingRunner:
    """Converters built once per container and flag set; one input at a time (E=1)"""

    @modal.enter()
    def load(self):
        started = time.time()
        docling_weights.verify()  # the pinned commits and blobs, offline (no hashing)
        self.device_name = docling_runner.require_cuda()  # never a silent CPU fallback
        self.docling_version = core.docling_version()
        if self.docling_version != protocol.DOCLING_VERSION:
            raise RuntimeError(f"docling {self.docling_version} is installed, pinned {protocol.DOCLING_VERSION}")
        self.converters = docling_runner.ConverterCache(docling_runner.build_converter)
        warm_up(self.converters)
        self.cold_start_seconds = time.time() - started
        self.first_input = True
        self.container_id = docling_runner.container_id()
        self.state = modal.Dict.from_name(protocol.STATE_DICT, create_if_missing=True)

    @modal.method()
    def control_probe(self) -> dict:
        """Approved inference fixture; readiness is per actual model container."""
        converted = warm_up(self.converters)
        # Parallel probes hold the instance briefly so one container cannot answer all N.
        time.sleep(2)
        return {"ready": converted["page_count"] == 1, "container_id": self.container_id,
                "fingerprint": FINGERPRINT, "model_revision": protocol.MODEL_REVISION,
                "docling_version": self.docling_version}

    @modal.method()
    def run(self, request: dict) -> dict:
        cold = self.cold_start_seconds if self.first_input else 0.0
        self.first_input = False
        return docling_runner.handle(
            request, converters=self.converters, state=self.state, container_id=self.container_id,
            call_id=modal.current_function_call_id(), cold_start_seconds=cold, gpu=DECORATOR["gpu"],
            fingerprint=FINGERPRINT, docling_version=self.docling_version,
        )


if DECORATOR.get("max_inputs", 1) > 1:  # refused by validation until concurrent inputs are verified safe
    DoclingRunner = modal.concurrent(max_inputs=DECORATOR["max_inputs"])(DoclingRunner)
DoclingRunner = app.cls(**_cls_options())(DoclingRunner)
