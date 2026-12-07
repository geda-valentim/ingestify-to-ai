"""
Local, checksum-pinned MediaPipe and EmotiEffLib ONNX adapters.

The native pass is workers.engines.faces_core.FaceEngine, which the remote faces
app (ingestify-faces) runs too; this module adds what only the local worker
does: the readiness checks against the settings (capabilities) and the refusal
of a run whose recorded models are not the ones installed here.
"""
import hashlib
import importlib.metadata
import importlib.util
from functools import lru_cache
from pathlib import Path
from shared.face_analysis import manifest, FaceModelInfo
from workers.engines.faces_core import FaceEngine, FaceFailure  # noqa: F401  (FaceFailure: historical home)


@lru_cache(maxsize=32)
def _checksum(path, size, modified):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@lru_cache(maxsize=4)
def runtime_usable(runtime):
    try:
        if runtime == 'mediapipe':
            from mediapipe.tasks.python.core.mediapipe_c_bindings import load_raw_library
            load_raw_library()
        else:
            import onnxruntime
            import cv2
        return True
    except (ImportError, OSError):
        return False


def capabilities():
    from shared.config import get_settings
    settings = get_settings()
    stages, models = {}, []
    for entry in manifest()['models']:
        reason = None
        if not settings.face_analysis_enabled:
            reason = 'disabled'
        elif not importlib.util.find_spec(entry['runtime']) or (entry['runtime'] == 'onnxruntime' and not importlib.util.find_spec('cv2')):
            reason = 'dependency_missing'
        else:
            try:
                if importlib.metadata.version(entry['runtime']) != entry['runtime_version']:
                    reason = 'runtime_version_mismatch'
                elif not runtime_usable(entry['runtime']):
                    reason = 'dependency_unusable'
                path = Path(settings.face_model_cache_dir) / entry['filename']
                if not path.is_file():
                    reason = reason or 'weights_missing'
                else:
                    stat = path.stat()
                    if _checksum(str(path), stat.st_size, stat.st_mtime_ns) != entry['sha256']:
                        reason = reason or 'weights_checksum_mismatch'
            except OSError:
                reason = 'weights_unavailable'
        models.append(FaceModelInfo.model_validate(entry).model_dump())
        stages[entry['operation']] = {'ready': reason is None, 'reason': reason}
    return {'enabled': settings.face_analysis_enabled, 'ready': all(s['ready'] for s in stages.values()),
            'stages': stages, 'models': models}


class FacePipeline:
    def __init__(self, options, expected_models):
        from shared.config import get_settings
        self.options = options
        available = capabilities()
        required = ['face_detection'] + (['face_movements', 'face_expression_classification'] if options['mode'] == 'expressions' else [])
        if not all(available['stages'][task]['ready'] for task in required):
            raise FaceFailure('face_provider_unavailable')
        if available['models'] != expected_models:
            raise FaceFailure('face_model_configuration_changed')
        self.root = Path(get_settings().face_model_cache_dir)
        self.entries = {m['operation']: m for m in manifest()['models']}
        self.engine = FaceEngine(self.root, self.entries, options)

    def detection(self, bitmap):
        return self.engine.detection(bitmap)

    def movements(self, bitmap, face):
        return self.engine.movements(bitmap, face)

    def expression(self, bitmap, face):
        return self.engine.expression(bitmap, face)

    def analyze(self, bitmap, item):
        return self.engine.analyze(bitmap, item)

    def close(self):
        self.engine.close()
