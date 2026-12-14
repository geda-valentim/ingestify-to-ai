#!/usr/bin/env python3
"""
Manage execution engines (spec 0003) from the server shell.

    python scripts/engines.py keygen
        Print a new key pair for sealing engine credentials. The public key goes
        to ENGINE_SECRETS_PUBLIC_KEY (api, CLI); the private key ONLY to the
        worker-remote service (ENGINE_SECRETS_PRIVATE_KEYS[_FILE]).

    python scripts/engines.py import-env [--prefix MODAL_ACCOUNT_] [--limit-usd 30] [--apply] < accounts.env
        Import Modal accounts given as {prefix}{N}_NAME / _ID / _SECRET (N = 1..19)
        on standard input - e.g. another project's .env. Engines are created or
        updated by slug (modal_{N}), always PAUSED, with credentials sealed to the
        public key. Without --apply nothing is written: it only shows the plan.

    python scripts/engines.py import-modal-toml [--path ~/.modal.toml] [--limit-usd 30] [--apply]
        Same, from the profiles of a Modal CLI config file.

    python scripts/engines.py list
    python scripts/engines.py set-gpus gpu0:16:RTX5060Ti[:GPU-uuid]
    python scripts/engines.py set-capacity local transcription --workers 2 --gpu-ref gpu0
    python scripts/engines.py set-capacity modal_1 transcription --workers 2 --gpu-type L4
        Inspect engines, declare the local GPUs, and set how each feature runs on
        an engine. Changes are validated against VRAM (summed over every feature on a
        shared local GPU) and audited.

    python scripts/engines.py routes show [--json]
    python scripts/engines.py routes set transcription --step local [--step "modal_1,modal_2 fill_first min_wait=600"]
        [--max-attempts 3] [--fallback local_direct|hold] [--on-no-engine hold|fail --fail-after 3600]
        [--max-wait 21600]
    python scripts/engines.py routes set document_conversion --step local [--step "modal_1,modal_2,modal_3,modal_4 min_backlog=260"] [--user-limit-usd 5]
    python scripts/engines.py routes set vision --step local [--step "modal_1,modal_2,modal_3,modal_4 min_backlog=15"]
    python scripts/engines.py routes set vision --step local \
        --step "modal_1,modal_2 min_backlog=15 rule.priority.min_backlog=1 rule.flex.min_backlog=1 rule.flex.remote_queue_ahead=2" \
        [--tier "priority cap_weight=2"] [--tier "flex max_wait=43200"]
        Service tiers (spec 0025): a remote step may list the tiers it takes
        (tiers=standard,priority; a colab engine's step must say tiers=flex) and per-tier rules
        (rule.<priority|flex>.min_wait|min_backlog|remote_queue_ahead=N) that replace
        the step's base condition, which stays standard's. --tier sets a tier's
        cap_weight (1-10) and max_wait (seconds). Used only with ENGINE_SERVICE_TIERS_ENABLED.
    python scripts/engines.py routes delete transcription
        Feature routes (spec 0003): with a route, the feature's items queue in the
        backlog and the dispatcher (worker-dispatch, compose profile `engines`)
        places them step by step - transcription per job, document_conversion per
        PDF page, vision per /images/describe|ocr request (/images/analyze is placed
        inline by the API, on local engines only). Deleting a route drains its
        backlog back to the default path. A remote step needs its engines active and
        deployed, and a running worker-remote. A vision or document_conversion route
        with a remote step needs a local step, cannot mix local and remote engines in
        one step, and its remote steps overflow: without min_wait/min_backlog they get
        min_backlog=15 for vision (docs/runbooks/vision-remote.md) and min_backlog=260
        for pages (docs/runbooks/docling-remote.md).

    python scripts/engines.py budget modal_1 --limit-usd 30 [--min-remaining-usd 0.5] [--tz UTC] [--anchor-day 1]
    python scripts/engines.py activate modal_1 | pause modal_1
        A remote engine's ceiling per period, and its lifecycle. Activation needs a
        passing `test`, a budget, a verified deploy and executions_per_worker=1.

  Remote engines (spec 0003, slice 4a) - run these in worker-remote, the only
  service holding the private keys:
    docker compose --profile engines run --rm worker-remote python scripts/engines.py ...

    python scripts/engines.py modal-lock [--feature vision|document_conversion|faces]
        Regenerate the feature's hashed lock (every pin with sha256 hashes) with
        `uv pip compile`: requirements-whisper-modal.lock for transcription (the
        default), requirements-vision-modal.lock for vision,
        requirements-docling-modal.lock for document_conversion,
        requirements-faces-modal.lock for faces. Talks to the package indexes only.

    python scripts/engines.py test --engine modal_1 [--spend]
        Open the engine's credentials and check them against Modal: auth,
        workspace, is the app deployed. Starts no container. --spend also reads the
        account's billing report for the current period (free).

    python scripts/engines.py modal-deploy --engine modal_1 [--feature transcription|vision|document_conversion|faces] [--dry-run] [--allow-unhashed]
        Build and deploy the feature's app (ingestify-whisper, ingestify-vision for
        vision, ingestify-docling for document_conversion, the CPU-only
        ingestify-faces for faces) with the engine's binding, verify it with the
        CPU-only meta() function, and record the fingerprint on the engine
        (document_conversion also records the deployed docling version and model
        manifest; faces the verified face model list and runtime versions).

  Several accounts (slice 4c), each in turn - one failing never stops the next:
    python scripts/engines.py modal-deploy --all [--dry-run]
    python scripts/engines.py test --all
    python scripts/engines.py reconcile [--engine modal_2]
        The last one reads the billing reports now (worker-remote also does it every
        10 min): keeps the larger figure, alerts at soft_pct and at exhaustion.

  Benchmark (slice 4b; Appendix H of the spec). Remote costs money: it prints the
  pessimistic estimate, asks for confirmation (or --yes), reserves --max-usd in the
  ledger and cuts each (gpu, E) at its share. Samples are paths inside the container
  (./tmp is /tmp/ingestify in worker-remote), optionally path:seconds:
    python scripts/engines.py benchmark --engine modal_1 --sample /tmp/ingestify/bench/a.mp3:240 \
        --gpus T4,L4,A10G --concurrency 1 --max-usd 0.30 [--plan] [--yes] [--apply]
    python scripts/engines.py benchmark --engine local --sample ./tmp/bench/a.mp3:240 --concurrency 1,2
        (local: prints the one-off container command that runs it next to the live workers)
    python scripts/engines.py speed [--engine modal_1]
        What the estimate uses per (engine, feature, gpu, E): learned from 50 rows on.

  The colab engine (spec 0026, docs/runbooks/colab-flex.md): flex vision in blocks on a
  short-lived Google Colab session paid with a plan's monthly compute units:
    python scripts/engines.py colab-login-check --adc-file - < adc.json | --engine colab_1
        The credential against the account (CU balance, rate, active sessions), no session
        opened. --engine opens the sealed one: worker-remote only.
    python scripts/engines.py colab-import --slug colab_1 --adc-file - [--monthly-cu 200] [--gpu T4] [--apply] < adc.json
        Create the engine (paused) from the authorized_user JSON of `gcloud auth
        application-default login` and seal client_id, client_secret and refresh_token;
        limit_usd = monthly_cu x usd_per_cu. api container (public key).
    python scripts/engines.py colab-config --engine colab_1 [monthly_cu=150 start_min_items=30 ...]
    python scripts/engines.py colab-status --engine colab_1

Inside Docker (the API container has the database and the public key):
    docker compose exec -T api python scripts/engines.py import-env < /path/to/.env
    docker compose exec -T api python scripts/engines.py import-env --apply < /path/to/.env

Secrets are never printed, logged or put in the environment; only the last four
characters of a token id are shown.
"""

import argparse
import io
import sys
from pathlib import Path
from typing import Optional

ROOT_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR / "backend"))

from shared.engines.importer import accounts_from_env, accounts_from_modal_toml, plan_and_apply  # noqa: E402
from shared.engines.redact import install_log_redaction  # noqa: E402
from shared.engines.sealing import SealingError, generate_keypair  # noqa: E402

install_log_redaction()


def _print_plan(rows: list, applied: bool) -> None:
    print(f"\n{'slug':<10} {'token id':<10} {'limit':>8}  action / name")
    for r in rows:
        limit = f"{float(r['limit_usd']):.2f}" if r["limit_usd"] is not None else "-"
        print(f"{r['slug']:<10} {r['token_id']:<10} {limit:>8}  {r['action']:<22} {r['name']}")
    if applied:
        print("\n✅ Applied. Engines are PAUSED: nothing runs on them until an admin activates them.")
    else:
        print("\nDry run: nothing was written. Re-run with --apply to import.")


def _import(accounts: list, limit_usd: Optional[float], apply: bool) -> int:
    from shared.config import get_settings
    from shared.database import SessionLocal

    if not accounts:
        print("No accounts found.")
        return 1
    public_key = get_settings().engine_secrets_public_key
    if apply and not public_key:
        print("❌ ENGINE_SECRETS_PUBLIC_KEY is not set: run `keygen` and configure it first.")
        return 1

    db = SessionLocal()
    try:
        rows = plan_and_apply(db, accounts, public_key, limit_usd, apply)
    except SealingError as e:
        db.rollback()
        print(f"❌ {e}")
        return 1
    finally:
        db.close()
    _print_plan(rows, apply)
    return 0


def _manage(args) -> int:
    import json

    from shared.config import get_settings
    from shared.database import SessionLocal
    from shared.engines.capacity import Binding, CapacityError
    from shared.engines.store import VersionConflict, engine_view, ensure_local_engine, set_binding, set_local_gpus
    from shared.models import Engine

    vision_model_id = get_settings().vision_model_id
    db = SessionLocal()
    try:
        ensure_local_engine(db)
        if args.command == "list":
            views = [engine_view(db, e, alive_by_feature=_alive(), vision_model_id=vision_model_id)
                     for e in db.query(Engine).order_by(Engine.is_system.desc(), Engine.slug)]
            if args.json:
                print(json.dumps(views, indent=1, default=str))
                return 0
            for v in views:
                limit = v["budget"]["limit_usd"]
                print(f"\n{v['slug']:<10} {v['adapter_type']:<6} {v['status']:<7} limit={limit if limit is not None else '-'}")
                for feature, f in v["features"].items():
                    alive = f" alive={f['workers_alive']}/{f['workers_configured']}" if "workers_alive" in f else ""
                    print(f"  {feature:<20} {f['binding']} capacity={f['capacity']} in_flight={f['in_flight']}"
                          f" {f['deploy_state']}{alive}")
                for g in v["gpu_budget"]:
                    print(f"  VRAM {g['gpu']}: {g['budgeted_gb']} of {g['vram_gb']} GB ({' + '.join(g['terms']) or 'unused'})")
                if v["config_error"]:
                    print(f"  ⚠ {v['config_error']['message']}")
            return 0

        engine = db.query(Engine).filter(Engine.slug == getattr(args, "engine", "local")).first()
        if engine is None:
            print(f"❌ No engine {getattr(args, 'engine', 'local')!r}")
            return 1
        if args.command == "set-capacity":
            binding = None
            if not args.remove:
                if args.workers is None:
                    print("❌ --workers is required (or --remove)")
                    return 1
                binding = Binding(workers=args.workers, executions_per_worker=args.executions_per_worker,
                                  gpu_type=args.gpu_type, gpu_ref=args.gpu_ref, cpu=args.cpu,
                                  vram_override_gb=args.vram_override_gb)
            set_binding(db, engine, args.feature, binding, version=None, actor_user_id=None, auth_method="cli",
                        vision_model_id=vision_model_id)
        else:
            declared = []
            for spec in args.gpu:
                parts = spec.split(":")
                declared.append({"ref": parts[0], "vram_gb": float(parts[1]),
                                 "name": parts[2] if len(parts) > 2 else "",
                                 "uuid": parts[3] if len(parts) > 3 else None,
                                 "vram_reserve_gb": args.reserve_gb})
            set_local_gpus(db, engine, declared, version=None, actor_user_id=None, auth_method="cli",
                           vision_model_id=vision_model_id)
        print(f"✅ {engine.slug} updated (version {engine.version}). Run `list` to see capacity and VRAM.")
        return 0
    except CapacityError as e:
        print(f"❌ {e}")
        for line in e.lines:
            print(f"   {line}")
        return 1
    except (VersionConflict, ValueError) as e:
        print(f"❌ {e}")
        return 1
    finally:
        db.close()


def _routes(args) -> int:
    import json

    from shared.database import SessionLocal
    from shared.engines import routing
    from shared.models import Engine, FeatureRoute

    db = SessionLocal()
    try:
        if args.action == "show":
            engines = {e.id: e for e in db.query(Engine)}
            routes = {r.feature: r for r in db.query(FeatureRoute)}
            views = [routing.describe(routes.get(f), engines, f) for f in routing.all_features()]
            if args.json:
                print(json.dumps(views, indent=1, default=str))
                return 0
            for v in views:
                if v["implicit"]:
                    print(f"{v['feature']:<20} no route: today's path")
                    continue
                print(f"{v['feature']:<20} {v['state']} v{v['version']} fallback={v['dispatcher_fallback']} "
                      f"max_attempts={v['max_attempts']} on_no_engine={v['on_no_engine']} "
                      f"max_wait={v.get('max_wait_seconds') or routing.DEFAULT_MAX_WAIT_SECONDS}s"
                      + (f" tiers={v['tiers']}" if v.get("tiers") else ""))
                for s in v["steps"]:
                    slugs = ",".join(e["slug"] or e["id"] for e in s["engines"])
                    extra = " ".join(f"{k}={s[k]}" for k in ("when", "spend_cap", "scale_out_after_seconds",
                                                             "tiers", "tier_rules") if s.get(k))
                    print(f"  {s['position']}. [{slugs}] {s['group_strategy']} {extra}")
            return 0
        if args.action == "set":
            spec = routing.RouteSpec(
                steps=[routing.parse_step(text) for text in args.step], max_attempts=args.max_attempts,
                dispatcher_fallback=args.fallback, on_no_engine=args.on_no_engine,
                fail_after_seconds=args.fail_after, remote_allowed_for=args.remote_allowed_for,
                user_period_limit_usd=args.user_limit_usd, remote_data_notice=args.remote_data_notice,
                max_wait_seconds=args.max_wait,
                tiers=dict(routing.parse_tier(text) for text in args.tier) or None,
            )
            route, warnings = routing.put_route(db, args.feature, spec, version=None, actor_user_id=None,
                                                auth_method="cli")
            for w in warnings:
                print(f"⚠ {w}")
            print(f"✅ {args.feature} route saved (version {route.version}). Items now queue in the backlog; "
                  f"the dispatcher runs in worker-dispatch (docker compose --profile engines up -d worker-dispatch).")
            return 0
        routing.drain_route(db, args.feature, actor_user_id=None, auth_method="cli")
        print(f"✅ {args.feature} route is draining: its backlog returns to the default path, then it is removed.")
        return 0
    except (routing.RouteError, routing.VersionConflict, LookupError, ValueError) as e:
        db.rollback()
        print(f"❌ {e}")
        return 1
    finally:
        db.close()


def _lifecycle(args) -> int:
    from shared.database import SessionLocal
    from shared.engines import store
    from shared.models import Engine

    db = SessionLocal()
    try:
        engine = db.query(Engine).filter(Engine.slug == args.engine).first()
        if engine is None:
            print(f"❌ No engine {args.engine!r}")
            return 1
        if args.command == "budget":
            store.set_budget(db, engine, limit_usd=args.limit_usd, min_remaining_usd=args.min_remaining_usd,
                             soft_pct=args.soft_pct, period_tz=args.tz, period_anchor_day=args.anchor_day,
                             version=None, actor_user_id=None, auth_method="cli")
            print(f"✅ {engine.slug}: limit US$ {engine.limit_usd} per period "
                  f"(min remaining {engine.min_remaining_usd}, {engine.period_tz}, day {engine.period_anchor_day})")
            return 0
        fingerprint_of = None
        if engine.adapter_type != "local":
            from workers.engines.remote import expected_fingerprint as fingerprint_of
        store.set_status(db, engine, "active" if args.command == "activate" else "paused", version=None,
                         actor_user_id=None, auth_method="cli", fingerprint_of=fingerprint_of)
        print(f"✅ {engine.slug} is {engine.status}.")
        return 0
    except store.EngineStateError as e:
        db.rollback()
        print(f"❌ {e}")
        for problem in e.problems:
            print(f"   - {problem}")
        return 1
    finally:
        db.close()


def _remote(args) -> int:
    if args.command == "modal-lock":
        import subprocess

        if args.feature in ("vision", "document_conversion"):
            if args.feature == "vision":
                from workers.engines.modal_apps.vision_files import LOCK_FILE, REQUIREMENTS_IN
            else:
                from workers.engines.modal_apps.docling_files import LOCK_FILE, REQUIREMENTS_IN
            # torch comes from the cu129 index named in the .in; the lock keeps the index lines
            extra = ["--emit-index-url", "--index-strategy", "unsafe-best-match"]
        elif args.feature == "faces":
            from workers.engines.modal_apps.faces_files import LOCK_FILE, REQUIREMENTS_IN
            extra = []  # PyPI only: no torch, no CUDA
        else:
            from workers.engines.modal_apps.files import LOCK_FILE, REQUIREMENTS_IN
            extra = []
        command = ["uv", "pip", "compile", str(REQUIREMENTS_IN), "--generate-hashes", "--python-version", "3.13",
                   "--python-platform", "x86_64-manylinux_2_28", "--no-header", *extra, "-o", str(LOCK_FILE)]
        print("Running: " + " ".join(command))
        try:
            return subprocess.run(command, env={"PATH": __import__("os").environ.get("PATH", "/usr/bin:/bin"),
                                                "HOME": "/tmp", "LANG": "C.UTF-8"}).returncode
        except FileNotFoundError:
            print("❌ uv is not installed here (pip install uv), or run the same command on any machine with uv.")
            return 1

    if args.command == "modal-deploy":
        from workers.engines.modal_deploy import DeployError, deploy, deploy_all
        if args.all == bool(args.engine):
            print("❌ Pass --engine <slug> or --all")
            return 1
        if args.all:
            summary = deploy_all(args.feature, dry_run=args.dry_run, allow_unhashed=args.allow_unhashed)
            return 0 if summary and not any(v.startswith("FAILED") for v in summary.values()) else 1
        try:
            deploy(args.engine, args.feature, dry_run=args.dry_run, allow_unhashed=args.allow_unhashed)
            return 0
        except DeployError as e:
            print(f"❌ {e}")
            return 1

    if args.command == "reconcile":
        import json

        from workers.engines.remote_tasks import reconcile_now
        print(
            json.dumps(
                reconcile_now(only=args.engine, human=True), indent=1, default=str
            )
        )
        return 0

    # test
    import json

    from workers.engines.remote_tasks import test_all_now, test_engine_now
    if args.all == bool(args.engine):
        print("❌ Pass --engine <slug> or --all")
        return 1
    if args.all:
        reports = test_all_now()
        for slug, report in reports.items():
            print(f"{slug:<12} {'ok' if report.get('ok') else report.get('code')}: {report.get('detail')}")
        return 0 if reports and all(r.get("ok") for r in reports.values()) else 1
    report = test_engine_now(args.engine)
    print(json.dumps(report, indent=1))
    if args.spend and report.get("ok"):
        from datetime import datetime

        from shared.database import SessionLocal
        from shared.engines import budget
        from shared.models import Engine
        from workers.engines import remote
        from workers.engines.remote_tasks import _next_period

        db = SessionLocal()
        try:
            engine = db.query(Engine).filter(Engine.slug == args.engine).first()
            db.expunge(engine)
        finally:
            db.close()
        start = budget.period_start(engine, datetime.utcnow())
        spent = remote.adapter_factory(engine, remote.open_credentials(engine)).provider_spend(
            start, _next_period(engine, start))
        print(f"Reported spend since {start}: US$ {spent} (Modal's report lags a few minutes)")
    return 0 if report.get("ok") else 1


def _speed(args) -> int:
    import json

    from shared.database import SessionLocal
    from shared.engines import speed
    from shared.engines.capacity import bindings
    from shared.models import Engine

    db = SessionLocal()
    try:
        query = db.query(Engine).order_by(Engine.slug)
        if args.engine:
            query = query.filter(Engine.slug == args.engine)
        rows = []
        for engine in query:
            for feature, binding in bindings(engine.config or {}).items():
                stats = speed.compute(db, engine.id, feature, binding.gpu_type or binding.gpu_ref,
                                      binding.executions_per_worker)
                rows.append({"engine": engine.slug, "feature": feature, **stats.view()})
    finally:
        db.close()
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    for r in rows:
        print(f"{r['engine']:<10} {r['feature']:<20} {r['gpu']:<6} E={r['executions_per_worker']} "
              f"rows={r['rows']} s_p20={r['s_p20']} cold_p80={r['cold_s_p80']} "
              f"q95 US$/h={r['usd_per_audio_hour_q95']} source={r['source']}"
              + ("" if r["learned"] else f" (worst case until {r['needs_rows']} more rows)"))
    return 0


def _alive() -> dict:
    try:
        from shared.engines.features import FEATURES
        from shared.engines.liveness import alive
        from shared.redis_client import get_redis_client

        client = get_redis_client().client
        return {f: alive(f, client) for f in FEATURES}
    except Exception:
        return {}


# --- the colab engine (spec 0026) ------------------------------------------------------------

COLAB_ADC_FIELDS = ("client_id", "client_secret", "refresh_token")


def _read_adc(path: str) -> dict:
    """The three fields of a `gcloud auth application-default login` authorized_user JSON (never printed)"""
    import json

    # "-": standard input. The containers drop to an unprivileged user, so a mounted 0600 file of
    # the host is unreadable inside them; `... --adc-file - < adc.json` always works
    data = json.loads(sys.stdin.read() if path == "-" else Path(path).read_text())
    if not isinstance(data, dict) or data.get("type") != "authorized_user":
        data = data if isinstance(data, dict) else {}
        raise ValueError(f"{path}: not an authorized_user credential (type {data.get('type')!r})")
    missing = [k for k in COLAB_ADC_FIELDS if not isinstance(data.get(k), str) or not data[k].strip()]
    if missing:
        raise ValueError(f"{path}: missing {', '.join(missing)}")
    return {k: data[k].strip() for k in COLAB_ADC_FIELDS}


def _colab_report(report) -> int:
    if report.ok:
        print(f"✅ {report.detail}")
        return 0
    print(f"❌ {report.code}: {report.detail}")
    return 1


def _colab_login_check(args) -> int:
    """The credential against the Colab account, without opening a session (balance, rate, sessions)"""
    from shared.engines.redact import register_secret
    from workers.engines.adapters.colab import ColabAdapter

    if args.adc_file:
        credentials = _read_adc(args.adc_file)
        for value in credentials.values():
            register_secret(value)
        return _colab_report(ColabAdapter({"id": "login-check", "slug": "login-check", "config": {}},
                                          credentials).test_connection())
    from shared.database import SessionLocal
    from shared.models import Engine
    from workers.engines import remote

    with SessionLocal() as db:
        engine = db.query(Engine).filter(Engine.slug == args.engine, Engine.adapter_type == "colab").first()
        if engine is None:
            print(f"❌ No colab engine {args.engine!r}")
            return 1
        db.expunge(engine)
    return _colab_report(remote.adapter_factory(engine, remote.open_credentials(engine)).test_connection())


def _colab_set(db, engine, values: dict) -> None:
    """config["colab"] merged with `values`, validated and audited; limit_usd follows monthly_cu x usd_per_cu"""
    from shared.engines import colab, store
    from shared.engines.capacity import validate_engine_config
    from shared.models import Engine

    # Under the engine's row lock, re-read: the session manager writes config.colab_usage too
    db.query(Engine).filter(Engine.id == engine.id).with_for_update().populate_existing().one()
    config = dict(engine.config or {})
    before = dict(config.get("colab") or {})
    after = {**before, **values}
    config["colab"] = after
    validate_engine_config("colab", config)
    engine.config = config
    engine.version = (engine.version or 0) + 1
    store.audit(db, actor_user_id=None, auth_method="cli", ip=None, action="engine.colab_config", engine=engine,
                before={"colab": before}, after={"colab": after})
    # The derived ceiling in the same transaction, under the same lock: two concurrent changes can
    # never leave settings and limit_usd disagreeing
    limit = colab.limit_usd(config)
    if engine.limit_usd is None or engine.limit_usd != limit:
        previous = engine.limit_usd
        if previous is None:
            engine.min_remaining_usd = 0
        if engine.health == "exhausted" and (previous is None or limit > previous):
            engine.health, engine.health_reason, engine.health_until = "unknown", None, None
        engine.limit_usd = limit
        store.audit(db, actor_user_id=None, auth_method="cli", ip=None, action="engine.set_budget", engine=engine,
                    before={"limit_usd": str(previous) if previous is not None else None},
                    after={"limit_usd": str(limit), "source": "colab.monthly_cu x colab.usd_per_cu"})
    db.commit()


def _parse_colab_values(pairs, stored=None) -> dict:
    """key=value pairs, converted by ColabConfig together with the engine's stored settings (cross-field rules)"""
    from shared.engines.colab import ColabConfig

    values = {}
    for pair in pairs or []:
        key, _, value = pair.partition("=")
        if key not in ColabConfig.model_fields or not value:
            raise ValueError(f"unknown setting {pair!r}; one of: {', '.join(ColabConfig.model_fields)}")
        values[key] = value
    # Validated (and converted) by the model, stored as JSON-friendly text/numbers
    clean = ColabConfig(**{**(stored or {}), **values}).model_dump(mode="json")
    return {k: clean[k] for k in values}


def _colab(args) -> int:
    import json

    if args.command == "colab-login-check":
        try:
            return _colab_login_check(args)
        except (OSError, ValueError) as e:
            print(f"❌ {e}")
            return 1

    from shared.config import get_settings
    from shared.database import SessionLocal
    from shared.engines import colab, colab_stats, store
    from shared.engines.capacity import CapacityError, validate_engine_config
    from shared.models import AdminAudit, Engine

    db = SessionLocal()
    try:
        if args.command == "colab-import":
            credentials = _read_adc(args.adc_file)
            engine = db.query(Engine).filter(Engine.slug == args.slug).first()
            if engine is not None and engine.adapter_type != "colab":
                print(f"❌ {args.slug} is a {engine.adapter_type} engine")
                return 1
            action = "create" if engine is None else "update-credentials"
            print(f"{args.slug}: {action} (client …{credentials['client_id'][-4:]}, gpu {args.gpu}, "
                  f"monthly_cu {args.monthly_cu if args.monthly_cu is not None else 'unchanged'})")
            if not args.apply:
                print("Plan only: --apply writes (the engine stays paused).")
                return 0
            public = get_settings().engine_secrets_public_key
            if not public:
                print("❌ ENGINE_SECRETS_PUBLIC_KEY is not set: run this in the api container")
                return 1
            if engine is None:
                config = {"features": {"vision": {"gpu_type": args.gpu, "workers": 1, "executions_per_worker": 1}},
                          "colab": {}}
                validate_engine_config("colab", config)
                engine = Engine(slug=args.slug, display_name=args.name or args.slug, adapter_type="colab",
                                config=config, deployments={}, status="paused", health="unknown",
                                credentials_masked={})
                db.add(engine)
                db.flush()  # the id is part of what the credentials are sealed to
                db.add(AdminAudit(auth_method="cli", action="engine.created", target_type="engine",
                                  target_id=engine.id, before=None, after={"slug": engine.slug, "adapter_type": "colab"}))
                db.commit()
            if engine.status == "active":
                # New credentials are untested: the engine stops taking work (its session stops on the
                # manager's next cycle) until `test` passes and it is activated again
                store.set_status(db, engine, "paused", version=None, actor_user_id=None, auth_method="cli")
                print(f"⏸  {engine.slug} paused: test and activate it again after the import")
            store.set_credentials(db, engine, credentials, public_key=public, version=None, actor_user_id=None,
                                  auth_method="cli")
            values = {"monthly_cu": str(args.monthly_cu)} if args.monthly_cu is not None else {}
            _colab_set(db, engine, _parse_colab_values([f"{k}={v}" for k, v in values.items()],
                                                       (engine.config or {}).get("colab")))
            print(f"✅ {engine.slug}: credentials sealed, limit US$ {engine.limit_usd} per period, status "
                  f"{engine.status}. Next: `engines.py test --engine {engine.slug}` (worker-remote), then activate.")
            return 0

        engine = db.query(Engine).filter(Engine.slug == args.engine, Engine.adapter_type == "colab").first()
        if engine is None:
            print(f"❌ No colab engine {args.engine!r}")
            return 1
        if args.command == "colab-config":
            if args.values:
                _colab_set(db, engine, _parse_colab_values(args.values, (engine.config or {}).get("colab")))
                print(f"✅ {engine.slug} updated; limit US$ {engine.limit_usd} per period")
            print(json.dumps(colab.settings(engine.config).model_dump(mode="json"), indent=1))
            return 0
        print(json.dumps(colab_stats.view(db, engine), indent=1, default=str))  # colab-status
        return 0
    except (CapacityError, ValueError, OSError, store.EngineStateError) as e:
        db.rollback()
        print(f"❌ {e}")
        return 1
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Manage Ingestify execution engines (spec 0003).")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("keygen", help="print a new key pair for sealing engine credentials")

    env = sub.add_parser("import-env", help="import Modal accounts from env lines on stdin")
    env.add_argument("--prefix", default="MODAL_ACCOUNT_")
    env.add_argument("--limit-usd", type=float, help="monthly ceiling to set on each imported account")
    env.add_argument("--apply", action="store_true", help="write; without it only the plan is shown")

    toml = sub.add_parser("import-modal-toml", help="import Modal accounts from a Modal CLI config")
    toml.add_argument("--path", default=str(Path.home() / ".modal.toml"))
    toml.add_argument("--limit-usd", type=float)
    toml.add_argument("--apply", action="store_true")

    show = sub.add_parser("list", help="engines, their capacity and VRAM budget")
    show.add_argument("--json", action="store_true")

    cap = sub.add_parser("set-capacity", help="set how a feature runs on an engine")
    cap.add_argument("engine", help="slug, e.g. local or modal_1")
    cap.add_argument("feature", help="transcription | document_conversion | vision | faces")
    cap.add_argument("--workers", type=int, help="Modal containers, or local replicas (declared)")
    cap.add_argument("--executions-per-worker", type=int, default=1)
    cap.add_argument("--gpu-type", help="remote: e.g. L4, T4, A10G")
    cap.add_argument("--gpu-ref", help="local: a declared GPU (see set-gpus); omit for CPU work")
    cap.add_argument("--cpu", type=float)
    cap.add_argument("--vram-override-gb", type=float)
    cap.add_argument("--remove", action="store_true", help="stop running this feature on the engine")

    gpus = sub.add_parser("set-gpus", help="declare the local engine's physical GPUs")
    gpus.add_argument("gpu", nargs="+", help="ref:vram_gb[:name[:uuid]], e.g. gpu0:16:RTX5060Ti:GPU-1234")
    gpus.add_argument("--reserve-gb", type=float, default=1.0)

    routes = sub.add_parser("routes", help="show, set or remove feature routes")
    routes_sub = routes.add_subparsers(dest="action", required=True)
    routes_show = routes_sub.add_parser("show")
    routes_show.add_argument("--json", action="store_true")
    routes_set = routes_sub.add_parser("set")
    routes_set.add_argument("feature")
    routes_set.add_argument("--step", action="append", required=True,
                            help='engines and options, in order, e.g. "local" or "modal_1,modal_2 fill_first min_wait=600"')
    routes_set.add_argument("--max-attempts", type=int, default=3)
    routes_set.add_argument("--fallback", choices=["local_direct", "hold"], default="local_direct",
                            help="while the dispatcher is down: send new items straight to the local workers, or hold them")
    routes_set.add_argument("--on-no-engine", choices=["hold", "fail"], default="hold")
    routes_set.add_argument("--remote-allowed-for", choices=["admins", "all"], default="admins",
                            help="who may have items sent to remote engines (all requires --user-limit-usd)")
    routes_set.add_argument("--user-limit-usd", type=float,
                            help="per-user spend ceiling per period on remote engines (required with all)")
    routes_set.add_argument("--remote-data-notice", help="shown to users whose media may leave this server")
    routes_set.add_argument("--fail-after", type=int, help="seconds before on-no-engine=fail fails an item")
    routes_set.add_argument("--max-wait", type=int,
                            help="seconds an item may wait in the backlog before it fails with QUEUE_WAIT_EXCEEDED "
                                 "(default 21600 = 6 h)")
    routes_set.add_argument("--tier", action="append", default=[],
                            help='a service tier\'s route-wide values, e.g. "priority cap_weight=2" or '
                                 '"flex max_wait=43200" (spec 0025)')
    routes_delete = routes_sub.add_parser("delete")
    routes_delete.add_argument("feature")

    budget_p = sub.add_parser("budget", help="set a remote engine's spending ceiling per period")
    budget_p.add_argument("engine")
    budget_p.add_argument("--limit-usd", type=float, required=True)
    budget_p.add_argument("--min-remaining-usd", type=float)
    budget_p.add_argument("--soft-pct", type=int)
    budget_p.add_argument("--tz", help="IANA time zone of the period (default UTC)")
    budget_p.add_argument("--anchor-day", type=int, help="first day of the period, 1-28 (default 1)")
    for name in ("activate", "pause"):
        life = sub.add_parser(name, help=f"{name} an engine")
        life.add_argument("engine")

    lock_p = sub.add_parser("modal-lock", help="regenerate the hashed requirements lock of a Modal image")
    lock_p.add_argument("--feature", default="transcription",
                        choices=("transcription", "vision", "document_conversion", "faces"))
    test = sub.add_parser("test", help="check a remote engine's credentials and deployment (no GPU)")
    test.add_argument("--engine", help="slug, e.g. modal_1")
    test.add_argument("--all", action="store_true", help="every remote engine with credentials, in turn")
    test.add_argument("--spend", action="store_true", help="also read the account's billing report")
    deploy_p = sub.add_parser("modal-deploy", help="deploy a feature's Modal app to an engine's Modal account")
    deploy_p.add_argument("--engine", help="slug, e.g. modal_1")
    deploy_p.add_argument("--all", action="store_true",
                          help="every Modal engine with credentials and a binding, one after the other")
    deploy_p.add_argument("--feature", default="transcription")
    deploy_p.add_argument("--dry-run", action="store_true")
    deploy_p.add_argument("--allow-unhashed", action="store_true",
                          help="deploy even if the requirements lock has no hashes (recorded on the engine)")

    recon = sub.add_parser("reconcile", help="read the providers' spend reports now (as the 10-min beat does)")
    recon.add_argument("--engine", help="one engine (paused ones too); default every active remote engine")

    from workers.engines.benchmark import add_arguments as benchmark_arguments
    bench = sub.add_parser("benchmark", help="measure speed, US$/h of audio and VRAM per (gpu, E); remote costs money")
    benchmark_arguments(bench)

    speed_p = sub.add_parser("speed", help="learned speed and cost per (engine, feature, gpu, E), from the ledger")
    speed_p.add_argument("--engine", help="one engine (default all)")
    speed_p.add_argument("--json", action="store_true")

    # The colab engine (spec 0026; docs/runbooks/colab-flex.md)
    cimp = sub.add_parser("colab-import", help="create a colab engine (paused) and seal its credentials "
                                               "from a gcloud application-default authorized_user JSON")
    cimp.add_argument("--slug", required=True)
    cimp.add_argument("--adc-file", required=True)
    cimp.add_argument("--name")
    cimp.add_argument("--gpu", default="T4", choices=("T4", "L4"))
    cimp.add_argument("--monthly-cu", type=float, help="CU per period (default 200); limit_usd follows")
    cimp.add_argument("--apply", action="store_true", help="write; without it only the plan is shown")
    ccfg = sub.add_parser("colab-config", help="show or change a colab engine's settings (config.colab)")
    ccfg.add_argument("--engine", required=True)
    ccfg.add_argument("values", nargs="*", help="key=value, e.g. monthly_cu=150 start_min_items=30")
    ccfg.add_argument("--show", action="store_true", help="print the settings (the default without values)")
    cst = sub.add_parser("colab-status", help="a colab engine's live session and the period's metrics")
    cst.add_argument("--engine", required=True)
    clog = sub.add_parser("colab-login-check", help="check a colab credential against the account "
                                                    "without opening a session")
    who = clog.add_mutually_exclusive_group(required=True)
    who.add_argument("--adc-file", help="an authorized_user JSON (nothing is written)")
    who.add_argument("--engine", help="the sealed credentials of an engine (worker-remote only)")

    parser.add_argument(
        "--installation-principal",
        help="explicit registered installation CLI principal (before the command)",
    )
    args = parser.parse_args(argv)
    from shared.access import policy

    if policy.enabled() and args.command not in ("keygen", "modal-lock"):
        from shared.access import legacy
        from shared.database import SessionLocal

        with SessionLocal() as db:
            policy.epoch(db, True)
            legacy.installation(db, args.installation_principal)
            from shared.models import AdminAudit

            db.add(
                AdminAudit(
                    actor_user_id=args.installation_principal,
                    auth_method="cli",
                    action="engine.cli_command",
                    target_type="installation",
                    target_id=args.command,
                )
            )
            db.commit()
        legacy.installation_context.set(args.installation_principal)

    if args.command == "keygen":
        public, private = generate_keypair()
        print("# Public key: set on the api service (and wherever the CLI runs)")
        print(f"ENGINE_SECRETS_PUBLIC_KEY={public}")
        print("# Private key: ONLY for worker-remote, preferably as a file (ENGINE_SECRETS_PRIVATE_KEYS_FILE)")
        print(f"ENGINE_SECRETS_PRIVATE_KEYS={private}")
        return 0

    if args.command == "import-env":
        if sys.stdin.isatty():
            print("Pipe the env lines on stdin, e.g. `... import-env < accounts.env`.")
            return 1
        from dotenv import dotenv_values

        values = dotenv_values(stream=io.StringIO(sys.stdin.read()))  # parsed, never exported to os.environ
        return _import(accounts_from_env(values, args.prefix), args.limit_usd, args.apply)

    if args.command in ("list", "set-capacity", "set-gpus"):
        return _manage(args)

    if args.command == "routes":
        return _routes(args)

    if args.command in ("budget", "activate", "pause"):
        return _lifecycle(args)

    if args.command in ("modal-lock", "modal-deploy", "test", "reconcile"):
        return _remote(args)

    if args.command == "benchmark":
        from workers.engines.benchmark import run_command
        return run_command(args)

    if args.command == "speed":
        return _speed(args)

    if args.command.startswith("colab-"):
        return _colab(args)

    if args.command == "import-modal-toml":
        return _import(accounts_from_modal_toml(Path(args.path).read_text()), args.limit_usd, args.apply)
    return 1


if __name__ == "__main__":
    sys.exit(main())
