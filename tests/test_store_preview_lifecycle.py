import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError


def test_create_task_with_html_publishes_version_one(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    previews = store.list_previews(conn, task["id"])
    assert [p["version"] for p in previews] == [1]
    assert store.get_preview(conn, task["id"])["html"] == "<h1>v1</h1>"


def test_create_task_without_html_publishes_nothing(conn):
    task = store.create_task(conn, title="t", path="/p", what_to_check="w")
    assert store.list_previews(conn, task["id"]) == []


def test_create_task_rejects_bad_html_without_creating_the_task(conn):
    before = len(store.list_tasks(conn))
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", html="   "
        )
    # The task must not survive a rejected document.
    assert len(store.list_tasks(conn)) == before


def test_reopen_with_html_appends_a_version(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    store.reopen_task(conn, task["id"], reason="fixed it", html="<h1>v2</h1>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]
    assert store.get_preview(conn, task["id"])["html"] == "<h1>v2</h1>"


def test_reopen_without_html_leaves_versions_alone(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    store.reopen_task(conn, task["id"], reason="fixed it")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1]


def test_reopen_of_a_pending_task_still_publishes(conn):
    # reopen returns early for an already-pending task; the document must
    # not be silently dropped on that path.
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.reopen_task(conn, task["id"], reason="new attempt", html="<h1>v2</h1>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]


def test_verdict_pins_the_version_that_was_looked_at(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    v1 = store.get_preview(conn, task["id"], 1)
    passed = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert passed["verdict_preview_id"] == v1["id"]


def test_republishing_does_not_move_an_earlier_verdict_pin(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    v1 = store.get_preview(conn, task["id"], 1)
    store.set_verdict(conn, task["id"], "pass", actor="human")
    store.reopen_task(conn, task["id"], reason="changed it", html="<h1>v2</h1>")
    # The record of what was verified must survive a republish.
    assert store.get_task(conn, task["id"])["verdict_preview_id"] == v1["id"]


def test_verdict_on_a_task_without_previews_pins_nothing(conn):
    task = store.create_task(conn, title="t", path="/p", what_to_check="w")
    passed = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert passed["verdict_preview_id"] is None


def test_verdict_pins_the_version_the_human_selected_not_the_latest(conn):
    """The version bar exists so the human can review an older version.

    Selecting v1 and passing must record v1 — recording v3 would mark the
    task Verified against markup nobody looked at, which is exactly the
    failure the versioning design exists to prevent.
    """
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    v1 = store.get_preview(conn, task["id"], 1)
    store.publish_preview(conn, task["id"], "<h1>v2</h1>")
    store.publish_preview(conn, task["id"], "<h1>v3</h1>")

    passed = store.set_verdict(
        conn, task["id"], "pass", actor="human", preview_version=1
    )
    assert passed["verdict_preview_id"] == v1["id"]


def test_verdict_without_a_version_still_pins_the_latest(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    store.publish_preview(conn, task["id"], "<h1>v2</h1>")
    v2 = store.get_preview(conn, task["id"], 2)
    passed = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert passed["verdict_preview_id"] == v2["id"]


def test_verdict_rejects_a_version_that_does_not_exist(conn):
    """A stale client must fail loudly rather than record a quiet lie."""
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    with pytest.raises(NotFound):
        store.set_verdict(
            conn, task["id"], "pass", actor="human", preview_version=9
        )
    # And the rejected verdict left no trace at all.
    unchanged = store.get_task(conn, task["id"])
    assert unchanged["status"] == store.PENDING
    assert unchanged["verdict_preview_id"] is None


# --- change_token: the SSE loop reads only the tasks table, so any publish
# path that leaves tasks.updated_at untouched is invisible to the dashboard. ---


def test_republishing_to_a_pending_task_moves_the_change_token(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    before = store.change_token(conn)
    # reopen_task's already-pending branch runs no UPDATE tasks of its own;
    # the token must still move when a new document lands there.
    store.reopen_task(conn, task["id"], reason="new attempt", html="<h1>v2</h1>")
    assert store.change_token(conn) != before


def test_publish_preview_moves_the_change_token(conn):
    task = store.create_task(conn, title="t", path="/p", what_to_check="w")
    before = store.change_token(conn)
    store.publish_preview(conn, task["id"], "<h1>v1</h1>")
    assert store.change_token(conn) != before


def test_create_task_with_html_moves_the_change_token(conn):
    before = store.change_token(conn)
    store.create_task(
        conn, title="t", path="/p", what_to_check="w", html="<h1>v1</h1>"
    )
    assert store.change_token(conn) != before
