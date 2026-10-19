"""Command history on disk, under a per-repo byte budget.

The commands companion mirrors the Bash commands Claude runs; this module is
where their output lives so a dashboard reload (or a server restart) does not
lose it. Layout, one directory per Claude conversation:

    <root>/<conversation>/meta.json     keep, started_at, last_active
    <root>/<conversation>/<task>.json   command, programs, outcome
    <root>/<conversation>/<task>.log    raw output bytes

Reading hands back the END of each log (`tail_bytes`) with a count of the
bytes before it: a 64 MiB log in a snapshot or a History page would stall
the server serialising it and the browser drawing it. The whole log is one
command at a time, on demand (`output`).

Only the `.log` bytes count against the budget: the json files are a few
hundred bytes each, and counting them would make "N bytes of output" lie.

Eviction is by `last_active` (touched on begin/append/finish), so a resumed
conversation counts as fresh. Kept and running conversations are never
evicted; when the budget is full of those, saving stops (append returns False)
instead of deleting anything the user asked to keep.

Ids come from paths parsed out of /proc, so they are validated before they
touch the filesystem: nothing can write outside the root.

Dirs are created 0700 and files 0600 at creation (never chmod afterwards), so
there is no window in which output is readable by other users.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

COMMAND_CAP_BYTES = 64 * 1024 * 1024
WARN_FRACTION = 0.75
# meta.json is rewritten on every append otherwise; a second of staleness in
# "least recently active" is irrelevant to eviction order.
_TOUCH_INTERVAL = 1.0

_CONVERSATION_RE = re.compile(r"^[0-9a-f-]{36}$")
_TASK_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def history_root(eyeball_dir: Path, home: Path | None = None) -> Path:
    """`~/.eyeball/<repo folder>-<sha1(repo root)[:8]>/commands`.

    The repo's folder name, not the configured `project` label: renaming
    the tab must not orphan the history, and a label is free text (a `/`
    in it would nest directories). Anything outside [A-Za-z0-9._-] becomes
    `_`. The hash keeps two repos that share a folder name apart.
    """
    repo_root = Path(eyeball_dir).resolve().parent
    digest = hashlib.sha1(str(repo_root).encode()).hexdigest()[:8]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", repo_root.name) or "repo"
    return (home or Path.home()) / ".eyeball" / f"{name}-{digest}" / "commands"


def _mkdir_private(path: Path) -> None:
    if path.is_dir():
        return
    _mkdir_private(path.parent)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass


def _write_private(path: Path, data: bytes) -> None:
    """Write a whole file atomically, born 0600."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_tail(path: Path, limit: int | None) -> tuple[bytes, int]:
    """The last `limit` bytes of a file (all of it for None) and how many
    came before them. A tail never starts inside a UTF-8 character: the
    continuation bytes a cut would leave are counted as earlier instead."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        start = 0 if limit is None else max(0, size - limit)
        f.seek(start)
        data = f.read() if limit is None else f.read(limit)
    if start:
        skip = 0
        while skip < min(3, len(data)) and 0x80 <= data[skip] <= 0xBF:
            skip += 1
        data, start = data[skip:], start + skip
    return data, start


class CommandStore:
    def __init__(
        self,
        root: Path,
        budget_bytes: Callable[[], int],
        running: Callable[[], set[str]] = set,
        clock=time.time,
    ):
        self.root = Path(root)
        self._budget = budget_bytes
        self._running = running
        self._clock = clock
        self._lock = threading.RLock()
        # conversation -> output bytes; None until first needed, then adjusted
        # on append so the hot path never walks the tree.
        self._sizes: dict[str, int] | None = None
        # (conversation, task) -> [saved, not_saved] for commands in flight.
        self._open: dict[tuple[str, str], list[int]] = {}
        self._touched: dict[str, float] = {}

    # -- paths -----------------------------------------------------------

    @staticmethod
    def _check(conversation_id: str, task_id: str | None = None) -> None:
        if not isinstance(conversation_id, str) or not _CONVERSATION_RE.match(conversation_id):
            raise ValueError(f"bad conversation id: {conversation_id!r}")
        if task_id is not None and (not isinstance(task_id, str) or not _TASK_RE.match(task_id)):
            raise ValueError(f"bad task id: {task_id!r}")

    def _dir(self, conversation_id: str) -> Path:
        return self.root / conversation_id

    # -- meta ------------------------------------------------------------

    def _meta(self, conversation_id: str) -> dict:
        return _read_json(self._dir(conversation_id) / "meta.json")

    def _write_meta(self, conversation_id: str, meta: dict) -> None:
        _write_private(self._dir(conversation_id) / "meta.json", json.dumps(meta).encode())

    def _touch(self, conversation_id: str, force: bool = True) -> None:
        now = self._clock()
        if not force and now - self._touched.get(conversation_id, -_TOUCH_INTERVAL) < _TOUCH_INTERVAL:
            return
        meta = self._meta(conversation_id)
        meta.setdefault("keep", False)
        meta.setdefault("started_at", now)
        meta["last_active"] = now
        self._write_meta(conversation_id, meta)
        self._touched[conversation_id] = now

    # -- size accounting -------------------------------------------------

    def _scan_conversation(self, conversation_id: str) -> int:
        total = 0
        try:
            with os.scandir(self._dir(conversation_id)) as it:
                for entry in it:
                    if entry.name.endswith(".log"):
                        try:
                            total += entry.stat().st_size
                        except OSError:
                            pass
        except OSError:
            pass
        return total

    def _all_sizes(self) -> dict[str, int]:
        if self._sizes is None:
            sizes: dict[str, int] = {}
            try:
                with os.scandir(self.root) as it:
                    for entry in it:
                        if entry.is_dir() and _CONVERSATION_RE.match(entry.name):
                            sizes[entry.name] = self._scan_conversation(entry.name)
            except OSError:
                pass
            self._sizes = sizes
        return self._sizes

    def _total(self) -> int:
        return sum(self._all_sizes().values())

    def _evictable(self, running: set[str]) -> list[tuple[float, str]]:
        """Non-kept, non-running conversations, least recently active first.

        A conversation with a command this store has begun and not finished is
        protected too, whatever the `running` callback says.
        """
        running = running | {cid for cid, _ in self._open}
        out = []
        for cid in self._all_sizes():
            if cid in running:
                continue
            meta = self._meta(cid)
            if meta.get("keep"):
                continue
            out.append((float(meta.get("last_active", 0)), cid))
        return sorted(out)

    def _remove(self, conversation_id: str) -> None:
        shutil.rmtree(self._dir(conversation_id), ignore_errors=True)
        self._all_sizes().pop(conversation_id, None)
        self._touched.pop(conversation_id, None)
        for key in [k for k in self._open if k[0] == conversation_id]:
            del self._open[key]

    # -- writing ---------------------------------------------------------

    def begin(self, conversation_id: str, task_id: str, command: str,
              programs: list[str], started_at: float) -> None:
        self._check(conversation_id, task_id)
        with self._lock:
            d = self._dir(conversation_id)
            _mkdir_private(d)
            self._touch(conversation_id)
            self._all_sizes().setdefault(conversation_id, 0)
            record = {"task_id": task_id, "command": command, "programs": list(programs),
                      "started_at": started_at, "state": "running", "exit_code": None,
                      "duration": None, "not_saved_bytes": 0}
            _write_private(d / f"{task_id}.json", json.dumps(record).encode())
            # A re-begun task starts its output over rather than appending to a stale log.
            fd = os.open(d / f"{task_id}.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.close(fd)
            self._all_sizes()[conversation_id] = self._scan_conversation(conversation_id)
            self._open[(conversation_id, task_id)] = [0, 0]

    def append(self, conversation_id: str, task_id: str, data: bytes) -> bool:
        """Save output; False once any of it was not saved. Never raises on a full budget."""
        self._check(conversation_id, task_id)
        with self._lock:
            counts = self._open.setdefault((conversation_id, task_id), [0, 0])
            room = max(0, COMMAND_CAP_BYTES - counts[0])
            wanted = min(len(data), room)
            # Only evict for bytes the per-command cap would let through, and
            # never the conversation being written.
            if wanted and self._total() + wanted > self._budget():
                room = min(room, self._room_after_eviction(wanted, conversation_id))
            take = min(len(data), room)
            if take:
                path = self._dir(conversation_id) / f"{task_id}.log"
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                except FileNotFoundError:
                    # begin() was never called or the conversation was evicted:
                    # nothing to attach the output to.
                    take = 0
                else:
                    with os.fdopen(fd, "ab") as f:
                        f.write(data[:take])
                    sizes = self._all_sizes()
                    sizes[conversation_id] = sizes.get(conversation_id, 0) + take
                    counts[0] += take
            counts[1] += len(data) - take
            if take:
                self._touch(conversation_id, force=False)
            if self._total() > self._budget():
                self.enforce(self._running() | {conversation_id})
            return take == len(data)

    def _room_after_eviction(self, wanted: int, writing: str) -> int:
        """Bytes that fit once evictable conversations are dropped (oldest first)."""
        evictable = self._evictable(self._running() | {writing})
        while self._budget() - self._total() < wanted and evictable:
            self._remove(evictable.pop(0)[1])
        return max(0, self._budget() - self._total())

    def not_saved(self, conversation_id: str, task_id: str) -> int:
        """Bytes refused so far for a command that is not finished yet."""
        with self._lock:
            return self._open.get((conversation_id, task_id), [0, 0])[1]

    def finish(self, conversation_id: str, task_id: str, status: dict) -> int:
        """Record the outcome; returns the command's bytes not saved."""
        self._check(conversation_id, task_id)
        with self._lock:
            counts = self._open.pop((conversation_id, task_id), [0, 0])
            # Bytes the store refused plus bytes the caller never handed
            # over (R12): both were not saved.
            not_saved = counts[1] + int(status.get("not_saved_bytes") or 0)
            path = self._dir(conversation_id) / f"{task_id}.json"
            if not path.exists():
                return not_saved
            record = _read_json(path)
            record.update(state=status.get("state", "finished"),
                          exit_code=status.get("exit_code"),
                          duration=status.get("duration"),
                          not_saved_bytes=not_saved)
            _write_private(path, json.dumps(record).encode())
            self._touch(conversation_id)
            return not_saved

    # -- reading ---------------------------------------------------------

    def conversations(self) -> list[dict]:
        with self._lock:
            out = []
            for cid, size in self._all_sizes().items():
                meta = self._meta(cid)
                if not meta:
                    continue
                try:
                    count = sum(1 for n in os.listdir(self._dir(cid))
                                if n.endswith(".json") and n != "meta.json")
                except OSError:
                    count = 0
                out.append({"id": cid, "started_at": meta.get("started_at", 0),
                            "last_active": meta.get("last_active", 0), "commands": count,
                            "bytes": size, "keep": bool(meta.get("keep"))})
            return sorted(out, key=lambda c: c["last_active"], reverse=True)

    def commands(self, conversation_id: str, tail_bytes: int | None = None) -> list[dict]:
        """A conversation's records, each with `output` (the last
        `tail_bytes` of its log; all of it for None) and `earlier_bytes`.

        The records are read under the lock, the logs outside it: a log can
        be megabytes, and the watcher appends under this lock on the event
        loop. A log evicted meanwhile reads as empty.

        A record still `running` that this store did not begin is left over
        from a server that stopped mid-command; it reads `finished`.
        """
        self._check(conversation_id)
        d = self._dir(conversation_id)
        with self._lock:
            try:
                names = sorted(os.listdir(d))
            except OSError:
                return []
            records = []
            for name in names:
                if not name.endswith(".json") or name == "meta.json":
                    continue
                record = _read_json(d / name)
                if not record:
                    continue
                if (record.get("state") == "running"
                        and (conversation_id, name[:-5]) not in self._open):
                    record["state"] = "finished"
                records.append((name[:-5], record))
        out = []
        for stem, record in records:
            try:
                data, earlier = _read_tail(d / f"{stem}.log", tail_bytes)
            except OSError:
                data, earlier = b"", 0
            record["output"] = data.decode(errors="replace")
            record["earlier_bytes"] = earlier
            out.append(record)
        return sorted(out, key=lambda r: r.get("started_at", 0))

    def output(self, conversation_id: str, task_id: str) -> bytes:
        """One command's whole log. FileNotFoundError when there is no such
        command (or its log is gone)."""
        self._check(conversation_id, task_id)
        d = self._dir(conversation_id)
        if not (d / f"{task_id}.json").is_file():
            raise FileNotFoundError(task_id)
        return (d / f"{task_id}.log").read_bytes()

    # -- keep, budget ----------------------------------------------------

    def set_keep(self, conversation_id: str, keep: bool) -> None:
        self._check(conversation_id)
        with self._lock:
            meta = self._meta(conversation_id)
            if not meta:
                return
            meta["keep"] = bool(keep)
            self._write_meta(conversation_id, meta)

    def usage(self, running: set[str] | None = None) -> dict:
        """`running` given means the `running` callback is not called: a
        caller in a thread passes the set it copied on the loop."""
        with self._lock:
            used, budget = self._total(), self._budget()
            full = used >= budget
            if running is None:
                running = self._running()
            # What Keep holds: when this alone fills the budget, unticking
            # Keep is the way out; otherwise it is conversations in use.
            kept = sum(size for cid, size in self._all_sizes().items()
                       if self._meta(cid).get("keep"))
            return {"bytes": used, "budget": budget,
                    "warn": budget > 0 and used >= budget * WARN_FRACTION,
                    "saving": not (full and not self._evictable(running)),
                    "kept_bytes": kept}

    def enforce(self, running: set[str]) -> list[str]:
        """Evict least-recently-active conversations until under budget."""
        with self._lock:
            evicted = []
            evictable = self._evictable(running)
            while self._total() > self._budget() and evictable:
                cid = evictable.pop(0)[1]
                self._remove(cid)
                evicted.append(cid)
            return evicted

    def clear(self, running: set[str]) -> list[str]:
        """Remove every conversation that is neither kept nor running."""
        with self._lock:
            removed = []
            for _, cid in self._evictable(running):
                self._remove(cid)
                removed.append(cid)
            return removed
