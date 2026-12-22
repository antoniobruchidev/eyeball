"""Reading the user units that already run `eyeball serve`, and working out how
the repo manager would run the same repo.

Nothing here changes anything: systemd is asked over its bus, with calls that
only read, and the answer is a `Plan` for the owner to look at. What a listed
repo cannot have exactly as the unit has it is in the plan's words, or is the
reason why the unit cannot be adopted.

Values of variables stay in `Plan.repo.env`: no message, repr or JSON made here
holds one. An argument on a command line can hold a secret too, so those are
never quoted either.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from . import cli, config, network
from .envfile import KEY_RE
from .errors import ValidationError
from .repobook import (
    MANAGER_PORT, Book, Network, Repo, RepoBook, configured_ports, free_slug, usable_port,
)
from .runner import (
    MANAGER_UNIT, MARKER, RunnerError, assignments, eyeball_command, read_env_text,
    read_service_env,
)
from .termlock import config_dir
from .userunits import Bus, expand, file_text, is_service, pairs, settings_in

_FIND_TIME = 60.0  # seconds to look at every unit; it takes about one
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


# -- finding ---------------------------------------------------------------


def find_units(run) -> list[str]:
    """The user services that run `eyeball serve`, without the manager's own.

    Also one that cannot be read but seems to be about eyeball: `plan` says
    what is wrong with it. RunnerError if systemd does not answer at all.
    """
    bus = Bus(run)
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
    if any(os.path.realpath(repo.path) == str(root) for repo in book.repos):
        raise _Blocked(f"{root} is already in the repo manager's list")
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
    if not cli.ports_are_fixed(args, _has_tls(listens)):
        notes.append(f"If port {pair[0]} or {pair[1]} is busy, it will not start. Until now it "
                     "moved to a spare pair.")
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

    def done(self, blocked: str | None) -> Plan:
        return Plan(
            self.unit, self.fragment, self.repo, self.ports, tuple(sorted(self.repo.env)),
            tuple(dict.fromkeys(self.drops)), blocked, self.was_enabled, self.was_active,
            tuple(dict.fromkeys(self.notes)),
        )


def plan(unit: str, run, book: Book) -> Plan:
    """What adopting `unit` would record, drop and leave to know. Never raises
    for a strange unit: the plan says why it is blocked."""
    draft = _Draft(unit)
    try:
        _fill(draft, Bus(run), book)
    except (_Blocked, RunnerError, ValidationError) as exc:
        return draft.done(str(exc))
    except Exception as exc:  # its text could quote a value
        return draft.done(f"this unit cannot be understood ({type(exc).__name__})")
    return draft.done(None)


def _fill(draft: _Draft, bus: Bus, book: Book) -> None:
    if not is_service(draft.unit):
        raise _Blocked("this is not the name of one service")
    path = bus.load(draft.unit)
    unit = bus.get(path, "Unit", *_UNIT_KEYS)
    draft.fragment = unit["FragmentPath"]
    draft.was_enabled = unit["UnitFileState"] in ("enabled", "enabled-runtime")
    draft.was_active = unit["ActiveState"] in ("active", "activating", "reloading")
    if unit["LoadState"] != "loaded":
        raise _Blocked(f"systemd cannot use this unit ({unit['LoadState']})")
    if _OWN_NAME.fullmatch(draft.unit):
        raise _Blocked("it has a name that Eyeball keeps for the units it writes itself")
    if unit["NeedDaemonReload"]:
        raise _Blocked(
            "its unit file changed after systemd read it: run "
            "`systemctl --user daemon-reload` first"
        )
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
    draft.notes.extend(_network_notes(service, listens))
    if not _is_machines(listens, book.settings.network):
        draft.repo = replace(draft.repo, network=listens)


def _network_notes(service: dict, listens: Network) -> Iterable[str]:
    if cli.needs_tailnet(listens.host, _has_tls(listens)) and any(
        map(_waits_for_tailscale, service["ExecStartPre"])
    ):
        yield "The repo manager waits for Tailscale by itself."
    if not cli.is_loopback(listens.host):
        yield ("Login links are no longer written to the journal: use Connect phone or Open on "
               "another computer on the repo manager's page.")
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
