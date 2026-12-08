"""Approved profiles use existing loaders, never browser supplied code or repos."""

from shared.config import get_settings
from shared.engines.features import FEATURES, default_vram_gb


def profiles():
    s = get_settings()
    from workers.engines.modal_apps import docling_protocol, faces_protocol, protocol, vision_protocol

    builtins = [
        dict(
            id="whisper-turbo-modal",
            title="Whisper turbo / Modal",
            feature="transcription",
            adapters=["modal"],
            backend="faster-whisper",
            model=protocol.MODEL_REPO,
            revision=protocol.MODEL_REVISION,
            compute_type=protocol.COMPUTE_TYPE,
            footprint_gb=3.0,
            device="cuda",
            approved=True,
        ),
        dict(
            id="whisper-local",
            title=f"Whisper {s.whisper_model}",
            feature="transcription",
            adapters=["local"],
            backend=s.audio_transcriber_provider,
            model=s.whisper_model,
            footprint_gb=3.0 if s.whisper_model == "turbo" else None,
            device="cuda",
            approved=s.audio_transcriber_provider == "faster-whisper",
        ),
        dict(
            id="docling-local",
            title="Docling",
            feature="document_conversion",
            adapters=["local"],
            backend="docling",
            model="installed",
            footprint_gb=1.5,
            device="cuda",
            approved=True,
        ),
        dict(
            id="vision-local",
            title=s.vision_model_id,
            feature="vision",
            adapters=["local"],
            backend=s.vision_provider,
            model=s.vision_model_id,
            revision=s.vision_model_revision,
            # One source with the capacity check: base and base-ft 1.8 GB, large 3.8 GB
            footprint_gb=default_vram_gb("vision", s.vision_model_id),
            device="cuda",
            approved=s.vision_provider == "florence2" and s.enable_image_description,
        ),
        dict(
            # The Modal app runs exactly the pinned model of the local worker; approved
            # only while the local worker is configured with that same model and commit
            id="vision-modal",
            title=f"{vision_protocol.MODEL_REPO} / Modal",
            feature="vision",
            adapters=["modal"],
            backend="florence2",
            model=vision_protocol.MODEL_REPO,
            revision=vision_protocol.MODEL_REVISION,
            compute_type=vision_protocol.COMPUTE_TYPE,
            footprint_gb=default_vram_gb("vision", vision_protocol.MODEL_REPO),
            device="cuda",
            approved=s.vision_provider == "florence2"
            and s.enable_image_description
            and s.vision_model_id == vision_protocol.MODEL_REPO
            and s.vision_model_revision == vision_protocol.MODEL_REVISION,
        ),
        dict(
            # The Modal app pins the local worker's docling version and model snapshots
            # (docling_protocol, checked against requirements-base.txt by the tests); a
            # T4 holds the layout and table models with room to spare
            id="docling-modal",
            title=f"Docling {docling_protocol.DOCLING_VERSION} / Modal",
            feature="document_conversion",
            adapters=["modal"],
            backend="docling",
            model=docling_protocol.MODEL_REPO,
            revision=docling_protocol.MODEL_REVISION,
            compute_type=docling_protocol.COMPUTE_TYPE,
            footprint_gb=default_vram_gb("document_conversion"),
            device="cuda",
            approved=True,
        ),
        dict(
            # The CPU-only app runs the local manifest's models (shared/face_models.json,
            # baked and sha256-checked); no GPU, so no VRAM footprint. Biometric images leave
            # the host (LGPD, accepted debt): approved only where face analysis is enabled,
            # and only once faces is an engine feature (faces-remote FC3) - before that a
            # binding is refused, so the seed must not plan one
            id="faces-modal",
            title="Faces (MediaPipe + EmotiEffLib) / Modal",
            feature="faces",
            adapters=["modal"],
            backend="mediapipe+onnxruntime",
            model=faces_protocol.PROFILE,
            revision=faces_protocol.manifest()["manifest_version"],
            compute_type=faces_protocol.COMPUTE_TYPE,
            footprint_gb=0.0,
            device="cpu",
            approved=s.face_analysis_enabled and "faces" in FEATURES,
        ),
        dict(
            # worker-faces (CPU, compose caps 1 cpu / 2 GiB): the local step of a faces route.
            # Same models and approval rule as faces-modal, but nothing leaves the host. No
            # GPU, so no VRAM footprint, and a binding with gpu_ref/gpu_type is refused
            id="faces-local",
            title="Faces (MediaPipe + EmotiEffLib)",
            feature="faces",
            adapters=["local"],
            backend="mediapipe+onnxruntime",
            model=faces_protocol.PROFILE,
            revision=faces_protocol.manifest()["manifest_version"],
            footprint_gb=0.0,
            device="cpu",
            approved=s.face_analysis_enabled and "faces" in FEATURES,
        ),
        dict(
            id="live-local",
            title=f"Live Whisper {s.whisper_model}",
            feature="live-transcription",
            adapters=["local"],
            backend="faster-whisper",
            model=s.whisper_model,
            footprint_gb=s.live_vram_footprint_gb,
            device="cuda",
            approved=s.live_transcription_enabled
            and s.audio_transcriber_provider == "faster-whisper",
        ),
    ]
    from shared.engine_control.registry import descriptors

    # Additional providers ship approved model metadata with their reviewed
    # descriptor; the browser cannot register code, repositories or profiles.
    extras = [
        profile
        for descriptor in descriptors()
        for profile in descriptor.get("model_profiles", [])
    ]
    return builtins + extras


def get(profile_id, adapter_type, feature):
    p = next((p for p in profiles() if p["id"] == profile_id), None)
    if (
        not p
        or not p["approved"]
        or adapter_type not in p["adapters"]
        or feature != p["feature"]
    ):
        raise ValueError("MODEL_PROFILE_UNAVAILABLE")
    return p
