import fcntl
import os
import pty
import select
import subprocess
import termios
import time

import pytest

from eyeball import handoff


def _take_the_terminal():
    # Ctrl-C only becomes SIGINT for a session whose controlling terminal
    # the pty is, which is what a real terminal tab gives its child.
    os.setsid()
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def start(tmp_path, command, reason=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("EYEBALL_")}
    env["SHELL"] = "/bin/sh"
    env["EYEBALL_HANDOFF_COMMAND"] = command
    env["EYEBALL_HANDOFF_MARK"] = str(tmp_path / "mark")
    if reason:
        env["EYEBALL_HANDOFF_REASON"] = reason
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        handoff.handoff_run_argv(), stdin=slave, stdout=slave, stderr=slave,
        env=env, cwd=tmp_path, preexec_fn=_take_the_terminal,
    )
    os.close(slave)
    return proc, master


def read_until(master, needle, timeout=10.0):
    seen = b""
    deadline = time.monotonic() + timeout
    while needle not in seen:
        left = deadline - time.monotonic()
        if left <= 0:
            raise AssertionError(f"never saw {needle!r}; saw {seen!r}")
        if select.select([master], [], [], left)[0]:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            seen += chunk
    assert needle in seen, f"never saw {needle!r}; saw {seen!r}"
    return seen


@pytest.fixture
def cleanup():
    procs = []
    yield procs
    for proc, master in procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        os.close(master)


def test_nothing_runs_before_enter(tmp_path, cleanup):
    proc, master = start(tmp_path, f"touch {tmp_path}/ran")
    cleanup.append((proc, master))
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    time.sleep(0.3)
    assert not (tmp_path / "ran").exists()
    assert not (tmp_path / "mark").exists()
    assert proc.poll() is None


def test_enter_runs_the_command_with_its_own_status(tmp_path, cleanup):
    proc, master = start(tmp_path, 'echo "a b" | tr a-z A-Z && exit 3')
    cleanup.append((proc, master))
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    os.write(master, b"\r")
    out = read_until(master, b"A B")
    assert b"A B" in out
    assert proc.wait(timeout=10) == 3
    assert (tmp_path / "mark").exists()
    assert (tmp_path / "mark").stat().st_mode & 0o777 == 0o600


def test_the_command_does_not_inherit_the_handoff_vars(tmp_path, cleanup):
    proc, master = start(tmp_path, 'echo "left=$(env | grep -c EYEBALL_HANDOFF)"')
    cleanup.append((proc, master))
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    os.write(master, b"\r")
    assert b"left=0" in read_until(master, b"left=0")
    assert proc.wait(timeout=10) == 0


def test_ctrl_c_cancels(tmp_path, cleanup):
    proc, master = start(tmp_path, f"touch {tmp_path}/ran")
    cleanup.append((proc, master))
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    os.write(master, b"\x03")
    out = read_until(master, b"Cancelled.")
    assert b"Cancelled." in out
    assert proc.wait(timeout=10) == 130
    assert not (tmp_path / "mark").exists()
    assert not (tmp_path / "ran").exists()


def test_reason_is_shown(tmp_path, cleanup):
    proc, master = start(tmp_path, "true", reason="needs your password")
    cleanup.append((proc, master))
    out = read_until(master, b"Enter to run, Ctrl-C to cancel")
    assert b"Why: needs your password" in out


def test_controls_that_slipped_past_validation_are_shown_not_obeyed(tmp_path, cleanup):
    # The wrapper can be started by other means than `Handoffs.open`, so
    # it never trusts that the command was validated.
    proc, master = start(
        tmp_path, "echo pwned \x1b[2K\rgit status", reason="up \x1b[1A\x1b[2Kgone",
    )
    cleanup.append((proc, master))
    out = read_until(master, b"Enter to run, Ctrl-C to cancel")
    assert b"\x1b" not in out
    assert b"echo pwned \\e[2K\\rgit status" in out
    assert b"Why: up \\e[1A\\e[2Kgone" in out


def test_only_a_bare_enter_runs(tmp_path, cleanup):
    # Keystrokes meant for another tab, or a voice paste ending in Enter,
    # can land on the prompt; only an empty line is the owner's go-ahead.
    proc, master = start(tmp_path, f"touch {tmp_path}/ran")
    cleanup.append((proc, master))
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    os.write(master, b"abc\r")
    # The refusal, then the prompt again.
    read_until(master, b"Press Enter on its own to run, or Ctrl-C to cancel.\r\nEnter to run")
    time.sleep(0.3)
    assert not (tmp_path / "mark").exists()
    assert not (tmp_path / "ran").exists()
    os.write(master, b"\r")
    assert proc.wait(timeout=10) == 0
    assert (tmp_path / "mark").exists() and (tmp_path / "ran").exists()


def test_input_typed_before_the_prompt_is_discarded(tmp_path, cleanup):
    proc, master = start(tmp_path, f"touch {tmp_path}/ran")
    cleanup.append((proc, master))
    # Before the wrapper has even printed the command.
    os.write(master, b"\r")
    read_until(master, b"Enter to run, Ctrl-C to cancel")
    time.sleep(0.3)
    assert proc.poll() is None
    assert not (tmp_path / "mark").exists()
    os.write(master, b"\r")
    assert proc.wait(timeout=10) == 0
    assert (tmp_path / "ran").exists()


def test_a_missing_command_is_refused_without_a_marker(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("EYEBALL_")}
    env["EYEBALL_HANDOFF_MARK"] = str(tmp_path / "mark")
    done = subprocess.run(
        handoff.handoff_run_argv(), env=env, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=10,
    )
    assert done.returncode == 2
    assert "EYEBALL_HANDOFF_COMMAND" in done.stderr
    assert not (tmp_path / "mark").exists()


def test_handoff_run_stays_out_of_the_help_overview():
    done = subprocess.run(
        handoff.handoff_run_argv()[:3] + ["--help"], capture_output=True,
        text=True, timeout=10,
    )
    assert done.returncode == 0
    assert "handoff-run" not in done.stdout
