"""Parsing of the Bash commands Claude Code runs, as seen from /proc.

The commands companion never talks to Claude Code; it only sees the child
processes Claude spawns. Those have a fixed, undocumented shape, so this
module is deliberately strict: anything that does not match is reported as
"not parsed" instead of guessed at, and the caller can tell an unsupported
shape (`looks_like_claude_bash`) from an unrelated `bash -c`.

The shape: `bash -c '<snapshot preamble> && eval <quoted command> && pwd -P
>| <cwd file>'`. The command is one POSIX single-quoted word in which every
literal `'` is written `'"'"'`. The preamble has single-quoted words of its
own (`\\builtin unalias -- 'unsetenv'`), so the eval word is located by its
`&& eval '` introducer and its ` && pwd -P` tail, never by "the first quote".

Parsing is pure string work: no /proc, no subprocesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_SNAPSHOT_MARK = "/.claude/shell-snapshots/"
_EVAL_INTRO = "&& eval '"
_TAIL = " && pwd -P"
_ESCAPED_QUOTE = "'\"'\"'"
# The conversation id and task id live only in the path of the stdout file
# Claude redirects the command to; any other fd 1 target is not a Bash call.
_OUTPUT_RE = re.compile(
    r"^(?P<base>.*/(?P<conv>[0-9a-f-]{36})/tasks/(?P<task>[A-Za-z0-9]+)\.output)$"
)


@dataclass(frozen=True)
class BashCall:
    command: str
    conversation_id: str
    task_id: str
    output_path: Path


def looks_like_claude_bash(cmdline: list[str]) -> bool:
    """True for `bash -c` whose script sources a Claude shell snapshot."""
    return (
        len(cmdline) >= 3
        and cmdline[1] == "-c"
        and _SNAPSHOT_MARK in cmdline[2]
        and "source" in cmdline[2]
    )


def _quoted_word(script: str, start: int) -> str | None:
    """Decode the single-quoted word whose opening quote is at start - 1.

    Returns None unless the word is closed and followed by the pwd tail.
    """
    out: list[str] = []
    i = start
    while True:
        j = script.find("'", i)
        if j < 0:
            return None
        out.append(script[i:j])
        if script.startswith(_ESCAPED_QUOTE, j):
            # close, "'" , reopen: a literal quote inside the word
            out.append("'")
            i = j + len(_ESCAPED_QUOTE)
            continue
        if script.startswith(_TAIL, j + 1):
            return "".join(out)
        return None


def parse_bash_call(cmdline: list[str], fd1_target: str) -> BashCall | None:
    if not looks_like_claude_bash(cmdline):
        return None
    m = _OUTPUT_RE.match(fd1_target)
    if m is None:
        return None
    script = cmdline[2]
    pos = script.find(_EVAL_INTRO)
    while pos >= 0:
        command = _quoted_word(script, pos + len(_EVAL_INTRO))
        if command is not None:
            return BashCall(command, m["conv"], m["task"], Path(m["base"]))
        pos = script.find(_EVAL_INTRO, pos + 1)
    return None


_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def programs(command: str) -> list[str]:
    """Unique program names in a command, in order of appearance.

    Hand-written because `shlex` does not split on operators. Quotes and
    `$( ... )` / backtick substitutions are skipped as opaque: the
    programs inside a substitution are not what the user is running.
    """
    pieces: list[list[str]] = [[]]
    word: list[str] = []
    quote = ""  # "'" or '"' while inside one
    depth = 0  # nesting of $( ) and backticks
    in_backtick = False

    def end_word() -> None:
        if word:
            pieces[-1].append("".join(word))
            word.clear()

    def end_piece() -> None:
        end_word()
        if pieces[-1]:
            pieces.append([])

    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if quote:
            word.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                word.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
            i += 1
            continue
        if in_backtick:
            if ch == "`":
                in_backtick = False
            word.append(ch)
            i += 1
            continue
        if depth:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            word.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            word.append(command[i : i + 2])
            i += 2
            continue
        if ch in "'\"":
            quote = ch
            word.append(ch)
        elif ch == "`":
            in_backtick = True
            word.append(ch)
        elif ch == "$" and command.startswith("$(", i):
            depth = 1
            word.append("$(")
            i += 2
            continue
        elif ch in " \t":
            end_word()
        elif ch in "\n;|":
            end_piece()
        elif ch == "&":
            # `2>&1` and `&>file` are redirections, not command separators
            if (i > 0 and command[i - 1] in "<>") or command.startswith("&>", i):
                word.append(ch)
            else:
                end_piece()
        else:
            word.append(ch)
        i += 1
    end_word()

    found: list[str] = []
    for piece in pieces:
        for w in piece:
            if _ASSIGNMENT_RE.match(w):
                continue
            if w not in found:
                found.append(w)
            break
    return found
