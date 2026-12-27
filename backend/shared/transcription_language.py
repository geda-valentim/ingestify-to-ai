"""
The language of a transcription: the codes accepted, and the one check every caller uses.

The API checks what a client sends (api.transcription_options.admission) and the
workers check again before any engine is asked: for the jobs queued before the check
existed, and for a source whose kind is only known once downloaded. Standard library
only: the decoder is never imported here.
"""

# The language codes Whisper knows (faster_whisper.tokenizer._LANGUAGE_CODES;
# tests/test_transcription_language.py compares the two)
LANGUAGES = frozenset(
    "af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr gl gu ha haw he hi hr ht hu hy "
    "id is it ja jw ka kk km kn ko la lb ln lo lt lv mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru "
    "sa sd si sk sl sn so sq sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo yue zh".split())

# Stored in the place of an invalid language when the API cannot tell yet whether the
# source is media: a document converts anyway, media is refused by the worker. The value
# the client sent goes no further than the request.
REFUSED = "invalid"


class TranscriptionLanguageInvalid(ValueError):
    """Not a language code Whisper knows: a coded refusal, never retried. It does not carry the value."""

    code = "AUDIO_LANGUAGE_INVALID"

    def __init__(self):
        super().__init__(f"{self.code}: not an accepted language code")


def normalized(value):
    """The code in lower case, or None (detect it) when the caller named none"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TranscriptionLanguageInvalid()
    code = value.strip().lower()
    if not code:
        return None
    if code not in LANGUAGES:
        raise TranscriptionLanguageInvalid()
    return code


def language_of(options):
    """The language the task options ask for; `audio_language` is the older name and wins"""
    return normalized(options.get("audio_language")) or normalized(options.get("language"))
