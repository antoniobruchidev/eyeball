"""Reading the user units that already run `eyeball serve`, working out how the
repo manager would run the same repo, and moving it there.

Up to `adopt` nothing here changes anything: systemd is asked over its bus,
with calls that only read, and the answer is a `Plan` for the owner to look
at. What a listed repo cannot have exactly as the unit has it is in the plan's
words, or is the reason why the unit cannot be adopted.

A move writes down first what it is about to change, in `adoption.json`. The
file goes when the repo runs under the manager or its old service is back, so
one that is there means a move to undo, by `recover` in the next manager.

Values of variables stay in `Plan.repo.env`: no message, repr or JSON made here
holds one. An argument on a command line can hold a secret too, so those are
never quoted either.
"""

from __future__ import annotations

import argparse
import fcntl
import getpass
import json
import os
import re
import shlex
import socket
import stat
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import catalogue, cli, config, network
from .atomic import file_lock, replace_text, sync_folder, temp_beside
from .envfile import KEY_RE
from .errors import ValidationError
from .repobook import (
    MANAGER_PORT, Book, Corrupt, Network, Repo, RepoBook, configured_ports, free_slug,
    usable_port,
)
from .runner import (
    MANAGER_UNIT, MARKER, Runner, RunnerError, ask, assignments, eyeball_command,
    read_env_text, read_service_env,
)
from .termlock import config_dir
from .userunits import Bus, expand, file_text, is_service, pairs, reader, settings_in

_FIND_TIME = 60.0  # seconds to look at every unit; it takes about one
_CHANGE_TIME = 120.0  # for an old unit to stop, or to run what comes before its start
_BACK_TIME = 60.0  # for an old service that was started again to answer
_POLL = 0.25
_LOG_LINES = 5
_BATCH_LOCK = "adoption.batch.lock"
_OWN_NAME = re.compile(r"eyeball-repo@.*\.service|" + re.escape(MANAGER_UNIT))

# The serve flags, by argparse's name for them. A flag in none of these blocks.
_PLACED = frozenset({
    "host", "allowed_host", "tls_cert", "tls_key", "port", "preview_port",
    "terminal", "voice", "tester", "probe",
})
_HARMLESS = frozenset({"help", "no_window"})

_EXEC_LINES = {
    "ExecCondition": "before the start, to decide whether to start",
    "ExecStartPre": "before the start",
    "ExecStartPost": "after the start",
    "ExecReload": "on a reload",
    "ExecStop": "to stop it",
    "ExecStopPost": "after it stopped",
}
_UP = ("active", "activating", "reloading")
_ENABLED = ("enabled", "enabled-runtime")
_UNIT_KEYS = (
    "Id", "LoadState", "FragmentPath", "UnitFileState", "ActiveState", "DropInPaths",
    "NeedDaemonReload", "WantedBy", "RequiredBy", "TriggeredBy",
)
_SERVICE_KEYS = (
    "ExecStart", "ExecStartEx", "WorkingDirectory", "Environment", "EnvironmentFiles",
    "PassEnvironment", "UnsetEnvironment", "Type", "User", "Restart", "RestartUSec",
    "KillMode", *_EXEC_LINES,
)

# Settings in a unit file that need no word: read over the bus, or without effect.
_READ = frozenset({
    "Description", "Documentation", "ExecStart", *_EXEC_LINES, "WorkingDirectory",
    "Environment", "EnvironmentFile", "PassEnvironment", "UnsetEnvironment", "Type", "User",
    "Restart", "RestartSec", "KillMode",
    "TimeoutStartSec",  # a simple service has started at once
})
_SAME = {  # what the manager's unit says, or systemd without being told
    "StartLimitIntervalSec": {"0", "0s"}, "TimeoutStopSec": {"45", "45s"},
    "StandardOutput": {"journal"}, "StandardError": {"journal", "inherit"},
}
_OTHER_NAMES = {"StartLimitInterval": "StartLimitIntervalSec", "TimeoutSec": "TimeoutStopSec"}
_OFF = frozenset({"no", "false", "off", "0"})
_OFF_BY_DEFAULT = re.compile(
    r"(Private|Protect)\w+|Restrict(Realtime|SUIDSGID|Namespaces)|NoNewPrivileges|DynamicUser"
    r"|RemainAfterExit|SendSIGHUP|LockPersonality|MemoryDenyWriteExecute"
)
_DEPENDENCIES = frozenset({
    "After", "Before", "Wants", "Requires", "Requisite", "BindsTo", "PartOf", "Upholds",
    "Conflicts", "OnFailure", "OnSuccess",
})
_USUAL_TARGETS = frozenset({
    "network-online.target", "network.target", "basic.target", "default.target",
})
_CHANGES_MEANING = {
    "Group": "it runs with another group",
    "DynamicUser": "it runs as another user",
    "RootDirectory": "it sees other folders than you do",
    "RootImage": "it sees other folders than you do",
    "BindPaths": "it sees other folders than you do",
    "BindReadOnlyPaths": "it sees other folders than you do",
    "TemporaryFileSystem": "it sees other folders than you do",
    "ExecSearchPath": "it looks for programs in folders of its own",
}
# Settings whose value is a number or a word, never a secret.
_SHOWN_VALUE = re.compile(
    r"(Limit|Memory|CPU|Tasks|IO(?!.*Path)|OOM|Protect|Private|Restrict|IPAddress|StartLimit"
    r"|Timeout|Runtime(Max|Randomized)|Watchdog|SendSIG).*"
    r"|Nice|UMask|Slice|KillSignal|NoNewPrivileges|RemainAfterExit|SuccessExitStatus|Also"
)

# Of these a later line adds to the earlier ones; of others the last one counts.
_ADDS_UP = re.compile(
    r"Also|IPAddress\w+|SuccessExitStatus|CPUAffinity|IO(Device|Read|Write)\w+"
    r"|Restrict(AddressFamilies|NetworkInterfaces|FileSystems|Namespaces)"
)

# What systemd gives a service only when it starts it, over anything it has.
_AT_START = re.compile(
    r"\$\{?((?:CREDENTIALS|RUNTIME|STATE|CACHE|LOGS|CONFIGURATION)_DIRECTORY|INVOCATION_ID"
    r"|JOURNAL_STREAM|MAINPID|SYSTEMD_EXEC_PID|PIDFILE|NOTIFY_SOCKET|WATCHDOG_(?:PID|USEC)"
    r"|LISTEN_(?:PID|FDS|FDNAMES|PIDFDID)|MEMORY_PRESSURE_(?:WATCH|WRITE)|TRIGGER_[A-Z_]+"
    r"|REMOTE_(?:ADDR|PORT))(?![A-Za-z0-9_])"
)
_TAILSCALE = re.compile(r"\btailscale\s+(?:-\S+\s+)*([a-z]+)")
_LOOP = re.compile(r"\b(for|while|until)\b")

_NOT_CARRIED = frozenset({"PYTHONUNBUFFERED", "EYEBALL_EXTRA", "HOME", "XDG_CONFIG_HOME"})
# Variables with which `uv run` takes a folder or an environment from elsewhere.
_UV_ELSEWHERE = frozenset({"UV_ENV_FILE", "UV_PROJECT", "UV_WORKING_DIR", "UV_WORKING_DIRECTORY"})
_PYTHON = re.compile(r"python(3(\.\d+)?)?")
# A command line that runs `eyeball serve` in a way that is not understood.
_MENTION = re.compile(r"(?:^|[\s/'\";&(])eyeball(?:\.cli)?['\"]?\s.*\bserve\b", re.DOTALL)


@dataclass(frozen=True)
class Plan:
    """How a unit would be run by the manager. Show `as_json()`, never
    `asdict()`: that holds the values of variables."""

    unit: str
    fragment: str  # unit file path, shown
    repo: Repo  # what will be recorded; network is None when equal to the machine's
    ports: tuple[int, int]
    env_names: tuple[str, ...]
    drops: tuple[str, ...]  # lines the owner must tick to drop
    blocked: str | None  # why it cannot be adopted; the rest may be incomplete then
    was_enabled: bool
    was_active: bool
    notes: tuple[str, ...] = ()  # facts to read, nothing to tick
    listed: bool = False  # blocked because the manager has this repo already
    fixed_ports: bool = True  # else it takes a spare pair when these are busy

    def as_json(self) -> dict:
        repo = asdict(self.repo)
        del repo["env"]
        return {
            "unit": self.unit,
            "fragment": self.fragment,
            "repo": repo,
            "ports": list(self.ports),
            "env_names": list(self.env_names),
            "drops": list(self.drops),
            "notes": list(self.notes),
            "blocked": self.blocked,
            "was_enabled": self.was_enabled,
            "was_active": self.was_active,
        }


class _Blocked(Exception):
    """Why a unit cannot be adopted, in words for its owner."""


class _Listed(_Blocked):
    """Its repo is in the manager's list, as this one."""

    def __init__(self, repo: Repo):
        super().__init__(f"{repo.path} is already in the repo manager's list")
        self.repo = repo


# -- finding ---------------------------------------------------------------


def find_units(run) -> list[str]:
    """The user services that run `eyeball serve`, without the manager's own.

    Also one that cannot be read but seems to be about eyeball: `plan` says
    what is wrong with it. RunnerError if systemd does not answer at all.
    """
    bus = reader(run)
    loaded, base = bus.units(), bus.environment()
    files = {os.path.basename(path): path for path in bus.unit_files()}
    names = {*loaded, *filter(is_service, files), *_enabled_instances(files.values())}
    deadline = time.monotonic() + _FIND_TIME
    found, seen = set(), set()
    for name in sorted(names):
        if time.monotonic() > deadline:
            raise RunnerError("systemd takes too long to answer about its services")
        try:
            path = loaded.get(name) or bus.load(name)
            if path not in seen:
                seen.add(path)
                if _runs_serve(bus, path, base, _mentions(name, files)):
                    unit = bus.get(path, "Unit", "Id", "FragmentPath")
                    if not _is_own(unit["Id"], unit["FragmentPath"]):
                        found.add(unit["Id"])
        except (RunnerError, LookupError, TypeError, ValueError, AttributeError):
            if _mentions(name, files) and not _is_own(name, _file_of(name, files)):
                found.add(name)
    return sorted(found)


def _enabled_instances(paths: Iterable[str]) -> set[str]:
    """Instances of templates that are enabled for something systemd has not
    looked at yet; it lists only their template."""
    folders = {Path(path).parent for path in paths}
    folders.add(config_dir().parent / "systemd" / "user")  # where `enable` writes
    links: set[str] = set()
    for folder in folders:
        for kind in ("wants", "requires"):
            links.update(path.name for path in folder.glob(f"*.{kind}/*@*.service"))
    return {name for name in links if is_service(name)}


def _file_of(name: str, files: dict[str, str]) -> str:
    template = re.sub(r"@.*(?=\.service$)", "@", name)
    return files.get(name) or files.get(template, "")


def _mentions(name: str, files: dict[str, str]) -> bool:
    if "eyeball" in name:
        return True
    try:
        return b"eyeball" in Path(_file_of(name, files)).read_bytes()
    except OSError:
        return False


def _runs_serve(bus: Bus, path: str, base: dict[str, str], mentioned: bool) -> bool:
    commands = bus.get(path, "Service", "ExecStart")["ExecStart"]
    if not commands and mentioned:  # what systemd understood of a faulty file
        return bus.get(path, "Unit", "LoadState")["LoadState"] in ("bad-setting", "error")
    if not any("eyeball" in w or "$" in w for c in commands for w in (c[0], *c[1])):
        return False
    service = bus.get(path, "Service", "Environment", "EnvironmentFiles", "UnsetEnvironment")
    own, _ = _environment(service, strict=False)
    env = _without({**base, **own}, service["UnsetEnvironment"])
    for program, argv, *_ in commands:
        arguments = expand(argv[1:], env)
        if _start(program, arguments) or _MENTION.search(" ".join([program, *arguments])):
            return True
    return False


def _is_own(name: str, fragment: str) -> bool:
    """Whether the manager wrote this unit. One that somebody else gave such a
    name is shown; one whose file is gone counts as ours."""
    if not _OWN_NAME.fullmatch(name):
        return False
    try:
        return file_text(fragment).split("\n", 1)[0] == MARKER
    except OSError:
        return True


# -- the command line ------------------------------------------------------


@dataclass(frozen=True)
class _Start:
    arguments: list[str]  # after `serve`
    env: dict[str, str] = field(default_factory=dict, repr=False)  # given by `env`
    through: str = ""  # the program that starts eyeball, if another does


def _start(program: str, arguments: list[str]) -> _Start | None:
    """How a command runs `eyeball serve`; None if it does not, or if that
    cannot be told for sure."""
    name, through, env = os.path.basename(program), "", {}
    if name == "env":
        through, rest = name, list(arguments)
        while rest and KEY_RE.match(rest[0].partition("=")[0]) and "=" in rest[0]:
            env.update(pairs([rest.pop(0)]))
        if not rest:
            return None
        name, arguments = os.path.basename(rest[0]), rest[1:]
    if name == "uv" and arguments[:1] == ["run"] and len(arguments) > 1:
        # An option of uv's own could change the folder or the environment.
        through, name, arguments = "uv run", os.path.basename(arguments[1]), arguments[2:]
    if _PYTHON.fullmatch(name):
        arguments = arguments[1:] if arguments[:1] == ["-u"] else arguments
        if arguments[:2] in (["-m", "eyeball.cli"], ["-m", "eyeball"]):
            through, name, arguments = through or "python", "eyeball", arguments[2:]
    if name == "eyeball" and arguments[:1] == ["serve"]:
        return _Start(arguments[1:], env, through)
    return None


def _has_uv_options(words: list[str]) -> bool:
    """Whether a command gives `uv` or `uv run` an option."""
    for at, word in enumerate(words):
        if os.path.basename(word) == "uv":
            rest = words[at + 1 :]
            return any(w.startswith("-") for w in (rest[1:2] if rest[:1] == ["run"] else rest[:1]))
    return False


def _check_start_variables(unit: str, service: dict, own: dict[str, str]) -> None:
    """_Blocked if the command or a variable needs what systemd sets at the
    start of this unit: the manager's service gets other values or none."""
    words = [
        word.replace("$$", "")  # that is a dollar sign, not a variable
        for _, argv, prefixes, *_ in service["ExecStart"]
        if "no-env-expand" not in prefixes
        for word in argv[1:]
    ]
    names = {name for text in (*words, *own.values()) for name in _AT_START.findall(text)}
    names -= own.keys()
    # systemd itself writes the folder in the place of a %d.
    every = [word for command in service["ExecStart"] for word in command[1]]
    if any(f"/credentials/{unit}" in text for text in (*every, *own.values())):
        names.add("CREDENTIALS_DIRECTORY")
    if names:
        raise _Blocked(f"it uses {', '.join(sorted(names))}, which systemd sets for this unit only")


def _waits_for_tailscale(command: list) -> bool:
    """Whether this looks like a wait for the machine's address, and nothing
    else is asked of tailscale."""
    text = " ".join([command[0], *command[1][1:]])
    asked = set(_TAILSCALE.findall(text))
    return asked == {"wait"} or (
        bool(asked) and asked <= {"ip", "status", "wait"} and bool(_LOOP.search(text))
    )


def _flags(arguments: list[str]) -> tuple[argparse.Namespace, set[str]]:
    """The serve settings these arguments give, and the names of those typed.
    _Blocked for anything a listed repo has no place for."""
    parser = cli.build_parser()
    serve = cli.serve_parser(parser)

    def refuse(message: str) -> None:
        # Of argparse's message only the flag: the rest quotes the value.
        flag = re.match(r"argument (--[a-z-]+)", message)
        what = f"{flag[1]} has a value" if flag else "it has flags"
        raise _Blocked(f"{what} that `eyeball serve` does not accept")

    def leave(*_) -> None:
        raise _Blocked("it only asks for the help of `eyeball serve`")

    defaults = {action.dest: action.default for action in serve._actions}
    for action in serve._actions:
        action.default = argparse.SUPPRESS  # so only what was typed is set
    for each in (parser, serve):
        each.error, each.exit, each.print_help = refuse, leave, lambda *_: None
    given, unknown = parser.parse_known_args(["serve", *arguments])
    if unknown:
        names = [m[0] for m in (re.match(r"--[a-z][a-z-]*(?==|$)", u) for u in unknown) if m]
        what = f"flags that are not known: {', '.join(names)}" if names else "unknown arguments"
        raise _Blocked(f"it starts `eyeball serve` with {what}")
    typed = {action.dest for action in serve._actions if action.dest in vars(given)}
    if "managed" in typed:
        raise _Blocked("it already takes its settings from the repo manager (--managed)")
    for action in serve._actions:
        if action.dest in typed - _PLACED - _HARMLESS:
            raise _Blocked(f"the repo manager has no setting for {action.option_strings[0]}")
    return argparse.Namespace(**{**defaults, **vars(given)}), typed


def _check_combination(args: argparse.Namespace) -> None:
    """_Blocked for flags `cmd_serve` refuses together: the manager would leave
    them out and start, which is not what the unit does."""
    for name in ("tester", "probe"):
        if getattr(args, name) and cli.is_loopback(args.host):
            raise _Blocked(f"`eyeball serve` refuses --{name} without a --host for other devices")
    if args.voice and not args.terminal:
        raise _Blocked("`eyeball serve` refuses --voice without --terminal")


# -- the environment -------------------------------------------------------


def _environment(service: dict, strict: bool = True) -> tuple[dict[str, str], list[str]]:
    """The variables a unit sets, and notes. Its files win over its own lines
    and a later file over an earlier one. Unless `strict`, what cannot be read
    is left out instead of _Blocked."""
    own, notes = pairs(service["Environment"]), []
    for path, optional in service["EnvironmentFiles"]:
        try:
            values, note = _read_environment_file(path, optional)
        except _Blocked:
            if strict:
                raise
            continue
        own.update(values)
        notes.extend(note)
    return own, notes


def _read_environment_file(path: str, optional: bool) -> tuple[dict[str, str], list[str]]:
    if any(c in path for c in "*?[\\"):
        raise _Blocked(f"it takes its environment files from a pattern, {path}")
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise _Blocked(f"its environment file {path} is not a plain file")
        text = read_env_text(Path(path))
    except FileNotFoundError:
        if optional:
            return {}, []
        raise _Blocked(f"its environment file {path} does not exist") from None
    except OSError as exc:
        if optional:  # systemd passes over it too
            return {}, [f"The environment file {path} cannot be read: {exc.strerror}."]
        raise _Blocked(f"its environment file {path} cannot be read: {exc.strerror}") from None
    except RunnerError as exc:
        raise _Blocked(str(exc)) from None
    return {name: value for name, value, *_ in assignments(text) if KEY_RE.match(name)}, []


def _without(env: dict[str, str], unset: list[str]) -> dict[str, str]:
    """`env` after UnsetEnvironment=, which takes names and `NAME=value`."""
    return {
        name: value for name, value in env.items()
        if name not in unset and f"{name}={value}" not in unset
    }


def _check_state_folder(own: dict[str, str], now: dict[str, str], unset: list[str]) -> None:
    """_Blocked if the unit has a HOME or config folder that is not ours: the
    machine's sign-in and the list of running servers live there."""
    touched = {*own, *(entry.partition("=")[0] for entry in unset)}
    home = now.get("HOME") or os.path.expanduser("~")
    elsewhere = {
        "HOME": os.path.normpath(home) != os.path.normpath(os.path.expanduser("~")),
        "XDG_CONFIG_HOME": config_dir(now, Path(home)) != config_dir(),
    }
    for name, is_elsewhere in elsewhere.items():
        if name in touched and is_elsewhere:
            raise _Blocked(
                f"it changes {name}, so this repo keeps its sign-in and devices "
                "in another place than the repo manager"
            )


def _carried(
    own: dict[str, str], base: dict[str, str], unset: list[str]
) -> tuple[dict[str, str], list[str]]:
    """The variables to record for the repo, and notes.

    PATH and SHELL are compared with what a service of the manager gets: the
    PATH in service.env, or systemd's own when that has none, and the SHELL
    systemd gives every service, the manager's own among them.
    """
    given = read_service_env()
    services = {**base, **given}
    env = {
        name: value for name, value in own.items()
        if name not in _NOT_CARRIED
        and not (name in ("PATH", "SHELL") and services.get(name) == value)
    }
    notes = []
    before = _without(base, unset)
    changed = [n for n, value in given.items() if n not in own and before.get(n) != value]
    if changed:
        notes.append(
            f"The unit does not set {', '.join(sorted(changed))}: this will have the value "
            "that every repo of the manager gets."
        )
    early = sorted(name for name in env if name.startswith(("PYTHON", "LD_")))
    if early:
        notes.append(
            f"{', '.join(early)} will reach the terminal and the services, but not the "
            "Eyeball server itself, which has started by then."
        )
    return env, notes


# -- folder, ports and network ---------------------------------------------


def _folder(value: str) -> str:
    """The absolute folder a unit runs in."""
    # `!` (`-` in the unit file) means that it may be missing. systemd also
    # says it of the home folder, which a unit gets that names none.
    folder = value.lstrip("!-")
    if not os.path.isabs(folder) or os.path.realpath(folder) == os.path.realpath(Path.home()):
        raise _Blocked("it does not say which folder it is for (WorkingDirectory)")
    if not os.path.isdir(folder):
        raise _Blocked(f"its folder {folder} does not exist")
    return folder


def _repo_of(folder: str, book: Book) -> tuple[Path, list[str]]:
    """The repo that `eyeball serve` finds from `folder`, and warnings."""
    eyeball_dir = config.find_dir(Path(folder))
    if eyeball_dir is None:
        raise _Blocked(f"its folder {folder} is not set up for eyeball")
    root, warnings = RepoBook().check_folder(eyeball_dir.parent)
    for repo in book.repos:
        if os.path.realpath(repo.path) == str(root):
            raise _Listed(repo)
    return root, warnings


def _ports(
    args: argparse.Namespace, listens: Network, root: Path, book: Book
) -> tuple[tuple[int, int], list[str]]:
    """The pair it serves on, chosen as `cmd_serve` does, and notes."""
    stored = configured_ports(str(root))
    if stored is None:
        raise _Blocked(f"{root / config.DIRNAME / 'config.json'} cannot be read")
    pair = tuple(
        mine if flag is None else flag
        for flag, mine in zip((args.port, args.preview_port), stored)
    )
    if not all(map(usable_port, pair)) or pair[0] == pair[1]:
        raise _Blocked("its two ports are not two different numbers from 1 to 65535")
    if MANAGER_PORT in pair:
        raise _Blocked(f"it uses port {MANAGER_PORT}, which is the repo manager's")
    notes = []
    if pair != stored:
        notes.append(f"Its ports, {pair[0]} and {pair[1]}, will be written to the repo's "
                     "config.json.")
    for repo in book.repos:
        for port in configured_ports(repo.path) or ():
            if port in pair:
                notes.append(f"Port {port} is also the one of {repo.slug}, which is in the "
                             "list: one of the two has to move.")
    return pair, notes


def _has_tls(n: Network) -> bool:
    return bool(n.tls_cert and n.tls_key)


def _network(args: argparse.Namespace, folder: str, eyeball_dir: Path) -> Network:
    """What it listens with, the repo's config.json included, as `cmd_serve`
    puts them together."""
    stored = config.load_server(eyeball_dir)

    def path(flag: str | None, mine: str | None) -> str | None:
        file = flag or mine
        # A listed repo is not always started in the unit's folder.
        return os.path.join(folder, os.path.expanduser(file)) if file else None

    return Network(
        args.host, tuple(args.allowed_host or ()),
        path(args.tls_cert, stored["tls_cert"]), path(args.tls_key, stored["tls_key"]),
    )


def _is_machines(own: Network, machine: Network) -> bool:
    def full(file: str | None) -> str | None:
        return os.path.expanduser(file) if file else None

    return own == replace(
        machine, tls_cert=full(machine.tls_cert), tls_key=full(machine.tls_key))


def common_network(plans: list[Plan]) -> Network | None:
    """The network of every unit that can be adopted, if they all have the same
    and it is not the machine's."""
    wanted = {plan.repo.network for plan in plans if plan.blocked is None}
    return wanted.pop() if len(wanted) == 1 else None  # may be None: the machine's


# -- what would be lost ----------------------------------------------------


def _file_settings(paths: list[str]) -> dict[str, list[str]]:
    """The settings in a unit's files that the bus was not asked about. Read
    from the files so that none is missed: systemd has hundreds, and says of
    none of them whether it was set."""
    found: dict[str, list[str]] = {}
    for path in paths:
        try:
            text = file_text(path)
        except OSError:
            raise _Blocked(f"its unit file {path or ''} cannot be read") from None
        for section, name, value in settings_in(text):
            name = _OTHER_NAMES.get(name, name)
            if name in _READ or name.startswith("X-") or section.startswith("X-"):
                continue
            if section == "Install" and name != "Also":
                continue  # what it is enabled for comes from the bus
            if name in _DEPENDENCIES:
                value = " ".join(w for w in value.split() if w not in _USUAL_TARGETS)
            elif not value:
                found.pop(name, None)  # an empty value takes back the earlier ones
            if value:
                found.setdefault(name, []).append(value)
    if found.get("StartLimitIntervalSec", [""])[-1] in _SAME["StartLimitIntervalSec"]:
        found.pop("StartLimitBurst", None)  # without the interval it limits nothing
    return {
        name: values if name in _DEPENDENCIES or _ADDS_UP.fullmatch(name) else values[-1:]
        for name, values in found.items()
        if values[-1] not in _SAME.get(name, ())
        and not (_OFF_BY_DEFAULT.fullmatch(name) and values[-1].lower() in _OFF)
    }


def _file_drops(paths: list[str]) -> Iterable[str]:
    for name, values in _file_settings(paths).items():
        if name in _CHANGES_MEANING:
            raise _Blocked(f"{_CHANGES_MEANING[name]} ({name})")
        for value in values:
            if name in _DEPENDENCIES:
                yield f"{name}={value}: the manager's service has no tie to other units"
            elif _SHOWN_VALUE.fullmatch(name):
                yield f"{name}={value}: the manager's service does not have this setting"
            else:
                yield (f"{name}: the manager's service does not have this setting; "
                       "its value is in the unit file")


def _drops(unit: dict, service: dict) -> Iterable[str]:
    """What the unit does that the manager's unit does not, a line each."""
    for name, when in _EXEC_LINES.items():
        for program, argv, *_ in service[name]:
            rest = " with arguments, see the unit file" if len(argv) > 1 else ""
            yield f"{name}: runs {program} {when}{rest}"
    if any("ignore-failure" in command[2] for command in service["ExecStart"]):
        yield "ExecStart with a `-` in front: a server that fails counts as one that ended well"
    restart = service["Restart"]
    if restart != "on-failure":
        yield f"Restart={restart}: the manager's service starts again when it fails"
    if restart != "no" and service["RestartUSec"] != 15_000_000:
        seconds = f"{service['RestartUSec'] / 1_000_000:g}"
        yield f"RestartSec={seconds}: the manager's service waits 15 seconds"
    if service["KillMode"] != "process":
        yield (f"KillMode={service['KillMode']}: with the manager, terminals and services "
               "keep running when the server stops")
    for name, effect in (
        ("PassEnvironment", "the manager's service has no such line"),
        ("UnsetEnvironment", "a value that every service gets will be there again"),
    ):
        names = [entry.partition("=")[0] for entry in service[name]]
        if names:
            yield f"{name}: {', '.join(names)}: {effect}"
    starters = {*unit["WantedBy"], *unit["RequiredBy"], *unit["TriggeredBy"]}
    for name in sorted(starters - {"default.target"}):
        yield f"{name} starts it: the manager starts a repo with the machine, or when asked"
    # systemd applies the ones in service.d to every service, ours included.
    extra = [p for p in unit["DropInPaths"] if os.path.basename(os.path.dirname(p)) != "service.d"]
    for path in extra:
        yield f"{path}: this extra file will not apply; what it sets was read"
    yield from _file_drops([unit["FragmentPath"], *extra])


# -- the plan --------------------------------------------------------------


@dataclass
class _Draft:
    """A plan being filled in, so that a blocked one shows what is known."""

    unit: str
    fragment: str = ""
    repo: Repo = Repo("", "")
    ports: tuple[int, int] = (0, 0)
    drops: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    was_enabled: bool = False
    was_active: bool = False
    runtime_only: bool = False  # enabled until the machine restarts
    fixed_ports: bool = True

    def done(self, blocked: str | None) -> Plan:
        return Plan(
            self.unit, self.fragment, self.repo, self.ports, tuple(sorted(self.repo.env)),
            tuple(dict.fromkeys(self.drops)), blocked, self.was_enabled, self.was_active,
            tuple(dict.fromkeys(self.notes)), fixed_ports=self.fixed_ports,
        )


def plan(unit: str, run, book: Book) -> Plan:
    """What adopting `unit` would record, drop and leave to know. Never raises
    for a strange unit: the plan says why it is blocked."""
    draft = _Draft(unit)
    try:
        _fill(draft, Bus(run), book)
    except _Listed as exc:
        return replace(draft.done(str(exc) + _still_enabled(draft, exc.repo)), listed=True)
    except (_Blocked, RunnerError, ValidationError) as exc:
        return draft.done(str(exc))
    except Exception as exc:  # its text could quote a value
        return draft.done(f"this unit cannot be understood ({type(exc).__name__})")
    return draft.done(None)


def _still_enabled(draft: _Draft, listed: Repo) -> str:
    """What to do about a service that starts with the machine although the
    manager has its repo."""
    if not draft.was_enabled or draft.runtime_only:
        return ""
    who = "both this service and the manager's start" if listed.at_boot else "this service starts"
    ends = ", which also stops it now and ends its terminal sessions and chats" if draft.was_active else ""
    now = ["--now"] if draft.was_active else []
    command = shlex.join(["systemctl", "--user", "disable", *now, draft.unit])
    return (f". When the machine starts, {who}, and only one of the two can have the repo's "
            f"ports. To switch this one off{ends}, run:\n{command}")


def _fill(draft: _Draft, bus: Bus, book: Book) -> None:
    if not is_service(draft.unit):
        raise _Blocked("this is not the name of one service")
    path = bus.load(draft.unit)
    unit = bus.get(path, "Unit", *_UNIT_KEYS)
    draft.fragment = unit["FragmentPath"]
    draft.was_enabled = unit["UnitFileState"] in _ENABLED
    draft.runtime_only = unit["UnitFileState"] == "enabled-runtime"
    draft.was_active = unit["ActiveState"] in _UP
    if unit["LoadState"] != "loaded":
        raise _Blocked(f"systemd cannot use this unit ({unit['LoadState']})")
    if _OWN_NAME.fullmatch(draft.unit):
        raise _Blocked("it has a name that Eyeball keeps for the units it writes itself")
    if unit["NeedDaemonReload"]:
        raise _Blocked(
            "its unit file changed after systemd read it: run "
            "`systemctl --user daemon-reload` first"
        )
    if draft.was_enabled:
        _check_not_a_link(draft.fragment)
        _check_links(
            draft.unit, unit["UnitFileState"], [draft.fragment, *unit["DropInPaths"]])
    service = bus.get(path, "Service", *_SERVICE_KEYS)
    # The Ex form has the prefixes of the line, such as the `:` of ExecStart=:
    service["ExecStart"] = service.pop("ExecStartEx")
    draft.drops.extend(_drops(unit, service))
    if unit["UnitFileState"] == "enabled-runtime":
        draft.notes.append(
            "It is enabled only until the machine restarts, so the repo will not be set "
            "to start with the machine."
        )
    elif not draft.was_enabled and "default.target" in (*unit["WantedBy"], *unit["RequiredBy"]):
        draft.notes.append(
            "Something other than its own setting, such as a link made by hand, starts it at "
            "boot. The repo will not start with the machine unless you switch that on."
        )

    base = bus.environment()
    unset = service["UnsetEnvironment"]
    own, notes = _environment(service)
    draft.notes.extend(notes)
    own = _without(own, unset)
    now = _without({**base, **own}, unset)
    _check_start_variables(draft.unit, service, own)
    start = _command_of(service, now)
    own.update(start.env)
    now.update(start.env)
    draft.drops.extend(_start_drops(start))
    draft.notes.extend(_start_notes(start, service["ExecStart"][0][0]))
    _check_state_folder(own, now, unset)

    args, typed = _flags(start.arguments)
    _check_combination(args)
    if "no_window" not in typed:
        draft.notes.append("It may open Eyeball's own window; the repo manager never does.")

    folder = _folder(service["WorkingDirectory"])
    root, notes = _repo_of(folder, book)
    draft.notes.extend(notes)
    env, notes = _carried(own, base, unset)
    draft.notes.extend(notes)
    draft.repo = Repo(
        free_slug(root.name, {repo.slug for repo in book.repos}), str(root),
        at_boot=unit["UnitFileState"] == "enabled", tester=args.tester, probe=args.probe,
        env=env, terminal=args.terminal, voice=args.voice,
    )
    listens = _network(args, folder, root / config.DIRNAME)
    if cli.is_loopback(args.host) and (listens.tls_cert or listens.tls_key):
        raise _Blocked("`eyeball serve` refuses https without a --host for other devices")
    draft.ports, notes = _ports(args, listens, root, book)
    draft.notes.extend(notes)
    draft.fixed_ports = cli.ports_are_fixed(args, _has_tls(listens))
    if not draft.fixed_ports:
        draft.notes.append(f"If port {draft.ports[0]} or {draft.ports[1]} is busy, it will not "
                           "start. Until now it moved to a spare pair.")
    draft.notes.extend(_network_notes(service, listens, shared=args.tester or args.probe))
    if not _is_machines(listens, book.settings.network):
        draft.repo = replace(draft.repo, network=listens)


def _check_not_a_link(fragment: str) -> None:
    """_Blocked if the unit file is a link in the user's unit folder.
    `systemctl disable` deletes such a link, and the unit is gone with it."""
    here = _link_folder("enabled") / os.path.basename(fragment)
    for path in (fragment, here):
        if os.path.islink(path):
            raise _Blocked(
                f"its unit file {path} is a link, which systemd deletes when the unit is "
                "disabled: put the file itself there, run `systemctl --user daemon-reload` "
                "and look again"
            )


def _link_folder(kind: str) -> Path:
    """Where `systemctl --user enable` makes links, and `disable` deletes them."""
    if kind == "enabled-runtime":
        return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}",
                    "systemd", "user")
    return config_dir().parent / "systemd" / "user"


def _check_links(unit: str, kind: str, paths: list[str]) -> None:
    """_Blocked unless enabling the unit again would make just the links that
    disabling it deletes. `kind` is how it is enabled, `paths` its files."""
    said = _install_links(unit, paths)
    differ: set[Path] = set()
    for each in _ENABLED:
        folder, wanted = _link_folder(each), said if each == kind else set()
        found = {link for link in wanted if os.path.islink(folder / link)}
        differ |= {folder / link for link in wanted ^ (found | _links_to(unit, paths[0], folder))}
    if differ:
        raise _Blocked(
            "the links that enable it are not the ones its [Install] section asks for, so they "
            f"could not be put back as they are ({', '.join(sorted(map(str, differ)))}). Have "
            "the section say what you want, run `systemctl --user daemon-reload` and "
            f"`systemctl --user reenable {shlex.quote(unit)}`, and look again"
        )


def _links_to(unit: str, fragment: str, folder: Path) -> set[str]:
    """The links to this unit in a unit folder, as places in it."""
    links = [path for path in folder.glob("*") if path.is_symlink()]
    for ending in ("wants", "requires", "upholds"):
        links += [path for path in folder.glob(f"*.{ending}/*") if path.is_symlink()]
    file = os.path.realpath(fragment)
    _, template, instance = unit.partition("@")

    def is_its(link: Path) -> bool:
        if unit in (link.name, os.path.basename(os.readlink(link))):
            return True
        if os.path.realpath(link) != file:
            return False
        # Every instance is a link to the one template.
        return not template or link.name.partition("@")[2] == instance

    return {str(link.relative_to(folder)) for link in links if is_its(link)}


def _install_links(unit: str, paths: list[str]) -> set[str]:
    """The links `systemctl enable` makes for this unit, as places in the
    folder. DefaultInstance= has no say: this names its instance."""
    install: dict[str, list[str]] = {}
    for path in paths:
        try:
            text = file_text(path)
        except OSError:
            raise _Blocked(f"its unit file {path or ''} cannot be read") from None
        for section, name, value in settings_in(text):
            if section == "Install":  # an empty value takes back the earlier ones
                install[name] = [*install.get(name, []), *value.split()] if value else []
    if also := [_specified(name, unit) for name in install.get("Also", [])]:
        raise _Blocked(
            f"disabling it would disable {', '.join(also)} as well (Also in its unit file)")
    links = {
        f"{_specified(target, unit)}.{ending}/{unit}"
        for name, ending in (("WantedBy", "wants"), ("RequiredBy", "requires"),
                             ("UpheldBy", "upholds"))
        for target in install.get(name, [])
    }
    instance = unit.partition("@")[2]
    for alias in install.get("Alias", []):
        alias = _specified(alias, unit)
        if instance and alias.endswith("@.service"):
            alias = alias.removesuffix(".service") + instance
        links.add(alias)
    return links


def _specified(text: str, unit: str) -> str:
    """`text` from an [Install] section with its specifiers filled in."""
    name = unit.removesuffix(".service")
    prefix, _, instance = name.partition("@")
    values = {
        "%": "%", "n": unit, "N": name, "p": prefix, "i": instance,
        "j": prefix.rpartition("-")[2], "u": getpass.getuser(), "U": str(os.getuid()),
        "H": socket.gethostname(),
    }

    def fill(found: re.Match) -> str:
        if found[1] not in values:
            raise _Blocked(f"its [Install] section uses {found[0]}, which is not understood")
        return values[found[1]]

    return re.sub(r"%(.?)", fill, text)


def _network_notes(service: dict, listens: Network, shared: bool) -> Iterable[str]:
    if cli.needs_tailnet(listens.host, _has_tls(listens)) and any(
        map(_waits_for_tailscale, service["ExecStartPre"])
    ):
        yield "The repo manager waits for Tailscale by itself."
    if shared:  # the owner's link is in no log, under either
        yield ("The tester and probe login links are no longer written to the journal: send the "
               "repo's address and the token in its .eyeball folder.")
    try:
        network.check(listens)
    except ValidationError as exc:
        yield f"Its address settings are kept, but there is a problem: {exc}."


def _command_of(service: dict, env: dict[str, str]) -> _Start:
    commands = service["ExecStart"]
    if len(commands) != 1:
        raise _Blocked(f"it has {len(commands)} ExecStart commands instead of one")
    if service["Type"] not in ("simple", "exec", "idle"):
        kind = service["Type"]
        raise _Blocked(f"systemd starts it in another way than Eyeball does (Type={kind})")
    if service["User"]:
        raise _Blocked("it runs as another user (User)")
    program, argv, prefixes = commands[0][:3]
    # What `+` and `!` do has no effect in a user's own systemd.
    odd = set(prefixes) - {"ignore-failure", "no-env-expand", "privileged", "no-setuid", "ambient"}
    if odd:
        raise _Blocked(f"a prefix of ExecStart changes how it runs ({', '.join(sorted(odd))})")
    arguments = argv[1:] if "no-env-expand" in prefixes else expand(argv[1:], env)
    start = _start(program, arguments)
    if start is None:
        if _has_uv_options([program, *arguments]):
            raise _Blocked(
                f"it runs {program} with uv's own options, which can change the folder and "
                "the variables that Eyeball gets"
            )
        raise _Blocked(
            f"it runs {program}, and whether that is `eyeball serve` and nothing else "
            "cannot be told"
        )
    if start.through == "uv run" and (found := _UV_ELSEWHERE & {*env, *start.env}):
        raise _Blocked(f"`uv run` takes settings from elsewhere ({', '.join(sorted(found))})")
    return start


def _start_drops(start: _Start) -> Iterable[str]:
    if start.through == "uv run":
        yield ("uv run: puts the programs of the project's Python environment on PATH, for the "
               "terminal and the services too")


def _start_notes(start: _Start, program: str) -> Iterable[str]:
    ours = eyeball_command(None)
    if start.through or os.path.realpath(program) != os.path.realpath(ours):
        how = f"through {start.through}" if start.through else f"from {program}"
        yield (f"It runs Eyeball {how}, which may be another installation than the "
               f"manager's, {ours}.")


# -- the record of a move --------------------------------------------------


@dataclass(frozen=True)
class Move:
    """What `adoption.json` holds: all it takes to undo a move. No values of
    variables, only what the owner may read."""

    unit: str
    slug: str
    path: str
    was_enabled: bool
    runtime_only: bool  # it was enabled only until the machine restarts
    was_active: bool
    ports: list[int]
    fixed_ports: bool  # else it comes back on a spare pair when these are busy
    # As config.json had them: a key that was not there is not here, and None
    # is for no file at all.
    old_ports: dict | None
    # Where the old server answered: not on `ports` if it had moved to a spare
    # pair. None if it did not run.
    served_on: int | None

    @property
    def at_boot(self) -> bool:
        return self.was_enabled and not self.runtime_only


class Damaged(Exception):
    """`adoption.json` is there and does not say what to undo."""


class _Refused(Exception):
    """Why a move does not begin. Nothing has been changed."""


class _Failed(Exception):
    """Why a move has to be undone."""


def record_path() -> Path:
    return config_dir() / "adoption.json"


def unfinished() -> Move | None:
    """The move that was not brought to an end, if there is one; Damaged if
    that cannot be told."""
    path = record_path()
    try:
        data = json.loads(path.read_bytes())
        move = Move(**{name: data[name] for name in Move.__dataclass_fields__})
        ok = (
            is_service(move.unit)
            and all(isinstance(text, str) and text for text in (move.slug, move.path))
            and all(type(flag) is bool
                    for flag in (move.was_enabled, move.runtime_only, move.was_active,
                                 move.fixed_ports))
            and len(move.ports) == 2 and all(map(usable_port, move.ports))
            and (move.old_ports is None or move.old_ports.keys() <= set(_PORT_KEYS))
            and (usable_port(move.served_on) if move.was_active else move.served_on is None)
        )
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise Damaged(
            f"{path} cannot be read, so a move of a service that was cut short cannot be "
            "undone. See with `systemctl --user status` that your service runs, start it with "
            "`systemctl --user start` and its name if not, then delete that file."
        )
    return move


def _write_record(move: Move) -> None:
    path = record_path()
    with temp_beside(path, json.dumps(asdict(move), indent=2) + "\n") as tmp:
        os.replace(tmp, path)
    sync_folder(path.parent)


def _delete_record() -> None:
    record_path().unlink(missing_ok=True)
    sync_folder(record_path().parent)


@contextmanager
def _alone() -> Iterator[None]:
    """Held during a move and its undoing. A manager that is on its way out
    holds it until its process ends."""
    folder = config_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file_lock(record_path()):
        yield


def _try_lock(name: str) -> int | None:
    """Take a lock beside the record, until the answer is closed; None if
    somebody has it."""
    folder = config_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(folder / name, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None


def busy() -> bool:
    """Whether `claim` would be refused now. Leaves no file behind."""
    if not (config_dir() / _BATCH_LOCK).exists():
        return False
    release = claim()
    if release is None:
        return True
    release()
    return False


def claim() -> Callable[[], None] | None:
    """Have it to oneself whether services are moved: the manager for a whole
    batch, the moment between two moves included, and `eyeball manager install`
    and `uninstall` while they work. None if somebody else has it, or is undoing
    a move, which is done without this. The answer gives it back."""
    fd = _try_lock(_BATCH_LOCK)
    if fd is None:
        return None
    move = _try_lock(record_path().name + ".lock")
    if move is None:
        os.close(fd)
        return None
    os.close(move)
    return lambda: os.close(fd)


# -- moving ----------------------------------------------------------------

# Which port the server of a repo answers on, looking no further than the
# process of its unit and what that started; None if it does not answer. The
# pair is the one it usually has.
Serving = Callable[[Repo, int, tuple[int, int]], int | None]


def adopt(
    plan: Plan, accepted_drops: set[str], *, book: RepoBook, runner: Runner, run,
    healthy: Callable[[str], bool], serving: Serving, timeout: float = 60.0,
    tell: Callable[[str], None] = lambda note: None,
) -> str | None:
    """Move the unit of `plan`, made just before, to the manager. None when
    the repo runs there; else why not, with the old unit as it was.

    Only if that cannot be had is `adoption.json` still there afterwards, and
    the reason says what to do. `healthy` tells whether the server started for
    a slug answers on the repo's ports. `tell` gets what the owner should know
    of a move that worked.
    """
    if plan.blocked is not None:
        return plan.blocked
    new_drops = [line for line in plan.drops if line not in accepted_drops]
    if new_drops:
        return "it would lose something that was not accepted: " + "; ".join(new_drops)
    repo = plan.repo
    move = Move(
        plan.unit, repo.slug, repo.path, plan.was_enabled,
        plan.was_enabled and not repo.at_boot, plan.was_active, list(plan.ports),
        plan.fixed_ports, None, None,
    )
    begun = False

    def begin(old: Book) -> Book:
        nonlocal move, begun
        _check_room(plan, old)
        config_now = _read_config(repo.path)
        move = replace(move, old_ports=None if config_now is None else _ports_in(config_now))
        begun = True
        _write_record(move)
        return replace(old, repos=(*old.repos, repo))

    with _alone():
        try:
            if (left := unfinished()) is not None:
                raise _Refused(f"the move of {left.unit} is not finished; restart the repo "
                               "manager to have it undone")
            _check_room(plan, book.read())
            if move.was_active:
                move = replace(move, served_on=_served_now(move, run, serving))
            # The record is written under the book's lock: nobody can list the
            # same folder, or take the ports, between the look and the entry.
            book.update(begin)
            _stop_old(move, run)
            _write_ports(move, book)
            if move.at_boot:
                _start_at_boot(move, runner, tell)
            if move.was_active:
                deadline = time.monotonic() + timeout
                runner.start(move.slug)
                _wait_until_healthy(repo, plan.ports[0], runner, healthy, deadline, timeout)
            _delete_record()
            return None
        except Damaged as exc:
            return str(exc)
        except Exception as exc:
            why = in_words(exc)
        if not begun:
            return why
        problem = _undo(move, book, runner, run, serving)
    return f"{why}\n{problem or 'The old service is as before.'}"


def recover(
    book: RepoBook, runner: Runner, run, *, serving: Serving,
    healthy: Callable[[str], bool] | None = None,
    tell: Callable[[str], None] = lambda note: None,
) -> str | None:
    """Undo a move that was cut short, or end it if all of it can be seen to
    be done. For the start of the manager. None if nothing is left to do, else
    what is wrong, for the owner."""
    if not os.path.lexists(record_path()):
        return None
    with _alone():
        try:
            move = unfinished()
        except Damaged as exc:
            return str(exc)
        if move is None:
            return None
        if healthy is not None and _is_done(move, book, runner, run, healthy, tell):
            return None
        return _undo(move, book, runner, run, serving)


def _check_room(plan: Plan, book: Book) -> None:
    """_Refused if the list, or what the manager can see, has no place for it."""
    repo = plan.repo
    if any(repo.slug == other.slug or repo.path == other.path for other in book.repos):
        raise _Refused("the list of repos has changed meanwhile; look again")
    _check_ports_free(plan.ports, repo.slug, book)
    listens = repo.network or book.settings.network
    if (
        plan.was_active
        and not _has_tls(listens)
        and listens.host not in ("127.0.0.1", "localhost", "0.0.0.0", cli.TAILSCALE)
    ):
        raise _Refused(
            f"it answers only on {listens.host}, and the repo manager looks on 127.0.0.1 to "
            "see whether a server works. Give it `--host tailscale` first, for Tailscale and "
            "this computer only, or 0.0.0.0 for every address of this machine"
        )


def _check_ports_free(ports: Iterable[int], slug: str, book: Book) -> None:
    for other in book.repos:
        if other.slug == slug:
            continue
        # Hand-edited values come through unchecked, hashable or not.
        theirs = filter(usable_port, configured_ports(other.path) or ())
        if shared := set(ports).intersection(theirs):
            raise _Refused(f"port {min(shared)} is also set for {other.slug}, which is in the "
                           "list; give one of the two another port first")


def unit_state(unit: str, run) -> tuple[str, str]:
    """Whether a unit runs and whether it is enabled, in systemd's words."""
    bus = reader(run)
    found = bus.get(bus.load(unit), "Unit", "ActiveState", "UnitFileState")
    return found["ActiveState"], found["UnitFileState"]


def _main_pid(unit: str, run) -> int:
    """The process systemd started for a unit; 0 if there is none."""
    bus = Bus(run)
    return bus.get(bus.load(unit), "Service", "MainPID")["MainPID"]


def _answers_on(move: Move, run, serving: Serving) -> int | None:
    pid = _main_pid(move.unit, run)
    ports = (move.ports[0], move.ports[1])
    return serving(Repo(move.slug, move.path), pid, ports) if pid else None


def _served_now(move: Move, run, serving: Serving) -> int:
    port = _answers_on(move, run, serving)
    if port is None:
        raise _Refused(
            f"it runs but does not answer on port {move.ports[0]}, so after a failure nobody "
            "could tell whether it is back. Look at its log, or stop it first"
        )
    return port


def _start_at_boot(move: Move, runner: Runner, tell: Callable[[str], None]) -> None:
    command = runner.set_boot(move.slug, True)
    if command is not None:
        tell(f"To have it start before anybody logs in, run this once:\n{command}")


def _change(run, *words: str) -> None:
    ask(run, "systemctl", "--user", *words, timeout=_CHANGE_TIME)


def _enabling(verb: str, move: Move) -> list[str]:
    # Without --runtime, `disable` leaves a runtime-only link where it is.
    return [verb, *(["--runtime"] if move.runtime_only else []), move.unit]


def _stop_old(move: Move, run) -> None:
    if move.was_active:
        _change(run, "stop", move.unit)
    if move.was_enabled:
        _change(run, *_enabling("disable", move))
    active, enabled = unit_state(move.unit, run)
    if active not in ("inactive", "failed"):
        raise _Failed(f"{move.unit} did not stop: systemd says it is {active}")
    if enabled in _ENABLED:
        raise _Failed(f"{move.unit} would still start with the machine after it was disabled")


def _wait_until_healthy(
    repo: Repo, port: int, runner: Runner, healthy: Callable[[str], bool],
    deadline: float, timeout: float,
) -> None:
    """_Failed, with the end of its log, once the new server has ended or has
    had its time."""
    while True:
        state = "unknown"
        try:
            if healthy(repo.slug):
                return
            state = runner.state(repo.slug)
        except RunnerError:
            pass  # systemd may answer the next time
        # One that ended is started again by systemd, and is "failing" then.
        if state in ("failing", "failed", "inactive"):
            why = "the new service ended as it started"
            break
        if time.monotonic() >= deadline:
            why = f"the new service did not answer on port {port} in {timeout:g} seconds"
            break
        time.sleep(_POLL)
    try:
        log = catalogue.without_secrets(runner.log_tail(repo.slug, _LOG_LINES), repo)
    except RunnerError:
        log = []
    raise _Failed("\n".join([f"{why}. The end of its log:", *log] if log else [f"{why}."]))


def _is_done(move: Move, book: RepoBook, runner: Runner, run, healthy, tell) -> bool:
    """Whether nothing but the record was left to do; deletes it then. Goes by
    what is there now, whatever the move was doing when it was cut short."""
    try:
        active, enabled = unit_state(move.unit, run)
        if (
            active in ("inactive", "failed")
            and enabled not in _ENABLED
            and any((r.slug, r.path) == (move.slug, move.path) for r in book.read().repos)
            and configured_ports(move.path) == tuple(move.ports)
            and healthy(move.slug)
        ):
            if move.at_boot:
                _start_at_boot(move, runner, tell)
            _delete_record()
            return True
    except Exception:
        pass  # in doubt, back
    return False


# -- moving back -----------------------------------------------------------


def _undo(
    move: Move, book: RepoBook, runner: Runner, run, serving: Serving
) -> str | None:
    """Put everything back as `move` says it was, each part whatever becomes
    of the others, and delete the record. If a part fails the record stays and
    the answer says what is left to do. Safe to repeat."""
    failed: list[str] = []
    by_hand: list[str] = []

    @contextmanager
    def part(*words: str) -> Iterator[None]:
        try:
            yield
        except Exception as exc:
            failed.append(in_words(exc))
            if words:
                by_hand.append(shlex.join(["systemctl", "--user", *words]))

    new_unit = f"eyeball-repo@{move.slug}.service"
    with part("stop", new_unit):
        _stop_new(move, runner)
    if move.at_boot:
        with part("disable", new_unit):
            runner.set_boot(move.slug, False)
    with part():
        _restore_ports(move)
    with part():
        _unlist(move, book)
    parts_of_old = len(failed)
    if move.was_enabled:
        with part(*_enabling("enable", move)):
            _enable_old(move, run)
    if move.was_active:
        with part("start", move.unit):
            _start_old(move, run, serving)
    old_is_back = len(failed) == parts_of_old
    if not failed:
        with part():
            _delete_record()
    if not failed:
        return None
    said = (
        f"{move.unit} is as before, but the move is not fully undone"
        if old_is_back else f"{move.unit} could not be put back"
    )
    said += ": " + "; ".join(failed) + "."
    if by_hand:
        said += "\nRun this in a terminal:\n" + "\n".join(by_hand)
    return said + (
        "\nThen restart the repo manager, which undoes what is left; or, once nothing is, "
        f"delete {record_path()}."
    )


def _stop_new(move: Move, runner: Runner) -> None:
    # Asked first: systemd refuses to stop a unit it has never seen. For one
    # that is stopping already, this waits.
    if runner.state(move.slug) not in ("inactive", "failed"):
        runner.stop(move.slug)
        if (state := runner.state(move.slug)) not in ("inactive", "failed"):
            raise _Failed(f"the new service did not stop: it is {state}")


def _unlist(move: Move, book: RepoBook) -> None:
    def is_it(repo: Repo) -> bool:
        return (repo.slug, repo.path) == (move.slug, move.path)

    if any(map(is_it, book.read().repos)):
        book.update(lambda old: replace(
            old, repos=tuple(repo for repo in old.repos if not is_it(repo))))


def _enable_old(move: Move, run) -> None:
    wanted = "enabled-runtime" if move.runtime_only else "enabled"
    if unit_state(move.unit, run)[1] == wanted:
        return
    _change(run, *_enabling("enable", move))
    if (now := unit_state(move.unit, run)[1]) != wanted:
        raise _Failed(f"{move.unit} is not enabled again: systemd says {now or 'nothing'}")


def _start_old(move: Move, run, serving: Serving) -> None:
    """Start it, and wait until its own server answers where it did, or on
    any pair if it takes a spare one: systemd counts one as running that is
    about to end."""
    # Also when it runs: a stop that took too long may still be on its way,
    # and this takes its place.
    _change(run, "start", move.unit)
    deadline = time.monotonic() + _BACK_TIME
    while True:
        now = "unknown"
        try:
            now = unit_state(move.unit, run)[0]
            port = _answers_on(move, run, serving) if now in _UP else None
            if port is not None and (
                not move.fixed_ports or port in (move.served_on, move.ports[0])
            ):
                return
        except RunnerError:
            pass  # systemd may answer the next time
        if now in ("inactive", "failed"):
            raise _Failed(f"{move.unit} does not run: systemd says it is {now}")
        if time.monotonic() >= deadline:
            raise _Failed(
                f"{move.unit} was started and does not answer on port {move.ports[0]}; its log "
                f"is in `journalctl --user -u {shlex.quote(move.unit)}`"
            )
        time.sleep(_POLL)


def in_words(exc: Exception) -> str:
    """What went wrong, never quoting an error that could hold a value."""
    if isinstance(exc, OSError):
        where = "" if exc.filename is None else f"{os.fsdecode(exc.filename)}: "
        return f"{where}{exc.strerror or type(exc).__name__}"
    if isinstance(exc, (_Refused, _Failed, RunnerError, ValidationError, Corrupt)):
        return str(exc)
    return f"something unexpected went wrong ({type(exc).__name__})"


# -- the ports in config.json ----------------------------------------------

_PORT_KEYS = ("port", "preview_port")


def _config_file(folder: str) -> Path:
    return Path(os.path.realpath(Path(folder) / config.DIRNAME / "config.json"))


def _read_config(folder: str) -> dict | None:
    path = _config_file(folder)
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise _Failed(f"{path} cannot be read")
    return data


def _ports_in(data: dict) -> dict:
    return {key: data[key] for key in _PORT_KEYS if key in data}


def _replace_config(folder: str, data: dict) -> None:
    replace_text(_config_file(folder), json.dumps(data, indent=2) + "\n")


def _write_ports(move: Move, book: RepoBook) -> None:
    def write(current: Book) -> Book:  # inside update() for its lock, as assign_ports
        _check_ports_free(move.ports, move.slug, current)
        with config.locked(Path(move.path) / config.DIRNAME):
            if configured_ports(move.path) != tuple(move.ports):
                data = _read_config(move.path) or {}
                _replace_config(move.path, {**data, **dict(zip(_PORT_KEYS, move.ports))})
        sync_folder(_config_file(move.path).parent)
        return current

    book.update(write)


def _restore_ports(move: Move) -> None:
    """Only where the file still has what the move wrote."""
    eyeball_dir = Path(move.path) / config.DIRNAME
    if not eyeball_dir.is_dir():
        return  # deleted since, and the ports with it
    written = dict(zip(_PORT_KEYS, move.ports))
    old = move.old_ports or {}
    with config.locked(eyeball_dir):
        data = _read_config(move.path)
        if data is not None and _ports_in(data) == written != old:
            restored = {
                key: old.get(key, value) for key, value in data.items()
                if key not in _PORT_KEYS or key in old
            }
            if restored or move.old_ports is not None:
                _replace_config(move.path, restored)
            else:
                _config_file(move.path).unlink()
    # Also when there was nothing to do: a move cut short may have done it.
    sync_folder(_config_file(move.path).parent)
