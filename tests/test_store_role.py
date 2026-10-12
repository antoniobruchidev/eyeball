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


def test_create_and_update_the_paid_flag(conn):
    tid = _task(conn, paid=True)["id"]
    assert store.get_task(conn, tid)["paid"] is True
    assert store.update_task(conn, tid, paid=False)["paid"] is False


@pytest.mark.parametrize("bad", [1, 0, "true", None])
def test_paid_must_be_a_real_bool(conn, bad):
    with pytest.raises(ValidationError):
        _task(conn, paid=bad)
    tid = _task(conn)["id"]
    with pytest.raises(ValidationError):
        store.update_task(conn, tid, paid=bad)


def test_list_filters_by_paid(conn):
    paid = _task(conn, paid=True)["id"]
    free = _task(conn)["id"]
    assert [t["id"] for t in store.list_tasks(conn, paid=True)] == [paid]
    assert [t["id"] for t in store.list_tasks(conn, paid=False)] == [free]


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
