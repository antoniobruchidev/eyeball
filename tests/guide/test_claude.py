"""The step that finds or installs Claude Code."""

import os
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


def test_found_is_one_line_and_no_question(tmp_path, empty_path):
    program(empty_path / "claude")
    talk = Talk(tmp_path)
    s = setup_with(talk)
    claude.run(s)
    assert talk.shown.count("\n") == 1 and "Claude Code" in talk.shown
    assert talk.commands.calls == [] and s.skipped == [] and len(s.works) == 1
    assert os.environ["PATH"] == str(empty_path)


def test_found_in_a_folder_that_is_not_on_the_path(tmp_path, empty_path):
    program(_own_folder() / "claude")
    claude.run(setup_with(Talk(tmp_path)))
    assert os.environ["PATH"] == f"{_own_folder()}:{empty_path}"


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
    talk = Talk(tmp_path, "y", commands=_installing())
    s = setup_with(talk)
    claude.run(s)
    assert "https://claude.ai/install.sh" in talk.shown
    curl, install, login = talk.commands.calls
    assert curl[-1] == "https://claude.ai/install.sh" and install[0] == "bash"
    assert login == [f"{_own_folder()}/claude", "auth", "login"]
    assert "capture_output" not in talk.commands.kwargs[-1]  # it talks to the person
    assert os.environ["PATH"] == f"{_own_folder()}:{empty_path}"
    assert s.skipped == [] and len(s.works) == 1


def test_a_failed_sign_in_is_told_and_setup_goes_on(tmp_path):
    talk = Talk(tmp_path, "y", commands=_installing(signed_in=1))
    s = setup_with(talk)
    claude.run(s)
    assert "did not finish" in talk.shown
    [(what, how)] = s.skipped
    assert "ign" in what and "claude auth login" in how
    assert len(s.works) == 1  # it is installed all the same


@pytest.mark.parametrize("commands", [
    _installing(installs=False), Commands({"curl": (6, "no network")})])
def test_a_failed_install_is_not_called_a_success(tmp_path, commands):
    s = setup_with(Talk(tmp_path, "y", commands=commands))
    with pytest.raises(GaveUp):
        claude.run(s)
    assert s.works == [] and len(s.skipped) == 1


def test_an_upgrade_asks_nothing(tmp_path):
    talk = Talk(tmp_path)
    s = setup_with(talk, upgraded=True)
    claude.run(s)
    assert "?" not in talk.shown and len(s.skipped) == 1
