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
