"""
The full URL of the media of a job, handed from the API to workers/media_download.py out
of band: its query may hold a credential, so it is never in the database, in a Celery
message or in a log. Deleted once the file is handed to the transcription, or the job
failed for good; the TTL bounds the rest.
"""

import logging
from typing import Optional

logger = logging.getLogger(__name__)

MEDIA_URL_TTL_SECONDS = 6 * 3600


def _key(job_id: str) -> str:
    return f"job:{job_id}:media_url"


def save_media_url(redis_client, job_id: str, url: str) -> bool:
    """Store the URL, or renew its TTL. False when Redis did not take it"""
    try:
        redis_client.client.set(_key(job_id), url, ex=MEDIA_URL_TTL_SECONDS)
        return True
    except Exception as e:  # noqa: BLE001 - only the type: the text may quote the command
        logger.error("Failed to store the media URL of job %s: %s", job_id, type(e).__name__)
        return False


def load_media_url(redis_client, job_id: str) -> Optional[str]:
    """The URL, or None when the key is gone. Raises when Redis cannot tell"""
    value = redis_client.client.get(_key(job_id))
    return value.decode() if isinstance(value, bytes) else value


def drop_media_url(redis_client, job_id: str) -> None:
    try:
        redis_client.client.delete(_key(job_id))
    except Exception as e:  # noqa: BLE001 - the TTL still removes it
        logger.warning("Failed to drop the media URL of job %s: %s", job_id, type(e).__name__)
