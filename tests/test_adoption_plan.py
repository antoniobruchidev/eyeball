"""Plans for units that run `eyeball serve`, read from a made-up systemd."""

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import adoption, cli, network, runner, userunits
from eyeball.errors import ValidationError
from eyeball.repobook import Book, MachineSettings, Network, Repo
from manager_fakes import set_up

DEST = "org.freedesktop.systemd1"
MANAGER = "/org/freedesktop/systemd1"
SECRET = "hunter2-secret"
EXE = "/opt/eyeball/bin/eyeball"
TLS = Network("0.0.0.0", ("my-box.example.ts.net",), "/certs/box.crt", "/certs/box.key")
UNIT = "eyeball@my-app.service"

# The unit in docs/serving.md, as a file. Only names the bus does not give
# are read from it.
DOCUMENTED = """\
[Unit]
Description=Eyeball dashboard for ~/code/%i
After=network-online.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=%h/code/%i
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=SHELL=/bin/bash PYTHONUNBUFFERED=1
Environment=EYEBALL_EXTRA=
EnvironmentFile=-%h/.config/eyeball/%i.env
# TLS mode needs the tailnet address, and tailscaled may still be starting
ExecStartPre=/bin/sh -c 'for i in $(seq 90); do tailscale ip -4 && exit 0; done; exit 1'
ExecStart=%h/.local/bin/eyeball serve --no-window --host 0.0.0.0 \\
  --terminal --voice --allowed-host my-box.example.ts.net \\
  --tls-cert /certs/box.crt --tls-key /certs/box.key $EYEBALL_EXTRA
# services eyeball started are detached and outlive a restart of serve
KillMode=process
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
"""
WAIT = "for i in $(seq 90); do tailscale ip -4 && exit 0; done; exit 1"


@pytest.fixture(autouse=True)
def surroundings(monkeypatch, tmp_path):
    """No real systemd and a home folder of our own."""

    def refuse(argv, *args, **kwargs):
        pytest.fail(f"a test reached the real {argv}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(cli, "_tailnet_address", lambda: "100.64.0.7")
    monkeypatch.setattr(adoption, "eyeball_command", lambda exe: EXE)


def command(*argv, flags=()):
    return [argv[0], list(argv), list(flags)]


class Bus:
    """Answers busctl in the shapes systemd 259 gives; only the reading calls."""

    def __init__(self, tmp_path):
        self.dir = tmp_path / "units"
        self.dir.mkdir()
        self.units = {}
        self.unloaded = set()  # installed, not in memory
        self.broken = {}  # name -> what asking about it raises
        self.environment = ["HOME=" + os.environ["HOME"], "SHELL=/bin/bash", "PATH=/usr/bin"]
        self.calls = []

    @staticmethod
    def links(kind="enabled"):
        """Where `systemctl --user enable` makes its links, with --runtime or not."""
        base = os.environ["XDG_RUNTIME_DIR" if kind == "enabled-runtime" else "XDG_CONFIG_HOME"]
        return Path(base) / "systemd" / "user"

    def link(self, where, name, kind="enabled"):
        """A link to a unit: `where` is its place in the user's folder."""
        path = self.links(kind) / where
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        path.symlink_to(self.units[name]["FragmentPath"] or "/nowhere")
        return path

    def add(self, name, *argv, text="[Service]\n", path=None, **changes):
        path = path or self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        state = changes.get("UnitFileState", "enabled")
        if state.startswith("enabled") and "[Install]" not in text:
            text += "[Install]\nWantedBy=default.target\n"
        path.write_text(text)
        self.units[name] = {
            "Id": name, "LoadState": "loaded", "FragmentPath": str(path),
            "UnitFileState": "enabled", "ActiveState": "active", "DropInPaths": [],
            "NeedDaemonReload": False, "WantedBy": ["default.target"], "RequiredBy": [],
            "TriggeredBy": [], "ExecStart": [command(*argv)] if argv else [],
            "ExecStartPre": [], "ExecStartPost": [], "ExecStop": [], "ExecStopPost": [],
            "ExecReload": [], "ExecCondition": [], "WorkingDirectory": "!" + os.environ["HOME"],
            "Environment": [], "EnvironmentFiles": [], "PassEnvironment": [],
            "UnsetEnvironment": [], "Type": "simple", "User": "", "Restart": "on-failure",
            "RestartUSec": 15_000_000, "KillMode": "process", "MainPID": 0, **changes,
        }
        for kind in ("enabled", "enabled-runtime"):
            for old in self.links(kind).glob(f"*.wants/{name}"):
                old.unlink()
        if state.startswith("enabled"):
            self.link(f"default.target.wants/{name}", name, state)
        return self.units[name]

    @staticmethod
    def object(name):
        return f"{MANAGER}/unit/" + "".join(
            c if c.isalnum() else f"_{ord(c):02x}" for c in name)

    def __call__(self, argv, **options):
        self.calls.append(argv)
        assert options["timeout"]
        assert argv[:3] == ["busctl", "--user", "--json=short"]
        verb, dest, path, interface, *rest = argv[3:]
        assert dest == DEST
        if verb == "call":
            assert (path, interface) == (MANAGER, f"{DEST}.Manager")
            return self._call(argv, *rest)
        assert verb == "get-property"
        if path == MANAGER:
            assert rest == ["Environment"]
            return self._done(argv, [self.environment])
        name = next(n for n in self.units if self.object(n) == path)
        if name in self.broken:
            raise self.broken[name]
        unit = self.units[name]
        ex = [[c[0], c[1], c[2]] for c in unit["ExecStart"]]
        plain = {**unit, "ExecStartEx": ex}
        for key in adoption._EXEC_LINES:
            plain[key] = [[c[0], c[1], False] for c in unit[key]]
        plain["ExecStart"] = [[c[0], c[1], "ignore-failure" in c[2]] for c in unit["ExecStart"]]
        return self._done(argv, [plain[key] for key in rest])

    def _call(self, argv, method, *rest):
        if method == "LoadUnit":
            signature, name = rest
            assert signature == "s"
            return self._done(argv, [[self.object(name)]])
        assert not rest
        if method == "ListUnits":
            rows = [[n, "", u["LoadState"], u["ActiveState"], "", "", self.object(n), 0, "", "/"]
                    for n, u in self.units.items() if n not in self.unloaded]
        else:
            assert method == "ListUnitFiles"
            rows = [[str(p), "enabled"] for p in sorted(self.dir.glob("*.*")) if p.is_file()]
        return self._done(argv, [[rows]])

    @staticmethod
    def _done(argv, answers):
        out = "".join(json.dumps({"type": "", "data": a}, ensure_ascii=False) + "\n"
                      for a in answers)
        return subprocess.CompletedProcess(argv, 0, out, "")


@pytest.fixture
def bus(tmp_path):
    return Bus(tmp_path)


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "code" / "my-app"
    (path / ".git").mkdir(parents=True)
    set_up(path, 7327)
    return path


BOOK = Book(MachineSettings(), ())


@pytest.fixture
def simple(bus, folder):
    """A unit with nothing to say but its flags, and its plan."""

    def make(*flags, book=BOOK, start=None, **changes):
        changes.setdefault("WorkingDirectory", str(folder))
        argv = start or (EXE, "serve", "--no-window", *flags)
        bus.add("my-app.service", *argv, **changes)
        return adoption.plan("my-app.service", bus, book)

    return make


def documented(bus, folder, extra="", **changes):
    env_file = folder.parent / "my-app.env"
    env_file.write_text(f'EYEBALL_EXTRA="{extra}"\nAPI_TOKEN={SECRET}\n')
    return bus.add(
        UNIT, EXE, "serve", "--no-window", "--host", "0.0.0.0", "--terminal", "--voice",
        "--allowed-host", "my-box.example.ts.net", "--tls-cert", "/certs/box.crt",
        "--tls-key", "/certs/box.key", "$EYEBALL_EXTRA",
        path=bus.dir / "eyeball@.service", text=DOCUMENTED,
        **{
            "WorkingDirectory": str(folder),
            "Environment": ["PATH=/home/me/.local/bin:/usr/bin", "SHELL=/bin/bash",
                            "PYTHONUNBUFFERED=1", "EYEBALL_EXTRA="],
            "EnvironmentFiles": [[str(env_file), True]],
            "ExecStartPre": [command("/bin/sh", "-c", WAIT)],
            **changes,
        },
    )


# -- finding ----------------------------------------------------------------


def test_finds_units_running_eyeball_serve_and_not_our_own(bus, folder):
    documented(bus, folder)
    bus.add("plain.service", EXE, "serve")
    bus.add("env.service", "/usr/bin/env", "A=1", "eyeball", "serve")
    bus.add("uv.service", "/usr/bin/uv", "run", "eyeball", "serve")
    bus.add("python.service", "/usr/bin/python3.12", "-m", "eyeball.cli", "serve")
    bus.add("variable.service", "/usr/bin/env", "$TOOL", "serve", Environment=["TOOL=eyeball"])
    bus.add("wrapped.service", "/bin/sh", "-c", "cd /srv && exec eyeball serve --terminal")
    bus.add("installed.service", EXE, "serve", ActiveState="inactive")
    bus.unloaded.add("installed.service")
    bus.add("other.service", "/usr/bin/web", "serve", "/srv/eyeball/serve")
    bus.add("manager-like.service", EXE, "manager")
    ours = runner.MARKER + "\n[Unit]\n"
    bus.add("eyeball-repo@website.service", EXE, "serve", "--managed", "website",
            text=ours, path=bus.dir / "eyeball-repo@.service")
    bus.add("eyeball-manager.service", EXE, "manager", text=ours)

    assert adoption.find_units(bus) == [
        "env.service", UNIT, "installed.service", "plain.service", "python.service",
        "uv.service", "variable.service", "wrapped.service",
    ]


def test_finds_an_enabled_instance_systemd_has_not_loaded(bus, folder):
    documented(bus, folder)
    bus.unloaded.add(UNIT)
    wants = bus.dir / "graphical-session.target.wants"
    wants.mkdir()
    (wants / UNIT).symlink_to(bus.dir / "eyeball@.service")
    assert adoption.find_units(bus) == [UNIT]


def test_an_alias_is_the_same_unit(bus):
    bus.add("plain.service", EXE, "serve")
    alias = bus.dir / "alias.service"
    alias.symlink_to(bus.dir / "plain.service")
    real = Bus.object
    bus.object = lambda name: real("plain.service" if name == "alias.service" else name)
    assert adoption.find_units(bus) == ["plain.service"]


def test_one_unreadable_unit_does_not_stop_the_others(bus):
    bus.add("a-eyeball.service", EXE, "serve")
    bus.add("other.service", "/usr/bin/web")
    bus.add("plain.service", EXE, "serve")
    for name in ("a-eyeball.service", "other.service"):
        bus.broken[name] = subprocess.TimeoutExpired("busctl", 10)
    assert adoption.find_units(bus) == ["a-eyeball.service", "plain.service"]
    assert "did not finish" in adoption.plan("a-eyeball.service", bus, BOOK).blocked


def test_a_unit_systemd_could_not_load_is_shown_blocked(bus):
    bus.add("eyeball@bad.service", LoadState="bad-setting")
    assert adoption.find_units(bus) == ["eyeball@bad.service"]
    assert "bad-setting" in adoption.plan("eyeball@bad.service", bus, BOOK).blocked


def test_a_foreign_unit_with_our_name_is_shown_blocked(bus, folder):
    name = "eyeball-repo@my-app.service"
    bus.add(name, EXE, "serve", WorkingDirectory=str(folder))
    assert adoption.find_units(bus) == [name]
    assert "name" in adoption.plan(name, bus, BOOK).blocked


# -- the whole plan ---------------------------------------------------------


def test_documented_unit_reads_completely(bus, folder):
    documented(bus, folder, "--tester --probe")
    plan = adoption.plan(UNIT, bus, BOOK)
    assert plan.blocked is None
    assert plan.unit == UNIT
    assert plan.fragment == str(bus.dir / "eyeball@.service")
    assert plan.repo == Repo(
        "my-app", str(folder), at_boot=True, tester=True, probe=True,
        env={"PATH": "/home/me/.local/bin:/usr/bin", "API_TOKEN": SECRET},
        network=TLS, terminal=True, voice=True,
    )
    assert plan.ports == (7327, 7328)
    assert plan.env_names == ("API_TOKEN", "PATH")
    assert len(plan.drops) == 1
    assert (plan.was_enabled, plan.was_active) == (True, True)
    assert any("/certs/box.crt" in note for note in plan.notes)  # it is not there


def test_exec_start_pre_is_a_drop(bus, folder):
    documented(bus, folder)
    plan = adoption.plan(UNIT, bus, BOOK)
    (line,) = plan.drops
    assert "ExecStartPre" in line and "/bin/sh" in line
    assert "seq" not in line
    assert any("waits for Tailscale" in note for note in plan.notes)


def test_a_plain_unit_has_nothing_to_drop(simple, folder):
    plan = simple()
    assert plan.blocked is None and plan.drops == ()
    (note,) = plan.notes
    assert "spare" in note
    assert plan.repo == Repo("my-app", str(folder), at_boot=True, terminal=False, voice=False)


def test_states(simple):
    plan = simple(UnitFileState="enabled-runtime", ActiveState="reloading")
    assert plan.was_enabled and plan.was_active and not plan.repo.at_boot
    assert any("until" in note for note in plan.notes)
    plan = simple(UnitFileState="disabled", ActiveState="failed")
    assert not plan.was_enabled and not plan.was_active and not plan.repo.at_boot


def test_slug_avoids_the_listed_ones(simple, tmp_path):
    book = Book(MachineSettings(), (Repo("my-app", str(tmp_path / "else")),))
    assert simple(book=book).repo.slug == "my-app-2"


# -- flags ------------------------------------------------------------------


def test_unknown_flag_blocks(simple):
    plan = simple("--fancy=" + SECRET, "--terminal")
    assert "--fancy" in plan.blocked
    assert SECRET not in plan.blocked


def test_bad_flag_value_blocks_without_showing_it(simple, capfd):
    plan = simple("--port", SECRET)
    assert "--port" in plan.blocked and SECRET not in plan.blocked
    assert simple("--help").blocked
    assert capfd.readouterr() == ("", "")


def test_managed_blocks(simple):
    assert "manager" in simple("--managed", "my-app").blocked


def test_every_serve_flag_has_a_place_or_is_known():
    serve = cli.serve_parser(cli.build_parser())
    known = adoption._PLACED | adoption._HARMLESS | {"managed"}
    assert {action.dest for action in serve._actions} == known


def test_a_serve_flag_added_later_blocks(simple, monkeypatch):
    build = cli.build_parser

    def newer():
        parser = build()
        serve = cli.serve_parser(parser)
        serve.add_argument("--read-only", action="store_true")
        return parser

    monkeypatch.setattr(cli, "build_parser", newer)
    assert "--read-only" in simple("--read-only").blocked
    assert simple().blocked is None


@pytest.mark.parametrize("flags", [["--tester"], ["--probe"], ["--voice"]])
def test_flags_serve_refuses_block(simple, flags):
    assert flags[0] in simple(*flags).blocked


def test_abbreviated_flags_are_understood(simple):
    assert simple("--term").repo.terminal is True


def test_port_flags_become_the_repos_ports(simple):
    assert simple("--port", "8001", "--preview-port", "8005").ports == (8001, 8005)
    assert simple("--port", "8001").ports == (8001, 7328)


@pytest.mark.parametrize("flags", [
    ["--port", "0"], ["--port", "70000"], ["--port", "7328"], ["--port", "7307"]])
def test_unusable_ports_block(simple, flags):
    assert "port" in simple(*flags).blocked


def noted(plan, *words):
    assert plan.blocked is None
    return [note for note in plan.notes if all(word in note for word in words)]


def test_ports_that_could_move_until_now_are_noted(simple):
    shared = ("--host", "0.0.0.0")
    assert len(noted(simple(), "spare")) == 1
    assert len(noted(simple(*shared), "spare")) == 1
    fixed = [
        ("--port", "7327"), ("--preview-port", "7328"), (*shared, "--tester"),
        (*shared, "--probe"),
        (*shared, "--tls-cert", "/a", "--tls-key", "/b", "--allowed-host", "x"),
    ]
    for flags in fixed:
        assert not noted(simple(*flags), "spare"), flags


def test_typed_ports_that_will_be_written_are_noted(simple):
    assert len(noted(simple("--port", "8001"), "8001", "7328", "config.json")) == 1
    assert not noted(simple("--port", "7327"), "config.json")


def test_only_login_links_that_leave_the_journal_are_noted(simple):
    """No serve writes the owner's there; one by hand writes the others."""
    for flag in ("--tester", "--probe"):
        assert len(noted(simple("--host", "0.0.0.0", flag), "login links", "journal")) == 1
    assert not noted(simple("--host", "0.0.0.0"), "journal")
    assert not noted(simple(), "journal")


def test_unusable_configured_ports_block(simple, folder):
    stored = folder / ".eyeball" / "config.json"
    stored.write_text('{"port": "7317"}')
    assert "port" in simple().blocked
    stored.write_text("[")
    assert "config.json" in simple().blocked


def test_ports_of_another_listed_repo_are_noted(simple, tmp_path):
    set_up(tmp_path / "website", 7327)
    book = Book(MachineSettings(), (Repo("website", str(tmp_path / "website")),))
    assert any("7327" in note and "website" in note for note in simple(book=book).notes)


def test_a_missing_no_window_is_noted(simple):
    plan = simple(start=(EXE, "serve"))
    assert any("window" in note for note in plan.notes)


# -- how the unit starts eyeball --------------------------------------------


@pytest.mark.parametrize("start", [
    ("/usr/bin/env", "eyeball", "serve", "--no-window"),
    ("/usr/bin/python3", "-u", "-m", "eyeball.cli", "serve", "--no-window"),
])
def test_other_ways_to_start(simple, start):
    plan = simple(start=start)
    assert plan.blocked is None and plan.drops == ()
    assert any("installation" in note for note in plan.notes)


def test_uv_run_has_an_environment_of_its_own(simple):
    plan = simple(start=("/usr/bin/uv", "run", "eyeball", "serve", "--no-window"))
    assert plan.blocked is None
    assert any("uv run" in line for line in plan.drops)
    plan = simple(start=("/usr/bin/uv", "run", "eyeball", "serve"),
                  Environment=["UV_ENV_FILE=/srv/x.env"])
    assert "UV_ENV_FILE" in plan.blocked


def test_env_assignments_are_carried_over(simple):
    plan = simple(start=("/usr/bin/env", "TOKEN=" + SECRET, "eyeball", "serve", "--no-window"),
                  Environment=["TOKEN=old"])
    assert plan.repo.env == {"TOKEN": SECRET}


@pytest.mark.parametrize("start", [
    ("/usr/bin/uv", "run", f"--env-file={SECRET}", "eyeball", "serve"),
    ("/usr/bin/uv", "--directory", SECRET, "run", "eyeball", "serve"),
    ("/usr/bin/env", "A=1", "uv", "run", "--frozen", "eyeball", "serve"),
])
def test_uv_options_are_the_reason(simple, start):
    plan = simple(start=start)
    assert "uv's own options" in plan.blocked and SECRET not in plan.blocked


@pytest.mark.parametrize("start", [
    ("/bin/sh", "-c", f"KEY={SECRET} eyeball serve"),
    ("/usr/bin/env", "-i", "eyeball", "serve"),
    ("/usr/bin/uv", "run", "--directory", "/srv/x", "eyeball", "serve"),
])
def test_wrappers_block(simple, start):
    plan = simple(start=start)
    assert start[0] in plan.blocked and SECRET not in plan.blocked


def test_several_commands_block(simple):
    assert "ExecStart" in simple(ExecStart=[command(EXE, "serve")] * 2).blocked


@pytest.mark.parametrize("changes", [
    {"User": "someone"}, {"Type": "notify"}, {"Type": "forking"}, {"Type": "oneshot"},
    {"LoadState": "not-found"}, {"NeedDaemonReload": True},
    {"ExecStart": [command(EXE, "serve", flags=["via-shell"])]},
    {"text": "[Service]\nDynamicUser=yes\n"}, {"text": "[Service]\nRootDirectory=/srv\n"},
    {"text": "[Service]\nExecSearchPath=/srv/bin\n"},
])
def test_units_that_mean_something_else_block(simple, changes):
    assert simple(**changes).blocked


def test_type_exec_is_fine(simple):
    assert simple(Type="exec").blocked is None


def test_strange_units_never_raise(bus):
    bus.add("odd.service", EXE, "serve")["Environment"] = [None]
    for name in ("odd.service", "eyeball@.service", "--help", "", "a\nb.service", "x.timer"):
        plan = adoption.plan(name, bus, BOOK)
        assert plan.blocked and plan.unit == name


def test_garbage_from_the_bus_blocks():
    def run(argv, **options):
        return subprocess.CompletedProcess(argv, 0, f"not json {SECRET}", "")

    plan = adoption.plan("my-app.service", run, BOOK)
    assert plan.blocked and SECRET not in plan.blocked


def test_no_busctl_blocks():
    def run(argv, **options):
        raise FileNotFoundError(2, "No such file or directory")

    assert "busctl" in adoption.plan("my-app.service", run, BOOK).blocked
    with pytest.raises(runner.RunnerError):
        adoption.find_units(run)


# -- a system without a bus of the user's own ---------------------------------


class NoBus(Bus):
    """Debian without the package dbus-user-session: busctl reaches nothing,
    systemctl has a way of its own. In the words of systemd 257."""

    reason = "Failed to connect to user scope bus via local transport: No such file or directory"

    @staticmethod
    def quoted(words):
        return " ".join(w if w.isascii() and not set(" \t\"'$\\") & set(w) else '"' + "".join(
            f"\\{c}" if c in '"$\\' else c for c in w) + '"' for w in words)

    def __call__(self, argv, **options):
        self.calls.append(argv)
        assert options["timeout"]
        if argv[0] == "busctl":
            return subprocess.CompletedProcess(argv, 1, "", self.reason)
        assert argv[:2] == ["systemctl", "--user"]
        if argv[2] == "list-units":
            assert "--all" in argv and "--plain" in argv and "--type=service" in argv
            lines = [f"{name}   loaded active running  Some words"
                     for name in self.units if name not in self.unloaded]
        else:
            assert argv[2] == "show"
            asked = [argv[i + 1] for i, word in enumerate(argv) if word == "-p"]
            if argv[-1] in ("UnitPath", "Environment"):
                values = {"Environment": self.quoted(self.environment),
                          "UnitPath": self.quoted(["/nowhere", str(self.dir)])}
                lines = [f"{key}={values[key]}" for key in asked]
            else:
                lines = self._shown(argv[-1], asked)
        return subprocess.CompletedProcess(argv, 0, "\n".join(lines) + "\n", "")

    def _shown(self, name, asked):
        if name in self.broken:
            raise self.broken[name]
        unit, lines = self.units[name], []
        for key in asked:
            if key == "ExecStart":
                lines += [f"ExecStart={{ path={c[0]} ; argv[]={' '.join(c[1])} ; ignore_errors=no "
                          "; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }"
                          for c in unit[key]]
            elif key == "EnvironmentFiles":
                lines += [f"{key}={path} (ignore_errors={'yes' if optional else 'no'})"
                          for path, optional in unit[key]]
            elif key in ("Environment", "UnsetEnvironment"):
                lines += [f"{key}={self.quoted(unit[key])}"] if unit[key] else []
            else:  # an empty one is left out
                lines += [f"{key}={unit[key]}"] if unit[key] else []
        return lines


@pytest.mark.parametrize("home", ["me", "my home"])
@pytest.mark.parametrize("kind", [Bus, NoBus])
def test_services_are_found_with_and_without_a_bus(tmp_path, folder, kind, home):
    (tmp_path / home).mkdir()
    bus = kind(tmp_path / home)
    values = folder.parent / "words.env"
    values.write_text("WHAT=serve\n")
    bus.add("plain.service", EXE, "serve", "--no-window")
    bus.add("shell.service", "/bin/bash", "-c", f"cd '/a b' && {EXE} serve")
    bus.add("words.service", EXE, "$WHAT", EnvironmentFiles=[["/nowhere", True], [str(values), False]])
    bus.add("own.service", EXE, "$WHAT", Environment=['A=two "words" $x', "WHAT=serve"])
    bus.add("unset.service", EXE, "$WHAT", Environment=["WHAT=serve"], UnsetEnvironment=["WHAT"])
    bus.add("sleeping.service", EXE, "serve", ActiveState="inactive", UnitFileState="disabled")
    bus.unloaded.add("sleeping.service")
    bus.add("faulty.service", LoadState="bad-setting", text="[Service]\nExecStart=eyeball\n")
    bus.add("other.service", "/usr/bin/other", "serve")
    bus.add(runner.MANAGER_UNIT, EXE, "manager", text=f"{runner.MARKER}\n[Service]\n")
    bus.add("eyeball-strange.service", EXE, "serve")
    bus.broken["eyeball-strange.service"] = subprocess.TimeoutExpired("x", 10)
    assert adoption.find_units(bus) == [
        "eyeball-strange.service", "faulty.service", "own.service", "plain.service",
        "shell.service", "sleeping.service", "words.service"]
    assert adoption.unit_state("plain.service", bus) == ("active", "enabled")
    assert adoption.unit_state("sleeping.service", bus) == ("inactive", "disabled")


@pytest.mark.parametrize("reason", [  # the second as systemd 252 says it
    NoBus.reason, "Failed to connect to bus: No such file or directory"])
def test_moving_a_service_needs_the_bus_and_says_how_to_get_it(tmp_path, folder, reason):
    """systemctl does not show where one argument ends and the next begins."""
    bus = NoBus(tmp_path)
    bus.reason = reason
    bus.add("my-app.service", EXE, "serve", WorkingDirectory=str(folder))
    blocked = adoption.plan("my-app.service", bus, BOOK).blocked
    assert "sudo apt install dbus-user-session" in blocked and "restart the computer" in blocked


def test_without_a_systemd_of_the_user_nothing_is_said_about_the_bus(tmp_path):
    def run(argv, **options):
        return subprocess.CompletedProcess(argv, 1, "", "Failed to connect to bus: No such file or directory")

    with pytest.raises(runner.RunnerError) as raised:
        adoption.find_units(run)
    assert str(raised.value) == "Failed to connect to bus: No such file or directory"


def test_a_state_that_systemctl_does_not_tell_is_an_error(tmp_path):
    bus = NoBus(tmp_path)
    bus.add("plain.service", EXE, "serve", ActiveState="")
    with pytest.raises(runner.RunnerError):
        adoption.unit_state("plain.service", bus)


# -- variables in the command -----------------------------------------------


def test_variables_expand_as_systemd_does():
    env = {"ONE": "'one'", "TWO": "'two two' too", "E": "", "B": r"a\ b x\"y"}

    def expand(*args):
        return userunits.expand(list(args), env)

    # systemd.service(5), "Command lines"
    assert expand("${ONE}", "${TWO}", "${E}") == ["'one'", "'two two' too", ""]
    assert expand("$ONE", "$TWO", "$E") == ["one", "two two", "too"]
    assert expand("$B") == ["a b", 'x"y']
    assert expand("x$ONE", "$ONE/x", "$GONE", "a${GONE}b") == ["x$ONE", "ab"]
    assert expand("$$ONE", "a$$b", "${ONE", "--host=${E}1") == ["$ONE", "a$b", "${ONE", "--host=1"]


def test_colon_prefix_keeps_variables_as_text(simple):
    plan = simple(ExecStart=[command(EXE, "serve", "$FLAGS", flags=["no-env-expand"])],
                  Environment=["FLAGS=--terminal"])
    assert plan.blocked


def test_variables_of_the_user_manager_are_known(simple, bus):
    bus.environment.append("WHERE=0.0.0.0")
    plan = simple("--host", "${WHERE}")
    assert plan.repo.network == Network("0.0.0.0")
    assert "WHERE" not in plan.env_names


@pytest.mark.parametrize("name", ["CREDENTIALS_DIRECTORY", "RUNTIME_DIRECTORY",
                                  "STATE_DIRECTORY", "INVOCATION_ID"])
def test_variables_systemd_sets_at_the_start_block(simple, bus, name):
    lan = ("--host", "0.0.0.0", "--tls-cert")
    assert name in simple(*lan, f"${{{name}}}/box.crt").blocked
    assert name in simple(f"${name}").blocked
    assert name in simple(Environment=[f"WHERE=${{{name}}}/x"]).blocked
    bus.environment.append(f"{name}=/of/the/user/manager")
    assert name in simple(*lan, f"${{{name}}}/box.crt").blocked
    # The unit's own value wins over systemd's, and a doubled dollar is text.
    assert simple(*lan, f"${{{name}}}/box.crt", Environment=[f"{name}=/srv"]).blocked is None
    assert simple(*lan, f"/srv/$${name}.crt").blocked is None


def test_a_credentials_folder_systemd_filled_in_blocks(simple):
    path = "/run/user/1000/credentials/my-app.service/key"  # from %d
    assert "CREDENTIALS_DIRECTORY" in simple(Environment=[f"KEY_FILE={path}"]).blocked
    assert "CREDENTIALS_DIRECTORY" in simple("--host", "0.0.0.0", "--tls-key", path).blocked


# -- the environment --------------------------------------------------------


def test_path_and_shell_are_kept_only_when_different_from_the_managers(simple):
    same = ["PATH=/opt/bin:/usr/bin", "SHELL=/bin/bash"]
    runner.write_service_env("/opt/bin:/usr/bin")
    assert simple(Environment=same).env_names == ()
    other = simple(Environment=["PATH=/usr/bin", "SHELL=/bin/zsh"])
    assert other.repo.env == {"PATH": "/usr/bin", "SHELL": "/bin/zsh"}


def test_a_path_the_unit_does_not_set_is_noted(simple):
    runner.write_service_env("/opt/bin:/usr/bin")
    plan = simple()
    assert plan.env_names == ()
    assert any("PATH" in note for note in plan.notes)


def test_environment_file_values_win_over_environment_lines(simple, tmp_path):
    first, second = tmp_path / "1.env", tmp_path / "2.env"
    first.write_text("A=file\nB='first one'\n# C=no\n")
    second.write_text('B="second\\"s"\nexport D=1\n')
    plan = simple(Environment=["A=line", "L=line"],
                  EnvironmentFiles=[[str(first), False], [str(second), False]])
    assert plan.repo.env == {"A": "file", "B": 'second"s', "L": "line"}


def test_missing_environment_file(simple, tmp_path):
    gone = str(tmp_path / "gone.env")
    assert simple(EnvironmentFiles=[[gone, True]]).blocked is None
    assert gone in simple(EnvironmentFiles=[[gone, False]]).blocked


def test_environment_files_that_cannot_be_told_block(simple, tmp_path):
    bad = tmp_path / "bad.env"
    bad.write_bytes(b"A=\xff")
    for path in (bad, tmp_path / "*.env"):
        assert simple(EnvironmentFiles=[[str(path), True]]).blocked


def test_unset_and_passed_variables_are_drops(simple):
    plan = simple(Environment=["A=1", "B=2", "C=3"], PassEnvironment=["DISPLAY"],
                  UnsetEnvironment=["A", "B=" + SECRET, "C=3"])
    assert plan.repo.env == {"B": "2"}
    assert any("UnsetEnvironment" in d and "A, B, C" in d for d in plan.drops)
    assert any("PassEnvironment" in d and "DISPLAY" in d for d in plan.drops)
    assert SECRET not in str(plan.drops)


def test_another_home_or_config_folder_blocks(simple, tmp_path):
    for name in ("HOME", "XDG_CONFIG_HOME"):
        plan = simple(Environment=[f"{name}={tmp_path / 'elsewhere'}"])
        assert name in plan.blocked
        plan = simple(Environment=[f"{name}={os.environ[name]}"])
        assert plan.blocked is None and plan.env_names == () and len(plan.notes) == 1


def test_unsetting_the_config_folder_blocks(simple, bus):
    bus.environment.append("XDG_CONFIG_HOME=" + os.environ["XDG_CONFIG_HOME"])
    assert "XDG_CONFIG_HOME" in simple(UnsetEnvironment=["XDG_CONFIG_HOME"]).blocked


def test_variables_read_only_at_start_are_noted(simple):
    plan = simple(Environment=["PYTHONPATH=/srv/lib"])
    assert plan.env_names == ("PYTHONPATH",)
    assert any("PYTHONPATH" in note for note in plan.notes)


# -- the folder -------------------------------------------------------------


def test_folder_missing_or_not_set_up_blocks(simple, tmp_path):
    assert "does not exist" in simple(WorkingDirectory=str(tmp_path / "gone")).blocked
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "not set up" in simple(WorkingDirectory=str(empty)).blocked


def test_no_working_directory_blocks(simple):
    set_up(Path(os.environ["HOME"]))  # even if a repo would be found there
    for value in ("", "!" + os.environ["HOME"], "~", os.environ["HOME"]):
        assert "folder" in simple(WorkingDirectory=value).blocked


def test_a_folder_inside_the_repo_means_the_repo(simple, folder):
    inside = folder / "web"
    inside.mkdir()
    for mark in ("", "!", "-"):
        assert simple(WorkingDirectory=f"{mark}{inside}").repo.path == str(folder)


def test_repo_already_listed_blocks(simple, folder, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(folder)
    for path in (folder, link):
        book = Book(MachineSettings(), (Repo("mine", str(path)),))
        assert "already" in simple(book=book).blocked


# -- the network ------------------------------------------------------------


def test_network_equal_to_the_machines_is_none(bus, folder):
    documented(bus, folder)
    machine = Book(MachineSettings(network=TLS), ())
    assert adoption.plan(UNIT, bus, machine).repo.network is None


def test_loopback_unit_on_a_shared_machine_keeps_to_itself(simple):
    plan = simple(book=Book(MachineSettings(network=TLS, terminal=True), ()))
    assert plan.repo.network == Network()
    assert plan.repo.terminal is False


def test_certificate_from_the_repos_config(simple, folder):
    stored = folder / ".eyeball" / "config.json"
    data = json.loads(stored.read_text())
    stored.write_text(json.dumps({**data, "tls_cert": "tls/box.crt", "tls_key": "~/box.key"}))
    plan = simple("--host", "0.0.0.0", "--allowed-host", "my-box.example.ts.net")
    assert plan.repo.network == Network(
        "0.0.0.0", ("my-box.example.ts.net",),
        str(folder / "tls/box.crt"), os.environ["HOME"] + "/box.key")
    stored.write_text(json.dumps({**data, "tls_cert": 5}))
    assert "tls_cert" in simple().blocked


def test_relative_certificate_is_found_from_the_units_folder(simple, folder):
    (folder / "web").mkdir()
    plan = simple("--host", "0.0.0.0", "--tls-cert", "a.crt", "--tls-key", "a.key",
                  WorkingDirectory=str(folder / "web"))
    assert plan.repo.network.tls_cert == str(folder / "web" / "a.crt")


def test_a_network_that_is_refused_today_is_a_note(simple, monkeypatch):
    def check(value):
        raise network.OutOfDate("the certificate expired on 2026-01-01")

    monkeypatch.setattr(network, "check", check)
    plan = simple()
    assert plan.blocked is None and plan.drops == ()
    assert any("expired on 2026-01-01" in note for note in plan.notes)


def test_https_on_loopback_blocks(simple, folder):
    assert "https" in simple("--tls-cert", "/a", "--tls-key", "/b").blocked
    stored = folder / ".eyeball" / "config.json"
    stored.write_text(json.dumps({"tls_cert": "/a", "tls_key": "/b"}))
    assert "https" in simple().blocked


# -- what the manager's unit does not have ----------------------------------


@pytest.mark.parametrize("wait, said", [
    (("/bin/sh", "-c", WAIT), True),
    (("/bin/sh", "-c", "until /usr/bin/tailscale ip -4; do sleep 1; done"), True),
    (("/usr/bin/tailscale", "wait"), True),
    (("/usr/bin/tailscale", "serve", "--bg", "7327"), False),
    (("/bin/sh", "-c", "while ! tailscale ip; do sleep 1; done; tailscale serve 80"), False),
    (("/bin/sh", "-c", "tailscale ip -4 > /srv/address"), False),
])
def test_only_a_wait_for_the_address_is_called_one(bus, folder, wait, said):
    documented(bus, folder, ExecStartPre=[command(*wait)])
    plan = adoption.plan(UNIT, bus, BOOK)
    assert len(plan.drops) == 1
    assert bool(noted(plan, "waits for Tailscale")) is said


def test_no_wait_is_promised_where_there_is_none(simple):
    wait = {"ExecStartPre": [command("/bin/sh", "-c", WAIT)]}
    assert not noted(simple(**wait), "waits for Tailscale")
    assert not noted(simple("--host", "0.0.0.0", **wait), "waits for Tailscale")
    assert noted(simple("--host", "100.64.0.7", **wait), "waits for Tailscale")


def test_a_link_made_by_hand_that_starts_it_at_boot_is_noted(simple):
    plan = simple(UnitFileState="static")
    assert plan.repo.at_boot is False
    assert noted(plan, "start with the machine")
    assert not noted(simple(UnitFileState="static", WantedBy=[]), "start with the machine")
    assert not noted(simple(), "start with the machine")


def test_settings_count_by_their_final_value(simple, tmp_path):
    more = tmp_path / "my-app.service.d" / "more.conf"
    more.parent.mkdir()
    more.write_text("[Service]\nTimeoutStopSec=45\nUMask=0077\nIPAddressDeny=10.0.0.0/8\n")
    plan = simple(DropInPaths=[str(more)], text="""\
[Unit]
StartLimitIntervalSec=30
StartLimitInterval=0
StartLimitBurst=3
[Service]
TimeoutStopSec=90
UMask=0022
IPAddressDeny=192.0.2.0/24
PrivateTmp=yes
PrivateTmp=no
""")
    assert [line.partition(": ")[0] for line in plan.drops] == [
        str(more), "UMask=0077", "IPAddressDeny=192.0.2.0/24", "IPAddressDeny=10.0.0.0/8"]


def test_an_old_spelling_counts_as_the_new_one(simple):
    assert simple(text="[Service]\nStartLimitInterval=0\n").drops == ()
    (line,) = simple(text="[Unit]\nStartLimitInterval=30\n").drops
    assert line.startswith("StartLimitIntervalSec=30:")


@pytest.mark.parametrize("key", ["ExecStartPost", "ExecStop", "ExecStopPost", "ExecReload",
                                 "ExecCondition"])
def test_other_exec_lines_are_drops(simple, key):
    (line,) = simple(**{key: [command("/usr/bin/curl", "-H", SECRET)]}).drops
    assert key in line and "/usr/bin/curl" in line and SECRET not in line


def test_restart_and_kill_mode_are_drops(simple):
    plan = simple(Restart="always", RestartUSec=100_000, KillMode="control-group")
    assert [line.partition(":")[0] for line in plan.drops] == [
        "Restart=always", "RestartSec=0.1", "KillMode=control-group"]
    assert [line.partition(":")[0] for line in simple(Restart="no", RestartUSec=100_000).drops] == [
        "Restart=no"]


def test_ignored_failures_are_a_drop(simple):
    plan = simple(ExecStart=[command(EXE, "serve", "--no-window", flags=["ignore-failure"])])
    assert plan.blocked is None and len(plan.drops) == 1


def test_other_settings_in_the_unit_file_are_drops(simple):
    plan = simple(text=f"""\
[Unit]
After=network-online.target my-db.service
Wants=my-db.service
ConditionPathExists=/{SECRET}
[Service]
LimitNOFILE=4096
MemoryMax=\\
# a comment inside a value
  2G
IPAddressDeny=any
Nice=5
Nice=
SetCredential=api:{SECRET}
X-Mine=1
StandardOutput=journal
TimeoutStopSec=45
""")
    assert plan.blocked is None
    assert [line.partition(":")[0] for line in plan.drops] == [
        "After=my-db.service", "Wants=my-db.service", "ConditionPathExists",
        "LimitNOFILE=4096", "MemoryMax=2G", "IPAddressDeny=any", "SetCredential"]
    assert SECRET not in str(plan.drops)


def test_drop_in_files_are_drops_and_read(simple, tmp_path):
    own = tmp_path / "my-app.service.d" / "more.conf"
    general = tmp_path / "service.d" / "10-all.conf"  # systemd gives it to ours too
    for path, text in ((own, "UMask=0077"), (general, "Nice=3")):
        path.parent.mkdir()
        path.write_text(f"[Service]\n{text}\n")
    drops = simple(DropInPaths=[str(own), str(general)]).drops
    assert len(drops) == 2
    assert any(str(own) in line for line in drops) and any("UMask=0077" in d for d in drops)


def test_what_else_starts_it_is_a_drop(simple):
    plan = simple(WantedBy=["default.target", "graphical-session.target"],
                  TriggeredBy=["my-app.timer"])
    assert any("graphical-session.target" in line for line in plan.drops)
    assert any("my-app.timer" in line for line in plan.drops)


def test_a_missing_unit_file_blocks(simple, bus, tmp_path):
    assert "unit file" in simple(FragmentPath=str(tmp_path / "gone.service")).blocked
    assert "unit file" in simple(FragmentPath="").blocked


# -- showing it -------------------------------------------------------------


def test_plan_as_json_has_no_env_values(bus, folder):
    documented(bus, folder)
    plan = adoption.plan(UNIT, bus, BOOK)
    assert plan.repo.env["API_TOKEN"] == SECRET
    shown = plan.as_json()
    assert SECRET not in json.dumps(shown) and SECRET not in repr(plan)
    assert "env" not in shown["repo"]
    assert shown["env_names"] == ["API_TOKEN", "PATH"]
    assert shown["repo"]["network"]["host"] == "0.0.0.0"
    assert shown["ports"] == [7327, 7328]


def test_common_network_needs_all_units_to_agree(simple):
    base = simple()
    first = replace(base, repo=replace(base.repo, network=TLS))
    other = replace(base, repo=replace(base.repo, network=Network("0.0.0.0")))
    blocked = replace(other, blocked="because")
    assert adoption.common_network([first, first, blocked]) == TLS
    assert adoption.common_network([first, other]) is None
    assert adoption.common_network([first, base]) is None  # one has the machine's
    assert adoption.common_network([base]) is None
    assert adoption.common_network([blocked]) is None
    assert adoption.common_network([]) is None


def test_validation_errors_are_reasons(simple, monkeypatch):
    def refuse(self, path):
        raise ValidationError("you cannot write to it")

    monkeypatch.setattr(adoption.RepoBook, "check_folder", refuse)
    assert simple().blocked == "you cannot write to it"


# -- what disabling it would lose --------------------------------------------


def enabled(bus, folder, install, *links, name="my-app.service", file=None, kind="enabled"):
    """The plan of a unit with this [Install] section and just these links."""
    bus.add(name, EXE, "serve", "--no-window", WorkingDirectory=str(folder), UnitFileState=kind,
            text=f"[Service]\n[Install]\n{install}\n", path=bus.dir / (file or name))
    (bus.links(kind) / "default.target.wants" / name).unlink()
    for link in links:
        bus.link(link, name, kind)
    return adoption.plan(name, bus, BOOK)


@pytest.mark.parametrize("install,links", [
    ("WantedBy=default.target", ["default.target.wants/my-app.service"]),
    ("WantedBy=a.target\nWantedBy=\nWantedBy=b.target c.target\nRequiredBy=d.target\n"
     "UpheldBy=e.target\nAlias=web.service",
     ["b.target.wants/my-app.service", "c.target.wants/my-app.service",
      "d.target.requires/my-app.service", "e.target.upholds/my-app.service", "web.service"]),
    ("WantedBy=%N.target %p-%u.target 100%%.target",
     ["my-app.target.wants/my-app.service", "my-app-me.target.wants/my-app.service",
      "100%.target.wants/my-app.service"]),
])
@pytest.mark.parametrize("kind", ["enabled", "enabled-runtime"])
def test_a_unit_enabled_as_it_says_is_not_blocked(
        bus, folder, monkeypatch, install, links, kind):
    monkeypatch.setattr(adoption.getpass, "getuser", lambda: "me")
    assert enabled(bus, folder, install, *links, kind=kind).blocked is None


def test_a_template_instance_enabled_as_it_says_is_not_blocked(bus, folder):
    """DefaultInstance only names the instance that enabling the template
    itself makes; the links of other instances are theirs."""
    name, file = "eyeball@my-app.service", "eyeball@.service"
    install = ("WantedBy=default.target %i.target\nAlias=web@.service\n"
               "DefaultInstance=my-app")
    bus.add("eyeball@website.service", EXE, "serve", path=bus.dir / file)
    plan = enabled(
        bus, folder, install, f"default.target.wants/{name}", f"my-app.target.wants/{name}",
        "web@my-app.service", name=name, file=file)
    assert plan.blocked is None


@pytest.mark.parametrize("install,links,named", [
    ("", ["default.target.wants/my-app.service"], "default.target.wants/my-app.service"),
    ("WantedBy=default.target", [
        "default.target.wants/my-app.service", "graphical-session.target.wants/my-app.service"],
     "graphical-session.target.wants/my-app.service"),
    ("WantedBy=default.target", ["default.target.wants/my-app.service", "web.service"],
     "web.service"),
    ("WantedBy=default.target", ["default.target.wants/my-app.service",
                                 "x.target.requires/web.service"], "x.target.requires"),
    ("WantedBy=default.target other.target", ["default.target.wants/my-app.service"],
     "other.target.wants/my-app.service"),
    ("WantedBy=default.target", [], "default.target.wants/my-app.service"),
    ("WantedBy=default.target %b.target", ["default.target.wants/my-app.service"], "%b"),
    ("WantedBy=default.target\nAlso=other.service", ["default.target.wants/my-app.service"],
     "other.service"),
])
def test_links_that_enabling_would_not_make_again_block(bus, folder, install, links, named):
    blocked = enabled(bus, folder, install, *links).blocked
    assert blocked is not None and named in blocked


def test_a_hand_made_link_to_a_template_instance_blocks(bus, folder):
    name = "eyeball@my-app.service"
    plan = enabled(bus, folder, "WantedBy=default.target", f"default.target.wants/{name}",
                   f"timers.target.wants/{name}", name=name, file="eyeball@.service")
    assert f"timers.target.wants/{name}" in plan.blocked


def test_enabled_both_for_good_and_until_the_restart_blocks(bus, folder):
    link = "default.target.wants/my-app.service"
    enabled(bus, folder, "WantedBy=default.target", link)
    bus.link(link, "my-app.service", "enabled-runtime")
    assert link in adoption.plan("my-app.service", bus, BOOK).blocked


def test_links_of_a_unit_that_is_not_enabled_do_not_matter(bus, folder):
    enabled(bus, folder, "")
    bus.units["my-app.service"]["UnitFileState"] = "static"
    assert adoption.plan("my-app.service", bus, BOOK).blocked is None


def test_an_install_section_in_an_extra_file_counts(bus, folder, tmp_path):
    extra = tmp_path / "my-app.service.d" / "more.conf"
    extra.parent.mkdir()
    extra.write_text("[Install]\nWantedBy=more.target\n")
    enabled(bus, folder, "WantedBy=default.target", "default.target.wants/my-app.service")
    bus.units["my-app.service"]["DropInPaths"] = [str(extra)]
    assert "more.target.wants" in adoption.plan("my-app.service", bus, BOOK).blocked
    bus.link("more.target.wants/my-app.service", "my-app.service")
    assert adoption.plan("my-app.service", bus, BOOK).blocked is None
