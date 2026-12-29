"""The repo manager's API: add, set up, start and stop the listed repos.

The small sibling of `api.create_app`, with the same middlewares and the same
access routes. It has no repo, so it knows no tester or probe token. From
another device, all it does but showing the list needs the terminal password.
"""

from __future__ import annotations

import logging
import os
import secrets
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import (
    access, adoption, catalogue, cli, config, hostservers, machine as machine_mod, network, pairall,
    push as push_mod, remoteauth, repobook, runner as runner_mod, store, termlock,
)
from .access import _action_unlock_required, _from_the_dashboard, _touch_unlock
from .api import (
    _answer_errors, _guard_names, _host_name, _HostGuardMiddleware, _is_loopback_name,
    _mount_static, _NosniffMiddleware, PushTokenBody,
)
from .cli import eyeball_version, is_loopback
from .envfile import KEY_RE
from .errors import Conflict, NotFound, PermissionDenied, ValidationError
from .hostservers import Entry
from .machinegate import MachineGate
from .repobook import Network, Repo, RepoBook
from .runner import Runner, RunnerError, SystemdManager

logger = logging.getLogger("eyeball")

_FOLDERS_MAX = 500
_STOP_GRACE = 45.0  # as long as the runners give a server of theirs
_GONE_GRACE = 5.0  # for a server its runner has stopped to leave the registry
_BUSY_WAIT = 1.0
_ADOPT_WAIT = 60.0  # for the server of a moved repo to answer
_PLANS_AGE = 5.0  # seconds the page may poll without asking systemd again
_PLANNERS = 8
_POLL = 0.1
_PATH_MAX = 4096
_LINK_APP = "1.1.0"  # the first phone app that knows `pairall.computer_link`


class AddBody(BaseModel):
    path: str = Field(max_length=_PATH_MAX)


class ConfirmBody(BaseModel):
    confirm: bool = False


class BootBody(BaseModel):
    on: bool
    linger: bool = True  # see Runner.set_boot


class ReplaceBody(BaseModel):
    """The device secrets a phone was given before this one."""

    secrets: list[Annotated[str, Field(max_length=200)]] = Field(max_length=100, repr=False)


class _Settings(BaseModel):
    """What to change; a field left out stays as it is. Strict, because a
    misspelt or half-understood setting must not be taken for a saved one."""

    model_config = ConfigDict(extra="forbid", strict=True)

    def given(self) -> dict:
        return {name: getattr(self, name) for name in self.model_fields_set}


class NetworkBody(BaseModel):
    """A whole set of address settings: these are replaced together."""

    model_config = ConfigDict(extra="forbid", strict=True)

    host: str
    allowed_hosts: list[str] = []
    tls_cert: str | None = None
    tls_key: str | None = None

    def checked(self) -> Network:
        """The settings to save; ValidationError if a server could not use them."""
        value = Network(
            self.host.strip(),
            tuple(name.strip() for name in self.allowed_hosts),
            (self.tls_cert or "").strip() or None,
            (self.tls_key or "").strip() or None,
        )
        network.check(value)
        return value


# Where None is no choice, it is only the unused default, not a valid value.
class MachineSettingsBody(_Settings):
    network: NetworkBody = None
    terminal: bool = None
    voice: bool = None
    service_path: str = None


class RepoSettingsBody(_Settings):
    tester: bool = None
    probe: bool = None
    terminal: bool | None = None  # None: as the machine
    voice: bool | None = None
    network: NetworkBody | None = None
    env_set: dict[str, str] = Field(default={}, repr=False)
    env_remove: list[str] = []


class SeenNetworkBody(BaseModel):
    """The common address settings as `GET /api/adoption` gave them."""

    model_config = ConfigDict(extra="forbid", strict=True)

    host: str
    allowed_hosts: list[str]
    tls_cert: str | None
    tls_key: str | None


class AdoptBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    units: list[str] = Field(min_length=1)
    accepted_drops: dict[str, list[str]] = {}
    # How many open sessions of each unit the owner agreed to end; None: they
    # were told that nobody knows. One that is not named has none to end.
    sessions: dict[str, int | None] = {}
    use_for_machine: bool = False
    common_network: SeenNetworkBody | None = None  # needed with use_for_machine


class _Unconfirmed(Exception):
    """Stopping would end this many terminal sessions and chats; None: nobody knows."""

    def __init__(self, sessions: int | None, units: dict[str, int | None] | None = None):
        super().__init__(sessions)
        self.sessions = sessions
        self.units = units  # the same for each of the services to move


# -- what a repo's own server says -----------------------------------------


def _ask(port: int, path: str) -> dict | None:
    """What a server answers over loopback, or None for no usable answer."""
    try:
        status, body = pairall.loopback_fetch(port, path=path)
    except Exception:  # refused, timed out, or not speaking http or json
        return None
    return body if status == 200 and isinstance(body, dict) else None


def _identify(repo: Repo, port: int) -> dict | None:
    """The config of the server on `port` if it is this repo's, else None."""
    answer = _ask(port, "/api/config")
    known = config.known_server_id(Path(repo.path) / config.DIRNAME)
    if answer is None or known is None or answer.get("server_id") != known:
        return None
    return answer


def open_sessions(repo: Repo, port: int) -> int | None:
    """How many terminal sessions and chats the repo's server holds; None if unknown."""
    answer = _identify(repo, port)
    if answer is None:
        return None
    if answer.get("terminal") is False:
        return 0
    terminals = _rows(port, "/api/terminal/sessions", "sessions")
    # A server from before the chats does not name their agents.
    chats = _rows(port, "/api/chats", "chats") if "chat_agents" in answer else []
    if terminals is None or chats is None:
        return None
    return sum(not row.get("exited") for row in terminals) + sum(row.get("status") != "ended" for row in chats)


def _rows(port: int, path: str, key: str) -> list[dict] | None:
    rows = (_ask(port, path) or {}).get(key)
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def _total(counts: Iterable[int | None]) -> int | None:
    """The sum, or None if one of them is not known."""
    known = list(counts)
    return None if None in known else sum(known)


def _holds_port(pid: int, port: int) -> bool | None:
    """Whether this process is the one listening there; None where there is
    no /proc to ask."""
    if not Path("/proc").is_dir():
        return None
    try:
        sockets = set()
        for table in ("tcp", "tcp6"):
            path = Path(f"/proc/{pid}/net/{table}")
            for line in path.read_text().splitlines()[1:] if path.exists() else ():
                _, address, _, state, *rest = line.split()
                if state == "0A" and int(address.rpartition(":")[2], 16) == port:  # listening
                    sockets.add(f"socket:[{rest[5]}]")
        return any(_link(fd) in sockets for fd in Path(f"/proc/{pid}/fd").iterdir())
    except (OSError, ValueError, IndexError):
        return False


def _is_or_started(pid: int, main: int) -> bool:
    """Whether `pid` is `main` or was started by it, also through others."""
    while pid > 1 and pid != main:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
            pid = int(stat.rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            return False
    return pid == main


def _link(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None  # closed meanwhile


def _within(seconds: float, done: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + seconds
    while not done():
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL)
    return True


# -- the actions -----------------------------------------------------------


class _Repos:
    """The listed repos and what can be done to them. Every method blocks."""

    def __init__(self, book: RepoBook, runner: Runner, home: Path):
        self.book = book
        self.runner = runner
        self.home = home
        self._locks: dict[str, threading.Lock] = {}

    def _find(self, slug: str) -> Repo:
        return _listed(self.book.read(), slug)

    @contextmanager
    def _changing(self, slug: str) -> Iterator[Repo]:
        """The repo, with every other action on it held off. One that finds
        it busy is refused: stopping can take a minute, and everybody waiting
        would hold a thread the other requests need."""
        self._find(slug)
        with self.locked(slug):
            yield self._find(slug)

    @contextmanager
    def locked(self, slug: str) -> Iterator[None]:
        """`_changing` for a slug that need not be listed yet."""
        lock = self._locks.setdefault(slug, threading.Lock())
        if not lock.acquire(timeout=_BUSY_WAIT):
            raise Conflict(f"{slug} is busy with another action; try again in a moment")
        try:
            yield
        finally:
            lock.release()

    @staticmethod
    def _entries(repo: Repo) -> list[Entry]:
        return catalogue.find_entries(repo, hostservers.live())

    def _elsewhere(self, repo: Repo, entries: list[Entry]) -> list[Entry]:
        """The servers of the repo that are not the runner's to stop, with
        `serve --managed` typed in a terminal among them, but not a record a
        crash left behind, whose pid is another program's by now."""
        pid = self.runner.pid(repo.slug) if entries else None
        return [
            entry for entry in entries
            if entry.pid != pid and (
                entry.slug != repo.slug
                or _holds_port(entry.pid, entry.port) is True
                or _identify(repo, entry.port) is not None
            )
        ]

    @staticmethod
    def _need_folder(repo: Repo, set_up: bool = True) -> None:
        state = catalogue.folder_state(repo)
        if state == "missing":
            raise Conflict(f"the folder {repo.path} is missing")
        if set_up and state == "not_set_up":
            raise Conflict(f"{repo.path} is not set up for eyeball yet")

    # -- adding and setting up ---------------------------------------------

    def resolve(self, typed: str) -> Path:
        """The typed path with `~` expanded; ValidationError unless absolute."""
        try:
            path = Path(typed)
            if path.parts[:1] == ("~",):
                path = self.home.joinpath(*path.parts[1:])
            path = path.expanduser()  # ~someone
        except (RuntimeError, ValueError) as exc:
            raise ValidationError(f"cannot use {typed!r}: {exc}") from None
        if not path.is_absolute():
            raise ValidationError("type the full path of the folder, starting with / or ~")
        return path

    def add(self, typed: str) -> dict:
        repo, warnings = self.book.add(self.resolve(typed))
        moved = None
        if catalogue.is_set_up(repo.path):
            try:
                _, moved = self._assign_ports(repo, repobook.configured_ports(repo.path))
            # It is listed by now; its owner must fix this.
            except ValidationError as exc:
                warnings.append(str(exc))
            except OSError as exc:
                warnings.append(f"The repo's ports could not be saved: {exc.strerror}")
        return {"slug": repo.slug, "warnings": warnings, "ports_changed": moved}

    def _assign_ports(
        self, repo: Repo, before: tuple[int, int] | None
    ) -> tuple[tuple[int, int], dict | None]:
        """The repo's ports, and what to tell its owner if they are not those
        it had `before`: phones and firewall rules name the old ones. None for
        a repo that had none."""
        now = self.book.assign_ports(repo.slug)
        if before is None or before == now:
            return now, None
        # Hand-edited values come through unchecked.
        return now, {"old": list(filter(repobook.usable_port, before)), "new": list(now)}

    def set_up(self, slug: str) -> dict:
        from .install import setup

        with self._changing(slug) as repo:
            self._need_folder(repo, set_up=False)
            before = repobook.configured_ports(repo.path)
            try:
                actions = setup.run_init(Path(repo.path))
                (port, preview_port), moved = self._assign_ports(repo, before)
            except OSError as exc:
                raise Conflict(f"cannot set up {repo.path}: {exc.strerror}") from exc
        return {
            "actions": actions, "port": port, "preview_port": preview_port, "ports_changed": moved,
        }

    def update_hooks(self, slug: str) -> dict:
        """Only the hooks, for a repo set up by an earlier eyeball."""
        from .install import setup

        with self._changing(slug) as repo:
            self._need_folder(repo)
            try:
                return {"actions": setup.run_hooks(Path(repo.path))}
            except setup.Unreadable as exc:
                raise Conflict(f"{setup.SETTINGS} was left as it is: {exc}; fix or move the "
                               "file, then try again") from exc
            except OSError as exc:
                raise Conflict(f"cannot change {setup.SETTINGS}: {exc.strerror}") from exc

    # -- starting and stopping ---------------------------------------------

    def _need_startable(self, repo: Repo, entries: list[Entry]) -> None:
        if self._elsewhere(repo, entries):
            raise Conflict(
                f"{repo.slug} is already running, started outside the repo manager; "
                "stop it first"
            )
        self._need_folder(repo)

    def start(self, slug: str) -> None:
        with self._changing(slug) as repo:
            self._need_startable(repo, self._entries(repo))
            self.runner.start(slug)

    def restart(self, slug: str, confirm: bool) -> None:
        with self._changing(slug) as repo:
            entries = self._entries(repo)
            self._need_startable(repo, entries)
            self._need_confirmation(repo, entries, confirm)
            self.runner.restart(slug)

    def stop(self, slug: str, confirm: bool) -> None:
        with self._changing(slug) as repo:
            self._stop(repo, confirm)

    def _need_confirmation(self, repo: Repo, entries: list[Entry], confirm: bool) -> None:
        """Sessions end with their server, and with them any Claude in one."""
        if confirm:
            return
        ports = [entry.port for entry in entries]
        if not entries and self.runner.state(repo.slug) in ("active", "failing"):
            # It may be serving all the same: serve goes on when it cannot
            # record itself.
            ports = [catalogue.configured_port(repo)]
        sessions = _total(None if p is None else open_sessions(repo, p) for p in ports)
        if sessions != 0:
            raise _Unconfirmed(sessions)

    def _stop(self, repo: Repo, confirm: bool) -> None:
        """Stop every server of the repo; Conflict if one is still there."""
        entries = self._entries(repo)
        self._need_confirmation(repo, entries, confirm)
        for entry in self._elsewhere(repo, entries):
            self._terminate(repo, entry)
        # Asked first: systemd refuses to stop a unit it has never seen.
        if self.runner.state(repo.slug) != "inactive":
            self.runner.stop(repo.slug)
        if not _within(_GONE_GRACE, lambda: not self._entries(repo)):
            raise Conflict(
                f"{repo.slug} is still running after it was asked to stop; "
                "look at its terminal or its log"
            )

    def _terminate(self, repo: Repo, entry: Entry) -> None:
        """SIGTERM a server somebody else started, once it is certain which
        process that is: a recorded pid can be another program's by now."""
        if _identify(repo, entry.port) is None:
            raise Conflict(
                f"{repo.slug} was started outside the repo manager and does not answer; "
                "stop it in its terminal"
            )

        def recorded() -> bool:
            return any((e.pid, e.port) == (entry.pid, entry.port) for e in self._entries(repo))

        if (
            not recorded()
            or entry.pid <= 1
            or entry.pid == os.getpid()
            or _holds_port(entry.pid, entry.port) is False
        ):
            raise Conflict(
                f"cannot tell which process serves {repo.slug}; stop it in its terminal"
            )
        try:
            os.kill(entry.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            raise Conflict(f"{repo.slug} belongs to another user; stop it there") from None
        if not _within(_STOP_GRACE, lambda: not recorded()):
            raise Conflict(
                f"{repo.slug} was asked to stop and is still running; look at its terminal"
            )

    # -- at boot, removing --------------------------------------------------

    def set_boot(self, slug: str, on: bool, linger: bool) -> str | None:
        with self._changing(slug) as repo:
            if not self.runner.boot_supported:
                raise Conflict("starting at boot is not available on this system")
            if on:
                self._need_folder(repo)  # else it would fail at every boot
            command = self.runner.set_boot(slug, on, linger)
            self.book.update(lambda book: replace(book, repos=tuple(
                replace(r, at_boot=on) if r.slug == slug else r for r in book.repos
            )))
        return command

    def remove(self, slug: str, confirm: bool) -> None:
        with self._changing(slug) as repo:
            self._stop(repo, confirm)
            if self.runner.boot_supported:
                self.runner.set_boot(slug, False)
            self.book.remove(slug)

    def save_settings(self, slug: str, body: RepoSettingsBody) -> Repo:
        with self._changing(slug):
            return _save_repo_settings(self.book, slug, body)

    # -- for adoption -------------------------------------------------------

    def healthy(self, slug: str) -> bool:
        """Whether the server the runner started for a repo, and no other,
        serves it on the repo's own ports."""
        repo = self._find(slug)
        pair, pid = repobook.configured_ports(repo.path), self.runner.pid(slug)
        return (
            pair is not None
            and pid is not None
            and any((e.slug, e.pid, e.port) == (slug, pid, pair[0]) for e in hostservers.live())
            # Both: it ends a moment after its start if the second is taken.
            and all(_holds_port(pid, port) is not False for port in pair)
            and _identify(repo, pair[0]) is not None
        )

    @staticmethod
    def serving(repo: Repo, pid: int, ports: tuple[int, int]) -> int | None:
        """The port on which the server of a unit with this process answers
        for the repo, or None; see `adoption.Serving`."""
        found = [(e.pid, e.port) for e in catalogue.find_entries(repo, hostservers.live())]
        for owner, port in found or [(pid, ports[0])]:  # it may not be on record
            pair = ports if port == ports[0] else (port, port + 1)
            if (
                _is_or_started(owner, pid)
                # As in `healthy`: with one port taken it ends in a moment.
                and all(_holds_port(owner, each) is not False for each in pair)
                and _identify(repo, port) is not None
            ):
                return port
        return None

    @staticmethod
    def sessions_of(plan: adoption.Plan) -> int | None:
        """How many terminal sessions and chats end if this unit stops; None if unknown."""
        if not plan.was_active:
            return 0
        if not plan.repo.path:
            return None
        ports = [e.port for e in catalogue.find_entries(plan.repo, hostservers.live())]
        return _total(open_sessions(plan.repo, port) for port in ports or plan.ports[:1])

    # -- the folder browser ------------------------------------------------

    def folders(self, typed: str | None) -> dict:
        """The folders in a folder: names only, and never a file's."""
        path = self.home if typed is None else self.resolve(typed)
        try:
            path = path.resolve(strict=True)
            with os.scandir(path) as found:
                names = [e.name for e in found if not e.name.startswith(".") and _is_folder(e)]
        except (OSError, ValueError, RuntimeError) as exc:
            reason = getattr(exc, "strerror", None) or "not a usable path"
            raise ValidationError(f"cannot open {typed or path}: {reason}") from None
        names.sort(key=lambda name: (name.casefold(), name))
        rows = []
        for name in names[:_FOLDERS_MAX]:
            target = os.path.realpath(path / name)
            rows.append({
                "name": name,
                "path": target,
                "git": os.path.exists(os.path.join(target, ".git")),
                "set_up": catalogue.is_set_up(target),
            })
        parent = None if path.parent == path else str(path.parent)
        return {
            "path": str(path), "parent": parent, "folders": rows,
            "truncated": len(names) > _FOLDERS_MAX,
        }


# -- adoption ----------------------------------------------------------------


def _result(name: str, moved: bool, message: str | None) -> dict:
    """What became of one service; `message` says why it was not moved, or
    what is left to do for one that was. `at` tells it from an earlier one."""
    return {"name": name, "moved": moved, "message": message, "at": time.time()}


def _name(plan: adoption.Plan) -> str:
    return plan.repo.slug or plan.unit


def _agreed(sessions: int | None, unit: str, told: dict[str, int | None]) -> bool:
    """Whether the owner agreed to end that many sessions of this unit."""
    agreed = told.get(unit, 0)
    return agreed is None or (sessions is not None and sessions <= agreed)


class _Adoptions:
    """The services that can be moved to the manager, and moving them: one
    batch at a time, one unit after the other, in the background."""

    def __init__(self, repos: _Repos, run):
        self._repos = repos
        self._run = run
        self._busy = threading.Lock()
        self._release: Callable[[], None] | None = None  # gives back `adoption.claim`
        self._looking = threading.Lock()
        self._seen: tuple | None = None  # what `_look_again` returns, after its time and count
        self._moved = 0  # counts the moves; a list made before the last one is old
        self._running: str | None = None
        self._waiting: list[str] = []  # the rest of the batch
        self._batch: dict[str, str] = {}  # the names of all of it, by unit; empty between two
        self._results: dict[str, dict] = {}  # by unit, until it is moved again
        self._problem: str | None = None
        self._ending = False

    # -- what there is -------------------------------------------------------

    def _look(self) -> list[tuple[adoption.Plan, int | None]]:
        """Each unit's plan and its open sessions, without the units that were
        moved. One that was and runs again, or would at boot, is shown."""
        if not self._repos.runner.boot_supported:
            return []
        book = self._repos.book.read()

        def one(unit: str) -> tuple[adoption.Plan, int | None]:
            plan = adoption.plan(unit, self._run, book)
            return plan, self._repos.sessions_of(plan)

        units = adoption.find_units(self._run)
        with ThreadPoolExecutor(_PLANNERS) as pool:
            return [
                (plan, sessions) for plan, sessions in pool.map(one, units)
                if not plan.listed or plan.was_active or plan.was_enabled
            ]

    def _look_again(self) -> tuple[list[tuple[adoption.Plan, int | None]], str | None, dict]:
        """`_look`, why it has no answer, and `_service`. Says what it said a
        moment ago, or while another request looks; never from before a move."""
        if not self._looking.acquire(blocking=False):
            seen = self._seen
            if seen is not None and seen[1] == self._moved:
                return seen[2:]
            self._looking.acquire()
        try:
            seen, moved = self._seen, self._moved
            if seen is None or seen[1] != moved or time.monotonic() - seen[0] > _PLANS_AGE:
                rows, error = [], None
                try:
                    rows = self._look()
                except RunnerError as exc:
                    error = str(exc)
                # With the count from before: a move may have ended while this looked.
                seen = self._seen = (time.monotonic(), moved, rows, error, self._service())
        finally:
            self._looking.release()
        return seen[2:]

    def _service(self) -> dict:
        """Whether this manager would be there again after a power cut in the
        middle of a move, to put the service back. `command` is for the owner."""
        command = "eyeball manager install"
        if not self._repos.runner.boot_supported:
            why, command = "moving a service needs systemd, which is not available here", None
        else:
            unit = SystemdManager(run=self._run)
            try:
                if unit.installed() and unit.starts_at_boot() and unit.pid() == os.getpid():
                    command = unit.linger_command()
                    return {
                        "ready": True,
                        "message": None if command is None else
                        "After a restart of this machine, the repo manager and your repos wait "
                        "until somebody logs in. To have them start at once, run this:",
                        "command": command,
                    }
                why = (
                    "services can be moved only by a repo manager that starts with the machine: "
                    "if the power fails in the middle, it puts the service back. If you started "
                    "this one in a terminal, stop it there; then run this:"
                )
            except RunnerError as exc:
                why, command = str(exc), None
        return {"ready": False, "message": why, "command": command}

    def _left_over(self) -> str | None:
        """What is wrong with a move that could not be brought to an end."""
        if not os.path.lexists(adoption.record_path()):
            return None
        return self._problem or (
            "the move of a service was not brought to an end; restart the repo manager"
        )

    def view(self) -> dict:
        # Before the list, so that "not busy" never comes with a list from before.
        busy = self._busy.locked()
        now = {
            "busy": busy,
            # Before "running", so that the next one is never in neither.
            "waiting": self._waiting,
            "running": self._running,
            "batch": self._batch,
            "results": self._results,
            "problem": None if busy else self._left_over(),
        }
        rows, error, service = self._look_again()
        common = adoption.common_network([plan for plan, _ in rows])
        # Moved, and there to be moved again: since then somebody put it back.
        offered = {plan.unit for plan, _ in rows if plan.blocked is None}
        now["results"] = {
            unit: result for unit, result in now["results"].items()
            if not (result["moved"] and unit in offered)
        }
        return {
            "units": [{**plan.as_json(), "sessions": sessions} for plan, sessions in rows],
            "units_error": error,
            "common_network": _shown_network(common),
            "manager_service": service,
            **now,
        }

    # -- moving ----------------------------------------------------------------

    def start(self, body: AdoptBody) -> None:
        """Begin a batch; everything that refuses all of it does so here."""
        if not self._busy.acquire(blocking=False):
            raise Conflict("services are being moved already; wait until that is done")
        try:
            self._release = adoption.claim()
            if self._release is None:
                raise Conflict("`eyeball manager install` or `uninstall` is running; try again "
                               "when it is done")
            if self._ending:
                raise Conflict("the repo manager is about to restart; try again after that")
            service = self._service()
            if not service["ready"]:
                raise Conflict("\n".join(filter(None, (service["message"], service["command"]))))
            problem = self._left_over()
            if problem is not None:
                raise Conflict(problem)
            rows = self._look()
            units = list(dict.fromkeys(body.units))
            counts = {
                plan.unit: count for plan, count in rows
                if plan.unit in units and plan.blocked is None
            }
            if not all(_agreed(count, unit, body.sessions) for unit, count in counts.items()):
                raise _Unconfirmed(_total(counts.values()), counts)
            if body.use_for_machine:
                self._use_for_machine(
                    adoption.common_network([plan for plan, _ in rows]), body.common_network)
            names = {plan.unit: _name(plan) for plan, _ in rows}
            self._batch = {unit: names.get(unit, unit) for unit in units}
            self._waiting = units
            self._results = {
                unit: result for unit, result in self._results.items() if unit not in units}
            threading.Thread(
                target=self._move_all, args=(units, body), daemon=True, name="eyeball-adopt",
            ).start()
        except BaseException:
            self._done()
            raise

    def _done(self) -> None:
        if self._release is not None:
            self._release()
            self._release = None
        self._busy.release()

    def end(self) -> None:
        """Before the manager restarts itself: Conflict while a service is
        being moved, and none is moved afterwards."""
        if not self._busy.acquire(blocking=False):
            raise Conflict("a service is being moved; restart the repo manager when that is done")
        self._ending = True
        self._busy.release()

    def _use_for_machine(self, common: Network | None, seen: SeenNetworkBody | None) -> None:
        if common is None or seen is None or _shown_network(common) != {
            **seen.model_dump(), "allowed_hosts": tuple(seen.allowed_hosts)
        }:
            raise Conflict("the services' address settings have changed meanwhile; look again")
        network.check(common)
        self._repos.book.update(lambda old: replace(
            old, settings=replace(old.settings, network=common),
            repos=tuple(replace(r, network=None) if r.network == common else r
                        for r in old.repos),
        ))

    def _move_all(self, units: list[str], body: AdoptBody) -> None:
        earlier, names = self._results, self._batch
        results: dict[str, dict] = {}
        try:
            for at, unit in enumerate(units, start=1):
                self._running = unit
                self._waiting = units[at:]
                notes: list[str] = []
                why = self._move(unit, body, notes.append)
                results[unit] = _result(
                    names[unit], why is None, why or "\n".join(notes) or None)
                self._moved += 1
                self._results = {**earlier, **results}
                if os.path.lexists(adoption.record_path()):
                    self._problem = results[unit]["message"]
                    for other in units[len(results):]:
                        results[other] = _result(
                            names[other], False,
                            f"not moved, because {names[unit]} could not be put back")
                    break
            if body.use_for_machine and not any(one["moved"] for one in results.values()):
                for one in results.values():
                    one["message"] += (
                        "\nThe machine's address settings were changed as you asked, and stay so.")
            self._results = {**earlier, **results}
        finally:
            self._running, self._waiting, self._batch = None, [], {}
            self._done()

    def _move(
        self, unit: str, body: AdoptBody, tell: Callable[[str], None]
    ) -> str | None:
        """Move one unit by a plan made now; None, or why it was not moved."""
        repos = self._repos
        try:
            plan = adoption.plan(unit, self._run, repos.book.read())
            if plan.blocked is not None:
                return plan.blocked
            sessions = repos.sessions_of(plan)
            if not _agreed(sessions, unit, body.sessions):
                why = (
                    "whether terminal sessions or chats are open there cannot be told any more"
                    if sessions is None else "a terminal session or chat was opened there meanwhile")
                return f"{why}; adopt it again to go on"
            with repos.locked(plan.repo.slug):
                return adoption.adopt(
                    plan, set(body.accepted_drops.get(unit, ())), book=repos.book,
                    runner=repos.runner, run=self._run, healthy=repos.healthy,
                    serving=repos.serving, timeout=_ADOPT_WAIT, tell=tell,
                )
        except Exception as exc:
            return adoption.in_words(exc)

    # -- after a crash ---------------------------------------------------------

    def recover(self) -> None:
        """Have a move that was cut short undone, in the background. Call it
        before the manager answers: the repo is locked when this returns."""
        try:
            move = adoption.unfinished()
        except adoption.Damaged as exc:
            self._problem = str(exc)
            logger.warning("%s", exc)
            return
        if move is None:
            return
        self._busy.acquire()
        locked = threading.Event()

        def undo() -> None:
            repos = self._repos
            notes: list[str] = []
            self._running, self._batch = move.unit, {move.unit: move.slug}
            try:
                with repos.locked(move.slug):
                    locked.set()
                    self._problem = adoption.recover(
                        repos.book, repos.runner, self._run, healthy=repos.healthy,
                        serving=repos.serving, tell=notes.append)
                if self._problem is not None:
                    logger.warning("%s", self._problem)
                elif not any(repo.slug == move.slug for repo in repos.book.read().repos):
                    self._results = {move.unit: _result(
                        move.slug, False, "The move was cut short and has been undone. "
                        "The old service is as before.")}
                else:
                    self._results = {
                        move.unit: _result(move.slug, True, "\n".join(notes) or None)}
            except Exception as exc:
                self._problem = adoption.in_words(exc)
                logger.warning("a move could not be undone: %s", self._problem)
            finally:
                self._moved += 1
                self._running, self._batch = None, {}
                self._busy.release()
                locked.set()

        threading.Thread(target=undo, daemon=True, name="eyeball-adopt").start()
        locked.wait()


# -- the settings ------------------------------------------------------------

# Where the machine's own files are follows from them: a repo with another
# value would not be seen by the manager, nor see the machine's sign-in.
_NOT_FOR_REPOS = ("HOME", "XDG_CONFIG_HOME")


def _shown_network(value: Network | None) -> dict | None:
    return None if value is None else asdict(value)


def _voice_service() -> str:
    """Whether the transcribe service is set up for this user. No more than
    that: what the file says, and what is wrong with it, can hold its token."""
    try:
        return "not_set_up" if config.load_voice_user() is None else "ready"
    except (ValidationError, OSError, ValueError):
        return "invalid"


def _open_by_themselves(repos: Iterable[Repo]) -> list[str]:
    """The names of the repos with an address of their own that other devices
    reach: what the machine's settings do not close."""
    return [
        catalogue.name_of(repo) for repo in repos
        if repo.network is not None and not is_loopback(repo.network.host)
    ]


def _machine_settings(book: repobook.Book) -> dict:
    settings = book.settings
    path = problem = None
    try:
        path = runner_mod.read_service_env().get("PATH")
    except RunnerError as exc:
        problem = str(exc)  # the other settings can still be changed
    return {
        "network": _shown_network(settings.network),
        "tailscale": cli.tailscale_address(),  # now; None while it is not connected
        "open_by_themselves": _open_by_themselves(book.repos),
        "terminal": settings.terminal,
        "voice": settings.voice,
        "service_path": path,
        "service_path_problem": problem,  # why it is not known; None is also "none saved"
        "voice_service": _voice_service(),
        # Without it, other devices can look but not act. The file is asked, as
        # a manager for this computer only has no lock.
        "terminal_password": termlock.TerminalLock.default("").password.is_set(),
    }


def _save_machine_settings(book: RepoBook, body: MachineSettingsBody) -> repobook.Book:
    changes = body.given()
    if "network" in changes:
        changes["network"] = body.network.checked()
    path = changes.pop("service_path", None)
    if path is not None:
        if not path.strip():
            raise ValidationError("PATH cannot be empty: no program would be found")
        try:
            runner_mod.check_service_path(path)
        except RunnerError as exc:
            raise ValidationError(str(exc)) from None

    def save() -> repobook.Book:
        return book.update(
            lambda old: replace(old, settings=replace(old.settings, **changes)))

    try:
        if path is None:
            return save()
        with runner_mod.changed_service_env(path):  # both files, or neither
            return save()
    except OSError as exc:
        raise Conflict(f"the settings could not be saved: {exc.strerror}") from exc


def _repo_settings(repo: Repo) -> dict:
    """Never a variable's value: they are secrets."""
    return {
        "tester": repo.tester,
        "probe": repo.probe,
        "terminal": repo.terminal,
        "voice": repo.voice,
        "network": _shown_network(repo.network),
        "env_names": sorted(repo.env),
    }


def _check_variables(values: dict[str, str]) -> None:
    """ValidationError naming a variable no server could start with. A line
    break is fine: `serve --managed` sets them itself, no unit file does."""
    for name, value in values.items():
        if not KEY_RE.match(name):
            raise ValidationError(
                f"{name!r} is not a variable name: use letters, digits and _, "
                "not starting with a digit"
            )
        if name in _NOT_FOR_REPOS:
            raise ValidationError(
                f"{name} cannot be set for a repo: it would hide the repo from the repo manager"
            )
        if "\0" in value:
            raise ValidationError(f"the value of {name} holds a NUL character")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValidationError(f"the value of {name} is not valid text") from None


def _save_repo_settings(book: RepoBook, slug: str, body: RepoSettingsBody) -> Repo:
    changes = body.given()
    if body.network is not None:
        changes["network"] = body.network.checked()
    added, removed = changes.pop("env_set", {}), changes.pop("env_remove", [])
    _check_variables(added)

    def change(repo: Repo) -> Repo:
        kept = {k: v for k, v in repo.env.items() if k not in removed}
        return replace(repo, env={**kept, **added}, **changes)

    def save(old: repobook.Book) -> repobook.Book:
        _listed(old, slug)
        return replace(
            old, repos=tuple(change(r) if r.slug == slug else r for r in old.repos))

    return _listed(book.update(save), slug)


def _listed(book: repobook.Book, slug: str) -> Repo:
    for repo in book.repos:
        if repo.slug == slug:
            return repo
    raise NotFound(f"no repo {slug!r} in the list")


def _is_folder(entry: os.DirEntry) -> bool:
    try:
        # A name or target that is not valid text cannot be sent, nor sent back.
        os.path.realpath(entry.path).encode("utf-8")
        entry.name.encode("utf-8")
        return entry.is_dir()
    except (OSError, UnicodeEncodeError):
        return False


# -- the app ---------------------------------------------------------------


def create_manager_app(
    machine: machine_mod.Machine,
    book: RepoBook,
    runner: Runner,
    *,
    keyring: remoteauth.Keyring | None,
    gate: MachineGate | None,
    lock: termlock.TerminalLock | None,
    bind_host: str,
    allowed_hosts: list[str],
    on_restart: Callable[[], None],
    address: Callable[[], str | None],
    network_error: str | None = None,
    home: Path | None = None,
    run=subprocess.run,
) -> FastAPI:
    """The manager's app. `keyring`, `gate` and `lock` are all None for one
    that only this machine reaches, and all needed otherwise. `on_restart`
    restarts the manager itself; `address` says where other devices open it,
    None where that is not known; `network_error` says why it does not listen
    where its settings say; `run` is how systemd is asked about the services
    that can be moved here."""
    access_parts = (keyring, gate, lock)
    open_to_others = not _is_loopback_name(_host_name(bind_host))
    if any(p is None for p in access_parts) and (
        open_to_others or any(p is not None for p in access_parts)
    ):
        raise ValueError("a manager other devices reach needs a keyring, a gate and a lock")

    # Another one after every start: how the page tells a restarted manager
    # from the old one on its way out.
    instance = secrets.token_hex(8)
    repos = _Repos(book, runner, home if home is not None else Path.home())

    def alert(kind: str) -> None:
        """Buzz the computer's and the repos' phones, from a thread: this is
        called while a request, or the event loop, waits."""

        def run() -> None:
            try:
                folders = [Path(repo.path) for repo in book.read().repos]
                owners = machine.allowed_owners()
            except (repobook.Corrupt, store.DatabaseError, OSError) as exc:
                logger.warning("could not send a %s push: %s", kind, exc)
                return
            push_mod.notify_machine(machine, folders, kind, owners)

        threading.Thread(target=run, daemon=True, name="eyeball-push").start()

    app = FastAPI(title="Eyeball repo manager")
    adoptions = app.state.adoptions = _Adoptions(repos, run)
    # The order create_app has, for the reasons given there: every refusal
    # still leaves through the hardening stamp.
    app.add_middleware(
        _HostGuardMiddleware, allowed=_guard_names(bind_host, allowed_hosts)
    )
    if keyring is not None:
        app.add_middleware(remoteauth.RemoteAuthMiddleware, keyring=keyring, devices=gate)
    app.add_middleware(_NosniffMiddleware)

    if gate is not None:
        gate.set_on_waiting(lambda _device: alert("device"))
    access.install_access_routes(
        app, keyring=keyring, devices=gate, lock=lock, on_lockout=lambda: alert("lockout"),
    )

    _answer_errors(app, invalid=422)

    @app.exception_handler(RequestValidationError)
    async def _malformed(_: Request, exc: RequestValidationError):
        # Not FastAPI's own answer: it repeats the input, and that may be a
        # password or the value of a repo's variable.
        said = [
            f"{'.'.join(str(part) for part in error['loc'][1:]) or 'the request'}: {error['msg']}"
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": "; ".join(said)})

    @app.exception_handler(repobook.Corrupt)
    async def _corrupt(_: Request, exc: repobook.Corrupt):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(RunnerError)
    async def _runner_failed(_: Request, exc: RunnerError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    @app.exception_handler(_Unconfirmed)
    async def _unconfirmed(_: Request, exc: _Unconfirmed):
        return JSONResponse(status_code=409, content={
            "detail": "open terminal sessions and chats would end; confirm to go on",
            "sessions": exc.sessions,
            **({} if exc.units is None else {"units": exc.units}),
        })

    def acting(request: Request, unlock: str | None = Depends(_action_unlock_required)):
        _touch_unlock(request, unlock)

    # On every route but the list. Every route here is sync, so its file,
    # process and network work runs in the threadpool.
    gated = [Depends(_from_the_dashboard), Depends(acting)]

    @app.get("/api/repos", dependencies=[Depends(_from_the_dashboard)])
    def list_repos(request: Request):
        listed = book.read()
        own = hostservers.manager()
        return {
            "machine": {
                "id": machine.id,  # what a buzz of the manager's names
                "instance": instance,
                "name": socket.gethostname(),
                "boot_supported": runner.boot_supported,
                "terminal_lock": access.lock_state(request),
                "network_error": network_error,
                "network_host": bind_host,  # as it runs, whatever is saved by now
                "tailscale": cli.tailscale_address(),
                # Whether other devices reach this manager: else it has no
                # devices to list, and /api/devices is a 404.
                "remote": gate is not None,
                "restart_needed": own is not None
                and own.settings != repobook.fingerprint(listed, None),
            },
            "repos": catalogue.view(listed, runner, hostservers.live(), eyeball_version()),
        }

    @app.get("/api/folders", dependencies=gated)
    def list_folders(path: str | None = None):
        return repos.folders(path)

    @app.post("/api/repos", status_code=201, dependencies=gated)
    def add_repo(body: AddBody):
        return repos.add(body.path)

    @app.post("/api/repos/{slug}/setup", dependencies=gated)
    def set_up_repo(slug: str):
        return repos.set_up(slug)

    @app.post("/api/repos/{slug}/hooks", dependencies=gated)
    def update_hooks(slug: str):
        return repos.update_hooks(slug)

    @app.post("/api/repos/{slug}/start", status_code=202, dependencies=gated)
    def start_repo(slug: str):
        repos.start(slug)
        return {"ok": True}

    @app.post("/api/repos/{slug}/stop", status_code=202, dependencies=gated)
    def stop_repo(slug: str, body: ConfirmBody = ConfirmBody()):
        repos.stop(slug, body.confirm)
        return {"ok": True}

    @app.post("/api/repos/{slug}/restart", status_code=202, dependencies=gated)
    def restart_repo(slug: str, body: ConfirmBody = ConfirmBody()):
        repos.restart(slug, body.confirm)
        return {"ok": True}

    @app.put("/api/repos/{slug}/boot", dependencies=gated)
    def set_boot(slug: str, body: BootBody):
        return {"command": repos.set_boot(slug, body.on, body.linger)}

    @app.delete("/api/repos/{slug}", status_code=204, dependencies=gated)
    def remove_repo(slug: str, confirm: bool = False):
        repos.remove(slug, confirm)
        return Response(status_code=204)

    @app.get("/api/settings", dependencies=gated)
    def get_settings():
        return _machine_settings(book.read())

    @app.put("/api/settings", dependencies=gated)
    def put_settings(body: MachineSettingsBody):
        return _machine_settings(_save_machine_settings(book, body))

    @app.get("/api/repos/{slug}/settings", dependencies=gated)
    def get_repo_settings(slug: str):
        return _repo_settings(_listed(book.read(), slug))

    @app.put("/api/repos/{slug}/settings", dependencies=gated)
    def put_repo_settings(slug: str, body: RepoSettingsBody):
        return _repo_settings(repos.save_settings(slug, body))

    @app.get("/api/adoption", dependencies=gated)
    def get_adoption():
        return adoptions.view()

    @app.post("/api/adoption", status_code=202, dependencies=gated)
    def adopt(body: AdoptBody):
        adoptions.start(body)
        return {"ok": True}

    @app.post("/api/restart", status_code=202, dependencies=gated)
    def restart_manager(after: BackgroundTasks):
        adoptions.end()
        after.add_task(on_restart)  # once this answer is out
        return {"ok": True}

    @app.get("/api/phone-link/all", dependencies=gated)
    def get_phone_link_all(request: Request, host: str | None = None):
        # Unlike a repo's server, also for an unlocked owner elsewhere: the
        # same power as Allow, which that caller has too.
        access._owner_only(request, "the phone link")
        return access.pair_all(host)

    def for_others(request: Request) -> tuple[str, str]:
        """This manager's address for another device, and the owner token to
        give it. A 409 says why there is none."""
        where = address() if keyring is not None else None
        if where is None:
            if keyring is None:
                why = ("the repo manager answers only on this computer; turn on "
                       '"Reach from other devices" in Settings, then restart it')
            elif bind_host == cli.TAILSCALE:
                why = ("Tailscale is not connected on this computer, so no other device can "
                       "open the repo manager; connect it, then try again")
            else:
                why = ("the repo manager does not know an address of this machine that other "
                       "devices can open; add its name to the allowed host names in Settings, "
                       "then restart it")
            raise HTTPException(409, why, headers=access.NO_STORE)
        # As with a repo's phone link: an old token is not traded for the new.
        token = keyring.owner_token_for(request.scope)
        if token is None:
            raise PermissionDenied("the owner token was just rotated; sign in again")
        return where, token

    @app.get("/api/phone-link", dependencies=gated)
    def get_phone_link(request: Request):
        """What pairs a phone with this computer: every repo, also those yet
        to come. Unlike the route of this name on a repo's server, it leads
        the phone to the manager."""
        access._owner_only(request, "the phone link")
        where, token = for_others(request)
        url = urlsplit(where)
        link = pairall.computer_link(
            url.hostname, url.port, url.scheme == "https", token, gate.mint_pairing())
        return JSONResponse(
            {"link": link, "host": url.hostname, "app": _LINK_APP}, headers=access.NO_STORE)

    @app.post("/api/devices/replace", dependencies=[Depends(_from_the_dashboard)])
    def replace_devices(body: ReplaceBody, request: Request):
        """For a phone that was paired repo by repo and now scanned the code
        of the whole computer. Its old secrets prove which records are its
        own, so this needs no terminal password."""
        access._owner_only(request, "the device list")
        caller = remoteauth.device_of(request.scope)
        if caller is None:
            raise PermissionDenied("only a device that was let in can replace its old records")
        try:
            replaced = gate.replace(
                caller["id"],
                [secret.encode() for secret in body.secrets],
                push_mod.repo_claims([Path(repo.path) for repo in book.read().repos]),
            )
        except KeyError:  # forgotten or denied since it was let through
            raise PermissionDenied("this device is no longer let in") from None
        return {"replaced": replaced}

    @app.post("/api/push/tokens", dependencies=[Depends(_from_the_dashboard)])
    def add_push_token(body: PushTokenBody, request: Request):
        """Buzz the calling phone for the whole computer: what this manager
        has to say, and every repo, also those yet to come."""
        access._owner_only(request, "phone notifications")
        caller = remoteauth.device_of(request.scope)
        if caller is None:
            raise PermissionDenied("only a device that was let in can get phone notifications")
        try:
            machine.add_push_token(body.token, caller["id"])
        except KeyError:  # forgotten or denied since it was let through
            raise PermissionDenied("this device is no longer let in") from None
        return Response(status_code=204)

    @app.delete("/api/push/tokens", dependencies=[Depends(_from_the_dashboard)])
    def remove_push_token(body: PushTokenBody, request: Request):
        access._owner_only(request, "phone notifications")
        machine.remove_push_token(body.token)
        return Response(status_code=204)

    @app.get("/api/login-link", dependencies=gated)
    def get_login_link(request: Request):
        """What opens this manager on another computer: its address with the
        owner token in it, as `eyeball manager` prints it in a terminal."""
        access._owner_only(request, "the login link")
        where, token = for_others(request)
        return JSONResponse({"url": f"{where}/login?token={token}"}, headers=access.NO_STORE)

    _mount_static(app, page="manager.html")
    return app
