"""A transcription item on a remote engine: the options its call is made with."""
from shared import error_catalog
from shared.transcription import options_from_profile
from shared.transcription_language import TranscriptionLanguageInvalid, language_of
from workers.engines.base import EngineError


def options_of(job_row, options: dict) -> dict:
    """
    The item's options under the job's durable profile. A language no engine accepts
    refuses the item for good here, before anything is sent.
    """
    profile = getattr(job_row, "transcription_profile", None)
    if isinstance(profile, dict):
        options = options_from_profile(profile, options)
    try:
        return dict(options, language=language_of(options))
    except TranscriptionLanguageInvalid as refused:
        raise EngineError(refused.code, error_catalog.describe(refused.code)[0]) from None
