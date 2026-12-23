import io
import json
import time

import pytest

from eyeball import cli
from test_cli_reply import _Recorder, server  # noqa: F401  (fixture)


def _input(kind="permission_prompt", message="Claude needs your permission to use Bash"):
    return json.dumps({"hook_event_name": "Notification", "notification_type": kind, "message": message,
                       "title": "Permission needed"})


def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies",
            "EYEBALL_REPLY_TOKEN": "tok"}


def test_posts_a_permission_prompt_to_the_notices_url(server):  # noqa: F811
    before = time.monotonic()
    cli._send_notice(json.dumps({**json.loads(_input()), "session_id": "s1"}), {**_env(server), "CLAUDE_PID": "77"})
    (path, headers, body), = _Recorder.received
    assert path == "/api/terminal/sessions/abc/notices"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    sent = json.loads(body)
    assert before <= sent.pop("at") <= time.monotonic()
    assert sent == {"message": "Claude needs your permission to use Bash", "session_id": "s1", "pid": 77}


@pytest.mark.parametrize("stdin", [_input("idle_prompt"), _input(message="  "), "", "{{{", "[]",
                                   json.dumps({"notification_type": "permission_prompt"})])
def test_other_notifications_and_junk_send_nothing(server, stdin):  # noqa: F811
    cli._send_notice(stdin, _env(server))
    assert _Recorder.received == []


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_does_nothing_outside_an_eyeball_terminal(server, drop):  # noqa: F811
    env = _env(server)
    del env[drop]
    cli._send_notice(_input(), env)
    assert _Recorder.received == []


def test_the_command_always_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(_input()))
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv("EYEBALL_REPLY_URL", "http://127.0.0.1:9/replies")
    assert cli.main(["notify"]) == 0
