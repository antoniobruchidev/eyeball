"""Interactive PTY sessions for the dashboard's terminal drawer.

The sibling of `supervisor.py`, and deliberately shaped like it: this
module owns processes, so it says out loud what it kills, when, and what
it leaves behind. The differences from supervisor are all consequences of
one fact — a terminal needs a *controlling* terminal, not a pipe:

- the child is spawned through `os.login_tty`, so it becomes a session
  leader whose controlling tty is the pty slave. Without that step there
  is no job control and Ctrl-C reaches nobody;
- because it is a session leader in its own process group, it does NOT
  die when eyeball exits. Every path out of here has to kill it on
  purpose. See `Registry.close_all`.
"""

from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios
from pathlib import Path

from .supervisor import KILL_GRACE_SECONDS

READ_CHUNK = 65536

# Big enough that a slow phone on a tailnet can fall a screenful or two
# behind without being dropped, small enough that a runaway `yes` cannot
# grow one client's queue without bound.
CLIENT_QUEUE_FRAMES = 256


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    """Set the window size on the pty *master*.

    The kernel applies it to both ends and sends SIGWINCH to the slave's
    foreground process group, which is what makes a TUI redraw.
    """
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Client:
    """One attached viewer's queue, plus the size that viewer can render."""

    def __init__(self, cols: int, rows: int):
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(CLIENT_QUEUE_FRAMES)
        self.cols = cols
        self.rows = rows
        # Cleared when this client stops draining. The websocket loop
        # notices after it finishes draining what is already queued, and
        # closes itself; nothing needs to push a sentinel through a queue
        # that is by definition full.
        self.alive = True


class Session:
    def __init__(self, session_id: str, proc: subprocess.Popen, master_fd: int):
        self.id = session_id
        self.proc = proc
        self.master_fd = master_fd
        self.exit_status: int | None = None
        self.exited = asyncio.Event()
        self._clients: set[Client] = set()
        self._closing = False
        loop = asyncio.get_running_loop()
        loop.add_reader(master_fd, self._on_readable)

    @property
    def pid(self) -> int:
        return self.proc.pid

    def _on_readable(self) -> None:
        try:
            chunk = os.read(self.master_fd, READ_CHUNK)
        except OSError:
            # EIO on Linux once the last slave fd is gone: the child has
            # exited or closed its tty. Either way there is nothing more
            # to read.
            chunk = b""
        if not chunk:
            self._detach_reader()
            asyncio.get_running_loop().create_task(self._finish())
            return
        self._fan_out(chunk)

    def _fan_out(self, chunk: bytes) -> None:
        for client in list(self._clients):
            try:
                client.queue.put_nowait(chunk)
            except asyncio.QueueFull:
                # One stalled viewer must not stall the pty for the
                # others, and must not let its queue grow forever.
                client.alive = False
                self._clients.discard(client)

    def attach(self, cols: int, rows: int) -> Client:
        client = Client(cols, rows)
        self._clients.add(client)
        return client

    def detach(self, client: Client) -> None:
        self._clients.discard(client)

    def write(self, data: bytes) -> None:
        if self._closing:
            return
        os.write(self.master_fd, data)

    def set_winsize(self, cols: int, rows: int) -> None:
        # Never below 2 rows: the drawer's collapsed state is a visual
        # clip, and a 1-row pty would destroy the layout it is peeking at.
        _set_winsize(self.master_fd, max(cols, 2), max(rows, 2))

    def _detach_reader(self) -> None:
        if self.master_fd < 0:
            return
        asyncio.get_running_loop().remove_reader(self.master_fd)
        os.close(self.master_fd)
        self.master_fd = -1

    async def _finish(self) -> int | None:
        if self.exited.is_set():
            return self.exit_status
        status = self.proc.poll()
        if status is None:
            # EIO all but guarantees the child is on its way out, but a
            # process that merely closed its tty and kept running would
            # block the event loop here, so the wait goes to a thread.
            status = await asyncio.to_thread(self.proc.wait)
        self.exit_status = status
        self.exited.set()
        for client in list(self._clients):
            client.alive = False
        return status

    async def close(self) -> int | None:
        """SIGHUP the group, then SIGKILL whatever is still there.

        SIGHUP rather than SIGTERM because that is what a closing terminal
        sends, and interactive shells know what it means.
        """
        self._closing = True
        self._detach_reader()
        if self.proc.poll() is None:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except OSError:
                pass
            loop = asyncio.get_running_loop()
            deadline = loop.time() + KILL_GRACE_SECONDS
            while self.proc.poll() is None and loop.time() < deadline:
                await asyncio.sleep(0.05)
            if self.proc.poll() is None:
                try:
                    os.killpg(self.pid, signal.SIGKILL)
                except OSError:
                    pass
        return await self._finish()


def start_session(
    session_id: str,
    argv: list[str],
    cwd: Path,
    log_path: Path,
    cols: int,
    rows: int,
    env: dict | None = None,
) -> Session:
    # log_path: the audit-log sink lands in Task 3; unused here.
    master, slave = pty.openpty()
    _set_winsize(master, cols, rows)
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=env if env is not None else os.environ.copy(),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
            # `os.login_tty` on fd 0 — which subprocess has already dup'd
            # the slave onto by the time preexec_fn runs — does setsid and
            # TIOCSCTTY in one call, which is the whole reason this is a
            # terminal and not a pipe. `start_new_session` is deliberately
            # NOT set alongside it: login_tty calls setsid itself, and
            # asking twice is at best redundant.
            #
            # preexec_fn is documented as unsafe in the presence of
            # threads, and uvicorn does run a threadpool. The window is one
            # C call between fork and exec, which is the same bet pexpect
            # and ptyprocess have always made; it is a real risk, named
            # here rather than hidden.
            preexec_fn=lambda: os.login_tty(0),
        )
    except BaseException:
        # Only the master: the slave is closed exactly once, below, in
        # its own try/except. Closing it here too would double-close an
        # fd number the kernel may have already reassigned to another
        # thread's fresh fd.
        os.close(master)
        raise
    finally:
        # The parent's copy is dead weight; while it stays open the master
        # never reports EOF, so a child that exits would look alive.
        try:
            os.close(slave)
        except OSError:
            pass
    return Session(session_id, proc, master)
