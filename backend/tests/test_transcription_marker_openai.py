"""
The OpenAI providers report no progress: only the end of the transcription can mark
their jobs (spec 0028), so the duration they return has to be the file's. The real
transcribers run here over a fake model and a fake client; nothing is paid for.
"""

import wave
from types import SimpleNamespace

import pytest

import workers.audio as audio_pkg
from shared.models import JobStatus
from tests.test_transcription_marker import JOB_ID, engine, world  # noqa: F401  (fixtures)
from workers import tasks
from workers.audio import factory


def _silence(path, seconds):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\0\0" * int(16000 * seconds))
    return path


def _local_whisper(segments=()):
    module = pytest.importorskip("workers.audio.openai_whisper_transcriber")
    transcriber = object.__new__(module.OpenAIWhisperTranscriber)
    transcriber.model_size, transcriber.device, transcriber.max_audio_seconds = "turbo", "cpu", 60
    transcriber.model = SimpleNamespace(transcribe=lambda audio, **_o: {
        "text": " ".join(s["text"] for s in segments), "segments": list(segments), "language": "pt"})
    return transcriber


def _api(**answer):
    module = pytest.importorskip("workers.audio.openai_api_transcriber")
    transcriber = object.__new__(module.OpenAIAPITranscriber)
    sent = []

    def create(**request):
        sent.append(request["response_format"])
        return SimpleNamespace(text="", language="pt", segments=[], **answer)

    transcriber.client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
    transcriber.sent = sent
    return transcriber


@pytest.fixture
def run(world, monkeypatch, tmp_path):  # noqa: F811
    def _run(transcriber, provider):
        audio = _silence(tmp_path / "audio" / JOB_ID / "aula.wav", 1.5)
        monkeypatch.setattr(factory, "get_audio_transcriber", lambda force_provider=None: transcriber)
        monkeypatch.setattr(audio_pkg, "transcribe_with_gpu_fallback", factory.transcribe_with_gpu_fallback)
        tasks.process_conversion.run(job_id=JOB_ID, source_type="file", source=str(audio),
                                     options={"is_audio": True, "transcriber_provider": provider})
        assert world.status() == JobStatus.COMPLETED
        return tasks.get_redis_client().get_job_result(JOB_ID)
    return _run


@pytest.mark.parametrize("segments", [(), ({"start": 0.0, "end": 0.5, "text": "olá"},)], ids=["silence", "speech"])
def test_openai_whisper_reports_the_length_of_the_file(world, run, segments):  # noqa: F811
    pytest.importorskip("av")
    result = run(_local_whisper(segments), "openai-whisper")
    assert result["metadata"]["duration"] == pytest.approx(1.5, abs=0.01)
    assert world.marker() == 1


@pytest.mark.parametrize("duration,marker", [(1.5, 1), (0.0, 0)])
def test_openai_api_is_marked_from_the_duration_it_answers(world, run, duration, marker):  # noqa: F811
    transcriber = _api(duration=duration)
    run(transcriber, "openai-api")
    assert transcriber.sent == ["verbose_json"]  # the format that carries the duration
    assert world.marker() == marker


def test_openai_api_without_a_duration_still_completes_and_marks_nothing(world, run):  # noqa: F811
    result = run(_api(), "openai-api")
    assert "**Duration:** unknown" in result["markdown"] and result["metadata"]["duration"] is None
    assert world.marker() is None and world.writes == []
