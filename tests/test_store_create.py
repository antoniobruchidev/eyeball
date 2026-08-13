import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError


def test_create_returns_a_pending_task(conn):
    task = store.create_task(
        conn,
        title="Cart badge live-updates",
        path="/cart",
        what_to_check="Badge count increases without a page refresh after adding an item",
    )
    assert task["id"] > 0
    assert task["status"] == store.PENDING
    assert task["priority"] == "normal"
    assert task["files"] == []
    assert task["note"] is None
    assert task["resolved_at"] is None
    assert task["created_at"] == task["updated_at"]


def test_create_persists_all_optional_fields(conn):
    task = store.create_task(
        conn,
        title="Mobile layout",
        path="/checkout?step=2",
        what_to_check="Pay button does not overlap the footer at 375px wide",
        feature="checkout redesign",
        priority="high",
        files=["src/checkout/Pay.tsx", "src/checkout/styles.css"],
        branch="feat/checkout",
        commit_sha="abc1234",
    )
    fetched = store.get_task(conn, task["id"])
    assert fetched["feature"] == "checkout redesign"
    assert fetched["priority"] == "high"
    assert fetched["files"] == ["src/checkout/Pay.tsx", "src/checkout/styles.css"]
    assert fetched["branch"] == "feat/checkout"
    assert fetched["commit_sha"] == "abc1234"


@pytest.mark.parametrize("field", ["title", "path", "what_to_check"])
def test_create_rejects_blank_required_fields(conn, field):
    kwargs = {"title": "t", "path": "/p", "what_to_check": "w"}
    kwargs[field] = "   "
    with pytest.raises(ValidationError):
        store.create_task(conn, **kwargs)


def test_create_rejects_unknown_priority(conn):
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", priority="urgent"
        )


def test_create_rejects_non_list_files(conn):
    with pytest.raises(ValidationError):
        store.create_task(
            conn, title="t", path="/p", what_to_check="w", files="src/a.tsx"
        )


def test_get_task_raises_not_found(conn):
    with pytest.raises(NotFound):
        store.get_task(conn, 999)
