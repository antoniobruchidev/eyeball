import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://localhost:7317"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


def _app(eyeball_dir, **kw):
    built = api.create_app(eyeball_dir, terminal=True, **kw)
    built.state.terminals.argv = ["/bin/sh"]
    return built


def _session(client):
    sid = client.post("/api/terminal/sessions", headers=DASHBOARD).json()["id"]
    return sid, client.app.state.terminals.get(sid)


def _post(client, sid, token, text="Hello.\n\n```\nls\n```"):
    return client.post(f"/api/terminal/sessions/{sid}/replies",
                       headers={"x-eyeball-reply-token": token}, json={"text": text})


def test_a_reply_with_the_right_token_is_stored_and_fetchable(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        r = _post(client, sid, session.reply_token)
        assert r.status_code == 200
        rid = r.json()["id"]
        got = client.get(f"/api/terminal/sessions/{sid}/replies/{rid}", headers=DASHBOARD).json()
        assert got["id"] == rid and got["markdown"].startswith("Hello.")
        assert [s["kind"] for s in got["segments"]] == ["speak", "code"]


def test_a_wrong_or_missing_token_is_refused(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert _post(client, sid, "wrong").status_code == 403
        assert client.post(f"/api/terminal/sessions/{sid}/replies", json={"text": "x"}).status_code == 403


def test_one_sessions_token_cannot_post_to_another(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        a, sa = _session(client)
        b, _ = _session(client)
        assert _post(client, b, sa.reply_token).status_code == 403


def test_unknown_session_is_404(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        assert _post(client, "nope", "x").status_code == 404


def test_too_large_and_empty(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _post(client, sid, session.reply_token, "x" * (256 * 1024 + 1)).status_code == 413
        r = _post(client, sid, session.reply_token, "   ")
        assert r.status_code == 204
        assert list(session.replies) == []


def test_a_malformed_body_is_400(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        r = client.post(f"/api/terminal/sessions/{sid}/replies",
                        headers={"x-eyeball-reply-token": session.reply_token}, json={"nope": 1})
        assert r.status_code == 400


def test_get_unknown_reply_is_404(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert client.get(f"/api/terminal/sessions/{sid}/replies/r_00000000", headers=DASHBOARD).status_code == 404


def test_get_needs_the_dashboard_header(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert client.get(f"/api/terminal/sessions/{sid}/replies/r_00000000").status_code == 403


def test_the_handler_checks_may_hear_replies(eyeball_dir, monkeypatch):
    monkeypatch.setattr(remoteauth, "may_hear_replies", lambda role: False)
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        rid = _post(client, sid, session.reply_token).json()["id"]
        assert client.get(f"/api/terminal/sessions/{sid}/replies/{rid}", headers=DASHBOARD).status_code == 403


def test_the_registry_gets_the_live_reply_base_url(eyeball_dir):
    app = _app(eyeball_dir, live_ports=(7317, 7318))
    assert app.state.terminals.reply_base_url == "http://127.0.0.1:7317"
    assert _app(eyeball_dir).state.terminals.reply_base_url is None


def _inbox(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.list_inbox(conn)
    finally:
        conn.close()


def test_a_reply_is_kept_in_the_inbox_with_the_same_id(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        rid = _post(client, sid, session.reply_token).json()["id"]
        assert [i["id"] for i in _inbox(eyeball_dir)] == [rid]


def test_with_buzz_off_the_reply_is_live_but_not_in_the_inbox(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert client.put("/api/config", headers=DASHBOARD, json={"buzz": False}).status_code == 200
        # attach arms a repaint timer, so it must run on the app's event loop
        viewer = client.portal.call(lambda: session.attach(80, 24, passive=True))
        r = _post(client, sid, session.reply_token)
        assert r.status_code == 200
        rid = r.json()["id"]
        assert _inbox(eyeball_dir) == []
        assert any(r["id"] == rid for r in session.replies)
        frames = []
        while not viewer.queue.empty():
            item = viewer.queue.get_nowait()
            if isinstance(item, str):
                frames.append(json.loads(item))
        assert any("reply" in f and f["reply"]["id"] == rid for f in frames)
        client.portal.call(session.detach, viewer)
