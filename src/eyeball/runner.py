"""Starting and stopping the listed repos, each as `eyeball serve --managed <slug>`,
and the repo manager itself.

Two ways, one interface: a systemd user template, or a detached process where
user systemd is missing. Both give the server the variables in `service.env`,
in the machine's config directory: a service does not get the user's PATH.

Terminal sessions live inside a server's process group and must survive a
restart, so stopping signals the eyeball process and never its group.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Protocol

from .atomic import file_lock, temp_beside
from .envfile import KEY_RE
from .repobook import _SLUG
from .supervisor import _HAS_PROC, _stat_signature
from .termlock import config_dir

_QUERY = 10  # seconds a question to systemd may take
_CHANGE = 75  # the same for a start or stop: longer than TimeoutStopSec
_STOP_GRACE = 45.0  # a detached server's TimeoutStopSec
_KILL_GRACE = 5.0
_POLL = 0.05
_PS_TIMEOUT = 5
_PROC = Path("/proc")
_LOG_MAX = 5_000_000
_TAIL_BYTES = 256 * 1024
_MESSAGE_MAX = 500

_LINGER = 'loginctl enable-linger "$USER"'
LINGER_OFF = "loginctl disable-linger"
_TEMPLATE_NAME = "eyeball-repo@.service"
MANAGER_UNIT = "eyeball-manager.service"
MARKER = "# Written by Eyeball, which replaces any change made here."
_UNIT = """\
{marker}
[Unit]
Description={description}
After=network-online.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=%h
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-{env_file}
ExecStart={command}
{extra}TimeoutStopSec=45
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
"""


class RunnerError(Exception):
    """Why a repo could not be started, stopped or asked about, for its owner."""


class CutShort(RunnerError):
    """The command did not get to its end, so what came of it is not known."""


class Runner(Protocol):
    boot_supported: bool

    def start(self, slug: str) -> None: ...

    def stop(self, slug: str) -> None: ...

    def restart(self, slug: str) -> None: ...

    def set_boot(self, slug: str, on: bool, linger: bool = True) -> str | None:
        """Start the repo with the machine, or not; a command the user must
        run for it to work, or None. `linger`: where the system lets anybody
        do that for themselves, also have it start before a login. That goes
        for all services of the user, so the guided setup asks for it."""

    def boot_problem(self) -> tuple[str, list[str] | None] | None:
        """Why what is set to start with the machine would not start before
        anybody logs in, and the command, for an administrator, that changes
        it, or None where nothing can. None when it does. Changes nothing."""

    def state(self, slug: str) -> str:
        """ "active", "starting", "stopping", "failing", "failed" or "inactive".

        "failing": it ended and was started again by itself since somebody
        last started it, so being up, or on its way, says little. Whether it
        settled shows elsewhere, in the registry of running servers. "failed"
        is one that nobody starts again. "stopping" still has its process, and
        perhaps its ports; `stop` waits for the end."""

    def pid(self, slug: str) -> int | None:
        """The process this runner started, while it runs."""

    def log_tail(self, slug: str, lines: int = 20) -> list[str]: ...

    def log_command(self, slug: str) -> str:
        """The command that shows the whole log."""

    def has_service(self, name: str) -> bool:
        """Whether the person has a service of this name, which is not ours."""

    def start_service(self, name: str) -> str | None:
        """Start that service, again if it runs already. What it is set to do
        stays as it is. The command that makes it start with the machine, where
        it is known not to; else None."""

    def stop_by_hand(self) -> list[str]:
        """The commands that stop for good what a version of Eyeball without a
        manager could not run, and would be started again for ever."""


def _check(slug: str) -> None:
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
        raise RunnerError(f"{slug!r} is not the name of a listed repo")


@contextmanager
def _plain_errors() -> Iterator[None]:
    """A failing file or process call, said in one line."""
    try:
        yield
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        where = "" if exc.filename is None else f"{os.fsdecode(exc.filename)}: "
        raise RunnerError(f"{where}{reason}") from exc


def eyeball_command(exe: str | None) -> str:
    """The absolute path of the `eyeball` command, by default the one of the
    installation that is running."""
    if exe is None:
        beside = Path(sys.executable or "python").with_name("eyeball")
        found = beside if os.access(beside, os.X_OK) else shutil.which("eyeball")
        if found is None:
            raise RunnerError("cannot find the eyeball command; is Eyeball installed?")
        exe = os.path.abspath(found)
    if not os.path.isabs(exe):
        raise RunnerError(f"the eyeball command needs a full path, not {exe!r}")
    return exe


def _replace(path: Path, text: str) -> None:
    with temp_beside(path, text) as tmp:
        os.replace(tmp, path)


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


# -- service.env -----------------------------------------------------------

_NEWLINE = "\n\r"
_BLANK = " \t" + _NEWLINE


def _service_env() -> Path:
    return config_dir() / "service.env"


def _value(text: str, at: int) -> tuple[str, int]:
    """The value starting at `at`, and where the next line starts."""
    out: list[str] = []
    kept = 0  # characters up to the last one that is not trailing blank space
    state = "before"  # before | plain | ' | "
    while at < len(text):
        c = text[at]
        after = text[at + 1 : at + 2]
        at += 1
        if state == "'" or state == '"':
            if c == state:
                state = "before"
            elif c == "\\" and state == '"':
                at += 1
                if after in '"\\`$':  # or nothing, at the end of the file
                    out.append(after)
                elif after != "\n":
                    out.append(c + after)
            else:
                out.append(c)
            kept = len(out)
        elif c in _NEWLINE:
            if c + text[at : at + 1] == "\r\n":
                at += 1
            break
        elif c == "\\":
            state = "plain"
            at += 1
            if after and after not in _NEWLINE:
                out.append(after)
            kept = len(out)
        elif state == "before" and c in "'\"":
            state = c
        elif state == "plain" or c not in _BLANK:
            state = "plain"
            out.append(c)
            if c not in _BLANK:
                kept = len(out)
    return "".join(out[:kept]), at


def assignments(text: str) -> list[tuple[str, str, int, int]]:
    """Each assignment as (name, value, start, end).

    Follows systemd's own reader of an EnvironmentFile, where a value can
    span lines and `export` is not known. `envfile` reads what a shell and
    dotenv read, which is not the same.
    """
    found = []
    at = 0
    while at < len(text):
        if text[at] in _BLANK:
            at += 1
            continue
        start = at
        comment = text[at] in "#;"
        at += 1
        while at < len(text) and text[at] not in _NEWLINE and (comment or text[at] != "="):
            at += 1
        if text[at : at + 1] == "=":
            name = text[start:at].rstrip()
            value, at = _value(text, at + 1)
            found.append((name, value, start, at))
    return found


def read_env_text(path: Path) -> str:
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError:
        text = "\0"
    if "\0" in text:  # `from None`: the error would hold the file's contents
        raise RunnerError(f"{path} is not a text file") from None
    return text


@_plain_errors()
def read_service_env() -> dict[str, str]:
    """The variables every managed repo starts with."""
    found = assignments(read_env_text(_service_env()))
    return {name: value for name, value, _, _ in found if KEY_RE.match(name)}


def check_service_path(path_value: str) -> None:
    """RunnerError, without the value, for a PATH `service.env` cannot hold."""
    if "\0" in path_value:
        raise RunnerError("PATH cannot hold a NUL character")
    if "\n" in path_value or "\r" in path_value:
        raise RunnerError("PATH cannot hold a line break")
    try:
        path_value.encode("utf-8")
    except UnicodeEncodeError:
        raise RunnerError("PATH holds a name that is not valid text") from None


@_plain_errors()
def write_service_env(path_value: str) -> Path:
    """Set PATH in `service.env` and keep every other line."""
    with changed_service_env(path_value) as path:
        return path


@contextmanager
def changed_service_env(path_value: str) -> Iterator[Path]:
    """`write_service_env`, undone if the block raises."""
    check_service_path(path_value)
    line = 'PATH="' + re.sub(r'(["\\`$])', r"\\\1", path_value) + '"\n'
    path = _service_env()
    _private_dir(path.parent)
    with file_lock(path):
        existed, text = path.exists(), read_env_text(path)
        before = text
        spans = [(start, end) for name, _, start, end in assignments(text) if name == "PATH"]
        for start, end in reversed(spans):
            text = text[:start] + text[end:]
        # A new line goes first: a file that ends inside a quoted value, or
        # with a backslash, would swallow one added at its end.
        at = spans[0][0] if spans else 0
        _replace(path, text[:at] + line + text[at:])
        try:
            yield path
        except BaseException:
            if existed:
                _replace(path, before)
            else:
                path.unlink(missing_ok=True)
            raise


# -- systemd ---------------------------------------------------------------


def _unit_path(path: str) -> str:
    """`path` as a unit file takes it to the end of a line."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise RunnerError(f"{path!r} is not valid text; systemd cannot use it") from None
    if any(c < " " or c == "\x7f" for c in path):
        raise RunnerError(f"{path!r} holds a line break or another control character")
    return path.replace("%", "%%")


def _env_file_path(path: str) -> str:
    """`path` for an EnvironmentFile line, which systemd reads as a pattern."""
    if any(c in path for c in "*?[\\"):
        # systemd documents no way to escape them, and a file it does not find
        # is skipped in silence: the servers would run without their PATH.
        raise RunnerError(
            f"systemd cannot read {path}: the folder's name holds one of * ? [ \\"
        )
    return _unit_path(path)


def _exec_path(exe: str) -> str:
    """`exe` as the start of an ExecStart line."""
    path = _unit_path(exe)
    quoted = '"' + path.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$") + '"'
    if any(c in path for c in "\"'\\$"):
        # systemd refuses quotes and backslashes in the program's own path,
        # and does not turn `$$` into `$` there. In an argument it does both.
        if "=" in path:
            raise RunnerError(f"{exe!r} holds characters systemd cannot start")
        return f"/usr/bin/env {quoted}"
    return quoted if " " in path else path


def _failure(done: subprocess.CompletedProcess, what: str) -> str:
    message = (done.stderr or "").strip()[:_MESSAGE_MAX]
    return message or f"`{what}` failed with exit code {done.returncode}"


def ask(run, *argv: str, timeout: float = _QUERY) -> str:
    """Run a command and return what it printed; RunnerError if it fails."""
    what = " ".join(argv[:3])
    try:
        done = run(
            list(argv), stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise CutShort(f"`{what}` did not finish in {timeout} seconds") from None
    except OSError as exc:
        raise RunnerError(f"cannot run {argv[0]}: {exc.strerror}") from exc
    if done.returncode != 0:  # below 0 for one that a signal ended
        raise (CutShort if done.returncode < 0 else RunnerError)(_failure(done, what))
    return done.stdout or ""


class _Systemd:
    """The user's systemd, and writing unit files for it."""

    def __init__(self, run=subprocess.run, unit_dir: Path | None = None, exe: str | None = None):
        self._run = run
        self._unit_dir = (
            Path(unit_dir) if unit_dir is not None else config_dir().parent / "systemd" / "user"
        )
        self._exe = exe

    def _ask(self, *argv: str, timeout: float = _QUERY) -> str:
        return ask(self._run, *argv, timeout=timeout)

    def _systemctl(self, *words: str, timeout: float = _CHANGE) -> str:
        return self._ask("systemctl", "--user", *words, timeout=timeout)

    # -- unit files ----------------------------------------------------------

    @contextmanager
    def _unit_files(self) -> Iterator[Path]:
        """Held while unit files change and until systemd has read them: the
        next caller may start the unit at once.

        Yields the marker to write before a change. It stays until systemd has
        reloaded, so that a reload that failed, or never ran, is done by the
        next call."""
        pending = config_dir() / "unit-reload-pending"
        _private_dir(pending.parent)
        with file_lock(pending):
            yield pending
            if pending.exists():
                self._systemctl("daemon-reload")
                pending.unlink(missing_ok=True)

    @staticmethod
    def _unit_text(path: Path) -> str | None:
        try:
            return path.read_bytes().decode("utf-8", "replace")
        except FileNotFoundError:
            return None

    @staticmethod
    def _need_own(path: Path, text: str | None) -> None:
        """RunnerError if somebody else put the unit file, holding `text`, there."""
        if path.is_symlink() or (text is not None and text.split("\n", 1)[0] != MARKER):
            raise RunnerError(f"{path} was not written by Eyeball; move it away first")

    @_plain_errors()
    def _is_theirs(self, name: str) -> bool:
        """Whether somebody else put a unit file of this name there."""
        path = self._unit_dir / name
        try:
            self._need_own(path, self._unit_text(path))
        except RunnerError:
            return True
        return False

    @_plain_errors()
    def _write_unit(self, name: str, description: str, arguments: str, extra: str = "") -> bool:
        """Write a unit that runs `eyeball <arguments>`, if it is missing or
        different; whether it did."""
        path = self._unit_dir / name
        text = _UNIT.format(
            marker=MARKER,
            description=description,
            env_file=_env_file_path(str(_service_env())),
            command=f"{_exec_path(eyeball_command(self._exe))} {arguments}",
            extra=extra,
        )
        with self._unit_files() as pending:
            before = self._unit_text(path)
            changed = before != text
            if changed:
                self._need_own(path, before)
                path.parent.mkdir(parents=True, exist_ok=True)
                _replace(pending, "")
                _replace(path, text)
        return changed

    @_plain_errors()
    def _remove_unit(self, name: str) -> bool:
        """Stop and disable a unit of ours and delete its file; False if there
        is none."""
        path = self._unit_dir / name
        with self._unit_files() as pending:
            text = self._unit_text(path)
            self._need_own(path, text)
            found = text is not None
            if found:
                self._systemctl("disable", "--now", name)
                _replace(pending, "")
                path.unlink()
        return found

    # -- units ---------------------------------------------------------------

    def _main_pid(self, unit: str) -> int | None:
        shown = self._systemctl("show", "-p", "MainPID", unit, timeout=_QUERY)
        value = shown.strip().removeprefix("MainPID=")
        return int(value) if value.isdecimal() and value != "0" else None

    def _forget_failures(self, unit: str) -> None:
        """Clear the "failed" state and the count of restarts `state` reads."""
        try:
            self._systemctl("reset-failed", unit, timeout=_QUERY)
        except RunnerError:
            pass  # nothing had failed; if systemd is unwell, what follows says so

    def _lingers(self) -> bool:
        """Whether the user's services start without a login."""
        try:
            shown = self._ask("loginctl", "show-user", str(os.getuid()), "-p", "Linger")
        except RunnerError:
            return False  # it does not know a user who is not logged in
        return shown.strip() == "Linger=yes"

    def _linger(self) -> bool:
        """Have the user's services start without a login; False if refused."""
        if self._lingers():
            return True
        try:
            # Nobody is at a terminal to answer a password prompt.
            self._ask("loginctl", "--no-ask-password", "enable-linger")
        except RunnerError:
            return False
        return True

    def _boot_command(self, linger: bool) -> str | None:
        """What the user must run for services to start without a login, or
        None. With `linger`, only where doing it for them was refused."""
        return None if (self._linger() if linger else self._lingers()) else _LINGER


class SystemdRunner(_Systemd, Runner):
    """Each repo an instance of the user unit `eyeball-repo@.service`."""

    boot_supported = True

    @staticmethod
    def _unit(slug: str) -> str:
        _check(slug)
        return f"eyeball-repo@{slug}.service"

    def install_template(self) -> bool:
        """Write the unit template if it is missing or different; whether it did."""
        # A terminal session outlives its server's restart.
        return self._write_unit(
            _TEMPLATE_NAME, "Eyeball dashboard for %i", "serve --managed %i",
            extra="KillMode=process\n",
        )

    @property
    def template_path(self) -> Path:
        return self._unit_dir / _TEMPLATE_NAME

    def template_is_theirs(self) -> bool:
        """Whether the units of this name are the person's own, not ours."""
        return self._is_theirs(_TEMPLATE_NAME)

    @_plain_errors()
    def remove_template(self) -> bool:
        """Stop and disable whatever is left of our units and delete their
        template; False if there is none of ours."""
        path = self.template_path
        with self._unit_files() as pending:
            if not path.exists() or self.template_is_theirs():
                return False
            instances = _TEMPLATE_NAME.replace("@", "@*")
            for link in sorted(self._unit_dir.glob(f"*.wants/{instances}")):
                self._systemctl("disable", link.name)
            listed = self._systemctl(
                "list-units", "--all", "--plain", "--no-legend", instances, timeout=_QUERY)
            for unit in [line.split()[0] for line in listed.splitlines() if line.strip()]:
                self._systemctl("stop", unit)
                self._forget_failures(unit)
            _replace(pending, "")
            path.unlink()
        return True

    def stop_by_hand(self) -> list[str]:
        def ours(name: str) -> bool:
            return (self._unit_dir / name).exists() and not self._is_theirs(name)

        commands = []
        if ours(MANAGER_UNIT):
            commands.append(f"systemctl --user disable --now {MANAGER_UNIT}")
        if ours(_TEMPLATE_NAME):  # disabling the template disables each project
            commands += [f"systemctl --user disable {_TEMPLATE_NAME}",
                         f"systemctl --user stop '{_TEMPLATE_NAME.replace('@', '@*')}'"]
        return commands

    def start(self, slug: str) -> None:
        unit = self._unit(slug)
        self.install_template()
        self._forget_failures(unit)
        self._systemctl("start", unit)

    def stop(self, slug: str) -> None:
        self._systemctl("stop", self._unit(slug))

    def restart(self, slug: str) -> None:
        unit = self._unit(slug)
        self.install_template()
        self._forget_failures(unit)
        self._systemctl("restart", unit)

    def set_boot(self, slug: str, on: bool, linger: bool = True) -> str | None:
        unit = self._unit(slug)
        if not on:
            template = self._unit_dir / _TEMPLATE_NAME
            link = self._unit_dir / "default.target.wants" / unit
            if os.path.lexists(template) or os.path.lexists(link):
                self._systemctl("disable", unit)
            return None
        self.install_template()
        self._systemctl("enable", unit)
        return self._boot_command(linger)

    def has_service(self, name: str) -> bool:
        _check(name)
        shown = self._systemctl(
            "show", "-p", "LoadState", f"{name}.service", timeout=_QUERY)
        return shown.strip() == "LoadState=loaded"

    def start_service(self, name: str) -> str | None:
        _check(name)
        unit = f"{name}.service"
        self._forget_failures(unit)
        self._systemctl("restart", unit)
        try:
            shown = self._systemctl("show", "-p", "UnitFileState", unit, timeout=_QUERY)
        except RunnerError:
            return None  # it was started all the same
        off = shown.strip().removeprefix("UnitFileState=") in ("disabled", "linked")
        return f"systemctl --user enable {name}" if off else None

    def boot_problem(self) -> tuple[str, list[str] | None] | None:
        if self._lingers():
            return None
        try:
            account = pwd.getpwuid(os.getuid()).pw_name
        except KeyError:  # loginctl takes the number too
            account = str(os.getuid())
        return "it starts only once somebody logs in", ["loginctl", "enable-linger", account]

    def state(self, slug: str) -> str:
        shown = self._systemctl(
            "show", "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts",
            self._unit(slug), timeout=_QUERY,
        )
        values = dict(line.partition("=")[::2] for line in shown.splitlines())
        active = values.get("ActiveState")
        # Waiting to be started again, it has not been counted yet.
        waiting = values.get("SubState", "").startswith("auto-restart")
        restarted = values.get("NRestarts", "0") != "0"
        if waiting or (restarted and active in ("activating", "active")):
            return "failing"
        if active in ("activating", "reloading"):
            return "starting"
        if active == "deactivating":
            return "stopping"
        return active if active in ("active", "failed") else "inactive"

    def pid(self, slug: str) -> int | None:
        return self._main_pid(self._unit(slug))

    def log_tail(self, slug: str, lines: int = 20) -> list[str]:
        unit = self._unit(slug)
        if lines < 1:
            return []
        shown = self._ask(
            "journalctl", "--user", "-u", unit, "-n", str(lines), "-o", "cat", "--no-pager"
        )
        found = shown.removesuffix("\n").split("\n")
        return [] if found in ([""], ["-- No entries --"]) else found

    def log_command(self, slug: str) -> str:
        return f"journalctl --user -u {self._unit(slug)}"


class SystemdManager(_Systemd):
    """The repo manager as a user unit of its own, started with the machine."""

    def install(self) -> bool:
        """Write the unit file if it is missing or different; whether it did."""
        return self._write_unit(MANAGER_UNIT, "Eyeball manager", "manager")

    def start(self, again: bool, linger: bool = True) -> str | None:
        """Start it, now and at boot, or with `again` restart it; `linger` and
        what it gives are as in `set_boot`."""
        self._forget_failures(MANAGER_UNIT)
        self._systemctl("enable", MANAGER_UNIT)
        self._systemctl("restart" if again else "start", MANAGER_UNIT)
        return self._boot_command(linger)

    def request_restart(self) -> None:
        """Ask for a restart without waiting: the caller is what it ends."""
        self._systemctl("restart", "--no-block", MANAGER_UNIT, timeout=_QUERY)

    def uninstall(self) -> bool:
        """Stop it for good and delete its unit file; False if there is none."""
        return self._remove_unit(MANAGER_UNIT)

    @property
    def unit_path(self) -> Path:
        return self._unit_dir / MANAGER_UNIT

    def is_theirs(self) -> bool:
        """Whether the unit of this name is the person's own, not ours."""
        return self._is_theirs(MANAGER_UNIT)

    def installed(self) -> bool:
        """Whether our unit file is there; RunnerError if somebody else's is."""
        with _plain_errors():
            path = self._unit_dir / MANAGER_UNIT
            text = self._unit_text(path)
            self._need_own(path, text)
            return text is not None

    def pid(self) -> int | None:
        return self._main_pid(MANAGER_UNIT)

    def starts_at_boot(self) -> bool:
        shown = self._systemctl("show", "-p", "UnitFileState", MANAGER_UNIT, timeout=_QUERY)
        return shown.strip() == "UnitFileState=enabled"

    def linger_command(self) -> str | None:
        """What the user must run for it to start before a login, or None."""
        return None if self._lingers() else _LINGER


# -- detached --------------------------------------------------------------


@dataclass(frozen=True)
class _Started:
    """The last process started for a repo. A pid alone is not an identity:
    see `supervisor.Owned`."""

    pid: int
    signature: str
    started_at: str
    exit_code: int | None = None  # None: running, or nobody saw how it ended


# The servers this process is the parent of, so it can collect their exit
# codes; shared, because any DetachedRunner may be the one that is asked.
_children: dict[tuple[int, str], subprocess.Popen] = {}

# What systemd also counts as a clean end.
_CLEAN = {0, -signal.SIGHUP, -signal.SIGINT, -signal.SIGTERM, -signal.SIGPIPE}


def _signature(pid: int) -> str | None:
    """What tells this process from a later one with the same pid; None if
    it is gone or a zombie.

    RunnerError when that cannot be found out. `process_signature` answers
    None then too, which here would forget a server that is still running.
    Without /proc its answer also follows the caller's time zone and language,
    and this one is compared by processes that may not share them.
    """
    if not _HAS_PROC:
        return _signature_via_ps(pid)
    try:
        stat = (_PROC / str(pid) / "stat").read_text(errors="replace")
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError as exc:
        raise _cannot_tell(pid, exc.strerror) from exc
    return _stat_signature(stat)


def _signature_via_ps(pid: int) -> str | None:
    try:
        done = subprocess.run(
            ["ps", "-o", "stat=", "-o", "lstart=", "-p", str(pid)],
            env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
            capture_output=True, encoding="utf-8", errors="replace", timeout=_PS_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise _cannot_tell(pid, "ps did not answer in time") from None
    except OSError as exc:
        raise _cannot_tell(pid, f"ps: {exc.strerror}") from exc
    status, _, started = done.stdout.strip().partition(" ")
    if done.returncode == 0 and started:
        return None if status.startswith("Z") else started.strip()
    if done.returncode == 1 and not done.stdout.strip() and not done.stderr.strip():
        return None  # how ps says there is no such process
    raise _cannot_tell(pid, _failure(done, "ps"))


def _cannot_tell(pid: int, why: str | None) -> RunnerError:
    return RunnerError(f"cannot tell whether process {pid} is running: {why}")


def _exit_code(record: _Started) -> int | None:
    """How it ended, if that is known; collects our own child."""
    if record.exit_code is not None:
        return record.exit_code
    child = _children.get((record.pid, record.signature))
    return None if child is None else child.poll()


def _running(record: _Started) -> bool:
    return _exit_code(record) is None and _signature(record.pid) == record.signature


def _gone_within(record: _Started, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _running(record):
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL)
    return True


class DetachedRunner(Runner):
    """Each repo a process of its own that outlives whoever started it."""

    boot_supported = False
    _check = staticmethod(_check)

    def stop_by_hand(self) -> list[str]:
        return []  # nobody starts them again

    @staticmethod
    def _title(slug: str) -> str:
        """What to call it to its owner."""
        return slug

    @staticmethod
    def _arguments(slug: str) -> list[str]:
        return ["serve", "--managed", slug]

    def __init__(self, exe: str | None = None, log_dir: Path | None = None):
        self._exe = exe
        if log_dir is None:
            state_home = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
            log_dir = Path(state_home) / "eyeball"
        self._log_dir = Path(log_dir)

    # -- the record of what was started --------------------------------------

    def _path(self, slug: str) -> Path:
        self._check(slug)
        return config_dir() / f"detached-{slug}.json"

    @contextmanager
    def _lock(self, slug: str) -> Iterator[None]:
        path = self._path(slug)
        _private_dir(path.parent)
        with file_lock(path):
            yield

    def _read(self, slug: str) -> _Started | None:
        path = self._path(slug)
        try:
            data = json.loads(path.read_bytes())
            pid, signature, code = data["pid"], data["signature"], data.get("exit_code")
            # 0 and -1 mean many processes to kill(), 1 is init.
            if type(pid) is not int or pid <= 1 or not isinstance(signature, str):
                raise ValueError
            if code is not None and type(code) is not int:
                raise ValueError
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RunnerError(f"{path} is damaged; stop that server and delete the file") from None
        return _Started(pid, signature, str(data.get("started_at", "")), code)

    def _write(self, slug: str, record: _Started) -> None:
        _replace(self._path(slug), json.dumps(asdict(record)) + "\n")

    def _forget(self, slug: str, record: _Started) -> None:
        _children.pop((record.pid, record.signature), None)
        self._path(slug).unlink(missing_ok=True)

    # -- Runner --------------------------------------------------------------

    @_plain_errors()
    def start(self, slug: str) -> None:
        self._check(slug)
        exe = eyeball_command(self._exe)
        env = {**os.environ, "PYTHONUNBUFFERED": "1", **read_service_env()}
        with self._lock(slug):
            old = self._read(slug)
            if old is not None:
                if _running(old):
                    return
                self._forget(slug, old)
            with self._open_log(slug) as log:
                child = subprocess.Popen(
                    [exe, *self._arguments(slug)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    cwd=Path.home(), env=env, start_new_session=True,
                )
            try:
                signature = _signature(child.pid)
                if signature is None and child.poll() is None:
                    raise RunnerError("cannot keep track of the new process, so it was stopped")
                now = datetime.now(timezone.utc).isoformat()
                record = _Started(child.pid, signature or "", now, child.returncode)
                self._write(slug, record)
            except BaseException:
                child.kill()  # else it runs with nobody able to stop it
                child.wait()
                raise
            _children[record.pid, record.signature] = child

    @_plain_errors()
    def stop(self, slug: str) -> None:
        if self._read(slug) is None:
            return
        with self._lock(slug):
            record = self._read(slug)
            if record is None:
                return
            for number, grace in ((signal.SIGTERM, _STOP_GRACE), (signal.SIGKILL, _KILL_GRACE)):
                if not _running(record):
                    break
                try:
                    os.kill(record.pid, number)
                except ProcessLookupError:
                    break
                if _gone_within(record, grace):
                    break
            else:
                raise RunnerError(f"{self._title(slug)} did not stop")
            self._forget(slug, record)

    def restart(self, slug: str) -> None:
        self.stop(slug)
        self.start(slug)

    def set_boot(self, slug: str, on: bool, linger: bool = True) -> str | None:
        self._check(slug)
        raise RunnerError("starting with the machine needs systemd, which is not available here")

    def has_service(self, name: str) -> bool:
        return False

    def start_service(self, name: str) -> str | None:
        raise RunnerError(f"starting {name} needs systemd, which is not available here")

    def boot_problem(self) -> tuple[str, list[str] | None] | None:
        return "this needs systemd, which is not available here", None

    @_plain_errors()
    def state(self, slug: str) -> str:
        """Never "failing": nothing starts it again. "failed" only when the exit
        code is known. Only the parent can see
        it, and saves it when asked; a server that ended after its parent did
        is "inactive", with its reason in the log."""
        record = self._read(slug)
        if record is None:
            return "inactive"
        if _running(record):  # without the lock: a stop holds it for a while
            return "active"
        with self._lock(slug):
            record = self._read(slug)
            if record is None:
                return "inactive"
            if _running(record):
                return "active"
            code = _exit_code(record)
            if code is None:
                return "inactive"
            if record.exit_code is None:
                self._write(slug, replace(record, exit_code=code))
                _children.pop((record.pid, record.signature), None)
            return "inactive" if code in _CLEAN else "failed"

    @_plain_errors()
    def pid(self, slug: str) -> int | None:
        record = self._read(slug)
        return record.pid if record is not None and _running(record) else None

    # -- the log -------------------------------------------------------------

    def _log_path(self, slug: str) -> Path:
        self._check(slug)
        return self._log_dir / f"{slug}.log"

    def _open_log(self, slug: str) -> BinaryIO:
        path = self._log_path(slug)
        _private_dir(path.parent)
        if path.exists() and path.stat().st_size > _LOG_MAX:
            os.replace(path, path.with_name(path.name + ".1"))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "ab")

    @_plain_errors()
    def log_tail(self, slug: str, lines: int = 20) -> list[str]:
        path = self._log_path(slug)
        if lines < 1:
            return []
        try:
            with path.open("rb") as log:
                cut = max(0, log.seek(0, os.SEEK_END) - _TAIL_BYTES)
                log.seek(cut)
                data = log.read(_TAIL_BYTES)
        except FileNotFoundError:
            return []
        if cut:  # it starts in the middle of a line
            data = data.partition(b"\n")[2] or data
        if not data:
            return []
        return data.decode("utf-8", "replace").removesuffix("\n").split("\n")[-lines:]

    def log_command(self, slug: str) -> str:
        return shlex.join(["less", str(self._log_path(slug))])


class DetachedManager(DetachedRunner):
    """The repo manager as such a process, under the one name there is."""

    NAME = "_manager"  # no repo's: a slug starts with a letter or digit

    @staticmethod
    def _check(name: str) -> None:
        if name != DetachedManager.NAME:
            raise RunnerError(f"{name!r} is not the repo manager")

    @staticmethod
    def _arguments(name: str) -> list[str]:
        return ["manager"]

    @staticmethod
    def _title(name: str) -> str:
        return "the repo manager"

    def log_path(self) -> Path:
        return self._log_path(self.NAME)

    @property
    def log_dir(self) -> Path:
        """With the logs of the repos too."""
        return self._log_dir


def detect(run=subprocess.run, booted: Path = Path("/run/systemd/system")) -> Runner:
    """systemd where it runs this machine, else detached processes.

    `booted` is the folder that exists only where it does. RunnerError when it
    does but the user's own instance does not answer: to guess "detached"
    would start a second copy of every repo.
    """
    if not booted.exists():
        return DetachedRunner()
    what = "systemctl --user show-environment"
    try:
        done = run(
            what.split(), stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=_QUERY,
        )
    except FileNotFoundError:
        return DetachedRunner()
    except subprocess.TimeoutExpired:
        why = f"`{what}` did not finish in {_QUERY} seconds"
    except OSError as exc:
        why = f"cannot run systemctl: {exc.strerror}"
    else:
        if done.returncode == 0:
            return SystemdRunner(run=run)
        why = _failure(done, what)
    raise RunnerError(
        f"{why}\nRun this from a normal login session, or check that XDG_RUNTIME_DIR is set."
    )
