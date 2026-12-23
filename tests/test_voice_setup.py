from __future__ import annotations

import json
import stat

import pytest

from eyeball.config import user_config_dir
from eyeball.voice_setup import run_voice_setup

TOKEN = "tok-secret-123"


class Fake:
    def __init__(self, *, installed=True, has_token_app=False, status="ready",
                 verdict="accepted", answer="y"):
        self.installed = installed
        self.has_token_app = has_token_app
        self.status = status
        self.verdict = verdict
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
            ask=lambda q: self.answer, check_token=lambda u, t: self.verdict,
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
    f = Fake(verdict="accepted")
    assert f.go() == 0
    assert f.captured == []
    assert json.loads(saved_path().read_text())["token"] == "old"


def test_rejected_saved_token_is_replaced(tdir):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"url": "http://127.0.0.1:7390", "token": "old"}))
    f = Fake(verdict="rejected")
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
    assert f.said[-1] == "Restart your repos from the manager page, or restart `eyeball serve`."
    assert "systemctl --user restart" not in "\n".join(f.said)
    assert all(c[0] == "transcribe" for c in f.ran + f.captured)


def test_unconfirmed_saved_token_is_kept_not_revoked(tdir):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"url": "http://127.0.0.1:9999", "token": "old"}))
    f = Fake(verdict="unknown", has_token_app=True)
    assert f.go() == 0
    assert f.captured == [] and f.ran == []
    assert json.loads(saved_path().read_text()) == {"url": "http://127.0.0.1:9999", "token": "old"}
    assert any("could not confirm" in s for s in f.said)


def test_rejected_token_listed_then_revoked_and_replaced(tdir):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"url": "http://127.0.0.1:7390", "token": "old"}))
    f = Fake(verdict="rejected", has_token_app=True, answer="y")
    assert f.go() == 0
    assert f.ran == [["transcribe", "token", "revoke", "eyeball"]]
    assert f.captured[-1] == ["transcribe", "token", "add", "eyeball"]
    assert json.loads(saved_path().read_text())["token"] == TOKEN
    assert all(TOKEN not in s and "old" != s for s in f.said)


def test_token_list_failure_is_reported(tdir):
    set_up(tdir)
    f = Fake()
    f.capture = lambda cmd: (2, "")
    assert f.go() == 1
    assert any("token list" in s for s in f.said)
    assert not saved_path().exists()


def test_ask_eof_counts_as_no(tdir):
    set_up(tdir)
    f = Fake(has_token_app=True)

    def eof(q):
        raise EOFError

    out = run_voice_setup(
        which=f.which, run=f.run, capture=f.capture, probe=lambda u: "ready",
        say=f.said.append, ask=eof, check_token=lambda u, t: "rejected",
    )
    assert out == 1
    assert f.ran == [] and not saved_path().exists()


def test_error_status_gets_its_own_hint(tdir):
    set_up(tdir)
    f = Fake(status="error")
    assert f.go() == 0
    text = "\n".join(f.said)
    assert "reports a problem" in text and "not reachable" not in text


def _connect(f, **more):
    from eyeball.voice_setup import connect

    return connect(
        **{"probe": lambda url: f.status, **more}, run=f.run, capture=f.capture,
        say=f.said.append, confirm=lambda question: f.answer == "y",
        check_token=lambda u, t: f.verdict, url="http://127.0.0.1:7390")


@pytest.mark.parametrize("status", ["ready", "loading", "error", "unreachable"])
def test_connect_gives_what_transcribe_says_of_itself(status):
    f = Fake(status=status)
    assert _connect(f) == status
    assert json.loads(saved_path().read_text())["token"] == TOKEN
    assert f.said == ["Saved a transcribe token for eyeball."]


def test_connect_without_a_token_failed():
    f = Fake(has_token_app=True, answer="n")
    assert _connect(f) == "failed"
    assert not saved_path().exists()


def test_connect_uses_the_program_it_is_told():
    f = Fake(has_token_app=True)
    assert _connect(f, program="/opt/bin/transcribe") == "ready"
    assert {cmd[0] for cmd in f.ran + f.captured} == {"/opt/bin/transcribe"}


def test_a_token_in_a_file_of_its_own_is_kept(tdir, tmp_path):
    set_up(tdir)
    (tmp_path / "own").write_text("old\n")
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps({"token_file": str(tmp_path / "own")}))
    before = saved_path().read_text()
    f = Fake(verdict="accepted")
    assert f.go() == 0
    assert f.captured == [] and saved_path().read_text() == before


def _save(**data):
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(json.dumps(data))
    return saved_path().read_text()


@pytest.mark.parametrize("token", [{}, {"token": "old"}])
def test_no_token_of_this_computer_is_made_for_another_one(tdir, token):
    set_up(tdir)
    before = _save(url="https://my-box.example.ts.net", **token)
    f = Fake(verdict="rejected")
    assert f.go() == 1
    assert f.captured == [] and f.ran == [] and saved_path().read_text() == before
    said = "\n".join(f.said)
    assert "transcribe token add eyeball" in said and str(saved_path()) in said
    assert "stops working" in said.split("transcribe token revoke eyeball")[1]
    assert "old" not in said.replace("older", "")


def test_connect_can_be_told_that_the_service_is_not_the_one_here():
    before = _save(url="http://127.0.0.1:7390", token="old")
    f = Fake(verdict="rejected")
    assert _connect(f, ours=False) == "failed"
    assert f.captured == [] and saved_path().read_text() == before


def test_a_saved_address_without_a_token_is_kept(tdir):
    set_up(tdir)
    _save(url="http://127.0.0.1:7555/")
    assert Fake().go() == 0
    assert json.loads(saved_path().read_text()) == {
        "url": "http://127.0.0.1:7555", "token": TOKEN}


@pytest.mark.parametrize("held", [b"old", b"\xff\xfe", b"", None])
def test_a_token_file_is_replaced_only_after_a_yes(tdir, tmp_path, held):
    """Refused, no text, empty, missing."""
    set_up(tdir)
    own = tmp_path / "own"
    if held is not None:
        own.write_bytes(held)
    before = _save(token_file=str(own))
    f = Fake(verdict="rejected", answer="n")
    assert f.go() == 1
    assert str(own) in "\n".join(f.said)
    assert f.captured == [] and saved_path().read_text() == before
    f = Fake(verdict="rejected", answer="y")
    assert f.go() == 0
    assert json.loads(saved_path().read_text())["token"] == TOKEN
    assert held is None or own.read_bytes() == held


def test_a_timeout_is_no_answer(monkeypatch):
    import httpx

    from eyeball import voice_setup

    def slow(*_, **__):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(httpx, "get", slow)
    assert voice_setup.health("http://127.0.0.1:1") == "unreachable"


@pytest.mark.parametrize("url", ["my-box.example.ts.net:7390", "", None, 5, "http://a:b"])
def test_a_saved_address_that_is_none_is_explained(tdir, url):
    set_up(tdir)
    before = _save(url=url)
    f = Fake(verdict="rejected")
    assert f.go() == 1
    said = "\n".join(f.said)
    assert "http://" in said and str(saved_path()) in said
    assert f.captured == [] and saved_path().read_text() == before


@pytest.mark.parametrize("health,sent", [
    ("ready", True), ("loading", True), ("error", True), ("other", False), ("unreachable", False)])
def test_only_transcribe_is_sent_the_token(monkeypatch, health, sent):
    import httpx

    from eyeball import voice_setup

    asked = []

    def get(url, **_):
        asked.append(url)
        return httpx.Response(200)

    monkeypatch.setattr(voice_setup, "health", lambda url: health)
    monkeypatch.setattr(httpx, "get", get)
    verdict = voice_setup.check_token("http://127.0.0.1:1", "old")
    assert (verdict, bool(asked)) == (("accepted", True) if sent else ("unknown", False))


def _asking(f):
    """The questions that `f` answers from now on."""
    asked, answer = [], f.answer

    class Recorded(str):
        def strip(self):
            asked.append(self)
            return answer

    f.answer = Recorded()
    return asked


ON_FILE = {"inline": '{"token": "old"}', "damaged": '{"token": "old"',
           "not usable": '{"token": 5}', "no object": '["old"]'}


@pytest.mark.parametrize("on_file", ON_FILE.values(), ids=ON_FILE)
@pytest.mark.parametrize("listed", [True, False])
@pytest.mark.parametrize("answer", ["", "y"])
def test_a_token_on_file_is_replaced_only_after_one_yes(tdir, on_file, listed, answer):
    set_up(tdir)
    user_config_dir().mkdir(parents=True, exist_ok=True)
    saved_path().write_text(on_file)
    f = Fake(verdict="rejected", has_token_app=listed, answer=answer)
    asked = _asking(f)
    assert f.go() == (0 if answer else 1)
    assert len(asked) == 1
    said = "\n".join(f.said)
    assert "cannot be read back" in said and "stops working" in said and str(saved_path()) in said
    if answer:
        assert json.loads(saved_path().read_text())["token"] == TOKEN
    else:
        assert saved_path().read_text() == on_file
        assert f.ran == [] and not any("add" in cmd for cmd in f.captured)


@pytest.mark.parametrize("status,works", [
    ("ready", True), ("loading", True), ("error", False), ("unreachable", False)])
def test_connect_moves_the_address_only_to_one_that_works(status, works):
    before = _save(url="http://127.0.0.1:1", token="old")
    f = Fake(verdict="accepted", status=status)
    assert _connect(f, move=True) == status
    assert json.loads(saved_path().read_text()) == {
        "url": "http://127.0.0.1:7390" if works else "http://127.0.0.1:1", "token": "old"}
    assert works or saved_path().read_text() == before


def test_a_new_token_is_kept_with_its_address_when_the_last_look_is_interrupted():
    _save(url="http://127.0.0.1:1", token="old")
    f = Fake(verdict="rejected")

    def interrupted(url):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _connect(f, move=True, probe=interrupted)
    assert json.loads(saved_path().read_text()) == {"url": "http://127.0.0.1:7390", "token": TOKEN}
