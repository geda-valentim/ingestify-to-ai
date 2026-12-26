"""
workers.audio.device.is_gpu_error: the type of the original error says whether the GPU
failed. Checked through the whole transcribe_with_gpu_fallback,
with a fake device and the real transcriber and decoder.
"""

import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from shared.media_containers import MediaContainerUnsupported
from workers.audio import device, factory
from workers.audio.faster_whisper_transcriber import FasterWhisperTranscriber
from workers.engines.whisperx_core import WhisperXError

FOLDER = "gpu-tests"
PATH = f"/{FOLDER}/a.mp3"


def _raised(error, cause=None):
    try:
        raise error from cause
    except type(error) as caught:
        return caught


@pytest.fixture
def run(monkeypatch, tmp_path):
    """run(data, model_error=None) -> (devices used, error or None), starting on the GPU"""
    monkeypatch.setattr(device, "_device", device.WhisperDevice("cuda", "float16", "test"))

    def _run(data, model_error=None):
        used = []

        def build(force_provider=None):
            transcriber = FasterWhisperTranscriber.__new__(FasterWhisperTranscriber)
            transcriber.device = device.get_whisper_device().device
            transcriber.model_size, transcriber.max_audio_seconds = "turbo", 60
            used.append(transcriber.device)

            def transcribe(audio, **_options):
                if model_error is not None and transcriber.device == "cuda":
                    raise model_error
                return iter(()), SimpleNamespace(duration=len(audio) / 16000, language="pt", language_probability=1.0)

            transcriber.model = SimpleNamespace(transcribe=transcribe)
            return transcriber

        monkeypatch.setattr(factory, "get_audio_transcriber", build)
        path = tmp_path / FOLDER / "a.mp3"
        path.parent.mkdir()
        path.write_bytes(data)
        try:
            factory.transcribe_with_gpu_fallback(path)
        except Exception as error:  # noqa: BLE001 - what the job would get
            return used, error
        return used, None
    return _run


def _wav() -> bytes:
    import io
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(16000)
        writer.writeframes(np.zeros(16000, dtype="<i2").tobytes())
    return out.getvalue()


def test_a_decoder_error_is_classified_by_its_type(run):
    pytest.importorskip("av")
    used, error = run(b"nothing to decode here " * 50)
    assert error is not None and used == ["cuda"]
    assert device.get_whisper_device().device == "cuda"


@pytest.mark.parametrize("message", ["CUDA failed with error out of memory", "Unable to load libcudnn_ops.so.9"])
def test_a_gpu_failure_is_classified_by_its_type(run, message):
    pytest.importorskip("av")
    used, error = run(_wav(), RuntimeError(message))
    assert error is None and used == ["cuda", "cpu"]
    assert device.get_whisper_device().device == "cpu"


def test_a_value_error_is_classified_by_its_type(run):
    pytest.importorskip("av")
    used, error = run(_wav(), ValueError("a bad value for the gpu"))
    assert error is not None and used == ["cuda"]
    assert device.get_whisper_device().device == "cuda"


@pytest.mark.parametrize("error", [
    RuntimeError("CUDA failed with error out of memory"),
    RuntimeError("cuBLAS failed with status CUBLAS_STATUS_NOT_SUPPORTED"),
    RuntimeError("Found no NVIDIA driver on your system"),
    AssertionError("Torch not compiled with CUDA enabled"),
    ImportError("libcudart.so.12: cannot open shared object file: No such file or directory"),
    OSError("libcudnn_ops.so.9: cannot open shared object file: No such file or directory"),
], ids=lambda e: type(e).__name__)
def test_gpu_library_errors_are_gpu_errors_wrapped_or_not(error):
    assert device.is_gpu_error(error)
    assert device.is_gpu_error(_raised(Exception(f"Failed to transcribe audio: {error}"), error))


def test_a_device_the_library_refuses_moves_the_load_to_the_cpu(monkeypatch):
    # DEVICE=cuda:0: CTranslate2 takes the device and its index apart
    monkeypatch.setattr(device, "_device", device.WhisperDevice("cuda:0", "float16", "test"))
    asked = []

    def create(selected):
        asked.append(selected.device)
        if selected.device != "cpu":
            raise ValueError(f"unsupported device {selected.device}")
        return selected.device

    assert factory._create_on_best_device(create) == "cpu"
    assert asked == ["cuda:0", "cpu"]


def test_a_deferred_torch_error_is_a_gpu_error_whatever_its_cause():
    deferred = type("DeferredCudaCallError", (Exception,), {"__module__": "torch.cuda"})
    error = _raised(deferred("CUDA call failed lazily at initialization"), AssertionError("Invalid device id"))
    assert device.is_gpu_error(error)
    assert device.is_gpu_error(_raised(Exception(f"Failed to transcribe audio: {error}"), error))


@pytest.mark.parametrize("error", [
    FileNotFoundError(2, "No such file or directory", PATH),
    FileNotFoundError(f"Audio file not found: {PATH}"),
    subprocess.CalledProcessError(183, ["ffmpeg", "-i", PATH]),
    ValueError("a bad value for the gpu"),
    ValueError("a bad value: unsupported device cuda"),
    MediaContainerUnsupported("gpu"),
    WhisperXError("DIARIZATION_FAILED", "gpu"),
    RuntimeError("something else"),
    Exception("Failed to transcribe audio: gpu"),
], ids=lambda e: type(e).__name__)
def test_input_errors_are_not_gpu_errors_wrapped_or_not(error):
    assert not device.is_gpu_error(error)
    assert not device.is_gpu_error(_raised(RuntimeError(f"Failed on the gpu: {error}"), error))


def test_every_decoder_error_is_an_input_error():
    av = pytest.importorskip("av")
    classes = [c for c in vars(av.error).values()
               if isinstance(c, type) and issubclass(c, av.error.FFmpegError)]
    assert any(issubclass(c, RuntimeError) for c in classes)
    for cls in classes:
        assert not device.is_gpu_error(cls(1, "gpu", PATH))


def test_an_error_type_without_a_module_is_read():
    nameless = type("Nameless", (RuntimeError,), {"__module__": None})
    assert device.is_gpu_error(nameless("CUDA failed"))
    assert not device.is_gpu_error(_raised(RuntimeError("wrapped"), nameless("something else")))
    assert device.is_gpu_error(_raised(nameless("wrapped"), RuntimeError("CUDA failed")))


def test_a_loop_of_causes_ends():
    first, second = RuntimeError("CUDA failed"), RuntimeError("CUDA failed")
    first.__cause__, second.__cause__ = second, first
    assert device.is_gpu_error(first)
