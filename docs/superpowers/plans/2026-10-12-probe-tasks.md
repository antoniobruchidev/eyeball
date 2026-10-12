# Probe tasks and the probe token Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:**
- Agents can file `kind="probe"` tasks, which step around the UI to confirm the backend refuses something.
- A third remote token, `probe`, has the tester's rights and can also see probes.
- The tester token never receives a probe from any route.

**Architecture:**
- **Store.** `tasks.kind` (schema v7), plus an `include_probes` switch on the store reads that feed the API.
- **Middleware.** `remoteauth` resolves a third role and holds it to the tester allowlist.
- **API.** Every place that shapes a response for the tester now does it for any restricted role. Probe visibility is a separate predicate, which only the owner and the probe role pass.
- **Clients.** They show a tag and a line for probes. They never decide visibility.

**Tech Stack:** Python 3 + FastAPI + SQLite + FastMCP (pytest). React + Vite (vitest). Expo / React Native (jest).

**Spec:** `docs/superpowers/specs/2026-10-12-probe-tasks-design.md`

## Global Constraints

- **Role constant and token file.** Role constant `remoteauth.PROBE = "probe"`. Token file `.eyeball/probe_token`, created by `remoteauth.load_or_create_token(eyeball_dir, remoteauth.PROBE_TOKEN_FILE)`.
- **`eyeball serve --probe`.**
  - With a loopback host it exits 1 with `--probe needs a non-loopback --host; loopback has no remote login`.
  - A probe token equal to the owner or tester token is a clean error that names `.eyeball/probe_token`.
  - Without the flag, the file is never read.
- **Login line.** `probe login:         http://{shown_host}:{port}/login?token={probe_token}`. The label is padded to line up with `tester login:`.
- **Probe role permissions.** The probe role passes the **same** `tester_may` check and gets the **same** refusal as the tester: 403 with body `not available with the tester token` for HTTP, close 1008 for websockets.
- **Verdict actors.** `store.PROBE = "probe"`, and `set_verdict` accepts `HUMAN`, `TESTER` or `PROBE`. A verdict from the probe role is stored with `verdict_by = "probe"`.
- **`kind` column.** `tasks.kind TEXT NOT NULL DEFAULT 'check'`, with index `idx_tasks_kind`, at schema `user_version` **7**. `store.KINDS = ("check", "probe")`.
- **Hiding probes from the tester.** For the tester role only, a probe is missing from every route:
  - the list and its counts;
  - the events tasks fingerprint;
  - verdict, preview source and the preview origin, which return 404 with the same body as a missing task (`no eyeball task with id N`).
- **Screener refusal.** A screening batch that contains a probe is refused with 400 `probe tasks are run by a person, not the screener`. Both the API route and `Screener.start_batch` check this.
- **MCP.** `kind` is typed `Literal["check", "probe"]`, so the boundary validates it strictly.
- **Clients.** A missing `kind` counts as `check`. Web and mobile treat the `probe` role as restricted exactly like `tester`.
- **Commits.** Every commit ends with the `Co-Authored-By` trailer of the model that wrote it.

## Review Focus

1. **A tester reaching a probe some other way.** Look for a task-bearing route that leaks a probe to a tester: a verdict by guessing the id, the preview origin, the events stream, or counts. Pinned in Task 3 with one test per route.
2. **The probe token's rights.** It must have exactly the tester's rights, no more. Pinned in Task 2 (a route-walk comparing the probe and tester allow sets) and Task 5 (owner-only controls hidden for `probe`).
3. **The screener receiving a probe.** A batch with a probe must be refused at the API even with a fake screener, and refused inside `Screener.start_batch`. Pinned in Task 3.
4. **A pre-migration database.** All rows become `check`, nothing becomes a probe. Pinned in Task 1.
5. **An agent passing `kind="Probe"` or `kind="hack"`.** It must be refused at the MCP boundary. Pinned in Task 4.

---

### Task 1: Store — `kind`, schema v7, probe visibility, PROBE actor

**Files:**
- Modify: `src/eyeball/store.py`
- Create: `tests/test_store_kind.py`
- Modify: any test that asserts `user_version == 6` or the exact column set (`tests/test_store_schema.py`, `tests/test_migration.py`, `tests/test_store_role.py`). Make the additive change, or use `store._SCHEMA_VERSION`.

**Interfaces (produced):**
- `store.KINDS = ("check", "probe")`, `store.CHECK = "check"`, `store.PROBE_KIND = "probe"`.
- `store.PROBE = "probe"` (the verdict actor).
- `create_task(..., kind: str = "check")`. `kind` is in `_EDITABLE`.
- `list_tasks(..., kind: str | None = None, include_probes: bool = True)`.
- `counts(conn, include_probes: bool = True)`.
- `change_token(conn, include_probes: bool = True)`.
- `require_visible(conn, task_id: int, include_probes: bool) -> dict`. It returns the task, or raises `NotFound(f"no eyeball task with id {task_id}")` when the task is a probe and `include_probes` is False.
- `probe_ids(conn, task_ids: list[int]) -> list[int]`. It returns the ids among `task_ids` whose kind is `probe`, in ascending order.

- [ ] **Step 1: Write the failing tests** (`tests/test_store_kind.py`)

```python
import sqlite3

import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError


def _task(conn, **kw):
    return store.create_task(conn, title="t", path="/x", what_to_check="look", **kw)


def test_new_task_is_a_check(conn):
    assert _task(conn)["kind"] == "check"


def test_create_and_update_kind(conn):
    tid = _task(conn, kind="probe")["id"]
    assert store.get_task(conn, tid)["kind"] == "probe"
    assert store.update_task(conn, tid, kind="check")["kind"] == "check"


@pytest.mark.parametrize("bad", ["Probe", "hack", "", None, 1])
def test_kind_is_refused_unless_known(conn, bad):
    with pytest.raises(ValidationError):
        _task(conn, kind=bad)


def test_reads_can_leave_probes_out(conn):
    check = _task(conn)["id"]
    probe = _task(conn, kind="probe")["id"]
    assert {t["id"] for t in store.list_tasks(conn)} == {check, probe}
    assert [t["id"] for t in store.list_tasks(conn, include_probes=False)] == [check]
    assert [t["id"] for t in store.list_tasks(conn, kind="probe")] == [probe]
    assert store.counts(conn)["pending"] == 2
    assert store.counts(conn, include_probes=False)["pending"] == 1


def test_change_token_ignores_probes_when_asked(conn):
    _task(conn)
    before = store.change_token(conn, include_probes=False)
    _task(conn, kind="probe")
    assert store.change_token(conn, include_probes=False) == before
    assert store.change_token(conn) != before


def test_require_visible_hides_a_probe_like_a_missing_task(conn):
    probe = _task(conn, kind="probe")["id"]
    assert store.require_visible(conn, probe, include_probes=True)["id"] == probe
    with pytest.raises(NotFound) as hidden:
        store.require_visible(conn, probe, include_probes=False)
    with pytest.raises(NotFound) as missing:
        store.get_task(conn, 9999)
    assert str(hidden.value) == f"no eyeball task with id {probe}"
    assert str(missing.value) == "no eyeball task with id 9999"


def test_probe_ids(conn):
    a = _task(conn)["id"]
    b = _task(conn, kind="probe")["id"]
    assert store.probe_ids(conn, [a, b]) == [b]
    assert store.probe_ids(conn, [a]) == []


def test_probe_actor_is_recorded(conn):
    tid = _task(conn, kind="probe")["id"]
    assert store.set_verdict(conn, tid, "pass", actor=store.PROBE)["verdict_by"] == "probe"


def test_migration_from_v6_makes_every_row_a_check(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        tid = _task(c)["id"]
    finally:
        c.close()
    raw = sqlite3.connect(db_path)
    raw.execute("DROP INDEX idx_tasks_kind")
    raw.execute("ALTER TABLE tasks DROP COLUMN kind")
    raw.execute("PRAGMA user_version = 6")
    raw.commit()
    raw.close()
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 7
        assert store.get_task(c, tid)["kind"] == "check"
    finally:
        c.close()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_store_kind.py -q`
Expected: FAIL (`KeyError: 'kind'`, or an unexpected keyword).

- [ ] **Step 3: Implement in `src/eyeball/store.py`**

1. Set `_SCHEMA_VERSION = 7`. In `_migrate`, after the `version < 6` block:

```python
        if version < 7:
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "kind" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'check'"
                )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_kind ON tasks(kind)")
```

2. Add the constants near `PRIORITIES`, and `PROBE` next to `TESTER`:

```python
CHECK = "check"
PROBE_KIND = "probe"
KINDS = (CHECK, PROBE_KIND)
```

```python
# A person on the probe token: the tester's rights plus probe tasks. Still a
# human, recorded apart so the owner can tell whose sign-off a verdict is.
PROBE = "probe"
```

3. Add a validator next to `_clean_role`:

```python
def _require_kind(value: object) -> str:
    if value not in KINDS:
        raise ValidationError(f'kind must be "check" or "probe", got {value!r}')
    return value
```

4. `create_task(..., kind: str = CHECK)`: compute `kind = _require_kind(kind)` and add `kind` to the INSERT columns and values.
5. Set `_EDITABLE` to the current tuple plus `"kind"`. In `update_task`'s loop, add `elif key == "kind": value = _require_kind(value)`.
6. `list_tasks(..., kind: str | None = None, include_probes: bool = True)`. After the `paid` filter:

```python
    if kind is not None:
        where.append("kind = ?")
        params.append(_require_kind(kind))
    if not include_probes:
        where.append("kind != ?")
        params.append(PROBE_KIND)
```

7. `counts` and `change_token` gain `include_probes: bool = True`. Both add `WHERE kind != 'probe'` when it is False:

```python
def counts(conn: sqlite3.Connection, include_probes: bool = True) -> dict:
    out = {s: 0 for s in STATUSES}
    where = "" if include_probes else f" WHERE kind != '{PROBE_KIND}'"
    for row in conn.execute(f"SELECT status, count(*) AS n FROM tasks{where} GROUP BY status"):
        out[row["status"]] = row["n"]
    return out


def change_token(conn: sqlite3.Connection, include_probes: bool = True) -> str:
    """Cheap fingerprint of table state, for cross-process change detection.

    Without probes, a probe being filed or edited moves nothing — the
    restricted tester's stream must not even learn that one changed."""
    where = "" if include_probes else f" WHERE kind != '{PROBE_KIND}'"
    row = conn.execute(
        f"SELECT count(*) AS n, coalesce(max(updated_at), '') AS m FROM tasks{where}"
    ).fetchone()
    return f"{row['n']}:{row['m']}"
```

8. Add the visibility helpers after `get_task`:

```python
def require_visible(conn: sqlite3.Connection, task_id: int, include_probes: bool) -> dict:
    """The task, or the same NotFound a missing id gets when it is a probe
    the caller may not see — so the answer gives nothing away."""
    task = get_task(conn, task_id)
    if not include_probes and task["kind"] == PROBE_KIND:
        raise NotFound(f"no eyeball task with id {task_id}")
    return task


def probe_ids(conn: sqlite3.Connection, task_ids: list[int]) -> list[int]:
    if not task_ids:
        return []
    marks = ",".join("?" * len(task_ids))
    rows = conn.execute(
        f"SELECT id FROM tasks WHERE kind = ? AND id IN ({marks}) ORDER BY id",
        [PROBE_KIND, *task_ids],
    )
    return [r["id"] for r in rows]
```

9. In `set_verdict`, the actor check becomes `if actor not in (HUMAN, TESTER, PROBE):`. Keep the refusal message, but name all three if it lists them.

- [ ] **Step 4: Run the store tests and the full suite**

Run: `.venv/bin/pytest tests/test_store_kind.py -q && .venv/bin/pytest -q`
Expected: PASS. Before you started there were 850 passing; four pre-existing ResourceWarning lines at exit are known. Fix only the schema or column assertions named under Files.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/
git commit -m "feat(store): tasks.kind (schema v7), probe-free reads, PROBE verdict actor"
```

---

### Task 2: The probe token — middleware, CLI, app wiring

**Files:**
- Modify: `src/eyeball/remoteauth.py`, `src/eyeball/cli.py`, `src/eyeball/api.py` (`create_app` signature only), `src/eyeball/preview_app.py` (`create_preview_app` signature only)
- Test: `tests/test_remoteauth.py`, `tests/test_cli.py`, `tests/test_tester_access.py`

**Interfaces (produced):**
- `remoteauth.PROBE = "probe"` and `remoteauth.PROBE_TOKEN_FILE = "probe_token"`.
- `remoteauth.RESTRICTED = frozenset({TESTER, PROBE})`.
- `RemoteAuthMiddleware(app, token, tester_token=None, probe_token=None)`.
- `api.create_app(..., probe_token: str | None = None)` and `preview_app.create_preview_app(..., probe_token: str | None = None)`. Both pass the token to the middleware.
- `cli._probe_token_for(host, eyeball_dir, enabled) -> str | None`.
- `cli._login_lines(shown_host, port, remote_token, tester_token, probe_token=None)`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_tester_access.py`:
- add `probe_token="probe-tok"` to `_app(...)`;
- add these tests, which reuse the module's `_registered`, `SAMPLE`, the allowed/refused tables, `_client` and `remoteauth`:

```python
def test_the_restricted_roles_are_exactly_tester_and_probe():
    # The middleware applies one predicate to both restricted roles; the
    # per-route tests below pin that the probe token is refused wherever
    # the tester is.
    assert remoteauth.RESTRICTED == {remoteauth.TESTER, remoteauth.PROBE}


@pytest.mark.parametrize("method,path", sorted(TESTER_ALLOWED))
def test_probe_token_reaches_what_the_tester_reaches(eyeball_dir, stub, method, path):
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    r = client.request(method, path.format(**SAMPLE))
    assert r.status_code != 403 or r.text != "not available with the tester token"


@pytest.mark.parametrize("method,path", sorted(TESTER_REFUSED))
def test_probe_token_is_refused_where_the_tester_is(eyeball_dir, stub, method, path):
    if method == "WS":
        pytest.skip("websocket refusal covered below")
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    r = client.request(method, path.format(**SAMPLE))
    assert r.status_code == 403
    assert r.text == "not available with the tester token"


def test_probe_terminal_socket_is_closed(eyeball_dir, stub):
    from starlette.websockets import WebSocketDisconnect
    client = _client(_app(eyeball_dir, stub), "probe-tok")
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/api/terminal/ws"):
            pass
    assert closed.value.code == 1008


def test_probe_config_reports_its_role(eyeball_dir, stub):
    r = _client(_app(eyeball_dir, stub), "probe-tok").get("/api/config")
    assert r.json()["role"] == "probe"
    assert r.json()["terminal"] is False
```

The module's route tables are `TESTER_ALLOWED` and `TESTER_REFUSED`; if an allowed route needs a body or a running service to answer, accept any status except the tester refusal (the test already does). If its websocket refusal test uses a different helper, mirror that test instead.

In `tests/test_remoteauth.py`, following the existing tester tests:
- the probe token resolves to role `probe`;
- the owner match still wins;
- `/login?token=probe-tok` sets the cookie to the probe token;
- `RemoteAuthMiddleware(app, "a", tester_token="b", probe_token="a")` and `(..., probe_token="b")` both raise `ValueError`;
- `probe_token=""` raises.

In `tests/test_cli.py`, following the existing `--tester` tests:
- `--probe` with a loopback host exits 1 with the constraint's message, before any side effect;
- `_probe_token_for` returns None when disabled, and does not read the file;
- `_login_lines(..., probe_token="p")` includes the `probe login:` line.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_tester_access.py tests/test_remoteauth.py tests/test_cli.py -q`
Expected: FAIL (unexpected keyword `probe_token`, or a missing attribute).

- [ ] **Step 3: Implement**

`src/eyeball/remoteauth.py`:
- Add `PROBE_TOKEN_FILE = "probe_token"`, `PROBE = "probe"` and `RESTRICTED = frozenset({TESTER, PROBE})` beside the tester constants. Update the module docstring sentence about the tester token to mention the probe token as a second restricted role with the same allowlist.
- In `__init__`, add the parameter `probe_token: str | None = None`. Validate it like `tester_token`: non-empty, and different from both `token` and `tester_token`. Raise `ValueError("the probe token must be non-empty and differ from the owner and tester tokens")`. Store `self.probe_token` and `self._probe_bytes`.
- In `_role_for`, after the tester comparison, add the same `secrets.compare_digest` comparison against `self._probe_bytes`, returning `PROBE`. The owner comparison stays first.
- In `__call__`, the restricted check becomes `if role in RESTRICTED and not tester_may(...)`, with the same refusal.
- In `_login`, pick the token by role: `{OWNER: self.token, TESTER: self.tester_token, PROBE: self.probe_token}[role]`.

`src/eyeball/api.py` and `src/eyeball/preview_app.py`: add the keyword `probe_token: str | None = None` to the factory and pass it to `RemoteAuthMiddleware` beside `tester_token`.

`src/eyeball/cli.py`:
- Add a `--probe` flag beside `--tester`, with help text: `also accept the restricted probe token (.eyeball/probe_token): everything the tester token allows, plus probe tasks (needs a non-loopback --host)`.
- Add the early loopback refusal beside the tester one, with the constraint's message.
- Add `_probe_token_for`, modelled on `_tester_token_for`. It refuses when the token equals the remote token or, when `--tester` is on, the tester token. The error message names `.eyeball/probe_token`.
- Pass `probe_token` to `create_app` and `create_preview_app`.
- `_login_lines` gains `probe_token=None` and appends `probe login:         http://{shown_host}:{port}/login?token={probe_token}`.

- [ ] **Step 4: Run the suites**

Run: `.venv/bin/pytest tests/test_tester_access.py tests/test_remoteauth.py tests/test_cli.py -q && .venv/bin/pytest -q`
Expected: PASS. `test_probe_config_reports_its_role` may still fail on `terminal` until Task 3 makes config role-shaped for every restricted role. If so, mark that single assertion `xfail(strict=True)`, with reason "Task 3 shapes config for the probe role", and say so in your report.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/remoteauth.py src/eyeball/cli.py src/eyeball/api.py src/eyeball/preview_app.py tests/
git commit -m "feat(auth): probe token — a third role held to the tester allowlist"
```

---

### Task 3: API — restricted shaping, probes hidden from testers, screener refusal

**Files:**
- Modify: `src/eyeball/api.py`, `src/eyeball/preview_app.py`, `src/eyeball/screener.py`
- Create: `tests/test_probe_visibility.py`
- Modify: `tests/test_tester_access.py` (remove the Task 2 `xfail`, if one was added)

**Interfaces:**
- Consumes: Task 1's `include_probes`, `require_visible`, `probe_ids` and `store.PROBE`; Task 2's `remoteauth.PROBE` and `RESTRICTED`.
- Produces:
  - in `create_app`, the helpers `is_restricted(request) -> bool` (tester or probe) and `can_see_probes(request) -> bool` (owner or probe);
  - `screener.PROBE_REFUSAL = "probe tasks are run by a person, not the screener"`.

- [ ] **Step 1: Write the failing tests** (`tests/test_probe_visibility.py`)

```python
import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, preview_app, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def ids(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        check = store.create_task(conn, title="c", path="/c", what_to_check="w")["id"]
        probe = store.create_task(
            conn, title="p", path="/p", what_to_check="w", kind="probe",
            html="<!doctype html><title>p</title>",
        )["id"]
    finally:
        conn.close()
    return check, probe


def _client(app, token):
    c = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


def _dashboard(eyeball_dir, token):
    return _client(api.create_app(
        eyeball_dir, remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok",
    ), token)


def test_tester_list_and_counts_leave_probes_out(eyeball_dir, ids):
    check, probe = ids
    body = _dashboard(eyeball_dir, "tester-tok").get("/api/tasks").json()
    assert [t["id"] for t in body["tasks"]] == [check]
    assert body["counts"]["pending"] == 1


@pytest.mark.parametrize("token", ["owner-tok", "probe-tok"])
def test_owner_and_probe_see_probes(eyeball_dir, ids, token):
    check, probe = ids
    body = _dashboard(eyeball_dir, token).get("/api/tasks").json()
    assert {t["id"] for t in body["tasks"]} == {check, probe}
    assert body["counts"]["pending"] == 2


def test_tester_verdict_on_a_probe_looks_like_a_missing_task(eyeball_dir, ids):
    _, probe = ids
    client = _dashboard(eyeball_dir, "tester-tok")
    hidden = client.post(f"/api/tasks/{probe}/verdict", json={"verdict": "pass"})
    missing = client.post("/api/tasks/9999/verdict", json={"verdict": "pass"})
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["detail"] == f"no eyeball task with id {probe}"
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        assert store.get_task(conn, probe)["status"] == "pending"
    finally:
        conn.close()


def test_tester_preview_source_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    r = _dashboard(eyeball_dir, "tester-tok").get(f"/api/tasks/{probe}/preview/1")
    assert r.status_code == 404


def test_tester_preview_origin_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    app = preview_app.create_preview_app(
        eyeball_dir, remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok",
    )
    assert _client(app, "tester-tok").get(f"/p/{probe}").status_code == 404
    assert _client(app, "probe-tok").get(f"/p/{probe}").status_code == 200


def test_probe_verdict_is_attributed(eyeball_dir, ids):
    _, probe = ids
    r = _dashboard(eyeball_dir, "probe-tok").post(f"/api/tasks/{probe}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["verdict_by"] == "probe"


def test_screening_batch_with_a_probe_is_refused(eyeball_dir, ids):
    check, probe = ids
    r = _client(api.create_app(eyeball_dir), "unused").post(
        "/api/screenings", json={"task_ids": [check, probe]},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "probe tasks are run by a person, not the screener"
```

Adapt `create_preview_app`'s positional arguments to its real signature, which may need ports. Copy how `tests/test_preview_app.py` builds it. For the screening test, a loopback `TestClient` with no tokens is the owner. If `create_app` needs a screener to accept `/api/screenings`, pass a minimal fake whose `start_batch` fails the test if it is called (copy `FakeScreener` from `tests/test_api_screener.py`), so the test proves the refusal happens **before** the screener.

Add these to `tests/test_screener.py`:
- `Screener.start_batch([probe_id])` raises `ValidationError` with `PROBE_REFUSAL`, and no batch row is created.

Add an events test, `test_tester_event_stream_ignores_probes`:
- drive `api._event_stream` directly, as the existing events tests do, with `include_probes=False`;
- file a probe between ticks;
- assert that no new tasks frame is emitted.

Copy the existing events test's pattern from `tests/test_events.py`.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_probe_visibility.py -q`
Expected: FAIL

- [ ] **Step 3: Implement**

In `src/eyeball/api.py`, inside `create_app`:

```python
    def is_restricted(request: Request) -> bool:
        return remoteauth.role_of(request.scope) in remoteauth.RESTRICTED

    def can_see_probes(request: Request) -> bool:
        return remoteauth.role_of(request.scope) != remoteauth.TESTER
```

- Replace **every** existing `is_tester(request)` call used for response shaping with `is_restricted(request)`: config, events, services, logs, screener and the invalid-services message. Remove `is_tester` once it has no callers.
- `list_tasks` route: add `request: Request` and pass `include_probes=can_see_probes(request)` to both `store.list_tasks` and `store.counts`.
- `set_verdict` route:
  - call `store.require_visible(conn, task_id, can_see_probes(request))` first;
  - the actor becomes `{remoteauth.TESTER: store.TESTER, remoteauth.PROBE: store.PROBE}.get(remoteauth.role_of(request.scope), store.HUMAN)`.
- `get_preview_source`: add `request: Request` and call `store.require_visible(conn, task_id, can_see_probes(request))` before `get_preview`.
- `events`: pass `include_probes=can_see_probes(request)` into `_event_stream`. `_event_stream` gains the keyword `include_probes: bool = True` and calls `store.change_token(conn, include_probes=include_probes)`.
- `start_screenings`: before `screener.start_batch`, open a connection and `if store.probe_ids(conn, body.task_ids): raise ValidationError(screener_mod.PROBE_REFUSAL)`. Use whatever name the module already imports `screener` under. If it doesn't import the module, define the message as a module constant shared by `api.py` and `screener.py` (put it in `screener.py`, import it in `api.py`).

In `src/eyeball/screener.py`:
- add the module constant `PROBE_REFUSAL = "probe tasks are run by a person, not the screener"`;
- in `start_batch`, after the running-batch conflict check and before `store.create_batch`, inside the existing connection: `if store.probe_ids(conn, task_ids): raise ValidationError(PROBE_REFUSAL)`.

In `src/eyeball/preview_app.py`:
- `_render(task_id, version)` gains a `request` parameter, and both `/p/...` routes pass it;
- before `get_preview`, add `store.require_visible(conn, task_id, remoteauth.role_of(request.scope) != remoteauth.TESTER)`;
- the preview app's existing `NotFound` handler turns the result into a 404.

- [ ] **Step 4: Run the suites**

Run: `.venv/bin/pytest tests/test_probe_visibility.py tests/test_screener.py tests/test_events.py tests/test_tester_access.py -q && .venv/bin/pytest -q`
Expected: PASS, including Task 2's `test_probe_config_reports_its_role` without `xfail`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py src/eyeball/preview_app.py src/eyeball/screener.py tests/
git commit -m "feat(api): probes hidden from the tester on every route; probe role shaped like tester; screener refuses probes"
```

---

### Task 4: MCP `kind`, agent skill, README

**Files:**
- Modify: `src/eyeball/mcp_server.py`, `src/eyeball/install/SKILL.md`, `README.md`
- Test: `tests/test_mcp_server.py`

**Interfaces:** consumes `store.create_task(kind=)`, `update_task(kind=)` and `list_tasks(kind=)` from Task 1.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_mcp_server.py`)

```python
def test_kind_flows_through_create_update_and_list(tools):
    impls, project = tools
    probe = impls["create_eyeball"](project, "p", "/x", "look", kind="probe")
    check = impls["create_eyeball"](project, "c", "/x", "look")
    assert probe["kind"] == "probe" and check["kind"] == "check"
    assert [t["id"] for t in impls["list_eyeballs"](project, kind="probe")] == [probe["id"]]
    assert impls["update_eyeball"](project, check["id"], kind="probe")["kind"] == "probe"


def test_kind_is_strict_through_the_real_mcp_path(project):
    import asyncio
    from fastmcp import Client

    async def go():
        async with Client(mcp_server.build_server(project)) as client:
            for bad in ("Probe", "hack"):
                with pytest.raises(Exception):
                    await client.call_tool("create_eyeball", {
                        "title": "t", "what_to_check": "w", "path": "/x", "kind": bad,
                    })
            ok = await client.call_tool("create_eyeball", {
                "title": "t", "what_to_check": "w", "path": "/x", "kind": "probe",
            })
            return ok

    asyncio.run(go())
    conn = store.connect(config.db_path(project / ".eyeball"))
    try:
        assert [t["kind"] for t in store.list_tasks(conn)] == ["probe"]
    finally:
        conn.close()
```

Mirror how the existing `test_paid_is_strict_through_the_real_mcp_path` gets results out of `Client`, and match its exception type if it uses a specific one.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_mcp_server.py -q -k kind`
Expected: FAIL

- [ ] **Step 3: Implement**

`src/eyeball/mcp_server.py`:
- `create_eyeball(..., kind: str = "check")` passes `kind=kind` to the store.
- `list_eyeballs(..., kind: str | None = None)` passes it through.
- The exposed tools take `kind: Literal["check", "probe"] = "check"` (create), `kind: Literal["check", "probe"] | None = None` (update and list). The update tool includes `"kind": kind` in its filtered dict.
- `create_eyeball_tool` docstring, after `paid:`:

```
        kind: "probe" for a task that steps around the UI — e.g. a request
              run from the browser's developer console — to confirm the
              backend refuses what the frontend never shows. A person runs
              it in a desktop browser; the screener never does. Default
              "check".
```

`src/eyeball/install/SKILL.md`: a new `### Probe tasks` subsection after "Paid tiers":

````markdown
### Probe tasks

Some rules live only in the backend: the UI hides the admin link, but the
admin API must still answer a guest with 403. When you change such a rule,
or notice one the UI never exercises, file a **probe** — `kind="probe"`,
one rule per task, with `role` (and `paid`) set to who the probe runs as.

Write it in the same markdown shape, with the exact request in a code
block for the human to paste into the developer console:

```markdown
1. Sign in as a guest and open `/`.
2. Open the developer console and run:

   ```js
   await fetch('/api/admin/users').then(r => r.status)
   ```

**It prints `403`, and the response carries no user data.**
```

- Probes run against the human's **local dev server** only. Never against
  production, real customer data, or third-party systems.
- Nothing destructive: read requests, or writes against throwaway records
  the steps themselves create.
- A probe is not a substitute for a test. If the rule can be covered by an
  automated backend test, write the test too; the probe is a human
  confirming it end to end in a real browser session.
- Only the owner and the probe token see probes; the screener never runs
  them.
````

Add `kind?` to the `create_eyeball` and `list_eyeballs` quick-reference rows.

`README.md`, next to the tester-token section, a short "Probe token" subsection:
- `eyeball serve --host 0.0.0.0 --probe`;
- the probe token has the tester's rights and also sees probe tasks;
- the tester token never receives probes;
- probes are human-only (the screener refuses them);
- rotate the token by deleting `.eyeball/probe_token` and restarting.

- [ ] **Step 4: Run the suites**

Run: `.venv/bin/pytest tests/test_mcp_server.py tests/test_install.py -q && .venv/bin/pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/mcp_server.py src/eyeball/install/SKILL.md README.md tests/test_mcp_server.py
git commit -m "feat(mcp,skill): kind=probe for backend-gate probes; probe token docs"
```

---

### Task 5: Web — probe role restricted, probe tag and line, no screener checkbox

**Files:**
- Modify: `web/src/types.ts`, `web/src/App.tsx`, `web/src/components/QueueRail.tsx`, `web/src/components/VerdictPanel.tsx`, `web/src/styles.css`
- Test: `web/src/components/QueueRail.test.tsx`, `web/src/components/VerdictPanel.test.tsx`

- [ ] **Step 1: Write the failing tests**

In `QueueRail.test.tsx`, reusing `task()`, `counts` and `IDLE`:

```tsx
describe('QueueRail probes', () => {
  it('tags a probe row and gives it no screener checkbox', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, kind: 'probe' }), task({ id: 2 })]} counts={counts}
        selectedId={1} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.role-tag--probe')?.textContent).toBe('probe')
    expect(view.container.querySelector('[aria-label="select task 1"]')).toBeNull()
    expect(view.container.querySelector('[aria-label="select task 2"]')).not.toBeNull()
  })
})
```

In `VerdictPanel.test.tsx`:

```tsx
  it('tells the human a probe runs in a desktop browser console', () => {
    render(
      <VerdictPanel task={mk({ kind: 'probe' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.getByText('Probe — run it in a desktop browser’s developer console')).toBeTruthy()
  })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npx vitest run src/components/QueueRail.test.tsx src/components/VerdictPanel.test.tsx`
Expected: FAIL

- [ ] **Step 3: Implement**

- **`types.ts`.** `Task` gains `/** "probe" steps around the UI to check a backend gate; absent from older servers (a check). */ kind?: 'check' | 'probe'`. `Config.role` becomes `'owner' | 'tester' | 'probe'`.
- **`App.tsx`.** `const isTester = config?.role === 'tester'` becomes:

  ```ts
  // Both restricted tokens get the same reduced dashboard; only the owner
  // sees host controls. Probe visibility is decided by the server.
  const isTester = config?.role === 'tester' || config?.role === 'probe'
  ```

  Keep the name `isTester` to avoid churn, or rename it to `isRestricted` at every use.
- **`QueueRail.tsx`.**
  - `pendingIds` (the screener's selectable set) becomes `zones.pending.filter(t => t.kind !== 'probe').map(t => t.id)`.
  - In `Pages`, the per-task checkbox renders only when `selection && onToggle && task.kind !== 'probe'`.
  - The per-page checkbox and its `ids` use only non-probe ids. A page whose tasks are all probes renders no page checkbox.
  - After the paid tag:

    ```tsx
    {task.kind === 'probe' && <span className="role-tag role-tag--probe">probe</span>}
    ```

- **`VerdictPanel.tsx`.** After the paid line:

  ```tsx
  {task.kind === 'probe' && (
    <p className="verdict-role">Probe — run it in a desktop browser’s developer console</p>
  )}
  ```

- **`styles.css`.** After `.role-tag--paid`:

  ```css
  .role-tag--probe { color: var(--fail-strong); border-color: var(--fail-edge); }
  ```

- [ ] **Step 4: Run the web suite, the type check and the build**

Run: `cd web && npx vitest run && npx tsc -b && npm run build`
Expected: PASS. The suite was 285 before you started.

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): probe tag and console line; probe token gets the restricted dashboard"
```

---

### Task 6: Mobile — probe role, tag and pane line

**Files:**
- Modify: `mobile/src/types.ts`, `mobile/src/api.ts`, `mobile/src/api.test.ts`, `mobile/app/queue.tsx`, `mobile/src/CheckPane.tsx`

- [ ] **Step 1: Write the failing test** (append to `mobile/src/api.test.ts`)

```ts
describe('roleOf with the probe token', () => {
  it('reads the probe role and still treats unknown values as owner', () => {
    expect(roleOf({ role: 'probe' })).toBe('probe');
    expect(roleOf({ role: 'tester' })).toBe('tester');
    expect(roleOf({ role: 'root' })).toBe('owner');
  });
});
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd mobile && npx jest src/api.test.ts`
Expected: FAIL

- [ ] **Step 3: Implement**

- **`types.ts`.** `Role` becomes `'owner' | 'tester' | 'probe'`. `Task` gains `/** "probe" checks a backend gate from a computer's dev console; absent counts as a check. */ kind?: 'check' | 'probe';`.
- **`api.ts` `roleOf`.** It returns `'tester'` or `'probe'` when the config says so, and `'owner'` otherwise. Update its comment.
- **`app/queue.tsx`.**
  - The header pill shows for both restricted roles: `{role !== 'owner' && (<Text …>{role}</Text>)}`.
  - Rows get a tag after the paid tag:

    ```tsx
    {item.kind === 'probe' ? (
      <Text style={[styles.roleTag, { color: colors.fail, borderColor: colors.fail }]}>probe</Text>
    ) : null}
    ```

- **`src/CheckPane.tsx`.** Under the meta line:

  ```tsx
  {task.kind === 'probe' && (
    <Text style={[styles.meta, { color: colors.fail }]}>Probe — run it on a computer, then record the verdict here.</Text>
  )}
  ```

  If `Task` in CheckPane comes from `findTask`, it already carries `kind`.

- [ ] **Step 4: Run the mobile suite and the type check**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: PASS. The suite was 68 before you started. JS only: do not touch `app.json` or dependencies.

- [ ] **Step 5: Commit**

```bash
git add mobile/src mobile/app/queue.tsx
git commit -m "feat(mobile): probe role pill, probe tag and pane line"
```

---

## After the last task

- The controller runs a browser check against a scratch server started with `--host 0.0.0.0 --tester --probe`:
  - the owner sees a filed probe;
  - the probe token sees it;
  - the tester token sees neither the probe nor a count that includes it.
- The controller files eyeball checks with feature `probe-tasks`.
- Update the spec's `Status:` to `implemented`.
