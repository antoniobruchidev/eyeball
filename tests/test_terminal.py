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
