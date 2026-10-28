import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}


class StubSupervisor:
    """Records what the routes asked for. Spawns nothing.

    `start_in_background`/`stop_in_background` are plain methods, not
    coroutines, on purpose: the real Supervisor's are too (they create the
    task and return at once), and the routes call them without an
    `await`. Making these `async def` here would silently produce an
    un-awaited coroutine on every call instead of exercising anything.
    """

    def __init__(self):
        self.started = []
        self.stopped = []
        self.cancelled = []
        self.owned_names = set()
        # What a sequence of eyeball's own is doing right now, per name —
        # the third thing `stop_service` counts as something to do,
        # alongside a pid we hold and declared stop steps.
        self.phases = {}
        self.logs = ""
        self.tail_lines = None
        self.logged = set()

    def adopt(self):
        return []

    def has_log(self, name):
        return name in self.logged

    def owned(self, name):
        return name if name in self.owned_names else None

    def phase(self, name):
        return self.phases.get(name)

    def start_in_background(self, service):
        self.started.append(service)
        self.owned_names.add(service.name)

    def stop_in_background(self, name, service):
        self.stopped.append((name, service))
        self.owned_names.discard(name)

    async def cancel_sequence(self, name):
        self.cancelled.append(name)

    async def status(self, services):
        return [{
            "name": s.name,
            "start": [
                {"cmd": st.cmd, "cwd": st.cwd, "timeout": st.timeout,
                 "cwd_abs": f"/abs/{st.cwd or s.cwd}"}
                for st in s.start
            ],
            "stop": [
                {"cmd": st.cmd, "cwd": st.cwd, "timeout": st.timeout,
                 "cwd_abs": f"/abs/{st.cwd or s.cwd}"}
                for st in s.stop
            ],
            "cwd": s.cwd,
            "cwd_abs": f"/abs/{s.cwd}", "url": s.url,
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
    # The fixture's services.json still declares `instructions`, a field the
    # dashboard retired. It loads, and it is simply not passed on.
    assert "instructions" not in body["services"][0]


def test_list_reports_a_broken_file_instead_of_failing(client, eyeball_dir):
    (eyeball_dir / "services.json").write_text('{"services": [{"name": "a",}]}')

    body = client.get("/api/services").json()

    assert body["services"] == []
    assert "services.json" in body["error"]


def test_list_is_readable_without_the_dashboard_header(drive_by):
    assert drive_by.get("/api/services").status_code == 200


def test_a_bad_undeclared_default_env_file_does_not_break_the_list(client, eyeball_dir):
    """A directory named `.env` — or a symlink out of the tree, or a
    symlink to an oddly-named file — sitting under one service's cwd, with
    no `env_file` declared for it, used to fail the whole services.json
    load and empty the strip. Reproduced live: making `apps/other/.env` a
    directory returned `{"services": [], "error": ...}` from
    `/api/services`, with nothing wrong in services.json itself.

    Two services with distinct cwds, so a failure specific to one's
    undeclared default cannot be mistaken for a coincidence of them
    sharing a directory.
    """
    (eyeball_dir.parent / "apps" / "good").mkdir(parents=True)
    (eyeball_dir.parent / "apps" / "bad").mkdir(parents=True)
    (eyeball_dir.parent / "apps" / "bad" / ".env").mkdir()
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "good", "cwd": "apps/good", "start": [{"cmd": "npm run dev"}]},
        {"name": "bad", "cwd": "apps/bad", "start": [{"cmd": "npm run dev"}]},
    ]}))

    body = client.get("/api/services").json()

    assert [s["name"] for s in body["services"]] == ["good", "bad"]
    assert body["error"] is None


def test_a_bad_undeclared_default_env_file_400s_only_its_own_route(client, eyeball_dir):
    """The other half of the fix: the resolved target is still validated,
    just at use time, in the env route — so the one service with the bad
    default still 400s on its own env route, while its sibling's is
    unaffected.
    """
    (eyeball_dir.parent / "apps" / "good").mkdir(parents=True)
    (eyeball_dir.parent / "apps" / "bad").mkdir(parents=True)
    (eyeball_dir.parent / "apps" / "bad" / ".env").mkdir()
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "good", "cwd": "apps/good", "start": [{"cmd": "npm run dev"}]},
        {"name": "bad", "cwd": "apps/bad", "start": [{"cmd": "npm run dev"}]},
    ]}))

    good = client.get("/api/services/good/env")
    bad = client.get("/api/services/bad/env")

    assert good.status_code == 200
    assert bad.status_code == 400
    assert "bad" in bad.json()["detail"]


def test_start_runs_the_declared_command(client, stub):
    response = client.post("/api/services/web/start")

    assert response.status_code == 202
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

    assert client.post("/api/services/web/stop").status_code == 202
    assert [name for name, _ in stub.stopped] == ["web"]


def test_start_returns_202_and_does_not_wait(client, stub):
    response = client.post("/api/services/web/start")

    assert response.status_code == 202
    assert [s.name for s in stub.started] == ["web"]


def test_start_still_ignores_any_command_in_the_body(client, stub):
    client.post("/api/services/web/start", json={"cmd": "touch /tmp/pwned"})

    assert [step.cmd for step in stub.started[0].start] == ["npm run dev"]


def test_stop_returns_202_and_passes_the_declared_steps(client, stub):
    stub.owned_names.add("web")

    response = client.post("/api/services/web/stop")

    assert response.status_code == 202
    assert stub.stopped[0][0] == "web"
    assert [step.cmd for step in stub.stopped[0][1].stop] == ["pkill -f vite"]


def test_stop_works_on_a_service_we_do_not_own_when_it_declares_steps(client, stub):
    """The container case: nothing owned, but the repo says how to stop it."""
    assert client.post("/api/services/web/stop").status_code == 202
    assert stub.stopped


def test_stop_conflicts_only_when_there_is_nothing_to_do(client, stub):
    response = client.post("/api/services/worker/stop")   # no stop steps declared

    assert response.status_code == 409
    assert "did not start" in response.json()["detail"]
    assert "no stop steps" in response.json()["detail"]
    assert stub.stopped == []


def test_stop_aborts_a_sequence_in_flight_even_with_nothing_else_to_do(client, stub):
    """Mid-start a service is not owned yet — the last step, the one
    eyeball goes on to hold, has not spawned — so on the ownership test
    alone a start still running its migrations answers 409 for a service
    that declares no stop steps, and the one thing Stop most needs to
    abort is the one thing it cannot. The strip offers Stop for the whole
    duration of a sequence precisely so aborting is reachable.
    """
    stub.phases["worker"] = "start"

    response = client.post("/api/services/worker/stop")

    assert response.status_code == 202
    assert [name for name, _ in stub.stopped] == ["worker"]


def test_the_row_carries_the_whole_sequence(client):
    [web, _] = client.get("/api/services").json()["services"]

    assert [step["cmd"] for step in web["start"]] == ["npm run dev"]
    assert web["start"][0]["cwd_abs"].endswith(web["cwd"].lstrip("."))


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


def test_config_reports_where_the_servers_actually_are(eyeball_dir, stub):
    """The dashboard builds preview URLs from this.

    Reporting the file's preference while the servers are somewhere else sent
    `Open ↗` to whatever else happened to be on the configured preview port —
    in practice, another eyeball instance, whose task 1 has no previews.
    """
    app = api.create_app(eyeball_dir, supervisor=stub, live_ports=(7417, 7418))
    body = TestClient(app, headers=DASHBOARD).get("/api/config").json()

    assert (body["port"], body["preview_port"]) == (7417, 7418)
    assert body["base_url"] == config.load(eyeball_dir)["base_url"]


def test_config_falls_back_to_the_file_when_nothing_overrides(eyeball_dir, stub):
    app = api.create_app(eyeball_dir, supervisor=stub)
    body = TestClient(app, headers=DASHBOARD).get("/api/config").json()

    stored = config.load(eyeball_dir)
    assert (body["port"], body["preview_port"]) == (stored["port"], stored["preview_port"])


def test_a_live_port_cannot_be_written_back_into_the_file(eyeball_dir, stub):
    """The trap that reporting live ports creates.

    A client echoing the config it just read would otherwise persist a
    one-off fallback port as the repo's stated preference.
    """
    app = api.create_app(eyeball_dir, supervisor=stub, live_ports=(7417, 7418))
    client = TestClient(app, headers=DASHBOARD)

    client.put("/api/config", json={"base_url": "http://x", "port": 7417,
                                    "preview_port": 7418})

    stored = config.load(eyeball_dir)
    assert stored["port"] == 7317, "an ephemeral port was written to the file"
    assert stored["preview_port"] == 7318
    assert stored["base_url"] == "http://x", "the real edit was dropped"


def test_logs_of_a_container_service_come_from_docker(eyeball_dir, stub, monkeypatch):
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "backend", "start": [{"cmd": "true"}], "container": "myapp-backend-1"},
    ]}))
    calls = []
    monkeypatch.setattr(
        api.containerlog, "tail",
        lambda container, lines: calls.append((container, lines)) or "from docker\n",
    )
    client = TestClient(api.create_app(eyeball_dir, supervisor=stub), headers=DASHBOARD)
    r = client.get("/api/services/backend/logs?lines=30")
    assert r.text == "from docker\n"
    assert calls == [("myapp-backend-1", 30)]
    assert stub.tail_lines is None


def test_serve_starts_autostart_services_when_it_starts(eyeball_dir, stub):
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "backend", "start": [{"cmd": "daphne"}], "autostart": True},
        {"name": "frontend", "start": [{"cmd": "npm run dev"}]},
    ]}))
    with TestClient(api.create_app(eyeball_dir, supervisor=stub, autostart=True)):
        pass
    assert [s.name for s in stub.started] == ["backend"]


def test_apps_built_without_autostart_start_nothing(eyeball_dir, stub):
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "backend", "start": [{"cmd": "daphne"}], "autostart": True},
    ]}))
    with TestClient(api.create_app(eyeball_dir, supervisor=stub)):
        pass
    assert stub.started == []
