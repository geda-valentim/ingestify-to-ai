"""A media file taken from a URL (spec 0029, 4.5): how much of it is accepted, its name and what it holds"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from shared.config import get_settings
from shared.media_containers import MediaContainerUnsupported, open_media
from shared.transcription import MEDIA_EXTENSIONS

# Never media, whatever the content: refused before the body is read
_NOT_MEDIA_TYPES = frozenset({
    "text/html", "application/xhtml+xml", "application/pdf", "application/zip", "application/dash+xml",
    "application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl",
})
_EXTENSION_OF_TYPE = {
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/aac": "aac",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/flac": "flac", "audio/ogg": "ogg", "audio/opus": "opus",
    "audio/webm": "webm", "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
    "video/x-matroska": "mkv", "video/x-msvideo": "avi", "video/mpeg": "mpg",
}
# The transcribers go by the extension, so a file whose address and type give none gets the
# one of its container; the other containers of shared.media_containers go by "wav"
_EXTENSION_OF_CONTAINER = {
    "mp3": "mp3", "flac": "flac", "ogg": "ogg", "aac": "aac", "loas": "aac", "asf": "wma", "mov": "mp4",
    "matroska": "mkv", "avi": "avi", "flv": "flv", "live_flv": "flv", "mpeg": "mpg", "mpegts": "ts", "m4v": "m4v",
}
UNKNOWN_EXTENSION = "bin"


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


def declared_type(headers) -> str:
    return (headers.get("content-type") or "").partition(";")[0].strip().lower()


def limit_mb(is_audio: bool) -> int:
    settings = get_settings()
    return settings.max_audio_file_size_mb if is_audio else settings.max_video_file_size_mb


def download_limit_mb(content_type: str) -> int:
    """The most accepted while downloading: the video limit, unless the server says it is audio"""
    if content_type in _NOT_MEDIA_TYPES:
        raise NotMedia()
    return limit_mb(content_type.startswith("audio/"))


def file_name(url: str, content_type: str) -> str:
    """source.<ext>, the extension from a closed list: nothing else of the URL reaches a path"""
    extension = Path(unquote(urlsplit(url).path)).suffix.lower().lstrip(".")
    if extension not in MEDIA_EXTENSIONS:
        extension = _EXTENSION_OF_TYPE.get(content_type, UNKNOWN_EXTENSION)
    return f"source.{extension}"


def inspect(path: Path, content_type: str) -> MediaFile:
    """
    Open the file once, by its path and final name, as the transcription will. The content
    decides what it is; `content_type`, what the server said, only names it when it agrees.
    """
    import av

    try:
        with open_media(str(path), metadata_errors="ignore") as container:
            has_audio = bool(container.streams.audio)
            has_video = any(not _is_cover(stream) for stream in container.streams.video)
            container_name = container.format.name.partition(",")[0]
    except (MediaContainerUnsupported, av.error.FFmpegError):
        raise NotMedia() from None
    if not has_audio:
        raise NotMedia()
    kind = "video" if has_video else "audio"
    size = path.stat().st_size
    if size > limit_mb(not has_video) * 1024 * 1024:
        raise MediaTooLarge(limit_mb(not has_video))
    with open(path, "rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    if path.suffix == f".{UNKNOWN_EXTENSION}":
        path = path.rename(path.with_suffix("." + _EXTENSION_OF_CONTAINER.get(container_name, "wav")))
    mime_type = content_type if content_type.startswith(f"{kind}/") else f"{kind}/{container_name}"
    return MediaFile(path, kind, mime_type[:100], size, checksum)


def _is_cover(stream) -> bool:
    """The cover art of a music file: FFmpeg shows it as a video stream"""
    import av

    return bool(stream.disposition & av.stream.Disposition.attached_pic)
