import json
import os
import pwd
import shlex
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from eyeball import runner, supervisor
from eyeball.runner import DetachedRunner, RunnerError, SystemdRunner
from eyeball.supervisor import process_signature
from eyeball.termlock import config_dir

UNIT = "eyeball-repo@my-app.service"
EXE = "/opt/eyeball/bin/eyeball"
FORBIDDEN = {"systemctl", "loginctl", "journalctl", "busctl"}


class Processes:
    """What the tests may signal, and what was signalled."""

    def __init__(self):
        self.spawned = []  # every Popen made while the guard is on
        self.others = set()  # pids started for a test by something it started
        self.signals = []


@pytest.fixture(autouse=True)
def processes(monkeypatch, tmp_path):
    """No real systemd, no real state folder, and no signal to a stranger."""
    seen = Processes()
    real_popen, real_kill = subprocess.Popen, os.kill

    class Popen(real_popen):
        def __init__(self, args, *rest, **kwargs):
            program = args if isinstance(args, (str, bytes)) else args[0]
            if Path(os.fsdecode(program)).name in FORBIDDEN:
                pytest.fail(f"a test reached the real {program}")
            super().__init__(args, *rest, **kwargs)
            seen.spawned.append(self)

    def kill(pid, number):
        if pid not in seen.others | {p.pid for p in seen.spawned}:
            pytest.fail(f"signal {number} to {pid}, which no test started")
        seen.signals.append((pid, number))
        real_kill(pid, number)

    def group(*args):
        pytest.fail("a process group was signalled")

    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(os, "killpg", group)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(runner, "_STOP_GRACE", 5.0)
    monkeypatch.setattr(runner, "_POLL", 0.01)
    yield seen
    for process in seen.spawned:
        if process.poll() is None:
            process.kill()
        process.wait()
    runner._children.clear()


class FakeRun:
    """Stands for subprocess.run: records each argv and answers from `answers`,
    keyed by a word of the command; anything else succeeds silently."""

    def __init__(self, **answers):
        self.calls = []
        self.options = []
        self.answers = {key.replace("_", "-"): value for key, value in answers.items()}

    def __call__(self, argv, **options):
        self.calls.append(argv)
        self.options.append(options)
        for word, answer in self.answers.items():
            if word in argv:
                if isinstance(answer, Exception):
                    raise answer
                code, out, err = answer
                return subprocess.CompletedProcess(argv, code, out, err)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def said(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]


def systemd(tmp_path, exe=EXE, **answers):
    run = FakeRun(**answers)
    return SystemdRunner(run=run, unit_dir=tmp_path / "units", exe=exe), run


def template(tmp_path):
    return tmp_path / "units" / "eyeball-repo@.service"


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def until(check, seconds=5):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.01)


def test_the_guard_stops_a_forgotten_fake():
    with pytest.raises(pytest.fail.Exception, match="real systemctl"):
        SystemdRunner().state("my-app")


# -- systemd ---------------------------------------------------------------


def test_start_stop_and_boot_map_to_systemctl(tmp_path):
    repos, run = systemd(tmp_path, show_user=(0, "Linger=yes\n", ""))
    assert repos.boot_supported is True
    repos.start("my-app")
    repos.stop("my-app")
    repos.restart("my-app")
    assert repos.set_boot("my-app", True) is None
    assert repos.set_boot("my-app", False) is None
    assert run.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "reset-failed", UNIT],
        ["systemctl", "--user", "start", UNIT],
        ["systemctl", "--user", "stop", UNIT],
        ["systemctl", "--user", "reset-failed", UNIT],
        ["systemctl", "--user", "restart", UNIT],
        ["systemctl", "--user", "enable", UNIT],
        ["loginctl", "show-user", str(os.getuid()), "-p", "Linger"],
        ["systemctl", "--user", "disable", UNIT],
    ]


def test_every_command_has_a_timeout_and_no_shell(tmp_path):
    repos, run = systemd(tmp_path)
    repos.start("my-app")
    repos.stop("my-app")
    repos.state("my-app")
    repos.log_tail("my-app")
    for argv, options in zip(run.calls, run.options, strict=True):
        assert options["timeout"] > 0 and not options.get("shell")
        if "stop" in argv:
            assert options["timeout"] > 45


@pytest.mark.parametrize("slug", ["", "-x", "_x", "A", "a b", "a/b", "../a", "a@b", "a\n", "a.b", "é"])
def test_a_bad_slug_never_reaches_a_command_or_a_file(tmp_path, slug):
    repos, run = systemd(tmp_path)
    for each in (repos, DetachedRunner(exe=EXE)):
        for call in (each.start, each.stop, each.restart, each.state, each.log_tail,
                     lambda s, r=each: r.set_boot(s, True)):
            with pytest.raises(RunnerError):
                call(slug)
    assert run.calls == []
    assert not (tmp_path / "units").exists() and not (tmp_path / "state").exists()


def test_the_template(tmp_path):
    repos, _ = systemd(tmp_path)
    assert repos.install_template() is True
    first, _, rest = template(tmp_path).read_text().partition("\n")
    assert first.startswith("#") and "Eyeball" in first
    assert rest == f"""\
[Unit]
Description=Eyeball dashboard for %i
After=network-online.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=%h
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-{config_dir()}/service.env
ExecStart={EXE} serve --managed %i
KillMode=process
TimeoutStopSec=45
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
"""
    assert mode(template(tmp_path)) == 0o600


def _line(tmp_path, key):
    text = template(tmp_path).read_text()
    return next(x for x in text.splitlines() if x.startswith(key + "="))


def test_template_escapes_percent_in_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "50% off \"x\""))
    systemd(tmp_path, exe="/opt/100%h/eyeball")[0].install_template()
    assert _line(tmp_path, "ExecStart") == "ExecStart=/opt/100%%h/eyeball serve --managed %i"
    # To the end of the line, with no quoting.
    assert _line(tmp_path, "EnvironmentFile") == (
        f"EnvironmentFile=-{tmp_path}/50%% off \"x\"/eyeball/service.env"
    )


@pytest.mark.parametrize("exe, command", [
    ("/a b/eyeball", '"/a b/eyeball"'),
    # systemd refuses these in the program's own place (and takes `$$` there
    # literally), so they go in as an argument.
    ('/a"b/eyeball', r'/usr/bin/env "/a\"b/eyeball"'),
    ("/a'b/eyeball", '/usr/bin/env "/a\'b/eyeball"'),
    (r"/a\b/eyeball", r'/usr/bin/env "/a\\b/eyeball"'),
    ("/a$b%/eyeball", '/usr/bin/env "/a$$b%%/eyeball"'),
])
def test_template_quotes_an_awkward_program_path(tmp_path, exe, command):
    systemd(tmp_path, exe=exe)[0].install_template()
    assert _line(tmp_path, "ExecStart") == f"ExecStart={command} serve --managed %i"


@pytest.mark.parametrize("exe", ["/a\nExecStop=/b", "/a\rb", "/a\x7fb", "/a=$b/eyeball", "eyeball", "/a\udcff"])
def test_template_refuses_a_path_it_cannot_write(tmp_path, exe):
    repos, run = systemd(tmp_path, exe=exe)
    with pytest.raises(RunnerError):
        repos.start("my-app")
    assert run.calls == [] and not template(tmp_path).exists()


def test_template_refuses_a_newline_in_the_config_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "a\nb"))
    with pytest.raises(RunnerError):
        systemd(tmp_path)[0].install_template()


def test_template_is_rewritten_only_when_it_changes(tmp_path):
    repos, run = systemd(tmp_path)
    assert repos.install_template() is True
    assert repos.install_template() is False
    assert len(run.said("daemon-reload")) == 1
    moved, run = systemd(tmp_path, exe="/new/eyeball")
    assert moved.install_template() is True
    assert len(run.said("daemon-reload")) == 1
    assert "/new/eyeball" in template(tmp_path).read_text()


class Crash(BaseException):
    """The process dies here."""


@pytest.mark.parametrize("before", [None, "/old/eyeball"])
@pytest.mark.parametrize("failure", [(1, "", "no bus"), Crash()])
def test_a_reload_that_did_not_finish_is_done_by_the_next_call(tmp_path, before, failure):
    if before:
        systemd(tmp_path, exe=before)[0].install_template()

    def run(argv, **options):
        if isinstance(failure, Crash):
            raise failure
        return subprocess.CompletedProcess(argv, *failure)

    with pytest.raises((RunnerError, Crash)):
        SystemdRunner(run=run, unit_dir=tmp_path / "units", exe=EXE).install_template()
    repos, run = systemd(tmp_path)
    repos.install_template()
    repos.install_template()
    assert len(run.said("daemon-reload")) == 1
    assert EXE in template(tmp_path).read_text()


def test_a_second_caller_waits_for_the_reload(tmp_path):
    reloading, finish, order = threading.Event(), threading.Event(), []

    def slow(argv, **options):
        if "daemon-reload" in argv:
            reloading.set()
            assert finish.wait(5)
            order.append("reloaded")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def second():
        systemd(tmp_path)[0].install_template()
        order.append("second")

    first = threading.Thread(
        target=SystemdRunner(run=slow, unit_dir=tmp_path / "units", exe=EXE).install_template
    )
    other = threading.Thread(target=second)
    first.start()
    assert reloading.wait(5)
    other.start()
    other.join(0.1)
    finish.set()
    first.join()
    other.join()
    assert order == ["reloaded", "second"]
    assert [p.name for p in (tmp_path / "units").iterdir()] == ["eyeball-repo@.service"]


@pytest.mark.parametrize("name", ["a[b]", "a*", "a?", "a\\b"])
def test_template_refuses_a_config_folder_systemd_reads_as_a_pattern(tmp_path, monkeypatch, name):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / name))
    repos, run = systemd(tmp_path)
    with pytest.raises(RunnerError, match="service.env"):
        repos.start("my-app")
    assert run.calls == [] and not template(tmp_path).exists()


@pytest.mark.parametrize("call", [
    lambda r: r.start("my-app"),
    lambda r: r.restart("my-app"),
    lambda r: r.set_boot("my-app", True),
])
def test_a_template_eyeball_did_not_write_is_left_alone(tmp_path, call):
    template(tmp_path).parent.mkdir()
    template(tmp_path).write_text("[Unit]\nDescription=mine\n")
    repos, run = systemd(tmp_path)
    with pytest.raises(RunnerError, match="eyeball-repo@.service"):
        call(repos)
    assert template(tmp_path).read_text() == "[Unit]\nDescription=mine\n"
    assert run.calls == []


def test_a_dangling_link_in_the_templates_place_is_left_alone(tmp_path):
    template(tmp_path).parent.mkdir()
    template(tmp_path).symlink_to(tmp_path / "gone")
    with pytest.raises(RunnerError, match="eyeball-repo@.service"):
        systemd(tmp_path)[0].install_template()
    assert template(tmp_path).is_symlink()


def test_other_units_are_not_touched(tmp_path):
    units = tmp_path / "units"
    units.mkdir()
    (units / "eyeball@.service").write_text("theirs")
    repos, run = systemd(tmp_path)
    repos.start("my-app")
    repos.set_boot("my-app", True)
    assert (units / "eyeball@.service").read_text() == "theirs"
    assert sorted(p.name for p in units.iterdir()) == ["eyeball-repo@.service", "eyeball@.service"]
    assert {w for c in run.calls for w in c if ".service" in w} == {UNIT}


def test_boot_without_linger_turns_it_on(tmp_path):
    repos, run = systemd(tmp_path, show_user=(0, "Linger=no\n", ""))
    assert repos.set_boot("my-app", True) is None
    assert len(run.said("loginctl", "enable-linger")) == 1


def test_boot_can_leave_linger_to_whoever_asks_the_person(tmp_path):
    repos, run = systemd(tmp_path, show_user=(0, "Linger=no\n", ""))
    assert repos.set_boot("my-app", True, linger=False) == 'loginctl enable-linger "$USER"'
    assert run.said("enable", UNIT) and not run.said("enable-linger")


@pytest.mark.parametrize("refusal", [
    (1, "", "Access denied"),
    FileNotFoundError(2, "No such file"),
    subprocess.TimeoutExpired("loginctl", 10),
])
def test_boot_without_linger_returns_the_command(tmp_path, refusal):
    repos, run = systemd(tmp_path, show_user=(0, "Linger=no\n", ""), enable_linger=refusal)
    assert repos.set_boot("my-app", True) == 'loginctl enable-linger "$USER"'
    assert run.said("enable", UNIT)


def test_no_boot_problem_when_services_start_before_a_login(tmp_path):
    repos, run = systemd(tmp_path, show_user=(0, "Linger=yes\n", ""))
    assert repos.boot_problem() is None
    assert not run.said("enable-linger")


@pytest.mark.parametrize("shown", [(0, "Linger=no\n", ""), (1, "", "no such user")])
def test_a_boot_problem_names_the_command_and_changes_nothing(tmp_path, monkeypatch, shown):
    account = pwd.getpwuid(os.getuid()).pw_name
    monkeypatch.setenv("USER", "somebody-else")
    repos, run = systemd(tmp_path, show_user=shown)
    why, command = repos.boot_problem()
    assert "logs in" in why and command == ["loginctl", "enable-linger", account]
    assert not run.said("enable-linger")


def test_a_boot_problem_of_an_account_without_a_name(tmp_path, monkeypatch):
    def nobody(uid):
        raise KeyError(uid)

    monkeypatch.setattr(pwd, "getpwuid", nobody)
    repos, _ = systemd(tmp_path, show_user=(0, "Linger=no\n", ""))
    assert repos.boot_problem()[1][-1] == str(os.getuid())


@pytest.mark.parametrize("shown,found", [
    ("LoadState=loaded\n", True), ("LoadState=not-found\n", False),
    ("LoadState=masked\n", False), ("", False)])
def test_a_service_of_the_persons_own_is_looked_for(tmp_path, shown, found):
    repos, run = systemd(tmp_path, show=(0, shown, ""))
    assert repos.has_service("transcribe") is found
    assert run.calls == [
        ["systemctl", "--user", "show", "-p", "LoadState", "transcribe.service"]]


@pytest.mark.parametrize("shown,command", [
    ((0, "UnitFileState=enabled\n", ""), None),
    ((0, "UnitFileState=static\n", ""), None),
    ((0, "UnitFileState=disabled\n", ""), "systemctl --user enable transcribe"),
    ((0, "UnitFileState=linked\n", ""), "systemctl --user enable transcribe"),
    ((1, "", "no bus"), None)])  # it was started all the same
def test_a_service_of_the_persons_own_is_started_and_its_file_left_alone(
        tmp_path, shown, command):
    repos, run = systemd(tmp_path, show=shown)
    assert repos.start_service("transcribe") == command
    assert run.calls == [
        ["systemctl", "--user", "reset-failed", "transcribe.service"],
        ["systemctl", "--user", "restart", "transcribe.service"],
        ["systemctl", "--user", "show", "-p", "UnitFileState", "transcribe.service"]]
    assert not (tmp_path / "units").exists()


def test_boot_off_never_changes_linger(tmp_path):
    repos, run = systemd(tmp_path)
    repos.install_template()
    repos.set_boot("my-app", False)
    assert run.said("disable", UNIT) and not run.said("loginctl")


def test_boot_off_is_already_so_without_a_template(tmp_path):
    repos, run = systemd(tmp_path, disable=(1, "", "Unit file does not exist"))
    assert repos.set_boot("my-app", False) is None
    assert run.calls == []


def test_boot_off_clears_a_link_left_without_its_template(tmp_path):
    wants = tmp_path / "units" / "default.target.wants"
    wants.mkdir(parents=True)
    (wants / UNIT).symlink_to(template(tmp_path))
    repos, run = systemd(tmp_path)
    repos.set_boot("my-app", False)
    assert run.calls == [["systemctl", "--user", "disable", UNIT]]


def test_systemctl_failure_raises_with_its_message(tmp_path):
    repos, _ = systemd(tmp_path, start=(1, "", "Failed to start: no such thing\n"))
    with pytest.raises(RunnerError) as caught:
        repos.start("my-app")
    assert str(caught.value) == "Failed to start: no such thing"
    repos, _ = systemd(tmp_path, stop=(1, "", "x" * 9000))
    with pytest.raises(RunnerError) as caught:
        repos.stop("my-app")
    assert 0 < len(str(caught.value)) < 1000


@pytest.mark.parametrize("failure", [
    (4, "", ""),
    FileNotFoundError(2, "No such file or directory"),
    subprocess.TimeoutExpired("systemctl", 10),
])
def test_a_silent_missing_or_stuck_systemctl_raises_in_plain_words(tmp_path, failure):
    repos, _ = systemd(tmp_path, show=failure, stop=failure)
    for call in (repos.state, repos.stop):
        with pytest.raises(RunnerError, match="systemctl"):
            call("my-app")


def test_start_ignores_a_failing_reset(tmp_path):
    repos, run = systemd(tmp_path, reset_failed=(1, "", "Unit not loaded."))
    repos.start("my-app")
    assert run.calls[-1] == ["systemctl", "--user", "start", UNIT]
    repos.restart("my-app")
    assert run.calls[-1] == ["systemctl", "--user", "restart", UNIT]


@pytest.mark.parametrize("active, sub, restarts, state", [
    ("active", "running", "0", "active"),
    ("active", "running", None, "active"),  # not told
    ("active", "running", "1", "failing"),
    ("activating", "start", "0", "starting"),
    ("activating", "start", "3", "failing"),
    ("activating", "auto-restart", "0", "failing"),  # it counts once it is back
    ("activating", "auto-restart-queued", "0", "failing"),
    ("reloading", "reload", "0", "starting"),
    ("failed", "failed", "4", "failed"),
    ("inactive", "dead", "4", "inactive"),
    ("deactivating", "stop-sigterm", "4", "stopping"),
    ("something-new", "x", "0", "inactive"),
])
def test_state(tmp_path, active, sub, restarts, state):
    shown = f"NRestarts={restarts}\n" if restarts is not None else ""
    shown += f"ActiveState={active}\nSubState={sub}\n"
    repos, run = systemd(tmp_path, show=(0, shown, ""))
    assert repos.state("my-app") == state
    assert run.calls == [["systemctl", "--user", "show", "-p", "ActiveState", "-p", "SubState",
                          "-p", "NRestarts", UNIT]]


@pytest.mark.parametrize("shown, pid", [("42", 42), ("0", None), ("", None)])
def test_pid_is_the_units_main_process(tmp_path, shown, pid):
    repos, run = systemd(tmp_path, show=(0, f"MainPID={shown}\n", ""))
    assert repos.pid("my-app") == pid
    assert run.calls == [["systemctl", "--user", "show", "-p", "MainPID", UNIT]]


def test_log_tail_reads_the_journal(tmp_path):
    repos, run = systemd(tmp_path, journalctl=(0, "one\ntwo\n", ""))
    assert repos.log_tail("my-app", 7) == ["one", "two"]
    assert run.calls == [
        ["journalctl", "--user", "-u", UNIT, "-n", "7", "-o", "cat", "--no-pager"]
    ]


@pytest.mark.parametrize("out", ["", "-- No entries --\n"])
def test_no_journal_yet_is_an_empty_log(tmp_path, out):
    assert systemd(tmp_path, journalctl=(0, out, ""))[0].log_tail("my-app") == []


def test_detect(tmp_path):
    assert isinstance(runner.detect(run=FakeRun(), booted=tmp_path), SystemdRunner)
    missing = FakeRun(systemctl=FileNotFoundError(2, "No such file"))
    assert isinstance(runner.detect(run=missing, booted=tmp_path), DetachedRunner)
    # systemctl is installed, but systemd does not run this machine.
    other_init = FakeRun(systemctl=(1, "", "not booted with systemd"))
    assert isinstance(runner.detect(run=other_init, booted=tmp_path / "no"), DetachedRunner)


@pytest.mark.parametrize("failure, says", [
    ((1, "SECRET=1", "Failed to connect to bus: No medium found"), "No medium found"),
    ((1, "", ""), "exit code 1"),
    (subprocess.TimeoutExpired("systemctl", 10), "10 seconds"),
    (PermissionError(13, "Permission denied"), "Permission denied"),
])
def test_detect_does_not_guess_when_systemd_runs_but_does_not_answer(tmp_path, failure, says):
    # Taking the other runner would start a second copy of every repo.
    with pytest.raises(RunnerError, match=says) as caught:
        runner.detect(run=FakeRun(systemctl=failure), booted=tmp_path)
    assert "login session" in str(caught.value) and "XDG_RUNTIME_DIR" in str(caught.value)
    assert "SECRET" not in str(caught.value)


# -- the eyeball command ---------------------------------------------------


def _program(path, body="exit 0"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return str(path)


def test_the_command_comes_from_the_running_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "venv" / "python"))
    on_path = _program(tmp_path / "bin" / "eyeball")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    systemd(tmp_path, exe=None)[0].install_template()
    assert _line(tmp_path, "ExecStart") == f"ExecStart={on_path} serve --managed %i"
    beside = _program(tmp_path / "venv" / "eyeball")
    systemd(tmp_path, exe=None)[0].install_template()
    assert _line(tmp_path, "ExecStart") == f"ExecStart={beside} serve --managed %i"


def test_no_command_at_all_is_said_plainly(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "venv" / "python"))
    monkeypatch.setenv("PATH", str(tmp_path))
    for repos in (systemd(tmp_path, exe=None)[0], DetachedRunner()):
        with pytest.raises(RunnerError, match="eyeball"):
            repos.start("my-app")


# -- service.env -----------------------------------------------------------


def test_service_env_quotes_the_path_and_is_0600():
    value = "/a b:/q\"q:/s'q:/b\\s:/d$HOME:/p%h:/t`t: "
    path = runner.write_service_env(value)
    assert path == config_dir() / "service.env"
    assert path.read_text() == (
        'PATH="/a b:/q\\"q:/s\'q:/b\\\\s:/d\\$HOME:/p%h:/t\\`t: "\n'
    )
    assert mode(path) == 0o600 and mode(path.parent) == 0o700
    assert runner.read_service_env() == {"PATH": value}


def _env_file(text):
    path = config_dir() / "service.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.mark.parametrize("before, after", [
    ("# mine\nA=1\n\nPATH=/old\n  B = 'x y' \n", '# mine\nA=1\n\nPATH="/new"\n  B = \'x y\' \n'),
    ("A=1\r\nPATH=/old\r\nB=2", 'A=1\r\nPATH="/new"\nB=2'),
    ("PATH=/old", 'PATH="/new"\n'),
    # Its old value goes on to the next line; the lookalikes are not it.
    ('PATH="/a\n/b"\nMYPATH=/m\n#PATH=/c\n', 'PATH="/new"\nMYPATH=/m\n#PATH=/c\n'),
    ('A="x\nPATH=/not\n"\nPATH=/old\n', 'A="x\nPATH=/not\n"\nPATH="/new"\n'),
    # systemd takes the last one, so an old one may not stay below.
    ("PATH=/1\nA=1\nPATH=/2\n", 'PATH="/new"\nA=1\n'),
    # A file that ends inside a value would swallow a line added at its end.
    ('A="open', 'PATH="/new"\nA="open'),
    ("A=1\\", 'PATH="/new"\nA=1\\'),
])
def test_service_env_keeps_every_other_line(before, after):
    path = _env_file(before)
    others = {k: v for k, v in runner.read_service_env().items() if k != "PATH"}
    runner.write_service_env("/new")
    assert path.read_bytes().decode() == after
    assert runner.read_service_env() == {**others, "PATH": "/new"}


def test_service_env_is_read_as_systemd_reads_it():
    _env_file(
        "# c\n; c\nA=one two  \nB='a $x \\n \"'\nC=\"a\\\"b\\\\c\\$d\\n\"\nD=a\\ b\\\nc\n"
        "E=\nF='a'\"b\"c\n1X=no\nexport G=no\nnothing\n H =1\nA=last\nI=a#b\n"
    )
    assert runner.read_service_env() == {
        "A": "last", "B": 'a $x \\n "', "C": 'a"b\\c$d\\n', "D": "a bc",
        "E": "", "F": "abc", "H": "1", "I": "a#b",
    }


@pytest.mark.parametrize("value", ["/a\n/b", "/a\r", "/a\0", "/a\udcff"])
def test_service_env_refuses_what_a_line_cannot_hold(value):
    with pytest.raises(RunnerError) as caught:
        runner.write_service_env(value)
    assert "/a" not in str(caught.value)
    assert ("line break" in str(caught.value)) == (value[2:3] in ("\n", "\r"))
    assert not (config_dir() / "service.env").exists()


def test_a_service_env_that_ends_inside_an_escape():
    _env_file('A="x\\')
    assert runner.read_service_env() == {"A": "x"}


def test_a_missing_service_env_is_empty():
    assert runner.read_service_env() == {}


@pytest.mark.parametrize("content", [b"A=secret\xff\n", b"A=secret\0\n"])
def test_an_unreadable_service_env_is_named_without_its_contents(content):
    path = _env_file("")
    path.write_bytes(content)
    for call in (runner.read_service_env, lambda: runner.write_service_env("/new")):
        with pytest.raises(RunnerError, match="service.env") as caught:
            call()
        assert "secret" not in str(caught.value)
    assert path.read_bytes() == content


# -- detached --------------------------------------------------------------

SERVE = 'echo "ready $*"\nexec sleep 60'


@pytest.fixture
def detached(tmp_path):
    """`detached(body)`: a runner whose eyeball command is that shell script."""

    def make(body=SERVE):
        return DetachedRunner(exe=_program(tmp_path / "bin" / "eyeball", body))

    return make


def _record(slug="my-app"):
    return config_dir() / f"detached-{slug}.json"


def _pid():
    return json.loads(_record().read_text())["pid"]


def _log(tmp_path):
    return tmp_path / "state" / "eyeball" / "my-app.log"


def test_detached_start_outlives_the_caller_and_stops(detached, tmp_path, processes):
    repos = detached()
    code = f"from eyeball.runner import DetachedRunner as D; D(exe={repos._exe!r}).start('my-app')"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)
    processes.others.add(_pid())
    assert repos.state("my-app") == "active"
    assert os.getsid(_pid()) == _pid()
    until(lambda: repos.log_tail("my-app") == ["ready serve --managed my-app"])
    pid = _pid()
    repos.stop("my-app")
    assert processes.signals == [(pid, signal.SIGTERM)]
    assert process_signature(pid) is None
    assert repos.state("my-app") == "inactive"


def test_detached_pid_is_the_running_process(detached, processes):
    repos = detached()
    assert repos.pid("my-app") is None
    repos.start("my-app")
    assert repos.pid("my-app") == processes.spawned[0].pid
    processes.spawned[0].kill()
    processes.spawned[0].wait()
    assert repos.pid("my-app") is None


def test_detached_files_are_private(detached, tmp_path):
    repos = detached()
    repos.start("my-app")
    assert mode(_log(tmp_path)) == 0o600 and mode(_log(tmp_path).parent) == 0o700
    assert mode(_record()) == 0o600 and mode(config_dir()) == 0o700
    assert set(json.loads(_record().read_text())) == {"pid", "signature", "started_at", "exit_code"}


def test_detached_start_twice_is_one_process(detached, processes):
    repos = detached()
    gate = threading.Barrier(4)

    def start():
        gate.wait()
        repos.start("my-app")

    threads = [threading.Thread(target=start) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(processes.spawned) == 1
    assert repos.state("my-app") == "active"


def test_detached_restart_is_a_new_process(detached, processes):
    repos = detached()
    repos.start("my-app")
    first = _pid()
    repos.restart("my-app")
    assert _pid() != first and repos.state("my-app") == "active"
    assert processes.signals == [(first, signal.SIGTERM)]


def test_detached_stop_never_signals_a_reused_pid(detached, processes):
    repos = detached()
    stranger = subprocess.Popen(["sleep", "60"])
    config_dir().mkdir(parents=True, exist_ok=True)
    _record().write_text(json.dumps({
        "pid": stranger.pid, "signature": "not it", "started_at": "", "exit_code": None,
    }))
    assert repos.state("my-app") == "inactive"
    repos.stop("my-app")
    assert processes.signals == [] and stranger.poll() is None
    assert not _record().exists()


@pytest.mark.parametrize("text", [
    "", "[]", "{", '{"pid": -1, "signature": "x"}', '{"pid": 0, "signature": "x"}',
    '{"pid": 1, "signature": "x"}', '{"pid": true, "signature": "x"}',
    '{"pid": 99999999, "signature": null}',
])
def test_a_damaged_record_is_named_and_signals_nothing(detached, processes, text):
    config_dir().mkdir(parents=True, exist_ok=True)
    _record().write_text(text)
    repos = detached()
    for call in (repos.state, repos.stop, repos.start):
        with pytest.raises(RunnerError, match="detached-my-app.json"):
            call("my-app")
    assert processes.signals == [] and processes.spawned == []


def test_detached_stop_spares_what_the_server_started(detached, tmp_path, processes):
    child = tmp_path / "child"
    repos = detached(f"sleep 60 & echo $! > {shlex.quote(str(child))}\nexec sleep 60")
    repos.start("my-app")
    until(lambda: child.exists() and child.read_text().strip())
    pid = int(child.read_text())
    processes.others.add(pid)
    repos.stop("my-app")
    try:
        assert process_signature(pid) is not None
    finally:
        os.kill(pid, signal.SIGKILL)


def test_detached_stop_kills_what_ignores_it(detached, monkeypatch, processes):
    monkeypatch.setattr(runner, "_STOP_GRACE", 0.1)
    repos = detached("trap '' TERM\necho ready\nexec sleep 60")
    repos.start("my-app")
    until(lambda: repos.log_tail("my-app"))
    pid = _pid()
    repos.stop("my-app")
    assert processes.signals == [(pid, signal.SIGTERM), (pid, signal.SIGKILL)]
    assert processes.spawned[0].returncode == -signal.SIGKILL  # reaped
    assert repos.state("my-app") == "inactive"


@pytest.mark.parametrize("body, state", [
    ("exit 3", "failed"), ("exit 0", "inactive"),
    ("kill -KILL $$", "failed"), ("kill -TERM $$", "inactive"),
])
def test_detached_state_after_it_ended_by_itself(detached, processes, body, state):
    repos = detached(body)
    repos.start("my-app")
    until(lambda: repos.state("my-app") != "active")
    assert repos.state("my-app") == state
    assert processes.spawned[0].returncode is not None  # reaped
    # Saved, so a process that is not the parent says the same.
    runner._children.clear()
    assert repos.state("my-app") == state
    repos.stop("my-app")
    assert repos.state("my-app") == "inactive"


def test_detached_state_is_inactive_when_nobody_saw_how_it_ended(detached, processes):
    repos = detached("exit 3")
    repos.start("my-app")
    data = json.loads(_record().read_text())
    processes.spawned[0].wait()
    runner._children.clear()
    _record().write_text(json.dumps({**data, "exit_code": None}))
    assert repos.state("my-app") == "inactive"
    repos.start("my-app")
    assert len(processes.spawned) == 2


def test_state_does_not_wait_for_a_stop_in_progress(detached, monkeypatch, processes):
    repos = detached("trap '' TERM\necho ready\nexec sleep 60")
    repos.start("my-app")
    until(lambda: repos.log_tail("my-app"))
    stopping = threading.Thread(target=repos.stop, args=("my-app",))
    stopping.start()
    until(lambda: processes.signals)
    assert repos.state("my-app") == "active"
    assert stopping.is_alive()
    processes.spawned[0].kill()
    stopping.join()
    assert repos.state("my-app") == "inactive"


def test_detached_child_gets_service_env_and_nothing_else_of_ours(detached, tmp_path, monkeypatch):
    monkeypatch.setenv("FROM_CALLER", "caller")
    monkeypatch.setenv("BOTH", "caller")
    runner.write_service_env(f"/my dir:{os.environ['PATH']}")
    with (config_dir() / "service.env").open("a") as f:
        f.write("BOTH='from $file'\n")
    leaked = os.open(tmp_path / "open", os.O_CREAT | os.O_RDWR, 0o600)
    os.set_inheritable(leaked, True)
    repos = detached(
        'echo "$FROM_CALLER|$BOTH|${PATH%%:*}|$PYTHONUNBUFFERED"\n'
        'read line; echo "stdin:$?"\n'
        f'if (: >&{leaked}) 2>/dev/null; then echo leaked; else echo closed; fi'
    )
    try:
        repos.start("my-app")
    finally:
        os.close(leaked)
    until(lambda: len(repos.log_tail("my-app")) == 3)
    assert repos.log_tail("my-app") == ["caller|from $file|/my dir|1", "stdin:1", "closed"]


def test_detached_log_is_appended_and_rotated(detached, tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "_LOG_MAX", 40)
    repos = detached("echo run")
    log = _log(tmp_path)
    for expected in (["run"], ["run", "run"]):
        repos.start("my-app")
        until(lambda want=expected: repos.log_tail("my-app") == want)
        until(lambda: repos.state("my-app") != "active")
    log.write_text("old\n" * 20)
    repos.start("my-app")
    until(lambda: repos.log_tail("my-app") == ["run"])
    older = log.with_name("my-app.log.1")
    assert older.read_text() == "old\n" * 20
    assert sorted(p.name for p in log.parent.iterdir()) == ["my-app.log", "my-app.log.1"]


def test_detached_log_tail_reads_only_the_end(detached, tmp_path, monkeypatch):
    repos = detached()
    assert repos.log_tail("my-app") == []
    log = _log(tmp_path)
    log.parent.mkdir(parents=True)
    log.write_bytes(b"".join(b"line %d\n" % n for n in range(1000)) + b"bad \xff\n")
    assert repos.log_tail("my-app", 2) == ["line 999", "bad �"]
    assert repos.log_tail("my-app", 0) == []
    monkeypatch.setattr(runner, "_TAIL_BYTES", 20)
    assert repos.log_tail("my-app", 500) == ["line 999", "bad �"]


def test_detached_has_no_boot(detached):
    repos = detached()
    assert repos.boot_supported is False
    for on in (True, False):
        with pytest.raises(RunnerError):
            repos.set_boot("my-app", on)
    why, command = repos.boot_problem()
    assert why and command is None


def test_detached_has_no_services_of_the_persons_own(detached):
    assert detached().has_service("transcribe") is False
    with pytest.raises(RunnerError):
        detached().start_service("transcribe")


def test_detached_start_failure_is_said_plainly(tmp_path):
    repos = DetachedRunner(exe=str(tmp_path / "gone"))
    with pytest.raises(RunnerError, match="gone"):
        repos.start("my-app")
    assert repos.state("my-app") == "inactive"


def test_a_start_that_cannot_be_recorded_leaves_no_process(detached, monkeypatch, processes):
    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(runner, "temp_beside", full)
    with pytest.raises(RunnerError, match="No space left"):
        detached().start("my-app")
    assert processes.spawned[0].returncode == -signal.SIGKILL


def test_the_command_that_shows_a_log(tmp_path):
    assert SystemdRunner().log_command("my-app") == "journalctl --user -u eyeball-repo@my-app.service"
    folder = tmp_path / "my logs"
    assert DetachedRunner(log_dir=folder).log_command("my-app") == f"less '{folder}/my-app.log'"


# -- telling processes apart -------------------------------------------------


@pytest.fixture
def fake_ps(tmp_path, monkeypatch):
    """No /proc, and a `ps` whose dates, like the real one's, follow the
    caller's time zone and language. `fake_ps(body)` replaces it."""
    monkeypatch.setattr(supervisor, "_HAS_PROC", False)
    monkeypatch.setattr(runner, "_HAS_PROC", False)
    monkeypatch.setenv("PATH", str(tmp_path / "ps"), prepend=os.pathsep)

    def write(body):
        _program(tmp_path / "ps" / "ps", 'for pid; do :; done\n' + body)

    write('kill -0 "$pid" 2>/dev/null || exit 1\necho "Ss   started $pid $TZ $LC_ALL"')
    return write


def test_without_proc_the_time_zone_and_language_do_not_matter(detached, monkeypatch, fake_ps, processes):
    repos = detached()
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("LC_ALL", "C")
    repos.start("my-app")
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    monkeypatch.setenv("LC_ALL", "it_IT.UTF-8")
    assert repos.state("my-app") == "active"
    repos.start("my-app")
    assert len(_servers(processes)) == 1
    repos.stop("my-app")
    assert repos.state("my-app") == "inactive"


def _servers(processes):
    return [p for p in processes.spawned if p.args[0] != "ps"]


@pytest.mark.parametrize("line, signature", [
    ("Z+   Mon Jan  1 00:00:00 2026", None),
    ("Ss   Mon Jan  1 00:00:00 2026", "Mon Jan  1 00:00:00 2026"),
])
def test_without_proc_a_zombie_is_not_running(fake_ps, line, signature):
    fake_ps(f"echo '{line}'")
    assert runner._signature(4242) == signature


def test_without_proc_a_pid_that_is_not_there_is_gone(fake_ps):
    fake_ps("exit 1")
    assert runner._signature(4242) is None


@pytest.fixture(params=["ps times out", "ps fails", "ps says nothing", "no ps", "/proc fails"])
def cannot_ask(request, tmp_path, monkeypatch, fake_ps):
    """Call it, and nobody can tell any more which processes are running."""

    def broken():
        if request.param == "/proc fails":
            monkeypatch.setattr(runner, "_HAS_PROC", True)
            monkeypatch.setattr(runner, "_PROC", tmp_path / "proc")
            (tmp_path / "proc" / str(_pid()) / "stat").mkdir(parents=True)
        elif request.param == "ps times out":
            monkeypatch.setattr(runner, "_PS_TIMEOUT", 0.05)
            fake_ps("exec sleep 5")
        elif request.param == "no ps":
            monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        else:
            fake_ps("exit 0" if request.param == "ps says nothing" else "echo bad >&2; exit 1")

    return broken


@pytest.mark.parametrize("call", ["stop", "start", "state", "restart"])
def test_not_knowing_is_not_the_same_as_gone(detached, processes, cannot_ask, call):
    repos = detached()
    repos.start("my-app")
    before = _record().read_text()
    cannot_ask()
    with pytest.raises(RunnerError, match="whether"):
        getattr(repos, call)("my-app")
    assert _record().read_text() == before
    assert len(_servers(processes)) == 1 and _servers(processes)[0].poll() is None
    assert _pid() not in [pid for pid, _ in processes.signals]  # a stuck ps is killed


def test_a_stop_that_loses_sight_of_the_process_keeps_its_record(
    detached, monkeypatch, processes, fake_ps
):
    repos = detached("trap '' TERM\necho ready\nexec sleep 60")
    repos.start("my-app")
    until(lambda: repos.log_tail("my-app"))
    before = _record().read_text()
    kill = os.kill

    def kill_then_break(pid, number):
        kill(pid, number)
        fake_ps("echo bad >&2; exit 1")

    monkeypatch.setattr(os, "kill", kill_then_break)
    with pytest.raises(RunnerError, match="whether"):
        repos.stop("my-app")
    assert processes.signals == [(_pid(), signal.SIGTERM)]
    assert _record().read_text() == before


def test_a_new_process_that_cannot_be_identified_is_stopped(detached, processes, fake_ps):
    fake_ps("echo bad >&2; exit 1")
    with pytest.raises(RunnerError):
        detached().start("my-app")
    assert _servers(processes)[0].returncode == -signal.SIGKILL
    assert not _record().exists()


# -- removing the template ---------------------------------------------------


def test_the_template_goes_with_whatever_is_left_of_its_units(tmp_path):
    repos, run = systemd(
        tmp_path, list_units=(0, "eyeball-repo@old.service loaded active running x\n", ""))
    repos.install_template()
    wants = tmp_path / "units" / "default.target.wants"
    wants.mkdir()
    (wants / UNIT).symlink_to(template(tmp_path))
    (wants / "eyeball@mine.service").symlink_to("/nowhere")
    run.calls.clear()
    assert repos.remove_template() is True
    assert not template(tmp_path).exists()
    assert [c[2:] for c in run.calls if "list-units" not in c] == [
        ["disable", UNIT], ["stop", "eyeball-repo@old.service"],
        ["reset-failed", "eyeball-repo@old.service"], ["daemon-reload"]]
    run.calls.clear()
    assert repos.remove_template() is False and run.calls == []


@pytest.mark.parametrize("link", [False, True])
def test_a_template_of_somebody_else_stays(tmp_path, link):
    path = template(tmp_path)
    path.parent.mkdir()
    if link:
        (tmp_path / "mine").write_text(runner.MARKER + "\n")
        path.symlink_to(tmp_path / "mine")
    else:
        path.write_text("[Unit]\nDescription=mine\n")
    repos, run = systemd(tmp_path)
    assert repos.template_is_theirs() and repos.remove_template() is False
    assert path.exists() and run.calls == []


def test_the_commands_that_stop_our_units_name_those_that_are_there(tmp_path):
    repos, run = systemd(tmp_path)
    units = tmp_path / "units"
    assert repos.stop_by_hand() == []
    repos.install_template()
    projects = ["systemctl --user disable eyeball-repo@.service",
                "systemctl --user stop 'eyeball-repo@*.service'"]
    assert repos.stop_by_hand() == projects
    (units / runner.MANAGER_UNIT).write_text(runner.MARKER + "\n")
    run.calls.clear()
    assert repos.stop_by_hand() == [
        "systemctl --user disable --now eyeball-manager.service", *projects]
    (units / runner.MANAGER_UNIT).write_text("[Unit]\nDescription=mine\n")
    assert repos.stop_by_hand() == projects and run.calls == []


def test_without_systemd_nothing_is_tried_again():
    assert DetachedRunner().stop_by_hand() == []


def test_a_template_whose_unit_does_not_stop_stays(tmp_path):
    repos, run = systemd(tmp_path, list_units=(0, f"{UNIT} loaded active\n", ""),
                         stop=(1, "", "Job failed"))
    repos.install_template()
    with pytest.raises(RunnerError, match="Job failed"):
        repos.remove_template()
    assert template(tmp_path).exists()
