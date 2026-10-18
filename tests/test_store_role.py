import sqlite3

import pytest

from eyeball import store
from eyeball.errors import ValidationError


def _task(conn, **kw):
    return store.create_task(conn, title="t", path="/x", what_to_check="look", **kw)


def test_new_task_has_no_role(conn):
    assert _task(conn)["role"] is None


def test_create_stores_a_trimmed_role(conn):
    assert _task(conn, role=" admin ")["role"] == "admin"


def test_a_blank_role_means_any_role(conn):
    assert _task(conn, role="   ")["role"] is None


def test_a_non_text_role_is_refused(conn):
    with pytest.raises(ValidationError):
        _task(conn, role=3)


def test_update_sets_and_clears_the_role(conn):
    tid = _task(conn)["id"]
    assert store.update_task(conn, tid, role="guest")["role"] == "guest"
    assert store.update_task(conn, tid, role="")["role"] is None


def test_list_filters_by_exact_role(conn):
    admin = _task(conn, role="admin")["id"]
    _task(conn, role="guest")
    _task(conn)
    assert [t["id"] for t in store.list_tasks(conn, role="admin")] == [admin]


def test_role_survives_verdict_reopen_and_archive(conn):
    tid = _task(conn, role="admin")["id"]
    store.set_verdict(conn, tid, "fail", "broken", actor=store.HUMAN)
    assert store.reopen_task(conn, tid, "fixed")["role"] == "admin"
    assert store.archive_task(conn, tid, "gone")["role"] == "admin"


def test_new_task_is_not_paid(conn):
    assert _task(conn)["paid"] is False


def test_create_and_update_the_paid_tier(conn):
    tid = _task(conn, tier="paid")["id"]
    assert store.get_task(conn, tid)["paid"] is True
    assert store.update_task(conn, tid, tier=None)["paid"] is False


def test_task_dict_keeps_paid_for_old_clients(conn):
    assert _task(conn, tier="paid")["paid"] is True
    assert _task(conn, tier="pro")["paid"] is False


def test_list_filters_by_tier(conn):
    paid = _task(conn, tier="paid")["id"]
    pro = _task(conn, tier="pro")["id"]
    _task(conn)
    assert [t["id"] for t in store.list_tasks(conn, tier="paid")] == [paid]
    assert [t["id"] for t in store.list_tasks(conn, tier="pro")] == [pro]


def test_duties_are_stored_sorted_and_unique(conn):
    task = _task(conn, duties=["coaching", "bookings", "coaching"])
    assert task["duties"] == ["bookings", "coaching"]
    assert store.update_task(conn, task["id"], duties=["b", "a"])["duties"] == ["a", "b"]


def test_empty_duties_mean_anyone(conn):
    task = _task(conn, duties=[])
    assert task["duties"] is None
    raw = conn.execute("SELECT duties FROM tasks WHERE id = ?", (task["id"],)).fetchone()
    assert raw["duties"] is None
    assert _task(conn)["duties"] is None


def test_v11_paid_becomes_tier(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    c = store.connect(db)
    paid = _task(c, tier="paid")["id"]
    free = _task(c)["id"]
    store.set_verdict(c, paid, "fail", "broken", actor=store.HUMAN)
    before = store.get_task(c, paid)
    c.close()
    raw = sqlite3.connect(db)
    raw.execute("UPDATE tasks SET paid = 1, tier = NULL WHERE id = ?", (paid,))
    raw.execute("DROP INDEX idx_tasks_tier")
    raw.execute("ALTER TABLE tasks DROP COLUMN tier")
    raw.execute("ALTER TABLE tasks DROP COLUMN duties")
    raw.execute("PRAGMA user_version = 11")
    raw.commit()
    raw.close()
    store.init_db(db)
    c = store.connect(db)
    try:
        after = store.get_task(c, paid)
        assert after["tier"] == "paid" and after["paid"] is True
        assert store.get_task(c, free)["tier"] is None
        for key in ("status", "note", "resolved_at"):
            assert after[key] == before[key]
    finally:
        c.close()


def _stamp_v5(db_path):
    raw = sqlite3.connect(db_path)
    raw.execute("DROP INDEX idx_tasks_role")
    raw.execute("ALTER TABLE tasks DROP COLUMN role")
    raw.execute("ALTER TABLE tasks DROP COLUMN paid")
    raw.execute("PRAGMA user_version = 5")
    raw.commit()
    raw.close()


def test_migration_from_v5_adds_role_and_keeps_rows(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        tid = _task(c)["id"]
    finally:
        c.close()
    _stamp_v5(db_path)
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
        assert store.get_task(c, tid)["role"] is None
        assert store.get_task(c, tid)["paid"] is False
        indexes = {r["name"] for r in c.execute("PRAGMA index_list(tasks)")}
        assert "idx_tasks_role" in indexes
    finally:
        c.close()
