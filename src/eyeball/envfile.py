from __future__ import annotations

import re
from dataclasses import dataclass, replace

# The same shape a shell would accept: a key is written into a line of a
# file, so anything outside this could inject a line of its own. `_check`
# below is the only place this is enforced — api.py validates no key of
# its own, it calls set_value/remove and turns the ValueError `_check`
# raises into a 400.
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")

_ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")

_MULTILINE_REASON = "value spans multiple lines"
_DUPLICATE_REASON = "a later assignment for this key overrides it"


@dataclass(frozen=True)
class Entry:
    """One assignment, and whether we are willing to rewrite it.

    `editable` is False for a value we can read but cannot safely change:
    a quoted value that runs past the end of its line, or an earlier
    occurrence of a key a later line reassigns (see
    `_mark_shadowed_duplicates` — the last one is what a loader actually
    leaves in the environment). Reporting it beats hiding it: the human
    sees the key exists, and sees why the controls are missing, instead of
    wondering where it went.
    """

    key: str
    value: str
    line: int
    quote: str
    export: bool
    editable: bool
    reason: str
    # The trailing remainder of the line, verbatim (including the whitespace
    # separating it from the value), right-stripped. An edit rewrites the
    # key and value but has no opinion on this, so it must be carried along
    # rather than silently dropped.
    comment: str = ""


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
        value, quote, closed, comment = _read_value(raw)
        export = lines[index].lstrip().startswith("export ")
        if closed:
            entries.append(
                Entry(
                    key,
                    value,
                    index,
                    quote,
                    export,
                    editable=True,
                    reason="",
                    comment=comment,
                )
            )
            index += 1
            continue
        entries.append(
            Entry(key, raw.strip(), index, quote, export, False, _MULTILINE_REASON)
        )
        # Skip the rest of the block so its contents are never mistaken for
        # assignments of their own — a PEM body can contain almost anything.
        index = _end_of_block(lines, index, quote)
    return _mark_shadowed_duplicates(entries)


def _mark_shadowed_duplicates(entries: list[Entry]) -> list[Entry]:
    """An earlier occurrence of a key that a later one overrides.

    A `.env` may legitimately assign the same key twice, and `set_value`
    and `remove` deliberately target the *last* occurrence — that is the
    value a loader leaves in the environment (see `_target`). But nothing
    told a reader of `parse`'s output which row was live, so a consumer
    could render two identical-looking rows and let an edit to the first
    silently rewrite the second instead. Marking every earlier occurrence
    not editable, the same way a multi-line value already is, makes the
    honest answer the default rather than something only this module's
    author knew.
    """
    last_index: dict[str, int] = {}
    for position, entry in enumerate(entries):
        last_index[entry.key] = position
    return [
        replace(entry, editable=False, reason=_DUPLICATE_REASON)
        if entry.editable and last_index[entry.key] != position
        else entry
        for position, entry in enumerate(entries)
    ]


def _read_value(raw: str) -> tuple[str, str, bool, str]:
    """The value, its quote style, whether the quote closed on this line, and
    the verbatim remainder of the line past the value (usually a comment).

    The remainder is returned rather than discarded so the caller can put it
    back after rewriting the value — losing someone's annotation the first
    time they edit a setting is exactly the fidelity failure this module
    exists to prevent.
    """
    lead = len(raw) - len(raw.lstrip())
    stripped = raw.strip()
    if stripped[:1] in ('"', "'"):
        quote = stripped[0]
        body = stripped[1:]
        closing = _closing_index(body, quote)
        if closing is None:
            return stripped, quote, False, ""
        remainder = raw[lead + closing + 2 :].rstrip()
        return _unescape(body[:closing], quote), quote, True, remainder
    # Unquoted: an inline comment starts at a hash that follows whitespace,
    # so a value may still contain one (a colour, a fragment) unspaced.
    match = re.search(r"\s#", stripped)
    if match is None:
        return stripped, "", True, ""
    value = stripped[: match.start()].strip()
    remainder = raw[lead + match.start() :].rstrip()
    return value, "", True, remainder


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
    # `value.splitlines() != [value]` rather than `"\n" in value`: every line
    # operation in this module goes through `splitlines()`, which splits on
    # the full Unicode line-boundary set (\n, \r, \v, \f, \x1c-\x1e, \x85,
    #  ,  ) — not just \n. `path.read_text()`'s universal-newline
    # handling also turns a lone \r into \n on the way back in, so a value
    # smuggled past a narrower guard here becomes a real second line the
    # next time anything in this module rewrites the file. The empty string
    # is the one case where the two disagree — `"".splitlines()` is `[]`,
    # not `[""]` — so it is special-cased rather than rejected.
    if value and value.splitlines() != [value]:
        raise ValueError(
            "a value cannot contain a line separator: a multi-line value is "
            "exactly what this editor refuses to write"
        )


def _target(text: str, key: str) -> Entry | None:
    """The occurrence that matters.

    The last one, because that is the value a loader leaves in the
    environment — editing an earlier duplicate would change a line the
    process never reads.
    """
    found = [entry for entry in parse(text) if entry.key == key]
    return found[-1] if found else None


def _line_parts(text: str) -> tuple[list[str], list[str]]:
    """Line content and terminators, index-aligned.

    `splitlines()` is what the parser already expects — content with
    whatever ended each line stripped off. `splitlines(keepends=True)`
    carries the same lines with the terminator still attached, so zipping
    the two apart recovers each line's own terminator rather than
    assuming `\n` everywhere: a CRLF file must get its `\r\n` back
    unchanged on every line the edit did not touch, and a file whose last
    line has no terminator at all must not gain one just by being read.
    """
    content = text.splitlines()
    with_ends = text.splitlines(keepends=True)
    terminators = [full[len(part):] for part, full in zip(content, with_ends)]
    return content, terminators


def _prevailing_terminator(terminators: list[str]) -> str:
    """What a newly appended line should end with.

    The terminator of the last line that had one, scanning backwards —
    that is the file's own convention, and the one most likely to still
    apply. `\n` is the fallback for a file with no terminator anywhere
    yet (empty, or a single line with none), which is the ordinary case
    an editor without an opinion on CRLF should default to.
    """
    for terminator in reversed(terminators):
        if terminator:
            return terminator
    return "\n"


def set_value(text: str, key: str, value: str) -> str:
    """Rewrite one line, or append one. Everything else is returned as it was."""
    _check(key, value)
    entry = _target(text, key)
    if entry is not None and not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")

    lines, terminators = _line_parts(text)
    if entry is None:
        terminator = _prevailing_terminator(terminators)
        if terminators and not terminators[-1]:
            # The old last line had no terminator; the file now has a line
            # after it, so it needs one rather than being glued to the new
            # line.
            terminators[-1] = terminator
        lines.append(f"{key}={_render(value, '')}")
        terminators.append(terminator)
    else:
        prefix = "export " if entry.export else ""
        indent = lines[entry.line][: len(lines[entry.line]) - len(lines[entry.line].lstrip())]
        lines[entry.line] = (
            f"{indent}{prefix}{key}={_render(value, entry.quote)}{entry.comment}"
        )
    return "".join(line + terminator for line, terminator in zip(lines, terminators))


def remove(text: str, key: str) -> str:
    """Drop one line. A key that is not there is the caller's mistake."""
    _check(key)
    entry = _target(text, key)
    if entry is None:
        raise KeyError(key)
    if not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")
    lines, terminators = _line_parts(text)
    del lines[entry.line]
    del terminators[entry.line]
    return "".join(line + terminator for line, terminator in zip(lines, terminators))
