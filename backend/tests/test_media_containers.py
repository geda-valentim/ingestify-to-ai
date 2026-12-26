"""
shared.media_containers: only known media containers are opened for transcription.
Every format accepted by its name stays accepted, a damaged file is not a refusal,
and a refusal is final and carries its own code.
"""

import contextlib
import logging
from pathlib import Path

import numpy as np
import pytest

av = pytest.importorskip("av")

from shared import error_catalog, media_containers  # noqa: E402
from shared.engines.media import probe_duration  # noqa: E402
from shared.media_containers import MediaContainerUnsupported, check_container, open_media  # noqa: E402
from shared.transcription import MEDIA_EXTENSIONS  # noqa: E402

SECONDS = 2.0
PROBE_BYTES = 64 * 1024 * 1024

# extension -> (muxer, codec) of a recording people upload under that name
ACCEPTED = {
    "mp3": ("mp3", "libmp3lame"), "wav": ("wav", "pcm_s16le"), "flac": ("flac", "flac"), "aac": ("adts", "aac"),
    "ogg": ("ogg", "libopus"), "oga": ("ogg", "flac"), "opus": ("ogg", "libopus"),
    "spx": ("ogg", "libopus"),  # PyAV has no Speex encoder: same container
    "webm": ("webm", "libopus"), "mkv": ("matroska", "aac"), "wma": ("asf", "wmav2"), "wmv": ("asf", "wmav2"),
    "m4a": ("ipod", "aac"), "mp4": ("mp4", "aac"), "m4v": ("mp4", "aac"), "mov": ("mov", "aac"), "3gp": ("3gp", "aac"),
    "avi": ("avi", "libmp3lame"), "flv": ("flv", "aac"), "mpeg": ("mpeg", "mp2"), "mpg": ("mpeg", "mp2"),
    "ts": ("mpegts", "aac"),
}
# Containers that arrive under an accepted name: the content decides, so they work today
RENAMED = {
    "aiff": "pcm_s16be", "caf": "pcm_s16le", "w64": "pcm_s16le", "au": "pcm_s16be", "ac3": "ac3", "eac3": "eac3",
}


def _record(path: Path, muxer: str, codec: str, seconds: float = SECONDS) -> Path:
    rate = 44100 if codec == "wmav2" else 48000
    tone = (0.3 * np.sin(2 * np.pi * 440 * np.arange(int(seconds * rate)) / rate) * 32767).astype(np.int16)
    with av.open(str(path), "w", format=muxer) as out:
        stream = out.add_stream(codec, rate=rate)
        stream.layout, stream.bit_rate = "mono", 64000
        for start in range(0, len(tone), 4096):
            frame = av.AudioFrame.from_ndarray(tone[None, start:start + 4096], format="s16", layout="mono")
            frame.sample_rate, frame.pts = rate, start
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return path


def _playlist(folder: Path, name: str) -> Path:
    """A text file: not a recording"""
    path = folder / name
    path.write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:{SECONDS:g}\n#EXTINF:{SECONDS:g},\ntone.mp3\n#EXT-X-ENDLIST\n"
                    if name.endswith("m3u8") else "ffconcat version 1.0\nfile tone.mp3\n")
    return path


def _samples(path: Path) -> int:
    with open_media(str(path), metadata_errors="ignore") as container:
        return sum(frame.samples for frame in container.decode(audio=0))


def test_every_accepted_extension_has_a_sample_here():
    assert set(ACCEPTED) == MEDIA_EXTENSIONS


@pytest.mark.parametrize("extension", sorted(ACCEPTED))
def test_a_recording_of_every_accepted_extension_opens(tmp_path, extension):
    path = _record(tmp_path / f"a.{extension}", *ACCEPTED[extension])
    check_container(path)
    assert _samples(path) > 0
    assert probe_duration(str(path), PROBE_BYTES) == pytest.approx(SECONDS, abs=0.3)


@pytest.mark.parametrize("muxer", sorted(RENAMED))
def test_other_audio_containers_still_open_under_an_accepted_name(tmp_path, muxer):
    path = _record(tmp_path / "a.wav", muxer, RENAMED[muxer])
    check_container(path)
    assert _samples(path) > 0
    assert probe_duration(str(path), PROBE_BYTES) == pytest.approx(SECONDS, abs=0.3)


def test_an_amr_voice_note_still_opens_under_an_accepted_name(tmp_path):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"#!AMR\n" + (b"\x3c" + bytes(31)) * 100)  # 12.2 kb/s frames of 20 ms
    check_container(path)
    assert _samples(path) == 100 * 160


def test_a_speech_corpus_wav_still_opens(tmp_path):
    # NIST SPHERE files are named .wav too
    fields = (b"NIST_1A\n   1024\nchannel_count -i 1\nsample_count -i 32000\nsample_rate -i 16000\n"
              b"sample_n_bytes -i 2\nsample_byte_format -s2 01\nsample_coding -s3 pcm\nend_head\n")
    path = tmp_path / "a.wav"
    path.write_bytes(fields.ljust(1024) + bytes(2 * 32000))
    check_container(path)
    assert _samples(path) == 32000
    assert probe_duration(str(path), PROBE_BYTES) == pytest.approx(SECONDS, abs=0.1)


def test_an_flv_recorded_from_a_live_stream_still_opens(tmp_path):
    # Same extension, another demuxer: FFmpeg tells it by the server named in the first tag
    def text(value):
        return len(value).to_bytes(2, "big") + value

    data = _record(tmp_path / "plain.flv", *ACCEPTED["flv"]).read_bytes()
    body = (b"\x02" + text(b"onMetaData") + b"\x03" + text(b"Server") + b"\x02" + text(b"NGINX RTMP (x)")
            + b"\x00\x00\x09")
    tag = b"\x12" + len(body).to_bytes(3, "big") + bytes(7) + body
    path = tmp_path / "live.flv"
    path.write_bytes(data[:13] + tag + len(tag).to_bytes(4, "big") + data[13:])

    with open_media(str(path)) as container:
        assert container.format.name == "live_flv"
    check_container(path)
    assert _samples(path) > 0
    assert probe_duration(str(path), PROBE_BYTES) == pytest.approx(SECONDS, abs=0.3)


def test_running_out_of_time_while_reading_the_reason_is_not_swallowed(tmp_path, monkeypatch):
    from celery.exceptions import SoftTimeLimitExceeded

    path, opened, real = _playlist(tmp_path, "a.mp3"), [], av.open
    before = av.logging.get_level(), av.logging.get_skip_repeated()

    def slow_second_time(*args, **kwargs):
        opened.append(args)
        if len(opened) > 1:
            raise SoftTimeLimitExceeded()
        return real(*args, **kwargs)

    monkeypatch.setattr(av, "open", slow_second_time)
    with pytest.raises(SoftTimeLimitExceeded):
        check_container(path)
    assert (av.logging.get_level(), av.logging.get_skip_repeated()) == before


@pytest.mark.parametrize("name", ["a.m3u8", "a.mp3"])
def test_a_playlist_is_not_a_recording(tmp_path, name):
    path = _playlist(tmp_path, name)
    with pytest.raises(MediaContainerUnsupported) as caught:
        check_container(path)
    assert caught.value.code == "AUDIO_CONTAINER_UNSUPPORTED" and caught.value.container
    with pytest.raises(MediaContainerUnsupported):
        probe_duration(str(path), PROBE_BYTES)


def test_every_refusal_of_a_process_is_recognised(tmp_path):
    # The decoder library logs a repeated message once: the reason must not depend on it
    path = _playlist(tmp_path, "a.mp3")
    for _ in range(3):
        with pytest.raises(MediaContainerUnsupported) as caught:
            check_container(path)
        assert caught.value.container == "concat"
        with pytest.raises(MediaContainerUnsupported):
            probe_duration(str(path), PROBE_BYTES)


@pytest.mark.parametrize("extension", sorted(ACCEPTED))
def test_a_cut_file_is_not_refused_for_its_container(tmp_path, extension):
    whole = _record(tmp_path / f"whole.{extension}", *ACCEPTED[extension]).read_bytes()
    path = tmp_path / f"cut.{extension}"
    for size in (0, 1, 4, 12, 40, 100, 300, 1000, len(whole) // 2, len(whole) - 1):
        path.write_bytes(whole[:size])
        with contextlib.suppress(av.error.FFmpegError):  # the error the decoder would give; a refusal is not one
            check_container(path)
        probe_duration(str(path), PROBE_BYTES)  # None or a guess, never a refusal


def test_an_index_past_the_probe_limit_leaves_the_duration_unknown(tmp_path):
    path = _record(tmp_path / "a.mp4", "mp4", "aac", seconds=20)
    data = path.read_bytes()
    assert data.rfind(b"moov") > len(data) // 2  # the index is at the end, as phones write it
    assert probe_duration(str(path), len(data) // 2) is None
    assert probe_duration(str(path), len(data)) == pytest.approx(20, abs=0.3)


def test_an_invalid_argument_that_is_not_the_list_keeps_its_own_error(tmp_path, monkeypatch):
    path = _record(tmp_path / "a.wav", "wav", "pcm_s16le")

    def boom(*args, **kwargs):
        raise av.error.ArgumentError(22, "Invalid argument")

    monkeypatch.setattr(av, "open", boom)
    with pytest.raises(av.error.ArgumentError):
        check_container(path)
    assert probe_duration(str(path), PROBE_BYTES) is None


def test_reading_the_reason_leaves_the_decoder_logs_as_they_were(tmp_path, caplog):
    before = av.logging.get_level(), av.logging.get_skip_repeated()
    with caplog.at_level(logging.DEBUG), pytest.raises(MediaContainerUnsupported):
        check_container(_playlist(tmp_path, "a.mp3"))
    assert (av.logging.get_level(), av.logging.get_skip_repeated()) == before
    assert not [r for r in caplog.records if r.name.startswith("libav")]


@pytest.mark.parametrize("provider", ["faster", "whisperx", "openai", "openai-api"])
@pytest.mark.parametrize("name", ["a.m3u8", "a.mp3"])
def test_every_transcriber_refuses_it_before_decoding(tmp_path, provider, name):
    from workers.audio.faster_whisper_transcriber import FasterWhisperTranscriber
    from workers.audio.openai_api_transcriber import OpenAIAPITranscriber
    from workers.audio.openai_whisper_transcriber import OpenAIWhisperTranscriber
    from workers.audio.whisperx_transcriber import WhisperXTranscriber

    cls = {"faster": FasterWhisperTranscriber, "whisperx": WhisperXTranscriber, "openai": OpenAIWhisperTranscriber,
           "openai-api": OpenAIAPITranscriber}[provider]
    transcriber = cls.__new__(cls)  # no model: reaching one would be an AttributeError
    path = _playlist(tmp_path, name)
    with pytest.raises(MediaContainerUnsupported):
        transcriber.transcribe(path, {})
    with pytest.raises(MediaContainerUnsupported):
        transcriber.detect_language(path)


def test_the_refusal_is_final_and_has_a_message_in_both_languages():
    from workers import tasks

    refusal = MediaContainerUnsupported("x")
    assert tasks._is_duration_limit(refusal)
    assert tasks._audio_refusal_message(refusal) == error_catalog.render(refusal.code)
    en, pt = (error_catalog.render(refusal.code, lang=lang) for lang in ("en", "pt"))
    assert en != pt and refusal.code not in (en, pt)


def test_the_list_only_names_containers_the_decoder_has():
    for name in media_containers.FORMATS:
        assert av.format.ContainerFormat(name, "r").is_input
