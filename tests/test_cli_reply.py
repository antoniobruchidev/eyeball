import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from eyeball import cli


class _Recorder(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        type(self).received.append((self.path, dict(self.headers), self.rfile.read(length)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"id": "r_1"}')

    do_GET = do_POST

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Recorder.received = []
    httpd = HTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join()


HOOK_INPUT = json.dumps({"hook_event_name": "Stop", "last_assistant_message": "All done.\n\n```\nls\n```"})


def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies",
            "EYEBALL_REPLY_TOKEN": "tok"}


def test_posts_the_reply_with_the_token(server):
    cli._send_reply(HOOK_INPUT, _env(server))
    (path, headers, body), = _Recorder.received
    assert path == "/api/terminal/sessions/abc/replies"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    assert json.loads(body) == {"text": "All done.\n\n```\nls\n```"}


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_does_nothing_outside_an_eyeball_terminal(server, drop):
    env = _env(server)
    del env[drop]
    cli._send_reply(HOOK_INPUT, env)
    assert _Recorder.received == []


@pytest.mark.parametrize("stdin", ["", "not json", "[]", json.dumps({"last_assistant_message": ""}),
                                   json.dumps({"last_assistant_message": 5})])
def test_nothing_to_send_is_quiet(server, stdin):
    cli._send_reply(stdin, _env(server))  # must not raise for empty/absent text
    assert _Recorder.received == []


def test_the_command_always_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(HOOK_INPUT))
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv("EYEBALL_REPLY_URL", "http://127.0.0.1:9/nothing-listens-here")
    assert cli.main(["reply"]) == 0


def test_bad_stdin_still_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{{{"))
    assert cli.main(["reply"]) == 0


def _other_recorder():
    class Other(_Recorder):
        received: list = []

    httpd = HTTPServer(("127.0.0.1", 0), Other)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, thread, Other


def _stop(httpd, thread):
    httpd.shutdown()
    httpd.server_close()
    thread.join()


@pytest.mark.parametrize("var", ["http_proxy", "HTTP_PROXY"])
def test_a_configured_proxy_is_bypassed(server, monkeypatch, var):
    proxy, thread, Other = _other_recorder()
    try:
        monkeypatch.setenv(var, f"http://127.0.0.1:{proxy.server_address[1]}")
        cli._send_reply(HOOK_INPUT, _env(server))
        assert len(_Recorder.received) == 1
        assert Other.received == []
    finally:
        _stop(proxy, thread)


def test_a_redirect_is_not_followed(monkeypatch):
    target, t1, Other = _other_recorder()

    class Redirector(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_address[1]}/x")
            self.end_headers()

        def log_message(self, *args):
            pass

    redirector = HTTPServer(("127.0.0.1", 0), Redirector)
    t2 = threading.Thread(target=redirector.serve_forever, daemon=True)
    t2.start()
    try:
        env = _env(f"http://127.0.0.1:{redirector.server_address[1]}")
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr("sys.stdin", io.StringIO(HOOK_INPUT))
        assert cli.main(["reply"]) == 0
        assert Other.received == []
    finally:
        _stop(redirector, t2)
        _stop(target, t1)
