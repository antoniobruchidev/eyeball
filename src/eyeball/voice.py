"""Speech to text for the terminal's voice button: what is shared by the
endpoint and the transcribe client.

eyeball does not run Whisper itself. Clips go to the local transcribe
service (see transcribe_client.py), which keeps one model loaded for every
app on the machine. This module holds the clip cap, the error a failed
transcription raises, and how a transcript is made safe to type.
"""
from __future__ import annotations

import re

MAX_CLIP_BYTES = 10 * 1024 * 1024
PASTE_START = b"\x1b[200~"
PASTE_END = b"\x1b[201~"
# C0 controls except \t and \n, DEL, and the C1 range. A transcript is
# speech: nothing in it should move a cursor, send a signal, or end the
# bracketed paste early.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean_transcript(text: str) -> str:
    text = text.replace(PASTE_END.decode(), "")
    return _CONTROL.sub("", text).strip()


def paste_bytes(text: str) -> bytes:
    """A bracketed paste, then Enter. Claude Code treats a typed newline as
    submit; inside a paste, line breaks stay part of one message."""
    return PASTE_START + text.encode() + PASTE_END + b"\r"


# transcribe identifies the format from the bytes themselves, so the name is
# a courtesy: it follows the type the recorder declared, and anything else
# (the phone posts application/octet-stream) goes as clip.bin and still
# works. Parameters (`;codecs=opus`) are dropped.
_CLIP_NAMES = {
    "audio/mp4": "clip.m4a",
    "audio/webm": "clip.webm",
    "audio/ogg": "clip.ogg",
    "audio/wav": "clip.wav",
}


def clip_name(content_type: str | None) -> tuple[str, str]:
    """The (filename, content type) a clip is sent to transcribe with."""
    media = (content_type or "").split(";", 1)[0].strip().lower()
    if media in _CLIP_NAMES:
        return _CLIP_NAMES[media], media
    return "clip.bin", "application/octet-stream"


class TranscriptionError(Exception):
    """The clip could not be turned into text. The message is for the human."""
