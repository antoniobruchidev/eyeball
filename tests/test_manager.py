"""The repo manager's process: where it listens, and its commands."""

import errno
import http.client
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

from eyeball import access, adoption, cli, config, hostservers, manager, manager_app, network, runner, termlock
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.repobook import MachineSettings, Network, Repo, RepoBook
from eyeball.runner import DetachedManager, DetachedRunner, RunnerError, SystemdRunner
from manager_fakes import FakeRunner, free_port, set_up
from test_cli import _unfinished_request, _wait_until_gone
from test_cli_tls import _lan_address
from test_network import NAME, make_certificate

FORBIDDEN = {"systemctl", "loginctl", "journalctl", "busctl", "tailscale"}
UNIT = "eyeball-manager.service"
NOWHERE = Network("192.0.2.7")  # TEST-NET-1: nobody has it
EVERYWHERE = Network("0.0.0.0")
TAILSCALE = Network("tailscale")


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
    monkeypatch.setattr(cli, "tailscale_address", lambda: None)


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
    saved = Network("192.0.2.9", ("*",))
    chosen, why = manager.choose_network(MachineSettings(saved, last_good=last))
    assert chosen == last
    assert "without *" in why and "192.0.2.9" in why


BAD_FILES = ("/nowhere/box.crt", "/nowhere/box.key")
TAILNET, LAN = "100.64.0.9", "192.0.2.9"


@pytest.mark.parametrize("saved,last,tls", [
    (Network(LAN, (NAME,), *BAD_FILES), Network(LAN, (NAME,)), True),  # an older certificate
    (Network(LAN, ("*",)), Network(LAN, (NAME,)), True),  # http before, https now
    (Network("0.0.0.0", (NAME,), *BAD_FILES), Network(TAILNET, (NAME,)), True),
    (Network(TAILNET, (NAME,), *BAD_FILES), Network("0.0.0.0", (NAME,)), True),
    (Network("0.0.0.0", (NAME,), *BAD_FILES), Network("0.0.0.0", (NAME,)), True),
    (Network("0.0.0.0", ("*",)), Network("0.0.0.0"), False),
    (Network(LAN, ("*",)), Network("127.0.0.1", ("my-box",)), False),
])
def test_the_last_good_one_is_used_on_the_same_address(monkeypatch, tmp_path, saved, last, tls):
    _tailscale(monkeypatch, TAILNET)
    monkeypatch.setattr(network, "_check_present", lambda host: None)
    if tls:
        cert, key = make_certificate(tmp_path)
        last = replace(last, tls_cert=cert, tls_key=key)
    assert manager.choose_network(MachineSettings(saved, last_good=last))[0] == last


def _tailscale(monkeypatch, address):
    monkeypatch.setattr(cli, "_tailnet_address", lambda: address)
    monkeypatch.setattr(cli, "wait_for_tailnet", lambda host=None, **_: address is not None)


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
    (BAD_TLS, Network("192.0.2.9")),
    (BAD_TLS, Network(TAILNET)),  # the same address, without https
    (Network(TAILNET, ("*",)), Network("192.0.2.9")),
    (Network("192.0.2.9", (NAME,), *BAD_FILES), Network("192.0.2.9")),
    (Network("0.0.0.0", ("*",)), Network("::")),
    (Network("::", ("*",)), EVERYWHERE),
    (Network("0.0.0.0", ("*",)), Network("192.0.2.9")),
])
def test_a_fallback_never_lets_more_of_the_network_in(monkeypatch, saved, last):
    _tailscale(monkeypatch, TAILNET)
    monkeypatch.setattr(network, "_check_present", lambda host: _only("192.0.2.9")(
        "192.0.2.9" if host == TAILNET else host))
    assert manager.choose_network(MachineSettings(saved, last_good=last))[0] == Network()


def test_an_unknown_tailscale_address_is_nobodys(monkeypatch):
    """With Tailscale down, only the same settings mean the same address."""
    last = Network(TAILNET, (NAME,), "/a.crt", "/a.key")
    assert not manager._no_wider(last, BAD_TLS)
    assert not manager._no_wider(BAD_TLS, last)
    assert manager._no_wider(replace(BAD_TLS, tls_cert="/a.crt"), BAD_TLS)


def _dated(folder, start, end, name=NAME):
    try:
        return make_certificate(folder, "dated", name, "-not_before", start, "-not_after", end)
    except subprocess.CalledProcessError:
        pytest.skip("this openssl cannot set dates")


@pytest.mark.parametrize("dates,says", [
    (("20200101000000Z", "20200102000000Z"), "expired on 2020-01-02"),
    (("20900101000000Z", "20900102000000Z"), "not valid before 2090-01-01"),
])
def test_a_certificate_out_of_date_is_used_with_a_warning(
        served, monkeypatch, tmp_path, capsys, dates, says):
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    saved = Network(address, (NAME,), *_dated(tmp_path, *dates))
    _save(network=saved)
    chosen, why = manager.choose_network(_saved())
    assert chosen == saved and says in why and "cannot be used" not in why
    assert manager.run() == 0
    assert served[0]["sockets"] == [address, "127.0.0.1"] and served[0]["tls"] == [True, False]
    assert says in capsys.readouterr().err


def test_an_expired_certificate_for_another_name_is_not_used(tmp_path, monkeypatch):
    _tailscale(monkeypatch, TAILNET)
    pair = _dated(tmp_path, "20200101000000Z", "20200102000000Z", "else.example.net")
    chosen, why = manager.choose_network(MachineSettings(Network("0.0.0.0", (NAME,), *pair)))
    assert chosen == Network() and "not for the name" in why


def test_a_start_waits_three_minutes_at_most(served, monkeypatch):
    waits = []
    real = cli.await_tailnet_address
    clock = [0.0]

    def wait(host=None, timeout=180.0, **_):
        waits.append(timeout)
        clock[0] += timeout
        if len(waits) == 1:  # somebody changes the settings meanwhile
            _save(network=Network("100.64.0.8"))
        return False

    monkeypatch.setattr(manager.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cli, "wait_for_tailnet", wait)
    _save(network=Network(TAILNET), last_good=Network(TAILNET, (NAME,)))
    assert manager.run() == 0 and real is cli.await_tailnet_address
    assert waits == [180.0, 0.0]


@pytest.mark.parametrize("comes", [True, False])
def test_a_reset_during_the_wait_wins(served, monkeypatch, comes):
    def wait(host=None, **_):
        monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
        assert manager.reset_network() == 0
        return comes

    monkeypatch.setattr(cli, "wait_for_tailnet", wait)
    monkeypatch.setattr(network, "_check_present", lambda host: None)
    _save(network=Network(TAILNET))
    assert manager.run() == 0
    assert served[0]["sockets"] == ["127.0.0.1"]
    assert served[0]["entry"].settings == RepoBook().fingerprint(None)
    assert _saved() == MachineSettings(last_good=Network())


def test_a_reset_after_the_choice_keeps_last_good_clear(served, monkeypatch):
    real = manager._open

    def opened(n, port):
        _save()
        return real(n, port)

    monkeypatch.setattr(manager, "_open", opened)
    _save(network=EVERYWHERE)
    assert manager.run() == 0 and _saved() == MachineSettings()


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


def test_tailscale_is_used_at_once_without_an_address(monkeypatch):
    monkeypatch.setattr(cli, "wait_for_tailnet", lambda **_: pytest.fail("it waits"))
    assert manager.choose_network(MachineSettings(TAILSCALE)) == (TAILSCALE, None)


@pytest.mark.parametrize("last,tls", [
    (EVERYWHERE, False), (Network("0.0.0.0", (NAME,)), True), (Network(LAN, (NAME,)), True),
    (Network("::"), False), (Network("tailscale", (NAME,)), False),  # the last: without https
])
def test_nothing_wider_stands_in_for_tailscale(monkeypatch, tmp_path, last, tls):
    """Not even https on 0.0.0.0, though its one address may be Tailscale's now."""
    _tailscale(monkeypatch, TAILNET)
    monkeypatch.setattr(cli, "tailscale_address", lambda: TAILNET)
    monkeypatch.setattr(network, "_check_present", lambda host: None)
    if tls:
        cert, key = make_certificate(tmp_path)
        last = replace(last, tls_cert=cert, tls_key=key)
    saved = Network("tailscale", (NAME,), *BAD_FILES)
    assert manager.choose_network(MachineSettings(saved, last_good=last))[0] == Network()


def test_tailscale_stands_in_for_itself_and_for_no_other_address(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "tailscale_address", lambda: TAILNET)
    last = Network("tailscale", (NAME,), *make_certificate(tmp_path))
    chosen, why = manager.choose_network(
        MachineSettings(Network("tailscale", (NAME,), *BAD_FILES), last_good=last))
    assert chosen == last and "instead, on Tailscale." in why
    for saved in (Network(LAN, (NAME,), *BAD_FILES), Network("127.0.0.1", ("*",))):
        assert manager.choose_network(MachineSettings(saved, last_good=last))[0] == Network()


# -- running ---------------------------------------------------------------


@pytest.fixture
def served(monkeypatch):
    """Runs without serving: what the manager would have served, and how."""
    monkeypatch.setattr(runner, "detect", lambda run=None: FakeRunner())
    seen = []

    async def serve(servers, open_on_tailnet=None):
        entry = hostservers.manager()
        seen.append({
            "sockets": [sock.getsockname()[0] for _, sock in servers],
            "tls": [bool(server.config.ssl_certfile) for server, _ in servers],
            "lifespans": [server.config.lifespan for server, _ in servers],
            "app": servers[0][0].config.app,
            "entry": entry,
            "last_good": _saved().last_good,
            "open_on_tailnet": open_on_tailnet,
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


def test_a_move_cut_short_is_dealt_with_before_the_manager_answers(served, capsys):
    record = termlock.config_dir() / "adoption.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("{")
    assert manager.run() == 0  # it starts all the same
    [seen] = served
    assert str(record) in seen["app"].state.adoptions._problem
    assert record.exists()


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
    assert "terminal password:   not set" in out


@pytest.mark.parametrize("terminal", [True, False])
def test_the_login_link_is_only_for_a_terminal(served, monkeypatch, capsys, terminal):
    """Anywhere else it would stay, in the service's log."""
    _save(network=EVERYWHERE)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    assert manager.run() == 0
    out, err = capsys.readouterr()
    token = (termlock.config_dir() / "remote_token").read_text().strip()
    assert (token in out + err) is terminal and ("/login?token=" in out) is terminal
    assert f"Eyeball repo manager on http://0.0.0.0:{manager._port()}\n" in out
    if not terminal:
        assert f"http://127.0.0.1:{manager._port()}" in out


def test_a_served_manager_links_to_its_own_address(served):
    from fastapi.testclient import TestClient

    _save(network=Network("0.0.0.0", ("my-box",)))
    assert manager.run() == 0
    here = TestClient(served[0]["app"], base_url="http://127.0.0.1", client=("127.0.0.1", 1),
                      headers={access.DASHBOARD_HEADER: "1"})
    token = (termlock.config_dir() / "remote_token").read_text().strip()
    assert here.get("/api/login-link").json() == {
        "url": f"http://my-box:{manager._port()}/login?token={token}"}


def test_https_and_this_computer_share_one_lifespan(served, tmp_path, monkeypatch, capsys):
    address = _lan_address()
    if address is None:
        pytest.skip("no non-loopback IPv4 address")
    pair = make_certificate(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    _save(network=Network(address, (NAME,), *pair))
    assert manager.run() == 0
    _save(network=Network(address))
    assert manager.run() == 0
    https, http = served
    assert https["sockets"] == http["sockets"] == [address, "127.0.0.1"]
    assert https["tls"] == [True, False] and http["tls"] == [False, False]
    assert https["lifespans"] == http["lifespans"] == ["auto", "off"]
    assert f"https://{NAME}:{manager._port()}/login?token=" in capsys.readouterr().out


@pytest.mark.parametrize("tls", [False, True])
def test_on_tailscale_this_computer_comes_first(served, tmp_path, monkeypatch, tls):
    pair = make_certificate(tmp_path) if tls else ()
    saved = Network("tailscale", (NAME,), *pair)
    _save(network=saved)
    assert manager.run() == 0
    [seen] = served
    assert (seen["sockets"], seen["tls"], seen["lifespans"]) == (["127.0.0.1"], [False], ["auto"])
    assert seen["last_good"] == saved and seen["entry"].remote is True
    assert seen["entry"].scheme == ("https" if tls else "http")
    assert seen["app"].state.terminal_lock is not None
    [(late, sock)] = seen["open_on_tailnet"]("127.0.0.2")  # and no previews
    with sock:
        assert sock.getsockname() == ("127.0.0.2", manager._port())
    assert late.config.app is seen["app"] and late.config.lifespan == "off"
    assert bool(late.config.ssl_certfile) is tls


def test_only_tailscale_is_followed(served):
    for one in (Network(), EVERYWHERE):
        _save(network=one)
        assert manager.run() == 0
    assert [seen["open_on_tailnet"] for seen in served] == [None, None]


@pytest.mark.parametrize("names,address,shown,link", [
    ((), "100.64.0.7", "100.64.0.7", "100.64.0.7"),
    (("my-box.example.ts.net",), "100.64.0.7", "my-box.example.ts.net", "my-box.example.ts.net"),
    (("my-box.example.ts.net",), None, "127.0.0.1", "my-box.example.ts.net"),
    ((), None, "127.0.0.1", None),
])
def test_the_start_messages_on_tailscale(
        served, monkeypatch, capsys, names, address, shown, link):
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    _save(network=Network("tailscale", names))
    assert manager.run() == 0
    out, port = capsys.readouterr().out, manager._port()
    assert f"Eyeball repo manager on http://{shown}:{port}\n" in out
    assert ("Tailscale is not connected" in out) is (address is None)
    assert ("login links are left out" in out) is (link is None)
    assert (f"http://{link}:{port}/login?token=" in out) is (link is not None)
    assert ("/login?" in out) is (link is not None)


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


@pytest.mark.parametrize("saved", [
    Network("::1"), Network("localhost"), Network("127.0.0.1", ("my-box",))])
def test_a_loopback_that_does_not_work_falls_back_too(served, monkeypatch, capsys, saved):
    _save(network=saved)
    real = manager._open

    def opened(n, port):
        if n == saved:
            raise OSError(errno.EADDRNOTAVAIL, "no such address")
        return real(n, port)

    monkeypatch.setattr(manager, "_open", opened)
    assert manager.run() == 0
    assert served[0]["sockets"] == ["127.0.0.1"] and served[0]["last_good"] is None
    assert f"cannot listen on {saved.host}" in capsys.readouterr().err


def test_not_even_loopback_is_the_end(served, monkeypatch, capsys):
    _failing(monkeypatch, "127.0.0.1", errno.EACCES)
    assert manager.run() == 1 and served == []
    assert str(manager._port()) in capsys.readouterr().err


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


def test_the_loser_of_a_race_names_the_port_and_shows_no_link(served, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    _save(network=EVERYWHERE)
    with _running(port=7399):
        running = hostservers.manager()
        answers = iter([None, running])
        monkeypatch.setattr(hostservers, "manager", lambda: next(answers, running))
        assert manager.run() == 1  # it registers second
        out, err = capsys.readouterr()
        assert "already running on port 7399" in err and out == ""
        answers = iter([None])
        with socket.create_server(("0.0.0.0", manager._port())):  # it binds second
            assert manager.run() == 1
        assert "already running on port 7399" in capsys.readouterr().err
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


def _restarting(monkeypatch, found, then=lambda: None):
    """Run a manager that is asked to restart; the execs it made. `then` is
    called while it still serves."""
    monkeypatch.setattr(runner, "detect", lambda run=None: found)
    execs = []

    def execv(exe, argv):
        assert hostservers.manager() is None
        with socket.create_server(("127.0.0.1", manager._port())):  # it has let go
            execs.append((exe, argv))

    async def serve(servers, open_on_tailnet=None):
        route = next(r for r in servers[0][0].config.app.routes
                     if getattr(r, "path", "") == "/api/restart")

        class After:
            def add_task(self, task):
                task()

        assert route.endpoint(After()) == {"ok": True}
        then()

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


_IS_THIS_ONE = (0, f"MainPID={os.getpid()}\n", "")
_DOES_IT_ITSELF = "systemd did not restart the repo manager, so it does it itself: "


def test_a_restart_that_systemd_refused_is_done_here_and_said(monkeypatch, caplog):
    run = _systemd(monkeypatch, show=_IS_THIS_ONE, restart=(1, "", "no"))
    at_once = []
    assert len(_restarting(monkeypatch, SystemdRunner(run=run),
                           then=lambda: at_once.append(caplog.text))) == 1
    assert _DOES_IT_ITSELF + "no" in at_once[0]  # so that a hang at its end cannot lose it
    assert caplog.text.count(_DOES_IT_ITSELF) == 1


@pytest.mark.parametrize("stopped", [True, False])
def test_systemctl_ended_by_the_restart_it_asked_for_is_no_failure(monkeypatch, caplog, stopped):
    """systemd ends all of the service at once, so also the `systemctl` that
    waits for its answer. One that something else ended has restarted nothing."""
    run = _systemd(monkeypatch, show=_IS_THIS_ONE, restart=(-signal.SIGTERM, "", ""))

    def restart(argv, **options):
        if stopped and "restart" in argv:
            os.kill(os.getpid(), signal.SIGTERM)
        return run(argv, **options)

    monkeypatch.setattr(manager, "SystemdManager",
                        lambda: runner.SystemdManager(run=restart, exe="/opt/bin/eyeball"))
    assert bool(_restarting(monkeypatch, SystemdRunner(run=run))) is not stopped
    assert (_DOES_IT_ITSELF in caplog.text) is not stopped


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


@contextmanager
def _installed(run, remote):
    """The installed manager, up already."""
    with _running(port=manager._port()) as pid:
        path = termlock.config_dir() / "manager-running.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "remote": remote}))
        run.answers["show"] = (0, f"MainPID={pid}\n", "")
        yield


@pytest.mark.parametrize("remote", [True, False])
def test_install_offers_the_address_other_devices_can_really_use(monkeypatch, capsys, remote):
    run = _systemd(monkeypatch)
    _save(network=Network("0.0.0.0", ("my-box",)))
    with _installed(run, remote):
        assert manager.install(run) == 0
    out = capsys.readouterr().out
    assert (f"http://my-box:{manager._port()}" in out) is remote
    assert ("only on this computer" in out) is not remote


@pytest.mark.parametrize("address", ["100.64.0.7", None])
def test_install_says_when_tailscale_is_not_connected(monkeypatch, capsys, address):
    run = _systemd(monkeypatch)
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    _save(network=TAILSCALE)
    with _installed(run, remote=True):
        assert manager.install(run) == 0
    out = capsys.readouterr().out
    assert ("From other devices: http://100.64.0.7:" in out) is (address is not None)
    assert ("Tailscale is not connected" in out) is (address is None)


def test_install_promises_no_address_while_no_manager_answers(monkeypatch, capsys):
    run = _systemd(monkeypatch)
    _save(network=Network("0.0.0.0", ("my-box",)))
    assert manager.install(run) == 0
    out = capsys.readouterr().out
    assert "It does not answer yet" in out
    assert "my-box" not in out and "only on this computer" not in out


@pytest.mark.parametrize("terminal,remote", [(True, True), (True, False), (False, True)])
def test_install_shows_the_running_managers_login_link_on_a_terminal(
        monkeypatch, capsys, terminal, remote):
    run, asked = _systemd(monkeypatch), []

    def fetch(port, path):
        asked.append((port, path))
        return 200, {"url": "http://my-box:7307/login?token=T"}

    monkeypatch.setattr(manager.pairall, "loopback_fetch", fetch)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)
    _save(network=EVERYWHERE)
    with _installed(run, remote):
        assert manager.install(run) == 0
    shown = terminal and remote
    assert ("http://my-box:7307/login?token=T" in capsys.readouterr().out) is shown
    assert asked == ([(manager._port(), "/api/login-link")] if shown else [])


@pytest.mark.parametrize("answer", [(409, {"detail": "no"}), (200, []), OSError("timed out")])
def test_install_goes_on_without_a_login_link(monkeypatch, capsys, answer):
    run = _systemd(monkeypatch)

    def fetch(port, path):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(manager.pairall, "loopback_fetch", fetch)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    _save(network=EVERYWHERE)
    with _installed(run, remote=True):
        assert manager.install(run) == 0
    out = capsys.readouterr().out
    assert "From other devices" in out and "another computer" not in out


@pytest.mark.parametrize("network,local,url", [
    (Network("0.0.0.0", ("my-box",)), ["192.0.2.5"], "http://my-box:7307"),
    (EVERYWHERE, ["192.0.2.5", "192.0.2.6"], "http://192.0.2.5:7307"),
    (EVERYWHERE, [], None),
    (Network("192.0.2.7", ("my-box",)), [], "http://192.0.2.7:7307"),
    (Network("192.0.2.7", (NAME,), "/c", "/k"), [], f"https://{NAME}:7307"),
])
def test_the_address_for_a_link_is_one_that_can_be_opened(monkeypatch, network, local, url):
    monkeypatch.setattr(manager, "_local_ipv4_addresses", lambda: local)
    assert manager._link_address(network, 7307) == url


@pytest.mark.parametrize("names,pair,address,url", [
    (("my-box", "other"), (), TAILNET, "http://my-box:7307"),
    (("my-box",), (), None, "http://my-box:7307"),
    ((NAME,), ("/c", "/k"), None, f"https://{NAME}:7307"),
    ((), (), TAILNET, f"http://{TAILNET}:7307"),
    ((), (), None, None),
])
def test_a_link_on_tailscale_has_its_name_or_address(monkeypatch, names, pair, address, url):
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    monkeypatch.setattr(manager, "_local_ipv4_addresses", lambda: ["192.0.2.5"])
    assert manager._link_address(Network("tailscale", names, *pair), 7307) == url


def test_install_says_when_it_replaces_a_path(monkeypatch, capsys):
    run = _systemd(monkeypatch)
    said = []
    for path in ("/one", "/one", "/two"):
        monkeypatch.setenv("PATH", path)
        assert manager.install(run) == 0
        said.append([line for line in capsys.readouterr().out.splitlines() if "PATH" in line])
    assert "Saved" in said[0][0] and "eplace" not in said[0][0]
    assert said[1] == []
    assert "Replaced" in said[2][0] and "Settings" in " ".join(said[2])


@pytest.mark.parametrize("start", [
    lambda run: manager.install(run) == 0, lambda run: manager.bring_up(run)])
@pytest.mark.parametrize("path,called,saved", [
    ("/usr/bin", "{}/own/eyeball", "/usr/bin:{}/own"),  # last: no other program there wins
    ("/usr/bin:{}/own", "{}/own/eyeball", "/usr/bin:{}/own"),
    ("/usr/bin", "{}/own/cli.py", "/usr/bin"),
    ("/usr/bin", "{}/gone/eyeball", "/usr/bin")])
def test_the_saved_path_finds_eyeball_run_by_its_full_path(
        tmp_path, monkeypatch, start, path, called, saved):
    """The hooks of the projects run it by its name."""
    for name in ("eyeball", "cli.py"):
        file = tmp_path / "own" / name
        file.parent.mkdir(exist_ok=True)
        file.write_text("#!/bin/sh\n")
        file.chmod(0o755)
    monkeypatch.setenv("PATH", path.format(tmp_path))
    monkeypatch.setattr(sys, "argv", [called.format(tmp_path), "setup"])
    assert start(_systemd(monkeypatch))
    assert runner.read_service_env()["PATH"] == saved.format(tmp_path)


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


def test_bringing_it_up_tells_what_is_missing_and_prints_nothing(monkeypatch, capsys):
    """Many systems let anybody turn lingering on for themselves. The guided
    setup asks first, so nothing may do it before the answer."""
    run = _systemd(monkeypatch, show_user=(0, "Linger=no\n", ""))
    found = manager.bring_up(run)
    assert not run.said("enable-linger")
    assert found.port == manager._port() and UNIT in found.log
    assert found.boot_command == 'loginctl enable-linger "$USER"'
    assert run.said("enable", UNIT) and run.said("start", UNIT)
    assert capsys.readouterr() == ("", "")


def test_bringing_it_up_keeps_a_saved_path(monkeypatch):
    run = _systemd(monkeypatch)
    monkeypatch.setenv("PATH", "/one")
    manager.bring_up(run)
    monkeypatch.setenv("PATH", "/two")
    manager.bring_up(run)
    assert runner.read_service_env()["PATH"] == "/one"


def test_only_a_manager_that_fails_to_start_did_not_start(monkeypatch, tmp_path):
    """The caller blames the new version for that, and for nothing else."""
    run = _systemd(monkeypatch)
    with _running(port=7399), pytest.raises(manager.Refused) as by_hand:
        manager.bring_up(run)
    with (socket.create_server(("127.0.0.1", manager._port())),
          pytest.raises(manager.Refused) as taken):
        manager.bring_up(run)
    release = adoption.claim()
    try:
        with pytest.raises(manager.Refused) as moving:
            manager.bring_up(run)
    finally:
        release()
    for refused in (by_hand, taken, moving):
        assert not isinstance(refused.value, manager.DidNotStart)
    exe = tmp_path / "eyeball"
    exe.write_text("#!/bin/sh\nexit 1\n")
    exe.chmod(0o755)
    monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
    monkeypatch.setattr(manager, "DetachedManager", lambda: DetachedManager(exe=str(exe)))
    monkeypatch.setattr(manager, "_START_WAIT", 10.0)
    with pytest.raises(manager.DidNotStart, match="_manager.log"):
        manager.bring_up()


def test_why_it_was_not_brought_up_is_told_and_not_printed(monkeypatch, capsys):
    run = _systemd(monkeypatch)
    with _running(port=7399), pytest.raises(manager.Refused, match="by hand.* 7399"):
        manager.bring_up(run)
    with (socket.create_server(("127.0.0.1", manager._port())),
          pytest.raises(manager.Refused, match="in use by another program")):
        manager.bring_up(run)
    run.answers["start"] = (1, "", "no such\nthing")
    with pytest.raises(manager.DidNotStart, match="no such thing"):
        manager.bring_up(run)
    release = adoption.claim()
    try:
        with pytest.raises(manager.Refused, match="being moved"):
            manager.bring_up(run)
    finally:
        release()
    RepoBook().path.write_text("{")
    with pytest.raises(manager.Refused, match="manager.json"):
        manager.bring_up(run)
    assert capsys.readouterr() == ("", "")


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


@pytest.mark.parametrize("command", [manager.install, manager.uninstall])
def test_no_command_ends_the_manager_while_it_moves_a_service(monkeypatch, capsys, command):
    run = _systemd(monkeypatch)
    with adoption._alone():
        assert command(run=run) == 1
    assert "being moved" in capsys.readouterr().err
    assert not run.said("systemctl")


@pytest.mark.parametrize("command", [manager.install, manager.uninstall])
def test_no_command_ends_the_manager_between_two_moves(monkeypatch, capsys, command):
    run = _systemd(monkeypatch)
    release = adoption.claim()  # held for a whole batch
    assert command(run=run) == 1
    assert "being moved" in capsys.readouterr().err and not run.said("systemctl")
    release()
    assert command(run=run) == 0
    adoption.claim()()  # it lets go again


@pytest.mark.parametrize("text", ["{", None])
def test_uninstall_is_refused_while_a_move_is_not_finished(monkeypatch, capsys, text):
    """Only a manager puts the old service back."""
    run = _systemd(monkeypatch)
    assert manager.install(run) == 0
    adoption.record_path().write_text(text or json.dumps({"unit": "eyeball@my-app.service"}))
    run.calls.clear()
    assert manager.uninstall(run) == 1
    assert "not brought to an end" in capsys.readouterr().err
    assert run.calls == [] and _unit_file().exists()
    assert manager.install(run) == 0  # starting it is what puts that right
    adoption.record_path().unlink()
    assert manager.uninstall(run) == 0


def test_a_manager_that_does_not_stop_keeps_its_unit(monkeypatch, capsys):
    run = _systemd(monkeypatch, disable=(1, "", "Job failed"))
    assert manager.install(run) == 0
    assert manager.uninstall(run) == 1
    assert "Job failed" in capsys.readouterr().err and _unit_file().exists()


def test_a_detached_manager_that_does_not_stop_has_a_name(monkeypatch, capsys):
    monkeypatch.setattr(runner, "detect", lambda run=None: DetachedRunner())
    monkeypatch.setattr(DetachedManager, "_read", lambda self, name: runner._Started(2**30, "x", ""))
    monkeypatch.setattr(runner, "_running", lambda record: True)
    monkeypatch.setattr(runner, "_gone_within", lambda record, seconds: False)
    monkeypatch.setattr(os, "kill", lambda pid, number: None)
    assert manager.uninstall() == 1
    assert capsys.readouterr().err == "the repo manager did not stop\n"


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
    assert hostservers.manager().scheme == "http"
    assert _saved().last_good == Network()
    real_manager.send_signal(signal.SIGTERM)
    out, err = real_manager.communicate(timeout=20)
    # The page may not be built where the tests run.
    said = [line for line in err.splitlines() if "no built dashboard" not in line]
    assert (real_manager.returncode, said) == (0, [])
    assert out == f"Eyeball repo manager on http://127.0.0.1:{manager._port()}\n"
    assert hostservers.manager() is None


def test_real_manager_restarts_in_place(real_manager):
    first = _until(_answers)["machine"]["instance"]
    before = hostservers.manager()
    entry = termlock.config_dir() / "manager-running.json"
    written = entry.stat().st_mtime_ns

    def again():
        try:
            return entry.stat().st_mtime_ns != written and _answers()
        except FileNotFoundError:
            return False

    assert _get("/api/restart", "POST") == (202, {"ok": True})
    assert _until(again)["machine"]["instance"] != first  # how its page knows
    after = hostservers.manager()
    assert (after.pid, after.signature) == (before.pid, before.signature)
    assert real_manager.poll() is None
    real_manager.send_signal(signal.SIGTERM)
    _, err = real_manager.communicate(timeout=20)
    assert real_manager.returncode == 0 and "Traceback" not in err


@contextmanager
def _on_tailscale(tmp_path, patch="pass"):
    """A real manager on "tailscale", whose address is what the file yielded
    beside it holds. `patch` is a statement to run first."""
    _save(network=TAILSCALE)
    found = tmp_path / "address"
    found.write_text("")
    program = ("import sys, pathlib; from eyeball import cli; "
               f"cli.tailscale_address = lambda: pathlib.Path({str(found)!r}).read_text() or None; "
               f"{patch}; sys.exit(cli.main(sys.argv[1:]))")
    process = subprocess.Popen(
        [sys.executable, "-c", program, "manager"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        yield process, found
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate()


def _status_there(path="/api/repos"):
    """What another device gets on the Tailscale side, None if nothing answers.
    From 127.0.0.4: a client on 127.0.0.1 is the owner without a token, and one
    on 127.0.0.2 can connect to itself while nothing listens."""
    conn = http.client.HTTPConnection(
        "127.0.0.2", manager._port(), timeout=5, source_address=("127.0.0.4", 0))
    try:
        conn.request("GET", path)
        return conn.getresponse().status
    except ConnectionRefusedError:
        return None
    finally:
        conn.close()


def _ports_are_free():
    for host in ("127.0.0.1", "127.0.0.2"):
        network.listening_socket(host, manager._port()).close()
    return True


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_real_manager_adds_tailscale_when_it_appears(tmp_path, no_systemd_in_path, stop):
    with _on_tailscale(tmp_path) as (process, found):
        machine = _until(_answers)["machine"]
        assert (machine["network_host"], machine["tailscale"]) == ("tailscale", None)
        assert machine["network_error"] is None and _status_there() is None
        found.write_text("127.0.0.2")
        assert _until(_status_there) in (303, 401, 403)
        assert _answers()["machine"]["tailscale"] == "127.0.0.2"
        with pytest.raises(ConnectionRefusedError):  # and nothing else answers
            socket.create_connection(("127.0.0.3", manager._port()), timeout=2)
        process.send_signal(stop)
        _, err = process.communicate(timeout=20)
    assert process.returncode == 0 and "Traceback" not in err and "ERROR" not in err, err
    assert _ports_are_free()


def test_real_manager_on_tailscale_restarts_in_place(tmp_path, no_systemd_in_path):
    """Its successor finds both ports free, even with a connection left open."""
    with _on_tailscale(tmp_path) as (process, found):
        first = _until(_answers)["machine"]["instance"]
        found.write_text("127.0.0.2")
        _until(_status_there)
        with socket.create_connection(("127.0.0.2", manager._port()), timeout=5) as left_open:
            left_open.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.2\r\n")  # never ends
            assert _get("/api/restart", "POST") == (202, {"ok": True})
            _until(lambda: (now := _answers()) and now["machine"]["instance"] != first)
            assert _until(_status_there) in (303, 401, 403)
        assert process.poll() is None
        process.send_signal(signal.SIGTERM)
        _, err = process.communicate(timeout=20)
    assert process.returncode == 0 and "Traceback" not in err, err
    assert "cannot listen" not in err


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_real_manager_stopped_during_its_restart_does_not_come_back(
        tmp_path, no_systemd_in_path, stop):
    """While it waits for a connection on Tailscale, its other server is gone
    and no server sees the signal."""
    with _on_tailscale(tmp_path) as (process, found):
        _until(_answers)
        found.write_text("127.0.0.2")
        _until(_status_there)
        gate = MachineGate(Machine(), None)
        with _unfinished_request(manager._port(), gate, "PUT", "/api/settings"):
            assert _get("/api/restart", "POST") == (202, {"ok": True})
            _wait_until_gone(manager._port())
            assert process.poll() is None
            process.send_signal(stop)
            out, err = process.communicate(timeout=20)
    # uvicorn logs the request it gave up, with a traceback.
    assert process.returncode == 0 and "KeyboardInterrupt" not in err, err
    assert out.count("Eyeball repo manager on") == 1


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM])
def test_real_manager_stopped_before_it_listens_for_it_ends(tmp_path, no_systemd_in_path, stop):
    with _on_tailscale(tmp_path, (
        "import os; from eyeball import hostservers as h; real = h.register_manager; "
        f"h.register_manager = lambda *a, **k: (real(*a, **k), os.kill(os.getpid(), {int(stop)}))"
    )) as (process, _):
        _, err = process.communicate(timeout=20)
    assert process.returncode == 0 and "Traceback" not in err and "ERROR" not in err, err
    assert hostservers.manager() is None and _ports_are_free()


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
    assert hostservers.manager().scheme == "https"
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


@pytest.mark.parametrize("offers,chats,count", [
    ({"chat_agents": ["claude"]}, {"chats": [{"status": "idle"}, {"status": "ended"}]}, 3),
    ({"chat_agents": []}, {"chats": []}, 2),
    ({}, None, 2),  # an older server, which knows no chats
    ({"chat_agents": ["claude"]}, None, None),  # it has chats, but does not say how many
    ({"chat_agents": ["claude"]}, {"chats": ["odd"]}, None),
])
def test_restart_counts_chats_too(monkeypatch, tmp_path, offers, chats, count):
    folder = set_up(tmp_path / "repo")
    answers = {
        "/api/config": {"server_id": config.server_id(folder), "terminal": True, **offers},
        "/api/terminal/sessions": {"sessions": [{"exited": False}, {"exited": False}, {"exited": True}]},
        "/api/chats": chats,
    }

    def fetch(port, path):
        body = answers[path]
        return (404, {}) if body is None else (200, body)

    monkeypatch.setattr(manager.pairall, "loopback_fetch", fetch)
    assert manager_app.open_sessions(Repo("repo", str(tmp_path / "repo")), 7317) == count
