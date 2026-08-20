import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store
from eyeball.errors import Conflict


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


DASHBOARD = {api.DASHBOARD_HEADER: "1"}


class FakeScreener:
    def __init__(self, eyeball_dir):
        self.eyeball_dir = eyeball_dir
        self.started_with = None

    def availability(self):
        return {"available": True, "reason": None}

    def status(self):
        return None

    def fingerprint(self):
        return "quiet"

    def start_batch(self, task_ids):
        self.started_with = task_ids
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            return store.create_batch(conn, task_ids)
        finally:
            conn.close()


@pytest.fixture
def fake(eyeball_dir):
    return FakeScreener(eyeball_dir)


@pytest.fixture
def client(eyeball_dir, fake):
    return TestClient(
        api.create_app(eyeball_dir, screener=fake), headers=DASHBOARD
    )


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.create_task(
            conn, title="Cart badge", path="/cart", what_to_check="w"
        )
    finally:
        conn.close()


def test_screener_status_route(client):
    body = client.get("/api/screener").json()
    assert body["available"] is True
    assert body["batch"] is None


def test_dispatch_is_202_and_reaches_the_screener(client, fake, task):
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 202
    assert fake.started_with == [task["id"]]
    assert r.json()["status"] == "running"


def test_dispatch_without_the_header_is_403(eyeball_dir, fake, task):
    bare = TestClient(api.create_app(eyeball_dir, screener=fake))
    r = bare.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 403


def test_second_batch_is_409(client, task):
    client.post("/api/screenings", json={"task_ids": [task["id"]]})
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 409


def test_non_pending_ids_are_400(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        store.set_verdict(conn, task["id"], "pass", actor="human")
    finally:
        conn.close()
    r = client.post("/api/screenings", json={"task_ids": [task["id"]]})
    assert r.status_code == 400


def test_tasks_carry_their_screenings(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="overlap",
        )
    finally:
        conn.close()
    listed = client.get("/api/tasks").json()["tasks"]
    assert listed[0]["screenings"][0]["verdict"] == "looks_wrong"


def test_shot_route_serves_the_evidence_file(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        screening = store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s",
            findings=[{"text": "f", "screenshot": "shot.png"}],
        )
    finally:
        conn.close()
    shot_dir = (eyeball_dir / "screenings" / str(task["id"])
                / str(screening["id"]))
    shot_dir.mkdir(parents=True)
    (shot_dir / "shot.png").write_bytes(b"\x89PNG fake")
    r = client.get(f"/api/screenings/{screening['id']}/shot/shot.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_create_app_recovers_a_stale_running_batch_on_self_construction(
    eyeball_dir, task
):
    """C1: create_app's own self-constructed Screener (the `screener is
    None` branch — real serve without an injected fake) must settle a
    batch left `running` by a previous, now-dead process, mirroring how
    the same branch calls supervisor.adopt(). Otherwise every dispatch
    against a fresh process 409s forever after a crash."""
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        store.create_batch(conn, [task["id"]])
    finally:
        conn.close()

    app = api.create_app(eyeball_dir)
    body = app.state.screener.status()
    assert body is None or body.get("status") != "running"

    conn = store.connect(config.db_path(eyeball_dir))
    try:
        reports = store.screenings_for(conn, [task["id"]])[task["id"]]
        assert reports[0]["verdict"] == "could_not_check"
        batches = conn.execute(
            "SELECT status FROM screening_batches"
        ).fetchall()
        assert all(row["status"] != "running" for row in batches)
    finally:
        conn.close()

    # The wedge store.create_batch enforces (409 while a batch is
    # `running`) is gone — a fresh batch on the same task starts cleanly.
    # (Not driven through /api/screenings here: that would hand dispatch
    # to app.state.screener's real, unstubbed claude_cmd and actually try
    # to spawn a live `claude` process, which this suite must never do.)
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        fresh = store.create_batch(conn, [task["id"]])
        assert fresh["status"] == "running"
    finally:
        conn.close()


def test_shot_names_cannot_traverse(client, eyeball_dir, task):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        batch = store.create_batch(conn, [task["id"]])
        screening = store.record_screening(
            conn, batch_id=batch["id"], task_id=task["id"],
            verdict="looks_wrong", summary="s",
        )
    finally:
        conn.close()
    r = client.get(
        f"/api/screenings/{screening['id']}/shot/..%2F..%2F..%2Fdb.sqlite"
    )
    assert r.status_code in (400, 404)
