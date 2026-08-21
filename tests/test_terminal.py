import asyncio
import os
import re

import pytest

from eyeball import terminal


def run(coro):
    return asyncio.run(coro)


async def read_until(session, needle: bytes, timeout: float = 5.0) -> bytes:
    """Drain a fresh client until `needle` shows up, or fail loudly.

    A PTY hands back bytes when it feels like it, so nothing here may
    assume one write produces one read.
    """
    client = session.attach(80, 24)
    seen = bytearray()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while needle not in seen:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"never saw {needle!r}; saw {bytes(seen)!r}")
            seen += await asyncio.wait_for(client.queue.get(), remaining)
        return bytes(seen)
    finally:
        session.detach(client)


def test_shell_output_reaches_the_master(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo hello-from-pty"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert b"hello-from-pty" in await read_until(session, b"hello-from-pty")
        finally:
            await session.close()

    run(go())


def test_winsize_is_what_the_child_sees(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 0.2; stty size"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=100, rows=30,
        )
        try:
            session.set_winsize(120, 40)
            out = await read_until(session, b"40 120")
            assert re.search(rb"40 120", out)
        finally:
            await session.close()

    run(go())


def test_close_kills_the_child(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 60"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        pid = session.pid
        await session.close()
        with pytest.raises(OSError):
            # Reaped and gone: signalling the group must fail, not land on
            # whatever process inherits the pid next.
            os.killpg(pid, 0)

    run(go())


def test_child_runs_in_the_given_directory(tmp_path):
    work = tmp_path / "project"
    work.mkdir()

    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "pwd"],
            cwd=work, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert str(work).encode() in await read_until(session, b"project")
        finally:
            await session.close()

    run(go())


def test_close_escalates_to_sigkill_when_sighup_is_ignored(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "trap '' HUP; sleep 60"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        pid = session.pid
        # A short grace so the test does not wait out the real
        # KILL_GRACE_SECONDS: this shell ignores the SIGHUP close() sends
        # first, so nothing but the SIGKILL escalation ends it.
        await session.close(grace=0.2)
        with pytest.raises(OSError):
            os.killpg(pid, 0)

    run(go())


def test_write_and_resize_after_natural_exit_do_not_raise(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "exit 0"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            # Wait for the EOF path (`_on_readable` -> `_finish`) to run,
            # so `master_fd` is already -1 by the time write/resize below
            # get called — the case a websocket pump hits routinely, not
            # a rare one.
            await asyncio.wait_for(session.exited.wait(), 5.0)
            session.write(b"x")
            session.set_winsize(80, 24)
        finally:
            await session.close()

    run(go())


def test_attach_replays_recent_output(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo marker-line; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            await read_until(session, b"marker-line")
            # A second viewer arriving late must still see what happened.
            latecomer = session.attach(80, 24)
            replayed = await asyncio.wait_for(latecomer.queue.get(), 5)
            session.detach(latecomer)
            assert b"marker-line" in replayed
        finally:
            await session.close()

    run(go())


def test_replay_buffer_is_bounded(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123",
            ["/bin/sh", "-c", "i=0; while [ $i -lt 4000 ]; do "
             "echo AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA; "
             "i=$((i+1)); done; echo done-filling; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            await read_until(session, b"done-filling", timeout=20)
            assert len(session.replay()) <= terminal.BUFFER_BYTES
        finally:
            await session.close()

    run(go())


def test_a_client_that_never_drains_is_evicted(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123",
            ["/bin/sh", "-c", "i=0; while [ $i -lt 2000 ]; do "
             "echo spam-line; i=$((i+1)); done; echo done-spamming; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        stalled = session.attach(80, 24)
        try:
            await read_until(session, b"done-spamming", timeout=20)
            assert stalled.alive is False
        finally:
            await session.close()

    run(go())
