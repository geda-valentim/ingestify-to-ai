"""
The media containers the transcription accepts, in one place: what may be opened,
and how.

Every file we transcribe is a self-contained recording, so it is opened only as one
of FORMATS and only from the local file. FFmpeg names the format from the content,
not from what the client declared, and checks the list before it reads any further.

A container outside the list is refused for good (MediaContainerUnsupported): the
same file is the same container the next time. Anything else that goes wrong while
opening - a damaged or cut file, a read limit - is not a refusal and keeps its error.

Standard library only; PyAV is imported on use (worker images, never the API process).
"""

import threading

# FFmpeg demuxer names. First the containers of shared.transcription.MEDIA_EXTENSIONS...
FORMATS = (
    "mp3", "wav", "nistsphere", "flac", "ogg", "aac", "loas", "asf", "mov", "matroska", "avi", "flv", "live_flv",
    "mpeg", "mpegts",
    # ...the audio containers that arrive under one of those names (the content decides)...
    "aiff", "caf", "w64", "au", "ac3", "eac3", "amr",
    # ...and what a cut .m4v is taken for: a damaged file, not another kind of file
    "m4v",
)
OPEN_OPTIONS = {"format_whitelist": ",".join(FORMATS), "protocol_whitelist": "file"}

_log_lock = threading.Lock()


class MediaContainerUnsupported(ValueError):
    """The file is of a kind the transcription does not accept: a coded refusal, never retried"""

    code = "AUDIO_CONTAINER_UNSUPPORTED"

    def __init__(self, container: str = ""):
        self.container = container
        super().__init__(f"{self.code}: not an accepted media container" + (f" ({container})" if container else ""))


def open_media(source, **kwargs):
    """
    av.open() for reading, restricted to FORMATS. `source` is a path or a seekable
    file object. Raises MediaContainerUnsupported for any other container; every
    other failure is PyAV's own error.
    """
    import av

    try:
        return av.open(source, mode="r", options=dict(OPEN_OPTIONS), **kwargs)
    except av.error.ArgumentError:
        # Also what some damaged files of an accepted container give, hence the second look
        container = _refused_container(source, kwargs)
        if container is None:
            raise
        raise MediaContainerUnsupported(container) from None


def check_container(path) -> None:
    """
    Raises MediaContainerUnsupported when the file is not one of FORMATS. A file that
    is cut or unrecognisable passes: whoever decodes it next reports what is wrong with
    it. Any other opening error is raised as it is.
    """
    import av

    try:
        open_media(str(path), metadata_errors="ignore").close()
    except (av.error.InvalidDataError, av.error.EOFError):
        pass


def _refused_container(source, kwargs):
    """
    The container FFmpeg found, when it is the list that refused it; else None. FFmpeg
    says so only in its log, which PyAV keeps off: opened once more, with the same
    restrictions, just to read it.
    """
    import av

    if hasattr(source, "seek"):
        source.seek(0)
    with _log_lock:  # both settings belong to the process
        level, skip_repeated = av.logging.get_level(), av.logging.get_skip_repeated()
        try:
            av.logging.set_level(av.logging.ERROR)
            av.logging.set_skip_repeated(False)  # else the second refusal in a process logs nothing
            with av.logging.Capture() as logs:
                try:
                    av.open(source, mode="r", options=dict(OPEN_OPTIONS), **kwargs).close()
                except av.error.FFmpegError:  # the caller raises the first one
                    pass
        finally:
            av.logging.set_level(level)
            av.logging.set_skip_repeated(skip_repeated)
    return next((name for _, name, message in logs if "not on whitelist" in message and message.startswith("Format")),
                None)
