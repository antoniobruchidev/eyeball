"""Host-wide registry of running `eyeball serve` instances.

Each serve writes `<config dir>/servers/<port>.json` so host-side code can
find its sibling servers. The repo manager records itself beside that
folder, not in it: it is not a server a phone pairs with. Entries of dead
processes are ignored on read, also when their pid has come to mean another
process: after a crash or a power cut nobody removes them.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from .termlock import config_dir

_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


@dataclass(frozen=True)
class Entry:
    repo: str
    port: int
    pid: int
    # Absent from files an older eyeball wrote; then the default holds.
    path: str = ""  # the repo's folder
    slug: str = ""  # set only for a repo started with --managed
    version: str = ""
    settings: str = ""  # RepoBook.fingerprint of what it was started with
    remote: bool = False  # other devices can reach it
    secure: bool = False  # it serves https
    scheme: str = ""  # the manager's, to other devices: "http" or "https"
    bind_host: str = ""  # what it was told to listen on; "" from an older eyeball
    name: str = ""  # the allowed name other devices can use, if it has one
    # Tells the process from a later one with its pid; "" where that is unknown.
    signature: str = field(default="", compare=False)


_EXTRAS = tuple(f for f in fields(Entry) if f.name not in ("repo", "port", "pid"))


def servers_dir() -> Path:
    return config_dir() / "servers"


def _manager_path() -> Path:
    return config_dir() / "manager-running.json"


class PortTaken(OSError):
    """Another live process already holds this port's entry."""


def register(repo: str, port: int, pid: int | None = None, **extra: str | bool) -> Path:
    """Record this server under its port; `extra` is any other Entry field.

    Registration runs before uvicorn binds, so a serve aimed at a port a
    live sibling already holds must not take its entry over: it would
    fail to bind, then unregister, and the sibling would vanish from the
    registry. Raises PortTaken (an OSError) instead of writing.
    """
    entry = Entry(repo, port, os.getpid() if pid is None else pid, **extra)
    return _record(servers_dir() / f"{port}.json", entry)


def register_manager(
    port: int, version: str, settings: str, remote: bool, scheme: str = ""
) -> Path:
    """Record this process as the machine's repo manager, or raise PortTaken."""
    entry = Entry(
        "manager", port, os.getpid(), version=version, settings=settings, remote=remote,
        scheme=scheme,
    )
    return _record(_manager_path(), entry)


def _record(path: Path, entry: Entry) -> Path:
    entry = replace(entry, signature=_signature(entry.pid) or "")
    for d in (config_dir(), path.parent):
        d.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    current = _read(path)
    if current is not None and current.pid != entry.pid and _alive(current):
        raise PortTaken(
            f"port {current.port} is already recorded for {current.repo!r} "
            f"(pid {current.pid}), which is still running"
        )
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(asdict(entry), fh)
    os.replace(tmp, path)
    return path


def _read(path: Path) -> Entry | None:
    try:
        data = json.loads(path.read_text())
        extra = {
            f.name: data[f.name]
            for f in _EXTRAS
            if type(data.get(f.name)) is type(f.default)
        }
        return Entry(str(data["repo"]), int(data["port"]), int(data["pid"]), **extra)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def unregister(port: int, pid: int | None = None) -> None:
    _forget(servers_dir() / f"{port}.json", os.getpid() if pid is None else pid)


def unregister_manager() -> None:
    _forget(_manager_path(), os.getpid())


def _forget(path: Path, pid: int) -> None:
    entry = _read(path)
    if entry is not None and entry.pid != pid:
        return
    try:
        path.unlink()
    except OSError:
        pass


def _signature(pid: int) -> str | None:
    """The process's start time and the boot it belongs to, or None when it
    cannot be read, and always without /proc."""
    from . import supervisor  # slow to import, for the hooks that import us

    if not supervisor._HAS_PROC:
        return None
    try:
        boot = _BOOT_ID.read_text().strip()
    except OSError:
        return None
    started = supervisor.process_signature(pid)
    return f"{boot}:{started}" if boot and started else None


def _alive(entry: Entry) -> bool:
    if entry.pid <= 0:
        return False
    try:
        os.kill(entry.pid, 0)
    except PermissionError:
        pass
    except OSError:
        return False
    # In doubt it is alive: a forgotten server would be started a second time.
    now = _signature(entry.pid) if entry.signature else None
    return now is None or now == entry.signature


def live() -> list[Entry]:
    try:
        files = list(servers_dir().glob("*.json"))
    except OSError:
        return []
    entries = [e for e in (_read(p) for p in files) if e is not None and _alive(e)]
    return sorted(entries, key=lambda e: e.port)


def manager() -> Entry | None:
    """The running repo manager, or None."""
    entry = _read(_manager_path())
    return entry if entry is not None and _alive(entry) else None
