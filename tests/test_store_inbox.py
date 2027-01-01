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


def test_dismiss_replies_puts_away_only_that_sessions_replies(conn):
    _reply(conn, 1, session="c_1")
    _reply(conn, 2, session="c_2")
    asks = store.add_permission_item(conn, "c_1", "Claude wants to use Bash")
    store.dismiss_replies(conn, "c_1")
    assert {i["id"] for i in store.list_inbox(conn)} == {"r_00000002", asks["id"]}
    changes = conn.total_changes
    store.dismiss_replies(conn, "c_1")
    assert conn.total_changes == changes and not conn.in_transaction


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
    assert set(rows["reply"]) == {
        "id", "kind", "session_id", "created_at", "first_line", "message",
        "path", "checkout", "reason", "is_dir",
    }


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


def _file(conn, n=0, **kw):
    args = dict(path=f"docs/x{n}.md", checkout="/r", reason="the spec", is_dir=False, session_id=None)
    args.update(kw)
    return store.add_file_item(conn, **args)


def test_add_file_item_roundtrip(conn):
    item = store.add_file_item(
        conn, path="docs/x.md", checkout="/r", reason="the spec", is_dir=False, session_id=None
    )
    assert item["id"].startswith("f_")
    assert item["kind"] == "file"
    assert item["first_line"] == "the spec"
    assert item["session_id"] is None
    assert (item["path"], item["checkout"], item["reason"], item["is_dir"]) == (
        "docs/x.md", "/r", "the spec", False,
    )
    assert [i["id"] for i in store.list_inbox(conn)] == [item["id"]]


def test_file_item_without_reason_falls_back_to_path(conn):
    item = _file(conn, reason=None, is_dir=True)
    assert item["first_line"] == "docs/x0.md"
    assert item["is_dir"] is True


def test_other_kinds_have_no_file_fields(conn):
    _reply(conn, 1)
    item = store.list_inbox(conn)[0]
    assert item["path"] is None and item["checkout"] is None
    assert item["reason"] is None and item["is_dir"] is False


def test_file_items_trimmed_to_20(conn):
    _reply(conn, 1)
    for n in range(25):
        _file(conn, n)
    items = store.list_inbox(conn)
    assert len([i for i in items if i["kind"] == "file"]) == 20
    assert len([i for i in items if i["kind"] == "reply"]) == 1


def test_file_items_after(conn):
    _file(conn, 0)
    seq = store.latest_file_seq(conn)
    assert seq > 0
    a, b = _file(conn, 1), _file(conn, 2)
    after = store.file_items_after(conn, seq)
    assert [i["id"] for i in after] == [a["id"], b["id"]]
    assert [i["seq"] for i in after] == [seq + 1, seq + 2]


def test_dismiss_other_permissions_touches_only_open_permissions(conn):
    keep = store.add_permission_item(conn, "s1", "one")
    gone = store.add_permission_item(conn, "s2", "two")
    before = store.add_permission_item(conn, "s3", "three")
    store.dismiss_item(conn, before["id"])
    stamp = conn.execute("SELECT dismissed_at FROM inbox WHERE id = ?", (before["id"],)).fetchone()[0]
    sent = _file(conn)
    store.dismiss_other_permissions(conn, {keep["id"]})
    assert {i["id"] for i in store.list_inbox(conn)} == {keep["id"], sent["id"]}
    row = conn.execute("SELECT dismissed_at FROM inbox WHERE id = ?", (before["id"],)).fetchone()
    assert row[0] == stamp
    changes = conn.total_changes
    store.dismiss_other_permissions(conn, {keep["id"]})
    assert conn.total_changes == changes and not conn.in_transaction
    store.dismiss_other_permissions(conn, ())
    assert {i["id"] for i in store.list_inbox(conn)} == {sent["id"]}
    assert gone["id"] != keep["id"]


def test_latest_file_seq_is_zero_when_none(conn):
    assert store.latest_file_seq(conn) == 0


def test_seq_is_not_reused_after_the_newest_row_goes(conn):
    _file(conn, 0)
    newest = _file(conn, 1)
    seen = store.latest_file_seq(conn)
    conn.execute("DELETE FROM inbox WHERE id = ?", (newest["id"],))
    conn.commit()
    again = _file(conn, 2)
    assert store.latest_file_seq(conn) > seen
    assert [i["id"] for i in store.file_items_after(conn, seen)] == [again["id"]]


def test_file_first_line_is_the_first_line_of_the_reason(conn):
    item = _file(conn, reason="## The spec\n\nmore detail")
    assert item["first_line"] == "The spec"
    assert store.list_inbox(conn)[0]["first_line"] == "The spec"


def test_new_task_is_anchored(conn):
    t = store.create_task(conn, title="t", path="/p", what_to_check="w")
    assert t["commit_anchored"] is True
