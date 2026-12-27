"""Settings of the media a client sends or points to: size limits, download queue and time"""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings

# The download task's own limits (workers/media_download.py), not CONVERSION_TIMEOUT_SECONDS
MEDIA_TASK_SOFT_LIMIT_SECONDS = 600
MEDIA_TASK_TIME_LIMIT_SECONDS = 660
# What the download must leave of the soft limit to check, store and hand over the file
MEDIA_TASK_RESERVE_SECONDS = 120


class MediaSettings(BaseSettings):
    max_audio_file_size_mb: int = 50  # Maximum audio file size
    max_video_file_size_mb: int = 500  # Maximum video file size (only the audio track is transcribed)
    # Downloads of media by URL go to their own queue, so a slow server never holds a
    # transcription or conversion slot
    media_queue: str = "ingestify-media"
    media_download_timeout_seconds: int = Field(480, gt=0)  # the whole download, redirects included

    @field_validator("media_download_timeout_seconds")
    @classmethod
    def _download_leaves_time_to_store(cls, value: int) -> int:
        most = MEDIA_TASK_SOFT_LIMIT_SECONDS - MEDIA_TASK_RESERVE_SECONDS
        if value > most:
            raise ValueError(
                f"MEDIA_DOWNLOAD_TIMEOUT_SECONDS ({value}) must be at most {most}: the task stops at "
                f"{MEDIA_TASK_SOFT_LIMIT_SECONDS}s and needs {MEDIA_TASK_RESERVE_SECONDS}s to store the file")
        return value
