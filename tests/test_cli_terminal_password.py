import getpass
import socket

import pytest

from eyeball import cli, termlock
from test_cli import _serve_args


def _password_file():
    return termlock.PasswordFile(termlock.config_dir() / "terminal_password")


def _answers(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(it))


def test_sets_password_with_two_matching_prompts(monkeypatch):
    _answers(monkeypatch, "longenough", "longenough")
    assert cli.main(["terminal-password"]) == 0
    assert _password_file().verify("longenough")


def test_mismatch_exits_1_and_writes_nothing(monkeypatch, capsys):
    _answers(monkeypatch, "longenough", "different1")
    assert cli.main(["terminal-password"]) == 1
    assert not _password_file().is_set()
    assert "differ" in capsys.readouterr().err


def test_short_password_exits_1_with_message(monkeypatch, capsys):
    _answers(monkeypatch, "short", "short")
    assert cli.main(["terminal-password"]) == 1
    assert "at least 8 characters" in capsys.readouterr().err
    assert not _password_file().is_set()


def test_clear_removes_file(monkeypatch):
    _password_file().set("longenough")
    assert cli.main(["terminal-password", "--clear"]) == 0
    assert not _password_file().is_set()


def test_clear_when_unset_says_so_exits_0(capsys):
    assert cli.main(["terminal-password", "--clear"]) == 0
    assert "no terminal password was set" in capsys.readouterr().out


@pytest.mark.parametrize("is_set", [False, True])
def test_serve_warning_says_whether_password_is_set(tmp_path, monkeypatch, capsys, is_set):
    if is_set:
        _password_file().set("longenough")
    (tmp_path / ".eyeball").mkdir()
    (tmp_path / ".eyeball" / "config.json").write_text("{}")
    monkeypatch.chdir(tmp_path)
    # Hold the port so serve prints its banner and then fails to bind.
    blocker = socket.socket()
    blocker.bind(("0.0.0.0", 0))
    blocker.listen(1)
    try:
        cli.main(_serve_args("--host", "0.0.0.0", "--terminal",
                             "--port", str(blocker.getsockname()[1])))
    finally:
        blocker.close()
    out = capsys.readouterr().out
    if is_set:
        assert "terminal password:   set" in out
        assert "anyone who can open the dashboard and knows the terminal password can run commands" in out
        assert "anyone who can open the dashboard can run" not in out
    else:
        assert "anyone who can open the dashboard can run commands on this machine" in out
        assert "terminal password:   not set — remote devices cannot use the terminal" in out
