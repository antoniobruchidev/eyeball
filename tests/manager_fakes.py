"""Stand-ins the repo manager's tests share."""

import json
import socket
import subprocess
import sys
import threading
from pathlib import Path

from eyeball import config, hostservers, store
from eyeball.runner import RunnerError

# Answers what the manager asks a repo's server, from a process of its own:
# the manager may signal it.
_SERVER = """
import http.server, json, socket, sys
answers = json.loads(sys.argv[1])
port, preview = json.loads(sys.argv[2])
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = answers.get(self.path)
        self.send_response(404 if body is None else 200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())
    def log_message(self, *args): pass
server = http.server.HTTPServer(("127.0.0.1", port), Handler)
previews = socket.create_server(("127.0.0.1", preview)) if preview else None
print(server.server_port, flush=True)
server.serve_forever()
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeRunner:
    boot_supported = True

    def __init__(self):
        self.calls = []
        self.states = {}
        self.logs = {}
        self.broken = {}  # method name -> message
        self.pids = {}
        self.servers = {}
        self.boot_command = None
        self.boot_missing = None  # what boot_problem answers
        self.own_services = {}  # one of the person's -> what starting it does
        self.service_boot_command = None  # what start_service answers
        self.by_hand = []  # the commands that stop_by_hand names

    def _did(self, name, *args):
        if name in self.broken:
            raise RunnerError(self.broken[name])
        if name not in ("state", "log_tail"):
            self.calls.append((name, *args))

    def start(self, slug):
        self._did("start", slug)
        self.states[slug] = "active"

    def stop(self, slug):
        self._did("stop", slug)
        self.states[slug] = "inactive"
        self.pids.pop(slug, None)
        if slug in self.servers:
            self.servers.pop(slug).close()

    def runs(self, slug, server):
        """Make `server` the one this runner has started."""
        self.states[slug] = "active"
        self.pids[slug] = server.process.pid
        self.servers[slug] = server

    def pid(self, slug):
        return self.pids.get(slug)

    def restart(self, slug):
        self._did("restart", slug)

    def set_boot(self, slug, on, linger=True):
        self._did("set_boot", slug, on, *([] if linger else ["no linger"]))
        return self.boot_command

    def boot_problem(self):
        return self.boot_missing

    def has_service(self, name):
        if "has_service" in self.broken:
            raise RunnerError(self.broken["has_service"])
        return name in self.own_services

    def start_service(self, name):
        self._did("start_service", name)
        self.own_services[name]()
        return self.service_boot_command

    def stop_by_hand(self):
        return self.by_hand

    def state(self, slug):
        self._did("state", slug)
        return self.states.get(slug, "inactive")

    def log_command(self, slug):
        return f"the log command of {slug}"

    def log_tail(self, slug, lines=20):
        self._did("log_tail", slug)
        return self.logs.get(slug, [])


def set_up(folder: Path, port: int | None = None, **settings) -> Path:
    """Make `folder` a repo that is set up; its `.eyeball/`."""
    eyeball_dir = folder / config.DIRNAME
    store.init_db(config.db_path(eyeball_dir))
    port = port or free_port()
    config.save(eyeball_dir, {"port": port, "preview_port": port + 1, **settings})
    return eyeball_dir


def add_tasks(eyeball_dir: Path, *statuses: str) -> None:
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        for status in statuses:
            task = store.create_task(
                conn, title="t", path="/", what_to_check="w")
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task["id"]))
            conn.commit()
    finally:
        conn.close()


class Server:
    """A repo's server as the manager sees it: a process and its registration.
    It takes any free port, and none for previews, unless `ports` says which."""

    def __init__(self, folder: Path, *, terminal=True, sessions=0, server_id=None,
                 ports=(0, 0), **entry):
        eyeball_dir = folder / config.DIRNAME
        answers = {
            "/api/config": {
                "server_id": server_id or config.server_id(eyeball_dir), "terminal": terminal},
        }
        if terminal:
            answers["/api/terminal/sessions"] = {
                "sessions": [{"id": str(i), "exited": False} for i in range(sessions)]
                + [{"id": "old", "exited": True}]}
        self.process = subprocess.Popen(
            [sys.executable, "-c", _SERVER, json.dumps(answers), json.dumps(ports)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.port = int(self.process.stdout.readline())
        # Until it is collected, an ended child still looks alive to the registry.
        self._reaper = threading.Thread(target=self.process.wait, daemon=True)
        self._reaper.start()
        hostservers.register(
            folder.name, self.port, pid=self.process.pid, path=str(folder), **entry)

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def close(self):
        self.process.kill()
        self._reaper.join(5)
        self.process.stdout.close()
        hostservers.unregister(self.port, pid=self.process.pid)
