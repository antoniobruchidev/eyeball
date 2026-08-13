from eyeball import store


def mk(conn, **kw):
    kw.setdefault("title", "t")
    kw.setdefault("path", "/p")
    kw.setdefault("what_to_check", "w")
    return store.create_task(conn, **kw)


def test_default_returns_failed_before_pending_and_hides_resolved(conn):
    pending = mk(conn, title="pending one")
    failed = mk(conn, title="failed one")
    passed = mk(conn, title="passed one")
    store.set_verdict(conn, failed["id"], "fail", note="broken", actor="human")
    store.set_verdict(conn, passed["id"], "pass", actor="human")

    titles = [t["title"] for t in store.list_tasks(conn)]
    assert titles == ["failed one", "pending one"]
    assert pending["id"] not in (None,)


def test_archived_excluded_unless_requested(conn):
    task = mk(conn, title="gone")
    store.archive_task(conn, task["id"], reason="feature removed")
    assert store.list_tasks(conn) == []
    assert [t["title"] for t in store.list_tasks(conn, status="archived")] == ["gone"]


def test_priority_then_age_ordering(conn):
    low = mk(conn, title="low", priority="low")
    high = mk(conn, title="high", priority="high")
    normal_old = mk(conn, title="normal old")
    normal_new = mk(conn, title="normal new")
    assert [t["title"] for t in store.list_tasks(conn)] == [
        "high", "normal old", "normal new", "low",
    ]
    assert low["priority"] == "low" and high["priority"] == "high"


def test_filter_by_feature(conn):
    mk(conn, title="a", feature="checkout")
    mk(conn, title="b", feature="search")
    assert [t["title"] for t in store.list_tasks(conn, feature="checkout")] == ["a"]


def test_filter_by_path_prefix(conn):
    mk(conn, title="a", path="/checkout/review")
    mk(conn, title="b", path="/cart")
    assert [t["title"] for t in store.list_tasks(conn, path_prefix="/checkout")] == ["a"]


def test_filter_by_file_prefix(conn):
    mk(conn, title="a", files=["src/checkout/Pay.tsx"])
    mk(conn, title="b", files=["src/search/Box.tsx"])
    mk(conn, title="c", files=[])
    got = [t["title"] for t in store.list_tasks(conn, file_prefix="src/checkout")]
    assert got == ["a"]


def test_status_accepts_a_list(conn):
    p = mk(conn, title="p")
    f = mk(conn, title="f")
    store.set_verdict(conn, f["id"], "fail", note="x", actor="human")
    got = {t["title"] for t in store.list_tasks(conn, status=["pending", "failed"])}
    assert got == {"p", "f"}
    assert p["status"] == "pending"


def test_path_prefix_escapes_underscore_wildcard(conn):
    mk(conn, title="exact", path="/a_b")
    mk(conn, title="leaks_if_unescaped", path="/axb")
    got = [t["title"] for t in store.list_tasks(conn, path_prefix="/a_b")]
    assert got == ["exact"]


def test_path_prefix_escapes_percent_wildcard(conn):
    mk(conn, title="exact", path="/100%")
    mk(conn, title="leaks_if_unescaped", path="/100pct")
    got = [t["title"] for t in store.list_tasks(conn, path_prefix="/100%")]
    assert got == ["exact"]
