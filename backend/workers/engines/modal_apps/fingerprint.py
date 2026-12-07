"""
The fingerprint of a Modal deploy (spec 0003, 4.11): a hash of everything the
deployed app contains - the source files shipped into the image, the pinned
requirements lock, the protocol version, the model revision and the binding's
decorator (GPU, cpu, memory, timeout, scaledown window, max containers, max
inputs). Any change to one of them makes the engine `needs_redeploy`.

It is a consistency check, not authentication: whoever holds the account's
token can deploy anything under the app name.
"""

import hashlib
import json
from typing import Dict

from shared.engines import pricing
from shared.engines.capacity import Binding
from workers.engines.modal_apps.apps import app_for
from workers.engines.modal_apps.files import BACKEND_DIR


def deploy_spec(feature: str, config: dict, binding: Binding) -> Dict[str, object]:
    """What a deploy of this binding puts in the account; its fingerprint covers all of it"""
    app = app_for(feature)
    spec = {
        "app": app.app_name,
        "feature": feature,
        "protocol": app.protocol.PROTOCOL_VERSION,
        "model": dict(app.model),
        "decorator": pricing.modal_decorator(config, binding, feature),
    }
    # Transcription switched to version 2 with engine control; every other app starts
    # there, so an engine-wide key set by one feature never moves another's fingerprint
    if config.get('control_fingerprint_version') == 2 or feature != pricing.TRANSCRIPTION:
        spec['fingerprint_version'] = 2
    if feature == "transcription" and config.get('whisperx_manifest'):
        manifest = config['whisperx_manifest']
        if not isinstance(manifest, dict) or not manifest.get('qualified'):
            raise ValueError('WhisperX manifest must pass target qualification before deploy')
        spec['whisperx_manifest'] = manifest
        spec['capabilities'] = ['whisperx', 'diarization', 'transcript_schema_2']
    else:
        spec['capabilities'] = list(app.capabilities)
    spec["fingerprint"] = fingerprint(spec)
    return spec


def fingerprint(spec: Dict[str, object]) -> str:
    digest = hashlib.sha256()
    body = {k: v for k, v in spec.items() if k != "fingerprint"}
    if body.get('fingerprint_version') == 2:
        body['decorator'] = {k: v for k, v in body['decorator'].items()
                             if k not in ('max_containers', 'min_containers', 'scaledown_window', 'buffer_containers')}
    digest.update(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    for path in app_for(spec["feature"]).fingerprint_files:
        digest.update(path.relative_to(BACKEND_DIR).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() if path.exists() else b"<missing>")
        digest.update(b"\0")
    return digest.hexdigest()


def expected_fingerprint(feature: str, config: dict, binding: Binding) -> str:
    return deploy_spec(feature, config, binding)["fingerprint"]
