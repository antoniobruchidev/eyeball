"""Reads the header of a skill, a command or an agent, as far as the trust question needs it.

Claude Code takes for the header what is between a first line --- and the next ---, wherever that stands. It reads that as
YAML and, if there is an error in it, once more with quotes around each value of a top line that has special characters.
Readers of YAML differ, and a line can be text the first time and a setting the second. So only a small plain form is read
here, line by line, in which all of them find the same settings:

    key: value          the value plain, in quotes that end on the same line, or [a list, on one line]
    key: |              or > with + or -, but no number; all its lines indented
    key:                below it "- item" lines, or indented "key: value" and "- key: value" lines
    # a remark

A line at the left edge is always a key of its own, so nothing can hide it. Keys that allow or start nothing may have any
plain value, since nothing in it can become another key. All else is no longer guessed at: the header is unreadable.
"""

import re

import yaml

# Those that count for the question.
KEYS = frozenset({"name", "allowed-tools", "permissionMode", "initialPrompt", "mcpServers", "hooks"})
_LISTS = ("allowed-tools", "mcpServers", "hooks")  # for the others even an empty one, once in quotes, is a value
NO_HEADER: dict = {}  # there is no header: the same object each time

# JavaScript passes over more kinds of white space than Python.
_BEGINS_LIKE_ONE = re.compile(r"[\s\ufeff]*---")
_WHOLE = re.compile(r"---[ \t]*\n(.*?)---[ \t]*(?:\n|\Z)", re.DOTALL)
_ODD_CHARACTERS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]")  # some end a line for some readers

_KEY = re.compile(r"([A-Za-z_][\w.-]*):(?: +(.*))?", re.ASCII)
_IN_QUOTES = r'''"(?:[^"\\]|\\["\\])*"|'(?:[^']|'')*\''''
_QUOTED = re.compile(_IN_QUOTES)
_QUOTED_ANYHOW = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^']|'')*\'''')
_BLOCK = re.compile(r"[|>][+-]?")
# A plain value may not begin with a sign that means something in YAML, nor hold a remark.
_PLAIN = r"(?!-(?:\s|$))[^\s?:,\[\]{}#&*!|>'\"%@`](?:(?!\s#).)*"
_TOP_PLAIN = re.compile(_PLAIN)
_ITEM = rf"""(?:{_IN_QUOTES}|(?!-(?:\s|$))[^\s?:,\[\]{{}}#&*!|>'"%@`](?:(?!:[\s,\]]|:$|\s#)[^,\[\]{{}}'"])*+)"""
_LIST = re.compile(rf"\[ *+(?:{_ITEM}(?: *+, *+{_ITEM})*+ *+)?\]")
_VALUE = rf"(?:{_IN_QUOTES}|(?!.*(?::\s|:$|\s#)){_PLAIN}|{_LIST.pattern})"
# *+ and ++ give nothing back once taken: else a line made for it would keep the server busy for minutes.
_BELOW = re.compile(rf" *+(?:- ++)*+(?:[\w./@-]++:(?: ++{_VALUE})?|(?<=- ){_VALUE}) *", re.ASCII)
_TAB_BEFORE = re.compile(r" *\t")  # with it Bun takes a line below a key for a key of its own
_REMARK = re.compile(r" *#.*")


class _Odd(Exception):
    """Not in the plain form."""


class _Loader(yaml.BaseLoader):
    """All values as text. A key that is there twice is an error."""

    def construct_mapping(self, node, deep=False):
        found = super().construct_mapping(node, deep=deep)
        if len(found) != len(node.value):
            raise _Odd
        return found


def read_header(text: str) -> dict | None:
    """The settings of `KEYS` in the header of a file that begins with `text`, `NO_HEADER` if there is no header, None if it
    cannot be read. The file's line ends are plain ones."""
    if not _BEGINS_LIKE_ONE.match(text):  # then Claude Code takes all of it for text
        return NO_HEADER
    whole = _WHOLE.match(text)
    header = whole[1] if whole else ""
    if not whole or "---" in header or header and not header.endswith("\n") or _ODD_CHARACTERS.search(header):
        return None
    try:
        return _settings(header.split("\n")[:-1])
    except (_Odd, yaml.YAMLError, ValueError, RecursionError):
        return None


def _settings(lines: list[str]) -> dict:
    if any(map(_TAB_BEFORE.match, lines)):
        raise _Odd
    found = {}
    at = 0
    while at < len(lines):
        line = lines[at].rstrip(" ")
        at += 1
        if not line or line.startswith("#"):
            continue
        top = _KEY.fullmatch(line)
        if not top:
            raise _Odd
        key, value = top[1], top[2] or ""
        end = at
        while end < len(lines) and (lines[end][:1] in ("", " ", "\t") or not value and _is_below(lines[end])):
            end += 1
        below, at = lines[at:end], end
        if key not in KEYS:
            _check_other(value, below)
        elif key in found:
            raise _Odd
        else:
            found[key] = _setting(key, value, below)
    return found


def _is_below(line: str) -> bool:
    """A list may stand at the left edge, under its key."""
    return line.startswith(("- ", "#")) or line == "-"


def _check_other(value: str, below: list[str]) -> None:
    """The value of a key that does not count: only what comes after it must not be in doubt."""
    if value[:1] in ("'", '"') and not _QUOTED_ANYHOW.fullmatch(value):
        raise _Odd
    below = [line for line in below if line.strip(" ")]
    if not below or not value or _BLOCK.fullmatch(value):
        return
    if not _TOP_PLAIN.fullmatch(value) or any(re.search(r":(\s|$)|\s#", line) for line in (value, *below)):
        raise _Odd


def _setting(key: str, value: str, below: list[str]) -> object:
    if _BLOCK.fullmatch(value):
        texts = [line.strip(" ") for line in below if line.strip(" ")]
        if all(text.startswith("#") for text in texts):  # with no text but remarks the sign itself can be the value
            raise _Odd
        return " ".join(texts)
    if not value:
        for line in below:
            if line.strip(" ") and not _REMARK.fullmatch(line) and not _BELOW.fullmatch(line):
                raise _Odd
        return yaml.load("\n".join([f"{key}:", *below]), _Loader)[key]  # noqa: S506 - it makes only text, lists and dicts
    if any(line.strip(" ") and not _REMARK.fullmatch(line) for line in below):
        raise _Odd
    if _QUOTED.fullmatch(value) or key in _LISTS and _LIST.fullmatch(value):
        return yaml.load(value, _Loader)  # noqa: S506 - as above
    if not _TOP_PLAIN.fullmatch(value):
        raise _Odd
    return value  # as it stands, also where it is an error for YAML: with quotes around it Claude Code reads the same
