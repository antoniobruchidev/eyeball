"""Claude's finished reply → ordered segments the phone app can speak.

Prose becomes `speak` segments; every code block and table becomes its own
stop, numbered in reply order, so the app can say "See code block 1",
show it, and wait for Continue. Pure and deterministic: the same markdown
always yields the same list.
"""
from __future__ import annotations

import re

from markdown_it import MarkdownIt

from eyeball import speechlang

# Raw HTML stays literal text (see mdrender.py for why it is turned off
# explicitly rather than trusted to a preset); tables are a GFM extension.
_MD = MarkdownIt("commonmark", {"html": False}).enable("table")

# A path in prose: one or more directories, then a file name with an extension.
# The lookbehind keeps a match from starting mid-token, so a long run of path
# characters is scanned once instead of once per starting position.
# The lookbehind allows one start per token (linear time); the optional
# `~/` or `/` lets absolute and home paths start there too.
_PATH = re.compile(r"(?<![\w./~-])(?:~?/)?(?:[\w.-]+/)+([\w-]+(?:\.[\w-]+)*\.\w+)")
# Android's TextToSpeech rejects input over ~4000 characters without telling
# anyone, so no spoken segment is longer than this.
MAX_SPEAK = 1500
_SENTENCE_END = re.compile(r"(?<=[.!?]) ")
_SEPARATORS = re.compile(r"[_-]+")
_SPACES = re.compile(r"\s+")
_ENDS_SENTENCE = re.compile(r"[.!?:;]$")
# Raw HTML arrives as literal text (html is off). Only known tag names are
# dropped before speaking; anything else in angle brackets ("a<b and c>d",
# "List<String>") is prose. Attributes must be name=value pairs, so a bare
# run of words after a tag name cannot be mistaken for a tag.
_TAG = re.compile(
    r"</?(?:b|i|em|strong|u|s|code|pre|br|p|div|span|a|sub|sup|kbd|mark|small"
    r"|details|summary|img|ul|ol|li|table|thead|tbody|tr|td|th|h[1-6]|hr|blockquote)"
    r"(?:\s+[A-Za-z_:][\w:.-]*\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'<>=`]+))*"
    r"\s*/?>",
    re.IGNORECASE,
)


def _speak_path(match: re.Match) -> str:
    return match.group(1).replace(".", " dot ")


def _speakable(text: str) -> str:
    return _PATH.sub(_speak_path, text)


def _inline(token) -> str:
    parts: list[str] = []
    for child in token.children or []:
        if child.type == "text":
            parts.append(_speakable(_TAG.sub("", child.content)))
        elif child.type == "code_inline":
            code = child.content
            parts.append(_speakable(code) if _PATH.search(code) else _SEPARATORS.sub(" ", code))
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        # Link, emphasis and strong open/close tokens carry no text of their
        # own; their text children are kept above, the URL is never read.
    return _SPACES.sub(" ", "".join(parts)).strip()


def _split_speech(text: str) -> list[str]:
    """Pieces of at most MAX_SPEAK characters, cut at sentence ends (hard-cut
    at a space when one sentence alone is longer). Joined with " " they give
    back the text."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > MAX_SPEAK:
            cut = sentence.rfind(" ", 0, MAX_SPEAK + 1)
            if cut <= 0:
                cut = MAX_SPEAK
            head, sentence = sentence[:cut], sentence[cut:].lstrip(" ")
            if current:
                pieces.append(current)
                current = ""
            pieces.append(head)
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) > MAX_SPEAK:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}" if current else sentence
    if current:
        pieces.append(current)
    return pieces


def segments(markdown: str) -> list[dict]:
    tokens = _MD.parse(markdown)
    # markdown-it counts only \n, \r\n and \r as line ends; str.splitlines()
    # also cuts at \x0c, \x85, U+2028 and friends, which skews t.map.
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[dict] = []
    prose: list[str] = []
    counts = {"code": 0, "table": 0}
    list_depth = 0
    heading = False

    def flush() -> None:
        text = " ".join(p for p in prose if p).strip()
        for piece in _split_speech(text) if text else []:
            out.append({"kind": "speak", "text": piece})
        prose.clear()

    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.type in ("fence", "code_block"):
            flush()
            counts["code"] += 1
            lang = t.info.strip().split(" ")[0] if t.type == "fence" and t.info else ""
            out.append({"kind": "code", "n": counts["code"], "lang": lang,
                        "text": t.content.rstrip("\n")})
        elif t.type == "table_open":
            flush()
            counts["table"] += 1
            start, end = t.map
            out.append({"kind": "table", "n": counts["table"],
                        "text": "\n".join(lines[start:end]).rstrip()})
            while tokens[i].type != "table_close":
                i += 1
        elif t.type in ("bullet_list_open", "ordered_list_open"):
            list_depth += 1
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            list_depth -= 1
        elif t.type == "list_item_close" and list_depth == 1:
            flush()
        elif t.type == "heading_open":
            heading = True
        elif t.type == "inline":
            text = _inline(t)
            if text and (heading or list_depth) and not _ENDS_SENTENCE.search(text):
                text += "."
            prose.append(text)
        elif t.type == "heading_close":
            heading = False
            flush()
        elif t.type == "paragraph_close" and list_depth == 0:
            flush()
        i += 1
    flush()
    return speechlang.tag(out)
