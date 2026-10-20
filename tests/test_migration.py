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


def test_fresh_inbox_has_an_autoincrement_seq(db_path):
    store.init_db(db_path)
    conn = store.connect(db_path)
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'inbox'").fetchone()[0]
    assert "seq INTEGER PRIMARY KEY AUTOINCREMENT" in " ".join(sql.split())
    assert "id TEXT UNIQUE NOT NULL" in " ".join(sql.split())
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
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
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
    assert after.pop("verdict_by") is None
    assert after.pop("role") is None
    assert after.pop("paid") == 0
    assert after.pop("tier") is None
    assert after.pop("duties") is None
    assert after.pop("kind") == "check"
    assert after.pop("shared_at") is None
    assert after.pop("commit_anchored") == 0
    assert after == original


def test_migration_is_idempotent(tmp_path):
    db = tmp_path / "db.sqlite"
    _make_v1_db(db)
    store.init_db(db)
    store.init_db(db)
    store.init_db(db)
    conn = store.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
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
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    finally:
        conn.close()


def test_v7_database_migrates_to_8_with_the_inbox_tables(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("DROP TABLE inbox")
    raw.execute("DROP TABLE push_tokens")
    raw.execute("PRAGMA user_version = 7")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"inbox", "push_tokens"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_v8_database_migrates_to_9_with_devices(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("DROP TABLE devices")
    raw.execute("ALTER TABLE push_tokens DROP COLUMN device_id")
    raw.execute("INSERT INTO push_tokens (token, created_at) VALUES ('keep', 'x')")
    raw.execute("PRAGMA user_version = 8")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "devices" in tables
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(push_tokens)")}
    assert "device_id" in cols
    assert [r["token"] for r in conn.execute("SELECT token FROM push_tokens")] == ["keep"]
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_v9_database_migrates_to_10_with_tasks_unshared(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("ALTER TABLE tasks DROP COLUMN shared_at")
    raw.execute(
        "INSERT INTO tasks (title, path, what_to_check, status, created_at, updated_at) "
        "VALUES ('old', '/old', 'w', 'pending', 'x', 'x')"
    )
    raw.execute("PRAGMA user_version = 9")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    assert "shared_at" in cols
    assert [r["shared_at"] for r in conn.execute("SELECT shared_at FROM tasks")] == [None]
    assert store.list_tasks(conn)[0]["shared"] is False
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_v10_database_migrates_to_11_with_the_room(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("DROP TABLE room_messages")
    raw.execute("DROP TABLE room_reads")
    raw.execute("PRAGMA user_version = 10")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"room_messages", "room_reads"} <= tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    conn.close()


def test_v12_db_migrates_to_13_with_muted_programs(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("DROP TABLE muted_programs")
    raw.execute("PRAGMA user_version = 12")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "muted_programs" in tables
    assert conn.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION == 14
    conn.close()


def test_v13_to_v14_keeps_inbox_and_marks_old_tasks_unanchored(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    raw = sqlite3.connect(str(db))
    raw.execute("DROP TABLE inbox")
    raw.execute(
        "CREATE TABLE inbox (id TEXT PRIMARY KEY,"
        " kind TEXT NOT NULL CHECK(kind IN ('reply','permission')),"
        " session_id TEXT NOT NULL, created_at TEXT NOT NULL, markdown TEXT,"
        " segments TEXT, message TEXT, dismissed_at TEXT)"
    )
    raw.execute(
        "INSERT INTO inbox (id, kind, session_id, created_at, markdown, segments)"
        " VALUES ('r_1', 'reply', 's1', '2026-10-01T00:00:00+00:00', 'Hi', '[]')"
    )
    raw.execute(
        "INSERT INTO inbox (id, kind, session_id, created_at, message)"
        " VALUES ('p_1', 'permission', 's1', '2026-10-01T00:00:01+00:00', 'Allow?')"
    )
    raw.execute("ALTER TABLE tasks DROP COLUMN commit_anchored")
    raw.execute(
        "INSERT INTO tasks (title, path, what_to_check, status, created_at, updated_at)"
        " VALUES ('old', '/p', 'w', 'pending', 'x', 'x')"
    )
    raw.execute("PRAGMA user_version = 13")
    raw.commit()
    raw.close()

    store.init_db(db)
    conn = store.connect(db)
    columns = {r["name"]: r for r in conn.execute("PRAGMA table_info(inbox)")}
    assert columns["seq"]["pk"] == 1 and columns["id"]["notnull"] == 1
    assert [tuple(r) for r in conn.execute("SELECT seq, id FROM inbox ORDER BY seq")] == [
        (1, "r_1"), (2, "p_1"),
    ]
    assert {i["id"] for i in store.list_inbox(conn)} == {"r_1", "p_1"}
    assert store.get_inbox_item(conn, "r_1")["markdown"] == "Hi"
    assert store.get_task(conn, 1)["commit_anchored"] is False
    file_item = store.add_file_item(
        conn, path="a", checkout="/r", reason=None, is_dir=False, session_id=None
    )
    assert file_item["kind"] == "file"
    assert store.latest_file_seq(conn) == 3
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 14
    conn.close()
