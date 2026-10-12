import sqlite3

import pytest

from eyeball import store
from eyeball.errors import PermissionDenied


def _task(conn):
    return store.create_task(
        conn, title="t", path="/x", what_to_check="look"
    )["id"]


def test_human_verdict_records_human(conn):
    tid = _task(conn)
    task = store.set_verdict(conn, tid, "pass", actor=store.HUMAN)
    assert task["verdict_by"] == "human"


def test_tester_verdict_records_tester(conn):
    tid = _task(conn)
    task = store.set_verdict(conn, tid, "fail", "broken", actor=store.TESTER)
    assert task["verdict_by"] == "tester"
    assert task["status"] == store.FAILED


def test_any_other_actor_is_still_refused(conn):
    tid = _task(conn)
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, tid, "pass", actor="agent")


def test_reopen_clears_verdict_by(conn):
    tid = _task(conn)
    store.set_verdict(conn, tid, "fail", "broken", actor=store.TESTER)
    task = store.reopen_task(conn, tid, "fixed")
    assert task["verdict_by"] is None


def test_new_task_has_no_verdict_by(conn):
    assert store.get_task(conn, _task(conn))["verdict_by"] is None


def _stamp(db_path, version):
    raw = sqlite3.connect(db_path)
    raw.execute("ALTER TABLE tasks DROP COLUMN verdict_by")
    raw.execute(f"PRAGMA user_version = {version}")
    raw.commit()
    raw.close()


@pytest.mark.parametrize("version", [3, 4])
def test_migration_adds_verdict_by_from_v3_and_the_retracted_v4(db_path, version):
    store.init_db(db_path)
    _stamp(db_path, version)
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        columns = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
        assert "verdict_by" in columns
        assert c.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
    finally:
        c.close()
