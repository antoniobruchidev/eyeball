import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from eyeball import cli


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


def test_posts_the_event_name_with_the_token(server):
    cli._handoff_hook(_input("PostToolUse"), _env(server))
    (path, headers, body), = _Events.received
    assert path == "/api/terminal/sessions/abc/handoffs/events"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    assert json.loads(body) == {"event": "PostToolUse"}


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
    assert json.loads(_Events.received[0][2]) == {"event": "Stop"}


def test_cmd_handoffs_prints_one_line_and_exits_zero(server, monkeypatch, capsys):
    import io
    _Events.reply = b'{"context": "hi"}'
    for k, v in _env(server).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(_input("UserPromptSubmit")))
    assert cli.cmd_handoffs(None) == 0
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["additionalContext"] == "hi"


def test_exits_zero_when_the_server_answers_500(server, monkeypatch, capsys):
    import io
    _Events.status = 500
    for k, v in _env(server).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(_input("PostToolUse")))
    assert cli.cmd_handoffs(None) == 0
    assert capsys.readouterr().out == ""


def test_exits_zero_when_the_server_is_down(monkeypatch, capsys):
    import io
    for k, v in _env("http://127.0.0.1:9").items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(_input("PostToolUse")))
    assert cli.cmd_handoffs(None) == 0
    assert capsys.readouterr().out == ""
