"""
The face analysis pass (profile image-faces-v1), shared by every engine that runs it.

The local worker (workers.vision.faces.FacePipeline) and the remote faces app
(ingestify-faces) both call this, so an image analysed locally or remotely gives
the same detection, landmarks, blendshapes and expression scores:

    FaceEngine      MediaPipe face detection and landmarker, EmotiEffLib ONNX
                    expression classifier, loaded lazily from a weights directory
    select_faces    the deterministic face selection after detection
    dependent_steps the movement/expression steps a detection result plans
    model_info      a manifest entry as the run records it (FaceModelInfo)

Standard library only at import: mediapipe, numpy, cv2 and onnxruntime are
imported inside the methods that need them, and nothing here reads Ingestify's
settings, database or Redis, so it runs inside a remote container as is. Callers
pass the weights directory, the manifest entries and the face options.

shared.face_analysis re-exports the planning helpers (select_faces,
dependent_steps, facial_step, provider): this module is their one source.
"""

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

# The facial operations, in plan order: detection first, then per face movements and expression
FACE_OPERATIONS = ('face_detection', 'face_movements', 'face_expression_classification')
DEPENDENT_OPERATIONS = FACE_OPERATIONS[1:]

# The reason codes a face step can fail with (FaceFailure.error_code), local and remote
REASON_CODES = (
    'face_provider_unavailable',
    'face_model_configuration_changed',
    'face_landmarks_unavailable',
    'face_association_ambiguous',
    'expression_output_invalid',
    'inference_failed',
)

# FaceModelInfo (shared.face_analysis) fields and defaults, in its declaration order;
# model_info() must equal FaceModelInfo.model_validate(entry).model_dump() (pinned by tests)
_MODEL_INFO_FIELDS = (
    ('operation', None), ('provider', None), ('model_id', None), ('revision', None), ('sha256', None),
    ('runtime', None), ('runtime_version', None), ('device', 'cpu'), ('license', None), ('license_url', None),
    ('additional_license_urls', list), ('source_url', None), ('preprocessing', dict), ('labels', list),
)


class FaceFailure(RuntimeError):
    def __init__(self, code):
        self.error_code = code
        super().__init__(code)


# --- planning (pure) -----------------------------------------------------------------------


def provider(task):
    if task == 'face_expression_classification':
        return 'emotiefflib'
    return 'mediapipe' if task in FACE_OPERATIONS else 'florence'


def facial_step(operation, face=None, status='pending', reason=None):
    return {'step_id': operation + ('-' + face['face_id'] if face else ''),
            'task': operation, 'kind': 'face', 'provider': provider(operation),
            'face_id': face['face_id'] if face else None, 'input': {'face': face} if face else {},
            'status': status, 'reason_code': reason}


def dependent_steps(detection, options):
    if options['mode'] != 'expressions':
        return []
    faces = detection.get('output', {}).get('faces', []) if detection['status'] == 'succeeded' else []
    if not faces:
        good = detection['status'] == 'succeeded'
        return [facial_step(task, status='not_applicable' if good else 'skipped',
                            reason='no_faces' if good else 'dependency_failed') for task in DEPENDENT_OPERATIONS]
    return [facial_step(task, face) for face in faces for task in DEPENDENT_OPERATIONS]


def select_faces(detections, options, width, height):
    valid = []
    for candidate in detections:
        box, score = candidate['bbox'], candidate['detection_confidence']
        if len(box) != 4 or not all(math.isfinite(x) for x in [*box, score]):
            raise ValueError('Non-finite detector output')
        box = [max(0., min(float(x), width if i % 2 == 0 else height)) for i, x in enumerate(box)]
        if box[0] < box[2] and box[1] < box[3] and 1 >= score >= options['min_detection_confidence']:
            valid.append({**candidate, 'bbox': box})
    valid.sort(key=lambda f: (-f['detection_confidence'], -(f['bbox'][2]-f['bbox'][0])*(f['bbox'][3]-f['bbox'][1]), *f['bbox']))
    selected = []
    for index, item in enumerate(valid[:options['max_faces']]):
        box = item['bbox']
        dx, dy = (box[2]-box[0])*.25, (box[3]-box[1])*.25
        crop = [max(0, math.floor(box[0]-dx)), max(0, math.floor(box[1]-dy)),
                min(width, math.ceil(box[2]+dx)), min(height, math.ceil(box[3]+dy))]
        selected.append({**item, 'face_id': f'face-{index+1:03d}', 'crop': crop,
                         'bbox_normalized': [x/(width if i % 2 == 0 else height) for i, x in enumerate(box)]})
    omitted = len(valid)-len(selected)
    return {'faces': selected, 'detected_count': len(valid), 'selected_count': len(selected),
            'omitted_count': omitted, 'selection_limited': bool(omitted), 'omission_reason': 'max_faces' if omitted else None}


# --- the manifest --------------------------------------------------------------------------


def read_manifest(path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def model_info(entry: Dict[str, Any]) -> Dict[str, Any]:
    """A manifest entry as the run records it: FaceModelInfo's fields only, with its defaults"""
    info = {}
    for name, default in _MODEL_INFO_FIELDS:
        if name in entry:
            info[name] = entry[name]
        elif default is None:
            raise ValueError(f'Manifest entry has no {name}')
        else:
            info[name] = default() if callable(default) else default
    return info


def models_info(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [model_info(entry) for entry in manifest['models']]


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def required_operations(options) -> List[str]:
    return list(FACE_OPERATIONS if options['mode'] == 'expressions' else FACE_OPERATIONS[:1])


# --- inference -----------------------------------------------------------------------------


class FaceEngine:
    """
    The native pass. `root` holds the weights named by the manifest entries
    (`entries`: operation -> manifest entry); `options` are the run's face options.
    Models load on first use and stay loaded until close().
    """

    def __init__(self, root, entries: Dict[str, Dict[str, Any]], options: Dict[str, Any]):
        self.root = Path(root)
        self.entries = entries
        self.options = options
        self.detector = self.landmarker = self.classifier = None

    def _image(self, bitmap):
        import mediapipe as mp
        import numpy as np
        return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(bitmap).copy())

    def detection(self, bitmap):
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision
        if self.detector is None:
            self.detector = vision.FaceDetector.create_from_options(vision.FaceDetectorOptions(
                base_options=python.BaseOptions(model_asset_path=str(self.root / self.entries['face_detection']['filename'])),
                running_mode=vision.RunningMode.IMAGE,
                min_detection_confidence=self.options['min_detection_confidence'],
                min_suppression_threshold=self.options['min_suppression_threshold']))
        detected = self.detector.detect(self._image(bitmap))
        width, height = bitmap.size
        raw = []
        for item in detected.detections:
            box = item.bounding_box
            raw.append({'bbox': [box.origin_x, box.origin_y, box.origin_x+box.width, box.origin_y+box.height],
                        'detection_confidence': float(item.categories[0].score),
                        'keypoints': [{'index': i, 'x': p.x*width, 'y': p.y*height,
                                      'x_normalized': p.x, 'y_normalized': p.y} for i, p in enumerate(item.keypoints)]})
        result = select_faces(raw, self.options, width, height)
        # Preserve other detected nose positions to reject ambiguous associations,
        # including candidates excluded by the public face limit.
        for face in result['faces']:
            face['other_noses'] = [[f['keypoints'][2]['x'], f['keypoints'][2]['y']] for f in raw
                                   if f['keypoints'] != face['keypoints'] and len(f['keypoints']) > 2]
        return result

    def movements(self, bitmap, face):
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision
        if self.landmarker is None:
            self.landmarker = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                base_options=python.BaseOptions(model_asset_path=str(self.root / self.entries['face_movements']['filename'])),
                running_mode=vision.RunningMode.IMAGE, num_faces=1, output_face_blendshapes=True,
                min_face_detection_confidence=.5,
                min_face_presence_confidence=self.options['min_face_presence_confidence']))
        crop = bitmap.crop(tuple(face['crop']))
        try:
            result = self.landmarker.detect(self._image(crop))
            if not result.face_landmarks:
                raise FaceFailure('face_landmarks_unavailable')
            points = result.face_landmarks[0]
            width, height = bitmap.size
            x1, y1, x2, y2 = face['crop']
            landmarks = [{'index': i, 'x': x1+p.x*(x2-x1), 'y': y1+p.y*(y2-y1),
                          'x_normalized': (x1+p.x*(x2-x1))/width,
                          'y_normalized': (y1+p.y*(y2-y1))/height,
                          'z': p.z, 'z_unit': 'crop_width_relative'} for i, p in enumerate(points)]
            nose = landmarks[1]
            target = face['keypoints'][2]
            distance = math.hypot(nose['x']-target['x'], nose['y']-target['y'])
            box = face['bbox']
            if distance > .35*math.hypot(box[2]-box[0], box[3]-box[1]) or any(
                    math.hypot(nose['x']-x, nose['y']-y) <= distance for x, y in face.get('other_noses', [])):
                raise FaceFailure('face_association_ambiguous')
            return {'landmarks': landmarks, 'landmark_count': len(landmarks),
                    'blendshapes': [{'name': c.category_name, 'score': float(c.score)} for c in result.face_blendshapes[0]]}
        finally:
            crop.close()

    def expression(self, bitmap, face):
        import cv2
        import numpy as np
        import onnxruntime as ort
        # This checkpoint uses detector crops, independently of the mesh.
        box = face['bbox']
        if any(box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in face.get('other_noses', [])):
            raise FaceFailure('face_association_ambiguous')
        entry = self.entries['face_expression_classification']
        if self.classifier is None:
            settings = ort.SessionOptions()
            settings.intra_op_num_threads = 2
            settings.inter_op_num_threads = 1
            self.classifier = ort.InferenceSession(str(self.root / entry['filename']), sess_options=settings,
                                                   providers=['CPUExecutionProvider'])
        crop = bitmap.crop(tuple(box))
        try:
            data = cv2.resize(np.asarray(crop), (224, 224), interpolation=cv2.INTER_LINEAR) / 255.
            data = (data-np.asarray(entry['preprocessing']['mean']))/np.asarray(entry['preprocessing']['std'])
            data = data.transpose(2, 0, 1).astype('float32')[None, ...]
            logits = self.classifier.run(None, {self.classifier.get_inputs()[0].name: data})[0].reshape(-1)
            if len(logits) != len(entry['labels']) or not np.isfinite(logits).all():
                raise FaceFailure('expression_output_invalid')
            scores = np.exp(logits-logits.max())
            scores /= scores.sum()
            index = int(scores.argmax())
            conclusive = float(scores[index]) >= self.options['min_expression_score']
            return {'decision': 'estimated' if conclusive else 'inconclusive',
                    'label': entry['labels'][index] if conclusive else None,
                    'best_class': entry['labels'][index], 'score': float(scores[index]),
                    'scores': [{'label': label, 'score': float(score)} for label, score in zip(entry['labels'], scores)],
                    'score_kind': 'softmax', 'calibrated': False, 'threshold': self.options['min_expression_score']}
        finally:
            crop.close()

    def analyze(self, bitmap, item):
        """One step of the plan ({task, input}) -> {output, duration_ms}; raises FaceFailure"""
        started = time.monotonic()
        operation = item['task']
        if operation == 'face_detection':
            output = self.detection(bitmap)
        elif operation == 'face_movements':
            output = self.movements(bitmap, item['input']['face'])
        else:
            output = self.expression(bitmap, item['input']['face'])
        return {'output': output, 'duration_ms': round((time.monotonic()-started)*1000)}

    def close(self):
        for instance in (self.detector, self.landmarker):
            if instance:
                instance.close()
        self.detector = self.landmarker = None
        self.classifier = None


def entries_by_operation(manifest: Dict[str, Any], operations: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, Any]]:
    wanted = set(operations or FACE_OPERATIONS)
    return {m['operation']: m for m in manifest['models'] if m['operation'] in wanted}
