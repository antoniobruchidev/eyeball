import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}


class StubSupervisor:
    """Records what the routes asked for. Spawns nothing."""

    def __init__(self):
        self.started = []
        self.stopped = []
        self.owned_names = set()
        self.logs = ""
        self.tail_lines = None

    def adopt(self):
        return []

    def owned(self, name):
        return name if name in self.owned_names else None

    async def start(self, service):
        self.started.append(service)
        self.owned_names.add(service.name)

    async def stop(self, name):
        self.stopped.append(name)
        self.owned_names.discard(name)

    async def status(self, services):
        return [{
            "name": s.name,
            "start": [{"cmd": st.cmd, "cwd": st.cwd, "timeout": st.timeout} for st in s.start],
            "stop": [{"cmd": st.cmd, "cwd": st.cwd, "timeout": st.timeout} for st in s.stop],
            "cwd": s.cwd,
            "cwd_abs": f"/abs/{s.cwd}", "url": s.url,
            "instructions": s.instructions,
            "state": "up" if s.name in self.owned_names else "down",
            "ours": s.name in self.owned_names,
            "pid": None, "started_at": None, "exit_code": None,
        } for s in services]

    def tail(self, name, lines=200):
        self.tail_lines = lines
        return self.logs


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "stop": [{"cmd": "pkill -f vite"}],
         "url": "http://localhost:3000", "instructions": "Vite."},
        {"name": "worker", "start": [{"cmd": "make worker"}]},
    ]}))
    return d


@pytest.fixture
def stub():
    return StubSupervisor()


@pytest.fixture
def client(eyeball_dir, stub):
    return TestClient(api.create_app(eyeball_dir, supervisor=stub), headers=DASHBOARD)


@pytest.fixture
def drive_by(eyeball_dir, stub):
    return TestClient(api.create_app(eyeball_dir, supervisor=stub))


def test_list_returns_every_declared_service(client):
    body = client.get("/api/services").json()

    assert [s["name"] for s in body["services"]] == ["web", "worker"]
    assert body["error"] is None
    assert body["services"][0]["instructions"] == "Vite."


def test_list_reports_a_broken_file_instead_of_failing(client, eyeball_dir):
    (eyeball_dir / "services.json").write_text('{"services": [{"name": "a",}]}')

    body = client.get("/api/services").json()

    assert body["services"] == []
    assert "services.json" in body["error"]


def test_list_is_readable_without_the_dashboard_header(drive_by):
    assert drive_by.get("/api/services").status_code == 200


def test_start_runs_the_declared_command(client, stub):
    response = client.post("/api/services/web/start")

    assert response.status_code == 200
    assert [[st.cmd for st in s.start] for s in stub.started] == [["npm run dev"]]
    assert response.json()["state"] == "up"


def test_start_ignores_any_command_in_the_request_body(client, stub):
    """The invariant: the browser names a service, never a command."""
    client.post("/api/services/web/start", json={"start": "touch /tmp/pwned"})

    assert [[st.cmd for st in s.start] for s in stub.started] == [["npm run dev"]]


def test_start_refuses_a_caller_that_is_not_the_dashboard(drive_by, stub):
    assert drive_by.post("/api/services/web/start").status_code == 403
    assert stub.started == []


def test_stop_refuses_a_caller_that_is_not_the_dashboard(drive_by, stub):
    stub.owned_names.add("web")

    assert drive_by.post("/api/services/web/stop").status_code == 403
    assert stub.stopped == []


def test_stop_stops_a_service_we_own(client, stub):
    stub.owned_names.add("web")

    assert client.post("/api/services/web/stop").status_code == 200
    assert stub.stopped == ["web"]


def test_stop_conflicts_on_a_service_we_did_not_start(client, stub):
    response = client.post("/api/services/web/stop")

    assert response.status_code == 409
    assert "did not start" in response.json()["detail"]
    assert stub.stopped == []


def test_an_unknown_service_is_a_404(client):
    assert client.post("/api/services/nope/start").status_code == 404
    assert client.post("/api/services/nope/stop").status_code == 404
    assert client.get("/api/services/nope/logs").status_code == 404


def test_logs_return_the_tail_as_plain_text(client, stub):
    stub.logs = "listening on :3000\n"

    response = client.get("/api/services/web/logs")

    assert response.status_code == 200
    assert response.text == "listening on :3000\n"
    assert response.headers["content-type"].startswith("text/plain")
    assert stub.tail_lines == 200


def test_logs_pass_the_requested_line_count_through(client, stub):
    client.get("/api/services/web/logs?lines=12")

    assert stub.tail_lines == 12


def test_logs_require_the_dashboard_header(drive_by):
    assert drive_by.get("/api/services/web/logs").status_code == 403
