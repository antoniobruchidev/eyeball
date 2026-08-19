from __future__ import annotations

import re
from dataclasses import dataclass

# The same shape a shell would accept, and the same one the API validates
# against: a key is written into a line of a file, so anything outside this
# could inject a line of its own.
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")

_MULTILINE_REASON = "value spans multiple lines"


@dataclass(frozen=True)
class Entry:
    """One assignment, and whether we are willing to rewrite it.

    `editable` is False for a value we can read but cannot safely change —
    today only a quoted value that runs past the end of its line. Reporting
    it beats hiding it: the human sees the key exists, and sees why the
    controls are missing, instead of wondering where it went.
    """

    key: str
    value: str
    line: int
    quote: str
    export: bool
    editable: bool
    reason: str


def parse(text: str) -> list[Entry]:
    """Every assignment in the file, in the order it appears.

    Line-based on purpose. The writer rewrites a single line, so the parser
    must agree with it about what a line is — anything cleverer would let
    the two disagree about a file they both touch.
    """
    entries: list[Entry] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = _ASSIGN.match(lines[index])
        if match is None:
            index += 1
            continue
        key, raw = match.group(1), match.group(2)
        value, quote, closed = _read_value(raw)
        export = lines[index].lstrip().startswith("export ")
        if closed:
            entries.append(
                Entry(key, value, index, quote, export, editable=True, reason="")
            )
            index += 1
            continue
        entries.append(
            Entry(key, raw.strip(), index, quote, export, False, _MULTILINE_REASON)
        )
        # Skip the rest of the block so its contents are never mistaken for
        # assignments of their own — a PEM body can contain almost anything.
        index = _end_of_block(lines, index, quote)
    return entries


def _read_value(raw: str) -> tuple[str, str, bool]:
    """The value, its quote style, and whether the quote closed on this line."""
    stripped = raw.strip()
    if stripped[:1] in ('"', "'"):
        quote = stripped[0]
        body = stripped[1:]
        closing = _closing_index(body, quote)
        if closing is None:
            return stripped, quote, False
        return _unescape(body[:closing], quote), quote, True
    # Unquoted: an inline comment starts at a hash that follows whitespace,
    # so a value may still contain one (a colour, a fragment) unspaced.
    without_comment = re.split(r"\s#", stripped, maxsplit=1)[0]
    return without_comment.strip(), "", True


def _closing_index(body: str, quote: str) -> int | None:
    escaped = False
    for position, char in enumerate(body):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char == quote:
            return position
    return None


def _unescape(body: str, quote: str) -> str:
    if quote != '"':
        return body
    return body.replace('\\"', '"').replace("\\\\", "\\")


def _end_of_block(lines: list[str], start: int, quote: str) -> int:
    for index in range(start + 1, len(lines)):
        if _closing_index(lines[index], quote) is not None:
            return index + 1
    return len(lines)


def _needs_quotes(value: str) -> bool:
    return any(char in value for char in ' \t#"\'')


def _render(value: str, quote: str) -> str:
    if quote == "'" and "'" not in value and "\\" not in value:
        return f"'{value}'"
    if quote or _needs_quotes(value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _check(key: str, value: str | None = None) -> None:
    if not KEY_RE.match(key):
        raise ValueError(
            f"{key!r} is not a usable key: letters, digits and underscores, "
            f"not starting with a digit"
        )
    if value is not None and "\n" in value:
        raise ValueError(
            "a value cannot contain a newline: a multi-line value is exactly "
            "what this editor refuses to write"
        )


def _target(text: str, key: str) -> Entry | None:
    """The occurrence that matters.

    The last one, because that is the value a loader leaves in the
    environment — editing an earlier duplicate would change a line the
    process never reads.
    """
    found = [entry for entry in parse(text) if entry.key == key]
    return found[-1] if found else None


def set_value(text: str, key: str, value: str) -> str:
    """Rewrite one line, or append one. Everything else is returned as it was."""
    _check(key, value)
    entry = _target(text, key)
    if entry is not None and not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")

    lines = text.splitlines()
    if entry is None:
        lines.append(f"{key}={_render(value, '')}")
    else:
        prefix = "export " if entry.export else ""
        indent = lines[entry.line][: len(lines[entry.line]) - len(lines[entry.line].lstrip())]
        lines[entry.line] = f"{indent}{prefix}{key}={_render(value, entry.quote)}"
    return "\n".join(lines) + "\n"


def remove(text: str, key: str) -> str:
    """Drop one line. A key that is not there is the caller's mistake."""
    _check(key)
    entry = _target(text, key)
    if entry is None:
        raise KeyError(key)
    if not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")
    lines = text.splitlines()
    del lines[entry.line]
    return "\n".join(lines) + "\n" if lines else ""
