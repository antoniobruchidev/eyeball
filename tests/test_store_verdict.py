import pytest

from eyeball import store
from eyeball.errors import PermissionDenied, TransitionError, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(
        conn, title="t", path="/p", what_to_check="w"
    )


def test_agent_cannot_pass_a_task(conn, task):
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, task["id"], "pass", actor="agent")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_agent_cannot_fail_a_task_either(conn, task):
    with pytest.raises(PermissionDenied):
        store.set_verdict(conn, task["id"], "fail", note="x", actor="agent")
    reloaded = store.get_task(conn, task["id"])
    assert reloaded["status"] == store.PENDING
    assert reloaded["note"] is None


def test_human_pass_sets_passed_and_resolved_at(conn, task):
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED
    assert out["resolved_at"] is not None
    assert out["note"] is None


def test_human_fail_records_the_note(conn, task):
    out = store.set_verdict(
        conn, task["id"], "fail", note="badge only updates after refresh", actor="human"
    )
    assert out["status"] == store.FAILED
    assert out["note"] == "badge only updates after refresh"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_fail_requires_a_non_empty_note(conn, task, note):
    with pytest.raises(ValidationError):
        store.set_verdict(conn, task["id"], "fail", note=note, actor="human")
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_pass_clears_a_previous_failure_note(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED
    assert out["note"] is None


def test_cannot_verdict_an_archived_task(conn, task):
    store.archive_task(conn, task["id"], reason="obsolete")
    with pytest.raises(TransitionError):
        store.set_verdict(conn, task["id"], "pass", actor="human")


def test_unknown_verdict_rejected(conn, task):
    with pytest.raises(ValidationError):
        store.set_verdict(conn, task["id"], "maybe", actor="human")


def test_fail_note_is_stripped_of_surrounding_whitespace(conn, task):
    out = store.set_verdict(
        conn,
        task["id"],
        "fail",
        note="  badge only updates after refresh  ",
        actor="human",
    )
    assert out["note"] == "badge only updates after refresh"


def test_pass_keeps_the_humans_note(conn, task):
    out = store.set_verdict(
        conn, task["id"], "pass", note="  fine, spacing a bit tight  ", actor="human"
    )
    assert out["status"] == store.PASSED
    assert out["note"] == "fine, spacing a bit tight"


def test_a_pass_note_replaces_the_failure_note(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", note="fixed now", actor="human")
    assert out["note"] == "fixed now"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_a_pass_without_a_real_note_stores_none(conn, task, note):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", note=note, actor="human")
    assert out["note"] is None
