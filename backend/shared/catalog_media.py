"""Bilingual texts of a transcription asked by URL: ``code -> ({"en", "pt"}, next_steps)``, as in ``catalog_api``."""

MEDIA_CATALOG = {
    "MEDIA_URL_UNAVAILABLE": (
        {
            "en": "The file could not be downloaded from this address. Check that the link is public, still valid "
                  "and delivers the file itself.",
            "pt": "Não foi possível baixar o arquivo deste endereço. Confira se o link é público, ainda vale e "
                  "entrega o próprio arquivo.",
        },
        ["fix_input"],
    ),
    "MEDIA_URL_NOT_MEDIA": (
        {
            "en": "This address did not deliver an audio or video file with sound. Use the direct link of the "
                  "recording, not of a page or a playlist.",
            "pt": "Este endereço não entregou um arquivo de áudio ou de vídeo com som. Use o link direto da "
                  "gravação, não o de uma página ou playlist.",
        },
        ["fix_input"],
    ),
    "INVALID_MEDIA_URL": (
        {
            "en": "`url` must be a public http or https address of up to {max} characters, without user or password.",
            "pt": "`url` tem de ser um endereço http ou https público de até {max} caracteres, sem usuário nem senha.",
        },
        ["fix_input"],
    ),
    "DUPLICATE_MEDIA_URL": (
        {
            "en": "This request already has a job, returned unchanged: {job_id}",
            "pt": "Este pedido já tem um job, devolvido sem mudanças: {job_id}",
        },
        [],
    ),
}
