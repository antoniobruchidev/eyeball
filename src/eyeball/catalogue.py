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

from . import cli, config, repobook, store
from .api import _is_loopback_name, _is_wildcard_name, name_for_others
from .cli import is_loopback
from .errors import ValidationError
from .hostservers import Entry
from .install.setup import has_every_hook
from .repobook import Book, Network, Repo
from .runner import Runner, RunnerError

_WORKERS = 8
_LOGIN_TOKEN = re.compile(r"(token=)[^\s&\"'<>]+")
_HIDDEN = "[hidden]"
_SHORTEST_SECRET = 4  # hiding every "1" would leave no log to read
_SHORTEST_LINE = 8  # of a value with several lines, such as a key


def view(book: Book, runner: Runner, entries: list[Entry], version: str) -> list[dict]:
    """One row per listed repo, in the list's order. `entries` are the live
    servers and `version` is the manager's own."""
    if not book.repos:
        return []
    # Side by side: each row may wait for systemd and a disk.
    with ThreadPoolExecutor(min(_WORKERS, len(book.repos))) as pool:
        return list(pool.map(lambda r: _row(book, r, runner, entries, version), book.repos))


def find_entries(repo: Repo, entries: list[Entry]) -> list[Entry]:
    """The repo's live servers: first those started for the list (their
    `slug` is the repo's), then any other serving the same folder."""
    port = configured_port(repo)
    # A server records the folder it is in with links followed.
    folder = os.path.realpath(repo.path)

    def serves(entry: Entry) -> bool:
        if entry.path:  # a slug can have been another folder's before
            return os.path.realpath(entry.path) == folder
        # An older eyeball recorded only the port and the folder's name.
        return entry.slug == repo.slug or (
            entry.repo == Path(repo.path).name and entry.port == port
        )

    found = [entry for entry in entries if serves(entry)]
    return sorted(found, key=lambda entry: entry.slug != repo.slug)


def configured_port(repo: Repo) -> int | None:
    return _ports(repo.path)[0]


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
    entry = next(iter(find_entries(repo, entries)), None)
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
        remote = not is_loopback(network.host)
        secure = remote and _has_certificate(eyeball_dir, network)
    to_check, failed = _counts(eyeball_dir, live=entry is not None)
    host = _other_host(book, repo, entry, secure) if remote else None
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
        "host": host,
        "to_check": to_check,
        "failed": failed,
        "at_boot": repo.at_boot,
        "outdated": entry is not None and (not entry.version or entry.version != version),
        "restart_needed": state == "running"
        and entry.settings != repobook.fingerprint(book, repo.slug),
        "custom_address": repo.network is not None,
        "hooks": "ok" if has_every_hook(repo.path) else "old",
        "log": without_secrets(log, repo),
    }


def _other_host(book: Book, repo: Repo, entry: Entry | None, secure: bool) -> str | None:
    """The name or address other devices use for this repo, bare; None where
    it is the one they reached the manager at. A live server's record goes
    before the saved settings, which it may not have been started with."""
    if entry is not None and entry.bind_host:
        bind, name = entry.bind_host, entry.name
    else:
        bind, name = _listens(repobook.effective(book, repo.slug).network)
    machine = book.settings.network
    # An https repo beside a plain http manager needs the certificate's name:
    # the manager may have been reached by an address.
    if (bind, name) == _listens(machine) and (not secure or machine.tls_cert):
        return None
    if name:
        return name
    if bind == cli.TAILSCALE:
        return cli.tailscale_address()
    # On every address, whatever reached the manager reaches the repo too. A
    # loopback one, which `serve` takes by hand, means nothing to others.
    if cli._is_wildcard(bind) or _is_wildcard_name(bind) or _is_loopback_name(bind):
        return None
    return bind


def _listens(network: Network) -> tuple[str, str]:
    """`network` as a server records it: see `hostservers.Entry`."""
    return network.host, name_for_others(network.allowed_hosts)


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


def without_secrets(log: list[str], repo: Repo) -> list[str]:
    """`log` without sign-in tokens (serve prints its login links as it
    starts) and without the values of the repo's variables."""
    values = set()
    for value in repo.env.values():
        # The log has it without its own trailing line break, or line by line.
        values.update(v for v in (value, value.strip()) if len(v) >= _SHORTEST_SECRET)
        parts = (part.strip() for part in value.strip().splitlines())
        values.update(part for part in parts if len(part) >= _SHORTEST_LINE)
    longest_first = sorted(values, key=len, reverse=True)
    lines = []
    for line in log:
        line = _LOGIN_TOKEN.sub(rf"\1{_HIDDEN}", line)
        for value in longest_first:
            line = line.replace(value, _HIDDEN)
        lines.append(line)
    return lines


def _counts(eyeball_dir: Path, live: bool) -> tuple[int | None, int | None]:
    """How many tasks wait for a person and how many failed."""
    try:
        found = store.peek(config.db_path(eyeball_dir), store.counts, live)
    except (OSError, ValueError, store.DatabaseError):
        return None, None
    return found[store.PENDING] + found[store.SCREENED], found[store.FAILED]


def _ports(path: str) -> tuple[int | None, int | None]:
    found = repobook.configured_ports(path) or (None, None)
    # Hand-edited values come through unchecked.
    return tuple(p if repobook.usable_port(p) else None for p in found)


def name_of(repo: Repo) -> str:
    return _name(Path(repo.path) / config.DIRNAME)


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
