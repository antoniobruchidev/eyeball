"""Watch the Bash commands Claude runs inside eyeball's terminals, read only.

Claude Code runs each Bash tool call as a direct child of the `claude`
process: `bash -c '<snapshot preamble> && eval <cmd> && pwd -P …'` with
stdout/stderr redirected to `…/<conversation>/tasks/<task>.output`. That
child calls setsid, so it is NOT a member of eyeball's PTY session; it is
found by its ppid, starting from the `claude` pids that ARE members.

Every `POLL_SECONDS` one tick:

1. scans the proc tree once (in a thread: ~8ms with hundreds of processes,
   see `terminal.session_members`) for `claude` pids in a live terminal
   session and their not-yet-seen children;
2. turns each new child into a block (or ignores it: not a Bash call, an
   unrecognised shape, or every program in it muted);
3. reads what each block's `.output` file gained since the last tick, and
   ends the blocks whose process is gone after a final read.

Nothing here writes to, signals or otherwise touches Claude's processes or
files: the output file is opened O_RDONLY and only read.

Exit status is not visible from /proc (Claude reaps its own children); it
arrives separately through `report_outcome`, from a report-only hook. The
hook fires after the shell exits, so a block very often ends here first.
An ended block therefore waits `OUTCOME_WINDOW_SECONDS` for its outcome
before the store records it as `finished`; a late outcome sends a second
`end` frame that corrects the first. A block that never gets one
(background commands, whose hook fires at launch and is dropped by the
route) ends `finished`. An outcome that matches no observed block is a
command too fast for the poll, and becomes a complete block of its own.

A session's conversation changes when Claude starts a new one in the same
terminal (`/clear`, or quitting and starting again); a `{"conversation": id}`
frame says so before the new conversation's first block, and the viewer
starts over from it.

Live frames never depend on the on-disk log: saving can stop (budget full
of kept conversations, per-command cap) while streaming carries on.
"""

from __future__ import annotations

import asyncio
import codecs
import itertools
import json
import logging
import os
import secrets
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import terminal
from .commandparse import BashCall, is_unsupported_shape, parse_bash_call, programs
from .commandstore import CommandStore

logger = logging.getLogger("eyeball")

POLL_SECONDS = 0.25
# Per file per tick while the command runs: 256 KiB/s of live output is far
# more than anyone reads, and it bounds the work a `yes` can cause.
READ_BYTES = 64 * 1024
# Once the process is gone the file stops growing, but a fast writer may
# have left far more than the per-tick reads kept up with. Read this much
# more and count the rest as not saved, rather than block the loop on it.
FINAL_READ_BYTES = 4 * 1024 * 1024
OUTCOME_WINDOW_SECONDS = 30.0
SUBSCRIBER_QUEUE_FRAMES = terminal.CLIENT_QUEUE_FRAMES
# What a newly attached viewer gets of a block that is not fully on disk.
LIVE_TAIL_CHARS = 1024 * 1024

AGENT = "claude"


@dataclass(frozen=True)
class _Proc:
    comm: str
    state: str
    ppid: int
    sid: int
    # Field 22 (starttime) tells a reused pid from the process we saw.
    start: str


@dataclass(frozen=True)
class _Child:
    session_id: str
    parent: int
    key: tuple[int, str]
    comm: str
    cmdline: list[str]
    fd1: str


@dataclass
class _Block:
    seq: int
    session_id: str
    parent: int
    key: tuple[int, str]
    call: BashCall
    programs: list[str]
    started_at: float
    t0: float
    decoder: codecs.IncrementalDecoder = field(
        default_factory=lambda: codecs.getincrementaldecoder("utf-8")(errors="replace"))
    fd: int | None = None
    offset: int = 0
    tail: str = ""
    saved: bool = True
    unread: int = 0
    # Bytes the store raised on, so never saved and not in its own count.
    lost: int = 0
    # The tail was cut to LIVE_TAIL_CHARS at least once.
    cut: bool = False
    # A matched hook's output, kept until the final read shows whether the
    # block read anything of its own.
    hook_output: str | None = None
    outcome: tuple[str, int | None] | None = None
    duration: float | None = None
    ended_at: float | None = None

    @property
    def id(self) -> str:
        return self.call.task_id

    def end_frame(self, not_saved: int) -> dict:
        """`not_saved`: the store's refusals so far (`CommandStore.not_saved`);
        the block adds the bytes it never handed over."""
        state, exit_code = self.outcome or ("finished", None)
        return {"end": {"id": self.id, "state": state, "exit_code": exit_code,
                        "duration": self.duration, "saved": self.saved,
                        "not_saved_bytes": not_saved + self.unread + self.lost}}

    def status(self) -> dict:
        state, exit_code = self.outcome or ("finished", None)
        return {"state": state, "exit_code": exit_code, "duration": self.duration,
                "not_saved_bytes": self.unread + self.lost}

    def earlier_bytes(self) -> int:
        """About how many bytes came before the tail: exact for valid UTF-8,
        close otherwise (a replaced byte re-encodes as three)."""
        return max(0, self.offset - len(self.tail.encode())) if self.cut else 0

    def as_dict(self, not_saved: int) -> dict:
        if self.ended_at is None:
            state, exit_code = "running", None
        else:
            state, exit_code = self.outcome or ("finished", None)
        return {"id": self.id, "command": self.call.command, "programs": list(self.programs),
                "started_at": self.started_at, "output": self.tail,
                "earlier_bytes": self.earlier_bytes(), "state": state,
                "exit_code": exit_code, "duration": self.duration, "saved": self.saved,
                "not_saved_bytes": not_saved + self.unread + self.lost}


class Subscriber:
    """One viewer's frames for one terminal session.

    `None` on the queue is the eviction sentinel, as on `terminal.Client`:
    it is what wakes a consumer parked on `queue.get()` after it was
    dropped for falling behind. On `None`, stop and close.
    """

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.queue: asyncio.Queue[dict | None] = asyncio.Queue(SUBSCRIBER_QUEUE_FRAMES)
        self.alive = True


def _read_stat(path: Path) -> _Proc | None:
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError):
        return None
    # comm (field 2) is parenthesised and may contain spaces and ')', so the
    # positional fields start after the LAST ')' (as `session_members`).
    head, _, rest = text.rpartition(")")
    fields = rest.split()
    if len(fields) < 20:
        return None
    try:
        return _Proc(head.partition("(")[2], fields[0], int(fields[1]), int(fields[3]), fields[19])
    except ValueError:
        return None


def _scan(proc: Path, sessions: dict[int, str], known: set[tuple[int, str]]
          ) -> tuple[dict[int, _Proc], list[_Child]]:
    """Every process, plus the unseen live children of in-session claudes.

    Blocking file reads only; runs in a thread.
    """
    procs: dict[int, _Proc] = {}
    try:
        entries = os.listdir(proc)
    except OSError:
        return procs, []
    for entry in entries:
        if entry.isdigit():
            p = _read_stat(proc / entry / "stat")
            if p is not None:
                procs[int(entry)] = p
    claudes = {pid: sessions[p.sid] for pid, p in procs.items()
               if p.comm == AGENT and p.state != "Z" and p.sid in sessions}
    children = []
    for pid, p in procs.items():
        if p.ppid not in claudes or p.state == "Z" or (pid, p.start) in known:
            continue
        try:
            raw = (proc / str(pid) / "cmdline").read_bytes()
            fd1 = os.readlink(proc / str(pid) / "fd" / "1")
        except (FileNotFoundError, ProcessLookupError):
            continue  # gone between the listing and the read
        except OSError:
            continue  # not ours to read; nothing to show
        cmdline = [a.decode(errors="replace") for a in raw.split(b"\0")]
        if cmdline and cmdline[-1] == "":
            cmdline.pop()
        children.append(_Child(claudes[p.ppid], p.ppid, (pid, p.start), p.comm, cmdline, fd1))
    return procs, children


def complete_snapshot(store: CommandStore, live: dict) -> dict:
    """What a newly attached viewer starts from: `live` (from
    `CommandWatcher.live_snapshot`) plus the finished blocks on disk.

    Blocking reads, run in a thread; it is handed only plain data and the
    store (which has its own lock), never the watcher. Stored blocks come
    first in start order, then the in-memory ones. A stored record whose
    block is in `live`, or began after the copy, is left out: the first
    is already there, the second arrives as frames.
    """
    conversation = live["conversation_id"]
    in_flight = {b["id"] for b in live["blocks"]}
    stored = []
    if conversation is not None:
        try:
            # The end of each log only, as for a block still in memory: a
            # snapshot of a long conversation must not be gigabytes.
            records = store.commands(conversation, tail_bytes=LIVE_TAIL_CHARS)
        except (OSError, ValueError):
            records = []
        for r in records:
            started_at = r.get("started_at") or 0
            if r.get("task_id") in in_flight or started_at >= live["cutoff"]:
                continue
            stored.append({
                "id": r.get("task_id"), "command": r.get("command", ""),
                "programs": r.get("programs", []), "started_at": started_at,
                "output": r.get("output", ""), "earlier_bytes": r.get("earlier_bytes", 0),
                "state": r.get("state", "finished"),
                "exit_code": r.get("exit_code"), "duration": r.get("duration"),
                "saved": not r.get("not_saved_bytes"),
                "not_saved_bytes": r.get("not_saved_bytes") or 0})
    try:
        usage = store.usage(running=set(live["running"]))
    except OSError:
        usage = {}
    return {"conversation_id": conversation,
            "blocks": sorted(stored, key=lambda b: b["started_at"]) + list(live["blocks"]),
            "unsupported": live["unsupported"],
            "usage": usage}


def snapshot_message(store: CommandStore, live: dict, linux: bool) -> str:
    """The socket's first frame as text. Serialising is part of the work
    the thread does: a snapshot can still be megabytes."""
    return json.dumps({"snapshot": {**complete_snapshot(store, live), "linux": linux}})


class CommandWatcher:
    def __init__(
        self,
        registry: terminal.Registry,
        store: CommandStore,
        muted: Callable[[], set[str]],
        note_skipped: Callable[[list[str]], None],
        proc: Path = Path("/proc"),
        clock=time.monotonic,
    ):
        self._registry = registry
        self._store = store
        self._muted = muted
        self._note_skipped = note_skipped
        self._proc = Path(proc)
        self._clock = clock
        self._seq = itertools.count()
        # Blocks whose process is alive, by process identity.
        self._live: dict[tuple[int, str], _Block] = {}
        # Ended blocks still waiting (OUTCOME_WINDOW_SECONDS) for an outcome;
        # the store has not finished them yet.
        self._ended: list[_Block] = []
        # Children that are not (shown) Bash calls, so they are read once.
        self._ignored: set[tuple[int, str]] = set()
        # Hidden calls whose outcome is still to come, so the hook's report
        # is swallowed rather than counted again or built into a block: by
        # process while it runs, then for the window once it is gone.
        self._hidden_live: dict[tuple[int, str], tuple[str, str, str]] = {}
        self._hidden_ended: list[tuple[str, str, str, float]] = []
        self._subscribers: dict[str, set[Subscriber]] = {}
        self._conversation: dict[str, str] = {}
        self._unsupported: set[str] = set()
        self._last_usage: dict | None = None

    # -- viewers ---------------------------------------------------------

    def subscribe(self, session_id: str) -> Subscriber:
        sub = Subscriber(session_id)
        self._subscribers.setdefault(session_id, set()).add(sub)
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        subs = self._subscribers.get(sub.session_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                del self._subscribers[sub.session_id]

    def _deliver(self, sub: Subscriber, frame: dict) -> None:
        """Queue one frame, evicting the viewer if it has fallen behind.

        The discipline of `terminal.Session._deliver`: drop one queued frame
        to make room for the sentinel, and balance its `task_done()`.
        """
        try:
            sub.queue.put_nowait(frame)
        except asyncio.QueueFull:
            sub.alive = False
            self.unsubscribe(sub)
            try:
                sub.queue.get_nowait()
                sub.queue.task_done()
            except asyncio.QueueEmpty:
                pass
            try:
                sub.queue.put_nowait(None)
            except asyncio.QueueFull:
                pass

    def _send(self, session_id: str, frame: dict) -> None:
        for sub in list(self._subscribers.get(session_id, ())):
            self._deliver(sub, frame)

    def _send_usage(self) -> None:
        try:
            usage = self._store.usage()
        except OSError:
            return
        if usage == self._last_usage:
            return
        self._last_usage = usage
        for session_id in list(self._subscribers):
            self._send(session_id, {"usage": usage})

    def live_snapshot(self, session_id: str) -> dict:
        """This session's in-memory state, copied as plain data (R15).

        Taken on the event loop in the same synchronous step as `subscribe`,
        so every frame queued after it is news: nothing is shown twice and
        nothing is lost. The result shares nothing with the watcher, so a
        worker thread may hold it while the loop carries on.

        Blocks still in memory (running, or ended and waiting for an
        outcome) carry their output so far: the in-memory tail, the last
        `LIVE_TAIL_CHARS` of it. Not the disk log: the log goes on growing
        while the thread reads it, and every byte that lands there is also
        a frame on its way.

        `cutoff` is the wall-clock moment of the copy. A block begun after
        it reaches the viewer as frames, so `complete_snapshot` leaves its
        stored record out.
        """
        conversation = self._conversation.get(session_id)
        blocks = ([b.as_dict(self._store_not_saved(b)) for b in self._in_memory()
                   if b.call.conversation_id == conversation]
                  if conversation is not None else [])
        return {"conversation_id": conversation, "blocks": blocks,
                "unsupported": session_id in self._unsupported,
                "running": sorted(self.running_conversations()),
                "cutoff": time.time()}

    def snapshot(self, session_id: str) -> dict:
        """Both halves at once, for a caller with no loop to protect."""
        return complete_snapshot(self._store, self.live_snapshot(session_id))

    def _store_not_saved(self, b: _Block) -> int:
        try:
            return self._store.not_saved(b.call.conversation_id, b.id)
        except (OSError, ValueError):
            return 0

    def _end_frame(self, b: _Block) -> dict:
        return b.end_frame(self._store_not_saved(b))

    def _set_conversation(self, session_id: str, conversation_id: str) -> None:
        """Note the session's conversation; a change is announced, so the
        viewer drops the old conversation's blocks before the new ones
        arrive. A new conversation is a fresh look at the shape too."""
        if self._conversation.get(session_id) == conversation_id:
            return
        self._conversation[session_id] = conversation_id
        self._unsupported.discard(session_id)
        self._send(session_id, {"conversation": conversation_id})

    # -- outcomes --------------------------------------------------------

    def _in_memory(self) -> list[_Block]:
        return sorted([*self._live.values(), *self._ended], key=lambda b: b.seq)

    def report_outcome(self, session_id: str, conversation_id: str, command: str,
                       state: str, exit_code: int | None, output: str | None = None) -> bool:
        """Attach a hook's outcome to the oldest block it can belong to.

        Candidates: same session, conversation and command, no outcome yet,
        still running or ended within the window. Two parallel identical
        commands therefore take one outcome each, in start order. Commands
        compare with trailing whitespace stripped on both sides (R14): the
        /proc parse keeps a trailing newline verbatim, and nothing promises
        the hook's copy is not trimmed.

        With no candidate the command was too fast for the poll: its process
        came and went between two scans and Claude deleted its .output file
        when it ended, so the hook is the only witness. It becomes a complete
        block of its own (R11) and False is returned (nothing was matched).

        A matched block that read nothing (its .output file was gone before
        the first open) takes the hook's output instead; one still running
        keeps it until its final read says whether it is needed.
        """
        self._expire(self._clock())
        wanted = command.rstrip()
        for b in self._in_memory():
            if (b.session_id == session_id and b.call.conversation_id == conversation_id
                    and b.call.command.rstrip() == wanted and b.outcome is None):
                b.outcome = (state, exit_code)
                if b.ended_at is None:
                    b.hook_output = output
                else:
                    self._ended.remove(b)
                    self._use_hook_output(b, output)
                    self._send(b.session_id, self._end_frame(b))
                    self._finish(b)
                return True
        if self._swallow_hidden((session_id, conversation_id, command)):
            return False
        self._hook_block(session_id, conversation_id, command, state, exit_code, output)
        return False

    def _use_hook_output(self, b: _Block, output: str | None) -> None:
        if output and b.offset == 0:
            self._feed(b, output.encode(errors="replace"), final=True)

    def _swallow_hidden(self, call: tuple[str, str, str]) -> bool:
        """Consume the oldest hidden call this outcome belongs to, if any.

        Commands compare stripped of trailing whitespace, as in
        `report_outcome`."""
        def same(hidden) -> bool:
            return (hidden[0], hidden[1], hidden[2].rstrip()) == (call[0], call[1],
                                                                   call[2].rstrip())

        for i, (*hidden, _at) in enumerate(self._hidden_ended):
            if same(hidden):
                del self._hidden_ended[i]
                return True
        for key, hidden in self._hidden_live.items():
            if same(hidden):
                del self._hidden_live[key]
                return True
        return False

    def _hook_block(self, session_id: str, conversation_id: str, command: str,
                    state: str, exit_code: int | None, output: str | None) -> None:
        """A block known only from its outcome: begun, filled and finished at once."""
        progs = programs(command)
        if progs and all(p in self._muted() for p in progs):
            self._note_skipped(progs)
            return
        # "hook-" cannot collide with a task id parsed from /proc (those are
        # alphanumeric), and still fits the store's task-id pattern.
        block_id = f"hook-{secrets.token_hex(6)}"
        started_at = time.time()
        data = output.encode(errors="replace") if output else b""
        saved = True
        # Until the store says otherwise, nothing of it is saved.
        not_saved = len(data)
        try:
            self._store.begin(conversation_id, block_id, command, progs, started_at)
        except (OSError, ValueError):
            logger.warning("could not save command %s", block_id, exc_info=True)
            saved = False
        else:
            # Begun means protected from eviction until finished, so the
            # finish happens whatever the append does.
            unsaved = 0
            try:
                if data:
                    saved = self._store.append(conversation_id, block_id, data)
            except (OSError, ValueError):
                logger.warning("could not save command %s", block_id, exc_info=True)
                saved, unsaved = False, len(data)
            finally:
                try:
                    # No duration: the hook does not say how long it ran.
                    not_saved = self._store.finish(
                        conversation_id, block_id,
                        {"state": state, "exit_code": exit_code,
                         "duration": None, "not_saved_bytes": unsaved})
                except (OSError, ValueError):
                    logger.warning("could not record the end of command %s", block_id,
                                   exc_info=True)
        self._set_conversation(session_id, conversation_id)
        self._send(session_id, {"start": {"id": block_id, "command": command,
                                          "programs": list(progs), "started_at": started_at}})
        if output:
            self._send(session_id, {"output": {"id": block_id, "text": output}})
        self._send(session_id, {"end": {"id": block_id, "state": state, "exit_code": exit_code,
                                        "duration": None, "saved": saved,
                                        "not_saved_bytes": not_saved}})
        self._send_usage()

    def _expire(self, now: float) -> None:
        self._hidden_ended = [h for h in self._hidden_ended
                              if now - h[3] <= OUTCOME_WINDOW_SECONDS]
        for b in [b for b in self._ended if now - b.ended_at > OUTCOME_WINDOW_SECONDS]:
            self._ended.remove(b)
            self._finish(b)

    # -- store -----------------------------------------------------------

    def _finish(self, b: _Block) -> None:
        try:
            self._store.finish(b.call.conversation_id, b.id, b.status())
        except (OSError, ValueError):
            logger.warning("could not record the end of command %s", b.id, exc_info=True)

    def running_conversations(self) -> set[str]:
        """Conversations the store must not evict: any with a block in
        memory, and the one each live terminal session is in."""
        live = {s.id for s in self._registry.live_sessions()}
        return ({b.call.conversation_id for b in self._in_memory()}
                | {c for s, c in self._conversation.items() if s in live})

    # -- the loop --------------------------------------------------------

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self.tick()
                except Exception:
                    # One bad tick must not end the mirroring for good.
                    logger.exception("commands watcher tick failed")
                await asyncio.sleep(POLL_SECONDS)
        finally:
            self.close()

    async def tick(self) -> None:
        self._expire(self._clock())
        sessions = {s.pid: s.id for s in self._registry.live_sessions()}
        live_ids = set(sessions.values())
        for s in [s for s in self._conversation if s not in live_ids]:
            del self._conversation[s]
        if sessions or self._live or self._hidden_live:
            known = set(self._live) | self._ignored
            procs, children = await asyncio.to_thread(_scan, self._proc, sessions, known)
            for child in children:
                self._discover(child)
            self._ignored = {k for k in self._ignored
                             if k[0] in procs and procs[k[0]].start == k[1]}
            now = self._clock()
            for key in [k for k in self._hidden_live if k not in self._ignored]:
                self._hidden_ended.append((*self._hidden_live.pop(key), now))
            for key, b in list(self._live.items()):
                p = procs.get(key[0])
                if p is None or p.start != key[1] or p.state == "Z" or p.ppid != b.parent:
                    self._end(b)
                else:
                    self._feed(b, self._read(b, READ_BYTES))

    def _discover(self, child: _Child) -> None:
        call = parse_bash_call(child.cmdline, child.fd1)
        if call is None:
            if (child.session_id not in self._unsupported
                    and is_unsupported_shape(child.cmdline, child.fd1)):
                self._unsupported.add(child.session_id)
                self._send(child.session_id, {"unsupported": True})
            # A child still named `claude` has forked but not exec'd yet;
            # look again next tick instead of writing it off.
            if child.comm != AGENT:
                self._ignored.add(child.key)
            return
        progs = programs(call.command)
        if progs:
            muted = self._muted()
            if all(p in muted for p in progs):
                # Hidden means hidden: not shown, streamed or stored.
                self._note_skipped(progs)
                self._ignored.add(child.key)
                self._hidden_live[child.key] = (child.session_id, call.conversation_id,
                                                call.command)
                return
        b = _Block(next(self._seq), child.session_id, child.parent, child.key, call, progs,
                   started_at=time.time(), t0=self._clock())
        try:
            self._store.begin(call.conversation_id, call.task_id, call.command, progs,
                              b.started_at)
        except (OSError, ValueError):
            logger.warning("could not start saving command %s", call.task_id, exc_info=True)
            b.saved = False
        self._live[child.key] = b
        self._set_conversation(child.session_id, call.conversation_id)
        self._send(b.session_id, {"start": {"id": b.id, "command": call.command,
                                            "programs": list(progs),
                                            "started_at": b.started_at}})

    def _read(self, b: _Block, limit: int) -> bytes:
        if b.fd is None:
            try:
                # O_NONBLOCK: should the path ever be a FIFO, a read must
                # not park the event loop.
                fd = os.open(b.call.output_path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                return b""  # not created yet, or already cleaned up
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    os.close(fd)
                    return b""
            except OSError:
                os.close(fd)
                return b""
            b.fd = fd
        chunks, total = [], 0
        while total < limit:
            try:
                chunk = os.read(b.fd, min(READ_BYTES, limit - total))
            except OSError:
                break
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks)

    def _feed(self, b: _Block, data: bytes, final: bool = False) -> None:
        if data:
            try:
                saved = self._store.append(b.call.conversation_id, b.id, data)
            except (OSError, ValueError):
                saved = False
                b.lost += len(data)
            if not saved and b.saved:
                b.saved = False
                self._send_usage()
            b.offset += len(data)
        text = b.decoder.decode(data, final=final)
        if text:
            tail = b.tail + text
            if len(tail) > LIVE_TAIL_CHARS:
                tail, b.cut = tail[-LIVE_TAIL_CHARS:], True
            b.tail = tail
            self._send(b.session_id, {"output": {"id": b.id, "text": text}})

    def _end(self, b: _Block) -> None:
        """The process is gone: final read, `end` frame, and either finish
        now (outcome in hand) or wait the window for one."""
        del self._live[b.key]
        self._feed(b, self._read(b, FINAL_READ_BYTES), final=True)
        if b.fd is not None:
            try:
                # Whatever is left past the final read is counted, not read.
                b.unread = max(0, os.fstat(b.fd).st_size - b.offset)
            except OSError:
                pass
            os.close(b.fd)
            b.fd = None
        if b.unread:
            b.saved = False
        self._use_hook_output(b, b.hook_output)
        b.hook_output = None
        now = self._clock()
        b.duration = round(now - b.t0, 3)
        b.ended_at = now
        self._send(b.session_id, self._end_frame(b))
        if b.outcome is not None:
            self._finish(b)
        else:
            self._ended.append(b)
        self._send_usage()

    def close(self) -> None:
        """Finish every block this watcher began; the store protects a
        conversation from eviction until its blocks are finished.

        Output written since the last tick is not read on shutdown: the
        blocks end with what they had.
        """
        for b in list(self._live.values()):
            if b.fd is not None:
                os.close(b.fd)
                b.fd = None
            b.duration = round(self._clock() - b.t0, 3)
            self._finish(b)
        self._live.clear()
        for b in self._ended:
            self._finish(b)
        self._ended.clear()
