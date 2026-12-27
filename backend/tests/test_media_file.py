"""Media taken from a URL (spec 0029, 4.5): what is accepted, by content, and what comes with it"""

import contextlib
import ctypes
import errno
import io
import json
import logging
import os
import random
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest

av = pytest.importorskip("av")

from shared import error_catalog  # noqa: E402
from shared.catalog_media import MEDIA_CATALOG  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.engines.media import probe_duration  # noqa: E402
from shared.media_containers import FORMATS, MediaContainerUnsupported, check_container, open_media  # noqa: E402
from shared.media_settings import MediaSettings  # noqa: E402
from shared.media_url import MEDIA_URL_TTL_SECONDS, drop_media_url, load_media_url, save_media_url  # noqa: E402
from shared.transcription import MEDIA_EXTENSIONS  # noqa: E402
from tests.test_media_containers import ACCEPTED, _record as recording  # noqa: E402
from workers import media_file  # noqa: E402

URL = "https://media.example/a/talk.mp3?sig=SECRET"


def record(path, muxer="mp3", codec="libmp3lame", *, audio=True, picture=None, seconds=1):
    """A tone, with a video stream when `picture` is "video" or "cover" """
    with av.open(str(path), "w", format=muxer) as out:
        video = out.add_stream("mjpeg", rate=1) if picture else None
        if video:
            video.width, video.height, video.pix_fmt = 64, 64, "yuvj420p"
            if picture == "cover":
                video.disposition = av.stream.Disposition.attached_pic
        sound = out.add_stream(codec, rate=48000) if audio else None
        if sound:
            sound.layout = "mono"
        if video:
            frame = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), dtype=np.uint8), format="rgb24")
            for packet in [*video.encode(frame), *video.encode(None)]:
                out.mux(packet)
        if sound:
            tone = (np.sin(np.arange(seconds * 48000) / 20) * 9000).astype(np.int16)
            for start in range(0, len(tone), 4096):
                frame = av.AudioFrame.from_ndarray(tone[None, start:start + 4096], format="s16", layout="mono")
                frame.sample_rate, frame.pts = 48000, start
                for packet in sound.encode(frame):
                    out.mux(packet)
            for packet in sound.encode(None):
                out.mux(packet)
    return path


@pytest.mark.parametrize("path, declared, name", [
    ("/talk.mp3", "", "source.mp3"), ("/talk.MP4", "application/octet-stream", "source.mp4"),
    ("/t%C3%A1.m4a", "", "source.m4a"), ("/download", "audio/mpeg", "source.mp3"),
    ("/talk.php", "video/webm", "source.webm"), ("/a%2F..%2Fx.wav", "", "source.wav"),
    ("/download", "application/octet-stream", media_file.DOWNLOAD_NAME), ("/x.sh", "", media_file.DOWNLOAD_NAME),
    ("/x.download", "", media_file.DOWNLOAD_NAME), ("", "", media_file.DOWNLOAD_NAME),
])
def test_only_a_known_extension_is_taken_from_the_address(path, declared, name):
    assert media_file.file_name(f"https://media.example{path}?file=x.exe", declared) == name


@pytest.mark.parametrize("declared", [
    "text/html", "application/xhtml+xml", "application/pdf", "application/zip", "application/dash+xml",
    "application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl",
])
def test_what_the_server_calls_a_page_a_document_or_a_playlist_is_refused_unread(declared):
    with pytest.raises(media_file.NotMedia):
        media_file.download_limit_mb(declared)


def test_the_download_limit_is_the_one_of_video_unless_declared_audio():
    settings = get_settings()
    for header in ("Audio/MPEG; charset=x", "audio/mpeg, audio/mpeg", " audio/mpeg "):
        assert media_file.declared_type({"content-type": header}) == "audio/mpeg"
    assert media_file.declared_type({}) == ""
    assert media_file.download_limit_mb("audio/mpeg") == settings.max_audio_file_size_mb
    for declared in ("video/mp4", "application/octet-stream", "text/plain", ""):
        assert media_file.download_limit_mb(declared) == settings.max_video_file_size_mb


@pytest.mark.parametrize("name, muxer, codec, picture, declared, kind, mime", [
    ("source.mp3", "mp3", "libmp3lame", None, "audio/mpeg", "audio", "audio/mpeg"),
    ("source.mp3", "mp3", "libmp3lame", None, "application/octet-stream", "audio", "audio/mpeg"),
    ("source.mp3", "mp3", "libmp3lame", None, "audio/mpeg\u20ac", "audio", "audio/mpeg"),
    ("source.mp3", "mp3", "libmp3lame", None, "audio/", "audio", "audio/mpeg"),
    ("source.wav", "aiff", "pcm_s16be", None, "", "audio", "audio/wav"),
    ("source.mp3", "wav", "pcm_s16le", None, "audio/mpeg", "audio", "audio/wav"),
    ("source.webm", "webm", "libopus", None, "audio/webm", "audio", "audio/webm"),
    ("source.mkv", "matroska", "aac", "video", "video/x-matroska", "video", "video/x-matroska"),
    ("source.mkv", "matroska", "aac", "video", "audio/mpeg", "video", "video/x-matroska"),
    ("source.mp4", "mp4", "aac", None, "video/mp4", "audio", "audio/mp4"),
])
def test_the_content_says_what_it_is(tmp_path, name, muxer, codec, picture, declared, kind, mime):
    path = record(tmp_path / media_file.DOWNLOAD_NAME, muxer, codec, picture=picture)
    size = path.stat().st_size
    media = media_file.inspect(tmp_path, name, declared)
    assert (media.path, media.kind, media.mime_type) == (tmp_path / name, kind, mime)
    assert media.size == size and len(media.checksum) == 64
    assert [p.name for p in tmp_path.iterdir()] == [name]


def test_the_cover_of_a_music_file_does_not_make_it_a_video(tmp_path):
    path = record(tmp_path / media_file.DOWNLOAD_NAME, picture="cover")
    with av.open(str(path)) as container:
        assert container.streams.video  # or this proves nothing
    assert media_file.inspect(tmp_path, "source.mp3", "").kind == "audio"


@pytest.mark.parametrize("muxer, codec, extension", [
    ("mp3", "libmp3lame", "mp3"), ("ogg", "libopus", "ogg"), ("mp4", "aac", "mp4"), ("matroska", "aac", "mkv"),
    ("mpegts", "aac", "ts"), ("aiff", "pcm_s16be", "wav"),
])
def test_a_file_with_no_known_extension_gets_the_one_of_its_container(tmp_path, muxer, codec, extension):
    record(tmp_path / media_file.DOWNLOAD_NAME, muxer, codec)
    media = media_file.inspect(tmp_path, media_file.DOWNLOAD_NAME, "")
    assert media.path.name == f"source.{extension}" and media.path.is_file()
    assert probe_duration(str(media.path), 1 << 26) == pytest.approx(1, abs=0.2)


def test_every_extension_given_by_a_type_or_a_container_is_one_the_transcription_accepts():
    by_container = [extension for extension, _ in (*media_file._BY_CONTAINER.values(), media_file._PLAIN)]
    by_type = dict(media_file._BY_TYPE.values())
    assert {*by_type, *by_container} <= MEDIA_EXTENSIONS
    assert {*by_type.values(), *media_file._BY_CONTAINER} <= set(FORMATS)


@pytest.mark.parametrize("extension", sorted(ACCEPTED))
def test_a_recording_of_every_accepted_extension_passes_without_its_name(tmp_path, extension):
    recording(tmp_path / media_file.DOWNLOAD_NAME, *ACCEPTED[extension])
    media = media_file.inspect(tmp_path, f"source.{extension}", "")
    assert media.kind == "audio" and probe_duration(str(media.path), 1 << 26) == pytest.approx(2, abs=0.3)


def test_a_vorbis_recording_passes_too(tmp_path):
    with av.open(str(tmp_path / media_file.DOWNLOAD_NAME), "w", format="ogg") as out:
        stream = out.add_stream("vorbis", rate=48000, options={"strict": "experimental"})  # FFmpeg's own encoder
        stream.layout = "stereo"
        for start in range(0, 48000, 4096):
            frame = av.AudioFrame.from_ndarray(np.zeros((2, 4096), dtype=np.float32), format="fltp", layout="stereo")
            frame.sample_rate, frame.pts = 48000, start
            out.mux(stream.encode(frame))
        out.mux(stream.encode(None))
    assert media_file.inspect(tmp_path, "source.ogg", "audio/ogg").kind == "audio"


@pytest.mark.parametrize("muxer, codec", [("mp3", "libmp3lame"), ("adts", "aac"), ("ac3", "ac3"), ("flac", "flac")])
def test_a_very_short_recording_passes(tmp_path, muxer, codec):
    recording(tmp_path / media_file.DOWNLOAD_NAME, muxer, codec, 0.2)
    assert media_file.inspect(tmp_path, media_file.DOWNLOAD_NAME, "").kind == "audio"


def test_an_mp3_after_a_large_tag_passes(tmp_path):
    size = 900_000
    tag = b"ID3\x04\x00\x00" + bytes(size >> shift & 127 for shift in (21, 14, 7, 0)) + bytes(size)
    data = record(tmp_path / "plain", seconds=3).read_bytes()
    (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(tag + data[data.index(b"\xff\xfb"):])
    assert media_file.inspect(tmp_path, "source.mp3", "").kind == "audio"


def _documents():
    noise = random.Random(7).randbytes(1_000_000)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("a.bin", noise)
    return {
        "zip": packed.getvalue(), "noise": noise,
        "pdf": b"%PDF-1.7\n1 0 obj\n<< /Length 1000000 >>\nstream\n" + noise + b"\nendstream\nendobj\n%%EOF",
        "html": b"<!DOCTYPE html><html><body>" + b"<p>Sign in to continue</p>\n" * 15_000 + b"</body></html>",
        "json": json.dumps([{"id": n, "error": "sign in"} for n in range(15_000)]).encode(),
    }


@pytest.mark.parametrize("extension", ["mp3", "aac", "flac"])
def test_a_document_is_not_a_recording_for_being_called_one(tmp_path, extension):
    """FFmpeg believes these extensions when it does not recognise the content, from some size on"""
    believed = 0
    for kind, content in _documents().items():
        assert len(content) > 300_000
        (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(content)
        with pytest.raises(media_file.NotMedia):
            media_file.inspect(tmp_path, f"source.{extension}", "audio/mpeg")
            pytest.fail(kind)
        named = tmp_path / f"named.{extension}"
        named.write_bytes(content)
        with contextlib.suppress(av.error.FFmpegError, ValueError), open_media(str(named)) as container:
            believed += bool(container.streams.audio)
    assert believed  # or the name would not matter, and this would prove nothing


def test_a_video_without_sound_or_a_file_that_is_no_media_is_refused(tmp_path):
    silent = record(tmp_path / "silent", "matroska", audio=False, picture="video").read_bytes()
    for content in (silent, b"<html><body>Sign in</body></html>" * 50, b""):
        (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(content)
        with pytest.raises(media_file.NotMedia) as raised:
            media_file.inspect(tmp_path, "source.mp4", "video/mp4")
        assert raised.value.__context__ is None or raised.value.__suppress_context__


@pytest.mark.parametrize("code", [errno.ENOMEM, errno.EMFILE, errno.ENFILE])
def test_a_failure_of_this_machine_is_not_blamed_on_the_file(tmp_path, monkeypatch, code):
    record(tmp_path / media_file.DOWNLOAD_NAME)

    def fail(*args, **kwargs):
        raise av.error.FFmpegError(code, "of the machine")

    monkeypatch.setattr(av, "open", fail)
    with pytest.raises(av.error.FFmpegError):
        media_file.inspect(tmp_path, "source.mp3", "")


def test_a_file_that_cannot_be_read_is_not_a_refusal(tmp_path):
    with pytest.raises(FileNotFoundError):
        media_file.inspect(tmp_path, "source.mp3", "")


@pytest.mark.parametrize("extension", ["mp3", "mp4", "wav"])
def test_a_cut_file_is_a_refusal_or_a_recording_and_nothing_else(tmp_path, extension):
    muxer, codec = {"mp3": ("mp3", "libmp3lame"), "mp4": ("mp4", "aac"), "wav": ("wav", "pcm_s16le")}[extension]
    data = record(tmp_path / "whole", muxer, codec).read_bytes()
    for size in (1, 10, 100, len(data) // 2, len(data) - 100):
        (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(data[:size])
        try:
            assert media_file.inspect(tmp_path, f"source.{extension}", "").kind == "audio"
        except media_file.NotMedia:
            pass


def test_an_mp3_that_starts_in_the_middle_of_a_frame_passes(tmp_path):
    data = record(tmp_path / "whole", seconds=5).read_bytes()
    start = data.index(b"\xff\xfb")
    (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(data[start + 200:])
    assert media_file.inspect(tmp_path, "source.mp3", "").kind == "audio"


def test_the_newest_disposition_of_a_video_is_known_and_is_not_a_cover():
    class Stream:
        @property
        def disposition(self):
            return av.stream.Disposition(1 << 21)

    assert media_file._is_cover(Stream()) is False


def test_the_limit_of_audio_applies_to_what_turns_out_to_be_audio(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_audio_file_size_mb", 0)
    record(tmp_path / media_file.DOWNLOAD_NAME)
    with pytest.raises(media_file.MediaTooLarge) as raised:
        media_file.inspect(tmp_path, "source.mp3", "video/mp4")
    assert raised.value.max_mb == 0
    record(tmp_path / media_file.DOWNLOAD_NAME, "matroska", "aac", picture="video")
    assert media_file.inspect(tmp_path, "source.mkv", "").kind == "video"


# --- a playlist opens nothing else ------------------------------------------------------

IN_OPEN = 0x20


@pytest.fixture
def bait(tmp_path):
    """A local file and a local server a playlist may name; `touched()` says whether either was reached"""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.seen.append(self.path)
            self.send_error(404)

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads, http.seen = True, []
    threading.Thread(target=http.serve_forever, daemon=True).start()
    folder = tmp_path / "other"
    folder.mkdir()
    file = record(folder / "tone.mp3")
    libc = ctypes.CDLL(None, use_errno=True)
    watch = libc.inotify_init1(os.O_NONBLOCK)
    assert watch >= 0 and libc.inotify_add_watch(watch, str(file).encode(), IN_OPEN) >= 0

    class Bait:
        url = f"http://127.0.0.1:{http.server_port}/tone.mp3"
        path = file

        @staticmethod
        def touched():
            try:
                opened = bool(os.read(watch, 4096))
            except BlockingIOError:
                opened = False
            requests, http.seen[:] = list(http.seen), []
            return opened, bool(requests)

    yield Bait
    os.close(watch)
    http.shutdown()
    http.server_close()


def _hls(target):
    return f"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n{target}\n#EXT-X-ENDLIST\n".encode()


def _concat(target):
    return f"ffconcat version 1.0\nfile '{target}'\n".encode()


# The next two have no control below: this FFmpeg does not take them for playlists at all

def _dash(target):
    return (f'<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
            f'mediaPresentationDuration="PT1S" profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"><Period>'
            f'<AdaptationSet mimeType="audio/mp4"><Representation id="1" bandwidth="1"><BaseURL>{target}</BaseURL>'
            f'</Representation></AdaptationSet></Period></MPD>').encode()


def _after_id3(target):
    return b"ID3\x04\x00\x00\x00\x00\x00\x0a" + bytes(10) + _hls(target)


def test_the_bait_sees_an_unrestricted_decoder(tmp_path, bait):
    assert bait.touched() == (False, False)
    options = {"protocol_whitelist": "file,http,tcp", "safe": "0", "allowed_extensions": "ALL", "extension_picky": "0"}
    for name, form, target, reached in (("a.m3u8", _hls, bait.url, (False, True)),
                                        ("b.txt", _concat, bait.path, (True, False))):
        path, content = tmp_path / name, form(target)
        path.write_bytes(content)
        try:
            av.open(str(path), options=dict(options)).close()
        except av.error.FFmpegError:
            pass
        assert bait.touched() == reached, name


@pytest.mark.parametrize("extension", ["mp3", "mp4", "m3u8"])
@pytest.mark.parametrize("form", [_hls, _concat, _dash, _after_id3])
def test_a_playlist_is_refused_without_reaching_what_it_names(tmp_path, bait, form, extension):
    for target in (bait.url, bait.path, bait.path.as_uri(), "other/tone.mp3"):
        (tmp_path / media_file.DOWNLOAD_NAME).write_bytes(form(target))
        with pytest.raises(media_file.NotMedia):
            media_file.inspect(tmp_path, f"source.{extension}", "audio/mpeg")
        # Nor would it be once renamed, by what opens it next
        path = (tmp_path / media_file.DOWNLOAD_NAME).rename(tmp_path / f"source.{extension}")
        with contextlib.suppress(MediaContainerUnsupported):
            check_container(path)
        try:
            assert probe_duration(str(path), 1 << 26) is None
        except ValueError as e:  # the coded refusal of the container
            assert e.code == "AUDIO_CONTAINER_UNSUPPORTED"
        assert bait.touched() == (False, False), target


# --- settings, catalog and the URL ------------------------------------------------------

def test_the_download_leaves_time_to_store_the_file():
    assert MediaSettings(media_download_timeout_seconds=480).media_download_timeout_seconds == 480
    with pytest.raises(ValueError, match="at most 480"):
        MediaSettings(media_download_timeout_seconds=481)
    assert get_settings().media_queue not in (get_settings().transcription_queue,
                                              get_settings().celery_task_default_queue)


def test_the_messages_exist_in_both_languages_and_name_no_address():
    for code in MEDIA_CATALOG:
        texts = {lang: error_catalog.render(code, lang=lang) for lang in ("en", "pt")}
        assert texts["en"] != texts["pt"] and code not in texts.values() and "{" not in "".join(texts.values())


def test_the_url_is_kept_out_of_band_and_goes_with_the_job(fake_redis, caplog):
    caplog.set_level(logging.DEBUG)
    assert load_media_url(fake_redis, "j1") is None
    assert save_media_url(fake_redis, "j1", URL) and load_media_url(fake_redis, "j1") == URL
    assert 0 < fake_redis.client.ttl("job:j1:media_url") <= MEDIA_URL_TTL_SECONDS
    drop_media_url(fake_redis, "j1")
    assert load_media_url(fake_redis, "j1") is None
    save_media_url(fake_redis, "j1", URL)
    fake_redis.delete_job("j1")
    assert load_media_url(fake_redis, "j1") is None
    assert "SECRET" not in caplog.text


def test_a_redis_that_does_not_answer_is_not_a_url_that_expired(caplog):
    caplog.set_level(logging.DEBUG)

    class Down:
        class client:
            @staticmethod
            def _fail(*args, **kwargs):
                raise ConnectionError(f"could not send SET {URL}")

            get = set = delete = _fail

    assert save_media_url(Down, "j1", URL) is False
    with pytest.raises(ConnectionError):
        load_media_url(Down, "j1")
    drop_media_url(Down, "j1")
    assert "SECRET" not in caplog.text and "ConnectionError" in caplog.text
