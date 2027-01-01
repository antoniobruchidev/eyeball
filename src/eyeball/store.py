from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
from collections.abc import Callable, Collection
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TypeVar
from urllib.parse import quote

from .errors import Conflict, NotFound, PermissionDenied, TransitionError, ValidationError

# Re-exported so other modules can annotate a connection parameter without
# importing sqlite3 themselves — store.py is the only module permitted to.
Connection = sqlite3.Connection
DatabaseError = sqlite3.Error  # what a caller of `peek` may have to catch

T = TypeVar("T")

PENDING = "pending"
SCREENED = "screened"
PASSED = "passed"
FAILED = "failed"
ARCHIVED = "archived"
STATUSES = (PENDING, SCREENED, PASSED, FAILED, ARCHIVED)

PRIORITIES = ("high", "normal", "low")

CHECK = "check"
PROBE_KIND = "probe"
KINDS = (CHECK, PROBE_KIND)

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

_SCHEMA_VERSION = 14

# Remote devices (v9). secret_hash is sha256 hex of the device secret; the
# secret itself is never stored. The migration also adds
# push_tokens.device_id, tying a push token to the device that registered it
# so forgetting a device drops its pushes.
_DEVICES_TABLE = """
CREATE TABLE IF NOT EXISTS devices (
  id          TEXT PRIMARY KEY,
  name        TEXT NOT NULL,
  kind        TEXT NOT NULL,
  state       TEXT NOT NULL,
  secret_hash TEXT NOT NULL UNIQUE,
  user_agent  TEXT NOT NULL DEFAULT '',
  first_ip    TEXT NOT NULL DEFAULT '',
  last_ip     TEXT NOT NULL DEFAULT '',
  created_at  TEXT NOT NULL,
  last_seen   TEXT NOT NULL
)
"""

# Programs the owner hid from the Commands window (v13). `program` is
# stored verbatim — it is the string the owner sees and ticked. `skipped`
# counts commands that were not recorded because of the mute.
_MUTED_TABLE = """
CREATE TABLE IF NOT EXISTS muted_programs (
  program TEXT PRIMARY KEY,
  since   TEXT NOT NULL,
  skipped INTEGER NOT NULL DEFAULT 0
)
"""

# The room (v11): one chat between the owner and the allowed devices. A
# deleted message keeps its row (a tombstone, so the others' views and the
# unread count stay consistent) but loses its text and its file.
_ROOM_TABLES = """
CREATE TABLE IF NOT EXISTS room_messages (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at  TEXT NOT NULL,
  sender      TEXT NOT NULL,
  sender_name TEXT,
  sender_kind TEXT,
  body        TEXT,
  audio       TEXT,
  duration_ms INTEGER,
  secret      INTEGER NOT NULL DEFAULT 0,
  deleted_at  TEXT
);
CREATE TABLE IF NOT EXISTS room_reads (
  reader       TEXT PRIMARY KEY,
  last_read_id INTEGER NOT NULL
);
-- cleared_through: the highest id the owner has ever cleared. AUTOINCREMENT
-- never reuses ids, so a client drops cached messages with id <= this.
CREATE TABLE IF NOT EXISTS room_meta (
  key   TEXT PRIMARY KEY,
  value INTEGER NOT NULL
)
"""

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

# `seq` never repeats (AUTOINCREMENT): the sends watcher and the `sends`
# stream frame follow it, and a plain rowid comes back after the newest row
# is deleted, which would hide the next send.
_INBOX_TABLES = """
CREATE TABLE IF NOT EXISTS inbox (
  seq          INTEGER PRIMARY KEY AUTOINCREMENT,
  id           TEXT UNIQUE NOT NULL,
  kind         TEXT NOT NULL CHECK(kind IN ('reply','permission','file')),
  session_id   TEXT,
  created_at   TEXT NOT NULL,
  markdown     TEXT,
  segments     TEXT,
  message      TEXT,
  dismissed_at TEXT,
  path         TEXT,
  checkout     TEXT,
  reason       TEXT,
  is_dir       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS push_tokens (
  token      TEXT PRIMARY KEY,
  created_at TEXT NOT NULL
);
"""

INBOX_REPLIES_KEPT = 20
INBOX_FILES_KEPT = 20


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


def peek(db_path: Path, read: Callable[[sqlite3.Connection], T], live: bool = False) -> T:
    """`read(conn)` over another repo's database, leaving its folder exactly
    as it is. `live` says that a server of that repo is running.

    Raises OSError or DatabaseError when the database cannot be read.
    """
    path = os.path.abspath(db_path)
    wal = _stamp(f"{path}-wal")
    if wal is None or wal[0] == 0:
        # All there is to read is in the one file. Without `immutable` SQLite
        # would create the WAL files, and a read-only connection cannot remove
        # them again. A server that opens the database this very moment costs
        # us at worst one failed read.
        return _read_uri(path, "?mode=ro&immutable=1", read)
    if live:
        return _read_uri(path, "?mode=ro", read)
    # Left by a crash: it may hold what the database does not, and opening it
    # in place would write the `-shm` file anew.
    stamp = (_stamp(path), wal)
    known = _peeked.get((path, read))
    if known is None or known[0] != stamp:
        known = _peeked[path, read] = (stamp, _read_copy(path, stamp, read))
    return known[1]


# What `peek` found in databases a crash left behind, by path and reader, with
# the state of the files it was read from.
_peeked: dict[tuple[str, Callable], tuple[tuple, object]] = {}


def _stamp(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return st.st_size, st.st_mtime_ns


def _read_uri(path: str, options: str, read: Callable[[sqlite3.Connection], T]) -> T:
    conn = sqlite3.connect(f"file:{quote(os.fsencode(path))}{options}", uri=True, timeout=1.0)
    try:
        conn.row_factory = sqlite3.Row
        return read(conn)
    finally:
        conn.close()


def _read_copy(path: str, stamp: tuple, read: Callable[[sqlite3.Connection], T]) -> T:
    with tempfile.TemporaryDirectory(prefix="eyeball-") as private:  # 0700
        copy = os.path.join(private, "db.sqlite")
        for suffix in ("", "-wal"):
            fd = os.open(copy + suffix, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as target, open(path + suffix, "rb") as source:
                shutil.copyfileobj(source, target)
        if (_stamp(path), _stamp(f"{path}-wal")) != stamp:
            raise sqlite3.OperationalError("the database changed while it was copied")
        return _read_uri(copy, "?mode=rw", read)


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
        if version < 3:
            for statement in _SCREENING_TABLES.split(";"):
                if statement.strip():
                    conn.execute(statement)
        if version < 5:
            # 4 was stamped by a retracted schema (screener_instructions),
            # so databases at 4 arrive here too; the column check makes
            # this idempotent for both.
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "verdict_by" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN verdict_by TEXT")
        if version < 6:
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "role" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN role TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_role ON tasks(role)")
            if "paid" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN paid INTEGER NOT NULL DEFAULT 0"
                )
        if version < 7:
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "kind" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN kind TEXT NOT NULL DEFAULT 'check'"
                )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_kind ON tasks(kind)")
        if version < 8:
            for statement in _INBOX_TABLES.split(";"):
                if statement.strip():
                    conn.execute(statement)
        if version < 9:
            conn.execute(_DEVICES_TABLE)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_devices_kind ON devices(kind, state)")
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(push_tokens)")}
            if "device_id" not in columns:
                conn.execute("ALTER TABLE push_tokens ADD COLUMN device_id TEXT")
        if version < 10:
            # Sharing (v10): NULL is unshared, which is what every existing
            # row becomes — a tester sees nothing until the owner says so.
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "shared_at" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN shared_at TEXT")
        if version < 11:
            for statement in _ROOM_TABLES.split(";"):
                if statement.strip():
                    conn.execute(statement)
        if version < 12:
            # Tier replaces the paid flag; the paid column stays but is no
            # longer written. Duties are a JSON array, NULL meaning anyone.
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "tier" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN tier TEXT")
            if "duties" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN duties TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_tier ON tasks(tier)")
            if "paid" in columns:
                conn.execute(
                    "UPDATE tasks SET tier = 'paid' WHERE paid = 1 AND tier IS NULL"
                )
        if version < 13:
            conn.execute(_MUTED_TABLE)
        if version < 14:
            # File sends (v14): inbox gains the 'file' kind, a nullable
            # session_id and a never-reused `seq`, which SQLite cannot alter
            # in place, so the table is rebuilt. A database from before v8
            # already got the new shape from _INBOX_TABLES above and is left
            # alone. The DDL is spelled out so it cannot drift with that one.
            inbox_columns = {r["name"] for r in conn.execute("PRAGMA table_info(inbox)")}
            if "seq" not in inbox_columns:
                conn.execute(
                    """
                    CREATE TABLE inbox_new (
                      seq          INTEGER PRIMARY KEY AUTOINCREMENT,
                      id           TEXT UNIQUE NOT NULL,
                      kind         TEXT NOT NULL CHECK(kind IN ('reply','permission','file')),
                      session_id   TEXT,
                      created_at   TEXT NOT NULL,
                      markdown     TEXT,
                      segments     TEXT,
                      message      TEXT,
                      dismissed_at TEXT,
                      path         TEXT,
                      checkout     TEXT,
                      reason       TEXT,
                      is_dir       INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO inbox_new (id, kind, session_id, created_at, markdown,"
                    " segments, message, dismissed_at) "
                    "SELECT id, kind, session_id, created_at, markdown, segments,"
                    " message, dismissed_at FROM inbox ORDER BY rowid"
                )
                conn.execute("DROP TABLE inbox")
                conn.execute("ALTER TABLE inbox_new RENAME TO inbox")
            # Tasks filed before this change did not record whether their
            # commit was anchored, so they stay 0.
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
            if "commit_anchored" not in columns:
                conn.execute(
                    "ALTER TABLE tasks ADD COLUMN commit_anchored INTEGER NOT NULL DEFAULT 0"
                )
        conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _row_to_task(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["files"] = json.loads(task["files"] or "[]")
    task["duties"] = json.loads(task["duties"]) if task.get("duties") else None
    task["paid"] = task.get("tier") == "paid"
    task["shared"] = task.get("shared_at") is not None
    task["commit_anchored"] = bool(task.get("commit_anchored"))
    # A short-lived schema v4 added screener_instructions; the field was
    # retracted, but databases stamped 4 keep the column. Dropped here so
    # both shapes serve identical rows.
    task.pop("screener_instructions", None)
    return task


def _clean_tier(tier: object) -> str | None:
    if tier is None:
        return None
    if not isinstance(tier, str):
        raise ValidationError("tier must be text")
    return tier.strip() or None


def _clean_duties(duties: object) -> str | None:
    """Sorted, unique JSON array; None (anyone) when empty or absent."""
    if duties is None:
        return None
    if not isinstance(duties, (list, tuple)) or not all(
        isinstance(d, str) for d in duties
    ):
        raise ValidationError("duties must be a list of text")
    cleaned = sorted({d.strip() for d in duties if d.strip()})
    return json.dumps(cleaned) if cleaned else None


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


def _require_bool(value: object, field: str) -> bool:
    # bool only: 1, "true" and None are an agent's guesses, not answers.
    if not isinstance(value, bool):
        raise ValidationError(f"{field} must be true or false")
    return value


def _require_kind(value: object) -> str:
    if value not in KINDS:
        raise ValidationError(f'kind must be "check" or "probe", got {value!r}')
    return value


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
    role: str | None = None,
    tier: str | None = None,
    duties: list[str] | None = None,
    kind: str = CHECK,
) -> dict:
    title = _require_text(title, "title")
    path = _require_text(path, "path")
    what_to_check = _require_text(what_to_check, "what_to_check")
    if priority not in PRIORITIES:
        raise ValidationError(f"priority must be one of {PRIORITIES}, got {priority!r}")
    files_json = _validate_files(files)
    role = _clean_role(role)
    tier = _clean_tier(tier)
    duties_json = _clean_duties(duties)
    kind = _require_kind(kind)
    if html is not None:
        _validate_html(html)

    now = _now()
    with _writing(conn):
        cur = conn.execute(
            """
            INSERT INTO tasks (title, path, what_to_check, status, feature, priority,
                               branch, commit_sha, files, created_at, updated_at,
                               role, tier, duties, kind, commit_anchored)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                title, path, what_to_check, PENDING, feature, priority,
                branch, commit_sha, files_json, now, now, role, tier, duties_json, kind,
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


def require_visible(
    conn: sqlite3.Connection,
    task_id: int,
    include_probes: bool = True,
    shared_only: bool = False,
) -> dict:
    """The task, or the same NotFound a missing id gets when it is one the
    caller may not see (a probe, or a task the owner has not shared), so
    the answer gives nothing away."""
    task = get_task(conn, task_id)
    if (not include_probes and task["kind"] == PROBE_KIND) or (
        shared_only and not task["shared"]
    ):
        raise NotFound(f"no eyeball task with id {task_id}")
    return task


def _visibility_where(include_probes: bool, shared_only: bool) -> str:
    """The one visibility rule, as SQL. Literal constants only, no input."""
    clauses = []
    if not include_probes:
        clauses.append(f"kind != '{PROBE_KIND}'")
    if shared_only:
        clauses.append("shared_at IS NOT NULL")
    return " AND ".join(clauses)


def hidden_ids(
    conn: sqlite3.Connection,
    task_ids: list[int],
    *,
    include_probes: bool,
    shared_only: bool,
) -> set[int]:
    """Which of these existing ids the caller may not know exist.

    Unknown ids are not "hidden": they are already absent, and a caller
    filtering a list by this set drops nothing it could not see anyway."""
    rule = _visibility_where(include_probes, shared_only)
    if not task_ids or not rule:
        return set()
    marks = ",".join("?" * len(task_ids))
    rows = conn.execute(
        f"SELECT id FROM tasks WHERE id IN ({marks}) AND NOT ({rule})",
        list(task_ids),
    )
    return {r["id"] for r in rows}


MAX_SHARE_IDS = 1000


def set_shared(conn: sqlite3.Connection, ids: list[int], shared: bool) -> int:
    """Share or unshare tasks; returns how many changed state.

    Sharing an already-shared task keeps its original shared_at. Touching
    updated_at is what moves change_token, so open dashboards refresh."""
    shared = _require_bool(shared, "shared")
    if not isinstance(ids, (list, tuple)) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in ids
    ):
        raise ValidationError("ids must be a list of task ids")
    if not ids:
        raise ValidationError("ids must name at least one task")
    if len(ids) > MAX_SHARE_IDS:
        raise ValidationError(f"at most {MAX_SHARE_IDS} ids at a time")
    marks = ",".join("?" * len(ids))
    now = _now()
    with _writing(conn):
        if shared:
            cur = conn.execute(
                f"UPDATE tasks SET shared_at = ?, updated_at = ? "
                f"WHERE shared_at IS NULL AND id IN ({marks})",
                [now, now, *ids],
            )
        else:
            cur = conn.execute(
                f"UPDATE tasks SET shared_at = NULL, updated_at = ? "
                f"WHERE shared_at IS NOT NULL AND id IN ({marks})",
                [now, *ids],
            )
        changed = cur.rowcount
    return changed


def probe_ids(conn: sqlite3.Connection, task_ids: list[int]) -> list[int]:
    if not task_ids:
        return []
    marks = ",".join("?" * len(task_ids))
    rows = conn.execute(
        f"SELECT id FROM tasks WHERE kind = ? AND id IN ({marks}) ORDER BY id",
        [PROBE_KIND, *task_ids],
    )
    return [r["id"] for r in rows]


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
    role: str | None = None,
    tier: str | None = None,
    kind: str | None = None,
    include_probes: bool = True,
    shared_only: bool = False,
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
    if role is not None:
        where.append("role = ?")
        params.append(role)
    if tier is not None:
        where.append("tier = ?")
        params.append(tier)
    if kind is not None:
        where.append("kind = ?")
        params.append(_require_kind(kind))
    rule = _visibility_where(include_probes, shared_only)
    if rule:
        where.append(rule)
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
# A person on the restricted tester token. Still a human — the structural
# bar is against agents — but recorded apart so the owner can tell whose
# sign-off a verdict is.
TESTER = "tester"
# A person on the probe token: the tester's rights plus probe tasks. Still a
# human, recorded apart so the owner can tell whose sign-off a verdict is.
PROBE = "probe"


def _refuse_if_being_screened(conn: sqlite3.Connection, task_id: int) -> None:
    """Refuse terminal transitions on a task a running batch owns.

    The screener drives the same visible browser the human uses, dashboard
    included — that access is the feature, not a leak. What keeps it from
    passing or burying its own assignment is therefore not a wall in the
    browser but this refusal at the store: while a batch holds the task,
    nobody's click can verdict or archive it. Callers must already hold the
    write transaction; the running batch cannot settle under this read.
    """
    row = conn.execute(
        "SELECT id, task_ids FROM screening_batches WHERE status = ? "
        "ORDER BY id DESC LIMIT 1",
        ("running",),
    ).fetchone()
    if row is not None and task_id in json.loads(row["task_ids"]):
        raise Conflict(
            f"task {task_id} is being screened by batch {row['id']}; "
            f"verdicts and archives wait until the batch settles"
        )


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
    if actor not in (HUMAN, TESTER, PROBE):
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
        # The latest verdict's note, whichever verdict it was: a pass may
        # carry a remark for the agent. Empty means none, so a pass with
        # nothing to say still clears a stale failure reason.
        remark = note.strip() if isinstance(note, str) else ""
        new_status, new_note = PASSED, (remark or None)

    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(
                f"task {task_id} is archived and cannot be re-verdicted"
            )
        _refuse_if_being_screened(conn, task_id)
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
            "verdict_preview_id = ?, verdict_by = ? WHERE id = ?",
            (new_status, new_note, now, now, verdict_preview_id, actor, task_id),
        )
        result = get_task(conn, task_id)
    return result


_EDITABLE = (
    "title", "path", "what_to_check", "feature", "priority", "files", "role", "tier",
    "duties", "kind",
)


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
            "UPDATE tasks SET status = ?, note = ?, updated_at = ?, resolved_at = NULL, "
            "verdict_by = NULL WHERE id = ?",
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
        _refuse_if_being_screened(conn, task_id)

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
        elif key == "role":
            value = _clean_role(value)
        elif key == "tier":
            value = _clean_tier(value)
        elif key == "duties":
            value = _clean_duties(value)
        elif key == "kind":
            value = _require_kind(value)
        sets.append(f"{key} = ?")
        params.append(value)

    with _writing(conn):
        current = get_task(conn, task_id)
        if current["status"] == ARCHIVED:
            raise TransitionError(f"task {task_id} is archived and cannot be edited")
        if not fields:
            return current
        if "kind" in fields:
            _refuse_if_being_screened(conn, task_id)

        if current["status"] == SCREENED:
            sets.append("status = ?")
            params.append(PENDING)

        conn.execute(
            f"UPDATE tasks SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
            [*params, _now(), task_id],
        )
        result = get_task(conn, task_id)
    return result


def counts(
    conn: sqlite3.Connection, include_probes: bool = True, shared_only: bool = False
) -> dict:
    out = {s: 0 for s in STATUSES}
    rule = _visibility_where(include_probes, shared_only)
    where = f" WHERE {rule}" if rule else ""
    for row in conn.execute(
        f"SELECT status, count(*) AS n FROM tasks{where} GROUP BY status"
    ):
        out[row["status"]] = row["n"]
    return out


def change_token(
    conn: sqlite3.Connection, include_probes: bool = True, shared_only: bool = False
) -> str:
    """Cheap fingerprint of table state, for cross-process change detection.

    Over only what the caller may see: a probe or an unshared task being
    filed or edited moves nothing, so a restricted stream must not even
    learn that one changed. Sharing or unsharing changes the count, so the
    tester's stream still hears about it."""
    rule = _visibility_where(include_probes, shared_only)
    where = f" WHERE {rule}" if rule else ""
    row = conn.execute(
        f"SELECT count(*) AS n, coalesce(max(updated_at), '') AS m FROM tasks{where}"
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


# --- inbox: replies and permission prompts kept for the phone ---------------


def first_line(markdown: str) -> str:
    """The first non-blank line, without heading/list/quote marks, <= 120 chars."""
    for line in markdown.splitlines():
        text = line.strip().lstrip("#-*> ").strip()
        if line.strip():
            return text[:120]
    return ""


def _dismiss_open_permissions(
    conn: sqlite3.Connection, session_id: str, now: str, keep: Collection[str]
) -> None:
    conn.execute(
        "UPDATE inbox SET dismissed_at = ? "
        "WHERE session_id = ? AND kind = 'permission' AND dismissed_at IS NULL "
        f"AND id NOT IN ({', '.join('?' * len(keep))})",
        (now, session_id, *keep),
    )


INBOX_DISMISSED_KEPT_DAYS = 7


def _forget_old_dismissals(conn: sqlite3.Connection) -> None:
    """Delete rows dismissed over a week ago: the inbox is not an archive,
    and the short random ids collide more often the more rows remain.
    `_now()` is always UTC isoformat, so the text comparison is a time one."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=INBOX_DISMISSED_KEPT_DAYS)
    ).isoformat()
    conn.execute(
        "DELETE FROM inbox WHERE dismissed_at IS NOT NULL AND dismissed_at < ?",
        (cutoff,),
    )


def add_reply_item(
    conn: sqlite3.Connection, item_id: str, session_id: str, markdown: str, segments: list,
    keep: Collection[str] = (),
) -> dict:
    """`keep`: the permission items whose question is still open."""
    now = _now()
    with _writing(conn):
        _dismiss_open_permissions(conn, session_id, now, keep)
        _forget_old_dismissals(conn)
        conn.execute(
            "INSERT INTO inbox (id, kind, session_id, created_at, markdown, segments) "
            "VALUES (?, 'reply', ?, ?, ?, ?)",
            (item_id, session_id, now, markdown, json.dumps(segments)),
        )
        conn.execute(
            "DELETE FROM inbox WHERE kind = 'reply' AND dismissed_at IS NULL AND id NOT IN ("
            "SELECT id FROM inbox WHERE kind = 'reply' AND dismissed_at IS NULL "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
            (INBOX_REPLIES_KEPT,),
        )
    return get_inbox_item(conn, item_id)


def add_permission_item(
    conn: sqlite3.Connection, session_id: str, message: str, keep: Collection[str] = ()
) -> dict:
    """`keep`: as for `add_reply_item`."""
    now = _now()
    item_id = f"p_{secrets.token_hex(4)}"
    with _writing(conn):
        _dismiss_open_permissions(conn, session_id, now, keep)
        _forget_old_dismissals(conn)
        conn.execute(
            "INSERT INTO inbox (id, kind, session_id, created_at, message) "
            "VALUES (?, 'permission', ?, ?, ?)",
            (item_id, session_id, now, message),
        )
    return get_inbox_item(conn, item_id)


def dismiss_replies(conn: sqlite3.Connection, session_id: str) -> None:
    """Put away the open reply items of a session; it writes only if there is one."""
    where = "session_id = ? AND kind = 'reply' AND dismissed_at IS NULL"
    if conn.execute(f"SELECT 1 FROM inbox WHERE {where}", (session_id,)).fetchone():
        with _writing(conn):
            conn.execute(f"UPDATE inbox SET dismissed_at = ? WHERE {where}", (_now(), session_id))


def dismiss_other_permissions(conn: sqlite3.Connection, keep: Collection[str]) -> None:
    """Put away every open permission item but `keep`. Called all the time, so
    it writes only if there is one."""
    rows = conn.execute("SELECT id FROM inbox WHERE kind = 'permission' AND dismissed_at IS NULL")
    gone = [(_now(), r["id"]) for r in rows.fetchall() if r["id"] not in keep]
    if gone:
        with _writing(conn):
            conn.executemany(
                "UPDATE inbox SET dismissed_at = coalesce(dismissed_at, ?) WHERE id = ?", gone)


def add_file_item(
    conn: sqlite3.Connection,
    *,
    path: str,
    checkout: str,
    reason: str | None,
    is_dir: bool,
    session_id: str | None,
) -> dict:
    item_id = f"f_{secrets.token_hex(4)}"
    with _writing(conn):
        _forget_old_dismissals(conn)
        conn.execute(
            "INSERT INTO inbox (id, kind, session_id, created_at, path, checkout, reason, is_dir) "
            "VALUES (?, 'file', ?, ?, ?, ?, ?, ?)",
            (item_id, session_id, _now(), path, checkout, reason, int(is_dir)),
        )
        conn.execute(
            "DELETE FROM inbox WHERE kind = 'file' AND dismissed_at IS NULL AND id NOT IN ("
            "SELECT id FROM inbox WHERE kind = 'file' AND dismissed_at IS NULL "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
            (INBOX_FILES_KEPT,),
        )
    return get_inbox_item(conn, item_id)


def latest_file_seq(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT coalesce(max(seq), 0) FROM inbox WHERE kind = 'file'").fetchone()[0]


def file_items_after(conn: sqlite3.Connection, seq: int) -> list[dict]:
    """File rows past `seq`, oldest first, each carrying its own `seq`."""
    rows = conn.execute(
        "SELECT * FROM inbox WHERE kind = 'file' AND seq > ? ORDER BY seq", (seq,)
    ).fetchall()
    return [{**_inbox_summary(r), "seq": r["seq"]} for r in rows]


def _inbox_summary(row: sqlite3.Row) -> dict:
    is_file = row["kind"] == "file"
    return {
        "id": row["id"],
        "kind": row["kind"],
        "session_id": row["session_id"],
        "created_at": row["created_at"],
        "first_line": first_line((row["reason"] or row["path"] or "") if is_file else (row["markdown"] or "")),
        "message": row["message"],
        "path": row["path"],
        "checkout": row["checkout"],
        "reason": row["reason"],
        "is_dir": bool(row["is_dir"]),
    }


def list_inbox(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM inbox WHERE dismissed_at IS NULL ORDER BY created_at DESC, rowid DESC"
    ).fetchall()
    return [_inbox_summary(r) for r in rows]


def get_inbox_item(conn: sqlite3.Connection, item_id: str) -> dict:
    row = conn.execute("SELECT * FROM inbox WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise NotFound(f"no inbox item {item_id!r}")
    item = _inbox_summary(row)
    item["markdown"] = row["markdown"]
    item["segments"] = json.loads(row["segments"]) if row["segments"] else None
    return item


def dismiss_item(conn: sqlite3.Connection, item_id: str) -> None:
    with _writing(conn):
        cur = conn.execute(
            "UPDATE inbox SET dismissed_at = coalesce(dismissed_at, ?) WHERE id = ?",
            (_now(), item_id),
        )
        if cur.rowcount == 0:
            raise NotFound(f"no inbox item {item_id!r}")


# --- push tokens: the owner's phones that want a buzz -------------------------

PUSH_TOKEN_PATTERN = re.compile(r"ExponentPushToken\[[A-Za-z0-9_-]+\]")


def require_push_token(token: object) -> str:
    if not isinstance(token, str) or not PUSH_TOKEN_PATTERN.fullmatch(token):
        raise ValidationError("token must look like ExponentPushToken[...]")
    return token


def add_push_token(
    conn: sqlite3.Connection, token: str, device_id: str | None = None
) -> None:
    """Register a phone. Registering it again from a device claims it for
    that device, so a token kept from before devices existed (device_id
    NULL) is dropped by Forget like any other; a device-less registration
    never clears a claim."""
    token = require_push_token(token)
    with _writing(conn):
        conn.execute(
            "INSERT INTO push_tokens (token, created_at, device_id)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(token) DO UPDATE SET device_id = excluded.device_id"
            " WHERE excluded.device_id IS NOT NULL",
            (token, _now(), device_id),
        )


def remove_push_token(conn: sqlite3.Connection, token: str) -> None:
    """Forget a phone; forgetting an unknown one is a no-op."""
    token = require_push_token(token)
    with _writing(conn):
        conn.execute("DELETE FROM push_tokens WHERE token = ?", (token,))


def push_tokens(conn: sqlite3.Connection) -> list[str]:
    return [token for token, _ in push_claims(conn)]


def push_claims(conn: sqlite3.Connection) -> list[tuple[str, str | None]]:
    """Each push token with the id of the device that registered it."""
    rows = conn.execute("SELECT token, device_id FROM push_tokens ORDER BY created_at, rowid")
    return [(r["token"], r["device_id"]) for r in rows]
