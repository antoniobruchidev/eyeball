import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, preview_app, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
TOKENS = dict(remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok")
HTML = "<!doctype html><title>t</title>"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def conn(eyeball_dir):
    c = store.connect(config.db_path(eyeball_dir))
    yield c
    c.close()


@pytest.fixture
def ids(conn):
    """One shared check, one unshared check, one shared probe, one unshared probe."""
    shared = store.create_task(conn, title="s", path="/s", what_to_check="w", html=HTML)["id"]
    unshared = store.create_task(conn, title="u", path="/u", what_to_check="w", html=HTML)["id"]
    probe = store.create_task(conn, title="p", path="/p", what_to_check="w",
                              kind="probe", html=HTML)["id"]
    probe_unshared = store.create_task(conn, title="q", path="/q", what_to_check="w",
                                       kind="probe", html=HTML)["id"]
    store.set_shared(conn, [shared, probe], True)
    return {"shared": shared, "unshared": unshared, "probe": probe,
            "probe_unshared": probe_unshared}


def _client(app, token):
    c = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


def _dashboard(eyeball_dir, token, **kw):
    return _client(api.create_app(eyeball_dir, **TOKENS, **kw), token)


# -- store -------------------------------------------------------------------

def test_new_tasks_are_unshared(conn):
    task = store.create_task(conn, title="t", path="/t", what_to_check="w")
    assert task["shared"] is False
    assert task["shared_at"] is None


def test_set_shared_counts_rows_changed_and_ignores_unknown_ids(conn):
    a = store.create_task(conn, title="a", path="/a", what_to_check="w")["id"]
    b = store.create_task(conn, title="b", path="/b", what_to_check="w")["id"]
    assert store.set_shared(conn, [a, b, 9999], True) == 2
    assert store.set_shared(conn, [a], True) == 0  # already shared
    first = store.get_task(conn, a)["shared_at"]
    assert store.set_shared(conn, [a], True) == 0
    assert store.get_task(conn, a)["shared_at"] == first
    assert store.set_shared(conn, [a], False) == 1
    assert store.get_task(conn, a)["shared"] is False
    assert store.get_task(conn, b)["shared"] is True


def test_list_tasks_shared_only(conn, ids):
    got = {t["id"] for t in store.list_tasks(conn, shared_only=True)}
    assert got == {ids["shared"], ids["probe"]}
    got = {t["id"] for t in store.list_tasks(conn, shared_only=True, include_probes=False)}
    assert got == {ids["shared"]}
    assert len(store.list_tasks(conn)) == 4


def test_hidden_ids(conn, ids):
    every = list(ids.values()) + [9999]
    assert store.hidden_ids(conn, every, include_probes=True, shared_only=False) == set()
    assert store.hidden_ids(conn, every, include_probes=False, shared_only=False) == {
        ids["probe"], ids["probe_unshared"]}
    assert store.hidden_ids(conn, every, include_probes=True, shared_only=True) == {
        ids["unshared"], ids["probe_unshared"]}
    assert store.hidden_ids(conn, every, include_probes=False, shared_only=True) == {
        ids["unshared"], ids["probe"], ids["probe_unshared"]}


def test_change_token_ignores_unshared_tasks_for_shared_only(conn, ids):
    before = store.change_token(conn, shared_only=True)
    owner_before = store.change_token(conn)
    store.create_task(conn, title="n", path="/n", what_to_check="w")
    store.update_task(conn, ids["unshared"], title="edited")
    assert store.change_token(conn, shared_only=True) == before
    assert store.change_token(conn) != owner_before


def test_sharing_moves_the_shared_only_token(conn, ids):
    before = store.change_token(conn, shared_only=True)
    store.set_shared(conn, [ids["unshared"]], True)
    after = store.change_token(conn, shared_only=True)
    assert after != before
    store.set_shared(conn, [ids["unshared"]], False)
    assert store.change_token(conn, shared_only=True) != after


def test_reopen_update_and_new_preview_keep_shared(conn, ids):
    tid = ids["shared"]
    stamp = store.get_task(conn, tid)["shared_at"]
    store.set_verdict(conn, tid, "fail", "broken", actor=store.HUMAN)
    store.reopen_task(conn, tid, "fixed", html=HTML + "<p>v2</p>")
    store.update_task(conn, tid, title="renamed")
    task = store.get_task(conn, tid)
    assert task["shared"] is True and task["shared_at"] == stamp
    assert store.get_task(conn, ids["unshared"])["shared"] is False


# -- HTTP --------------------------------------------------------------------

def test_tester_sees_only_shared_tasks(eyeball_dir, ids):
    body = _dashboard(eyeball_dir, "tester-tok").get("/api/tasks").json()
    assert [t["id"] for t in body["tasks"]] == [ids["shared"]]
    assert body["tasks"][0]["shared"] is True
    assert body["counts"]["pending"] == 1


def test_probe_token_sees_only_shared_tasks(eyeball_dir, ids):
    body = _dashboard(eyeball_dir, "probe-tok").get("/api/tasks").json()
    assert {t["id"] for t in body["tasks"]} == {ids["shared"], ids["probe"]}
    assert body["counts"]["pending"] == 2


def test_owner_sees_everything(eyeball_dir, ids):
    body = _dashboard(eyeball_dir, "owner-tok").get("/api/tasks").json()
    assert {t["id"] for t in body["tasks"]} == set(ids.values())
    assert body["counts"]["pending"] == 4
    shared = {t["id"]: t["shared"] for t in body["tasks"]}
    assert shared[ids["shared"]] is True and shared[ids["unshared"]] is False


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_restricted_verdict_on_unshared_looks_missing(eyeball_dir, ids, conn, token):
    client = _dashboard(eyeball_dir, token)
    tid = ids["unshared"]
    hidden = client.post(f"/api/tasks/{tid}/verdict", json={"verdict": "pass"})
    missing = client.post("/api/tasks/9999/verdict", json={"verdict": "pass"})
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["detail"] == f"no eyeball task with id {tid}"
    assert store.get_task(conn, tid)["status"] == "pending"
    ok = client.post(f"/api/tasks/{ids['shared']}/verdict", json={"verdict": "pass"})
    assert ok.status_code == 200


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_restricted_preview_of_unshared_looks_missing(eyeball_dir, ids, token):
    client = _dashboard(eyeball_dir, token)
    hidden = client.get(f"/api/tasks/{ids['unshared']}/preview/1")
    missing = client.get("/api/tasks/9999/preview/1")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.text.replace(str(ids["unshared"]), "N") == \
        missing.text.replace("9999", "N")
    assert client.get(f"/api/tasks/{ids['shared']}/preview/1").status_code == 200


def test_preview_origin_hides_unshared_from_restricted(eyeball_dir, ids):
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317, **TOKENS)
    for token in ("tester-tok", "probe-tok"):
        hidden = _client(app, token).get(f"/p/{ids['unshared']}")
        missing = _client(app, token).get("/p/9999")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.text.replace(str(ids["unshared"]), "N") == \
            missing.text.replace("9999", "N")
        assert _client(app, token).get(f"/p/{ids['shared']}").status_code == 200
    assert _client(app, "owner-tok").get(f"/p/{ids['unshared']}").status_code == 200


def test_owner_shares_and_unshares_over_http(eyeball_dir, ids, conn):
    client = _dashboard(eyeball_dir, "owner-tok")
    r = client.post("/api/tasks/share", json={"ids": [ids["unshared"], 9999], "shared": True})
    assert r.status_code == 200 and r.json() == {"changed": 1}
    assert store.get_task(conn, ids["unshared"])["shared"] is True
    r = client.post("/api/tasks/share", json={"ids": [ids["unshared"]], "shared": False})
    assert r.json() == {"changed": 1}
    assert store.get_task(conn, ids["unshared"])["shared"] is False


@pytest.mark.parametrize("ids_body", [[], list(range(1, 1002))])
def test_share_refuses_empty_or_too_many_ids(eyeball_dir, ids_body):
    r = _dashboard(eyeball_dir, "owner-tok").post(
        "/api/tasks/share", json={"ids": ids_body, "shared": True})
    assert r.status_code == 400


def test_share_accepts_exactly_a_thousand(eyeball_dir):
    r = _dashboard(eyeball_dir, "owner-tok").post(
        "/api/tasks/share", json={"ids": list(range(1, 1001)), "shared": True})
    assert r.status_code == 200 and r.json() == {"changed": 0}


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_restricted_may_not_share(eyeball_dir, ids, conn, token):
    r = _dashboard(eyeball_dir, token).post(
        "/api/tasks/share", json={"ids": [ids["unshared"]], "shared": True})
    assert r.status_code == 403
    assert store.get_task(conn, ids["unshared"])["shared"] is False


class _BatchScreener:
    def __init__(self, ids):
        self.ids = ids

    def availability(self):
        return {"available": True, "reason": None}

    def status(self):
        return {"id": 1, "status": "running", "task_ids": self.ids,
                "done_ids": list(self.ids), "log_path": "/secret"}

    def fingerprint(self):
        return "quiet"


def test_screener_batch_view_hides_unshared(eyeball_dir, ids):
    fake = _BatchScreener([ids["shared"], ids["unshared"]])

    def view(token):
        return _dashboard(eyeball_dir, token, screener=fake).get("/api/screener").json()["batch"]

    assert view("tester-tok")["task_ids"] == [ids["shared"]]
    assert view("tester-tok")["done_ids"] == [ids["shared"]]
    assert view("probe-tok")["task_ids"] == [ids["shared"]]
    assert view("owner-tok")["task_ids"] == [ids["shared"], ids["unshared"]]


def test_tester_cannot_fetch_a_shot_of_an_unshared_task(eyeball_dir, conn):
    tid = store.create_task(conn, title="c", path="/c", what_to_check="w")["id"]
    batch = store.create_batch(conn, [tid])
    screening = store.record_screening(
        conn, batch_id=batch["id"], task_id=tid, verdict="looks_wrong",
        summary="s", findings=[{"text": "f", "screenshot": "shot.png"}],
    )
    store.finish_batch(conn, batch["id"], store.BATCH_FINISHED)
    sid = screening["id"]
    d = eyeball_dir / "screenings" / str(tid) / str(sid)
    d.mkdir(parents=True)
    (d / "shot.png").write_bytes(b"\x89PNG fake")
    url = f"/api/screenings/{sid}/shot/shot.png"
    for token in ("tester-tok", "probe-tok"):
        hidden = _dashboard(eyeball_dir, token).get(url)
        missing = _dashboard(eyeball_dir, token).get("/api/screenings/9999/shot/shot.png")
        assert hidden.status_code == missing.status_code == 404
        assert hidden.text.replace(str(sid), "N") == missing.text.replace("9999", "N")
    assert _dashboard(eyeball_dir, "owner-tok").get(url).status_code == 200
    store.set_shared(conn, [tid], True)
    assert _dashboard(eyeball_dir, "tester-tok").get(url).status_code == 200


def test_events_route_passes_shared_only_by_role(eyeball_dir, monkeypatch):
    seen = {}

    async def fake_stream(*args, **kwargs):
        seen.update(kwargs)
        return
        yield

    monkeypatch.setattr(api, "_event_stream", fake_stream)
    app = api.create_app(eyeball_dir, **TOKENS)
    for token, expected in (("tester-tok", True), ("probe-tok", True), ("owner-tok", False)):
        seen.clear()
        _client(app, token).get("/api/events")
        assert seen["shared_only"] is expected, token


_SOURCE_KEYS = {"files", "commit_sha", "branch", "commit_anchored"}


def test_tester_task_has_no_files_or_commit(eyeball_dir, conn, ids):
    tid = store.create_task(conn, title="f", path="/f", what_to_check="w", html=HTML,
                            files=["a.py"], branch="main", commit_sha="a" * 40)["id"]
    store.set_shared(conn, [tid], True)
    for token in ("tester-tok", "probe-tok"):
        c = _dashboard(eyeball_dir, token)
        task = next(t for t in c.get("/api/tasks").json()["tasks"] if t["id"] == tid)
        assert not _SOURCE_KEYS & task.keys()
    owner = _dashboard(eyeball_dir, "owner-tok")
    task = next(t for t in owner.get("/api/tasks").json()["tasks"] if t["id"] == tid)
    assert task["files"] == ["a.py"] and task["commit_sha"] == "a" * 40
    assert task["branch"] == "main"
    for token in ("tester-tok", "probe-tok"):
        c = _dashboard(eyeball_dir, token)
        verdict = c.post(f"/api/tasks/{tid}/verdict", json={"verdict": "pass"}).json()
        assert not _SOURCE_KEYS & verdict.keys()


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_tester_file_prefix_refused(eyeball_dir, ids, token):
    r = _dashboard(eyeball_dir, token).get("/api/tasks", params={"file_prefix": "src"})
    assert r.status_code == 403
    assert r.json()["detail"] == "filtering by file is for the owner only"
    owner = _dashboard(eyeball_dir, "owner-tok")
    assert owner.get("/api/tasks", params={"file_prefix": "src"}).status_code == 200
