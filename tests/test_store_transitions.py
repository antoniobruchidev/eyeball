import pytest

from eyeball import store
from eyeball.errors import TransitionError, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def test_reopen_a_failed_task_returns_it_to_pending(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.reopen_task(conn, task["id"], reason="fixed the refresh bug")
    assert out["status"] == store.PENDING
    assert out["resolved_at"] is None
    assert "fixed the refresh bug" in out["note"]


def test_reopen_a_passed_task(conn, task):
    store.set_verdict(conn, task["id"], "pass", actor="human")
    out = store.reopen_task(conn, task["id"], reason="rewrote the component")
    assert out["status"] == store.PENDING


def test_reopen_pending_is_a_noop(conn, task):
    out = store.reopen_task(conn, task["id"], reason="whatever")
    assert out["status"] == store.PENDING


def test_reopen_requires_a_reason(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    with pytest.raises(ValidationError):
        store.reopen_task(conn, task["id"], reason="  ")


def test_archive_is_terminal(conn, task):
    out = store.archive_task(conn, task["id"], reason="feature removed")
    assert out["status"] == store.ARCHIVED
    assert "feature removed" in out["note"]
    with pytest.raises(TransitionError):
        store.reopen_task(conn, task["id"], reason="never mind")


def test_archive_requires_a_reason(conn, task):
    with pytest.raises(ValidationError):
        store.archive_task(conn, task["id"], reason="  ")


def test_archive_rejects_an_already_archived_task(conn, task):
    archived = store.archive_task(conn, task["id"], reason="feature removed")
    with pytest.raises(TransitionError):
        store.archive_task(conn, task["id"], reason="again")
    reloaded = store.get_task(conn, task["id"])
    assert reloaded["note"] == archived["note"]
    assert reloaded["updated_at"] == archived["updated_at"]


def test_update_edits_allowed_fields(conn, task):
    out = store.update_task(
        conn, task["id"], title="new title", priority="high", files=["src/a.tsx"]
    )
    assert out["title"] == "new title"
    assert out["priority"] == "high"
    assert out["files"] == ["src/a.tsx"]


@pytest.mark.parametrize("field", ["status", "note", "resolved_at", "id"])
def test_update_rejects_protected_fields(conn, task, field):
    with pytest.raises(ValidationError):
        store.update_task(conn, task["id"], **{field: "passed"})


def test_update_rejects_an_archived_task(conn, task):
    store.archive_task(conn, task["id"], reason="gone")
    with pytest.raises(TransitionError):
        store.update_task(conn, task["id"], title="x")
