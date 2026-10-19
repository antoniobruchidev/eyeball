from __future__ import annotations

from pathlib import Path

import pytest

from eyeball.commandparse import (
    is_unsupported_shape,
    looks_like_claude_bash,
    parse_bash_call,
    programs,
)

REAL = ["/bin/bash", "-c",
    "source /home/u/.claude/shell-snapshots/snapshot-bash-1-x.sh 2>/dev/null || true && "
    "shopt -u extglob 2>/dev/null || true && eval 'git log | grep '\"'\"'a|b'\"'\"'' "
    "&& pwd -P >| /tmp/claude-a13a-cwd"]
OUT = "/tmp/claude-1000/-media-dev-x/d3fd71c6-c4ff-4a3f-a1db-0ceb56ff1a27/tasks/bxqwaypk1.output"

# The preamble Claude Code really emits: it carries single-quoted words of its
# own BEFORE the eval, so "first quote" parsing would pick the wrong word.
REAL_PREAMBLE = (
    "source /home/carpez/.claude/shell-snapshots/snapshot-bash-1792401931672-b0crt4.sh "
    "2>/dev/null || true && shopt -u extglob 2>/dev/null || true && "
    "{ \\builtin unalias -- 'unsetenv'; \\builtin unset -f -- 'unsetenv'; } "
    ">/dev/null 2>&1 || true && "
)


def test_parses_the_real_shape():
    call = parse_bash_call(REAL, OUT)
    assert call.command == "git log | grep 'a|b'"
    assert call.conversation_id == "d3fd71c6-c4ff-4a3f-a1db-0ceb56ff1a27"
    assert call.task_id == "bxqwaypk1"
    assert call.output_path == Path(OUT)


def test_parses_the_real_preamble_with_quoted_words_before_eval():
    argv = ["/bin/bash", "-c", REAL_PREAMBLE + "eval 'echo '\"'\"'hi'\"'\"'' && pwd -P >| /tmp/claude-a13a-cwd"]
    assert parse_bash_call(argv, OUT).command == "echo 'hi'"


def test_multiline_and_heredoc_survive():  # Review Focus 1
    cmd = "cat <<'EOF'\nit's here\nEOF"
    quoted = "'" + cmd.replace("'", "'\"'\"'") + "'"
    argv = ["/bin/bash", "-c", REAL[2].split("eval ")[0] + "eval " + quoted + " && pwd -P >| /tmp/x"]
    assert parse_bash_call(argv, OUT).command == cmd


def test_not_a_tasks_output_file_is_none():
    assert parse_bash_call(REAL, "/dev/pts/9") is None


def test_unknown_shape_is_flagged_not_parsed():
    odd = ["/bin/bash", "-c", "source /h/.claude/shell-snapshots/s.sh && run 'x'"]
    assert parse_bash_call(odd, OUT) is None and looks_like_claude_bash(odd)


def test_malformed_first_eval_is_not_retried_from_inside_the_command():
    # The first eval word lacks the pwd tail; the later `&& eval 'b' && pwd -P`
    # is user text. Decoding from it would be a guess.
    script = REAL_PREAMBLE + "eval 'a' junk && eval 'b' && pwd -P >| /tmp/c"
    assert parse_bash_call(["/bin/bash", "-c", script], OUT) is None


def test_plain_bash_is_not_claude_bash():
    assert not looks_like_claude_bash(["/bin/bash", "-c", "echo hi"])
    assert not looks_like_claude_bash(["/bin/bash"])
    assert parse_bash_call(["/bin/bash", "-c", "echo hi"], OUT) is None


@pytest.mark.parametrize("cmd,expected", [
    ("git status", ["git"]),
    ("cd web && npm test", ["cd", "npm"]),
    ("git log | grep fix | head", ["git", "grep", "head"]),
    ("CI=1 npm test", ["npm"]),
    ("grep \"a|b\" f", ["grep"]),
    ("echo $(git rev-parse HEAD) ; ls", ["echo", "ls"]),
    ("a || b & c", ["a", "b", "c"]),
    ("x\ny", ["x", "y"]),
    ("git add . && git commit", ["git"]),
    ("cat <<EOF\nrm -rf x\nEOF", ["cat"]),
    ("cat <<-EOF\n\trm x\n\tEOF\nls", ["cat", "ls"]),
    ("cat <<'EOF'\nrm x\nEOF", ["cat"]),
    ('cat <<"EOF"\nrm x\nEOF', ["cat"]),
    ("echo hi # a|b", ["echo"]),
    ("# only a comment\nls", ["ls"]),
    ("echo a#b", ["echo"]),
    ("(cd x && ls)", ["cd", "ls"]),
    ("{ ls; }", ["ls"]),
    ('"git" st', ["git"]),
    ("\\ls", ["ls"]),
    ("ls && \\\nnpm t", ["ls", "npm"]),
    ("if true; then ls; fi", ["true", "ls"]),
    ("! grep x f", ["grep"]),
    ("time make", ["make"]),
    ("make 2>&1 | tee log", ["make", "tee"]),
    ("make &> log", ["make"]),
    ("echo `git rev-parse HEAD`; ls", ["echo", "ls"]),
    # Loop headers name variables and words, not programs; the body counts.
    ('for f in *.py; do wc -l "$f"; done', ["wc"]),
    ("for f in a b\ndo\n  wc $f\ndone", ["wc"]),
    ("select x in a b; do echo $x; done", ["echo"]),
    ("while read l; do echo $l; done < f", ["read", "echo"]),
    # Patterns are not programs; a case is skipped whole.
    ("case $x in a) foo;; b|c) bar;; esac", []),
    ("case $x in\n  a) foo ;;\nesac\nls", ["ls"]),
    ("case $x in a) case $y in b) z;; esac;; esac; ls", ["ls"]),
    # Redirections and their targets are not programs, wherever they sit.
    ("< in sort", ["sort"]),
    (">out echo hi", ["echo"]),
    ("2> err make", ["make"]),
    ("2>&1 make", ["make"]),
    (">> log echo x", ["echo"]),
    ("&> log make", ["make"]),
    ("<<< x cat", ["cat"]),
    ("<> f cat", ["cat"]),
    ("{ ls; } > out", ["ls"]),
])
def test_programs(cmd, expected):
    assert programs(cmd) == expected


DELETED_OUT = OUT + " (deleted)"


def test_a_deleted_output_file_still_parses():
    # Claude removes the .output file when the call ends; /proc then shows
    # the link target with " (deleted)" on the end.
    call = parse_bash_call(REAL, DELETED_OUT)
    assert call is not None and call.task_id == "bxqwaypk1"
    assert call.output_path == Path(OUT)


def test_unsupported_needs_both_the_snapshot_shape_and_a_tasks_output():
    odd = ["/bin/bash", "-c", "source /h/.claude/shell-snapshots/s.sh && run 'x'"]
    assert is_unsupported_shape(odd, OUT)
    assert is_unsupported_shape(odd, DELETED_OUT)
    # Snapshot-shaped but writing elsewhere: a hook or other tool, not a Bash call.
    assert not is_unsupported_shape(odd, "/dev/pts/9")
    assert not is_unsupported_shape(odd, "pipe:[1234]")
    # A parseable call is supported; a plain bash is not Claude's at all.
    assert not is_unsupported_shape(REAL, OUT)
    assert not is_unsupported_shape(["/bin/bash", "-c", "echo hi"], OUT)
