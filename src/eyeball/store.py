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
