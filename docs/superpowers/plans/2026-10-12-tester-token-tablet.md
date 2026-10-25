# Tester Token, Container Logs, Tablet Layout — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a restricted tester token to eyeball, serve Docker container logs for services eyeball did not start, and give eyeball mobile a tablet split view.

**Architecture:**
- **Tester token.** `RemoteAuthMiddleware` resolves a role (owner or tester) from the cookie and stores it in `scope["eyeball_role"]`. It enforces a deny-by-default allowlist for testers before any route runs. Three handlers read the role:
  - `/api/config`;
  - `/api/services`;
  - the verdict route.
- **Container logs.** A new module, `containerlog.py`, wraps `docker logs`, and the logs route dispatches to it when a service declares `container`.
- **Tablet layout.** Mobile extracts the check body into a `CheckPane` component that renders in a split queue screen when the window is at least 768pt wide.

**Tech Stack:**
- Python 3.13, FastAPI/Starlette raw ASGI middleware, SQLite, pytest (run with `uv run pytest`).
- Web: React and vitest (`cd web && npm test`).
- Mobile: Expo SDK 57, expo-router, jest-expo (`cd mobile && npm test`).

**Spec:** `docs/superpowers/specs/2026-10-12-tester-token-tablet-design.md`

## Global Constraints

**Tester token**
- Tester token file: `.eyeball/tester_token`, mode 0600 from the first byte. Rotate it by deleting the file and restarting.
- The tester token is opt-in with `eyeball serve --tester`. It is refused with a loopback `--host`, with exit 1 and a message on stderr.
- Without `--tester`, `tester_token` is never read, even if the file exists.
- The cookie name is still `eyeball_remote` and it holds the raw token. `/login` accepts either token.
- Every token comparison is `secrets.compare_digest` on bytes, never on str.
- Role scope key: `scope["eyeball_role"]`, with value `"owner"` or `"tester"`. A missing key means owner. Loopback clients are owner.
- A tester refusal is HTTP **403** with body `not available with the tester token` (`text/plain; charset=utf-8`). A refused websocket gets close **1008**.
- The tester allowlist is exactly the spec's list: GET and HEAD on non-`/api`, non-`/docs`, non-`/redoc`, non-`/openapi.json` paths, plus 10 API routes.

**Store**
- The verdict actor constants are `store.HUMAN = "human"` and `store.TESTER = "tester"`.
- `tasks.verdict_by` is TEXT. Schema `user_version` goes to **5**, because 4 is burned by a retracted schema.

**Container logs**
- The `container` field must match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$`.
- `docker logs` gets a 5s timeout. Line count is clamped to 1..2000.

**Mobile**
- The split breakpoint is window width **768**. A phone is a device whose screen short side is under **600**; phones are locked to portrait.

**Commits**
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A tester cookie on the terminal websocket.** It must close with 1008, not open a shell, even though the terminal ticket would otherwise be checked later. Covered by the route-walk test in Task 3 and the websocket test in Task 1.
2. **A tester reaching an owner route via `HEAD`, a trailing slash or an encoded path.** Examples: `HEAD /api/services/web/env` and `/api/config/`. Matching uses the ASGI `path` (already decoded) with `fullmatch`, and HEAD is treated as GET for allowlist purposes only. Tests are in Task 1.
3. **A database stamped `user_version` 4 by the retracted schema.** It must still gain `verdict_by`. Test in Task 2.
4. **A `container` value starting with `-`.** For example `"--since=0"` must be rejected at load, so it never reaches docker's argv as an option. Test in Task 5.
5. **The tablet pane after the last task is passed.** It must show "All caught up." It must never briefly re-show the task just verdicted while the refresh is in flight. Covered by the `nextAfter` tests and the `'none'` sentinel in Task 9.

---

## File structure

**Core (Python)**
- `src/eyeball/remoteauth.py`: token files, role resolution, tester allowlist, `role_of`.
- `src/eyeball/store.py`: the `TESTER` actor, `verdict_by`, migration to v5.
- `src/eyeball/api.py`: wiring of `tester_token`, plus the role-shaped config, services and verdict routes.
- `src/eyeball/preview_app.py`: passes `tester_token` through.
- `src/eyeball/cli.py`: the `--tester` flag, `_tester_token_for` and the login line.
- `src/eyeball/services.py`: the `container` field.
- `src/eyeball/containerlog.py` (new): `docker logs` tail.
- `src/eyeball/supervisor.py`: `has_log(name)`.

**Web**
- `web/src/types.ts`, `web/src/lib/services.ts`, `web/src/App.tsx`.
- `web/src/components/ServicesStrip.tsx`, `web/src/components/VerdictPanel.tsx`.

**Mobile**
- `mobile/src/api.ts`, `mobile/src/QueueContext.tsx`, `mobile/app/queue.tsx`.
- `mobile/src/layout.ts` (new), `mobile/src/review.ts`.
- `mobile/src/CheckPane.tsx` (new), `mobile/app/check/[id].tsx`, `mobile/app/_layout.tsx`, `mobile/app.json`.

**Docs**
- `README.md`, `mobile/AGENTS.md`.

---

### Task 1: Roles and the tester allowlist in `RemoteAuthMiddleware`

**Files:**
- Modify: `src/eyeball/remoteauth.py`
- Test: `tests/test_remoteauth.py` (append)

**Interfaces:**
- Produces:
  - `load_or_create_token(eyeball_dir, filename="remote_token") -> str`
  - `TESTER_TOKEN_FILE = "tester_token"`, `OWNER = "owner"`, `TESTER = "tester"`, `ROLE_KEY = "eyeball_role"`
  - `role_of(scope) -> str`
  - `tester_may(method: str | None, path: str) -> bool`
  - `RemoteAuthMiddleware(app, token, tester_token=None)`

- [ ] **Step 1: Write the failing tests** (append to `tests/test_remoteauth.py`)

```python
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
])
def test_tester_may(method, path, ok):
    assert remoteauth.tester_may(method, path) is ok
```

Add `Request` to the existing `fastapi` import at the top of the file: `from fastapi import FastAPI, Request`.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_remoteauth.py -q`
Expected: FAIL. The new tests error with `TypeError: load_or_create_token() takes 1 positional argument` and `AttributeError: module 'eyeball.remoteauth' has no attribute 'role_of'`.

- [ ] **Step 3: Implement** in `src/eyeball/remoteauth.py`

Add `import re` to the imports. Then:

```python
COOKIE = "eyeball_remote"
LOGIN_PATH = "/login"
MAX_LOGIN_BODY = 4096
TESTER_TOKEN_FILE = "tester_token"

OWNER = "owner"
TESTER = "tester"
# A dedicated scope key, not scope["state"]: that dict is seeded from
# lifespan state and is not this layer's to write into.
ROLE_KEY = "eyeball_role"
TESTER_REFUSAL = b"not available with the tester token"
```

Change `load_or_create_token`'s signature and first line (the body is otherwise unchanged):

```python
def load_or_create_token(eyeball_dir: Path, filename: str = "remote_token") -> str:
    path = Path(eyeball_dir) / filename
```

Add after `_set_cookie_headers`:

```python
def role_of(scope) -> str:
    """Who this request is. Absent means no lock is installed (a loopback
    bind) or the client is loopback — both of which are the owner."""
    return scope.get(ROLE_KEY, OWNER)


# Everything a tester may reach under /api, as (method, fullmatch). Deny by
# default: a route added later is closed to testers until it is listed
# here, and tests/test_tester_access.py fails until it is classified.
_TESTER_API = tuple((method, re.compile(pattern)) for method, pattern in (
    ("GET", r"/api/tasks"),
    ("GET", r"/api/tasks/\d+/preview/\d+"),
    ("POST", r"/api/tasks/\d+/verdict"),
    ("GET", r"/api/config"),
    ("GET", r"/api/events"),
    ("GET", r"/api/screener"),
    ("GET", r"/api/docs"),
    ("GET", r"/api/screenings/\d+/shot/[^/]+"),
    ("GET", r"/api/services"),
    ("GET", r"/api/services/[^/]+/logs"),
))
# Outside /api a tester may GET pages and assets — except FastAPI's own
# schema and docs, which list every owner route by name.
_NEVER_FOR_TESTER = re.compile(r"/api(/.*)?|/docs(/.*)?|/redoc(/.*)?|/openapi\.json")


def tester_may(method: str | None, path: str) -> bool:
    """Whether the tester token opens this request. A websocket has no
    method, so it never matches: the terminal is the one websocket there
    is, and a tester never gets it."""
    if method == "HEAD":
        method = "GET"
    for allowed, pattern in _TESTER_API:
        if method == allowed and pattern.fullmatch(path):
            return True
    return method == "GET" and not _NEVER_FOR_TESTER.fullmatch(path)
```

Replace `__init__`:

```python
class RemoteAuthMiddleware:
    def __init__(self, app, token: str, tester_token: str | None = None):
        if not token:
            raise ValueError("RemoteAuthMiddleware requires a non-empty token")
        if tester_token is not None and (not tester_token or tester_token == token):
            # Equal tokens would make every owner a tester or the reverse,
            # depending on which comparison ran first.
            raise ValueError("the tester token must be non-empty and differ from the owner token")
        self.app = app
        self.token = token
        self.tester_token = tester_token
        # Precomputed once: every comparison against supplied credentials
        # (cookie, login query, login form) happens in bytes, never str —
        # `secrets.compare_digest` raises TypeError on a str argument that
        # is not pure ASCII, and a remote client controls all three of
        # those inputs.
        self._token_bytes = token.encode()
        self._tester_bytes = tester_token.encode() if tester_token else None

    def _role_for(self, supplied: bytes) -> str | None:
        """The role these credential bytes carry, or None. The owner wins."""
        if not supplied:
            return None
        if secrets.compare_digest(supplied, self._token_bytes):
            return OWNER
        if self._tester_bytes is not None and secrets.compare_digest(
            supplied, self._tester_bytes
        ):
            return TESTER
        return None
```

In `__call__`, change the loopback branch to stamp the role:

```python
        client = scope.get("client")
        if client and client[0] in ("127.0.0.1", "::1"):
            scope[ROLE_KEY] = OWNER
            await self.app(scope, receive, send)
            return
```

Replace the single cookie check (`if secrets.compare_digest(_cookie_value(scope), self._token_bytes): ...`) with:

```python
        role = self._role_for(_cookie_value(scope))
        if role == TESTER and not tester_may(scope.get("method"), scope.get("path", "")):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await _respond(send, 403,
                               [(b"content-type", b"text/plain; charset=utf-8")],
                               TESTER_REFUSAL)
            return
        if role is not None:
            scope[ROLE_KEY] = role
            await self.app(scope, receive, send)
            return
```

At the end of `_login`, replace the final `if supplied and secrets.compare_digest(...)` block:

```python
        role = self._role_for(supplied)
        if role is not None:
            token = self.token if role == OWNER else self.tester_token
            await _respond(send, 303, _set_cookie_headers(token))
        else:
            await _respond(send, 403,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"wrong token")
```

Update the module docstring's second paragraph to add one sentence: "A second, optional tester token resolves to a restricted role; see `tester_may`."

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_remoteauth.py -q`
Expected: all pass, including the pre-existing tests.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/remoteauth.py tests/test_remoteauth.py
git commit -m "feat(remoteauth): tester role with a deny-by-default allowlist

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `verdict_by` and the tester actor in the store

**Files:**
- Modify: `src/eyeball/store.py` (`_SCHEMA_VERSION`, `_migrate`, `HUMAN`, `set_verdict`, `reopen_task`)
- Test: `tests/test_store_verdict_by.py` (create)

**Interfaces:**
- Produces:
  - `store.TESTER = "tester"`
  - `set_verdict(..., actor=store.HUMAN | store.TESTER)`
  - task dicts carry `"verdict_by": "human" | "tester" | None`

- [ ] **Step 1: Write the failing tests**

Write `tests/test_store_verdict_by.py`. `store.create_task` is keyword-only (`title`, `path`, `what_to_check` required) and returns the task dict. `conn` and `db_path` are fixtures from `tests/conftest.py`.

```python
import sqlite3

import pytest

from eyeball import store
from eyeball.errors import PermissionDenied


def _task(conn):
    return store.create_task(
        conn, title="t", path="/x", what_to_check="look"
    )["id"]


def test_human_verdict_records_human(conn):
    tid = _task(conn)
    task = store.set_verdict(conn, tid, "pass", actor=store.HUMAN)
    assert task["verdict_by"] == "human"


def test_tester_verdict_records_tester(conn):
    tid = _task(conn)
    task = store.set_verdict(conn, tid, "fail", "broken", actor=store.TESTER)
    assert task["verdict_by"] == "tester"
    assert task["status"] == store.FAILED


def test_any_other_actor_is_still_refused(conn):
    tid = _task(conn)
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, tid, "pass", actor="agent")


def test_reopen_clears_verdict_by(conn):
    tid = _task(conn)
    store.set_verdict(conn, tid, "fail", "broken", actor=store.TESTER)
    task = store.reopen_task(conn, tid, "fixed")
    assert task["verdict_by"] is None


def test_new_task_has_no_verdict_by(conn):
    assert store.get_task(conn, _task(conn))["verdict_by"] is None


def _stamp(db_path, version):
    raw = sqlite3.connect(db_path)
    raw.execute("ALTER TABLE tasks DROP COLUMN verdict_by")
    raw.execute(f"PRAGMA user_version = {version}")
    raw.commit()
    raw.close()


@pytest.mark.parametrize("version", [3, 4])
def test_migration_adds_verdict_by_from_v3_and_the_retracted_v4(db_path, version):
    store.init_db(db_path)
    _stamp(db_path, version)
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        columns = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
        assert "verdict_by" in columns
        assert c.execute("PRAGMA user_version").fetchone()[0] == 5
    finally:
        c.close()
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_store_verdict_by.py -q`
Expected: FAIL with `AttributeError: module 'eyeball.store' has no attribute 'TESTER'` and `KeyError: 'verdict_by'`.

- [ ] **Step 3: Implement**

In `src/eyeball/store.py`:

```python
_SCHEMA_VERSION = 5
```

In `_migrate`, after the `if version < 3:` block and before the `PRAGMA user_version` line:

```python
        if version < 5:
            # 4 was stamped by a retracted schema (screener_instructions),
            # so databases at 4 arrive here too; the column check makes
            # this idempotent for both.
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "verdict_by" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN verdict_by TEXT")
```

`init_db` runs `_SCHEMA` first and then `_migrate`. A fresh database arrives at version 0, so the `version < 5` branch adds the column there too. No change to `_SCHEMA` is needed.

Replace the constant and the actor check:

```python
HUMAN = "human"
# A person on the restricted tester token. Still a human — the structural
# bar is against agents — but recorded apart so the owner can tell whose
# sign-off a verdict is.
TESTER = "tester"
```

```python
    if actor not in (HUMAN, TESTER):
        raise PermissionDenied(
            "only a human can record an eyeball verdict; "
            "agents may call reopen_task or archive_task"
        )
```

In `set_verdict`'s UPDATE:

```python
        conn.execute(
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ?, "
            "verdict_preview_id = ?, verdict_by = ? WHERE id = ?",
            (new_status, new_note, now, now, verdict_preview_id, actor, task_id),
        )
```

In `reopen_task`'s UPDATE (the only `resolved_at = NULL` statement, `store.py:460`), add `verdict_by = NULL` to the SET list with no new parameter:

```python
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = NULL, "
            "verdict_by = NULL "
```

Keep the rest of that statement unchanged.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_store_verdict_by.py tests/ -q`
Expected: all pass. Existing tests that compare whole task dicts may need `"verdict_by": None` or the actor added; update those expectations, not the code.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/
git commit -m "feat(store): record who gave the latest verdict (human or tester)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Wire the tester token into the apps and shape role-aware routes

**Files:**
- Modify: `src/eyeball/api.py` (`create_app` signature and middleware, `get_config`, `list_services`, `set_verdict`)
- Modify: `src/eyeball/preview_app.py` (`create_preview_app` signature and middleware)
- Modify: `src/eyeball/supervisor.py` (add `has_log`)
- Modify: `tests/test_api_services.py` (`StubSupervisor.has_log`)
- Test: `tests/test_tester_access.py` (create)

**Interfaces:**
- Consumes: from Task 1, `remoteauth.role_of`, `remoteauth.TESTER`, and `RemoteAuthMiddleware(..., tester_token=)`; from Task 2, `store.TESTER`.
- Produces:
  - `api.create_app(..., tester_token: str | None = None)`
  - `preview_app.create_preview_app(..., tester_token: str | None = None)`
  - `Supervisor.has_log(name) -> bool`
  - Tester service rows have the shape `{"name", "url", "state", "has_logs"}`.

- [ ] **Step 1: Write the failing tests** (`tests/test_tester_access.py`)

```python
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
    client = TestClient(app, headers=DASHBOARD, follow_redirects=False)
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
```

In `tests/test_api_services.py`, add to `StubSupervisor.__init__` `self.logged = set()`, and add this method:

```python
    def has_log(self, name):
        return name in self.logged
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_tester_access.py -q`
Expected: FAIL with `TypeError: create_app() got an unexpected keyword argument 'tester_token'`.

- [ ] **Step 3: Implement**

In `src/eyeball/supervisor.py`, next to `log_path`:

```python
    def has_log(self, name: str) -> bool:
        return self.log_path(name).exists()
```

In `src/eyeball/api.py`:

- Add `tester_token: str | None = None,` after `remote_token` in `create_app`'s signature.
- Change the middleware line to:

```python
        app.add_middleware(
            remoteauth.RemoteAuthMiddleware,
            token=remote_token,
            tester_token=tester_token,
        )
```

- Inside `create_app`, near `with_conn`:

```python
    def is_tester(request: Request) -> bool:
        return remoteauth.role_of(request.scope) == remoteauth.TESTER
```

- `get_config` becomes `def get_config(request: Request):`, and before `return values`:

```python
        values["role"] = remoteauth.role_of(request.scope)
        if is_tester(request):
            # The middleware already refuses every terminal route to a
            # tester; this keeps the dashboard from offering one.
            values["terminal"] = False
```

- `list_services` becomes `async def list_services(request: Request):`, and its final return becomes:

```python
        rows = await supervisor.status(declared)
        if is_tester(request):
            # Commands, paths, pids and failure detail are the owner's;
            # a tester gets what a status light and a log need.
            by_name = {s.name: s for s in declared}
            rows = [{
                "name": row["name"],
                "url": row["url"],
                "state": row["state"],
                "has_logs": bool(by_name[row["name"]].container)
                or supervisor.has_log(row["name"]),
            } for row in rows]
        return {"services": rows, "error": None}
```

  `Service.container` is added in Task 5. Until then, use `getattr(by_name[row["name"]], "container", "")`, and Task 5 replaces it with the attribute.
- `set_verdict` becomes `def set_verdict(task_id: int, body: VerdictBody, request: Request):`, and the actor argument becomes:

```python
                actor=store.TESTER if is_tester(request) else store.HUMAN,
```

  Update its comment to: "The dashboard and the mobile app are the human-facing surfaces; which human is the token's role."

In `src/eyeball/preview_app.py`, add `tester_token: str | None = None,` to `create_preview_app`, and pass `tester_token=tester_token` to `add_middleware`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/ -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py src/eyeball/preview_app.py src/eyeball/supervisor.py tests/
git commit -m "feat(api): role-aware config, services and verdicts for the tester token

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The `eyeball serve --tester` flag

**Files:**
- Modify: `src/eyeball/cli.py` (parser, `_tester_token_for`, `cmd_serve`)
- Test: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: from Task 1, `remoteauth.load_or_create_token(dir, remoteauth.TESTER_TOKEN_FILE)`; from Task 3, the `create_app`/`create_preview_app` `tester_token=` arguments.
- Produces: `cli._tester_token_for(host: str, eyeball_dir: Path, enabled: bool) -> str | None` (raises `ValueError` for a loopback host with `enabled`).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_cli.py`)

```python
def test_tester_flag_defaults_off():
    parser = cli._build_parser()
    assert parser.parse_args(["serve"]).tester is False
    assert parser.parse_args(["serve", "--tester"]).tester is True


def test_tester_token_for_disabled_reads_nothing(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    (eyeball_dir / "tester_token").write_text("leftover\n")
    assert cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=False) is None


def test_tester_token_for_loopback_is_refused(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    with pytest.raises(ValueError, match="--tester"):
        cli._tester_token_for("127.0.0.1", eyeball_dir, enabled=True)
    assert not (eyeball_dir / "tester_token").exists()


def test_tester_token_for_remote_creates_and_reuses(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    token = cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True)
    assert token
    assert cli._tester_token_for("0.0.0.0", eyeball_dir, enabled=True) == token
    assert token != cli._remote_token_for("0.0.0.0", eyeball_dir)
```

If `pytest` is not imported at the top of `tests/test_cli.py`, add `import pytest`.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_cli.py -q -k tester`
Expected: FAIL with `AttributeError: ... no attribute 'tester'` / `_tester_token_for`.

- [ ] **Step 3: Implement**

Parser, after `--allowed-host`:

```python
    serve.add_argument(
        "--tester",
        action="store_true",
        help=(
            "also accept the restricted tester token (.eyeball/tester_token): "
            "tasks, previews, logs and verdicts only — no terminal, services "
            "control or env (needs a non-loopback --host)"
        ),
    )
```

After `_remote_token_for`:

```python
def _tester_token_for(host: str, eyeball_dir: Path, enabled: bool) -> str | None:
    """The tester token, or None when the flag is off.

    Off means the file is never read: a leftover tester_token from an
    earlier run must grant nothing. On with a loopback bind is refused
    rather than ignored — there is no lock to hand a second key to, and
    a silent no-op would let someone believe they had shared access.
    """
    if not enabled:
        return None
    if _is_loopback(host):
        raise ValueError("--tester needs a non-loopback --host; loopback has no remote login")
    from . import remoteauth
    return remoteauth.load_or_create_token(eyeball_dir, remoteauth.TESTER_TOKEN_FILE)
```

In `cmd_serve`, right after `remote_token = _remote_token_for(args.host, eyeball_dir)`:

```python
    try:
        tester_token = _tester_token_for(args.host, eyeball_dir, args.tester)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
```

This check sits after `screener.recover()`. Move the loopback check earlier so serve refuses before doing any work: put `if args.tester and _is_loopback(args.host):` with the same message and `return 1` immediately after the `_bad_allowed_host` check, and keep the call above for loading.

Pass `tester_token=tester_token` to both `api.create_app(...)` and `preview_app.create_preview_app(...)`.

After the `remote login:` print:

```python
    if tester_token is not None:
        print(
            f"tester login:        "
            f"http://{shown_host}:{port}/login?token={tester_token}"
        )
```

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/test_cli.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat(cli): eyeball serve --tester

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Container logs

**Files:**
- Create: `src/eyeball/containerlog.py`
- Modify: `src/eyeball/services.py` (`CONTAINER_RE`, `Service.container`, validation in `_one`)
- Modify: `src/eyeball/api.py` (`service_logs` dispatch; drop the `getattr` from Task 3)
- Test: `tests/test_containerlog.py` (create), `tests/test_services_config.py` (append), `tests/test_api_services.py` (append)

**Interfaces:**
- Consumes: from Task 3, the `has_logs` expression in `list_services`.
- Produces:
  - `services.Service.container: str = ""`
  - `containerlog.tail(container: str, lines: int, run=subprocess.run) -> str`
  - `containerlog.TIMEOUT_SECONDS = 5`

- [ ] **Step 1: Write the failing tests**

`tests/test_containerlog.py`:

```python
import subprocess

from eyeball import containerlog


class Fake:
    def __init__(self, result=None, raises=None):
        self.result, self.raises, self.argv, self.kwargs = result, raises, None, None

    def __call__(self, argv, **kwargs):
        self.argv, self.kwargs = argv, kwargs
        if self.raises:
            raise self.raises
        return self.result


def done(code, out):
    return subprocess.CompletedProcess([], code, stdout=out)


def test_runs_docker_logs_with_argv_and_merged_streams():
    fake = Fake(done(0, b"line1\nline2\n"))
    assert containerlog.tail("myapp-backend-1", 50, run=fake) == "line1\nline2\n"
    assert fake.argv == ["docker", "logs", "--tail", "50", "myapp-backend-1"]
    assert fake.kwargs["stderr"] == subprocess.STDOUT
    assert fake.kwargs["timeout"] == containerlog.TIMEOUT_SECONDS
    assert "shell" not in fake.kwargs


def test_clamps_lines():
    fake = Fake(done(0, b""))
    containerlog.tail("c", 99999, run=fake)
    assert fake.argv[3] == "2000"
    containerlog.tail("c", 0, run=fake)
    assert fake.argv[3] == "1"


def test_undecodable_bytes_are_replaced():
    assert containerlog.tail("c", 10, run=Fake(done(0, b"ok \xff\n"))) == "ok �\n"


def test_missing_docker_is_one_line():
    out = containerlog.tail("c", 10, run=Fake(raises=FileNotFoundError()))
    assert out == "[eyeball] docker is not installed or not on PATH\n"


def test_timeout_is_one_line():
    out = containerlog.tail("c", 10, run=Fake(raises=subprocess.TimeoutExpired("docker", 5)))
    assert out == "[eyeball] docker logs timed out after 5s\n"


def test_not_found_passes_docker_message_through_with_a_prefix():
    out = containerlog.tail("c", 10, run=Fake(done(1, b"Error: No such container: c\n")))
    assert out == "[eyeball] docker logs failed (exit 1): Error: No such container: c\n"
```

Append to `tests/test_services_config.py`. It already has an `eyeball_dir` fixture and a `write(eyeball_dir, payload)` helper that writes `payload` as `services.json`:

```python
def test_container_is_read(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "backend", "start": [{"cmd": "true"}], "container": "myapp-backend-1"}]})
    assert services.load(eyeball_dir)[0].container == "myapp-backend-1"


def test_container_defaults_empty(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": [{"cmd": "true"}]}]})
    assert services.load(eyeball_dir)[0].container == ""


@pytest.mark.parametrize("bad", ["--since=0", "-x", "", "a b", "a/b", "backend\n", "x" * 129, 5])
def test_bad_container_is_refused(eyeball_dir, bad):
    write(eyeball_dir, {"services": [{"name": "j", "start": [{"cmd": "true"}], "container": bad}]})
    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)
```

`""` is in the bad list because a declared-but-empty container is a mistake, not "unset". Treat it as refused: the validation runs only when the key is present.

Append to `tests/test_api_services.py`:

```python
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
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `uv run pytest tests/test_containerlog.py tests/test_services_config.py tests/test_api_services.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'eyeball.containerlog'` and `AttributeError: 'Service' object has no attribute 'container'`.

- [ ] **Step 3: Implement**

`src/eyeball/containerlog.py`:

```python
"""Logs for a service that runs in a Docker container eyeball did not start.

eyeball only holds a log file for processes it spawned. A service already
running in Docker keeps its output in Docker's own log driver, and
`docker logs` reads it without attaching to anything — the one way to see
another program's output that needs no ptrace and no shared terminal.

argv only, never a shell: the container name comes from services.json,
validated by services.CONTAINER_RE (which also refuses a leading `-`, so
the name can never be read as an option).
"""

from __future__ import annotations

import subprocess

from .supervisor import MAX_TAIL_LINES

TIMEOUT_SECONDS = 5


def tail(container: str, lines: int, run=subprocess.run) -> str:
    """The last `lines` lines Docker kept for `container`, or one line
    saying why there are none. Never raises: the log pane renders text."""
    lines = max(1, min(int(lines), MAX_TAIL_LINES))
    try:
        result = run(
            ["docker", "logs", "--tail", str(lines), container],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return "[eyeball] docker is not installed or not on PATH\n"
    except subprocess.TimeoutExpired:
        return f"[eyeball] docker logs timed out after {TIMEOUT_SECONDS}s\n"
    text = (result.stdout or b"").decode("utf-8", errors="replace")
    if result.returncode != 0:
        return f"[eyeball] docker logs failed (exit {result.returncode}): {text}"
    return text
```

In `src/eyeball/services.py`:

```python
# Docker's own container-name grammar. The leading alphanumeric is also
# what keeps a name from ever reaching docker's argv as an option. Used
# with fullmatch, not ^…$: `$` also matches before a trailing newline.
CONTAINER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
```

Add to the `Service` dataclass, after `health_beat`:

```python
    # A Docker container whose `docker logs` is this service's log, for a
    # service eyeball does not start itself. Affects logs only.
    container: str = ""
```

In `_one`, before `start = _sequence(...)`:

```python
    if "container" in entry:
        container = entry["container"]
        if not isinstance(container, str) or not CONTAINER_RE.fullmatch(container):
            raise Invalid(
                f'.eyeball/{FILENAME}: "container" of service "{name}" must be a '
                f"Docker container name (letters, digits, \"_\", \".\", \"-\", not "
                f'starting with a symbol); got {container!r}'
            )
        values["container"] = container
```

In `src/eyeball/api.py`, add `containerlog` to the `from . import ...` line. Then change `service_logs`'s body to:

```python
        service = _require_service(name)
        if service.container:
            return PlainTextResponse(containerlog.tail(service.container, lines))
        return PlainTextResponse(supervisor.tail(name, lines))
```

Add one sentence to its docstring: "A service that declares `container` reads Docker's log instead; see containerlog." Replace the Task 3 `getattr(...)` with `by_name[row["name"]].container`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `uv run pytest tests/ -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/containerlog.py src/eyeball/services.py src/eyeball/api.py tests/
git commit -m "feat(services): serve docker logs for a declared container

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Web dashboard, role-gated controls and the tester badge

**Files:**
- Modify: `web/src/types.ts` (`Config.role`, `Task.verdict_by`, `Service.has_logs`)
- Modify: `web/src/lib/services.ts` (`fromServer`)
- Modify: `web/src/components/ServicesStrip.tsx` (`readOnly` prop)
- Modify: `web/src/components/VerdictPanel.tsx` (`canArchive` prop and the tester line)
- Modify: `web/src/App.tsx` (gating)
- Test: `web/src/lib/services.test.ts`, `web/src/components/ServicesStrip.test.tsx`, `web/src/components/VerdictPanel.test.tsx` (append)

**Interfaces:**
- Consumes:
  - from Task 3, `/api/config` `role` and the reduced service rows `{name, url, state, has_logs}`;
  - from Task 2, `verdict_by` on tasks.
- Produces:
  - `fromServer(raw: ServerService): Service`
  - `ServicesStrip` prop `readOnly?: boolean`
  - `VerdictPanel` prop `canArchive?: boolean`

- [ ] **Step 1: Write the failing tests**

Append to `web/src/lib/services.test.ts`:

```ts
import { fromServer } from './services'

describe('fromServer', () => {
  it('fills a tester row out to a whole Service with nothing to act on', () => {
    const s = fromServer({ name: 'web', url: 'http://x', state: 'up', has_logs: true })
    expect(s).toMatchObject({
      name: 'web', url: 'http://x', state: 'up', has_logs: true,
      start: [], stop: [], ours: false, pid: null, phase: null, step: null, failure: null,
    })
  })

  it('leaves an owner row as it is', () => {
    const owner = {
      name: 'web', start: [], stop: [], cwd: '.', cwd_abs: '/r', url: '', state: 'down' as const,
      ours: true, pid: 4, started_at: 'now', exit_code: null, phase: null, step: null, failure: null,
    }
    expect(fromServer(owner)).toMatchObject({ ...owner, has_logs: true })
  })
})
```

Append to `web/src/components/ServicesStrip.test.tsx` (inside the `describe`):

```tsx
  it('offers no start/stop, no env editor and no process facts when read-only', () => {
    const html = renderToStaticMarkup(
      <ServicesStrip services={[service({ ours: true, pid: 9, state: 'up' })]}
        error={null} onChanged={() => {}} readOnly />,
    )
    expect(html).not.toContain('service-toggle')
    expect(html).not.toContain('Edit .env')
    expect(html).not.toContain(HAND_OFF_NOTE)
    expect(html).not.toContain('started by')
    expect(html).not.toContain('>pid<')
    expect(html).toContain('service-log')
  })
```

Append to `web/src/components/VerdictPanel.test.tsx` (inside the `describe`):

```tsx
  it('hides archive when it may not archive', () => {
    render(
      <VerdictPanel task={mk()} onVerdict={vi.fn(async () => {})} onArchive={async () => {}}
        noteRef={createRef<HTMLTextAreaElement>()} canArchive={false} />,
    )
    expect(screen.queryByText(/archive/i)).toBeNull()
  })

  it('says when the verdict was a tester’s', () => {
    renderPanel(mk({ status: 'passed', verdict_by: 'tester' }))
    expect(screen.getByText('Verdict by a tester')).toBeTruthy()
  })

  it('says nothing for a human verdict', () => {
    renderPanel(mk({ status: 'passed', verdict_by: 'human' }))
    expect(screen.queryByText('Verdict by a tester')).toBeNull()
  })
```

Check the archive control's visible text first with `sed -n 110,125p web/src/components/VerdictPanel.tsx`. If it is "Archive…", the `/archive/i` query matches it.

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `cd web && npm test -- --run`
Expected: FAIL with `fromServer` not exported, the `readOnly` markup still containing `service-toggle`, and the archive button still present.

- [ ] **Step 3: Implement**

`web/src/types.ts`:
- `Config` gains `role?: 'owner' | 'tester'`.
- `Task` gains `verdict_by?: 'human' | 'tester' | null`.
- `Service` gains:

```ts
  /** Whether there is a log to show. Owner rows always say yes. */
  has_logs: boolean
```

`web/src/lib/services.ts`:

```ts
/** What /api/services sends: a whole row to the owner, a status light to a tester. */
export type ServerService =
  | (Omit<Service, 'has_logs'> & { has_logs?: boolean })
  | Pick<Service, 'name' | 'url' | 'state' | 'has_logs'>

/** A tester's row filled out to a Service with nothing to act on, so the
 *  strip renders one shape. The server omits the rest on purpose. */
export function fromServer(raw: ServerService): Service {
  return {
    start: [], stop: [], cwd: '', cwd_abs: '', ours: false, pid: null,
    started_at: null, exit_code: null, phase: null, step: null, failure: null,
    has_logs: true,
    ...raw,
  } as Service
}
```

In `App.tsx`, where `api.fetchServices()` is consumed (around line 74), map rows through `fromServer`: `body.services.map(fromServer)`. Import it from `./lib/services`. Change `fetchServices`' return type in `lib/api.ts` to `{ services: ServerService[]; error: string | null }`.

`ServicesStrip.tsx`:
- Add to `Props`:

```ts
  /** The tester's view: status and logs, nothing that acts or reveals the host. */
  readOnly?: boolean
```

- Destructure `readOnly = false`.
- Wrap the toggle/hand-off ternary and the `Edit .env` button in `{!readOnly && (<>…</>)}`.
- In the facts `<dl>`, wrap the `started by`, `pid` and `since` entries in `!readOnly &&` and keep `url`.

`VerdictPanel.tsx`:
- Add `canArchive?: boolean` to `Props` and destructure `canArchive = true`.
- Wrap the `{!archiving && (...archive link...)}` and `{archiving && (...)}` blocks in `{canArchive && (<>…</>)}`.
- After the `label &&` block, add:

```tsx
      {task.verdict_by === 'tester' && (task.status === 'passed' || task.status === 'failed') && (
        <p className="verdict-by">Verdict by a tester</p>
      )}
```

`App.tsx`:
- After `const terminalOn = ...`, add `const isTester = config?.role === 'tester'`. Move it above the first use if needed.
- `<ServicesStrip ... readOnly={isTester} />`.
- Find where `VerdictPanel` is rendered (`grep -n "<VerdictPanel" web/src/components/*.tsx web/src/App.tsx`) and thread `canArchive={!isTester}` from `App` through the intermediate component (`TaskPane`), adding a `canArchive?: boolean` prop there and passing it on.
- `<QueueRail ... screener={isTester ? null : screener} ...>`.
- Wrap `<BaseUrlField …/>` with `config && !isTester &&`.

In `web/src/styles.css`, next to `.verdict-prior`:

```css
.verdict-by { margin: 0; font-size: 0.85em; color: var(--muted); }
```

Use whichever muted-text variable `.verdict-prior` or nearby rules already use; check with `grep -n "muted" web/src/styles.css | head -3`.

- [ ] **Step 4: Run the tests, typecheck and build**

Run: `cd web && npm test -- --run && npx tsc --noEmit && npm run build`
Expected: all pass, with no type errors. Existing `Service` test fixtures may need `has_logs: true` added; add it to the `service()` helper in `ServicesStrip.test.tsx`.

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): tester view hides host controls and marks tester verdicts

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Mobile, the tester pill

**Files:**
- Modify: `mobile/src/types.ts` (`Role`)
- Modify: `mobile/src/api.ts` (`getConfig`, `roleOf`)
- Modify: `mobile/src/QueueContext.tsx` (`role`)
- Modify: `mobile/app/queue.tsx` (pill)
- Test: `mobile/src/api.test.ts` (append)

**Interfaces:**
- Consumes: from Task 3, `/api/config` `role`.
- Produces:
  - `type Role = 'owner' | 'tester'`
  - `getConfig(conn): Promise<unknown>`
  - `roleOf(config: unknown): Role`
  - `useQueue().role: Role`

- [ ] **Step 1: Write the failing tests** (append to `mobile/src/api.test.ts`; add `getConfig, roleOf` to the import)

```ts
describe('getConfig', () => {
  it('reads /api/config with the cookie', async () => {
    fetchMock.mockResolvedValue(respond(200, JSON.stringify({ role: 'tester' }), 'http://10.0.0.2:7317/api/config'));
    expect(await getConfig(conn)).toEqual({ role: 'tester' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/config');
    expect(init.headers.cookie).toBe('eyeball_remote=tok');
  });
});

describe('roleOf', () => {
  it('is tester only when the server says so', () => {
    expect(roleOf({ role: 'tester' })).toBe('tester');
    expect(roleOf({ role: 'owner' })).toBe('owner');
    expect(roleOf({})).toBe('owner'); // an older server
    expect(roleOf(null)).toBe('owner');
    expect(roleOf({ role: 42 })).toBe('owner');
  });
});
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `cd mobile && npm test -- src/api.test.ts`
Expected: FAIL; `getConfig` is not a function.

- [ ] **Step 3: Implement**

`mobile/src/types.ts`:

```ts
export type Role = 'owner' | 'tester';
```

`mobile/src/api.ts` (import `Role` from `./types`):

```ts
export async function getConfig(conn: Connection): Promise<unknown> {
  const res = await send(conn, '/api/config', { headers: apiHeaders(conn, false) });
  return parse<unknown>(res);
}

/** An older server sends no role; that was always the owner's token. */
export function roleOf(config: unknown): Role {
  return (config as { role?: unknown } | null)?.role === 'tester' ? 'tester' : 'owner';
}
```

`mobile/src/QueueContext.tsx`:
- Add `role: Role;` to `QueueState`, plus `const [role, setRole] = useState<Role>('owner');`.
- Add this effect after the polling effect:

```tsx
  // Once per connection: the token's role does not change while it is held.
  useEffect(() => {
    setRole('owner');
    if (!conn) return;
    let live = true;
    getConfig(conn)
      .then((c) => { if (live && current.current === conn) setRole(roleOf(c)); })
      .catch(() => {});
    return () => { live = false; };
  }, [conn]);
```

- Add `role` to the `useMemo` value and its dependency list.

`mobile/app/queue.tsx`:
- Take `role` from `useQueue()`.
- Make `headerRight` render a row:

```tsx
          headerRight: () => (
            <View style={styles.headerRight}>
              {role === 'tester' && (
                <Text style={[styles.pill, { color: colors.muted, borderColor: colors.border }]}>tester</Text>
              )}
              <Pressable …existing gear… />
            </View>
          ),
```

- Add these styles:

```ts
  headerRight: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  pill: { fontSize: 12, fontWeight: '600', borderWidth: 1, borderRadius: 10, paddingHorizontal: 8, paddingVertical: 2, overflow: 'hidden' },
```

- [ ] **Step 4: Run the tests and typecheck**

Run: `cd mobile && npm test && npx tsc --noEmit`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add mobile/src mobile/app/queue.tsx
git commit -m "feat(mobile): show a tester pill when connected with the tester token

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Mobile, extract `CheckPane` (no behaviour change)

**Files:**
- Create: `mobile/src/CheckPane.tsx`
- Modify: `mobile/app/check/[id].tsx` (becomes a thin wrapper)

**Interfaces:**
- Produces: `CheckPane({ id: number; onDone: () => void; leaveLabel: string })`. `onDone` runs after a successful verdict, after an unauthorized error (following `markRejected()`), and when "leave" is pressed on a task that is gone.

- [ ] **Step 1: Create `mobile/src/CheckPane.tsx`**

Move everything from `app/check/[id].tsx` except `Stack.Screen`, `useLocalSearchParams` and `useFocusEffect`. These are the changes, applied to the moved code:

```tsx
import { useRef, useState } from 'react';
import {
  ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView,
  StyleSheet, Text, TextInput, View,
} from 'react-native';
import { describeError, isApiError, setVerdict } from '@/api';
import { useQueue } from '@/QueueContext';
import { findTask, notePayload, verdictButtons } from '@/review';
import { useColors } from '@/theme';
import type { Verdict } from '@/types';

interface Props {
  id: number;
  /** Leave this task: back on a phone, the next task on a tablet. */
  onDone: () => void;
  /** The button on a task that is no longer awaiting review. */
  leaveLabel: string;
}

export function CheckPane({ id, onDone, leaveLabel }: Props) {
  const colors = useColors();
  const { conn, list, refresh, markRejected } = useQueue();
  const task = list ? findTask(list, id) : undefined;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const buttons = verdictButtons({ note, busy });

  async function submit(verdict: Verdict) {
    if (!conn || !task || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      await setVerdict(conn, task.id, verdict, notePayload(note));
      onDone();
      refresh();
    } catch (e) {
      if (isApiError(e, 'unauthorized')) {
        markRejected();
        onDone();
        return;
      }
      setError(describeError(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  if (!list) return <ActivityIndicator style={{ marginTop: 32 }} />;
  if (!task) {
    return (
      <View style={styles.body}>
        <Text style={[styles.what, { color: colors.text }]}>This check is no longer awaiting review.</Text>
        <Pressable
          onPress={onDone}
          style={[styles.button, { backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1 }]}
          accessibilityRole="button"
        >
          <Text style={[styles.buttonText, { color: colors.text }]}>{leaveLabel}</Text>
        </Pressable>
      </View>
    );
  }
  // …the KeyboardAvoidingView/ScrollView/TextInput/buttons JSX, unchanged
  //   from app/check/[id].tsx, without the fragment and `{title}`…
}

// `styles`: moved verbatim from app/check/[id].tsx.
```

The `// …` line marks the JSX to move unchanged from the current file: the `return (<> {title} <KeyboardAvoidingView …> … </KeyboardAvoidingView> </>)` body, minus the fragment and `{title}`. Copy it exactly; it is not new code.

- [ ] **Step 2: Rewrite `mobile/app/check/[id].tsx`**

```tsx
import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback } from 'react';
import { CheckPane } from '@/CheckPane';
import { useQueue } from '@/QueueContext';

export default function CheckScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { refresh } = useQueue();

  // Opening a check refreshes at once rather than waiting for the next poll.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  return (
    <>
      <Stack.Screen options={{ title: `#${id}` }} />
      <CheckPane id={Number(id)} onDone={() => router.back()} leaveLabel="Back to queue" />
    </>
  );
}
```

- [ ] **Step 3: Run the tests and typecheck**

Run: `cd mobile && npm test && npx tsc --noEmit`
Expected: all pass. This is a pure move; the phone flow is unchanged.

- [ ] **Step 4: Commit**

```bash
git add mobile/src/CheckPane.tsx mobile/app/check/[id].tsx
git commit -m "refactor(mobile): extract CheckPane from the check route

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Mobile, tablet split view and orientation

**Files:**
- Create: `mobile/src/layout.ts`
- Modify: `mobile/src/review.ts` (`nextAfter`)
- Modify: `mobile/app/queue.tsx` (split rendering)
- Modify: `mobile/app/_layout.tsx` (phone portrait lock)
- Modify: `mobile/app.json`, `mobile/package.json` (via `npx expo install`)
- Test: `mobile/src/layout.test.ts` (create), `mobile/src/review.test.ts` (append)

**Interfaces:**
- Consumes: from Task 8, `CheckPane`.
- Produces:
  - `isSplit(width: number): boolean`
  - `isPhone(width: number, height: number): boolean`
  - `SPLIT_MIN_WIDTH = 768`, `PHONE_MAX_SHORT_SIDE = 600`
  - `nextAfter(tasks: Task[], id: number): number | null`

- [ ] **Step 1: Write the failing tests**

`mobile/src/layout.test.ts`:

```ts
import { isPhone, isSplit } from './layout';

describe('isSplit', () => {
  it('splits from 768 up', () => {
    expect(isSplit(767)).toBe(false);
    expect(isSplit(768)).toBe(true);
    expect(isSplit(1366)).toBe(true);
  });
});

describe('isPhone', () => {
  it('judges by the short side, so rotation does not change the answer', () => {
    expect(isPhone(390, 844)).toBe(true);
    expect(isPhone(844, 390)).toBe(true);
    expect(isPhone(820, 1180)).toBe(false);
    expect(isPhone(1180, 820)).toBe(false);
    expect(isPhone(600, 960)).toBe(false);
  });
});
```

Append to `mobile/src/review.test.ts` (add `nextAfter` to the import):

```ts
describe('nextAfter', () => {
  const t = (id: number) => ({ id, title: '', path: '', what_to_check: '', status: 'pending', feature: null, priority: 'normal' }) as const;
  const tasks = [t(1), t(2), t(3)];

  it('moves to the task after the one just reviewed', () => {
    expect(nextAfter(tasks, 1)).toBe(2);
    expect(nextAfter(tasks, 2)).toBe(3);
  });

  it('falls back to the one before when the last is reviewed', () => {
    expect(nextAfter(tasks, 3)).toBe(2);
  });

  it('never returns the task just reviewed', () => {
    expect(nextAfter([t(7)], 7)).toBeNull();
  });

  it('is null for an empty queue', () => {
    expect(nextAfter([], 1)).toBeNull();
  });

  it('starts from the top when the reviewed task is already gone', () => {
    expect(nextAfter(tasks, 99)).toBe(1);
  });
});
```

- [ ] **Step 2: Run the tests and confirm they fail**

Run: `cd mobile && npm test -- src/layout.test.ts src/review.test.ts`
Expected: FAIL with `Cannot find module './layout'` and `nextAfter is not a function`.

- [ ] **Step 3: Implement the pure helpers**

`mobile/src/layout.ts`:

```ts
/** Window width from which the queue and the check sit side by side. */
export const SPLIT_MIN_WIDTH = 768;
/** Screen short side under which the device is a phone, locked to portrait. */
export const PHONE_MAX_SHORT_SIDE = 600;

/** By the live window, so iPad Split View at phone width gets the phone layout. */
export function isSplit(width: number): boolean {
  return width >= SPLIT_MIN_WIDTH;
}

/** By the physical screen, never the window: a narrow iPad window is not a phone. */
export function isPhone(width: number, height: number): boolean {
  return Math.min(width, height) < PHONE_MAX_SHORT_SIDE;
}
```

Append to `mobile/src/review.ts`:

```ts
/**
 * The task to show after `id` gets its verdict: the one after it, else the
 * one before, never `id` itself. Called with the list as it was when the
 * verdict was given, before the refresh drops `id` — so the answer does not
 * depend on how fast the server replies.
 */
export function nextAfter(tasks: Task[], id: number): number | null {
  const index = tasks.findIndex((t) => t.id === id);
  const rest = tasks.filter((t) => t.id !== id);
  if (rest.length === 0) return null;
  if (index === -1) return rest[0].id;
  return (rest[index] ?? rest[rest.length - 1]).id;
}
```

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `cd mobile && npm test`
Expected: all pass.

- [ ] **Step 5: Split rendering in `mobile/app/queue.tsx`**

Add these imports:
- `useEffect` and `useState` (from react);
- `useWindowDimensions` (from react-native);
- `CheckPane` from `@/CheckPane`;
- `isSplit` from `@/layout`;
- `nextAfter` from `@/review`.

Inside `QueueScreen`:

```tsx
  const { width } = useWindowDimensions();
  const split = isSplit(width);
  // null: follow the top of the queue. 'none': caught up — kept until the
  // human taps a task, so the task just passed never flashes back while
  // the refresh that drops it is still in flight.
  const [selected, setSelected] = useState<number | 'none' | null>(null);
  useEffect(() => {
    if (!split) setSelected(null);
  }, [split]);
  const tasks = list?.tasks ?? [];
  const shown = selected === 'none' ? null : selected ?? tasks[0]?.id ?? null;
```

Change the row's `onPress` to:

```tsx
            onPress={() =>
              split
                ? setSelected(item.id)
                : router.push({ pathname: '/check/[id]', params: { id: String(item.id) } })
            }
```

Add a selected-row background to the row's style: `split && item.id === shown && { backgroundColor: colors.card }`.

Wrap the existing `FlatList` as `list` and render:

```tsx
  const queue = (<FlatList … />);  // the existing FlatList, unchanged apart from the onPress/style above

  if (!split) return (<>{header}{queue}</>);

  return (
    <>
      {header}
      <View style={styles.split}>
        <View style={[styles.splitList, { borderColor: colors.border }]}>{queue}</View>
        <View style={styles.splitPane}>
          {shown === null ? (
            <Text style={[styles.empty, { color: colors.muted }]}>All caught up.</Text>
          ) : (
            <CheckPane
              key={shown}
              id={shown}
              leaveLabel="Next check"
              onDone={() => setSelected(nextAfter(tasks, shown) ?? 'none')}
            />
          )}
        </View>
      </View>
    </>
  );
```

Here `header` is the existing `<Stack.Screen options={…headerRight…} />` element, pulled into a `const`.

Add these styles:

```ts
  split: { flex: 1, flexDirection: 'row' },
  splitList: { width: 340, borderRightWidth: StyleSheet.hairlineWidth },
  splitPane: { flex: 1 },
```

- [ ] **Step 6: Orientation and tablet support**

Run: `cd mobile && npx expo install expo-screen-orientation`

In `mobile/app.json`:
- set `"orientation": "default"`;
- set `"supportsTablet": true` under `ios`.

In `mobile/app/_layout.tsx`:

```tsx
import * as ScreenOrientation from 'expo-screen-orientation';
import { useEffect } from 'react';
import { Dimensions } from 'react-native';
import { isPhone } from '@/layout';
```

At the top of `RootLayout`:

```tsx
  // Tablets rotate freely; phones keep the portrait layout they were built for.
  useEffect(() => {
    const { width, height } = Dimensions.get('screen');
    if (isPhone(width, height)) {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    }
  }, []);
```

- [ ] **Step 7: Run the tests, typecheck and check the dependencies**

Run: `cd mobile && npm test && npx tsc --noEmit && npx expo-doctor`
Expected: tests and typecheck pass; expo-doctor reports no SDK version mismatch for `expo-screen-orientation`.

- [ ] **Step 8: Commit**

```bash
git add mobile/src mobile/app mobile/app.json mobile/package.json mobile/package-lock.json
git commit -m "feat(mobile): tablet split view; phones stay portrait

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Documentation and manual verification checks

**Files:**
- Modify: `README.md` (remote access, services and mobile sections)
- Modify: `mobile/AGENTS.md` (route location)

- [ ] **Step 1: README, remote access section (around `README.md:266-375`)**

Add a subsection, "Sharing with a tester":

````markdown
### Sharing with a tester

`eyeball serve --host 0.0.0.0 --tester` also prints a **tester login** line.
The tester token (`.eyeball/tester_token`, 0600; delete it and restart to
rotate) opens tasks, previews, screenshots, docs, service status and logs,
and verdicts — recorded as *tester*, and shown that way on the dashboard.
It never opens the terminal (even with `--terminal`), service start/stop,
the env editor, archive, screener runs or config. Those are refused by the
server, not just hidden.

- Logs can contain whatever a service prints, secrets included; a tester
  reads them.
- Requests from this machine itself are always the owner. Reach eyeball
  over a network tunnel (Tailscale, WireGuard), never through a reverse
  proxy running on the same host — that would make every visitor the owner.
- `--tester` needs a non-loopback `--host`. Without the flag, a leftover
  `tester_token` file grants nothing.
````

- [ ] **Step 2: README, services section (around `README.md:76-165`)**

After the existing field list, add:

````markdown
`container` (optional): for a service eyeball does not start that runs in
Docker. The services panel then shows `docker logs` for that container
instead of eyeball's own log. Use the exact container name (`docker ps`):

```json
{"name": "backend", "start": [{"cmd": "docker compose up -d"}],
 "url": "http://localhost:8000", "container": "myapp-backend-1"}
```

The user running eyeball needs access to docker (the `docker` group).
A process left running in a plain terminal tab has no log eyeball can read;
start it under `tee`, tmux or Docker instead.
````

- [ ] **Step 3: README, mobile section (around `README.md:377-397`)**

Add: "On a tablet (window 768pt or wider) the queue and the check sit side by side, and a verdict moves on to the next check. Phones stay portrait. The tester token works here too, with a *tester* pill in the header. Tablet support needs a new EAS build (`supportsTablet`, `expo-screen-orientation`); an OTA update won't deliver it."

- [ ] **Step 4: `mobile/AGENTS.md`**

Change the routes location from `src/app/` to `app/` wherever it appears: `grep -n "src/app" mobile/AGENTS.md`.

- [ ] **Step 5: Full test pass**

Run: `uv run pytest -q && (cd web && npm test -- --run && npm run build) && (cd mobile && npm test)`
Expected: all green.

- [ ] **Step 6: Commit**

```bash
git add README.md mobile/AGENTS.md
git commit -m "docs: tester token, container logs, tablet layout

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 7: File eyeball checks for what the tests cannot see**

Use the `create_eyeball` MCP tool, one check per line below. `feature: "tester-token-tablet"`, priority normal.
1. "Tester sees no host controls": serve with `--host 0.0.0.0 --terminal --tester`, open the tester login link in a private window on another device, and confirm there is no terminal in the dock, no Start/Stop, no Edit .env, no Archive and no screener button. Then pass a task and confirm it shows "Verdict by a tester" on the owner's dashboard.
2. "The backend's log in the panel": add `"container": "myapp-backend-1"` to the backend service and confirm the log pane shows uvicorn lines.
3. "Tablet split view": on an iPad or Android tablet build, confirm the queue is on the left and the check on the right, that a verdict moves to the next check, that "All caught up." appears after the last one, and that rotation keeps working.
4. "Phone unchanged": on a phone, confirm the app is still portrait-locked and the queue → check → back flow is as before.
