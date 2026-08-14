# Hosted Previews Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an agent hand a complete HTML document to the companion along with an eyeball task, and have the companion serve it at a local URL the dashboard frames — for work that is not routable yet, apps that refuse to be framed, and pages behind a login.

**Architecture:** A new `previews` table stores versioned HTML alongside the task it belongs to. `eyeball serve` gains a second uvicorn app on its own port that serves those documents and nothing else, so agent-authored JavaScript sits on a different origin from the dashboard API. The iframe sandboxes it and a CSP forbids all outbound calls. Existing MCP tools gain an optional `html` argument rather than new tools appearing.

**Tech Stack:** Python 3.12+, uv, FastAPI, uvicorn, FastMCP, stdlib sqlite3, pytest; React 19 + TypeScript + Vite + Vitest.

**Spec:** `docs/superpowers/specs/2026-08-14-hosted-previews-design.md` — read it first; this plan argues from it.

## Global Constraints

- **`store.py` is the only module that opens or queries SQLite.** A test scans `src/eyeball/` recursively for `import sqlite3` and exempts only `store.py`.
- **No new MCP tool may set a verdict, and none may accept a status.** `store.set_verdict` remains the sole path to `passed`, keyword-only `actor`, `PermissionDenied` for anything but `"human"`. `api.py` remains its only caller.
- **Agent-authored HTML must never share an origin with the dashboard API.** Previews are served only from the preview app, on `preview_port`, which exposes no API routes.
- Every preview response carries `connect-src 'none'` and `form-action 'none'` in its CSP, and `frame-ancestors` built from the **configured** dashboard port — never a hardcoded 7317.
- The dashboard iframes previews with `sandbox="allow-scripts"` and no other token; in particular never `allow-same-origin`.
- `MAX_PREVIEW_BYTES = 2 * 1024 * 1024`. Oversize documents are rejected with a `ValidationError` naming the actual byte count — never truncated.
- Schema changes go through `PRAGMA user_version`; `_SCHEMA_VERSION = 2`. `init_db` migrates in place and is idempotent.
- All timestamps are UTC ISO-8601 via `datetime.now(timezone.utc).isoformat()`.
- `pyproject.toml` sets `filterwarnings = ["error::ResourceWarning"]` — a leaked handle fails the suite.
- Existing suites must stay green: 123 backend tests, 15 frontend tests, zero warnings.
- New config key: `preview_port`, default `7318`.

## File Structure

| File | Responsibility | Change |
|---|---|---|
| `src/eyeball/store.py` | Schema, migration, all SQL | Migration machinery, `previews` table, preview CRUD, `html=` on create/reopen, verdict pinning |
| `src/eyeball/config.py` | `.eyeball/` discovery and settings | Add `preview_port` to `DEFAULTS` |
| `src/eyeball/preview_app.py` | **New.** The preview-serving FastAPI app and its security headers | Created |
| `src/eyeball/api.py` | Dashboard REST + SSE | Task payload gains preview metadata; `/api/config` exposes `preview_port` |
| `src/eyeball/cli.py` | `serve \| mcp \| digest \| init` | `serve` runs both apps |
| `src/eyeball/mcp_server.py` | The six agent tools | `html=` on `create_eyeball` and `reopen_eyeball` |
| `src/eyeball/install/SKILL.md` | Agent guidance | When to use a hosted preview |
| `web/src/types.ts` | API-mirroring types | `Preview`, task fields, `Config.preview_port` |
| `web/src/lib/queue.ts` | Pure queue/selection logic | `frameSrc()`, `previewVersions()` |
| `web/src/components/PreviewPane.tsx` | The iframe and its fallback | Sandbox, version bar, Source toggle |
| `web/src/App.tsx` | Shell and selection state | Selected-version state, wiring |
| `README.md` | User-facing docs | Hosted previews section |

---

### Task 1: Schema migration machinery and the `previews` table

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_migration.py`

**Interfaces:**
- Consumes: existing `connect()`, `init_db()`, `_writing()`, `_SCHEMA`
- Produces: `store._SCHEMA_VERSION = 2`, `store._migrate(conn) -> None`, the `previews` table, and `tasks.verdict_preview_id`. `init_db` becomes migration-aware.

This is the only change in the plan that can destroy existing user data, so its test comes first and is the most important one here.

- [ ] **Step 1: Write the failing test**

`tests/test_migration.py`:

```python
import sqlite3

from eyeball import store

# The exact v0.1 schema, reproduced so the test does not drift when the
# current schema changes. A migration must be tested against the shape it
# actually has to upgrade, not against today's shape.
V1_SCHEMA = """
CREATE TABLE tasks (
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
CREATE INDEX idx_tasks_status  ON tasks(status);
CREATE INDEX idx_tasks_feature ON tasks(feature);
"""


def _make_v1_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(V1_SCHEMA)
    conn.execute(
        "INSERT INTO tasks (title, path, what_to_check, status, note, feature,"
        " priority, branch, commit_sha, files, created_at, updated_at, resolved_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("Cart badge", "/cart", "Badge updates live", "failed",
         "only updates after refresh", "cart", "high", "main", "abc123",
         '["src/cart/Badge.tsx"]', "2026-08-01T10:00:00+00:00",
         "2026-08-01T11:00:00+00:00", "2026-08-01T11:00:00+00:00"),
    )
    conn.commit()
    conn.close()


def test_fresh_database_is_stamped_at_current_version(db_path):
    store.init_db(db_path)
    conn = store.connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_migration_creates_previews_table_and_column(tmp_path):
    db = tmp_path / "db.sqlite"
    _make_v1_db(db)
    store.init_db(db)
    conn = store.connect(db)
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "previews" in tables
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    assert "verdict_preview_id" in cols
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    conn.close()


def test_migration_preserves_every_existing_row_byte_for_byte(tmp_path):
    db = tmp_path / "db.sqlite"
    _make_v1_db(db)

    before = sqlite3.connect(str(db))
    before.row_factory = sqlite3.Row
    original = dict(before.execute("SELECT * FROM tasks").fetchone())
    before.close()

    store.init_db(db)

    conn = store.connect(db)
    after = dict(conn.execute("SELECT * FROM tasks").fetchone())
    conn.close()

    # The new column is expected; everything that existed before must be identical.
    assert after.pop("verdict_preview_id") is None
    assert after == original


def test_migration_is_idempotent(tmp_path):
    db = tmp_path / "db.sqlite"
    _make_v1_db(db)
    store.init_db(db)
    store.init_db(db)
    store.init_db(db)
    conn = store.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) AS n FROM tasks").fetchone()["n"] == 1
    conn.close()


def test_previews_table_enforces_one_row_per_task_and_version(db_path):
    store.init_db(db_path)
    conn = store.connect(db_path)
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w"
    )
    conn.execute(
        "INSERT INTO previews (task_id, version, html, created_at)"
        " VALUES (?,?,?,?)", (task["id"], 1, "<h1>a</h1>", "2026-08-01T00:00:00+00:00"),
    )
    conn.commit()
    try:
        conn.execute(
            "INSERT INTO previews (task_id, version, html, created_at)"
            " VALUES (?,?,?,?)",
            (task["id"], 1, "<h1>b</h1>", "2026-08-01T00:00:00+00:00"),
        )
        raise AssertionError("expected a UNIQUE violation on (task_id, version)")
    except sqlite3.IntegrityError:
        pass
    finally:
        conn.close()
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_migration.py -v`
Expected: FAIL — `AttributeError: module 'eyeball.store' has no attribute '_SCHEMA_VERSION'`.

- [ ] **Step 3: Implement the migration in `store.py`**

Add below the existing `_SCHEMA` definition:

```python
_SCHEMA_VERSION = 2

_PREVIEWS_TABLE = """
CREATE TABLE IF NOT EXISTS previews (
  id         INTEGER PRIMARY KEY,
  task_id    INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  version    INTEGER NOT NULL,
  html       TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(task_id, version)
)
"""
```

And this function, placed after `_writing`:

```python
def _migrate(conn: sqlite3.Connection) -> None:
    """Bring a database up to _SCHEMA_VERSION in place.

    A fresh database and a v0.1 database both arrive here at user_version 0,
    so there is one code path rather than a special case for each.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= _SCHEMA_VERSION:
        return

    # executescript() would issue an implicit COMMIT, so every statement is
    # run individually inside one explicit transaction.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if version < 2:
            conn.execute(_PREVIEWS_TABLE)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_previews_task ON previews(task_id)"
            )
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "verdict_preview_id" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN verdict_preview_id INTEGER "
                    "REFERENCES previews(id)"
                )
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
```

Then change `init_db` to run it:

```python
def init_db(db_path: Path) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
        _migrate(conn)
    finally:
        conn.close()
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_migration.py -v`
Expected: 5 passed.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest -q`
Expected: 128 passed, zero warnings. The pre-existing 123 must be untouched.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/store.py tests/test_migration.py
git commit -m "feat: schema versioning and the previews table"
```

---

### Task 2: Preview storage — publish, read, list

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_previews.py`

**Interfaces:**
- Consumes: `_writing`, `_now`, `get_task`, `NotFound`, `ValidationError`
- Produces:
  - `store.MAX_PREVIEW_BYTES = 2 * 1024 * 1024`
  - `store._insert_preview(conn, task_id: int, html: str) -> int` — assumes it is **already inside a transaction**; returns the new preview id
  - `store.publish_preview(conn, task_id: int, html: str) -> dict` — wraps `_insert_preview` in its own transaction
  - `store.get_preview(conn, task_id: int, version: int | None = None) -> dict` — includes `html`; `None` means latest; raises `NotFound`
  - `store.list_previews(conn, task_id: int) -> list[dict]` — metadata only, **no `html`**, oldest first
  - `store.previews_for(conn, task_ids: list[int]) -> dict[int, list[dict]]` — metadata only, one query for many tasks

The split between `_insert_preview` and `publish_preview` exists because Task 3 needs to create a task and its first preview in a single transaction, and `_writing` cannot nest.

`list_previews`/`previews_for` deliberately omit `html`: the dashboard lists every task on every SSE tick, and shipping documents in that payload would make it enormous.

- [ ] **Step 1: Write the failing test**

`tests/test_store_previews.py`:

```python
import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError

HTML = "<!doctype html><h1>Hello</h1>"


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def test_first_publish_is_version_one(conn, task):
    p = store.publish_preview(conn, task["id"], HTML)
    assert p["version"] == 1
    assert p["task_id"] == task["id"]
    assert p["html"] == HTML
    assert p["created_at"]


def test_versions_increment_per_task(conn, task):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    store.publish_preview(conn, task["id"], "<p>a</p>")
    store.publish_preview(conn, task["id"], "<p>b</p>")
    first_on_other = store.publish_preview(conn, other["id"], "<p>c</p>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]
    assert first_on_other["version"] == 1


def test_get_preview_defaults_to_latest(conn, task):
    store.publish_preview(conn, task["id"], "<p>old</p>")
    store.publish_preview(conn, task["id"], "<p>new</p>")
    assert store.get_preview(conn, task["id"])["html"] == "<p>new</p>"
    assert store.get_preview(conn, task["id"], 1)["html"] == "<p>old</p>"


def test_get_preview_raises_for_unknown_version(conn, task):
    store.publish_preview(conn, task["id"], HTML)
    with pytest.raises(NotFound):
        store.get_preview(conn, task["id"], 9)


def test_get_preview_raises_when_task_has_none(conn, task):
    with pytest.raises(NotFound):
        store.get_preview(conn, task["id"])


def test_publish_rejects_an_unknown_task(conn):
    with pytest.raises(NotFound):
        store.publish_preview(conn, 999, HTML)


@pytest.mark.parametrize("html", ["", "   ", "\n\t "])
def test_publish_rejects_empty_html(conn, task, html):
    with pytest.raises(ValidationError):
        store.publish_preview(conn, task["id"], html)


def test_publish_rejects_oversize_html(conn, task):
    too_big = "<p>" + "x" * store.MAX_PREVIEW_BYTES + "</p>"
    with pytest.raises(ValidationError) as exc:
        store.publish_preview(conn, task["id"], too_big)
    # The message must name the actual size so the agent can act on it.
    assert str(len(too_big.encode("utf-8"))) in str(exc.value)


def test_size_limit_counts_bytes_not_characters(conn, task):
    # A multi-byte character must count as its encoded length, or the limit
    # can be overshot by a factor of four with non-ASCII content.
    over = "\U0001f600" * (store.MAX_PREVIEW_BYTES // 4 + 1)
    with pytest.raises(ValidationError):
        store.publish_preview(conn, task["id"], over)


def test_list_previews_omits_html(conn, task):
    store.publish_preview(conn, task["id"], HTML)
    listed = store.list_previews(conn, task["id"])
    assert listed and "html" not in listed[0]
    assert {"id", "version", "created_at"} <= set(listed[0])


def test_list_previews_is_empty_for_a_task_without_any(conn, task):
    assert store.list_previews(conn, task["id"]) == []


def test_previews_for_groups_by_task_in_one_call(conn, task):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    store.publish_preview(conn, task["id"], "<p>a</p>")
    store.publish_preview(conn, task["id"], "<p>b</p>")
    store.publish_preview(conn, other["id"], "<p>c</p>")
    grouped = store.previews_for(conn, [task["id"], other["id"]])
    assert [p["version"] for p in grouped[task["id"]]] == [1, 2]
    assert [p["version"] for p in grouped[other["id"]]] == [1]


def test_previews_for_handles_an_empty_id_list(conn):
    assert store.previews_for(conn, []) == {}
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_previews.py -v`
Expected: FAIL — `AttributeError: module 'eyeball.store' has no attribute 'publish_preview'`.

- [ ] **Step 3: Implement**

Append to `src/eyeball/store.py`:

```python
MAX_PREVIEW_BYTES = 2 * 1024 * 1024


def _validate_html(html: object) -> str:
    if not isinstance(html, str) or not html.strip():
        raise ValidationError("html must be a non-empty document")
    size = len(html.encode("utf-8"))
    if size > MAX_PREVIEW_BYTES:
        raise ValidationError(
            f"preview html is {size} bytes; the limit is {MAX_PREVIEW_BYTES}"
        )
    return html


def _insert_preview(conn: sqlite3.Connection, task_id: int, html: str) -> int:
    """Append a preview version. Caller must already hold a transaction."""
    html = _validate_html(html)
    get_task(conn, task_id)  # raises NotFound for an unknown task
    row = conn.execute(
        "SELECT coalesce(max(version), 0) AS v FROM previews WHERE task_id = ?",
        (task_id,),
    ).fetchone()
    cur = conn.execute(
        "INSERT INTO previews (task_id, version, html, created_at) VALUES (?, ?, ?, ?)",
        (task_id, row["v"] + 1, html, _now()),
    )
    return cur.lastrowid


def publish_preview(conn: sqlite3.Connection, task_id: int, html: str) -> dict:
    # Validate before opening a write transaction so a rejected document
    # never takes the write lock.
    _validate_html(html)
    with _writing(conn):
        preview_id = _insert_preview(conn, task_id, html)
        result = _get_preview_by_id(conn, preview_id)
    return result


def _get_preview_by_id(conn: sqlite3.Connection, preview_id: int) -> dict:
    row = conn.execute("SELECT * FROM previews WHERE id = ?", (preview_id,)).fetchone()
    if row is None:
        raise NotFound(f"no preview with id {preview_id}")
    return dict(row)


def get_preview(
    conn: sqlite3.Connection, task_id: int, version: int | None = None
) -> dict:
    """Fetch one preview including its html. version=None means the latest."""
    if version is None:
        row = conn.execute(
            "SELECT * FROM previews WHERE task_id = ? ORDER BY version DESC LIMIT 1",
            (task_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM previews WHERE task_id = ? AND version = ?",
            (task_id, version),
        ).fetchone()
    if row is None:
        raise NotFound(
            f"no preview for task {task_id}"
            + ("" if version is None else f" at version {version}")
        )
    return dict(row)


def list_previews(conn: sqlite3.Connection, task_id: int) -> list[dict]:
    """Preview metadata for one task, oldest first. Never includes html."""
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id, task_id, version, created_at FROM previews "
            "WHERE task_id = ? ORDER BY version",
            (task_id,),
        )
    ]


def previews_for(
    conn: sqlite3.Connection, task_ids: list[int]
) -> dict[int, list[dict]]:
    """Preview metadata for many tasks in one query. Never includes html."""
    if not task_ids:
        return {}
    placeholders = ",".join("?" * len(task_ids))
    grouped: dict[int, list[dict]] = {task_id: [] for task_id in task_ids}
    for row in conn.execute(
        f"SELECT id, task_id, version, created_at FROM previews "
        f"WHERE task_id IN ({placeholders}) ORDER BY task_id, version",
        list(task_ids),
    ):
        grouped[row["task_id"]].append(dict(row))
    return grouped
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_store_previews.py -v`
Expected: 15 passed (the parametrized empty-html test counts as 3).

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest -q`
Expected: 143 passed, zero warnings.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/store.py tests/test_store_previews.py
git commit -m "feat: versioned preview storage with a 2MB cap"
```

---

### Task 3: Wire previews into the task lifecycle

**Files:**
- Modify: `src/eyeball/store.py`
- Test: `tests/test_store_preview_lifecycle.py`

**Interfaces:**
- Consumes: `_insert_preview`, `create_task`, `reopen_task`, `set_verdict`
- Produces:
  - `create_task(..., html: str | None = None)` — publishes version 1 atomically with the task
  - `reopen_task(conn, task_id, reason, html: str | None = None)` — appends the next version
  - `set_verdict` stamps `tasks.verdict_preview_id` with the latest preview at the moment of the verdict, or `NULL` when the task has none
  - Task dicts now carry `verdict_preview_id`

`create_task` currently commits directly rather than using `_writing`. It must move into `_writing` so the task and its first preview land together — a task that exists without the preview the agent published would show the human a broken frame.

`reopen_task` returns early when the task is already `pending`. With `html`, that early return must still publish, or an agent republishing a fix on a task the human already reopened would silently lose the new document.

- [ ] **Step 1: Write the failing test**

`tests/test_store_preview_lifecycle.py`:

```python
import pytest

from eyeball import store
from eyeball.errors import ValidationError


def test_create_task_with_html_publishes_version_one(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    previews = store.list_previews(conn, task["id"])
    assert [p["version"] for p in previews] == [1]
    assert store.get_preview(conn, task["id"])["html"] == "<h1>v1</h1>"


def test_create_task_without_html_publishes_nothing(conn):
    task = store.create_task(conn, title="t", path="/p", what_to_check="w")
    assert store.list_previews(conn, task["id"]) == []


def test_create_task_rejects_bad_html_without_creating_the_task(conn):
    before = len(store.list_tasks(conn))
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", html="   "
        )
    # The task must not survive a rejected document.
    assert len(store.list_tasks(conn)) == before


def test_reopen_with_html_appends_a_version(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    store.reopen_task(conn, task["id"], reason="fixed it", html="<h1>v2</h1>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]
    assert store.get_preview(conn, task["id"])["html"] == "<h1>v2</h1>"


def test_reopen_without_html_leaves_versions_alone(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    store.reopen_task(conn, task["id"], reason="fixed it")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1]


def test_reopen_of_a_pending_task_still_publishes(conn):
    # reopen returns early for an already-pending task; the document must
    # not be silently dropped on that path.
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.reopen_task(conn, task["id"], reason="new attempt", html="<h1>v2</h1>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]


def test_verdict_pins_the_version_that_was_looked_at(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    v1 = store.get_preview(conn, task["id"], 1)
    passed = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert passed["verdict_preview_id"] == v1["id"]


def test_republishing_does_not_move_an_earlier_verdict_pin(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    v1 = store.get_preview(conn, task["id"], 1)
    store.set_verdict(conn, task["id"], "pass", actor="human")
    store.reopen_task(conn, task["id"], reason="changed it", html="<h1>v2</h1>")
    # The record of what was verified must survive a republish.
    assert store.get_task(conn, task["id"])["verdict_preview_id"] == v1["id"]


def test_verdict_on_a_task_without_previews_pins_nothing(conn):
    task = store.create_task(conn, title="t", path="/p", what_to_check="w")
    passed = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert passed["verdict_preview_id"] is None
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_store_preview_lifecycle.py -v`
Expected: FAIL — `TypeError: create_task() got an unexpected keyword argument 'html'`.

- [ ] **Step 3: Modify `create_task`**

Add the parameter, validate the document before opening the transaction, and move the insert inside `_writing`:

```python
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
    html: str | None = None,
) -> dict:
    title = _require_text(title, "title")
    path = _require_text(path, "path")
    what_to_check = _require_text(what_to_check, "what_to_check")
    if priority not in PRIORITIES:
        raise ValidationError(f"priority must be one of {PRIORITIES}, got {priority!r}")
    files_json = _validate_files(files)
    if html is not None:
        _validate_html(html)

    now = _now()
    with _writing(conn):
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
        task_id = cur.lastrowid
        if html is not None:
            # Same transaction: a task must never exist without the document
            # the agent published with it.
            _insert_preview(conn, task_id, html)
        result = get_task(conn, task_id)
    return result
```

- [ ] **Step 4: Modify `reopen_task`**

```python
def reopen_task(
    conn: sqlite3.Connection,
    task_id: int,
    reason: str,
    html: str | None = None,
) -> dict:
    reason = _require_text(reason, "reason")
    if html is not None:
        _validate_html(html)
    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(f"task {task_id} is archived and cannot be reopened")
        if current["status"] == PENDING:
            # Already pending, so there is no status change to make — but a
            # supplied document is still new work and must not be dropped.
            if html is not None:
                _insert_preview(conn, task_id, html)
                return get_task(conn, task_id)
            return current

        note = _append_note(current["note"], f"reopened: {reason}")
        conn.execute(
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = NULL "
            "WHERE id = ?",
            (PENDING, note, _now(), task_id),
        )
        if html is not None:
            _insert_preview(conn, task_id, html)
        result = get_task(conn, task_id)
    return result
```

- [ ] **Step 5: Make `set_verdict` pin the version**

Inside its existing `with _writing(conn):` block, after the archived check and before the `UPDATE`:

```python
        latest = conn.execute(
            "SELECT id FROM previews WHERE task_id = ? ORDER BY version DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        verdict_preview_id = latest["id"] if latest else None
        now = _now()
        conn.execute(
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ?, "
            "verdict_preview_id = ? WHERE id = ?",
            (new_status, new_note, now, now, verdict_preview_id, task_id),
        )
        result = get_task(conn, task_id)
```

- [ ] **Step 6: Run to verify it passes**

Run: `uv run pytest tests/test_store_preview_lifecycle.py -v`
Expected: 9 passed.

- [ ] **Step 7: Run the whole suite**

Run: `uv run pytest -q`
Expected: 152 passed, zero warnings. Existing task tests must be unaffected — `create_task` moving into `_writing` changes locking, not behavior.

- [ ] **Step 8: Commit**

```bash
git add src/eyeball/store.py tests/test_store_preview_lifecycle.py
git commit -m "feat: publish previews with a task, and pin the verdicted version"
```

---

### Task 4: The preview server and its isolation headers

**Files:**
- Create: `src/eyeball/preview_app.py`
- Modify: `src/eyeball/config.py`
- Test: `tests/test_preview_app.py`

**Interfaces:**
- Consumes: `store.get_preview`, `config.db_path`
- Produces:
  - `config.DEFAULTS` gains `"preview_port": 7318`
  - `preview_app.build_csp(dashboard_port: int) -> str`
  - `preview_app.create_preview_app(eyeball_dir: Path, dashboard_port: int) -> FastAPI` serving `GET /p/{task_id}` and `GET /p/{task_id}/{version}`

This app must expose **no API routes whatsoever**. It serves stored documents and nothing else, so that even a total failure of the other isolation layers leaves nothing on this origin worth reaching.

- [ ] **Step 1: Write the failing test**

`tests/test_preview_app.py`:

```python
import pytest
from fastapi.testclient import TestClient

from eyeball import config, preview_app, store


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def client(eyeball_dir):
    return TestClient(preview_app.create_preview_app(eyeball_dir, dashboard_port=7317))


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="t", path="(hosted preview)", what_to_check="w",
        html="<!doctype html><h1>version one</h1>",
    )
    conn.close()
    return t


def test_serves_the_stored_document(client, task):
    r = client.get(f"/p/{task['id']}")
    assert r.status_code == 200
    assert "version one" in r.text
    assert r.headers["content-type"].startswith("text/html")


def test_latest_wins_without_an_explicit_version(client, task, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    store.publish_preview(conn, task["id"], "<h1>version two</h1>")
    conn.close()
    assert "version two" in client.get(f"/p/{task['id']}").text
    assert "version one" in client.get(f"/p/{task['id']}/1").text


def test_unknown_task_is_404(client):
    assert client.get("/p/999").status_code == 404


def test_unknown_version_is_404(client, task):
    assert client.get(f"/p/{task['id']}/7").status_code == 404


def test_response_forbids_all_outbound_calls(client, task):
    # These two directives are the isolation guarantee. An isolation claim
    # nobody checks is an isolation claim that rots.
    csp = client.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "connect-src 'none'" in csp
    # form-action matters separately: a form POST is NOT covered by
    # connect-src, so without it an auto-submitting form is a live bypass.
    assert "form-action 'none'" in csp


def test_frame_ancestors_uses_the_configured_port(client, task):
    csp = client.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "http://localhost:7317" in csp
    assert "http://127.0.0.1:7317" in csp


def test_frame_ancestors_follows_a_changed_dashboard_port(eyeball_dir, task):
    other = TestClient(
        preview_app.create_preview_app(eyeball_dir, dashboard_port=9999)
    )
    csp = other.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "http://localhost:9999" in csp
    assert "7317" not in csp


def test_nosniff_is_set(client, task):
    assert client.get(f"/p/{task['id']}").headers["x-content-type-options"] == "nosniff"


def test_the_preview_app_exposes_no_api_routes(eyeball_dir):
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    assert not [p for p in paths if p.startswith("/api")]
    # Only the two preview routes, plus whatever FastAPI registers by default.
    assert {"/p/{task_id}", "/p/{task_id}/{version}"} <= paths
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_preview_app.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'eyeball.preview_app'`.

- [ ] **Step 3: Add the config key**

In `src/eyeball/config.py`, change `DEFAULTS`:

```python
DEFAULTS = {
    "base_url": "http://localhost:3000",
    "port": 7317,
    "preview_port": 7318,
}
```

`save()` already validates that `port` is an integer; extend the same check to `preview_port`:

```python
    for key in ("port", "preview_port"):
        if key in values and (
            not isinstance(values[key], int) or isinstance(values[key], bool)
        ):
            raise ValidationError(f"{key} must be an integer")
```

- [ ] **Step 4: Implement `preview_app.py`**

```python
"""Serves agent-authored HTML documents, and nothing else.

This app deliberately exposes no API routes. Everything it returns was
written by a coding agent, so it runs on its own origin with a CSP that
forbids outbound calls — an agent must not be able to reach the dashboard
API from inside a document a human opened in order to look at it.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import config, store
from .errors import NotFound


def build_csp(dashboard_port: int) -> str:
    """Content-Security-Policy for a preview response.

    connect-src blocks fetch/XHR/WebSocket/EventSource/sendBeacon.
    form-action blocks the submission path connect-src does NOT cover.
    frame-ancestors is built from the configured port, never hardcoded.
    """
    return "; ".join(
        (
            "default-src 'self' https: data:",
            "script-src 'unsafe-inline' 'unsafe-eval' https: data:",
            "style-src 'unsafe-inline' https: data:",
            "img-src https: data: blob:",
            "font-src https: data:",
            "connect-src 'none'",
            "form-action 'none'",
            f"frame-ancestors http://localhost:{dashboard_port} "
            f"http://127.0.0.1:{dashboard_port}",
        )
    )


def create_preview_app(eyeball_dir: Path, dashboard_port: int) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    csp = build_csp(dashboard_port)
    app = FastAPI(title="Eyeball Previews", docs_url=None, redoc_url=None)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return PlainTextResponse(str(exc), status_code=404)

    def _render(task_id: int, version: int | None) -> HTMLResponse:
        conn = store.connect(db)
        try:
            preview = store.get_preview(conn, task_id, version)
        finally:
            conn.close()
        return HTMLResponse(
            preview["html"],
            headers={
                "Content-Security-Policy": csp,
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @app.get("/p/{task_id}", response_class=HTMLResponse)
    def latest(task_id: int):
        return _render(task_id, None)

    @app.get("/p/{task_id}/{version}", response_class=HTMLResponse)
    def at_version(task_id: int, version: int):
        return _render(task_id, version)

    return app
```

- [ ] **Step 5: Run to verify it passes**

Run: `uv run pytest tests/test_preview_app.py -v`
Expected: 9 passed.

- [ ] **Step 6: Run the whole suite**

Run: `uv run pytest -q`
Expected: 161 passed, zero warnings. Note `tests/test_config.py` has an existing test asserting `DEFAULTS`; update it if it compares the whole dict.

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/preview_app.py src/eyeball/config.py tests/test_preview_app.py tests/test_config.py
git commit -m "feat: preview server with origin isolation and a locked-down CSP"
```

---

### Task 5: `eyeball serve` runs both apps

**Files:**
- Modify: `src/eyeball/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `api.create_app`, `preview_app.create_preview_app`, `config.load`
- Produces: `cmd_serve` starting both servers concurrently; `--preview-port` override alongside the existing `--port`

The existing `cmd_serve` catches `SystemExit` because uvicorn exits rather than raising on a bind failure. That behavior must be preserved for both ports, and the message must say **which** port failed — "could not start" naming the wrong number is worse than no message.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_cli.py`:

```python
def test_serve_reports_which_port_conflicted(tmp_path, monkeypatch, capsys):
    import socket

    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    monkeypatch.chdir(tmp_path)

    # Bind the preview port for real. Mocking uvicorn would prove nothing —
    # the whole reason this code catches SystemExit is that real uvicorn
    # does not raise the OSError we might expect.
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen(1)
    preview_port = taken.getsockname()[1]
    try:
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        dashboard_port = free.getsockname()[1]
        free.close()

        code = cli.main(
            ["serve", "--port", str(dashboard_port),
             "--preview-port", str(preview_port)]
        )
        assert code == 1
        out = capsys.readouterr()
        assert str(preview_port) in (out.out + out.err)
    finally:
        taken.close()


def test_serve_accepts_a_preview_port_override(tmp_path, monkeypatch):
    from eyeball import config, store

    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    config.save(d, {"preview_port": 7999})
    monkeypatch.chdir(tmp_path)
    parser = cli._build_parser()
    args = parser.parse_args(["serve", "--preview-port", "8123"])
    assert args.preview_port == 8123
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_cli.py -v -k preview`
Expected: FAIL — `unrecognized arguments: --preview-port`.

- [ ] **Step 3: Implement**

In `_build_parser`, add to the `serve` subparser:

```python
    serve.add_argument("--preview-port", type=int, default=None)
```

Replace `cmd_serve`'s body:

```python
def cmd_serve(args: argparse.Namespace) -> int:
    import asyncio

    import uvicorn

    from . import api, preview_app

    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    settings = config.load(eyeball_dir)
    port = args.port if args.port is not None else settings["port"]
    preview_port = (
        args.preview_port
        if args.preview_port is not None
        else settings["preview_port"]
    )

    dashboard = uvicorn.Server(
        uvicorn.Config(
            api.create_app(eyeball_dir),
            host=args.host,
            port=port,
            log_level="warning",
        )
    )
    previews = uvicorn.Server(
        uvicorn.Config(
            preview_app.create_preview_app(eyeball_dir, dashboard_port=port),
            host=args.host,
            port=preview_port,
            log_level="warning",
        )
    )

    print(f"Eyeball dashboard on http://{args.host}:{port}")
    print(f"Previews served on   http://{args.host}:{preview_port}")

    async def run_both() -> None:
        await asyncio.gather(dashboard.serve(), previews.serve())

    try:
        asyncio.run(run_both())
    except SystemExit as exc:
        # uvicorn catches the bind OSError itself and calls sys.exit, so this
        # is the real failure path. Name both ports: the caller cannot tell
        # from uvicorn's own log which server gave up.
        if exc.code in (0, None):
            return 0
        print(
            f"could not start the servers on ports {port} (dashboard) and "
            f"{preview_port} (previews); one may already be in use. "
            f'Change "port" or "preview_port" in {eyeball_dir}/config.json, '
            f"or pass --port / --preview-port.",
            file=sys.stderr,
        )
        return 1
    return 0
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_cli.py -v`
Expected: all pass, including the two new tests.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest -q`
Expected: 163 passed, zero warnings.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat: serve the dashboard and previews together"
```

---

### Task 6: Expose previews through the dashboard API

**Files:**
- Modify: `src/eyeball/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `store.previews_for`, `store.list_previews`, `config.load`
- Produces: every task object in `GET /api/tasks` gains `previews: [{id, task_id, version, created_at}]`; `GET /api/config` gains `preview_port`

The frontend decides how to frame a task by asking whether it has previews, never by parsing `path`. Composition happens here rather than in `store.get_task` so that listing N tasks stays one extra query, not N.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_api.py`:

```python
def test_tasks_carry_preview_metadata(client, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    store.publish_preview(conn, t["id"], "<h1>two</h1>")
    conn.close()

    body = client.get("/api/tasks").json()
    hosted = [x for x in body["tasks"] if x["id"] == t["id"]][0]
    assert [p["version"] for p in hosted["previews"]] == [1, 2]
    # The document itself must never ride along in the list payload.
    assert "html" not in hosted["previews"][0]


def test_tasks_without_previews_get_an_empty_list(client, task):
    body = client.get("/api/tasks").json()
    plain = [x for x in body["tasks"] if x["id"] == task["id"]][0]
    assert plain["previews"] == []


def test_config_exposes_the_preview_port(client):
    assert client.get("/api/config").json()["preview_port"] == 7318
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_api.py -v -k preview`
Expected: FAIL — `KeyError: 'previews'`.

- [ ] **Step 3: Implement**

In `api.py`'s `list_tasks` route, compose the metadata in:

```python
    @app.get("/api/tasks")
    def list_tasks(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
    ):
        conn = with_conn()
        try:
            tasks = store.list_tasks(
                conn,
                status=status.split(",") if status else None,
                feature=feature,
                path_prefix=path_prefix,
                file_prefix=file_prefix,
            )
            # One extra query for the whole page rather than one per task.
            grouped = store.previews_for(conn, [t["id"] for t in tasks])
            for task in tasks:
                task["previews"] = grouped.get(task["id"], [])
            return {"tasks": tasks, "counts": store.counts(conn)}
        finally:
            conn.close()
```

`GET /api/config` already returns `config.load(eyeball_dir)`, which now includes `preview_port` because it comes from `DEFAULTS` — no change needed there. Add `preview_port` to the `ConfigBody` model so it can be read back symmetrically:

```python
class ConfigBody(BaseModel):
    base_url: str | None = None
    port: int | None = None
    preview_port: int | None = None
```

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/test_api.py -v`
Expected: all pass.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest -q`
Expected: 166 passed, zero warnings.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/api.py tests/test_api.py
git commit -m "feat: expose preview metadata and the preview port to the dashboard"
```

---

### Task 7: `html=` on the agent tools, and the skill guidance

**Files:**
- Modify: `src/eyeball/mcp_server.py`, `src/eyeball/install/SKILL.md`
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `store.create_task(html=…)`, `store.reopen_task(html=…)`, `store.list_previews`
- Produces:
  - `create_eyeball(start, title, path, what_to_check, feature=None, priority="normal", files=None, html=None)` — `path` defaults to `"(hosted preview)"` when omitted with `html`
  - `reopen_eyeball(start, task_id, reason, html=None)`
  - `get_eyeball` returns the task with a `previews` list

Still **six tools**. No new tool appears, and none accepts a status. The existing tests asserting the exposed tool names and that the verdict function's name appears nowhere in this file must both keep passing.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_mcp_server.py`:

```python
def test_create_with_html_publishes_version_one(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project,
        title="Isolated badge component",
        path=None,
        what_to_check="Badge renders at 24px with the count centred",
        html="<!doctype html><h1>badge</h1>",
    )
    assert task["path"] == "(hosted preview)"
    assert [p["version"] for p in impls["get_eyeball"](
        project, task["id"])["previews"]] == [1]


def test_create_without_html_still_requires_a_path(tools):
    impls, project = tools
    from eyeball.errors import ValidationError

    with pytest.raises(ValidationError):
        impls["create_eyeball"](
            project, title="t", path=None, what_to_check="w"
        )


def test_reopen_with_html_appends_a_version(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project, title="t", path=None, what_to_check="w", html="<h1>v1</h1>"
    )
    conn = store.connect(config.db_path(project / ".eyeball"))
    store.set_verdict(conn, task["id"], "fail", note="wrong", actor="human")
    conn.close()
    impls["reopen_eyeball"](project, task["id"], reason="fixed", html="<h1>v2</h1>")
    assert [p["version"] for p in impls["get_eyeball"](
        project, task["id"])["previews"]] == [1, 2]


def test_still_exactly_six_tools(project):
    server = mcp_server.build_server(project)
    import asyncio

    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
    }
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_mcp_server.py -v -k html`
Expected: FAIL — `TypeError: create_eyeball() got an unexpected keyword argument 'html'`.

- [ ] **Step 3: Implement the implementation functions**

```python
PREVIEW_PATH_LABEL = "(hosted preview)"


def create_eyeball(
    start: Path,
    title: str,
    path: str | None,
    what_to_check: str,
    feature: str | None = None,
    priority: str = "normal",
    files: list[str] | None = None,
    html: str | None = None,
) -> dict:
    branch, commit_sha = gitctx.capture(start)
    if path is None and html is not None:
        # A hosted preview is not reached by a route, so path becomes a label.
        path = PREVIEW_PATH_LABEL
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
            html=html,
        )


def reopen_eyeball(
    start: Path, task_id: int, reason: str, html: str | None = None
) -> dict:
    with _open(start) as conn:
        return store.reopen_task(conn, task_id, reason, html=html)


def get_eyeball(start: Path, task_id: int) -> dict:
    with _open(start) as conn:
        task = store.get_task(conn, task_id)
        task["previews"] = store.list_previews(conn, task_id)
        return task
```

When `path is None` and `html is None`, `store.create_task`'s `_require_text` raises `ValidationError` naming `path` — which is the correct message, so no extra branch is needed.

- [ ] **Step 4: Update the registered tool closures**

```python
    @mcp.tool(name="create_eyeball")
    def create_eyeball_tool(
        title: str,
        what_to_check: str,
        path: str | None = None,
        feature: str | None = None,
        priority: str = "normal",
        files: list[str] | None = None,
        html: str | None = None,
    ) -> dict:
        """File a visual-verification task for the human to eyeball in a browser.

        title: short name for the thing being checked
        what_to_check: one observable outcome, stated so a non-author can judge it
        path: URL path on the running dev server, including any query needed
              to reach it. Omit only when supplying html.
        html: a complete, self-contained HTML document to host instead of
              pointing at the dev server. Use this when the thing is not
              routable yet, when the app refuses to be framed, or when
              reaching the page needs a login the human would have to do
              first. External CSS/fonts/scripts load; the document cannot
              make network calls of its own.
        feature: optional grouping label shared by related tasks
        priority: high | normal | low
        files: repo-relative paths this task covers
        """
        return create_eyeball(
            start, title, path, what_to_check, feature, priority, files, html
        )

    @mcp.tool(name="reopen_eyeball")
    def reopen_eyeball_tool(
        task_id: int, reason: str, html: str | None = None
    ) -> dict:
        """Return a failed or passed task to pending after changing the code.

        Use this after fixing a failure rather than filing a new task, so the
        history of what was wrong stays attached to the thing being checked.

        html: for a hosted-preview task, the corrected document. It is stored
              as a new version; the version the human already verdicted is
              kept, so they can compare the fix against what they rejected.
        """
        return reopen_eyeball(start, task_id, reason, html)
```

Note `path` moved after `what_to_check` in the tool signature so the required arguments come first now that `path` is optional.

- [ ] **Step 5: Add the skill guidance**

In `src/eyeball/install/SKILL.md`, after the "When to file" section, add:

```markdown
## Hosted previews

Sometimes there is no URL to point at. `create_eyeball` takes an optional
`html` argument — a complete, self-contained HTML document — and the
companion hosts it, so the task points at something that always renders.

Reach for it when:

- the thing is not wired into a route yet (a component, a layout, an email)
- the app sets `X-Frame-Options` or a `frame-ancestors` CSP, so the real
  page cannot be shown in the dashboard's preview pane
- reaching the page needs a login the human would have to perform first

Write one self-contained document: inline your CSS and JS. External
stylesheets, fonts and scripts from a CDN will load, but the document
cannot make network calls of its own, so do not fetch data — inline the
state you want shown.

When you fix a failed preview task, pass the corrected document to
`reopen_eyeball(id, reason, html=...)`. It is stored as a new version and
the human can compare it against the one they rejected.
```

- [ ] **Step 6: Run to verify it passes**

Run: `uv run pytest tests/test_mcp_server.py -v`
Expected: all pass, including the pre-existing name and string-tripwire tests.

- [ ] **Step 7: Run the whole suite**

Run: `uv run pytest -q`
Expected: 170 passed, zero warnings.

- [ ] **Step 8: Commit**

```bash
git add src/eyeball/mcp_server.py src/eyeball/install/SKILL.md tests/test_mcp_server.py
git commit -m "feat: agents can publish a hosted preview with a task"
```

---

### Task 8: Frontend types and the pure framing logic

**Files:**
- Modify: `web/src/types.ts`, `web/src/lib/queue.ts`
- Test: `web/src/lib/queue.test.ts`

**Interfaces:**
- Consumes: the API shape from Task 6
- Produces:
  - `types.ts`: `interface Preview { id: number; task_id: number; version: number; created_at: string }`; `Task` gains `previews: Preview[]` and `verdict_preview_id: number | null`; `Config` gains `preview_port: number`
  - `queue.ts`: `hasPreview(task: Task): boolean`, `frameSrc(task: Task, config: Config, version?: number | null): string`, `latestVersion(task: Task): number | null`

`frameSrc` is the single place that decides between a hosted preview and `base_url + path`. Keeping it pure and here means it can be tested in a project with no component-test harness.

- [ ] **Step 1: Write the failing test**

Add to `web/src/lib/queue.test.ts`:

```ts
import { frameSrc, hasPreview, latestVersion } from './queue'
import type { Config, Task } from '../types'

const cfg: Config = { base_url: 'http://localhost:3000', port: 7317, preview_port: 7318 }

const withPreviews = (id: number, versions: number[]): Task => ({
  ...mk(id),
  path: '(hosted preview)',
  previews: versions.map(v => ({
    id: id * 100 + v, task_id: id, version: v, created_at: '',
  })),
})

describe('frameSrc', () => {
  it('joins base_url and path for a normal task', () => {
    expect(frameSrc({ ...mk(1), path: '/cart' }, cfg)).toBe('http://localhost:3000/cart')
  })

  it('strips a trailing slash from base_url', () => {
    const slashed = { ...cfg, base_url: 'http://localhost:3000/' }
    expect(frameSrc({ ...mk(1), path: '/cart' }, slashed))
      .toBe('http://localhost:3000/cart')
  })

  it('points a preview task at the preview port, latest version', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg))
      .toBe('http://localhost:7318/p/4/2')
  })

  it('honours an explicitly selected version', () => {
    expect(frameSrc(withPreviews(4, [1, 2]), cfg, 1))
      .toBe('http://localhost:7318/p/4/1')
  })

  it('ignores base_url entirely for a preview task', () => {
    const odd = { ...cfg, base_url: 'http://example.test' }
    expect(frameSrc(withPreviews(4, [1]), odd)).toContain('localhost:7318')
  })
})

describe('hasPreview / latestVersion', () => {
  it('detects a preview task', () => {
    expect(hasPreview(withPreviews(4, [1]))).toBe(true)
    expect(hasPreview(mk(1))).toBe(false)
  })

  it('reports the highest version, not the last in the array', () => {
    const shuffled = withPreviews(4, [2, 1, 3])
    expect(latestVersion(shuffled)).toBe(3)
  })

  it('reports null when there are no previews', () => {
    expect(latestVersion(mk(1))).toBeNull()
  })
})
```

Update the existing `mk` helper in that file to include the two new fields (`previews: []`, `verdict_preview_id: null`) so every existing test keeps compiling.

- [ ] **Step 2: Run to verify it fails**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `frameSrc` from `./queue`.

- [ ] **Step 3: Update `types.ts`**

```ts
export interface Preview {
  id: number
  task_id: number
  version: number
  created_at: string
}
```

Add to `Task`: `previews: Preview[]` and `verdict_preview_id: number | null`.
Add to `Config`: `preview_port: number`.

- [ ] **Step 4: Implement in `queue.ts`**

```ts
export function hasPreview(task: Task): boolean {
  return task.previews.length > 0
}

export function latestVersion(task: Task): number | null {
  if (!task.previews.length) return null
  return task.previews.reduce((max, p) => (p.version > max ? p.version : max), 0)
}

/** Where the preview pane should point for this task. */
export function frameSrc(
  task: Task,
  config: Config,
  version?: number | null,
): string {
  if (hasPreview(task)) {
    const v = version ?? latestVersion(task)
    return `http://localhost:${config.preview_port}/p/${task.id}/${v}`
  }
  return config.base_url.replace(/\/$/, '') + task.path
}
```

- [ ] **Step 5: Run to verify it passes**

Run: `cd web && npm test`
Expected: 24 passed (15 existing + 9 new).

- [ ] **Step 6: Build and commit**

```bash
cd web && npm run build && cd ..
git add web/src/types.ts web/src/lib/queue.ts web/src/lib/queue.test.ts
git commit -m "feat: frontend types and pure preview-framing logic"
```

---

### Task 9: The preview pane — sandbox, version bar, source view

**Files:**
- Modify: `web/src/components/PreviewPane.tsx`, `web/src/App.tsx`, `web/src/styles.css`
- Test: none (no component harness; the logic lives in `queue.ts` and is tested there)

**Interfaces:**
- Consumes: `frameSrc`, `hasPreview`, `latestVersion`, `Preview`
- Produces: `<PreviewPane src baseLabel task selectedVersion onSelectVersion />`

Three behaviors, in order of how badly getting them wrong would hurt:

1. **The iframe must carry `sandbox="allow-scripts"` and nothing else** when the task has previews. Adding `allow-same-origin` alongside `allow-scripts` would give agent-authored JavaScript its own real origin back and defeat the second isolation layer entirely.
2. **The version bar appears only when there is more than one version**, marking the one that was verdicted so the fix loop is a comparison rather than a memory test.
3. **A Source toggle** showing the raw document.

- [ ] **Step 1: Add version state to `App.tsx`**

Add `frameSrc` and `latestVersion` to the existing `./lib/queue` import, then:

```tsx
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)

  // A version choice belongs to the task it was made on.
  useEffect(() => { setSelectedVersion(null) }, [selectedId])
```

Compute the frame source and pass it down:

```tsx
        {selected && config ? (
          <>
            <PreviewPane
              src={frameSrc(selected, config, selectedVersion)}
              task={selected}
              selectedVersion={selectedVersion ?? latestVersion(selected)}
              onSelectVersion={setSelectedVersion}
            />
            <VerdictPanel … />
          </>
        ) : ( … )}
```

- [ ] **Step 2: Rewrite `PreviewPane.tsx`**

```tsx
import { useEffect, useRef, useState } from 'react'
import { hasPreview, latestVersion } from '../lib/queue'
import type { Task } from '../types'

const LOAD_HINT_MS = 3500

interface Props {
  src: string
  task: Task
  selectedVersion: number | null
  onSelectVersion: (version: number | null) => void
}

export function PreviewPane({ src, task, selectedVersion, onSelectVersion }: Props) {
  const [slow, setSlow] = useState(false)
  const [showSource, setShowSource] = useState(false)
  const [source, setSource] = useState<string | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const hosted = hasPreview(task)
  const versions = [...task.previews].sort((a, b) => b.version - a.version)
  const newest = latestVersion(task)

  useEffect(() => {
    setSlow(false)
    setShowSource(false)
    setSource(null)
    timer.current = window.setTimeout(() => setSlow(true), LOAD_HINT_MS)
    return () => window.clearTimeout(timer.current)
  }, [src])

  useEffect(() => {
    if (!showSource || source !== null) return
    let cancelled = false
    fetch(src)
      .then(r => r.text())
      .then(t => { if (!cancelled) setSource(t) })
      .catch(() => { if (!cancelled) setSource('could not load the document') })
    return () => { cancelled = true }
  }, [showSource, src, source])

  return (
    <>
      <div className="preview-bar">
        <code className="preview-url">{src}</code>

        {hosted && versions.length > 1 && (
          <div className="versions">
            {versions.map(p => (
              <button
                key={p.id}
                className={
                  'version' +
                  (p.version === selectedVersion ? ' version--on' : '') +
                  (p.id === task.verdict_preview_id ? ' version--judged' : '')
                }
                title={
                  p.id === task.verdict_preview_id
                    ? `you ${task.status === 'passed' ? 'passed' : 'failed'} this version`
                    : undefined
                }
                onClick={() => onSelectVersion(p.version === newest ? null : p.version)}
              >
                v{p.version}{p.version === newest ? ' latest' : ''}
              </button>
            ))}
          </div>
        )}

        {hosted && (
          <button className="link-button" onClick={() => setShowSource(v => !v)}>
            {showSource ? 'Preview' : 'Source'}
          </button>
        )}

        <a className="link-button" href={src} target="_blank" rel="noreferrer">
          Open ↗
        </a>
      </div>

      {showSource ? (
        <pre className="preview-source">{source ?? 'loading…'}</pre>
      ) : (
        <iframe
          className="preview"
          src={src}
          title="app preview"
          /* allow-scripts ONLY. Adding allow-same-origin would hand
             agent-authored JavaScript a real origin back. */
          {...(hosted ? { sandbox: 'allow-scripts' } : {})}
          onLoad={() => window.clearTimeout(timer.current)}
        />
      )}

      {slow && !showSource && (
        <p className="preview-hint">
          Still blank? The page may refuse to be framed — use Open ↗.
        </p>
      )}
    </>
  )
}
```

- [ ] **Step 3: Add the styles**

Append to `web/src/styles.css`:

```css
.versions { display: flex; gap: 4px; }
.version { background: none; border: 1px solid var(--line); border-radius: 3px;
  color: var(--muted); font: inherit; font-size: 12px; padding: 2px 8px;
  cursor: pointer; }
.version:hover { border-color: var(--muted); }
.version--on { border-color: var(--accent); color: var(--accent); }
.version--judged::after { content: '✓'; margin-left: 5px; opacity: .7; }
.preview-source { flex: 1; margin: 0; overflow: auto; background: var(--bg-rail);
  color: var(--text); font-family: var(--mono); font-size: 12px; line-height: 1.55;
  padding: 14px 16px; white-space: pre-wrap; word-break: break-word; }
.preview-hint { color: var(--muted); font-size: 13px; margin: 0; padding: 6px 16px;
  border-top: 1px solid var(--line); }
```

- [ ] **Step 4: Verify**

Run: `cd web && npm run build && npm test`
Expected: build clean with no type errors, 24 tests pass.

Then by hand, with `uv run eyeball serve` in a scratch repo holding one hosted-preview task with two versions: the document renders, the version bar shows `v2 latest` and `v1` with a check on the verdicted one, Source shows the markup, and Open ↗ works.

- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat: sandboxed preview rendering with version history and source view"
```

---

### Task 10: End-to-end provenance, isolation check, and README

**Files:**
- Create: `tests/test_e2e_previews.py`
- Modify: `README.md`
- Test: `tests/test_e2e_previews.py`

**Interfaces:**
- Consumes: everything

This proves the claim the whole versioning design exists to support: a passed record keeps pointing at the version that was actually looked at, even after the agent republishes.

- [ ] **Step 1: Write the failing test**

`tests/test_e2e_previews.py`:

```python
from fastapi.testclient import TestClient

from eyeball import api, config, mcp_server, preview_app, store
from eyeball.install import setup


def test_publish_verdict_republish_keeps_the_verified_version(tmp_path):
    setup.run_init(tmp_path)
    eyeball_dir = tmp_path / ".eyeball"
    mcp_server.build_server(tmp_path)

    # 1. The agent files a task with a hosted document.
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path,
        title="Isolated badge",
        path=None,
        what_to_check="Badge renders at 24px with the count centred",
        html="<!doctype html><h1 id=v>one</h1>",
    )

    # 2. The preview server serves it, isolated.
    previews = TestClient(
        preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    )
    first = previews.get(f"/p/{task['id']}")
    assert "one" in first.text
    assert "connect-src 'none'" in first.headers["content-security-policy"]

    # 3. The human passes it from the dashboard.
    dashboard = TestClient(api.create_app(eyeball_dir))
    r = dashboard.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "pass"},
        headers={api.DASHBOARD_HEADER: "1"},
    )
    assert r.status_code == 200
    verdicted_preview_id = r.json()["verdict_preview_id"]
    assert verdicted_preview_id is not None

    # 4. The agent changes it and republishes.
    mcp_server.TOOL_IMPLS["reopen_eyeball"](
        tmp_path, task["id"], reason="restyled it", html="<!doctype html><h1 id=v>two</h1>"
    )

    # 5. The record of what was verified must not have moved.
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        stored = store.get_task(conn, task["id"])
        assert stored["verdict_preview_id"] == verdicted_preview_id
        judged = store.get_preview(conn, task["id"], 1)
        assert judged["id"] == verdicted_preview_id
        assert "one" in judged["html"]
        assert store.get_preview(conn, task["id"])["html"].count("two") == 1
    finally:
        conn.close()

    # And the newest version is what a fresh viewer sees.
    assert "two" in previews.get(f"/p/{task['id']}").text
    assert "one" in previews.get(f"/p/{task['id']}/1").text


def test_no_mcp_tool_can_pass_a_hosted_preview_task(tmp_path):
    setup.run_init(tmp_path)
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path=None, what_to_check="w", html="<h1>x</h1>"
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
```

- [ ] **Step 2: Run to verify**

Run: `uv run pytest tests/test_e2e_previews.py -v`
Expected: 2 passed if Tasks 1–7 are correct. A failure here is a real integration bug — fix it before continuing.

- [ ] **Step 3: Update the README**

Add after the existing commands table:

```markdown
## Hosted previews

Sometimes there is no URL to point at — the component is not routed yet, the
app refuses to be framed, or the page is behind a login. An agent can hand
over a complete HTML document instead:

    create_eyeball(title=…, what_to_check=…, html="<!doctype html>…")

The companion serves it on its own port (`preview_port`, default 7318) and the
dashboard frames it. Every republish is kept as a new version, and the version
you passed or failed stays pinned to your verdict — so "Verified" keeps meaning
you looked at *that* document.

Hosted documents are isolated from the dashboard: a separate origin, a
sandboxed iframe, and a Content-Security-Policy that blocks every outbound
call. They can load images, fonts and scripts from a CDN; they cannot call
anything, including this tool's own API.
```

Also update the commands table to note that `eyeball serve` starts two servers.

- [ ] **Step 4: Run everything**

Run: `uv run pytest -q && cd web && npm test && npm run build`
Expected: 172 backend passed, 24 frontend passed, build clean, zero warnings.

- [ ] **Step 5: Commit**

```bash
git add tests/test_e2e_previews.py README.md
git commit -m "test: preview provenance survives republishing; document the feature"
```

---

## Spec coverage check

| Spec requirement | Task |
|---|---|
| `PRAGMA user_version` migration, idempotent, in `init_db` | 1 |
| `previews` table, `verdict_preview_id` column | 1 |
| Version numbering per task | 2 |
| 2 MB cap naming the actual size; empty rejected | 2 |
| HTML stored in SQLite, never in the list payload | 2, 6 |
| `create_eyeball(html=)` publishes v1 atomically | 3, 7 |
| `reopen_eyeball(html=)` appends a version | 3, 7 |
| Verdict pins the version; republish does not move it | 3, 10 |
| Separate origin, no API routes on the preview app | 4 |
| `connect-src 'none'` and `form-action 'none'` | 4 |
| `frame-ancestors` from the configured port | 4 |
| `preview_port` config key, default 7318 | 4 |
| Both servers under `eyeball serve` | 5 |
| Preview metadata in the task payload | 6 |
| Still six MCP tools, none setting a status | 7 |
| Skill guidance on when to use a preview | 7 |
| Frontend routes on previews, not on `path` | 8 |
| `sandbox="allow-scripts"` only | 9 |
| Version bar marking the verdicted version | 9 |
| Source toggle | 9 |
| Migration preserves existing rows byte-for-byte | 1 |
| Isolation headers actually asserted | 4, 10 |
| End-to-end provenance | 10 |

## Deferred, per the spec

Pruning old versions, diffing two versions side by side, and framing diagnostics in `eyeball init` are all out of scope here and recorded in the spec's own deferred section.
