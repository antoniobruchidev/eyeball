"""`eyeball setup` as a whole."""

import io
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from eyeball import adoption, cli, config, hostservers, manager, runner, voice_setup
from eyeball.guide import claude, finish, flow, managerapi, phone, service, upgrade, voice
from eyeball.guide.managerapi import ManagerApi
from eyeball.guide.person import GaveUp, Person, Stop
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.remoteauth import OWNER
from eyeball.repobook import MachineSettings, Network, RepoBook
from eyeball.runner import DetachedManager, DetachedRunner, RunnerError
from eyeball.termlock import PasswordFile, config_dir
from manager_fakes import FakeRunner, free_port, set_up

from .fakes import (  # noqa: F401
    FakeManager, Restarting, Talk, Terminal, nothing_real, program)
from .test_phone import ADDRESS, NAME, PASSWORD
from .test_phone import status as tailscale_status
from .test_voice import TOKEN, Computer

pytestmark = pytest.mark.usefixtures("nothing_real")


class _Tty(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def talk(tmp_path, monkeypatch):
    """Setup on a terminal, talking to this one; a test gives the steps."""
    talk = Talk(tmp_path)
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(flow, "Person", lambda log, stdin, stdout: talk.person)
    monkeypatch.setattr(runner, "detect", lambda: FakeRunner())
    return talk


def _steps(monkeypatch, *steps):
    monkeypatch.setattr(flow, "STEPS", [SimpleNamespace(run=step) for step in steps])


def _raising(error):
    def step(s):
        raise error
    return step


def test_each_step_gets_what_the_command_was_told(talk, monkeypatch):
    seen = []
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    _steps(monkeypatch, seen.append, seen.append)
    assert cli.main(["setup", "--upgraded", "--previous", "the way back"]) == 0
    first, second = seen
    assert first is second and first.person is talk.person
    assert (first.upgraded, first.previous) == (True, "the way back")
    assert first.in_eyeball_terminal is True
    assert first.started_here == set() and first.restart_repos == set()


def test_a_step_that_gives_up_does_not_keep_the_end_away(talk, monkeypatch):
    def works(s):
        s.works.append("The last step")
        s.skipped.append(("The phone", "run eyeball setup"))

    _steps(monkeypatch, _raising(GaveUp("Not this time.")), works, _raising(GaveUp("Nor now.")),
           lambda s: finish._sum_up(s, []))
    assert flow.main(False, None) == 0
    assert "Not this time." in talk.shown
    summary = talk.shown.split("Nor now.")[1]
    assert "The last step" in summary and "The phone (run eyeball setup)" in summary


def test_a_step_that_says_nothing_leaves_no_empty_line(talk, monkeypatch):
    _steps(monkeypatch, lambda s: s.person.say("One."), lambda s: None, lambda s: None,
           lambda s: s.person.say("Two."), lambda s: finish._sum_up(s, []))
    assert flow.main(False, None) == 0
    assert "One.\n\nTwo.\n\nTo upgrade" in talk.shown
    assert "\n\n\n" not in talk.shown


def test_the_end_is_the_last_step():
    assert flow.STEPS[-1] is finish


def test_a_stop_ends_it_with_the_reason(talk, monkeypatch):
    _steps(monkeypatch, _raising(Stop("The port is taken.")), lambda s: pytest.fail("went on"))
    assert flow.main(False, None) == 1
    assert "The port is taken." in talk.shown


def test_ctrl_c_ends_it_and_says_how_to_go_on(talk, monkeypatch):
    _steps(monkeypatch, _raising(KeyboardInterrupt()), lambda s: pytest.fail("went on"))
    assert flow.main(False, None) == 130
    assert talk.shown.endswith("To go on, run: eyeball setup\n")


def test_a_system_that_does_not_answer_is_said_plainly(talk, monkeypatch):
    def broken():
        raise RunnerError("no bus\nRun this from a normal login session")

    monkeypatch.setattr(runner, "detect", broken)
    _steps(monkeypatch, lambda s: pytest.fail("went on"))
    assert flow.main(False, None) == 1
    assert "no bus" in talk.shown and "eyeball setup" in talk.shown


@pytest.mark.parametrize("stdin,uid,says", [
    (io.StringIO("y\n"), 1000, "terminal"), (None, 1000, "terminal"), (_Tty(), 0, "root")])
def test_it_refuses_before_any_change(talk, monkeypatch, capsys, stdin, uid, says):
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    _steps(monkeypatch, lambda s: pytest.fail("went on"))
    before = sorted(config_dir().parent.rglob("*"))
    assert flow.main(False, None) == 1
    assert says in capsys.readouterr().err
    assert talk.shown == talk.logged == ""
    assert sorted(config_dir().parent.rglob("*")) == before


def test_claude_is_on_the_path_before_the_manager_saves_it(talk, monkeypatch, tmp_path):
    found = program(Path.home() / ".local" / "bin" / "claude")
    talk.commands.answers[f"{found} auth status"] = (0, '{"loggedIn": true}')
    monkeypatch.setenv("PATH", str(tmp_path))
    paths = []
    with FakeManager({"GET /api/repos": (200, {"repos": []})}) as fake:
        def bring_up():
            paths.append(os.environ["PATH"])
            return manager.Installed(fake.port, "log", None, True, MachineSettings())

        monkeypatch.setattr(manager, "bring_up", bring_up)
        monkeypatch.setattr(flow, "STEPS", [claude, service])
        monkeypatch.setattr(adoption, "find_units", lambda run: [])
        assert flow.main(False, None) == 0
    assert paths == [f"{tmp_path}:{Path.home()}/.local/bin"]


def test_the_scripts_options_are_not_in_the_help(capsys):
    for words in (["--help"], ["setup", "--help"]):
        cli.main(words)
        shown = capsys.readouterr().out
        assert "setup" in shown and "--upgraded" not in shown and "--previous" not in shown


# -- the real process ----------------------------------------------------------


@pytest.fixture
def fresh_computer(tmp_path, monkeypatch):
    """No Claude Code, and no systemctl on the PATH, as where there is no
    systemd; curl brings an installer that works."""
    home, bin_ = Path.home(), tmp_path / "bin"
    installer = """mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/claude" <<'CLAUDE'
#!/bin/sh
case "$*" in
"auth login") echo "signing in"; : > "$HOME/signed-in" ;;
"auth status") test -e "$HOME/signed-in" && echo '{"loggedIn": true}' && exit
               echo '{"loggedIn": false}'; exit 1 ;;
esac
CLAUDE
chmod +x "$HOME/.local/bin/claude\""""
    program(bin_ / "curl", f"while [ \"$1\" != -o ]; do shift; done\ncat > \"$2\" <<'END'\n"
                           f"{installer}\nEND")
    for name in ("sh", "bash", "cat", "mkdir", "chmod"):
        (bin_ / name).symlink_to(f"/bin/{name}")
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv(manager._PORT_VARIABLE, str(free_port()))
    yield home
    try:
        DetachedRunner().stop("my-app")
    finally:
        process = DetachedManager()
        process.stop(process.NAME)
    assert hostservers.manager() is None and hostservers.live() == []


_SETUP = "from eyeball import cli; sys.exit(cli.main(['setup']))"
_PHONE = "Will you use Eyeball from your phone or another computer?"
_VOICE = "Do you want to talk to Claude by voice"


def _ended(terminal) -> int:
    return terminal.process.wait(20)


def test_setup_on_a_fresh_computer_and_again(fresh_computer, tmp_path):
    # Set up before, so that it has ports nobody uses and not the usual ones.
    (fresh_computer / "my-app").mkdir()
    set_up(fresh_computer / "my-app")
    with Terminal(tmp_path / "unused", _SETUP) as terminal:
        terminal.wait_for("https://claude.ai/install.sh")
        terminal.wait_for("[y/N] ")
        terminal.type("y\n")
        terminal.wait_for("Sign in now? [y/N] ")
        terminal.type("y\n")
        terminal.wait_for("signing in")
        terminal.wait_for("Which project folder", 60)
        terminal.type("~/my-\t\n")  # Tab completes it
        terminal.wait_for("Start Eyeball for this project? [y/N] ")
        terminal.type("y\n")
        terminal.wait_for("Eyeball is running for my-app", 60)
        terminal.wait_for(_PHONE, 60)
        terminal.type("\n")  # Enter leaves it
        terminal.wait_for(_VOICE)
        terminal.type("\n")
        shown = terminal.wait_for("eyeball uninstall", 60)
        assert _ended(terminal) == 0
    port = manager._port()
    [project] = hostservers.live()
    # No screen, and only this computer: the way in is ssh.
    assert (f"ssh -L {port}:127.0.0.1:{port} -L {project.port}:127.0.0.1:{project.port} "
            f"-L {project.port + 1}:127.0.0.1:{project.port + 1} ") in shown
    assert "Running projects: my-app" in shown and "eyeball manager install" in shown
    assert f"http://127.0.0.1:{port}" in shown
    pid = hostservers.manager().pid
    [project] = hostservers.live()
    assert (project.slug, project.path) == ("my-app", str(fresh_computer / "my-app"))
    assert runner.read_service_env()["PATH"].endswith(f":{fresh_computer}/.local/bin")
    log = config_dir() / "setup.log"
    assert log.stat().st_mode & 0o777 == 0o600
    assert "auth login" in log.read_text() and "signing in" not in log.read_text()

    with Terminal(tmp_path / "unused", _SETUP) as terminal:
        terminal.wait_for(_PHONE, 60)
        terminal.type("\n")
        terminal.wait_for(_VOICE)
        terminal.type("\n")
        shown = terminal.wait_for("eyeball uninstall", 60)
        assert _ended(terminal) == 0
    assert shown.count("[y/N]") == 2 and "Which" not in shown and "my-app" in shown
    assert hostservers.manager().pid == pid and hostservers.live() == [project]

    _the_real_manager_and_project_restart(tmp_path, project)


def _the_real_manager_and_project_restart(tmp_path, before):
    """As after a setup that ended once the settings were saved."""
    RepoBook().update(lambda book: replace(book, settings=replace(
        book.settings, terminal=True, network=Network(allowed_hosts=("box",)))))
    api = ManagerApi(manager._port())
    old = api.call("GET", "/api/repos")["machine"]
    assert old["restart_needed"]
    with Terminal(tmp_path / "unused", _SETUP) as terminal:
        terminal.wait_for(_PHONE, 60)
        terminal.type("\n")
        terminal.wait_for(_VOICE)
        terminal.type("\n")
        terminal.wait_for("The repo manager has restarted.", 60)
        terminal.wait_for("my-app: no open terminals or chats")
        terminal.wait_for("Restart them now? Their open terminals and chats end. [y/N] ")
        terminal.type("y\n")
        shown = terminal.wait_for("eyeball uninstall", 60)
        assert _ended(terminal) == 0
    listed = api.call("GET", "/api/repos")
    assert listed["machine"]["instance"] != old["instance"]
    assert not listed["machine"]["restart_needed"]
    [row], [after] = listed["repos"], hostservers.live()
    assert (row["state"], row["restart_needed"]) == ("running", False)
    assert after.pid != before.pid and after.port == before.port
    assert "Restarting my-app (" not in shown


def test_the_page_opens_from_the_real_process(fresh_computer, tmp_path, monkeypatch):
    """With a screen, by a stand-in for the program that finds the browser."""
    seen = tmp_path / "seen"
    program(tmp_path / "bin" / "xdg-open", f'echo "$1" > {seen}')
    with Terminal(tmp_path / "unused", _SETUP, DISPLAY=":0") as terminal:
        terminal.wait_for("https://claude.ai/install.sh")
        terminal.wait_for("[y/N] ")
        terminal.type("\n")
        terminal.wait_for("Which project folder", 60)
        terminal.type("\n")
        terminal.wait_for(_PHONE, 60)
        terminal.type("\n")
        terminal.wait_for(_VOICE)
        terminal.type("\n")
        terminal.wait_for("eyeball uninstall", 60)
        assert _ended(terminal) == 0
    assert seen.read_text() == f"http://127.0.0.1:{manager._port()}\n"


def test_ctrl_c_at_a_question_of_the_real_process(fresh_computer, tmp_path):
    with Terminal(tmp_path / "unused", _SETUP) as terminal:
        terminal.wait_for("[y/N] ")
        terminal.type("\x03")
        terminal.wait_for("To go on, run: eyeball setup")
        assert _ended(terminal) == 130
    assert hostservers.manager() is None


def test_without_a_terminal_nothing_changes(fresh_computer):
    done = subprocess.run(
        [sys.executable, "-m", "eyeball.cli", "setup"], stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=30)
    assert done.returncode == 1 and "terminal" in done.stderr
    assert not config_dir().exists() and not list(fresh_computer.iterdir())


def test_no_stand_in_is_written_outside_a_temporary_folder(tmp_path):
    (tmp_path / "link").symlink_to("/usr/bin/env")
    for path in (tmp_path / "link", Path("/usr/bin/env")):
        with pytest.raises(AssertionError):
            program(path)


# -- interrupted, and run again ----------------------------------------------------


class Everything(Computer):
    """Every program that setup runs when each answer is yes."""

    def __init__(self, port):
        super().__init__(port)
        self.signed_in = False
        self.connected = False
        claude_, tailscale = self.bin / "claude", self.bin / "tailscale"
        self.has("uv")
        self.answers.update({
            "curl": self._download,
            "bash ": lambda argv: bool(program(claude_)) - 1,
            "sh ": lambda argv: bool(program(tailscale)) - 1,
            f"{claude_} auth login": self._sign_in,
            f"{claude_} auth status":
                lambda argv: (0, json.dumps({"loggedIn": self.signed_in})),
            f"{tailscale} status --json": lambda argv: tailscale_status(
                "Running" if self.connected else "NeedsLogin"),
            "sudo tailscale up": self._connect,
        })

    def _download(self, argv):
        Path(argv[argv.index("-o") + 1]).write_text("true\n")
        return 0

    def _sign_in(self, argv):
        self.signed_in = True
        return 0

    def _connect(self, argv):
        self.connected = True
        return 0


class Interrupter:
    """Counts what setup does, and presses Ctrl-C at one of these points."""

    def __init__(self):
        self.passed = []
        self.at = None  # the number of the point; None never presses

    def point(self, name):
        self.passed.append(name)
        if len(self.passed) - 1 == self.at:
            self.at = None
            raise KeyboardInterrupt


ANSWERS = {  # by how the question starts
    "Download and run it?": "y",
    "You are not signed in to Claude Code": "y",
    "Sign in now?": "y",
    "Which project folder": "~/my-app",
    "Set up this project": "y",
    "Start Eyeball for this project?": "y",
    "Should Eyeball for my-app start": "y",
    "Will you use Eyeball from your phone": "y",
    "Run this command as administrator?": "y",
    "New terminal password:": PASSWORD,
    "Repeat it:": PASSWORD,
    "Turn on the terminal in your projects?": "y",
    "Do you want to talk to Claude by voice": "y",
    "Download and install it?": "y",
    "Run its setup now?": "y",
    "Revoke it and create a new one?": "y",
    "Restart them now?": "y",
    "Let it in?": "y",
    "Press Enter to go on.": "",
    "Show a code to connect a phone now?": "",
}


class House:
    """A whole computer of stand-ins around the manager's own app."""

    def __init__(self, tmp_path, monkeypatch):
        self.keys = keys = Interrupter()
        (Path.home() / "my-app" / ".git").mkdir(parents=True)
        monkeypatch.setattr(voice, "_AMD", tmp_path / "no-kfd")
        monkeypatch.setattr(voice, "_START_SECONDS", 0.3)
        monkeypatch.setattr(managerapi, "_POLL_SECONDS", 0.02)
        monkeypatch.setattr(finish, "_POLL_SECONDS", 0.02)
        monkeypatch.setattr(finish, "_size", lambda stream: (100, 50))
        monkeypatch.setenv("TERM", "xterm")
        monkeypatch.setenv("PATH", str(tmp_path / "no-programs"))
        monkeypatch.delenv("TRANSCRIBE_CONFIG_DIR", raising=False)
        monkeypatch.setattr(sys, "stdin", _Tty())
        monkeypatch.setattr(os, "geteuid", lambda: 1000)
        port = free_port()
        monkeypatch.setattr(voice_setup, "DEFAULT_VOICE_URL", f"http://127.0.0.1:{port}")
        self.programs = Everything(port)
        monkeypatch.setattr(
            cli, "tailscale_address", lambda: ADDRESS if self.programs.connected else None)
        monkeypatch.setattr(adoption, "find_units", lambda run: [])
        monkeypatch.setattr(phone, "answers_on_tailscale", lambda *_: True)
        self.manager = Restarting()
        monkeypatch.setattr(runner, "detect", lambda: self.manager.runner)

        def bring_up():
            keys.point("the manager is installed")
            return manager.Installed(
                self.manager.port, "log", None, True, self.manager.book.read().settings)

        monkeypatch.setattr(manager, "bring_up", bring_up)

        def run(argv, **kwargs):
            name = Path(argv[0]).name
            if name not in ("curl", "bash", "sh"):  # their arguments are files
                name = " ".join([name, *argv[1:3]])
            with around(name):
                return self.programs(argv, **kwargs)

        class Speaker(Person):
            def __init__(self, log, stdin, stdout):
                super().__init__(log, io.StringIO(), _Tty(), run=run)

            def _answer(self, prompt):
                self._put(prompt)
                keys.point(prompt.split("?")[0].strip())
                [answer] = [a for start, a in ANSWERS.items() if prompt.startswith(start)]
                self._put("\n" if answer == PASSWORD else f"{answer}\n")  # as if typed
                return answer

            def forget_typed(self):
                pass

        def speaker(*args):
            self.person = Speaker(*args)
            return self.person

        monkeypatch.setattr(flow, "Person", speaker)
        send, self.sent = ManagerApi._call, []

        def _call(api, method, path, body, timeout):
            if method == "GET":
                return send(api, method, path, body, timeout)
            with around(f"{method} {path}"):
                self.sent.append(f"{method} {path}")
                return send(api, method, path, body, timeout)

        monkeypatch.setattr(ManagerApi, "_call", _call)

        @contextmanager
        def around(what):
            keys.point(f"before {what}")
            yield
            keys.point(f"after {what}")

    @property
    def shown(self):
        return self.person.stdout.getvalue()

    @property
    def end(self):
        """How the computer is, and what setup says of it."""
        listed = ManagerApi(self.manager.port).call("GET", "/api/repos")
        machine = listed["machine"]
        book = self.manager.book.read()
        return {
            "settings": book.settings,
            "repos": [(r.slug, r.path, r.at_boot) for r in book.repos],
            "rows": [(r["state"], r["restart_needed"], r["outdated"], r["remote"])
                     for r in listed["repos"]],
            "machine": (machine["network_host"], machine["restart_needed"]),
            "password": PasswordFile(config_dir() / "terminal_password").verify(PASSWORD),
            "voice": config.load_voice_user(),
            "tokens": self.programs.apps,
            "claude": self.programs.signed_in,
            "summary": self.shown.split("What works:")[1].replace(str(self.manager.port), "PORT"),
        }

    def close(self):
        self.manager.close()
        for one in self.programs.services:
            one.close()


@pytest.fixture
def house(tmp_path, monkeypatch):
    house = House(tmp_path, monkeypatch)
    monkeypatch.setenv("DISPLAY", ":0")  # there is no xdg-open, so nothing opens
    yield house
    house.close()


def _expected(house):
    return {
        "settings": MachineSettings(
            Network("tailscale", (NAME,)), terminal=True, voice=True,
            last_good=house.manager.book.read().settings.last_good),
        "repos": [("my-app", str(Path.home() / "my-app"), True)],
        "rows": [("running", False, False, True)],
        "machine": ("tailscale", False),
        "password": True,
        "voice": config.VoiceSettings(voice_setup.DEFAULT_VOICE_URL, TOKEN),
        "tokens": ["eyeball"],
        "claude": True,
        "summary": """
  Claude Code is installed
  The repo manager answers on http://127.0.0.1:PORT
  Eyeball starts with the computer, before anybody logs in
  Running projects: my-app
  Eyeball is open to your other devices, over Tailscale only
  Voice is on, to talk to Claude in your projects

To upgrade Eyeball later, run: curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
To remove Eyeball, run: eyeball uninstall
""",
    }


def _both(*whats):
    return [f"{when} {what}" for what in whats for when in ("before", "after")]


POINTS = {
    "claude": ["Download and run it", *_both("curl", "bash"), "Sign in now",
               *_both("claude auth login")],
    "service": ["the manager is installed"],
    "project": [
        "Which project folder do you want to start with",
        "Set up this project and start Eyeball for it",
        *_both("POST /api/repos", "POST /api/repos/my-app/setup", "POST /api/repos/my-app/start",
               "PUT /api/repos/my-app/boot")],
    "phone": [
        "Will you use Eyeball from your phone or another computer", "Download and run it",
        *_both("curl", "sh", "tailscale status --json"), "Run this command as administrator",
        *_both("sudo tailscale up", "tailscale status --json"),
        "New terminal password:", "Repeat it:", *_both("PUT /api/settings"),
        "Turn on the terminal in your projects", *_both("PUT /api/settings")],
    "voice": [
        "Do you want to talk to Claude by voice", "Download and install it",
        *_both("uv tool install", "transcribe setup --service", "transcribe token list",
               "transcribe token add", "PUT /api/settings")],
    "finish": [*_both("POST /api/restart", "POST /api/repos/my-app/restart"),
               "Press Enter to go on."],
}
IN_ORDER = [(step, point) for step, points in POINTS.items() for point in points]


def test_every_yes_in_one_run(house):
    assert flow.main(False, None) == 0
    assert house.end == _expected(house)
    assert "Scan it with your phone's camera" in house.shown and "\u2580" in house.shown
    assert "eyeball://" not in house.shown
    assert "eyeball://" not in (config_dir() / "setup.log").read_text()
    assert house.keys.passed == [point for _, point in IN_ORDER]


def test_without_a_screen_the_first_device_is_let_in_here(house, monkeypatch):
    """It asked while setup was still busy. The gate is the manager's own."""
    monkeypatch.delenv("DISPLAY")
    gate = MachineGate(Machine(), None)
    agent = "Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/140.0"
    device = gate.check(OWNER, b"", agent, "100.64.0.9").device
    assert flow.main(False, None) == 0
    assert gate.list()[0]["id"] == device["id"] and gate.list()[0]["state"] == "allowed"
    token = Machine().token()
    assert f"/login?token={token}" in house.shown
    assert "Linux Firefox, from 100.64.0.9" in house.shown
    log = (config_dir() / "setup.log").read_text()
    assert "Let it in? yes" in log
    for secret in (token, "100.64.0.9", "Linux Firefox", PASSWORD, TOKEN):
        assert secret not in log

    assert flow.main(False, None) == 0  # with one let in, nobody is waited for
    assert "Let it in?" not in house.shown and token in house.shown


def test_a_browser_that_was_refused_can_still_come_in(house, monkeypatch):
    """One browser all along, at the manager's own gate."""
    monkeypatch.delenv("DISPLAY")
    gate = MachineGate(Machine(), None)
    agent = "Mozilla/5.0 (X11; Linux x86_64) Gecko/20100101 Firefox/140.0"
    first = gate.check(OWNER, b"", agent, "100.64.0.9")

    def comes_again():
        return gate.check(OWNER, first.new_secret.encode(), agent, "100.64.0.9").state

    def pressed(_):
        raise KeyboardInterrupt

    monkeypatch.setitem(ANSWERS, "Let it in?", "")
    # Only the wait for a device: the other steps sleep, too.
    monkeypatch.setattr(
        finish, "time", SimpleNamespace(sleep=pressed, monotonic=time.monotonic))
    assert flow.main(False, None) == 0
    told = house.shown.split("Let it in?")[1]
    assert "private window or another browser" in told and "ssh -L" in told
    assert comes_again() == "denied"  # waiting for it would be in vain

    assert flow.main(False, None) == 0  # it was refused before this run
    assert "Let it in?" not in house.shown and "private window" in house.shown

    [refused] = gate.list()
    ManagerApi(house.manager.port)._call("DELETE", f"/api/devices/{refused['id']}", None, 5)
    assert comes_again() == "pending"  # after Forget on the page
    monkeypatch.setitem(ANSWERS, "Let it in?", "y")
    assert flow.main(False, None) == 0
    assert "It was let in." in house.shown


def test_there_is_a_point_in_every_step():
    assert [step.__name__.rpartition(".")[2] for step in flow.STEPS] == list(POINTS)


SIGN_INS = {"claude auth login": "Signing in to Claude Code",
            "sudo tailscale up": "Using Eyeball from your phone or another computer"}


@pytest.mark.parametrize("at", range(len(IN_ORDER)), ids=[": ".join(one) for one in IN_ORDER])
def test_interrupted_there_the_next_run_ends_the_same(house, at):
    house.keys.at = at
    code = flow.main(False, None)
    left = SIGN_INS.get(IN_ORDER[at][1].partition(" ")[2])
    if left:  # there it means "not now", and the rest of setup goes on
        assert code == 0 and f"  {left} (" in house.shown.split("What was left out:")[1]
    else:
        assert code == 130
        assert house.shown.endswith("To go on, run: eyeball setup\n")
    assert flow.main(False, None) == 0
    assert house.end == _expected(house)
    assert house.sent.count("POST /api/repos") == 1


# -- an upgrade that was cut short ---------------------------------------------------


def _cut_short(version, *command):
    path = upgrade.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([version, *command]) + "\n")
    return path


def test_an_upgrade_that_was_cut_short_goes_on(talk, monkeypatch):
    """The versions may be the same, so the running manager can't tell."""
    monkeypatch.setattr(cli, "eyeball_version", lambda: "0.2.0")
    note, seen = _cut_short("0.2.0", "uv tool install --force '/home/me/my app'"), []
    _steps(monkeypatch, seen.append, lambda s: seen.append(note.exists()))
    assert flow.main(False, None) == 0
    assert (seen[0].upgraded, seen[0].previous) == (
        True, "uv tool install --force '/home/me/my app'")
    assert seen[1] and not note.exists()
    assert flow.main(False, None) == 0 and seen[2].upgraded is False


@pytest.mark.parametrize("end,code", [(Stop("No."), 1), (KeyboardInterrupt(), 130)])
def test_it_is_still_noted_after_a_setup_that_did_not_finish(talk, monkeypatch, end, code):
    note = _cut_short("0.2.0", "")
    _steps(monkeypatch, _raising(end))
    assert flow.main(True, None) == code and note.exists()


@pytest.mark.parametrize("version,command,upgraded,previous", [
    ("0.3.0", "uv tool install --force /x", False, None),  # that version is not the one here
    ("0.2.0", "", True, None), ("0.2.0", "uv tool install \x1b[2J", True, None),
    ("", "", False, None)])
def test_what_is_noted_counts_only_for_this_version(
        talk, monkeypatch, version, command, upgraded, previous):
    monkeypatch.setattr(cli, "eyeball_version", lambda: "0.2.0")
    note, seen = _cut_short(version, command), []
    _steps(monkeypatch, seen.append)
    assert flow.main(False, None) == 0
    assert (seen[0].upgraded, seen[0].previous) == (upgraded, previous)
    assert not note.exists()


def test_what_the_script_says_wins_over_what_is_noted(talk, monkeypatch):
    monkeypatch.setattr(cli, "eyeball_version", lambda: "0.2.0")
    _cut_short("0.2.0", "uv tool install --force /old")
    seen = []
    _steps(monkeypatch, seen.append)
    assert flow.main(True, "the way back") == 0
    assert seen[0].previous == "the way back"
