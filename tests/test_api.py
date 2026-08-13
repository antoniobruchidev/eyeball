import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def client(eyeball_dir):
    return TestClient(api.create_app(eyeball_dir))


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="Cart badge", path="/cart", what_to_check="Badge updates live"
    )
    conn.close()
    return t


def test_list_returns_tasks_and_counts(client, task):
    body = client.get("/api/tasks").json()
    assert [t["title"] for t in body["tasks"]] == ["Cart badge"]
    assert body["counts"]["pending"] == 1


def test_list_forwards_filters(client, task):
    assert client.get("/api/tasks", params={"feature": "nope"}).json()["tasks"] == []


def test_pass_verdict(client, task):
    r = client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "pass"})
    assert r.status_code == 200
    assert r.json()["status"] == "passed"


def test_fail_verdict_records_note(client, task):
    r = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "fail", "note": "only updates after refresh"},
    )
    assert r.status_code == 200
    assert r.json()["note"] == "only updates after refresh"


def test_fail_without_note_is_400(client, task):
    r = client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "fail"})
    assert r.status_code == 400
    assert "note" in r.json()["detail"]


def test_verdict_on_missing_task_is_404(client):
    r = client.post("/api/tasks/999/verdict", json={"verdict": "pass"})
    assert r.status_code == 404


def test_archive_endpoint(client, task):
    r = client.post(f"/api/tasks/{task['id']}/archive", json={"reason": "removed"})
    assert r.status_code == 200
    assert r.json()["status"] == "archived"


def test_config_round_trip(client):
    assert client.get("/api/config").json()["port"] == 7317
    r = client.put("/api/config", json={"base_url": "http://localhost:5173"})
    assert r.status_code == 200
    assert client.get("/api/config").json()["base_url"] == "http://localhost:5173"
