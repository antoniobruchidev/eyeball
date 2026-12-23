"""`eyeball setup` as a whole."""

import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from eyeball import adoption, cli, hostservers, manager, runner
from eyeball.guide import claude, flow, service
from eyeball.guide.person import GaveUp, Stop
from eyeball.repobook import MachineSettings
from eyeball.runner import DetachedManager, DetachedRunner, RunnerError
from eyeball.termlock import config_dir
from manager_fakes import FakeRunner, free_port, set_up

from .fakes import FakeManager, Talk, Terminal, nothing_real, program  # noqa: F401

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


def test_a_step_that_gives_up_does_not_end_setup(talk, monkeypatch):
    def last(s):
        s.works.append("The last step")
        s.skipped.append(("The phone", "run eyeball setup"))

    _steps(monkeypatch, _raising(GaveUp("Not this time.")), last)
    assert flow.main(False, None) == 0
    assert "Not this time." in talk.shown
    summary = talk.shown.split("Not this time.")[1]
    assert "The last step" in summary and "The phone (run eyeball setup)" in summary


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
    assert paths == [f"{Path.home()}/.local/bin:{tmp_path}"]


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
        shown = terminal.wait_for("eyeball manager install", 60)
        assert _ended(terminal) == 0
    port = manager._port()
    assert f"http://127.0.0.1:{port}" in shown
    pid = hostservers.manager().pid
    [project] = hostservers.live()
    assert (project.slug, project.path) == ("my-app", str(fresh_computer / "my-app"))
    assert runner.read_service_env()["PATH"].startswith(f"{fresh_computer}/.local/bin:")
    log = config_dir() / "setup.log"
    assert log.stat().st_mode & 0o777 == 0o600
    assert "auth login" in log.read_text() and "signing in" not in log.read_text()

    with Terminal(tmp_path / "unused", _SETUP) as terminal:
        terminal.wait_for(_PHONE, 60)
        terminal.type("\n")
        terminal.wait_for(_VOICE)
        terminal.type("\n")
        shown = terminal.wait_for("eyeball manager install", 60)
        assert _ended(terminal) == 0
    assert shown.count("[y/N]") == 2 and "Which" not in shown and "my-app" in shown
    assert hostservers.manager().pid == pid and hostservers.live() == [project]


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
