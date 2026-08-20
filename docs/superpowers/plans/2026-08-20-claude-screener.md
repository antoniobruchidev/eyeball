# Claude Screener Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A human-clicked batch runner that lets a headless Claude session drive a browser through selected pending tasks and record `screened` verdicts with evidence and token metering, plus an app-mode browser window that owns `eyeball serve`'s lifetime.

**Architecture:** A new `screened` status sits between `pending` and the human verdicts, writable only by `store.record_screening`, which can never produce `passed`. A `Screener` subsystem (sibling of `Supervisor`, injectable into `create_app`) spawns `claude -p` with exactly two MCP servers — Playwright and a batch-scoped eyeball report server — parses stream-json for metering, and backfills `could_not_check` on timeout. The dashboard grows per-task checkboxes, select-all, and an "Eyeball with Claude (n)" button. `serve` gains a default-on owned Chromium window whose CDP endpoint the screener attaches to when present.

**Tech Stack:** Python 3.11+ (FastAPI, fastmcp, asyncio, sqlite3), React + TypeScript + Vitest in `web/`, Playwright MCP via `npx @playwright/mcp`, Claude Code CLI (`claude -p --output-format stream-json`).

**Spec:** `docs/superpowers/specs/2026-08-20-claude-screener-design.md`

## Global Constraints

- **The one guarantee:** no code path reachable by an agent may set `passed`. `store.record_screening`'s only status effect is `pending → screened`, enforced in the store. The string `set_verdict` must not appear in `src/eyeball/screener_mcp.py` (mirroring the existing `mcp_server.py` test).
- **The screener never writes `note`.** Adoption into a fail note is a dashboard affordance only.
- Screener verdict values, verbatim: `looks_right`, `looks_wrong`, `could_not_check`. Batch statuses: `running`, `finished`, `failed`, `timed_out`.
- Batch timeout default: 600 seconds. Batch concurrency: exactly one; a second dispatch is 409.
- The browser never names a path: `POST /api/screenings` takes task ids only; URLs, prompts, file paths come from the server.
- Mutating and secret-bearing routes take `Depends(_from_the_dashboard)`; the screenshot route is guarded and images are fetched with the header (blob URLs), never bare `<img src>`.
- In both browser modes the Playwright MCP config carries `--blocked-origins` with the dashboard origin; the preview origin is NOT blocked.
- Tests never spawn a live Claude or a real browser: fake executables and recorded stream-json fixtures only.
- `_writing` transaction bodies stay short; validate before opening the transaction (existing store discipline).
- New files follow existing comment style: comments explain *why*, docstrings carry design reasoning.
- Backend: `uv run pytest`. Frontend: `cd web && npm test`. Commit after every task.

---

## Phase 1 — Store

### Task 1: The `screened` status

**Files:**
- Modify: `src/eyeball/store.py` (STATUSES, `_STATUS_RANK`, `list_tasks` default, `update_task`, `_insert_preview`)
- Modify: `src/eyeball/digest.py`
- Test: `tests/test_store_screened_status.py`, modify `tests/test_digest.py`

**Interfaces:**
- Produces: `store.SCREENED = "screened"`; `STATUSES = (PENDING, SCREENED, PASSED, FAILED, ARCHIVED)`; default `list_tasks` statuses `[FAILED, PENDING, SCREENED]`; ordering failed < pending < screened < passed; `update_task` and `_insert_preview` knock `screened` back to `pending`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_store_screened_status.py
import pytest

from eyeball import store


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def _force_status(conn, task_id, status):
    # Test-only backdoor: Task 2 adds the real path into `screened`.
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
    conn.commit()


def test_screened_is_a_known_status(conn, task):
    assert store.SCREENED == "screened"
    assert store.SCREENED in store.STATUSES
    assert store.counts(conn)["screened"] == 0


def test_default_listing_includes_screened_after_pending(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")
    _force_status(conn, a["id"], store.SCREENED)
    listed = store.list_tasks(conn)
    assert [t["id"] for t in listed] == [b["id"], a["id"]]


def test_human_verdicts_work_from_screened(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED


def test_update_knocks_screened_back_to_pending(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.update_task(conn, task["id"], title="edited")
    assert out["status"] == store.PENDING


def test_update_leaves_other_statuses_alone(conn, task):
    out = store.update_task(conn, task["id"], title="edited")
    assert out["status"] == store.PENDING


def test_new_preview_knocks_screened_back_to_pending(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    store.publish_preview(conn, task["id"], "<!doctype html><p>v1</p>")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_reopen_works_from_screened(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.reopen_task(conn, task["id"], reason="changed the layout")
    assert out["status"] == store.PENDING
```

Add to `tests/test_digest.py` (match its existing fixture names when editing — it uses the shared `conn` fixture):

```python
def test_digest_counts_screened(conn):
    t = store.create_task(conn, title="a", path="/a", what_to_check="w")
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE tasks SET status = 'screened' WHERE id = ?", (t["id"],))
    conn.commit()
    text = digest.render(conn)
    assert "1 pre-screened by Claude" in text
    assert "/a" in text  # screened is still outstanding
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_store_screened_status.py tests/test_digest.py -v`
Expected: FAIL — `AttributeError: module 'eyeball.store' has no attribute 'SCREENED'` and the digest assertion.

- [ ] **Step 3: Implement**

In `src/eyeball/store.py`:

```python
PENDING = "pending"
SCREENED = "screened"
PASSED = "passed"
FAILED = "failed"
ARCHIVED = "archived"
STATUSES = (PENDING, SCREENED, PASSED, FAILED, ARCHIVED)
```

```python
_STATUS_RANK = (
    f"CASE status WHEN '{FAILED}' THEN 0 WHEN '{PENDING}' THEN 1 "
    f"WHEN '{SCREENED}' THEN 2 WHEN '{PASSED}' THEN 3 ELSE 4 END"
)
```

In `list_tasks`, the default statuses become the outstanding three — screened is pre-checked, not verified, so the agent-facing default listing must keep showing it:

```python
    if status is None:
        statuses = [FAILED, PENDING, SCREENED]
```

In `update_task`, inside `_writing` after the archived check — an edit invalidates a screening the same way it would invalidate nothing else, because only `screened` claims anything about current content:

```python
        if current["status"] == SCREENED:
            sets.append("status = ?")
            params.append(PENDING)
```

Note: `update_task` builds `sets`/`params` before `_writing`; move the two lines above to just before the `conn.execute` so they see `current`.

In `_insert_preview`, replace the trailing `UPDATE tasks SET updated_at` with one that also demotes a screened task — a republished document is new work the screener has not seen:

```python
    conn.execute(
        "UPDATE tasks SET updated_at = ?, "
        "status = CASE WHEN status = ? THEN ? ELSE status END "
        "WHERE id = ?",
        (_now(), SCREENED, PENDING, task_id),
    )
```

`reopen_task` and `set_verdict` need no change: reopen already returns any non-archived, non-pending task to `pending`, and `set_verdict` refuses only `ARCHIVED`.

In `src/eyeball/digest.py`, mention screened only when there are any — most repos will have none most of the time and the line should not grow a permanent zero:

```python
    c = store.counts(conn)
    headline = (
        f"Eyeball: {c['failed']} FAILED awaiting fix, "
        f"{c['pending']} pending review."
    )
    if c["screened"]:
        headline = headline[:-1] + f", {c['screened']} pre-screened by Claude."
    lines = [headline]
```

- [ ] **Step 4: Run the full backend suite**

Run: `uv run pytest`
Expected: PASS. If `tests/test_store_list.py` or `tests/test_api.py` assert on counts dicts or default listings, update them to include `screened` (counts gain a `"screened": 0` key).

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py src/eyeball/digest.py tests/test_store_screened_status.py tests/test_digest.py
git commit -m "feat(store): screened status between pending and the verdicts"
```

### Task 2: Screenings schema and store functions

**Files:**
- Modify: `src/eyeball/store.py` (schema v3, batch + screening functions)
- Test: `tests/test_store_screenings.py`, modify `tests/test_migration.py`

**Interfaces:**
- Produces (all in `store`):
  - `SCREENER_VERDICTS = ("looks_right", "looks_wrong", "could_not_check")`
  - `BATCH_STATUSES = ("running", "finished", "failed", "timed_out")`
  - `create_batch(conn, task_ids: list[int]) -> dict` — validates every id is `PENDING`, refuses (`Conflict`) while another batch is `running`; row: `{id, created_at, finished_at: None, task_ids, status: "running", usage: None, cost_usd: None, log_path: None}`
  - `get_batch(conn, batch_id: int) -> dict`, `current_batch(conn) -> dict | None`
  - `finish_batch(conn, batch_id, status, usage: dict | None = None, cost_usd: float | None = None, log_path: str | None = None) -> dict`
  - `record_screening(conn, *, batch_id, task_id, verdict, summary, findings: list[dict] | None = None, preview_version: int | None = None, url: str | None = None) -> dict` — returns the screening row plus `"applied": bool`
  - `screenings_for(conn, task_ids: list[int]) -> dict[int, list[dict]]` (findings JSON-parsed, oldest first)
  - `get_screening(conn, screening_id: int) -> dict`
  - `unreported_task_ids(conn, batch_id: int) -> list[int]`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_store_screenings.py
import pytest

from eyeball import store
from eyeball.errors import Conflict, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


@pytest.fixture
def batch(conn, task):
    return store.create_batch(conn, [task["id"]])


def test_create_batch_requires_pending_tasks(conn, task):
    store.set_verdict(conn, task["id"], "pass", actor="human")
    with pytest.raises(ValidationError):
        store.create_batch(conn, [task["id"]])


def test_one_running_batch_at_a_time(conn, task, batch):
    with pytest.raises(Conflict):
        store.create_batch(conn, [task["id"]])


def test_finished_batch_frees_the_slot(conn, task, batch):
    store.finish_batch(conn, batch["id"], "finished")
    assert store.current_batch(conn) is None
    store.create_batch(conn, [task["id"]])  # no raise


def test_looks_right_sets_screened(conn, task, batch):
    out = store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_right", summary="renders as described",
    )
    assert out["applied"] is True
    assert store.get_task(conn, task["id"])["status"] == store.SCREENED


def test_looks_wrong_leaves_pending_with_report(conn, task, batch):
    store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="button overlaps footer",
        findings=[{"text": "overlap at 375px", "screenshot": "shot-1.png"}],
    )
    assert store.get_task(conn, task["id"])["status"] == store.PENDING
    reports = store.screenings_for(conn, [task["id"]])[task["id"]]
    assert reports[0]["findings"] == [
        {"text": "overlap at 375px", "screenshot": "shot-1.png"}
    ]


def test_record_screening_cannot_set_passed(conn, task, batch):
    # The ceiling, stated as a test: no verdict value reaches passed.
    for verdict in store.SCREENER_VERDICTS:
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict=verdict, summary="s",
        )
    assert store.get_task(conn, task["id"])["status"] != store.PASSED


def test_report_outside_the_batch_is_refused(conn, task, batch):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=other["id"],
            verdict="looks_right", summary="s",
        )


def test_stale_task_keeps_report_but_not_screened(conn, task, batch):
    store.update_task(conn, task["id"], title="edited mid-batch")
    out = store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_right", summary="looked at the old version",
    )
    assert out["applied"] is False
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_unreported_task_ids(conn, batch, task):
    assert store.unreported_task_ids(conn, batch["id"]) == [task["id"]]
    store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="could_not_check", summary="page never loaded",
    )
    assert store.unreported_task_ids(conn, batch["id"]) == []


def test_bad_verdict_and_bad_findings_are_refused(conn, task, batch):
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="passed", summary="s",
        )
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s", findings=[{"no_text": True}],
        )
```

Add to `tests/test_migration.py` (follow its existing pattern for building an old-version db):

```python
def test_v2_database_gains_screening_tables(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    conn = store.connect(db)
    try:
        names = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"screenings", "screening_batches"} <= names
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    finally:
        conn.close()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_store_screenings.py -v`
Expected: FAIL — `AttributeError` on `create_batch`.

- [ ] **Step 3: Implement in `src/eyeball/store.py`**

Schema — bump `_SCHEMA_VERSION = 3` and add to `_migrate` after the `< 2` block:

```python
_SCREENING_TABLES = """
CREATE TABLE IF NOT EXISTS screening_batches (
  id          INTEGER PRIMARY KEY,
  created_at  TEXT NOT NULL,
  finished_at TEXT,
  task_ids    TEXT NOT NULL,
  status      TEXT NOT NULL,
  usage       TEXT,
  cost_usd    REAL,
  log_path    TEXT
);
CREATE TABLE IF NOT EXISTS screenings (
  id              INTEGER PRIMARY KEY,
  task_id         INTEGER NOT NULL REFERENCES tasks(id),
  batch_id        INTEGER NOT NULL REFERENCES screening_batches(id),
  verdict         TEXT NOT NULL,
  summary         TEXT NOT NULL,
  findings        TEXT NOT NULL DEFAULT '[]',
  preview_version INTEGER,
  url             TEXT,
  commit_sha      TEXT,
  created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_screenings_task  ON screenings(task_id);
CREATE INDEX IF NOT EXISTS idx_screenings_batch ON screenings(batch_id);
"""
```

In `_migrate` (individual statements, same reasoning as the v2 block — `executescript` commits implicitly):

```python
        if version < 3:
            for statement in _SCREENING_TABLES.split(";"):
                if statement.strip():
                    conn.execute(statement)
```

Functions (place after the preview block):

```python
SCREENER_VERDICTS = ("looks_right", "looks_wrong", "could_not_check")
BATCH_RUNNING, BATCH_FINISHED, BATCH_FAILED, BATCH_TIMED_OUT = (
    "running", "finished", "failed", "timed_out",
)
BATCH_STATUSES = (BATCH_RUNNING, BATCH_FINISHED, BATCH_FAILED, BATCH_TIMED_OUT)


def _row_to_batch(row: sqlite3.Row) -> dict:
    batch = dict(row)
    batch["task_ids"] = json.loads(batch["task_ids"])
    if batch["usage"] is not None:
        batch["usage"] = json.loads(batch["usage"])
    return batch


def _row_to_screening(row: sqlite3.Row) -> dict:
    screening = dict(row)
    screening["findings"] = json.loads(screening["findings"] or "[]")
    return screening


def _validate_findings(findings: object) -> str:
    if findings is None:
        return "[]"
    if not isinstance(findings, (list, tuple)):
        raise ValidationError("findings must be a list")
    cleaned = []
    for item in findings:
        if not isinstance(item, dict) or not isinstance(item.get("text"), str) \
                or not item["text"].strip():
            raise ValidationError(
                "each finding needs a non-empty 'text'; 'screenshot' is optional"
            )
        shot = item.get("screenshot")
        if shot is not None and not isinstance(shot, str):
            raise ValidationError("a finding's screenshot must be a filename string")
        cleaned.append({"text": item["text"].strip(), "screenshot": shot})
    return json.dumps(cleaned)


def create_batch(conn: sqlite3.Connection, task_ids: list[int]) -> dict:
    if not task_ids:
        raise ValidationError("a screening batch needs at least one task id")
    with _writing(conn):
        row = conn.execute(
            "SELECT id FROM screening_batches WHERE status = ? LIMIT 1",
            (BATCH_RUNNING,),
        ).fetchone()
        if row is not None:
            raise Conflict(
                f"screening batch {row['id']} is still running; "
                f"one batch at a time"
            )
        for task_id in task_ids:
            task = get_task(conn, task_id)
            if task["status"] != PENDING:
                raise ValidationError(
                    f"task {task_id} is {task['status']!r}; "
                    f"only pending tasks can be screened"
                )
        cur = conn.execute(
            "INSERT INTO screening_batches (created_at, task_ids, status) "
            "VALUES (?, ?, ?)",
            (_now(), json.dumps(list(task_ids)), BATCH_RUNNING),
        )
        result = get_batch(conn, cur.lastrowid)
    return result


def get_batch(conn: sqlite3.Connection, batch_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM screening_batches WHERE id = ?", (batch_id,)
    ).fetchone()
    if row is None:
        raise NotFound(f"no screening batch with id {batch_id}")
    return _row_to_batch(row)


def current_batch(conn: sqlite3.Connection) -> dict | None:
    row = conn.execute(
        "SELECT * FROM screening_batches WHERE status = ? "
        "ORDER BY id DESC LIMIT 1",
        (BATCH_RUNNING,),
    ).fetchone()
    return _row_to_batch(row) if row else None


def finish_batch(
    conn: sqlite3.Connection,
    batch_id: int,
    status: str,
    usage: dict | None = None,
    cost_usd: float | None = None,
    log_path: str | None = None,
) -> dict:
    if status not in (BATCH_FINISHED, BATCH_FAILED, BATCH_TIMED_OUT):
        raise ValidationError(f"cannot finish a batch into {status!r}")
    with _writing(conn):
        get_batch(conn, batch_id)
        conn.execute(
            "UPDATE screening_batches SET status = ?, finished_at = ?, "
            "usage = ?, cost_usd = ?, log_path = ? WHERE id = ?",
            (status, _now(),
             json.dumps(usage) if usage is not None else None,
             cost_usd, log_path, batch_id),
        )
        result = get_batch(conn, batch_id)
    return result


def record_screening(
    conn: sqlite3.Connection,
    *,
    batch_id: int,
    task_id: int,
    verdict: str,
    summary: str,
    findings: list[dict] | None = None,
    preview_version: int | None = None,
    url: str | None = None,
) -> dict:
    """Record one screener report. The ceiling of this function is SCREENED.

    This is the screener's only write path, and it can never produce
    `passed` — the one guarantee's sibling. `applied` in the returned dict
    says whether looks_right actually moved the task: a task that changed
    after the batch was minted keeps the report as evidence, but a
    looks_right for a version that is no longer current moves nothing.
    """
    if verdict not in SCREENER_VERDICTS:
        raise ValidationError(
            f"verdict must be one of {SCREENER_VERDICTS}, got {verdict!r}"
        )
    summary = _require_text(summary, "summary")
    findings_json = _validate_findings(findings)

    with _writing(conn):
        batch = get_batch(conn, batch_id)
        if batch["status"] != BATCH_RUNNING:
            raise ValidationError(f"batch {batch_id} is not running")
        if task_id not in batch["task_ids"]:
            raise ValidationError(
                f"task {task_id} is not part of screening batch {batch_id}"
            )
        task = get_task(conn, task_id)
        # Lexical comparison is safe: both are our own UTC isoformat strings.
        stale = task["updated_at"] > batch["created_at"]
        applied = (
            verdict == "looks_right"
            and task["status"] == PENDING
            and not stale
        )
        now = _now()
        cur = conn.execute(
            "INSERT INTO screenings (task_id, batch_id, verdict, summary, "
            "findings, preview_version, url, commit_sha, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task_id, batch_id, verdict, summary, findings_json,
             preview_version, url, task["commit_sha"], now),
        )
        if applied:
            conn.execute(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (SCREENED, now, task_id),
            )
        row = conn.execute(
            "SELECT * FROM screenings WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    result = _row_to_screening(row)
    result["applied"] = applied
    return result


def get_screening(conn: sqlite3.Connection, screening_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM screenings WHERE id = ?", (screening_id,)
    ).fetchone()
    if row is None:
        raise NotFound(f"no screening with id {screening_id}")
    return _row_to_screening(row)


def screenings_for(
    conn: sqlite3.Connection, task_ids: list[int]
) -> dict[int, list[dict]]:
    """Screening reports for many tasks in one query, oldest first."""
    if not task_ids:
        return {}
    placeholders = ",".join("?" * len(task_ids))
    grouped: dict[int, list[dict]] = {task_id: [] for task_id in task_ids}
    for row in conn.execute(
        f"SELECT * FROM screenings WHERE task_id IN ({placeholders}) "
        f"ORDER BY task_id, id",
        list(task_ids),
    ):
        grouped[row["task_id"]].append(_row_to_screening(row))
    return grouped


def unreported_task_ids(conn: sqlite3.Connection, batch_id: int) -> list[int]:
    batch = get_batch(conn, batch_id)
    reported = {
        r["task_id"]
        for r in conn.execute(
            "SELECT task_id FROM screenings WHERE batch_id = ?", (batch_id,)
        )
    }
    return [t for t in batch["task_ids"] if t not in reported]
```

`Conflict` needs importing in store.py: extend the existing `from .errors import ...` line.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_store_screenings.py tests/test_migration.py -v` then `uv run pytest`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/store.py tests/test_store_screenings.py tests/test_migration.py
git commit -m "feat(store): screening batches and reports, schema v3"
```

---

## Phase 2 — Report server and metering

### Task 3: The screener's report MCP server

**Files:**
- Create: `src/eyeball/screener_mcp.py`, `src/eyeball/__main__.py`
- Modify: `src/eyeball/cli.py` (mcp subparser + `cmd_mcp`)
- Test: `tests/test_screener_mcp.py`

**Interfaces:**
- Consumes: `store.record_screening`, `store.get_batch` (Task 2).
- Produces: `screener_mcp.build_screener_server(start: Path, batch_id: int) -> FastMCP` exposing one tool `report_screening(task_id, verdict, summary, findings?, preview_version?, url?)`; `screener_mcp.batch_dir(eyeball_dir, batch_id) -> Path` (= `eyeball_dir / "screenings" / f"batch-{batch_id}"`, the Playwright `--output-dir`); `screener_mcp.collect_screenshots(eyeball_dir, batch_id, screening) -> dict` (moves referenced files to `eyeball_dir/"screenings"/<task_id>/<screening_id>/`, returns the screening with findings' screenshots reduced to basenames; a missing file nulls that finding's screenshot rather than failing the report). CLI: `eyeball mcp --screener <batch_id>` runs this server; `python -m eyeball` works.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_screener_mcp.py
import inspect
from pathlib import Path

import pytest

from eyeball import config, screener_mcp, store
from eyeball.errors import ValidationError


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    return tmp_path


def _setup(repo):
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        task = store.create_task(conn, title="t", path="/p", what_to_check="w")
        batch = store.create_batch(conn, [task["id"]])
    finally:
        conn.close()
    return task, batch


def test_the_verdict_path_is_never_named_here():
    src = inspect.getsource(screener_mcp)
    assert "set_verdict" not in src, (
        "the screener report layer must never call the verdict path"
    )


def test_report_tool_records_and_applies(repo):
    task, batch = _setup(repo)
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_right", summary="renders fine",
    )
    assert result["applied"] is True
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_task(conn, task["id"])["status"] == store.SCREENED
    finally:
        conn.close()


def test_report_confined_to_the_batch(repo):
    task, batch = _setup(repo)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    finally:
        conn.close()
    with pytest.raises(ValidationError):
        screener_mcp.report_screening(
            repo, batch["id"], task_id=other["id"],
            verdict="looks_right", summary="s",
        )


def test_screenshots_move_from_batch_dir_to_evidence_dir(repo):
    task, batch = _setup(repo)
    out = screener_mcp.batch_dir(repo / ".eyeball", batch["id"])
    out.mkdir(parents=True)
    (out / "shot-1.png").write_bytes(b"\x89PNG fake")
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="overlap",
        findings=[{"text": "overlap at 375px", "screenshot": "shot-1.png"}],
    )
    dest = (repo / ".eyeball" / "screenings"
            / str(task["id"]) / str(result["id"]) / "shot-1.png")
    assert dest.exists()
    assert result["findings"][0]["screenshot"] == "shot-1.png"


def test_screenshot_names_cannot_traverse(repo):
    task, batch = _setup(repo)
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="s",
        findings=[{"text": "f", "screenshot": "../../db.sqlite"}],
    )
    # A path that is not a plain existing file in the batch dir is dropped,
    # never followed.
    assert result["findings"][0]["screenshot"] is None


def test_build_server_exposes_exactly_one_tool(repo):
    server = screener_mcp.build_screener_server(repo, batch_id=1)
    import asyncio
    tools = asyncio.get_event_loop().run_until_complete(server.get_tools())
    assert set(tools) == {"report_screening"}
```

(If `server.get_tools()` differs in the installed fastmcp version, mirror whatever `tests/test_mcp_server.py` does to enumerate tools — copy its approach exactly.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_screener_mcp.py -v`
Expected: FAIL — no module `eyeball.screener_mcp`.

- [ ] **Step 3: Implement**

`src/eyeball/screener_mcp.py`:

```python
"""The screener's report surface. One tool, one batch, ceiling = screened.

Deliberately a separate module from mcp_server.py: that file's test asserts
the verdict path is never named there, and this one gets the same test. The
tool here is scoped to a single batch id at process start — a screener
session cannot report tasks outside the batch a human clicked together.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastmcp import FastMCP

from . import config, store


def batch_dir(eyeball_dir: Path, batch_id: int) -> Path:
    """Where the screener's browser writes screenshots for this batch."""
    return Path(eyeball_dir) / "screenings" / f"batch-{batch_id}"


def collect_screenshots(eyeball_dir: Path, batch_id: int, screening: dict) -> dict:
    """Move referenced screenshots into the screening's evidence directory.

    Only plain files directly inside the batch output dir are accepted —
    `Path(name).name` strips any traversal, and a name that is not sitting
    in the batch dir is dropped (screenshot -> None) rather than failing
    the report: the text finding is still evidence worth keeping.
    """
    source_dir = batch_dir(eyeball_dir, batch_id)
    dest_dir = (Path(eyeball_dir) / "screenings"
                / str(screening["task_id"]) / str(screening["id"]))
    cleaned = []
    for finding in screening["findings"]:
        shot = finding.get("screenshot")
        if shot is not None:
            name = Path(shot).name
            source = source_dir / name
            if name and source.is_file():
                dest_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(dest_dir / name))
                shot = name
            else:
                shot = None
        cleaned.append({"text": finding["text"], "screenshot": shot})
    if cleaned != screening["findings"]:
        conn = store.connect(config.db_path(Path(eyeball_dir)))
        try:
            with store._writing(conn):
                conn.execute(
                    "UPDATE screenings SET findings = ? WHERE id = ?",
                    (__import__("json").dumps(cleaned), screening["id"]),
                )
        finally:
            conn.close()
    return {**screening, "findings": cleaned}


def report_screening(
    start: Path,
    batch_id: int,
    *,
    task_id: int,
    verdict: str,
    summary: str,
    findings: list[dict] | None = None,
    preview_version: int | None = None,
    url: str | None = None,
) -> dict:
    eyeball_dir = config.require_dir(Path(start))
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        screening = store.record_screening(
            conn,
            batch_id=batch_id,
            task_id=task_id,
            verdict=verdict,
            summary=summary,
            findings=findings,
            preview_version=preview_version,
            url=url,
        )
    finally:
        conn.close()
    applied = screening.pop("applied")
    screening = collect_screenshots(eyeball_dir, batch_id, screening)
    screening["applied"] = applied
    return screening


def build_server(start: Path, batch_id: int) -> FastMCP:
    start = Path(start)
    mcp = FastMCP("eyeball-screener")

    @mcp.tool(name="report_screening")
    def report_screening_tool(
        task_id: int,
        verdict: str,
        summary: str,
        findings: list[dict] | None = None,
        preview_version: int | None = None,
        url: str | None = None,
    ) -> dict:
        """Report the result of screening one task from this batch.

        verdict: looks_right | looks_wrong | could_not_check
        summary: one paragraph, your own words, written for the human
        findings: [{"text": ..., "screenshot": "<filename you saved>"}]
                  — screenshot filenames are the ones the browser's
                  screenshot tool reported saving
        preview_version: the version you were shown, for a hosted preview
        url: the URL you actually loaded

        Report EVERY task in the batch, even one you could not check —
        could_not_check with the reason beats silence.
        """
        return report_screening(
            start, batch_id,
            task_id=task_id, verdict=verdict, summary=summary,
            findings=findings, preview_version=preview_version, url=url,
        )

    return mcp


# The name Task 3's tests import.
build_screener_server = build_server
```

Replace the `__import__("json")` hack with a top-level `import json` — written out here only to keep the block self-contained.

`src/eyeball/__main__.py` (makes `python -m eyeball` a stable way for the runner to spawn the report server regardless of PATH):

```python
from .cli import main

raise SystemExit(main())
```

`src/eyeball/cli.py` — the mcp subparser grows a flag:

```python
    mcp_parser = sub.add_parser("mcp", help="run the MCP stdio server")
    mcp_parser.add_argument(
        "--screener", type=int, default=None, metavar="BATCH_ID",
        help="run the screener's report server for one batch instead",
    )
```

and `cmd_mcp` becomes:

```python
def cmd_mcp(args: argparse.Namespace) -> int:
    eyeball_dir = config.require_dir(Path.cwd())
    store.init_db(config.db_path(eyeball_dir))
    if getattr(args, "screener", None) is not None:
        from . import screener_mcp
        screener_mcp.build_server(eyeball_dir.parent, args.screener).run()
        return 0
    from . import mcp_server
    mcp_server.build_server(eyeball_dir.parent).run()
    return 0
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_screener_mcp.py tests/test_cli.py -v` then `uv run pytest`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/screener_mcp.py src/eyeball/__main__.py src/eyeball/cli.py tests/test_screener_mcp.py
git commit -m "feat: batch-scoped report MCP server, eyeball mcp --screener"
```

### Task 4: Metering — parsing stream-json into usage

**Files:**
- Create: `src/eyeball/metering.py`
- Test: `tests/test_metering.py`

**Interfaces:**
- Produces: `metering.Meter` with:
  - `feed(line: str) -> None` — one stdout line; junk is ignored
  - `reported: list[int]` — task ids seen in `report_screening` tool_use inputs, in order
  - `output_tokens_so_far: int` — live counter for SSE
  - `result() -> dict` with keys `input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, total_tokens, cost_usd, turns, duration_ms, context_fill_pct, per_task_pct (dict[str,float]), overhead_pct` — exact values from the stream, percentages computed; per-task explicitly rough (attribution by turns, split at each report call)
  - `metering.REPORT_TOOL = "mcp__eyeball_report__report_screening"`, `metering.DEFAULT_CONTEXT_WINDOW = 200_000`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_metering.py
import json

from eyeball import metering


def _assistant(output_tokens, input_tokens=1000, cache_read=0, tool=None):
    content = [{"type": "text", "text": "…"}]
    if tool is not None:
        content.append({
            "type": "tool_use", "name": metering.REPORT_TOOL,
            "input": {"task_id": tool},
        })
    return json.dumps({
        "type": "assistant",
        "message": {
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": 0,
            },
            "content": content,
        },
    })


def _result(cost=0.42, window=200_000):
    return json.dumps({
        "type": "result", "subtype": "success",
        "total_cost_usd": cost, "num_turns": 4, "duration_ms": 61_000,
        "usage": {
            "input_tokens": 3000, "output_tokens": 900,
            "cache_read_input_tokens": 50_000,
            "cache_creation_input_tokens": 10_000,
        },
        "modelUsage": {"claude-opus-5": {"contextWindow": window}},
    })


def test_totals_come_from_the_result_message():
    meter = metering.Meter()
    for line in (_assistant(300), _assistant(300, tool=7), _result()):
        meter.feed(line)
    out = meter.result()
    assert out["output_tokens"] == 900
    assert out["cost_usd"] == 0.42
    assert out["total_tokens"] == 3000 + 900 + 50_000 + 10_000
    assert out["duration_ms"] == 61_000


def test_context_fill_uses_the_last_assistant_context():
    meter = metering.Meter()
    meter.feed(_assistant(10, input_tokens=2000, cache_read=98_000))
    meter.feed(_result(window=200_000))
    assert meter.result()["context_fill_pct"] == 50.0


def test_turns_attribute_to_the_task_reported_at_their_end():
    meter = metering.Meter()
    meter.feed(_assistant(100))
    meter.feed(_assistant(100, tool=7))    # 200 to task 7
    meter.feed(_assistant(600, tool=9))    # 600 to task 9
    meter.feed(_assistant(100))            # trailing -> overhead
    meter.feed(_result())
    out = meter.result()
    assert out["per_task_pct"]["7"] == 20.0
    assert out["per_task_pct"]["9"] == 60.0
    assert out["overhead_pct"] == 20.0
    assert meter.reported == [7, 9]


def test_junk_and_partial_lines_are_ignored():
    meter = metering.Meter()
    meter.feed("not json at all")
    meter.feed('{"type": "system", "subtype": "init"}')
    meter.feed(_result())
    assert meter.result()["cost_usd"] == 0.42


def test_no_result_message_still_produces_a_result():
    meter = metering.Meter()
    meter.feed(_assistant(120, tool=3))
    out = meter.result()
    assert out["cost_usd"] is None
    assert out["output_tokens"] == 120  # summed from what was seen
    assert meter.output_tokens_so_far == 120
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_metering.py -v`
Expected: FAIL — no module.

- [ ] **Step 3: Implement `src/eyeball/metering.py`**

```python
"""Token accounting for a screener session, from claude's stream-json stdout.

Nothing here estimates what the stream states exactly (totals, cost); the
one rough number — per-task share — is attributed by turns, split at each
report_screening call, and callers label it rough. A crashed session that
never emitted its result message still yields a best-effort result summed
from the assistant messages seen, with cost_usd None: partial truth beats
none after a timeout.
"""

from __future__ import annotations

import json

REPORT_TOOL = "mcp__eyeball_report__report_screening"
DEFAULT_CONTEXT_WINDOW = 200_000


class Meter:
    def __init__(self) -> None:
        self.reported: list[int] = []
        self.output_tokens_so_far = 0
        self._bucket = 0                 # output tokens since the last report
        self._per_task: dict[str, int] = {}
        self._seen_output = 0
        self._last_context = 0
        self._window = DEFAULT_CONTEXT_WINDOW
        self._result_msg: dict | None = None

    def feed(self, line: str) -> None:
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            return
        if not isinstance(event, dict):
            return
        if event.get("type") == "assistant":
            self._feed_assistant(event.get("message") or {})
        elif event.get("type") == "result":
            self._result_msg = event
            for usage in (event.get("modelUsage") or {}).values():
                window = usage.get("contextWindow")
                if isinstance(window, int) and window > 0:
                    self._window = max(self._window, window)

    def _feed_assistant(self, message: dict) -> None:
        usage = message.get("usage") or {}
        output = usage.get("output_tokens") or 0
        self._seen_output += output
        self.output_tokens_so_far = self._seen_output
        self._bucket += output
        self._last_context = (
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
        )
        for block in message.get("content") or []:
            if (isinstance(block, dict) and block.get("type") == "tool_use"
                    and block.get("name") == REPORT_TOOL):
                task_id = (block.get("input") or {}).get("task_id")
                if task_id is not None:
                    self.reported.append(int(task_id))
                    key = str(task_id)
                    self._per_task[key] = (
                        self._per_task.get(key, 0) + self._bucket
                    )
                    self._bucket = 0

    def result(self) -> dict:
        final = self._result_msg or {}
        usage = final.get("usage") or {}
        output = usage.get("output_tokens") or self._seen_output
        input_ = usage.get("input_tokens") or 0
        cache_read = usage.get("cache_read_input_tokens") or 0
        cache_new = usage.get("cache_creation_input_tokens") or 0
        attributed = sum(self._per_task.values()) + self._bucket

        def pct(part: int, whole: int) -> float:
            return round(100.0 * part / whole, 1) if whole else 0.0

        return {
            "input_tokens": input_,
            "output_tokens": output,
            "cache_read_tokens": cache_read,
            "cache_creation_tokens": cache_new,
            "total_tokens": input_ + output + cache_read + cache_new,
            "cost_usd": final.get("total_cost_usd"),
            "turns": final.get("num_turns"),
            "duration_ms": final.get("duration_ms"),
            "context_fill_pct": pct(self._last_context, self._window),
            "per_task_pct": {
                key: pct(tokens, attributed)
                for key, tokens in self._per_task.items()
            },
            "overhead_pct": pct(self._bucket, attributed),
        }
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_metering.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/metering.py tests/test_metering.py
git commit -m "feat: meter screener sessions from stream-json"
```

---

## Phase 3 — Runner and API

### Task 5: The runner

**Files:**
- Create: `src/eyeball/screener.py`
- Create: `tests/fake_claude.py` (a stub the tests point `claude_cmd` at)
- Test: `tests/test_screener.py`

**Interfaces:**
- Consumes: `store` batch/screening functions (Task 2), `screener_mcp.batch_dir` (Task 3), `metering.Meter` (Task 4).
- Produces: `screener.Screener(eyeball_dir, *, live_ports=None, claude_cmd=None, timeout=600.0)` with:
  - `cdp_endpoint: str | None` attribute (None → headless `--isolated`; set by serve when the owned window exists, Task 11)
  - `availability() -> dict` — `{"available": bool, "reason": str | None}` from `shutil.which` on claude + npx
  - `start_batch(task_ids: list[int]) -> dict` — creates the store batch (which raises `Conflict`/`ValidationError`), spawns the run as an asyncio task, returns the batch row
  - `status() -> dict | None` — `{**batch, "done_ids": [...], "tokens_so_far": int}` while running, else the most recently finished batch or None
  - `fingerprint() -> str` — for the SSE tick
  - `aclose()` — kill a running batch (used by serve shutdown)
  - `DASHBOARD_TOOL_ALLOWLIST = "mcp__browser,mcp__eyeball_report"` module constant

- [ ] **Step 1: Write the stub and the failing tests**

`tests/fake_claude.py` — stands in for the `claude` binary. Mode comes from `FAKE_CLAUDE_MODE`; it finds the batch id by reading the `--mcp-config` file the runner wrote (the report server's args carry it), then writes screenings straight into the store, which is exactly what the real report-server subprocess would do:

```python
"""A claude -p stand-in for runner tests. Emits stream-json; optionally reports."""
import json
import os
import sys
import time
from pathlib import Path


def arg_after(flag):
    argv = sys.argv
    return argv[argv.index(flag) + 1] if flag in argv else None


def main():
    mode = os.environ.get("FAKE_CLAUDE_MODE", "reports_all")
    if mode == "hang":
        time.sleep(600)
        return
    config_path = arg_after("--mcp-config")
    mcp = json.loads(Path(config_path).read_text())
    report_args = mcp["mcpServers"]["eyeball_report"]["args"]
    batch_id = int(report_args[report_args.index("--screener") + 1])

    sys.path.insert(0, os.environ["EYEBALL_SRC"])
    from eyeball import config as cfg, store
    eyeball_dir = cfg.require_dir(Path.cwd())
    conn = store.connect(cfg.db_path(eyeball_dir))
    try:
        batch = store.get_batch(conn, batch_id)
        for i, task_id in enumerate(batch["task_ids"]):
            if mode == "reports_first_only" and i > 0:
                break
            store.record_screening(
                conn, batch_id=batch_id, task_id=task_id,
                verdict="looks_right", summary="stub looked, stub liked it",
            )
            print(json.dumps({
                "type": "assistant",
                "message": {
                    "usage": {"input_tokens": 100, "output_tokens": 50,
                              "cache_read_input_tokens": 0,
                              "cache_creation_input_tokens": 0},
                    "content": [{
                        "type": "tool_use",
                        "name": "mcp__eyeball_report__report_screening",
                        "input": {"task_id": task_id},
                    }],
                },
            }), flush=True)
    finally:
        conn.close()
    print(json.dumps({
        "type": "result", "subtype": "success", "total_cost_usd": 0.05,
        "num_turns": 2, "duration_ms": 1200,
        "usage": {"input_tokens": 100, "output_tokens": 50,
                  "cache_read_input_tokens": 0,
                  "cache_creation_input_tokens": 0},
        "modelUsage": {},
    }), flush=True)


if __name__ == "__main__":
    main()
```

```python
# tests/test_screener.py
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from eyeball import config, screener as screener_mod, store

STUB = [sys.executable, str(Path(__file__).parent / "fake_claude.py")]
SRC = str(Path(__file__).parent.parent / "src")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EYEBALL_SRC", SRC)
    return tmp_path


def _tasks(repo, n=2):
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        return [
            store.create_task(conn, title=f"t{i}", path=f"/p{i}",
                              what_to_check="w")
            for i in range(n)
        ]
    finally:
        conn.close()


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_a_batch_runs_reports_and_finishes(repo):
    tasks = _tasks(repo)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)

    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()          # test hook: await the running batch task
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        done = store.get_batch(conn, batch["id"])
        assert done["status"] == store.BATCH_FINISHED
        assert done["cost_usd"] == 0.05
        assert done["usage"]["output_tokens"] == 100
        for t in tasks:
            assert store.get_task(conn, t["id"])["status"] == store.SCREENED
    finally:
        conn.close()


def test_unreported_tasks_are_backfilled(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "reports_first_only")
    tasks = _tasks(repo)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)

    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        reports = store.screenings_for(conn, [tasks[1]["id"]])[tasks[1]["id"]]
        assert reports[0]["verdict"] == "could_not_check"
        assert "session ended before reporting" in reports[0]["summary"]
    finally:
        conn.close()


def test_timeout_kills_and_records_timed_out(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    tasks = _tasks(repo, n=1)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB, timeout=0.5)

    async def go():
        batch = s.start_batch([tasks[0]["id"]])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_batch(conn, batch["id"])["status"] == store.BATCH_TIMED_OUT
        assert store.unreported_task_ids(conn, batch["id"]) == []
    finally:
        conn.close()


def test_mcp_config_blocks_the_dashboard_origin_headless(repo):
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    cfg = s._mcp_config(batch_id=1)
    browser_args = cfg["mcpServers"]["browser"]["args"]
    joined = " ".join(browser_args)
    assert "--isolated" in browser_args
    assert "--blocked-origins" in browser_args
    assert "http://127.0.0.1:7317" in joined
    assert "http://localhost:7317" in joined
    assert "7318" not in joined.replace("7317", "")  # preview origin reachable


def test_mcp_config_attaches_to_cdp_when_window_is_up(repo):
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    s.cdp_endpoint = "http://127.0.0.1:9229"
    browser_args = s._mcp_config(batch_id=1)["mcpServers"]["browser"]["args"]
    assert "--cdp-endpoint" in browser_args
    assert "--isolated" not in browser_args
    assert "--blocked-origins" in browser_args


def test_prompt_names_every_task_and_the_report_contract(repo):
    tasks = _tasks(repo)
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        prompt = s._build_prompt(conn, [t["id"] for t in tasks])
    finally:
        conn.close()
    for t in tasks:
        assert f"task {t['id']}" in prompt
        assert t["what_to_check"] in prompt
    assert "report_screening" in prompt
    assert "could_not_check" in prompt


def test_availability_reports_missing_binaries(repo, monkeypatch):
    monkeypatch.setattr(screener_mod.shutil, "which", lambda _: None)
    s = screener_mod.Screener(repo / ".eyeball")
    out = s.availability()
    assert out["available"] is False
    assert "claude" in out["reason"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_screener.py -v`
Expected: FAIL — no module `eyeball.screener`.

- [ ] **Step 3: Implement `src/eyeball/screener.py`**

```python
"""The screener runner: one human-clicked batch, one claude session, one browser.

A sibling of supervisor.Supervisor and injectable into create_app the same
way. Unlike services, a screener session is eyeball's own ephemeral job:
serve shutting down kills it, nothing re-adopts it, and an interrupted
batch is settled by backfilling could_not_check.

The session's confinement is structural, not prompted: its MCP config names
exactly two servers (the browser and the batch-scoped report tool), the
tool allowlist covers only those, and --strict-mcp-config keeps anything
else from leaking in. The browser is blocked from the dashboard's own
origin in both modes — a page-driving screener could otherwise click Pass
in the UI, and the header guard is no defence against the dashboard's own
JS.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

from . import config, metering, screener_mcp, store
from .errors import Conflict, ValidationError

DEFAULT_TIMEOUT = 600.0
TOOL_ALLOWLIST = "mcp__browser,mcp__eyeball_report"

PROMPT_HEADER = """\
You are a screening agent for the eyeball tracker. A human selected the
tasks below for you to check in a browser before they look themselves.

For EACH task, in order:
1. Open the task's URL with your browser tools and check exactly what
   `what_to_check` says — interact with the page as needed.
2. Take a screenshot of anything you cite as evidence.
3. Call report_screening(task_id=..., verdict=..., summary=..., findings=...).

Verdicts: looks_right (it does what the task says), looks_wrong (it
observably does not — say what you saw), could_not_check (you could not
reach or judge it — say why). Report EVERY task, even ones you could not
check: could_not_check with the reason beats silence. Your ceiling is a
pre-screen; a human still decides. Never navigate to the eyeball dashboard
itself.
"""


class Screener:
    def __init__(
        self,
        eyeball_dir: Path,
        *,
        live_ports: tuple[int, int] | None = None,
        claude_cmd: list[str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.eyeball_dir = Path(eyeball_dir)
        self.live_ports = live_ports
        self.claude_cmd = claude_cmd or ["claude"]
        self.timeout = timeout
        self.cdp_endpoint: str | None = None
        self._task: asyncio.Task | None = None
        self._batch: dict | None = None
        self._meter: metering.Meter | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._last_finished: dict | None = None

    # -- surface the API reads ------------------------------------------

    def availability(self) -> dict:
        missing = [
            name for name, cmd in (
                ("claude", self.claude_cmd[0]), ("npx", "npx"),
            )
            if shutil.which(cmd) is None
        ]
        if missing:
            return {
                "available": False,
                "reason": f"{' and '.join(missing)} not found on PATH",
            }
        return {"available": True, "reason": None}

    def status(self) -> dict | None:
        if self._batch is not None and self._meter is not None:
            return {
                **self._batch,
                "done_ids": list(self._meter.reported),
                "tokens_so_far": self._meter.output_tokens_so_far,
            }
        return self._last_finished

    def fingerprint(self) -> str:
        return json.dumps(self.status(), sort_keys=True, default=str)

    def start_batch(self, task_ids: list[int]) -> dict:
        if self._task is not None and not self._task.done():
            raise Conflict("a screening batch is already running")
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            batch = store.create_batch(conn, task_ids)
        finally:
            conn.close()
        self._batch = batch
        self._meter = metering.Meter()
        self._task = asyncio.get_event_loop().create_task(self._run(batch))
        return batch

    async def wait(self) -> None:
        """Test hook: await the running batch, if any."""
        if self._task is not None:
            await self._task

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._kill()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    # -- assembly -------------------------------------------------------

    def _dashboard_origins(self) -> str:
        port = self.live_ports[0] if self.live_ports else 7317
        return f"http://127.0.0.1:{port};http://localhost:{port}"

    def _mcp_config(self, batch_id: int) -> dict:
        out_dir = screener_mcp.batch_dir(self.eyeball_dir, batch_id)
        browser_args = ["-y", "@playwright/mcp@latest",
                        "--output-dir", str(out_dir),
                        "--blocked-origins", self._dashboard_origins()]
        if self.cdp_endpoint:
            browser_args += ["--cdp-endpoint", self.cdp_endpoint]
        else:
            browser_args += ["--isolated", "--headless"]
        return {
            "mcpServers": {
                "browser": {"command": "npx", "args": browser_args},
                "eyeball_report": {
                    "command": sys.executable,
                    "args": ["-m", "eyeball", "mcp",
                             "--screener", str(batch_id)],
                    "cwd": str(self.eyeball_dir.parent),
                },
            }
        }

    def _resolved_url(self, conn, task: dict) -> str:
        previews = store.list_previews(conn, task["id"])
        if previews:
            port = self.live_ports[1] if self.live_ports else 7318
            version = previews[-1]["version"]
            return f"http://127.0.0.1:{port}/p/{task['id']}/{version}"
        base = config.load(self.eyeball_dir)["base_url"].rstrip("/")
        return base + task["path"]

    def _build_prompt(self, conn, task_ids: list[int]) -> str:
        blocks = [PROMPT_HEADER]
        for task_id in task_ids:
            task = store.get_task(conn, task_id)
            previews = store.list_previews(conn, task_id)
            block = (
                f"## task {task['id']}: {task['title']}\n"
                f"url: {self._resolved_url(conn, task)}\n"
                f"what_to_check: {task['what_to_check']}\n"
            )
            if previews:
                block += f"preview_version: {previews[-1]['version']}\n"
            if task["note"]:
                block += f"history:\n{task['note']}\n"
            blocks.append(block)
        return "\n".join(blocks)

    # -- the run --------------------------------------------------------

    def _kill(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    async def _run(self, batch: dict) -> None:
        batch_id = batch["id"]
        logs_dir = self.eyeball_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = logs_dir / f"screener-{batch_id}.log"
        screener_mcp.batch_dir(self.eyeball_dir, batch_id).mkdir(
            parents=True, exist_ok=True
        )

        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            prompt = self._build_prompt(conn, batch["task_ids"])
        finally:
            conn.close()

        cfg_fd, cfg_name = tempfile.mkstemp(suffix=".json", prefix="eyeball-mcp-")
        with os.fdopen(cfg_fd, "w") as handle:
            json.dump(self._mcp_config(batch_id), handle)

        status = store.BATCH_FAILED
        try:
            with open(log_path, "ab") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    *self.claude_cmd, "-p", prompt,
                    "--output-format", "stream-json", "--verbose",
                    "--strict-mcp-config", "--mcp-config", cfg_name,
                    "--allowedTools", TOOL_ALLOWLIST,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=log,
                    cwd=str(self.eyeball_dir.parent),
                    start_new_session=True,
                )
                loop = asyncio.get_event_loop()
                deadline = loop.time() + self.timeout
                try:
                    while True:
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise asyncio.TimeoutError
                        line = await asyncio.wait_for(
                            self._proc.stdout.readline(), timeout=remaining
                        )
                        if not line:
                            break
                        log.write(line)
                        self._meter.feed(line.decode("utf-8", "replace"))
                    await asyncio.wait_for(
                        self._proc.wait(),
                        timeout=max(deadline - loop.time(), 1.0),
                    )
                    status = (
                        store.BATCH_FINISHED
                        if self._proc.returncode == 0
                        else store.BATCH_FAILED
                    )
                except asyncio.TimeoutError:
                    self._kill()
                    await self._proc.wait()
                    status = store.BATCH_TIMED_OUT
        except Exception:
            # A spawn the kernel refused, an unwritable log dir. The batch
            # still gets settled below; the log carries what there is.
            self._kill()
            status = store.BATCH_FAILED
        finally:
            os.unlink(cfg_name)
            self._settle(batch_id, status, str(log_path))
            self._proc = None
            self._batch = None

    def _settle(self, batch_id: int, status: str, log_path: str) -> None:
        """Backfill unreported tasks, then close the batch out. Sync and
        idempotent-ish: called exactly once, from _run's finally."""
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            for task_id in store.unreported_task_ids(conn, batch_id):
                store.record_screening(
                    conn, batch_id=batch_id, task_id=task_id,
                    verdict="could_not_check",
                    summary="session ended before reporting this task",
                )
            self._last_finished = store.finish_batch(
                conn, batch_id, status,
                usage=self._meter.result() if self._meter else None,
                cost_usd=(self._meter.result().get("cost_usd")
                          if self._meter else None),
                log_path=log_path,
            )
        finally:
            conn.close()
```

Adjust to taste of the suite: `asyncio.get_event_loop()` in `start_batch` should be `asyncio.get_running_loop()` if all call sites are async (the API route is; the tests wrap in `go()`). Use `get_running_loop()` and make the tests' `go()` own the loop, as written.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_screener.py -v`
Expected: PASS. The two subprocess tests spawn only `sys.executable`.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/screener.py tests/fake_claude.py tests/test_screener.py
git commit -m "feat: screener runner — batch, session, timeout, settle"
```

### Task 6: API routes and the SSE screener event

**Files:**
- Modify: `src/eyeball/api.py` (create_app signature, routes, `_event_stream`), `src/eyeball/cli.py` (pass nothing new yet — create_app self-constructs)
- Test: `tests/test_api_screener.py`, modify `tests/test_events.py`

**Interfaces:**
- Consumes: `Screener` (Task 5), `store.screenings_for`, `store.get_screening` (Task 2).
- Produces:
  - `create_app(eyeball_dir, supervisor=None, live_ports=None, screener=None)` — a `None` screener self-constructs `Screener(eyeball_dir, live_ports=live_ports)`; injected fakes need `availability()`, `status()`, `fingerprint()`, `start_batch(ids)`
  - `GET /api/screener` → `{"available", "reason", "batch"}`
  - `POST /api/screenings` body `{"task_ids": [int]}` → 202 with the batch; guarded; 409/400 pass through from the store
  - `GET /api/screenings/{screening_id}/shot/{name}` → the PNG, guarded
  - `/api/tasks` items gain `"screenings": [...]`
  - `_event_stream` gains `screener_snapshot` (same contract as `services_snapshot`) emitting `event: screener`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_api_screener.py
import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store
from eyeball.errors import Conflict


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


DASHBOARD = {api.DASHBOARD_HEADER: "1"}


class FakeScreener:
    def __init__(self, eyeball_dir):
        self.eyeball_dir = eyeball_dir
        self.started_with = None

    def availability(self):
        return {"available": True, "reason": None}

    def status(self):
        return None

    def fingerprint(self):
        return "quiet"

    def start_batch(self, task_ids):
        self.started_with = task_ids
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            return store.create_batch(conn, task_ids)
        finally:
            conn.close()


@pytest.fixture
def fake(eyeball_dir):
    return FakeScreener(eyeball_dir)


@pytest.fixture
def client(eyeball_dir, fake):
    return TestClient(
        api.create_app(eyeball_dir, screener=fake), headers=DASHBOARD
    )


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.create_task(
            conn, title="Cart badge", path="/cart", what_to_check="w"
        )
    finally:
        conn.close()


def test_screener_status_route(client):
    body = client.get("/api/screener").json()
    assert body["available"] is True
    assert body["batch"] is None


def test_dispatch_is_202_and_reaches_the_screener(client, fake, task):
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 202
    assert fake.started_with == [task["id"]]
    assert r.json()["status"] == "running"


def test_dispatch_without_the_header_is_403(eyeball_dir, fake, task):
    bare = TestClient(api.create_app(eyeball_dir, screener=fake))
    r = bare.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 403


def test_second_batch_is_409(client, task):
    client.post("/api/screenings", json={"task_ids": [task["id"]]})
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 409


def test_non_pending_ids_are_400(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        store.set_verdict(conn, task["id"], "pass", actor="human")
    finally:
        conn.close()
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 400


def test_tasks_carry_their_screenings(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="overlap",
        )
    finally:
        conn.close()
    listed = client.get("/api/tasks").json()["tasks"]
    assert listed[0]["screenings"][0]["verdict"] == "looks_wrong"


def test_shot_route_serves_the_evidence_file(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        screening = store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s",
            findings=[{"text": "f", "screenshot": "shot.png"}],
        )
    finally:
        conn.close()
    shot_dir = (eyeball_dir / "screenings" / str(task["id"])
                / str(screening["id"]))
    shot_dir.mkdir(parents=True)
    (shot_dir / "shot.png").write_bytes(b"\x89PNG fake")
    r = client.get(f"/api/screenings/{screening['id']}/shot/shot.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_shot_names_cannot_traverse(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        screening = store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s",
        )
    finally:
        conn.close()
    r = client.get(
        f"/api/screenings/{screening['id']}/shot/..%2F..%2F..%2Fdb.sqlite"
    )
    assert r.status_code in (400, 404)
```

Add to `tests/test_events.py`, following its existing driving pattern for `_event_stream` (it already drives the generator directly with injected snapshots):

```python
async def test_screener_snapshot_rides_the_same_tick(db_path, ...):
    # mirror the existing services_snapshot test: a screener_snapshot
    # returning "a" then "b" yields one `event: screener` frame per change,
    # and a raising snapshot becomes "error:<message>" instead of ending
    # the stream. Copy the structure of the neighbouring services test.
```

Write that test concretely by copying the adjacent services-snapshot test in the file and renaming the injected callable to `screener_snapshot`.

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_api_screener.py -v`
Expected: FAIL — unexpected keyword `screener`.

- [ ] **Step 3: Implement in `src/eyeball/api.py`**

- Import `screener as screener_mod`, `FileResponse`.
- `create_app(eyeball_dir, supervisor=None, live_ports=None, screener=None)`; after the supervisor block:

```python
    if screener is None:
        screener = screener_mod.Screener(eyeball_dir, live_ports=live_ports)
    app.state.screener = screener
```

- Body model and routes (after the services routes):

```python
class ScreenBody(BaseModel):
    task_ids: list[int]
```

```python
    @app.get("/api/screener")
    def screener_info():
        """Whether the button can exist, and what the current batch is doing.

        Unguarded like /api/services: nothing here is a secret or a
        mutation, and the strip needs it before any click happens.
        """
        return {**screener.availability(), "batch": screener.status()}

    @app.post("/api/screenings", dependencies=[Depends(_from_the_dashboard)])
    def start_screenings(body: ScreenBody):
        """Dispatch one screening batch. 202: the session outlives the request.

        The browser names task ids and nothing else — URLs, prompts and
        file paths all come from the server's own store and config, the
        same rule that keeps start/stop bodyless.
        """
        batch = screener.start_batch(body.task_ids)
        return JSONResponse(status_code=202, content=jsonable(batch))

    @app.get(
        "/api/screenings/{screening_id}/shot/{name}",
        dependencies=[Depends(_from_the_dashboard)],
    )
    def screening_shot(screening_id: int, name: str):
        """One evidence image. Guarded: evidence renders repo content."""
        if Path(name).name != name or not name:
            raise ValidationError("screenshot names are plain filenames")
        conn = with_conn()
        try:
            screening = store.get_screening(conn, screening_id)
        finally:
            conn.close()
        path = (eyeball_dir / "screenings" / str(screening["task_id"])
                / str(screening_id) / name)
        if not path.is_file():
            raise NotFound(f"screening {screening_id} has no image {name!r}")
        return FileResponse(path, media_type="image/png")
```

`jsonable` is `fastapi.encoders.jsonable_encoder` — import it. In `list_tasks`, next to the previews grouping:

```python
            grouped_screenings = store.screenings_for(
                conn, [t["id"] for t in tasks]
            )
            for task in tasks:
                task["screenings"] = grouped_screenings.get(task["id"], [])
```

- `_event_stream` gains `screener_snapshot=None` handled identically to `services_snapshot` (own `last_screener` variable, `event: screener`, raises become `f"error:{exc}"`); the `/api/events` route passes:

```python
        async def screener_snapshot() -> str:
            try:
                return screener.fingerprint()
            except Exception as exc:
                return f"error:{exc}"
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_api_screener.py tests/test_events.py -v` then `uv run pytest`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py tests/test_api_screener.py tests/test_events.py
git commit -m "feat(api): screener dispatch, status, evidence, SSE event"
```

---

## Phase 4 — Dashboard

### Task 7: Types, API client, selection logic

**Files:**
- Modify: `web/src/types.ts`, `web/src/lib/api.ts`, `web/src/lib/queue.ts`
- Create: `web/src/lib/selection.ts`
- Test: `web/src/lib/selection.test.ts`, modify `web/src/lib/api.test.ts`, `web/src/lib/queue.test.ts`

**Interfaces:**
- Produces:
  - `types.ts`: `Status` gains `'screened'`; `Counts` gains `screened: number`; `Task` gains `screenings: Screening[]`; new `Finding { text: string; screenshot: string | null }`, `Screening { id: number; task_id: number; batch_id: number; verdict: 'looks_right' | 'looks_wrong' | 'could_not_check'; summary: string; findings: Finding[]; preview_version: number | null; url: string | null; commit_sha: string | null; created_at: string }`, `ScreenerBatch { id: number; status: 'running' | 'finished' | 'failed' | 'timed_out'; task_ids: number[]; done_ids?: number[]; tokens_so_far?: number; created_at: string; finished_at: string | null; usage: Record<string, unknown> | null; cost_usd: number | null }`, `ScreenerInfo { available: boolean; reason: string | null; batch: ScreenerBatch | null }`
  - `api.ts`: `fetchScreener(): Promise<ScreenerInfo>`; `startScreenings(taskIds: number[]): Promise<ScreenerBatch>` (POST, DASHBOARD_HEADERS); `fetchScreeningShot(screeningId: number, name: string): Promise<string>` — fetches with DASHBOARD_HEADERS and returns `URL.createObjectURL(blob)` (an `<img src>` cannot carry the guard header, so evidence images travel as blobs); `subscribe` handlers gain `screener?: () => void`
  - `queue.ts`: `partition` gains a `screened` bucket; module constant `ALL_ACTIVE` unchanged here (App owns it)
  - `selection.ts`: `toggle(sel: ReadonlySet<number>, id: number): Set<number>`, `withAll(sel: ReadonlySet<number>, ids: number[], on: boolean): Set<number>`, `prune(sel: ReadonlySet<number>, validIds: number[]): Set<number>`, `allSelected(sel: ReadonlySet<number>, ids: number[]): boolean`

- [ ] **Step 1: Write the failing tests**

```typescript
// web/src/lib/selection.test.ts
import { describe, expect, it } from 'vitest'
import { allSelected, prune, toggle, withAll } from './selection'

describe('selection', () => {
  it('toggle adds then removes without mutating the input', () => {
    const empty = new Set<number>()
    const one = toggle(empty, 3)
    expect([...one]).toEqual([3])
    expect(empty.size).toBe(0)
    expect([...toggle(one, 3)]).toEqual([])
  })

  it('withAll selects and clears the visible ids only', () => {
    const sel = withAll(new Set([99]), [1, 2], true)
    expect([...sel].sort()).toEqual([1, 2, 99])
    expect([...withAll(sel, [1, 2], false)]).toEqual([99])
  })

  it('prune drops ids that left the pending list', () => {
    // The SSE refresh that moves a task out of pending must also take it
    // out of the selection, or the count on the button lies.
    expect([...prune(new Set([1, 2]), [2])]).toEqual([2])
  })

  it('allSelected is false for an empty visible list', () => {
    expect(allSelected(new Set([1]), [])).toBe(false)
    expect(allSelected(new Set([1, 2]), [1, 2])).toBe(true)
    expect(allSelected(new Set([1]), [1, 2])).toBe(false)
  })
})
```

Add to `web/src/lib/queue.test.ts`:

```typescript
it('partition buckets screened separately', () => {
  const tasks = [
    { id: 1, status: 'pending' },
    { id: 2, status: 'screened' },
    { id: 3, status: 'passed' },
  ] as Task[]
  const zones = partition(tasks)
  expect(zones.screened.map(t => t.id)).toEqual([2])
  expect(zones.pending.map(t => t.id)).toEqual([1])
})
```

Add to `web/src/lib/api.test.ts` (match its existing fetch-mock pattern exactly):

```typescript
it('startScreenings posts ids with the dashboard header', async () => {
  // copy the file's existing mock-fetch arrangement; assert the URL is
  // /api/screenings, the method POST, the body {"task_ids":[1,2]}, and
  // headers['x-eyeball-dashboard'] === '1'
})
```

- [ ] **Step 2: Run to verify failure**

Run: `cd web && npm test`
Expected: FAIL — `./selection` unresolved, `zones.screened` undefined.

- [ ] **Step 3: Implement**

`web/src/lib/selection.ts`:

```typescript
/** Pure selection-set helpers for the queue's screening checkboxes.
 *
 * All return fresh Sets: React state must never be mutated in place, and
 * a Set is state here. `prune` exists because the queue refreshes under
 * the selection — a task verdicted elsewhere, or knocked back by an agent,
 * leaves pending, and a selection that kept its id would dispatch a batch
 * the server rejects with a 400 naming an id the human can no longer see. */

export function toggle(sel: ReadonlySet<number>, id: number): Set<number> {
  const next = new Set(sel)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  return next
}

export function withAll(
  sel: ReadonlySet<number>, ids: number[], on: boolean,
): Set<number> {
  const next = new Set(sel)
  for (const id of ids) {
    if (on) next.add(id)
    else next.delete(id)
  }
  return next
}

export function prune(
  sel: ReadonlySet<number>, validIds: number[],
): Set<number> {
  const valid = new Set(validIds)
  return new Set([...sel].filter(id => valid.has(id)))
}

export function allSelected(
  sel: ReadonlySet<number>, ids: number[],
): boolean {
  return ids.length > 0 && ids.every(id => sel.has(id))
}
```

`queue.ts` `partition`:

```typescript
export function partition(tasks: Task[]) {
  return {
    failed: tasks.filter(t => t.status === 'failed'),
    pending: tasks.filter(t => t.status === 'pending'),
    screened: tasks.filter(t => t.status === 'screened'),
    passed: tasks.filter(t => t.status === 'passed'),
  }
}
```

`api.ts` additions:

```typescript
export function fetchScreener() {
  return json<ScreenerInfo>(fetch('/api/screener'))
}

export function startScreenings(taskIds: number[]) {
  return json<ScreenerBatch>(
    fetch('/api/screenings', {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ task_ids: taskIds }),
    }),
  )
}

/** Evidence images live behind the dashboard header, which an <img src>
 * cannot send — so they travel as blobs. Callers own revoking the URL. */
export function fetchScreeningShot(screeningId: number, name: string) {
  return fetch(
    `/api/screenings/${screeningId}/shot/${encodeURIComponent(name)}`,
    { headers: DASHBOARD_HEADERS },
  ).then(async r => {
    if (!r.ok) throw new Error('could not load the screenshot')
    return URL.createObjectURL(await r.blob())
  })
}
```

and in `subscribe`, alongside the existing two:

```typescript
  if (handlers.screener) source.addEventListener('screener', handlers.screener)
```

with the handler type extended to `{ tasks?: () => void; services?: () => void; screener?: () => void }`. Types in `types.ts` exactly as the Interfaces block above.

- [ ] **Step 4: Run the tests**

Run: `cd web && npm test`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/types.ts web/src/lib/api.ts web/src/lib/api.test.ts web/src/lib/queue.ts web/src/lib/queue.test.ts web/src/lib/selection.ts web/src/lib/selection.test.ts
git commit -m "feat(web): screener types, client calls, selection logic"
```

### Task 8: QueueRail — checkboxes, select-all, dispatch button, screened zone

**Files:**
- Modify: `web/src/components/QueueRail.tsx`, `web/src/styles.css`
- Test: `web/src/components/QueueRail.test.tsx`

**Interfaces:**
- Consumes: `selection.ts` helpers, `partition` with `screened`, `ScreenerInfo` type.
- Produces: `QueueRail` props gain `screener: ScreenerInfo | null` and `onScreen: (ids: number[]) => Promise<void> | void`. Internal selection state is a `Set<number>` pruned against pending ids on every render. New zone `Screened by Claude` (open by default) between "Needs your eyes" and "Awaiting fix". Pending rows get a checkbox (stops propagation, so ticking never changes the selected task); the pending zone header gets a select-all checkbox (`aria-label="select all pending tasks"`) over the tasks currently listed in that zone; a button labelled `Eyeball with Claude (n)` shows when n ≥ 1, disabled while `screener.batch?.status === 'running'` or `!screener.available` (title = `reason`). Rows whose id is in a running batch's `task_ids` but not `done_ids` get a `task--screening` class and a `⏳` suffix. A line under the button: while running `screening… {done}/{total} · {tokens_so_far} tokens`; after, from the last batch's usage, `last run: {total_tokens} tokens · ${cost_usd} · {context_fill_pct}% context` with `~` prefixed to any per-task figure wherever shown (rough by design).

- [ ] **Step 1: Write the failing tests**

```tsx
// web/src/components/QueueRail.test.tsx — extend the existing file
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { QueueRail } from './QueueRail'
import type { ScreenerInfo, Task } from '../types'

function task(id: number, status = 'pending'): Task {
  return {
    id, title: `t${id}`, path: `/p${id}`, what_to_check: 'w',
    status, note: null, feature: null, priority: 'normal',
    branch: null, commit_sha: null, files: [], created_at: '',
    updated_at: '', resolved_at: null, previews: [],
    verdict_preview_id: null, screenings: [],
  } as Task
}

const IDLE: ScreenerInfo = { available: true, reason: null, batch: null }
const COUNTS = { pending: 2, passed: 0, failed: 0, archived: 0, screened: 0 }

function renderRail(over: Partial<Parameters<typeof QueueRail>[0]> = {}) {
  const onScreen = vi.fn()
  render(
    <QueueRail
      tasks={[task(1), task(2)]} counts={COUNTS}
      selectedId={null} onSelect={() => {}}
      screener={IDLE} onScreen={onScreen}
      {...over}
    />,
  )
  return onScreen
}

describe('screening selection', () => {
  it('shows the button only once something is ticked', () => {
    renderRail()
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
    fireEvent.click(screen.getByLabelText('select task 1'))
    expect(screen.getByText('Eyeball with Claude (1)')).toBeTruthy()
  })

  it('select-all ticks every pending task and dispatches them', () => {
    const onScreen = renderRail()
    fireEvent.click(screen.getByLabelText('select all pending tasks'))
    fireEvent.click(screen.getByText('Eyeball with Claude (2)'))
    expect(onScreen).toHaveBeenCalledWith([1, 2])
  })

  it('ticking a checkbox does not select the task row', () => {
    const onSelect = vi.fn()
    render(
      <QueueRail tasks={[task(1)]} counts={COUNTS} selectedId={null}
        onSelect={onSelect} screener={IDLE} onScreen={() => {}} />,
    )
    fireEvent.click(screen.getByLabelText('select task 1'))
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('a running batch disables the button and marks in-flight rows', () => {
    renderRail({
      screener: {
        available: true, reason: null,
        batch: {
          id: 1, status: 'running', task_ids: [1, 2], done_ids: [1],
          tokens_so_far: 1234, created_at: '', finished_at: null,
          usage: null, cost_usd: null,
        },
      },
    })
    fireEvent.click(screen.getByLabelText('select task 1'))
    const button = screen.getByText(/Eyeball with Claude/) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(screen.getByText(/screening… 1\/2/)).toBeTruthy()
  })

  it('an unavailable screener explains itself', () => {
    renderRail({
      screener: { available: false, reason: 'claude not found on PATH', batch: null },
    })
    fireEvent.click(screen.getByLabelText('select task 1'))
    const button = screen.getByText(/Eyeball with Claude/) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(button.title).toContain('claude not found')
  })

  it('screened tasks get their own zone', () => {
    render(
      <QueueRail
        tasks={[task(1), task(2, 'screened')]}
        counts={{ ...COUNTS, pending: 1, screened: 1 }}
        selectedId={null} onSelect={() => {}}
        screener={IDLE} onScreen={() => {}}
      />,
    )
    expect(screen.getByText('Screened by Claude')).toBeTruthy()
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `cd web && npm test -- QueueRail`
Expected: FAIL — unknown props / missing labels.

- [ ] **Step 3: Implement**

In `QueueRail.tsx`: add props `screener` and `onScreen`; hold `const [picked, setPicked] = useState<Set<number>>(new Set())`; compute `const pendingIds = zones.pending.map(t => t.id)` and render against `const selection = prune(picked, pendingIds)` (pruning at render keeps the set honest without an effect). Pending zone header gains, next to the count:

```tsx
<input
  type="checkbox"
  aria-label="select all pending tasks"
  checked={allSelected(selection, pendingIds)}
  onChange={e => setPicked(withAll(selection, pendingIds, e.target.checked))}
  onClick={e => e.stopPropagation()}
/>
```

Each pending row's `<li>` gains, before the task button:

```tsx
<input
  type="checkbox"
  aria-label={`select task ${t.id}`}
  checked={selection.has(t.id)}
  onChange={() => setPicked(toggle(selection, t.id))}
  onClick={e => e.stopPropagation()}
/>
```

(Pass a `running: Set<number>` of in-flight ids and the checkbox/spinner concerns into `Groups` via new optional props; only the pending zone sets them.) Below the pending zone, the controls:

```tsx
{selection.size > 0 && screener && (
  <div className="screener-controls">
    <button
      className="button"
      disabled={!screener.available || screener.batch?.status === 'running'}
      title={screener.reason ?? undefined}
      onClick={() => { void onScreen([...selection].sort((a, b) => a - b)); setPicked(new Set()) }}
    >
      Eyeball with Claude ({selection.size})
    </button>
  </div>
)}
{screener?.batch?.status === 'running' && (
  <p className="screener-live">
    screening… {screener.batch.done_ids?.length ?? 0}/{screener.batch.task_ids.length}
    {' · '}{screener.batch.tokens_so_far ?? 0} tokens
  </p>
)}
{screener?.batch && screener.batch.status !== 'running' && screener.batch.usage && (
  <p className="screener-last">
    last run: {String(screener.batch.usage.total_tokens)} tokens
    {screener.batch.cost_usd != null && <> · ${screener.batch.cost_usd.toFixed(2)}</>}
    {' · '}{String(screener.batch.usage.context_fill_pct)}% context
  </p>
)}
```

New zone between pending and failed, collapsed-state like the others but open by default:

```tsx
<Zone title="Screened by Claude" count={counts.screened} open={showScreened}
      onToggle={() => setShowScreened(v => !v)}>
  <Groups tasks={zones.screened} selectedId={selectedId} onSelect={onSelect} />
</Zone>
```

with `const [showScreened, setShowScreened] = useState(true)`. In-flight rows: where the row class string is built, append `' task--screening'` when the id is in the running set, and render `<span className="task-badge">⏳</span>`. Styles: `.screener-controls { padding: … }`, `.task--screening { opacity: .6 }`, `.screener-live, .screener-last { font-size: .8em; opacity: .7 }` — match the file's existing spacing variables.

- [ ] **Step 4: Run the tests**

Run: `cd web && npm test`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/QueueRail.tsx web/src/components/QueueRail.test.tsx web/src/styles.css
git commit -m "feat(web): multi-select screening dispatch in the queue rail"
```

### Task 9: The screening report and App wiring

**Files:**
- Create: `web/src/components/ScreeningReport.tsx`
- Modify: `web/src/App.tsx`, `web/src/styles.css`
- Test: `web/src/components/ScreeningReport.test.tsx`

**Interfaces:**
- Consumes: `Task.screenings`, `api.fetchScreeningShot`, `api.fetchScreener`, `api.startScreenings`, `subscribe({screener})`.
- Produces: `ScreeningReport({ task, onAdopt }: { task: Task; onAdopt: (text: string) => void })` — renders the LATEST screening (last element of `task.screenings`) or nothing; verdict chip text: `looks_right` → "Claude: looks right", `looks_wrong` → "Claude: looks wrong", `could_not_check` → "Claude: could not check"; the summary; each finding's text with an "adopt into fail note" button calling `onAdopt(finding.text)`; screenshots loaded via `fetchScreeningShot` into `<img>` blob URLs (revoked on unmount). App: `ALL_ACTIVE` becomes `'pending,failed,passed,screened'`; screener state fetched on mount and on the `screener` SSE event; `handleScreen(ids)` calls `api.startScreenings` then refreshes; `onAdopt` writes into the note textarea (`noteRef.current.value = text; noteRef.current.focus()`); `<ScreeningReport>` renders between the pane and `VerdictPanel` when the selected task has screenings.

- [ ] **Step 1: Write the failing tests**

```tsx
// web/src/components/ScreeningReport.test.tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ScreeningReport } from './ScreeningReport'
import type { Task } from '../types'

vi.mock('../lib/api', () => ({
  fetchScreeningShot: vi.fn(() => new Promise<string>(() => {})),
}))

function withScreenings(screenings: Task['screenings']): Task {
  return {
    id: 1, title: 't', path: '/p', what_to_check: 'w', status: 'pending',
    note: null, feature: null, priority: 'normal', branch: null,
    commit_sha: null, files: [], created_at: '', updated_at: '',
    resolved_at: null, previews: [], verdict_preview_id: null, screenings,
  } as Task
}

describe('ScreeningReport', () => {
  it('renders nothing without a screening', () => {
    const { container } = render(
      <ScreeningReport task={withScreenings([])} onAdopt={() => {}} />,
    )
    expect(container.firstChild).toBeNull()
  })

  it('shows the latest screening only', () => {
    render(
      <ScreeningReport
        task={withScreenings([
          { id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong',
            summary: 'old report', findings: [], preview_version: null,
            url: null, commit_sha: null, created_at: '' },
          { id: 2, task_id: 1, batch_id: 2, verdict: 'looks_right',
            summary: 'new report', findings: [], preview_version: null,
            url: null, commit_sha: null, created_at: '' },
        ])}
        onAdopt={() => {}}
      />,
    )
    expect(screen.getByText('Claude: looks right')).toBeTruthy()
    expect(screen.getByText('new report')).toBeTruthy()
    expect(screen.queryByText('old report')).toBeNull()
  })

  it('adopting a finding hands its text to the caller', () => {
    const onAdopt = vi.fn()
    render(
      <ScreeningReport
        task={withScreenings([
          { id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong',
            summary: 's',
            findings: [{ text: 'overlap at 375px', screenshot: null }],
            preview_version: null, url: null, commit_sha: null,
            created_at: '' },
        ])}
        onAdopt={onAdopt}
      />,
    )
    fireEvent.click(screen.getByText('adopt into fail note'))
    expect(onAdopt).toHaveBeenCalledWith('overlap at 375px')
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `cd web && npm test -- ScreeningReport`
Expected: FAIL — no such module.

- [ ] **Step 3: Implement**

`web/src/components/ScreeningReport.tsx`:

```tsx
import { useEffect, useState } from 'react'
import { fetchScreeningShot } from '../lib/api'
import type { Finding, Screening, Task } from '../types'

const LABELS: Record<Screening['verdict'], string> = {
  looks_right: 'Claude: looks right',
  looks_wrong: 'Claude: looks wrong',
  could_not_check: 'Claude: could not check',
}

/** The latest screener report for one task. Advisory by design: the badge
 * is a pre-check, never a verification, and the human's Fail flow adopts a
 * finding's text rather than the screener ever writing the note itself. */
export function ScreeningReport({ task, onAdopt }: {
  task: Task
  onAdopt: (text: string) => void
}) {
  const latest = task.screenings[task.screenings.length - 1]
  if (!latest) return null
  return (
    <section className={`screening screening--${latest.verdict}`}>
      <p className="screening-verdict">{LABELS[latest.verdict]}</p>
      <p className="screening-summary">{latest.summary}</p>
      {latest.findings.map((finding, i) => (
        <div className="screening-finding" key={i}>
          <p>{finding.text}</p>
          <button className="button" onClick={() => onAdopt(finding.text)}>
            adopt into fail note
          </button>
          {finding.screenshot && (
            <Shot screeningId={latest.id} name={finding.screenshot} />
          )}
        </div>
      ))}
    </section>
  )
}

/** Evidence images sit behind the dashboard header, which <img src> cannot
 * send — fetched as a blob, shown via an object URL, revoked on unmount. */
function Shot({ screeningId, name }: { screeningId: number; name: string }) {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let revoked: string | null = null
    let gone = false
    fetchScreeningShot(screeningId, name)
      .then(url => {
        if (gone) URL.revokeObjectURL(url)
        else { revoked = url; setSrc(url) }
      })
      .catch(() => {})
    return () => {
      gone = true
      if (revoked) URL.revokeObjectURL(revoked)
    }
  }, [screeningId, name])
  if (!src) return null
  return <img className="screening-shot" src={src} alt={name} />
}
```

`App.tsx` wiring:
- `const ALL_ACTIVE = 'pending,failed,passed,screened'`
- `const [screener, setScreener] = useState<ScreenerInfo | null>(null)` with `const refreshScreener = useCallback(() => api.fetchScreener().then(setScreener).catch(() => {}), [])`; call it in the mount effect and subscribe with `{ tasks: refresh, services: refreshServices, screener: () => { refresh(); refreshScreener() } }`.
- `const handleScreen = useCallback(async (ids: number[]) => { try { await api.startScreenings(ids); await refreshScreener() } catch (e) { setError(e instanceof Error ? e.message : 'could not start screening') } }, [refreshScreener])`
- `const adoptNote = useCallback((text: string) => { if (noteRef.current) { noteRef.current.value = text; noteRef.current.focus() } }, [])`
- Pass `screener={screener} onScreen={handleScreen}` to `<QueueRail>`; render `{selected && <ScreeningReport task={selected} onAdopt={adoptNote} />}` immediately before `<VerdictPanel …>` in the main column.
- Styles: `.screening { border-left: 3px solid; padding: … }` with `--looks_wrong` amber, `--looks_right` green, `--could_not_check` grey, `.screening-shot { max-width: 100% }` — reuse the palette variables `styles.css` already defines for statuses.

- [ ] **Step 4: Run tests and build**

Run: `cd web && npm test && npm run build`
Expected: all green; build succeeds (type errors here are the canary for missed `Status`/`Counts` widening).

- [ ] **Step 5: Commit**

```bash
git add web/src/components/ScreeningReport.tsx web/src/components/ScreeningReport.test.tsx web/src/App.tsx web/src/styles.css
git commit -m "feat(web): screening reports with evidence and note adoption"
```

---

## Phase 5 — The owned browser window

### Task 10: `browserwin.py`

**Files:**
- Create: `src/eyeball/browserwin.py`
- Test: `tests/test_browserwin.py`

**Interfaces:**
- Produces:
  - `browserwin.find_browser() -> str | None` — first of `google-chrome`, `google-chrome-stable`, `chromium`, `chromium-browser` on PATH
  - `browserwin.have_display() -> bool` — True on darwin; else `DISPLAY` or `WAYLAND_DISPLAY` set
  - `browserwin.free_port() -> int`
  - `browserwin.BrowserWindow(profile_dir: Path)` with `launch(url: str, *, command: list[str] | None = None) -> str | None` (returns a reason string when it cannot launch, None on success — command injectable for tests), `cdp_endpoint: str | None`, `async wait() -> None` (returns when the browser process exits), `close()` (terminate, then kill after 3s)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_browserwin.py
import asyncio
import sys

import pytest

from eyeball import browserwin

# A stand-in "browser": lives until killed, exits on SIGTERM.
FAKE = [sys.executable, "-c",
        "import signal, time; signal.signal(signal.SIGTERM, "
        "lambda *a: exit(0)); time.sleep(600)"]

SHORT = [sys.executable, "-c", "pass"]  # exits immediately


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_launch_records_a_cdp_endpoint(tmp_path):
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317", command=FAKE)
    try:
        assert reason is None
        assert win.cdp_endpoint.startswith("http://127.0.0.1:")
    finally:
        win.close()


def test_wait_returns_when_the_browser_exits(tmp_path):
    win = browserwin.BrowserWindow(tmp_path / "profile")
    win.launch("http://127.0.0.1:7317", command=SHORT)

    async def go():
        await asyncio.wait_for(win.wait(), timeout=5)

    _run(go())  # not hanging IS the assertion


def test_close_terminates_the_process(tmp_path):
    win = browserwin.BrowserWindow(tmp_path / "profile")
    win.launch("http://127.0.0.1:7317", command=FAKE)
    win.close()

    async def go():
        await asyncio.wait_for(win.wait(), timeout=5)

    _run(go())


def test_launch_without_a_browser_reports_why(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "find_browser", lambda: None)
    monkeypatch.setattr(browserwin, "have_display", lambda: True)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317")
    assert reason is not None and "browser" in reason.lower()


def test_launch_without_a_display_reports_why(tmp_path, monkeypatch):
    monkeypatch.setattr(browserwin, "have_display", lambda: False)
    win = browserwin.BrowserWindow(tmp_path / "profile")
    reason = win.launch("http://127.0.0.1:7317")
    assert reason is not None and "display" in reason.lower()
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_browserwin.py -v`
Expected: FAIL — no module.

- [ ] **Step 3: Implement `src/eyeball/browserwin.py`**

```python
"""The owned browser window: an app-mode Chromium whose lifetime is serve's.

The profile is dedicated (never the user's daily browser) for two reasons
stated in the spec: no user cookies exist in the screener's reach, and
process exit is a truthful close signal — a shared profile would hand the
window to an existing Chrome and lie about lifetime.

The CDP endpoint is a local escalation surface on the same footing as the
README's curl paragraph: loopback-only, random unpublished port, granting
nothing a local shell does not already have.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
from pathlib import Path

BROWSERS = ("google-chrome", "google-chrome-stable",
            "chromium", "chromium-browser")


def find_browser() -> str | None:
    for name in BROWSERS:
        found = shutil.which(name)
        if found:
            return found
    return None


def have_display() -> bool:
    if sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class BrowserWindow:
    def __init__(self, profile_dir: Path):
        self.profile_dir = Path(profile_dir)
        self.cdp_endpoint: str | None = None
        self._proc: subprocess.Popen | None = None

    def launch(self, url: str, *, command: list[str] | None = None) -> str | None:
        """Open the window. Returns None on success, or the reason it cannot.

        The reason is a sentence for the serve banner, not an exception:
        no window is the ordinary state of an SSH session, and serve must
        fall back to print-the-URL with a note, never fail.
        """
        if not have_display():
            return "no display found, so the window stays closed"
        browser = command[0] if command else find_browser()
        if browser is None:
            return "no Chromium-family browser found on PATH"
        port = free_port()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        argv = list(command) if command else [
            browser,
            f"--app={url}",
            f"--user-data-dir={self.profile_dir}",
            f"--remote-debugging-port={port}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        try:
            self._proc = subprocess.Popen(
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            return f"could not launch the browser: {exc}"
        self.cdp_endpoint = f"http://127.0.0.1:{port}"
        return None

    async def wait(self) -> None:
        """Return when the browser process exits. Runs the blocking wait in
        a thread so the event loop keeps serving while it watches."""
        import asyncio
        if self._proc is None:
            return
        await asyncio.get_running_loop().run_in_executor(None, self._proc.wait)

    def close(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            return
        self._proc.terminate()
        # Grace, then force — in a helper thread so shutdown never blocks
        # on a hung browser.
        def _force(proc=self._proc):
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        threading.Thread(target=_force, daemon=True).start()
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_browserwin.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/browserwin.py tests/test_browserwin.py
git commit -m "feat: app-mode browser window with owned lifetime"
```

### Task 11: Serve wiring — lifetime coupling, `--no-window`, CDP to the screener

**Files:**
- Modify: `src/eyeball/cli.py` (serve parser + `cmd_serve`)
- Test: modify `tests/test_cli.py`

**Interfaces:**
- Consumes: `browserwin.BrowserWindow` (Task 10), `Screener` (Task 5), `api.create_app(..., screener=)` (Task 6).
- Produces: `serve --no-window` flag. `cmd_serve` constructs the screener explicitly, passes it to `create_app`, launches the window after the servers start, sets `screener.cdp_endpoint` on success, prints the fallback reason on failure, treats browser exit exactly like Ctrl+C (services stay up, the still-running notice prints), and closes the window + `await screener.aclose()` on any exit.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_cli.py` (follow its existing parser-testing style):

```python
def test_serve_accepts_no_window():
    parser = cli._build_parser()
    args = parser.parse_args(["serve", "--no-window"])
    assert args.no_window is True


def test_serve_defaults_window_on():
    parser = cli._build_parser()
    args = parser.parse_args(["serve"])
    assert args.no_window is False


def test_mcp_accepts_screener_batch():
    parser = cli._build_parser()
    args = parser.parse_args(["mcp", "--screener", "4"])
    assert args.screener == 4
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL on `--no-window` (the `--screener` one passed in Task 3).

- [ ] **Step 3: Implement in `src/eyeball/cli.py`**

Parser:

```python
    serve.add_argument(
        "--no-window", action="store_true",
        help="do not open the owned browser window",
    )
```

In `cmd_serve`, import `browserwin` and `screener as screener_mod` inside the function (matching the lazy-import style there). Before `create_app`:

```python
    screener = screener_mod.Screener(eyeball_dir, live_ports=(port, preview_port))
    dashboard_app = api.create_app(
        eyeball_dir, live_ports=(port, preview_port), screener=screener
    )
```

After the two `print`s of the URLs, prepare the window (launch happens inside `run_both`, once the servers are being started, so the app-mode page has something to load a beat later — Chromium's own startup is slower than uvicorn's bind):

```python
    window = None
    if not args.no_window:
        window = browserwin.BrowserWindow(eyeball_dir / "browser-profile")
```

In `run_both`, after the two server tasks are created:

```python
        window_task = None
        if window is not None:
            reason = window.launch(f"http://{args.host}:{port}")
            if reason is None:
                screener.cdp_endpoint = window.cdp_endpoint
                window_task = asyncio.create_task(window.wait())
                tasks.add(window_task)
            else:
                print(f"({reason} — open the dashboard URL yourself)")
```

Extend the completion handling: `asyncio.wait` already returns on FIRST_COMPLETED; when the completed task is `window_task`, print `"browser window closed — shutting down"` and set `should_exit` on both servers (the existing loop over `pending` already does the setting — adjust it to skip `window_task` when asking survivors to exit, and to not read `task.result()` from `window_task` since it returns None). On the way out (in `cmd_serve`'s `finally`), before the adopt/notice block:

```python
        if window is not None:
            window.close()
```

and settle the screener inside `run_both` after the wait completes (still inside the loop, where there is a loop to run on):

```python
        await screener.aclose()
```

- [ ] **Step 4: Run the suite, then smoke it by hand**

Run: `uv run pytest`
Expected: PASS.

Manual smoke (not CI): in a repo with `.eyeball/`, `uv run eyeball serve` on a machine with a display opens the app window; closing it prints the shutdown line and exits; `--no-window` behaves exactly as before.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat(serve): owned browser window couples lifetime, feeds CDP to the screener"
```

---

## Phase 6 — Docs

### Task 12: README and SKILL.md

**Files:**
- Modify: `README.md`, `src/eyeball/install/SKILL.md`

**Interfaces:** none — prose only, but the claims must match what shipped.

- [ ] **Step 1: README**

Add a `## The screener` section after `## Services`, covering, in the README's register: what the checkboxes and the "Eyeball with Claude (n)" button do; that `screened` is a pre-check and only the human sets `passed`; the two-server MCP confinement and the blocked dashboard origin; the metering line (exact totals and cost from the stream, context-fill %, per-task % labelled rough); the owned window (default on, `--no-window`, browser close = Ctrl+C, services still survive); and extend "The one guarantee" with the two honesty notes from the spec (the screener ceiling enforced in store *and* at the browser; the CDP endpoint as a named local escalation surface on the same footing as `curl`). Also update the Commands table: `eyeball serve` mentions the window; add `eyeball mcp --screener <batch>` as "the screener's report server — started by eyeball, not by you."

- [ ] **Step 2: SKILL.md**

Two surgical edits, no restructure:
- In "The one rule about verification", after the sentence about no MCP tool marking a task passed, add:

> A task marked `screened` was pre-checked by a screening agent the human
> dispatched from the dashboard. It is still not verified: treat `screened`
> exactly like `pending` — outstanding until a human passes or fails it.
> Editing or republishing a screened task returns it to `pending`, which is
> correct: your change invalidated the screening.

- In the "Never reach the dashboard's HTTP endpoints" list, add `/api/screenings` alongside the others: dispatching a screening batch is the human's click, and its cost is the human's spend.

- [ ] **Step 3: Verify claims against the code**

Run: `uv run pytest && cd web && npm test && npm run build`
Re-read both edited docs against `store.py`, `screener.py`, `cli.py` — every named flag, route and behaviour must exist.

- [ ] **Step 4: Commit**

```bash
git add README.md src/eyeball/install/SKILL.md
git commit -m "docs: the screener, the screened state, the owned window"
```

---

## Self-review notes (already applied)

- Spec coverage: `screened` semantics (T1), pin/stale rule (T2 `record_screening.applied`), evidence table + files (T2/T3), batch confinement (T2/T3), runner + timeout backfill + one-at-a-time (T2/T5), metering incl. context-fill and rough per-task % (T4, surfaced T8), API guard/409/400 + shot route (T6), SSE (T6), checkboxes/select-all/button (T8), screened zone + report + adopt-into-note (T8/T9), owned window + coupling + fallback + CDP + `--no-window` (T10/T11), blocked dashboard origin both modes (T5), docs + guarantee honesty notes (T12).
- Deliberately absent, per spec: auto-dispatch, model/browser config keys, digest carrying screener findings (digest counts screened but prints no screener text), multi-session batches, login flows.
- Type consistency: `SCREENER_VERDICTS` strings, `BATCH_*` constants, `report_screening` signature, `ScreenerInfo`/`ScreenerBatch` shapes, and `mcp__eyeball_report__report_screening` are each defined once and used verbatim elsewhere.
