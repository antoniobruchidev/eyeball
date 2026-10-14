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


def test_frame_ancestors_covers_a_non_loopback_host(client, task):
    """`eyeball serve --host 0.0.0.0` is a supported way to run this.

    The dashboard is then browsed at http://192.168.1.5:7317 and frames
    http://192.168.1.5:7318/p/… — an embedding origin a hardcoded loopback
    pair does not list, so the browser refuses to render the frame and
    leaves a blank pane with nothing in any log.
    """
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "192.168.1.5:7318"}
    ).headers["content-security-policy"]
    assert "http://192.168.1.5:7317" in csp
    # The loopback pair stays, so nothing that worked before regresses.
    assert "http://localhost:7317" in csp
    assert "http://127.0.0.1:7317" in csp


def test_frame_ancestors_pairs_the_host_with_the_dashboard_port(client, task):
    # The preview port must never appear as an ancestor: the framing origin
    # is the dashboard, not this server.
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "dev.local:7318"}
    ).headers["content-security-policy"]
    ancestors = csp.split("frame-ancestors ")[1]
    assert "dev.local:7317" in ancestors
    assert "7318" not in ancestors


def test_frame_ancestors_does_not_repeat_a_loopback_host(client, task):
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "127.0.0.1:7318"}
    ).headers["content-security-policy"]
    ancestors = csp.split("frame-ancestors ")[1]
    assert ancestors.count("http://127.0.0.1:7317") == 1


def test_frame_ancestors_handles_a_bracketed_ipv6_host(client, task):
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "[::1]:7318"}
    ).headers["content-security-policy"]
    assert "http://[::1]:7317" in csp


@pytest.mark.parametrize("host", ["", "not a host", "a/b:1", "host:1:2"])
def test_a_malformed_host_falls_back_to_the_loopback_pair(client, task, host):
    # A broken directive would be worse than a narrow one: browsers drop the
    # whole thing and the pane goes blank for reasons nobody can see.
    csp = client.get(
        f"/p/{task['id']}", headers={"host": host}
    ).headers["content-security-policy"]
    ancestors = csp.split("frame-ancestors ")[1]
    assert ancestors == "http://localhost:7317 http://127.0.0.1:7317"


def test_a_framing_attacker_is_still_excluded(client, task):
    """The Host header is set by the browser from the URL it fetched, not by
    the page doing the framing — so an evil.com page framing the loopback
    preview URL still produces a loopback-only ancestor list."""
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "127.0.0.1:7318"}
    ).headers["content-security-policy"]
    assert "evil.com" not in csp


def test_nosniff_is_set(client, task):
    assert client.get(f"/p/{task['id']}").headers["x-content-type-options"] == "nosniff"


def test_the_preview_app_exposes_no_api_routes(eyeball_dir):
    app = preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    # An allowlist, not a "doesn't start with /api" blocklist: anything new
    # that shows up here — including FastAPI's own /openapi.json — has to be
    # deliberately added to this set by someone who thought about it.
    assert paths == {"/p/{task_id}", "/p/{task_id}/{version}", "/doc/{doc_id}"}


def test_openapi_route_is_disabled(client):
    # docs_url/redoc_url=None hide the UI but leave the raw schema route
    # live unless openapi_url is also disabled — and a machine-readable
    # enumeration of everything on this origin is exactly the kind of
    # listing route this app exists to not have.
    assert client.get("/openapi.json").status_code == 404


def test_404_response_carries_the_security_headers_too(client):
    # Headers must be stamped by the app, not opted into per-handler, so
    # that a 404 (or any future route) cannot ship unhardened.
    r = client.get("/p/999")
    assert r.status_code == 404
    assert "connect-src 'none'" in r.headers["content-security-policy"]
    assert "form-action 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_preview_app_lets_a_tester_cookie_through_and_redirects_a_wrong_one(eyeball_dir):
    from eyeball import remoteauth

    app = preview_app.create_preview_app(
        eyeball_dir, dashboard_port=7317,
        remote_token="owner-tok", tester_token="tester-tok",
    )
    tester = TestClient(app, follow_redirects=False)
    tester.cookies.set(remoteauth.COOKIE, "tester-tok")
    assert tester.get("/tasks/999/1").status_code == 404

    wrong = TestClient(app, follow_redirects=False)
    wrong.cookies.set(remoteauth.COOKIE, "nope")
    response = wrong.get("/tasks/999/1")
    assert response.status_code in (302, 303, 307)
    assert "/login" in response.headers["location"]


def test_frame_ancestors_include_the_https_dashboard(client, task):
    csp = client.get(
        f"/p/{task['id']}", headers={"host": "box.tail.ts.net:7318"}
    ).headers["content-security-policy"]
    ancestors = csp.split("frame-ancestors ")[1].split()
    assert "https://box.tail.ts.net:7317" in ancestors
    assert "http://box.tail.ts.net:7317" in ancestors
