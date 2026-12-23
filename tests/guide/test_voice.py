"""The step that turns on voice, against the repo manager's own app. transcribe,
uv and git are stand-ins, and its port is a free one: a real transcribe may run
on the usual port of the computer that runs the tests."""

import http.server
import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import config, voice_setup
from eyeball.guide import flow, phone, voice
from eyeball.guide.managerapi import ManagerApi
from eyeball.guide.person import GaveUp
from eyeball.repobook import MachineSettings, Network
from eyeball.termlock import PasswordFile, config_dir
from manager_fakes import FakeRunner, free_port, set_up

from .fakes import (  # noqa: F401
    Commands, FakeManager, Running, Talk, nothing_real, program, setup_with)

pytestmark = pytest.mark.usefixtures("nothing_real")

TOKEN = "tok-secret-123"
QUESTION = "Do you want to talk to Claude by voice? [y/N]"
BOTH = ("Do you want to talk to Claude by voice, and turn on the terminal in your projects "
        "for it? [y/N]")
FROM_GIT = "git+https://github.com/antoniobruchidev/transcribe@v0.2.0"
FROM_ARCHIVE = "https://github.com/antoniobruchidev/transcribe/archive/refs/tags/v0.2.0.tar.gz"
ON = MachineSettings(terminal=True, voice=True)


class Service:
    """transcribe's own server; `port` 0 is any free one."""

    def __init__(self, port=0, health=None, accepts=(TOKEN,)):
        self.health = health or {"ok": True, "model": "small", "loaded": True}
        self.accepts = set(accepts)
        self.tokens = []  # what came as one
        service = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                sent = self.headers.get("Authorization", "").removeprefix("Bearer ")
                if sent:
                    service.tokens.append(sent)
                health = self.path == "/healthz"
                body = service.health if health else {}
                self.send_response(200 if health or sent in service.accepts else 401)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self._server.server_port
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01})
        self._thread.start()

    def close(self):
        self._server.shutdown()
        self._thread.join()
        self._server.server_close()


class Computer(Commands):
    """What is installed here, and what the commands of uv and transcribe do."""

    def __init__(self, port):
        super().__init__()
        self.port = port
        self.bin = Path.home() / ".local" / "bin"
        self.services = []
        self.apps = []  # that transcribe has a token for
        self.health = None  # of the service that its setup starts
        self.installs, self.sets_up = 0, 0  # how those two end
        self.help = 0, "--service"

    def has(self, *names):
        for name in names:
            path = program(self.bin / name)
            self.answers[str(path)] = getattr(self, f"_{name}")
        return self

    def serve(self, **how):
        self.services.append(Service(self.port, **how))
        return self.services[-1]

    def ran(self, *start):
        """The commands of a program, without its folder."""
        named = [[Path(argv[0]).name, *argv[1:]] for argv in self.calls]
        return [argv for argv in named if argv[:len(start)] == list(start)]

    def _git(self, argv):
        pytest.fail("setup only looks whether git is there")

    def _uv(self, argv):
        if argv[1:3] == ["tool", "install"]:
            if self.installs == 0:
                self.has("transcribe")
                self.help = 0, "--service"
            return self.installs
        return 1

    def _transcribe(self, argv):
        match argv[1:]:
            case ["setup", "--help"]:
                return self.help
            case ["setup", "--service"]:
                if self.sets_up == 0:
                    self.serve(**({"health": self.health} if self.health else {}))
                return self.sets_up
            case ["token", "list"]:
                return 0, "\n".join(self.apps)
            case ["token", "add", app]:
                self.apps.append(app)
                return 0, f"{TOKEN}\n"
            case ["token", "revoke", app]:
                self.apps.remove(app)
                return 0
        pytest.fail(f"unexpected: {argv}")


@pytest.fixture
def computer(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "no-programs"))
    monkeypatch.delenv("TRANSCRIBE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(voice, "_AMD", tmp_path / "no-kfd")
    monkeypatch.setattr(voice, "_START_SECONDS", 0.3)
    monkeypatch.setattr(voice, "_POLL_SECONDS", 0.02)
    port = free_port()
    monkeypatch.setattr(voice_setup, "DEFAULT_VOICE_URL", f"http://127.0.0.1:{port}")
    computer = Computer(port)
    yield computer
    for service in computer.services:
        service.close()


@pytest.fixture(autouse=True)
def _always(computer):
    """No test reaches the usual port, also one that does not name `computer`."""


@pytest.fixture
def m():
    running = Running()
    yield running
    running.close()


def save(m, settings):
    m.book.update(lambda old: type(old)(settings, old.repos))


def saved(m):
    return m.book.read().settings


def token_file():
    return config.user_config_dir() / "transcribe.json"


def ready(m, talk, **settings):
    s = setup_with(talk, m.runner if isinstance(m, Running) else FakeRunner(), **settings)
    s.api = ManagerApi(m.port)
    return s


def go(m, talk, **settings):
    s = ready(m, talk, **settings)
    voice.run(s)
    return s


def gives_up(m, talk, **settings):
    s = ready(m, talk, **settings)
    with pytest.raises(GaveUp) as why:
        voice.run(s)
    return s, str(why.value)


def left_off(m, s, before):
    assert saved(m) == before and s.works == [] and s.restart_repos == set()
    [(what, how)] = s.skipped
    assert "voice" in what and "eyeball setup" in how


def a_running_project(m):
    for name in ("my-app", "resting"):
        folder = Path.home() / name
        folder.mkdir()
        set_up(folder)
        m.book.add(folder)
    m.runner.start("my-app")


TERMINAL = MachineSettings(terminal=True)

# -- the question ----------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "n"])
@pytest.mark.parametrize("before,question", [(TERMINAL, QUESTION), (MachineSettings(), BOTH)])
def test_enter_leaves_it(tmp_path, m, computer, answer, before, question):
    save(m, before)
    computer.has("uv", "transcribe").serve()
    talk = Talk(tmp_path, answer, commands=computer)
    s, _ = gives_up(m, talk)
    assert question in talk.shown and talk.shown.count("[y/N]") == 1
    assert computer.calls == [] and not token_file().exists()
    left_off(m, s, before)


def test_one_yes_turns_on_both(tmp_path, m, computer):
    a_running_project(m)
    computer.has("transcribe").serve()
    talk = Talk(tmp_path, "y", commands=computer)
    s = ready(m, talk)
    s.skipped.append(phone.TERMINAL_OFF)  # refused a moment ago
    voice.run(s)
    assert BOTH in talk.shown and talk.shown.count("[y/N]") == 1
    assert "any command" in talk.shown.split(BOTH)[0]
    assert saved(m) == ON and s.skipped == [] and s.restart_repos == {"my-app"}
    assert s.works == [] and "once they have restarted" in talk.shown  # not before that
    assert not any(call[0] == "restart" for call in m.runner.calls)


@pytest.mark.parametrize("value,own", [
    (Network("0.0.0.0"), None), (Network("tailscale"), None), (Network(), Network("0.0.0.0"))])
def test_the_terminal_is_not_opened_to_others_without_a_password(
        tmp_path, m, computer, value, own):
    """`own`: the address of one project alone."""
    a_running_project(m)
    m.book.update(lambda old: replace(
        old, settings=MachineSettings(value),
        repos=tuple(replace(repo, network=own) for repo in old.repos)))
    talk = Talk(tmp_path, commands=computer)
    s, why = gives_up(m, talk)
    assert "[y/N]" not in talk.shown and "eyeball terminal-password" in why
    left_off(m, s, MachineSettings(value))


def test_that_is_looked_at_again_before_saving(tmp_path, m, computer):
    """An install takes minutes, and the manager's page stays usable."""
    computer.has("uv")
    install = computer.answers[str(computer.bin / "uv")]
    opened = MachineSettings(Network("0.0.0.0"))

    def meanwhile(argv):
        save(m, opened)
        return install(argv)

    computer.answers[str(computer.bin / "uv")] = meanwhile
    s, why = gives_up(m, Talk(tmp_path, "y", "y", commands=computer))
    assert "eyeball terminal-password" in why
    left_off(m, s, opened)


@pytest.mark.parametrize("before,answers,password", [
    (MachineSettings(Network("0.0.0.0")), "y", True),
    (MachineSettings(Network("0.0.0.0"), terminal=True), "y", False)])
def test_an_open_computer_with_a_password_or_with_the_terminal_on(
        tmp_path, m, computer, before, answers, password):
    save(m, before)
    if password:
        PasswordFile(config_dir() / "terminal_password").set("correct horse")
    computer.has("transcribe").serve()
    go(m, Talk(tmp_path, answers, commands=computer))
    assert saved(m) == MachineSettings(Network("0.0.0.0"), terminal=True, voice=True)


def test_exactly_these_settings_are_sent(tmp_path, computer):
    computer.has("transcribe").serve()
    settings = {"network": {"host": "127.0.0.1"}, "open_by_themselves": [], "terminal": False,
                "terminal_password": False, "voice": False}
    with FakeManager({"GET /api/settings": (200, settings), "PUT /api/settings": (200, settings),
                      "GET /api/repos": (200, {"repos": []})}) as fake:
        s = go(fake, Talk(tmp_path, "y", commands=computer))
        sent = [body for what, body in fake.requests if what.startswith("PUT")]
    assert sent == [{"terminal": True, "voice": True}]
    [line] = s.works  # nothing has to restart for it
    assert "Voice is on" in line


# -- transcribe is there already -----------------------------------------------------


@pytest.mark.parametrize("loaded", [True, False])
def test_one_that_answers_is_only_connected_to(tmp_path, m, computer, loaded):
    save(m, TERMINAL)
    computer.has("uv", "git", "transcribe").serve(
        health={"ok": True, "model": "small", "loaded": loaded})
    talk = Talk(tmp_path, "y", commands=computer)
    s = go(m, talk)
    assert computer.ran("uv") == computer.ran("transcribe", "setup") == []
    assert json.loads(token_file().read_text()) == {
        "url": f"http://127.0.0.1:{computer.port}", "token": TOKEN}
    assert saved(m) == ON and s.skipped == []
    assert (s.works != []) is loaded and ("has loaded its model" in talk.shown) is not loaded


def test_its_own_port_is_used(tmp_path, m, computer):
    save(m, TERMINAL)
    other = Service()
    computer.services.append(other)
    folder = Path.home() / ".config" / "transcribe"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"port": other.port}))
    computer.has("transcribe")
    go(m, Talk(tmp_path, "y", commands=computer))
    assert json.loads(token_file().read_text())["url"] == f"http://127.0.0.1:{other.port}"
    assert saved(m) == ON


def test_one_with_a_certificate_is_left_to_the_person(tmp_path, m, computer):
    save(m, TERMINAL)
    folder = Path.home() / ".config" / "transcribe"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps(
        {"host": "0.0.0.0", "tls_cert": "/a/cert.pem", "tls_key": "/a/key.pem"}))
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer.has("uv", "transcribe")))
    assert "voice-input.md" in why and computer.calls == []
    left_off(m, s, TERMINAL)


@pytest.mark.parametrize("health", [b"<html>", {"ok": True}, [1]])
def test_another_program_on_its_port(tmp_path, m, computer, health):
    save(m, TERMINAL)
    computer.has("uv").serve(health=health)
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer))
    assert str(computer.port) in why and computer.calls == []
    left_off(m, s, TERMINAL)


def test_a_token_of_another_eyeball_is_replaced_only_after_a_yes(tmp_path, m, computer):
    save(m, TERMINAL)
    computer.has("transcribe").serve()
    computer.apps = ["eyeball"]
    s, _ = gives_up(m, Talk(tmp_path, "y", "", commands=computer))
    assert computer.apps == ["eyeball"] and not token_file().exists()
    assert computer.ran("transcribe", "token", "revoke") == []
    left_off(m, s, TERMINAL)
    go(m, Talk(tmp_path, "y", "y", commands=computer))
    assert token_file().exists() and saved(m) == ON


def test_the_token_is_in_neither_the_log_nor_the_output(tmp_path, m, computer):
    talk = Talk(tmp_path, "y", "y", commands=computer.has("uv"))
    go(m, talk)
    assert json.loads(token_file().read_text())["token"] == TOKEN
    assert token_file().stat().st_mode & 0o777 == 0o600
    assert "token add eyeball" in talk.logged
    assert TOKEN not in talk.logged and TOKEN not in talk.shown
    assert not any(TOKEN in word for argv in computer.calls for word in argv)


@pytest.mark.parametrize("answer", [1, (0, "")])
def test_without_a_token_it_stays_off(tmp_path, m, computer, answer):
    save(m, TERMINAL)
    computer.has("transcribe").serve()
    computer.answers[f"{computer.bin}/transcribe token add"] = answer
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer))
    assert "access" in why
    left_off(m, s, TERMINAL)


@pytest.mark.parametrize("status,says", [
    ("error", "reports a problem"), ("unreachable", "does not answer"), ("failed", "access")])
def test_what_connecting_finds_decides(tmp_path, m, computer, monkeypatch, status, says):
    save(m, TERMINAL)
    computer.has("transcribe").serve()
    monkeypatch.setattr(voice_setup, "connect", lambda **_: status)
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer))
    assert says in why
    left_off(m, s, TERMINAL)


def test_a_token_that_cannot_be_saved(tmp_path, m, computer, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(voice_setup, "save_voice_user", full)
    save(m, TERMINAL)
    computer.has("transcribe").serve()
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer))
    assert "No space left on device" in why
    left_off(m, s, TERMINAL)


# -- installing it -------------------------------------------------------------------


@pytest.mark.parametrize("git,source", [(True, FROM_GIT), (False, FROM_ARCHIVE)])
def test_a_missing_one_is_installed_set_up_and_connected(tmp_path, m, computer, git, source):
    a_running_project(m)
    save(m, TERMINAL)
    computer.has("uv", *(["git"] if git else []))
    talk = Talk(tmp_path, "y", "y", commands=computer)
    s = go(m, talk)
    before = talk.shown.split("Download and install it? [y/N]")[0]
    assert "500 MB" in before and "3 GB" in before and "without a graphics card" in before
    assert "cpu" not in talk.shown
    assert computer.ran("uv") == [["uv", "tool", "install", source]]
    assert computer.ran("transcribe", "setup") == [["transcribe", "setup", "--service"]]
    asking = [kwargs for argv, kwargs in zip(computer.calls, computer.kwargs)
              if "install" in argv or "--service" in argv]
    assert len(asking) == 2 and not any("capture_output" in kwargs for kwargs in asking)
    assert saved(m) == ON and s.restart_repos == {"my-app"} and talk.unused == ""


def test_with_amd_graphics_cpu_is_the_easy_answer(tmp_path, m, computer, monkeypatch):
    save(m, TERMINAL)
    monkeypatch.setattr(voice, "_AMD", tmp_path)
    talk = Talk(tmp_path, "y", "y", commands=computer.has("uv"))
    go(m, talk)
    before, after = talk.shown.split("Download and install it? [y/N]")
    [line] = [line for line in before.splitlines() if "AMD" in line]
    assert "type cpu" in line and "for the device type cpu" in after  # Enter there is amd


def test_enter_downloads_nothing(tmp_path, m, computer):
    save(m, TERMINAL)
    s, why = gives_up(m, Talk(tmp_path, "y", "", commands=computer.has("uv")))
    assert "not installed" in why and computer.calls == []
    left_off(m, s, TERMINAL)


def test_without_uv_it_says_what_to_do(tmp_path, m, computer):
    save(m, TERMINAL)
    talk = Talk(tmp_path, "y", commands=computer)
    s, why = gives_up(m, talk)
    assert "uv" in why and "https://docs.astral.sh/uv/" in why and "eyeball setup" in why
    assert "500 MB" not in talk.shown
    left_off(m, s, TERMINAL)


@pytest.mark.parametrize("installed", [True, False])
def test_without_a_service_manager_nothing_is_downloaded(tmp_path, m, computer, installed):
    save(m, TERMINAL)
    m.runner.boot_supported = False
    computer.has("uv", *(["transcribe"] if installed else []))
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer))
    assert "transcribe serve" in why and (FROM_ARCHIVE in why) is not installed
    assert computer.calls == []
    left_off(m, s, TERMINAL)
    # Once the person runs it, that one is used.
    computer.has("transcribe").serve()
    go(m, Talk(tmp_path, "y", commands=computer))
    assert saved(m) == ON


def test_uv_may_put_it_in_a_folder_of_its_own(tmp_path, m, computer):
    save(m, TERMINAL)
    computer.has("uv")
    elsewhere = tmp_path / "elsewhere"

    def uv(argv):
        if argv[1:] == ["tool", "dir", "--bin"]:
            return 0, f"{elsewhere}\n"
        program(elsewhere / "transcribe")
        computer.answers[f"{elsewhere}/transcribe"] = computer._transcribe
        return 0

    computer.answers[str(computer.bin / "uv")] = uv
    go(m, Talk(tmp_path, "y", "y", commands=computer))
    assert [str(elsewhere / "transcribe"), "setup", "--service"] in computer.calls
    assert saved(m) == ON


def test_its_setup_finds_uv(tmp_path, m, computer):
    """It installs itself again for AMD graphics, with the uv on its PATH."""
    save(m, TERMINAL)
    go(m, Talk(tmp_path, "y", "y", commands=computer.has("uv")))
    [env] = [kwargs["env"] for argv, kwargs in zip(computer.calls, computer.kwargs)
             if "--service" in argv]
    assert env["PATH"].split(":")[-1] == str(computer.bin)


@pytest.mark.parametrize("ends", [dict(installs=2), dict(sets_up=1)])
def test_one_that_fails_leaves_voice_off_and_goes_on_later(tmp_path, m, computer, ends):
    save(m, TERMINAL)
    computer.has("uv")
    vars(computer).update(ends)
    s, why = gives_up(m, Talk(tmp_path, "y", "y", commands=computer))
    assert "exit code" in why
    left_off(m, s, TERMINAL)

    computer.installs = computer.sets_up = 0
    computer.calls.clear()
    go(m, Talk(tmp_path, "y", "y", commands=computer))
    # What is installed is not installed again.
    assert len(computer.ran("uv")) == ("installs" in ends) and saved(m) == ON


@pytest.mark.parametrize("which", ["uv", "transcribe"])
def test_ctrl_c_says_what_is_left_and_the_next_run_goes_on(
        tmp_path, m, computer, monkeypatch, which):
    save(m, TERMINAL)
    computer.has("uv", *(["transcribe"] if which == "transcribe" else []))
    command = {"uv": "uv tool install", "transcribe": "transcribe setup --service"}[which]
    computer.answers[f"{computer.bin}/{command}"] = KeyboardInterrupt()
    talk = Talk(tmp_path, "y", "y", commands=computer)
    with pytest.raises(KeyboardInterrupt):
        voice.run(ready(m, talk))
    left = {"uv": "transcribe is not installed", "transcribe": "its setup is not finished"}[which]
    assert "Voice is not ready yet" in talk.shown and left in talk.shown
    assert saved(m) == TERMINAL and not token_file().exists()
    del computer.answers[f"{computer.bin}/{command}"]
    go(m, Talk(tmp_path, "y", "y", commands=computer))
    assert saved(m) == ON


def test_one_too_old_for_this_is_replaced_after_a_yes(tmp_path, m, computer):
    """0.1.0 has no `setup --service`."""
    save(m, TERMINAL)
    computer.has("uv", "transcribe").help = 0, "usage: transcribe setup [-h]"
    talk = Talk(tmp_path, "y", "y", commands=computer)
    go(m, talk)
    before = talk.shown.split("Download and install it?")[0]
    assert "v0.2.0 replaces" in before and "graphics" in before.split("v0.2.0 replaces")[1]
    assert len(computer.ran("uv")) == 1 and saved(m) == ON


# -- voice that is on ----------------------------------------------------------------


def connected(computer, token=TOKEN):
    config.save_voice_user(f"http://127.0.0.1:{computer.port}", token)


@pytest.mark.parametrize("upgraded", [True, False])
def test_what_is_on_and_answers_is_left_alone(tmp_path, m, computer, upgraded):
    save(m, ON)
    connected(computer)
    computer.has("uv", "transcribe").serve()
    talk = Talk(tmp_path, commands=computer)
    s = go(m, talk, upgraded=upgraded)
    assert "?" not in talk.shown and computer.calls == [] and saved(m) == ON
    assert len(s.works) == 1 and s.skipped == [] and s.restart_repos == set()


@pytest.mark.parametrize("upgraded", [True, False])
def test_what_an_interrupted_run_left_to_restart(tmp_path, computer, upgraded):
    connected(computer)
    computer.serve()
    settings = {"network": {"host": "127.0.0.1"}, "terminal": True, "voice": True}
    rows = [{"slug": "my-app", "state": "running", "restart_needed": True},
            {"slug": "current", "state": "running", "restart_needed": False}]
    talk = Talk(tmp_path, commands=computer)
    with FakeManager({"GET /api/settings": (200, settings),
                      "GET /api/repos": (200, {"repos": rows})}) as fake:
        s = go(fake, talk, upgraded=upgraded)
    assert s.restart_repos == (set() if upgraded else {"my-app"})
    assert s.works == [] and "once they have restarted" in talk.shown


BROKEN = {"stopped": "does not answer", "failed": "reports a problem",
          "refused": "no longer accepts", "no token": "no access"}


def break_it(computer, how):
    if how != "no token":
        connected(computer, "old" if how == "refused" else TOKEN)
    if how == "failed":
        computer.serve(health={"ok": False, "model": "small", "loaded": False, "error": "x"})
    elif how != "stopped":
        computer.serve()


@pytest.mark.parametrize("how", BROKEN)
def test_what_is_on_and_broken_is_said_and_stays_on(tmp_path, m, computer, how):
    save(m, ON)
    computer.has("uv", "transcribe")
    break_it(computer, how)
    talk = Talk(tmp_path, "", commands=computer)
    s, _ = gives_up(m, talk)
    assert "Voice is on, but" in talk.shown and BROKEN[how] in talk.shown
    assert talk.shown.count("[y/N]") == 1 and saved(m) == ON and s.works == []
    assert computer.ran("transcribe", "setup", "--service") == []
    [(what, how_to)] = s.skipped
    assert "does not work" in what and "eyeball setup" in how_to


@pytest.mark.parametrize("how", BROKEN)
def test_an_upgrade_only_says_it(tmp_path, m, computer, how):
    save(m, ON)
    break_it(computer, how)
    talk = Talk(tmp_path, commands=computer)
    s = go(m, talk, upgraded=True)
    assert "[y/N]" not in talk.shown and BROKEN[how] in talk.shown
    assert computer.calls == [] and len(s.skipped) == 1 and s.works == []


@pytest.mark.parametrize("how,new_token", [
    ("stopped", False), ("refused", True), ("no token", True)])
def test_what_is_on_is_repaired(tmp_path, m, computer, how, new_token):
    a_running_project(m)
    save(m, ON)
    computer.has("uv", "transcribe")
    break_it(computer, how)
    talk = Talk(tmp_path, "y", commands=computer)
    s = go(m, talk)
    assert len(computer.ran("transcribe", "setup", "--service")) == (how == "stopped")
    assert computer.ran("uv") == [] and saved(m) == ON and s.skipped == []
    # A project reads the token when it starts.
    assert (s.restart_repos == {"my-app"}) or not new_token
    assert talk.shown.count("[y/N]") == 1


def test_a_service_elsewhere_is_never_replaced_by_one_here(tmp_path, m, computer):
    save(m, ON)
    config.save_voice_user("http://my-box.invalid:7390", TOKEN)
    s, why = gives_up(m, Talk(tmp_path, commands=computer.has("uv")))
    assert "another computer" in why and str(token_file()) in why and "my-box" not in why
    assert computer.calls == [] and saved(m) == ON


# -- another service, or another address ------------------------------------------------


def own_settings(**values):
    folder = Path.home() / ".config" / "transcribe"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.json").write_text(json.dumps({"preferred_language": "it", **values}))


@pytest.mark.parametrize("body", [{"ok": True}, {"ok": True, "loaded": True}])
@pytest.mark.parametrize("upgraded", [True, False])
def test_another_program_gets_no_token(tmp_path, m, computer, body, upgraded):
    save(m, ON)
    connected(computer)
    service = computer.has("uv", "transcribe").serve(health=body)
    talk = Talk(tmp_path, commands=computer)
    if upgraded:
        s = go(m, talk, upgraded=True)
    else:
        s, _ = gives_up(m, talk)
    assert "another program" in talk.shown and service.tokens == []
    assert s.works == [] and len(s.skipped) == 1 and saved(m) == ON


@pytest.fixture
def elsewhere(monkeypatch):
    """The service of this address counts as one on another computer."""
    from eyeball import cli

    monkeypatch.setattr(cli, "is_loopback", lambda host: False)


@pytest.mark.parametrize("before,answers", [(TERMINAL, "y"), (ON, None)])
@pytest.mark.parametrize("token", [{"token": "refused"}, {}])
def test_a_service_elsewhere_gets_no_token_from_here(
        tmp_path, computer, elsewhere, before, answers, token):
    computer.has("transcribe").serve()
    token_file().parent.mkdir(parents=True, exist_ok=True)
    token_file().write_text(json.dumps({"url": f"http://127.0.0.1:{computer.port}", **token}))
    held = token_file().read_text()
    settings = {"network": {"host": "127.0.0.1"}, "open_by_themselves": [], "terminal": True,
                "terminal_password": True, "voice": before.voice}
    talk = Talk(tmp_path, *([answers] if answers else []), commands=computer)
    with FakeManager({"GET /api/settings": (200, settings),
                      "GET /api/repos": (200, {"repos": []})}) as fake:
        s, _ = gives_up(fake, talk)
        assert not any(what.startswith("PUT") for what, _ in fake.requests)
    assert token_file().read_text() == held and computer.calls == []
    assert "transcribe token add eyeball" in talk.shown and str(token_file()) in talk.shown


def test_a_tunnel_to_another_one_gets_no_token_from_here(tmp_path, m, computer):
    """It answers here, but not where the transcribe of this computer would."""
    save(m, TERMINAL)
    tunnel = Service(accepts=())
    computer.services.append(tunnel)
    config.save_voice_user(f"http://127.0.0.1:{tunnel.port}", "refused")
    held = token_file().read_text()
    s, _ = gives_up(m, Talk(tmp_path, "y", commands=computer.has("transcribe")))
    assert token_file().read_text() == held and computer.calls == []
    left_off(m, s, TERMINAL)


def test_a_tunnel_that_is_down_is_not_replaced_by_an_install(tmp_path, m, computer):
    save(m, TERMINAL)
    config.save_voice_user(f"http://127.0.0.1:{free_port()}", TOKEN)
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer.has("uv")))
    assert str(token_file()) in why and computer.calls == []
    left_off(m, s, TERMINAL)


def moved(computer, token):
    """transcribe.json has an address where nothing answers, such as a tunnel
    that is down; the transcribe of this computer has another."""
    dead = f"http://127.0.0.1:{free_port()}"
    token_file().parent.mkdir(parents=True, exist_ok=True)
    token_file().write_text(json.dumps({"url": dead, **token}))
    own_settings(port=computer.port)
    return dead


def first(before):
    """The answer to the voice question, where it is asked."""
    return ["y"] if before == TERMINAL else []


@pytest.mark.parametrize("before", [TERMINAL, ON])
@pytest.mark.parametrize("runs", [True, False])
@pytest.mark.parametrize("token", [{"token": "remote-token"}, {}])
def test_a_saved_address_is_kept_by_enter(tmp_path, m, computer, before, runs, token):
    save(m, before)
    dead = moved(computer, token)
    held, stamp = token_file().read_bytes(), token_file().stat().st_mtime_ns
    computer.has("uv", "transcribe")
    if runs:
        computer.serve()
    m.runner.own_services["transcribe"] = lambda: pytest.fail("started before a yes")
    talk = Talk(tmp_path, *first(before), "", commands=computer)
    s, why = gives_up(m, talk)
    [question] = [line for line in talk.shown.splitlines() if "from now on" in line]
    assert dead in question and f"http://127.0.0.1:{computer.port}" in question
    assert ("replace" in talk.shown.split("from now on")[0]) is bool(token)
    assert (token_file().read_bytes(), token_file().stat().st_mtime_ns) == (held, stamp)
    assert computer.calls == [] and [service.tokens for service in computer.services] in ([], [[]])
    assert dead in why and str(token_file()) in why
    assert saved(m) == before and s.works == [] and len(s.skipped) == 1
    assert talk.shown.count("[y/N]") == len(first(before)) + 1


@pytest.mark.parametrize("before", [TERMINAL, ON])
def test_a_saved_address_is_replaced_after_a_yes(tmp_path, m, computer, before):
    a_running_project(m)
    save(m, before)
    (tmp_path / "own").write_text(TOKEN)
    moved(computer, {"token_file": str(tmp_path / "own")})
    computer.has("transcribe").serve()
    talk = Talk(tmp_path, *first(before), "y", commands=computer)
    s = go(m, talk)
    assert json.loads(token_file().read_text()) == {
        "url": f"http://127.0.0.1:{computer.port}", "token_file": str(tmp_path / "own")}
    assert computer.calls == [] and saved(m) == ON and s.restart_repos == {"my-app"}
    assert talk.unused == "" and talk.shown.count("[y/N]") == len(first(before)) + 1


@pytest.mark.parametrize("before", [TERMINAL, ON])
def test_a_token_that_the_other_one_refuses_is_replaced_after_that_yes(
        tmp_path, m, computer, before):
    save(m, before)
    moved(computer, {"token": "remote-token"})
    computer.has("transcribe").serve()
    go(m, Talk(tmp_path, *first(before), "y", commands=computer))
    assert json.loads(token_file().read_text()) == {
        "url": f"http://127.0.0.1:{computer.port}", "token": TOKEN}


def test_a_saved_address_stays_when_its_token_does(tmp_path, m, computer):
    save(m, TERMINAL)
    moved(computer, {"token": "remote-token"})
    held = token_file().read_bytes()
    computer.has("transcribe").serve()
    computer.answers[f"{computer.bin}/transcribe token add"] = 1
    s, _ = gives_up(m, Talk(tmp_path, "y", "y", commands=computer))
    assert token_file().read_bytes() == held
    left_off(m, s, TERMINAL)


def test_a_yes_to_the_address_alone_revokes_nothing(tmp_path, m, computer):
    """With no token on file, that question says nothing of tokens."""
    save(m, TERMINAL)
    moved(computer, {})
    held = token_file().read_bytes()
    computer.has("transcribe").serve()
    computer.apps = ["eyeball"]
    talk = Talk(tmp_path, "y", "y", "", commands=computer)
    s, _ = gives_up(m, talk)
    assert "Revoke it and create a new one?" in talk.shown and computer.apps == ["eyeball"]
    assert token_file().read_bytes() == held
    left_off(m, s, TERMINAL)


def test_an_address_that_its_setup_changes_is_asked_about_too(tmp_path, m, computer):
    save(m, TERMINAL)
    connected(computer, "remote-token")
    held, other = token_file().read_bytes(), free_port()
    computer.has("transcribe")

    def sets_up(argv):
        own_settings(port=other)
        computer.services.append(Service(other))
        return 0

    computer.answers[f"{computer.bin}/transcribe setup --service"] = sets_up
    talk = Talk(tmp_path, "y", "y", "", commands=computer)
    s, _ = gives_up(m, talk)
    assert f"http://127.0.0.1:{other} from now on" in talk.shown
    assert token_file().read_bytes() == held
    assert [service.tokens for service in computer.services] == [[]]
    left_off(m, s, TERMINAL)


REPLACING = ("Replace it with a new token? [y/N]", "from now on, instead of", "Revoke it",
             "Connect Eyeball")


@pytest.mark.parametrize("answer", ["", "y"])
@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("in_a_file", [True, False])
@pytest.mark.parametrize("before", [TERMINAL, ON])
@pytest.mark.parametrize("path", ["not installed", "stopped", "refused", "moved"])
def test_a_token_on_file_is_replaced_only_after_one_yes(
        tmp_path, m, computer, path, before, in_a_file, listed, answer):
    save(m, before)
    own = tmp_path / "own"
    own.write_text("remote-token")
    token = {"token_file": str(own)} if in_a_file else {"token": "remote-token"}
    if path == "moved":
        moved(computer, token)
    else:
        token_file().parent.mkdir(parents=True, exist_ok=True)
        token_file().write_text(json.dumps(
            {"url": f"http://127.0.0.1:{computer.port}", **token}))
    held = token_file().read_bytes()
    computer.apps = ["eyeball"] if listed else []
    computer.has("uv", *([] if path == "not installed" else ["transcribe"]))
    if path in ("refused", "moved"):
        computer.serve()
    elif path == "stopped":
        m.runner.own_services["transcribe"] = computer.serve
    other_yes = ["y"] if path in ("not installed", "stopped") else []
    talk = Talk(tmp_path, *first(before), *other_yes, answer, commands=computer)
    if answer:
        go(m, talk)
        assert json.loads(token_file().read_text()) == {
            "url": f"http://127.0.0.1:{computer.port}", "token": TOKEN}
        assert saved(m) == ON
    else:
        s, _ = gives_up(m, talk)
        assert token_file().read_bytes() == held and saved(m) == before
        assert computer.apps == (["eyeball"] if listed else [])
    assert talk.unused == "" and own.read_text() == "remote-token"
    assert sum(talk.shown.count(question) for question in REPLACING) == 1
    warned = min(talk.shown.find(q) for q in REPLACING if q in talk.shown)
    assert ("stays as it is" if in_a_file else "cannot be read back") in talk.shown[:warned]


def test_a_saved_address_is_replaced_only_once_the_other_one_works(tmp_path, m, computer):
    save(m, TERMINAL)
    moved(computer, {"token": TOKEN})
    held = token_file().read_text()
    computer.has("transcribe")
    gives_up(m, Talk(tmp_path, "y", "y", "", commands=computer))  # no to its setup
    assert token_file().read_text() == held
    go(m, Talk(tmp_path, "y", "y", "y", commands=computer))
    assert json.loads(token_file().read_text())["url"] == f"http://127.0.0.1:{computer.port}"
    assert saved(m) == ON


@pytest.mark.parametrize("before", [TERMINAL, ON])
def test_a_saved_address_that_is_none_is_explained(tmp_path, m, computer, before):
    save(m, before)
    token_file().parent.mkdir(parents=True, exist_ok=True)
    token_file().write_text('{"url": "my-box.example.ts.net:7390"}')
    computer.has("uv", "transcribe").serve()
    talk = Talk(tmp_path, *first(before), commands=computer)
    s, why = gives_up(m, talk)
    assert "http://" in why and str(token_file()) in why and "my-box" not in why
    assert token_file().read_text() == '{"url": "my-box.example.ts.net:7390"}'
    assert computer.calls == [] and saved(m) == before


@pytest.mark.parametrize("port", ["abc", "7390", 0, 70000, True, None, 1.5])
def test_a_port_that_is_none_is_explained(tmp_path, m, computer, port):
    save(m, TERMINAL)
    own_settings(port=port)
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer.has("uv", "transcribe")))
    assert "port" in why and "transcribe/config.json" in why and computer.calls == []
    left_off(m, s, TERMINAL)


# -- a transcribe that is set up but stopped ----------------------------------------------


@pytest.mark.parametrize("before", [TERMINAL, ON])
def test_one_that_is_stopped_is_only_started(tmp_path, m, computer, before):
    save(m, before)
    connected(computer)
    own_settings(device="cuda", port=computer.port)
    m.runner.own_services["transcribe"] = computer.serve
    computer.has("uv", "transcribe")
    talk = Talk(tmp_path, *(["y"] if before == TERMINAL else []), "y", commands=computer)
    s = go(m, talk)
    assert ("start_service", "transcribe") in m.runner.calls and computer.calls == []
    assert saved(m) == ON and len(s.works) == 1 and talk.unused == ""


@pytest.mark.parametrize("command", [None, "turn-it-on transcribe"])
def test_one_that_does_not_start_with_the_computer_is_said(tmp_path, m, computer, command):
    save(m, TERMINAL)
    m.runner.own_services["transcribe"] = computer.serve
    m.runner.service_boot_command = command
    talk = Talk(tmp_path, "y", "y", commands=computer.has("transcribe"))
    s = go(m, talk)
    assert saved(m) == ON and ("start with the computer" in talk.shown) is bool(command)
    assert [how for _, how in s.skipped] == ([f"run {command}"] if command else [])
    assert command is None or command in talk.shown


def test_enter_does_not_start_it(tmp_path, m, computer):
    save(m, TERMINAL)
    m.runner.own_services["transcribe"] = computer.serve
    s, why = gives_up(m, Talk(tmp_path, "y", "", commands=computer.has("transcribe")))
    assert "not started" in why and m.runner.calls == [] and computer.calls == []
    left_off(m, s, TERMINAL)


def test_a_model_that_fails_again_is_not_called_loading(tmp_path, m, computer):
    save(m, TERMINAL)
    broken = {"ok": False, "model": "small", "loaded": False, "error": "x"}
    service = computer.serve(health=broken)
    seen = []

    def start():
        service.health = {"ok": True, "model": "small", "loaded": False}
        threading.Timer(0.1, lambda: (seen.append(1), setattr(service, "health", broken))).start()

    m.runner.own_services["transcribe"] = start
    own_settings(port=computer.port)
    s, why = gives_up(m, Talk(tmp_path, "y", "y", "", commands=computer.has("transcribe")))
    assert seen and "was not set up" in why
    left_off(m, s, TERMINAL)


@pytest.mark.parametrize("how", ["refused", "silent"])
@pytest.mark.parametrize("device,cpu", [("cuda", False), ("cpu", True)])
def test_its_setup_comes_only_after_a_start_that_failed_and_a_second_yes(
        tmp_path, m, computer, monkeypatch, how, device, cpu):
    save(m, TERMINAL)
    monkeypatch.setattr(voice, "_AMD", tmp_path)
    own_settings(device=device, port=computer.port)
    m.runner.own_services["transcribe"] = lambda: None
    if how == "refused":
        m.runner.broken["start_service"] = "it is not well"
    talk = Talk(tmp_path, "y", "y", "", commands=computer.has("uv", "transcribe"))
    s, why = gives_up(m, talk)
    asked = talk.shown.split("Run its setup now? [y/N]")[0]
    assert "replace" in asked and "graphics" in asked and "was not set up" in why
    assert ("type cpu" in talk.shown) is cpu
    assert how == "silent" or "it is not well" in talk.shown
    assert computer.ran("transcribe", "setup", "--service") == []
    left_off(m, s, TERMINAL)
    talk = Talk(tmp_path, "y", "y", "y", commands=computer)
    go(m, talk)
    assert ("cpu" in talk.shown.split("Run its setup now? [y/N]")[1]) is cpu and saved(m) == ON


def test_services_that_cannot_be_asked_about(tmp_path, m, computer):
    save(m, TERMINAL)
    m.runner.broken["has_service"] = "no bus"
    s, why = gives_up(m, Talk(tmp_path, "y", commands=computer.has("uv", "transcribe")))
    assert "no bus" in why and computer.calls == []
    left_off(m, s, TERMINAL)


@pytest.mark.parametrize("help_", [(1, "Traceback"), (127, ""), (2, "")])
def test_one_that_does_not_run_is_not_replaced(tmp_path, m, computer, help_):
    save(m, TERMINAL)
    computer.has("uv", "transcribe").help = help_
    talk = Talk(tmp_path, "y", commands=computer)
    s, why = gives_up(m, talk)
    assert f"exit code {help_[0]}" in why and "replaces" not in talk.shown
    assert computer.ran("uv") == []
    left_off(m, s, TERMINAL)


def test_without_a_service_manager_a_finished_setup_is_not_suggested_again(
        tmp_path, m, computer):
    save(m, TERMINAL)
    own_settings(device="cuda")
    m.runner.boot_supported = False
    _, why = gives_up(m, Talk(tmp_path, "y", commands=computer.has("uv", "transcribe")))
    assert "transcribe serve" in why and "transcribe setup" not in why


@pytest.mark.parametrize("before,answers", [(TERMINAL, "yy"), (ON, "y")])
def test_a_terminal_switched_off_meanwhile(tmp_path, m, computer, before, answers):
    save(m, before)
    connected(computer)

    def meanwhile():
        save(m, replace(before, terminal=False))
        computer.serve()

    m.runner.own_services["transcribe"] = meanwhile
    talk = Talk(tmp_path, *answers, commands=computer.has("transcribe"))
    s, why = gives_up(m, talk)
    assert "Voice needs it" in why and "Voice is on, and" not in talk.shown
    assert not saved(m).terminal and s.works == [] and len(s.skipped) == 1


def test_a_damaged_file_is_named_without_what_is_in_it(tmp_path, m, computer):
    save(m, ON)
    token_file().parent.mkdir(parents=True, exist_ok=True)
    token_file().write_text(f'{{"token": "{TOKEN}"')
    talk = Talk(tmp_path, commands=computer.has("transcribe"))
    s, why = gives_up(m, talk)
    assert str(token_file()) in why and TOKEN not in why + talk.shown + talk.logged


def test_an_upgrade_asks_nothing_about_voice_that_is_off(tmp_path, m, computer):
    talk = Talk(tmp_path, commands=computer)
    s = go(m, talk, upgraded=True)
    assert talk.shown == "" and s.skipped == s.works == []


def test_a_manager_that_stopped_answering(tmp_path, computer):
    with FakeManager({}) as fake:
        pass
    s, why = gives_up(fake, Talk(tmp_path, commands=computer))
    assert "not answering" in why and len(s.skipped) == 1


def test_it_comes_after_the_phone():
    assert flow.STEPS.index(voice) == flow.STEPS.index(phone) + 1
