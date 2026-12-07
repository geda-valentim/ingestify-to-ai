"""
Florence-2 image description and OCR.

One model serves both operations: ``describe()`` runs a caption task prompt,
``ocr()`` runs ``<OCR_WITH_REGION>``. That single load path is the reason the
two endpoints share one feature flag - there is no state in which one is
available and the other is not.

Import safety is a hard requirement, not a nicety. Nothing in this module
imports torch, transformers or PIL at module or constructor level; the whole
class is strings until ``load()`` is called. ``workers/celery_app.py`` imports
the vision tasks in *every* process - the API, beat, and the general worker -
and none of them should pay for a torch import they will never use.

The default model (``florence-community/Florence-2-base-ft``) is a weights-only
conversion: safetensors and configs, no ``.py`` files, no ``custom_code`` tag.
It loads through the transformers-native ``Florence2ForConditionalGeneration``
(4.56+), which is precisely what makes ``trust_remote_code`` unnecessary. The
open-source default therefore executes no code downloaded from the Hub.

The load, image guard, generation pass and output parsing live in
``workers.engines.florence_core``, which the remote vision app runs too; this
class adds the settings, the typed VisionError mapping and the image-full
stop/metadata hooks around it.
"""

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from workers.engines import florence_core
from workers.engines.florence_core import CAPTION_TASKS, OCR_TASK  # noqa: F401 (re-exported)
from workers.vision.base_describer import ImageDescriber
from workers.vision.errors import (
    VisionDependenciesMissingError,
    VisionDeviceUnavailableError,
    VisionError,
    VisionImageTooLargeError,
    VisionInferenceError,
    VisionInvalidImageError,
    VisionModelLoadError,
    VisionModelNotDownloadedError,
    VisionUnsupportedTaskError,
)

logger = logging.getLogger(__name__)

_TORCH_DTYPES = florence_core.TORCH_DTYPES

# The heavy modules, imported once and passed around explicitly (see
# florence_core.Backend). Tests replace ``_import_backend()`` with fakes.
_Florence2Backend = florence_core.Backend

# florence_core's failures, re-raised as the VisionError the API maps.
_CORE_ERRORS = {
    florence_core.UnsupportedTask: VisionUnsupportedTaskError,
    florence_core.ImageTooLarge: VisionImageTooLargeError,
    florence_core.InvalidImage: VisionInvalidImageError,
    florence_core.InferenceFailed: VisionInferenceError,
}

# One weights load at a time per PROCESS, not per instance. transformers'
# from_pretrained monkey-patches process globals while it runs (torch.nn.init.*,
# PreTrainedModel.tie_weights, torch.linspace) and restores them from a saved
# copy on exit. Two loads interleaved in one process save each other's patched
# functions as the "originals", so the patches outlive both calls. Reproduced
# with transformers 5.24 / torch 2.13: PreTrainedModel.tie_weights stays a
# no-op, tied weights stay on the meta device, and every later load of a tied
# model (Florence-2 is one) in that process fails with "Cannot copy out of meta
# tensor" - incident 2026-12-07, preload thread vs first task. Retrying in the
# same process cannot cure that, so the loads must never overlap. A
# per-instance lock is not enough: the factory's throwaway instances and a
# reset during a load each bring their own instance.
_LOAD_LOCK = threading.Lock()


def _vision_error(exc: "florence_core.FlorenceError") -> VisionError:
    """The VisionError with the same meaning and message as a florence_core failure."""
    return _CORE_ERRORS.get(type(exc), VisionInferenceError)(str(exc))


class Florence2Describer(ImageDescriber):
    """Caption and OCR an image with Florence-2."""

    def __init__(
        self,
        model_id: str,
        revision: str,
        device: str,
        dtype: str,
        cache_dir: str,
        trust_remote_code: bool = False,
        allow_download: bool = True,
        max_new_tokens: int = 1024,
        num_beams: int = 3,
        max_image_pixels: int = 50_000_000,
    ) -> None:
        # Stores strings and touches nothing else. No torch, no transformers,
        # no PIL at construction - see the module docstring.
        self.model_id = model_id
        self.revision = revision
        self.device = device
        self.dtype = dtype
        self.cache_dir = cache_dir
        self.trust_remote_code = trust_remote_code
        self.allow_download = allow_download
        self.max_new_tokens = max_new_tokens
        self.num_beams = num_beams
        self.max_image_pixels = max_image_pixels

        self._backend: Optional[_Florence2Backend] = None
        self._processor = None
        self._model = None
        self._torch_dtype = None
        self._resolved_dtype_name: Optional[str] = None
        self._lock = _LOAD_LOCK
        self._full_context = None
        self._generation_metadata = {}

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._processor is not None

    def info(self) -> Dict[str, Any]:
        """Report the configuration without loading anything."""
        return {
            "model_id": self.model_id,
            "revision": self.revision,
            "device": self.device,
            "dtype": self._resolved_dtype_name or self.dtype,
            "loaded": self.is_loaded,
        }

    def _import_backend(self) -> _Florence2Backend:
        """Import the heavy dependencies.

        This is the single seam through which torch enters the process, which
        makes it the single place tests need to replace. Overriding it on an
        instance yields a fully exercised describer with no torch installed.
        """
        try:
            return florence_core.import_backend()
        except ImportError as exc:
            # Importing Florence2ForConditionalGeneration by name doubles as the
            # transformers version check: it is native from 4.56 onward, so on an
            # older release this is the ImportError the user sees.
            if "Florence2" in str(exc):
                raise VisionDependenciesMissingError(
                    "This transformers release has no native "
                    "Florence2ForConditionalGeneration (added in 4.56). Upgrade with: "
                    "pip install -r backend/requirements-vision.txt (CPU) or "
                    "backend/requirements-vision-cuda.txt (NVIDIA GPU)."
                ) from exc
            raise VisionDependenciesMissingError.default(exc) from exc

    def _resolve_dtype_name(self) -> str:
        """Turn the configured dtype into a concrete name.

        Device-to-dtype policy lives in ``shared.device`` and nowhere else; this
        only reaches for it when the value is still ``auto``.
        """
        requested = (self.dtype or "auto").strip().lower()
        if requested in _TORCH_DTYPES:
            return requested
        if requested == "auto":
            from shared.device import resolve_dtype_name

            return resolve_dtype_name(self.device, "auto")
        raise ValueError(
            f"Unsupported VISION_TORCH_DTYPE '{self.dtype}'. "
            f"Accepted values: auto, {', '.join(_TORCH_DTYPES)}."
        )

    def load(self) -> None:
        """Load processor and weights. Idempotent and thread-safe."""
        if self.is_loaded:
            return

        with self._lock:
            # Re-check: another thread may have loaded while we waited.
            if self.is_loaded:
                return

            backend = self._backend or self._import_backend()
            dtype_name = self._resolve_dtype_name()

            if self.trust_remote_code:
                logger.warning(
                    "vision_trust_remote_code=True - executing model code from "
                    "%s@%s inside this worker process",
                    self.model_id,
                    self.revision,
                )

            started = time.perf_counter()
            try:
                processor, model, torch_dtype = florence_core.load_model(
                    backend,
                    self.model_id,
                    self.revision,
                    device=self.device,
                    dtype_name=dtype_name,
                    cache_dir=self.cache_dir,
                    trust_remote_code=self.trust_remote_code,
                    local_files_only=not self.allow_download,
                )
            except Exception as exc:
                raise self._map_load_failure(exc) from exc

            duration_ms = int((time.perf_counter() - started) * 1000)

            self._backend = backend
            self._processor = processor
            self._model = model
            self._torch_dtype = torch_dtype
            self._resolved_dtype_name = dtype_name

            logger.info(
                "vision: loaded %s@%s device=%s dtype=%s in %dms",
                self.model_id,
                self.revision[:8],
                self.device,
                dtype_name,
                duration_ms,
            )

    def _map_load_failure(self, exc: Exception) -> Exception:
        """Turn a load failure into the typed error that says what to do next."""
        if isinstance(exc, VisionError):
            return exc

        name = type(exc).__name__
        message = str(exc)

        # Weights absent from the cache while downloading is switched off. The
        # hub raises several different classes for this; all of them are OSError
        # subclasses, and the operator's next step is the same for each.
        not_downloaded = name in {
            "LocalEntryNotFoundError",
            "EntryNotFoundError",
            "RepositoryNotFoundError",
            "OfflineModeIsEnabled",
        }
        if not self.allow_download and (not_downloaded or isinstance(exc, OSError)):
            return VisionModelNotDownloadedError.for_model(
                self.model_id, self.revision, self.cache_dir
            )

        if self.device.startswith("cuda") and (
            "CUDA" in message or "cuda" in message or "device" in message.lower()
        ):
            return VisionDeviceUnavailableError(
                f"Could not place {self.model_id} on device '{self.device}': {message}. "
                "Set DEVICE=auto to fall back to CPU, or install the CUDA build "
                "(pip install -r backend/requirements-cuda.txt)."
            )

        return VisionModelLoadError(
            f"Failed to load {self.model_id}@{self.revision} from cache "
            f"{self.cache_dir}: {name}: {message}"
        )

    # ------------------------------------------------------------------
    # Inference
    # ------------------------------------------------------------------

    def describe(
        self, image_path: Path, options: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        options = options or {}
        task = options.get("task") or self._default_caption_task()
        try:
            florence_core.check_caption_task(task)
        except florence_core.FlorenceError as exc:
            raise _vision_error(exc) from exc

        parsed, width, height, duration_ms = self._generate(image_path, task)
        return florence_core.caption_result(parsed, task, width, height, duration_ms)

    def ocr(
        self, image_path: Path, options: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        parsed, width, height, duration_ms = self._generate(image_path, OCR_TASK)
        return florence_core.ocr_result(parsed, width, height, duration_ms)

    def prepare_full(self, image_path, check, bitmap=None):
        self.load()
        if bitmap is None:
            image, width, height = self._open_image(Path(image_path), self._backend)
        else:
            image = bitmap
            width, height = image.size
        self._full_context = {'image': image, 'check': check}
        return image, width, height

    def close_full(self):
        if self._full_context:
            self._full_context['image'].close()
        self._full_context = None

    def _default_caption_task(self) -> str:
        from shared.config import get_settings

        return get_settings().vision_caption_task

    def analyze(self, image_path: Path, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from shared.schemas import ImageAnalyzeOptions
        from shared.vision_outputs import normalize_output
        request = ImageAnalyzeOptions.model_validate(options or {})
        prompt = request.task
        if request.text_input:
            prompt += request.text_input
        elif request.region is not None:
            prompt += "".join(f"<loc_{min(999, int(value * 1000))}>" for value in request.region)
        parsed, width, height, duration_ms = self._generate(
            image_path, prompt, task=request.task, generation=request.generation.model_dump(exclude_none=True))
        output = parsed.get(request.task, "") if isinstance(parsed, dict) else parsed
        text, regions, lines = normalize_output(output)
        resolved = request.model_dump()
        resolved["generation"]["max_new_tokens"] = request.generation.max_new_tokens or self.max_new_tokens
        resolved["generation"]["num_beams"] = request.generation.num_beams or self.num_beams
        return {"task": request.task, "text": text, "output": output,
                "regions": regions, "lines": lines, "width": width, "height": height,
                "duration_ms": duration_ms, "request": resolved,
                "generation_metadata": dict(self._generation_metadata),
                "truncated": self._generation_metadata.get("finish_reason") == "length"}

    def _generate(self, image_path: Path, task_prompt: str, *, task=None, generation=None):
        """Run one generation pass and return (parsed, width, height, duration_ms)."""
        self.load()
        backend = self._backend

        image, width, height = (self._full_context["image"], *self._full_context["image"].size) if self._full_context else self._open_image(Path(image_path), backend)
        self._generation_metadata = {}

        started = time.perf_counter()
        try:
            stopping_criteria = None
            if self._full_context:
                from transformers import StoppingCriteria, StoppingCriteriaList
                context = self._full_context
                context.pop('stop_reason', None)
                check = context['check']
                class FullStop(StoppingCriteria):
                    def __call__(self, input_ids, scores, **kwargs):
                        stopped = not check()
                        if stopped:
                            context['stop_reason'] = getattr(getattr(check, '__self__', None), 'reason', None) or 'interrupted'
                        return stopped
                stopping_criteria = StoppingCriteriaList([FullStop()])
            parsed, generated_ids = florence_core.run_generation(
                backend, self._processor, self._model, image, width, height, task_prompt,
                device=self.device, torch_dtype=self._torch_dtype,
                max_new_tokens=self.max_new_tokens, num_beams=self.num_beams,
                task=task, generation=generation, stopping_criteria=stopping_criteria,
            )
            if self._full_context:
                ids = generated_ids[0].tolist()
                config = self._model.generation_config
                eos = config.eos_token_id
                eos = eos if isinstance(eos, list) else [eos]
                tokens = ids[1:]
                stopped = any(token in eos for token in tokens)
                self._generation_metadata = {'generated_tokens': len(tokens), 'eos': stopped,
                    'finish_reason': self._full_context.get('stop_reason') or ('stop' if stopped else 'length')}
        except VisionError as exc:
            raise exc
        except Exception as exc:
            raise _vision_error(florence_core.inference_failure(task_prompt, width, height, exc)) from exc

        duration_ms = int((time.perf_counter() - started) * 1000)
        return parsed, width, height, duration_ms

    def _open_image(self, path: Path, backend: _Florence2Backend):
        """Open and validate the image, guarding against decompression bombs."""
        try:
            return florence_core.open_image(path, backend.image_module, self.max_image_pixels)
        except florence_core.FlorenceError as exc:
            raise _vision_error(exc) from exc
