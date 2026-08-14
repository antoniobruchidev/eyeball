import pytest
from fastapi.testclient import TestClient

from eyeball import config, preview_app, store


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def client(eyeball_dir):
    return TestClient(preview_app.create_preview_app(eyeball_dir, dashboard_port=7317))


@pytest.fixture
def task(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="t", path="(hosted preview)", what_to_check="w",
        html="<!doctype html><h1>version one</h1>",
    )
    conn.close()
    return t


def test_serves_the_stored_document(client, task):
    r = client.get(f"/p/{task['id']}")
    assert r.status_code == 200
    assert "version one" in r.text
    assert r.headers["content-type"].startswith("text/html")


def test_latest_wins_without_an_explicit_version(client, task, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    store.publish_preview(conn, task["id"], "<h1>version two</h1>")
    conn.close()
    assert "version two" in client.get(f"/p/{task['id']}").text
    assert "version one" in client.get(f"/p/{task['id']}/1").text


def test_unknown_task_is_404(client):
    assert client.get("/p/999").status_code == 404


def test_unknown_version_is_404(client, task):
    assert client.get(f"/p/{task['id']}/7").status_code == 404


def test_response_forbids_all_outbound_calls(client, task):
    # These two directives are the isolation guarantee. An isolation claim
    # nobody checks is an isolation claim that rots.
    csp = client.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "connect-src 'none'" in csp
    # form-action matters separately: a form POST is NOT covered by
    # connect-src, so without it an auto-submitting form is a live bypass.
    assert "form-action 'none'" in csp


def test_frame_ancestors_uses_the_configured_port(client, task):
    csp = client.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "http://localhost:7317" in csp
    assert "http://127.0.0.1:7317" in csp


def test_frame_ancestors_follows_a_changed_dashboard_port(eyeball_dir, task):
    other = TestClient(
        preview_app.create_preview_app(eyeball_dir, dashboard_port=9999)
    )
    csp = other.get(f"/p/{task['id']}").headers["content-security-policy"]
    assert "http://localhost:9999" in csp
    assert "7317" not in csp


def test_nosniff_is_set(client, task):
    assert client.get(f"/p/{task['id']}").headers["x-content-type-options"] == "nosniff"


def test_the_preview_app_exposes_no_api_routes(eyeball_dir):
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    assert not [p for p in paths if p.startswith("/api")]
    # Only the two preview routes, plus whatever FastAPI registers by default.
    assert {"/p/{task_id}", "/p/{task_id}/{version}"} <= paths
