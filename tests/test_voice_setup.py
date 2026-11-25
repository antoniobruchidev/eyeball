from __future__ import annotations

import json
import stat

import pytest

from eyeball.config import user_config_dir
from eyeball.voice_setup import run_voice_setup

TOKEN = "tok-secret-123"


class Fake:
    def __init__(self, *, installed=True, has_token_app=False, status="ready",
                 accepted=True, answer="y"):
        self.installed = installed
        self.has_token_app = has_token_app
        self.status = status
        self.accepted = accepted
        self.answer = answer
        self.said: list[str] = []
        self.ran: list[list[str]] = []
        self.captured: list[list[str]] = []

    def which(self, name):
        return "/bin/transcribe" if self.installed else None

    def run(self, cmd):
        self.ran.append(cmd)
        return 0

    def capture(self, cmd):
        self.captured.append(cmd)
        if cmd[2] == "list":
            return 0, "eyeball\nother\n" if self.has_token_app else "other\n"
        if cmd[2] == "add":
            return 0, TOKEN + "\n"
        return 0, ""

    def go(self):
        return run_voice_setup(
            which=self.which, run=self.run, capture=self.capture,
            probe=lambda url: self.status, say=self.said.append,
            ask=lambda q: self.answer, check_token=lambda u, t: self.accepted,
        )


@pytest.fixture(autouse=True)
def tdir(tmp_path, monkeypatch):
    d = tmp_path / "tconf"
    monkeypatch.setenv("TRANSCRIBE_CONFIG_DIR", str(d))
    return d


def set_up(tdir):
    tdir.mkdir(exist_ok=True)
    (tdir / "config.json").write_text(json.dumps({"preferred_language": "it"}))


def saved_path():
    return user_config_dir() / "transcribe.json"


def test_missing_transcribe_explains_install():
    f = Fake(installed=False)
    assert f.go() == 1
    text = "\n".join(f.said)
    assert "uv tool install git+https://github.com/antoniobruchidev/transcribe" in text
    assert "transcribe setup" in text
    assert "https://github.com/antoniobruchidev/transcribe#readme" in text
    assert f.ran == [] and f.captured == []


def test_first_time_runs_transcribe_setup_after_language_note():
    f = Fake()
    assert f.go() == 0
    assert f.ran == [["transcribe", "setup"]]
    note = next(i for i, s in enumerate(f.said) if "preferred language" in s)
    assert "transcribed in English" in f.said[note]


def test_already_set_up_skips_setup(tdir):
    set_up(tdir)
    f = Fake()
    assert f.go() == 0
    assert f.ran == []
    assert not any("preferred language" in s for s in f.said)


def test_existing_token_kept_when_accepted(tdir):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"url": "http://127.0.0.1:7390", "token": "old"}))
    f = Fake(accepted=True)
    assert f.go() == 0
    assert f.captured == []
    assert json.loads(saved_path().read_text())["token"] == "old"


def test_rejected_saved_token_is_replaced(tdir):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"url": "http://127.0.0.1:7390", "token": "old"}))
    f = Fake(accepted=False)
    assert f.go() == 0
    assert json.loads(saved_path().read_text())["token"] == TOKEN


def test_new_token_saved_0600_and_not_printed(tdir):
    set_up(tdir)
    f = Fake()
    assert f.go() == 0
    assert json.loads(saved_path().read_text()) == {"url": "http://127.0.0.1:7390", "token": TOKEN}
    assert stat.S_IMODE(saved_path().stat().st_mode) == 0o600
    assert all(TOKEN not in s for s in f.said)


def test_existing_app_asks_before_revoke(tdir):
    set_up(tdir)
    f = Fake(has_token_app=True, answer="n")
    assert f.go() == 1
    assert ["transcribe", "token", "revoke", "eyeball"] not in f.ran
    assert not saved_path().exists()
    assert any("revoke" in s.lower() for s in f.said)

    f = Fake(has_token_app=True, answer="y")
    assert f.go() == 0
    assert f.ran == [["transcribe", "token", "revoke", "eyeball"]]
    assert f.captured[-1] == ["transcribe", "token", "add", "eyeball"]
    assert all(TOKEN not in s for s in f.said)


def test_failed_add_does_not_print_output(tdir):
    set_up(tdir)
    f = Fake()
    f.capture = lambda cmd: (0, "") if cmd[2] == "list" else (1, TOKEN)
    assert f.go() == 1
    assert all(TOKEN not in s for s in f.said)
    assert not saved_path().exists()


@pytest.mark.parametrize("status,hint", [
    ("unreachable", "systemctl --user enable --now transcribe"),
    ("error", "systemctl --user enable --now transcribe"),
    ("loading", "loading"),
])
def test_not_running_hint(tdir, status, hint):
    set_up(tdir)
    f = Fake(status=status)
    assert f.go() == 0
    assert hint in "\n".join(f.said)
    assert saved_path().exists()


def test_restart_hint_printed_not_run(tdir):
    set_up(tdir)
    f = Fake()
    assert f.go() == 0
    assert "systemctl --user restart 'eyeball@*'" in "\n".join(f.said)
    assert all(c[0] == "transcribe" for c in f.ran + f.captured)
