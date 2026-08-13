# Eyeball Tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a per-repo local app plus MCP server where coding agents file visual-verification tasks and a human clears them from a browser dashboard without any AI session running.

**Architecture:** One Python package `eyeball` with a single SQLite-touching module (`store.py`) and two thin adapters over it — a FastAPI web server and a FastMCP stdio server. The two run as separate OS processes sharing one WAL-mode SQLite file; neither talks to the other over HTTP. A React dashboard is built by Vite into `src/eyeball/static/` and served by FastAPI.

**Tech Stack:** Python 3.12+ (dev machine has 3.14.4), uv, FastAPI, uvicorn, FastMCP, stdlib sqlite3, pytest, httpx; React 19 + TypeScript + Vite + Vitest.

## Global Constraints

- **The agent can never set `passed`.** `store.set_verdict()` takes an `actor` argument and raises `PermissionDenied` when `actor == "agent"`. The MCP layer never calls it at all. Both facts are tested.
- **`store.py` is the only module that opens or queries SQLite.** No `sqlite3` import anywhere else in `src/eyeball/` except `store.py`. A test enforces this.
- Statuses are exactly: `pending`, `passed`, `failed`, `archived`. `archived` is terminal and immutable.
- Failing a task requires a non-empty note (after `.strip()`).
- Every SQLite connection: `journal_mode=WAL`, `busy_timeout=5000`, `row_factory=sqlite3.Row`.
- All timestamps are UTC ISO-8601 strings via `datetime.now(timezone.utc).isoformat()`.
- `eyeball digest` **always exits 0**, no matter what fails.
- `eyeball init` is idempotent — merges into existing JSON config files, never clobbers an existing DB or `config.json`.
- Default config: `{"base_url": "http://localhost:3000", "port": 7317}`.
- `files` is stored as a JSON array string in SQLite and always surfaces to callers as a Python `list[str]`.
- Repo-relative paths in `files`; task `path` is a URL path like `/checkout?step=2`.

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml` | Package metadata, deps, `eyeball` console script |
| `src/eyeball/errors.py` | `EyeballError`, `NotFound`, `ValidationError`, `TransitionError`, `PermissionDenied` |
| `src/eyeball/store.py` | Schema, connection, every query and transition rule |
| `src/eyeball/gitctx.py` | Repo root, branch, commit capture |
| `src/eyeball/config.py` | `.eyeball/` discovery, `config.json` load/save |
| `src/eyeball/digest.py` | Render the SessionStart digest string |
| `src/eyeball/api.py` | FastAPI app: REST + SSE + static mount |
| `src/eyeball/mcp_server.py` | FastMCP tool definitions |
| `src/eyeball/cli.py` | `serve` \| `mcp` \| `init` \| `digest` |
| `src/eyeball/install/SKILL.md` | Skill installed into the target repo |
| `src/eyeball/install/setup.py` | The `init` command's file-writing logic |
| `src/eyeball/static/` | Vite build output (gitignored, built artifact) |
| `web/src/lib/queue.ts` | Pure grouping/sorting logic (the only unit-tested frontend code) |
| `web/src/lib/api.ts` | Fetch wrappers + SSE subscription |
| `web/src/App.tsx` | Layout, selection state, keyboard handling |
| `web/src/components/QueueRail.tsx` | Left rail: three zones, feature groups |
| `web/src/components/PreviewPane.tsx` | Iframe + framing-failure fallback |
| `web/src/components/VerdictPanel.tsx` | `what_to_check` + Pass/Fail + note |

---

### Task 1: Project scaffold, errors, and the SQLite schema

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/eyeball/__init__.py`, `src/eyeball/errors.py`, `src/eyeball/store.py`
- Test: `tests/test_store_schema.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: nothing
- Produces: `store.connect(db_path: Path) -> sqlite3.Connection`, `store.init_db(db_path: Path) -> None`, `store.PENDING/PASSED/FAILED/ARCHIVED` string constants, the exception classes in `errors.py`, and the pytest fixture `conn`.

- [ ] **Step 1: Create the package skeleton**

`pyproject.toml`:

```toml
[project]
name = "eyeball"
version = "0.1.0"
description = "Per-repo visual verification tracker for coding agents and their humans"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.32",
    "fastmcp>=2.0",
]

[project.scripts]
eyeball = "eyeball.cli:main"

[dependency-groups]
dev = ["pytest>=8.0", "httpx>=0.28"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/eyeball"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`.gitignore`:

```
__pycache__/
*.pyc
.venv/
.eyeball/
src/eyeball/static/
web/node_modules/
web/dist/
.pytest_cache/
```

Create empty `src/eyeball/__init__.py`.

- [ ] **Step 2: Write `errors.py`**

```python
class EyeballError(Exception):
    """Base for all eyeball errors."""


class NotFound(EyeballError):
    """No task with that id."""


class ValidationError(EyeballError):
    """Caller supplied a bad field value."""


class TransitionError(EyeballError):
    """Illegal status transition."""


class PermissionDenied(EyeballError):
    """The actor is not allowed to perform this transition."""
```

- [ ] **Step 3: Write the failing schema test**

`tests/conftest.py`:

```python
import pytest

from eyeball import store


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "db.sqlite"


@pytest.fixture
def conn(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    yield c
    c.close()
```

`tests/test_store_schema.py`:

```python
from eyeball import store


def test_init_db_creates_tasks_table(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    cols = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
    assert cols == {
        "id", "title", "path", "what_to_check", "status", "note",
        "feature", "priority", "branch", "commit_sha", "files",
        "created_at", "updated_at", "resolved_at",
    }
    c.close()


def test_init_db_is_idempotent(db_path):
    store.init_db(db_path)
    store.init_db(db_path)
    c = store.connect(db_path)
    assert c.execute("SELECT count(*) AS n FROM tasks").fetchone()["n"] == 0
    c.close()


def test_connect_uses_wal_and_row_factory(conn):
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    row = conn.execute("SELECT 1 AS one").fetchone()
    assert row["one"] == 1


def test_init_db_creates_parent_directory(tmp_path):
    nested = tmp_path / "deep" / ".eyeball" / "db.sqlite"
    store.init_db(nested)
    assert nested.exists()
```

- [ ] **Step 4: Run the tests to verify they fail**

Run: `uv run pytest tests/test_store_schema.py -v`
Expected: FAIL — `ModuleNotFoundError` or `AttributeError: module 'eyeball.store' has no attribute 'init_db'`.

- [ ] **Step 5: Implement the top of `store.py`**

```python
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .errors import NotFound, PermissionDenied, TransitionError, ValidationError

PENDING = "pending"
PASSED = "passed"
FAILED = "failed"
ARCHIVED = "archived"
STATUSES = (PENDING, PASSED, FAILED, ARCHIVED)

PRIORITIES = ("high", "normal", "low")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id            INTEGER PRIMARY KEY,
  title         TEXT NOT NULL,
  path          TEXT NOT NULL,
  what_to_check TEXT NOT NULL,
  status        TEXT NOT NULL,
  note          TEXT,
  feature       TEXT,
  priority      TEXT NOT NULL DEFAULT 'normal',
  branch        TEXT,
  commit_sha    TEXT,
  files         TEXT NOT NULL DEFAULT '[]',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  resolved_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status  ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_feature ON tasks(feature);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


def _row_to_task(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["files"] = json.loads(task["files"] or "[]")
    return task
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run pytest tests/test_store_schema.py -v`
Expected: 4 passed.

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml .gitignore src/eyeball tests/
git commit -m "feat: package scaffold, error types, and SQLite schema"
```

---

### Task 2: `create_task` and `get_task`

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_create.py`

**Interfaces:**
- Consumes: `store.connect`, `store.init_db`, `_row_to_task`, `_now`, the `conn` fixture
- Produces:
  - `store.create_task(conn, *, title, path, what_to_check, feature=None, priority="normal", files=None, branch=None, commit_sha=None) -> dict`
  - `store.get_task(conn, task_id: int) -> dict` (raises `NotFound`)
  - Task dicts always carry keys: `id, title, path, what_to_check, status, note, feature, priority, branch, commit_sha, files, created_at, updated_at, resolved_at`, with `files` a `list[str]`.

- [ ] **Step 1: Write the failing tests**

`tests/test_store_create.py`:

```python
import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError


def test_create_returns_a_pending_task(conn):
    task = store.create_task(
        conn,
        title="Cart badge live-updates",
        path="/cart",
        what_to_check="Badge count increases without a page refresh after adding an item",
    )
    assert task["id"] > 0
    assert task["status"] == store.PENDING
    assert task["priority"] == "normal"
    assert task["files"] == []
    assert task["note"] is None
    assert task["resolved_at"] is None
    assert task["created_at"] == task["updated_at"]


def test_create_persists_all_optional_fields(conn):
    task = store.create_task(
        conn,
        title="Mobile layout",
        path="/checkout?step=2",
        what_to_check="Pay button does not overlap the footer at 375px wide",
        feature="checkout redesign",
        priority="high",
        files=["src/checkout/Pay.tsx", "src/checkout/styles.css"],
        branch="feat/checkout",
        commit_sha="abc1234",
    )
    fetched = store.get_task(conn, task["id"])
    assert fetched["feature"] == "checkout redesign"
    assert fetched["priority"] == "high"
    assert fetched["files"] == ["src/checkout/Pay.tsx", "src/checkout/styles.css"]
    assert fetched["branch"] == "feat/checkout"
    assert fetched["commit_sha"] == "abc1234"


@pytest.mark.parametrize("field", ["title", "path", "what_to_check"])
def test_create_rejects_blank_required_fields(conn, field):
    kwargs = {"title": "t", "path": "/p", "what_to_check": "w"}
    kwargs[field] = "   "
    with pytest.raises(ValidationError):
        store.create_task(conn, **kwargs)


def test_create_rejects_unknown_priority(conn):
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", priority="urgent"
        )


def test_create_rejects_non_list_files(conn):
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", files="src/a.tsx"
        )


def test_get_task_raises_not_found(conn):
    with pytest.raises(NotFound):
        store.get_task(conn, 999)
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_create.py -v`
Expected: FAIL — `AttributeError: module 'eyeball.store' has no attribute 'create_task'`.

- [ ] **Step 3: Implement**

Append to `src/eyeball/store.py`:

```python
def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} is required and must be non-empty text")
    return value.strip()


def _validate_files(files: object) -> str:
    if files is None:
        return "[]"
    if not isinstance(files, (list, tuple)) or not all(
        isinstance(f, str) for f in files
    ):
        raise ValidationError("files must be a list of repo-relative path strings")
    return json.dumps(list(files))


def create_task(
    conn: sqlite3.Connection,
    *,
    title: str,
    path: str,
    what_to_check: str,
    feature: str | None = None,
    priority: str = "normal",
    files: list[str] | None = None,
    branch: str | None = None,
    commit_sha: str | None = None,
) -> dict:
    title = _require_text(title, "title")
    path = _require_text(path, "path")
    what_to_check = _require_text(what_to_check, "what_to_check")
    if priority not in PRIORITIES:
        raise ValidationError(f"priority must be one of {PRIORITIES}, got {priority!r}")
    files_json = _validate_files(files)

    now = _now()
    cur = conn.execute(
        """
        INSERT INTO tasks (title, path, what_to_check, status, feature, priority,
                           branch, commit_sha, files, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            title, path, what_to_check, PENDING, feature, priority,
            branch, commit_sha, files_json, now, now,
        ),
    )
    conn.commit()
    return get_task(conn, cur.lastrowid)


def get_task(conn: sqlite3.Connection, task_id: int) -> dict:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NotFound(f"no eyeball task with id {task_id}")
    return _row_to_task(row)
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_store_create.py -v`
Expected: 8 passed (the parametrized test counts as 3).

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/test_store_create.py
git commit -m "feat: create_task and get_task with field validation"
```

---

### Task 3: `list_tasks` — filters and ordering

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_list.py`

**Interfaces:**
- Consumes: `store.create_task`, `store.get_task`
- Produces: `store.list_tasks(conn, *, status=None, feature=None, path_prefix=None, file_prefix=None) -> list[dict]`
  - `status` accepts a string or a list of strings.
  - With no `status`, returns `failed` first then `pending`; `passed` and `archived` are excluded.
  - `archived` only ever appears when explicitly requested.
  - Within a status group: `high` before `normal` before `low`, then oldest `created_at` first.

- [ ] **Step 1: Write the failing tests**

`tests/test_store_list.py`:

```python
from eyeball import store


def mk(conn, **kw):
    kw.setdefault("title", "t")
    kw.setdefault("path", "/p")
    kw.setdefault("what_to_check", "w")
    return store.create_task(conn, **kw)


def test_default_returns_failed_before_pending_and_hides_resolved(conn):
    pending = mk(conn, title="pending one")
    failed = mk(conn, title="failed one")
    passed = mk(conn, title="passed one")
    store.set_verdict(conn, failed["id"], "fail", note="broken", actor="human")
    store.set_verdict(conn, passed["id"], "pass", actor="human")

    titles = [t["title"] for t in store.list_tasks(conn)]
    assert titles == ["failed one", "pending one"]
    assert pending["id"] not in (None,)


def test_archived_excluded_unless_requested(conn):
    task = mk(conn, title="gone")
    store.archive_task(conn, task["id"], reason="feature removed")
    assert store.list_tasks(conn) == []
    assert [t["title"] for t in store.list_tasks(conn, status="archived")] == ["gone"]


def test_priority_then_age_ordering(conn):
    low = mk(conn, title="low", priority="low")
    high = mk(conn, title="high", priority="high")
    normal_old = mk(conn, title="normal old")
    normal_new = mk(conn, title="normal new")
    assert [t["title"] for t in store.list_tasks(conn)] == [
        "high", "normal old", "normal new", "low",
    ]
    assert low["priority"] == "low" and high["priority"] == "high"


def test_filter_by_feature(conn):
    mk(conn, title="a", feature="checkout")
    mk(conn, title="b", feature="search")
    assert [t["title"] for t in store.list_tasks(conn, feature="checkout")] == ["a"]


def test_filter_by_path_prefix(conn):
    mk(conn, title="a", path="/checkout/review")
    mk(conn, title="b", path="/cart")
    assert [t["title"] for t in store.list_tasks(conn, path_prefix="/checkout")] == ["a"]


def test_filter_by_file_prefix(conn):
    mk(conn, title="a", files=["src/checkout/Pay.tsx"])
    mk(conn, title="b", files=["src/search/Box.tsx"])
    mk(conn, title="c", files=[])
    got = [t["title"] for t in store.list_tasks(conn, file_prefix="src/checkout")]
    assert got == ["a"]


def test_status_accepts_a_list(conn):
    p = mk(conn, title="p")
    f = mk(conn, title="f")
    store.set_verdict(conn, f["id"], "fail", note="x", actor="human")
    got = {t["title"] for t in store.list_tasks(conn, status=["pending", "failed"])}
    assert got == {"p", "f"}
    assert p["status"] == "pending"
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_list.py -v`
Expected: FAIL — `AttributeError: ... has no attribute 'list_tasks'`.

Note: these tests also reference `set_verdict` and `archive_task` from Tasks 4 and 5. Implement `list_tasks` now; this file will not go fully green until Task 5. That is expected — run the ordering, feature, path_prefix and file_prefix tests in isolation with `-k` at Step 4 and let the rest fail until Task 5 closes them.

- [ ] **Step 3: Implement**

Append to `src/eyeball/store.py`:

```python
_PRIORITY_RANK = "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END"
_STATUS_RANK = f"CASE status WHEN '{FAILED}' THEN 0 WHEN '{PENDING}' THEN 1 " \
               f"WHEN '{PASSED}' THEN 2 ELSE 3 END"


def list_tasks(
    conn: sqlite3.Connection,
    *,
    status: str | list[str] | None = None,
    feature: str | None = None,
    path_prefix: str | None = None,
    file_prefix: str | None = None,
) -> list[dict]:
    where: list[str] = []
    params: list[object] = []

    if status is None:
        statuses = [FAILED, PENDING]
    elif isinstance(status, str):
        statuses = [status]
    else:
        statuses = list(status)
    for s in statuses:
        if s not in STATUSES:
            raise ValidationError(f"unknown status {s!r}")
    where.append(f"status IN ({','.join('?' * len(statuses))})")
    params.extend(statuses)

    if feature is not None:
        where.append("feature = ?")
        params.append(feature)
    if path_prefix is not None:
        where.append("path LIKE ? ESCAPE '\\'")
        params.append(_like_prefix(path_prefix))
    if file_prefix is not None:
        # files is a JSON array; match any element starting with the prefix.
        where.append(
            "EXISTS (SELECT 1 FROM json_each(tasks.files) "
            "WHERE json_each.value LIKE ? ESCAPE '\\')"
        )
        params.append(_like_prefix(file_prefix))

    sql = (
        "SELECT * FROM tasks WHERE "
        + " AND ".join(where)
        + f" ORDER BY {_STATUS_RANK}, {_PRIORITY_RANK}, created_at, id"
    )
    return [_row_to_task(r) for r in conn.execute(sql, params)]


def _like_prefix(prefix: str) -> str:
    escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return escaped + "%"
```

- [ ] **Step 4: Run the subset that does not depend on later tasks**

Run: `uv run pytest tests/test_store_list.py -v -k "ordering or feature or path_prefix or file_prefix"`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/test_store_list.py
git commit -m "feat: list_tasks with status/feature/path/file filters and ranked ordering"
```

---

### Task 4: `set_verdict` — the human-only transition

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_verdict.py`

**Interfaces:**
- Consumes: `store.create_task`, `store.get_task`
- Produces: `store.set_verdict(conn, task_id, verdict, note=None, *, actor) -> dict`
  - `verdict` is `"pass"` or `"fail"`.
  - `actor` is `"human"` or `"agent"`; `"agent"` always raises `PermissionDenied`.
  - `"fail"` requires a non-empty `note`.
  - `"pass"` clears `note` to `None`.
  - Re-verdicting a `passed` or `failed` task is allowed; re-verdicting `archived` raises `TransitionError`.
  - Sets `resolved_at`.

This task encodes the central invariant of the whole product. Its tests are the most important in the suite.

- [ ] **Step 1: Write the failing tests**

`tests/test_store_verdict.py`:

```python
import pytest

from eyeball import store
from eyeball.errors import PermissionDenied, TransitionError, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(
        conn, title="t", path="/p", what_to_check="w"
    )


def test_agent_cannot_pass_a_task(conn, task):
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, task["id"], "pass", actor="agent")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_agent_cannot_fail_a_task_either(conn, task):
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, task["id"], "fail", note="x", actor="agent")


def test_human_pass_sets_passed_and_resolved_at(conn, task):
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED
    assert out["resolved_at"] is not None
    assert out["note"] is None


def test_human_fail_records_the_note(conn, task):
    out = store.set_verdict(
        conn, task["id"], "fail", note="badge only updates after refresh", actor="human"
    )
    assert out["status"] == store.FAILED
    assert out["note"] == "badge only updates after refresh"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_fail_requires_a_non_empty_note(conn, task, note):
    with pytest.raises(ValidationError):
        store.set_verdict(conn, task["id"], "fail", note=note, actor="human")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_pass_clears_a_previous_failure_note(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED
    assert out["note"] is None


def test_cannot_verdict_an_archived_task(conn, task):
    store.archive_task(conn, task["id"], reason="obsolete")
    with pytest.raises(TransitionError):
        store.set_verdict(conn, task["id"], "pass", actor="human")


def test_unknown_verdict_rejected(conn, task):
    with pytest.raises(ValidationError):
        store.set_verdict(conn, task["id"], "maybe", actor="human")
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_verdict.py -v`
Expected: FAIL — `AttributeError: ... has no attribute 'set_verdict'`.

- [ ] **Step 3: Implement**

Append to `src/eyeball/store.py`:

```python
HUMAN = "human"
AGENT = "agent"


def set_verdict(
    conn: sqlite3.Connection,
    task_id: int,
    verdict: str,
    note: str | None = None,
    *,
    actor: str,
) -> dict:
    """Record a human's verdict. Agents are structurally barred from this path."""
    if actor != HUMAN:
        raise PermissionDenied(
            "only a human can record an eyeball verdict; "
            "agents may call reopen_task or archive_task"
        )
    if verdict not in ("pass", "fail"):
        raise ValidationError(f"verdict must be 'pass' or 'fail', got {verdict!r}")

    current = get_task(conn, task_id)
    if current["status"] == ARCHIVED:
        raise TransitionError(
            f"task {task_id} is archived and cannot be re-verdicted"
        )

    if verdict == "fail":
        if not isinstance(note, str) or not note.strip():
            raise ValidationError(
                "failing a task requires a note explaining what is wrong"
            )
        new_status, new_note = FAILED, note.strip()
    else:
        new_status, new_note = PASSED, None

    now = _now()
    conn.execute(
        "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ? "
        "WHERE id = ?",
        (new_status, new_note, now, now, task_id),
    )
    conn.commit()
    return get_task(conn, task_id)
```

- [ ] **Step 4: Run all but the archive test**

Run: `uv run pytest tests/test_store_verdict.py -v -k "not archived"`
Expected: 9 passed. (`test_cannot_verdict_an_archived_task` needs Task 5.)

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/test_store_verdict.py
git commit -m "feat: set_verdict with human-only enforcement and mandatory fail notes"
```

---

### Task 5: `reopen_task`, `archive_task`, `update_task`

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_transitions.py`

**Interfaces:**
- Consumes: everything from Tasks 2–4
- Produces:
  - `store.reopen_task(conn, task_id, reason) -> dict` — `passed`/`failed` → `pending`; the reason is appended to `note` as `"reopened: <reason>"`; clears `resolved_at`. Reopening a `pending` task is a no-op returning the task unchanged. Reopening `archived` raises `TransitionError`.
  - `store.archive_task(conn, task_id, reason) -> dict` — any status → `archived`; records `"archived: <reason>"` in `note`. Requires a non-empty reason.
  - `store.update_task(conn, task_id, **fields) -> dict` — accepts only `title`, `path`, `what_to_check`, `feature`, `priority`, `files`. Any other key (notably `status` or `note`) raises `ValidationError`. Editing an `archived` task raises `TransitionError`.

- [ ] **Step 1: Write the failing tests**

`tests/test_store_transitions.py`:

```python
import pytest

from eyeball import store
from eyeball.errors import TransitionError, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def test_reopen_a_failed_task_returns_it_to_pending(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.reopen_task(conn, task["id"], reason="fixed the refresh bug")
    assert out["status"] == store.PENDING
    assert out["resolved_at"] is None
    assert "fixed the refresh bug" in out["note"]


def test_reopen_a_passed_task(conn, task):
    store.set_verdict(conn, task["id"], "pass", actor="human")
    out = store.reopen_task(conn, task["id"], reason="rewrote the component")
    assert out["status"] == store.PENDING


def test_reopen_pending_is_a_noop(conn, task):
    out = store.reopen_task(conn, task["id"], reason="whatever")
    assert out["status"] == store.PENDING


def test_reopen_requires_a_reason(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    with pytest.raises(ValidationError):
        store.reopen_task(conn, task["id"], reason="  ")


def test_archive_is_terminal(conn, task):
    out = store.archive_task(conn, task["id"], reason="feature removed")
    assert out["status"] == store.ARCHIVED
    assert "feature removed" in out["note"]
    with pytest.raises(TransitionError):
        store.reopen_task(conn, task["id"], reason="never mind")


def test_update_edits_allowed_fields(conn, task):
    out = store.update_task(
        conn, task["id"], title="new title", priority="high", files=["src/a.tsx"]
    )
    assert out["title"] == "new title"
    assert out["priority"] == "high"
    assert out["files"] == ["src/a.tsx"]


@pytest.mark.parametrize("field", ["status", "note", "resolved_at", "id"])
def test_update_rejects_protected_fields(conn, task, field):
    with pytest.raises(ValidationError):
        store.update_task(conn, task["id"], **{field: "passed"})


def test_update_rejects_an_archived_task(conn, task):
    store.archive_task(conn, task["id"], reason="gone")
    with pytest.raises(TransitionError):
        store.update_task(conn, task["id"], title="x")
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_transitions.py -v`
Expected: FAIL — `AttributeError: ... has no attribute 'reopen_task'`.

- [ ] **Step 3: Implement**

Append to `src/eyeball/store.py`:

```python
_EDITABLE = ("title", "path", "what_to_check", "feature", "priority", "files")


def reopen_task(conn: sqlite3.Connection, task_id: int, reason: str) -> dict:
    reason = _require_text(reason, "reason")
    current = get_task(conn, task_id)
    if current["status"] == ARCHIVED:
        raise TransitionError(f"task {task_id} is archived and cannot be reopened")
    if current["status"] == PENDING:
        return current

    note = f"reopened: {reason}"
    if current["note"]:
        note = f"{current['note']}\nreopened: {reason}"
    conn.execute(
        "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = NULL "
        "WHERE id = ?",
        (PENDING, note, _now(), task_id),
    )
    conn.commit()
    return get_task(conn, task_id)


def archive_task(conn: sqlite3.Connection, task_id: int, reason: str) -> dict:
    reason = _require_text(reason, "reason")
    current = get_task(conn, task_id)
    note = f"archived: {reason}"
    if current["note"]:
        note = f"{current['note']}\narchived: {reason}"
    now = _now()
    conn.execute(
        "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ? "
        "WHERE id = ?",
        (ARCHIVED, note, now, now, task_id),
    )
    conn.commit()
    return get_task(conn, task_id)


def update_task(conn: sqlite3.Connection, task_id: int, **fields) -> dict:
    unknown = [k for k in fields if k not in _EDITABLE]
    if unknown:
        raise ValidationError(
            f"cannot update {unknown!r}; editable fields are {list(_EDITABLE)}. "
            "Status and notes change only through verdicts, reopen, or archive."
        )
    current = get_task(conn, task_id)
    if current["status"] == ARCHIVED:
        raise TransitionError(f"task {task_id} is archived and cannot be edited")
    if not fields:
        return current

    sets, params = [], []
    for key, value in fields.items():
        if key in ("title", "path", "what_to_check"):
            value = _require_text(value, key)
        elif key == "priority":
            if value not in PRIORITIES:
                raise ValidationError(f"priority must be one of {PRIORITIES}")
        elif key == "files":
            value = _validate_files(value)
        sets.append(f"{key} = ?")
        params.append(value)

    sets.append("updated_at = ?")
    params.extend([_now(), task_id])
    conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", params)
    conn.commit()
    return get_task(conn, task_id)
```

- [ ] **Step 4: Run the whole store suite**

Run: `uv run pytest tests/ -v`
Expected: all store tests pass, including the previously deferred `test_cannot_verdict_an_archived_task`, `test_default_returns_failed_before_pending_and_hides_resolved`, `test_archived_excluded_unless_requested`, and `test_status_accepts_a_list`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/test_store_transitions.py
git commit -m "feat: reopen, archive, and field-restricted update transitions"
```

---

### Task 6: `counts` and the digest renderer

**Files:**
- Modify: `src/eyeball/store.py`
- Create: `src/eyeball/digest.py`
- Test: `tests/test_digest.py`

**Interfaces:**
- Consumes: `store.list_tasks`
- Produces:
  - `store.counts(conn) -> dict` with keys `pending`, `passed`, `failed`, `archived` (every key always present, zero-filled)
  - `digest.render(conn) -> str` — empty string when nothing is pending or failed

- [ ] **Step 1: Write the failing tests**

`tests/test_digest.py`:

```python
from eyeball import digest, store


def test_counts_are_zero_filled(conn):
    assert store.counts(conn) == {
        "pending": 0, "passed": 0, "failed": 0, "archived": 0
    }


def test_counts_reflect_statuses(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")
    store.set_verdict(conn, b["id"], "fail", note="broken", actor="human")
    assert store.counts(conn)["pending"] == 1
    assert store.counts(conn)["failed"] == 1
    assert a["status"] == store.PENDING


def test_digest_is_empty_when_nothing_outstanding(conn):
    assert digest.render(conn) == ""


def test_digest_leads_with_the_summary_line(conn):
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert digest.render(conn).splitlines()[0] == (
        "Eyeball: 0 FAILED awaiting fix, 1 pending review."
    )


def test_digest_lists_failed_tasks_with_their_notes(conn):
    t = store.create_task(
        conn, title="Cart badge live-updates", path="/cart", what_to_check="w"
    )
    store.set_verdict(
        conn, t["id"], "fail", note="badge only updates after refresh", actor="human"
    )
    out = digest.render(conn)
    assert f"#{t['id']} /cart" in out
    assert "Cart badge live-updates" in out
    assert "badge only updates after refresh" in out


def test_digest_truncates_a_long_queue(conn):
    for i in range(12):
        store.create_task(conn, title=f"t{i}", path="/p", what_to_check="w")
    out = digest.render(conn)
    assert "…and 2 more" in out
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_digest.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.digest'`.

- [ ] **Step 3: Implement `counts` in `store.py`**

```python
def counts(conn: sqlite3.Connection) -> dict:
    out = {s: 0 for s in STATUSES}
    for row in conn.execute("SELECT status, count(*) AS n FROM tasks GROUP BY status"):
        out[row["status"]] = row["n"]
    return out
```

- [ ] **Step 4: Implement `digest.py`**

```python
"""Render the SessionStart digest. Never raises for callers that catch nothing."""

from __future__ import annotations

import sqlite3

from . import store

MAX_LINES = 10


def render(conn: sqlite3.Connection) -> str:
    tasks = store.list_tasks(conn)  # failed first, then pending
    if not tasks:
        return ""

    c = store.counts(conn)
    lines = [
        f"Eyeball: {c['failed']} FAILED awaiting fix, "
        f"{c['pending']} pending review."
    ]
    for task in tasks[:MAX_LINES]:
        line = f"  #{task['id']} {task['path']}  \"{task['title']}\""
        if task["status"] == store.FAILED and task["note"]:
            first_note_line = task["note"].splitlines()[0]
            line += f" — \"{first_note_line}\""
        lines.append(line)

    remaining = len(tasks) - MAX_LINES
    if remaining > 0:
        lines.append(f"  …and {remaining} more")
    return "\n".join(lines)
```

- [ ] **Step 5: Run to verify it passes**

Run: `uv run pytest tests/test_digest.py -v`
Expected: 6 passed.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/store.py src/eyeball/digest.py tests/test_digest.py
git commit -m "feat: status counts and SessionStart digest renderer"
```

---

### Task 7: `gitctx.py` — branch and commit capture

**Files:**
- Create: `src/eyeball/gitctx.py`
- Test: `tests/test_gitctx.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `gitctx.repo_root(start: Path) -> Path | None`
  - `gitctx.capture(start: Path) -> tuple[str | None, str | None]` returning `(branch, commit_sha)`; `(None, None)` outside a repo, on a detached HEAD the branch is `None`, and on a repo with no commits the sha is `None`.

Every function shells out to `git` with a 5-second timeout and returns `None` rather than raising. Task creation must never fail because of git.

- [ ] **Step 1: Write the failing tests**

`tests/test_gitctx.py`:

```python
import subprocess

import pytest

from eyeball import gitctx


@pytest.fixture
def repo(tmp_path):
    def run(*args):
        subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True
        )

    run("init", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("hello")
    run("add", "-A")
    run("commit", "-m", "first")
    return tmp_path


def test_repo_root_found_from_a_subdirectory(repo):
    nested = repo / "src" / "deep"
    nested.mkdir(parents=True)
    assert gitctx.repo_root(nested) == repo


def test_repo_root_is_none_outside_a_repo(tmp_path):
    assert gitctx.repo_root(tmp_path) is None


def test_capture_returns_branch_and_sha(repo):
    branch, sha = gitctx.capture(repo)
    assert branch == "main"
    assert sha is not None and len(sha) == 40


def test_capture_outside_a_repo_returns_nones(tmp_path):
    assert gitctx.capture(tmp_path) == (None, None)


def test_capture_on_detached_head_has_no_branch(repo):
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(
        ["git", "checkout", sha], cwd=repo, check=True, capture_output=True
    )
    branch, got_sha = gitctx.capture(repo)
    assert branch is None
    assert got_sha == sha
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_gitctx.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.gitctx'`.

- [ ] **Step 3: Implement**

```python
"""Best-effort git context. Never raises — git problems must not block task creation."""

from __future__ import annotations

import subprocess
from pathlib import Path

TIMEOUT = 5.0


def _git(cwd: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    out = result.stdout.strip()
    return out or None


def repo_root(start: Path) -> Path | None:
    out = _git(Path(start), "rev-parse", "--show-toplevel")
    return Path(out) if out else None


def capture(start: Path) -> tuple[str | None, str | None]:
    """Return (branch, commit_sha); either may be None."""
    start = Path(start)
    if repo_root(start) is None:
        return (None, None)
    branch = _git(start, "symbolic-ref", "--short", "-q", "HEAD")
    sha = _git(start, "rev-parse", "HEAD")
    return (branch, sha)
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_gitctx.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/gitctx.py tests/test_gitctx.py
git commit -m "feat: best-effort git branch and commit capture"
```

---

### Task 8: `config.py` — `.eyeball/` discovery and settings

**Files:**
- Create: `src/eyeball/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `config.DIRNAME = ".eyeball"`, `config.DEFAULTS = {"base_url": "http://localhost:3000", "port": 7317}`
  - `config.find_dir(start: Path) -> Path | None` — walks up from `start` for a `.eyeball/` directory
  - `config.require_dir(start: Path) -> Path` — raises `NotFound` with the "run `eyeball init`" message
  - `config.db_path(eyeball_dir: Path) -> Path`
  - `config.load(eyeball_dir: Path) -> dict` — merges over `DEFAULTS`, tolerates a missing or corrupt file
  - `config.save(eyeball_dir: Path, values: dict) -> dict` — merges and writes, rejects unknown keys

- [ ] **Step 1: Write the failing tests**

`tests/test_config.py`:

```python
import pytest

from eyeball import config
from eyeball.errors import NotFound, ValidationError


def test_find_dir_walks_up(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    nested = tmp_path / "src" / "deep"
    nested.mkdir(parents=True)
    assert config.find_dir(nested) == tmp_path / ".eyeball"


def test_find_dir_returns_none_when_absent(tmp_path):
    assert config.find_dir(tmp_path) is None


def test_require_dir_error_names_the_fix(tmp_path):
    with pytest.raises(NotFound, match="eyeball init"):
        config.require_dir(tmp_path)


def test_load_returns_defaults_when_file_missing(tmp_path):
    assert config.load(tmp_path) == config.DEFAULTS


def test_load_survives_a_corrupt_file(tmp_path):
    (tmp_path / "config.json").write_text("{not json")
    assert config.load(tmp_path) == config.DEFAULTS


def test_save_merges_and_round_trips(tmp_path):
    config.save(tmp_path, {"base_url": "http://localhost:5173"})
    loaded = config.load(tmp_path)
    assert loaded["base_url"] == "http://localhost:5173"
    assert loaded["port"] == 7317


def test_save_rejects_unknown_keys(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"colour": "blue"})


def test_save_rejects_a_non_integer_port(tmp_path):
    with pytest.raises(ValidationError):
        config.save(tmp_path, {"port": "seven"})
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.config'`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import json
from pathlib import Path

from .errors import NotFound, ValidationError

DIRNAME = ".eyeball"
DEFAULTS = {"base_url": "http://localhost:3000", "port": 7317}


def find_dir(start: Path) -> Path | None:
    current = Path(start).resolve()
    for candidate in [current, *current.parents]:
        found = candidate / DIRNAME
        if found.is_dir():
            return found
    return None


def require_dir(start: Path) -> Path:
    found = find_dir(start)
    if found is None:
        raise NotFound(
            f"no {DIRNAME}/ directory found from {start}. "
            "Run `eyeball init` in the repository root first."
        )
    return found


def db_path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / "db.sqlite"


def _config_path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / "config.json"


def load(eyeball_dir: Path) -> dict:
    values = dict(DEFAULTS)
    path = _config_path(eyeball_dir)
    if path.exists():
        try:
            stored = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            stored = {}
        if isinstance(stored, dict):
            values.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return values


def save(eyeball_dir: Path, values: dict) -> dict:
    unknown = [k for k in values if k not in DEFAULTS]
    if unknown:
        raise ValidationError(f"unknown config keys {unknown!r}")
    if "port" in values and not isinstance(values["port"], int):
        raise ValidationError("port must be an integer")
    if "base_url" in values and not str(values["base_url"]).strip():
        raise ValidationError("base_url must be non-empty")

    merged = load(eyeball_dir)
    merged.update(values)
    if "base_url" in merged:
        merged["base_url"] = str(merged["base_url"]).rstrip("/")
    path = _config_path(eyeball_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return merged
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_config.py -v`
Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/config.py tests/test_config.py
git commit -m "feat: .eyeball discovery and config load/save"
```

---

### Task 9: `api.py` — the REST surface

**Files:**
- Create: `src/eyeball/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `store`, `config`
- Produces: `api.create_app(eyeball_dir: Path) -> FastAPI` with:
  - `GET  /api/tasks?status=&feature=&path_prefix=&file_prefix=` → `{"tasks": [...], "counts": {...}}`
  - `POST /api/tasks/{id}/verdict` body `{"verdict": "pass"|"fail", "note": str|null}` → the updated task; 400 on a blank fail note
  - `POST /api/tasks/{id}/archive` body `{"reason": str}` → the updated task
  - `GET  /api/config` → the config dict; `PUT /api/config` body `{"base_url": str}` → the merged config
  - 404 with `{"detail": ...}` on `NotFound`, 400 on `ValidationError`/`TransitionError`, 403 on `PermissionDenied`

The dashboard is the only caller, so every verdict call passes `actor="human"` — that is the single place in the codebase that does.

- [ ] **Step 1: Write the failing tests**

`tests/test_api.py`:

```python
import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def client(eyeball_dir):
    return TestClient(api.create_app(eyeball_dir))


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="Cart badge", path="/cart", what_to_check="Badge updates live"
    )
    conn.close()
    return t


def test_list_returns_tasks_and_counts(client, task):
    body = client.get("/api/tasks").json()
    assert [t["title"] for t in body["tasks"]] == ["Cart badge"]
    assert body["counts"]["pending"] == 1


def test_list_forwards_filters(client, task):
    assert client.get("/api/tasks", params={"feature": "nope"}).json()["tasks"] == []


def test_pass_verdict(client, task):
    r = client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["status"] == "passed"


def test_fail_verdict_records_note(client, task):
    r = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "fail", "note": "only updates after refresh"},
    )
    assert r.status_code == 200
    assert r.json()["note"] == "only updates after refresh"


def test_fail_without_note_is_400(client, task):
    r = client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "fail"})
    assert r.status_code == 400
    assert "note" in r.json()["detail"]


def test_verdict_on_missing_task_is_404(client):
    r = client.post("/api/tasks/999/verdict", json={"verdict": "pass"})
    assert r.status_code == 404


def test_archive_endpoint(client, task):
    r = client.post(f"/api/tasks/{task['id']}/archive", json={"reason": "removed"})
    assert r.status_code == 200
    assert r.json()["status"] == "archived"


def test_config_round_trip(client):
    assert client.get("/api/config").json()["port"] == 7317
    r = client.put("/api/config", json={"base_url": "http://localhost:5173"})
    assert r.status_code == 200
    assert client.get("/api/config").json()["base_url"] == "http://localhost:5173"
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_api.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.api'`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, store
from .errors import NotFound, PermissionDenied, TransitionError, ValidationError


class VerdictBody(BaseModel):
    verdict: str
    note: str | None = None


class ArchiveBody(BaseModel):
    reason: str


class ConfigBody(BaseModel):
    base_url: str | None = None
    port: int | None = None


def create_app(eyeball_dir: Path) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    app = FastAPI(title="Eyeball Tracker")

    def with_conn():
        return store.connect(db)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ValidationError)
    async def _invalid(_: Request, exc: ValidationError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(TransitionError)
    async def _transition(_: Request, exc: TransitionError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(PermissionDenied)
    async def _denied(_: Request, exc: PermissionDenied):
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.get("/api/tasks")
    def list_tasks(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
    ):
        conn = with_conn()
        try:
            return {
                "tasks": store.list_tasks(
                    conn,
                    status=status.split(",") if status else None,
                    feature=feature,
                    path_prefix=path_prefix,
                    file_prefix=file_prefix,
                ),
                "counts": store.counts(conn),
            }
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/verdict")
    def set_verdict(task_id: int, body: VerdictBody):
        conn = with_conn()
        try:
            # The dashboard is the only human-facing surface in the system.
            return store.set_verdict(
                conn, task_id, body.verdict, body.note, actor=store.HUMAN
            )
        finally:
            conn.close()

    @app.post("/api/tasks/{task_id}/archive")
    def archive(task_id: int, body: ArchiveBody):
        conn = with_conn()
        try:
            return store.archive_task(conn, task_id, body.reason)
        finally:
            conn.close()

    @app.get("/api/config")
    def get_config():
        return config.load(eyeball_dir)

    @app.put("/api/config")
    def put_config(body: ConfigBody):
        values = {k: v for k, v in body.model_dump().items() if v is not None}
        return config.save(eyeball_dir, values)

    _mount_static(app)
    return app


def _mount_static(app: FastAPI) -> None:
    """Serve the built dashboard if it exists. Absent during backend-only dev."""
    from fastapi.staticfiles import StaticFiles

    static_dir = Path(__file__).parent / "static"
    if (static_dir / "index.html").exists():
        app.mount(
            "/", StaticFiles(directory=str(static_dir), html=True), name="dashboard"
        )
```

Note on `HTTPException`: it is imported for future use by the SSE route in Task 10 and is otherwise unused here — the exception handlers cover every error path. If your linter objects, drop the import now and re-add it in Task 10.

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_api.py -v`
Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py tests/test_api.py
git commit -m "feat: REST API for tasks, verdicts, and config"
```

---

### Task 10: SSE — cross-process change notification

**Files:**
- Modify: `src/eyeball/api.py`
- Test: `tests/test_events.py`

**Interfaces:**
- Consumes: `store`, `api.create_app`
- Produces:
  - `store.change_token(conn) -> str` — a cheap fingerprint of table state, `"{count}:{max_updated_at}"`
  - `GET /api/events` — an SSE stream emitting `event: tasks\ndata: {"token": "..."}\n\n` whenever the token changes, plus a `: keepalive` comment every 15s

**Why polling rather than an in-process event bus:** the MCP server is a *separate OS process* writing to the same SQLite file. The web server can never receive an in-process signal when an agent files a task. The server therefore polls `change_token` every 2 seconds and pushes an SSE event on change. The client still gets push semantics; the poll is one indexed aggregate query and costs nothing at this scale.

- [ ] **Step 1: Write the failing tests**

`tests/test_events.py`:

```python
import json

from fastapi.testclient import TestClient

from eyeball import api, config, store


def test_change_token_moves_when_a_task_is_created(conn):
    before = store.change_token(conn)
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert store.change_token(conn) != before


def test_change_token_moves_when_a_verdict_is_recorded(conn):
    t = store.create_task(conn, title="a", path="/a", what_to_check="w")
    before = store.change_token(conn)
    store.set_verdict(conn, t["id"], "pass", actor="human")
    assert store.change_token(conn) != before


def test_change_token_is_stable_without_writes(conn):
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert store.change_token(conn) == store.change_token(conn)


def test_events_stream_emits_an_initial_token(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    client = TestClient(api.create_app(d))
    with client.stream("GET", "/api/events") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        payload = None
        for line in response.iter_lines():
            if line.startswith("data:"):
                payload = json.loads(line[len("data:"):])
                break
        assert "token" in payload
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_events.py -v`
Expected: FAIL — `AttributeError: ... has no attribute 'change_token'`.

- [ ] **Step 3: Add `change_token` to `store.py`**

```python
def change_token(conn: sqlite3.Connection) -> str:
    """Cheap fingerprint of table state, for cross-process change detection."""
    row = conn.execute(
        "SELECT count(*) AS n, coalesce(max(updated_at), '') AS m FROM tasks"
    ).fetchone()
    return f"{row['n']}:{row['m']}"
```

- [ ] **Step 4: Add the SSE route to `api.py`**

Insert inside `create_app`, before `_mount_static(app)`:

```python
    @app.get("/api/events")
    async def events():
        import asyncio

        from fastapi.responses import StreamingResponse

        async def stream():
            last_token = None
            keepalive_ticks = 0
            while True:
                conn = with_conn()
                try:
                    token = store.change_token(conn)
                finally:
                    conn.close()

                if token != last_token:
                    last_token = token
                    keepalive_ticks = 0
                    yield f'event: tasks\ndata: {{"token": "{token}"}}\n\n'
                else:
                    keepalive_ticks += 1
                    if keepalive_ticks >= 7:  # ~15s at a 2s poll
                        keepalive_ticks = 0
                        yield ": keepalive\n\n"
                await asyncio.sleep(POLL_SECONDS)

        return StreamingResponse(stream(), media_type="text/event-stream")
```

And at module level in `api.py`:

```python
POLL_SECONDS = 2.0
```

- [ ] **Step 5: Run to verify it passes**

Run: `uv run pytest tests/test_events.py -v`
Expected: 4 passed.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/store.py src/eyeball/api.py tests/test_events.py
git commit -m "feat: SSE change stream backed by cross-process DB polling"
```

---

### Task 11: `mcp_server.py` — the agent surface

**Files:**
- Create: `src/eyeball/mcp_server.py`
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `store`, `config`, `gitctx`
- Produces: `mcp_server.build_server(start: Path) -> FastMCP` exposing exactly six tools: `create_eyeball`, `list_eyeballs`, `get_eyeball`, `reopen_eyeball`, `update_eyeball`, `archive_eyeball`.

`create_eyeball` captures branch and commit itself via `gitctx.capture`; the agent cannot supply them. No tool touches `store.set_verdict`.

- [ ] **Step 1: Write the failing tests**

`tests/test_mcp_server.py`:

```python
import subprocess
from pathlib import Path

import pytest

from eyeball import config, mcp_server, store


@pytest.fixture
def project(tmp_path):
    def run(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    run("init", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("hello")
    run("add", "-A")
    run("commit", "-m", "first")
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    return tmp_path


@pytest.fixture
def tools(project):
    server = mcp_server.build_server(project)
    return {name: fn for name, fn in mcp_server.TOOL_IMPLS.items()}, project


def test_exposes_exactly_the_six_tools(project):
    mcp_server.build_server(project)
    assert set(mcp_server.TOOL_IMPLS) == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
    }


def test_no_tool_can_set_passed(project):
    src = Path(mcp_server.__file__).read_text()
    assert "set_verdict" not in src, "the MCP layer must never call store.set_verdict"


def test_create_captures_git_context(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project,
        title="Cart badge",
        path="/cart",
        what_to_check="Badge updates without a refresh",
    )
    assert task["branch"] == "main"
    assert len(task["commit_sha"]) == 40
    assert task["status"] == "pending"


def test_create_works_outside_a_git_repo(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path="/p", what_to_check="w"
    )
    assert task["branch"] is None


def test_list_defaults_to_failed_then_pending(tools):
    impls, project = tools
    impls["create_eyeball"](project, title="a", path="/a", what_to_check="w")
    assert [t["title"] for t in impls["list_eyeballs"](project)] == ["a"]


def test_reopen_returns_a_failed_task_to_pending(tools):
    impls, project = tools
    task = impls["create_eyeball"](project, title="a", path="/a", what_to_check="w")
    conn = store.connect(config.db_path(project / ".eyeball"))
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    conn.close()
    out = impls["reopen_eyeball"](project, task["id"], reason="fixed it")
    assert out["status"] == "pending"


def test_missing_eyeball_dir_names_the_fix(tmp_path):
    from eyeball.errors import NotFound

    mcp_server.build_server(tmp_path)
    with pytest.raises(NotFound, match="eyeball init"):
        mcp_server.TOOL_IMPLS["list_eyeballs"](tmp_path)
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_mcp_server.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.mcp_server'`.

- [ ] **Step 3: Implement**

The implementation functions take `start: Path` as their first argument so they are directly testable; the registered MCP tools are thin closures that bind the server's root.

```python
"""MCP tools for coding agents.

Deliberately absent: any way to mark a task passed. Verification is the
human's exclusive act, recorded through the dashboard. The store layer
enforces this independently, so this module simply never reaches for it.

(Do not name that store function anywhere in this file — a test asserts the
string does not appear here, which is what keeps the omission deliberate
rather than accidental.)
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from fastmcp import FastMCP

from . import config, gitctx, store


@contextmanager
def _open(start: Path):
    eyeball_dir = config.require_dir(start)
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        yield conn
    finally:
        conn.close()


def create_eyeball(
    start: Path,
    title: str,
    path: str,
    what_to_check: str,
    feature: str | None = None,
    priority: str = "normal",
    files: list[str] | None = None,
) -> dict:
    branch, commit_sha = gitctx.capture(start)
    with _open(start) as conn:
        return store.create_task(
            conn,
            title=title,
            path=path,
            what_to_check=what_to_check,
            feature=feature,
            priority=priority,
            files=files,
            branch=branch,
            commit_sha=commit_sha,
        )


def list_eyeballs(
    start: Path,
    status: str | None = None,
    feature: str | None = None,
    path_prefix: str | None = None,
    file_prefix: str | None = None,
) -> list[dict]:
    with _open(start) as conn:
        return store.list_tasks(
            conn,
            status=status,
            feature=feature,
            path_prefix=path_prefix,
            file_prefix=file_prefix,
        )


def get_eyeball(start: Path, task_id: int) -> dict:
    with _open(start) as conn:
        return store.get_task(conn, task_id)


def reopen_eyeball(start: Path, task_id: int, reason: str) -> dict:
    with _open(start) as conn:
        return store.reopen_task(conn, task_id, reason)


def update_eyeball(start: Path, task_id: int, **fields) -> dict:
    with _open(start) as conn:
        return store.update_task(conn, task_id, **fields)


def archive_eyeball(start: Path, task_id: int, reason: str) -> dict:
    with _open(start) as conn:
        return store.archive_task(conn, task_id, reason)


TOOL_IMPLS = {
    "create_eyeball": create_eyeball,
    "list_eyeballs": list_eyeballs,
    "get_eyeball": get_eyeball,
    "reopen_eyeball": reopen_eyeball,
    "update_eyeball": update_eyeball,
    "archive_eyeball": archive_eyeball,
}


def build_server(start: Path) -> FastMCP:
    start = Path(start)
    mcp = FastMCP("eyeball")

    @mcp.tool
    def create_eyeball_tool(
        title: str,
        path: str,
        what_to_check: str,
        feature: str | None = None,
        priority: str = "normal",
        files: list[str] | None = None,
    ) -> dict:
        """File a visual-verification task for the human to eyeball in a browser.

        title: short name for the thing being checked
        path: URL path to navigate to, including any query needed to reach it
        what_to_check: one observable outcome, stated so a non-author can judge it
        feature: optional grouping label shared by related tasks
        priority: high | normal | low
        files: repo-relative paths this task covers
        """
        return create_eyeball(
            start, title, path, what_to_check, feature, priority, files
        )

    @mcp.tool
    def list_eyeballs_tool(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
    ) -> list[dict]:
        """List eyeball tasks. With no arguments: failed first, then pending.

        Use file_prefix before modifying a UI area to see what is already
        verified and what is still outstanding there.
        """
        return list_eyeballs(start, status, feature, path_prefix, file_prefix)

    @mcp.tool
    def get_eyeball_tool(task_id: int) -> dict:
        """Fetch one eyeball task by id."""
        return get_eyeball(start, task_id)

    @mcp.tool
    def reopen_eyeball_tool(task_id: int, reason: str) -> dict:
        """Return a failed or passed task to pending after changing the code.

        Use this after fixing a failure rather than filing a new task, so the
        history of what was wrong stays attached to the thing being checked.
        """
        return reopen_eyeball(start, task_id, reason)

    @mcp.tool
    def update_eyeball_tool(
        task_id: int,
        title: str | None = None,
        path: str | None = None,
        what_to_check: str | None = None,
        feature: str | None = None,
        priority: str | None = None,
        files: list[str] | None = None,
    ) -> dict:
        """Edit a task's descriptive fields. Cannot change status or notes."""
        fields = {
            k: v
            for k, v in {
                "title": title,
                "path": path,
                "what_to_check": what_to_check,
                "feature": feature,
                "priority": priority,
                "files": files,
            }.items()
            if v is not None
        }
        return update_eyeball(start, task_id, **fields)

    @mcp.tool
    def archive_eyeball_tool(task_id: int, reason: str) -> dict:
        """Permanently retire a task that no longer applies."""
        return archive_eyeball(start, task_id, reason)

    return mcp
```

Note: the registered tool functions carry a `_tool` suffix to avoid shadowing the module-level implementations. If FastMCP derives the exposed tool name from the function name, pass an explicit name (`@mcp.tool(name="create_eyeball")`) so agents see the clean names from the spec. Verify which applies against the installed FastMCP version before finishing this task, and add an assertion for the exposed names if the API allows introspection.

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_mcp_server.py -v`
Expected: 7 passed.

- [ ] **Step 5: Verify the store-isolation constraint**

Add to `tests/test_mcp_server.py`:

```python
def test_only_store_imports_sqlite3():
    src_dir = Path(store.__file__).parent
    offenders = [
        p.name
        for p in src_dir.glob("*.py")
        if p.name != "store.py" and "import sqlite3" in p.read_text()
    ]
    assert offenders == [], f"only store.py may import sqlite3, found: {offenders}"
```

Run: `uv run pytest tests/test_mcp_server.py -v`
Expected: 8 passed. (`api.py` imports `sqlite3` only inside type annotations — if it does import it, refactor the annotation to a string literal rather than weakening this test.)

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/mcp_server.py tests/test_mcp_server.py
git commit -m "feat: MCP tools for agents, with no path to marking work verified"
```

---

### Task 12: `cli.py` — `serve`, `mcp`, `digest`

**Files:**
- Create: `src/eyeball/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `api`, `mcp_server`, `digest`, `config`, `store`
- Produces: `cli.main(argv: list[str] | None = None) -> int` with subcommands `serve`, `mcp`, `digest`, `init` (init lands in Task 13).
  - `eyeball digest` prints the digest and **always returns 0**, even with no `.eyeball/`, a missing DB, or a corrupt DB.
  - `eyeball serve [--port N]` reads the port from config unless overridden; on `OSError` (port in use) it prints a message naming the port and the config key and returns 1.

- [ ] **Step 1: Write the failing tests**

`tests/test_cli.py`:

```python
from pathlib import Path

from eyeball import cli, config, store


def test_digest_exits_zero_with_no_eyeball_dir(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out == ""


def test_digest_exits_zero_with_a_corrupt_db(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    config.db_path(d).write_text("this is not a database")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0


def test_digest_prints_outstanding_tasks(tmp_path, monkeypatch, capsys):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    conn = store.connect(config.db_path(d))
    store.create_task(conn, title="Cart badge", path="/cart", what_to_check="w")
    conn.close()
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    assert "Cart badge" in capsys.readouterr().out


def test_unknown_command_returns_nonzero(capsys):
    assert cli.main(["nonsense"]) != 0
```

Note: `argparse` exits via `SystemExit` on an unknown subcommand. The last test therefore requires `main` to catch `SystemExit` and return its code — implement it that way.

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.cli'`.

- [ ] **Step 3: Implement**

```python
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, digest as digest_mod, store


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eyeball")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the dashboard web server")
    serve.add_argument("--port", type=int, default=None)
    serve.add_argument("--host", default="127.0.0.1")

    sub.add_parser("mcp", help="run the MCP stdio server")
    sub.add_parser("digest", help="print outstanding eyeballs (always exits 0)")
    sub.add_parser("init", help="set up eyeball in this repository")
    return parser


def cmd_digest(_: argparse.Namespace) -> int:
    """Never fails. A broken tracker must not break session startup."""
    try:
        eyeball_dir = config.find_dir(Path.cwd())
        if eyeball_dir is None:
            return 0
        db = config.db_path(eyeball_dir)
        if not db.exists():
            return 0
        conn = store.connect(db)
        try:
            text = digest_mod.render(conn)
        finally:
            conn.close()
        if text:
            print(text)
    except Exception:
        return 0
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from . import api

    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    settings = config.load(eyeball_dir)
    port = args.port or settings["port"]
    app = api.create_app(eyeball_dir)
    print(f"Eyeball dashboard on http://{args.host}:{port}")
    try:
        uvicorn.run(app, host=args.host, port=port, log_level="warning")
    except OSError as exc:
        print(
            f"could not bind port {port}: {exc}. "
            f"Change \"port\" in {eyeball_dir}/config.json or pass --port.",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_mcp(_: argparse.Namespace) -> int:
    from . import mcp_server

    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    mcp_server.build_server(eyeball_dir.parent).run()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)

    handlers = {
        "serve": cmd_serve,
        "mcp": cmd_mcp,
        "digest": cmd_digest,
    }
    handler = handlers.get(args.command)
    if handler is None:
        print(f"command not implemented: {args.command}", file=sys.stderr)
        return 1
    return handler(args)
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_cli.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat: CLI with serve, mcp, and always-zero-exit digest"
```

---

### Task 13: `eyeball init` — the skill, the hook, and MCP registration

**Files:**
- Create: `src/eyeball/install/__init__.py`, `src/eyeball/install/setup.py`, `src/eyeball/install/SKILL.md`
- Modify: `src/eyeball/cli.py` (wire up `init`), `pyproject.toml` (ship `install/*.md` in the wheel)
- Test: `tests/test_install.py`

**Interfaces:**
- Consumes: `config`, `store`
- Produces: `setup.run_init(root: Path) -> list[str]` returning a list of human-readable actions taken. Creates `.eyeball/` + DB + `config.json`; writes `.claude/skills/eyeball/SKILL.md`; merges an `eyeball` entry into `.mcp.json`; merges a SessionStart hook into `.claude/settings.json`; appends `.eyeball/` to `.gitignore`. Idempotent throughout.

- [ ] **Step 1: Write the failing tests**

`tests/test_install.py`:

```python
import json

from eyeball import config
from eyeball.install import setup


def test_init_creates_db_and_config(tmp_path):
    setup.run_init(tmp_path)
    assert config.db_path(tmp_path / ".eyeball").exists()
    assert (tmp_path / ".eyeball" / "config.json").exists()


def test_init_installs_the_skill(tmp_path):
    setup.run_init(tmp_path)
    skill = tmp_path / ".claude" / "skills" / "eyeball" / "SKILL.md"
    assert skill.exists()
    assert "one checkable claim" in skill.read_text()


def test_init_registers_the_mcp_server(tmp_path):
    setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert mcp["mcpServers"]["eyeball"]["args"] == ["run", "eyeball", "mcp"]


def test_init_preserves_existing_mcp_servers(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}})
    )
    setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert set(mcp["mcpServers"]) == {"other", "eyeball"}


def test_init_installs_the_session_start_hook(tmp_path):
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert any("eyeball digest" in c for c in commands)


def test_init_does_not_duplicate_the_hook_on_rerun(tmp_path):
    setup.run_init(tmp_path)
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert len([c for c in commands if "eyeball digest" in c]) == 1


def test_init_preserves_other_hooks(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "echo hi"}]}
        ]}})
    )
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    commands = [
        h["command"]
        for entry in settings["hooks"]["SessionStart"]
        for h in entry["hooks"]
    ]
    assert "echo hi" in commands


def test_init_gitignores_the_state_dir(tmp_path):
    setup.run_init(tmp_path)
    assert ".eyeball/" in (tmp_path / ".gitignore").read_text()


def test_init_does_not_clobber_an_existing_config(tmp_path):
    setup.run_init(tmp_path)
    config.save(tmp_path / ".eyeball", {"base_url": "http://localhost:5173"})
    setup.run_init(tmp_path)
    assert config.load(tmp_path / ".eyeball")["base_url"] == "http://localhost:5173"
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_install.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.install'`.

- [ ] **Step 3: Write `install/SKILL.md`**

This is the artifact the agent actually reads, so its wording is the deliverable.

````markdown
---
name: eyeball
description: Use when you have changed anything with a visual or interactive surface that you cannot verify yourself, when starting work on a UI area, or when the user reports something looks wrong. Files and reads browser-verification tasks for a human.
---

# Eyeball

You cannot see the browser. A human can. This skill is how you hand them a
precise thing to look at, and how you read back what they saw.

## The one rule about verification

**Filing an eyeball task is not verification.** Never tell the user a visual
feature works, is done, or is verified because you created a task about it.
Say what you built and that it is waiting to be eyeballed. There is no MCP
tool that marks a task passed, and that is deliberate — only the human's
own eyes close that loop.

## Writing a task

**One task = one checkable claim.** A task a person can answer yes or no to
in under thirty seconds, without reading your code.

| Bad | Good |
|---|---|
| "Check the checkout page" | "Pay button does not overlap the footer at 375px wide" |
| "Verify the cart works" | "Cart badge count increases without a page refresh after adding an item" |
| "Make sure state persists correctly" | "Reloading /cart keeps the items that were added before the reload" |

- `what_to_check` states an **observable outcome**, never an implementation
  detail. The human is not reading your diff.
- `path` includes whatever query params or state are needed to actually
  reach the thing. If it takes three clicks to get there, say so in
  `what_to_check`.
- `files` lists the repo-relative files the task covers. This is what makes
  the codebase searchable later.
- `feature` groups related tasks so they can be burned down together.
- Prefer several small tasks over one compound one. A task with "and" in it
  usually wants to be two.

## When to file

After changing anything with a visual or interactive surface you cannot
verify yourself: layout, styling, animation, responsive behaviour, hover and
focus states, loading and empty and error states, anything involving real
rendering.

Do not file tasks for logic you can cover with an automated test. Write the
test instead.

## Before you change a UI area

Call `list_eyeballs` with `file_prefix` set to the directory you are about
to touch. It tells you what has already been verified there and what is
still outstanding. If you are about to change something that was previously
passed, call `reopen_eyeball` on it — your change invalidated that
verification.

## When the human reports a problem

Call `list_eyeballs` with no arguments. Failed tasks come first, and each
one is already a scoped bug report: a page, an expectation, and a note
saying what actually happened. Start there rather than asking the user to
re-explain.

After you fix a failure, call `reopen_eyeball(id, reason)` — do not file a
new task. Reopening keeps the history of what was wrong attached to the
thing being checked. A new task loses it.

## Tools

| Tool | Use |
|---|---|
| `create_eyeball(title, path, what_to_check, feature?, priority?, files?)` | File a task. Branch and commit are captured automatically. |
| `list_eyeballs(status?, feature?, path_prefix?, file_prefix?)` | No args: failed then pending. |
| `get_eyeball(id)` | Read one task in full. |
| `reopen_eyeball(id, reason)` | After fixing a failure, or after changing previously-passed code. |
| `update_eyeball(id, ...)` | Fix a badly-worded task. Cannot touch status. |
| `archive_eyeball(id, reason)` | The feature is gone; the task no longer applies. |

The human clears the queue at `http://localhost:7317` (`eyeball serve`).
They can do this with no AI session running, so do not wait on a verdict —
file the task, tell the user it is queued, and move on.
````

- [ ] **Step 4: Implement `install/setup.py`**

```python
from __future__ import annotations

import json
from pathlib import Path

from .. import config, store

HOOK_COMMAND = "eyeball digest"
HOOK_TIMEOUT = 5


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def _install_state(root: Path, actions: list[str]) -> None:
    eyeball_dir = root / config.DIRNAME
    db = config.db_path(eyeball_dir)
    existed = db.exists()
    store.init_db(db)
    actions.append("kept existing database" if existed else "created .eyeball/db.sqlite")
    if not (eyeball_dir / "config.json").exists():
        config.save(eyeball_dir, {})
        actions.append("wrote .eyeball/config.json")


def _install_skill(root: Path, actions: list[str]) -> None:
    source = Path(__file__).parent / "SKILL.md"
    target = root / ".claude" / "skills" / "eyeball" / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text())
    actions.append("installed .claude/skills/eyeball/SKILL.md")


def _install_mcp(root: Path, actions: list[str]) -> None:
    path = root / ".mcp.json"
    data = _read_json(path)
    servers = data.setdefault("mcpServers", {})
    servers["eyeball"] = {"command": "uv", "args": ["run", "eyeball", "mcp"]}
    _write_json(path, data)
    actions.append("registered the eyeball MCP server in .mcp.json")


def _install_hook(root: Path, actions: list[str]) -> None:
    path = root / ".claude" / "settings.json"
    data = _read_json(path)
    hooks = data.setdefault("hooks", {})
    session_start = hooks.setdefault("SessionStart", [])

    already = any(
        HOOK_COMMAND in h.get("command", "")
        for entry in session_start
        for h in entry.get("hooks", [])
    )
    if already:
        actions.append("SessionStart hook already present")
        return

    session_start.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": HOOK_COMMAND,
                    "timeout": HOOK_TIMEOUT,
                }
            ]
        }
    )
    _write_json(path, data)
    actions.append("added the SessionStart digest hook")


def _install_gitignore(root: Path, actions: list[str]) -> None:
    path = root / ".gitignore"
    existing = path.read_text() if path.exists() else ""
    if ".eyeball/" in existing:
        return
    prefix = "" if existing.endswith("\n") or not existing else "\n"
    path.write_text(f"{existing}{prefix}.eyeball/\n")
    actions.append("gitignored .eyeball/")


def run_init(root: Path) -> list[str]:
    root = Path(root)
    actions: list[str] = []
    _install_state(root, actions)
    _install_skill(root, actions)
    _install_mcp(root, actions)
    _install_hook(root, actions)
    _install_gitignore(root, actions)
    return actions
```

Create an empty `src/eyeball/install/__init__.py`.

- [ ] **Step 5: Ship the markdown in the wheel**

Add to `pyproject.toml`:

```toml
[tool.hatch.build.targets.wheel.force-include]
"src/eyeball/install/SKILL.md" = "eyeball/install/SKILL.md"
```

- [ ] **Step 6: Wire `init` into the CLI**

In `src/eyeball/cli.py`, add:

```python
def cmd_init(_: argparse.Namespace) -> int:
    from .install import setup

    for action in setup.run_init(Path.cwd()):
        print(f"  {action}")
    print("\nNext: run `eyeball serve` and open http://localhost:7317")
    return 0
```

and add `"init": cmd_init` to the `handlers` dict in `main`.

- [ ] **Step 7: Run to verify it passes**

Run: `uv run pytest tests/test_install.py -v`
Expected: 9 passed.

- [ ] **Step 8: Commit**

```bash
git add src/eyeball/install src/eyeball/cli.py pyproject.toml tests/test_install.py
git commit -m "feat: eyeball init installs skill, hook, MCP registration, gitignore"
```

---

### Task 14: Frontend scaffold and the queue logic

**Files:**
- Create: `web/package.json`, `web/vite.config.ts`, `web/tsconfig.json`, `web/index.html`, `web/src/main.tsx`, `web/src/types.ts`, `web/src/lib/queue.ts`
- Test: `web/src/lib/queue.test.ts`

**Interfaces:**
- Consumes: the REST shapes from Task 9
- Produces:
  - `types.ts`: `Task`, `Counts`, `Config` types mirroring the API exactly
  - `queue.ts`: `partition(tasks: Task[]): { pending: Task[]; failed: Task[]; passed: Task[] }` and `groupByFeature(tasks: Task[]): FeatureGroup[]` where `FeatureGroup = { feature: string | null; tasks: Task[] }`

The server already sorts. The frontend must **not** re-sort — it only partitions and groups, preserving server order. That keeps one definition of ordering.

- [ ] **Step 1: Scaffold**

```bash
cd web
npm create vite@latest . -- --template react-ts
npm install
npm install -D vitest
```

In `web/package.json` add `"test": "vitest run"` to `scripts`.

`web/vite.config.ts`:

```ts
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: { outDir: '../src/eyeball/static', emptyOutDir: true },
  server: { proxy: { '/api': 'http://localhost:7317' } },
})
```

- [ ] **Step 2: Write `web/src/types.ts`**

```ts
export type Status = 'pending' | 'passed' | 'failed' | 'archived'
export type Priority = 'high' | 'normal' | 'low'

export interface Task {
  id: number
  title: string
  path: string
  what_to_check: string
  status: Status
  note: string | null
  feature: string | null
  priority: Priority
  branch: string | null
  commit_sha: string | null
  files: string[]
  created_at: string
  updated_at: string
  resolved_at: string | null
}

export interface Counts {
  pending: number
  passed: number
  failed: number
  archived: number
}

export interface Config {
  base_url: string
  port: number
}
```

- [ ] **Step 3: Write the failing test**

`web/src/lib/queue.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { groupByFeature, partition } from './queue'
import type { Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, ...over,
})

describe('partition', () => {
  it('splits by status', () => {
    const out = partition([
      mk(1), mk(2, { status: 'failed' }), mk(3, { status: 'passed' }),
    ])
    expect(out.pending.map(t => t.id)).toEqual([1])
    expect(out.failed.map(t => t.id)).toEqual([2])
    expect(out.passed.map(t => t.id)).toEqual([3])
  })

  it('drops archived tasks', () => {
    expect(partition([mk(1, { status: 'archived' })]).pending).toEqual([])
  })

  it('preserves server order', () => {
    const out = partition([mk(9), mk(3), mk(5)])
    expect(out.pending.map(t => t.id)).toEqual([9, 3, 5])
  })
})

describe('groupByFeature', () => {
  it('groups adjacent and non-adjacent tasks under one feature', () => {
    const groups = groupByFeature([
      mk(1, { feature: 'checkout' }),
      mk(2, { feature: 'search' }),
      mk(3, { feature: 'checkout' }),
    ])
    expect(groups.map(g => g.feature)).toEqual(['checkout', 'search'])
    expect(groups[0].tasks.map(t => t.id)).toEqual([1, 3])
  })

  it('puts unlabelled tasks in a null group at the end', () => {
    const groups = groupByFeature([mk(1), mk(2, { feature: 'checkout' })])
    expect(groups.map(g => g.feature)).toEqual(['checkout', null])
  })

  it('returns nothing for an empty list', () => {
    expect(groupByFeature([])).toEqual([])
  })
})
```

- [ ] **Step 4: Run to verify it fails**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `./queue`.

- [ ] **Step 5: Implement `web/src/lib/queue.ts`**

```ts
import type { Task } from '../types'

export interface FeatureGroup {
  feature: string | null
  tasks: Task[]
}

/** Split by status, preserving the server's ordering. Archived is dropped. */
export function partition(tasks: Task[]) {
  return {
    failed: tasks.filter(t => t.status === 'failed'),
    pending: tasks.filter(t => t.status === 'pending'),
    passed: tasks.filter(t => t.status === 'passed'),
  }
}

/** Group by feature, first-appearance order, unlabelled tasks last. */
export function groupByFeature(tasks: Task[]): FeatureGroup[] {
  const named = new Map<string, Task[]>()
  const unlabelled: Task[] = []

  for (const task of tasks) {
    if (task.feature) {
      const bucket = named.get(task.feature)
      if (bucket) bucket.push(task)
      else named.set(task.feature, [task])
    } else {
      unlabelled.push(task)
    }
  }

  const groups: FeatureGroup[] = [...named].map(([feature, ts]) => ({
    feature, tasks: ts,
  }))
  if (unlabelled.length) groups.push({ feature: null, tasks: unlabelled })
  return groups
}
```

- [ ] **Step 6: Run to verify it passes**

Run: `cd web && npm test`
Expected: 6 passed.

- [ ] **Step 7: Commit**

```bash
git add web/
git commit -m "feat: frontend scaffold, shared types, and queue partition/group logic"
```

---

### Task 15: API client and the queue rail

**Files:**
- Create: `web/src/lib/api.ts`, `web/src/components/QueueRail.tsx`, `web/src/App.tsx`, `web/src/styles.css`
- Modify: `web/src/main.tsx`

**Interfaces:**
- Consumes: `types.ts`, `queue.ts`, the REST API
- Produces:
  - `api.fetchTasks(): Promise<{tasks: Task[], counts: Counts}>`, `api.setVerdict(id, verdict, note?): Promise<Task>`, `api.archive(id, reason): Promise<Task>`, `api.getConfig()`, `api.putConfig(values)`, `api.subscribe(onChange: () => void): () => void`
  - `<QueueRail tasks counts selectedId onSelect />` rendering three zones
  - `<App />` owning `tasks`, `counts`, `config`, `selectedId`

**Visual direction** (this is a tool you will stare at while doing tedious work — it should feel calm and dense, not like a SaaS dashboard): a dark neutral ground, a single warm accent used only for the currently selected task, generous line-height in `what_to_check` since that text is the thing being read carefully, and monospace only for paths and file lists. No card shadows, no gradients — hairline borders between zones. Failed tasks get a muted red left border, not a red background.

- [ ] **Step 1: Write `web/src/lib/api.ts`**

```ts
import type { Config, Counts, Task } from '../types'

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.json() as Promise<T>
}

export function fetchTasks(status?: string) {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  return json<{ tasks: Task[]; counts: Counts }>(fetch(`/api/tasks${query}`))
}

export function setVerdict(id: number, verdict: 'pass' | 'fail', note?: string) {
  return json<Task>(
    fetch(`/api/tasks/${id}/verdict`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ verdict, note: note ?? null }),
    }),
  )
}

export function archive(id: number, reason: string) {
  return json<Task>(
    fetch(`/api/tasks/${id}/archive`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ reason }),
    }),
  )
}

export function getConfig() {
  return json<Config>(fetch('/api/config'))
}

export function putConfig(values: Partial<Config>) {
  return json<Config>(
    fetch('/api/config', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(values),
    }),
  )
}

/** Subscribe to server-pushed change notifications. Returns an unsubscribe fn. */
export function subscribe(onChange: () => void): () => void {
  const source = new EventSource('/api/events')
  source.addEventListener('tasks', () => onChange())
  return () => source.close()
}
```

Note: `fetchTasks` is called with `status='pending,failed,passed'` from `App` so the rail can show all three zones; the server splits on commas.

- [ ] **Step 2: Write `web/src/components/QueueRail.tsx`**

```tsx
import { useState } from 'react'
import type { ReactNode } from 'react'
import { groupByFeature, partition } from '../lib/queue'
import type { Counts, Task } from '../types'

interface Props {
  tasks: Task[]
  counts: Counts
  selectedId: number | null
  onSelect: (id: number) => void
}

export function QueueRail({ tasks, counts, selectedId, onSelect }: Props) {
  const zones = partition(tasks)
  const [showFailed, setShowFailed] = useState(true)
  const [showPassed, setShowPassed] = useState(false)

  return (
    <nav className="rail">
      <Zone title="Needs your eyes" count={counts.pending} open>
        <Groups tasks={zones.pending} selectedId={selectedId} onSelect={onSelect} />
      </Zone>

      <Zone
        title="Awaiting fix"
        count={counts.failed}
        open={showFailed}
        onToggle={() => setShowFailed(v => !v)}
      >
        <Groups tasks={zones.failed} selectedId={selectedId} onSelect={onSelect} />
      </Zone>

      <Zone
        title="Verified"
        count={counts.passed}
        open={showPassed}
        onToggle={() => setShowPassed(v => !v)}
      >
        <Groups tasks={zones.passed} selectedId={selectedId} onSelect={onSelect} />
      </Zone>
    </nav>
  )
}

function Zone(props: {
  title: string
  count: number
  open: boolean
  onToggle?: () => void
  children: ReactNode
}) {
  return (
    <section className="zone">
      <button className="zone-head" onClick={props.onToggle} disabled={!props.onToggle}>
        <span>{props.title}</span>
        <span className="zone-count">{props.count}</span>
      </button>
      {props.open && props.children}
    </section>
  )
}

function Groups({ tasks, selectedId, onSelect }: Omit<Props, 'counts'>) {
  if (!tasks.length) return <p className="zone-empty">Nothing here.</p>
  return (
    <>
      {groupByFeature(tasks).map(group => (
        <div key={group.feature ?? '__none__'} className="group">
          {group.feature && <h3 className="group-head">{group.feature}</h3>}
          <ul>
            {group.tasks.map(task => (
              <li key={task.id}>
                <button
                  className={
                    'task' +
                    (task.id === selectedId ? ' task--selected' : '') +
                    (task.status === 'failed' ? ' task--failed' : '')
                  }
                  onClick={() => onSelect(task.id)}
                >
                  <span className="task-title">{task.title}</span>
                  <code className="task-path">{task.path}</code>
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </>
  )
}
```

- [ ] **Step 3: Write `web/src/App.tsx`**

```tsx
import { useCallback, useEffect, useState } from 'react'
import { QueueRail } from './components/QueueRail'
import * as api from './lib/api'
import type { Config, Counts, Task } from './types'
import './styles.css'

const ALL_ACTIVE = 'pending,failed,passed'

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([])
  const [counts, setCounts] = useState<Counts>({
    pending: 0, passed: 0, failed: 0, archived: 0,
  })
  const [config, setConfig] = useState<Config | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const body = await api.fetchTasks(ALL_ACTIVE)
      setTasks(body.tasks)
      setCounts(body.counts)
      setError(null)
      setSelectedId(current => {
        if (current && body.tasks.some(t => t.id === current)) return current
        return body.tasks.find(t => t.status === 'pending')?.id ?? null
      })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to load tasks')
    }
  }, [])

  useEffect(() => {
    refresh()
    api.getConfig().then(setConfig).catch(() => {})
    return api.subscribe(refresh)
  }, [refresh])

  const selected = tasks.find(t => t.id === selectedId) ?? null

  return (
    <div className="app">
      <header className="header">
        <h1>Eyeball</h1>
        {config && (
          <input
            className="base-url"
            value={config.base_url}
            onChange={e => setConfig({ ...config, base_url: e.target.value })}
            onBlur={() => config && api.putConfig({ base_url: config.base_url })}
            aria-label="dev server base URL"
          />
        )}
        {error && <span className="error">{error}</span>}
      </header>

      <QueueRail
        tasks={tasks}
        counts={counts}
        selectedId={selectedId}
        onSelect={setSelectedId}
      />

      <main className="stage">
        {/* PreviewPane and VerdictPanel arrive in Task 16 */}
        {selected && <pre>{selected.what_to_check}</pre>}
      </main>
    </div>
  )
}
```

Replace `web/src/main.tsx`'s generated content with a plain `createRoot(...).render(<App />)`, and delete the Vite starter's `App.css`, `index.css`, and demo assets.

- [ ] **Step 4: Write `web/src/styles.css`**

```css
:root {
  --bg: #16161a;
  --bg-rail: #1c1c21;
  --line: #2b2b33;
  --text: #e6e6ea;
  --muted: #8b8b97;
  --accent: #d99a4e;
  --fail: #a85248;
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
}

* { box-sizing: border-box; }

body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.5 system-ui, sans-serif; }

.app { display: grid; grid-template-columns: 360px 1fr;
  grid-template-rows: auto 1fr; height: 100vh; }

.header { grid-column: 1 / -1; display: flex; align-items: center; gap: 16px;
  padding: 10px 16px; border-bottom: 1px solid var(--line); }
.header h1 { font-size: 15px; font-weight: 600; margin: 0; letter-spacing: .02em; }
.base-url { background: transparent; border: 1px solid var(--line); color: var(--muted);
  font-family: var(--mono); font-size: 12px; padding: 4px 8px; border-radius: 4px; }
.base-url:focus { color: var(--text); border-color: var(--accent); outline: none; }
.error { color: var(--fail); font-size: 13px; }

.rail { background: var(--bg-rail); border-right: 1px solid var(--line);
  overflow-y: auto; }
.zone + .zone { border-top: 1px solid var(--line); }
.zone-head { width: 100%; display: flex; justify-content: space-between;
  background: none; border: 0; color: var(--muted); font: inherit; font-size: 12px;
  text-transform: uppercase; letter-spacing: .08em; padding: 12px 16px 8px;
  cursor: pointer; }
.zone-head:disabled { cursor: default; }
.zone-count { font-variant-numeric: tabular-nums; }
.zone-empty { color: var(--muted); font-size: 13px; padding: 0 16px 12px; margin: 0; }

.group-head { color: var(--muted); font-size: 12px; font-weight: 500;
  padding: 8px 16px 4px; margin: 0; }
.rail ul { list-style: none; margin: 0; padding: 0; }

.task { display: block; width: 100%; text-align: left; background: none;
  border: 0; border-left: 2px solid transparent; color: var(--text);
  font: inherit; padding: 8px 16px; cursor: pointer; }
.task:hover { background: #21212880; }
.task--failed { border-left-color: var(--fail); }
.task--selected { background: #26262e; border-left-color: var(--accent); }
.task-title { display: block; }
.task-path { display: block; color: var(--muted); font-family: var(--mono);
  font-size: 12px; }

.stage { display: flex; flex-direction: column; min-width: 0; overflow: hidden; }
```

- [ ] **Step 5: Verify the build and tests**

Run: `cd web && npm run build && npm test`
Expected: build succeeds, output lands in `src/eyeball/static/`, 6 tests pass.

- [ ] **Step 6: Commit**

```bash
git add web/
git commit -m "feat: API client, queue rail, and app shell"
```

---

### Task 16: Preview pane, verdict panel, keyboard shortcuts

**Files:**
- Create: `web/src/components/PreviewPane.tsx`, `web/src/components/VerdictPanel.tsx`
- Modify: `web/src/App.tsx`, `web/src/styles.css`

**Interfaces:**
- Consumes: `api.setVerdict`, `Config`, `Task`
- Produces:
  - `<PreviewPane baseUrl path />` — iframe with a framing-failure fallback
  - `<VerdictPanel task onVerdict />` where `onVerdict: (verdict: 'pass'|'fail', note?: string) => Promise<void>`
  - Keyboard handling in `App`: `j`/`k` move selection, `p` pass, `f` focus the fail note, `o` open in a new tab. All are ignored while focus is in an input or textarea.

- [ ] **Step 1: Write `PreviewPane.tsx`**

Cross-origin framing failures are not observable from JS — `onError` does not fire and the iframe's document is unreadable. The honest approach is a timer: if `onLoad` has not fired within 3.5 seconds, assume the page refused and offer the fallback. Reset on every path change.

```tsx
import { useEffect, useRef, useState } from 'react'

const LOAD_TIMEOUT_MS = 3500

export function PreviewPane({ baseUrl, path }: { baseUrl: string; path: string }) {
  const src = baseUrl.replace(/\/$/, '') + path
  const [blocked, setBlocked] = useState(false)
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    setBlocked(false)
    timer.current = window.setTimeout(() => setBlocked(true), LOAD_TIMEOUT_MS)
    return () => window.clearTimeout(timer.current)
  }, [src])

  if (blocked) {
    return (
      <div className="preview preview--blocked">
        <p>This page did not load in the embedded frame.</p>
        <p className="muted">
          It may refuse framing, or your dev server may not be running at{' '}
          <code>{baseUrl}</code>.
        </p>
        <a className="button" href={src} target="_blank" rel="noreferrer">
          Open {path} in a new tab ↗
        </a>
      </div>
    )
  }

  return (
    <iframe
      className="preview"
      src={src}
      title="app preview"
      onLoad={() => window.clearTimeout(timer.current)}
    />
  )
}
```

- [ ] **Step 2: Write `VerdictPanel.tsx`**

```tsx
import { useEffect, useRef, useState } from 'react'
import type { Task } from '../types'

interface Props {
  task: Task
  onVerdict: (verdict: 'pass' | 'fail', note?: string) => Promise<void>
  noteRef: React.RefObject<HTMLTextAreaElement | null>
}

export function VerdictPanel({ task, onVerdict, noteRef }: Props) {
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setNote('')
    setError(null)
  }, [task.id])

  async function submit(verdict: 'pass' | 'fail') {
    if (verdict === 'fail' && !note.trim()) {
      setError('Say what is wrong — the agent reads this as the bug report.')
      noteRef.current?.focus()
      return
    }
    setBusy(true)
    try {
      await onVerdict(verdict, note.trim() || undefined)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'could not record verdict')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="verdict">
      <h2 className="verdict-title">{task.title}</h2>
      <p className="verdict-check">{task.what_to_check}</p>

      {task.note && task.status === 'failed' && (
        <p className="verdict-prior">Previously failed: {task.note}</p>
      )}

      <textarea
        ref={noteRef}
        className="verdict-note"
        value={note}
        onChange={e => setNote(e.target.value)}
        placeholder="What went wrong? (required to fail)"
        rows={2}
      />

      {error && <p className="error">{error}</p>}

      <div className="verdict-actions">
        <button className="button button--pass" disabled={busy}
          onClick={() => submit('pass')}>Pass</button>
        <button className="button button--fail" disabled={busy}
          onClick={() => submit('fail')}>Fail</button>
      </div>
    </section>
  )
}
```

- [ ] **Step 3: Wire both into `App.tsx`**

Replace the `<main className="stage">` block and add keyboard handling:

```tsx
  const noteRef = useRef<HTMLTextAreaElement>(null)

  const pending = tasks.filter(t => t.status === 'pending')

  const handleVerdict = useCallback(
    async (verdict: 'pass' | 'fail', note?: string) => {
      if (selectedId === null) return
      await api.setVerdict(selectedId, verdict, note)
      await refresh()
    },
    [selectedId, refresh],
  )

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') return

      const order = tasks.map(t => t.id)
      const index = selectedId === null ? -1 : order.indexOf(selectedId)

      if (event.key === 'j' && index < order.length - 1) {
        setSelectedId(order[index + 1])
      } else if (event.key === 'k' && index > 0) {
        setSelectedId(order[index - 1])
      } else if (event.key === 'p') {
        handleVerdict('pass').catch(() => {})
      } else if (event.key === 'f') {
        event.preventDefault()
        noteRef.current?.focus()
      } else if (event.key === 'o' && selected && config) {
        window.open(config.base_url.replace(/\/$/, '') + selected.path, '_blank')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tasks, selectedId, selected, config, handleVerdict])
```

and the stage:

```tsx
      <main className="stage">
        {selected && config ? (
          <>
            <PreviewPane baseUrl={config.base_url} path={selected.path} />
            <VerdictPanel task={selected} onVerdict={handleVerdict} noteRef={noteRef} />
          </>
        ) : (
          <div className="stage-empty">
            <p>Nothing to eyeball. {pending.length === 0 && 'Queue is clear.'}</p>
          </div>
        )}
      </main>
```

Add `useRef` to the React import and import both components.

- [ ] **Step 4: Add the remaining styles**

Append to `web/src/styles.css`:

```css
.preview { flex: 1; width: 100%; border: 0; background: #fff; min-height: 0; }
.preview--blocked { display: flex; flex-direction: column; align-items: center;
  justify-content: center; gap: 8px; background: var(--bg); text-align: center; }
.muted { color: var(--muted); font-size: 13px; }

.verdict { border-top: 1px solid var(--line); padding: 14px 20px 18px; }
.verdict-title { font-size: 15px; font-weight: 600; margin: 0 0 6px; }
.verdict-check { font-size: 16px; line-height: 1.65; margin: 0 0 12px;
  max-width: 62ch; }
.verdict-prior { color: var(--fail); font-size: 13px; margin: 0 0 10px; }
.verdict-note { width: 100%; max-width: 62ch; background: var(--bg-rail);
  border: 1px solid var(--line); border-radius: 4px; color: var(--text);
  font: inherit; font-size: 14px; padding: 8px 10px; resize: vertical; }
.verdict-note:focus { border-color: var(--accent); outline: none; }
.verdict-actions { display: flex; gap: 10px; margin-top: 12px; }

.button { background: var(--bg-rail); border: 1px solid var(--line);
  border-radius: 4px; color: var(--text); font: inherit; font-size: 14px;
  padding: 7px 18px; cursor: pointer; text-decoration: none; }
.button:hover { border-color: var(--muted); }
.button--pass:hover { border-color: var(--accent); color: var(--accent); }
.button--fail:hover { border-color: var(--fail); color: var(--fail); }
.button:disabled { opacity: .5; cursor: default; }

.stage-empty { display: flex; align-items: center; justify-content: center;
  flex: 1; color: var(--muted); }
```

- [ ] **Step 5: Build and check by hand**

Run: `cd web && npm run build && npm test`
Expected: build succeeds, 6 tests pass.

Then, from the repo root:

```bash
uv run eyeball init
uv run eyeball serve
```

Open `http://localhost:7317`. With an empty queue you should see "Queue is clear." Create a task by hand to check the full loop:

```bash
uv run python -c "
from pathlib import Path
from eyeball import config, store
d = config.require_dir(Path.cwd())
c = store.connect(config.db_path(d))
store.create_task(c, title='Smoke test', path='/', what_to_check='The page renders at all')
c.close()
"
```

The task should appear in the rail **without a refresh** (SSE), select automatically, and Pass should move it to Verified.

- [ ] **Step 6: Commit**

```bash
git add web/
git commit -m "feat: preview pane, verdict panel, and keyboard shortcuts"
```

---

### Task 17: End-to-end smoke test and README

**Files:**
- Create: `tests/test_e2e.py`, `README.md`
- Test: `tests/test_e2e.py`

**Interfaces:**
- Consumes: everything

This covers the one seam nothing else does: two processes, one SQLite file.

- [ ] **Step 1: Write the failing test**

`tests/test_e2e.py`:

```python
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from eyeball import api, cli, config, mcp_server, store
from eyeball.install import setup


def test_init_to_verdict_to_digest(tmp_path, monkeypatch, capsys):
    # 1. A human sets the repo up.
    setup.run_init(tmp_path)

    # 2. An agent files a task through the MCP implementation.
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path,
        title="Cart badge live-updates",
        path="/cart",
        what_to_check="Badge count increases without a page refresh",
        files=["src/cart/Badge.tsx"],
    )

    # 3. The human sees it in the dashboard and fails it.
    client = TestClient(api.create_app(tmp_path / ".eyeball"))
    listed = client.get("/api/tasks").json()
    assert [t["id"] for t in listed["tasks"]] == [task["id"]]

    response = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "fail", "note": "badge only updates after refresh"},
    )
    assert response.status_code == 200

    # 4. A fresh session's digest surfaces the failure.
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    out = capsys.readouterr().out
    assert "1 FAILED" in out
    assert "badge only updates after refresh" in out

    # 5. The agent fixes it and reopens; the digest flips back to pending.
    mcp_server.TOOL_IMPLS["reopen_eyeball"](
        tmp_path, task["id"], reason="badge now subscribes to the cart store"
    )
    capsys.readouterr()
    assert cli.main(["digest"]) == 0
    out = capsys.readouterr().out
    assert "0 FAILED awaiting fix, 1 pending review." in out

    # 6. The human passes it; the digest goes silent.
    client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "pass"})
    capsys.readouterr()
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out == ""


def test_agent_cannot_reach_a_passing_verdict_by_any_mcp_tool(tmp_path):
    setup.run_init(tmp_path)
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path="/p", what_to_check="w"
    )
    for name, fn in mcp_server.TOOL_IMPLS.items():
        if name in ("create_eyeball", "list_eyeballs", "get_eyeball"):
            continue
        try:
            fn(tmp_path, task["id"], reason="trying to sneak a pass through")
        except Exception:
            pass
    conn = store.connect(config.db_path(tmp_path / ".eyeball"))
    try:
        assert store.get_task(conn, task["id"])["status"] != store.PASSED
    finally:
        conn.close()


def test_mcp_subprocess_starts(tmp_path):
    """The stdio server must at least import and boot inside a real repo."""
    setup.run_init(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "mcp"],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        pass  # still running after 3s means it booted successfully
    else:
        assert proc.returncode in (0, None), proc.stderr
    finally:
        proc.kill()
```

For `test_mcp_subprocess_starts` to work, add to the bottom of `src/eyeball/cli.py`:

```python
if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Run to verify it fails or passes**

Run: `uv run pytest tests/test_e2e.py -v`
Expected: PASS if Tasks 1–13 are correct. If it fails, the failure is a real integration bug — fix it before continuing.

- [ ] **Step 3: Write `README.md`**

```markdown
# Eyeball Tracker

A per-repo queue of things a human needs to look at in a browser, shared
between coding agents and the person reviewing their work.

An agent finishes a feature it cannot see. It files an eyeball task: a page
to open, one thing to check, and why. You clear the queue whenever you like
— no AI session required. When you fail something, your note becomes a
scoped bug report the agent reads at the start of its next session.

## Install

```bash
uv sync
uv run eyeball init      # in the repo you want to track
uv run eyeball serve     # dashboard on http://localhost:7317
```

`init` creates `.eyeball/`, installs the agent skill into
`.claude/skills/eyeball/`, registers the MCP server in `.mcp.json`, and adds
a SessionStart hook that tells every new agent session what is outstanding.

## Commands

| Command | What it does |
|---|---|
| `eyeball serve` | Dashboard. Reads `port` from `.eyeball/config.json`. |
| `eyeball mcp` | MCP stdio server. Started by your agent, not by you. |
| `eyeball digest` | Prints outstanding eyeballs. Always exits 0. |
| `eyeball init` | Sets up a repo. Safe to re-run. |

## The one guarantee

**No agent can mark its own work verified.** There is no MCP tool for it and
`store.set_verdict` refuses any actor that is not a human. Agents can file
tasks, read verdicts, and reopen tasks after fixing them. Closing the loop
is yours alone.

## Development

```bash
uv run pytest              # backend
cd web && npm test         # frontend logic
cd web && npm run build    # rebuild the dashboard into src/eyeball/static/
```
```

- [ ] **Step 4: Run the entire suite**

Run: `uv run pytest -v && cd web && npm test && npm run build`
Expected: all backend tests pass, 6 frontend tests pass, build succeeds.

- [ ] **Step 5: Commit**

```bash
git add tests/test_e2e.py README.md src/eyeball/cli.py
git commit -m "test: end-to-end flow across both processes; add README"
```

---

## Spec coverage check

| Spec requirement | Task |
|---|---|
| Per-repo `.eyeball/` with `db.sqlite` + `config.json` | 1, 8, 13 |
| WAL, busy_timeout, short transactions | 1 |
| `store.py` sole SQLite owner | 1–6, enforced by a test in 11 |
| Four statuses, `archived` terminal | 1, 5 |
| Fail requires a note | 4 |
| **Agent cannot set `passed`** | 4, 11, 17 |
| Auto-captured branch and commit | 7, 11 |
| `files` as a JSON array, `file_prefix` query | 2, 3 |
| Six MCP tools with the spec'd names | 11 |
| REST: tasks, verdict, archive, config, events | 9, 10 |
| SSE live updates | 10 |
| Split view with iframe + framing fallback | 15, 16 |
| Inline-editable `base_url` | 15 |
| Three queue zones grouped by feature | 14, 15 |
| Keyboard `j/k/p/f/o` | 16 |
| Skill content (one claim per task, reopen not duplicate, filing ≠ verified) | 13 |
| SessionStart hook, always exits 0 | 12, 13 |
| `init` idempotent, merges JSON | 13 |
| Error handling table | 4, 5, 8, 9, 12 |
| Testing plan | every task |

## Deviation from the spec, needing your sign-off

The spec says SSE "pushes new tasks to an open dashboard". It did not say how, and the obvious implementation — an in-process event bus fired on write — **cannot work here**, because the MCP server is a separate OS process. Task 10 therefore polls `change_token` server-side every 2 seconds and pushes SSE on change. Push semantics for the browser, up to a 2-second delay for agent-filed tasks. This is called out in Task 10's rationale.
