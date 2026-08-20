import pytest

from eyeball import store
from eyeball.errors import Conflict, ValidationError


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


@pytest.fixture
def batch(conn, task):
    return store.create_batch(conn, [task["id"]])


def test_create_batch_requires_pending_tasks(conn, task):
    store.set_verdict(conn, task["id"], "pass", actor="human")
    with pytest.raises(ValidationError):
        store.create_batch(conn, [task["id"]])


def test_one_running_batch_at_a_time(conn, task, batch):
    with pytest.raises(Conflict):
        store.create_batch(conn, [task["id"]])


def test_finished_batch_frees_the_slot(conn, task, batch):
    store.finish_batch(conn, batch["id"], "finished")
    assert store.current_batch(conn) is None
    store.create_batch(conn, [task["id"]])  # no raise


def test_looks_right_sets_screened(conn, task, batch):
    out = store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_right", summary="renders as described",
    )
    assert out["applied"] is True
    assert store.get_task(conn, task["id"])["status"] == store.SCREENED


def test_looks_wrong_leaves_pending_with_report(conn, task, batch):
    store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="button overlaps footer",
        findings=[{"text": "overlap at 375px", "screenshot": "shot-1.png"}],
    )
    assert store.get_task(conn, task["id"])["status"] == store.PENDING
    reports = store.screenings_for(conn, [task["id"]])[task["id"]]
    assert reports[0]["findings"] == [
        {"text": "overlap at 375px", "screenshot": "shot-1.png"}
    ]


def test_record_screening_cannot_set_passed(conn, task, batch):
    # The ceiling, stated as a test: no verdict value reaches passed.
    for verdict in store.SCREENER_VERDICTS:
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict=verdict, summary="s",
        )
    assert store.get_task(conn, task["id"])["status"] != store.PASSED


def test_report_outside_the_batch_is_refused(conn, task, batch):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=other["id"],
            verdict="looks_right", summary="s",
        )


def test_stale_task_keeps_report_but_not_screened(conn, task, batch):
    store.update_task(conn, task["id"], title="edited mid-batch")
    out = store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="looks_right", summary="looked at the old version",
    )
    assert out["applied"] is False
    assert store.get_task(conn, task["id"])["status"] == store.PENDING


def test_unreported_task_ids(conn, batch, task):
    assert store.unreported_task_ids(conn, batch["id"]) == [task["id"]]
    store.record_screening(
        conn, batch_id=batch["id"], task_id=task["id"],
        verdict="could_not_check", summary="page never loaded",
    )
    assert store.unreported_task_ids(conn, batch["id"]) == []


def test_bad_verdict_and_bad_findings_are_refused(conn, task, batch):
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="passed", summary="s",
        )
    with pytest.raises(ValidationError):
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s", findings=[{"no_text": True}],
        )


def test_verdicts_refuse_tasks_in_a_running_batch(conn, task, batch):
    # The screener may now drive the real dashboard UI, so the thing that
    # keeps it from passing its own assignment is no longer a blocked
    # origin — it is this refusal: a task under screening cannot be
    # verdicted or archived by anyone until the batch settles.
    with pytest.raises(Conflict):
        store.set_verdict(conn, task["id"], "pass", actor="human")
    with pytest.raises(Conflict):
        store.archive_task(conn, task["id"], "gone")


def test_verdicts_work_again_once_the_batch_settles(conn, task, batch):
    store.finish_batch(conn, batch["id"], "finished")
    out = store.set_verdict(conn, task["id"], "pass", actor="human")
    assert out["status"] == store.PASSED


def test_tasks_outside_the_batch_are_not_locked(conn, task, batch):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    out = store.set_verdict(conn, other["id"], "pass", actor="human")
    assert out["status"] == store.PASSED


def test_screener_instructions_travel_with_the_task(conn):
    task = store.create_task(
        conn, title="t", path="/p", what_to_check="w",
        screener_instructions="## Steps\n1. open the modal\n2. tab through it",
    )
    assert task["screener_instructions"].startswith("## Steps")
    edited = store.update_task(
        conn, task["id"], screener_instructions="changed",
    )
    assert edited["screener_instructions"] == "changed"
