import pytest

from eyeball import store


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def _force_status(conn, task_id, status):
    # Test-only backdoor: Task 2 adds the real path into `screened`.
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
    conn.commit()


def test_screened_is_a_known_status(conn, task):
    assert store.SCREENED == "screened"
    assert store.SCREENED in store.STATUSES
    assert store.counts(conn)["screened"] == 0


def test_default_listing_includes_screened_after_pending(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")
    _force_status(conn, a["id"], store.SCREENED)
    listed = store.list_tasks(conn)
    assert [t["id"] for t in listed] == [b["id"], a["id"]]


def test_human_verdicts_work_from_screened(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED


def test_update_knocks_screened_back_to_pending(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.update_task(conn, task["id"], title="edited")
    assert out["status"] == store.PENDING


def test_update_leaves_other_statuses_alone(conn, task):
    out = store.update_task(conn, task["id"], title="edited")
    assert out["status"] == store.PENDING


def test_new_preview_knocks_screened_back_to_pending(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    store.publish_preview(conn, task["id"], "<!doctype html><p>v1</p>")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_reopen_works_from_screened(conn, task):
    _force_status(conn, task["id"], store.SCREENED)
    out = store.reopen_task(conn, task["id"], reason="changed the layout")
    assert out["status"] == store.PENDING
