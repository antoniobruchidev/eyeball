import json

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.routing import Route
from starlette.websockets import WebSocketDisconnect

from eyeball import api, config, remoteauth, store
# tests/ is not a package; pytest's default prepend import mode puts it on sys.path.
from test_api_services import StubSupervisor

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

# Every route the dashboard registers with --terminal on, classified.
# Adding a route without classifying it here fails
# test_every_route_is_classified — that is the deny-by-default guarantee.
TESTER_ALLOWED = {
    ("GET", "/api/tasks"),
    ("GET", "/api/tasks/{task_id}/preview/{version}"),
    ("POST", "/api/tasks/{task_id}/verdict"),
    ("GET", "/api/config"),
    ("GET", "/api/events"),
    ("GET", "/api/screener"),
    ("GET", "/api/screenings/{screening_id}/shot/{name}"),
    ("GET", "/api/docs"),
    ("GET", "/api/services"),
    ("GET", "/api/services/{name}/logs"),
}
TESTER_REFUSED = {
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    ("POST", "/api/tasks/{task_id}/archive"),
    ("PUT", "/api/config"),
    ("POST", "/api/services/{name}/start"),
    ("POST", "/api/services/{name}/stop"),
    ("GET", "/api/services/{name}/env"),
    ("PUT", "/api/services/{name}/env"),
    ("DELETE", "/api/services/{name}/env/{key}"),
    ("POST", "/api/screenings"),
    ("POST", "/api/terminal/sessions"),
    ("GET", "/api/terminal/sessions"),
    ("DELETE", "/api/terminal/sessions/{session_id}"),
    ("POST", "/api/terminal/sessions/{session_id}/ticket"),
    ("WS", "/api/terminal/ws"),
}
SAMPLE = {"task_id": "1", "version": "1", "screening_id": "1", "name": "web",
          "key": "K", "session_id": "s"}


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "stop": [{"cmd": "pkill -f vite"}], "url": "http://localhost:3000"},
    ]}))
    return d


@pytest.fixture
def stub():
    return StubSupervisor()


def _app(eyeball_dir, stub):
    return api.create_app(
        eyeball_dir, supervisor=stub, terminal=True,
        remote_token="owner-tok", tester_token="tester-tok",
    )


def _client(app, token):
    client = TestClient(app, base_url="http://localhost", headers=DASHBOARD,
                        follow_redirects=False)
    client.cookies.set(remoteauth.COOKIE, token)
    return client


def _registered(app):
    found = set()
    for route in app.routes:
        if isinstance(route, APIWebSocketRoute):
            found.add(("WS", route.path))
        elif isinstance(route, (APIRoute, Route)):
            for method in route.methods - {"HEAD"}:
                found.add((method, route.path))
    return found


def test_every_route_is_classified(eyeball_dir, stub):
    assert _registered(_app(eyeball_dir, stub)) == TESTER_ALLOWED | TESTER_REFUSED


@pytest.mark.parametrize("method,path", sorted(TESTER_REFUSED - {("WS", "/api/terminal/ws")}))
def test_tester_is_refused(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    r = client.request(method, path.format(**SAMPLE), json={})
    assert r.status_code == 403
    assert r.text == "not available with the tester token"
    assert stub.started == [] and stub.stopped == []


def test_tester_terminal_socket_is_closed(eyeball_dir, stub):
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect("/api/terminal/ws?ticket=x"):
            pass
    assert caught.value.code == 1008


def test_config_tells_a_tester_its_role_and_hides_the_terminal(eyeball_dir, stub):
    body = _client(_app(eyeball_dir, stub), "tester-tok").get("/api/config").json()
    assert body["role"] == "tester"
    assert body["terminal"] is False
    assert "preview_port" in body  # the dashboard builds preview URLs from it


def test_config_tells_the_owner_its_role(eyeball_dir, stub):
    body = _client(_app(eyeball_dir, stub), "owner-tok").get("/api/config").json()
    assert body["role"] == "owner"
    assert body["terminal"] is True


def test_config_on_a_loopback_app_is_owner(eyeball_dir, stub):
    app = api.create_app(eyeball_dir, supervisor=stub)
    assert TestClient(app).get("/api/config").json()["role"] == "owner"


def test_services_are_reduced_for_a_tester(eyeball_dir, stub):
    stub.logged = {"web"}
    body = _client(_app(eyeball_dir, stub), "tester-tok").get("/api/services").json()
    assert body["services"] == [{
        "name": "web", "url": "http://localhost:3000", "state": "down", "has_logs": True,
    }]


def test_services_are_whole_for_the_owner(eyeball_dir, stub):
    row = _client(_app(eyeball_dir, stub), "owner-tok").get("/api/services").json()["services"][0]
    assert row["start"][0]["cmd"] == "npm run dev"


def test_tester_verdict_is_recorded_as_tester(eyeball_dir, stub):
    conn = store.connect(config.db_path(eyeball_dir))
    tid = store.create_task(conn, title="t", path="/x", what_to_check="look")["id"]
    conn.close()
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    r = client.post(f"/api/tasks/{tid}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["verdict_by"] == "tester"


def test_tester_may_read_logs(eyeball_dir, stub):
    stub.logs = "hello\n"
    r = _client(_app(eyeball_dir, stub), "tester-tok").get("/api/services/web/logs")
    assert r.status_code == 200 and r.text == "hello\n"
