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


class TranscriptionError(Exception):
    """The clip could not be turned into text. The message is for the human."""
