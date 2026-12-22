"""The repo manager's process: where it listens, and its commands."""

import errno
import json
import os
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import access, cli, hostservers, manager, network, runner, termlock
from eyeball.repobook import MachineSettings, Network, Repo, RepoBook
from eyeball.runner import DetachedManager, DetachedRunner, RunnerError, SystemdRunner
from manager_fakes import FakeRunner, free_port, set_up
from test_cli_tls import _lan_address
from test_network import NAME, make_certificate

FORBIDDEN = {"systemctl", "loginctl", "journalctl", "busctl", "tailscale"}
UNIT = "eyeball-manager.service"
NOWHERE = Network("192.0.2.7")  # TEST-NET-1: nobody has it
EVERYWHERE = Network("0.0.0.0")


@pytest.fixture(autouse=True)
def _no_real_commands(monkeypatch, tmp_path):
    """No real systemd, state folder or port 7307, and no waiting."""
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, args, *rest, **kwargs):
            program = args if isinstance(args, (str, bytes)) else args[0]
            if Path(os.fsdecode(program)).name in FORBIDDEN:
                pytest.fail(f"a test reached the real {program}")
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.setattr(runner, "detect", lambda run=None: pytest.fail("detect needs a fake"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv(manager._PORT_VARIABLE, str(free_port()))
    monkeypatch.setattr(manager, "_START_WAIT", 0.0)
    monkeypatch.setattr(cli, "wait_for_tailnet", lambda host=None, **_: False)
    monkeypatch.setattr(cli, "_tailnet_address", lambda: None)


def test_the_guard_stops_a_forgotten_fake():
    with pytest.raises(pytest.fail.Exception, match="real systemctl"):
        runner.SystemdManager().pid()


def _save(**settings):
    RepoBook().update(lambda book: replace(book, settings=MachineSettings(**settings)))


def _saved() -> MachineSettings:
    return RepoBook().read().settings


# -- choosing where to listen ----------------------------------------------


def test_good_settings_are_used():
    assert manager.choose_network(MachineSettings(EVERYWHERE)) == (EVERYWHERE, None)
    assert manager.choose_network(MachineSettings()) == (Network(), None)


def test_bad_saved_network_falls_back_to_the_last_good_one(monkeypatch):
    monkeypatch.setattr(network, "_check_present", _only("192.0.2.9"))
    last = Network("192.0.2.9", ("my-box",))
    chosen, why = manager.choose_network(MachineSettings(NOWHERE, last_good=last))
    assert chosen == last
    assert "192.0.2.7" in why and "192.0.2.9" in why


def _only(address):
    def check(host):
        if host != address:
            raise manager.ValidationError(f"this machine does not have the address {host}")
    return check


def test_without_a_last_good_network_it_falls_back_to_loopback():
    chosen, why = manager.choose_network(MachineSettings(NOWHERE))
    assert chosen == Network() and "192.0.2.7" in why and "only on this computer" in why


def test_a_last_good_network_that_broke_too_falls_back_to_loopback():
    settings = MachineSettings(NOWHERE, last_good=Network("192.0.2.8"))
    assert manager.choose_network(settings)[0] == Network()


BAD_TLS = Network("0.0.0.0", (NAME,), "/nowhere/box.crt", "/nowhere/box.key")


@pytest.mark.parametrize("saved,last", [
    (NOWHERE, EVERYWHERE),
    (NOWHERE, Network("::")),
    (Network("127.0.0.1", ("*",)), EVERYWHERE),
    (Network("127.0.0.2"), EVERYWHERE),
    (Network("localhost", ("*",)), Network("192.0.2.9")),
    (BAD_TLS, EVERYWHERE),  # https on 0.0.0.0 is the Tailscale address alone
])
def test_a_fallback_never_lets_more_of_the_network_in(monkeypatch, saved, last):
    monkeypatch.setattr(network, "_check_present", _only("192.0.2.9"))
    assert manager.choose_network(MachineSettings(saved, last_good=last))[0] == Network()


def test_the_wait_for_tailscale_comes_before_the_choice(monkeypatch):
    waited = []
    monkeypatch.setattr(
        cli, "wait_for_tailnet", lambda host=None, **_: waited.append(host) or True)
    monkeypatch.setattr(network, "_check_present", lambda host: None)
    tailnet = Network("100.64.0.9")
    assert manager.choose_network(MachineSettings(tailnet)) == (tailnet, None)
    assert waited == ["100.64.0.9"]
    monkeypatch.setattr(cli, "wait_for_tailnet", lambda host=None, **_: False)
    chosen, why = manager.choose_network(MachineSettings(tailnet))
    assert chosen == Network() and "Tailscale" in why


# -- running ---------------------------------------------------------------


@pytest.fixture
def served(monkeypatch):
    """Runs without serving: what the manager would have served, and how."""
    monkeypatch.setattr(runner, "detect", lambda run=None: FakeRunner())
    seen = []

    async def serve(servers):
        entry = hostservers.manager()
        seen.append({
            "sockets": [sock.getsockname()[0] for _, sock in servers],
            "tls": [bool(server.config.ssl_certfile) for server, _ in servers],
            "lifespans": [server.config.lifespan for server, _ in servers],
            "app": servers[0][0].config.app,
            "entry": entry,
            "last_good": _saved().last_good,
        })

    monkeypatch.setattr(manager, "_serve_all", serve)
    return seen


def test_a_successful_start_records_last_good(served, capsys):
    assert manager.run() == 0
    [seen] = served
    assert seen["sockets"] == ["127.0.0.1"] and seen["last_good"] == Network()
    assert seen["app"].state.terminal_lock is None
    assert (seen["entry"].port, seen["entry"].remote) == (manager._port(), False)
    assert hostservers.manager() is None
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{manager._port()}" in out and "token" not in out
    assert not (termlock.config_dir() / "remote_token").exists()


def test_last_good_is_written_only_when_it_changes(served):
    _save(network=Network(), last_good=Network())
    before = RepoBook().path.stat().st_mtime_ns
    assert manager.run() == 0
    assert RepoBook().path.stat().st_mtime_ns == before


def test_a_fallback_says_so_and_does_not_replace_last_good(served, capsys):
    last = Network("192.0.2.8")
    _save(network=NOWHERE, last_good=last)
    assert manager.run() == 0
    assert served[0]["sockets"] == ["127.0.0.1"] and served[0]["last_good"] == last
    assert served[0]["entry"].settings == RepoBook().fingerprint(None)
    assert "192.0.2.7" in capsys.readouterr().err


def test_an_open_manager_has_every_lock(served, capsys):
    _save(network=EVERYWHERE)
    assert manager.run() == 0
    [seen] = served
    assert seen["sockets"] == ["0.0.0.0"] and seen["entry"].remote is True
    assert seen["app"].state.terminal_lock is not None
    out = capsys.readouterr().out
    assert "remote login:" in out and "terminal password:   not set" in out


def test_https_and_this_computer_share_one_lifespan(served, tmp_path, monkeypatch, capsys):
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    pair = make_certificate(tmp_path)
    _save(network=Network(address, (NAME,), *pair))
    assert manager.run() == 0
    _save(network=Network(address))
    assert manager.run() == 0
    https, http = served
    assert https["sockets"] == http["sockets"] == [address, "127.0.0.1"]
    assert https["tls"] == [True, False] and http["tls"] == [False, False]
    assert https["lifespans"] == http["lifespans"] == ["auto", "off"]
    assert f"https://{NAME}:{manager._port()}/login?token=" in capsys.readouterr().out


def _failing(monkeypatch, host, number):
    real = network.listening_socket

    def listen(at, port):
        if at == host and port:
            raise OSError(number, os.strerror(number))
        return real(at, port)

    monkeypatch.setattr(network, "listening_socket", listen)


def test_an_address_that_goes_away_at_the_last_moment(served, monkeypatch, capsys):
    _save(network=EVERYWHERE)
    _failing(monkeypatch, "0.0.0.0", errno.EADDRNOTAVAIL)
    assert manager.run() == 0
    assert served[0]["sockets"] == ["127.0.0.1"] and served[0]["last_good"] is None
    assert "0.0.0.0" in capsys.readouterr().err


def test_a_taken_port_fails_and_does_not_fall_back(served, monkeypatch, capsys):
    monkeypatch.delenv(manager._PORT_VARIABLE)
    _save(network=EVERYWHERE)
    _failing(monkeypatch, "0.0.0.0", errno.EADDRINUSE)
    assert manager.run() == 1
    assert "7307" in capsys.readouterr().err
    assert served == [] and _saved().last_good is None


def test_a_port_that_is_really_taken(served, capsys):
    with socket.create_server(("127.0.0.1", manager._port())):
        assert manager.run() == 1
    assert str(manager._port()) in capsys.readouterr().err and served == []


@contextmanager
def _running(pid=None, port=7307):
    """A live manager other than this process, on record."""
    process = None
    if pid is None:
        process = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        pid = process.pid
    path = hostservers.register_manager(port, "1", "a", remote=False)
    path.write_text(json.dumps({**json.loads(path.read_text()), "pid": pid, "signature": ""}))
    try:
        yield pid
    finally:
        path.unlink(missing_ok=True)
        if process is not None:
            process.communicate(b"\n")


def test_a_second_manager_is_refused(served, capsys):
    with _running(port=7399):
        assert manager.run() == 1
    err = capsys.readouterr().err
    assert "already running" in err and "7399" in err and err.count("\n") == 1
    assert served == []


def test_a_damaged_list_or_no_answer_from_systemd_is_one_line(served, monkeypatch, capsys):
    def broken(run=None):
        raise RunnerError("systemd did not answer\nRun this elsewhere.")

    monkeypatch.setattr(runner, "detect", broken)
    for command in (manager.run, manager.install, manager.uninstall):
        assert command() == 1
        assert capsys.readouterr().err == "systemd did not answer Run this elsewhere.\n"
    _save()
    RepoBook().path.write_text("{")
    for command in (manager.run, manager.install, manager.reset_network):
        assert command() == 1
        assert "manager.json" in capsys.readouterr().err
    assert RepoBook().path.read_text() == "{"


# -- restarting itself -----------------------------------------------------


class FakeRun:
    """Stands for subprocess.run; answers by a word of the command."""

    def __init__(self, **answers):
        self.calls = []
        self.answers = {key.replace("_", "-"): value for key, value in answers.items()}

    def __call__(self, argv, **options):
        self.calls.append(argv)
        for word, answer in self.answers.items():
            if word in argv:
                return subprocess.CompletedProcess(argv, *answer)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def said(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]


def _restarting(monkeypatch, found):
    """Run a manager that is asked to restart; the execs it made."""
    monkeypatch.setattr(runner, "detect", lambda run=None: found)
    execs = []

    def execv(exe, argv):
        assert hostservers.manager() is None
        with socket.create_server(("127.0.0.1", manager._port())):  # it has let go
            execs.append((exe, argv))

    async def serve(servers):
        route = next(r for r in servers[0][0].config.app.routes
                     if getattr(r, "path", "") == "/api/restart")

        class After:
            def add_task(self, task):
                task()

        assert route.endpoint(After()) == {"ok": True}

    monkeypatch.setattr(os, "execv", execv)
    monkeypatch.setattr(manager, "_serve_all", serve)
    manager.run()
    return execs


def test_a_detached_manager_becomes_its_successor(monkeypatch):
    execs = _restarting(monkeypatch, DetachedRunner())
    assert execs == [(sys.executable, [sys.executable, *sys.orig_argv[1:]])]


def _systemd(monkeypatch, **answers):
    """A machine with systemd, answering `answers`."""
    run = FakeRun(**answers)
    monkeypatch.setattr(runner, "detect", lambda _run=None: SystemdRunner(run=run))
    monkeypatch.setattr(manager, "SystemdManager",
                        lambda run=run: runner.SystemdManager(run=run, exe="/opt/bin/eyeball"))
    return run


@pytest.mark.parametrize("answers,by_systemd", [
    ({"show": (0, f"MainPID={os.getpid()}\n", "")}, True),
    ({"show": (0, "MainPID=0\n", "")}, False),  # run by hand beside systemd
    ({"show": (1, "", "no bus")}, False),
    ({"show": (0, f"MainPID={os.getpid()}\n", ""), "restart": (1, "", "no")}, False),
])
def test_systemd_restarts_only_the_manager_it_runs(monkeypatch, answers, by_systemd):
    run = _systemd(monkeypatch, **answers)
    execs = _restarting(monkeypatch, SystemdRunner(run=run))
    assert bool(execs) is not by_systemd
    if by_systemd:
        assert run.calls[-1] == ["systemctl", "--user", "restart", "--no-block", UNIT]


# -- install and uninstall -------------------------------------------------


def _unit_file():
    return termlock.config_dir().parent / "systemd" / "user" / UNIT


def test_install_writes_the_unit_env_and_prints_the_address(monkeypatch, capsys):
    run = _systemd(monkeypatch, show_user=(0, "Linger=yes\n", ""))
    monkeypatch.setenv("PATH", "/my/bin:/usr/bin")
    assert manager.install(run) == 0
    text = _unit_file().read_text()
    assert "Description=Eyeball manager\n" in text and "KillMode" not in text
    assert "ExecStart=/opt/bin/eyeball manager\n" in text
    assert f"EnvironmentFile=-{termlock.config_dir()}/service.env\n" in text
    assert runner.read_service_env() == {"PATH": "/my/bin:/usr/bin"}
    changes = [c for c in run.calls if c[0] == "systemctl" and "show" not in c]
    assert changes == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "reset-failed", UNIT],
        ["systemctl", "--user", "enable", UNIT],
        ["systemctl", "--user", "start", UNIT],
    ]
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{manager._port()}" in out and "loginctl" not in out


def test_install_says_how_to_start_without_a_login_when_that_is_refused(monkeypatch, capsys):
    run = _systemd(monkeypatch, show_user=(0, "Linger=no\n", ""), enable_linger=(1, "", "no"))
    assert manager.install(run) == 0
    assert 'loginctl enable-linger "$USER"' in capsys.readouterr().out


def test_install_twice_is_safe_and_only_then_replaces_the_path(monkeypatch):
    run = _systemd(monkeypatch)
    runner.write_service_env("/edited/in/settings")
    monkeypatch.setenv("PATH", "/new/bin")
    assert manager.install(run) == 0
    assert runner.read_service_env()["PATH"] == "/edited/in/settings"
    assert manager.install(run) == 0
    assert runner.read_service_env()["PATH"] == "/new/bin"
    assert len(run.said("daemon-reload")) == 1 and run.said("restart") == []


def test_installing_a_newer_eyeball_restarts_a_running_manager(monkeypatch):
    run = _systemd(monkeypatch)
    assert manager.install(run) == 0
    _unit_file().write_text(_unit_file().read_text().replace("/opt/bin", "/old/bin"))
    with _running() as pid:
        run.answers["show"] = (0, f"MainPID={pid}\n", "")
        assert manager.install(run) == 0
    assert run.said("restart") == [["systemctl", "--user", "restart", UNIT]]
    assert "/opt/bin" in _unit_file().read_text()


def test_install_never_overwrites_somebody_elses_unit(monkeypatch, capsys):
    run = _systemd(monkeypatch)
    _unit_file().parent.mkdir(parents=True)
    _unit_file().write_text("[Unit]\n")
    for command in (manager.install, manager.uninstall):
        assert command(run) == 1
        assert "not written by Eyeball" in capsys.readouterr().err
    assert _unit_file().read_text() == "[Unit]\n" and run.calls == []
    assert runner.read_service_env() == {}


def test_install_refuses_beside_a_manager_run_by_hand_or_a_taken_port(monkeypatch, capsys):
    run = _systemd(monkeypatch)
    with _running(port=7399):
        assert manager.install(run) == 1
    assert "7399" in capsys.readouterr().err
    with socket.create_server(("127.0.0.1", manager._port())):
        assert manager.install(run) == 1
    assert str(manager._port()) in capsys.readouterr().err
    assert not _unit_file().exists()


def test_uninstall_leaves_repos_and_state(monkeypatch, tmp_path, capsys):
    run = _systemd(monkeypatch)
    folder = tmp_path / "my-app"
    set_up(folder)
    RepoBook().add(folder)
    SystemdRunner(run=run, exe="/opt/bin/eyeball").install_template()
    assert manager.install(run) == 0
    run.calls.clear()

    def files():
        found = [*tmp_path.rglob("*"), *termlock.config_dir().parent.rglob("*")]
        return {p: p.read_bytes() for p in found if p.is_file()}

    before = files()
    assert manager.uninstall(run) == 0
    assert before.keys() - files().keys() == {_unit_file()}
    assert all(files()[p] == text for p, text in before.items() if p != _unit_file())
    assert run.calls == [
        ["systemctl", "--user", "disable", "--now", UNIT],
        ["systemctl", "--user", "daemon-reload"],
    ]
    assert "left as they are" in capsys.readouterr().out
    run.calls.clear()
    assert manager.uninstall(run) == 0 and run.calls == []
    assert "was not installed" in capsys.readouterr().out


def test_a_manager_that_does_not_stop_keeps_its_unit(monkeypatch, capsys):
    run = _systemd(monkeypatch, disable=(1, "", "Job failed"))
    assert manager.install(run) == 0
    assert manager.uninstall(run) == 1
    assert "Job failed" in capsys.readouterr().err and _unit_file().exists()


# -- reset-network ---------------------------------------------------------


def test_reset_network_returns_to_loopback(monkeypatch, tmp_path, capsys):
    run = _systemd(monkeypatch)
    _save(network=EVERYWHERE, terminal=True, last_good=EVERYWHERE)
    own = Repo("own", str(tmp_path / "own"), network=EVERYWHERE)
    RepoBook().update(lambda b: replace(b, repos=(own, Repo("other", str(tmp_path / "other")))))
    assert manager.reset_network(run) == 0
    assert _saved() == MachineSettings(terminal=True)
    assert RepoBook().read().repos[0] == own
    out = capsys.readouterr().out
    assert "1 repo has its own" in out and out.endswith("  eyeball manager\n")


def test_reset_network_names_the_command_for_how_it_runs(monkeypatch, capsys):
    run = _systemd(monkeypatch)

    def last_lines(count=1):
        assert manager.reset_network(run) == 0
        return capsys.readouterr().out.splitlines()[-count:]

    with _running():
        assert "Ctrl+C" in last_lines(2)[0]
    assert manager.install(run) == 0
    assert last_lines() == [f"  systemctl --user restart {UNIT}"]
    with _running() as pid:  # by hand, beside the installed one
        assert last_lines() == ["  eyeball manager"]
        run.answers["show"] = (0, f"MainPID={pid}\n", "")
        assert last_lines() == [f"  systemctl --user restart {UNIT}"]
        monkeypatch.setattr(DetachedManager, "pid", lambda self, name: pid)
        monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
        assert last_lines() == ["  eyeball manager uninstall && eyeball manager install"]


def test_reset_network_works_when_systemd_does_not(monkeypatch, capsys):
    def broken(run=None):
        raise RunnerError("no answer")

    monkeypatch.setattr(runner, "detect", broken)
    _save(network=EVERYWHERE)
    assert manager.reset_network() == 0 and _saved().network == Network()


def test_the_commands_reach_the_manager(monkeypatch):
    called = []
    for name in ("run", "install", "uninstall", "reset_network"):
        monkeypatch.setattr(manager, name, lambda name=name: called.append(name) or 0)
    for words in ([], ["install"], ["uninstall"], ["reset-network"]):
        assert cli.main(["manager", *words]) == 0
    assert called == ["run", "install", "uninstall", "reset_network"]
    assert cli.main(["manager", "nonsense"]) == 2


# -- the real process ------------------------------------------------------


@pytest.fixture
def no_systemd_in_path(tmp_path, monkeypatch):
    """What the processes started here find for systemctl and friends."""
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    for name in FORBIDDEN:
        (fakes / name).write_text("#!/bin/sh\nexit 0\n")
        (fakes / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(fakes))
    monkeypatch.setenv("HOME", str(tmp_path))


def _get(path, method="GET", port=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port or manager._port()}{path}", method=method,
        headers={access.DASHBOARD_HEADER: "1"})
    with urllib.request.urlopen(request, timeout=5) as answer:
        return answer.status, json.loads(answer.read())


def _until(check, seconds=20):
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.05)
    return found


def _answers():
    try:
        return _get("/api/repos")[1]
    except (OSError, urllib.error.URLError):
        return None


@pytest.fixture
def real_manager(no_systemd_in_path):
    process = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "manager"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    yield process
    if process.poll() is None:
        process.kill()
    process.communicate()


def test_real_manager_answers_on_loopback_and_stops_on_sigterm(real_manager):
    listed = _until(_answers)
    assert listed["repos"] == [] and listed["machine"]["network_error"] is None
    assert hostservers.manager().pid == real_manager.pid
    assert _saved().last_good == Network()
    real_manager.send_signal(signal.SIGTERM)
    out, err = real_manager.communicate(timeout=20)
    # The page may not be built where the tests run.
    said = [line for line in err.splitlines() if "no built dashboard" not in line]
    assert (real_manager.returncode, said) == (0, [])
    assert out == f"Eyeball repo manager on http://127.0.0.1:{manager._port()}\n"
    assert hostservers.manager() is None


def test_real_manager_restarts_in_place(real_manager):
    _until(_answers)
    before = hostservers.manager()
    entry = termlock.config_dir() / "manager-running.json"
    written = entry.stat().st_mtime_ns

    def again():
        try:
            return entry.stat().st_mtime_ns != written and _answers()
        except FileNotFoundError:
            return False

    assert _get("/api/restart", "POST") == (202, {"ok": True})
    _until(again)
    after = hostservers.manager()
    assert (after.pid, after.signature) == (before.pid, before.signature)
    assert real_manager.poll() is None
    real_manager.send_signal(signal.SIGTERM)
    _, err = real_manager.communicate(timeout=20)
    assert real_manager.returncode == 0 and "Traceback" not in err


def test_real_manager_with_https(tmp_path, no_systemd_in_path, monkeypatch, request):
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    with monkeypatch.context() as patch:
        patch.setenv("PATH", "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin")
        cert, key = make_certificate(tmp_path)
    _save(network=Network(address, (NAME,), cert, key))
    process = request.getfixturevalue("real_manager")
    assert _until(_answers)["machine"]["network_error"] is None
    assert hostservers.manager().remote is True
    context = ssl.create_default_context(cafile=cert)
    with socket.create_connection((address, manager._port()), timeout=5) as plain:
        with context.wrap_socket(plain, server_hostname=NAME) as secure:
            secure.sendall(f"GET /api/repos HTTP/1.1\r\nHost: {NAME}\r\n"
                           "Connection: close\r\n\r\n".encode())
            assert secure.recv(100).startswith(b"HTTP/1.1 303")
    process.send_signal(signal.SIGINT)
    _, err = process.communicate(timeout=40)
    assert process.returncode == 0 and "Traceback" not in err


def test_install_without_systemd_starts_detached_and_says_so(
        monkeypatch, no_systemd_in_path, capsys, tmp_path):
    """The process it starts is a real one; so is its end."""
    monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
    monkeypatch.setattr(manager, "_START_WAIT", 20.0)
    assert manager.install() == 0
    try:
        out = capsys.readouterr().out
        assert "will not start at boot" in out and f"127.0.0.1:{manager._port()}" in out
        pid = DetachedManager().pid(DetachedManager.NAME)
        assert _answers() is not None and hostservers.manager().pid == pid
        assert manager.install() == 0  # again: the same one goes on
        assert DetachedManager().pid(DetachedManager.NAME) == pid
        assert manager.reset_network() == 0
        assert "uninstall && eyeball manager install" in capsys.readouterr().out
    finally:
        assert manager.uninstall() == 0
    assert hostservers.manager() is None and _answers() is None
    assert "stopped and uninstalled" in capsys.readouterr().out
    assert manager.uninstall() == 0
    assert "was not installed" in capsys.readouterr().out


def test_a_detached_start_that_fails_is_said(monkeypatch, tmp_path, capsys):
    exe = tmp_path / "eyeball"
    exe.write_text("#!/bin/sh\nexit 1\n")
    exe.chmod(0o755)
    monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
    monkeypatch.setattr(manager, "DetachedManager", lambda: DetachedManager(exe=str(exe)))
    monkeypatch.setattr(manager, "_START_WAIT", 10.0)
    assert manager.install() == 1
    assert "_manager.log" in capsys.readouterr().err
