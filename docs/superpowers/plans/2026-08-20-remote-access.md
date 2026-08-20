# Remote Access Token Auth Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Non-loopback binds require a token login; loopback behavior is byte-identical to today.

**Architecture:** One new module owns the token file and a raw-ASGI middleware (the `_NosniffMiddleware` pattern — never `BaseHTTPMiddleware`, which strangles SSE). Both apps install it only when `remote_token` is not None; `cmd_serve` supplies the token exactly when the bind is non-loopback and prints the login URL once.

**Tech Stack:** Python stdlib (`secrets`, raw ASGI). No frontend changes.

**Spec:** `docs/superpowers/specs/2026-08-20-remote-access-design.md`

## Global Constraints

- Loopback requests (`scope["client"][0]` in `127.0.0.1`/`::1`) NEVER see auth. Apps constructed without a token carry no middleware — the entire existing suite passing unchanged is the regression proof.
- Everything on both apps is guarded for remote clients except `/login`; token comparison is `secrets.compare_digest`; cookie `eyeball_remote` is `HttpOnly; SameSite=Lax; Path=/`.
- Token file `.eyeball/remote_token`: created `0600` via `os.open(..., 0o600)` (never `write_text`-then-chmod — no wide-mode window), reused, rotated by deletion.
- No refusal message may leak the token or a filesystem path.
- Backend `uv run pytest`. Commit per task.

---

### Task 1: `remoteauth.py` — token + middleware

**Files:**
- Create: `src/eyeball/remoteauth.py`
- Test: `tests/test_remoteauth.py`

**Interfaces:**
- Produces: `remoteauth.load_or_create_token(eyeball_dir: Path) -> str`; `remoteauth.RemoteAuthMiddleware(app, token: str)` (raw ASGI); constants `COOKIE = "eyeball_remote"`, `LOGIN_PATH = "/login"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_remoteauth.py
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
```

(If the installed TestClient rejects the `client=` kwarg, drive the ASGI app directly for the loopback test: build `scope` with `"client": ("127.0.0.1", 999)` and call the middleware with a recording `send` — the assertion is that the inner app answered. Note which route you took in the report.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_remoteauth.py -v`
Expected: FAIL — no module.

- [ ] **Step 3: Implement `src/eyeball/remoteauth.py`**

```python
"""Token auth for non-loopback binds. Loopback is trusted, as ever.

The guard header stays what it always was — CSRF protection — and this
layer is authentication on top, active only when serve binds beyond
loopback and constructs the apps with a token. Raw ASGI, not
BaseHTTPMiddleware: /api/events is an infinite stream and the nosniff
middleware already documents that lesson.

The token file lives in the repo, readable by any local agent — which
grants it nothing new; a local agent can already curl loopback with the
header. The token's threat model is the network, not the machine.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from urllib.parse import parse_qs

COOKIE = "eyeball_remote"
LOGIN_PATH = "/login"

_LOGIN_PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><title>Eyeball login</title>
<style>body{font:16px system-ui;display:grid;place-items:center;
min-height:100vh;margin:0}form{display:flex;gap:8px}
input{font:inherit;padding:6px 10px}</style></head>
<body><form method="post" action="/login">
<input type="password" name="token" placeholder="remote token" autofocus>
<button>open</button></form></body></html>
"""


def load_or_create_token(eyeball_dir: Path) -> str:
    path = Path(eyeball_dir) / "remote_token"
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    # 0600 from the first byte — mkstemp-style discipline, same reasoning
    # as the env writer: never a window where the secret is wider than it
    # ends up.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return token


def _cookie_value(scope) -> str:
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            for part in value.decode("latin-1").split(";"):
                key, _, val = part.strip().partition("=")
                if key == COOKIE:
                    return val
    return ""


async def _respond(send, status, headers, body=b""):
    await send({"type": "http.response.start", "status": status,
                "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _set_cookie_headers(token: str) -> list:
    cookie = (f"{COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/"
              .encode("latin-1"))
    return [(b"location", b"/"), (b"set-cookie", cookie)]


class RemoteAuthMiddleware:
    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if client and client[0] in ("127.0.0.1", "::1"):
            await self.app(scope, receive, send)
            return
        if scope.get("path") == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        if secrets.compare_digest(_cookie_value(scope), self.token):
            await self.app(scope, receive, send)
            return
        if scope.get("method") == "GET":
            await _respond(send, 303, [(b"location", LOGIN_PATH.encode())])
        else:
            await _respond(send, 401,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"remote access requires login")

    async def _login(self, scope, receive, send):
        supplied = ""
        if scope.get("method") == "GET":
            query = parse_qs((scope.get("query_string") or b"").decode())
            values = query.get("token")
            if not values:
                await _respond(send, 200,
                               [(b"content-type", b"text/html; charset=utf-8")],
                               _LOGIN_PAGE)
                return
            supplied = values[0]
        elif scope.get("method") == "POST":
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if not message.get("more_body"):
                    break
            form = parse_qs(body.decode("utf-8", "replace"))
            supplied = (form.get("token") or [""])[0]
        if supplied and secrets.compare_digest(supplied, self.token):
            await _respond(send, 303, _set_cookie_headers(self.token))
        else:
            await _respond(send, 403,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"wrong token")
```

Note: `inner.add_middleware(remoteauth.RemoteAuthMiddleware, token=token)` is how FastAPI installs an ASGI-class middleware — keep the constructor signature `(app, token)` compatible with that call form.

- [ ] **Step 4: Run the tests, then the full suite**

Run: `uv run pytest tests/test_remoteauth.py -v && uv run pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/remoteauth.py tests/test_remoteauth.py
git commit -m "feat: token auth middleware for non-loopback clients"
```

### Task 2: Wiring — both apps and serve

**Files:**
- Modify: `src/eyeball/api.py` (create_app signature), `src/eyeball/preview_app.py` (create_preview_app signature), `src/eyeball/cli.py` (cmd_serve)
- Test: `tests/test_remoteauth.py` (additions), `tests/test_cli.py` (additions)

**Interfaces:**
- Consumes: Task 1's `load_or_create_token`, `RemoteAuthMiddleware`.
- Produces: `create_app(..., remote_token: str | None = None)` and `create_preview_app(..., remote_token: str | None = None)` — None installs nothing; a token installs the middleware **outermost** (added last, so it runs before nosniff/CSP layers). `cmd_serve`: `_is_loopback(host)` helper (`host in ("127.0.0.1", "localhost", "::1")`); non-loopback binds load/create the token, pass it to both apps, and print `remote login: http://<host>:<port>/login?token=<token>` once.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_remoteauth.py`:

```python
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
```

Append to `tests/test_cli.py` (parser/pure-function style, no serving):

```python
def test_is_loopback_host():
    assert cli._is_loopback("127.0.0.1")
    assert cli._is_loopback("localhost")
    assert cli._is_loopback("::1")
    assert not cli._is_loopback("0.0.0.0")
    assert not cli._is_loopback("100.64.0.7")
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_remoteauth.py tests/test_cli.py -v`
Expected: new tests FAIL (unexpected kwarg / missing `_is_loopback`).

- [ ] **Step 3: Implement**

`api.py` — `create_app(eyeball_dir, supervisor=None, live_ports=None, screener=None, home=None, remote_token: str | None = None)`; at the END of app construction (after `_mount_static`... middleware must be added before app starts — FastAPI's add_middleware works until first request; add it right after the nosniff middleware line):

```python
    if remote_token is not None:
        # Outermost lock: added after every other middleware so remote
        # requests meet it first. None means the layer does not exist —
        # loopback-only deployments are byte-identical to before.
        app.add_middleware(remoteauth.RemoteAuthMiddleware, token=remote_token)
```

(FastAPI applies `add_middleware` in reverse order — last added runs first — which is exactly the outermost-lock requirement. Import `remoteauth` at the top.) Same block in `create_preview_app` with its new kwarg.

`cli.py`:

```python
def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1")
```

In `cmd_serve`, before `create_app`:

```python
    remote_token = None
    if not _is_loopback(args.host):
        from . import remoteauth
        remote_token = remoteauth.load_or_create_token(eyeball_dir)
```

pass `remote_token=remote_token` to both `create_app` and `create_preview_app`, and after the two URL prints:

```python
    if remote_token is not None:
        print(
            f"remote login:        "
            f"http://{args.host}:{port}/login?token={remote_token}"
        )
```

- [ ] **Step 4: Run the new tests, then the full suite**

Run: `uv run pytest tests/test_remoteauth.py tests/test_cli.py -q && uv run pytest -q`
Expected: PASS — the untouched existing suites are the loopback-regression proof.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py src/eyeball/preview_app.py src/eyeball/cli.py tests/test_remoteauth.py tests/test_cli.py
git commit -m "feat(serve): non-loopback binds require the remote token"
```

### Task 3: README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Write the section**

`## Remote access` after the screener section: the supported posture (Tailscale/WireGuard carries encryption; eyeball's token is the lock); how it works (non-loopback bind generates `.eyeball/remote_token` at 0600, prints the login URL, one login cookie covers both ports); rotation (delete the file); and the honesty notes from the spec verbatim-in-substance: the token file is local-agent-readable (grants nothing new), eyeball still speaks plain HTTP (the token is a lock, not a cloak — don't bind to hostile networks without a tunnel), the guard header keeps its CSRF role. Verify each claim against the shipped code first; match the README's voice.

- [ ] **Step 2: Verify and run**

Run: `uv run pytest -q`
Expected: green; docs claims all hold.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: remote access — the token, the lock, and what it is not"
```

---

## Self-review notes (already applied)

- Spec coverage: token file semantics (T1), middleware behavior incl. SSE-safe raw ASGI + no-oracle refusals (T1), both-apps wiring + None-means-absent + outermost ordering (T2), serve trigger + printed URL (T2), honesty notes (T3). Not-in-v1 items have no tasks.
- Type consistency: `RemoteAuthMiddleware(app, token)` matches `add_middleware(..., token=...)`; kwarg name `remote_token` on both factories; `_is_loopback` in cli only.
- The middleware never touches `scope["path"]`-based routing beyond `/login`, so the preview app's "no API routes" test is unaffected (login is middleware-served, not a route).
