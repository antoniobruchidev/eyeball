from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .errors import NotFound, PermissionDenied, TransitionError, ValidationError

# Re-exported so other modules can annotate a connection parameter without
# importing sqlite3 themselves — store.py is the only module permitted to.
Connection = sqlite3.Connection

PENDING = "pending"
SCREENED = "screened"
PASSED = "passed"
FAILED = "failed"
ARCHIVED = "archived"
STATUSES = (PENDING, SCREENED, PASSED, FAILED, ARCHIVED)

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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
    except Exception:
        # PRAGMA setup can fail on a corrupt or non-database file. Close the
        # connection we just opened rather than leaking its file handle —
        # otherwise it lingers until GC finalizes it, which raises a
        # ResourceWarning ("unclosed database") at an arbitrary later point.
        conn.close()
        raise
    return conn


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


@contextmanager
def _writing(conn: sqlite3.Connection):
    """Run a read-then-write sequence inside one write transaction.

    Every status change here reads the current row, computes a new value
    from it, and writes it back. The MCP server is a *separate OS process*
    on the same SQLite file, so without a transaction another writer can
    land between our read and our write and have its change silently
    overwritten — for `note` that means losing the human's failure report,
    which is the product of this tool.

    `BEGIN IMMEDIATE` takes the write lock before the read, so the row we
    read cannot change under us. Bodies must stay short: the dashboard's
    SSE loop polls every couple of seconds, and a long-held write lock
    would surface as SQLITE_BUSY over there. Anything that can be validated
    without reading the row is validated *before* the transaction opens.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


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
                # No ON DELETE action on purpose. This column *is* the
                # provenance record — which document the human actually
                # looked at — so a future `eyeball prune` hitting a
                # constraint violation is the right outcome; the correct
                # prune skips pinned previews. ON DELETE SET NULL would
                # instead erase the evidence silently, which is the failure
                # versioning exists to prevent. Do not relax this: SQLite
                # cannot alter a foreign key in place, so changing it later
                # costs a full table rebuild.
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN verdict_preview_id INTEGER "
                    "REFERENCES previews(id)"
                )
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _row_to_task(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["files"] = json.loads(task["files"] or "[]")
    return task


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


def get_task(conn: sqlite3.Connection, task_id: int) -> dict:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise NotFound(f"no eyeball task with id {task_id}")
    return _row_to_task(row)


_PRIORITY_RANK = "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END"
_STATUS_RANK = (
    f"CASE status WHEN '{FAILED}' THEN 0 WHEN '{PENDING}' THEN 1 "
    f"WHEN '{SCREENED}' THEN 2 WHEN '{PASSED}' THEN 3 ELSE 4 END"
)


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
        statuses = [FAILED, PENDING, SCREENED]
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


HUMAN = "human"


def set_verdict(
    conn: sqlite3.Connection,
    task_id: int,
    verdict: str,
    note: str | None = None,
    *,
    actor: str,
    preview_version: int | None = None,
) -> dict:
    """Record a human's verdict. Agents are structurally barred from this path.

    `preview_version` is the preview version the human was actually looking
    at — the dashboard sends whatever its version bar has selected. It is
    what `verdict_preview_id` records, and that record is the whole point of
    versioning: a Verified task must mean someone looked at *that* document.
    Defaulting to the latest version would silently pin v3 when the human
    reviewed v1, and would also lose a race against an agent republishing
    inside the SSE poll window between the last render and the click.

    An unknown version is refused rather than falling back to the latest: a
    stale client should fail loudly, not record a quiet lie.
    """
    if actor != HUMAN:
        raise PermissionDenied(
            "only a human can record an eyeball verdict; "
            "agents may call reopen_task or archive_task"
        )
    if verdict not in ("pass", "fail"):
        raise ValidationError(f"verdict must be 'pass' or 'fail', got {verdict!r}")

    if verdict == "fail":
        if not isinstance(note, str) or not note.strip():
            raise ValidationError(
                "failing a task requires a note explaining what is wrong"
            )
        new_status, new_note = FAILED, note.strip()
    else:
        new_status, new_note = PASSED, None

    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(
                f"task {task_id} is archived and cannot be re-verdicted"
            )
        if preview_version is None:
            row = conn.execute(
                "SELECT id FROM previews WHERE task_id = ? "
                "ORDER BY version DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            verdict_preview_id = row["id"] if row else None
        else:
            row = conn.execute(
                "SELECT id FROM previews WHERE task_id = ? AND version = ?",
                (task_id, preview_version),
            ).fetchone()
            if row is None:
                raise NotFound(
                    f"task {task_id} has no preview at version "
                    f"{preview_version}; the dashboard may be showing a "
                    f"stale version list — reload it and look again"
                )
            verdict_preview_id = row["id"]
        now = _now()
        conn.execute(
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ?, "
            "verdict_preview_id = ? WHERE id = ?",
            (new_status, new_note, now, now, verdict_preview_id, task_id),
        )
        result = get_task(conn, task_id)
    return result


_EDITABLE = ("title", "path", "what_to_check", "feature", "priority", "files")


def _append_note(current_note: str | None, entry: str) -> str:
    if current_note:
        return f"{current_note}\n{entry}"
    return entry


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


def archive_task(conn: sqlite3.Connection, task_id: int, reason: str) -> dict:
    reason = _require_text(reason, "reason")
    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(
                f"task {task_id} is archived and cannot be archived again"
            )

        note = _append_note(current["note"], f"archived: {reason}")
        now = _now()
        conn.execute(
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = ? "
            "WHERE id = ?",
            (ARCHIVED, note, now, now, task_id),
        )
        result = get_task(conn, task_id)
    return result


def update_task(conn: sqlite3.Connection, task_id: int, **fields) -> dict:
    unknown = [k for k in fields if k not in _EDITABLE]
    if unknown:
        raise ValidationError(
            f"cannot update {unknown!r}; editable fields are {list(_EDITABLE)}. "
            "Status and notes change only through verdicts, reopen, or archive."
        )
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

    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(f"task {task_id} is archived and cannot be edited")
        if not fields:
            return current

        if current["status"] == SCREENED:
            sets.append("status = ?")
            params.append(PENDING)

        conn.execute(
            f"UPDATE tasks SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
            [*params, _now(), task_id],
        )
        result = get_task(conn, task_id)
    return result


def counts(conn: sqlite3.Connection) -> dict:
    out = {s: 0 for s in STATUSES}
    for row in conn.execute("SELECT status, count(*) AS n FROM tasks GROUP BY status"):
        out[row["status"]] = row["n"]
    return out


def change_token(conn: sqlite3.Connection) -> str:
    """Cheap fingerprint of table state, for cross-process change detection."""
    row = conn.execute(
        "SELECT count(*) AS n, coalesce(max(updated_at), '') AS m FROM tasks"
    ).fetchone()
    return f"{row['n']}:{row['m']}"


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
    """Append a preview version. Caller must already hold a transaction.

    Also bumps the parent task's updated_at. change_token() — what the SSE
    loop polls to decide whether to push a dashboard refresh — reads only
    the tasks table, so a preview insert that left it untouched would be
    invisible to a human already looking at the task (e.g. republishing
    onto an already-pending task, whose reopen_task branch runs no UPDATE
    tasks of its own).
    """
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
    conn.execute(
        "UPDATE tasks SET updated_at = ?, "
        "status = CASE WHEN status = ? THEN ? ELSE status END "
        "WHERE id = ?",
        (_now(), SCREENED, PENDING, task_id),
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
        # The dashboard shows this message to a human staring at a blank
        # pane, so it has to distinguish the three ways to get here rather
        # than making them go and read the database.
        get_task(conn, task_id)  # raises NotFound naming the task
        versions = [p["version"] for p in list_previews(conn, task_id)]
        if not versions:
            raise NotFound(f"task {task_id} has no previews")
        raise NotFound(
            f"task {task_id} has no preview at version {version}; "
            f"it has {versions}"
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
