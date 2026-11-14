import asyncio
import os
import stat

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from eyeball import remoteauth


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def test_token_created_0600_and_reused(eyeball_dir):
    token = remoteauth.load_or_create_token(eyeball_dir)
    assert len(token) >= 32
    path = eyeball_dir / "remote_token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert remoteauth.load_or_create_token(eyeball_dir) == token


def test_deleting_the_file_rotates(eyeball_dir):
    first = remoteauth.load_or_create_token(eyeball_dir)
    (eyeball_dir / "remote_token").unlink()
    assert remoteauth.load_or_create_token(eyeball_dir) != first


def _app(token="sekret"):
    inner = FastAPI()

    @inner.get("/api/thing")
    def thing():
        return {"ok": True}

    @inner.get("/")
    def index():
        return {"home": True}

    inner.add_middleware(remoteauth.RemoteAuthMiddleware, token=token)
    return inner


# TestClient's synthetic client address is "testclient" — non-loopback,
# which is exactly the path these tests need to exercise.

def test_remote_get_without_cookie_redirects_to_login():
    client = TestClient(_app(), follow_redirects=False)
    r = client.get("/api/thing")
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_remote_non_get_without_cookie_is_401():
    client = TestClient(_app(), follow_redirects=False)
    assert client.post("/api/thing").status_code == 401


def test_login_url_token_sets_cookie_and_redirects():
    client = TestClient(_app(), follow_redirects=False)
    r = client.get("/login", params={"token": "sekret"})
    assert r.status_code == 303
    assert r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert "eyeball_remote=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    # The cookie now opens every door.
    assert client.get("/api/thing").status_code == 200


def test_login_page_and_form_post():
    client = TestClient(_app(), follow_redirects=False)
    page = client.get("/login")
    assert page.status_code == 200
    assert "<form" in page.text
    r = client.post("/login", data={"token": "sekret"})
    assert r.status_code == 303
    assert client.get("/").status_code == 200


def test_wrong_token_refused_without_oracle():
    client = TestClient(_app(), follow_redirects=False)
    r = client.get("/login", params={"token": "wrong"})
    assert r.status_code == 403
    assert "sekret" not in r.text
    assert client.post("/login", data={"token": "wrong"}).status_code == 403
    assert client.get("/api/thing").status_code == 303


def test_bad_cookie_is_refused():
    client = TestClient(_app(), follow_redirects=False)
    client.cookies.set("eyeball_remote", "forged")
    assert client.get("/api/thing", follow_redirects=False).status_code == 303


def test_loopback_passes_untouched():
    client = TestClient(_app(), client=("127.0.0.1", 999))
    assert client.get("/api/thing").status_code == 200


async def _never_called_inner(scope, receive, send):
    raise AssertionError("inner app must not be reached for /login")


def test_oversized_login_body_is_refused_without_full_buffering():
    middleware = remoteauth.RemoteAuthMiddleware(_never_called_inner, token="sekret")
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/login",
        "client": ("203.0.113.5", 54321),
        "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
    }
    chunk = b"a" * 1024
    total_chunks = 1024  # 1 MiB total if fully drained — far over the cap.
    consumed = 0

    async def receive():
        nonlocal consumed
        consumed += 1
        return {
            "type": "http.request",
            "body": chunk,
            "more_body": consumed < total_chunks,
        }

    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))

    start = next(m for m in sent if m["type"] == "http.response.start")
    assert start["status"] == 403
    body = b"".join(
        m.get("body", b"") for m in sent if m["type"] == "http.response.body"
    )
    assert body == b"wrong token"
    # Reading stopped shortly after crossing the cap, not after draining
    # the whole (attacker-controlled) stream.
    assert consumed < total_chunks
    assert consumed <= (remoteauth.MAX_LOGIN_BODY // len(chunk)) + 2


def test_middleware_rejects_empty_token():
    with pytest.raises(ValueError):
        remoteauth.RemoteAuthMiddleware(_never_called_inner, token="")
    with pytest.raises(ValueError):
        remoteauth.RemoteAuthMiddleware(_never_called_inner, token=None)


def test_dashboard_app_guards_remote_when_token_given(tmp_path):
    from eyeball import api, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    client = TestClient(api.create_app(d, remote_token="sekret"),
                        follow_redirects=False)
    assert client.get("/api/tasks").status_code == 303
    client.get("/login", params={"token": "sekret"})
    assert client.get("/api/tasks").status_code == 200


def test_sse_events_route_is_guarded_and_streams_when_authenticated(tmp_path):
    """/api/events sits behind the same guard as everything else, and the
    raw-ASGI passthrough (verified live during the final review) really
    does let an authenticated request reach the stream. `should_stop` is
    forced True so `_event_stream` returns on its first tick — see
    tests/test_events.py's note: TestClient fully buffers a response body
    before returning, so an actually-infinite stream would hang this test
    forever rather than fail it."""
    from eyeball import api, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    app = api.create_app(d, remote_token="sekret")
    app.state.should_stop = lambda: True
    client = TestClient(app, follow_redirects=False)
    assert client.get("/api/events").status_code == 303
    client.get("/login", params={"token": "sekret"})
    r = client.get("/api/events")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")


def test_preview_app_guards_remote_when_token_given(tmp_path):
    from eyeball import preview_app, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    client = TestClient(
        preview_app.create_preview_app(d, dashboard_port=7317,
                                       remote_token="sekret"),
        follow_redirects=False)
    assert client.get("/p/1").status_code == 303
    client.get("/login", params={"token": "sekret"})
    # Authenticated: now the ordinary 404 for a missing preview.
    assert client.get("/p/1").status_code == 404


def test_dashboard_refusal_still_carries_the_hardening_header(tmp_path):
    """RemoteAuthMiddleware must be innermost: its own 303/login-page
    refusals are sent directly (never through the inner app), so they
    only pick up _NosniffMiddleware's header if that middleware wraps
    them from the outside."""
    from eyeball import api, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    client = TestClient(api.create_app(d, remote_token="sekret"),
                        follow_redirects=False)
    redirect = client.get("/api/tasks")
    assert redirect.status_code == 303
    assert redirect.headers["x-content-type-options"] == "nosniff"
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert login_page.headers["x-content-type-options"] == "nosniff"


async def _drive(app, scope, body_chunks=(b"",)):
    """Run one ASGI request against a full app, raw — no TestClient/httpx,
    which both refuse to carry non-ASCII or raw high-byte values in a
    cookie header or a URL. Returns (status, headers dict, body bytes).
    """
    chunks = list(body_chunks)

    async def receive():
        if not chunks:
            return {"type": "http.request", "body": b"", "more_body": False}
        chunk = chunks.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    sent = []

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k: v for k, v in start["headers"]}
    body = b"".join(
        m.get("body", b"") for m in sent if m["type"] == "http.response.body"
    )
    return start["status"], headers, body


def _guarded_app(tmp_path):
    from eyeball import api, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return api.create_app(d, remote_token="sekret")


def test_non_ascii_cookie_is_refused_not_500(tmp_path):
    """Live repro: a cookie value with a raw non-ASCII byte used to blow
    `secrets.compare_digest` up with a TypeError (str comparison requires
    ASCII), which Starlette's ServerErrorMiddleware turned into a bare,
    unstamped 500 — including a lockout, since /login itself carries the
    corrupted cookie too. Bytes-only comparison means this is now just an
    ordinary wrong-cookie refusal, hardening header included."""
    app = _guarded_app(tmp_path)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/tasks",
        "query_string": b"",
        "headers": [(b"cookie", b"eyeball_remote=" + bytes([0xE9]) + b"abc")],
        "client": ("203.0.113.5", 4444),
    }
    status, headers, _ = asyncio.run(_drive(app, scope))
    assert status == 303
    assert headers[b"location"] == b"/login"
    assert headers[b"x-content-type-options"] == b"nosniff"


def test_high_byte_login_query_token_is_refused_not_500(tmp_path):
    """Live repro: raw high bytes in `/login`'s query string used to blow
    up a strict-utf-8 decode with UnicodeDecodeError. Parsing the raw
    query bytes (never decoded) means this is now the ordinary
    wrong-token refusal."""
    app = _guarded_app(tmp_path)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/login",
        "query_string": b"token=" + bytes([0xFF, 0xFE]),
        "headers": [],
        "client": ("203.0.113.5", 4444),
    }
    status, headers, body = asyncio.run(_drive(app, scope))
    assert status == 403
    assert body == b"wrong token"
    assert headers[b"x-content-type-options"] == b"nosniff"


def test_high_byte_login_form_token_is_refused_not_500(tmp_path):
    """Live repro: a POST `/login` body of `token=\\xff\\xfe` used to
    decode with `errors="replace"` into a str containing U+FFFD, then blow
    up `compare_digest` with a TypeError just like the cookie case. Bytes
    comparison closes it the same way."""
    app = _guarded_app(tmp_path)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/login",
        "query_string": b"",
        "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        "client": ("203.0.113.5", 4444),
    }
    status, headers, body = asyncio.run(
        _drive(app, scope, body_chunks=[b"token=" + bytes([0xFF, 0xFE])])
    )
    assert status == 403
    assert body == b"wrong token"
    assert headers[b"x-content-type-options"] == b"nosniff"


def test_preview_refusal_still_carries_the_hardening_headers(tmp_path):
    """Same requirement as the dashboard app, for the preview app's three
    hardening headers."""
    from eyeball import preview_app, config, store
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    client = TestClient(
        preview_app.create_preview_app(d, dashboard_port=7317,
                                       remote_token="sekret"),
        follow_redirects=False)
    redirect = client.get("/p/1")
    assert redirect.status_code == 303
    assert redirect.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in redirect.headers
    assert redirect.headers["cache-control"] == "no-store"
    login_page = client.get("/login")
    assert login_page.status_code == 200
    assert login_page.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in login_page.headers
    assert login_page.headers["cache-control"] == "no-store"


def test_login_still_reachable_with_a_valid_cookie_already_set():
    # Regression: the cookie check must not shadow /login. A remote
    # client that already holds a valid cookie (the ordinary case for
    # someone revisiting http://host:port/login?token=... per the
    # README, e.g. from a phone over Tailscale) must still get the
    # login page / query-token handling, not whatever the inner app
    # mounts at /login (a 404 in production, since /login isn't a route
    # the inner app owns).
    client = TestClient(_app(), follow_redirects=False)
    client.cookies.set(remoteauth.COOKIE, "sekret")
    page = client.get("/login")
    assert page.status_code == 200
    assert "<form" in page.text
    r = client.get("/login", params={"token": "sekret"})
    assert r.status_code == 303


def _ws_app(token="sekret"):
    inner = FastAPI()

    @inner.websocket("/api/terminal/ws")
    async def socket(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    inner.add_middleware(remoteauth.RemoteAuthMiddleware, token=token)
    return inner


def test_loopback_websocket_is_untouched():
    # TestClient's default client address is ("testclient", 50000), not
    # loopback (see test_loopback_passes_untouched above) — this must be
    # overridden to actually exercise the loopback-passthrough branch.
    with TestClient(_ws_app(), client=("127.0.0.1", 999)) as client:
        with client.websocket_connect("/api/terminal/ws") as socket:
            assert socket.receive_text() == "open"


def test_remote_websocket_without_the_cookie_is_refused():
    # TestClient's default client address is "testclient", not loopback,
    # when `client` is overridden — the middleware trusts only 127.0.0.1
    # and ::1, so this exercises the remote branch.
    with TestClient(_ws_app(), client=("10.0.0.9", 5555)) as client:
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect("/api/terminal/ws"):
                pass
    assert caught.value.code == 1008


def test_remote_websocket_with_the_cookie_is_allowed():
    with TestClient(_ws_app(), client=("10.0.0.9", 5555)) as client:
        client.cookies.set(remoteauth.COOKIE, "sekret")
        with client.websocket_connect("/api/terminal/ws") as socket:
            assert socket.receive_text() == "open"


# ---- tester role ------------------------------------------------------

def _roles_app():
    inner = FastAPI()
    seen = {}

    @inner.get("/api/tasks")
    def tasks(request: Request):
        seen["role"] = remoteauth.role_of(request.scope)
        return {"ok": True}

    @inner.post("/api/tasks/{task_id}/verdict")
    def verdict(task_id: int):
        return {"ok": True}

    @inner.get("/api/services/{name}/env")
    def env(name: str):
        return {"secret": "x"}

    @inner.get("/api/config")
    def config_route():
        return {"ok": True}

    @inner.get("/")
    def index():
        return {"home": True}

    @inner.websocket("/api/terminal/ws")
    async def socket(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    inner.add_middleware(
        remoteauth.RemoteAuthMiddleware, token="owner-tok", tester_token="tester-tok"
    )
    return inner, seen


def _as(cookie, **kw):
    app, seen = _roles_app()
    client = TestClient(app, follow_redirects=False, **kw)
    client.cookies.set(remoteauth.COOKIE, cookie)
    return client, seen


def test_tester_token_file_is_separate_and_0600(eyeball_dir):
    owner = remoteauth.load_or_create_token(eyeball_dir)
    tester = remoteauth.load_or_create_token(eyeball_dir, remoteauth.TESTER_TOKEN_FILE)
    assert owner != tester
    path = eyeball_dir / "tester_token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert remoteauth.load_or_create_token(eyeball_dir, "tester_token") == tester


def test_middleware_refuses_a_tester_token_equal_to_the_owner_token():
    with pytest.raises(ValueError):
        remoteauth.RemoteAuthMiddleware(FastAPI(), token="same", tester_token="same")


def test_owner_cookie_resolves_owner():
    client, seen = _as("owner-tok")
    assert client.get("/api/tasks").status_code == 200
    assert seen["role"] == "owner"


def test_tester_cookie_resolves_tester():
    client, seen = _as("tester-tok")
    assert client.get("/api/tasks").status_code == 200
    assert seen["role"] == "tester"


def test_loopback_is_owner_even_with_a_tester_cookie():
    client, seen = _as("tester-tok", client=("127.0.0.1", 999))
    assert client.get("/api/tasks").status_code == 200
    assert seen["role"] == "owner"


def test_tester_may_verdict_but_not_read_env():
    client, _ = _as("tester-tok")
    assert client.post("/api/tasks/1/verdict").status_code == 200
    r = client.get("/api/services/web/env")
    assert r.status_code == 403
    assert r.text == "not available with the tester token"


def test_tester_head_on_a_refused_route_is_refused():
    client, _ = _as("tester-tok")
    assert client.head("/api/services/web/env").status_code == 403


def test_tester_trailing_slash_is_refused():
    client, _ = _as("tester-tok")
    assert client.get("/api/config/").status_code == 403


def test_tester_gets_static_pages_but_not_openapi():
    client, _ = _as("tester-tok")
    assert client.get("/").status_code == 200
    for path in ("/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"):
        assert client.get(path).status_code == 403, path


def test_tester_websocket_is_closed_1008():
    client, _ = _as("tester-tok", client=("10.0.0.9", 5555))
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect("/api/terminal/ws"):
            pass
    assert caught.value.code == 1008


def test_owner_websocket_still_opens():
    client, _ = _as("owner-tok", client=("10.0.0.9", 5555))
    with client.websocket_connect("/api/terminal/ws") as socket:
        assert socket.receive_text() == "open"


def test_login_with_the_tester_token_sets_the_tester_cookie():
    app, _ = _roles_app()
    client = TestClient(app, follow_redirects=False)
    r = client.get("/login", params={"token": "tester-tok"})
    assert r.status_code == 303
    assert "eyeball_remote=tester-tok" in r.headers["set-cookie"]


def test_login_form_with_the_tester_token():
    app, _ = _roles_app()
    client = TestClient(app, follow_redirects=False)
    r = client.post("/login", data={"token": "tester-tok"})
    assert r.status_code == 303
    assert "eyeball_remote=tester-tok" in r.headers["set-cookie"]


def test_without_a_tester_token_the_tester_cookie_is_just_wrong():
    client = TestClient(_app(token="owner-tok"), follow_redirects=False)
    client.cookies.set(remoteauth.COOKIE, "tester-tok")
    assert client.get("/api/thing").status_code == 303


@pytest.mark.parametrize("method,path,ok", [
    ("GET", "/", True),
    ("GET", "/assets/index-abc.js", True),
    ("HEAD", "/", True),
    ("GET", "/api/tasks", True),
    ("GET", "/api/tasks/3/preview/2", True),
    ("POST", "/api/tasks/3/verdict", True),
    ("GET", "/api/config", True),
    ("GET", "/api/events", True),
    ("GET", "/api/screener", True),
    ("GET", "/api/docs", True),
    ("GET", "/api/screenings/4/shot/a.png", True),
    ("GET", "/api/services", True),
    ("GET", "/api/services/web/logs", True),
    ("PUT", "/api/config", False),
    ("POST", "/api/tasks/3/archive", False),
    ("POST", "/api/screenings", False),
    ("POST", "/api/services/web/start", False),
    ("POST", "/api/services/web/stop", False),
    ("GET", "/api/services/web/env", False),
    ("GET", "/api/services/web/logs/../env", False),
    ("DELETE", "/api/services/web/env/KEY", False),
    ("GET", "/api/terminal/sessions", False),
    ("POST", "/api/terminal/sessions", False),
    ("GET", "/api/anything-new", False),
    ("POST", "/", False),
    ("GET", "/openapi.json", False),
    (None, "/api/terminal/ws", False),
    ("GET", "/api/services/web/env\n", False),
    ("GET", "/api/config\n", False),
    ("GET", "/api/tasks\n", False),
    ("GET", "/\x00", False),
])
def test_tester_may(method, path, ok):
    assert remoteauth.tester_may(method, path) is ok


def test_tester_trailing_newline_path_is_refused():
    client, _ = _as("tester-tok")
    assert client.get("/api/services/web/env%0A").status_code == 403


def test_tester_double_slash_path_is_not_served():
    client, _ = _as("tester-tok")
    assert client.get("//api/services/web/env").status_code != 200


# ---- probe role --------------------------------------------------------

def _three_roles(**kw):
    seen = {}
    inner = FastAPI()

    @inner.get("/api/tasks")
    def tasks(request: Request):
        seen["role"] = remoteauth.role_of(request.scope)
        return {"ok": True}

    @inner.get("/api/services/{name}/env")
    def env(name: str):
        return {"secret": "x"}

    inner.add_middleware(
        remoteauth.RemoteAuthMiddleware, token="owner-tok",
        tester_token="tester-tok", probe_token="probe-tok",
    )
    return TestClient(inner, follow_redirects=False, **kw), seen


def test_probe_cookie_resolves_probe_and_is_restricted():
    client, seen = _three_roles()
    client.cookies.set(remoteauth.COOKIE, "probe-tok")
    assert client.get("/api/tasks").status_code == 200
    assert seen["role"] == "probe"
    r = client.get("/api/services/x/env")
    assert r.status_code == 403
    assert r.text == "not available with the tester token"


def test_owner_and_tester_still_resolve_with_a_probe_token():
    client, seen = _three_roles()
    client.cookies.set(remoteauth.COOKIE, "owner-tok")
    client.get("/api/tasks")
    assert seen["role"] == "owner"
    client.cookies.set(remoteauth.COOKIE, "tester-tok")
    client.get("/api/tasks")
    assert seen["role"] == "tester"


def test_loopback_is_owner_even_with_a_probe_cookie():
    client, seen = _three_roles(client=("127.0.0.1", 999))
    client.cookies.set(remoteauth.COOKIE, "probe-tok")
    assert client.get("/api/services/x/env").status_code == 200
    client.get("/api/tasks")
    assert seen["role"] == "owner"


def test_login_with_the_probe_token_sets_the_probe_cookie():
    client, _ = _three_roles()
    r = client.get("/login", params={"token": "probe-tok"})
    assert r.status_code == 303
    assert "eyeball_remote=probe-tok" in r.headers["set-cookie"]
    r = client.post("/login", data={"token": "probe-tok"})
    assert "eyeball_remote=probe-tok" in r.headers["set-cookie"]


def test_probe_token_file_is_separate_and_0600(eyeball_dir):
    owner = remoteauth.load_or_create_token(eyeball_dir)
    probe = remoteauth.load_or_create_token(eyeball_dir, remoteauth.PROBE_TOKEN_FILE)
    assert owner != probe
    assert ((eyeball_dir / "probe_token").stat().st_mode & 0o777) == 0o600


@pytest.mark.parametrize("probe", ["owner-tok", "tester-tok", ""])
def test_middleware_refuses_a_bad_probe_token(probe):
    with pytest.raises(ValueError, match="probe token"):
        remoteauth.RemoteAuthMiddleware(
            FastAPI(), token="owner-tok", tester_token="tester-tok", probe_token=probe
        )


def test_middleware_refuses_a_probe_token_equal_to_the_owner_without_a_tester():
    with pytest.raises(ValueError):
        remoteauth.RemoteAuthMiddleware(FastAPI(), "a", probe_token="a")


def test_a_non_ascii_probe_cookie_is_just_wrong():
    client, _ = _three_roles()
    r = client.get("/api/tasks", headers={"cookie": b"eyeball_remote=\xc3\xa9"})
    assert r.status_code == 303


def _accepting_ws_three_roles():
    inner = FastAPI()

    @inner.websocket("/api/terminal/ws")
    async def socket(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    inner.add_middleware(
        remoteauth.RemoteAuthMiddleware, token="owner-tok",
        tester_token="tester-tok", probe_token="probe-tok",
    )
    return TestClient(inner, follow_redirects=False)


def test_middleware_itself_closes_restricted_websockets():
    # The inner route accepts everyone, so a 1008 can only be the middleware.
    client = _accepting_ws_three_roles()
    client.cookies.set(remoteauth.COOKIE, "owner-tok")
    with client.websocket_connect("/api/terminal/ws") as socket:
        assert socket.receive_text() == "open"
    for cookie in ("tester-tok", "probe-tok"):
        client = _accepting_ws_three_roles()
        client.cookies.set(remoteauth.COOKIE, cookie)
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect("/api/terminal/ws"):
                pass
        assert caught.value.code == 1008


@pytest.mark.parametrize("role,ok", [
    ("owner", True), ("probe", True), ("tester", False), ("bogus", False), ("", False),
])
def test_may_see_probes_is_deny_by_default(role, ok):
    assert remoteauth.may_see_probes(role) is ok


@pytest.mark.parametrize("role,allowed", [
    (remoteauth.OWNER, True), (remoteauth.TESTER, False), (remoteauth.PROBE, False),
    ("bogus", False), ("", False),
])
def test_only_the_owner_may_use_voice_today(role, allowed):
    assert remoteauth.may_use_voice(role) is allowed


@pytest.mark.parametrize("role,allowed", [
    (remoteauth.OWNER, True), (remoteauth.TESTER, False), (remoteauth.PROBE, False), ("bogus", False), ("", False),
])
def test_only_the_owner_may_hear_replies(role, allowed):
    assert remoteauth.may_hear_replies(role) is allowed


def test_is_remote_means_let_in_from_off_the_machine():
    role = remoteauth.ROLE_KEY
    assert not remoteauth.is_remote({"client": ("10.0.0.2", 1)})  # no layer installed
    assert remoteauth.is_remote({role: remoteauth.OWNER, "client": ("10.0.0.2", 1)})
    # the layer stamps loopback clients as the owner too; they stay loopback
    assert not remoteauth.is_remote({role: remoteauth.OWNER, "client": ("127.0.0.1", 1)})
    assert not remoteauth.is_remote({role: remoteauth.OWNER, "client": ("::1", 1)})
