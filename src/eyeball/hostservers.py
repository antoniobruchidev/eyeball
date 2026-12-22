"""Host-wide registry of running `eyeball serve` instances.

Each serve writes `<config dir>/servers/<port>.json` so host-side code can
find its sibling servers. The repo manager records itself beside that
folder, not in it: it is not a server a phone pairs with. Entries of dead
processes are ignored on read.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .termlock import config_dir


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


def register_manager(port: int, version: str, settings: str, remote: bool) -> Path:
    """Record this process as the machine's repo manager, or raise PortTaken."""
    entry = Entry(
        "manager", port, os.getpid(), version=version, settings=settings, remote=remote
    )
    return _record(_manager_path(), entry)


def _record(path: Path, entry: Entry) -> Path:
    for d in (config_dir(), path.parent):
        d.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
    current = _read(path)
    if current is not None and current.pid != entry.pid and _alive(current.pid):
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


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def live() -> list[Entry]:
    try:
        files = list(servers_dir().glob("*.json"))
    except OSError:
        return []
    entries = [e for e in (_read(p) for p in files) if e is not None and _alive(e.pid)]
    return sorted(entries, key=lambda e: e.port)


def manager() -> Entry | None:
    """The running repo manager, or None."""
    entry = _read(_manager_path())
    return entry if entry is not None and _alive(entry.pid) else None
