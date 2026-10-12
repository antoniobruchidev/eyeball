# Per-role eyeball tasks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:**
- Each eyeball task carries at most one app role, plus a `paid` flag for checks that concern a paid tier.
- Agents file one task per role, and one per tier where behaviour differs.
- The web dashboard and eyeball mobile show a role picker and an `All · Free · Paid` filter above the queue.

**Architecture:**
- A `roles` list in `.eyeball/config.json` declares the app's roles.
- A nullable `tasks.role` column (schema v6) records each task's role; NULL means "any role".
- The MCP layer validates a given role against the declared list and stores the declared spelling. The store itself never reads config.
- The web and mobile clients filter the task list they already fetch, using small pure helpers (`roles.ts`), and remember the picked role locally.

**Tech Stack:** Python 3 + FastAPI + SQLite + FastMCP (pytest). React + Vite (vitest + Testing Library). Expo / React Native (jest-expo).

**Spec:** `docs/superpowers/specs/2026-10-12-per-role-tasks-design.md`

## Global Constraints

- **The `roles` config key**
  - Declared in `.eyeball/config.json` as a JSON array of strings. It defaults to `[]`, and an empty list means the feature is off.
  - Each role is trimmed, non-empty, and at most **32** characters.
  - Duplicates are refused ignoring case (`Admin` and `admin` conflict).
  - Order is kept as given.
  - A malformed `roles` in the file loads as `[]`.
- **Storage**
  - Column `tasks.role TEXT`, where NULL means "any role". Index `idx_tasks_role`.
  - Schema `user_version` goes to **6**.
- **MCP**
  - A role is matched against the declared roles ignoring case and surrounding whitespace, and stored with the **declared spelling**.
  - Unknown role error: `unknown role '<given>' — declared roles: a, b, c`.
  - No roles declared: `this project declares no roles — add "roles" to .eyeball/config.json first`.
  - On `update_eyeball`, `role=""` clears the role.
- **`list_eyeballs(role=…)`** is an **exact** match. Role-less tasks are not included.
- **Picker rule (web and mobile)**
  - A pick of `null` means **All**.
  - Picking a role shows the tasks with that role **plus** the role-less ones.
  - The picker shows the declared roles first, then any undeclared role still found on a listed task, marked undeclared.
  - No picker roles means no picker.
  - A saved pick that is no longer offered falls back to All.
- **Remembered pick**
  - Web: `localStorage` key `eyeball.rolePick`, with every access wrapped in try/catch.
  - Mobile: `expo-secure-store`, keyed per connection by `pickKey(conn)`.
- **Who sees what**
  - The tester role sees `roles` in `/api/config` and sees the picker.
  - `PUT /api/config` stays owner-only. That is already enforced by the tester allowlist; do not change `remoteauth.py`.
- **Paid flag**
  - Stored as `tasks.paid INTEGER NOT NULL DEFAULT 0`, added in the same v6 migration. It is exposed as a JSON boolean and defaults to `false`.
  - Only a real `bool` is accepted. `0`, `1` and `"true"` are refused.
  - It needs no declaring in config.
  - `false` means the check needs no paid account.
- **Tier filter (web and mobile)**
  - Chips `All · Free · Paid` after the role chips. A pick of `null` is All.
  - Free shows `paid !== true`, so a missing `paid` from an older server counts as free. Paid shows `paid === true`.
  - It combines with the role pick, and the role chip counts are computed inside the tier pick.
  - It renders only when some listed task has `paid === true`. Otherwise it is treated as All.
  - The pick is remembered: web `localStorage` key `eyeball.tierPick`; mobile `pickKey(conn) + '.tier'`.
- **Screener:** a paid task's block has the line `tier: paid`. The screener never buys, upgrades, starts a trial or enters payment details.
- **Mobile delivery:** JS only, no native or `app.json` changes.
- **Commits:** every commit message ends with the `Co-Authored-By` trailer for the model that wrote it.

## Review Focus

1. **A saved web or mobile pick for a role the owner later removed.** Expect All, not an empty queue. Pinned by the `resolvePick` tests in Tasks 5 and 8.
2. **A verdict given while a role is picked.** Auto-advance must stay inside that role's view and never jump to another role's task. Pinned in Task 5 (`nextAfterVerdict` on a `visible` view) and Task 8 (`nextAfter` on a filtered list).
3. **An agent passing `Admin ` when `admin` is declared.** It must file under `admin` and create no second chip. Pinned in Task 3.
4. **A hand edit that leaves `config.json` with `"roles": ["a", "A"]` or `"roles": "admin"`.** The dashboard must still load, with the feature off. Pinned in Task 1.
5. **A tester trying `PUT /api/config` with `roles`.** Expect 403. Pinned in Task 1.
6. **An agent passing `paid=1` or `paid="true"`.** It must be refused, not stored as truthy. Pinned in Task 2.
7. **A project with no paid tasks.** It must show no tier filter, and a saved `paid` pick must not hide the whole queue. Pinned by the `resolveTier` tests in Tasks 5 and 8.

---

### Task 1: Declared roles in config and `/api/config`

**Files:**
- Modify: `src/eyeball/config.py`
- Modify: `src/eyeball/api.py` (`ConfigBody`, around line 304)
- Test: `tests/test_config.py`, `tests/test_api.py`, `tests/test_tester_access.py`

**Interfaces:**
- Produces:
  - `config.normalize_roles(value: object) -> list[str]`, which raises `ValidationError`;
  - `config.ROLE_MAX = 32`;
  - `config.load(dir)["roles"]`, always a `list[str]`;
  - `GET /api/config` returns `roles`;
  - `PUT /api/config` accepts `roles: list[str]`.

- [ ] **Step 1: Write the failing config tests** (append to `tests/test_config.py`)

```python
def test_roles_default_to_empty(tmp_path):
    assert config.load(tmp_path)["roles"] == []


def test_save_trims_roles_and_keeps_their_order(tmp_path):
    merged = config.save(tmp_path, {"roles": [" guest", "customer ", "admin"]})
    assert merged["roles"] == ["guest", "customer", "admin"]
    assert config.load(tmp_path)["roles"] == ["guest", "customer", "admin"]


def test_a_32_character_role_is_allowed(tmp_path):
    assert config.save(tmp_path, {"roles": ["x" * 32]})["roles"] == ["x" * 32]


@pytest.mark.parametrize(
    "bad",
    ["admin", ["admin", 3], ["  "], ["x" * 33], ["Admin", "admin"]],
)
def test_save_refuses_bad_roles(tmp_path, bad):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"roles": bad})


@pytest.mark.parametrize("stored", ['["a", "A"]', '"admin"', "[1]"])
def test_load_turns_a_malformed_roles_off(tmp_path, stored):
    (tmp_path / "config.json").write_text('{"roles": ' + stored + "}")
    assert config.load(tmp_path)["roles"] == []


def test_loaded_roles_are_a_fresh_list(tmp_path):
    config.load(tmp_path)["roles"].append("leak")
    assert config.load(tmp_path)["roles"] == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_config.py -q`
Expected: FAIL with a `KeyError: 'roles'` or "unknown config keys".

- [ ] **Step 3: Implement in `src/eyeball/config.py`**

Add `"roles": []` to `DEFAULTS`, then add the following after `db_path`:

```python
ROLE_MAX = 32


def normalize_roles(value: object) -> list[str]:
    """The app roles tasks may be filed under, trimmed, in the order given.

    Distinct ignoring case, so `Admin` and `admin` can never both be
    declared — the picker would show two chips for one role.
    """
    if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
        raise ValidationError("roles must be a list of strings")
    roles: list[str] = []
    seen: set[str] = set()
    for raw in value:
        role = raw.strip()
        if not role:
            raise ValidationError("roles must not contain an empty name")
        if len(role) > ROLE_MAX:
            raise ValidationError(
                f"role {role!r} is longer than {ROLE_MAX} characters"
            )
        if role.casefold() in seen:
            raise ValidationError(f"role {role!r} is declared twice")
        seen.add(role.casefold())
        roles.append(role)
    return roles
```

In `load`, after the `values.update(...)` block, and before `return values`, at function level so it also runs when the file is missing:

```python
    try:
        values["roles"] = normalize_roles(values["roles"])
    except ValidationError:
        # A hand edit gone wrong switches the feature off; it must not take
        # the dashboard down with it.
        values["roles"] = []
```

In `save`, after the `base_url` check:

```python
    if "roles" in values:
        values = {**values, "roles": normalize_roles(values["roles"])}
```

`normalize_roles` always returns a new list, so `DEFAULTS["roles"]` is never aliased.

- [ ] **Step 4: Run the config tests**

Run: `.venv/bin/pytest tests/test_config.py -q`
Expected: PASS

- [ ] **Step 5: Write the failing API tests**

Append to `tests/test_api.py`. It uses the module's `client` fixture. `ValidationError` maps to 400, as in `api.py:561`.

```python
def test_config_reports_and_saves_roles(client):
    assert client.get("/api/config").json()["roles"] == []
    r = client.put("/api/config", json={"roles": ["guest", "admin"]})
    assert r.status_code == 200
    assert r.json()["roles"] == ["guest", "admin"]
    assert client.get("/api/config").json()["roles"] == ["guest", "admin"]


def test_config_refuses_roles_that_differ_only_by_case(client):
    r = client.put("/api/config", json={"roles": ["admin", "Admin"]})
    assert r.status_code == 400
    assert "declared twice" in r.json()["detail"]


def test_an_empty_roles_list_switches_roles_off(client):
    client.put("/api/config", json={"roles": ["guest"]})
    client.put("/api/config", json={"roles": []})
    assert client.get("/api/config").json()["roles"] == []
```

Append to `tests/test_tester_access.py`, which already imports `config` and has the `eyeball_dir`, `stub`, `_app` and `_client` helpers:

```python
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
```

If `tests/test_tester_access.py` doesn't import `config`, add `from eyeball import config` next to its existing `eyeball` imports.

- [ ] **Step 6: Run them to verify the API test fails**

Run: `.venv/bin/pytest tests/test_api.py -q -k roles`
Expected: FAIL. `PUT` returns 422 because `ConfigBody` has no `roles` field, or the stored roles are missing.

- [ ] **Step 7: Add `roles` to `ConfigBody` in `src/eyeball/api.py`**

```python
class ConfigBody(BaseModel):
    base_url: str | None = None
    port: int | None = None
    preview_port: int | None = None
    roles: list[str] | None = None
```

`put_config` drops only `None` values, so `roles: []` reaches `config.save` and clears the list. `get_config` already returns everything `config.load` returns.

- [ ] **Step 8: Run the affected suites**

Run: `.venv/bin/pytest tests/test_config.py tests/test_api.py tests/test_tester_access.py -q`
Expected: PASS

- [ ] **Step 9: Commit**

```bash
git add src/eyeball/config.py src/eyeball/api.py tests/test_config.py tests/test_api.py tests/test_tester_access.py
git commit -m "feat(config): declared app roles in config.json and /api/config"
```

---

### Task 2: `tasks.role` and `tasks.paid` columns, schema v6, store API

**Files:**
- Modify: `src/eyeball/store.py`
- Create: `tests/test_store_role.py` (it covers `paid` too)
- Modify: `tests/test_store_verdict_by.py:62`. It asserts `user_version == 5`; change that to `== store._SCHEMA_VERSION`.

**Interfaces:**
- Produces:
  - `store.create_task(..., role: str | None = None)`;
  - `store.update_task(conn, id, role=...)`, where `role` is in `_EDITABLE` and `""` or `None` stores NULL;
  - `store.list_tasks(..., role: str | None = None)`, an exact match;
  - every task dict has a `"role"` key.
  - `store.create_task(..., paid: bool = False)`;
  - `update_task(conn, id, paid=bool)`, where `paid` is in `_EDITABLE`;
  - `list_tasks(..., paid: bool | None = None)`;
  - every task dict has `"paid"` as a Python `bool`.
- The store does **not** check roles against config. Task 3 does that.

- [ ] **Step 1: Write the failing tests** (`tests/test_store_role.py`)

```python
import sqlite3

import pytest

from eyeball import store
from eyeball.errors import ValidationError


def _task(conn, **kw):
    return store.create_task(conn, title="t", path="/x", what_to_check="look", **kw)


def test_new_task_has_no_role(conn):
    assert _task(conn)["role"] is None


def test_create_stores_a_trimmed_role(conn):
    assert _task(conn, role=" admin ")["role"] == "admin"


def test_a_blank_role_means_any_role(conn):
    assert _task(conn, role="   ")["role"] is None


def test_a_non_text_role_is_refused(conn):
    with pytest.raises(ValidationError):
        _task(conn, role=3)


def test_update_sets_and_clears_the_role(conn):
    tid = _task(conn)["id"]
    assert store.update_task(conn, tid, role="guest")["role"] == "guest"
    assert store.update_task(conn, tid, role="")["role"] is None


def test_list_filters_by_exact_role(conn):
    admin = _task(conn, role="admin")["id"]
    _task(conn, role="guest")
    _task(conn)
    assert [t["id"] for t in store.list_tasks(conn, role="admin")] == [admin]


def test_role_survives_verdict_reopen_and_archive(conn):
    tid = _task(conn, role="admin")["id"]
    store.set_verdict(conn, tid, "fail", "broken", actor=store.HUMAN)
    assert store.reopen_task(conn, tid, "fixed")["role"] == "admin"
    assert store.archive_task(conn, tid, "gone")["role"] == "admin"


def test_new_task_is_not_paid(conn):
    assert _task(conn)["paid"] is False


def test_create_and_update_the_paid_flag(conn):
    tid = _task(conn, paid=True)["id"]
    assert store.get_task(conn, tid)["paid"] is True
    assert store.update_task(conn, tid, paid=False)["paid"] is False


@pytest.mark.parametrize("bad", [1, 0, "true", None])
def test_paid_must_be_a_real_bool(conn, bad):
    with pytest.raises(ValidationError):
        _task(conn, paid=bad)
    tid = _task(conn)["id"]
    with pytest.raises(ValidationError):
        store.update_task(conn, tid, paid=bad)


def test_list_filters_by_paid(conn):
    paid = _task(conn, paid=True)["id"]
    free = _task(conn)["id"]
    assert [t["id"] for t in store.list_tasks(conn, paid=True)] == [paid]
    assert [t["id"] for t in store.list_tasks(conn, paid=False)] == [free]


def _stamp_v5(db_path):
    raw = sqlite3.connect(db_path)
    raw.execute("DROP INDEX idx_tasks_role")
    raw.execute("ALTER TABLE tasks DROP COLUMN role")
    raw.execute("ALTER TABLE tasks DROP COLUMN paid")
    raw.execute("PRAGMA user_version = 5")
    raw.commit()
    raw.close()


def test_migration_from_v5_adds_role_and_keeps_rows(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        tid = _task(c)["id"]
    finally:
        c.close()
    _stamp_v5(db_path)
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 6
        assert store.get_task(c, tid)["role"] is None
        assert store.get_task(c, tid)["paid"] is False
        indexes = {r["name"] for r in c.execute("PRAGMA index_list(tasks)")}
        assert "idx_tasks_role" in indexes
    finally:
        c.close()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_store_role.py -q`
Expected: FAIL with `KeyError: 'role'`, or `create_task() got an unexpected keyword argument 'role'`.

- [ ] **Step 3: Implement in `src/eyeball/store.py`**

1. Set `_SCHEMA_VERSION = 6`.
2. In `_migrate`, after the `if version < 5:` block and before the `PRAGMA user_version` line:

```python
        if version < 6:
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "role" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN role TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_role ON tasks(role)")
            if "paid" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN paid INTEGER NOT NULL DEFAULT 0"
                )
```

   In `_row_to_task`, after the `files` line, add `task["paid"] = bool(task.get("paid"))`, so that callers and JSON see `true`/`false` and never `1`/`0`.

3. Add these next to `_validate_files`:

```python
def _require_bool(value: object, field: str) -> bool:
    # bool only: 1, "true" and None are an agent's guesses, not answers.
    if not isinstance(value, bool):
        raise ValidationError(f"{field} must be true or false")
    return value
```

   And:

```python
def _clean_role(role: object) -> str | None:
    """None and blank both mean "any role".

    Which names are allowed is the MCP layer's question — it reads the
    project's declared roles; the store never reads config, so a later edit
    to that list cannot make stored rows invalid.
    """
    if role is None:
        return None
    if not isinstance(role, str):
        raise ValidationError("role must be text")
    return role.strip() or None
```

4. In `create_task`:
   - add the keywords `role: str | None = None, paid: bool = False` after `html`;
   - compute `role = _clean_role(role)` and `paid = _require_bool(paid, "paid")` next to the other validation;
   - the INSERT becomes:

```python
            INSERT INTO tasks (title, path, what_to_check, status, feature, priority,
                               branch, commit_sha, files, created_at, updated_at,
                               role, paid)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
```

   with `role, int(paid)` appended after the second `now` in the parameter tuple.

5. Set `_EDITABLE = ("title", "path", "what_to_check", "feature", "priority", "files", "role", "paid")`. In `update_task`'s loop, add:

```python
        elif key == "role":
            value = _clean_role(value)
        elif key == "paid":
            value = int(_require_bool(value, "paid"))
```

6. In `list_tasks`, add the keyword `role: str | None = None` and, after the `feature` filter:

```python
    if role is not None:
        where.append("role = ?")
        params.append(role)
    if paid is not None:
        where.append("paid = ?")
        params.append(int(_require_bool(paid, "paid")))
```

   The `list_tasks` signature also gains `paid: bool | None = None`.

- [ ] **Step 4: Update the stale version assertion**

In `tests/test_store_verdict_by.py`, the line that asserts `user_version` is `5` becomes `== store._SCHEMA_VERSION`.

- [ ] **Step 5: Run the store and migration suites**

Run: `.venv/bin/pytest tests/test_store_role.py tests/test_store_verdict_by.py tests/test_migration.py tests/test_store_schema.py tests/test_store_list.py tests/test_store_create.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/store.py tests/test_store_role.py tests/test_store_verdict_by.py
git commit -m "feat(store): tasks.role and tasks.paid (schema v6) with create/update/list support"
```

---

### Task 3: `role` on the MCP tools, validated against declared roles

**Files:**
- Modify: `src/eyeball/mcp_server.py`
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `config.load(dir)["roles"]` from Task 1; `store.create_task(role=)`, `update_task(role=)` and `list_tasks(role=)` from Task 2.
- Produces:
  - `mcp_server.create_eyeball(start, title, path, what_to_check, feature=None, priority="normal", files=None, html=None, role=None)`;
  - `list_eyeballs(start, status=None, feature=None, path_prefix=None, file_prefix=None, role=None)`;
  - `update_eyeball(start, task_id, **fields)`, where a `role` field is validated;
  - the exposed tools `create_eyeball`, `update_eyeball` and `list_eyeballs` each gain a `role` parameter.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_mcp_server.py`)

```python
from eyeball.errors import ValidationError


def _declare(project, roles):
    config.save(project / ".eyeball", {"roles": roles})


def test_create_files_under_the_declared_spelling(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    task = impls["create_eyeball"](project, "t", "/x", "look", role=" Admin ")
    assert task["role"] == "admin"


def test_an_unknown_role_is_refused_naming_the_valid_ones(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    with pytest.raises(ValidationError, match="declared roles: guest, admin"):
        impls["create_eyeball"](project, "t", "/x", "look", role="root")


def test_any_role_is_refused_when_none_are_declared(tools):
    impls, project = tools
    with pytest.raises(ValidationError, match="declares no roles"):
        impls["create_eyeball"](project, "t", "/x", "look", role="admin")


def test_a_role_less_task_needs_no_declaration(tools):
    impls, project = tools
    assert impls["create_eyeball"](project, "t", "/x", "look")["role"] is None


def test_update_sets_validates_and_clears_the_role(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    tid = impls["create_eyeball"](project, "t", "/x", "look")["id"]
    assert impls["update_eyeball"](project, tid, role="GUEST")["role"] == "guest"
    with pytest.raises(ValidationError, match="unknown role"):
        impls["update_eyeball"](project, tid, role="root")
    assert impls["update_eyeball"](project, tid, role="")["role"] is None


def test_a_removed_role_can_still_be_cleared(tools):
    impls, project = tools
    _declare(project, ["admin"])
    tid = impls["create_eyeball"](project, "t", "/x", "look", role="admin")["id"]
    _declare(project, [])
    assert impls["update_eyeball"](project, tid, role="")["role"] is None


def test_list_filters_by_exact_role(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    admin = impls["create_eyeball"](project, "a", "/x", "look", role="admin")["id"]
    impls["create_eyeball"](project, "b", "/x", "look")
    assert [t["id"] for t in impls["list_eyeballs"](project, role="admin")] == [admin]


def test_paid_flows_through_create_update_and_list(tools):
    impls, project = tools
    paid = impls["create_eyeball"](project, "p", "/x", "look", paid=True)
    free = impls["create_eyeball"](project, "f", "/x", "look")
    assert paid["paid"] is True and free["paid"] is False
    assert [t["id"] for t in impls["list_eyeballs"](project, paid=True)] == [paid["id"]]
    assert impls["update_eyeball"](project, free["id"], paid=True)["paid"] is True


def test_role_and_paid_are_parameters_of_the_exposed_tools():
    import asyncio

    server = mcp_server.build_server(Path("."))
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    for name in ("create_eyeball", "update_eyeball", "list_eyeballs"):
        for param in ("role", "paid"):
            assert param in tools[name].parameters["properties"], (name, param)
```

If the FastMCP version in use exposes the schema under another attribute than `.parameters`, check what `list_tools()` returns and use the attribute that holds the input JSON schema. Keep the assertion: `role` is a property of each of the three tools.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_mcp_server.py -q`
Expected: the new tests FAIL with `unexpected keyword argument 'role'`.

- [ ] **Step 3: Implement in `src/eyeball/mcp_server.py`**

Add `from .errors import ValidationError`, then add this above `create_eyeball`:

```python
def _declared_role(start: Path, role: object) -> str | None:
    """The declared spelling of `role`, or None for "any role".

    Matched ignoring case and surrounding space, so an agent's `Admin `
    files under the `admin` the human declared instead of splitting one
    role into two picker chips.
    """
    if role is None:
        return None
    if not isinstance(role, str):
        raise ValidationError("role must be text")
    if not role.strip():
        return None
    declared = config.load(config.require_dir(start))["roles"]
    if not declared:
        raise ValidationError(
            'this project declares no roles — add "roles" to '
            ".eyeball/config.json first"
        )
    wanted = role.strip().casefold()
    for name in declared:
        if name.casefold() == wanted:
            return name
    raise ValidationError(
        f"unknown role {role!r} — declared roles: {', '.join(declared)}"
    )
```

Module-level functions:
- **`create_eyeball`**: add the last parameters `role: str | None = None, paid: bool = False`. As its first statement, before `gitctx.capture`, compute `role = _declared_role(start, role)`. Then pass `role=role, paid=paid` to `store.create_task`, which validates `paid`.
- **`list_eyeballs`**: add the last parameters `role: str | None = None, paid: bool | None = None` and pass both to `store.list_tasks`.
- **`update_eyeball`**: becomes

```python
def update_eyeball(start: Path, task_id: int, **fields) -> dict:
    if "role" in fields:
        fields["role"] = _declared_role(start, fields["role"])
    with _open(start) as conn:
        return store.update_task(conn, task_id, **fields)
```

Exposed tools in `build_server`:
- **`create_eyeball_tool`**: add `role: str | None = None` after `html`, and pass it through as the last positional argument. Add these docstring lines after `files:`:

```
        role: the app role the human must be signed in as to judge this,
              from the project's declared roles. One role per task: when
              behaviour differs by role, file one task per role. Omit it
              when the check is the same for every role.
        paid: true when the check concerns a feature only a paid tier of
              the app has, so it must be judged on a paid account. When
              behaviour differs between free and paid, file one task per
              tier. Leave false when the check is the same on every tier.
```

  Also add `paid: bool = False` after `role`, passed through as the last positional argument.
- **`list_eyeballs_tool`**: add `role: str | None = None, paid: bool | None = None` and pass both through. Add these docstring lines: `role filters to tasks filed for exactly that role (role-less tasks are not included).` and `paid filters to paid-tier (true) or other (false) tasks.`
- **`update_eyeball_tool`**: add `role: str | None = None, paid: bool | None = None` and include `"role": role, "paid": paid` in the dict it filters. An empty-string `role` and `paid=False` both survive the `is not None` filter, as they must. Add this docstring sentence: `role="" clears the role.`

- [ ] **Step 4: Run the MCP suite**

Run: `.venv/bin/pytest tests/test_mcp_server.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/mcp_server.py tests/test_mcp_server.py
git commit -m "feat(mcp): role and paid on create/update/list_eyeball; roles checked against config"
```

---

### Task 4: Screener briefing, agent skill, README

**Files:**
- Modify: `src/eyeball/screener.py` (`PROMPT_HEADER`; `_build_prompt` around line 280)
- Modify: `src/eyeball/install/SKILL.md`
- Modify: `README.md`
- Test: `tests/test_screener.py`

**Interfaces:**
- Consumes: the `task["role"]` key from Task 2.

- [ ] **Step 1: Write the failing test** (append to `tests/test_screener.py`, beside `test_prompt_carries_the_bridge_etiquette`)

```python
def test_prompt_names_the_role_only_on_tasks_that_have_one(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        a = store.create_task(conn, title="t", path="/p", what_to_check="w", role="admin")
        b = store.create_task(conn, title="u", path="/q", what_to_check="w")
        prompt = s._build_prompt(conn, [a["id"], b["id"]])
    finally:
        conn.close()
    assert "\nrole: admin\n" in prompt
    assert prompt.count("\nrole: ") == 1
    assert "Never sign in" in prompt


def test_prompt_marks_paid_tasks_and_forbids_purchases(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        a = store.create_task(conn, title="t", path="/p", what_to_check="w", paid=True)
        b = store.create_task(conn, title="u", path="/q", what_to_check="w")
        prompt = s._build_prompt(conn, [a["id"], b["id"]])
    finally:
        conn.close()
    assert prompt.count("\ntier: paid\n") == 1
    assert "never buy, upgrade" in prompt.lower()
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_screener.py -q -k role`
Expected: FAIL

- [ ] **Step 3: Implement in `src/eyeball/screener.py`**

In `_build_prompt`, insert the role line right after the `url:` line in `block`:

```python
            block = (
                f"## task {task['id']}: {task['title']}\n"
                f"url: {self._resolved_url(conn, task)}\n"
            )
            if task.get("role"):
                block += f"role: {task['role']}\n"
            if task.get("paid"):
                block += "tier: paid\n"
            block += f"what_to_check: {task['what_to_check']}\n"
```

Append this paragraph to `PROMPT_HEADER`, after the "Verdicts:" paragraph and before the "Live coding-agent sessions" paragraph:

```
A task with a `role:` line is judged as that role of the app, in the
session the human left signed in. If the page is not showing that role's
view, report could_not_check and say so. Never sign in, sign out, or
switch accounts yourself.

A task with a `tier: paid` line needs a paid account of the app. If the
session is not on one, report could_not_check and say so. Never buy,
upgrade, start a trial, or enter payment details.
```

- [ ] **Step 4: Update `src/eyeball/install/SKILL.md`**

Under "## Writing a task", after the `feature` bullet ("`feature` ties related tasks together…"), add this subsection:

```markdown
### One role per task

When the app behaves differently for different roles — a guest, a
customer, an admin — file **one task per role**, each with `role` set.
Never write a task that asks the human to switch roles partway through
("log in as customer, check X, then log in as admin, check Y"): that is
two tasks. The dashboard has a role picker on top of the queue, so the
human signs in once and works through every check for that role.

- `what_to_check` assumes the human is **already signed in** as that role.
  Do not include the login steps for the role itself.
- Leave `role` unset only when the check truly does not depend on who is
  signed in, such as a public page's layout or the 404 page. A role-less
  task shows under every role.
- `role` must be one of the project's declared roles (`"roles"` in
  `.eyeball/config.json`); the tool refuses anything else and lists the
  valid ones.
- **The app has roles but none are declared?** Propose the list to the
  human ("guest, customer, admin?") and add it to `.eyeball/config.json`
  only after they agree. Until then, file role-less tasks and name the
  role in `what_to_check`.

### Paid tiers

Set `paid=true` on every task whose check concerns a feature only a paid
tier of the app has. Decide it for every task you file; the default is
`false`.

- A paid task is judged on a paid account: `what_to_check` assumes the
  human is already on one. Never ask them to upgrade or pay as a step.
- When a feature behaves differently on free and paid (a limit, an
  upsell, a locked button), file one task per tier, just as with roles.
- Leave `paid` false when the check is the same on every tier.
- Role and tier combine: "admin on a paid plan" is `role="admin", paid=true`.
```

In the quick-reference table, change the `create_eyeball(title, what_to_check, path=…, feature?, priority?, files?)` row's signature to `create_eyeball(title, what_to_check, path=…, feature?, priority?, files?, role?, paid?)`.

- [ ] **Step 5: Update `README.md`**

Find the section that documents `.eyeball/config.json` (search for `base_url`) and add a short subsection named "Roles". It should say:
- the `"roles": ["guest", "customer", "admin"]` example;
- that the owner can edit roles from the dashboard header;
- that agents file one task per role;
- the picker rule: a role shows its own tasks plus role-less ones, and All shows everything;
- that a removed role stays visible as "undeclared" while tasks still carry it;
- that the tester token sees the picker but cannot change roles;
- in one or two sentences, the paid flag and the `All · Free · Paid` filter: Free shows tasks not marked paid, and the filter only appears once a paid task exists.

Keep it to roughly 10–15 lines, matching the surrounding style.

- [ ] **Step 6: Run the screener and install suites**

Run: `.venv/bin/pytest tests/test_screener.py tests/test_install.py -q`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/screener.py src/eyeball/install/SKILL.md README.md tests/test_screener.py
git commit -m "feat(screener,skill): brief the screener on role and paid tier; one role/tier per task"
```

---

### Task 5: Web role helpers and types

**Files:**
- Create: `web/src/lib/roles.ts`
- Create: `web/src/lib/roles.test.ts`
- Modify: `web/src/types.ts`

**Interfaces:**
- Produces, in `web/src/lib/roles.ts`:
  - `interface PickerRole { name: string; undeclared: boolean }`;
  - `pickerRoles(declared: string[], tasks: Task[]): PickerRole[]`;
  - `visible(tasks: Task[], pick: string | null): Task[]`;
  - `pendingCount(tasks: Task[], pick: string | null): number`;
  - `countsOf(tasks: Task[], base: Counts): Counts`;
  - `resolvePick(saved: string | null, roles: PickerRole[]): string | null`;
  - `keepOrFirst(view: Task[], current: number | null): number | null`;
  - `loadPick(): string | null`, `savePick(pick: string | null): void`;
  - `parseRoles(text: string): string[]`;
  - `type Tier = 'free' | 'paid'`;
  - `byTier(tasks: Task[], tier: Tier | null): Task[]`;
  - `hasPaid(tasks: Task[]): boolean`;
  - `resolveTier(saved: Tier | null, tasks: Task[]): Tier | null`;
  - `loadTier(): Tier | null`, `saveTier(tier: Tier | null): void`.
- Produces, in `types.ts`: `Task.role?: string | null`, `Task.paid?: boolean` and `Config.roles?: string[]`.

- [ ] **Step 1: Add the types** in `web/src/types.ts`

In `interface Task`, after `verdict_by`:

```ts
  /** The app role this check is judged as; null is "any role". Absent from older servers. */
  role?: string | null
  /** True when the check concerns a paid tier of the app. Absent from older servers: treat as free. */
  paid?: boolean
```

In `interface Config`, after `role`:

```ts
  /** The app roles the project declares; absent from older servers. */
  roles?: string[]
```

- [ ] **Step 2: Write the failing tests** (`web/src/lib/roles.test.ts`)

```ts
import { afterEach, describe, expect, it } from 'vitest'
import { nextAfterVerdict } from './pages'
import {
  byTier, countsOf, hasPaid, keepOrFirst, loadPick, loadTier, parseRoles, pendingCount,
  pickerRoles, resolvePick, resolveTier, savePick, saveTier, visible,
} from './roles'
import type { Counts, Task } from '../types'

function task(over: Partial<Task> = {}): Task {
  return {
    id: 1, title: 't', path: '/a', what_to_check: 'w',
    status: 'pending', note: null, feature: null, priority: 'normal',
    branch: null, commit_sha: null, files: [],
    created_at: '', updated_at: '', resolved_at: null,
    previews: [], verdict_preview_id: null, screenings: [], role: null,
    ...over,
  }
}

const tasks = [
  task({ id: 1, role: 'admin' }),
  task({ id: 2, role: 'guest' }),
  task({ id: 3, role: null }),
  task({ id: 4, role: 'admin', status: 'failed' }),
  task({ id: 5, role: 'old', status: 'passed' }),
]

describe('pickerRoles', () => {
  it('lists declared roles first, then undeclared ones found on tasks', () => {
    expect(pickerRoles(['guest', 'admin'], tasks)).toEqual([
      { name: 'guest', undeclared: false },
      { name: 'admin', undeclared: false },
      { name: 'old', undeclared: true },
    ])
  })
  it('is empty with no declared roles and no role on any task', () => {
    expect(pickerRoles([], [task()])).toEqual([])
  })
})

describe('visible', () => {
  it('shows everything for All', () => {
    expect(visible(tasks, null)).toHaveLength(5)
  })
  it('shows a role plus the role-less tasks', () => {
    expect(visible(tasks, 'admin').map(t => t.id)).toEqual([1, 3, 4])
  })
  it('treats a task from an older server (no role key) as any role', () => {
    const old = task({ id: 9 })
    delete (old as Partial<Task>).role
    expect(visible([old], 'admin')).toHaveLength(1)
  })
})

it('counts pending tasks per pick', () => {
  expect(pendingCount(tasks, null)).toBe(3)
  expect(pendingCount(tasks, 'guest')).toBe(2)
})

it('recounts zones for a filtered list, keeping archived from the server', () => {
  const base: Counts = { pending: 9, passed: 9, failed: 9, archived: 7, screened: 9 }
  expect(countsOf(visible(tasks, 'admin'), base)).toEqual({
    pending: 2, passed: 0, failed: 1, archived: 7, screened: 0,
  })
})

describe('resolvePick', () => {
  const roles = pickerRoles(['guest', 'admin'], [])
  it('keeps a pick that is still offered', () => {
    expect(resolvePick('admin', roles)).toBe('admin')
  })
  it('falls back to All for a role no longer offered', () => {
    expect(resolvePick('removed', roles)).toBeNull()
  })
})

describe('keepOrFirst', () => {
  const view = visible(tasks, 'guest')
  it('keeps a selection that is still visible', () => {
    expect(keepOrFirst(view, 3)).toBe(3)
  })
  it('moves a hidden selection to the first visible pending task', () => {
    expect(keepOrFirst(view, 1)).toBe(2)
  })
  it('falls back to the first visible task, then to none', () => {
    expect(keepOrFirst([task({ id: 7, status: 'passed' })], 1)).toBe(7)
    expect(keepOrFirst([], 1)).toBeNull()
  })
})

it('advancing after a verdict stays inside the picked role', () => {
  const list = [
    task({ id: 1, role: 'admin', status: 'passed', path: '/a' }),
    task({ id: 2, role: 'guest', path: '/a' }),
    task({ id: 3, role: 'admin', path: '/b' }),
  ]
  expect(nextAfterVerdict(visible(list, 'admin'), 1)).toBe(3)
})

it('parses a comma-separated roles field', () => {
  expect(parseRoles(' guest, customer ,, admin ')).toEqual(['guest', 'customer', 'admin'])
  expect(parseRoles('   ')).toEqual([])
})

describe('remembered pick', () => {
  afterEach(() => localStorage.clear())
  it('round-trips a role and All', () => {
    savePick('admin')
    expect(loadPick()).toBe('admin')
    savePick(null)
    expect(loadPick()).toBeNull()
  })
  it('round-trips a tier and ignores junk', () => {
    saveTier('paid')
    expect(loadTier()).toBe('paid')
    saveTier(null)
    expect(loadTier()).toBeNull()
    localStorage.setItem('eyeball.tierPick', 'gold')
    expect(loadTier()).toBeNull()
  })
})

describe('tier filter', () => {
  const mixed = [
    task({ id: 1, paid: true, role: 'admin' }),
    task({ id: 2, paid: false, role: 'admin' }),
    task({ id: 3, role: 'guest' }),
    task({ id: 4, paid: true, role: null }),
  ]
  it('splits free and paid, counting a missing flag as free', () => {
    const old = task({ id: 5 })
    delete (old as Partial<Task>).paid
    expect(byTier([...mixed, old], 'free').map(t => t.id)).toEqual([2, 3, 5])
    expect(byTier(mixed, 'paid').map(t => t.id)).toEqual([1, 4])
    expect(byTier(mixed, null)).toHaveLength(4)
  })
  it('combines with the role pick', () => {
    expect(byTier(visible(mixed, 'admin'), 'paid').map(t => t.id)).toEqual([1, 4])
  })
  it('is offered only once a task is paid', () => {
    expect(hasPaid(mixed)).toBe(true)
    expect(hasPaid([task({ paid: false })])).toBe(false)
  })
  it('drops a saved tier when nothing is paid, so the queue is never hidden', () => {
    expect(resolveTier('paid', [task({ paid: false })])).toBeNull()
    expect(resolveTier('paid', mixed)).toBe('paid')
  })
})
```

In this file's `task()` helper, also add `paid: false` to the defaults, next to `role: null`.

- [ ] **Step 3: Run them to verify they fail**

Run: `cd web && npx vitest run src/lib/roles.test.ts`
Expected: FAIL, because the module `./roles` is not found.

- [ ] **Step 4: Implement `web/src/lib/roles.ts`**

```ts
import type { Counts, Task } from '../types'

/** A chip in the role picker. `undeclared`: a role no longer in config that
 * open tasks still carry — shown so those tasks never become unreachable. */
export interface PickerRole { name: string; undeclared: boolean }

export function pickerRoles(declared: string[], tasks: Task[]): PickerRole[] {
  const out = declared.map(name => ({ name, undeclared: false }))
  const known = new Set(declared)
  for (const t of tasks) {
    if (t.role && t.status !== 'archived' && !known.has(t.role)) {
      known.add(t.role)
      out.push({ name: t.role, undeclared: true })
    }
  }
  return out
}

/** The tasks a pick shows: null is All; a role shows its own checks plus the
 * role-less ones, which hold for every role. */
export function visible(tasks: Task[], pick: string | null): Task[] {
  if (pick === null) return tasks
  return tasks.filter(t => t.role === pick || t.role == null)
}

export function pendingCount(tasks: Task[], pick: string | null): number {
  return visible(tasks, pick).filter(t => t.status === 'pending').length
}

/** Zone counts for a filtered list. Archived tasks are never listed, so that
 * one count stays the server's. */
export function countsOf(tasks: Task[], base: Counts): Counts {
  const out: Counts = { ...base, pending: 0, passed: 0, failed: 0, screened: 0 }
  for (const t of tasks) if (t.status !== 'archived') out[t.status] += 1
  return out
}

/** A saved pick the picker no longer offers falls back to All rather than
 * leaving an empty queue behind a chip that is not there. */
export function resolvePick(saved: string | null, roles: PickerRole[]): string | null {
  return saved !== null && roles.some(r => r.name === saved) ? saved : null
}

/** The selection after the view changed under it: kept while still shown,
 * otherwise the first pending check, otherwise the first check, otherwise none. */
export function keepOrFirst(view: Task[], current: number | null): number | null {
  if (current !== null && view.some(t => t.id === current)) return current
  return view.find(t => t.status === 'pending')?.id ?? view[0]?.id ?? null
}

const KEY = 'eyeball.rolePick'

export function loadPick(): string | null {
  try {
    return localStorage.getItem(KEY)
  } catch {
    return null
  }
}

export function savePick(pick: string | null): void {
  try {
    if (pick === null) localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, pick)
  } catch {
    // Private mode or blocked storage: the pick just isn't remembered.
  }
}

export function parseRoles(text: string): string[] {
  return text.split(',').map(s => s.trim()).filter(Boolean)
}

export type Tier = 'free' | 'paid'

/** null is All. Free is everything not marked paid — including tasks from
 * a server too old to send the flag. */
export function byTier(tasks: Task[], tier: Tier | null): Task[] {
  if (tier === null) return tasks
  return tasks.filter(t => (t.paid === true) === (tier === 'paid'))
}

export function hasPaid(tasks: Task[]): boolean {
  return tasks.some(t => t.paid === true)
}

/** The tier filter exists only once something is paid; until then a saved
 * pick must not hide the queue behind a filter that is not on screen. */
export function resolveTier(saved: Tier | null, tasks: Task[]): Tier | null {
  return hasPaid(tasks) ? saved : null
}

const TIER_KEY = 'eyeball.tierPick'

export function loadTier(): Tier | null {
  try {
    const value = localStorage.getItem(TIER_KEY)
    return value === 'free' || value === 'paid' ? value : null
  } catch {
    return null
  }
}

export function saveTier(tier: Tier | null): void {
  try {
    if (tier === null) localStorage.removeItem(TIER_KEY)
    else localStorage.setItem(TIER_KEY, tier)
  } catch {
    // Not remembered; the filter still works for this visit.
  }
}
```

- [ ] **Step 5: Run the tests and the type check**

Run: `cd web && npx vitest run src/lib/roles.test.ts && npx tsc -b`
Expected: PASS, with no type errors.

- [ ] **Step 6: Commit**

```bash
git add web/src/lib/roles.ts web/src/lib/roles.test.ts web/src/types.ts
git commit -m "feat(web): role and tier filter helpers; Task.role, Task.paid, Config.roles types"
```

---

### Task 6: Web picker components: RolePicker, TierPicker, row tags, role and paid lines, RolesField

**Files:**
- Create: `web/src/components/RolePicker.tsx`, `web/src/components/RolePicker.test.tsx`
- Create: `web/src/components/TierPicker.tsx`, `web/src/components/TierPicker.test.tsx`
- Create: `web/src/components/RolesField.tsx`, `web/src/components/RolesField.test.tsx`
- Modify: `web/src/components/QueueRail.tsx`, `web/src/components/QueueRail.test.tsx`
- Modify: `web/src/components/VerdictPanel.tsx`, `web/src/components/VerdictPanel.test.tsx`
- Modify: `web/src/components/CheckPane.tsx`
- Modify: `web/src/styles.css`

**Interfaces:**
- Consumes: `PickerRole` and `parseRoles` from Task 5.
- Produces:
  - `<RolePicker roles={PickerRole[]} pick={string|null} count={(pick: string|null) => number} onPick={(pick: string|null) => void} />`, which renders nothing when `roles` is empty;
  - `<RolesField roles={string[]} onSave={(roles: string[]) => Promise<void>} />`;
  - `QueueRail` gains the optional props `header?: ReactNode` (rendered first inside `<nav className="rail">`) and `roleTags?: 'all' | 'one'`;
  - `VerdictPanel` and `CheckPane` gain the optional prop `showRole?: boolean`;
  - `<TierPicker tier={Tier|null} count={(tier: Tier|null) => number} onPick={(tier: Tier|null) => void} />`;
  - a paid task always shows a `paid` row tag, and the verdict panel line `Paid tier`, whatever the pickers say.

- [ ] **Step 1: Write the failing tests**

`web/src/components/RolePicker.test.tsx`:

```tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RolePicker } from './RolePicker'

const roles = [
  { name: 'guest', undeclared: false },
  { name: 'old', undeclared: true },
]

describe('RolePicker', () => {
  it('renders nothing without roles', () => {
    const { container } = render(
      <RolePicker roles={[]} pick={null} count={() => 0} onPick={() => {}} />,
    )
    expect(container.innerHTML).toBe('')
  })

  it('shows All and each role with its count, marking the pick', () => {
    render(<RolePicker roles={roles} pick="guest"
      count={p => (p === null ? 5 : p === 'guest' ? 3 : 1)} onPick={() => {}} />)
    expect(screen.getByRole('button', { name: /All\s*5/ }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: /guest\s*3/ }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: /old\s*1/ }).getAttribute('title')).toBe('undeclared role')
  })

  it('reports a pick, with null for All', () => {
    const onPick = vi.fn()
    render(<RolePicker roles={roles} pick="guest" count={() => 0} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /All/ }))
    fireEvent.click(screen.getByRole('button', { name: /old/ }))
    expect(onPick.mock.calls).toEqual([[null], ['old']])
  })
})
```

`web/src/components/TierPicker.test.tsx`:

```tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { TierPicker } from './TierPicker'

describe('TierPicker', () => {
  it('shows All, Free and Paid with counts, marking the pick', () => {
    render(<TierPicker tier="paid"
      count={t => (t === null ? 4 : t === 'free' ? 3 : 1)} onPick={() => {}} />)
    expect(screen.getByRole('button', { name: /All\s*4/ }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: /Free\s*3/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Paid\s*1/ }).getAttribute('aria-pressed')).toBe('true')
  })

  it('reports a pick, with null for All', () => {
    const onPick = vi.fn()
    render(<TierPicker tier={null} count={() => 0} onPick={onPick} />)
    fireEvent.click(screen.getByRole('button', { name: /Free/ }))
    fireEvent.click(screen.getByRole('button', { name: /All/ }))
    expect(onPick.mock.calls).toEqual([['free'], [null]])
  })
})
```

`web/src/components/RolesField.test.tsx`:

```tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RolesField } from './RolesField'

describe('RolesField', () => {
  it('saves the parsed list on blur when it changed', () => {
    const onSave = vi.fn(async () => {})
    render(<RolesField roles={['guest']} onSave={onSave} />)
    const input = screen.getByLabelText('roles')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'guest, admin ' } })
    fireEvent.blur(input)
    expect(onSave).toHaveBeenCalledWith(['guest', 'admin'])
  })

  it('writes nothing when a blur changed nothing', () => {
    const onSave = vi.fn(async () => {})
    render(<RolesField roles={['guest', 'admin']} onSave={onSave} />)
    const input = screen.getByLabelText('roles')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'guest,admin' } })
    fireEvent.blur(input)
    expect(onSave).not.toHaveBeenCalled()
  })
})
```

Add these to `web/src/components/QueueRail.test.tsx`, reusing its `task()` and `counts` helpers:

```tsx
describe('QueueRail role tags', () => {
  function tagsFor(roleTags: 'all' | 'one') {
    const view = rtlRender(
      <QueueRail
        tasks={[task({ id: 1, role: 'admin' }), task({ id: 2, role: null })]}
        counts={counts} selectedId={1} onSelect={() => {}}
        screener={null} onScreen={() => {}} roleTags={roleTags}
      />,
    )
    const text = view.container.textContent ?? ''
    view.unmount()
    return text
  }
  it('tags each role row under All', () => {
    const text = tagsFor('all')
    expect(text).toContain('admin')
    expect(text).not.toContain('any role')
  })
  it('tags role-less rows under a single role', () => {
    expect(tagsFor('one')).toContain('any role')
  })
  it('tags a paid row whatever the role view', () => {
    const view = rtlRender(
      <QueueRail tasks={[task({ id: 1, paid: true })]} counts={counts} selectedId={1}
        onSelect={() => {}} screener={null} onScreen={() => {}} />,
    )
    expect(view.container.querySelector('.role-tag--paid')?.textContent).toBe('paid')
  })
  it('renders the header slot first', () => {
    const view = rtlRender(
      <QueueRail tasks={[]} counts={counts} selectedId={null} onSelect={() => {}}
        screener={null} onScreen={() => {}} header={<div data-testid="picker" />} />,
    )
    expect(view.container.querySelector('nav')!.firstElementChild!.getAttribute('data-testid')).toBe('picker')
  })
})
```

`selectedId={1}` expands task 1's page in `tagsFor`. Task 2 shares the path `/cart`, so both rows render.

Add these to `web/src/components/VerdictPanel.test.tsx`, reusing its `mk()` and `renderPanel`. If `renderPanel` cannot pass extra props, render `VerdictPanel` directly, as the "hides archive" test does:

```tsx
  it('names the role when roles are on', () => {
    render(
      <VerdictPanel task={mk({ role: 'admin' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} showRole />,
    )
    expect(screen.getByText('Role: admin')).toBeTruthy()
  })

  it('says any role for a role-less check when roles are on, and nothing when off', () => {
    const { unmount } = render(
      <VerdictPanel task={mk({ role: null })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} showRole />,
    )
    expect(screen.getByText('Any role')).toBeTruthy()
    unmount()
    render(
      <VerdictPanel task={mk({ role: 'admin' })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.queryByText('Role: admin')).toBeNull()
  })

  it('says Paid tier on a paid check, even with roles off', () => {
    render(
      <VerdictPanel task={mk({ paid: true })} onVerdict={vi.fn(async () => {})}
        onArchive={async () => {}} noteRef={createRef<HTMLTextAreaElement>()} />,
    )
    expect(screen.getByText('Paid tier')).toBeTruthy()
  })
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npx vitest run src/components`
Expected: the new tests FAIL, because the modules are missing or the text is not found.

- [ ] **Step 3: Implement `web/src/components/RolePicker.tsx`**

```tsx
import type { PickerRole } from '../lib/roles'

interface Props {
  roles: PickerRole[]
  /** null is All. */
  pick: string | null
  count: (pick: string | null) => number
  onPick: (pick: string | null) => void
}

/** Which app role the human is reviewing as. Sits on top of the queue: they
 * sign into the app once as that role and work through its checks. */
export function RolePicker({ roles, pick, count, onPick }: Props) {
  if (!roles.length) return null
  const chip = (value: string | null, label: string, undeclared = false) => (
    <button
      key={value === null ? '' : `r:${value}`}
      type="button"
      className={'role-chip' + (pick === value ? ' role-chip--on' : '')
        + (undeclared ? ' role-chip--undeclared' : '')}
      aria-pressed={pick === value}
      title={undeclared ? 'undeclared role' : undefined}
      onClick={() => onPick(value)}
    >
      {label} <span className="role-chip-count">{count(value)}</span>
    </button>
  )
  return (
    <div className="role-picker" role="group" aria-label="Review as role">
      {chip(null, 'All')}
      {roles.map(r => chip(r.name, r.name, r.undeclared))}
    </div>
  )
}
```

Then add `web/src/components/TierPicker.tsx`, with the same chip classes, so the two read as one bar:

```tsx
import type { Tier } from '../lib/roles'

interface Props {
  /** null is All. */
  tier: Tier | null
  count: (tier: Tier | null) => number
  onPick: (tier: Tier | null) => void
}

/** Free or paid tier of the app, so a pass can be done on one account. The
 * caller renders it only once some task is paid. */
export function TierPicker({ tier, count, onPick }: Props) {
  const chips: [Tier | null, string][] = [[null, 'All'], ['free', 'Free'], ['paid', 'Paid']]
  return (
    <div className="role-picker" role="group" aria-label="Review tier">
      {chips.map(([value, label]) => (
        <button
          key={label}
          type="button"
          className={'role-chip' + (tier === value ? ' role-chip--on' : '')}
          aria-pressed={tier === value}
          onClick={() => onPick(value)}
        >
          {label} <span className="role-chip-count">{count(value)}</span>
        </button>
      ))}
    </div>
  )
}
```

- [ ] **Step 4: Implement `web/src/components/RolesField.tsx`**

```tsx
import { useEffect, useState } from 'react'
import { parseRoles } from '../lib/roles'

interface Props {
  roles: string[]
  onSave: (roles: string[]) => Promise<void>
}

/** The app roles tasks may be filed under, comma-separated. Saved on blur,
 * and only when the parsed list actually changed. */
export function RolesField({ roles, onSave }: Props) {
  const joined = roles.join(', ')
  const [draft, setDraft] = useState(joined)
  const [editing, setEditing] = useState(false)
  // Follows the server while nobody is typing in it.
  useEffect(() => { if (!editing) setDraft(joined) }, [joined, editing])
  return (
    <label className="base-url-field roles-field">
      <span className="base-url-label">roles</span>
      <input
        className="base-url roles-input"
        value={draft}
        placeholder="none (e.g. guest, admin)"
        onFocus={() => setEditing(true)}
        onChange={event => setDraft(event.target.value)}
        onBlur={() => {
          setEditing(false)
          const next = parseRoles(draft)
          if (next.join('\n') === roles.join('\n')) return
          void onSave(next)
        }}
        title="The app roles agents may file checks under, comma-separated."
      />
    </label>
  )
}
```

`getByLabelText('roles')` resolves through the wrapping `<label>`'s visible text. If the test environment computes the accessible name with the input's placeholder as well, use `getByRole('textbox', { name: /roles/ })` instead.

- [ ] **Step 5: Wire the `QueueRail` props**

- Add `header?: ReactNode` and `roleTags?: 'all' | 'one'` to `Props`, and destructure both.
- Render `{header}` as the first child of `<nav className="rail">`.
- Pass `roleTags={roleTags}` to every `<Pages …>` call: pending, screened, failed and passed.
- Add `roleTags?: 'all' | 'one'` to `PagesProps` and destructure it.
- In the `task-titleline` span, after the `feature-chip` line, add:

```tsx
                          {roleTags === 'all' && task.role && (
                            <span className="role-tag">{task.role}</span>
                          )}
                          {roleTags === 'one' && !task.role && (
                            <span className="role-tag role-tag--any">any role</span>
                          )}
                          {task.paid === true && (
                            <span className="role-tag role-tag--paid">paid</span>
                          )}
```

- [ ] **Step 6: Add the role line to `VerdictPanel`**

- Add `showRole?: boolean` to its props and destructure it.
- Directly after `<h2 className="verdict-title">…</h2>`, add:

```tsx
      {showRole && (
        <p className="verdict-role">{task.role ? `Role: ${task.role}` : 'Any role'}</p>
      )}
      {task.paid === true && <p className="verdict-role">Paid tier</p>}
```

- In `CheckPane.tsx`, add `showRole?: boolean` to `Props`, destructure it, and pass `showRole={showRole}` to `<VerdictPanel …>`.

- [ ] **Step 7: Add the styles to `web/src/styles.css`**

Put these after `.feature-chip`, using the existing tokens:

```css
.pick-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px;
  padding: 8px 10px; border-bottom: 1px solid var(--line); }
.pick-bar:empty { display: none; }
.role-picker { display: flex; flex-wrap: wrap; gap: 6px; }
.role-tag--paid { border-color: var(--pass-edge); color: var(--pass); }
.role-chip { border: 1px solid var(--line); border-radius: 999px; background: none;
  color: var(--text); font: inherit; font-size: 12px; padding: 2px 10px; cursor: pointer; }
.role-chip--on { border-color: var(--accent); color: var(--accent); }
.role-chip--undeclared { opacity: .6; font-style: italic; }
.role-chip-count { color: var(--muted); font-variant-numeric: tabular-nums; }
.role-tag { flex: none; border: 1px solid var(--accent); border-radius: 999px;
  color: var(--accent); font-size: 10px; padding: 0 7px; }
.role-tag--any { border-color: var(--line); color: var(--muted); }
.verdict-role { margin: 0 0 6px; font-size: 13px; color: var(--accent); }
```

- [ ] **Step 8: Run the web suite and the type check**

Run: `cd web && npx vitest run && npx tsc -b`
Expected: PASS

- [ ] **Step 9: Commit**

```bash
git add web/src/components web/src/styles.css
git commit -m "feat(web): RolePicker, TierPicker, RolesField, role/paid tags and verdict lines"
```

---

### Task 7: Web wiring in `App.tsx`

**Files:**
- Modify: `web/src/App.tsx`

**Interfaces:**
- Consumes: everything from Tasks 5 and 6.

This task wires the tested pieces into the app and adds no new pure logic. It is verified by the full web suite, the type check, a production build, and the manual check in Step 6.

- [ ] **Step 1: Imports**

```ts
import { RolePicker } from './components/RolePicker'
import { RolesField } from './components/RolesField'
import { TierPicker } from './components/TierPicker'
import {
  byTier, countsOf, hasPaid, keepOrFirst, loadPick, loadTier, pendingCount, pickerRoles,
  resolvePick, resolveTier, savePick, saveTier, visible,
} from './lib/roles'
import type { Tier } from './lib/roles'
```

- [ ] **Step 2: Pick state and the derived view**

Inside `App`, after the `screener` state, add:

```ts
  // The role the human reviews as. What is stored is the human's choice;
  // `pick` below is what is in effect, so a choice whose chip has gone
  // falls back to All without forgetting it.
  const [rolePick, setRolePick] = useState<string | null>(loadPick)
  const [tierPick, setTierPick] = useState<Tier | null>(loadTier)
  // Read by `refresh`, which is created once and must see the current view.
  const viewRef = useRef<{ pick: string | null; tier: Tier | null }>({ pick: null, tier: null })
  const shownRef = useRef<Task[]>([])
```

After `const selected = …`, add:

```ts
  const roleList = pickerRoles(config?.roles ?? [], tasks)
  const pick = resolvePick(rolePick, roleList)
  const tier = resolveTier(tierPick, tasks)
  const inTier = byTier(tasks, tier)
  const shown = visible(inTier, pick)
  const shownCounts = pick === null && tier === null ? counts : countsOf(shown, counts)
  useEffect(() => {
    viewRef.current = { pick, tier }
    shownRef.current = shown
  })
  // A pick change can hide the check on screen; move to one the list shows,
  // so `p` never passes a check the human cannot see in the queue.
  useEffect(() => {
    setSelectedId(current => keepOrFirst(shownRef.current, current))
  }, [pick, tier])
  const choosePick = useCallback((next: string | null) => {
    setRolePick(next)
    savePick(next)
  }, [])
  const chooseTier = useCallback((next: Tier | null) => {
    setTierPick(next)
    saveTier(next)
  }, [])
```

The `useEffect` with no dependency list runs after every render, and before the `[pick]` effect, because effects run in declaration order. So `shownRef` is current when the pick effect reads it.

- [ ] **Step 3: Keep `refresh` inside the view**

In `refresh`, replace the `setSelectedId(...)` call with:

```ts
      const { pick: p, tier: t } = viewRef.current
      const view = visible(byTier(body.tasks, t), p)
      setSelectedId(current => advance
        ? nextAfterVerdict(view, current)
        : nextSelection(view, current, false))
```

- [ ] **Step 4: Use `shown` wherever the queue is listed or walked**

- `const pending = shown.filter(t => t.status === 'pending')`
- In the keydown effect, use `const order = displayOrder(shown)` and add `shown` to that effect's dependency list.
- `const badges = dockBadges(shown)`
- In `panelContent('queue')`, change the `QueueRail` element to:

```tsx
            <QueueRail
              tasks={shown} counts={shownCounts} selectedId={selectedId}
              onSelect={selectTask} screener={isTester ? null : screener} onScreen={handleScreen}
              roleTags={roleList.length ? (pick === null ? 'all' : 'one') : undefined}
              header={
                <div className="pick-bar">
                  <RolePicker roles={roleList} pick={pick}
                    count={p => pendingCount(inTier, p)} onPick={choosePick} />
                  {hasPaid(tasks) && (
                    <TierPicker tier={tier}
                      count={t => pendingCount(byTier(tasks, t), pick)} onPick={chooseTier} />
                  )}
                </div>
              }
            />
```

The role chips count inside the current tier, and the tier chips count inside the current role. When both pickers render nothing, `.pick-bar:empty` hides the bar.

- Add `showRole={roleList.length > 0}` to the `CheckPane` element.
- In the `nothingToEyeball` text, `counts.failed` becomes `shownCounts.failed`.

`selectTask` and `selected` keep reading the full `tasks`, which is correct: they look a task up by id.

- [ ] **Step 5: The roles field in the header**

Add this callback beside `saveBaseUrl`:

```ts
  const saveRoles = useCallback(async (roles: string[]) => {
    try {
      const merged = await api.putConfig({ roles })
      setError(null)
      // Only the roles: adopting the whole PUT reply would also reset the
      // base URL field under someone typing in it.
      setConfig(current => current ? { ...current, roles: merged.roles ?? [] } : current)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to save roles')
    }
  }, [])
```

In the header, directly after the `BaseUrlField` block:

```tsx
        {config && !isTester && (
          <RolesField roles={config.roles ?? []} onSave={saveRoles} />
        )}
```

- [ ] **Step 6: Verify**

Run: `cd web && npx vitest run && npx tsc -b && npm run build`
Expected: all tests PASS and the build writes `src/eyeball/static`.

Then check it by hand:
1. Run `eyeball serve` in a scratch repo with `"roles": ["guest", "admin"]`, an admin task, a guest task and a role-less task.
2. Pick admin: the guest task disappears, the role-less one shows "any role", and the counts match.
3. Reload: admin is still picked.
4. Delete `admin` from the roles field: the chip goes "undeclared" while the admin task is open.
5. Mark one task paid with the MCP tool, or with `sqlite3 .eyeball/db.sqlite "update tasks set paid=1 where id=N"`. The `All · Free · Paid` chips appear, and Paid combined with admin shows only paid tasks that are admin or role-less.
6. Clear the paid flag: the tier chips disappear and the full list returns.

Report what you saw.

- [ ] **Step 7: Commit**

```bash
git add web/src/App.tsx
git commit -m "feat(web): role and tier pickers on top of the queue, remembered per browser"
```

---

### Task 8: Mobile role and tier pickers

**Files:**
- Create: `mobile/src/roles.ts`, `mobile/src/roles.test.ts`
- Create: `mobile/src/rolePick.ts`
- Create: `mobile/src/RolePicker.tsx`
- Modify: `mobile/src/types.ts`, `mobile/src/api.ts`, `mobile/src/api.test.ts`
- Modify: `mobile/src/QueueContext.tsx`, `mobile/app/queue.tsx`, `mobile/src/CheckPane.tsx`

**Interfaces:**
- Produces:
  - `mobile/src/roles.ts`: `PickerRole`, `pickerRoles`, `visible`, `resolvePick` and `pickKey(conn: Connection): string`. They follow the same rules as web; mobile does not import web code.
  - `api.rolesOf(config: unknown): string[]`.
  - `useQueue().roles: string[]`.
  - `rolePick.loadPick(conn): Promise<string | null>` and `savePick(conn, pick): Promise<void>`.
  - Tier: `Tier`, `byTier`, `hasPaid` and `resolveTier` in `roles.ts`, with the same rules as web; `rolePick.loadTier(conn)` and `saveTier(conn, tier)`.

- [ ] **Step 1: Types and `rolesOf`**

In `mobile/src/types.ts`, add to `Task`:

```ts
  /** The app role this check is judged as; null or absent is "any role". */
  role?: string | null;
  /** True when the check concerns a paid tier; absent counts as free. */
  paid?: boolean;
```

In `mobile/src/api.ts`, after `roleOf`:

```ts
/** The project's declared app roles; an older server sends none. */
export function rolesOf(config: unknown): string[] {
  const roles = (config as { roles?: unknown } | null)?.roles;
  return Array.isArray(roles) ? roles.filter((r): r is string => typeof r === 'string') : [];
}
```

- [ ] **Step 2: Write the failing tests**

Append to `mobile/src/api.test.ts`, adding `rolesOf` to its import from `./api`:

```ts
describe('rolesOf', () => {
  it('reads the declared roles', () => {
    expect(rolesOf({ roles: ['guest', 'admin'] })).toEqual(['guest', 'admin']);
  });
  it('treats a missing or malformed list as none', () => {
    expect(rolesOf({})).toEqual([]);
    expect(rolesOf(null)).toEqual([]);
    expect(rolesOf({ roles: 'admin' })).toEqual([]);
    expect(rolesOf({ roles: ['ok', 3] })).toEqual(['ok']);
  });
});
```

`mobile/src/roles.test.ts`:

```ts
import { nextAfter } from './review';
import { byTier, hasPaid, pickerRoles, pickKey, resolvePick, resolveTier, visible } from './roles';
import type { Task } from './types';

const t = (id: number, role: string | null | undefined): Task => ({
  id, title: 't', path: '/', what_to_check: 'w', status: 'pending',
  feature: null, priority: 'normal', role,
});

const tasks = [t(1, 'admin'), t(2, 'guest'), t(3, null), t(4, 'old')];

describe('pickerRoles', () => {
  it('lists declared roles, then undeclared ones still on tasks', () => {
    expect(pickerRoles(['guest', 'admin'], tasks)).toEqual([
      { name: 'guest', undeclared: false },
      { name: 'admin', undeclared: false },
      { name: 'old', undeclared: true },
    ]);
  });
});

describe('visible', () => {
  it('shows everything for All and a role plus role-less tasks otherwise', () => {
    expect(visible(tasks, null)).toHaveLength(4);
    expect(visible(tasks, 'admin').map((x) => x.id)).toEqual([1, 3]);
    expect(visible([t(9, undefined)], 'admin')).toHaveLength(1);
  });
});

it('falls back to All for a pick no longer offered', () => {
  const roles = pickerRoles(['guest'], []);
  expect(resolvePick('guest', roles)).toBe('guest');
  expect(resolvePick('admin', roles)).toBeNull();
});

it('advances within the picked role after a verdict', () => {
  const view = visible(tasks, 'admin');
  expect(nextAfter(view, 1)).toBe(3);
});

describe('pickKey', () => {
  it('is stable per server and safe for SecureStore', () => {
    const a = pickKey({ host: '10.0.0.2', port: 7317, token: 'x' });
    expect(a).toBe(pickKey({ host: '10.0.0.2', port: 7317, token: 'other' }));
    expect(a).not.toBe(pickKey({ host: '10.0.0.3', port: 7317, token: 'x' }));
    expect(a).toMatch(/^eyeball\.rolePick\.[0-9a-f]+$/);
  });
});

describe('tier', () => {
  const mixed = [{ ...t(1, 'admin'), paid: true }, t(2, 'admin'), { ...t(3, null), paid: true }];
  it('splits free and paid, with a missing flag counted as free', () => {
    expect(byTier(mixed, 'free').map((x) => x.id)).toEqual([2]);
    expect(byTier(mixed, 'paid').map((x) => x.id)).toEqual([1, 3]);
    expect(byTier(mixed, null)).toHaveLength(3);
  });
  it('combines with a role pick', () => {
    expect(byTier(visible(mixed, 'admin'), 'paid').map((x) => x.id)).toEqual([1, 3]);
  });
  it('drops a saved tier when nothing is paid', () => {
    expect(hasPaid([t(1, null)])).toBe(false);
    expect(resolveTier('paid', [t(1, null)])).toBeNull();
    expect(resolveTier('paid', mixed)).toBe('paid');
  });
});
```

- [ ] **Step 3: Run them to verify they fail**

Run: `cd mobile && npx jest src/roles.test.ts src/api.test.ts`
Expected: FAIL, because `./roles` is missing.

- [ ] **Step 4: Implement `mobile/src/roles.ts`**

```ts
import type { Connection, Task } from './types';

/** Mirrors web/src/lib/roles.ts — mobile does not import web code. */
export interface PickerRole { name: string; undeclared: boolean }

export function pickerRoles(declared: string[], tasks: Task[]): PickerRole[] {
  const out = declared.map((name) => ({ name, undeclared: false }));
  const known = new Set(declared);
  for (const t of tasks) {
    if (t.role && !known.has(t.role)) {
      known.add(t.role);
      out.push({ name: t.role, undeclared: true });
    }
  }
  return out;
}

/** null is All; a role shows its own checks plus the role-less ones. */
export function visible(tasks: Task[], pick: string | null): Task[] {
  if (pick === null) return tasks;
  return tasks.filter((t) => t.role === pick || t.role == null);
}

export function resolvePick(saved: string | null, roles: PickerRole[]): string | null {
  return saved !== null && roles.some((r) => r.name === saved) ? saved : null;
}

/** One remembered pick per server. SecureStore keys allow only
 * alphanumerics, `.`, `-` and `_`, hence a hash rather than the host. */
export function pickKey(conn: Connection): string {
  let h = 5381;
  for (const ch of `${conn.host}:${conn.port}`) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0;
  return `eyeball.rolePick.${h.toString(16)}`;
}

export type Tier = 'free' | 'paid';

/** null is All; Free is everything not marked paid. */
export function byTier(tasks: Task[], tier: Tier | null): Task[] {
  if (tier === null) return tasks;
  return tasks.filter((t) => (t.paid === true) === (tier === 'paid'));
}

export function hasPaid(tasks: Task[]): boolean {
  return tasks.some((t) => t.paid === true);
}

/** No paid task listed, no tier filter on screen — so none in effect. */
export function resolveTier(saved: Tier | null, tasks: Task[]): Tier | null {
  return hasPaid(tasks) ? saved : null;
}
```

The queue lists only pending and screened tasks, so there is no archived check here.

`mobile/src/rolePick.ts`:

```ts
import * as SecureStore from 'expo-secure-store';
import { pickKey } from './roles';
import type { Connection } from './types';

export async function loadPick(conn: Connection): Promise<string | null> {
  try {
    const raw = await SecureStore.getItemAsync(pickKey(conn));
    const value = raw === null ? null : JSON.parse(raw);
    return typeof value === 'string' ? value : null;
  } catch {
    return null;
  }
}

export async function savePick(conn: Connection, pick: string | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(pickKey(conn), JSON.stringify(pick));
  } catch {
    // Not remembered; the picker still works for this session.
  }
}

export async function loadTier(conn: Connection): Promise<Tier | null> {
  try {
    const raw = await SecureStore.getItemAsync(`${pickKey(conn)}.tier`);
    const value = raw === null ? null : JSON.parse(raw);
    return value === 'free' || value === 'paid' ? value : null;
  } catch {
    return null;
  }
}

export async function saveTier(conn: Connection, tier: Tier | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(`${pickKey(conn)}.tier`, JSON.stringify(tier));
  } catch {
    // Not remembered; the filter still works for this session.
  }
}
```

Its import line becomes `import { pickKey, type Tier } from './roles';`.

- [ ] **Step 5: `QueueContext` exposes `roles`**

- Import `rolesOf`.
- Add `roles: string[]` to `QueueState`, with `const [roles, setRoles] = useState<string[]>([])`.
- In the once-per-connection effect, reset with `setRoles([])` next to `setRole('owner')`.
- In the `.then`, call `setRoles(rolesOf(c))` beside `setRole(roleOf(c))`, under the same live/current guard.
- Add `roles` to the memoised `value` and to its dependency list.

Roles are read once per connection, like `role`. A roles edit on the server shows up after reconnecting or restarting the app, which is acceptable for a setting that rarely changes. Put that in a comment.

- [ ] **Step 6: Implement `mobile/src/RolePicker.tsx`**

One horizontal bar holds both groups: the role chips, then the tier chips when `tier` is given.

```tsx
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import type { PickerRole, Tier } from './roles';
import { useColors } from './theme';

interface Props {
  roles: PickerRole[];
  pick: string | null;
  count: (pick: string | null) => number;
  onPick: (pick: string | null) => void;
  /** Present only once some listed task is paid. */
  tier?: { pick: Tier | null; count: (tier: Tier | null) => number; onPick: (tier: Tier | null) => void };
}

interface Chip { key: string; label: string; on: boolean; undeclared: boolean; count: number; press: () => void }

export function RolePicker({ roles, pick, count, onPick, tier }: Props) {
  const colors = useColors();
  if (!roles.length && !tier) return null;
  const roleChips: Chip[] = roles.length
    ? [
        { key: 'r*', label: 'All', on: pick === null, undeclared: false, count: count(null), press: () => onPick(null) },
        ...roles.map((r) => ({
          key: `r:${r.name}`, label: r.name, on: pick === r.name, undeclared: r.undeclared,
          count: count(r.name), press: () => onPick(r.name),
        })),
      ]
    : [];
  const tierChips: Chip[] = tier
    ? ([[null, 'All'], ['free', 'Free'], ['paid', 'Paid']] as [Tier | null, string][]).map(([value, label]) => ({
        key: `t:${label}`, label, on: tier.pick === value, undeclared: false,
        count: tier.count(value), press: () => tier.onPick(value),
      }))
    : [];
  const render = (c: Chip) => (
    <Pressable
      key={c.key}
      onPress={c.press}
      accessibilityRole="button"
      accessibilityState={{ selected: c.on }}
      accessibilityHint={c.undeclared ? 'undeclared role' : undefined}
      style={[
        styles.chip,
        { borderColor: c.on ? colors.text : colors.border, backgroundColor: c.on ? colors.card : 'transparent' },
        c.undeclared && styles.undeclared,
      ]}
    >
      <Text style={{ color: colors.text, fontSize: 14 }}>
        {c.label} <Text style={{ color: colors.muted }}>{c.count}</Text>
      </Text>
    </Pressable>
  );
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.bar} contentContainerStyle={styles.row}>
      {roleChips.map(render)}
      {roleChips.length > 0 && tierChips.length > 0 && (
        <View style={[styles.divider, { backgroundColor: colors.border }]} />
      )}
      {tierChips.map(render)}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  bar: { flexGrow: 0 },
  row: { gap: 8, paddingHorizontal: 16, paddingVertical: 10, alignItems: 'center' },
  chip: { borderWidth: 1, borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6 },
  undeclared: { opacity: 0.6 },
  divider: { width: StyleSheet.hairlineWidth, alignSelf: 'stretch', marginHorizontal: 4 },
});
```


- [ ] **Step 7: Wire `app/queue.tsx`**

- Imports:
  - `import { RolePicker } from '@/RolePicker';`
  - `import { byTier, hasPaid, pickerRoles, resolvePick, resolveTier, visible, type Tier } from '@/roles';`
  - `import { loadPick, loadTier, savePick, saveTier } from '@/rolePick';`
- Take `roles` from `useQueue()`.
- Add the pick state, loaded per connection. Put it above the early returns, as every hook must be:

```tsx
  const [pick, setPick] = useState<string | null>(null);
  const [tierPick, setTierPick] = useState<Tier | null>(null);
  useEffect(() => {
    setPick(null);
    setTierPick(null);
    if (!conn) return;
    let live = true;
    loadPick(conn).then((p) => { if (live) setPick(p); });
    loadTier(conn).then((t) => { if (live) setTierPick(t); });
    return () => { live = false; };
  }, [conn]);
```

- Replace `const tasks = list?.tasks ?? [];` with:

```tsx
  const all = list?.tasks ?? [];
  const pickerList = pickerRoles(roles, all);
  const effective = resolvePick(pick, pickerList);
  const tier = resolveTier(tierPick, all);
  const inTier = byTier(all, tier);
  const tasks = visible(inTier, effective);
  const choose = (next: string | null) => {
    setPick(next);
    // Back to "follow the top" of the new list: the open check may be hidden now.
    setSelected(null);
    if (conn) void savePick(conn, next);
  };
  const chooseTier = (next: Tier | null) => {
    setTierPick(next);
    setSelected(null);
    if (conn) void saveTier(conn, next);
  };
```

- The header line becomes `{list && <Text …>{headerLine({ ...list, tasks })}</Text>}`.
- Build the picker element:

```tsx
  const picker = (
    <RolePicker
      roles={pickerList}
      pick={effective}
      count={(p) => visible(inTier, p).length}
      onPick={choose}
      tier={hasPaid(all)
        ? { pick: tier, count: (t) => visible(byTier(all, t), effective).length, onPick: chooseTier }
        : undefined}
    />
  );
```

- Row tags: after the title `Text` in `renderItem`, add:

```tsx
            {pickerList.length > 0 && effective === null && item.role ? (
              <Text style={[styles.roleTag, { color: colors.muted, borderColor: colors.border }]}>{item.role}</Text>
            ) : null}
            {pickerList.length > 0 && effective !== null && !item.role ? (
              <Text style={[styles.roleTag, { color: colors.muted, borderColor: colors.border }]}>any role</Text>
            ) : null}
            {item.paid === true ? (
              <Text style={[styles.roleTag, { color: colors.pass, borderColor: colors.pass }]}>paid</Text>
            ) : null}
```

  - Add the style `roleTag: { fontSize: 11, borderWidth: 1, borderRadius: 8, paddingHorizontal: 6, overflow: 'hidden' }`.
  - If `useColors()` has no `pass` colour, use the one the verdict Pass button uses. Check `src/theme.ts`.
- Phone layout: `return (<>{header}<View style={{ flex: 1 }}>{picker}{queue}</View></>);`.
- Split layout: the list column becomes `<View style={[styles.splitList, { borderColor: colors.border }]}>{picker}{queue}</View>`.
- `nextAfter(tasks, shown)` already receives the filtered `tasks`, so leave it as is.

- [ ] **Step 8: Role and tier in the check pane**

In `mobile/src/CheckPane.tsx`, the meta `Text` becomes:

```tsx
          {task.path}
          {task.feature ? ` · ${task.feature}` : ''}
          {task.role ? ` · role: ${task.role}` : ''}
          {task.paid === true ? ' · paid' : ''}
```

- [ ] **Step 9: Run the mobile suite and the type check**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: PASS

- [ ] **Step 10: Commit**

```bash
git add mobile/src mobile/app/queue.tsx
git commit -m "feat(mobile): role and tier pickers on the queue, remembered per connection"
```

---

## After the last task

- The controller files eyeball checks for the manual verification, with feature `per-role-tasks`:
  - the web picker filters and remembers the pick;
  - the roles field saves and the picker follows;
  - an undeclared chip appears after removing a role;
  - the tier filter appears once a task is paid, and combines with the role pick;
  - the mobile pickers work on phone and in tablet split view.
- Update the spec's `Status:` to `implemented`.
