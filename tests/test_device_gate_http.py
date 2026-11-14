"""The device gate as the middleware applies it: remote requests with a valid
token must also carry an approved device key, and forgetting a device cuts
the streams it already has open."""

import asyncio
import json
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from eyeball import api, config, preview_app, remoteauth, store
from eyeball.devices import DeviceGate

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
OWNER_TOK = "owner-tok"
TESTER_TOK = "tester-tok"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def gate(eyeball_dir):
    return DeviceGate(config.db_path(eyeball_dir))


@pytest.fixture
def app(eyeball_dir, gate):
    return api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK, devices=gate
    )


def _cookies(token=OWNER_TOK, device=None):
    parts = [f"{remoteauth.COOKIE}={token}"]
    if device:
        parts.append(f"{remoteauth.DEVICE_COOKIE}={device}")
    return {"cookie": "; ".join(parts)}


def _client(app, **kwargs):
    return TestClient(app, headers=DASHBOARD, follow_redirects=False, **kwargs)


def _allowed_secret(client, gate, token=OWNER_TOK):
    first = client.get("/api/tasks", headers=_cookies(token))
    secret = first.headers["x-eyeball-device"]
    gate.allow(gate.list()[0]["id"], "Test phone")
    return secret


def test_first_request_waits_and_gets_secret(app, gate, eyeball_dir):
    with _client(app) as client:
        r = client.get("/api/tasks", headers=_cookies())
    assert r.status_code == 403
    assert r.headers["content-type"] == "application/json"
    assert r.json() == {"detail": "device_pending"}
    secret = r.headers["x-eyeball-device"]
    assert secret
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"eyeball_device_{config.server_id(eyeball_dir)}={secret};")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert "Path=/" in cookie and "Max-Age=31536000" in cookie
    assert "Secure" not in cookie
    assert [d["state"] for d in gate.list()] == ["pending"]


def test_browser_page_shows_waiting(app, gate):
    with _client(app) as client:
        r = client.get("/", headers={**_cookies(), "x-eyeball-device-name": "<b>Lab</b>"})
    assert r.status_code == 200
    assert "Waiting for the owner to let this device in." in r.text
    assert '<meta http-equiv="refresh" content="5">' in r.text
    # The name is the client's to choose, so it is escaped, never markup.
    assert "&lt;b&gt;Lab&lt;/b&gt;" in r.text
    assert "<b>Lab</b>" not in r.text


def test_allowed_device_gets_in(app, gate):
    with _client(app) as client:
        secret = _allowed_secret(client, gate)
        r = client.get("/api/tasks", headers=_cookies(device=secret))
    assert r.status_code == 200
    assert "x-eyeball-device" not in r.headers


def test_pending_device_still_waits(app, gate):
    with _client(app) as client:
        secret = client.get("/api/tasks", headers=_cookies()).headers["x-eyeball-device"]
        r = client.get("/api/tasks", headers=_cookies(device=secret))
    assert r.status_code == 403
    assert r.json() == {"detail": "device_pending"}
    assert "x-eyeball-device" not in r.headers
    assert len(gate.list()) == 1


def test_denied_device_refused(app, gate):
    with _client(app) as client:
        secret = client.get("/api/tasks", headers=_cookies()).headers["x-eyeball-device"]
        gate.deny(gate.list()[0]["id"])
        r = client.get("/api/tasks", headers=_cookies(device=secret))
        page = client.get("/", headers=_cookies(device=secret))
    assert r.status_code == 403
    assert r.json() == {"detail": "device_denied"}
    assert page.status_code == 403
    assert page.text == "This device is not allowed."


def test_loopback_never_minted(app, gate):
    with _client(app, client=("127.0.0.1", 1)) as client:
        r = client.get("/api/tasks")
    assert r.status_code == 200
    assert gate.list() == []


def test_no_token_never_minted(app, gate):
    with _client(app) as client:
        assert client.get("/api/tasks").status_code == 303
        assert client.post("/api/tasks/1/verdict", json={}).status_code == 401
    assert gate.list() == []


def test_pair_header_allows_owner_phone(app, gate):
    code = gate.mint_pairing()
    with _client(app) as client:
        r = client.get("/api/tasks", headers={
            **_cookies(), "x-eyeball-pair": code, "x-eyeball-device-name": "Anto phone",
        })
    assert r.status_code == 200
    assert r.headers["x-eyeball-device"]
    [device] = gate.list()
    assert device["state"] == "allowed"
    assert device["name"] == "Anto phone"


def test_tester_device_is_gated_too(app, gate):
    with _client(app) as client:
        r = client.get("/api/tasks", headers=_cookies(TESTER_TOK))
    assert r.status_code == 403
    assert r.json() == {"detail": "device_pending"}
    assert [d["kind"] for d in gate.list()] == ["tester"]


def test_preview_app_never_mints(eyeball_dir, gate):
    built = preview_app.create_preview_app(
        eyeball_dir, dashboard_port=1, remote_token=OWNER_TOK, devices=gate
    )
    with _client(built) as client:
        r = client.get("/", headers=_cookies())
    assert r.status_code == 403
    assert "x-eyeball-device" not in r.headers
    assert gate.list() == []


def test_preview_app_lets_an_allowed_device_in(app, eyeball_dir, gate):
    with _client(app) as client:
        secret = _allowed_secret(client, gate)
    built = preview_app.create_preview_app(
        eyeball_dir, dashboard_port=1, remote_token=OWNER_TOK, devices=gate
    )
    with _client(built) as client:
        r = client.get("/nothing-here", headers=_cookies(device=secret))
    # Past the gate: whatever the app itself answers, not a gate refusal.
    assert r.status_code == 404


def test_secure_flag_on_https(app):
    with _client(app, base_url="https://testserver") as client:
        r = client.get("/api/tasks", headers=_cookies())
    assert "; Secure" in r.headers["set-cookie"]


def test_device_of_reads_the_scope(app, gate):
    assert remoteauth.device_of({}) is None
    assert remoteauth.device_of({remoteauth.DEVICE_KEY: {"id": "x"}}) == {"id": "x"}


# -- kicks -----------------------------------------------------------------


def _remote_scope(path, secret, kind="http"):
    headers = [
        (b"host", b"testserver"),
        (b"cookie", f"{remoteauth.COOKIE}={OWNER_TOK}; "
                    f"{remoteauth.DEVICE_COOKIE}={secret}".encode()),
        (api.DASHBOARD_HEADER.lower().encode(), b"1"),
    ]
    scope = {
        "type": kind, "path": path, "raw_path": path.encode(), "root_path": "",
        "query_string": b"", "headers": headers, "client": ("10.0.0.9", 5000),
        "server": ("testserver", 80), "scheme": "http" if kind == "http" else "ws",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
    }
    if kind == "http":
        scope["method"] = "GET"
        scope["http_version"] = "1.1"
    return scope


def test_forget_ends_open_sse(app, gate):
    with _client(app) as client:
        secret = _allowed_secret(client, gate)
    device_id = gate.list()[0]["id"]

    async def scenario():
        sent = []
        first_body = asyncio.Event()
        never = asyncio.Event()  # the client never hangs up on its own

        async def receive():
            await never.wait()

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body"):
                first_body.set()

        task = asyncio.ensure_future(app(_remote_scope("/api/events", secret), receive, send))
        await asyncio.wait_for(first_body.wait(), 5)
        # From another thread, as the dashboard's forget route will run in
        # a worker thread: the closer has to hop onto the loop by itself.
        threading.Thread(target=gate.forget, args=(device_id,)).start()
        await asyncio.wait_for(task, 2)
        return sent

    sent = asyncio.run(scenario())
    assert sent[0]["status"] == 200


def test_forget_closes_websocket(eyeball_dir, gate):
    """The kick on a real route: the terminal socket, opened by an allowed
    remote owner device, is closed with 4001 when that device is forgotten."""
    built = api.create_app(
        eyeball_dir, terminal=True, bind_host="0.0.0.0",
        remote_token=OWNER_TOK, devices=gate,
    )
    built.state.terminals.argv = ["/bin/sh"]
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as client:
        secret = _allowed_secret(client, gate)
        headers = _cookies(device=secret)
        # A remote device needs a terminal unlock before it can attach.
        built.state.terminal_lock.password.set("correct horse")
        token = client.post(
            "/api/terminal/unlock", json={"password": "correct horse"}, headers=headers
        ).json()["token"]
        headers = {**headers, api.UNLOCK_HEADER: token}
        session_id = client.post("/api/terminal/sessions", headers=headers).json()["id"]
        ticket = client.post(
            f"/api/terminal/sessions/{session_id}/ticket", headers=headers
        ).json()["ticket"]
        with client.websocket_connect(
            f"/api/terminal/ws?ticket={ticket}",
            headers={**headers, "host": "127.0.0.1:7317"},
        ) as socket:
            gate.forget(gate.list()[0]["id"])
            with pytest.raises(WebSocketDisconnect) as closed:
                for _ in range(500):
                    socket.receive_bytes()
        assert closed.value.code == 4001


def _ws_app(gate):
    inner = FastAPI()

    @inner.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        try:
            while True:
                await socket.receive_text()
        except WebSocketDisconnect as exc:
            inner.state.disconnect_code = exc.code

    return inner, remoteauth.RemoteAuthMiddleware(inner, token=OWNER_TOK, devices=gate)


def test_forget_closes_a_websocket_that_only_reads(gate):
    inner, wrapped = _ws_app(gate)
    first = gate.check("owner", b"", "", "10.0.0.9")
    gate.allow(first.device["id"], "Phone")
    with TestClient(wrapped) as client:
        with client.websocket_connect("/ws", headers=_cookies(device=first.new_secret)) as socket:
            gate.forget(first.device["id"])
            with pytest.raises(WebSocketDisconnect) as closed:
                socket.receive_text()
    assert closed.value.code == 4001
    # The app saw the disconnect too, so it stopped instead of hanging on.
    assert inner.state.disconnect_code == 4001


def test_pending_device_websocket_refused(gate):
    _, wrapped = _ws_app(gate)
    first = gate.check("owner", b"", "", "10.0.0.9")
    with TestClient(wrapped) as client:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect("/ws", headers=_cookies(device=first.new_secret)):
                pass
    assert closed.value.code == 1008


def test_unknown_device_websocket_refused_without_a_row(gate):
    # A handshake has no response a cookie could ride on, so minting a row
    # for it would only leave an entry nobody can ever claim.
    _, wrapped = _ws_app(gate)
    with TestClient(wrapped) as client:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect("/ws", headers=_cookies()):
                pass
    assert closed.value.code == 1008
    assert gate.list() == []


def test_untracked_after_the_call(app, gate):
    with _client(app) as client:
        secret = _allowed_secret(client, gate)
        assert client.get("/api/tasks", headers=_cookies(device=secret)).status_code == 200
    assert gate._streams == {}


def test_no_gate_is_todays_behaviour(eyeball_dir):
    built = api.create_app(eyeball_dir, remote_token=OWNER_TOK)
    with _client(built) as client:
        r = client.get("/api/tasks", headers=_cookies())
    assert r.status_code == 200
    assert "x-eyeball-device" not in r.headers
    assert "set-cookie" not in r.headers
    assert json.loads(r.text) is not None
