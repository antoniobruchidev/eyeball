import sqlite3

import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError


def _task(conn, **kw):
    return store.create_task(conn, title="t", path="/x", what_to_check="look", **kw)


def test_new_task_is_a_check(conn):
    assert _task(conn)["kind"] == "check"


def test_create_and_update_kind(conn):
    tid = _task(conn, kind="probe")["id"]
    assert store.get_task(conn, tid)["kind"] == "probe"
    assert store.update_task(conn, tid, kind="check")["kind"] == "check"


@pytest.mark.parametrize("bad", ["Probe", "hack", "", None, 1])
def test_kind_is_refused_unless_known(conn, bad):
    with pytest.raises(ValidationError):
        _task(conn, kind=bad)


def test_reads_can_leave_probes_out(conn):
    check = _task(conn)["id"]
    probe = _task(conn, kind="probe")["id"]
    assert {t["id"] for t in store.list_tasks(conn)} == {check, probe}
    assert [t["id"] for t in store.list_tasks(conn, include_probes=False)] == [check]
    assert [t["id"] for t in store.list_tasks(conn, kind="probe")] == [probe]
    assert store.counts(conn)["pending"] == 2
    assert store.counts(conn, include_probes=False)["pending"] == 1


def test_change_token_ignores_probes_when_asked(conn):
    _task(conn)
    before = store.change_token(conn, include_probes=False)
    _task(conn, kind="probe")
    assert store.change_token(conn, include_probes=False) == before
    assert store.change_token(conn) != before


def test_require_visible_hides_a_probe_like_a_missing_task(conn):
    probe = _task(conn, kind="probe")["id"]
    assert store.require_visible(conn, probe, include_probes=True)["id"] == probe
    with pytest.raises(NotFound) as hidden:
        store.require_visible(conn, probe, include_probes=False)
    with pytest.raises(NotFound) as missing:
        store.get_task(conn, 9999)
    assert str(hidden.value) == f"no eyeball task with id {probe}"
    assert str(missing.value) == "no eyeball task with id 9999"


def test_probe_ids(conn):
    a = _task(conn)["id"]
    b = _task(conn, kind="probe")["id"]
    assert store.probe_ids(conn, [a, b]) == [b]
    assert store.probe_ids(conn, [a]) == []


def test_probe_actor_is_recorded(conn):
    tid = _task(conn, kind="probe")["id"]
    assert store.set_verdict(conn, tid, "pass", actor=store.PROBE)["verdict_by"] == "probe"


def test_migration_from_v6_makes_every_row_a_check(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        tid = _task(c)["id"]
    finally:
        c.close()
    raw = sqlite3.connect(db_path)
    raw.execute("DROP INDEX idx_tasks_kind")
    raw.execute("ALTER TABLE tasks DROP COLUMN kind")
    raw.execute("PRAGMA user_version = 6")
    raw.commit()
    raw.close()
    store.init_db(db_path)
    c = store.connect(db_path)
    try:
        assert c.execute("PRAGMA user_version").fetchone()[0] == store._SCHEMA_VERSION
        assert store.get_task(c, tid)["kind"] == "check"
    finally:
        c.close()


def test_kind_change_refused_while_task_is_being_screened(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")
    store.create_batch(conn, [a["id"]])
    with pytest.raises(store.Conflict):
        store.update_task(conn, a["id"], kind="probe")
    assert store.get_task(conn, a["id"])["kind"] != "probe"
    assert store.update_task(conn, b["id"], kind="probe")["kind"] == "probe"
