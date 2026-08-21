# Browser Terminal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `eyeball serve --terminal`: a full interactive shell, running in the project root, driven from a drawer in the dashboard and reachable over the existing remote path.

**Architecture:** A new `terminal.py` owns PTY sessions the way `supervisor.py` owns service processes — spawn, fan-out, kill, and an explicit shutdown that does not leak children. Output reaches the browser over a WebSocket that is gated by a single-use ticket issued from an ordinary guarded HTTP route, because a WebSocket handshake cannot carry the `X-Eyeball-Dashboard` header that protects every other endpoint. The browser renders with xterm.js in a resizable bottom drawer that can collapse to a single row without ever resizing the PTY.

**Tech Stack:** Python 3.12+, `pty`/`termios`/`fcntl` from the standard library, FastAPI WebSockets (via `websockets`), React 19, `@xterm/xterm` + `@xterm/addon-fit`, pytest, vitest.

**Spec:** `docs/superpowers/specs/2026-08-21-browser-terminal-design.md`

## Global Constraints

- Python floor is 3.12 (`pyproject.toml`). `os.login_tty` requires 3.11+, so it is available.
- No new Python dependency beyond declaring `websockets>=13`, which uvicorn needs to serve a WebSocket at all.
- New frontend dependencies are exactly `@xterm/xterm` and `@xterm/addon-fit`. Package names are the `@xterm/` scoped ones, not the legacy unscoped `xterm`.
- `pyproject.toml` sets `filterwarnings = ["error::ResourceWarning", ...]`. **Every test must close every fd and reap every child**, or the suite fails on warnings rather than on assertions. Every test that starts a session must close the registry, in a `try/finally`.
- The shell's working directory is the project root — `eyeball_dir.parent` — never a service `cwd`, never `gitctx.repo_root`.
- `--terminal` is a CLI flag only. It must never become a `config.json` key: `config.DEFAULTS` stays untouched, so `PUT /api/config` keeps rejecting it.
- The PTY is never resized to fewer than 2 rows. Collapsing the drawer is a visual clip only.
- Comment style in this repo explains *why*, states what is **not** handled, and does not narrate the obvious. Match it.
- Run the Python suite with `uv run pytest` and the frontend suite with `npm test` from `web/`.

---

### Task 1: PTY session — spawn, echo, resize, kill

**Files:**
- Create: `src/eyeball/terminal.py`
- Test: `tests/test_terminal.py`

**Interfaces:**
- Consumes: `supervisor.KILL_GRACE_SECONDS`, `supervisor.LOGS_DIRNAME`
- Produces:
  - `terminal.Session` with `.id: str`, `.write(data: bytes) -> None`, `.set_winsize(cols: int, rows: int) -> None`, `.pid: int`, `.exit_status: int | None`, `async .close() -> int | None`
  - `terminal.start_session(session_id: str, argv: list[str], cwd: Path, log_path: Path, cols: int, rows: int) -> Session`
  - `terminal.KILL_GRACE_SECONDS`

- [ ] **Step 1: Write the failing test**

Create `tests/test_terminal.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.terminal'`

- [ ] **Step 3: Write minimal implementation**

Create `src/eyeball/terminal.py`:

```python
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
        os.close(master)
        os.close(slave)
        raise
    finally:
        # The parent's copy is dead weight; while it stays open the master
        # never reports EOF, so a child that exits would look alive.
        try:
            os.close(slave)
        except OSError:
            pass
    return Session(session_id, proc, master)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal.py -v`
Expected: PASS, 4 passed, no ResourceWarnings.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py tests/test_terminal.py
git commit -m "feat(terminal): PTY session with login_tty, resize, and a killing close"
```

---

### Task 2: Replay buffer, SIGWINCH nudge, slow-client eviction

**Files:**
- Modify: `src/eyeball/terminal.py`
- Test: `tests/test_terminal.py`

**Interfaces:**
- Consumes: `terminal.Session` from Task 1
- Produces: `Session.attach(cols, rows)` now replays recent output into the new client's queue before any live byte; `terminal.BUFFER_BYTES`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_terminal.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal.py -k "replay or evicted" -v`
Expected: FAIL — `AttributeError: 'Session' object has no attribute 'replay'`

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/terminal.py`, add the constant near `READ_CHUNK`:

```python
# One reattach's worth of context, not a log. Enough to repaint a large
# screen plus some history; the audit log on disk is the complete record.
BUFFER_BYTES = 256 * 1024
```

In `Session.__init__`, before `loop = asyncio.get_running_loop()`:

```python
        self._buffer = bytearray()
```

In `Session._fan_out`, before the loop over clients:

```python
        self._buffer += chunk
        if len(self._buffer) > BUFFER_BYTES:
            del self._buffer[: len(self._buffer) - BUFFER_BYTES]
```

Add to `Session`:

```python
    def replay(self) -> bytes:
        return bytes(self._buffer)
```

Replace `Session.attach` with:

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal.py -v`
Expected: PASS, 7 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py tests/test_terminal.py
git commit -m "feat(terminal): bounded replay buffer, SIGWINCH repaint, slow-client eviction"
```

---

### Task 3: Registry — ids, the session cap, audit logs, close_all

**Files:**
- Modify: `src/eyeball/terminal.py`
- Test: `tests/test_terminal.py`

**Interfaces:**
- Consumes: `terminal.start_session`, `terminal.Session`
- Produces:
  - `terminal.Registry(eyeball_dir: Path, argv: list[str] | None = None)` with `.create() -> Session`, `.get(session_id: str) -> Session | None`, `.list() -> list[dict]`, `async .kill(session_id: str) -> None`, `async .close_all() -> None`
  - `terminal.MAX_SESSIONS`, `terminal.LOG_CAP_BYTES`
  - `terminal.TooManySessions` (subclass of `eyeball.errors.Conflict`)
  - Session dict shape: `{"id": str, "created_at": str, "exited": bool, "exit_status": int | None, "clients": int}`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_terminal.py`:

```python
import stat

from eyeball.errors import Conflict


def _registry(tmp_path, argv=None):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir(exist_ok=True)
    return terminal.Registry(eyeball_dir, argv=argv)


def test_create_lists_and_kills(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            session = registry.create()
            assert len(session.id) == 12
            listed = registry.list()
            assert [s["id"] for s in listed] == [session.id]
            assert listed[0]["exited"] is False
            await registry.kill(session.id)
            assert registry.get(session.id) is None
            assert registry.list() == []
        finally:
            await registry.close_all()

    run(go())


def test_session_cap_refuses_the_fifth(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            for _ in range(terminal.MAX_SESSIONS):
                registry.create()
            with pytest.raises(Conflict):
                registry.create()
        finally:
            await registry.close_all()

    run(go())


def test_output_is_logged_0600_under_logs(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "echo audited"])
        try:
            session = registry.create()
            await read_until(session, b"audited")
            log = tmp_path / ".eyeball" / "logs" / f"terminal-{session.id}.log"
            assert b"audited" in log.read_bytes()
            assert stat.S_IMODE(log.stat().st_mode) == 0o600
        finally:
            await registry.close_all()

    run(go())


def test_close_all_leaves_no_children(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        pids = [registry.create().pid for _ in range(2)]
        await registry.close_all()
        for pid in pids:
            with pytest.raises(OSError):
                os.killpg(pid, 0)
        assert registry.list() == []

    run(go())


def test_shell_defaults_to_the_project_root(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "pwd"])
        try:
            session = registry.create()
            out = await read_until(session, str(tmp_path).encode())
            assert str(tmp_path).encode() in out
        finally:
            await registry.close_all()

    run(go())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal.py -k registry -v`
Expected: FAIL — `AttributeError: module 'eyeball.terminal' has no attribute 'Registry'`

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/terminal.py`, extend the imports and constants:

```python
import uuid
from datetime import datetime, timezone

from .errors import Conflict
from .supervisor import KILL_GRACE_SECONDS, LOGS_DIRNAME

MAX_SESSIONS = 4

# A terminal can emit output forever. The cap keeps one runaway `yes` from
# filling the disk; what it costs is the tail of a very long session, which
# is stated in the README rather than silently lost.
LOG_CAP_BYTES = 16 * 1024 * 1024
```

Give `Session` a log sink. In `Session.__init__`, add a parameter and field:

```python
    def __init__(
        self,
        session_id: str,
        proc: subprocess.Popen,
        master_fd: int,
        log_fd: int | None = None,
    ):
        ...
        self._log_fd = log_fd
        self._logged = 0
        self.created_at = datetime.now(timezone.utc).isoformat()
```

In `Session._fan_out`, after the buffer trim and before the client loop:

```python
        self._write_log(chunk)
```

Add to `Session`:

```python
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
        if len(chunk) > room:
            chunk = chunk[:room] + b"\n[eyeball: audit log capped at 16 MB]\n"
        try:
            os.write(self._log_fd, chunk)
        except OSError:
            self._log_fd = None
            return
        self._logged += len(chunk)
```

In `Session._detach_reader`, after closing the master fd, also close the log:

```python
        if self._log_fd is not None:
            try:
                os.close(self._log_fd)
            except OSError:
                pass
            self._log_fd = None
```

Give `start_session` the log fd — replace its `log_path` handling by opening the file 0600 from the first byte, the same discipline `remoteauth.load_or_create_token` uses:

```python
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
```

placed immediately before `master, slave = pty.openpty()`, with `os.close(log_fd)` added to the `except BaseException` cleanup, and `log_fd=log_fd` passed to `Session(...)`.

Append the registry:

```python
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


class Registry:
    """Every live terminal session, and the promise to kill them all.

    Sessions outlive the browser tab on purpose — that is what makes a
    Claude run started on a phone still there from a laptop. They do NOT
    outlive `eyeball serve`, and because each child is a session leader in
    its own process group, nothing but `close_all` makes that true.
    """

    def __init__(self, eyeball_dir: Path, argv: list[str] | None = None):
        self.eyeball_dir = Path(eyeball_dir)
        self.repo_root = self.eyeball_dir.parent
        self.argv = argv or default_argv()
        self._sessions: dict[str, Session] = {}

    def create(self, cols: int = 80, rows: int = 24) -> Session:
        live = [s for s in self._sessions.values() if s.exit_status is None]
        if len(live) >= MAX_SESSIONS:
            raise Conflict(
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
        sessions = list(self._sessions.values())
        self._sessions.clear()
        for session in sessions:
            await session.close()
```

Add to `Session`:

```python
    @property
    def client_count(self) -> int:
        return len(self._clients)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal.py -v`
Expected: PASS, 12 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py tests/test_terminal.py
git commit -m "feat(terminal): registry with a session cap, 0600 audit logs, and close_all"
```

---

### Task 4: Tickets

**Files:**
- Modify: `src/eyeball/terminal.py`
- Test: `tests/test_terminal.py`

**Interfaces:**
- Produces: `terminal.TicketBook(ttl: float = 10.0, clock=time.monotonic)` with `.issue(session_id: str) -> str` and `.redeem(ticket: str) -> str | None`; `terminal.TICKET_TTL_SECONDS`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_terminal.py`:

```python
def test_ticket_redeems_once_and_only_once():
    book = terminal.TicketBook()
    ticket = book.issue("session-a")
    assert book.redeem(ticket) == "session-a"
    assert book.redeem(ticket) is None


def test_ticket_expires():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    ticket = book.issue("session-a")
    now[0] += 10.1
    assert book.redeem(ticket) is None


def test_unknown_and_empty_tickets_are_refused():
    book = terminal.TicketBook()
    book.issue("session-a")
    assert book.redeem("not-a-ticket") is None
    assert book.redeem("") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal.py -k ticket -v`
Expected: FAIL — `AttributeError: module 'eyeball.terminal' has no attribute 'TicketBook'`

- [ ] **Step 3: Write minimal implementation**

Add to `src/eyeball/terminal.py` (with `import secrets` and `import time` at the top):

```python
TICKET_TTL_SECONDS = 10.0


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

    def issue(self, session_id: str) -> str:
        ticket = secrets.token_urlsafe(32)
        self._issued.append((ticket, session_id, self._clock() + self.ttl))
        return ticket

    def redeem(self, ticket: str) -> str | None:
        now = self._clock()
        self._issued = [row for row in self._issued if row[2] > now]
        if not ticket:
            return None
        for index, (candidate, session_id, _) in enumerate(self._issued):
            # compare_digest over a dict lookup: the count is tiny and a
            # remote client controls this string.
            if secrets.compare_digest(candidate, ticket):
                del self._issued[index]
                return session_id
        return None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal.py -v`
Expected: PASS, 15 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py tests/test_terminal.py
git commit -m "feat(terminal): single-use websocket tickets"
```

---

### Task 5: RemoteAuthMiddleware learns websocket scopes

**Files:**
- Modify: `src/eyeball/remoteauth.py:100-118`
- Test: `tests/test_remoteauth.py`

**Interfaces:**
- Consumes: existing `RemoteAuthMiddleware`
- Produces: same class, now refusing non-loopback websocket handshakes without the cookie, via `websocket.close` code 1008

- [ ] **Step 1: Write the failing test**

Append to `tests/test_remoteauth.py`:

```python
from starlette.websockets import WebSocketDisconnect


def _ws_app(token="sekret"):
    inner = FastAPI()

    @inner.websocket("/api/terminal/ws")
    async def socket(websocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    inner.add_middleware(remoteauth.RemoteAuthMiddleware, token=token)
    return inner


def test_loopback_websocket_is_untouched():
    with TestClient(_ws_app()) as client:
        with client.websocket_connect("/api/terminal/ws") as socket:
            assert socket.receive_text() == "open"


def test_remote_websocket_without_the_cookie_is_refused():
    # TestClient's default client address is "testclient", not loopback,
    # when `client` is overridden — the middleware trusts only 127.0.0.1
    # and ::1, so this exercises the remote branch.
    with TestClient(_ws_app(), client=("10.0.0.9", 5555)) as client:
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect("/api/terminal/ws"):
                pass
    assert caught.value.code == 1008


def test_remote_websocket_with_the_cookie_is_allowed():
    with TestClient(_ws_app(), client=("10.0.0.9", 5555)) as client:
        client.cookies.set(remoteauth.COOKIE, "sekret")
        with client.websocket_connect("/api/terminal/ws") as socket:
            assert socket.receive_text() == "open"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_remoteauth.py -k websocket -v`
Expected: FAIL — `test_remote_websocket_without_the_cookie_is_refused` connects successfully instead of raising, because the middleware returns early for every scope that is not `"http"`.

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/remoteauth.py`, replace the opening of `RemoteAuthMiddleware.__call__`:

```python
    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if client and client[0] in ("127.0.0.1", "::1"):
            await self.app(scope, receive, send)
            return
        if secrets.compare_digest(_cookie_value(scope), self._token_bytes):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # A websocket handshake has no 303 to be bounced with and no
            # login form to render: browsers surface neither. Refuse it as
            # a policy violation and let the page ask the human to log in.
            #
            # This branch is why the terminal is not the one unauthenticated
            # door in the house: without it every non-http scope sailed
            # past this layer untouched.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("path") == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        if scope.get("method") == "GET":
            await _respond(send, 303, [(b"location", LOGIN_PATH.encode())])
        else:
            await _respond(send, 401,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"remote access requires login")
```

Note the reordering: the `LOGIN_PATH` branch now sits after the cookie check, where it always did relative to the cookie, and the websocket refusal precedes it because `/login` is never a websocket path.

Also update the module docstring's second paragraph to say the layer covers http *and* websocket scopes.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_remoteauth.py -v`
Expected: PASS — all previous tests plus the three new ones.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/remoteauth.py tests/test_remoteauth.py
git commit -m "fix(remoteauth): guard websocket scopes, not just http"
```

---

### Task 6: HTTP routes and the `--terminal` gate

**Files:**
- Modify: `src/eyeball/api.py:337-360` (signature and state), `src/eyeball/api.py:488-504` (config GET)
- Test: `tests/test_terminal_api.py`

**Interfaces:**
- Consumes: `terminal.Registry`, `terminal.TicketBook`, `Conflict` handler already registered in `create_app`
- Produces:
  - `api.create_app(..., terminal: bool = False)`
  - `app.state.terminals: terminal.Registry | None`, `app.state.tickets: terminal.TicketBook | None`
  - `POST /api/terminal/sessions` → `{"id": str, ...}` (201)
  - `GET /api/terminal/sessions` → `{"sessions": [...]}`
  - `DELETE /api/terminal/sessions/{id}` → `{"ok": true}`
  - `POST /api/terminal/sessions/{id}/ticket` → `{"ticket": str, "expires_in": float}`
  - `GET /api/config` gains a response-only `"terminal": bool`

- [ ] **Step 1: Write the failing test**

Create `tests/test_terminal_api.py`:

```python
import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

# An interactive shell, not a `sleep`: Task 7's tests type into this and
# read back what it echoes.
SHELL = ["/bin/sh"]


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def app(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True)
    built.state.terminals.argv = SHELL
    return built


@pytest.fixture
def client(app):
    with TestClient(app, headers=DASHBOARD) as started:
        yield started


def test_routes_absent_without_the_flag(eyeball_dir):
    with TestClient(api.create_app(eyeball_dir), headers=DASHBOARD) as client:
        assert client.get("/api/terminal/sessions").status_code == 404
        assert client.get("/api/config").json()["terminal"] is False


def test_config_reports_the_flag_and_still_refuses_it_on_put(client):
    assert client.get("/api/config").json()["terminal"] is True
    saved = client.put("/api/config", json={"base_url": "http://x"}).json()
    assert "terminal" not in saved


def test_create_list_and_delete(client):
    created = client.post("/api/terminal/sessions")
    assert created.status_code == 201
    session_id = created.json()["id"]
    assert [s["id"] for s in client.get("/api/terminal/sessions").json()["sessions"]] == [session_id]
    assert client.delete(f"/api/terminal/sessions/{session_id}").status_code == 200
    assert client.get("/api/terminal/sessions").json()["sessions"] == []


def test_a_drive_by_page_cannot_open_a_session(app):
    with TestClient(app) as no_header:
        assert no_header.post("/api/terminal/sessions").status_code == 403


def test_a_drive_by_page_cannot_get_a_ticket(app):
    with TestClient(app, headers=DASHBOARD) as client:
        session_id = client.post("/api/terminal/sessions").json()["id"]
    with TestClient(app) as no_header:
        refused = no_header.post(f"/api/terminal/sessions/{session_id}/ticket")
    assert refused.status_code == 403


def test_ticket_for_an_unknown_session_is_404(client):
    assert client.post("/api/terminal/sessions/nope/ticket").status_code == 404


def test_the_cap_is_a_409(client):
    for _ in range(4):
        assert client.post("/api/terminal/sessions").status_code == 201
    assert client.post("/api/terminal/sessions").status_code == 409
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal_api.py -v`
Expected: FAIL — `TypeError: create_app() got an unexpected keyword argument 'terminal'`

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/api.py`, add `terminal as terminal_mod` to the `from . import (...)` block.

Change the signature:

```python
def create_app(
    eyeball_dir: Path,
    supervisor=None,
    live_ports=None,
    screener=None,
    home: Path | None = None,
    remote_token: str | None = None,
    terminal: bool = False,
) -> FastAPI:
```

Build the app with a lifespan that keeps the shutdown promise:

```python
    @asynccontextmanager
    async def lifespan(built: FastAPI):
        yield
        registry = getattr(built.state, "terminals", None)
        if registry is not None:
            # Each session leads its own process group, so nothing else
            # brings these down — not uvicorn's shutdown, not the exit of
            # this process.
            await registry.close_all()

    app = FastAPI(title="Eyeball Tracker", lifespan=lifespan)
```

with `from contextlib import asynccontextmanager` added to the imports.

After the screener block, add:

```python
    app.state.terminals = terminal_mod.Registry(eyeball_dir) if terminal else None
    app.state.tickets = terminal_mod.TicketBook() if terminal else None
```

In `get_config`, before the return:

```python
        # Response-only, and deliberately not a `config.DEFAULTS` key: the
        # dashboard needs to know whether to render the drawer, but the
        # capability to spawn shells must not be switchable by an HTTP
        # request. `ConfigBody` has no such field, so PUT still refuses it.
        values["terminal"] = app.state.terminals is not None
```

Then, guarded by the flag, register the routes just before `_mount_static(app)`:

```python
    if terminal:
        terminals = app.state.terminals
        tickets = app.state.tickets

        def _require_session(session_id: str) -> terminal_mod.Session:
            session = terminals.get(session_id)
            if session is None:
                raise NotFound(f"no terminal session {session_id!r}")
            return session

        @app.post(
            "/api/terminal/sessions",
            status_code=201,
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def open_session():
            session = terminals.create()
            return {
                "id": session.id,
                "created_at": session.created_at,
                "exited": False,
                "exit_status": None,
                "clients": 0,
            }

        @app.get(
            "/api/terminal/sessions",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def list_sessions():
            return {"sessions": terminals.list()}

        @app.delete(
            "/api/terminal/sessions/{session_id}",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def close_session(session_id: str):
            _require_session(session_id)
            await terminals.kill(session_id)
            return {"ok": True}

        @app.post(
            "/api/terminal/sessions/{session_id}/ticket",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def issue_ticket(session_id: str):
            _require_session(session_id)
            return {
                "ticket": tickets.issue(session_id),
                "expires_in": tickets.ttl,
            }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal_api.py tests/test_api.py -v`
Expected: PASS — the new file plus every existing api test still green.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py tests/test_terminal_api.py
git commit -m "feat(api): terminal session routes behind an explicit flag"
```

---

### Task 7: The websocket endpoint

**Files:**
- Modify: `src/eyeball/api.py` (inside the `if terminal:` block from Task 6)
- Test: `tests/test_terminal_api.py`

**Interfaces:**
- Consumes: `terminal.Registry`, `terminal.TicketBook`, `Session.attach/detach/write/set_winsize`
- Produces: `WS /api/terminal/ws?ticket=…`; binary frames are raw PTY bytes both ways; text frames are JSON — `{"resize": {"cols": int, "rows": int}}` up, `{"exit": {"status": int | None}}` down

- [ ] **Step 1: Write the failing test**

Append to `tests/test_terminal_api.py`:

```python
import json

from starlette.websockets import WebSocketDisconnect


def _read_until(socket, needle: bytes, tries: int = 200) -> bytes:
    seen = bytearray()
    for _ in range(tries):
        message = socket.receive()
        if "bytes" in message and message["bytes"] is not None:
            seen += message["bytes"]
            if needle in seen:
                return bytes(seen)
    raise AssertionError(f"never saw {needle!r}; saw {bytes(seen)!r}")


def test_attach_echoes_what_is_typed(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    client.app.state.terminals.get(session_id)  # sanity: it exists
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"echo round-trip\n")
        assert b"round-trip" in _read_until(socket, b"round-trip")


def test_a_ticket_works_exactly_once(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}"):
        pass
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}"):
            pass
    assert caught.value.code == 1008


def test_no_ticket_is_refused(client):
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect("/api/terminal/ws"):
            pass
    assert caught.value.code == 1008


def test_a_foreign_origin_is_refused(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(
            f"/api/terminal/ws?ticket={ticket}",
            headers={"origin": "https://evil.example"},
        ):
            pass
    assert caught.value.code == 1008


def test_resize_reaches_the_child(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_text(json.dumps({"resize": {"cols": 111, "rows": 33}}))
        socket.send_bytes(b"stty size\n")
        assert b"33 111" in _read_until(socket, b"33 111")


def test_exit_frame_then_close(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"exit 3\n")
        for _ in range(200):
            message = socket.receive()
            if "text" in message and message["text"]:
                assert json.loads(message["text"])["exit"]["status"] == 3
                return
        raise AssertionError("no exit frame arrived")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal_api.py -k "ticket or origin or resize or echoes or exit_frame" -v`
Expected: FAIL — the websocket route does not exist, so every connect raises with code 403 rather than 1008.

- [ ] **Step 3: Write minimal implementation**

Add `WebSocket`, `WebSocketDisconnect` to the FastAPI imports in `api.py`, and add this inside the `if terminal:` block:

```python
        def _origin_ok(socket: WebSocket) -> bool:
            """Refuse a handshake whose Origin is not our own host.

            Defence in depth behind the ticket, not the primary lock: a
            page that cannot obtain a ticket has nothing to send anyway.
            A missing Origin is allowed — non-browser clients (curl, a
            test) send none, and they are not the threat this guards.
            """
            origin = socket.headers.get("origin")
            if not origin:
                return True
            host = socket.headers.get("host", "")
            return urlsplit(origin).netloc == host

        @app.websocket("/api/terminal/ws")
        async def terminal_socket(socket: WebSocket, ticket: str = ""):
            session_id = tickets.redeem(ticket)
            if session_id is None or not _origin_ok(socket):
                # 1008 policy violation, before accept: an unaccepted
                # socket tells a drive-by page nothing about which of the
                # two checks it failed.
                await socket.close(code=1008)
                return
            session = terminals.get(session_id)
            if session is None:
                await socket.close(code=1008)
                return

            await socket.accept()
            client = session.attach(80, 24)
            session.apply_client_size()

            async def pump_out():
                while client.alive:
                    chunk = await client.queue.get()
                    await socket.send_bytes(chunk)

            async def wait_for_exit():
                await session.exited.wait()
                # Drain first: the last output of a session is usually the
                # most interesting part of it.
                while not client.queue.empty():
                    await socket.send_bytes(client.queue.get_nowait())
                await socket.send_text(
                    json.dumps({"exit": {"status": session.exit_status}})
                )

            outbound = asyncio.create_task(pump_out())
            watcher = asyncio.create_task(wait_for_exit())
            try:
                while True:
                    message = await socket.receive()
                    if message["type"] == "websocket.disconnect":
                        break
                    if message.get("bytes"):
                        session.write(message["bytes"])
                    elif message.get("text"):
                        control = json.loads(message["text"])
                        size = control.get("resize")
                        if size:
                            client.cols = int(size["cols"])
                            client.rows = int(size["rows"])
                            session.apply_client_size()
                    if watcher.done():
                        break
            except (WebSocketDisconnect, json.JSONDecodeError, KeyError, ValueError):
                pass
            finally:
                outbound.cancel()
                watcher.cancel()
                session.detach(client)
```

`apply_client_size` is new, and belongs on `Session` rather than in the route because it is a property of the session, not of the transport. Add to `terminal.py`:

```python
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
```

Add `import json` (already present in `api.py`), `import asyncio` (already present), and `from urllib.parse import urlsplit` to `api.py`'s imports.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal_api.py -v`
Expected: PASS, 13 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py src/eyeball/terminal.py tests/test_terminal_api.py
git commit -m "feat(api): ticketed websocket attach with origin check and size negotiation"
```

---

### Task 8: `--terminal` on serve, and the `websockets` dependency

**Files:**
- Modify: `src/eyeball/cli.py:16-20` (argument), `src/eyeball/cli.py:197-205` (create_app call), `pyproject.toml`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `api.create_app(..., terminal=...)`
- Produces: `eyeball serve --terminal`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_cli.py`:

```python
def test_terminal_flag_defaults_off():
    parser = cli._build_parser()
    assert parser.parse_args(["serve"]).terminal is False
    assert parser.parse_args(["serve", "--terminal"]).terminal is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli.py -k terminal -v`
Expected: FAIL — `AttributeError: 'Namespace' object has no attribute 'terminal'`

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/cli.py`, next to the other `serve` arguments:

```python
    serve.add_argument(
        "--terminal",
        action="store_true",
        help="expose a shell in the dashboard drawer (off by default)",
    )
```

and pass it through:

```python
    dashboard_app = api.create_app(
        eyeball_dir,
        live_ports=(port, preview_port),
        screener=screener,
        remote_token=remote_token,
        terminal=args.terminal,
    )
```

After the existing `print` lines for the dashboard and preview URLs, add:

```python
    if args.terminal:
        print("terminal:            enabled (shell in the dashboard drawer)")
```

In `pyproject.toml`, add to `dependencies`:

```toml
    "websockets>=13",
```

uvicorn cannot serve a WebSocket without a ws implementation and the base install ships none, so this is a real runtime dependency, not a dev convenience. Task 11 says so in the README.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli.py -v && uv sync`
Expected: PASS, and `uv sync` resolves `websockets`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py pyproject.toml uv.lock
git commit -m "feat(serve): --terminal flag, off by default"
```

---

### Task 9: Frontend protocol client

**Files:**
- Create: `web/src/lib/terminal.ts`, `web/src/lib/terminal.test.ts`
- Modify: `web/src/types.ts` (add `terminal` to `Config`, add `TerminalSession`)

**Interfaces:**
- Consumes: `lib/api.ts`'s `DASHBOARD_HEADERS` convention (re-declared locally, since it is not exported)
- Produces:
  - `openSession(): Promise<TerminalSession>`, `listSessions(): Promise<TerminalSession[]>`, `closeSession(id: string): Promise<void>`, `ticketFor(id: string): Promise<string>`
  - `wsUrl(ticket: string): string`
  - `decodeDown(event: MessageEvent): Down` where `Down = {kind:'bytes', data: ArrayBuffer} | {kind:'exit', status: number|null} | {kind:'ignored'}`
  - `encodeResize(cols: number, rows: number): string`
  - `debounce<T extends unknown[]>(fn: (...args: T) => void, wait: number): (...args: T) => void`
  - `peekOffset(cursorY: number, rowHeight: number): number`

- [ ] **Step 1: Write the failing test**

Create `web/src/lib/terminal.test.ts`:

```ts
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { debounce, decodeDown, encodeResize, peekOffset, wsUrl } from './terminal'

describe('decodeDown', () => {
  it('reads an exit frame', () => {
    const event = { data: JSON.stringify({ exit: { status: 3 } }) } as MessageEvent
    expect(decodeDown(event)).toEqual({ kind: 'exit', status: 3 })
  })

  it('passes binary through untouched', () => {
    const buffer = new ArrayBuffer(4)
    expect(decodeDown({ data: buffer } as MessageEvent)).toEqual({ kind: 'bytes', data: buffer })
  })

  it('ignores text that is not JSON rather than throwing', () => {
    expect(decodeDown({ data: 'not json' } as MessageEvent)).toEqual({ kind: 'ignored' })
  })
})

describe('encodeResize', () => {
  it('is the control frame the server parses', () => {
    expect(JSON.parse(encodeResize(100, 30))).toEqual({ resize: { cols: 100, rows: 30 } })
  })
})

describe('wsUrl', () => {
  it('follows the page protocol so https gives wss', () => {
    expect(wsUrl('abc', 'https://box.tailnet.ts.net:7317')).toBe(
      'wss://box.tailnet.ts.net:7317/api/terminal/ws?ticket=abc',
    )
    expect(wsUrl('a b', 'http://localhost:7317')).toBe(
      'ws://localhost:7317/api/terminal/ws?ticket=a%20b',
    )
  })
})

describe('debounce', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('fires once, with the last arguments', () => {
    const spy = vi.fn()
    const send = debounce(spy, 100)
    send(80, 24)
    send(100, 30)
    vi.advanceTimersByTime(99)
    expect(spy).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(spy).toHaveBeenCalledExactlyOnceWith(100, 30)
  })
})

describe('peekOffset', () => {
  it('scrolls the cursor row to the top of a one-row window', () => {
    expect(peekOffset(0, 17)).toBe(0)
    expect(peekOffset(12, 17)).toBe(-204)
  })

  it('never scrolls past the start', () => {
    expect(peekOffset(-3, 17)).toBe(0)
  })
})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npm test -- terminal`
Expected: FAIL — cannot resolve `./terminal`

- [ ] **Step 3: Write minimal implementation**

Create `web/src/lib/terminal.ts`:

```ts
import type { TerminalSession } from '../types'

const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.json() as Promise<T>
}

export async function openSession(): Promise<TerminalSession> {
  return json(await fetch('/api/terminal/sessions', { method: 'POST', headers: DASHBOARD_HEADERS }))
}

export async function listSessions(): Promise<TerminalSession[]> {
  const body = await json<{ sessions: TerminalSession[] }>(
    await fetch('/api/terminal/sessions', { headers: DASHBOARD_HEADERS }),
  )
  return body.sessions
}

export async function closeSession(id: string): Promise<void> {
  await json(await fetch(`/api/terminal/sessions/${id}`, {
    method: 'DELETE', headers: DASHBOARD_HEADERS,
  }))
}

/** A ticket is single-use and lives about ten seconds.
 *
 * Fetch one immediately before opening the socket, never ahead of time —
 * it is the only thing standing between a page you happen to have open and
 * this shell, and the shortness is the point. */
export async function ticketFor(id: string): Promise<string> {
  const body = await json<{ ticket: string }>(
    await fetch(`/api/terminal/sessions/${id}/ticket`, {
      method: 'POST', headers: DASHBOARD_HEADERS,
    }),
  )
  return body.ticket
}

export function wsUrl(ticket: string, origin: string = window.location.origin): string {
  const url = new URL(origin)
  const scheme = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${url.host}/api/terminal/ws?ticket=${encodeURIComponent(ticket)}`
}

export type Down =
  | { kind: 'bytes'; data: ArrayBuffer }
  | { kind: 'exit'; status: number | null }
  | { kind: 'ignored' }

export function decodeDown(event: MessageEvent): Down {
  if (typeof event.data !== 'string') return { kind: 'bytes', data: event.data as ArrayBuffer }
  try {
    const parsed = JSON.parse(event.data)
    if (parsed?.exit) return { kind: 'exit', status: parsed.exit.status ?? null }
  } catch {
    // A control frame we cannot read is not worth tearing the session
    // down for; the bytes channel is what carries the session's meaning.
  }
  return { kind: 'ignored' }
}

export function encodeResize(cols: number, rows: number): string {
  return JSON.stringify({ resize: { cols, rows } })
}

export function debounce<T extends unknown[]>(fn: (...args: T) => void, wait: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  return (...args: T) => {
    if (timer !== undefined) clearTimeout(timer)
    timer = setTimeout(() => fn(...args), wait)
  }
}

/** How far to translate the terminal so one row shows the cursor's row.
 *
 * The collapsed drawer is a clip over a full-size terminal, never a
 * one-row pty: telling a running Claude session it is one row tall would
 * destroy the layout being peeked at. */
export function peekOffset(cursorY: number, rowHeight: number): number {
  return -Math.max(cursorY, 0) * rowHeight
}
```

In `web/src/types.ts`, add `terminal: boolean` to `Config` and:

```ts
export interface TerminalSession {
  id: string
  created_at: string
  exited: boolean
  exit_status: number | null
  clients: number
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npm test -- terminal`
Expected: PASS, 9 tests.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/terminal.ts web/src/lib/terminal.test.ts web/src/types.ts
git commit -m "feat(web): terminal protocol client"
```

---

### Task 10: The drawer

**Files:**
- Create: `web/src/components/TerminalDrawer.tsx`
- Modify: `web/src/App.tsx` (render the drawer), `web/src/styles.css`, `web/package.json`
- Test: manual, per the checklist in Step 4 — jsdom cannot render xterm, so the logic worth testing already lives in `lib/terminal.ts`

**Interfaces:**
- Consumes: everything exported from `lib/terminal.ts`, `Config.terminal`
- Produces: `<TerminalDrawer enabled={boolean} />`

- [ ] **Step 1: Install the dependencies**

```bash
cd web && npm install @xterm/xterm @xterm/addon-fit
```

- [ ] **Step 2: Write the component**

Create `web/src/components/TerminalDrawer.tsx`:

```tsx
import { useCallback, useEffect, useRef, useState } from 'react'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import {
  closeSession, debounce, decodeDown, encodeResize, listSessions,
  openSession, peekOffset, ticketFor, wsUrl,
} from '../lib/terminal'
import type { TerminalSession } from '../types'

const HEIGHT_KEY = 'eyeball.terminal.height'
const DEFAULT_HEIGHT = 320
const MIN_HEIGHT = 120
const PHONE_WIDTH = 700

// Same reasoning as ServicesStrip's readCollapsed: localStorage throws
// rather than returning null in some privacy modes, and this runs during
// render with no error boundary above it.
function readHeight(): number {
  try {
    const stored = Number(window.localStorage.getItem(HEIGHT_KEY))
    return Number.isFinite(stored) && stored >= MIN_HEIGHT ? stored : DEFAULT_HEIGHT
  } catch {
    return DEFAULT_HEIGHT
  }
}

function writeHeight(height: number) {
  try {
    window.localStorage.setItem(HEIGHT_KEY, String(height))
  } catch {
    // Nothing to do — the drawer just forgets its size this session.
  }
}

export function TerminalDrawer({ enabled }: { enabled: boolean }) {
  const [open, setOpen] = useState(false)
  const [peek, setPeek] = useState(false)
  const [height, setHeight] = useState(readHeight)
  const [sessions, setSessions] = useState<TerminalSession[]>([])
  const [activeId, setActiveId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [offset, setOffset] = useState(0)

  const hostRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitRef = useRef<FitAddon | null>(null)
  const socketRef = useRef<WebSocket | null>(null)

  const attach = useCallback(async (id: string) => {
    socketRef.current?.close()
    const term = termRef.current
    if (!term) return
    term.reset()
    // Fetched here rather than kept around: a ticket is single-use and
    // expires in ten seconds, which is the whole reason it is safe to put
    // in a URL.
    const ticket = await ticketFor(id)
    const socket = new WebSocket(wsUrl(ticket))
    socket.binaryType = 'arraybuffer'
    socketRef.current = socket
    socket.onopen = () => {
      fitRef.current?.fit()
      socket.send(encodeResize(term.cols, term.rows))
    }
    socket.onmessage = event => {
      const frame = decodeDown(event)
      if (frame.kind === 'bytes') term.write(new Uint8Array(frame.data))
      else if (frame.kind === 'exit') {
        term.write(`\r\n[session exited with status ${frame.status ?? '?'}]\r\n`)
        listSessions().then(setSessions).catch(() => {})
      }
    }
    socket.onerror = () => setError('terminal connection failed')
  }, [])

  // One terminal instance for the drawer, reused across sessions: xterm
  // owns a canvas and a hidden textarea, and rebuilding it per tab would
  // steal focus and drop keystrokes mid-command.
  useEffect(() => {
    if (!open || !hostRef.current || termRef.current) return
    const term = new Terminal({
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      fontSize: 13,
      theme: { background: '#12141a' },
      scrollback: 5000,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(hostRef.current)
    fit.fit()
    term.onData(data => socketRef.current?.send(new TextEncoder().encode(data)))
    term.onCursorMove(() => {
      const rowHeight = hostRef.current
        ? hostRef.current.clientHeight / Math.max(term.rows, 1)
        : 0
      setOffset(peekOffset(term.buffer.active.cursorY, rowHeight))
    })
    termRef.current = term
    fitRef.current = fit
    return () => {
      socketRef.current?.close()
      term.dispose()
      termRef.current = null
      fitRef.current = null
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    listSessions()
      .then(async existing => {
        setSessions(existing)
        const live = existing.filter(s => !s.exited)
        const target = live.length > 0 ? live[live.length - 1] : await openSession()
        if (live.length === 0) setSessions(current => [...current, target])
        setActiveId(target.id)
      })
      .catch(e => setError(e instanceof Error ? e.message : 'could not open a terminal'))
  }, [open])

  useEffect(() => {
    if (open && activeId) attach(activeId).catch(() => setError('could not attach'))
  }, [open, activeId, attach])

  // Resizing the drawer resizes the pty — but collapsing to the peek row
  // must not, so the fit is skipped while peeking.
  useEffect(() => {
    if (!open || peek) return
    const send = debounce((cols: number, rows: number) => {
      socketRef.current?.send(encodeResize(cols, rows))
    }, 100)
    const onResize = () => {
      fitRef.current?.fit()
      const term = termRef.current
      if (term) send(term.cols, term.rows)
    }
    onResize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [open, peek, height])

  const startDrag = (event: React.PointerEvent) => {
    const startY = event.clientY
    const startHeight = height
    const move = (moved: PointerEvent) => {
      const next = Math.min(
        Math.max(startHeight + (startY - moved.clientY), MIN_HEIGHT),
        window.innerHeight * 0.8,
      )
      setHeight(next)
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      setHeight(current => { writeHeight(current); return current })
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
  }

  const send = (data: string) => socketRef.current?.send(new TextEncoder().encode(data))

  if (!enabled) return null
  if (!open) {
    return (
      <button className="terminal-open" onClick={() => setOpen(true)}>
        ⌨ terminal
      </button>
    )
  }

  const phone = window.innerWidth < PHONE_WIDTH
  const bodyHeight = peek ? 'var(--terminal-row)' : phone ? '70vh' : `${height}px`

  return (
    <section className="terminal-drawer" style={{ height: bodyHeight }}>
      <div className="terminal-grip" onPointerDown={startDrag} />
      <div className="terminal-bar">
        {sessions.filter(s => !s.exited).map(session => (
          <button
            key={session.id}
            className={session.id === activeId ? 'terminal-tab is-active' : 'terminal-tab'}
            onClick={() => setActiveId(session.id)}
          >
            {session.id.slice(0, 6)}
            <span
              className="terminal-tab-close"
              onClick={async event => {
                event.stopPropagation()
                await closeSession(session.id)
                setSessions(await listSessions())
              }}
            >×</span>
          </button>
        ))}
        <button
          className="terminal-tab"
          onClick={async () => {
            const created = await openSession()
            setSessions(await listSessions())
            setActiveId(created.id)
          }}
        >+</button>
        <span className="terminal-spacer" />
        <button className="terminal-icon" onClick={() => setPeek(!peek)}>
          {peek ? '▴' : '▾'}
        </button>
        <button className="terminal-icon" onClick={() => setOpen(false)}>×</button>
      </div>
      {error && <p className="terminal-error">{error}</p>}
      <div className="terminal-clip" data-peek={peek ? 'yes' : 'no'}>
        <div
          className="terminal-host"
          ref={hostRef}
          style={{ transform: peek ? `translateY(${offset}px)` : undefined }}
        />
      </div>
      {phone && (
        <div className="terminal-keys">
          <button onClick={() => send('\x1b')}>esc</button>
          <button onClick={() => send('\t')}>tab</button>
          <button onClick={() => send('\x03')}>^C</button>
          <button onClick={() => send('\x1b[A')}>↑</button>
          <button onClick={() => send('\x1b[B')}>↓</button>
        </div>
      )}
    </section>
  )
}
```

- [ ] **Step 3: Wire it into the app and style it**

In `web/src/App.tsx`, import the drawer and render it as the last child of `<div className="app">`, after `</main>`:

```tsx
      <TerminalDrawer enabled={config?.terminal === true} />
```

Append to `web/src/styles.css`:

```css
:root { --terminal-row: 20px; }

.terminal-open { position: fixed; right: 16px; bottom: 12px; z-index: 20;
  background: var(--bg-rail); border: 1px solid var(--line); border-radius: 6px;
  color: var(--muted); font-size: 12px; padding: 5px 10px; cursor: pointer; }

.terminal-drawer { position: fixed; left: 0; right: 0; bottom: 0; z-index: 20;
  display: flex; flex-direction: column; background: #12141a;
  border-top: 1px solid var(--line); }
.terminal-grip { height: 6px; cursor: ns-resize; background: transparent; }
.terminal-grip:hover { background: var(--line); }
.terminal-bar { display: flex; align-items: center; gap: 6px; padding: 0 8px 4px; }
.terminal-tab { background: transparent; border: 1px solid var(--line);
  border-radius: 4px; color: var(--muted); font-family: var(--mono);
  font-size: 11px; padding: 2px 8px; cursor: pointer; }
.terminal-tab.is-active { color: var(--text); border-color: var(--text); }
.terminal-tab-close { margin-left: 6px; opacity: .6; }
.terminal-spacer { flex: 1; }
.terminal-icon { background: transparent; border: none; color: var(--muted);
  cursor: pointer; font-size: 13px; padding: 2px 6px; }
.terminal-error { color: var(--fail); font-size: 12px; margin: 0 10px 4px; }

/* The peek state clips a full-size terminal to one row; it never resizes
   the pty, which would wreck the layout of whatever is being peeked at. */
.terminal-clip { flex: 1; overflow: hidden; padding: 0 8px 8px; }
.terminal-clip[data-peek="yes"] { flex: 0 0 var(--terminal-row); overflow: hidden; }
.terminal-host { height: 100%; }
.terminal-clip[data-peek="yes"] .terminal-host { height: 400px; }

.terminal-keys { display: flex; gap: 6px; padding: 6px 8px;
  border-top: 1px solid var(--line); }
.terminal-keys button { flex: 1; background: var(--bg-rail);
  border: 1px solid var(--line); border-radius: 4px; color: var(--text);
  font-family: var(--mono); font-size: 12px; padding: 8px 0; }
```

- [ ] **Step 4: Pin the hotkey behaviour with a test**

The spec requires this be a test rather than an assumption, and it can be:
extract the predicate out of `App.tsx`'s key handler, where it is currently
an inline `tagName` check, and test it directly. That also stops the
dashboard's `j`/`k`/`p` shortcuts depending on an xterm implementation
detail — today xterm's input surface is a `<textarea>`, but nothing in the
dashboard should break if that changes.

Create `web/src/lib/hotkeys.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { isTypingTarget } from './hotkeys'

function element(tag: string, parentClass?: string): HTMLElement {
  const node = document.createElement(tag)
  if (parentClass) {
    const parent = document.createElement('div')
    parent.className = parentClass
    parent.appendChild(node)
  }
  return node
}

describe('isTypingTarget', () => {
  it('is true for form fields', () => {
    expect(isTypingTarget(element('input'))).toBe(true)
    expect(isTypingTarget(element('textarea'))).toBe(true)
  })

  it('is true for anything inside the terminal drawer', () => {
    expect(isTypingTarget(element('div', 'terminal-drawer'))).toBe(true)
  })

  it('is false for the page at large', () => {
    expect(isTypingTarget(element('div'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})
```

Create `web/src/lib/hotkeys.ts`:

```ts
/** Whether a keystroke belongs to whatever the human is typing into.
 *
 * The dashboard's j/k/p/f/o shortcuts are single letters, so anywhere text
 * is being entered has to opt out of them. The terminal drawer is checked
 * by container rather than by tag: xterm's input surface happens to be a
 * textarea today, and a shortcut stealing a keystroke from a live shell is
 * not a bug worth inheriting from an implementation detail. */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') return true
  return target.closest('.terminal-drawer') !== null
}
```

In `web/src/App.tsx`, import it and replace the first two lines of `onKey`:

```tsx
    function onKey(event: KeyboardEvent) {
      if (isTypingTarget(event.target)) return
```

Run: `cd web && npm test -- hotkeys`
Expected: PASS, 4 tests.

- [ ] **Step 5: Verify by hand**

Run: `cd web && npm run build && npm run lint && npm test`, then from the repo root `uv run eyeball serve --terminal` and check, in order:

1. The `⌨ terminal` button appears; without `--terminal` it does not.
2. Clicking it opens a drawer with a live shell in the project root — `pwd` prints the directory holding `.eyeball/`.
3. `claude` starts and its TUI renders and accepts input.
4. Dragging the grip resizes the drawer, and `stty size` afterwards reports the new size.
5. Collapsing shows one row — the Claude input line during a session, the prompt line in a bare shell — and typing still reaches it.
6. Reloading the page reattaches to the same session with its scrollback, and a running `claude` is undisturbed.
7. `j`/`k`/`p` typed into the terminal go to the shell, not to the queue.
8. With `--host 0.0.0.0`, the same works from a phone over the tunnel after logging in, and the key bar sends Esc and Ctrl-C.

- [ ] **Step 6: Commit**

```bash
git add web/src/components/TerminalDrawer.tsx web/src/lib/hotkeys.ts web/src/lib/hotkeys.test.ts web/src/App.tsx web/src/styles.css web/package.json web/package-lock.json
git commit -m "feat(web): terminal drawer with peek row, drag resize, and a phone key bar"
```

---

### Task 11: Reaping idle and exited sessions

**Files:**
- Modify: `src/eyeball/terminal.py`, `src/eyeball/api.py` (the two session routes)
- Test: `tests/test_terminal.py`

**Interfaces:**
- Consumes: `terminal.Registry`, `terminal.Session`
- Produces: `terminal.Registry(eyeball_dir, argv=None, clock=time.monotonic)`, `async Registry.reap() -> None`, `Session.last_output_at: float`, `terminal.IDLE_SECONDS`, `terminal.EXITED_GRACE_SECONDS`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_terminal.py`:

```python
def test_an_idle_detached_session_is_reaped(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "sleep 60"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            now[0] += terminal.IDLE_SECONDS + 1
            await registry.reap()
            assert registry.list() == []
            assert session.exit_status is not None
        finally:
            await registry.close_all()

    run(go())


def test_an_attached_session_is_never_reaped(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "sleep 60"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            watcher = session.attach(80, 24)
            now[0] += terminal.IDLE_SECONDS + 1
            await registry.reap()
            assert [s["id"] for s in registry.list()] == [session.id]
            session.detach(watcher)
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_session_lingers_then_goes(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "exit 7"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            await registry.reap()
            # Still listed: the browser has to be able to show how it ended.
            assert registry.list()[0]["exit_status"] == 7
            now[0] += terminal.EXITED_GRACE_SECONDS + 1
            await registry.reap()
            assert registry.list() == []
        finally:
            await registry.close_all()

    run(go())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_terminal.py -k reap -v`
Expected: FAIL — `TypeError: Registry.__init__() got an unexpected keyword argument 'clock'`

- [ ] **Step 3: Write minimal implementation**

In `src/eyeball/terminal.py`, add the constants beside `MAX_SESSIONS`:

```python
# A session nobody is watching and nothing is writing to is a shell held
# open by nothing. Eight hours is long enough that "start Claude, go to
# lunch, come back from a phone" never trips it.
IDLE_SECONDS = 8 * 60 * 60

# How long a finished session stays listed so the drawer can show how it
# ended. Its child is already gone; this is bookkeeping, not a process.
EXITED_GRACE_SECONDS = 60.0
```

Give `Session` the clock and the timestamp. In `__init__`, add a `clock=time.monotonic` parameter, then:

```python
        self._clock = clock
        self.last_output_at = clock()
        self.exited_at: float | None = None
```

In `_fan_out`, as the first line:

```python
        self.last_output_at = self._clock()
```

In `_finish`, immediately after `self.exit_status = status`:

```python
        self.exited_at = self._clock()
```

Thread the clock through `start_session` — add `clock=time.monotonic` to its signature and pass `clock=clock` to `Session(...)`.

In `Registry.__init__`, add `clock=time.monotonic`, store it as `self._clock`, and pass `clock=self._clock` in the `start_session` call.

Add to `Registry`:

```python
    async def reap(self) -> None:
        """Drop sessions nothing is holding open.

        Called from the session routes rather than from a timer, and the
        honest consequence is that a session nobody ever asks about again
        lives until `serve` exits. That is acceptable only because
        `close_all` is unconditional: the worst case is a shell that sits
        idle for the life of the process, not one that outlives it.
        """
        now = self._clock()
        for session_id, session in list(self._sessions.items()):
            if session.exit_status is not None:
                if session.exited_at is not None and (
                    now - session.exited_at > EXITED_GRACE_SECONDS
                ):
                    del self._sessions[session_id]
                continue
            if session.client_count == 0 and now - session.last_output_at > IDLE_SECONDS:
                del self._sessions[session_id]
                await session.close()
```

In `src/eyeball/api.py`, make both listing routes reap first:

```python
        async def open_session():
            await terminals.reap()
            session = terminals.create()
```

```python
        async def list_sessions():
            await terminals.reap()
            return {"sessions": terminals.list()}
```

Reaping before `create` also means the 4-session cap counts only sessions that are really still there.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_terminal.py tests/test_terminal_api.py -v`
Expected: PASS — 18 in `test_terminal.py`, 13 in `test_terminal_api.py`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py src/eyeball/api.py tests/test_terminal.py
git commit -m "feat(terminal): reap idle and finished sessions"
```

---

### Task 12: Documentation

**Files:**
- Modify: `README.md` (commands table, a new terminal section, one more honesty note in the remote access section)

- [ ] **Step 1: Add the terminal section**

Add a row to the commands table:

```markdown
| `eyeball serve --terminal` | As above, plus a shell drawer in the dashboard. Off by default — see [The terminal](#the-terminal). |
```

Add a section before "The one guarantee":

```markdown
## The terminal

`eyeball serve --terminal` puts a shell in a drawer at the bottom of the
dashboard. It opens in the project root — the directory holding
`.eyeball/`, `.claude/` and your git checkout, which is where `claude`
expects to run — and it is a real PTY, so Claude's TUI, Ctrl-C, and job
control all work.

Sessions outlive the browser tab. Start Claude on your laptop, close the
lid, open the dashboard on your phone, and you are back in the same
session with its scrollback; the running process never knew you left. Two
attached clients are mirrored rather than isolated — both see the same
output, both can type — and the pty takes the smallest attached client's
size, so a phone attaching reflows the laptop's view rather than wrapping
unreadably on the phone.

A session with nothing attached and no output for eight hours is closed;
a session whose shell has exited stays listed for a minute so you can see
how it ended. Neither is a timer — both happen the next time the dashboard
asks for the session list.

Sessions do not outlive `eyeball serve`. Stopping eyeball SIGHUPs every
session and SIGKILLs whatever is left five seconds later, the same
treatment the services it supervises get.

The collapse button shrinks the drawer to a single row, showing whichever
row the cursor is on — Claude's input line during a session, the prompt in
a bare shell. That is a visual clip over a full-size terminal, not a
one-row pty: the session's layout is untouched, and you can keep typing
while collapsed.

Each session writes `.eyeball/logs/terminal-<id>.log`, mode 0600, capped
at 16 MB. It records output, not keystrokes — output is the honest record
of what happened, and logging what you type would capture what you enter
at prompts that do not echo. **It does contain any secret that was ever
displayed on screen.**

The flag is a flag and not a `config.json` key on purpose: config is
writable over HTTP, so a key would mean the capability to spawn shells
could be switched on by a request. Only whoever starts `serve` decides.
```

- [ ] **Step 2: Add the honesty note to the remote section**

In the "Three honesty notes" list of the remote access section, change the introduction to "Four honesty notes" and append:

```markdown
- With `--terminal`, the remote token stops guarding a review queue and
  starts guarding a shell on this machine. Two things follow. A tailnet
  ACL restricting who can reach the dashboard's port stops being optional
  — a tailnet is a device perimeter, not a person perimeter, and by
  default every node you own can reach every port on every other one. And
  `tailscale funnel` must never be pointed at this port: `serve` keeps
  traffic inside the tailnet, `funnel` puts it on the public internet with
  the token as the only lock left.
```

- [ ] **Step 3: Note the dependency**

In the Install section, after the `uv tool install .` block, add:

```markdown
The terminal needs a WebSocket implementation, which is why `websockets`
is a declared dependency — the base `uvicorn` install does not include one.
```

- [ ] **Step 4: Verify**

Run: `uv run pytest && cd web && npm test && npm run build`
Expected: the whole suite green, and the dashboard builds.

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "docs: the terminal, and what the remote token now guards"
```
