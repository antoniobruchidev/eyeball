import io
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from eyeball import ask_hook, cli


class _Events(BaseHTTPRequestHandler):
    received: list = []
    status = 200
    reply = b'{"context": null}'

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        type(self).received.append((self.path, dict(self.headers), self.rfile.read(length)))
        self.send_response(type(self).status)
        self.end_headers()
        self.wfile.write(type(self).reply)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Events.received, _Events.status, _Events.reply = [], 200, b'{"context": null}'
    httpd = HTTPServer(("127.0.0.1", 0), _Events)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies",
            "EYEBALL_REPLY_TOKEN": "tok"}


def _input(event):
    return json.dumps({"hook_event_name": event})


def _stdin(text):
    return io.TextIOWrapper(io.BytesIO(text.encode()))


def test_the_fingerprint_does_not_depend_on_the_locale(server):
    tool_input = {"command": "echo Größe"}
    text = json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": tool_input},
                      ensure_ascii=False)
    done = subprocess.run([sys.executable, "-m", "eyeball", "handoffs"], input=text.encode(), capture_output=True,
                          env={**os.environ, **_env(server), "PYTHONIOENCODING": "latin-1"}, timeout=30)
    assert (done.returncode, done.stderr) == (0, b"")
    (_, _, body), = _Events.received
    assert json.loads(body)["call"] == ask_hook.fingerprint("Bash", tool_input)


def test_posts_the_event_name_with_the_token(server):
    cli._handoff_hook(_input("PostToolUse"), _env(server))
    (path, headers, body), = _Events.received
    assert path == "/api/terminal/sessions/abc/handoffs/events"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    sent = json.loads(body)
    assert abs(sent.pop("at") - time.monotonic()) < 5
    assert sent == {"event": "PostToolUse", "pid": None}


@pytest.mark.parametrize("tool, extra", [("Write", {}), ("AskUserQuestion", {"answers": {"a": "b"}})])
def test_a_finished_tool_is_named_by_its_fingerprint(server, tool, extra):
    huge = {"file_path": "/srv/my-app/a", "content": "x" * 5_000_000}
    env = {**_env(server), "CLAUDE_PID": "77"}
    cli._handoff_hook(json.dumps({"hook_event_name": "PostToolUse", "tool_name": tool, "agent_id": "a1",
                                  "tool_input": {**huge, **extra}, "session_id": "s1", "cwd": "/x"}), env)
    (_, _, body), = _Events.received
    sent = json.loads(body)
    del sent["at"]
    assert sent == {"event": "PostToolUse", "pid": 77, "session_id": "s1", "agent_id": "a1",
                    "call": ask_hook.fingerprint(tool, huge)}


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_silent_outside_an_eyeball_terminal(server, drop):
    env = _env(server)
    del env[drop]
    assert cli._handoff_hook(_input("PostToolUse"), env) is None
    assert _Events.received == []


@pytest.mark.parametrize("text", ["", "not json", "[1]", "{}", '{"hook_event_name": 3}'])
def test_bad_stdin_does_nothing(server, text):
    assert cli._handoff_hook(text, _env(server)) is None
    assert _Events.received == []


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse", "PostToolUseFailure"])
def test_context_comes_back_as_additional_context(server, event):
    _Events.reply = json.dumps({"context": "Program output: ok"}).encode()
    out = cli._handoff_hook(_input(event), _env(server))
    assert json.loads(out) == {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "Program output: ok"}}
    assert "\n" not in out


def test_nothing_printed_without_context(server):
    assert cli._handoff_hook(_input("PostToolUse"), _env(server)) is None


def test_nothing_printed_for_empty_context(server):
    _Events.reply = b'{"context": ""}'
    assert cli._handoff_hook(_input("PostToolUse"), _env(server)) is None


def test_stop_posts_but_prints_nothing(server):
    _Events.reply = b'{"context": "ignored"}'
    assert cli._handoff_hook(_input("Stop"), _env(server)) is None
    assert json.loads(_Events.received[0][2])["event"] == "Stop"


def test_cmd_handoffs_prints_one_line_and_exits_zero(server, monkeypatch, capsys):
    _Events.reply = b'{"context": "hi"}'
    for k, v in _env(server).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", _stdin(_input("UserPromptSubmit")))
    assert cli.cmd_handoffs(None) == 0
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"] == "hi"


def test_exits_zero_when_the_server_answers_500(server, monkeypatch, capsys):
    _Events.status = 500
    for k, v in _env(server).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", _stdin(_input("PostToolUse")))
    assert cli.cmd_handoffs(None) == 0
    assert capsys.readouterr().out == ""


def test_exits_zero_when_the_server_is_down(monkeypatch, capsys):
    for k, v in _env("http://127.0.0.1:9").items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", _stdin(_input("PostToolUse")))
    assert cli.cmd_handoffs(None) == 0
    assert capsys.readouterr().out == ""
