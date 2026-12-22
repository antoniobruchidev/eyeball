"""Stand-ins the tests of the guided setup share."""

import http.server
import io
import json
import os
import pty
import select
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

from eyeball.guide.person import Person


class Commands:
    """Stands for subprocess.run. Records each command and starts none; one that
    no test expected fails the test. An answer is an exit code, an exit code and
    what it prints, an exception, or a function of the command giving one."""

    def __init__(self, answers: dict[str, object] | None = None):
        self.answers = dict(answers or {})  # the start of a command -> its answer
        self.calls: list[list[str]] = []
        self.kwargs: list[dict] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        self.kwargs.append(kwargs)
        line = " ".join(argv)
        matching = [start for start in self.answers if line.startswith(start)]
        assert matching, f"no answer for the command: {line}"
        answer = self.answers[max(matching, key=len)]
        if callable(answer):
            answer = answer(argv)
        if isinstance(answer, BaseException):
            raise answer
        code, out = answer if isinstance(answer, tuple) else (answer, "")
        return subprocess.CompletedProcess(argv, code, out, "" if code == 0 else out)


class Talk:
    """A Person that answers with `lines`, one for each question; "" is Enter.
    One question more than that is the end of the input."""

    def __init__(self, folder: Path, *lines: str, commands: Commands | None = None):
        self.commands = commands or Commands()
        self.log = folder / "config" / "setup.log"
        self._stdin = io.StringIO("".join(f"{line}\n" for line in lines))
        self._stdout = io.StringIO()
        self.person = Person(self.log, self._stdin, self._stdout, run=self.commands)

    @property
    def shown(self) -> str:
        return self._stdout.getvalue()

    @property
    def logged(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    @property
    def unused(self) -> str:
        """The answers that no question took."""
        return self._stdin.getvalue()[self._stdin.tell():]


class Terminal:
    """A Python program on a terminal of its own, with `person` ready to use."""

    _START = (
        "import fcntl, sys, termios; from pathlib import Path; "
        "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "  # so that Ctrl-C reaches it
        "from eyeball.guide.person import *; "
        "person = Person(Path(sys.argv[1]), sys.stdin, sys.stdout)\n"
    )

    def __init__(self, log: Path, program: str, cwd: Path | None = None, **env: str):
        self._master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (50, 250))  # wide, or long lines are wrapped
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-c", self._START + program, str(log)],
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                cwd=cwd, env={**os.environ, "TERM": "xterm", **env})
        finally:
            os.close(slave)
        self.shown = ""
        self._seen = 0  # how much of it earlier waits have passed

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        os.close(self._master)

    def type(self, keys: str) -> None:
        os.write(self._master, keys.encode())

    def wait_for(self, text: str, seconds: float = 15) -> str:
        """Everything shown so far, once `text` was shown after the last wait."""
        start, deadline = self._seen, time.monotonic() + seconds
        while text not in self.shown[start:]:
            left = deadline - time.monotonic()
            assert left > 0, f"{text!r} was not shown; got {self.shown!r}"
            if select.select([self._master], [], [], left)[0]:
                try:
                    self.shown += os.read(self._master, 4096).decode(errors="replace")
                except OSError:  # it ended
                    assert text in self.shown[start:], f"it ended with {self.shown!r}"
        self._seen = self.shown.index(text, start) + len(text)
        return self.shown


class FakeManager:
    """Answers like the repo manager, on a free port of loopback. `answers` maps
    "GET /api/repos" to (status, body), or to a function of the request's body."""

    def __init__(self, answers: dict[str, object] | None = None):
        self.answers = dict(answers or {})
        self.requests: list[tuple[str, object]] = []
        self.headers: list[dict[str, str]] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else None
                what = f"{self.command} {self.path}"
                fake.requests.append((what, body))
                fake.headers.append({name.lower(): value for name, value in self.headers.items()})
                answer = fake.answers.get(what, (404, {"detail": "Not Found"}))
                status, sent = answer(body) if callable(answer) else answer
                data = sent if isinstance(sent, bytes) else json.dumps(sent).encode()
                self.send_response(status)
                if status in (301, 302, 303, 307, 308):
                    self.send_header("Location", "/elsewhere")
                self.end_headers()
                if status != 204:
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _answer

            def log_message(self, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_port
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01})
        self._thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._thread.join()
        self._server.server_close()
