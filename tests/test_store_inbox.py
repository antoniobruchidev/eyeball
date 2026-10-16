import pytest

from eyeball import store
from eyeball.errors import NotFound


@pytest.fixture
def conn(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    yield c
    c.close()


def _reply(conn, n, session="s1", md="Hello"):
    return store.add_reply_item(conn, f"r_{n:08x}", session, md, [{"kind": "speak", "text": md}])


def test_only_the_newest_twenty_replies_are_kept(conn):
    for n in range(21):
        _reply(conn, n)
    ids = [i["id"] for i in store.list_inbox(conn)]
    assert len(ids) == 20
    assert "r_00000000" not in ids and "r_00000014" in ids


def test_a_reply_dismisses_its_own_sessions_open_permission_only(conn):
    mine = store.add_permission_item(conn, "s1", "Allow rm?")
    other = store.add_permission_item(conn, "s2", "Allow ls?")
    _reply(conn, 1, session="s1")
    ids = {i["id"] for i in store.list_inbox(conn)}
    assert mine["id"] not in ids and other["id"] in ids and "r_00000001" in ids


def test_a_second_permission_dismisses_the_first(conn):
    first = store.add_permission_item(conn, "s1", "one")
    second = store.add_permission_item(conn, "s1", "two")
    assert first["id"].startswith("p_")
    assert [i["id"] for i in store.list_inbox(conn)] == [second["id"]]


def test_dismiss_is_idempotent_and_unknown_is_not_found(conn):
    _reply(conn, 1)
    store.dismiss_item(conn, "r_00000001")
    store.dismiss_item(conn, "r_00000001")
    assert store.list_inbox(conn) == []
    with pytest.raises(NotFound):
        store.dismiss_item(conn, "r_nope")


def test_get_item_has_markdown_and_segments(conn):
    _reply(conn, 1, md="## Done")
    got = store.get_inbox_item(conn, "r_00000001")
    assert got["markdown"] == "## Done" and got["segments"][0]["kind"] == "speak"
    with pytest.raises(NotFound):
        store.get_inbox_item(conn, "r_nope")


def test_first_line_strips_markdown_marks():
    assert store.first_line("## Done\n\nmore") == "Done"
    assert store.first_line("\n\n- > * item") == "item"
    assert len(store.first_line("x" * 300)) == 120
    assert store.first_line("") == ""


def test_list_inbox_rows_carry_first_line(conn):
    _reply(conn, 1, md="## Done\n\nmore")
    store.add_permission_item(conn, "s2", "Allow?")
    rows = {i["kind"]: i for i in store.list_inbox(conn)}
    assert rows["reply"]["first_line"] == "Done" and rows["reply"]["message"] is None
    assert rows["permission"]["message"] == "Allow?"
    assert set(rows["reply"]) == {"id", "kind", "session_id", "created_at", "first_line", "message"}


def _age_dismissal(conn, item_id, days):
    from datetime import datetime, timedelta, timezone

    when = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn.execute("UPDATE inbox SET dismissed_at = ? WHERE id = ?", (when, item_id))
    conn.commit()


def _ids_in_table(conn):
    return {r[0] for r in conn.execute("SELECT id FROM inbox")}


@pytest.mark.parametrize("add", [
    lambda conn: _reply(conn, 99),
    lambda conn: store.add_permission_item(conn, "s9", "Allow?"),
])
def test_an_insert_deletes_rows_dismissed_over_a_week_ago(conn, add):
    _reply(conn, 1)
    _reply(conn, 2)
    store.dismiss_item(conn, "r_00000001")
    store.dismiss_item(conn, "r_00000002")
    _age_dismissal(conn, "r_00000001", 8)
    _age_dismissal(conn, "r_00000002", 6)
    add(conn)
    ids = _ids_in_table(conn)
    assert "r_00000001" not in ids and "r_00000002" in ids
