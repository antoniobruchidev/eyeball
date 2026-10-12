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
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        assert store.get_task(conn, probe)["status"] == "pending"
    finally:
        conn.close()


def test_tester_preview_source_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    r = _dashboard(eyeball_dir, "tester-tok").get(f"/api/tasks/{probe}/preview/1")
    assert r.status_code == 404


def test_tester_preview_origin_of_a_probe_is_404(eyeball_dir, ids):
    _, probe = ids
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317, **TOKENS)
    assert _client(app, "tester-tok").get(f"/p/{probe}").status_code == 404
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
