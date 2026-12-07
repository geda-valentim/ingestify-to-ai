"""
Lazily built models are built and loaded once per process, whoever asks first.

Incident 2026-12-07 (right after the 1.17.0 deploy): worker-vision started with
~50 image jobs queued. The VISION_PRELOAD_MODEL thread and the first Celery task
both called ``get_image_describer()`` in the same millisecond. The factory had no
lock, so each built its own Florence2Describer, and each instance's own lock let
both run ``from_pretrained`` at once. transformers patches process globals while
it loads and restores them from a saved copy; interleaved, the patches stuck and
every later load in that process failed with "Cannot copy out of meta tensor"
(283 failed jobs).

The fakes below fail loudly when entered concurrently and slow the critical
section down, so a missing lock shows up as a failure rather than as luck.
"""

import threading
import time
from types import SimpleNamespace

import pytest

from shared.config import get_settings
from shared.device import reset_device_cache
from workers.audio import factory as audio_factory
from workers.vision import factory
from workers.vision.errors import VisionModelLoadError
from workers.vision.florence2_describer import Florence2Describer


class _ConcurrencyProbe:
    """Counts entries; records a violation if two callers overlap."""

    def __init__(self, delay=0.05):
        self.delay = delay
        self.calls = 0
        self.active = 0
        self.overlapped = False
        self._guard = threading.Lock()

    def enter(self):
        with self._guard:
            self.calls += 1
            self.active += 1
            if self.active > 1:
                self.overlapped = True
        time.sleep(self.delay)
        with self._guard:
            self.active -= 1


class _FakeModel:
    def to(self, device):
        return self

    def eval(self):
        return self


def _fake_backend(probe, fail_times=0):
    state = {"failures_left": fail_times}

    def model_from_pretrained(*args, **kwargs):
        probe.enter()
        if state["failures_left"]:
            state["failures_left"] -= 1
            raise RuntimeError("Cannot copy out of meta tensor; no data!")
        return _FakeModel()

    return SimpleNamespace(
        torch=SimpleNamespace(float32="float32", float16="float16", bfloat16="bfloat16"),
        image_module=None,
        auto_processor=SimpleNamespace(from_pretrained=lambda *a, **k: object()),
        model_cls=SimpleNamespace(from_pretrained=model_from_pretrained),
    )


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr("shared.device.cuda_available", lambda: False)
    monkeypatch.setattr("shared.device.torch_available", lambda: False)
    factory.reset_image_describer()
    audio_factory.reset_audio_transcriber()
    reset_device_cache()
    yield
    factory.reset_image_describer()
    audio_factory.reset_audio_transcriber()
    reset_device_cache()


@pytest.fixture
def florence(monkeypatch):
    """Florence-2 as the configured provider, every build counted and slowed down."""
    settings = get_settings()
    monkeypatch.setattr(settings, "vision_provider", "florence2")
    monkeypatch.setattr(settings, "vision_preload_model", True)
    builds = _ConcurrencyProbe()
    loads = _ConcurrencyProbe()
    real_build = factory._build_describer

    def counting_build(provider, settings):
        builds.enter()
        return real_build(provider, settings)

    monkeypatch.setattr(factory, "_build_describer", counting_build)
    monkeypatch.setattr(Florence2Describer, "_import_backend", lambda self: _fake_backend(loads))
    return SimpleNamespace(builds=builds, loads=loads)


def _run_together(*targets):
    errors = []
    start = threading.Barrier(len(targets))

    def wrap(target):
        def run():
            start.wait()
            try:
                target()
            except Exception as exc:  # pragma: no cover - surfaced by the assert
                errors.append(exc)
        return run

    threads = [threading.Thread(target=wrap(t)) for t in targets]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not errors, errors


class TestVisionPreloadAgainstFirstTask:
    def test_preload_thread_and_first_task_build_and_load_the_model_once(self, florence, monkeypatch):
        import workers.vision_tasks as vision_tasks

        monkeypatch.setattr(vision_tasks, "consumes_vision_queue", lambda: True)
        seen = []

        def first_task():
            describer = factory.get_image_describer()
            describer.load()
            seen.append(describer)

        def preload():
            vision_tasks._preload_vision_model()
            for thread in threading.enumerate():
                if thread.name == "vision-preload":
                    thread.join(10)
            seen.append(factory.peek_image_describer())

        _run_together(preload, first_task)

        assert florence.builds.calls == 1
        assert florence.loads.calls == 1
        assert not florence.builds.overlapped and not florence.loads.overlapped
        assert seen[0] is seen[1] is factory.peek_image_describer()
        assert seen[0].is_loaded

    def test_many_concurrent_callers_get_one_instance(self, florence):
        results = []

        def call():
            describer = factory.get_image_describer()
            describer.load()
            results.append(describer)

        _run_together(*[call] * 8)

        assert florence.builds.calls == 1
        assert florence.loads.calls == 1
        assert len({id(r) for r in results}) == 1

    def test_loads_on_separate_instances_never_overlap(self, florence):
        """A throwaway (force_provider) or post-reset instance must not load alongside."""
        first = factory.get_image_describer()
        second = factory.get_image_describer(force_provider="florence2")
        assert first is not second

        _run_together(first.load, second.load)

        assert florence.loads.calls == 2
        assert not florence.loads.overlapped


class TestFailuresAreRetried:
    def test_a_failed_build_is_not_cached(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "vision_provider", "stub")
        real_build = factory._build_describer
        attempts = []

        def flaky_build(provider, settings):
            attempts.append(provider)
            if len(attempts) == 1:
                raise RuntimeError("transient")
            return real_build(provider, settings)

        monkeypatch.setattr(factory, "_build_describer", flaky_build)

        with pytest.raises(RuntimeError):
            factory.get_image_describer()
        assert factory.peek_image_describer() is None

        describer = factory.get_image_describer()
        assert describer is factory.peek_image_describer()
        assert len(attempts) == 2

    def test_a_failed_load_leaves_nothing_behind_and_the_next_call_loads(self, monkeypatch):
        settings = get_settings()
        monkeypatch.setattr(settings, "vision_provider", "florence2")
        loads = _ConcurrencyProbe(delay=0)
        backend = _fake_backend(loads, fail_times=1)
        monkeypatch.setattr(Florence2Describer, "_import_backend", lambda self: backend)

        describer = factory.get_image_describer()
        with pytest.raises(VisionModelLoadError):
            describer.load()
        assert not describer.is_loaded
        assert describer._model is None and describer._processor is None

        describer.load()
        assert describer.is_loaded
        assert loads.calls == 2


class TestAudioTranscriber:
    def test_readiness_probe_and_first_task_build_one_transcriber(self, monkeypatch):
        builds = _ConcurrencyProbe()

        def build(provider, settings):
            builds.enter()
            return SimpleNamespace(provider=provider)

        monkeypatch.setattr(audio_factory, "_build_transcriber", build)
        results = []

        _run_together(*[lambda: results.append(audio_factory.get_audio_transcriber())] * 4)

        assert builds.calls == 1
        assert not builds.overlapped
        assert len({id(r) for r in results}) == 1

    def test_a_failed_build_is_retried(self, monkeypatch):
        attempts = []

        def build(provider, settings):
            attempts.append(provider)
            if len(attempts) == 1:
                raise RuntimeError("model download failed")
            return SimpleNamespace(provider=provider)

        monkeypatch.setattr(audio_factory, "_build_transcriber", build)

        with pytest.raises(RuntimeError):
            audio_factory.get_audio_transcriber()
        assert audio_factory.get_audio_transcriber() is not None
        assert len(attempts) == 2
