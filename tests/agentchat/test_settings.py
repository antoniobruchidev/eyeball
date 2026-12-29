"""What is remembered of a session: the mode and the model its chat had."""

import json
import os

import pytest

from eyeball.agentchat import settings
from eyeball.agentchat.settings import UNREADABLE, SessionSettings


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


@pytest.mark.parametrize("content", ["not json", "[]", '{"sessions": []}', '{"sessions": {"s1": "auto"}}',
                                     '{"sessions": {"s1": {"mode": 1, "model": null}}}', b"\xff"])
def test_a_file_that_cannot_be_read_is_not_taken_for_nothing_known(path, content):
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    kept = SessionSettings(path)
    assert kept.get("s1") == (UNREADABLE, None)
    kept.put("s1", "auto", None)
    assert (kept.get("s1"), kept.get("s2")) == (("auto", None), (UNREADABLE, None))
    assert SessionSettings(path).get("s1") == ("auto", None)


def test_what_cannot_be_written_still_counts_until_the_restart(tmp_path, caplog):
    kept = SessionSettings(tmp_path / "gone" / "chat_settings.json")
    kept.put("s1", "default", None)
    assert kept.get("s1") == ("default", None)
    assert "could not be kept" in caplog.text
