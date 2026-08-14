import pytest

from eyeball import store
from eyeball.errors import NotFound, ValidationError

HTML = "<!doctype html><h1>Hello</h1>"


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


def test_first_publish_is_version_one(conn, task):
    p = store.publish_preview(conn, task["id"], HTML)
    assert p["version"] == 1
    assert p["task_id"] == task["id"]
    assert p["html"] == HTML
    assert p["created_at"]


def test_versions_increment_per_task(conn, task):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    store.publish_preview(conn, task["id"], "<p>a</p>")
    store.publish_preview(conn, task["id"], "<p>b</p>")
    first_on_other = store.publish_preview(conn, other["id"], "<p>c</p>")
    assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1, 2]
    assert first_on_other["version"] == 1


def test_get_preview_defaults_to_latest(conn, task):
    store.publish_preview(conn, task["id"], "<p>old</p>")
    store.publish_preview(conn, task["id"], "<p>new</p>")
    assert store.get_preview(conn, task["id"])["html"] == "<p>new</p>"
    assert store.get_preview(conn, task["id"], 1)["html"] == "<p>old</p>"


def test_get_preview_raises_for_unknown_version(conn, task):
    store.publish_preview(conn, task["id"], HTML)
    with pytest.raises(NotFound):
        store.get_preview(conn, task["id"], 9)


def test_get_preview_raises_when_task_has_none(conn, task):
    with pytest.raises(NotFound):
        store.get_preview(conn, task["id"])


# The dashboard surfaces these messages to a human debugging a blank pane,
# so each of the three ways to miss has to say which one it was.


def test_missing_preview_says_the_task_does_not_exist(conn):
    with pytest.raises(NotFound) as exc:
        store.get_preview(conn, 999, 1)
    assert "no eyeball task with id 999" in str(exc.value)


def test_missing_preview_says_the_task_has_none(conn, task):
    with pytest.raises(NotFound) as exc:
        store.get_preview(conn, task["id"], 1)
    assert "has no previews" in str(exc.value)


def test_missing_preview_names_the_versions_that_do_exist(conn, task):
    store.publish_preview(conn, task["id"], HTML)
    store.publish_preview(conn, task["id"], HTML)
    with pytest.raises(NotFound) as exc:
        store.get_preview(conn, task["id"], 9)
    message = str(exc.value)
    assert "version 9" in message
    assert "[1, 2]" in message


def test_publish_rejects_an_unknown_task(conn):
    with pytest.raises(NotFound):
        store.publish_preview(conn, 999, HTML)


@pytest.mark.parametrize("html", ["", "   ", "\n\t "])
def test_publish_rejects_empty_html(conn, task, html):
    with pytest.raises(ValidationError):
        store.publish_preview(conn, task["id"], html)


def test_publish_rejects_oversize_html(conn, task):
    too_big = "<p>" + "x" * store.MAX_PREVIEW_BYTES + "</p>"
    with pytest.raises(ValidationError) as exc:
        store.publish_preview(conn, task["id"], too_big)
    # The message must name the actual size so the agent can act on it.
    assert str(len(too_big.encode("utf-8"))) in str(exc.value)


def test_size_limit_counts_bytes_not_characters(conn, task):
    # A multi-byte character must count as its encoded length, or the limit
    # can be overshot by a factor of four with non-ASCII content.
    over = "\U0001f600" * (store.MAX_PREVIEW_BYTES // 4 + 1)
    with pytest.raises(ValidationError):
        store.publish_preview(conn, task["id"], over)


def test_list_previews_omits_html(conn, task):
    store.publish_preview(conn, task["id"], HTML)
    listed = store.list_previews(conn, task["id"])
    assert listed and "html" not in listed[0]
    assert {"id", "version", "created_at"} <= set(listed[0])


def test_list_previews_is_empty_for_a_task_without_any(conn, task):
    assert store.list_previews(conn, task["id"]) == []


def test_previews_for_groups_by_task_in_one_call(conn, task):
    other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    store.publish_preview(conn, task["id"], "<p>a</p>")
    store.publish_preview(conn, task["id"], "<p>b</p>")
    store.publish_preview(conn, other["id"], "<p>c</p>")
    grouped = store.previews_for(conn, [task["id"], other["id"]])
    assert [p["version"] for p in grouped[task["id"]]] == [1, 2]
    assert [p["version"] for p in grouped[other["id"]]] == [1]


def test_previews_for_handles_an_empty_id_list(conn):
    assert store.previews_for(conn, []) == {}
