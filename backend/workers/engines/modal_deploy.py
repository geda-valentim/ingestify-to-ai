"""
Deploy a feature's Modal app to one Modal account, and verify it (spec 0003, 4.11).
Each feature has its own app (modal_apps/apps.py): `ingestify-whisper` for
transcription, `ingestify-vision` for vision (vision-remote, F3), `ingestify-docling`
for document_conversion (docling-remote, D3), `ingestify-faces` (CPU only) for faces
(faces-remote, FC2).

    python scripts/engines.py modal-deploy --engine modal_1 [--feature vision] [--dry-run] [--allow-unhashed]
    python scripts/engines.py modal-deploy --all [--feature vision] [--dry-run]   every account with a binding

Run it where the private keys are - the worker-remote container:

    docker compose --profile engines run --rm worker-remote \\
        python scripts/engines.py modal-deploy --engine modal_1

Steps: the deploy spec of the engine's binding (decorator + fingerprint); the
engine's credentials opened in this process only; `python -m modal deploy` in a
subprocess whose environment is built from scratch (token as variables, never
argv; HOME a temp dir, so no ~/.modal.toml is read or written); then the
CPU-only `meta()` function is called to check that the account now serves this
very fingerprint and protocol, and only then is the deploy recorded on the
engine (`deployments[feature]`, audited) and in the account's state Dict.

Costs: the image build (CPU, billed by Modal as build time; the first one
downloads ~1.6 GB of weights) and a few seconds of a 0.25-CPU container for
meta(). No GPU is started.
"""

import json
import logging
import subprocess
import sys
import tempfile
from datetime import datetime
from typing import Callable, Dict, Optional

from shared.engines import store
from shared.engines.capacity import bindings, validate_engine_config
from shared.engines.redact import redact
from shared.models import Engine
from workers.engines import remote
from workers.engines.modal_apps.apps import app_for
from workers.engines.modal_apps.files import ALLOW_UNHASHED_ENV, BACKEND_DIR, DEPLOY_ENV, lock_is_hashed
from workers.engines.modal_apps.fingerprint import deploy_spec

logger = logging.getLogger(__name__)

DEPLOY_TIMEOUT_SECONDS = 3600
APP_MODULE = app_for("transcription").module  # each feature deploys its own app (modal_apps/apps.py)


class DeployError(Exception):
    pass


def _session(session_factory=None):
    if session_factory is not None:
        return session_factory()
    from shared.database import SessionLocal
    return SessionLocal()


def deploy_command(feature: str = "transcription") -> list:
    app = app_for(feature)
    return [sys.executable, "-m", "modal", "deploy", "--name", app.app_name, "-m", app.module]


def plan(engine: Engine, feature: str) -> Dict[str, object]:
    if engine.adapter_type != "modal":
        raise DeployError(f"{engine.slug} is a {engine.adapter_type} engine; only Modal engines are deployed")
    try:
        app_for(feature)
    except ValueError as e:
        raise DeployError(str(e)) from None
    binding = bindings(engine.config or {}).get(feature)
    if binding is None:
        raise DeployError(f"{engine.slug} has no {feature} binding: "
                          f"engines.py set-capacity {engine.slug} {feature} --workers 1 --gpu-type L4")
    validate_engine_config(engine.adapter_type, engine.config or {})
    spec = deploy_spec(feature, engine.config or {}, binding)
    return {"engine": engine.slug, "feature": feature, "binding": binding.model_dump(exclude_none=True),
            "spec": spec, "hashed": lock_is_hashed(app_for(feature).lock_file),
            "command": " ".join(deploy_command(feature)[1:])}


def deploy(
    slug: str,
    feature: str = "transcription",
    *,
    dry_run: bool = False,
    allow_unhashed: bool = False,
    session_factory=None,
    run: Callable = subprocess.run,
    out: Callable[[str], None] = print,
    control_profile=None,
    operation_id=None,
    effect_admission=None,
) -> Optional[dict]:
    db = _session(session_factory)
    cli_admission = None
    try:
        engine = db.query(Engine).filter(Engine.slug == slug).first()
        if engine is None:
            raise DeployError(f"No engine {slug!r}")
        if not operation_id and not dry_run:
            from shared.engine_control.guards import before_write
            before_write(db, engine, runtime=True, auth_method="cli")
        if control_profile:
            from shared.engines.pricing import control_config

            config = control_config(engine.config or {}, feature, control_profile.get('memory_mb'))
            config['features'] = dict(config.get('features') or {}, **{feature: control_profile['binding']})
            engine.config = config
        p = plan(engine, feature)
        spec = p["spec"]
        app = app_for(feature)
        out(f"Engine {slug}, {feature}: {json.dumps(spec['decorator'])}")
        # A model repository at a commit; the faces app names its profile and model manifest instead
        model = (f"{app.model['repo']}@{app.model['revision'][:12]}" if "repo" in app.model
                 else f"{app.model['profile']}@{app.model['manifest']}")
        out(f"Fingerprint {spec['fingerprint']}, protocol {spec['protocol']}, model {model}")
        if not p["hashed"]:
            message = (f"{app.lock_file.name} is missing or not fully hashed "
                       f"(run `engines.py modal-lock --feature {feature}`)")
            if not allow_unhashed:
                raise DeployError(message + "; or pass --allow-unhashed (recorded on the engine)")
            out(f"WARNING: {message}; installing the unhashed pins (--allow-unhashed)")
        if dry_run:
            out(f"Dry run: would run `{p['command']}` with the engine's token in a from-scratch environment, "
                f"then verify meta() and record the deploy. Nothing was sent.")
            return None

        from shared.access import policy, legacy

        original_version = engine.version
        if policy.enabled() and not operation_id:
            cli_admission = legacy.admit_cli_deploy(db, engine, feature)
        elif policy.enabled() and operation_id:
            from shared.engine_control.models import EngineOperation

            op = db.get(EngineOperation, operation_id)
            if not op or op.engine_id != engine.id:
                raise DeployError("OPERATION_CONTEXT_REQUIRED")
            if effect_admission is None:
                raise DeployError("OPERATION_EFFECT_ADMISSION_REQUIRED")
            policy.operation_authority(db, op, effect=True)
        # Keep the reviewed engine snapshot but release every SQL lock before SDK/build.
        db.expunge(engine)
        db.commit()
        adapter = remote.for_feature(remote.adapter_factory(engine, remote.open_credentials(engine)), feature)
        extra = {DEPLOY_ENV: json.dumps(spec, sort_keys=True), "PYTHONPATH": str(BACKEND_DIR)}
        if spec.get('whisperx_manifest'):
            from shared.config import get_settings
            extra['WHISPERX_MODEL_DIR'] = get_settings().whisperx_model_dir
        if allow_unhashed:
            extra[ALLOW_UNHASHED_ENV] = "1"
        with tempfile.TemporaryDirectory(prefix="modal-deploy-home-") as home:
            out(f"Deploying {app.app_name} to {slug} (this builds the image; the first build takes minutes)...")
            done = run(deploy_command(feature), env=adapter.subprocess_env(home, extra), cwd=str(BACKEND_DIR),
                       capture_output=True, text=True, timeout=DEPLOY_TIMEOUT_SECONDS)
        output = redact((done.stdout or "") + (done.stderr or ""))
        if done.returncode != 0:
            raise DeployError(f"modal deploy failed (exit {done.returncode}):\n{output[-3000:]}")
        out(output[-1500:])

        if cli_admission:
            legacy.admit_cli_step(db, engine, cli_admission, "cli:meta")
        elif operation_id and effect_admission:
            effect_admission("deploy:meta")
        meta = adapter.deployed_meta()
        if not isinstance(meta, dict) or meta.get("fingerprint") != spec["fingerprint"] \
                or meta.get("protocol") != app.protocol.PROTOCOL_VERSION:
            raise DeployError(f"The account does not serve what was deployed: meta() answered "
                              f"{redact(json.dumps(meta, default=str))[:300]}")
        for key, expected in app.meta_expect.items():
            if meta.get(key) != expected:
                raise DeployError(f"The account serves {key} {str(meta.get(key))[:64]!r}, expected {str(expected)[:64]!r}: "
                                  f"not recorded")
        verified_at = datetime.utcnow().isoformat()
        entry = {"fingerprint": spec["fingerprint"], "protocol": app.protocol.PROTOCOL_VERSION,
                 "binding": p["binding"], "verified_at": verified_at, "app": app.app_name,
                 "decorator": spec["decorator"], "hashed": p["hashed"], "capabilities": meta.get("capabilities", [])}
        entry.update({key: meta.get(key) for key in app.meta_record})
        if control_profile:
            entry['control_protocol'] = 1
        if cli_admission:
            legacy.admit_cli_step(db, engine, cli_admission, "cli:record")
        elif operation_id and effect_admission:
            effect_admission("deploy:record")
        adapter.record_deployment({"fingerprint": spec["fingerprint"], "protocol": app.protocol.PROTOCOL_VERSION,
                                   "verified_at": verified_at, "capabilities": meta.get("capabilities", []),
                                   **{key: meta.get(key) for key in app.meta_record}})
        if not operation_id:
            if cli_admission:
                legacy.confirm_cli_deploy(db, engine, cli_admission, original_version)
            engine = (
                db.query(Engine).filter_by(id=engine.id).populate_existing().first()
            )
            store.record_deployment(db, engine, feature, entry, actor_user_id=None, auth_method="cli")
        out(f"Deployed and verified: {slug} {feature} serves fingerprint {spec['fingerprint'][:16]}...")
        return entry
    finally:
        db.close()


def deploy_all(feature: str = "transcription", *, dry_run: bool = False, allow_unhashed: bool = False,
               session_factory=None, run: Callable = subprocess.run, out: Callable[[str], None] = print,
               deploy_one: Optional[Callable] = None) -> Dict[str, str]:
    """
    Deploy every Modal engine that has credentials and a binding for `feature`, one
    after the other (slice 4c: several accounts). A failure is reported and the
    next account is still deployed; nothing is activated or routed here.
    """
    db = _session(session_factory)
    try:
        slugs = [e.slug for e in db.query(Engine).filter(Engine.adapter_type == "modal").order_by(Engine.slug)
                 if e.credentials_sealed and feature in bindings(e.config or {})]
    finally:
        db.close()
    if not slugs:
        out(f"No Modal engine with credentials and a {feature} binding.")
        return {}
    summary: Dict[str, str] = {}
    for slug in slugs:
        out(f"\n=== {slug} ===")
        try:
            entry = (deploy_one or deploy)(slug, feature, dry_run=dry_run, allow_unhashed=allow_unhashed,
                                           session_factory=session_factory, run=run, out=out)
            summary[slug] = "dry run" if dry_run else f"deployed {entry['fingerprint'][:12]}" if entry else "deployed"
        except Exception as e:  # DeployError, EngineError (credentials), provider errors: next account
            summary[slug] = f"FAILED: {redact(str(e))[:300]}"
            out(f"❌ {slug}: {summary[slug]}")
    out("\nSummary:")
    for slug, outcome in summary.items():
        out(f"  {slug:<12} {outcome}")
    return summary


if __name__ == "__main__":  # python -m workers.engines.modal_deploy --engine modal_1
    import argparse

    from shared.engines.redact import install_log_redaction

    install_log_redaction()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--engine", required=True)
    parser.add_argument("--feature", default="transcription")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-unhashed", action="store_true")
    args = parser.parse_args()
    try:
        deploy(args.engine, args.feature, dry_run=args.dry_run, allow_unhashed=args.allow_unhashed)
    except DeployError as e:
        print(f"❌ {e}")
        sys.exit(1)
