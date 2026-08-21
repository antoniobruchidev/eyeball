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

# One reattach's worth of context, not a log. Enough to repaint a large
# screen plus some history; the audit log on disk is the complete record.
BUFFER_BYTES = 256 * 1024


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    """Set the window size on the pty *master*.

    The kernel applies it to both ends and sends SIGWINCH to the slave's
    foreground process group, which is what makes a TUI redraw.
    """
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Client:
    """One attached viewer's queue, plus the size that viewer can render."""

    def __init__(self, cols: int, rows: int):
        # `None` is a sentinel, not a frame: real output is always
        # `bytes`. It is the only thing that can wake a consumer already
        # parked on `await queue.get()` once eviction (see `_fan_out`) has
        # removed the only producer that would otherwise deliver bytes to
        # it — without it, a websocket pump that has drained the last real
        # frame would block on `get()` forever. On `None`, stop reading
        # and close.
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(CLIENT_QUEUE_FRAMES)
        self.cols = cols
        self.rows = rows
        # Cleared the same moment the `None` sentinel above is queued.
        self.alive = True


class Session:
    def __init__(self, session_id: str, proc: subprocess.Popen, master_fd: int):
        self.id = session_id
        self.proc = proc
        self.master_fd = master_fd
        self.exit_status: int | None = None
        self.exited = asyncio.Event()
        self._clients: set[Client] = set()
        # The task that waits for a natural exit (spawned by
        # `_on_readable` on EOF). `close()` must settle this itself
        # before it does anything else: left running, it is a second
        # `_finish()` racing the one `close()` calls at its own end, and
        # an unawaited task besides. See `close()`.
        self._reaper: asyncio.Task[int | None] | None = None
        self._buffer = bytearray()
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
            self._reaper = asyncio.get_running_loop().create_task(self._finish())
            return
        self._fan_out(chunk)

    def _fan_out(self, chunk: bytes) -> None:
        self._buffer += chunk
        if len(self._buffer) > BUFFER_BYTES:
            del self._buffer[: len(self._buffer) - BUFFER_BYTES]
        for client in list(self._clients):
            try:
                client.queue.put_nowait(chunk)
            except asyncio.QueueFull:
                # One stalled viewer must not stall the pty for the
                # others, and must not let its queue grow forever.
                client.alive = False
                self._clients.discard(client)
                # Make room for the sentinel: this client is being
                # disconnected, so its backlog is already worthless, and
                # the queue is full by definition here — without dropping
                # something first, `put_nowait(None)` below would have
                # nowhere to go and the consumer would never wake.
                try:
                    client.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    client.queue.put_nowait(None)
                except asyncio.QueueFull:
                    pass

    def replay(self) -> bytes:
        return bytes(self._buffer)

    def attach(self, cols: int, rows: int) -> Client:
        client = Client(cols, rows)
        if self._buffer:
            client.queue.put_nowait(bytes(self._buffer))
        self._clients.add(client)
        # Trimming a raw byte buffer can cut a CSI sequence in half, so the
        # replay above may open mid-escape — xterm drops the fragment, but a
        # full-screen app would be left rendering from a half-truth. SIGWINCH
        # makes Claude, vim, and anything else TUI-shaped repaint in full, so
        # the first complete frame after a reattach is authoritative rather
        # than reconstructed.
        if self.proc.poll() is None:
            try:
                os.killpg(self.pid, signal.SIGWINCH)
            except OSError:
                pass
        return client

    def detach(self, client: Client) -> None:
        self._clients.discard(client)

    def write(self, data: bytes) -> None:
        # `master_fd < 0` means `_detach_reader` already ran — either the
        # child exited on its own (`_on_readable`'s EOF path) or `close()`
        # got there first. Either way there is no fd to write to, and a
        # keystroke arriving after a shell exits on its own is the normal
        # case, not a rare one: silently dropping it beats
        # `OSError: [Errno 9] Bad file descriptor` reaching whatever
        # websocket pump called this.
        if self.master_fd < 0:
            return
        os.write(self.master_fd, data)

    def set_winsize(self, cols: int, rows: int) -> None:
        # Same fd lifetime reasoning as `write`: a resize racing a natural
        # exit must not raise.
        if self.master_fd < 0:
            return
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
        """Wait on the child so it never becomes a zombie.

        Polls rather than blocking on `Popen.wait()` in a thread: this repo
        already tried `asyncio.to_thread(self.proc.wait)` here, in
        `supervisor._reap`, and rejected it — cancelling the task does not
        unblock a thread stuck in `waitpid`, and `asyncio.run()`'s own
        executor shutdown joins that thread, so `eyeball serve` would hang
        on exit until the child exits on its own. `poll()` never blocks and
        reaps the zombie the moment it is available, and the `sleep`
        between calls means a `cancel()` of this task (see `close()`) is
        delivered right away rather than after some polling delay.
        """
        if self.exited.is_set():
            return self.exit_status
        while self.proc.poll() is None:
            await asyncio.sleep(0.05)
        status = self.proc.returncode
        self.exit_status = status
        self.exited.set()
        for client in list(self._clients):
            client.alive = False
        return status

    async def close(self, grace: float = KILL_GRACE_SECONDS) -> int | None:
        """SIGHUP the group, then SIGKILL whatever is still there after `grace` seconds.

        SIGHUP rather than SIGTERM because that is what a closing terminal
        sends, and interactive shells know what it means. `grace` defaults
        to `KILL_GRACE_SECONDS` and exists mainly so a test can exercise the
        SIGKILL branch without an actual multi-second wait.

        Settles `self._reaper` — cancels it and awaits it — before doing
        anything else. That task may already be running `_finish()` for a
        child that exited on its own; leaving it running would race the
        `_finish()` call at the end of this method, and an unawaited,
        GC'd task raises "exception was never retrieved" besides.
        """
        reaper, self._reaper = self._reaper, None
        if reaper is not None:
            reaper.cancel()
            try:
                await reaper
            except asyncio.CancelledError:
                pass
        self._detach_reader()
        if self.proc.poll() is None:
            try:
                os.killpg(self.pid, signal.SIGHUP)
            except OSError:
                pass
            loop = asyncio.get_running_loop()
            deadline = loop.time() + grace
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
    try:
        # Inside the guarded region, not before it: `struct.pack` raises
        # on a cols/rows value outside 0..65535, and that must close both
        # fds the same as a Popen failure does, not leak them.
        _set_winsize(master, cols, rows)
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
