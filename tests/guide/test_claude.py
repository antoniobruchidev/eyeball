"""The step that finds or installs Claude Code."""

import os
import subprocess
from pathlib import Path

import pytest

from eyeball.guide import claude
from eyeball.guide.person import GaveUp

from .fakes import Commands, Talk, nothing_real, program, setup_with  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")


@pytest.fixture(autouse=True)
def empty_path(tmp_path, monkeypatch):
    """A PATH with no program on it."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(folder))
    return folder


def _own_folder() -> Path:
    return Path.home() / ".local" / "bin"


def _installing(signed_in: int = 0, installs: bool = True) -> Commands:
    def download(argv):
        Path(argv[argv.index("-o") + 1]).write_text("the installer")
        return 0

    def install(argv):
        if installs:
            program(_own_folder() / "claude")
        return 0

    return Commands({
        "curl": download, "bash": install, f"{_own_folder()}/claude auth login": signed_in})


def _found(folder: Path, status: object, login: int = 0) -> Commands:
    """Claude Code in `folder`, with its answer to `auth status`."""
    claude_ = program(folder / "claude")
    return Commands({f"{claude_} auth status": status, f"{claude_} auth login": login})


SIGNED_IN = (0, '{"loggedIn": true, "email": "me@example.com"}')
SIGNED_OUT = (1, '{\n  "loggedIn": false,\n  "authMethod": "none"\n}\n')


def test_found_is_one_line_and_no_question(tmp_path, empty_path):
    talk = Talk(tmp_path, commands=_found(empty_path, SIGNED_IN))
    s = setup_with(talk)
    claude.run(s)
    assert talk.shown.count("\n") == 1 and "Claude Code" in talk.shown
    assert talk.commands.calls == [[f"{empty_path}/claude", "auth", "status"]]
    assert s.skipped == [] and len(s.works) == 1
    assert "me@example.com" not in talk.logged
    assert os.environ["PATH"] == str(empty_path)


def test_found_in_a_folder_that_is_not_on_the_path(tmp_path, empty_path):
    claude.run(setup_with(Talk(tmp_path, commands=_found(_own_folder(), SIGNED_IN))))
    # Last: the projects get this PATH, and other programs there must not win.
    assert os.environ["PATH"] == f"{empty_path}:{_own_folder()}"


@pytest.mark.parametrize("status", [
    (1, "error: unknown command 'status'"), (1, ""), (0, "yes"), (1, "[]"), (1, "null"),
    (1, "{}"), (1, '{"loggedIn": null}'), (1, '{"loggedIn": 0}'),
    subprocess.TimeoutExpired("claude", 1), OSError(8, "Exec format error")])
def test_not_knowing_whether_it_is_signed_in_asks_nothing(tmp_path, empty_path, status):
    talk = Talk(tmp_path, commands=_found(empty_path, status))
    s = setup_with(talk)
    claude.run(s)
    assert talk.shown.count("\n") == 1 and s.skipped == [] and len(s.works) == 1


@pytest.mark.parametrize("answer,login,signs_in", [("y", 0, True), ("y", 1, False), ("", 0, False)])
def test_found_but_signed_out_offers_the_sign_in(tmp_path, empty_path, answer, login, signs_in):
    talk = Talk(tmp_path, answer, commands=_found(empty_path, SIGNED_OUT, login))
    s = setup_with(talk)
    claude.run(s)
    assert "[y/N]" in talk.shown and len(s.works) == 1
    asked = [f"{empty_path}/claude", "auth", "login"] in talk.commands.calls
    assert asked is (answer == "y")
    assert bool(s.skipped) is not signs_in
    if s.skipped:
        [(what, how)] = s.skipped
        assert "ign" in what and "eyeball setup" in how


def test_an_upgrade_does_not_ask_to_sign_in(tmp_path, empty_path):
    talk = Talk(tmp_path, commands=_found(empty_path, SIGNED_OUT))
    s = setup_with(talk, upgraded=True)
    claude.run(s)
    assert "?" not in talk.shown and len(talk.commands.calls) == 1
    assert "ign" in s.skipped[0][0]


def test_enter_leaves_it_out_and_says_how_to_add_it(tmp_path, empty_path):
    talk = Talk(tmp_path, "")
    s = setup_with(talk)
    with pytest.raises(GaveUp):
        claude.run(s)
    assert talk.commands.calls == [] and s.works == []
    [(what, how)] = s.skipped
    assert "Claude Code" in what and "eyeball setup" in how
    assert os.environ["PATH"] == str(empty_path)


def test_yes_installs_it_and_signs_in(tmp_path, empty_path):
    talk = Talk(tmp_path, "y", "y", commands=_installing())
    s = setup_with(talk)
    claude.run(s)
    assert "https://claude.ai/install.sh" in talk.shown
    curl, install, login = talk.commands.calls
    assert curl[-1] == "https://claude.ai/install.sh" and install[0] == "bash"
    assert login == [f"{_own_folder()}/claude", "auth", "login"]
    assert "capture_output" not in talk.commands.kwargs[-1]  # it talks to the person
    assert os.environ["PATH"] == f"{empty_path}:{_own_folder()}"
    assert s.skipped == [] and len(s.works) == 1


def test_after_the_install_enter_leaves_out_the_sign_in(tmp_path):
    talk = Talk(tmp_path, "y", "", commands=_installing())
    s = setup_with(talk)
    claude.run(s)
    assert "Sign in now? [y/N]" in talk.shown and "needs an account" in talk.shown
    assert len(talk.commands.calls) == 2  # curl and the installer
    assert s.skipped == [claude._SIGNED_OUT] and len(s.works) == 1


@pytest.mark.parametrize("found", [True, False])
def test_ctrl_c_at_the_sign_in_means_not_now(tmp_path, empty_path, found):
    """Somebody without an account has no other way out of it."""
    if found:
        commands, answers = _found(empty_path, SIGNED_OUT, KeyboardInterrupt()), ["y"]
    else:
        commands, answers = _installing(signed_in=KeyboardInterrupt()), ["y", "y"]
    talk = Talk(tmp_path, *answers, commands=commands)
    s = setup_with(talk)
    claude.run(s)
    assert "To skip this for now, press Ctrl-C." in talk.shown
    assert s.skipped == [claude._SIGNED_OUT] and len(s.works) == 1


@pytest.mark.parametrize("at", ["curl", "bash"])
def test_ctrl_c_at_the_installer_ends_the_setup(tmp_path, at):
    commands = _installing()
    commands.answers[at] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        claude.run(setup_with(Talk(tmp_path, "y", commands=commands)))


def test_a_failed_sign_in_is_told_and_setup_goes_on(tmp_path):
    talk = Talk(tmp_path, "y", "y", commands=_installing(signed_in=1))
    s = setup_with(talk)
    claude.run(s)
    assert "You can do that later." in talk.shown
    [(what, how)] = s.skipped
    assert "ign" in what and "eyeball setup" in how
    assert len(s.works) == 1  # it is installed all the same


@pytest.mark.parametrize("downloads", [True, False])
def test_a_failed_install_is_not_called_a_success(tmp_path, downloads):
    commands = (_installing(installs=False) if downloads
                else Commands({"curl": (6, "no network")}))
    s = setup_with(Talk(tmp_path, "y", commands=commands))
    with pytest.raises(GaveUp):
        claude.run(s)
    assert s.works == [] and len(s.skipped) == 1


def test_an_upgrade_asks_nothing(tmp_path):
    talk = Talk(tmp_path)
    s = setup_with(talk, upgraded=True)
    claude.run(s)
    assert "?" not in talk.shown and len(s.skipped) == 1
