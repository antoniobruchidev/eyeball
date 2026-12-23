"""The step that lets the phone in, against the repo manager's own app."""

import http.server
import json
import os
import socket
import ssl
import threading
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import cli, network, remoteauth
from eyeball.guide import phone
from eyeball.guide.managerapi import ApiError, ManagerApi
from eyeball.guide.person import GaveUp
from eyeball.repobook import MachineSettings, Network
from eyeball.termlock import PasswordFile, config_dir
from manager_fakes import FakeRunner, set_up
from test_network import make_certificate

from .fakes import (  # noqa: F401
    Commands, FakeManager, Running, Talk, nothing_real, program, setup_with)

pytestmark = pytest.mark.usefixtures("nothing_real")

NAME, ADDRESS = "my-box.example.ts.net", "100.64.0.7"
PASSWORD = "correct horse"
QUESTION = "Will you use Eyeball from your phone or another computer?"
NO_SCREEN = "This computer has no screen, so that is how you would open the page."
TERMINAL = ("Turn on the terminal in your projects? It is how you talk to Claude from the phone, "
            "and it runs commands on this computer.")
SAVED = {"host": "tailscale", "allowed_hosts": [NAME], "tls_cert": None, "tls_key": None}


def status(state="Running", name=f"{NAME}.", **more):
    return 0, json.dumps({"BackendState": state, "Self": {"DNSName": name}, **more})


class Tailscale(Commands):
    """`tailscale` and what installs and connects it. `states` are what its
    status answers in turn; the last one stays."""

    def __init__(self, *states, installed=True, installs=True, up=0):
        self.path = Path.home() / ".local" / "bin" / "tailscale"
        self.states = list(states) or [status()]
        if installed:
            program(self.path)

        def download(argv):
            Path(argv[argv.index("-o") + 1]).write_text("true\n")
            return 0

        def install(argv):
            if installs:
                program(self.path)
            return 0

        super().__init__({
            f"{self.path} status --json":
                lambda argv: self.states.pop(0) if len(self.states) > 1 else self.states[0],
            "sudo tailscale up": up, "curl": download, "sh ": install})

    @property
    def names(self):
        return [Path(argv[0]).name for argv in self.calls]


@pytest.fixture(autouse=True)
def computer(tmp_path, monkeypatch):
    """With a screen, and with no program but those a test puts there."""
    monkeypatch.setenv("PATH", str(tmp_path / "no-programs"))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(cli, "tailscale_address", lambda: ADDRESS)
    monkeypatch.setattr(phone, "_ADDRESS_SECONDS", 0.1)
    monkeypatch.setattr(phone, "answers_on_tailscale", lambda *_: True)


@pytest.fixture
def m():
    running = Running()
    yield running
    running.close()


def password_file():
    return PasswordFile(config_dir() / "terminal_password")


def saved(m):
    return m.book.read().settings


def ready(m, talk, **settings):
    s = setup_with(talk, m.runner if isinstance(m, Running) else FakeRunner(), **settings)
    s.api = ManagerApi(m.port)
    return s


def go(m, talk, **settings):
    s = ready(m, talk, **settings)
    phone.run(s)
    return s


def gives_up(m, talk, **settings):
    s = ready(m, talk, **settings)
    with pytest.raises(GaveUp) as why:
        phone.run(s)
    return s, str(why.value)


def a_running_project(m):
    for name in ("my-app", "resting"):
        folder = Path.home() / name
        folder.mkdir()
        set_up(folder)
        m.book.add(folder)
    m.runner.start("my-app")


def nothing_opened(m, s):
    assert saved(m) == MachineSettings()
    assert not s.restart_manager and s.restart_repos == set() and s.works == []
    [(what, how)] = s.skipped
    assert "phone" in what and "eyeball setup" in how
    assert not phone.done(s)


# -- the whole of it -----------------------------------------------------------


def test_the_phone_is_let_in_over_tailscale(tmp_path, m):
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, "y", commands=Tailscale())
    s = go(m, talk)
    assert saved(m) == MachineSettings(Network("tailscale", (NAME,)), terminal=True)
    assert password_file().verify(PASSWORD)
    assert s.restart_manager and s.skipped == [] and talk.unused == ""
    assert s.works == [] and "restarted" in talk.shown  # finish says it once it is true
    assert phone.done(s)
    assert talk.commands.names == ["tailscale"]  # it was connected already
    after = talk.shown.split(TERMINAL)[1]
    assert "same account" in after and "at home too" in after
    assert "There is no Android download of the Eyeball app yet" in after


@pytest.mark.parametrize("already", [False, True])
def test_the_end_hears_whether_this_run_let_other_devices_in(tmp_path, m, already):
    """A later run asks before it shows the code for the phone."""
    if already:
        save(m, Network("tailscale", (NAME,)))
        password_file().set(PASSWORD)
    s = go(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, "y", commands=Tailscale()))
    assert s.opened_now is (not already)


def test_exactly_these_settings_are_sent_in_this_order(tmp_path):
    settings = {"network": {"host": "127.0.0.1", "allowed_hosts": [], "tls_cert": None,
                            "tls_key": None},
                "tailscale": ADDRESS, "terminal": False, "terminal_password": False}
    listed = {"machine": {"tailscale": ADDRESS}, "repos": []}

    def save(body):
        assert password_file().is_set()  # nothing opens before there is one
        return 200, settings

    with FakeManager({"GET /api/settings": (200, settings), "GET /api/repos": (200, listed),
                      "PUT /api/settings": save}) as fake:
        go(fake, Talk(tmp_path, "y", PASSWORD, PASSWORD, "y", commands=Tailscale()))
        sent = [body for what, body in fake.requests if what.startswith("PUT")]
    assert sent == [{"network": SAVED}, {"terminal": True}]


def test_the_password_and_the_names_stay_out_of_the_log(tmp_path, m):
    tailscale = Tailscale(status("NeedsLogin"), status())
    talk = Talk(tmp_path, "y", "y", "different1", PASSWORD, PASSWORD, PASSWORD, "y",
                commands=tailscale)
    go(m, talk)
    assert password_file().verify(PASSWORD) and "sudo tailscale up" in talk.logged
    for secret in (PASSWORD, "different1"):
        assert secret not in talk.logged and secret not in talk.shown
        assert not any(secret in word for argv in tailscale.calls for word in argv)
    assert NAME not in talk.logged
    [up] = [kwargs for argv, kwargs in zip(tailscale.calls, tailscale.kwargs)
            if argv[0] == "sudo"]
    assert "capture_output" not in up  # its link goes to the terminal alone


def test_running_projects_are_marked_for_a_restart(tmp_path, m):
    a_running_project(m)
    s = go(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, "", commands=Tailscale()))
    assert s.restart_repos == {"my-app"} and s.restart_manager
    assert not any(call[0] == "restart" for call in m.runner.calls)


@pytest.mark.parametrize("connected_all_the_same", [False, True])
def test_ctrl_c_while_tailscale_connects_means_not_now(tmp_path, m, connected_all_the_same):
    states = [status("NeedsLogin"), *([status()] if connected_all_the_same else [])]
    talk = Talk(tmp_path, "y", "y", commands=Tailscale(*states, up=KeyboardInterrupt()))
    s, why = gives_up(m, talk)
    assert "To skip this for now, press Ctrl-C." in talk.shown
    assert "Nothing was opened to other devices." in why
    nothing_opened(m, s)


# -- the question ----------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "n"])
def test_enter_leaves_it(tmp_path, m, answer):
    talk = Talk(tmp_path, answer)
    s, _ = gives_up(m, talk)
    assert f"{QUESTION} [y/N]" in talk.shown and "no screen" not in talk.shown
    assert talk.commands.calls == []
    nothing_opened(m, s)


@pytest.mark.parametrize("variable", [None, "DISPLAY", "WAYLAND_DISPLAY"])
def test_without_a_screen_it_says_that_this_is_the_way(tmp_path, m, monkeypatch, variable):
    monkeypatch.delenv("DISPLAY")
    if variable:
        monkeypatch.setenv(variable, "wayland-0")
    talk = Talk(tmp_path, "")
    gives_up(m, talk)
    assert (f"{QUESTION} {NO_SCREEN}" in talk.shown) is (variable is None)


# -- settings that are there already ------------------------------------------------


OPEN = [
    Network("0.0.0.0"),
    Network("0.0.0.0", ("other.example",), "/a/cert.pem", "/a/key.pem"),
    Network(ADDRESS),
    Network("tailscale", (NAME,)),
]


def save(m, value, terminal=True):
    """As a file that was written earlier."""
    m.book.update(lambda old: type(old)(MachineSettings(value, terminal), old.repos))


@pytest.mark.parametrize("value", OPEN)
def test_what_is_open_with_a_password_is_left_alone(tmp_path, m, value):
    save(m, value)
    password_file().set(PASSWORD)
    before, stamp = m.book.read(), password_file().stamp()
    talk = Talk(tmp_path)
    s = go(m, talk)
    assert "?" not in talk.shown and talk.commands.calls == []
    assert m.book.read() == before and password_file().stamp() == stamp
    assert phone.done(s) and s.skipped == []


@pytest.mark.parametrize("value", OPEN)
@pytest.mark.parametrize("answer", ["", "y"])
def test_what_is_open_without_a_password_gets_one_and_the_terminal_is_asked_about(
        tmp_path, m, value, answer):
    save(m, value, terminal=False)
    talk = Talk(tmp_path, PASSWORD, PASSWORD, answer)
    s = go(m, talk)
    assert QUESTION not in talk.shown and talk.commands.calls == [] and talk.unused == ""
    assert password_file().verify(PASSWORD) and phone.done(s)
    assert talk.shown.count(TERMINAL) == 1
    assert saved(m) == MachineSettings(value, terminal=answer == "y")
    assert ["terminal" in what for what, _ in s.skipped] == [True] * (answer == "")


def test_a_terminal_that_is_on_is_not_asked_about_after_a_new_password(tmp_path, m):
    save(m, Network("0.0.0.0"))
    before = m.book.read()
    talk = Talk(tmp_path, PASSWORD, PASSWORD)
    s = go(m, talk)
    assert TERMINAL not in talk.shown and m.book.read() == before and s.skipped == []


def test_open_without_a_password_and_enter(tmp_path, m):
    save(m, Network("0.0.0.0"))
    before = m.book.read()
    talk = Talk(tmp_path, "")
    s, why = gives_up(m, talk)
    assert f"other devices cannot {cli._PASSWORD_COVERS}" in why
    assert "only look" not in why and m.book.read() == before
    assert not phone.done(s) and s.works == []
    [(what, how)] = s.skipped
    assert "terminal password" in what and "eyeball setup" in how


def test_what_the_password_is_for_is_said_before_it_is_asked(tmp_path, m):
    talk = Talk(tmp_path, "y", "", commands=Tailscale())
    gives_up(m, talk)
    assert cli._PASSWORD_COVERS in talk.shown.split("New terminal password:")[0]


def test_a_password_that_is_there_is_kept(tmp_path, m):
    password_file().set(PASSWORD)
    stamp = password_file().stamp()
    s = go(m, Talk(tmp_path, "y", "", commands=Tailscale()))
    assert password_file().stamp() == stamp and phone.done(s)
    assert saved(m).network == Network("tailscale", (NAME,))


@pytest.mark.parametrize("value", OPEN)
@pytest.mark.parametrize("answer", ["", "y"])
def test_a_terminal_that_is_off_is_asked_about_again(tmp_path, m, value, answer):
    a_running_project(m)
    save(m, value, terminal=False)
    password_file().set(PASSWORD)
    talk = Talk(tmp_path, answer)
    s = go(m, talk)
    assert talk.shown.count("[y/N]") == 1 and TERMINAL in talk.shown
    assert saved(m) == MachineSettings(value, terminal=answer == "y")
    assert len(s.skipped) == (answer == "")
    assert answer == "" or s.restart_repos == {"my-app"}
    assert "There is no Android download of the Eyeball app yet" in talk.shown
    # Whoever is not on Tailscale does not need it.
    assert ("same account" in talk.shown) is (value.host == "tailscale")


@pytest.mark.parametrize("answer,projects,says", [
    ("y", True, "The terminal works in your running projects once they have restarted."),
    ("y", False, "The terminal is on for the projects you start from now on."),
    ("", True, None)])
def test_when_the_terminal_works_is_said(tmp_path, m, answer, projects, says):
    if projects:
        a_running_project(m)
    save(m, Network("0.0.0.0"), terminal=False)
    password_file().set(PASSWORD)
    talk = Talk(tmp_path, answer)
    go(m, talk)
    said = [line for line in talk.shown.splitlines() if "The terminal " in line]
    assert [line.split("[y/N] ")[-1] for line in said] == ([says] if says else [])


def test_tailscale_that_is_off_is_not_called_working(tmp_path, m, monkeypatch):
    monkeypatch.setattr(cli, "tailscale_address", lambda: None)
    save(m, Network("tailscale", (NAME,)))
    password_file().set(PASSWORD)
    talk = Talk(tmp_path)
    s = go(m, talk)
    assert s.works == [] and "no Tailscale address now" in talk.shown
    [(_, how)] = s.skipped
    assert "sudo tailscale up" in how


def _found(tmp_path, *, host="tailscale", rows=(), **machine):
    """The step where all is saved, for what a manager on record says of itself."""
    settings = {"network": {**SAVED, "host": host}, "tailscale": ADDRESS, "terminal": True,
                "terminal_password": True}
    listed = {"machine": {"restart_needed": False, "network_error": None, "network_host": host,
                          "tailscale": ADDRESS, **machine}, "repos": list(rows)}
    talk = Talk(tmp_path)
    with FakeManager({"GET /api/settings": (200, settings),
                      "GET /api/repos": (200, listed)}) as fake:
        return go(fake, talk), talk.shown


@pytest.mark.parametrize("host", ["tailscale", "0.0.0.0"])
def test_what_the_running_manager_does_is_called_working(tmp_path, host):
    s, shown = _found(tmp_path, host=host)
    [line] = s.works
    assert "open to your other devices" in line and line in shown
    assert not s.restart_manager and s.skipped == []


def test_open_is_not_said_where_nothing_answers(tmp_path, monkeypatch):
    """The end of setup looks again, and says what is wrong."""
    asked = []
    monkeypatch.setattr(phone, "answers_on_tailscale", lambda *where: asked.append(where))
    s, shown = _found(tmp_path)
    assert s.works == [] and "open to your other devices" not in shown
    [(address, port, secure)] = asked
    assert (address, port, secure) == (ADDRESS, s.api.port, False)


@contextmanager
def _there(page, tls=None):
    """Something at an address of this computer; the port. None accepts nothing."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(page if self.path == "/login" else b"?")

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.2", 0), Handler)
    if tls:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*tls)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


_REAL_ANSWERS = phone.answers_on_tailscale


def test_only_eyeball_itself_counts_as_an_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(phone, "_ANSWER_SECONDS", 0.2)
    with _there(remoteauth._LOGIN_PAGE) as port:
        assert _REAL_ANSWERS("127.0.0.2", port, False)
        assert not _REAL_ANSWERS("127.0.0.2", port, True)
    with _there(b"<title>another program</title>") as port:
        assert not _REAL_ANSWERS("127.0.0.2", port, False)
    with socket.create_server(("127.0.0.2", 0)) as mute:  # connects, and says nothing
        assert not _REAL_ANSWERS("127.0.0.2", mute.getsockname()[1], False)
    assert not _REAL_ANSWERS("127.0.0.2", port, False)  # gone by now
    monkeypatch.setenv("PATH", os.defpath)
    certificate = make_certificate(tmp_path)
    with _there(remoteauth._LOGIN_PAGE, certificate) as port:
        assert _REAL_ANSWERS("127.0.0.2", port, True)


@pytest.mark.parametrize("machine", [{"restart_needed": True}, {"network_host": "127.0.0.1"}])
def test_what_waits_for_a_restart_is_not_called_working(tmp_path, machine):
    """Such as after a setup that was interrupted once the settings were saved."""
    rows = [{"slug": "my-app", "state": "running", "restart_needed": True,
             "custom_address": False},
            {"slug": "current", "state": "running", "restart_needed": False,
             "custom_address": False}]
    s, shown = _found(tmp_path, rows=rows, **machine)
    assert s.works == s.skipped == [] and "is open to" not in shown and "restart" in shown
    assert s.restart_manager and s.restart_repos == {"my-app"}


def test_settings_that_the_manager_cannot_use_are_to_be_corrected(tmp_path):
    s, shown = _found(tmp_path, host=ADDRESS, network_host="127.0.0.1",
                      network_error="no such address")
    assert "no such address" in shown and s.works == [] and not s.restart_manager
    [(_, how)] = s.skipped
    assert "correct the address" in how


def test_settings_that_were_corrected_only_need_the_restart(tmp_path):
    s, shown = _found(tmp_path, network_host="127.0.0.1", network_error="no such address",
                      restart_needed=True)
    assert "no such address" not in shown and "restart" in shown
    assert s.works == s.skipped == [] and s.restart_manager


@pytest.mark.parametrize("again", [True, False])
def test_projects_that_only_this_computer_reaches_are_named(tmp_path, m, again):
    """`again`: also where the machine is open already."""
    for name, own in (("my-app", Network()), ("shop", Network("0.0.0.0")), ("notes", None)):
        folder = Path.home() / name
        folder.mkdir()
        m.book.add(folder)
        m.book.update(lambda old: replace(old, repos=tuple(
            replace(r, network=own) if r.slug == name else r for r in old.repos)))
    password_file().set(PASSWORD)
    if again:
        m.book.update(lambda old: replace(
            old, settings=MachineSettings(Network("0.0.0.0"), True)))
    talk = Talk(tmp_path, *([] if again else ["y", "y"]), commands=Tailscale())
    go(m, talk)
    [line] = [line for line in talk.shown.splitlines() if "this computer only" in line]
    assert "my-app" in line and "shop" not in line and "notes" not in line
    assert "settings" in line


@pytest.mark.parametrize("value,password", [
    (Network(), False), (Network(), True), (Network("0.0.0.0"), False),
    (Network("0.0.0.0"), True)])
def test_an_upgrade_asks_nothing_and_adds_no_problem(tmp_path, m, value, password):
    save(m, value, terminal=False)
    if password:
        password_file().set(PASSWORD)
    before = m.book.read()
    talk = Talk(tmp_path)
    s = go(m, talk, upgraded=True)
    assert "?" not in talk.shown and s.skipped == [] and m.book.read() == before
    assert s.restart_repos == set()
    assert s.works == []  # it is not on the saved address yet


# -- Tailscale ---------------------------------------------------------------------


def test_a_missing_tailscale_is_not_installed_by_enter(tmp_path, m):
    talk = Talk(tmp_path, "y", "", commands=Tailscale(installed=False))
    s, why = gives_up(m, talk)
    assert "https://tailscale.com/install.sh" in talk.shown and "uses sudo by itself" in talk.shown
    assert "was not installed" in why and "other devices" in why
    assert talk.commands.calls == []
    nothing_opened(m, s)


def test_a_missing_tailscale_is_installed_and_connected(tmp_path, m):
    tailscale = Tailscale(status("NeedsLogin", ""), status(), installed=False)
    talk = Talk(tmp_path, "y", "y", "y", PASSWORD, PASSWORD, "", commands=tailscale)
    s = go(m, talk)
    assert tailscale.names == ["curl", "sh", "tailscale", "sudo", "tailscale"]
    assert ["sudo", "tailscale", "up"] in tailscale.calls
    before = talk.shown.split("    sudo tailscale up")[0]
    assert "link" in before and "any device" in before
    assert saved(m).network == Network("tailscale", (NAME,)) and phone.done(s)


def test_an_installer_that_leaves_no_program(tmp_path, m):
    talk = Talk(tmp_path, "y", "y", commands=Tailscale(installed=False, installs=False))
    s, why = gives_up(m, talk)
    assert "cannot be found" in why
    nothing_opened(m, s)


def test_declining_sudo_ends_the_step(tmp_path, m):
    talk = Talk(tmp_path, "y", "", commands=Tailscale(status("Stopped")))
    s, why = gives_up(m, talk)
    assert "This was not run: sudo tailscale up" in why and "other devices" in why
    assert "sudo" not in talk.commands.names and not password_file().is_set()
    nothing_opened(m, s)


@pytest.mark.parametrize("answer", [
    status("NeedsLogin"), status("NeedsMachineAuth"), (1, "failed to connect to local tailscaled"),
    (0, ""), (0, "[]"), (0, "null"), (0, "{}"), 127])
def test_one_that_does_not_connect_opens_nothing(tmp_path, m, answer):
    talk = Talk(tmp_path, "y", "y", commands=Tailscale(answer, up=1))
    s, why = gives_up(m, talk)
    assert "Tailscale is not connected" in why
    assert talk.commands.names == ["tailscale", "sudo", "tailscale"]
    nothing_opened(m, s)


@pytest.mark.parametrize("answer", [
    status(name=""), status(name=None), (0, '{"BackendState": "Running"}'),
    (0, '{"BackendState": "Running", "Self": []}'),
    status(CurrentTailnet={"MagicDNSEnabled": False}),  # no device would find the name
])
def test_without_a_name_the_address_does(tmp_path, m, answer):
    s = go(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, "", commands=Tailscale(answer)))
    assert saved(m).network == Network("tailscale") and phone.done(s)


def test_names_already_there_stay_after_the_new_one(tmp_path, m):
    save(m, Network("127.0.0.1", ("other.example", NAME)), terminal=False)
    go(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, "", commands=Tailscale()))
    assert saved(m).network.allowed_hosts == (NAME, "other.example")


def test_connected_but_without_an_address_is_not_called_working(tmp_path, m, monkeypatch):
    monkeypatch.setattr(cli, "tailscale_address", lambda: None)
    s = go(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, "y", commands=Tailscale()))
    assert s.works == [] and len(s.skipped) == 1 and s.restart_manager


# -- the password --------------------------------------------------------------------


def test_a_password_is_asked_for_until_it_is_good(tmp_path, m):
    talk = Talk(tmp_path, "y", "short12", PASSWORD, "different1", PASSWORD, PASSWORD, "",
                commands=Tailscale())
    go(m, talk)
    assert "at least 8 characters" in talk.shown.split("New terminal password:")[1]
    assert "the two passwords differ" in talk.shown
    assert talk.shown.count("New terminal password:") == 3 and password_file().verify(PASSWORD)


@pytest.mark.parametrize("typed", [("",), ("short", ""), (PASSWORD, "", "")])
def test_without_a_password_nothing_opens(tmp_path, m, typed):
    s, why = gives_up(m, Talk(tmp_path, "y", *typed, commands=Tailscale()))
    assert "Without a terminal password other devices are not let in" in why
    assert not password_file().is_set()
    nothing_opened(m, s)


def test_a_password_that_cannot_be_saved_opens_nothing(tmp_path, m, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(PasswordFile, "set", full)
    s, why = gives_up(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, commands=Tailscale()))
    assert "No space left on device" in why
    nothing_opened(m, s)


# -- saving, and the terminal ----------------------------------------------------------


def test_a_refused_setting_is_passed_on(tmp_path, m, monkeypatch):
    def refuse(value):
        raise network.ValidationError("this machine does not like it")

    monkeypatch.setattr(network, "check", refuse)
    s, why = gives_up(m, Talk(tmp_path, "y", PASSWORD, PASSWORD, commands=Tailscale()))
    assert "this machine does not like it" in why
    nothing_opened(m, s)


@pytest.mark.parametrize("answer,on", [("", False), ("n", False), ("y", True)])
def test_the_terminal_is_on_only_after_a_yes(tmp_path, m, answer, on):
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, answer, commands=Tailscale())
    s = go(m, talk)
    assert f"{TERMINAL} [y/N]" in talk.shown and saved(m).terminal is on
    left = ["terminal" in what and "eyeball setup" in how for what, how in s.skipped]
    assert left == [True] * (not on)
    assert phone.done(s)


def test_a_terminal_that_is_on_is_not_asked_about(tmp_path, m):
    save(m, Network())
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, commands=Tailscale())
    go(m, talk)
    assert TERMINAL not in talk.shown and saved(m).terminal


def test_a_manager_that_stopped_answering(tmp_path):
    with FakeManager({}) as fake:
        pass
    s, why = gives_up(fake, Talk(tmp_path))
    assert "not answering" in why and len(s.skipped) == 1 and not phone.done(s)


# -- an answer that got lost, and older names --------------------------------------------


@pytest.mark.parametrize("arrived", [True, False])
def test_a_lost_answer_is_settled_by_asking_again(tmp_path, m, monkeypatch, arrived):
    real = ManagerApi.call

    def losing(self, method, path, body=None):
        if method == "PUT" and "network" in body:
            if arrived:
                real(self, method, path, body)
            raise ApiError(0, "the manager is not answering", {})
        return real(self, method, path, body)

    monkeypatch.setattr(ManagerApi, "call", losing)
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, "", commands=Tailscale())
    if arrived:
        s = go(m, talk)
        assert saved(m).network == Network("tailscale", (NAME,)) and s.restart_manager
    else:
        s, why = gives_up(m, talk)
        assert "not answering" in why
        nothing_opened(m, s)


def test_older_names_without_a_new_one_are_told(tmp_path, m):
    save(m, Network("127.0.0.1", ("old.example", "other.example")))
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, commands=Tailscale(status(name="")))
    go(m, talk)
    assert saved(m).network.allowed_hosts == ("old.example", "other.example")
    [line] = [line for line in talk.shown.splitlines() if "old.example" in line]
    assert "other.example" in line and ADDRESS in line and "old.example" not in talk.logged


def test_older_names_after_a_new_one_are_no_matter(tmp_path, m):
    save(m, Network("127.0.0.1", ("old.example",)))
    talk = Talk(tmp_path, "y", PASSWORD, PASSWORD, commands=Tailscale())
    go(m, talk)
    assert "old.example" not in talk.shown
