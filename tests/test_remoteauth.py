import asyncio
import os
import stat

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
