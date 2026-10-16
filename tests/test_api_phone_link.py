import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://127.0.0.1:7400"
TOKEN = "T" * 43


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


def test_loopback_only_server_refuses_with_a_reason(eyeball_dir):
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        r = c.get("/api/phone-link", headers=DASHBOARD)
        assert r.status_code == 409 and "0.0.0.0" in r.json()["detail"]


def test_link_carries_owner_token_and_hosts_in_order(eyeball_dir):
    (eyeball_dir / "config.json").write_text(
        '{"tls_cert": "/x/devbox.tail1.ts.net.crt", "tls_key": "/x/k"}'
    )
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="https://192.168.1.5:7400") as c:
        body = c.get(
            "/api/phone-link", headers={**DASHBOARD, "cookie": "eyeball_remote=" + TOKEN}
        ).json()
    assert body["token"] == TOKEN and body["port"] == 7400 and body["secure"] is True
    assert body["hosts"][:2] == ["192.168.1.5", "devbox.tail1.ts.net"]


def test_loopback_host_name_is_not_offered(eyeball_dir):
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="http://localhost:7400") as c:
        body = c.get(
            "/api/phone-link", headers={**DASHBOARD, "cookie": "eyeball_remote=" + TOKEN}
        ).json()
    assert "localhost" not in body["hosts"] and body["secure"] is False


def test_tester_cannot_read_the_phone_link(eyeball_dir):
    app = api.create_app(
        eyeball_dir, remote_token=TOKEN, tester_token="U" * 43, live_ports=(7400, 7401)
    )
    with TestClient(app, base_url="https://192.168.1.5:7400") as c:
        r = c.get(
            "/api/phone-link", headers={**DASHBOARD, "cookie": "eyeball_remote=" + "U" * 43}
        )
    assert r.status_code == 403
