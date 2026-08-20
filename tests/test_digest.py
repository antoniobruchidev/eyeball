import typing

from eyeball import digest, store


def test_counts_are_zero_filled(conn):
    assert store.counts(conn) == {
        "pending": 0, "screened": 0, "passed": 0, "failed": 0, "archived": 0
    }


def test_counts_reflect_statuses(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")
    store.set_verdict(conn, b["id"], "fail", note="broken", actor="human")
    assert store.counts(conn)["pending"] == 1
    assert store.counts(conn)["failed"] == 1
    assert a["status"] == store.PENDING


def test_digest_is_empty_when_nothing_outstanding(conn):
    assert digest.render(conn) == ""


def test_digest_leads_with_the_summary_line(conn):
    store.create_task(conn, title="a", path="/a", what_to_check="w")
    assert digest.render(conn).splitlines()[0] == (
        "Eyeball: 0 FAILED awaiting fix, 1 pending review."
    )


def test_digest_lists_failed_tasks_with_their_notes(conn):
    t = store.create_task(
        conn, title="Cart badge live-updates", path="/cart", what_to_check="w"
    )
    store.set_verdict(
        conn, t["id"], "fail", note="badge only updates after refresh", actor="human"
    )
    out = digest.render(conn)
    assert f"#{t['id']} /cart" in out
    assert "Cart badge live-updates" in out
    assert "badge only updates after refresh" in out


def test_digest_truncates_a_long_queue(conn):
    for i in range(12):
        store.create_task(conn, title=f"t{i}", path="/p", what_to_check="w")
    out = digest.render(conn)
    assert "…and 2 more" in out


def test_render_annotation_resolves_cleanly():
    """`conn`'s annotation must be a real, resolvable name, not a dangling
    forward reference — get_type_hints is what a static type checker (and
    any runtime introspection) actually needs to succeed."""
    hints = typing.get_type_hints(digest.render)
    assert hints["conn"] is store.Connection


def test_digest_counts_screened(conn):
    t = store.create_task(conn, title="a", path="/a", what_to_check="w")
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE tasks SET status = 'screened' WHERE id = ?", (t["id"],))
    conn.commit()
    text = digest.render(conn)
    assert "1 pre-screened by Claude" in text
    assert "/a" in text  # screened is still outstanding
