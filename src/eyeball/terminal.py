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
import logging
import os
import pty
import secrets
import signal
import struct
import subprocess
import termios
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .errors import Conflict
from .supervisor import KILL_GRACE_SECONDS, LOGS_DIRNAME

logger = logging.getLogger("eyeball")

READ_CHUNK = 65536

# Big enough that a slow phone on a tailnet can fall a screenful or two
# behind without being dropped, small enough that a runaway `yes` cannot
# grow one client's queue without bound.
CLIENT_QUEUE_FRAMES = 256

# One reattach's worth of context, not a log. Enough to repaint a large
# screen plus some history; the audit log on disk is the complete record.
BUFFER_BYTES = 256 * 1024

MAX_SESSIONS = 4

# A session nobody is watching and nothing is writing to is a shell held
# open by nothing. Eight hours is long enough that "start Claude, go to
# lunch, come back from a phone" never trips it.
IDLE_SECONDS = 8 * 60 * 60

# How long a finished session stays listed so the drawer can show how it
# ended. Its child is already gone; this is bookkeeping, not a process.
EXITED_GRACE_SECONDS = 60.0

# A terminal can emit output forever. The cap keeps one runaway `yes` from
# filling the disk; what it costs is the tail of a very long session, which
# is stated in the README rather than silently lost.
LOG_CAP_BYTES = 16 * 1024 * 1024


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
        # Cleared in both paths that end a client, but only one of them
        # also queues the `None` sentinel above. Eviction (`_fan_out`,
        # queue full) does both: clears `alive` and queues `None`, because
        # the consumer is parked on `queue.get()` and only the sentinel
        # can wake it. Natural process exit (`_finish`) clears `alive` for
        # every remaining client but queues nothing — there is no need,
        # since `Session.exited` is already set and a consumer can (and
        # must) check that instead of relying on a sentinel that will
        # never arrive.
        self.alive = True


class Session:
    def __init__(
        self,
        session_id: str,
        proc: subprocess.Popen,
        master_fd: int,
        log_fd: int | None = None,
        clock=time.monotonic,
    ):
        self.id = session_id
        self.proc = proc
        self.master_fd = master_fd
        self.exit_status: int | None = None
        self.exited = asyncio.Event()
        self._clock = clock
        self.last_output_at = clock()
        self.exited_at: float | None = None
        self._clients: set[Client] = set()
        # The task that waits for a natural exit (spawned by
        # `_on_readable` on EOF). `close()` must settle this itself
        # before it does anything else: left running, it is a second
        # `_finish()` racing the one `close()` calls at its own end, and
        # an unawaited task besides. See `close()`.
        self._reaper: asyncio.Task[int | None] | None = None
        self._buffer = bytearray()
        self._log_fd = log_fd
        self._logged = 0
        self.created_at = datetime.now(timezone.utc).isoformat()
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
        self.last_output_at = self._clock()
        self._buffer += chunk
        if len(self._buffer) > BUFFER_BYTES:
            del self._buffer[: len(self._buffer) - BUFFER_BYTES]
        self._write_log(chunk)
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
                    # Balance the `put_nowait` that queued the dropped
                    # item: the websocket route's `wait_for_exit` calls
                    # `queue.join()` to know the pump has caught up, and
                    # `join()` never returns while a `get`'d item is
                    # missing its matching `task_done()` — nobody else
                    # will call it for an item dropped here instead of
                    # consumed.
                    client.queue.task_done()
                except asyncio.QueueEmpty:
                    pass
                try:
                    client.queue.put_nowait(None)
                except asyncio.QueueFull:
                    pass

    def _write_log(self, chunk: bytes) -> None:
        """Record what appeared on screen. Not what was typed.

        Output is the honest record of what happened; logging keystrokes
        as well would capture what the human types into prompts that do
        not echo. What this file does contain is any secret that was ever
        displayed — the README says so in those words.
        """
        if self._log_fd is None or self._logged >= LOG_CAP_BYTES:
            return
        room = LOG_CAP_BYTES - self._logged
        # `>=`, not `>`: a chunk that fills `room` exactly still needs the
        # marker, or every later chunk is dropped by the guard above with
        # nothing on disk saying so. `self._logged` ends up past
        # `LOG_CAP_BYTES` once the marker is appended, so the guard above
        # already keeps this branch from running a second time.
        if len(chunk) >= room:
            chunk = chunk[:room] + b"\n[eyeball: audit log capped at 16 MB]\n"
        try:
            # `os.write` is not obliged to write the whole buffer in one
            # call — a short write is rare on a local regular file but not
            # impossible, and `_logged` is the only thing standing between
            # a runaway `yes` and the disk, so it tracks what actually
            # landed rather than what was asked for.
            while chunk:
                n = os.write(self._log_fd, chunk)
                self._logged += n
                chunk = chunk[n:]
        except OSError:
            self._log_fd = None
            return

    @property
    def client_count(self) -> int:
        return len(self._clients)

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
        # A remaining client must not stay clipped at a departed client's
        # smaller size forever: without this, the laptop stays wrapped at
        # the phone's width until some unrelated attach or resize happens
        # to trigger a recompute.
        if self._clients:
            self.apply_client_size()

    def apply_client_size(self) -> None:
        """The smallest attached client wins.

        Two viewers share one pty, so one size has to serve both. Taking
        the minimum means a phone attaching reflows the laptop's view
        rather than wrapping unreadably on the phone.
        """
        if not self._clients:
            return
        self.set_winsize(
            min(c.cols for c in self._clients),
            min(c.rows for c in self._clients),
        )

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
        if self._log_fd is not None:
            try:
                os.close(self._log_fd)
            except OSError:
                pass
            self._log_fd = None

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
        self.exited_at = self._clock()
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
    clock=time.monotonic,
) -> Session:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # 0600 from the first byte, same discipline as
    # `remoteauth.load_or_create_token` — never create-then-chmod, since
    # that leaves a window where session output is world-readable.
    log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        # `pty.openpty()` itself can fail (`OSError: [Errno 24] Too many
        # open files` is the realistic case in a long-running `eyeball
        # serve`), and at that point there is no master or slave yet — only
        # `log_fd` needs releasing, which the `except` below this `try`
        # does. Nothing here may sit outside a guarded region: an fd
        # leaked on this path has no Python wrapper and raises no
        # `ResourceWarning`, so no test will ever catch it.
        master, slave = pty.openpty()
        try:
            # Inside the guarded region, not before it: `struct.pack`
            # raises on a cols/rows value outside 0..65535, and that must
            # close both fds the same as a Popen failure does, not leak
            # them.
            _set_winsize(master, cols, rows)
            proc = subprocess.Popen(
                argv,
                cwd=str(cwd),
                env=env if env is not None else os.environ.copy(),
                stdin=slave,
                stdout=slave,
                stderr=slave,
                close_fds=True,
                # `os.login_tty` on fd 0 — which subprocess has already
                # dup'd the slave onto by the time preexec_fn runs — does
                # setsid and TIOCSCTTY in one call, which is the whole
                # reason this is a terminal and not a pipe.
                # `start_new_session` is deliberately NOT set alongside
                # it: login_tty calls setsid itself, and asking twice is
                # at best redundant.
                #
                # preexec_fn is documented as unsafe in the presence of
                # threads, and uvicorn does run a threadpool. The window
                # is one C call between fork and exec, which is the same
                # bet pexpect and ptyprocess have always made; it is a
                # real risk, named here rather than hidden.
                preexec_fn=lambda: os.login_tty(0),
            )
        except BaseException:
            # Only the master: the slave is closed exactly once, below,
            # in its own try/except. Closing it here too would
            # double-close an fd number the kernel may have already
            # reassigned to another thread's fresh fd.
            os.close(master)
            raise
        finally:
            # The parent's copy is dead weight; while it stays open the
            # master never reports EOF, so a child that exits would look
            # alive.
            try:
                os.close(slave)
            except OSError:
                pass
    except BaseException:
        os.close(log_fd)
        raise
    return Session(session_id, proc, master, log_fd=log_fd, clock=clock)


def default_argv() -> list[str]:
    shell = os.environ.get("SHELL") or ""
    for candidate in (shell, "/bin/bash", "/bin/sh"):
        if candidate and os.access(candidate, os.X_OK):
            return [candidate]
    return ["/bin/sh"]


def child_env() -> dict:
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    # Inherited values would lie to the child about a size it is about to
    # be told properly via TIOCSWINSZ.
    env.pop("COLUMNS", None)
    env.pop("LINES", None)
    return env


class TooManySessions(Conflict):
    """Raised by `Registry.create` when `MAX_SESSIONS` are already live."""


class Registry:
    """Every live terminal session, and the promise to kill them all.

    Sessions outlive the browser tab on purpose — that is what makes a
    Claude run started on a phone still there from a laptop. They do NOT
    outlive `eyeball serve`, and because each child is a session leader in
    its own process group, nothing but `close_all` makes that true.
    """

    def __init__(
        self,
        eyeball_dir: Path,
        argv: list[str] | None = None,
        clock=time.monotonic,
    ):
        self.eyeball_dir = Path(eyeball_dir)
        # The project root, not `gitctx.repo_root` and not a service's own
        # `cwd`: the same definition `supervisor.py` and `docsources.py`
        # use, so a terminal session lands wherever the rest of eyeball
        # already agrees the project lives.
        self.repo_root = self.eyeball_dir.parent
        self.argv = argv or default_argv()
        self._clock = clock
        self._sessions: dict[str, Session] = {}

    def create(self, cols: int = 80, rows: int = 24) -> Session:
        live = [s for s in self._sessions.values() if s.exit_status is None]
        if len(live) >= MAX_SESSIONS:
            raise TooManySessions(
                f"{MAX_SESSIONS} terminal sessions are already open. "
                "Close one before starting another."
            )
        session_id = uuid.uuid4().hex[:12]
        session = start_session(
            session_id,
            self.argv,
            cwd=self.repo_root,
            log_path=self.eyeball_dir / LOGS_DIRNAME / f"terminal-{session_id}.log",
            cols=cols,
            rows=rows,
            env=child_env(),
            clock=self._clock,
        )
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def list(self) -> list[dict]:
        return [
            {
                "id": s.id,
                "created_at": s.created_at,
                "exited": s.exit_status is not None,
                "exit_status": s.exit_status,
                "clients": s.client_count,
            }
            for s in self._sessions.values()
        ]

    async def kill(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is not None:
            await session.close()

    async def close_all(self) -> None:
        """Ask every session to close, and let one failure not spare the rest.

        Sessions are popped out up front so a session that raises is still
        gone from `self._sessions` — nothing will ever retry it. That is
        why each `close()` gets its own `try`: without it, one unexpected
        `OSError` (or a reaper/`_finish()` race) would abort the loop and
        leave every later session, already forgotten by the registry, as a
        permanently orphaned live child. This does NOT guarantee the child
        actually died — `close()` itself already tolerates a process that
        won't go away — it only guarantees every session was asked.
        """
        sessions = list(self._sessions.values())
        self._sessions.clear()
        for session in sessions:
            try:
                await session.close()
            except Exception:
                logger.exception(
                    "terminal session %s failed to close cleanly; it may "
                    "still be running",
                    session.id,
                )

    async def reap(self) -> None:
        """Drop sessions nothing is holding open.

        Called from the session routes rather than from a timer, and the
        honest consequence is that a session nobody ever asks about again
        lives until `serve` exits. That is acceptable only because
        `close_all` is unconditional: the worst case is a shell that sits
        idle for the life of the process, not one that outlives it.

        Two overlapping calls both snapshot `self._sessions` up front, so
        both can decide to drop the same session. `pop(..., None)` rather
        than `del` makes that race benign: whichever call gets there
        second finds the entry already gone and moves on, instead of
        raising `KeyError` — which is exactly the situation `await
        session.close()` below can create, since it yields and lets a
        concurrent `reap()` (or `close_all()` at shutdown) run in between.
        """
        now = self._clock()
        for session_id, session in list(self._sessions.items()):
            if session.exit_status is not None:
                # `_finish` sets `exited_at` in the same breath as
                # `exit_status`, with no await between them, so this is
                # never actually None for a session that reaches here.
                # Checked anyway, belt-and-braces, rather than assumed.
                if session.exited_at is not None and (
                    now - session.exited_at > EXITED_GRACE_SECONDS
                ):
                    self._sessions.pop(session_id, None)
                continue
            if session.client_count == 0 and now - session.last_output_at > IDLE_SECONDS:
                if self._sessions.pop(session_id, None) is None:
                    # Another concurrent reap() already claimed it.
                    continue
                try:
                    await session.close()
                except Exception:
                    # Same discipline as `close_all`: one session failing
                    # to close cleanly must not abandon the rest of the
                    # sweep.
                    logger.exception(
                        "terminal session %s failed to close cleanly while "
                        "reaping; it may still be running",
                        session.id,
                    )


TICKET_TTL_SECONDS = 10.0
MAX_OUTSTANDING_TICKETS = 64
MAX_TICKETS_PER_SESSION = 4


class TicketBook:
    """Single-use, short-lived permission to open one websocket.

    This exists because of a gap that cannot be closed any other way: a
    WebSocket handshake is exempt from the same-origin policy, and browser
    JavaScript cannot set a custom header on one — so `X-Eyeball-Dashboard`,
    the guard that keeps a page you happen to have open from POSTing to a
    well-known localhost port, cannot protect a websocket. Loopback is
    trusted with no token by design, which would make an unticketed
    `ws://localhost:7317/api/terminal/ws` a shell for any page you visit.

    A ticket is obtainable only through an ordinary HTTP POST, which that
    guard does protect. The drive-by page can still open the socket; it
    just has nothing to say through it.

    Held in memory only: a ticket that outlived the process it was minted
    by would be a credential nobody was tracking.
    """

    def __init__(self, ttl: float = TICKET_TTL_SECONDS, clock=time.monotonic):
        self.ttl = ttl
        self._clock = clock
        self._issued: list[tuple[str, str, float]] = []

    def _sweep(self) -> None:
        """Remove expired tickets. Called by both issue and redeem."""
        now = self._clock()
        self._issued = [row for row in self._issued if row[2] > now]

    def issue(self, session_id: str) -> str:
        self._sweep()
        # The per-session bound stops one session's ticket churn from
        # invalidating another session's valid tickets: a flood can only ever
        # evict its own session's older entries. The global ceiling bounds
        # memory use and is structurally unreachable in ordinary use — at most
        # MAX_SESSIONS sessions can exist, so at most
        # MAX_SESSIONS * MAX_TICKETS_PER_SESSION tickets are possible for real
        # sessions. A caller that could invent arbitrary session ids could
        # reach the ceiling, and the HTTP route that validates the session id
        # before calling this method is what stops that.
        session_tickets = [
            (index, row)
            for index, row in enumerate(self._issued)
            if row[1] == session_id
        ]
        while len(session_tickets) >= MAX_TICKETS_PER_SESSION:
            oldest_index = session_tickets.pop(0)[0]
            del self._issued[oldest_index]
            # Recompute indices after deletion
            session_tickets = [
                (index, row)
                for index, row in enumerate(self._issued)
                if row[1] == session_id
            ]
        if len(self._issued) >= MAX_OUTSTANDING_TICKETS:
            raise Conflict("Too many terminal tickets are outstanding.")
        ticket = secrets.token_urlsafe(32)
        self._issued.append((ticket, session_id, self._clock() + self.ttl))
        return ticket

    def redeem(self, ticket: str) -> str | None:
        self._sweep()
        if not ticket:
            return None
        for index, (candidate, session_id, _) in enumerate(self._issued):
            # compare_digest over a dict lookup: the count is tiny and a
            # remote client controls this string.
            if secrets.compare_digest(candidate, ticket):
                del self._issued[index]
                return session_id
        return None
