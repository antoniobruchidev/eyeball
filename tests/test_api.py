import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, docsources, store


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


DASHBOARD = {api.DASHBOARD_HEADER: "1"}


@pytest.fixture
def client(eyeball_dir):
    return TestClient(api.create_app(eyeball_dir), headers=DASHBOARD)


@pytest.fixture
def drive_by(eyeball_dir):
    """A client that is not the dashboard: same server, no dashboard header."""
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


def test_pass_verdict_keeps_its_note(client, task):
    r = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "pass", "note": "looks right, spacing a bit tight"},
    )
    assert r.status_code == 200
    assert r.json()["note"] == "looks right, spacing a bit tight"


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


def test_verdict_without_the_dashboard_header_is_refused(drive_by, client, task):
    """Closes the drive-by: a POST carrying a Blob body of empty type sends
    no Content-Type, which is CORS-simple and needs no preflight, and FastAPI
    parses it as JSON. Any page open in the same browser could otherwise pass
    or archive tasks by enumerating ids."""
    r = drive_by.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "pass"})
    assert r.status_code == 403
    assert api.DASHBOARD_HEADER in r.json()["detail"]
    assert client.get("/api/tasks").json()["tasks"][0]["status"] == "pending"


def test_archive_without_the_dashboard_header_is_refused(drive_by, client, task):
    r = drive_by.post(f"/api/tasks/{task['id']}/archive", json={"reason": "drive-by"})
    assert r.status_code == 403
    assert client.get("/api/tasks").json()["tasks"][0]["status"] == "pending"


def test_config_round_trip(client):
    assert client.get("/api/config").json()["port"] == 7317
    r = client.put("/api/config", json={"base_url": "http://localhost:5173"})
    assert r.status_code == 200
    assert client.get("/api/config").json()["base_url"] == "http://localhost:5173"


def test_tasks_carry_preview_metadata(client, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    store.publish_preview(conn, t["id"], "<h1>two</h1>")
    conn.close()

    body = client.get("/api/tasks").json()
    hosted = [x for x in body["tasks"] if x["id"] == t["id"]][0]
    assert [p["version"] for p in hosted["previews"]] == [1, 2]
    # The document itself must never ride along in the list payload.
    assert "html" not in hosted["previews"][0]


def test_tasks_without_previews_get_an_empty_list(client, task):
    body = client.get("/api/tasks").json()
    plain = [x for x in body["tasks"] if x["id"] == task["id"]][0]
    assert plain["previews"] == []


def test_config_exposes_the_preview_port(client):
    assert client.get("/api/config").json()["preview_port"] == 7318


def test_preview_source_returns_the_right_version(client, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    store.publish_preview(conn, t["id"], "<h1>two</h1>")
    conn.close()

    r1 = client.get(f"/api/tasks/{t['id']}/preview/1")
    assert r1.status_code == 200
    assert r1.text == "<h1>one</h1>"

    r2 = client.get(f"/api/tasks/{t['id']}/preview/2")
    assert r2.status_code == 200
    assert r2.text == "<h1>two</h1>"


def test_preview_source_is_hardened(client, eyeball_dir):
    """Agent-authored bytes on the protected origin get the cheap mitigations.

    The header guard already stops a browser being navigated here, and
    text/plain is not sniffed into HTML — but this is the one route in the
    design where agent HTML touches the dashboard's own origin, so it does
    not rely on that alone.
    """
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<script>alert(1)</script>",
    )
    conn.close()

    r = client.get(f"/api/tasks/{t['id']}/preview/1")
    assert r.headers["x-content-type-options"] == "nosniff"
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "sandbox" in csp
    assert r.headers["content-type"].startswith("text/plain")


def test_nosniff_is_stamped_app_wide(client, task):
    # App-wide, not per-handler: opt-in hardening is what let the Source
    # route ship without it in the first place.
    assert client.get("/api/tasks").headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/config").headers["x-content-type-options"] == "nosniff"


def test_nosniff_is_stamped_on_an_error_response(drive_by, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    conn.close()
    r = drive_by.get(f"/api/tasks/{t['id']}/preview/1")
    assert r.status_code == 403
    assert r.headers["x-content-type-options"] == "nosniff"


def test_preview_source_unknown_task_is_404(client):
    assert client.get("/api/tasks/999/preview/1").status_code == 404


def test_preview_source_unknown_version_is_404(client, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    conn.close()
    assert client.get(f"/api/tasks/{t['id']}/preview/7").status_code == 404


def test_preview_source_without_the_dashboard_header_is_refused(
    drive_by, eyeball_dir
):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    conn.close()
    r = drive_by.get(f"/api/tasks/{t['id']}/preview/1")
    assert r.status_code == 403
    assert api.DASHBOARD_HEADER in r.json()["detail"]


def test_verdict_pins_the_version_the_dashboard_was_showing(client, eyeball_dir):
    """The dashboard sends the version on screen; the pin must follow it.

    Without this the human can select v1 in the version bar, press `p`, and
    have the record say they passed v2 — a version they never looked at.
    """
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    store.publish_preview(conn, t["id"], "<h1>two</h1>")
    v1_id = store.get_preview(conn, t["id"], 1)["id"]
    conn.close()

    r = client.post(
        f"/api/tasks/{t['id']}/verdict",
        json={"verdict": "pass", "preview_version": 1},
    )
    assert r.status_code == 200
    assert r.json()["verdict_preview_id"] == v1_id


def test_verdict_with_an_unknown_version_is_404_and_changes_nothing(
    client, eyeball_dir
):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    conn.close()

    r = client.post(
        f"/api/tasks/{t['id']}/verdict",
        json={"verdict": "pass", "preview_version": 9},
    )
    assert r.status_code == 404
    listed = [x for x in client.get("/api/tasks").json()["tasks"] if x["id"] == t["id"]]
    assert listed[0]["status"] == "pending"


def test_verdict_without_a_version_still_pins_the_latest(client, eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    t = store.create_task(
        conn, title="hosted", path="(hosted preview)", what_to_check="w",
        html="<h1>one</h1>",
    )
    store.publish_preview(conn, t["id"], "<h1>two</h1>")
    v2_id = store.get_preview(conn, t["id"], 2)["id"]
    conn.close()

    r = client.post(f"/api/tasks/{t['id']}/verdict", json={"verdict": "pass"})
    assert r.json()["verdict_preview_id"] == v2_id


def test_preview_port_round_trip(client):
    """PUT a different preview_port, GET and assert it comes back changed.
    Also assert merge behavior: writing only preview_port leaves other fields untouched."""
    # Set base_url first
    client.put("/api/config", json={"base_url": "http://localhost:5173"})
    initial = client.get("/api/config").json()
    assert initial["base_url"] == "http://localhost:5173"
    assert initial["port"] == 7317
    assert initial["preview_port"] == 7318

    # Write only preview_port
    r = client.put("/api/config", json={"preview_port": 9999})
    assert r.status_code == 200

    # Verify preview_port changed and other fields were preserved
    updated = client.get("/api/config").json()
    assert updated["preview_port"] == 9999
    assert updated["base_url"] == "http://localhost:5173"  # unchanged
    assert updated["port"] == 7317  # unchanged


def test_docs_listing_is_guarded(eyeball_dir, drive_by):
    assert drive_by.get("/api/docs").status_code == 403


def test_docs_listing_never_leaks_paths(eyeball_dir, tmp_path, client):
    (eyeball_dir.parent / "CLAUDE.md").write_text("# rules")
    body = client.get("/api/docs").json()
    assert body["groups"], "expected the repo group"
    for group in body["groups"]:
        for doc in group["docs"]:
            assert "path" not in doc
            assert set(doc) == {"id", "kind", "title", "description", "mtime"}


def test_docs_listing_200s_despite_one_invalid_utf8_memory_file(eyeball_dir, tmp_path):
    home = tmp_path / "home"
    mem = docsources.memory_dir(eyeball_dir.parent, home=home)
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("# index")
    (mem / "bad.md").write_bytes(b"\xff not valid utf-8")
    client = TestClient(api.create_app(eyeball_dir, home=home), headers=DASHBOARD)
    r = client.get("/api/docs")
    assert r.status_code == 200
    titles = {d["title"] for g in r.json()["groups"] for d in g["docs"]}
    assert "bad" in titles


def test_config_reports_and_saves_roles(client):
    assert client.get("/api/config").json()["roles"] == []
    r = client.put("/api/config", json={"roles": ["guest", "admin"]})
    assert r.status_code == 200
    assert r.json()["roles"] == ["guest", "admin"]
    assert client.get("/api/config").json()["roles"] == ["guest", "admin"]


def test_config_refuses_roles_that_differ_only_by_case(client):
    r = client.put("/api/config", json={"roles": ["admin", "Admin"]})
    assert r.status_code == 400
    assert "declared twice" in r.json()["detail"]


def test_an_empty_roles_list_switches_roles_off(client):
    client.put("/api/config", json={"roles": ["guest"]})
    client.put("/api/config", json={"roles": []})
    assert client.get("/api/config").json()["roles"] == []


def test_config_reports_server_id_and_project(client, eyeball_dir):
    body = client.get("/api/config").json()
    assert body["server_id"] == config.server_id(eyeball_dir)
    assert body["project"] == eyeball_dir.parent.name


def test_put_config_round_trips_budget(client):
    r = client.put("/api/config", json={"commands_budget_mb": 256})
    assert r.status_code == 200
    assert client.get("/api/config").json()["commands_budget_mb"] == 256
    assert client.put("/api/config", json={"commands_budget_mb": 1}).status_code == 400
