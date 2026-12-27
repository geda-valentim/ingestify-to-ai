"""A media file taken from a URL (spec 0029, 4.5): how much of it is accepted, its name and what it holds"""

import errno
import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Callable
from urllib.parse import unquote, urlsplit

from shared.config import get_settings
from shared.media_containers import MediaContainerUnsupported, open_media
from shared.transcription import MEDIA_EXTENSIONS

# Never media, whatever the content: refused before the body is read
_NOT_MEDIA_TYPES = frozenset({
    "text/html", "application/xhtml+xml", "application/pdf", "application/zip", "application/dash+xml",
    "application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl",
})
# The name a download is stored and checked under. It has no extension FFmpeg knows: given one
# and a content it does not recognise, FFmpeg takes the extension's word, and a page is an MP3
DOWNLOAD_NAME = "source.download"
# type -> (extension, container)
_BY_TYPE = {
    "audio/mpeg": ("mp3", "mp3"), "audio/mp3": ("mp3", "mp3"), "audio/mp4": ("m4a", "mov"),
    "audio/x-m4a": ("m4a", "mov"), "audio/aac": ("aac", "aac"), "audio/wav": ("wav", "wav"),
    "audio/x-wav": ("wav", "wav"), "audio/flac": ("flac", "flac"), "audio/ogg": ("ogg", "ogg"),
    "audio/opus": ("opus", "ogg"), "audio/webm": ("webm", "matroska"), "video/mp4": ("mp4", "mov"),
    "video/webm": ("webm", "matroska"), "video/quicktime": ("mov", "mov"),
    "video/x-matroska": ("mkv", "matroska"), "video/x-msvideo": ("avi", "avi"), "video/mpeg": ("mpg", "mpeg"),
}
# container -> (extension, MIME subtype), for what the address and the server leave unsaid; the
# other containers of shared.media_containers go by _PLAIN. The transcribers go by the extension
_BY_CONTAINER = {
    "mp3": ("mp3", "mpeg"), "flac": ("flac", "flac"), "ogg": ("ogg", "ogg"), "aac": ("aac", "aac"),
    "loas": ("aac", "aac"), "asf": ("wma", "x-ms-asf"), "mov": ("mp4", "mp4"), "m4v": ("m4v", "mp4"),
    "matroska": ("mkv", "x-matroska"), "avi": ("avi", "x-msvideo"), "flv": ("flv", "x-flv"),
    "live_flv": ("flv", "x-flv"), "mpeg": ("mpg", "mpeg"), "mpegts": ("ts", "mp2t"),
}
_PLAIN = ("wav", "wav")
# Of this machine, not of the file: worth another attempt. A damaged file can give ENOMEM too,
# and then costs the attempts; the opposite mistake would refuse a good recording for good
_OUR_FAILURES = frozenset({errno.ENOMEM, errno.EMFILE, errno.ENFILE})


class NotMedia(Exception):
    """The content is not a recording the transcription accepts: the same file is no better the next time"""


class MediaTooLarge(Exception):
    """Above the limit of its kind"""

    def __init__(self, max_mb: int):
        self.max_mb = max_mb
        super().__init__(f"over {max_mb} MB")


@dataclass
class MediaFile:
    path: Path
    kind: str  # "audio" | "video"
    mime_type: str
    size: int
    checksum: str


def folder(job_id: str) -> Path:
    """Where the transcription of the job looks for its file"""
    return Path(get_settings().temp_storage_path) / "audio" / job_id


def local_copy(job_id: str, object_name: str, minio_factory: Callable) -> Path:
    """The original of the job where the transcription looks for it, fetched from MinIO if it is not there"""
    path = folder(job_id) / Path(object_name).name
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        minio = minio_factory()
        with TemporaryDirectory(dir=path.parent) as own:  # two copies at once do not share a partial file
            partial = Path(own) / path.name
            minio.download_file(bucket_name=minio.bucket_audio, object_name=object_name, file_path=str(partial))
            partial.replace(path)
    return path


def disk_has_room(downloads: int) -> bool:
    """For that many files of the largest size accepted"""
    settings = get_settings()
    base = Path(settings.temp_storage_path)
    base.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(base).free > downloads * settings.max_video_file_size_mb * 1024 * 1024


def declared_type(headers) -> str:
    # A header sent twice arrives joined by a comma
    return re.split("[;,]", headers.get("content-type") or "")[0].strip().lower()


def limit_mb(is_audio: bool) -> int:
    settings = get_settings()
    return settings.max_audio_file_size_mb if is_audio else settings.max_video_file_size_mb


def download_limit_mb(content_type: str) -> int:
    """The most accepted while downloading: the video limit, unless the server says it is audio"""
    if content_type in _NOT_MEDIA_TYPES:
        raise NotMedia()
    return limit_mb(content_type.startswith("audio/"))


def file_name(url: str, content_type: str) -> str:
    """
    source.<ext>, the extension from a closed list: nothing else of the URL reaches a path.
    DOWNLOAD_NAME when neither tells the extension: inspect() takes it from the content.
    """
    extension = Path(unquote(urlsplit(url).path)).suffix.lower().lstrip(".")
    if extension not in MEDIA_EXTENSIONS:
        extension, _ = _BY_TYPE.get(content_type, (None, None))
    return f"source.{extension}" if extension else DOWNLOAD_NAME


def inspect(folder: Path, name: str, content_type: str) -> MediaFile:
    """
    Open DOWNLOAD_NAME of `folder` once, by its path, and rename it to `name` (file_name) when
    it is media. The content alone decides what it is; `content_type`, what the server said,
    is kept only when it agrees.
    """
    import av

    # Read whole before it is opened: a disk that fails says so here, while FFmpeg gives the
    # same error for a file that was cut
    path = folder / DOWNLOAD_NAME
    size = path.stat().st_size
    with open(path, "rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    try:
        with open_media(str(path), metadata_errors="ignore") as container:
            has_audio = bool(container.streams.audio)
            has_video = any(not _is_cover(stream) for stream in container.streams.video)
            container_name = container.format.name.partition(",")[0]
    except MediaContainerUnsupported:
        raise NotMedia() from None
    except av.error.FFmpegError as e:
        if e.errno in _OUR_FAILURES:
            raise
        raise NotMedia() from None
    if not has_audio:
        raise NotMedia()
    kind = "video" if has_video else "audio"
    if size > limit_mb(not has_video) * 1024 * 1024:
        raise MediaTooLarge(limit_mb(not has_video))
    extension, subtype = _BY_CONTAINER.get(container_name, _PLAIN)
    if name == DOWNLOAD_NAME:
        name = f"source.{extension}"
    agrees = content_type.startswith(f"{kind}/") and _BY_TYPE.get(content_type, ("", ""))[1] == container_name
    return MediaFile(path.rename(folder / name), kind, content_type if agrees else f"{kind}/{subtype}", size, checksum)


def _is_cover(stream) -> bool:
    """The cover art of a music file: FFmpeg shows it as a video stream"""
    import av

    return bool(stream.disposition & av.stream.Disposition.attached_pic)
