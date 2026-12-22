"""What the repo manager shows about each listed repo.

Everything here only looks: at the list, the registry of running servers, the
runner, and the repo's own files, which are opened read-only. No server is
asked anything, so one that hangs cannot hold up the list.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, repobook, store
from .cli import _is_loopback
from .errors import ValidationError
from .hostservers import Entry
from .repobook import Book, Network, Repo
from .runner import Runner, RunnerError

_WORKERS = 8
_LOGIN_TOKEN = re.compile(r"(token=)[^\s&\"'<>]+")
_HIDDEN = "[hidden]"
_SHORTEST_SECRET = 4  # hiding every "1" would leave no log to read


def view(book: Book, runner: Runner, entries: list[Entry], version: str) -> list[dict]:
    """One row per listed repo, in the list's order. `entries` are the live
    servers and `version` is the manager's own."""
    if not book.repos:
        return []
    # Side by side: each row may wait for systemd and a disk.
    with ThreadPoolExecutor(min(_WORKERS, len(book.repos))) as pool:
        return list(pool.map(lambda r: _row(book, r, runner, entries, version), book.repos))


def find_entry(repo: Repo, entries: list[Entry]) -> Entry | None:
    """The repo's live server: the one started for the list if there is one
    (its `slug` is the repo's), else any other serving the same folder."""
    for entry in entries:
        if entry.slug == repo.slug:
            return entry
    for entry in entries:
        if entry.path == repo.path:
            return entry
    # An older eyeball recorded only the port and the folder's name.
    ports = _ports(repo.path)
    for entry in entries:
        if not entry.path and entry.repo == Path(repo.path).name and entry.port == ports[0]:
            return entry
    return None


def folder_state(repo: Repo) -> str | None:
    """"missing", "not_set_up", or None for a folder that can be served."""
    if not os.path.isdir(repo.path):
        return "missing"
    return None if is_set_up(repo.path) else "not_set_up"


def is_set_up(folder: str) -> bool:
    try:
        return repobook._is_set_up(Path(folder) / config.DIRNAME)
    except OSError:
        return False


def _row(book: Book, repo: Repo, runner: Runner, entries: list[Entry], version: str) -> dict:
    eyeball_dir = Path(repo.path) / config.DIRNAME
    entry = find_entry(repo, entries)
    log: list[str] = []
    if entry is not None:
        state = "running" if entry.slug == repo.slug else "running_elsewhere"
    else:
        state = folder_state(repo)
        if state is None:
            state, log = _runner_state(repo, runner)
    port, preview_port = _ports(repo.path)
    if entry is not None:
        # Moved to another port, it does not record where the previews went.
        preview_port = preview_port if entry.port == port else None
        port = entry.port
        remote, secure = entry.remote, entry.secure
    else:
        network = repobook.effective(book, repo.slug).network
        remote = not _is_loopback(network.host)
        secure = remote and _has_certificate(eyeball_dir, network)
    to_check, failed = _counts(eyeball_dir)
    return {
        "slug": repo.slug,
        "server_id": config.known_server_id(eyeball_dir),
        "name": _name(eyeball_dir),
        "path": _printable(repo.path),
        "state": state,
        "port": port,
        "preview_port": preview_port,
        "secure": secure,
        "remote": remote,
        "to_check": to_check,
        "failed": failed,
        "at_boot": repo.at_boot,
        "outdated": entry is not None and (not entry.version or entry.version != version),
        "restart_needed": state == "running"
        and entry.settings != repobook.fingerprint(book, repo.slug),
        "custom_address": repo.network is not None,
        "log": _without_secrets(log, repo),
    }


def _runner_state(repo: Repo, runner: Runner) -> tuple[str, list[str]]:
    """The state of a repo with no live server on record, and its log if it
    failed. A runner that cannot tell reads as failed, never as stopped."""
    try:
        state = runner.state(repo.slug)
        if state in ("active", "starting"):
            return "starting", []
        if state in ("failing", "failed"):
            return "failed", runner.log_tail(repo.slug)
    except RunnerError as exc:
        return "failed", str(exc).splitlines()
    return "stopped", []


def _without_secrets(log: list[str], repo: Repo) -> list[str]:
    """`log` without sign-in tokens (serve prints its login links as it
    starts) and without the values of the repo's variables."""
    values = sorted((v for v in repo.env.values() if len(v) >= _SHORTEST_SECRET),
                    key=len, reverse=True)
    lines = []
    for line in log:
        line = _LOGIN_TOKEN.sub(rf"\1{_HIDDEN}", line)
        for value in values:
            line = line.replace(value, _HIDDEN)
        lines.append(line)
    return lines


def _counts(eyeball_dir: Path) -> tuple[int | None, int | None]:
    """How many tasks wait for a person and how many failed."""
    try:
        conn = store.connect_readonly(config.db_path(eyeball_dir))
        try:
            found = store.counts(conn)
        finally:
            conn.close()
    except (OSError, ValueError, store.DatabaseError):
        return None, None
    return found[store.PENDING] + found[store.SCREENED], found[store.FAILED]


def _ports(path: str) -> tuple[int | None, int | None]:
    found = repobook._configured_ports(path) or (None, None)
    # Hand-edited values come through unchecked.
    return tuple(p if repobook._usable(p) else None for p in found)


def _name(eyeball_dir: Path) -> str:
    try:
        return _printable(config.project_name(eyeball_dir))
    except (OSError, ValueError):
        return _printable(eyeball_dir.parent.name)


def _has_certificate(eyeball_dir: Path, network: Network) -> bool:
    if network.tls_cert:
        return True
    try:
        return bool(config.load_server(eyeball_dir)["tls_cert"])
    except (OSError, ValueError, ValidationError):
        return False


def _printable(text: str) -> str:
    """A file name that is not valid text would break the whole answer."""
    return text.encode("utf-8", "replace").decode("utf-8")
