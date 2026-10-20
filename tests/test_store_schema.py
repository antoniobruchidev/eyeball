from eyeball import store


def test_init_db_creates_tasks_table(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    cols = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
    assert cols == {
        "id", "title", "path", "what_to_check", "status", "note",
        "feature", "priority", "branch", "commit_sha", "files",
        "created_at", "updated_at", "resolved_at", "verdict_preview_id",
        "verdict_by", "role", "paid", "kind", "shared_at", "tier", "duties",
        "commit_anchored",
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
