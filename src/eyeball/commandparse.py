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
# What readlink(2) on /proc/<pid>/fd/N appends once the file is unlinked:
# Claude deletes a call's .output file when the call ends.
_DELETED = " (deleted)"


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


def _output_match(fd1_target: str) -> re.Match[str] | None:
    return _OUTPUT_RE.match(fd1_target.removesuffix(_DELETED))


def is_unsupported_shape(cmdline: list[str], fd1_target: str) -> bool:
    """A Bash call this version cannot read: the snapshot shape, writing to
    a tasks/*.output file, and still not parsed.

    Both signs are needed. Claude runs other snapshot-sourcing shells (hook
    commands, for one) whose fd 1 is a pipe or a tty; flagging those would
    turn mirroring off for a session whose Bash calls parse fine.
    """
    return (looks_like_claude_bash(cmdline) and _output_match(fd1_target) is not None
            and parse_bash_call(cmdline, fd1_target) is None)


def parse_bash_call(cmdline: list[str], fd1_target: str) -> BashCall | None:
    if not looks_like_claude_bash(cmdline):
        return None
    m = _output_match(fd1_target)
    if m is None:
        return None
    script = cmdline[2]
    # Only the FIRST introducer: a later `&& eval '` can sit inside the
    # user's own command, and decoding from there would be a guess.
    pos = script.find(_EVAL_INTRO)
    if pos < 0:
        return None
    command = _quoted_word(script, pos + len(_EVAL_INTRO))
    if command is None:
        return None
    return BashCall(command, m["conv"], m["task"], Path(m["base"]))


_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_KEYWORDS = frozenset(
    "if then elif else fi while until do done for case esac in ! time".split()
)
# A redirection word: optional fd (or `&` for both), the operator, and the
# target when it is written attached (`>out`, `2>&1`). Heredocs (`<<`) never
# get here; the scanner consumes them.
_REDIRECT_RE = re.compile(r"^(?:\d+|&)?(?:<<<|<>|>>|>\||[<>]&?)(?P<target>.*)$", re.DOTALL)
# Headers whose words are names and lists, not commands: skipped to the end
# of their piece (the body after `do` is a piece of its own and counts).
_HEADERS = frozenset(("for", "select"))
_HEREDOC_RE = re.compile(r"<<(-?)[ \t]*(?:'([^']*)'|\"([^\"]*)\"|([^\s;|&<>()]+))")


def _unquote(word: str) -> str:
    out: list[str] = []
    quote = ""
    i = 0
    while i < len(word):
        ch = word[i]
        if quote == "'":
            if ch == "'":
                quote = ""
            else:
                out.append(ch)
        elif ch == "\\" and i + 1 < len(word):
            i += 1
            out.append(word[i])
        elif quote == '"':
            if ch == '"':
                quote = ""
            else:
                out.append(ch)
        elif ch in "'\"":
            quote = ch
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _skip_heredoc_bodies(command: str, i: int, pending: list[tuple[str, bool]]) -> int:
    """Return the index just past the bodies of the heredocs opened on the
    line that ended at i - 1. Body text is data, not commands."""
    for delim, strip_tabs in pending:
        while i < len(command):
            nl = command.find("\n", i)
            line = command[i : nl if nl >= 0 else len(command)]
            i = nl + 1 if nl >= 0 else len(command)
            if (line.lstrip("\t") if strip_tabs else line) == delim:
                break
    pending.clear()
    return i


def programs(command: str) -> list[str]:
    """Unique program names in a command, in order of appearance.

    Hand-written because `shlex` does not split on operators. Quotes and
    `$( ... )` / backtick substitutions are skipped as opaque: the
    programs inside a substitution are not what the user is running.
    Heredoc bodies and `#` comments are text, not commands, and are
    skipped; shell keywords and grouping punctuation are not programs.
    """
    pieces: list[list[str]] = [[]]
    word: list[str] = []
    quote = ""  # "'" or '"' while inside one
    depth = 0  # nesting of $( ) and backticks
    in_backtick = False
    pending: list[tuple[str, bool]] = []  # heredocs awaiting their body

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
        if ch == "\\" and command.startswith("\\\n", i):
            i += 2  # line continuation: the two lines are one
            continue
        if ch == "\\" and i + 1 < n:
            word.append(command[i : i + 2])
            i += 2
            continue
        if ch == "#" and not word:
            nl = command.find("\n", i)
            i = nl if nl >= 0 else n
            continue
        if command.startswith("<<<", i):
            # A here-string: one operator, or its second `<` reads as a heredoc.
            word.append("<<<")
            i += 3
            continue
        if ch == "<" and command.startswith("<<", i):
            hm = _HEREDOC_RE.match(command, i)
            if hm:
                delim = next(g for g in hm.groups()[1:] if g is not None)
                pending.append((delim, hm[1] == "-"))
                i = hm.end()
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
        elif ch == "\n":
            end_piece()
            if pending:
                i = _skip_heredoc_bodies(command, i + 1, pending)
                continue
        elif ch in ";|":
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
    # Inside `case ... esac` nothing is taken: patterns (`a)`, and `b|c)`
    # split at the `|`) look like programs and are not, and telling them
    # from the arms' commands is more parsing than a tick is worth.
    in_case = 0

    def track_case(words: list[str], depth: int) -> int:
        """Follow case/esac nesting through words already inside a case."""
        for k, raw in enumerate(words):
            command_position = k == 0 or words[k - 1].endswith(")")
            if raw == "case" and command_position:
                depth += 1
            elif raw == "esac" and command_position:
                depth -= 1
                if not depth:
                    break
        return depth

    for piece in pieces:
        if in_case:
            in_case = track_case(piece, in_case)
            continue
        skip_target = False
        for k, raw in enumerate(piece):
            if skip_target:
                skip_target = False
                continue
            redirect = _REDIRECT_RE.match(raw)
            if redirect:
                # `> out` has its target in the next word; `>out` has not.
                skip_target = not redirect["target"]
                continue
            if _ASSIGNMENT_RE.match(raw):
                continue
            bare = raw.lstrip("({").rstrip(")}")
            if bare == "case":
                in_case = track_case(piece[k + 1:], 1)
                break
            if bare in _HEADERS:
                break
            if not bare or bare in _KEYWORDS:
                continue
            name = _unquote(bare)
            if name and name not in found:
                found.append(name)
            break
    return found
