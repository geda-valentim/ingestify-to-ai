from datetime import datetime
from decimal import Decimal
import json
import sys
import tempfile
import time
from shared.engine_control import registry, maintenance
from shared.engine_control.models import ControlResource
from shared.engine_control.contracts import utc_deadline
from shared.engines.capacity import Binding
from workers.engine_control import common
from workers.engines.modal_apps.apps import APPS, app_for


def pool_count(stats):
    # Modal 1.5 names these runners; older SDKs exposed num_total_containers.
    value = getattr(
        stats, "num_total_runners", getattr(stats, "num_total_containers", None)
    )
    if value is None:
        raise RuntimeError("POOL_OBSERVATION_UNAVAILABLE")
    return int(value)


class ModalControlAdapter:
    def describe(self):
        return registry.descriptor("modal")

    def resource_keys(self, engine, feature, p):
        identity = (engine.config or {}).get("control_identity")
        environment = (engine.config or {}).get("modal_environment") or "main"
        # test/reconcile before identity qualification have no deployment side effect.
        # A feature with no Modal app (refused later by validate) keeps the Whisper key it always had
        app = APPS.get(feature, APPS["transcription"])
        return [f"modal:{identity or engine.id}:{environment}:{app.app_name}"]

    def validate(self, engine, feature, p, db):
        p = common.validate(engine, feature, p, db)
        # The WhisperX manifest belongs to transcription; it never enters another app's deploy
        if feature == "transcription" and (engine.config or {}).get("whisperx_manifest"):
            raise ValueError("WHISPERX_CONTROL_PROFILE_NOT_QUALIFIED")
        if p["provider_settings"]:
            raise ValueError("Unknown Modal provider settings")
        if not (engine.config or {}).get("control_identity"):
            raise ValueError("TEST_CONNECTION_FIRST")
        from shared.engines.pricing import control_config, modal_decorator

        modal_decorator(
            control_config(engine.config or {}, feature, p.get("memory_mb")),
            Binding(**p["binding"]),
            feature,
        )
        return p

    def plan(self, engine, req, p, db):
        base = common.plan(engine, req, p, db)
        if req.type not in ("test", "reconcile"):
            if not engine.credentials_sealed:
                raise ValueError("CREDENTIALS_REQUIRED")
            cleanup = req.type in ("cooldown", "drain_stop")
            if req.max_usd <= 0 and not cleanup:
                raise ValueError("PAID_BUDGET_REQUIRED")
            # Reserve the declared cap conservatively. A reservation is not a provider bill cap.
            base["estimated_max_usd"] = "0" if cleanup else str(req.max_usd)
            if req.type in ("warmup", "start") and not p.get("warm_until"):
                raise ValueError("WARM_EXPIRATION_REQUIRED")
            if p.get("warm_until") and not cleanup:
                from shared.engines.pricing import rate_usd_per_s

                until = utc_deadline(p["warm_until"])
                seconds = max(0, (until - datetime.utcnow()).total_seconds()) + 120
                minimum = max(
                    p["min_ready_replicas"],
                    p["desired_replicas"] if req.type in ("warmup", "start") else 0,
                )
                required = (
                    rate_usd_per_s(engine.config or {}, Binding(**p["binding"]), req.feature)
                    * Decimal(str(seconds))
                    * minimum
                    * Decimal("1.2")
                )
                if req.type in ("deploy", "apply_profile", "restart", "start"):
                    required += Decimal("0.03")
                if req.max_usd < required:
                    raise ValueError(
                        f"A janela de aquecimento exige um teto de pelo menos US$ {required:.4f} (com margem)"
                    )
            if req.type in ("scale", "warmup", "cooldown") and not (
                engine.deployments or {}
            ).get(req.feature, {}).get("control_protocol"):
                raise ValueError("CONTROL_REDEPLOY_REQUIRED")
            if req.type in ("deploy", "apply_profile", "restart"):
                from shared.engines.pricing import control_config
                from workers.engines.modal_apps.files import lock_is_hashed

                # The feature's own app and lock: a vision deploy never reads Whisper's
                if not lock_is_hashed(app_for(req.feature).lock_file):
                    raise ValueError("HASHED_MODEL_LOCK_REQUIRED")
                from workers.engines.modal_apps.fingerprint import deploy_spec

                config = control_config(engine.config or {}, req.feature, p.get("memory_mb"))
                base["artifact_fingerprint"] = deploy_spec(
                    req.feature, config, Binding(**p["binding"])
                )["fingerprint"]
        return base

    def _adapter(self, engine, feature="transcription"):
        from workers.engines import remote

        return remote.for_feature(
            remote.adapter_factory(engine, remote.open_credentials(engine)), feature
        )

    @staticmethod
    def _method(obj, feature):
        """The deployed class method whose pool the autoscaler stats describe"""
        return getattr(obj, app_for(feature).method)

    def apply(self, plan, ctx):
        from shared.models import Engine
        from shared.engine_control import service
        from workers.engines import remote_tasks, modal_deploy
        from workers.engine_control.process import stream_run

        with ctx.Session() as db:
            engine = db.get(Engine, plan["engine_id"])
            db.expunge(engine)
        action = plan["type"]
        if action == "test":
            ctx.admit_effect("test:connection")
            # The connection check reports the app of the operation's feature (not always Whisper's);
            # the identity below stays the account's default state Dict, which resource_keys use
            result = remote_tasks.test_engine_now(
                engine.id,
                session_factory=ctx.Session,
                authorization={"operation_id": ctx.op_id, "generation": ctx.generation},
                feature=plan.get("feature"),
            )
            if not result.get("ok"):
                raise RuntimeError(result.get("code") or "TEST_FAILED")
            ctx.admit_effect("test:identity")
            adapter = self._adapter(engine)
            identity = adapter._state().hydrate(client=adapter.client()).object_id
            with ctx.Session() as db:
                from shared.access import policy
                from workers.engine_control.runner import Cancelled

                if policy.enabled():
                    policy.epoch(db, True)
                op = service.fenced(db, ctx.op_id, ctx.generation)
                policy.operation_authority(db, op, effect=policy.enabled())
                if op.cancel_requested:
                    raise Cancelled()
                if op.deadline <= service.now():
                    raise TimeoutError("OPERATION_DEADLINE")
                e = service.locked_engine(db, engine.id)
                config = dict(e.config or {})
                config["control_identity"] = identity
                e.config = config
                e.version += 1
                db.commit()
            return {"connection": result, "identity_verified": True}
        if action == "reconcile":
            return remote_tasks.reconcile_now(
                only=engine.id,
                session_factory=ctx.Session,
                authorization={"operation_id": ctx.op_id, "generation": ctx.generation},
                human=True,
            )
        p = plan["profile"]
        app_name = app_for(plan["feature"]).app_name
        # The pool this operation scales: overrides of the engine's other app stay untouched
        pool = {
            "feature": plan["feature"],
            "keys": self.resource_keys(engine, plan["feature"], p),
        }
        adapter = self._adapter(engine, plan["feature"])
        if action in ("deploy", "apply_profile", "restart", "start"):
            ctx.event("deploying", "Build e deploy do artifact aprovado", effect=True)
            # Deploy from the frozen desired binding, never mutate the scheduler config early.
            entry = modal_deploy.deploy(
                engine.slug,
                plan["feature"],
                session_factory=ctx.Session,
                run=lambda *a, **k: stream_run(*a, **k, context=ctx),
                out=ctx.log,
                control_profile=p,
                operation_id=ctx.op_id,
                effect_admission=ctx.admit_effect,
            )
            ctx.handles({"deployment": entry})
            engine.deployments = dict(
                engine.deployments or {}, **{plan["feature"]: entry}
            )
            adapter = self._adapter(engine, plan["feature"])
        obj = adapter._runner()
        if not hasattr(obj, "update_autoscaler"):
            raise RuntimeError("SDK_AUTOSCALER_UNAVAILABLE")
        ctx.event("scaling", "Aplicando política do autoscaler", effect=True)
        cold = action in ("cooldown", "drain_stop")
        minimum = 0 if cold else p["min_ready_replicas"]
        if action in ("warmup", "start"):
            minimum = max(minimum, p["desired_replicas"])
        maximum = 0 if cold else p["max_replicas"]
        # Only a paid warm override (a minimum pool or a warm deadline) gets a maintenance
        # record: the watchdog expires it and it blocks credential rotation until it ends.
        # A min-0 policy without warm_until is the profile's own scale-to-zero autoscaler;
        # recording it made the watchdog "expire" it on its first pass and pause the engine.
        warm = not cold and (minimum > 0 or bool(p.get("warm_until")))
        if warm:
            # Persist intent before the paid override; credential deletion is guarded by this record.
            with ctx.Session() as db:
                op = service.fenced(db, ctx.op_id, ctx.generation)
                op.handles = dict(
                    op.handles or {},
                    maintenance={
                        "warm_until": p.get("warm_until"),
                        "min_replicas": minimum,
                        "max_replicas": maximum,
                        "started_at": datetime.utcnow().isoformat(),
                        "identity": engine.config["control_identity"],
                        "cleanup_required": True,
                    },
                )
                for resource in (
                    db.query(ControlResource)
                    .filter_by(operation_id=ctx.op_id)
                    .with_for_update()
                ):
                    resource.maintenance_operation_id = ctx.op_id
                # This override replaces any older one in the provider: one owner per pool.
                maintenance.end_overrides(
                    db, engine.id, keep=ctx.op_id, reason="superseded",
                    superseded_by=ctx.op_id, **pool,
                )
                db.commit()
        ctx.admit_effect("autoscaler")
        obj.update_autoscaler(
            min_containers=minimum,
            max_containers=maximum,
            buffer_containers=0,
            scaledown_window=p["idle_timeout_seconds"],
        )
        if not warm and not cold:
            # The profile's own policy is applied now: no older override survives it.
            with ctx.Session() as db:
                service.fenced(db, ctx.op_id, ctx.generation)
                maintenance.end_overrides(
                    db, engine.id, reason="superseded", superseded_by=ctx.op_id, **pool
                )
                db.commit()
        ctx.handles(
            {
                "policy_applied": {
                    "generation": ctx.generation,
                    "profile_revision": plan["profile_revision"],
                    "min": minimum,
                    "max": maximum,
                    "idle_timeout_seconds": p["idle_timeout_seconds"],
                }
            }
        )
        if minimum:
            # The approved probe uses an actual inference in the deployed model process.
            ctx.event("warming", "Confirmando inferência e containers distintos")
            probes = []
            for _ in range(minimum):
                ctx.check()
                ctx.admit_effect("warm_probe")
                probes.append(obj.control_probe.spawn())
            found = {}
            for call in probes:
                result = call.get(timeout=120)
                if (
                    result.get("ready")
                    and result.get("fingerprint")
                    == engine.deployments[plan["feature"]]["fingerprint"]
                ):
                    found[result["container_id"]] = result
            if len(found) < minimum:
                raise RuntimeError("WARM_POOL_NOT_VERIFIED")
        else:
            found = {}
        # Public Function stats apply to a class method's shared service pool.
        stats = self._method(obj, plan["feature"]).get_current_stats()
        count = pool_count(stats)
        if cold:
            ctx.event("cooling", "Aguardando liberação observada dos containers")
            end = time.monotonic() + min(180, p["idle_timeout_seconds"] + 120)
            while count and time.monotonic() < end:
                ctx.check()
                time.sleep(2)
                count = pool_count(
                    self._method(obj, plan["feature"]).get_current_stats()
                )
            if count:
                raise RuntimeError("COOLDOWN_NOT_VERIFIED")
            if action == "drain_stop":
                with tempfile.TemporaryDirectory(prefix="modal-control-stop-") as home:
                    completed = stream_run(
                        [
                            sys.executable,
                            "-m",
                            "modal",
                            "app",
                            "stop",
                            app_name,
                            "--yes",
                        ],
                        env=adapter.subprocess_env(home),
                        cwd=".",
                        context=ctx,
                        timeout=120,
                    )
                if completed.returncode:
                    raise RuntimeError("DEPLOYMENT_STOP_FAILED")
                report = adapter.test_connection()
                if report.deployed:
                    raise RuntimeError("DEPLOYMENT_STOP_NOT_VERIFIED")
            with ctx.Session() as db:
                service.fenced(db, ctx.op_id, ctx.generation)
                # Verified cold: every override of this pool ended. Finished operations
                # release their reservations; the provider report bounds what they cost.
                maintenance.end_overrides(
                    db, engine.id, reason=action, superseded_by=ctx.op_id, **pool
                )
                db.commit()
        return {
            "replicas_alive": count,
            "ready_replicas": len(found),
            "containers": list(found),
            "model_profile_id": p["model_profile_id"],
            "policy": {"min": minimum, "max": maximum},
            "cold": cold,
            "deployment_stopped": action == "drain_stop",
            "observed_at": datetime.utcnow().isoformat(),
        }

    def observe(self, engine, feature, profile, context):
        adapter = self._adapter(engine, feature)
        obj = adapter._runner()
        meta = adapter.deployed_meta()
        return {
            "replicas_alive": pool_count(self._method(obj, feature).get_current_stats()),
            "fingerprint": meta.get("fingerprint"),
            "ready_replicas": 0,
            "protocol": meta.get("protocol"),
        }

    def reconcile(self, operation, observed):
        p = operation["plan"]
        expected = p.get("artifact_fingerprint") or operation["handles"].get(
            "deployment", {}
        ).get("fingerprint")
        # A metadata match alone never proves that a paid warm pool is ready.
        policy = operation["handles"].get("policy_applied") or {}
        ready = (
            p["type"] in ("deploy", "apply_profile", "restart")
            and not p["profile"]["min_ready_replicas"]
            and policy.get("profile_revision") == p["profile_revision"]
            and policy.get("max") == p["profile"]["max_replicas"]
            and policy.get("min") == 0
            and expected is not None
            and observed.get("fingerprint") == expected
        )
        return {"desired_applied": ready, "safe_to_unlock": ready}

    def cancel(self, operation, context):
        return {"cancel_requested": True, "requires_observation": True}

    @staticmethod
    def _operation_feature(op_id, session_factory):
        """The feature whose app an operation scaled (its plan); Whisper for older plans"""
        from shared.engine_control.models import EngineOperation, OperationPlan

        with session_factory() as db:
            op = db.get(EngineOperation, op_id)
            plan = db.get(OperationPlan, op.plan_id) if op is not None else None
            feature = ((plan.body or {}) if plan is not None else {}).get("feature")
        return feature if feature in APPS else "transcription"

    def expire_maintenance(self, engine, op_id, session_factory, reason="expired"):
        """End a paid warm override.

        `expired` (its warm_until passed): restore the profile's own autoscaler (min 0, the
        profile's max and scaledown window). The engine stays active and its version is
        untouched: the profile is still the approved policy, only the paid minimum ends.
        `budget` (headroom exhausted): stop the pool (max 0) and pause the engine, because
        any new container would spend money the engine no longer has. A profile whose
        policy cannot be read is stopped the same way: restoring a guessed policy is unsafe.
        A provider error raises; the watchdog records it and retries on its next pass.

        The provider write is serialized with newer autoscaler operations by the pool's
        `ControlResource` row lock, held from a re-check of ownership to the end of the
        call. `enqueue` takes that row lock to admit a newer operation, so it either commits
        first (the re-check sees it and nothing is sent) or waits until our request has
        returned (its own policy is then the last word). Without the lock, a cooldown or
        min-0 apply_profile admitted after the watchdog's busy check could be overwritten
        by this stale restore, with no owner left for the watchdog to revisit.
        Cost: job admission (`admission.acquire`, engine row then these rows) on this
        engine waits for the same call, and dispatch waits behind its engine lock.
        """
        from shared.engine_control.models import EngineOperation, OperationPlan
        from shared.models import Engine

        # The app the operation warmed (its plan's feature): a vision pool left at min > 0
        # bills a GPU too. Resolved, like the runner, before any row lock is taken.
        feature = self._operation_feature(op_id, session_factory)
        obj = self._adapter(engine, feature)._runner()
        with session_factory() as db:
            # Lock order of the watchdog and finish/end_overrides: the operation, then its
            # resources. The Engine row is not taken here (enqueue locks it before these).
            op = db.query(EngineOperation).filter_by(id=op_id).with_for_update().first()
            m = (op.handles or {}).get("maintenance") if op else None
            owned = (
                db.query(ControlResource)
                .filter_by(maintenance_operation_id=op_id)
                .order_by(ControlResource.key)
                .with_for_update()
                .all()
            )
            if not maintenance.is_open(m) or not owned:
                return  # A newer policy ended this override: never write over it.
            if reason != "budget" and any(maintenance.live_lock(db, r) for r in owned):
                return  # A newer operation was admitted: it owns the pool's policy now.
            plan = db.get(OperationPlan, op.plan_id)
            profile = ((plan.body if plan else None) or {}).get("profile") or {}
            before = dict(m)
            settled_before = maintenance.executor_settled(op)
            policy = restore_policy(profile)
            stop = reason == "budget" or policy is None
            if stop and reason != "budget":
                reason = "profile_policy_unavailable"
            if stop:
                policy = {"min": 0, "max": 0, "scaledown_window": 2}
            obj.update_autoscaler(
                min_containers=0,
                max_containers=policy["max"],
                buffer_containers=0,
                scaledown_window=policy["scaledown_window"],
            )
            db.commit()  # Releases the row locks only after the provider call returned.
        try:
            count = pool_count(self._method(obj, feature).get_current_stats())
        except Exception:
            if stop:
                raise RuntimeError("BUDGET_STOP_UNCONFIRMED") from None
            count = None  # A restored policy may keep serving; nothing to prove here.
        if stop and count:
            raise RuntimeError("BUDGET_STOP_UNCONFIRMED")
        with session_factory() as db:
            # Lock order of publish_applied: engine, then the operation.
            e = db.query(Engine).filter_by(id=engine.id).with_for_update().one()
            op = db.query(EngineOperation).filter_by(id=op_id).with_for_update().one()
            m = (op.handles or {}).get("maintenance") or {}
            if not maintenance.is_open(m):
                return  # Another writer already ended it: no second audit row.
            finished = op.state in maintenance.FINISHED
            # The call above is the last word on the pool only if no executor could act
            # after it: settled BEFORE the call (an executor that exited during it may
            # have re-applied its override after our call). Otherwise keep it open: the
            # watchdog repeats this once the executor settles (needs_attention included).
            final = settled_before and maintenance.executor_settled(op)
            op.handles = dict(
                op.handles or {},
                maintenance=dict(
                    m,
                    cleanup_required=not final,
                    stopped_at=datetime.utcnow().isoformat(),
                    ended_reason=reason,
                    restored_policy=policy,
                ),
            )
            if finished:
                maintenance.release_reservation(op, "maintenance_" + reason)
            status_before = e.status
            if stop and e.status == "active":
                e.status = "paused"
                e.version += 1
            for resource in db.query(ControlResource).filter_by(
                maintenance_operation_id=op_id
            ).with_for_update():
                if count is not None:
                    resource.observed = {
                        "replicas_alive": count,
                        "ready_replicas": 0,
                        "cold": count == 0,
                        "policy": {"min": 0, "max": policy["max"]},
                    }
                    resource.observed_at = datetime.utcnow()
                if final:
                    resource.maintenance_operation_id = None
            autoscaler_before = {
                "min": before.get("min_replicas"),
                "max": before.get("max_replicas"),
                "warm_until": before.get("warm_until"),
            }
            autoscaler_after = {
                "min": 0,
                "max": policy["max"],
                "scaledown_window": policy["scaledown_window"],
            }
            common_after = {"operation_id": op_id, "reason": reason, "replicas_alive": count}
            if e.status != status_before:
                maintenance.audit(
                    db,
                    e.id,
                    "engine.pause",
                    {"status": status_before, "autoscaler": autoscaler_before},
                    dict(common_after, status=e.status, autoscaler=autoscaler_after),
                )
            else:
                maintenance.audit(
                    db,
                    e.id,
                    "engine.autoscaler_stopped" if stop else "engine.autoscaler_restored",
                    {"autoscaler": autoscaler_before},
                    dict(common_after, autoscaler=autoscaler_after),
                )
            db.commit()


def restore_policy(profile):
    """The profile's own scale-to-zero autoscaler, or None when it cannot be read safely."""
    try:
        maximum = int(profile["max_replicas"])
        window = int(profile["idle_timeout_seconds"])
    except (KeyError, TypeError, ValueError):
        return None
    if maximum <= 0 or window <= 0:
        return None
    return {"min": 0, "max": maximum, "scaledown_window": window}
