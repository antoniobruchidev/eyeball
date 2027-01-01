import asyncio
import json
import re

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.routing import Route
from starlette.websockets import WebSocketDisconnect

from eyeball import api, config, hostservers, remoteauth, store
# tests/ is not a package; pytest's default prepend import mode puts it on sys.path.
from test_api_services import StubSupervisor
from voice_fakes import FakeTranscribeClient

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
    ("GET", "/api/room"),
    ("GET", "/api/room/unread"),
    ("POST", "/api/room/messages"),
    ("POST", "/api/room/voice"),
    ("GET", "/api/room/messages/{message_id}/audio"),
    ("DELETE", "/api/room/messages/{message_id}"),
    ("POST", "/api/room/read"),
}
TESTER_REFUSED = {
    ("GET", "/openapi.json"),
    ("GET", "/docs"),
    ("GET", "/docs/oauth2-redirect"),
    ("GET", "/redoc"),
    ("POST", "/api/tasks/{task_id}/archive"),
    ("POST", "/api/tasks/share"),
    ("PUT", "/api/config"),
    ("GET", "/api/phone-link"),
    ("GET", "/api/phone-link/all"),
    ("GET", "/api/files/tree"),
    ("GET", "/api/files/content"),
    ("GET", "/api/files/raw"),
    ("GET", "/api/tasks/{task_id}/files"),
    ("GET", "/api/devices"),
    ("POST", "/api/devices/{device_id}/allow"),
    ("POST", "/api/devices/{device_id}/deny"),
    ("POST", "/api/devices/{device_id}/clear-lockout"),
    ("DELETE", "/api/devices/{device_id}"),
    ("POST", "/api/tokens/{kind}/rotate"),
    ("GET", "/api/inbox"),
    ("GET", "/api/inbox/{item_id}"),
    ("POST", "/api/inbox/{item_id}/dismiss"),
    ("POST", "/api/push/tokens"),
    ("DELETE", "/api/push/tokens"),
    ("POST", "/api/terminal/sessions/{session_id}/voice"),
    ("POST", "/api/terminal/sessions/{session_id}/replies"),
    ("POST", "/api/terminal/sessions/{session_id}/notices"),
    ("POST", "/api/terminal/sessions/{session_id}/chat/events"),
    ("GET", "/api/terminal/sessions/{session_id}/chat"),
    ("POST", "/api/terminal/sessions/{session_id}/questions"),
    ("GET", "/api/terminal/sessions/{session_id}/questions/{question_id}"),
    ("POST", "/api/terminal/sessions/{session_id}/questions/{question_id}/taken"),
    ("POST", "/api/terminal/sessions/{session_id}/questions/{question_id}/answer"),
    ("POST", "/api/terminal/sessions/{session_id}/questions/{question_id}/hide"),
    ("POST", "/api/terminal/sessions/{session_id}/message"),
    ("POST", "/api/terminal/sessions/{requester}/handoffs"),
    ("POST", "/api/terminal/sessions/{requester}/handoffs/events"),
    ("GET", "/api/terminal/sessions/{requester}/handoffs/{handoff_id}"),
    ("GET", "/api/terminal/sessions/{session_id}/replies/{reply_id}"),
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
    ("POST", "/api/terminal/unlock"),
    ("POST", "/api/terminal/lock"),
    ("GET", "/api/terminal/lock-times"),
    ("PUT", "/api/terminal/lock-times"),
    ("WS", "/api/terminal/ws"),
    ("DELETE", "/api/room"),
    ("GET", "/api/chats"),
    ("POST", "/api/chats"),
    ("GET", "/api/chats/sessions"),
    ("DELETE", "/api/chats/{chat_id}"),
    ("POST", "/api/chats/{chat_id}/ticket"),
    ("WS", "/api/chats/ws"),
    ("GET", "/api/chats/{chat_id}/earlier"),
    ("GET", "/api/chats/{chat_id}/questions"),
    ("GET", "/api/chats/{chat_id}/replies/{item_id}/spoken"),
    ("POST", "/api/chats/{chat_id}/messages"),
    ("DELETE", "/api/chats/{chat_id}/messages/{message_id}"),
    ("POST", "/api/chats/{chat_id}/attachments"),
    ("DELETE", "/api/chats/{chat_id}/attachments/{file_id}"),
    ("POST", "/api/chats/{chat_id}/stop"),
    ("POST", "/api/chats/{chat_id}/tasks/{task_id}/stop"),
    ("POST", "/api/chats/{chat_id}/questions/{question_id}/answer"),
    ("PUT", "/api/chats/{chat_id}/settings"),
    ("POST", "/api/chats/{chat_id}/terminal"),
    ("POST", "/api/chats/{chat_id}/voice"),
    ("POST", "/api/chats/{chat_id}/handoffs"),
    ("GET", "/api/chats/{chat_id}/handoffs/{handoff_id}"),
}
SOCKETS = {("WS", "/api/terminal/ws"), ("WS", "/api/chats/ws")}
SAMPLE = {"task_id": "1", "version": "1", "screening_id": "1", "name": "web",
          "key": "K", "session_id": "s", "reply_id": "r_00000000",
          "item_id": "r_00000000", "device_id": "d", "kind": "tester", "message_id": "1",
          "conversation_id": "aaaaaaaa-0000-4000-8000-000000000001", "program": "git",
          "requester": "s", "file_id": "f1", "handoff_id": "h_00000000", "question_id": "q_00000000",
          "chat_id": "c_00000000"}


def _sample(path: str) -> str:
    """The route path with SAMPLE values, converters (`{x:path}`) and all."""
    return re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: SAMPLE[m.group(1)], path)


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
        probe_token="probe-tok", voice=True, voice_client=FakeTranscribeClient(),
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


def test_the_only_mount_is_the_static_one(eyeball_dir, stub):
    from starlette.routing import Mount

    mounts = [r for r in _app(eyeball_dir, stub).routes if isinstance(r, Mount)]
    assert len(mounts) == 1 and mounts[0].path in ("", "/")


def test_every_route_is_classified(eyeball_dir, stub):
    assert _registered(_app(eyeball_dir, stub)) == TESTER_ALLOWED | TESTER_REFUSED


@pytest.mark.parametrize("method,path", sorted(TESTER_REFUSED - SOCKETS))
def test_tester_is_refused(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    r = client.request(method, _sample(path), json={})
    assert r.status_code == 403
    assert r.text == "not available with the tester token"
    assert stub.started == [] and stub.stopped == []


@pytest.mark.parametrize("path", sorted(path for _, path in SOCKETS))
def test_tester_sockets_are_closed(eyeball_dir, stub, path):
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(f"{path}?ticket=x"):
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


def test_config_names_the_manager_port_for_the_owner_only(eyeball_dir, stub):
    app = _app(eyeball_dir, stub)
    at_the_machine = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5000))

    def port(client):
        return client.get("/api/config").json()["manager_port"]

    assert port(at_the_machine) is None  # no manager is running
    hostservers.register_manager(7400, "1", "a", remote=True)  # read per request
    assert port(at_the_machine) == port(_client(app, "owner-tok")) == 7400
    for token in ("tester-tok", "probe-tok"):
        assert "manager_port" not in _client(app, token).get("/api/config").json()

    # A manager on loopback only is a link that would not open from elsewhere.
    hostservers.register_manager(7400, "1", "a", remote=False)
    assert port(at_the_machine) == 7400
    assert port(_client(app, "owner-tok")) is None


def test_config_names_the_managers_own_scheme(eyeball_dir, stub):
    """It can have a certificate where this repo has none, and the reverse."""
    app = _app(eyeball_dir, stub)
    here = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5000))

    def scheme(client):
        return client.get("/api/config").json()["manager_scheme"]

    assert scheme(here) is None  # no manager is running
    for its in ("https", "http"):
        hostservers.register_manager(7400, "1", "a", remote=True, scheme=its)
        assert scheme(_client(app, "owner-tok")) == its
        assert scheme(here) == "http"  # on this computer it always is
    hostservers.register_manager(7400, "1", "a", remote=True)  # it does not say
    assert scheme(_client(app, "owner-tok")) is None
    assert "manager_scheme" not in _client(app, "tester-tok").get("/api/config").json()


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
    store.set_shared(conn, [tid], True)  # a tester only reaches shared tasks
    conn.close()
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    r = client.post(f"/api/tasks/{tid}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["verdict_by"] == "tester"


def test_tester_may_read_logs(eyeball_dir, stub):
    stub.logs = "hello\n"
    r = _client(_app(eyeball_dir, stub), "tester-tok").get("/api/services/web/logs")
    assert r.status_code == 200 and r.text == "hello\n"


@pytest.mark.parametrize("method,path", sorted(
    x for x in TESTER_ALLOWED if x[1] != "/api/events"))
def test_allowed_routes_are_not_refused_to_a_tester(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "tester-tok")
    r = client.request(method, _sample(path), json={})
    assert r.status_code != 403 or r.text != "not available with the tester token"


def test_tester_may_open_the_event_stream(eyeball_dir, stub):
    app = _app(eyeball_dir, stub)
    assert remoteauth.tester_may("GET", "/api/events")
    assert any(getattr(r, "path", None) == "/api/events" for r in app.routes)


def test_broken_services_file_is_not_spelled_out_to_a_tester(eyeball_dir, stub):
    (eyeball_dir / "services.json").write_text("{not json")
    app = _app(eyeball_dir, stub)
    tester = _client(app, "tester-tok").get("/api/services").json()
    assert tester == {"services": [],
                      "error": "the services file is invalid — ask the owner"}
    owner = _client(app, "owner-tok").get("/api/services").json()
    assert owner["error"] and owner["error"] != tester["error"]


def _services_frame(app, role):
    from starlette.requests import Request

    route = next(r for r in app.routes if getattr(r, "path", None) == "/api/events")
    scope = {"type": "http", "headers": [], remoteauth.ROLE_KEY: role}

    async def run():
        response = await route.endpoint(Request(scope))
        gen = response.body_iterator
        try:
            for _ in range(3):
                chunk = await asyncio.wait_for(gen.__anext__(), timeout=5)
                if chunk.startswith("event: services"):
                    return chunk
        finally:
            await gen.aclose()

    return asyncio.run(run())


def test_event_stream_hides_failure_detail_from_a_tester(eyeball_dir, stub):
    real_status = stub.status

    async def status(services):
        rows = await real_status(services)
        for row in rows:
            row["phase"] = None
            row["step"] = None
            row["failure"] = {"error": "SECRET-TRACEBACK", "exit_code": 137}
            row["exit_code"] = 137
        return rows

    stub.status = status
    app = _app(eyeball_dir, stub)
    tester = _services_frame(app, remoteauth.TESTER)
    owner = _services_frame(app, remoteauth.OWNER)
    assert "SECRET-TRACEBACK" not in tester and "137" not in tester
    assert "web" in tester and "down" in tester
    assert "SECRET-TRACEBACK" in owner


def test_event_stream_does_not_spell_out_a_parse_error_to_a_tester(eyeball_dir, stub):
    (eyeball_dir / "services.json").write_text("{not json")
    app = _app(eyeball_dir, stub)
    assert json.loads(_services_frame(app, remoteauth.TESTER).split("data: ", 1)[1]) == {"token": "invalid"}
    assert _services_frame(app, remoteauth.OWNER).count("invalid:") == 1


def test_service_logs_do_not_spell_out_a_parse_error_to_a_tester(eyeball_dir, stub):
    (eyeball_dir / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": "SECRETCMD", "url": "http://localhost:3000"},
    ]}))
    app = _app(eyeball_dir, stub)
    tester = _client(app, "tester-tok").get("/api/services/web/logs")
    assert tester.status_code == 200
    assert tester.text == "the services file is invalid \u2014 ask the owner"
    assert "SECRETCMD" not in tester.text
    owner = _client(app, "owner-tok").get("/api/services/web/logs")
    assert owner.status_code == 400
    assert owner.text != tester.text


def test_screener_batch_is_reduced_for_a_tester():
    full = {"id": 3, "status": "running", "task_ids": [1, 2], "done_ids": [1],
            "log_path": "/home/x/log", "usage": {"a": 1}, "cost_usd": 0.5,
            "rate_limit": {"b": 2}, "tokens_so_far": 9}
    assert api._tester_screener_batch(full) == {
        "id": 3, "status": "running", "task_ids": [1, 2], "done_ids": [1]}
    assert api._tester_screener_batch(None) is None


def test_screener_route_and_frame_are_reduced_for_a_tester(eyeball_dir, stub):
    app = _app(eyeball_dir, stub)
    full = {"id": 3, "status": "done", "task_ids": [1], "done_ids": [1],
            "log_path": "/home/x/log", "usage": {}, "cost_usd": 0.5, "rate_limit": None}
    app.state.screener.status = lambda: full
    tester = _client(app, "tester-tok").get("/api/screener").json()
    assert set(tester) == {"available", "reason", "batch"}
    assert set(tester["batch"]) == {"id", "status", "task_ids", "done_ids"}
    owner = _client(app, "owner-tok").get("/api/screener").json()
    assert {"log_path", "usage", "cost_usd", "rate_limit"} <= set(owner["batch"])


def test_tester_sees_the_declared_roles(eyeball_dir, stub):
    config.save(eyeball_dir, {"roles": ["guest", "admin"]})
    r = _client(_app(eyeball_dir, stub), "tester-tok").get("/api/config")
    assert r.status_code == 200
    assert r.json()["roles"] == ["guest", "admin"]


def test_tester_cannot_change_roles(eyeball_dir, stub):
    r = _client(_app(eyeball_dir, stub), "tester-tok").put(
        "/api/config", json={"roles": ["root"]}
    )
    assert r.status_code == 403
    assert config.load(eyeball_dir)["roles"] == []


# ---- probe role: held to exactly the tester allowlist ------------------

def test_the_restricted_roles_are_exactly_tester_and_probe():
    # The middleware applies one predicate to both restricted roles; the
    # per-route tests below pin that the probe token is refused wherever
    # the tester is.
    assert remoteauth.RESTRICTED == {remoteauth.TESTER, remoteauth.PROBE}


@pytest.mark.parametrize("method,path", sorted(
    x for x in TESTER_ALLOWED if x[1] != "/api/events"))
def test_probe_token_reaches_what_the_tester_reaches(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    r = client.request(method, _sample(path), json={})
    assert r.status_code != 403 or r.text != "not available with the tester token"


@pytest.mark.parametrize("method,path", sorted(TESTER_REFUSED - SOCKETS))
def test_probe_token_is_refused_where_the_tester_is(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    r = client.request(method, _sample(path), json={})
    assert r.status_code == 403
    assert r.text == "not available with the tester token"
    assert stub.started == [] and stub.stopped == []


def test_probe_terminal_socket_is_closed(eyeball_dir, stub):
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/api/terminal/ws?ticket=x"):
            pass
    assert closed.value.code == 1008


def test_probe_may_open_the_event_stream():
    # Same predicate as the tester; the stream itself is infinite, so only
    # the predicate is asserted (as the tester's counterpart does).
    assert remoteauth.tester_may("GET", "/api/events")


def test_probe_config_reports_its_role(eyeball_dir, stub):
    r = _client(_app(eyeball_dir, stub), "probe-tok").get("/api/config")
    assert r.json()["role"] == "probe"


def test_probe_config_hides_the_terminal(eyeball_dir, stub):
    r = _client(_app(eyeball_dir, stub), "probe-tok").get("/api/config")
    assert r.json()["terminal"] is False
