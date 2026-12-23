"""Stand-ins the tests of the guided setup share."""

import http.server
import io
import json
import os
import pty
import select
import socket
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from eyeball import cli, hostservers, repobook
from eyeball.guide.person import Person
from eyeball.guide.state import Setup
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.manager_app import create_manager_app
from eyeball.remoteauth import Keyring
from eyeball.repobook import RepoBook
from eyeball.termlock import TerminalLock
from manager_fakes import FakeRunner, Server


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


FORBIDDEN = {"systemctl", "loginctl", "journalctl", "busctl", "tailscale", "sudo", "uv",
             "claude", "curl", "xdg-open"}


@pytest.fixture
def nothing_real(monkeypatch):
    """No real system command; a test file asks for it with `pytestmark`. It sees
    only the first word of a command started in the test's own process: not what
    a shell or another program runs, nor what a `Terminal` or its program does."""
    real = subprocess.Popen

    class Popen(real):
        def __init__(self, args, *rest, **kwargs):
            path = Path(os.fsdecode(args if isinstance(args, (str, bytes)) else args[0]))
            if path.name in FORBIDDEN and not _is_a_stand_in(path):
                pytest.fail(f"a test reached the real {path}")
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Popen)
    monkeypatch.delenv("EYEBALL_TERMINAL_SESSION", raising=False)


def _is_a_stand_in(path: Path) -> bool:
    temporary = Path(tempfile.gettempdir()).resolve()
    return path.is_absolute() and path.resolve().is_relative_to(temporary)


def program(path: Path, body: str = "exit 0") -> Path:
    """A shell script in a program's place, only ever in a temporary folder: a
    real program may be a link, and writing would go through it."""
    temporary = Path(tempfile.gettempdir()).resolve()
    assert path.resolve().is_relative_to(temporary) and not path.is_symlink(), path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def setup_with(talk: Talk, runner=None, **settings) -> Setup:
    """What a step gets, with this talk's person."""
    return Setup(talk.person, runner or FakeRunner(), RepoBook(), **settings)


class ServingRunner(FakeRunner):
    """What it starts is a real process that the registry lists."""

    def __init__(self):
        super().__init__()
        self.does_not_serve = False
        self.all = []

    def start(self, slug):
        super().start(slug)
        if not self.does_not_serve:
            [repo] = [r for r in RepoBook().read().repos if r.slug == slug]
            server = Server(Path(repo.path), slug=slug, **self._recorded(slug))
            self.all.append(server)
            self.runs(slug, server)

    def _recorded(self, slug):
        return {}


class CurrentRunner(ServingRunner):
    """Its projects are on record with the settings that they started with."""

    def restart(self, slug):
        self.stop(slug)
        self.start(slug)

    def _recorded(self, slug):
        book = RepoBook().read()
        host = repobook.effective(book, slug).network.host
        return {"settings": repobook.fingerprint(book, slug), "version": cli.eyeball_version(),
                "remote": not cli.is_loopback(host)}


class Running:
    """The manager's app on a free port of loopback."""

    def __init__(self):
        self.book = RepoBook()
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        self.runner, self.app = self._make()
        self._server = uvicorn.Server(uvicorn.Config(
            self._serve, interface="asgi3", log_level="critical"))
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._socket]}, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            assert time.monotonic() < deadline, "the manager did not start"
            time.sleep(0.01)

    def _make(self):
        runner = ServingRunner()
        return runner, create_manager_app(
            Machine(), self.book, runner, keyring=None, gate=None, lock=None,
            bind_host="127.0.0.1", allowed_hosts=[], on_restart=lambda: None,
            address=lambda: None)

    async def _serve(self, scope, receive, send):
        await self.app(scope, receive, send)

    def close(self):
        self._server.should_exit = True
        self._thread.join(10)
        for server in self.runner.all:
            server.close()

    @property
    def page(self):
        return f"http://127.0.0.1:{self.port}"


class Restarting(Running):
    """One that takes on the saved settings when it restarts, and is on record
    with those that it has. It listens on loopback all the same."""

    restarts = -1

    def _make(self):
        runner = self.runner if self.restarts >= 0 else CurrentRunner()
        self.restarts += 1
        book, machine = self.book.read(), Machine()
        network = book.settings.network
        remote = not cli.is_loopback(network.host)
        hostservers.register_manager(
            self.port, cli.eyeball_version(), repobook.fingerprint(book, None), remote)
        return runner, create_manager_app(
            machine, self.book, runner,
            keyring=Keyring(None, machine=machine) if remote else None,
            gate=MachineGate(machine, None) if remote else None,
            lock=TerminalLock.default(machine.id) if remote else None,
            bind_host=network.host, allowed_hosts=list(network.allowed_hosts),
            on_restart=self._restart, address=lambda: f"http://my-box.example.ts.net:{self.port}")

    def _restart(self):
        self.runner, self.app = self._make()

    def close(self):
        super().close()
        hostservers.unregister_manager()
