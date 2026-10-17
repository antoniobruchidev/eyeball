import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, preview_app, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
TOKENS = dict(remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok")


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def ids(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        check = store.create_task(conn, title="c", path="/c", what_to_check="w")["id"]
        probe = store.create_task(
            conn, title="p", path="/p", what_to_check="w", kind="probe",
            html="<!doctype html><title>p</title>",
        )["id"]
        # Shared, so these tests isolate the probe rule from the sharing
        # rule (tests/test_sharing.py covers that one).
        store.set_shared(conn, [check, probe], True)
    finally:
        conn.close()
    return check, probe


def _client(app, token):
    c = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


def _dashboard(eyeball_dir, token, **kw):
    return _client(api.create_app(eyeball_dir, **TOKENS, **kw), token)


def test_tester_list_and_counts_leave_probes_out(eyeball_dir, ids):
    check, probe = ids
    body = _dashboard(eyeball_dir, "tester-tok").get("/api/tasks").json()
    assert [t["id"] for t in body["tasks"]] == [check]
    assert body["counts"]["pending"] == 1


@pytest.mark.parametrize("token", ["owner-tok", "probe-tok"])
def test_owner_and_probe_see_probes(eyeball_dir, ids, token):
    check, probe = ids
    body = _dashboard(eyeball_dir, token).get("/api/tasks").json()
    assert {t["id"] for t in body["tasks"]} == {check, probe}
    assert body["counts"]["pending"] == 2


def test_tester_verdict_on_a_probe_looks_like_a_missing_task(eyeball_dir, ids):
    _, probe = ids
    client = _dashboard(eyeball_dir, "tester-tok")
    hidden = client.post(f"/api/tasks/{probe}/verdict", json={"verdict": "pass"})
    missing = client.post("/api/tasks/9999/verdict", json={"verdict": "pass"})
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json()["detail"] == f"no eyeball task with id {probe}"
    assert hidden.json()["detail"].replace(str(probe), "N") == \
        missing.json()["detail"].replace("9999", "N")
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        assert store.get_task(conn, probe)["status"] == "pending"
    finally:
        conn.close()


def test_tester_preview_source_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    client = _dashboard(eyeball_dir, "tester-tok")
    r = client.get(f"/api/tasks/{probe}/preview/1")
    missing = client.get("/api/tasks/9999/preview/1")
    assert r.status_code == missing.status_code == 404
    assert r.text.replace(str(probe), "N") == missing.text.replace("9999", "N")


def test_tester_preview_origin_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317, **TOKENS)
    hidden = _client(app, "tester-tok").get(f"/p/{probe}")
    missing = _client(app, "tester-tok").get("/p/9999")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.text.replace(str(probe), "N") == missing.text.replace("9999", "N")
    assert _client(app, "probe-tok").get(f"/p/{probe}").status_code == 200


def test_probe_verdict_is_attributed(eyeball_dir, ids):
    _, probe = ids
    r = _dashboard(eyeball_dir, "probe-tok").post(
        f"/api/tasks/{probe}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["verdict_by"] == "probe"


class _NoScreener:
    def __init__(self):
        self.called = False

    def availability(self):
        return {"available": True, "reason": None}

    def status(self):
        return None

    def fingerprint(self):
        return "quiet"

    def start_batch(self, task_ids):
        self.called = True
        raise AssertionError("the screener must not be reached")


def test_screening_batch_with_a_probe_is_refused(eyeball_dir, ids):
    check, probe = ids
    fake = _NoScreener()
    r = _client(api.create_app(eyeball_dir, screener=fake), "unused").post(
        "/api/screenings", json={"task_ids": [check, probe]},
    )
    assert r.status_code == 400
    assert r.json()["detail"] == "probe tasks are run by a person, not the screener"
    assert not fake.called


def test_tester_event_stream_ignores_probes(eyeball_dir):
    db = config.db_path(eyeball_dir)

    async def run():
        gen = api._event_stream(db, poll_seconds=0.01, include_probes=False)
        try:
            first = await asyncio.wait_for(gen.__anext__(), 1)
            conn = store.connect(db)
            try:
                store.create_task(conn, title="p", path="/p", what_to_check="w",
                                  kind="probe", html="<!doctype html>")
            finally:
                conn.close()
            await asyncio.sleep(0.1)
            try:
                nxt = await asyncio.wait_for(gen.__anext__(), 0.2)
            except asyncio.TimeoutError:
                return first, None
            return first, nxt
        finally:
            await gen.aclose()

    first, nxt = asyncio.run(run())
    assert first.startswith("event: tasks")
    assert nxt is None or not nxt.startswith("event: tasks")


def _flipped_screening(eyeball_dir):
    """A screened check task that was later turned into a probe."""
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        tid = store.create_task(conn, title="c", path="/c", what_to_check="w")["id"]
        batch = store.create_batch(conn, [tid])
        screening = store.record_screening(
            conn, batch_id=batch["id"], task_id=tid, verdict="looks_wrong",
            summary="s", findings=[{"text": "f", "screenshot": "shot.png"}],
        )
        store.finish_batch(conn, batch["id"], store.BATCH_FINISHED)
        store.update_task(conn, tid, kind="probe")
        store.set_shared(conn, [tid], True)
    finally:
        conn.close()
    d = eyeball_dir / "screenings" / str(tid) / str(screening["id"])
    d.mkdir(parents=True)
    (d / "shot.png").write_bytes(b"\x89PNG fake")
    return tid, screening["id"]


def test_tester_cannot_fetch_a_shot_of_a_flipped_probe(eyeball_dir):
    _, sid = _flipped_screening(eyeball_dir)
    url = f"/api/screenings/{sid}/shot/shot.png"
    hidden = _dashboard(eyeball_dir, "tester-tok").get(url)
    missing = _dashboard(eyeball_dir, "tester-tok").get(
        "/api/screenings/9999/shot/shot.png")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.text.replace(str(sid), "N") == missing.text.replace("9999", "N")
    for token in ("owner-tok", "probe-tok"):
        assert _dashboard(eyeball_dir, token).get(url).status_code == 200


class _BatchScreener(_NoScreener):
    def __init__(self, ids):
        super().__init__()
        self.ids = ids

    def status(self):
        return {"id": 1, "status": "running", "task_ids": self.ids,
                "done_ids": self.ids[:1], "log_path": "/secret"}


def test_tester_screener_view_omits_probe_ids(eyeball_dir, ids):
    check, probe = ids
    fake = _BatchScreener([check, probe])
    def view(token):
        return _dashboard(eyeball_dir, token, screener=fake).get("/api/screener").json()["batch"]
    assert view("tester-tok")["task_ids"] == [check]
    assert view("probe-tok")["task_ids"] == [check, probe]
    fake.ids = [probe, check]
    assert view("tester-tok")["done_ids"] == []


def test_events_route_passes_include_probes_by_role(eyeball_dir, monkeypatch):
    seen = {}

    async def fake_stream(*args, **kwargs):
        seen["include_probes"] = kwargs.get("include_probes")
        return
        yield

    monkeypatch.setattr(api, "_event_stream", fake_stream)
    app = api.create_app(eyeball_dir, **TOKENS)
    for token, expected in (("tester-tok", False), ("probe-tok", True), ("owner-tok", True)):
        seen.clear()
        _client(app, token).get("/api/events")
        assert seen["include_probes"] is expected, token
