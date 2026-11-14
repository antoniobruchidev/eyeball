"""Host-wide registry of running `eyeball serve` instances.

Each serve writes `<config dir>/servers/<port>.json` so host-side code can
find its sibling servers. Entries of dead processes are ignored on read.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .termlock import config_dir


@dataclass(frozen=True)
class Entry:
    repo: str
    port: int
    pid: int


def servers_dir() -> Path:
    return config_dir() / "servers"


class PortTaken(OSError):
    """Another live process already holds this port's entry."""


def register(repo: str, port: int, pid: int | None = None) -> Path:
    """Record this server under its port.

    Registration runs before uvicorn binds, so a serve aimed at a port a
    live sibling already holds must not take its entry over: it would
    fail to bind, then unregister, and the sibling would vanish from the
    registry. Raises PortTaken (an OSError) instead of writing.
    """
    pid = os.getpid() if pid is None else pid
    d = servers_dir()
    d.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    path = d / f"{port}.json"
    current = _read(path)
    if current is not None and current.pid != pid and _alive(current.pid):
        raise PortTaken(
            f"port {port} is already recorded for {current.repo!r} "
            f"(pid {current.pid}), which is still running"
        )
    tmp = d / f".{port}.json.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"repo": repo, "port": port, "pid": pid}, fh)
    os.replace(tmp, path)
    return path


def _read(path: Path) -> Entry | None:
    try:
        data = json.loads(path.read_text())
        return Entry(str(data["repo"]), int(data["port"]), int(data["pid"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def unregister(port: int, pid: int | None = None) -> None:
    pid = os.getpid() if pid is None else pid
    path = servers_dir() / f"{port}.json"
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
