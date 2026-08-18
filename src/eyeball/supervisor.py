from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .services import Service, resolved_cwd

STATE_FILENAME = "services.state.json"
LOGS_DIRNAME = "logs"
KILL_GRACE_SECONDS = 5.0
DEFAULT_TAIL_LINES = 200
MAX_TAIL_LINES = 2000


@dataclass(frozen=True)
class Owned:
    """One process eyeball started, as recorded on disk.

    `signature` is what makes re-adoption safe across an eyeball restart:
    a pid alone is not an identity, because the kernel reuses pids, and
    SIGKILLing a stranger who inherited the pid of a long-dead dev server
    is the worst thing this module could do.
    """

    name: str
    pid: int
    pgid: int
    started_at: str
    signature: str
    command: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def process_signature(pid: int) -> str | None:
    """A token that changes if this pid is reused by a different process.

    On Linux it is field 22 of /proc/<pid>/stat — the process start time in
    clock ticks since boot. Everything before it is positional except
    `comm` (field 2), which is parenthesised and may itself contain spaces
    and parentheses, so the split happens after the LAST ')' rather than on
    whitespace from the left. Where there is no /proc we ask `ps` for the
    same fact.

    None means "no such process", which is also the answer for a process we
    are not allowed to see — indistinguishable and, for our purposes,
    equivalent: we could not signal it either.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return _signature_via_ps(pid)
    except OSError:
        return None
    _, _, rest = stat.rpartition(")")
    fields = rest.split()
    if len(fields) < 20:
        return None
    if fields[0] == "Z":
        # A zombie is not running; it is a slot waiting for its parent to
        # collect a status. Treating it as alive would show a crashed dev
        # server as "up" for as long as nobody reaped it.
        return None
    return fields[19]


def _signature_via_ps(pid: int) -> str | None:
    """Fallback for platforms without /proc, e.g. macOS."""
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


class Supervisor:
    """Every process eyeball started, and nothing else.

    Children are spawned detached (`start_new_session=True`) on purpose:
    quitting `eyeball serve` must not take the human's dev server down with
    it, and an eyeball that crashed must be able to find its way back to
    the processes it started. The state file is what makes that possible;
    `signature` is what makes it safe.
    """

    def __init__(self, eyeball_dir: Path):
        self.eyeball_dir = Path(eyeball_dir)
        self.repo_root = self.eyeball_dir.parent
        self.logs_dir = self.eyeball_dir / LOGS_DIRNAME
        self.state_path = self.eyeball_dir / STATE_FILENAME
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._exit_codes: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Keyed by name, not a bare set: `stop` has to await *this*
        # service's reaper before clearing its bookkeeping, or the reaper
        # wakes from the same `proc.wait()` a moment later and writes an
        # exit code back onto a service the human deliberately stopped.
        self._reapers: dict[str, asyncio.Task] = {}

    # ---- paths -------------------------------------------------------

    def log_path(self, name: str) -> Path:
        return self.logs_dir / f"{name}.log"

    # ---- state file --------------------------------------------------

    def _read_state(self) -> dict[str, Owned]:
        try:
            raw = json.loads(self.state_path.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        records: dict[str, Owned] = {}
        for name, value in raw.items():
            try:
                records[name] = Owned(**value)
            except TypeError:
                continue  # a record from a future or broken version
        return records

    def _write_state(self, records: dict[str, Owned]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps({n: asdict(r) for n, r in records.items()}, indent=2) + "\n"
        )

    def record(self, name: str) -> Owned | None:
        """What we last recorded, alive or not. `exited` is read from this."""
        return self._read_state().get(name)

    def owned(self, name: str) -> Owned | None:
        """The record, but only while its process is still the one we started."""
        record = self.record(name)
        if record is None:
            return None
        if name in self._exit_codes:
            return None
        if process_signature(record.pid) != record.signature:
            return None
        return record

    def exit_code(self, name: str) -> int | None:
        return self._exit_codes.get(name)

    def _forget(self, name: str) -> None:
        records = self._read_state()
        records.pop(name, None)
        self._write_state(records)
        self._exit_codes.pop(name, None)
        self._procs.pop(name, None)

    # ---- lifecycle ---------------------------------------------------

    def _lock(self, name: str) -> asyncio.Lock:
        return self._locks.setdefault(name, asyncio.Lock())

    async def start(self, service: Service) -> None:
        """Spawn the service, or do nothing if it is already ours and alive.

        A no-op rather than an error, because the thing that produces a
        second start is a human double-clicking one button.
        """
        async with self._lock(service.name):
            if self.owned(service.name) is not None:
                return

            self.logs_dir.mkdir(parents=True, exist_ok=True)
            with self.log_path(service.name).open("a") as handle:
                handle.write(f"\n=== eyeball start {_now()}: {service.start} ===\n")
                handle.flush()
                proc = await asyncio.create_subprocess_exec(
                    "/bin/sh",
                    "-c",
                    service.start,
                    cwd=str(resolved_cwd(service, self.repo_root)),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=handle,
                    stderr=asyncio.subprocess.STDOUT,
                    # Its own session, so it is a process-group leader and
                    # `killpg` reaches everything `npm run dev` spawns.
                    # DEVNULL on stdin because a dev server that tries to
                    # read a terminal it does not have will otherwise stop
                    # on SIGTTIN and look like a hang.
                    start_new_session=True,
                )

            self._procs[service.name] = proc
            self._exit_codes.pop(service.name, None)
            records = self._read_state()
            records[service.name] = Owned(
                name=service.name,
                pid=proc.pid,
                # start_new_session makes the child a session and group
                # leader, so its pgid is its pid.
                pgid=proc.pid,
                started_at=_now(),
                signature=process_signature(proc.pid) or "",
                command=service.start,
            )
            self._write_state(records)

            self._reapers[service.name] = asyncio.create_task(
                self._reap(service.name, proc)
            )

    async def _reap(self, name: str, proc: asyncio.subprocess.Process) -> None:
        """Wait on the child so it never becomes a zombie.

        This is also the only place an exit *code* is available. After an
        eyeball restart there is no Process object left to ask, so a
        service that died while eyeball was down reports `exited` with no
        code — the honest answer, and its log file still holds the reason.
        """
        code = await proc.wait()
        self._exit_codes[name] = code
        self._procs.pop(name, None)

    async def stop(self, name: str) -> None:
        """SIGTERM the group, then SIGKILL what is left of it.

        The group, not the process: `npm run dev` is a shell that spawns
        the server, and signalling only the leader leaves the real server
        holding the port with nothing pointing at it.
        """
        async with self._lock(name):
            record = self.owned(name)
            if record is None:
                self._forget(name)
                return

            try:
                os.killpg(record.pgid, signal.SIGTERM)
            except ProcessLookupError:
                self._forget(name)
                return

            deadline = asyncio.get_running_loop().time() + KILL_GRACE_SECONDS
            while asyncio.get_running_loop().time() < deadline:
                if process_signature(record.pid) != record.signature:
                    break
                await asyncio.sleep(0.05)

            try:
                # Unconditional, even when the leader is already gone: a
                # grandchild that ignored SIGTERM keeps the group alive,
                # and it is the one still holding the port.
                os.killpg(record.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass

            reaper = self._reapers.pop(name, None)
            if reaper is not None:
                # Await the reaper rather than proc.wait() directly: both
                # would wake on the same exit, and whichever ran second
                # would race _forget. Awaiting it makes the order certain.
                await reaper
            self._forget(name)

    async def aclose(self) -> None:
        """Let the reapers finish. Does not stop anything.

        `eyeball serve` exiting must leave the human's services running —
        this only settles our own bookkeeping so the loop closes without
        pending tasks.
        """
        reapers = list(self._reapers.values())
        self._reapers.clear()
        for reaper in reapers:
            reaper.cancel()
        for reaper in reapers:
            try:
                await reaper
            except asyncio.CancelledError:
                pass

    # ---- logs --------------------------------------------------------

    def tail(self, name: str, lines: int = DEFAULT_TAIL_LINES) -> str:
        """The last `lines` lines of this service's log, or "" if it has none.

        A whole-file read with a bounded deque rather than a seek-from-end:
        dev-server logs are small, and the simple version has no encoding
        edge cases to get wrong.
        """
        lines = max(1, min(int(lines), MAX_TAIL_LINES))
        log = self.log_path(name)
        if not log.exists():
            return ""
        with log.open("r", errors="replace") as handle:
            return "".join(deque(handle, maxlen=lines))
