from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import urllib.error
import urllib.request
import uuid
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import sequence
from .services import Service, Step, resolved_cwd, step_cwd

STATE_FILENAME = "services.state.json"
LOGS_DIRNAME = "logs"
KILL_GRACE_SECONDS = 5.0
DEFAULT_TAIL_LINES = 200
MAX_TAIL_LINES = 2000
PROBE_TIMEOUT = 1.0

# Decided once, at import time, rather than per call. A missing
# /proc/<pid> (this pid just is not running) and a missing /proc
# filesystem (this platform never has one, e.g. macOS) both raise
# FileNotFoundError from the same read, but they call for different
# fallbacks: the former means "no such process" and should stop right
# there. Without this, every status poll for a dead-but-still-recorded
# service — the steady state after a crash, not an edge case — would
# fork a synchronous `ps` with a 2-second timeout, on the event loop,
# once per poll.
#
# That saving is Linux-only, and the honest version of this comment says
# so. Where there is no /proc at all — macOS — `process_signature` has
# nothing but `ps` to ask, so every call forks one: once per service per
# status poll, and, worse, once per 50ms iteration of `stop()`'s grace
# loop, up to a hundred forks over the five-second wait, all of them
# blocking the event loop. A fork measured here costs ~13ms. This is a
# known, unpaid cost, not a claim that it does not exist. Moving the call
# to `asyncio.to_thread` is the fix, and it is deferred deliberately:
# `process_signature` is synchronous and is called from synchronous
# callers (`owned()`, `adopt()`), so making it awaitable ripples through
# most of this module, and there is no machine here without /proc to
# verify the result against.
_HAS_PROC = Path("/proc").is_dir()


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


@dataclass(frozen=True)
class StepProgress:
    index: int
    total: int
    cmd: str


@dataclass(frozen=True)
class StepFailure:
    """What went wrong in the most recent sequence — a step, or the sequence itself.

    Two shapes, told apart by `error`:

    `error is None` is the ordinary one: `index` is the 1-based number of
    the first step that failed and `cmd` is what it ran. `exit_code is
    None` then means the step was killed at its timeout rather than
    finishing — there is no status the command produced, and inventing
    one would read as its own answer.

    `error` set is the other: the sequence raised outside any step —
    `logs_dir.mkdir` on a full disk, `sequence.spawn` refused by the
    kernel, the empty-start-steps guard — so no step failed and none can
    be named. `index` is 0 (real step numbers start at 1), `cmd` is
    empty, and `error` carries the exception text, which is the only
    evidence of it that exists anywhere the human can reach: a
    backgrounded task's exception has no caller left to raise to. It is
    deliberately NOT folded into the `exit_code is None` case above: a
    reader who cannot tell "we killed it at its timeout" from "this
    never ran at all" is told the wrong thing, and the dashboard was
    rendering exactly that — `step 0 of 3 timed out` for a
    `PermissionError`.
    """

    phase: str
    index: int
    cmd: str
    exit_code: int | None
    error: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def probe(url: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """Is anything answering HTTP at `url`?

    Any answer counts, including a 404 or a 500 — an app that is up and
    broken is exactly the thing the human is about to look at, and calling
    it "down" would send them to restart a server that is already running.
    HEAD rather than GET so a heavy page is not fetched every two seconds;
    a server that answers 405 to HEAD is still, unambiguously, answering.

    stdlib urllib rather than httpx: eyeball's runtime dependencies are
    fastapi, uvicorn and fastmcp, and a status dot is not worth a fourth.
    It blocks, so it runs in a thread.

    `HTTPError` is itself an open response object (it wraps the socket
    the same way `urlopen`'s return value does), not a plain exception —
    leaving it unclosed on this path means its `__del__` fires a
    ResourceWarning later, on whatever test happens to run next and
    trigger garbage collection, since this project's `filterwarnings`
    turns that into a failure far from its actual cause.
    """

    def check() -> bool:
        try:
            request = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(request, timeout=timeout):
                return True
        except urllib.error.HTTPError as error:
            error.close()
            return True
        except Exception:
            return False

    return await asyncio.to_thread(check)


async def _no_url() -> None:
    """A service without a url has no probe answer — not a negative one."""
    return None


def fingerprint(status: list[dict]) -> str:
    """Change token for the SSE stream.

    Only the fields a human would notice changing. pid and started_at are
    excluded deliberately: uptime moves on every tick, and including it
    would push an event every two seconds forever.
    """
    return json.dumps(
        [
            [
                r["name"], r["state"], r["ours"], r["exit_code"],
                r["phase"],
                None if r["step"] is None else r["step"]["index"],
                # `error` as well as the code: a sequence that raised has
                # no exit code to report (StepFailure's second shape), so
                # on the code alone a stop that blew up is
                # indistinguishable from no failure at all, and the strip
                # would never be told to render it.
                None if r["failure"] is None
                else [r["failure"]["exit_code"], r["failure"].get("error")],
            ]
            for r in status
        ],
        sort_keys=True,
    )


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
    if not _HAS_PROC:
        return _signature_via_ps(pid)
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        # /proc exists on this platform but this pid does not: simply no
        # such process. The `ps` fallback is for platforms with no /proc
        # at all, not for this — falling through to it here would fork
        # a process for an answer we already have.
        return None
    except OSError:
        return None
    return _stat_signature(stat)


def _stat_signature(stat: str) -> str | None:
    """The signature in the text of /proc/<pid>/stat; None for a zombie."""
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


def parent_pid(pid: int) -> int | None:
    """The process that started `pid`, or whoever took it over; None if that
    cannot be told."""
    try:
        if _HAS_PROC:
            stat = Path(f"/proc/{pid}/stat").read_text()
            return int(stat.rpartition(")")[2].split()[1])
        result = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        )
        return int(result.stdout)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


# Processes a Supervisor stopped tracking while they were still alive —
# `aclose()` on a service nobody asked to stop. In production this set
# stays empty: nothing calls `aclose()`. `eyeball serve` tears down
# through `asyncio.run`, which cancels the pending reapers itself and
# then closes the loop, so the Supervisor and its `Popen` objects are
# only dropped as the interpreter exits. The set earns its keep for the
# callers that *do* call `aclose()` — the test suite, where a dropped
# live `Popen` becomes a failure under `error::ResourceWarning`, and any
# future embedder that builds and discards a Supervisor inside a
# longer-lived process. Kept at module scope, not on the Supervisor instance,
# because the instance is exactly what is about to disappear: dropping the
# last reference to a `Popen` with no exit code recorded raises
# `ResourceWarning: subprocess N is still running` the instant it is
# garbage collected — CPython refcounts, so that can happen immediately,
# synchronously, the moment `aclose()`/`_settle_reaper()` pop it out of
# `self._procs` — which `filterwarnings = ["error::ResourceWarning"]` turns
# into a test failure, and which is a real warning in a long-lived server
# the moment nothing else references the Supervisor that started it.
# Holding the reference here for the life of the interpreter costs nothing
# a still-running orphaned child process was not already going to cost
# anyway.
#
# This module deliberately spawns with `subprocess.Popen`, not
# `asyncio.create_subprocess_exec`: the latter wraps the `Popen` in an
# `asyncio.subprocess.Process`/`BaseSubprocessTransport`, and that
# transport's own `__del__` calls `Popen.kill()` on a still-running child —
# exactly what "detached" is supposed to prevent, and the actual cause of
# a clean `eyeball serve` exit (SIGTERM/SIGINT) SIGKILLing the service it
# started. `Popen.__del__` only warns, never kills, which is the entire
# reason this module uses it instead.
_left_running: set[subprocess.Popen] = set()


async def autostart(supervisor, declared: list[Service], probe=probe) -> list[str]:
    """Start every service marked `autostart`, unless it is already up.

    Run once when `serve` starts. Up means eyeball holds it (re-adopted
    from a past run) or its probe answers (started by hand, or a
    container's restart policy brought it back): starting it again would
    run the whole sequence only to fail on a busy port at the last step.
    A service with nothing to probe is started unless eyeball holds it.
    Returns the names it started.
    """
    started = []
    for service in declared:
        if not service.autostart or supervisor.owned(service.name) is not None:
            continue
        if service.probe_url and await probe(service.probe_url):
            continue
        supervisor.start_in_background(service)
        started.append(service.name)
    return started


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
        self._procs: dict[str, subprocess.Popen] = {}
        self._exit_codes: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Keyed by name, not a bare set: `stop` has to await *this*
        # service's reaper before clearing its bookkeeping, or the reaper
        # notices the same exit a poll later and writes an exit code back
        # onto a service the human deliberately stopped.
        self._reapers: dict[str, asyncio.Task] = {}
        self._phase: dict[str, str] = {}
        self._progress: dict[str, StepProgress] = {}
        self._failure: dict[str, StepFailure] = {}
        self._sequences: dict[str, asyncio.Task] = {}
        # ONE per-name attempt counter covering both kinds of sequence,
        # bumped every time `start()` or `stop()` commits to running one
        # — whether reached through a `*_in_background` task or through a
        # caller `await`ing the coroutine directly. Both done-callbacks
        # compare against it to decide whether they still speak for the
        # live attempt on this name.
        #
        # Shared rather than one counter per kind, because the two kinds
        # supersede each other: a Stop clicked during a start makes that
        # start stale, and a Start clicked during a stop makes that stop
        # stale. Two per-kind guards — an epoch counted only over starts,
        # task identity within `_stop_tasks` — each saw only their own
        # kind, so a stale attempt's exception landed on the live attempt
        # of the *other* kind. That lands late by construction: both
        # `start()` and `stop()` clear `_failure` on the way in, so the
        # stale write arrives after the live attempt cleared it and is
        # the one the human ends up reading.
        self._attempt: dict[str, int] = {}
        # The stop-side counterpart to `_sequences`. Without it, a
        # `stop_in_background` task is invisible to `aclose()`: a
        # declared stop step is an arbitrary command, same as a start
        # step, and one still running when the Supervisor is torn down
        # would otherwise never be signalled and would outlive the loop
        # that was supposed to own it.
        self._stop_tasks: dict[str, asyncio.Task] = {}
        # The step a sequence is waiting on right now. Distinct from
        # `_procs`, which holds only the final start step — the one eyeball
        # goes on to own. Without this, nothing can see or reason about a
        # setup step while it runs.
        self._step_procs: dict[str, subprocess.Popen] = {}

    # ---- paths -------------------------------------------------------

    def log_path(self, name: str) -> Path:
        return self.logs_dir / f"{name}.log"

    def has_log(self, name: str) -> bool:
        return self.log_path(name).exists()

    # ---- state file --------------------------------------------------

    def _read_state(self) -> dict[str, Owned]:
        try:
            raw = json.loads(self.state_path.read_text())
        except (OSError, ValueError):  # also what is not UTF-8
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
        """Write via a temp file and `os.replace`, not a direct write.

        A direct `write_text` truncates the file before writing the new
        bytes; a crash or a kill -9 mid-write leaves a zero-length or
        half-written file. `_read_state` treats unparseable JSON as "no
        services recorded" — silently orphaning every process this
        Supervisor still owns, not a loud failure. `os.replace` is
        atomic on the same filesystem, so a reader only ever sees the
        old complete file or the new complete one.

        The temp name carries a fresh uuid4, not a fixed suffix: a fixed
        name would just relocate the torn-file risk rather than remove
        it — two names in this class share `_write_state` (`start`'s and
        `_forget`'s) but not a single lock, since locking is per service
        name, so two different services' calls can genuinely interleave
        and each open the SAME fixed temp path, letting one's half-
        written file be `os.replace`'d into place by the other. A unique
        name per call means the only file that can ever land on
        `state_path` is one this specific call finished writing, and the
        `except` below removes it on any failure this process lives
        through.

        What the unique name costs is cleanup: a SIGKILL or a power cut
        mid-write takes the `except` with it and leaves a
        `services.state.json.<hex>.tmp` behind in `.eyeball/` for good.
        Nothing ever reads one — `_read_state` opens `state_path` by name
        — so they are litter rather than a correctness problem, and litter
        is the right trade against a torn state file that would silently
        orphan every service this Supervisor owns.
        """
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.state_path.with_name(
            f"{self.state_path.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            tmp_path.write_text(
                json.dumps({n: asdict(r) for n, r in records.items()}, indent=2) + "\n"
            )
            os.replace(tmp_path, self.state_path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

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

    def phase(self, name: str) -> str | None:
        return self._phase.get(name)

    def progress(self, name: str) -> StepProgress | None:
        return self._progress.get(name)

    def failure(self, name: str) -> StepFailure | None:
        return self._failure.get(name)

    def _forget(self, name: str) -> None:
        records = self._read_state()
        records.pop(name, None)
        self._write_state(records)
        self._exit_codes.pop(name, None)
        self._procs.pop(name, None)

    def adopt(self) -> list[str]:
        """Re-establish ownership of services still running from a past run.

        Called once at startup. A record survives only if its pid exists
        *and* carries the signature we wrote down: a pid is not an
        identity, and adopting on pid alone would eventually point the Stop
        button at a stranger who inherited the pid of a long-dead dev
        server. Anything that fails either check is dropped, so its service
        reports `down` — or `up` with `ours: false`, if a probe still
        answers on its url — rather than pretending we can control it.
        """
        kept = self.still_running()
        if kept != self._read_state():
            self._write_state(kept)
        return sorted(kept)

    def still_running(self) -> dict[str, Owned]:
        """The records whose process is still the one we started. Writes nothing."""
        return {
            name: record
            for name, record in self._read_state().items()
            if record.signature and process_signature(record.pid) == record.signature
        }

    # ---- lifecycle ---------------------------------------------------

    def _lock(self, name: str) -> asyncio.Lock:
        return self._locks.setdefault(name, asyncio.Lock())

    async def _settle_reaper(self, name: str) -> None:
        """Drain whatever reaper is currently registered for `name`.

        Both `start()` (before spawning a replacement process) and
        `stop()` (on every exit path, not just the group-kill one) need
        this. A reaper that outlives the bookkeeping it exists to update
        is the root cause: left running, it eventually notices the exit
        on its next poll and writes an exit code for `name` — but by then
        `name` may already belong to a different, live process, or to a
        service the human was already told is stopped. Popping it here,
        before awaiting, also makes `_reap`'s own identity check trip:
        once popped, that reaper is no longer "the registered reaper for
        `name`", so its write is a no-op even if this method's own
        cleanup below did not run first.

        Whether it is safe to *await* that reaper depends on whether its
        process has actually exited. `owned()` returning None for `name`
        does not guarantee that: a stale or empty recorded signature
        (`start()`'s `signature=process_signature(proc.pid) or ""`, if
        that lookup ever fails) reads exactly the same as "not ours" even
        while the process this Supervisor itself just spawned is still
        very much alive. Awaiting that reaper's poll loop on a live
        process here would hang this coroutine indefinitely — under the
        per-name lock, so every other call for this name queues up
        behind it too — and it would not even be a hang a caller could
        time out: a `CancelledError` delivered at that await could too
        easily be read as "the reaper I was told to settle finished by
        being cancelled" and swallowed, when it was actually the
        *caller* being cancelled out from under this call.

        So: only await a reaper whose process is already known to have
        exited. That check must be `proc.poll() is None`, not
        `proc.returncode is None` — `returncode` is a cached attribute
        that only `_reap`'s own `poll()`/`wait()` calls ever write, so
        reading it here would answer "has `_reap` noticed the exit yet",
        not "has the process actually exited". Cancelling `_reap` on that
        stale a "no" is exactly how a permanent zombie was introduced by
        this design once (`_reap` was the only thing that ever polled the
        pid, and cancelling it before its first poll — reachable the
        moment `start()` is followed by an instant-exiting command and a
        second call for the same name inside 0.5s — orphaned a zombie for
        the rest of this Supervisor's life; unlike asyncio's own child
        watcher, which used to reap independently of any task this module
        controlled, nothing else here ever calls `waitpid` on that pid
        again once its reaper is cancelled and it is parked in
        `_left_running` with a permanent strong reference, so neither the
        process exiting nor CPython's GC ever gets another chance to
        reclaim it). `poll()` is itself a live, non-blocking read that
        reaps the zombie the instant it is called, so using it as the
        *check* has the same side effect `_reap`'s own poll loop relies
        on — a truly-exited process gets reaped right here, in this
        method, even if `_reap` itself never gets another turn.
        A still-running one (poll() genuinely still None) gets exactly
        the treatment `aclose()` gives a service deliberately left
        running: kept alive via `_left_running` so dropping this
        Supervisor's own reference to it later cannot raise a
        ResourceWarning, and its reaper is cancelled — that cancellation
        is this method's own doing, so (as in `aclose()`) it is safe to
        swallow. A `CancelledError` raised from the *other* branch's
        plain `await reaper`, by contrast, is never this method's doing,
        and is never caught here: it belongs to whatever cancelled the
        caller, and must propagate.

        One deliberate consequence of checking `poll()` instead of the
        cached `returncode`: that plain `await reaper` branch is no
        longer guaranteed instant. If the process exited a moment ago and
        `_reap`'s task is currently suspended inside its own
        `asyncio.sleep(0.5)`, this method's `poll()` call above already
        reaped it and set `returncode`, but the reaper task itself will
        not wake up, notice, and return until that sleep's deadline — so
        this await can take up to ~0.5s. That is bounded, and it is not
        the unbounded hang the two branches above exist to prevent (a
        live, indefinitely-running process), so it is an accepted
        tradeoff rather than the bug this method exists to avoid.
        """
        reaper = self._reapers.pop(name, None)
        if reaper is None:
            self._exit_codes.pop(name, None)
            return

        proc = self._procs.get(name)
        if proc is not None and proc.poll() is None:
            _left_running.add(proc)
            reaper.cancel()
            try:
                await reaper
            except asyncio.CancelledError:
                pass
        else:
            await reaper

        self._exit_codes.pop(name, None)

    def _next_attempt(self, name: str) -> int:
        """Mint a fresh attempt number for `name`, greater than any minted so far.

        Called only from spots that have not yet committed to running a
        sequence (`start_in_background`/`stop_in_background`'s
        synchronous pre-stamp, and `start()`/`stop()`'s own commit point
        when nothing pre-stamped it) — so "current plus one" is always
        the right next number here. See `_reaffirm_attempt` for the
        other half of the pair, used where a number was already minted
        earlier and must not be re-minted.
        """
        attempt = self._attempt.get(name, 0) + 1
        self._attempt[name] = attempt
        return attempt

    def _reaffirm_attempt(self, name: str, attempt: int) -> None:
        """Record `attempt` as current for `name`, but never move the counter backwards.

        `start_in_background` mints a number synchronously, before its
        task has even had a first turn on the event loop; `start()`
        reaffirms that same number, unconditionally, once the task
        actually commits — and a genuine `await` gap sits between those
        two moments. `stop_in_background`/`stop()` are the same pair. A
        second, later sequence for the same name — another background
        click, a direct caller, or a stop superseding a start — can mint
        and even commit a *higher* number in that gap. Writing this one
        back over it unconditionally would walk the counter backwards
        and let a still-later attempt mint a number that collides with
        the one already in flight — exactly the collision the
        done-callbacks' guard exists to prevent, reopened by the write
        meant to feed it. `max` is what keeps this monotonic regardless
        of what else has happened to `name` in between.
        """
        if attempt > self._attempt.get(name, 0):
            self._attempt[name] = attempt

    def start_in_background(self, service: Service) -> asyncio.Task | None:
        """Launch a start sequence and return at once, or do nothing if one already is.

        The phase is set here, synchronously, rather than inside the
        coroutine: the HTTP route returns as soon as this call does, and a
        202 whose body said `down` for a service that is starting would be
        wrong on the one field the human is watching.

        Two early-outs, both returning without touching `_phase` or
        minting an attempt number:

        A sequence already in flight for `name` (`_sequences` still holds
        a live task) returns that same task rather than creating a
        second one. Without this, a second click while a multi-minute
        sequence is still running would overwrite `_sequences[name]`,
        orphaning the first task: its subprocess keeps running, but
        `cancel_sequence`/`stop()` can no longer find it, so Stop stops
        being able to interrupt a start — the exact property Task 5
        exists for — and would instead block for however long the
        orphaned sequence takes to finish on its own. The 202 returning
        instantly (this task's whole point) is what makes a second click
        the normal case rather than a rare one: the strip's own busy
        guard clears the moment the first 202 lands, well before the
        sequence it launched is actually done.

        A service already owned returns `None`: `start()` would no-op
        on its own early `owned(...) is not None` check regardless, but
        setting `_phase[name] = "start"` here first would still make the
        202 body claim `starting` for a service that is, factually, `up`
        and whose task is about to do nothing.
        """
        in_flight = self._sequences.get(service.name)
        if in_flight is not None and not in_flight.done():
            return in_flight
        if self.owned(service.name) is not None:
            return None
        self._phase[service.name] = "start"
        attempt = self._next_attempt(service.name)
        task = asyncio.create_task(self.start(service, _attempt=attempt))
        self._sequences[service.name] = task
        task.add_done_callback(
            lambda t, n=service.name, a=attempt: self._finish_start(n, t, a)
        )
        return task

    def _finish_start(self, name: str, task: asyncio.Task, attempt: int) -> None:
        """Release whatever `start_in_background` claimed for `name`, however the task ended.

        `start()`'s own `finally` only runs once its `try` is entered.
        Three reachable paths never get that far: the early `if
        self.owned(...) is not None: return` before the `try` — a human
        double-clicking Start on a service that is already up, which
        `start()`'s own docstring names as the expected case; a
        cancellation landing in the unguarded `await
        self._settle_reaper(...)` just above the `try`; and a
        cancellation delivered before this task's first turn on the
        event loop at all (`Task.cancel()` on a task that has not yet
        run throws into it without ever executing a line of the body).
        Every one of those would otherwise leave `_phase[name]` pinned
        at "start" forever, since only `start_in_background` ever set it
        and nothing downstream would clear it. The `is task` guard stops
        a stale callback — this task already superseded by a newer
        *background* start for the same name — from clobbering that
        newer attempt's bookkeeping.

        That guard alone used to be the whole check, and it was not
        enough, twice over. A direct `await supervisor.start(service)` —
        still how every caller other than the HTTP routes starts a
        service — registers nothing in `_sequences` at all, so it never
        replaces this task there and never trips the `is task` guard.
        And nothing about `_sequences`, nor about a counter kept over
        starts alone, can see a *stop* that has since taken this name
        over: a Stop clicked during a start is the ordinary way a start
        stops being the live attempt, and it became the ordinary click
        the moment the row started offering Stop for a sequence in
        flight. Either way the stale callback would clear `_phase`, or
        write a stale `_failure`, out from under a live attempt — and it
        lands late by construction, because `start()` and `stop()` both
        clear `_failure` on the way in, so the stale write is the one
        the human ends up reading.

        `attempt` closes both gaps with one number: `start()` and
        `stop()` each stamp every commit to run — direct or background —
        onto the same per-name counter (see `__init__`), so a callback
        whose number is not the current one belongs to an attempt that
        something else has since superseded, of either kind, and it
        backs off exactly like the `is task` guard already did for the
        background-start-only case.

        It is safe to also clear `_phase` here precisely because the
        normal path already cleared it via `start()`'s own `finally`, so
        this is strictly a backstop for the paths that skip it.

        The two guards are checked, and acted on, independently rather
        than as one combined bail-out. `_sequences` is popped whenever
        this is still the registered task for `name`, attempt or no —
        that bookkeeping is about which *task* `cancel_sequence`/
        `aclose()` should find for `name`, and it stays accurate
        regardless of which attempt currently owns `_phase`. Bailing out
        of the whole method on a stale attempt would leave a finished
        task sitting in `_sequences` until something else happened to
        overwrite it, and `cancel_sequence("name")` reading a `.done()`
        task there treats it as nothing being in flight.

        `task.exception()` is likewise always retrieved, even when the
        attempt is stale and nothing downstream will act on it: leaving
        it unretrieved is exactly the "Task exception was never
        retrieved" log line at GC this method exists to prevent,
        attempt or no.
        """
        if self._sequences.get(name) is task:
            self._sequences.pop(name, None)

        current_attempt = self._attempt.get(name) == attempt
        if current_attempt:
            self._phase.pop(name, None)

        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None and current_attempt:
            # Backgrounded, nothing ever awaits this task directly, so an
            # exception here has no caller left to see it: awaited
            # synchronously it would surface as a 500, but backgrounded
            # it would otherwise vanish into asyncio's own "Task
            # exception was never retrieved" log line at GC while the
            # human looks at a silent `down`. Recorded in StepFailure's
            # second shape — `error` set, `index` 0, `cmd` empty — since
            # no step failed and none can be named: this happened outside
            # the step loop entirely (the empty-start-steps guard, or
            # `logs_dir.mkdir`). The text in `error` is the only account
            # of it that survives, and the strip renders it verbatim.
            self._failure[name] = StepFailure(
                phase="start", index=0, cmd="", exit_code=None,
                error=f"{type(exc).__name__}: {exc}",
            )

    def stop_in_background(self, name: str, service: Service | None) -> asyncio.Task:
        """Run stop() in the background and return at once, or do nothing if one already is.

        Tracked in `_stop_tasks`, the stop-side counterpart to
        `_sequences` — see that dict's own comment in `__init__`.

        Mirrors `start_in_background`'s in-flight no-op: a second Stop
        while declared stop steps are still running used to overwrite
        `_stop_tasks[name]`, leaving the first task's subprocess
        untracked — invisible to `aclose()`'s own sweep, which can only
        ever find whatever the *last* click registered, and to a later
        `cancel_sequence`/`stop()` call reasoning about what is
        currently in flight for `name`. Two Stop clicks are the normal
        case for exactly the reason two Start clicks are: the 202
        returns instantly and the button comes right back before the
        sequence it launched is done.

        Scoped to `_stop_tasks` only, deliberately not `_sequences`: a
        Stop that exists to interrupt a start genuinely in flight must
        still be able to start, so this must not refuse just because
        `_sequences` has an entry for `name` — nothing pre-populates
        `_stop_tasks` merely because a start is running. And returning
        the existing task rather than raising means a second click
        while stop steps are genuinely running is accepted, not wrongly
        rejected — the same "worse than the bug" shape `start_in_background`
        already avoids by returning its own in-flight task instead of an
        error. That second click is not a no-op, though: it still cancels
        any start queued behind the stop it is deduped into, which is the
        one thing the human's click was actually asking for — see
        `_cancel_queued_start`.
        """
        in_flight = self._stop_tasks.get(name)
        if in_flight is not None and not in_flight.done():
            self._cancel_queued_start(name)
            return in_flight
        attempt = self._next_attempt(name)
        task = asyncio.create_task(self.stop(name, service, _attempt=attempt))
        self._stop_tasks[name] = task
        task.add_done_callback(
            lambda t, n=name, a=attempt: self._finish_stop(n, t, a)
        )
        return task

    def _cancel_queued_start(self, name: str) -> None:
        """Cancel a start sequence for `name` without waiting for it to end.

        Every Stop that actually reaches `stop()` does this through
        `cancel_sequence`, before taking the lock. A *deduped* Stop never
        reaches `stop()` at all — it returns the stop already in flight —
        so without this, a Start clicked while stop steps were running
        would sit queued on the per-name lock and then bring the service
        back up the moment that stop released it, with the human's second
        Stop click having done nothing about it.

        That was tolerable only while a second Stop was a rare click. It
        is the normal one now that a row offers Stop for the whole
        duration of a sequence rather than only once a service is up.

        Synchronous, unlike `cancel_sequence`: that method awaits the
        cancelled task so its *caller* can then take the per-name lock
        safely, and this caller takes no lock — the in-flight stop it is
        about to return already holds it. Killing the step the cancelled
        start was waiting on, clearing its phase and popping `_sequences`
        all belong to that task and to `_finish_start`, neither of which
        needs anyone to await them.
        """
        task = self._sequences.get(name)
        if task is not None and not task.done():
            task.cancel()

    def _finish_stop(self, name: str, task: asyncio.Task, attempt: int) -> None:
        """Pop `_stop_tasks` and retrieve a backgrounded stop's exception.

        The same reasoning `_finish_start`'s own docstring argues at
        length for the start side applies here: an `OSError` from
        `logs_dir.mkdir`, a spawn failure, or an unguarded `killpg`
        error would otherwise have no caller left to see it, since
        nothing ever awaits a backgrounded task directly. Awaited
        synchronously that would surface as a 500; backgrounded it would
        vanish into asyncio's own "Task exception was never retrieved"
        log line at GC, while the human is looking at a 202 and a strip
        that shows nothing wrong.

        The pop is identity-guarded, for the same reason
        `_finish_start`'s is: that bookkeeping is about which *task*
        `aclose()` and `stop_in_background`'s own in-flight check should
        find for `name`, and a stale callback must not remove a newer
        stop from under them.

        The `_failure` write is gated on `attempt` instead — the shared
        per-name counter both `start()` and `stop()` bump when they
        commit (see `__init__`). Identity within `_stop_tasks` used to
        be the whole guard here, and it can only ever see another
        *stop*. It cannot see a live *start*, which is the interleaving
        the dashboard now produces routinely: a Stop and a Start clicked
        moments apart leave a start genuinely running while this stop's
        exception surfaces, and `start()` cleared `_failure` on its way
        in — so the stale write lands after that and is the one the
        human reads, as a stop failure on a service that is, factually,
        mid-start. `attempt` sees both kinds.

        Superseding by another stop is still covered, and by the same
        number: the first stop releases the per-name lock inside
        `stop()` the instant it is done, which wakes a second, queued
        one *before* the first's own done-callback runs (the same
        lock-release-wakes-a-waiter-before-the-callback ordering
        `_finish_start`'s own history documents on the start side), and
        that second stop bumps the counter when it commits.

        `stop()`'s own step loop already records the first *step*
        failure it sees and deliberately keeps running the rest (a
        failing stop step is not fatal — a later one may still manage
        it). `name not in self._failure` here preserves that: a raise
        happening after a step already failed must not paper over the
        more specific record with this generic one.
        """
        if self._stop_tasks.get(name) is task:
            self._stop_tasks.pop(name, None)
        if task.cancelled():
            return
        exc = task.exception()
        if (
            exc is not None
            and self._attempt.get(name) == attempt
            and name not in self._failure
        ):
            # StepFailure's second shape — see `_finish_start` for why
            # the exception goes in `error` rather than posing as a step.
            self._failure[name] = StepFailure(
                phase="stop", index=0, cmd="", exit_code=None,
                error=f"{type(exc).__name__}: {exc}",
            )

    async def cancel_sequence(self, name: str) -> None:
        """Abandon an in-flight start.

        Cancelling propagates into `sequence.wait_for`, which kills the step
        currently running and re-raises — so the sequence cannot carry on to
        its next step, and `start`'s own `finally` clears the phase on the
        path that reaches it (`_finish_start` backstops the paths that
        don't — see its own docstring). Awaiting the task here is what
        makes the caller's next act safe: without it, a stop would take
        the lock while a dying start still held it.

        Peeked from `_sequences`, not popped: popping here would race
        `_finish_start`'s own identity-guarded pop, since that callback
        needs `self._sequences[name]` to still be *this* task when it
        runs, or it backs off rather than clobber a newer start. Leaving
        the removal to that one callback also means two callers cancelling
        the same in-flight start concurrently both find the same task and
        both await its actual end, rather than the second finding nothing
        and returning as if there were nothing left to wait for.
        """
        task = self._sequences.get(name)
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def start(self, service: Service, *, _attempt: int | None = None) -> None:
        """Spawn the service, or do nothing if it is already ours and alive.

        A no-op rather than an error, because the thing that produces a
        second start is a human double-clicking one button.

        `_attempt` is private, `start_in_background`-only plumbing: it
        passes the number it already stamped onto the shared per-name
        attempt counter so this call reaffirms that same number rather
        than minting a second one for the one logical attempt a
        background start represents. A direct caller never supplies it,
        so this call mints its own — see `_finish_start`'s docstring for
        what that number protects.
        """
        async with self._lock(service.name):
            if self.owned(service.name) is not None:
                return

            # A previous process under this name may have exited without
            # its reaper having run yet: `start()` running and a reaper
            # completing are both ready callbacks, and the event loop is
            # free to run them in either order. Settling it now — before
            # the new child exists — means whatever exit code it
            # eventually produces cannot land on the process spawned
            # below.
            await self._settle_reaper(service.name)

            # A fresh sequence starts with a clean verdict: whatever the
            # previous start/stop cycle failed on must not keep reading as
            # today's failure, and "starting" begins the moment we commit
            # to running the sequence, not once something is owned — see
            # the resolution order in status() for why that distinction
            # matters.
            self._failure.pop(service.name, None)
            self._phase[service.name] = "start"
            if _attempt is None:
                self._next_attempt(service.name)
            else:
                self._reaffirm_attempt(service.name, _attempt)
            try:
                if not service.start:
                    # services.load() rejects an empty "start" outright, so
                    # this is unreachable through the normal config path —
                    # it only fires for a Service built by hand (an
                    # embedder, or a future caller) that skipped that
                    # validation. Without this, `*setup, final = ()` below
                    # raises a bare ValueError from inside the lock, after
                    # the log file is already open: a 500 with no hint
                    # what was wrong.
                    raise ValueError(f'service "{service.name}" has no start steps')

                self.logs_dir.mkdir(parents=True, exist_ok=True)
                total = len(service.start)
                with self.log_path(service.name).open("a") as handle:
                    *setup, final = service.start

                    for number, step in enumerate(setup, start=1):
                        self._progress[service.name] = StepProgress(
                            number, total, step.cmd
                        )
                        handle.write(
                            f"\n=== eyeball start step {number}/{total} "
                            f"{_now()}: {step.cmd} ===\n"
                        )
                        handle.flush()
                        proc = sequence.spawn(
                            step.cmd, step_cwd(step, service, self.repo_root), handle
                        )
                        self._step_procs[service.name] = proc
                        outcome = await sequence.wait_for(
                            proc, step.timeout or sequence.DEFAULT_STEP_TIMEOUT
                        )
                        if outcome.exit_code != 0:
                            # Nothing is undone: eyeball never reverses
                            # something it was not told how to reverse. The
                            # human's Stop is what runs the cleanup steps.
                            self._failure[service.name] = StepFailure(
                                phase="start", index=number, cmd=step.cmd,
                                exit_code=outcome.exit_code,
                            )
                            handle.write(
                                f"=== eyeball start aborted at step {number}/{total}: "
                                f"{'timed out' if outcome.timed_out else f'exit {outcome.exit_code}'} ===\n"
                            )
                            handle.flush()
                            return

                    self._progress[service.name] = StepProgress(total, total, final.cmd)
                    handle.write(
                        f"\n=== eyeball start step {total}/{total} "
                        f"{_now()}: {final.cmd} ===\n"
                    )
                    handle.flush()
                    # Not waited on. That asymmetry is the whole mechanism: a
                    # dev server stays alive and is owned from here, while
                    # `docker compose up -d` exits and leaves the probe to say
                    # when the service is up. `final.timeout`, if declared, is
                    # parsed and validated by services.py but deliberately
                    # unused here: a timeout only means something for a step
                    # this method waits on, and this one it never does. Left
                    # silent on purpose rather than rejected at load time, so
                    # that reordering a sequence — promoting some other step to
                    # last — cannot turn a previously-valid field into an
                    # error.
                    proc = sequence.spawn(
                        final.cmd, step_cwd(final, service, self.repo_root), handle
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
                    command=final.cmd,
                )
                self._write_state(records)

                self._reapers[service.name] = asyncio.create_task(
                    self._reap(service.name, proc)
                )
            finally:
                # However the sequence ended — finished, aborted, or
                # raised — nothing is "in flight" once this method is
                # about to return, so nothing should keep reading
                # `starting` off a phase/progress a raise left behind.
                self._phase.pop(service.name, None)
                self._progress.pop(service.name, None)
                self._step_procs.pop(service.name, None)

    async def _reap(self, name: str, proc: subprocess.Popen) -> None:
        """Wait on the child so it never becomes a zombie.

        Polls rather than blocking on `Popen.wait()` directly: `Popen` has
        no async wait, and running the blocking call in a thread
        (`asyncio.to_thread(proc.wait)`) was tried and rejected — cancelling
        the task does not unblock a thread stuck in `waitpid`, and
        `asyncio.run()`'s own executor shutdown joins that thread, so
        `eyeball serve` would hang on exit until the dev server itself
        exits. `poll()` never blocks and reaps the zombie the moment it is
        available, and `asyncio.sleep()` between calls means a `cancel()`
        of this task is delivered immediately rather than after some
        polling delay.

        This is also the only place an exit *code* is available, and it is
        available only while this process lives. A service that died while
        eyeball was down does not report `exited` at all: `adopt()` runs
        before any status call and prunes a record whose pid no longer
        carries its signature, so `status()` sees no record and no code and
        reports plain `down`. Its log file still holds the reason, but
        nothing in the status row says to go and read it.

        Worth knowing because the dashboard's services strip auto-opens the
        log on `state === 'exited'`: a human whose dev server crashed while
        eyeball was down gets an ordinary `down` dot with no hint that
        anything died. Distinguishing "never started" from "died while we
        were away" would mean keeping the pruned record around as a
        tombstone; that is a deliberate open question, not a decision this
        docstring is describing.
        """
        while proc.poll() is None:
            await asyncio.sleep(0.5)
        code = proc.returncode
        if self._reapers.get(name) is not asyncio.current_task():
            # No longer the registered reaper for this name — `start()`
            # or `stop()` already popped and settled us (see
            # `_settle_reaper`). This exit code belongs to a process this
            # Supervisor stopped calling `name` before we got here;
            # writing it now would corrupt whatever — possibly live —
            # process holds that name today.
            return
        self._exit_codes[name] = code
        self._procs.pop(name, None)

    async def stop(
        self, name: str, service: Service | None = None, *, _attempt: int | None = None
    ) -> None:
        """Run the declared stop steps, then SIGTERM the group and SIGKILL what is left of it.

        The group, not the process: `npm run dev` is a shell that spawns
        the server, and signalling only the leader leaves the real server
        holding the port with nothing pointing at it.

        Escalation to the group kill happens if and only if we hold a
        verified live pid: the ownership check just below is what makes
        that true, since it returns early the moment we own nothing. Put
        the stop steps before it — not after — and that early return does
        the escalation gating for free, with no separate condition to get
        wrong. If we hold no pid there is nothing to escalate to, and the
        stop steps' exit codes are the answer the human needs, not a
        reason to start signalling something we did not start.

        `_attempt` is private, `stop_in_background`-only plumbing, and
        the exact mirror of `start()`'s: the number that call already
        stamped onto the shared per-name attempt counter, reaffirmed
        here rather than re-minted. A direct caller never supplies it,
        so this call mints its own — see `_finish_start`'s docstring for
        what that number protects.
        """
        # Before the lock, deliberately: a start sequence holds this
        # service's lock for its whole duration, so a stop that merely
        # waited for it would block for as long as the start takes.
        await self.cancel_sequence(name)
        async with self._lock(name):
            # A stop is a new sequence, so it takes this name over the
            # way a start does. The attempt counter moves, which is what
            # makes any earlier attempt's done-callback stale (see
            # `_finish_start`); the previous verdict is cleared, because
            # the rule is that a failure is cleared when the next
            # sequence of ANY kind begins, and a stop that succeeds must
            # not leave the strip still reading `exited` off the start
            # that failed before it; and any phase a superseded start
            # left behind stops reading as live.
            #
            # `_phase` is popped here rather than only in the `finally`
            # below because that `finally` belongs to the declared-steps
            # branch: a stop with no steps of its own never sets a phase,
            # so it would never clear one either — and the start it just
            # cancelled before that start's first turn on the loop never
            # ran the `finally` that would have cleared it, leaving
            # "start" pinned forever on a stopped service.
            if _attempt is None:
                self._next_attempt(name)
            else:
                self._reaffirm_attempt(name, _attempt)
            self._failure.pop(name, None)
            self._phase.pop(name, None)
            if service is not None and service.stop:
                self._phase[name] = "stop"
                total = len(service.stop)
                try:
                    # A service the dashboard never started (the exact
                    # case this feature exists for: eyeball adopting a
                    # container it did not launch) has never run start()'s
                    # own mkdir, so without this, the first Stop anyone
                    # ever issues raises FileNotFoundError before a single
                    # stop step runs.
                    self.logs_dir.mkdir(parents=True, exist_ok=True)
                    with self.log_path(name).open("a") as handle:
                        for number, step in enumerate(service.stop, start=1):
                            self._progress[name] = StepProgress(number, total, step.cmd)
                            handle.write(
                                f"\n=== eyeball stop step {number}/{total} "
                                f"{_now()}: {step.cmd} ===\n"
                            )
                            handle.flush()
                            proc = sequence.spawn(
                                step.cmd, step_cwd(step, service, self.repo_root), handle
                            )
                            self._step_procs[name] = proc
                            outcome = await sequence.wait_for(
                                proc, step.timeout or sequence.DEFAULT_STEP_TIMEOUT
                            )
                            # Unlike a start, a failing stop step does not
                            # abort: the point of the sequence is to get the
                            # service down, and a later step may still
                            # manage it. Only the first failure is kept.
                            if outcome.exit_code != 0 and name not in self._failure:
                                self._failure[name] = StepFailure(
                                    phase="stop", index=number, cmd=step.cmd,
                                    exit_code=outcome.exit_code,
                                )
                finally:
                    self._phase.pop(name, None)
                    self._progress.pop(name, None)
                    self._step_procs.pop(name, None)

            record = self.owned(name)
            if record is None:
                # Already gone — a natural exit that beat us here, or
                # nothing this Supervisor ever started. A reaper may
                # still be pending for it either way (owned() reads a
                # zombie's signature as None before that reaper has had
                # a chance to run); settle it before forgetting, or it
                # writes a stale exit code onto whatever `name` means
                # next.
                await self._settle_reaper(name)
                self._forget(name)
                return

            try:
                os.killpg(record.pgid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                # The same pair `sequence.terminate_group` catches, and
                # for the same reason: one idiom for one job. Lookup is
                # the ordinary case (it exited between the ownership
                # check and here) and permission the rare one (a service
                # that changed uid, so nothing we send it will ever land
                # again). Both mean the same thing here — this pid is no
                # longer something eyeball can act on — and the answer to
                # both is to stop claiming it, rather than to escape this
                # coroutine as a background task's exception and surface
                # as a stop failure through `_finish_stop`.
                await self._settle_reaper(name)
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
            except (ProcessLookupError, PermissionError):
                pass

            # Settle rather than polling proc.poll() directly here: both
            # would notice the same exit, and whichever ran second would
            # race _forget. Draining the reaper through the same helper
            # every exit path in this method uses makes the order certain.
            await self._settle_reaper(name)
            self._forget(name)

    def _step_row(self, step: Step, service: Service) -> dict:
        """One step, shaped for the API — `cwd_abs` computed here, not by the caller.

        `step_cwd`'s inheritance rule — an empty `cwd` means the *service's*
        directory, not the repo root — is exactly the kind of thing two
        implementations drift on. Computing the absolute path once, here,
        server-side, means the dashboard's copy buttons paste exactly what
        the step will actually run in without re-deriving that rule
        themselves.
        """
        return {
            "cmd": step.cmd,
            "cwd": step.cwd,
            "cwd_abs": str(step_cwd(step, service, self.repo_root)),
            "timeout": step.timeout,
        }

    async def status(self, services: list[Service]) -> list[dict]:
        """One row per declared service, in declaration order.

        The resolution rule, in one place, in the order it is decided:

        1. the probe outranks everything — if something answers, the
           human can look at the page, whatever we think we know. That is
           true even for a service we do not own, or one that visibly
           crashed: the port is held, so the page is
           there to look at, and the useful affordance is the stop-by-hand
           command, not a Start button that would fail to bind
        2. a sequence in flight owns nothing and serves nothing yet, so
           without this a multi-step start would read `down` while
           actively running
        3. only a START failure is a crash; a stop step that failed
           leaves a service that is, factually, still up
        4. what we own decides it next: an owned process with no url to
           answer is `up` the moment it exists — only a declared url
           (or health beat) gets to hold it at `starting` until something actually responds
        5. the exit code decides everything else — a nonzero code is a
           crash, a zero code is NOT: `docker compose up -d` returns, and
           calling that `exited 0` would flash a failure at the moment it
           worked — so a record with no failing code means "we ran it,
           and nothing answers yet"
        """
        answers = await asyncio.gather(
            *(probe(s.probe_url) if s.probe_url else _no_url() for s in services)
        )

        rows = []
        for service, answered in zip(services, answers):
            owned = self.owned(service.name)
            record = self.record(service.name)
            code = self.exit_code(service.name)
            failure = self._failure.get(service.name)

            if answered is True:
                state = "up"
            elif self._phase.get(service.name) == "start":
                state = "starting"
            elif failure is not None and failure.phase == "start":
                state = "exited"
            elif owned is not None:
                state = "starting" if service.probe_url else "up"
            elif code is not None and code != 0:
                state = "exited"
            elif record is not None or code == 0:
                # `or code == 0` is belt-and-braces, not reachable on its
                # own: `_reap` never clears the state-file record when it
                # sets an exit code, and `_forget` is the only thing that
                # ever clears either, always together — so `record is not
                # None` is already true in every case `code == 0` is. Left
                # in because the brief calls for it and it costs nothing;
                # do not go looking for a test that can make it the
                # deciding half of this `or`, because there is not one.
                state = "starting"
            else:
                state = "down"

            rows.append({
                "name": service.name,
                "start": [self._step_row(st, service) for st in service.start],
                "stop": [self._step_row(st, service) for st in service.stop],
                "cwd": service.cwd,
                "cwd_abs": str(resolved_cwd(service, self.repo_root)),
                "url": service.url,
                "state": state,
                "ours": owned is not None,
                "pid": owned.pid if owned else None,
                "started_at": owned.started_at if owned else None,
                "exit_code": code,
                "phase": self._phase.get(service.name),
                "step": (
                    {"index": p.index, "total": p.total, "cmd": p.cmd}
                    if (p := self._progress.get(service.name)) else None
                ),
                "failure": (
                    {"phase": failure.phase, "index": failure.index,
                     "cmd": failure.cmd, "exit_code": failure.exit_code,
                     "error": failure.error}
                    if failure else None
                ),
            })
        return rows

    async def aclose(self) -> None:
        """Cancel every pending reaper, and every sequence still in flight.

        It stops one thing, and only this one: a sequence — a start or a
        stop — that is still running a step of its own. Cancelling those
        tasks propagates into `sequence.wait_for`, which kills the step's
        process group, so a `docker compose down` caught mid-run is
        signalled by this method. That is the narrow, deliberate
        exception to "eyeball signals only what it spawned": a step
        process is one this Supervisor spawned moments ago and is still
        holding open, and leaving it running would outlive the loop that
        was supposed to own it.

        What this method never signals is the service itself — the final
        start step's process group, the thing eyeball owns and the human
        is using. A stop cut off here therefore genuinely never finished
        stopping it, which is the intended outcome: teardown must not
        kill a service nobody asked to stop.

        Nothing in production calls this. It is an affordance for tests
        and for embedders: a suite that builds a Supervisor per test needs
        the pending reapers gone before the loop closes, and anything that
        creates and discards a Supervisor inside a longer-lived process
        needs the same. `eyeball serve` instead tears down through
        `asyncio.run`, which cancels every pending task and closes the
        loop on its own — the same outcome for the reapers, reached
        without threading a shutdown hook through the most delicate
        function in the CLI.

        Whichever route teardown takes, the human's services must survive
        it, so a reaper for a service nobody stopped is cancelled rather
        than awaited to completion — awaiting it would hang this coroutine
        on a `sleep 30` nobody asked to end. Before cancelling, each such
        process is moved into the module-level `_left_running` set:
        cancelling drops this Supervisor's own reference to it, and once
        this Supervisor itself is dropped, letting the *last* reference
        to a still-running `Popen` disappear is exactly what raises the
        ResourceWarnings `_left_running`'s docstring describes. Reapers
        are only bookkeeping: cancelling one signals nothing, and the
        service it was watching keeps running.

        One honest residual: `_left_running` protects against the warning
        firing *during* the process's life, the moment this Supervisor's
        own references are dropped, but it cannot protect against it
        firing at final interpreter shutdown, when module globals
        (including `_left_running` itself) are cleared and the `Popen`
        becomes unreachable while its child is still running. At that
        point Python may print `ResourceWarning: subprocess N is still
        running` to stderr. That is not fixable from here without lying
        about the process's state (e.g. faking a `returncode`), it is
        outside any test's reach (shutdown-time deallocator warnings run
        after pytest's own per-test warning capture has nothing left to
        catch them with), and it is invisible in production under
        Python's default warning filters. An honest warning beats a fake
        `returncode`.
        """
        # Any start still in flight holds this service's lock and, if
        # cancelled here, needs the same drain `stop()` gives it — otherwise
        # its own reaper (once the final step spawns) could still be
        # created after this method has already captured `self._reapers`
        # below.
        for name in list(self._sequences):
            await self.cancel_sequence(name)

        # A backgrounded stop can itself be mid-step — a declared stop
        # step is an arbitrary command, same as a start step — when this
        # Supervisor is torn down. `stop_in_background` tasks are tracked
        # separately (`_stop_tasks`, not `_sequences`) precisely so this
        # loop can find and cancel them here; cancelling kills the
        # currently running step's process group via `sequence.wait_for`'s
        # own cancellation handling, the same mechanism `cancel_sequence`
        # relies on for a start.
        for name, task in list(self._stop_tasks.items()):
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        reapers = list(self._reapers.items())
        self._reapers.clear()
        for name, reaper in reapers:
            proc = self._procs.get(name)
            # poll(), not the cached returncode — same reasoning as
            # _settle_reaper: a process that already exited but that
            # _reap has not yet noticed must still be reaped here, or it
            # is parked in _left_running with its reaper cancelled and
            # nothing left to ever poll it again, i.e. a permanent
            # zombie for whatever remains of this process's life.
            if proc is not None and proc.poll() is None:
                _left_running.add(proc)
            reaper.cancel()
        for _, reaper in reapers:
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
