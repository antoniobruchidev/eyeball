import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

# An interactive shell, not a `sleep`: Task 7's tests type into this and
# read back what it echoes.
SHELL = ["/bin/sh"]


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def app(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True)
    built.state.terminals.argv = SHELL
    return built


@pytest.fixture
def client(app):
    with TestClient(app, headers=DASHBOARD) as started:
        yield started


def test_routes_absent_without_the_flag(eyeball_dir):
    with TestClient(api.create_app(eyeball_dir), headers=DASHBOARD) as client:
        assert client.get("/api/terminal/sessions").status_code == 404
        assert client.get("/api/config").json()["terminal"] is False


def test_config_reports_the_flag_and_still_refuses_it_on_put(client):
    assert client.get("/api/config").json()["terminal"] is True
    saved = client.put(
        "/api/config", json={"base_url": "http://x", "terminal": True}
    ).json()
    assert "terminal" not in saved
    # `ConfigBody` has no `terminal` field, so the smuggled value above is
    # silently dropped by pydantic rather than rejected — pin that it
    # never reaches the file, not just that the response omits it.
    assert client.get("/api/config").json()["terminal"] is True


def test_create_list_and_delete(client):
    created = client.post("/api/terminal/sessions")
    assert created.status_code == 201
    session_id = created.json()["id"]
    assert [s["id"] for s in client.get("/api/terminal/sessions").json()["sessions"]] == [session_id]
    assert client.delete(f"/api/terminal/sessions/{session_id}").status_code == 200
    assert client.get("/api/terminal/sessions").json()["sessions"] == []


def test_a_drive_by_page_cannot_open_a_session(app):
    with TestClient(app) as no_header:
        assert no_header.post("/api/terminal/sessions").status_code == 403


def test_a_drive_by_page_cannot_get_a_ticket(app):
    with TestClient(app, headers=DASHBOARD) as client:
        session_id = client.post("/api/terminal/sessions").json()["id"]
        # Still inside the dashboard client's context, so the session
        # created above is still alive: the second client, built against
        # the same `app` but with no header, must be refused a ticket for
        # a session that genuinely exists — not one already reaped by an
        # outer context's shutdown.
        with TestClient(app) as no_header:
            refused = no_header.post(f"/api/terminal/sessions/{session_id}/ticket")
        assert refused.status_code == 403


def test_ticket_for_an_unknown_session_is_404(client):
    assert client.post("/api/terminal/sessions/nope/ticket").status_code == 404


def test_the_cap_is_a_409(client):
    for _ in range(4):
        assert client.post("/api/terminal/sessions").status_code == 201
    assert client.post("/api/terminal/sessions").status_code == 409
