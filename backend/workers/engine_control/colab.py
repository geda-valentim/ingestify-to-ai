"""
The engine-control view of a colab engine (spec 0026): nothing to control.

A colab engine has no runtime profiles, no deploy and no replicas: its session opens
and stops on its own (workers/engines/colab_session.py) and its settings live in
config["colab"] (scripts/engines.py colab-config). The access layer still asks every
engine for its resource keys (none here); any operation is refused.
"""

from shared.engine_control import registry

REFUSAL = "COLAB_HAS_NO_RUNTIME_PROFILE"


class ColabControlAdapter:
    def describe(self):
        return registry.descriptor("colab")

    def resource_keys(self, engine, feature, p):
        return []

    def validate(self, engine, feature, p, db):
        raise ValueError(REFUSAL)

    def plan(self, engine, req, p, db):
        raise ValueError(REFUSAL)

    def apply(self, plan, context):
        raise ValueError(REFUSAL)

    def observe(self, engine, feature, profile, context):
        return {}

    def reconcile(self, operation, observed):
        return {"desired_applied": True, "safe_to_unlock": True}

    def cancel(self, operation, context):
        return {"cancel_requested": True}
