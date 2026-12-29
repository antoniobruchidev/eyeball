"""What is remembered of a session: the mode and the model its chat had."""

import json
import os
import subprocess
import threading

import pytest

from eyeball.agentchat import settings
from eyeball.agentchat.settings import UNREADABLE, SessionSettings, settings_file


@pytest.fixture
def path(tmp_path):
    return tmp_path / "chat_settings.json"


def test_what_a_session_had_is_there_after_a_restart(path):
    kept = SessionSettings(path)
    kept.put("s1", "default", "haiku")
    kept.put("s2", "auto", None)
    kept.put("s1", "plan", "haiku")
    for each in (kept, SessionSettings(path)):
        assert (each.get("s1"), each.get("s2"), each.get("s3")) == (("plan", "haiku"), ("auto", None), (None, None))
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_only_the_sessions_used_last_are_kept(path, monkeypatch):
    monkeypatch.setattr(settings, "MOST_SESSIONS", 3)
    kept = SessionSettings(path)
    for id in ("s1", "s2", "s3", "s1", "s4"):
        kept.put(id, "default", None)
    assert list(json.loads(path.read_text())["sessions"]) == ["s3", "s1", "s4"]
    assert kept.get("s2") == (None, None)


def test_two_servers_on_one_repo_see_and_keep_what_the_other_wrote(path):
    one, other = SessionSettings(path), SessionSettings(path)
    one.put("s1", "auto", None)
    assert other.get("s1") == ("auto", None)
    other.put("s1", "default", None)
    other.put("s2", "plan", "opus")
    assert one.get("s1") == ("default", None)
    one.put("s3", "auto", None)
    for each in (one, other, SessionSettings(path)):
        assert (each.get("s1"), each.get("s2"), each.get("s3")) == (
            ("default", None), ("plan", "opus"), ("auto", None))


def test_writes_of_many_at_once_lose_nothing(path):
    def write(number):
        kept = SessionSettings(path)
        for turn in range(10):
            assert kept.put(f"s{number}-{turn}", "default", None)
    writers = [threading.Thread(target=write, args=(number,)) for number in range(6)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    assert len(json.loads(path.read_text())["sessions"]) == 60


def test_a_session_that_is_used_again_is_kept_longer_and_unchanged(path, monkeypatch):
    monkeypatch.setattr(settings, "MOST_SESSIONS", 2)
    kept = SessionSettings(path)
    kept.put("s1", "plan", "opus")
    kept.put("s2", "default", None)
    kept.touch("s1")
    kept.touch("s9")  # not known: nothing to keep
    kept.put("s3", "default", None)
    assert (kept.get("s1"), kept.get("s2"), kept.get("s9")) == (("plan", "opus"), (None, None), (None, None))


DAMAGED = [b"not json", b"[]", b'{"sessions": []}', b'{"sessions": {"s1": "auto"}}',
           b'{"sessions": {"s1": {"mode": 1, "model": null}}}', b"\xff", b"[" * 100_000, b""]


@pytest.mark.parametrize("content", DAMAGED)
def test_a_damaged_file_is_never_taken_for_nothing_known(path, content):
    path.write_bytes(content)
    kept = SessionSettings(path)
    assert kept.get("s1") == (UNREADABLE, None)
    kept.touch("s1")
    assert kept.put("s2", "auto", None)
    for each in (kept, SessionSettings(path)):  # also after a restart
        assert (each.get("s2"), each.get("s1")) == (("auto", None), (UNREADABLE, None))
    [aside] = path.parent.glob("chat_settings.json.broken-*")
    assert aside.read_bytes() == content and os.stat(aside).st_mode & 0o777 == 0o600
    aside.unlink()
    assert kept.get("s1") == (None, None)


def test_a_file_that_may_not_be_read_is_not_replaced(path, monkeypatch):
    SessionSettings(path).put("s1", "default", None)
    before = path.read_bytes()

    def refuse(*args, **more):
        raise PermissionError
    with monkeypatch.context() as patched:
        patched.setattr(type(path), "read_text", refuse)
        kept = SessionSettings(path)
        assert kept.get("s1") == (UNREADABLE, None)
        assert kept.put("s2", "plan", None) is False
        assert kept.get("s2") == ("plan", None)
    assert path.read_bytes() == before
    assert (kept.get("s1"), kept.get("s2")) == (("default", None), ("plan", None))


def test_what_cannot_be_written_counts_while_the_server_runs_and_is_written_later(path, monkeypatch, caplog):
    kept = SessionSettings(path)
    assert kept.put("s1", "auto", None) and kept.put("s2", "auto", None)
    with monkeypatch.context() as patched:
        patched.setattr(settings.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("full")))
        assert kept.put("s1", "default", None) is False
        assert kept.put("s2", "default", None) is False
    assert "could not be saved" in caplog.text
    assert (kept.get("s1"), SessionSettings(path).get("s1")) == (("default", None), ("auto", None))
    SessionSettings(path).put("s2", "plan", None)  # another server's later word counts
    assert kept.get("s2") == ("plan", None)
    assert kept.put("s3", "auto", None)
    fresh = SessionSettings(path)
    assert (fresh.get("s1"), fresh.get("s2")) == (("default", None), ("plan", None))


def test_its_folder_is_made_for_the_owner_alone(tmp_path):
    assert SessionSettings(tmp_path / "new" / "chat_settings.json").put("s1", "default", None)
    assert os.stat(tmp_path / "new").st_mode & 0o777 == 0o700


def test_each_repo_has_a_file_of_its_own_and_its_worktrees_share_it(tmp_path):
    def git(cwd, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True,
                       capture_output=True)
    config, repo, other = tmp_path / "config", tmp_path / "a" / "my [repo]", tmp_path / "b" / "my [repo]"
    for each in (repo, other):
        each.mkdir(parents=True)
        git(each, "init", "-q")
        git(each, "commit", "-q", "--allow-empty", "-m", "start")
    git(repo, "worktree", "add", "-q", str(tmp_path / "tree"))
    paths = [settings_file(config, each) for each in (repo, tmp_path / "tree", other)]
    assert paths[0] == paths[1] != paths[2]
    assert {path.parent for path in paths} == {config / "chat_settings"}
    assert all(path.name.startswith("my--repo-") and path.suffix == ".json" for path in paths)


def test_a_folder_that_cannot_be_made_is_told(tmp_path):
    (tmp_path / "gone").write_text("")
    kept = SessionSettings(tmp_path / "gone" / "chat_settings.json")
    assert kept.put("s1", "default", None) is False
    assert kept.get("s1") == ("default", None)
