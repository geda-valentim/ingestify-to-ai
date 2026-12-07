"""
The Florence-2 describe and OCR pass, shared by every engine that runs Florence-2.

The local describer (workers.vision.florence2_describer) and the remote vision
app both call this, so an image described locally or remotely gives the same
result. Standard library only at import: torch, transformers and PIL are
imported inside the functions that need them, and nothing here reads
Ingestify's settings, database or Redis, so it runs inside a remote container
as is. Callers pass every setting explicitly (task, concrete dtype, limits).

Failures are raised as FlorenceError subclasses whose ``code`` names the
matching workers.vision.errors class and whose message is the text the local
worker always reported; the describer re-raises them as that VisionError.
"""

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# The model every Florence-2 engine loads, local and remote. Mirrors
# shared.config.DEFAULT_VISION_MODEL_ID / DEFAULT_VISION_MODEL_REVISION (this
# module cannot import shared; tests/test_florence_core.py keeps them equal).
# A weights-only conversion loaded by the native Florence2ForConditionalGeneration:
# no trust_remote_code. Never a microsoft/Florence-2-* repo.
MODEL_ID = "florence-community/Florence-2-base-ft"
MODEL_REVISION = "0b03b6f15a4a211370fb204aee4e7dd48887ea37"

# The only caption prompts a caller may select. The request schema is a Literal
# over exactly these, and this set is the second line of defence: `task` reaches
# the worker as a plain string, and an arbitrary caller-supplied prompt must
# never reach the model.
CAPTION_TASKS = ("<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>")

# Fixed, not a caller choice: region-annotated OCR is the whole point of /images/ocr.
OCR_TASK = "<OCR_WITH_REGION>"

TORCH_DTYPES = ("float32", "float16", "bfloat16")

# Mirror the Settings defaults (vision_max_new_tokens, vision_num_beams,
# vision_max_image_pixels, vision_caption_task); the local worker passes its
# configured values, a remote caller sends them with the request.
DEFAULT_MAX_NEW_TOKENS = 1024
DEFAULT_NUM_BEAMS = 3
DEFAULT_MAX_IMAGE_PIXELS = 50_000_000
DEFAULT_CAPTION_TASK = "<MORE_DETAILED_CAPTION>"

# Florence-2 emits this in front of decoded labels; it is an artefact of
# decoding with skip_special_tokens=False, which post_process_generation needs.
_EOS = "</s>"


class FlorenceError(Exception):
    """A failure with a code the caller maps to its own error (VisionError locally)"""

    code = "VISION_INFERENCE_FAILED"


class UnsupportedTask(FlorenceError):
    code = "UNSUPPORTED_TASK"


class ImageTooLarge(FlorenceError):
    code = "IMAGE_TOO_LARGE"


class InvalidImage(FlorenceError):
    code = "UNSUPPORTED_IMAGE_FORMAT"


class InferenceFailed(FlorenceError):
    """Generation failed, or the image file is not there"""

    code = "VISION_INFERENCE_FAILED"


class Backend:
    """The heavy modules, imported once and passed around explicitly.

    Holding them on an object rather than importing at module scope is what
    makes the pass injectable: tests hand in fakes and never import torch.
    """

    __slots__ = ("torch", "image_module", "auto_processor", "model_cls")

    def __init__(self, torch, image_module, auto_processor, model_cls):
        self.torch = torch
        self.image_module = image_module
        self.auto_processor = auto_processor
        self.model_cls = model_cls


def import_backend() -> Backend:
    """Import torch, PIL and the native Florence-2 classes. ImportError propagates.

    Importing Florence2ForConditionalGeneration by name doubles as the
    transformers version check: it is native from 4.56 onward.
    """
    import torch
    from PIL import Image
    from transformers import AutoProcessor, Florence2ForConditionalGeneration

    return Backend(
        torch=torch,
        image_module=Image,
        auto_processor=AutoProcessor,
        model_cls=Florence2ForConditionalGeneration,
    )


def load_model(
    backend: Backend,
    model_id: str,
    revision: str,
    *,
    device: str,
    dtype_name: str,
    cache_dir: Optional[str] = None,
    trust_remote_code: bool = False,
    local_files_only: bool = False,
):
    """Load (processor, model, torch_dtype) on the device; failures propagate as is.

    revision= goes to BOTH calls: the processor is a separate download, and an
    unpinned processor is an unpinned artefact.
    """
    if dtype_name not in TORCH_DTYPES:
        raise ValueError(f"Unsupported dtype '{dtype_name}'. Accepted values: {', '.join(TORCH_DTYPES)}.")
    torch_dtype = getattr(backend.torch, dtype_name)
    common = {
        "revision": revision,
        "cache_dir": cache_dir,
        "trust_remote_code": trust_remote_code,
        "local_files_only": local_files_only,
    }
    processor = backend.auto_processor.from_pretrained(model_id, **common)
    model = backend.model_cls.from_pretrained(model_id, dtype=torch_dtype, **common)
    model = model.to(device).eval()
    return processor, model, torch_dtype


def open_image(path: Path, image_module, max_image_pixels: int):
    """Open and validate the image, guarding against decompression bombs.

    Returns (rgb_image, width, height).
    """
    if not path.exists():
        raise InferenceFailed(
            f"Image file not found at {path}. The API writes the image under "
            "temp_storage_path and the worker reads it back, so this usually "
            "means ./tmp:/tmp/ingestify is not mounted in both containers."
        )

    # A byte-size limit does not protect this process: a 10MB PNG can expand
    # to tens of gigabytes of pixels. Both PIL's own guard and an explicit
    # re-check are used, because the two catch it at different moments.
    image_module.MAX_IMAGE_PIXELS = max_image_pixels

    try:
        with image_module.open(path) as opened:
            width, height = opened.size
            if width * height > max_image_pixels:
                raise ImageTooLarge(
                    f"Image is {width}x{height} = {width * height} pixels, over the "
                    f"{max_image_pixels} limit (VISION_MAX_IMAGE_PIXELS)."
                )
            image = opened.convert("RGB")
    except FlorenceError:
        raise
    except Exception as exc:
        if "DecompressionBomb" in type(exc).__name__:
            raise ImageTooLarge(
                f"Image exceeds the {max_image_pixels} pixel limit "
                "(VISION_MAX_IMAGE_PIXELS)."
            ) from exc
        raise InvalidImage(
            f"Could not decode the image at {path}: {type(exc).__name__}: {exc}"
        ) from exc

    return image, width, height


def generation_args(
    max_new_tokens: int, num_beams: int, generation: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """The keyword arguments for model.generate, defaults overridden by `generation`.

    Sampling parameters and beam-only controls are passed only when they apply,
    avoiding Transformers silently ignoring the request.
    """
    args = {"max_new_tokens": max_new_tokens, "num_beams": num_beams, "do_sample": False, **(generation or {})}
    if not args["do_sample"]:
        for name in ("temperature", "top_p", "top_k"):
            args.pop(name, None)
    if args["num_beams"] == 1:
        for name in ("length_penalty", "early_stopping"):
            args.pop(name, None)
    return args


def run_generation(
    backend: Backend,
    processor,
    model,
    image,
    width: int,
    height: int,
    task_prompt: str,
    *,
    device: str,
    torch_dtype,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    num_beams: int = DEFAULT_NUM_BEAMS,
    task: Optional[str] = None,
    generation: Optional[Dict[str, Any]] = None,
    stopping_criteria=None,
):
    """One generation pass. Returns (parsed, generated_ids); failures propagate as is.

    `task` is the task token post_process_generation parses with when the
    prompt carries more than the token (text or region input).
    """
    inputs = processor(text=task_prompt, images=image, return_tensors="pt").to(device, torch_dtype)
    args = generation_args(max_new_tokens, num_beams, generation)
    if stopping_criteria is not None:
        args["stopping_criteria"] = stopping_criteria
    # inference_mode() is mandatory, not an optimisation: without it every
    # request retains an autograd graph and the resident footprint grows.
    with backend.torch.inference_mode():
        generated_ids = model.generate(**inputs, **args)
    generated_text = processor.batch_decode(generated_ids, skip_special_tokens=False)[0]
    # image_size is what makes the returned coordinates absolute pixels in the
    # ORIGINAL image rather than in Florence-2's 1000x1000 grid.
    parsed = processor.post_process_generation(
        generated_text, task=task or task_prompt, image_size=(width, height)
    )
    return parsed, generated_ids


def inference_failure(task_prompt: str, width: int, height: int, exc: Exception) -> InferenceFailed:
    return InferenceFailed(
        f"Florence-2 inference failed for task {task_prompt} on a "
        f"{width}x{height} image: {type(exc).__name__}: {exc}"
    )


def check_caption_task(task: str) -> str:
    if task not in CAPTION_TASKS:
        raise UnsupportedTask(
            f"Unsupported caption task '{task}'. "
            f"Accepted values: {', '.join(CAPTION_TASKS)}."
        )
    return task


def caption_result(parsed: Any, task: str, width: int, height: int, duration_ms: int) -> Dict[str, Any]:
    """The describe() dict from a parsed caption generation."""
    raw = parsed.get(task) if isinstance(parsed, dict) else parsed
    if raw is None:
        description = ""
    elif isinstance(raw, str):
        description = raw
    else:
        # Defensive: post_process_generation's return shape is exactly the
        # sort of detail that shifts across a transformers major version.
        description = str(raw)
    return {
        "description": clean_text(description),
        "task": task,
        "width": width,
        "height": height,
        "duration_ms": duration_ms,
    }


def ocr_result(parsed: Any, width: int, height: int, duration_ms: int) -> Dict[str, Any]:
    """The ocr() dict from a parsed <OCR_WITH_REGION> generation."""
    region = parsed.get(OCR_TASK) if isinstance(parsed, dict) else None
    region = region if isinstance(region, dict) else {}
    quad_boxes = region.get("quad_boxes") or []
    labels = region.get("labels") or []

    # zip() drops an unpaired tail on either side. That is deliberate: a shape
    # change upstream should cost us a line, not the whole request.
    if len(labels) != len(quad_boxes):
        logger.warning(
            "vision ocr: %d labels but %d quad_boxes - dropping the unpaired tail",
            len(labels),
            len(quad_boxes),
        )

    lines: List[Dict[str, Any]] = []
    for label, quad in zip(labels, quad_boxes):
        lines.append({"text": clean_text(label), **coordinates(quad)})

    return {
        # Emission order, not reading order: re-sorting would be an invented
        # behaviour, not a faithful report of what the model said.
        "text": "\n".join(line["text"] for line in lines),
        "lines": lines,
        "width": width,
        "height": height,
        "duration_ms": duration_ms,
    }


def _timed_pass(backend, processor, model, image_path, task_prompt, *, device, torch_dtype,
                max_new_tokens, num_beams, max_image_pixels) -> Tuple[Any, int, int, int]:
    image, width, height = open_image(Path(image_path), backend.image_module, max_image_pixels)
    try:
        started = time.perf_counter()
        try:
            parsed, _ = run_generation(
                backend, processor, model, image, width, height, task_prompt,
                device=device, torch_dtype=torch_dtype,
                max_new_tokens=max_new_tokens, num_beams=num_beams,
            )
        except Exception as exc:
            raise inference_failure(task_prompt, width, height, exc) from exc
        return parsed, width, height, int((time.perf_counter() - started) * 1000)
    finally:
        close = getattr(image, "close", None)
        if close:
            close()


def describe(
    backend: Backend,
    processor,
    model,
    image_path: Path,
    task: str,
    *,
    device: str,
    torch_dtype,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    num_beams: int = DEFAULT_NUM_BEAMS,
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> Dict[str, Any]:
    """Caption one image file with a loaded model: the describe() dict of the local worker."""
    check_caption_task(task)
    parsed, width, height, duration_ms = _timed_pass(
        backend, processor, model, image_path, task, device=device, torch_dtype=torch_dtype,
        max_new_tokens=max_new_tokens, num_beams=num_beams, max_image_pixels=max_image_pixels,
    )
    return caption_result(parsed, task, width, height, duration_ms)


def ocr(
    backend: Backend,
    processor,
    model,
    image_path: Path,
    *,
    device: str,
    torch_dtype,
    max_new_tokens: int = DEFAULT_MAX_NEW_TOKENS,
    num_beams: int = DEFAULT_NUM_BEAMS,
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> Dict[str, Any]:
    """Read the text of one image file with a loaded model: the ocr() dict of the local worker."""
    parsed, width, height, duration_ms = _timed_pass(
        backend, processor, model, image_path, OCR_TASK, device=device, torch_dtype=torch_dtype,
        max_new_tokens=max_new_tokens, num_beams=num_beams, max_image_pixels=max_image_pixels,
    )
    return ocr_result(parsed, width, height, duration_ms)


def clean_text(value: Any) -> str:
    """Strip Florence-2's decoded end-of-sequence marker and surrounding space."""
    text = value if isinstance(value, str) else ("" if value is None else str(value))
    return text.strip().removeprefix(_EOS).strip()


def coordinates(quad: Any) -> Dict[str, List[float]]:
    """Turn one quad box into its rounded quad plus a derived axis-aligned bbox.

    Coordinates stay floats. Tightening the type here would only convert a data
    surprise into a 500 at the serialization boundary.
    """
    try:
        coords = [round(float(value), 2) for value in quad]
    except (TypeError, ValueError):
        logger.warning("vision ocr: unreadable quad_box %r - reporting the text only", quad)
        return {"quad_box": [], "bbox": []}

    xs = coords[0::2]
    ys = coords[1::2]
    if not xs or not ys:
        return {"quad_box": coords, "bbox": []}

    return {
        "quad_box": coords,
        "bbox": [min(xs), min(ys), max(xs), max(ys)],
    }
