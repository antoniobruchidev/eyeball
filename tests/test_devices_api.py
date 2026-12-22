"""The owner's device and token management routes."""

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store
from eyeball.devices import DeviceGate

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
OWNER_TOK = "owner-tok"
TESTER_TOK = "tester-tok"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "remote_token").write_text(OWNER_TOK + "\n")
    (d / "tester_token").write_text(TESTER_TOK + "\n")
    return d


@pytest.fixture
def gate(eyeball_dir):
    return DeviceGate(config.db_path(eyeball_dir))


@pytest.fixture
def app(eyeball_dir, gate):
    return api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK, devices=gate
    )


def _cookies(token, device=None):
    parts = [f"{remoteauth.COOKIE}={token}"]
    if device:
        parts.append(f"{remoteauth.DEVICE_COOKIE}={device}")
    return {"cookie": "; ".join(parts)}


def _client(app):
    return TestClient(app, headers=DASHBOARD, follow_redirects=False)


def test_no_gate_means_no_devices_route(eyeball_dir):
    with _client(api.create_app(eyeball_dir)) as c:
        r = c.get("/api/devices")
    assert r.status_code == 404 and r.json() == {"detail": "no remote access"}


def test_list_shows_a_pending_device_after_a_remote_request(app, gate, admit):
    with _client(app) as c:
        owner, _ = admit(c, gate, OWNER_TOK)
        c.get("/api/tasks", headers=_cookies(TESTER_TOK))  # a tester knocks
        body = c.get("/api/devices", headers=owner).json()
    assert {d["state"] for d in body["devices"]} == {"allowed", "pending"}
    assert body["returns"] == []
    assert body["tokens"] == {"owner": True, "tester": True, "probe": False}


def test_allow_deny_and_forget_change_the_list(app, gate, admit, unlock_header):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        c.get("/api/tasks", headers=_cookies(TESTER_TOK))
        pending = next(d for d in gate.list() if d["state"] == "pending")
        url = f"/api/devices/{pending['id']}"
        r = c.post(url + "/allow", json={"name": "  Lab tablet "}, headers=owner)
        assert r.status_code == 200
        assert r.json()["state"] == "allowed" and r.json()["name"] == "Lab tablet"
        r = c.post(url + "/deny", headers=owner)
        assert r.json()["state"] == "denied"
        assert c.delete(url, headers=owner).status_code == 204
        ids = [d["id"] for d in c.get("/api/devices", headers=owner).json()["devices"]]
    assert pending["id"] not in ids


def test_allow_unknown_is_404_and_blank_name_is_400(app, gate, admit, unlock_header):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        assert c.post("/api/devices/nope/allow", json={"name": "x"}, headers=owner).status_code == 404
        assert c.post("/api/devices/nope/deny", headers=owner).status_code == 404
        assert c.post(f"/api/devices/{own_id}/allow", json={"name": "  "}, headers=owner).status_code == 400
        assert c.post(f"/api/devices/{own_id}/allow", json={"name": "x" * 500}, headers=owner).status_code == 400


def test_rotate_gives_a_working_token_and_cuts_the_old_one(app, gate, admit, unlock_header):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        tester, _ = admit(c, gate, TESTER_TOK)
        r = c.post("/api/tokens/tester/rotate", headers=owner)
        assert r.status_code == 200
        body = r.json()
        assert body["kind"] == "tester" and body["token"] and body["token"] != TESTER_TOK
        # the old tester cookie is no longer a login at all
        assert c.get("/api/tasks", headers=tester).status_code in (303, 401)
        # the new token is a login (it meets the gate as a fresh, pending device)
        fresh = c.get("/api/tasks", headers=_cookies(body["token"]))
        assert fresh.status_code == 403 and fresh.json() == {"detail": "device_pending"}
        # only the tester's devices went; the owner's stays
        kinds = {d["kind"] for d in c.get("/api/devices", headers=owner).json()["devices"]}
        assert "owner" in kinds
        assert [d for d in gate.list() if d["kind"] == "tester" and d["state"] == "allowed"] == []


def test_rotating_the_owner_token_keeps_the_caller_and_forgets_the_rest(app, gate, eyeball_dir, admit, unlock_header):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        other, other_id = admit(c, gate, OWNER_TOK)
        closed = []
        gate.track(other_id, lambda: closed.append("other"))
        gate.track(own_id, lambda: closed.append("self"))
        r = c.post("/api/tokens/owner/rotate", headers=owner)
        assert r.status_code == 200
        new = r.json()["token"]
        assert new != OWNER_TOK
        cookie = r.headers["set-cookie"]
        sid = config.server_id(eyeball_dir)
        assert cookie == f"eyeball_remote_{sid}={new}; HttpOnly; SameSite=Lax; Path=/"
        # the caller's device is still allowed and the new cookie works
        device = owner["cookie"].split("eyeball_device=")[1]
        assert c.get("/api/tasks", headers=_cookies(new, device)).status_code == 200
        assert c.get("/api/tasks", headers=owner).status_code in (303, 401)
    assert [d["id"] for d in gate.list() if d["kind"] == "owner"] == [own_id]
    assert closed == ["other"]


def test_a_failing_forget_is_a_500(app, gate, monkeypatch, admit, unlock_header):
    def boom(kind, keep=None):
        raise RuntimeError("database is locked")

    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        monkeypatch.setattr(gate, "forget_kind", boom)
        c2 = TestClient(app, headers=DASHBOARD, follow_redirects=False,
                        raise_server_exceptions=False)
        r = c2.post("/api/tokens/tester/rotate", headers=owner)
    assert r.status_code == 500


def test_push_token_remembers_the_callers_device(app, gate, eyeball_dir, admit):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        r = c.post("/api/push/tokens", json={"token": "ExponentPushToken[abc]"}, headers=owner)
        assert r.status_code == 204
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        row = conn.execute("SELECT device_id FROM push_tokens").fetchone()
    finally:
        conn.close()
    assert row["device_id"] == own_id


def test_rotate_a_disabled_kind_is_409_and_unknown_is_400(app, gate, admit, unlock_header):
    with _client(app) as c:
        owner, own_id = admit(c, gate, OWNER_TOK)
        owner |= unlock_header(app, own_id)
        r = c.post("/api/tokens/probe/rotate", headers=owner)
        assert r.status_code == 409 and r.json() == {"detail": "that token is not on"}
        assert c.post("/api/tokens/bogus/rotate", headers=owner).status_code == 400


def test_rotate_without_remote_access_is_409(eyeball_dir):
    with _client(api.create_app(eyeball_dir, devices=None)) as c:
        assert c.post("/api/tokens/owner/rotate").status_code == 409


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/devices"),
    ("POST", "/api/devices/x/allow"),
    ("POST", "/api/devices/x/deny"),
    ("DELETE", "/api/devices/x"),
    ("POST", "/api/tokens/tester/rotate"),
])
def test_a_tester_device_is_refused_everywhere(app, gate, method, path, admit):
    with _client(app) as c:
        tester, _ = admit(c, gate, TESTER_TOK)
        r = c.request(method, path, headers=tester, json={"name": "x"} if "allow" in path else None)
    assert r.status_code == 403


class _Pusher:
    def __init__(self):
        self.kinds = []

    def notify(self, kind):
        self.kinds.append(kind)


def test_a_waiting_device_buzzes_only_while_the_switch_is_on(eyeball_dir, gate):
    pusher = _Pusher()
    app = api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, devices=gate, push_sender=pusher
    )
    with _client(app) as c:
        c.get("/api/tasks", headers=_cookies(OWNER_TOK))
        assert pusher.kinds == ["device"]
        config.save(eyeball_dir, {"buzz": False})
        gate.mint_pairing()  # unrelated; a second knock from a new device:
        c.cookies.clear()
        c.get("/api/tasks", headers=_cookies(OWNER_TOK))
    assert pusher.kinds == ["device"]
