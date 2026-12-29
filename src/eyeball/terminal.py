"""Interactive PTY sessions for the dashboard's terminal window.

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

What "kill it" has to mean is the whole point of `_signal_session`: an
interactive shell puts every background job in a NEW process group inside
its session, so `killpg(shell_pid)` reaches the shell and nothing it
backgrounded — `sleep 60 &` used to survive `eyeball serve` and be
reparented to init. The unit that matches "everything this terminal
started" is the SESSION, which is enumerable through /proc and nowhere
else. What is still NOT handled, said plainly rather than implied:

- a `SIGKILL`ed `eyeball serve` runs none of this and orphans every
  session, background jobs included;
- on a platform with no /proc (macOS) the session cannot be enumerated at
  all, and the fallback is the old `killpg` — the shell dies, its
  backgrounded jobs do not;
- a process that has changed its own session (`setsid`) has left the
  session this module tracks, and nothing here reaches it.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import pty
import re
import secrets
import signal
import struct
import subprocess
import termios
import time
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from . import chat as chat_mod, replies as replies_mod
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

# Live sessions and kept finished ones share this budget; see
# `Registry.create` for who gets evicted when the last slot goes.
MAX_SESSIONS = 10
# The phone app replays recent replies; older ones fall away.
REPLY_KEEP = 20

# A session nobody is watching and nothing is writing to is a shell held
# open by nothing. Eight hours is long enough that "start Claude, go to
# lunch, come back from a phone" never trips it.
IDLE_SECONDS = 8 * 60 * 60

# With an agent in front, or a question of one open, silence means that it
# waits for its owner, who may be away for a night or a weekend and follows it
# from a phone, which holds no socket.
WAITING_IDLE_SECONDS = 3 * 24 * 60 * 60

# How long a finished session stays listed so the drawer can show how it
# ended. Its child is already gone; this is bookkeeping, not a process.
EXITED_GRACE_SECONDS = 60.0

# A terminal can emit output forever. The cap keeps one runaway `yes` from
# filling the disk; what it costs is the tail of a very long session, which
# is stated in the README rather than silently lost.
LOG_CAP_BYTES = 16 * 1024 * 1024

# A paste is a burst, not a stream. This holds a large one whole while a
# busy TUI is not draining its pty, and bounds what one attached viewer
# can make the server hold on its behalf. Overflow is dropped with a log,
# the same discipline `_fan_out` applies to a viewer that falls behind.
OUTBOUND_BUFFER_BYTES = 256 * 1024

# How long a reattach holds the pty one row short before restoring it; see
# `Session._nudge_repaint`. Long enough for Node to read the short size in
# its own tick, short enough that nobody sees the extra frame.
REPAINT_NUDGE_SECONDS = 0.25

# Decided once at import, the same reasoning (and the same name) as
# `supervisor._HAS_PROC`: whether this machine has a /proc at all is a
# property of the platform, not of a pid, and re-testing it per signal
# would be asking the same question thousands of times during a shutdown.
_HAS_PROC = Path("/proc").is_dir()


# An OSC 52 clipboard write, ended by BEL or ST. The dashboard copies what
# a program sends this way (Claude Code in fullscreen copies its selection
# with it), so a replay that still carried an old one would copy that old
# text again on every reattach, over whatever the person copied since.
_CLIPBOARD_WRITE = re.compile(rb"\x1b\]52;[^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_clipboard_writes(data: bytes) -> bytes:
    """`data` without its finished OSC 52 clipboard writes.

    One cut off at the end is kept: its rest arrives live, and that copy
    is a real one."""
    return _CLIPBOARD_WRITE.sub(b"", data)


def session_members(sid: int) -> list[int]:
    """Every live pid whose session id is `sid` — the leader included.

    This is the enumeration `close()` needs and `killpg` cannot give it.
    A shell puts each background job in a new process group *inside* its
    session, so the session is the only unit that means "everything this
    terminal started".

    Field 6 of /proc/<pid>/stat is the session id. Everything before it is
    positional except `comm` (field 2), which is parenthesised and may
    itself contain spaces and parentheses, so the split happens after the
    LAST ')' — the same reading `supervisor.process_signature` does for
    field 22.

    Zombies (state Z) are skipped: an exited-but-unreaped process still
    has a /proc entry carrying its session id, no signal can affect it,
    and counting it as live would make the grace loop wait out its whole
    deadline for nothing.

    Returns an empty list where there is no /proc — callers must treat
    that as "cannot tell", not as "nothing is running".

    The cost, measured rather than assumed: one scan is ~8ms with 740
    processes on the machine this was written on, and the loops that call
    it tick every 50ms while a session is being closed or reaped, with the
    worst case a shell that ignores SIGHUP for the whole grace, spending
    roughly a sixth of that window scanning. It is also on the request
    path: `attach()` calls `_poll()`, which scans whenever the child is
    still alive, and that scan runs synchronously on the event loop —
    measured at ~8.5ms of blocked loop per websocket attach. Not per
    keystroke, but not the never-on-the-request-path cost it might look
    like from `close()`'s use of it alone. Named here as a known, unpaid
    cost, the same way `supervisor._HAS_PROC` names the `ps` forks it
    cannot avoid on macOS.
    """
    if not _HAS_PROC:
        return []
    members = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            stat_line = Path("/proc", entry, "stat").read_text()
        except (OSError, UnicodeDecodeError):
            # Gone between the listing and the read, or unreadable: either
            # way it is not a process we can signal.
            continue
        _, _, rest = stat_line.rpartition(")")
        fields = rest.split()
        # state, ppid, pgrp, session — field 6 is the fourth of these.
        if len(fields) < 4 or fields[0] == "Z":
            continue
        try:
            if int(fields[3]) == sid:
                members.append(int(entry))
        except ValueError:
            continue
    return members


# Agents the app offers voice and a terminal view for, by the exact process
# name the kernel reports (/proc/<pid>/comm). The name, never the command
# line: a shell script that merely mentions "claude" is not Claude. Codex
# and others are one row each, later.
KNOWN_AGENTS = {"claude": "Claude"}


def process_name(pid: int) -> str | None:
    """The kernel's name for `pid` (its comm), or None if it is gone."""
    try:
        return Path("/proc", str(pid), "comm").read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def session_agent(session: "Session") -> str | None:
    """The known agent running inside this terminal session, or None.

    Only the session's own members are looked at (see `session_members`),
    which is what keeps this to eyeball's terminals: a `claude` started in
    some other terminal on the machine is in a different session and never
    counts. A tmux started inside the session moves its server to a new
    session, so an agent under it is not seen; that is a known limit.
    """
    if session.exit_status is not None or session.master_fd < 0:
        return None
    for pid in session_members(session.pid):
        name = process_name(pid)
        if name in KNOWN_AGENTS:
            return name
    return None


def foreground_group(session: "Session") -> int | None:
    """The process group that would read what is typed into this session, or
    None if there is none or it cannot be told."""
    if session.exit_status is not None or session.master_fd < 0:
        return None
    try:
        return os.tcgetpgrp(session.master_fd)
    except OSError:
        return None


def foreground_agent(session: "Session") -> str | None:
    """The known agent in this session's FOREGROUND process group, or None.

    `session_agent` answers "is Claude somewhere in this tab"; this answers
    "would Claude read what is typed into it now". They differ after a
    Ctrl-Z or a `claude &`: Claude is still a member, but the shell holds
    the terminal. The foreground group is the pty's own answer
    (`tcgetpgrp` on the master), so nothing is guessed from process
    trees. Any OSError reads as None: unknown is not Claude.
    """
    foreground = foreground_group(session)
    if foreground is None:
        return None
    for pid in session_members(session.pid):
        try:
            if os.getpgid(pid) != foreground:
                continue
        except OSError:
            continue
        name = process_name(pid)
        if name in KNOWN_AGENTS:
            return name
    return None


def at_prompt(session: "Session") -> bool:
    """Is this a shell tab with the shell itself holding the terminal?

    True only for a session started as the user's shell (`is_shell`; a
    handoff command tab never is), still live, whose pty foreground
    process group is the shell's own (the shell is the session leader, so
    its group id is its pid). A running command, a suspended job brought
    back, or Claude in front all hand the terminal to another group. Any
    OSError reads as False: unknown is not a prompt.
    """
    if not session.is_shell or session.exit_status is not None or session.master_fd < 0:
        return False
    try:
        return os.tcgetpgrp(session.master_fd) == session.pid
    except OSError:
        return False


def _signal_session(sid: int, sig: int) -> None:
    """Signal the process GROUP led by `sid` — not the whole session.

    Only ever called where there is no /proc — `_signal` below handles the
    /proc case itself, scanning via `session_members` directly — so this
    is unconditionally the /proc-free fallback: signal the leader's own
    process group. That does NOT reach backgrounded jobs — they live in
    sibling process groups — so on such a platform a `sleep 60 &` started
    in the drawer outlives `eyeball serve`. Stated rather than hidden;
    there is no /proc-free machine here to do better against.
    """
    try:
        os.killpg(sid, sig)
    except OSError:
        pass


def _set_winsize(fd: int, cols: int, rows: int) -> None:
    """Set the window size on the pty *master*.

    The kernel applies it to both ends and sends SIGWINCH to the slave's
    foreground process group, which is what makes a TUI redraw.
    """
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Client:
    """One attached viewer's queue, plus the size that viewer can render.

    A `str` item is a control frame (sent as websocket text); a passive
    client never votes on the size.
    """

    def __init__(self, cols: int, rows: int, passive: bool = False):
        # `None` is a sentinel, not a frame: real output is always
        # `bytes`. It is the only thing that can wake a consumer already
        # parked on `await queue.get()` once eviction (see `_deliver`) has
        # removed the only producer that would otherwise deliver bytes to
        # it — without it, a websocket pump that has drained the last real
        # frame would block on `get()` forever. On `None`, stop reading
        # and close.
        self.queue: asyncio.Queue[bytes | str | None] = asyncio.Queue(CLIENT_QUEUE_FRAMES)
        self.cols = cols
        self.rows = rows
        self.passive = passive
        # Cleared in both paths that end a client, but only one of them
        # also queues the `None` sentinel above. Eviction (`_deliver`,
        # reached from `_fan_out` and `_tell_passive_viewers`; queue full)
        # does both: clears `alive` and queues `None`, because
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
        size: tuple[int, int] = (80, 24),
        reply_token: str | None = None,
        keep: bool = False,
        label: str | None = None,
    ):
        self.id = session_id
        self.proc = proc
        self.master_fd = master_fd
        self.exit_status: int | None = None
        self.exited = asyncio.Event()
        self._clock = clock
        self.size = size
        self.last_output_at = clock()
        self.last_used_at = clock()  # see `note_use`
        self.exited_at: float | None = None
        # A kept session stays listed after its child exits, so the owner
        # can read how it ended; `reap` leaves it alone and only a newer
        # session's eviction (or closing it) removes it.
        self.keep = keep
        self.label = label
        # True when this session runs the user's shell rather than a
        # handed-off command; `Registry.create` sets it. See `at_prompt`.
        self.is_shell = False
        # True when `Registry.kill` closed this session, so a waiter on
        # `exited` can tell "the owner closed the tab" from a natural exit.
        self.killed = False
        # When the owner last typed into this session (monotonic, from the
        # injected clock); None until they do. Voice input and anything
        # else that writes does not count, only `note_owner_input`.
        self.last_input_at: float | None = None
        self._clients: set[Client] = set()
        # The task that waits for a natural exit (spawned by
        # `_on_readable` on EOF). `close()` must settle this itself
        # before it does anything else: left running, it is a second
        # `_finish()` racing the one `close()` calls at its own end, and
        # an unawaited task besides. See `close()`.
        self._reaper: asyncio.Task[int | None] | None = None
        # The last session scan taken while this child's pid was still
        # unreaped, and therefore still unambiguously ours. See `_members`.
        self._at_exit: set[int] | None = None
        # Bytes accepted from a viewer that the pty could not take yet.
        # See `write`: the master is non-blocking, so a full pty buffer
        # comes back as a short write rather than parking the event loop.
        self._outbuf = bytearray()
        self._writing = False
        self._buffer = bytearray()
        # The pending half of a `_nudge_repaint`, if one is under way.
        self._nudge: asyncio.TimerHandle | None = None
        self._log_fd = log_fd
        self._logged = 0
        self.created_at = datetime.now(timezone.utc).isoformat()
        # What the Claude Code Stop hook inside this session must present to
        # post a reply; see `reply_token_matches`.
        self.reply_token = reply_token or secrets.token_urlsafe(32)
        self.replies: deque[dict] = deque(maxlen=REPLY_KEEP)
        self.chat = chat_mod.Chat()
        loop = asyncio.get_running_loop()
        loop.add_reader(master_fd, self._on_readable)

    def note_owner_input(self) -> None:
        self.last_input_at = self._clock()

    def note_use(self) -> None:
        """Somebody uses this session without a socket, so it is not idle."""
        self.last_used_at = self._clock()

    @property
    def pid(self) -> int:
        return self.proc.pid

    def reply_token_matches(self, supplied: bytes) -> bool:
        # Bytes on both sides: compare_digest raises on non-ASCII str, and the
        # header is attacker-controlled.
        return bool(supplied) and secrets.compare_digest(supplied, self.reply_token.encode())

    def add_reply(self, markdown: str) -> dict:
        reply = {
            "id": f"r_{secrets.token_hex(4)}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "segments": replies_mod.segments(markdown),
            "markdown": markdown,
        }
        self.replies.append(reply)
        frame = json.dumps({"reply": {"id": reply["id"]}})
        # Passive viewers only: the browser dashboard's stream stays exactly
        # what it was (same rule as the size frame).
        for client in list(self._clients):
            if client.passive:
                self._deliver(client, frame)
        return reply

    def get_reply(self, reply_id: str) -> dict | None:
        return next((r for r in self.replies if r["id"] == reply_id), None)

    def _on_readable(self) -> None:
        try:
            chunk = os.read(self.master_fd, READ_CHUNK)
        except BlockingIOError:
            # The master is non-blocking now (see `write`), so a spurious
            # readable callback comes back EAGAIN rather than blocking.
            # It is emphatically NOT the EOF the branch below treats an
            # OSError as: taking it for one would kill a live session.
            return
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
            self._deliver(client, chunk)

    def _deliver(self, client: Client, item: bytes | str) -> None:
        """Queue one frame for one viewer, evicting it if it has fallen behind."""
        try:
            client.queue.put_nowait(item)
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

    def _size_frame(self) -> str:
        cols, rows = self.size
        return json.dumps({"size": {"cols": cols, "rows": rows}})

    def _tell_passive_viewers(self) -> None:
        frame = self._size_frame()
        for client in list(self._clients):
            if client.passive:
                self._deliver(client, frame)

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

    def attach(self, cols: int, rows: int, passive: bool = False) -> Client:
        client = Client(cols, rows, passive)
        if self._buffer:
            # History, redrawn: a copy it once made is not made again.
            client.queue.put_nowait(strip_clipboard_writes(bytes(self._buffer)))
        if passive:
            # Queued after the replay, so a viewer receives the replay
            # before the size; the app holds the replay back until this
            # first size frame arrives, so it still sizes before drawing.
            # The queue is fresh, so it cannot be full.
            client.queue.put_nowait(self._size_frame())
        self._clients.add(client)
        # Trimming a raw byte buffer can cut a CSI sequence in half, so the
        # replay above may open mid-escape — xterm drops the fragment, but a
        # full-screen app would be left rendering from a half-truth. Worse,
        # Claude's renderer only writes the cells that changed, so once its
        # first full frame has been trimmed away the replay is nothing but
        # spinner and token-count updates on a black screen. A resize makes
        # Claude, vim, and anything else TUI-shaped repaint in full, so the
        # first complete frame after a reattach is authoritative rather than
        # reconstructed. See `_nudge_repaint` for why it has to be a real one.
        if self._poll() is None:
            self._nudge_repaint()
        return client

    def _nudge_repaint(self) -> None:
        """Shrink the pty by a row, then put it back a moment later.

        A bare SIGWINCH does nothing for Claude: Node emits 'resize' only
        when the size it reads differs from the last one it saw. Both steps
        have to land in separate Node ticks, too — two changes inside one
        tick read as the original size and are dropped just the same, hence
        the delay. The transient size is the pty's alone: `self.size` and
        the passive viewers never hear of it. See `set_winsize` for a size
        vote that arrives meanwhile.
        """
        if self.master_fd < 0 or self._nudge is not None:
            return
        cols, rows = self.size
        _set_winsize(self.master_fd, cols, rows - 1 if rows > 2 else rows + 1)

        def restore() -> None:
            self._nudge = None
            if self.master_fd >= 0:
                _set_winsize(self.master_fd, *self.size)

        self._nudge = asyncio.get_running_loop().call_later(REPAINT_NUDGE_SECONDS, restore)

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

        Passive viewers (the phone app) never vote: the size is the
        interactive viewers' business, and only theirs.
        """
        voters = [c for c in self._clients if not c.passive]
        if not voters:
            return
        self.set_winsize(min(c.cols for c in voters), min(c.rows for c in voters))

    def write(self, data: bytes) -> None:
        """Send keystrokes to the child. Never blocks the event loop.

        The master is non-blocking (see `start_session`), because a
        blocking one is a loaded gun: in RAW mode — Claude's TUI, vim,
        less, the primary use case — a child that is not draining its pty
        makes `os.write` block until it does. A 100 KB paste into a busy
        TUI was measured parked past 40 seconds, and this is called from
        the websocket handler, so that is the dashboard, the SSE stream,
        service supervision and every other terminal session parked with
        it. (In canonical mode Linux discards the overflow instead, which
        is what made the old code look safe.)

        Whatever the pty could not take is buffered and flushed by
        `_on_writable` under `loop.add_writer`. Past `OUTBOUND_BUFFER_BYTES`
        the excess is DROPPED with a log — the same discipline `_fan_out`
        applies to a viewer that falls behind, and the honest one: keeping
        it would mean one attached tab could grow the server's memory
        without bound, and there is no back-pressure to apply to a human
        holding down a key.

        `master_fd < 0` means `_detach_reader` already ran — either the
        child exited on its own (`_on_readable`'s EOF path) or `close()`
        got there first. Either way there is no fd to write to, and a
        keystroke arriving after a shell exits on its own is the normal
        case, not a rare one: silently dropping it beats
        `OSError: [Errno 9] Bad file descriptor` reaching whatever
        websocket pump called this.
        """
        if self.master_fd < 0 or not data:
            return
        if self._outbuf:
            # Something is already queued, so this must queue behind it:
            # writing now would reorder a paste against the keystroke that
            # follows it.
            self._enqueue(data)
            return
        try:
            written = os.write(self.master_fd, data)
        except BlockingIOError:
            written = 0
        except OSError:
            # The child is gone (EIO) or the fd died under us. Same
            # reasoning as the `master_fd < 0` guard above: a keystroke
            # racing an exit is ordinary.
            return
        if written < len(data):
            self._enqueue(data[written:])

    def _enqueue(self, data: bytes) -> None:
        room = OUTBOUND_BUFFER_BYTES - len(self._outbuf)
        if len(data) > room:
            logger.warning(
                "terminal session %s: dropped %d bytes of input — the child "
                "is not reading its pty and the outbound buffer is full",
                self.id,
                len(data) - max(room, 0),
            )
            data = data[:room] if room > 0 else b""
            if not data:
                return
        self._outbuf += data
        if not self._writing:
            asyncio.get_running_loop().add_writer(self.master_fd, self._on_writable)
            self._writing = True

    def _on_writable(self) -> None:
        try:
            written = os.write(self.master_fd, self._outbuf)
        except BlockingIOError:
            return
        except OSError:
            # Nothing will ever drain this buffer now; holding it would
            # only keep the writer registered against a dead fd.
            self._outbuf.clear()
            self._stop_writing()
            return
        del self._outbuf[:written]
        if not self._outbuf:
            self._stop_writing()

    def _stop_writing(self) -> None:
        if not self._writing:
            return
        self._writing = False
        if self.master_fd >= 0:
            asyncio.get_running_loop().remove_writer(self.master_fd)

    def set_winsize(self, cols: int, rows: int) -> None:
        # Same fd lifetime reasoning as `write`: a resize racing a natural
        # exit must not raise.
        if self.master_fd < 0:
            return
        # Never below 2 rows: the drawer's collapsed state is a visual
        # clip, and a 1-row pty would destroy the layout it is peeking at.
        size = (max(cols, 2), max(rows, 2))
        if self._nudge is not None:
            # Mid-nudge, the same size again is left to the restore: writing
            # it now would undo the nudge inside one Node tick and cost the
            # repaint. A different size is a real resize, which repaints on
            # its own, so it lands at once and the nudge is dropped.
            if size == self.size:
                return
            self._nudge.cancel()
            self._nudge = None
        _set_winsize(self.master_fd, *size)
        if size != self.size:
            self.size = size
            self._tell_passive_viewers()

    def _detach_reader(self) -> None:
        if self.master_fd < 0:
            return
        # Before the close, not after: a writer left registered against a
        # closed fd fires against whatever the kernel hands that fd number
        # to next.
        self._stop_writing()
        self._outbuf.clear()
        if self._nudge is not None:
            self._nudge.cancel()
            self._nudge = None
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
        while self._poll() is None:
            await asyncio.sleep(0.05)
        status = self.proc.returncode
        self.exit_status = status
        self.exited_at = self._clock()
        self.exited.set()
        for client in list(self._clients):
            client.alive = False
        return status

    def _poll(self) -> int | None:
        """`Popen.poll()`, but never without recording the session first.

        The reap is what makes the child's pid recyclable, and after that
        the session can no longer be scanned safely (see `_members`). So
        every reap in this module goes through here, and the snapshot is
        taken on the near side of it — otherwise an ordinary `attach()`,
        which polls to decide whether to send SIGWINCH, could quietly
        strand a backgrounded job that `close()` would then be unable to
        find.
        """
        if self.proc.returncode is None:
            self._at_exit = set(session_members(self.pid))
        return self.proc.poll()

    def _members(self) -> set[int]:
        """The session's live members, as far as it is SAFE to know them.

        Safe is the whole content of this method. A pid cannot be recycled
        while it is unreaped, so while `proc.returncode` is None a scan of
        the session is trustworthy and is remembered. Once the child has
        been reaped the kernel may hand its pid to a stranger — and a
        stranger that calls `setsid()` has a session id equal to its own
        pid, which is indistinguishable from our leader to the scan. So
        after the reap the scan is only ever used to NARROW what was seen
        while the leader was alive, never to widen it, and the leader's own
        pid is dropped outright. Signalling a stranger is the worst thing
        this module could do; `supervisor.process_signature` guards the
        same hazard for services.

        What that costs, plainly: a process the session started AFTER its
        leader was reaped is never signalled, because it was not in the
        last trustworthy snapshot.
        """
        if self.proc.returncode is None:
            return set(session_members(self.pid))
        return ((self._at_exit or set()) & set(session_members(self.pid))) - {
            self.pid
        }

    def _signal(self, sig: int) -> None:
        if not _HAS_PROC:
            # No /proc: `_signal_session`'s fallback is the leader's own
            # process group, which reaches nothing the shell backgrounded.
            # Skipped entirely once the child is reaped — its pid is then
            # free for reuse, and `killpg` on a recycled pid would signal
            # a stranger's whole group.
            if self.proc.returncode is None:
                _signal_session(self.pid, sig)
            return
        for pid in self._members():
            try:
                os.kill(pid, sig)
            except OSError:
                # Exited between the scan and the signal, or not ours to
                # signal. Nothing to do either way.
                pass

    def _still_running(self) -> bool:
        """Is anything this terminal started still alive?

        Two questions, because either one alone is a lie. `proc.poll()`
        misses a shell that exited leaving `sleep 60 &` behind; the session
        scan misses nothing on Linux but answers an empty set on a platform
        with no /proc, where the shell's own exit status is all there is to
        go on.

        Written as two steps rather than one `or` so that a live shell
        costs ONE session scan per call and not two: `_poll` already scans
        on the way past, and this sits in a 50ms loop that a stubborn
        session runs for the whole grace.
        """
        if self._poll() is None:
            return True
        return bool(self._members())

    async def close(self, grace: float = KILL_GRACE_SECONDS) -> int | None:
        """SIGHUP the session, then SIGKILL whatever is still there after `grace` seconds.

        The SESSION, not the process group: `os.login_tty` made the child a
        session leader (so its sid is its pid), and a shell puts every
        background job in a sibling process group inside that session, which
        `killpg` never reaches. See `_signal_session` for what that costs
        where there is no /proc.

        SIGHUP rather than SIGTERM because that is what a closing terminal
        sends, and interactive shells know what it means. `grace` defaults
        to `KILL_GRACE_SECONDS` and exists mainly so a test can exercise the
        SIGKILL branch without an actual multi-second wait.

        Signalling is NOT gated on `self.proc.poll() is None` any more. A
        shell can exit while a descendant still holds the pty slave open —
        no EOF ever arrives on the master, so `_on_readable` never fires
        and `_finish()` never runs — and the gate meant such a session was
        closed by sending no signal at all, leaving the descendant running.
        The `_finish()` at the end is what makes that session observable:
        it reads the status `proc.poll()` already has, so a session whose
        shell died behind a held slave stops being reported live.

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
        self._signal(signal.SIGHUP)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + grace
        while self._still_running() and loop.time() < deadline:
            await asyncio.sleep(0.05)
        if self._still_running():
            self._signal(signal.SIGKILL)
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
    reply_token: str | None = None,
    keep: bool = False,
    label: str | None = None,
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
            # The master, and only the master: the slave keeps its
            # blocking flags, which is what the child expects of its own
            # stdin/stdout. Non-blocking here is what stops `Session.write`
            # parking the whole event loop on a child that is not draining
            # its pty — see `Session.write` for the measurement.
            os.set_blocking(master, False)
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
    return Session(
        session_id, proc, master, log_fd=log_fd, clock=clock,
        size=(max(cols, 2), max(rows, 2)),
        reply_token=reply_token, keep=keep, label=label,
    )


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
    # A serve started from inside an eyeball terminal or chat must not hand
    # its parent's credentials to its own children; `Registry.create` sets
    # each session's own.
    for stale in ("EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_TOKEN", "EYEBALL_REPLY_URL",
                  "EYEBALL_CHAT_ID", "EYEBALL_CHAT_TOKEN", "EYEBALL_CHAT_URL"):
        env.pop(stale, None)
    return env


class TooManySessions(Conflict):
    """Raised by `Registry.create` when `MAX_SESSIONS` sessions are all live."""


class Registry:
    """Every live terminal session, and the promise to kill them all.

    Sessions outlive the browser tab on purpose — that is what makes a
    Claude run started on a phone still there from a laptop. They do NOT
    outlive `eyeball serve`, and because each child is a session leader in
    its own process group, nothing but `close_all` makes that true. What
    `close_all` kills is the whole session, background jobs included; the
    module docstring lists the cases that still escape it.
    """

    def __init__(
        self,
        eyeball_dir: Path,
        argv: list[str] | None = None,
        clock=time.monotonic,
        reply_base_url: str | None = None,
    ):
        self.eyeball_dir = Path(eyeball_dir)
        self.reply_base_url = reply_base_url
        # The project root, not `gitctx.repo_root` and not a service's own
        # `cwd`: the same definition `supervisor.py` and `docsources.py`
        # use, so a terminal session lands wherever the rest of eyeball
        # already agrees the project lives.
        self.repo_root = self.eyeball_dir.parent
        self.argv = argv or default_argv()
        self._clock = clock
        self._sessions: dict[str, Session] = {}

    @property
    def clock(self):
        """The clock the sessions run on, for things that compare against
        their timestamps."""
        return self._clock

    def create(
        self,
        cols: int = 80,
        rows: int = 24,
        *,
        argv: list[str] | None = None,
        cwd: Path | None = None,
        env_extra: dict[str, str] | None = None,
        keep: bool = False,
        label: str | None = None,
    ) -> Session:
        # A session holds a slot while its child runs, and a kept one holds
        # it after too. A plain exited session only lingers for the drawer's
        # sake, so it never blocks a new one.
        counted = [
            s for s in self._sessions.values() if s.exit_status is None or s.keep
        ]
        if len(counted) >= MAX_SESSIONS:
            # Make room by dropping the kept finished session that ended
            # longest ago; its child is already gone, so this is only
            # bookkeeping. Nothing finished to drop means all slots are live.
            self.check_room()
            finished = [s for s in counted if s.exit_status is not None]
            oldest = min(finished, key=lambda s: s.exited_at or 0.0)
            self._sessions.pop(oldest.id, None)
        session_id = uuid.uuid4().hex[:12]
        reply_token = secrets.token_urlsafe(32)
        env = child_env()
        # Applied before the reply variables below, so a caller can never
        # override a session's own credentials.
        if env_extra:
            env.update(env_extra)
        # What the Claude Code Stop hook (`eyeball reply`) needs to post this
        # session's finished replies back; hooks inherit Claude's environment.
        env["EYEBALL_TERMINAL_SESSION"] = session_id
        env["EYEBALL_REPLY_TOKEN"] = reply_token
        if self.reply_base_url:
            env["EYEBALL_REPLY_URL"] = f"{self.reply_base_url}/api/terminal/sessions/{session_id}/replies"
        session = start_session(
            session_id,
            argv or self.argv,
            cwd=cwd or self.repo_root,
            log_path=self.eyeball_dir / LOGS_DIRNAME / f"terminal-{session_id}.log",
            cols=cols,
            rows=rows,
            env=env,
            clock=self._clock,
            reply_token=reply_token,
            keep=keep,
            label=label,
        )
        session.is_shell = argv is None
        self._sessions[session_id] = session
        return session

    def check_room(self) -> None:
        """Raises TooManySessions if `create` would, for callers that give
        something up for the new session first."""
        if len(self.live_sessions()) >= MAX_SESSIONS:
            raise TooManySessions(
                f"{MAX_SESSIONS} terminal sessions are already open. "
                "Close one before starting another."
            )

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def live_sessions(self) -> list[Session]:
        """Sessions whose child has not exited, for watchers that poll them.
        Some do so from another thread, so it looks through a copy."""
        return [s for s in list(self._sessions.values()) if s.exit_status is None]

    def list(self) -> list[dict]:
        return [
            {
                "id": s.id,
                "created_at": s.created_at,
                "exited": s.exit_status is not None,
                "exit_status": s.exit_status,
                "clients": s.client_count,
                "agent": session_agent(s),
                "foreground_agent": foreground_agent(s),
                "at_prompt": at_prompt(s),
                "label": s.label,
                "kept": s.keep,
            }
            for s in self._sessions.values()
        ]

    async def kill(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is not None:
            session.killed = True
            await session.close()

    async def close_all(self) -> None:
        """Ask every session to close, and let one failure not spare the rest.

        Concurrently, because the graces have to overlap: `close()` waits
        up to `KILL_GRACE_SECONDS` for a stubborn shell, and four of those
        in sequence is twenty seconds of an unresponsive Ctrl+C — long
        enough to invite the second Ctrl+C that `cli.py` catches, which
        skips the ASGI lifespan and therefore skips this entirely. Run
        together, the whole shutdown costs one grace.

        Sessions are popped out up front so a session that raises is still
        gone from `self._sessions` — nothing will ever retry it. That is
        why every `close()` is shielded by its own wrapper: without it, one
        unexpected `OSError` (or a reaper/`_finish()` race) would abort the
        gather and leave every later session, already forgotten by the
        registry, as a permanently orphaned live child. This does NOT
        guarantee the child actually died — `close()` itself already
        tolerates a process that won't go away — it only guarantees every
        session was asked.
        """
        sessions = list(self._sessions.values())
        self._sessions.clear()

        async def close_one(session: Session) -> None:
            try:
                await session.close()
            except Exception:
                logger.exception(
                    "terminal session %s failed to close cleanly; it may "
                    "still be running",
                    session.id,
                )

        # `return_exceptions=True` is belt-and-braces on top of the try
        # above: a `BaseException` (a cancellation arriving mid-shutdown)
        # is not caught there, and must still not stop the siblings from
        # being awaited.
        await asyncio.gather(
            *(close_one(session) for session in sessions),
            return_exceptions=True,
        )

    async def reap(self, asks: Callable[[Session], bool] = lambda _session: False) -> None:
        """Drop sessions nothing is holding open. `asks` says whether a
        question of Claude's may be open in one.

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
                if not session.keep and session.exited_at is not None and (
                    now - session.exited_at > EXITED_GRACE_SECONDS
                ):
                    self._sessions.pop(session_id, None)
                continue
            idle = now - max(session.last_output_at, session.last_used_at)
            if session.client_count > 0 or idle <= IDLE_SECONDS:
                continue
            # Looked at only now, as it reads /proc.
            waits = asks(session) or foreground_agent(session) is not None
            if not waits or idle > WAITING_IDLE_SECONDS:
                if self._sessions.pop(session_id, None) is None:
                    # Another concurrent reap() already claimed it.
                    continue
                # Ended by eyeball, as `kill` does: a reaped handoff tab
                # reads "closed", not as the command's own exit.
                session.killed = True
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
        # (ticket, session id, expiry, holder): the holder is the terminal
        # unlock token a remote ticket was issued under, None on loopback.
        self._issued: list[tuple[str, str, float, str | None]] = []

    def _sweep(self) -> None:
        """Remove expired tickets. Called by both issue and redeem."""
        now = self._clock()
        self._issued = [row for row in self._issued if row[2] > now]

    def issue(self, session_id: str, holder: str | None = None) -> str:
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
        self._issued.append((ticket, session_id, self._clock() + self.ttl, holder))
        return ticket

    def redeem_full(self, ticket: str) -> tuple[str, str | None] | None:
        """Spend a ticket: `(session id, holder)`, or None if it is not live."""
        self._sweep()
        if not ticket:
            return None
        for index, (candidate, session_id, _, holder) in enumerate(self._issued):
            # compare_digest over a dict lookup: the count is tiny and a
            # remote client controls this string.
            if secrets.compare_digest(candidate, ticket):
                del self._issued[index]
                return session_id, holder
        return None

    def redeem(self, ticket: str) -> str | None:
        redeemed = self.redeem_full(ticket)
        return None if redeemed is None else redeemed[0]
