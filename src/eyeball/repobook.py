"""The repos this machine knows about, and the settings it runs them with.

`manager.json` in the machine's config directory, read and written by every
process that needs it: a library, not a service, like `machine`. A change is
one read-modify-write under a flock, put in place whole, so no reader sees
half a file and no writer loses another's change. Keys this version does not
know are written back as found.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import socket
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import config
from .atomic import file_lock, temp_beside
from .errors import ValidationError
from .termlock import config_dir

MANAGER_PORT = 7307
_FIRST_PORT = 7317
_PORT_STEP = 10
_LAST_PORT = 65000
_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]*")
_SLUG_MAX = 48


@dataclass(frozen=True)
class Network:
    host: str = "127.0.0.1"
    allowed_hosts: tuple[str, ...] = ()
    tls_cert: str | None = None
    tls_key: str | None = None


@dataclass(frozen=True)
class MachineSettings:
    network: Network = Network()
    terminal: bool = False
    voice: bool = False
    last_good: Network | None = None


@dataclass(frozen=True)
class Repo:
    slug: str
    path: str
    at_boot: bool = False
    tester: bool = False
    probe: bool = False
    env: dict[str, str] = field(default_factory=dict, repr=False)  # secrets
    network: Network | None = None  # None: the machine's
    terminal: bool | None = None
    voice: bool | None = None


@dataclass(frozen=True)
class Book:
    settings: MachineSettings
    repos: tuple[Repo, ...]


class Corrupt(Exception):
    """`manager.json` exists but does not hold a list of repos and settings."""


# -- the file's shape ------------------------------------------------------


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(what)


def _object(value: object, what: str) -> dict:
    _need(isinstance(value, dict), f"{what} must be an object")
    return value


def _get(data: dict, key: str, kind: type, default):
    value = data.get(key, default)
    _need(value is default or isinstance(value, kind), f'"{key}" has the wrong type')
    return value


def _network(value: object) -> Network:
    data = _object(value, "a network setting")
    hosts = _get(data, "allowed_hosts", list, [])
    _need(all(isinstance(h, str) for h in hosts), '"allowed_hosts" must hold text')
    return Network(
        _get(data, "host", str, Network.host),
        tuple(hosts),
        _get(data, "tls_cert", str, None),
        _get(data, "tls_key", str, None),
    )


def _optional_network(data: dict, key: str) -> Network | None:
    return None if data.get(key) is None else _network(data[key])


def _settings(value: object) -> MachineSettings:
    data = _object(value, '"settings"')
    return MachineSettings(
        _network(data.get("network", {})),
        _get(data, "terminal", bool, False),
        _get(data, "voice", bool, False),
        _optional_network(data, "last_good"),
    )


def _repo(value: object) -> Repo:
    data = _object(value, "a repo")
    slug, path = data.get("slug"), data.get("path")
    _need(isinstance(slug, str) and bool(_SLUG.fullmatch(slug)), "a repo needs a slug")
    _need(isinstance(path, str) and bool(path), "a repo needs a path")
    env = _get(data, "env", dict, {})
    _need(all(isinstance(v, str) for v in env.values()), '"env" must hold text')
    return Repo(
        slug,
        path,
        _get(data, "at_boot", bool, False),
        _get(data, "tester", bool, False),
        _get(data, "probe", bool, False),
        dict(env),
        _optional_network(data, "network"),
        _get(data, "terminal", bool, None),
        _get(data, "voice", bool, None),
    )


def _parse(data: object) -> Book:
    data = _object(data, "the file")
    entries = _get(data, "repos", list, [])
    repos = tuple(_repo(entry) for entry in entries)
    _need(len({r.slug for r in repos}) == len(repos), "two repos share a slug")
    return Book(_settings(data.get("settings", {})), repos)


def _over(old: object, new: dict) -> dict:
    """`new` written over `old`, so a key only `old` has stays."""
    return {**(old if isinstance(old, dict) else {}), **new}


def _merged(raw: dict, book: Book) -> dict:
    """The file to write: `book`, plus what `raw` holds that we do not know."""

    def network(old: object, value: Network | None) -> dict | None:
        return None if value is None else _over(old, asdict(value))

    old_settings = raw.get("settings", {})
    settings = _over(old_settings, asdict(book.settings))
    for key in ("network", "last_good"):
        settings[key] = network(old_settings.get(key), getattr(book.settings, key))
    old_repos = {entry["slug"]: entry for entry in raw.get("repos", [])}
    repos = []
    for repo in book.repos:
        old = old_repos.get(repo.slug, {})
        entry = _over(old, asdict(repo))
        entry["network"] = network(old.get("network"), repo.network)
        repos.append(entry)
    return {**raw, "settings": settings, "repos": repos}


# -- slugs and ports -------------------------------------------------------


def free_slug(name: str, taken: set[str]) -> str:
    """A name safe as a systemd instance and a path part, not in `taken`."""
    plain = "".join(
        c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)
    )
    base = re.sub(r"(?:[^a-z0-9_]|-)+", "-", plain.lower()).strip("-_") or "repo"
    number = 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        slug = base[: _SLUG_MAX - len(suffix)].rstrip("-_") + suffix
        if slug not in taken:
            return slug
        number += 1


def _bindable(port: int, preview: int) -> bool:
    """Whether nothing listens on either port now, on any address."""
    for number in (port, preview):
        # Both: not every system sees one of the two when it tries the other.
        for host in ("127.0.0.1", "0.0.0.0"):
            with socket.socket() as sock:
                # As a server binds. Without it, the closed connections of a
                # server that has just stopped count as in use for a minute.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((host, number))
                except OSError as exc:
                    if exc.errno == errno.EADDRINUSE:
                        return False
    return True


def _is_set_up(eyeball_dir: Path) -> bool:
    if config.uninstalled_path(eyeball_dir).exists():
        return False  # the history is there, but Claude Code is not told of Eyeball
    return (eyeball_dir / "config.json").is_file() or config.db_path(
        eyeball_dir
    ).is_file()


def configured_ports(path: str) -> tuple[int, int] | None:
    """The pair a set-up repo serves on, or None when there is nothing to read.

    None also for a config.json that is not a JSON object: config.load would
    answer with the defaults, and config.save would then write over it.
    """
    eyeball_dir = Path(path) / config.DIRNAME
    try:
        if not _is_set_up(eyeball_dir):
            return None
        stored = eyeball_dir / "config.json"
        if stored.exists() and not isinstance(json.loads(stored.read_text()), dict):
            return None
    except (OSError, ValueError):
        return None
    values = config.load(eyeball_dir)
    return values["port"], values["preview_port"]


def usable_port(port: object) -> bool:
    return type(port) is int and 0 < port < 65536


# -- the book --------------------------------------------------------------


class RepoBook:
    def __init__(self, dir: Path | None = None, home: Path | None = None):
        self.dir = Path(dir) if dir is not None else config_dir()
        self.path = self.dir / "manager.json"
        self._home = home

    def _load(self) -> tuple[dict, Book]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}, Book(MachineSettings(), ())
        except UnicodeDecodeError as exc:
            raise self._corrupt(exc) from exc
        try:
            raw = json.loads(text)
            return raw, _parse(raw)
        except ValueError as exc:
            raise self._corrupt(exc) from exc

    def _corrupt(self, why: Exception) -> Corrupt:
        return Corrupt(f"{self.path} is not usable ({why}). Fix it or move it away.")

    def read(self) -> Book:
        return self._load()[1]

    def update(self, fn: Callable[[Book], Book]) -> Book:
        """Replace the book with `fn(book)`; nothing is written if `fn` raises."""
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        with file_lock(self.path):
            raw, book = self._load()
            data = _merged(raw, fn(book))
            text = json.dumps(data, indent=2) + "\n"
            try:
                written = _parse(json.loads(text))  # never write what we cannot read
            except ValueError as exc:
                raise self._corrupt(exc) from exc
            with temp_beside(self.path, text) as tmp:
                os.replace(tmp, self.path)
        return written

    def add(self, path: Path) -> tuple[Repo, list[str]]:
        """List the folder at `path`; the new entry and any warnings about it."""
        resolved, warnings = self.check_folder(path)
        added: list[Repo] = []

        def append(book: Book) -> Book:
            if any(r.path == str(resolved) for r in book.repos):
                raise ValidationError(f"{resolved} is already in the list")
            slug = free_slug(resolved.name, {r.slug for r in book.repos})
            added.append(Repo(slug, str(resolved)))
            return replace(book, repos=(*book.repos, added[0]))

        self.update(append)
        return added[0], warnings

    def check_folder(self, path: Path) -> tuple[Path, list[str]]:
        try:
            resolved = Path(path).resolve(strict=True)
            if not resolved.is_dir():
                raise ValidationError(f"{resolved} is not a folder")
            if resolved == Path(resolved.anchor):
                raise ValidationError("the root folder cannot be added")
            if resolved == (self._home or Path.home()).resolve():
                raise ValidationError("your home folder cannot be added")
            if not os.access(resolved, os.W_OK | os.X_OK):
                raise ValidationError(f"you cannot write to {resolved}")
            warnings = []
            if not (resolved / ".git").exists():
                warnings.append(
                    "There is no git repository in this folder. Eyeball works without one.")
            outer = config.find_dir(resolved.parent)
            if outer is not None:
                warnings.append(
                    f"This folder is inside {outer.parent}, which is already "
                    "set up for eyeball."
                )
        except FileNotFoundError:
            raise ValidationError(f"{path} does not exist") from None
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValidationError(f"cannot use {path}: {exc}") from exc
        return resolved, warnings

    def remove(self, slug: str) -> None:
        """Drop the entry; the folder and its `.eyeball/` are left alone."""

        def drop(book: Book) -> Book:
            _find(book, slug)
            return replace(book, repos=tuple(r for r in book.repos if r.slug != slug))

        self.update(drop)

    def assign_ports(self, slug: str) -> tuple[int, int]:
        """The repo's port pair, moved and saved if it is taken: another listed
        repo has it, or something that is not the repo's own server uses it."""
        chosen: list[tuple[int, int]] = []

        # Inside update() for its lock: two repos must not pick the same pair.
        def assign(book: Book) -> Book:
            chosen.append(_assign(book, _find(book, slug)))
            return book

        self.update(assign)
        return chosen[0]

    def fingerprint(self, slug: str | None) -> str:
        """A hash of the settings a restart applies; None for the manager's own."""
        return fingerprint(self.read(), slug)


def effective(book: Book, slug: str) -> Repo:
    """The repo with the machine's settings filled in where it has none."""
    repo, machine = _find(book, slug), book.settings
    return replace(
        repo,
        network=machine.network if repo.network is None else repo.network,
        terminal=machine.terminal if repo.terminal is None else repo.terminal,
        voice=machine.voice if repo.voice is None else repo.voice,
    )


def fingerprint(book: Book, slug: str | None) -> str:
    """`RepoBook.fingerprint`, for a book already read."""
    if slug is None:
        settings: dict = {"network": asdict(book.settings.network)}
    else:
        applied = asdict(effective(book, slug))
        settings = {
            key: applied[key]
            for key in ("network", "terminal", "voice", "tester", "probe", "env")
        }
        if "PATH" not in applied["env"]:
            settings["service_path"] = _service_path()
        if applied["voice"]:
            settings["voice_service"] = _voice_service(_find(book, slug))
    canonical = json.dumps(settings, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _service_path() -> str | None:
    """The PATH every managed server starts with, unless its repo sets one."""
    from .runner import RunnerError, read_service_env  # it imports this module

    try:
        return read_service_env().get("PATH")
    except RunnerError:
        return None


def _voice_service(repo: Repo) -> str | None:
    """What tells one connection to transcribe from another: a server reads it
    as it starts, so it keeps an old token until a restart."""
    try:
        found = config.load_voice(Path(repo.path) / config.DIRNAME)
    except (ValidationError, OSError, ValueError):  # its server starts without voice
        return None
    if found is None:
        return None
    return hashlib.sha256(json.dumps([found.url, found.token]).encode()).hexdigest()


def _find(book: Book, slug: str) -> Repo:
    for repo in book.repos:
        if repo.slug == slug:
            return repo
    raise KeyError(slug)


def _live_ports(repo: Repo) -> tuple[set[int], set[int]]:
    """The dashboard ports of the repo's own running servers, and every port
    of the servers of other repos, listed or not."""
    from . import catalogue, hostservers  # catalogue imports this module

    live = hostservers.live()
    mine = catalogue.find_entries(repo, live)
    others: set[int] = set()
    for entry in live:
        if entry not in mine:
            pair = configured_ports(entry.path) if entry.path else None
            # On another port than its own, it took a spare pair.
            others.update(pair if pair and pair[0] == entry.port else (entry.port, entry.port + 1))
    return {entry.port for entry in mine}, {port for port in others if usable_port(port)}


def _assign(book: Book, repo: Repo) -> tuple[int, int]:
    eyeball_dir = Path(repo.path) / config.DIRNAME
    if not _is_set_up(eyeball_dir):
        raise ValidationError(f"{repo.path} is not set up for eyeball yet")
    current = configured_ports(repo.path)
    if current is None:
        raise ValidationError(f"{eyeball_dir / 'config.json'} cannot be read")
    taken = {MANAGER_PORT}  # a repo on it would stop the manager from starting
    for other in book.repos:
        if other.slug != repo.slug:
            # Hand-edited values come through unchecked, hashable or not.
            taken.update(p for p in configured_ports(other.path) or () if usable_port(p))
    own, others = _live_ports(repo)
    taken |= others
    port, preview = current
    if usable_port(port) and usable_port(preview) and port != preview:
        if not taken & {port, preview} and (port in own or _bindable(port, preview)):
            return port, preview
    for port in range(_FIRST_PORT, _LAST_PORT, _PORT_STEP):
        preview = port + 1
        if not taken & {port, preview} and _bindable(port, preview):
            config.save(eyeball_dir, {"port": port, "preview_port": preview})
            return port, preview
    raise ValidationError("no free pair of ports was found")
