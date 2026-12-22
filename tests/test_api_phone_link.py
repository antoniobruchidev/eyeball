import pytest
from fastapi.testclient import TestClient

from eyeball import api, cli, config, store, termlock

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
        assert r.status_code == 409 and "--host tailscale" in r.json()["detail"]
        assert r.headers["cache-control"] == "no-store"


def test_link_carries_owner_token_and_hosts_in_order(eyeball_dir, unlock_header):
    (eyeball_dir / "config.json").write_text(
        '{"tls_cert": "/x/devbox.tail1.ts.net.crt", "tls_key": "/x/k"}'
    )
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="https://192.168.1.5:7400") as c:
        body = c.get(
            "/api/phone-link", headers={**OWNER, **unlock_header(app)}
        ).json()
    assert body["token"] == TOKEN and body["port"] == 7400 and body["secure"] is True
    assert body["hosts"][:2] == ["192.168.1.5", "devbox.tail1.ts.net"]


def test_loopback_host_name_is_not_offered(eyeball_dir, unlock_header):
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="http://localhost:7400") as c:
        body = c.get(
            "/api/phone-link", headers={**OWNER, **unlock_header(app)}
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


OWNER = {**DASHBOARD, "cookie": "eyeball_remote=" + TOKEN}


@pytest.fixture
def local_ips(monkeypatch):
    """Pin what the machine's own addresses look like."""
    monkeypatch.setattr(
        api, "_local_ipv4_addresses", lambda: ["100.64.0.7", "192.168.1.5"], raising=False
    )
    monkeypatch.setattr(api.socket, "gethostname", lambda: "devbox")


def test_tls_server_read_over_loopback_is_secure(eyeball_dir, local_ips):
    # In TLS mode the owned window reads the dashboard over plain http on
    # 127.0.0.1, while every host handed to the phone only speaks https.
    app = api.create_app(
        eyeball_dir,
        remote_token=TOKEN,
        live_ports=(7400, 7401),
        tls_cert="/x/devbox.tail1.ts.net.crt",
        terminal=True,
        bind_host="0.0.0.0",
        allowed_hosts=["devbox.tail1.ts.net"],
    )
    with TestClient(app, base_url=LOOPBACK_URL, client=("127.0.0.1", 1)) as c:
        body = c.get("/api/phone-link", headers=OWNER).json()
    assert body["secure"] is True
    assert body["hosts"][0] == "devbox.tail1.ts.net"


def test_terminal_app_offers_only_hosts_the_guard_accepts(eyeball_dir, local_ips):
    app = api.create_app(
        eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401),
        terminal=True, bind_host="0.0.0.0",
    )
    with TestClient(app, base_url=LOOPBACK_URL, client=("127.0.0.1", 1)) as c:
        body = c.get("/api/phone-link", headers=OWNER).json()
    assert "devbox" not in body["hosts"]
    assert "100.64.0.7" in body["hosts"]
    with TestClient(app, base_url=LOOPBACK_URL) as c:
        for h in body["hosts"]:
            assert c.get("/api/config", headers={**OWNER, "host": f"{h}:7400"}).status_code != 421


@pytest.mark.parametrize("address,hosts", [
    ("100.64.0.9", ["my-box.example.ts.net", "100.64.0.9"]),
    (None, ["my-box.example.ts.net"]),
])
def test_on_tailscale_only_its_name_and_address_are_offered(
    eyeball_dir, local_ips, monkeypatch, address, hosts
):
    monkeypatch.setattr(cli, "tailscale_address", lambda: address)
    app = api.create_app(
        eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401), host_guard=True,
        bind_host="tailscale", allowed_hosts=["my-box.example.ts.net"],
    )
    with TestClient(app, base_url=LOOPBACK_URL, client=("127.0.0.1", 1)) as c:
        assert c.get("/api/phone-link", headers=OWNER).json()["hosts"] == hosts


def test_the_host_value_tailscale_is_not_a_name_to_answer_to():
    names = api._guard_names("tailscale", ["my-box.example.ts.net"])
    assert "my-box.example.ts.net" in names and "tailscale" not in names


def test_terminal_app_keeps_an_allowed_request_host_first(eyeball_dir, local_ips, tmp_path):
    # A remote read: with the terminal on, Connect phone needs an unlock.
    lock = termlock.TerminalLock(tmp_path / "cfg", "srv")
    lock.password.set("correct horse")
    unlock = lock.book.issue(lock.key("_remote"))  # no device gate here
    app = api.create_app(
        eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401),
        terminal=True, terminal_lock=lock, bind_host="0.0.0.0", allowed_hosts=["box.ts.net"],
    )
    with TestClient(app, base_url="http://box.ts.net:7400") as c:
        body = c.get("/api/phone-link", headers={**OWNER, api.UNLOCK_HEADER: unlock}).json()
    assert body["hosts"][0] == "box.ts.net"
    assert "devbox" not in body["hosts"]


def test_wildcard_address_is_never_offered(eyeball_dir, local_ips, unlock_header):
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="http://0.0.0.0:7400") as c:
        body = c.get("/api/phone-link", headers={**OWNER, **unlock_header(app)}).json()
    assert "0.0.0.0" not in body["hosts"] and "::" not in body["hosts"]
    # without a guard, today's behaviour: the machine name is still offered
    assert "devbox" in body["hosts"] and "192.168.1.5" in body["hosts"]


def test_cert_name_without_crt_suffix_is_skipped(eyeball_dir, local_ips, unlock_header):
    app = api.create_app(
        eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401), tls_cert="/x/server.pem"
    )
    with TestClient(app, base_url=LOOPBACK_URL) as c:
        body = c.get("/api/phone-link", headers={**OWNER, **unlock_header(app)}).json()
    assert "server.pem" not in body["hosts"]


def test_local_ipv4_addresses_skip_loopback_and_link_local():
    for a in api._local_ipv4_addresses():
        ip = api.ipaddress.ip_address(a)
        assert ip.version == 4 and not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)


def test_phone_link_carries_pair_code(eyeball_dir, unlock_header):
    from eyeball.devices import DeviceGate

    gate = DeviceGate(config.db_path(eyeball_dir))
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401), devices=gate)
    with TestClient(app, base_url=LOOPBACK_URL) as c:
        # the dashboard's own device must be let in before it can ask
        secret = c.get("/api/tasks", headers=OWNER).headers["x-eyeball-device"]
        device_id = gate.list()[0]["id"]
        gate.allow(device_id, "Dashboard")
        mine = {**DASHBOARD, "cookie": OWNER["cookie"] + "; eyeball_device=" + secret,
                **unlock_header(app, device_id)}
        code = c.get("/api/phone-link", headers=mine).json()["pair"]
        assert code
        # the code lets a new owner device in on its first request, no waiting
        r = c.get("/api/tasks", headers={**OWNER, "x-eyeball-pair": code})
        assert r.status_code == 200 and r.headers["x-eyeball-device"]
        assert sorted(d["state"] for d in gate.list()) == ["allowed", "allowed"]


def test_phone_link_has_no_pair_code_without_a_gate(eyeball_dir, unlock_header):
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url=LOOPBACK_URL) as c:
        r = c.get("/api/phone-link", headers={**OWNER, **unlock_header(app)})
    body = r.json()
    assert r.headers["cache-control"] == "no-store"
    assert body["token"] == TOKEN and "pair" not in body


def test_pair_all_refused_to_remote_owner(eyeball_dir, monkeypatch):
    from eyeball import hostservers

    monkeypatch.setattr(hostservers, "live", lambda: [])
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url="https://192.168.1.5:7400") as c:
        r = c.get("/api/phone-link/all", headers=OWNER)
    assert r.status_code == 403
    assert r.json()["detail"] == "pair-all is only available on this machine"


def test_pair_all_requires_the_dashboard_header(eyeball_dir, monkeypatch):
    from eyeball import hostservers

    monkeypatch.setattr(hostservers, "live", lambda: [])
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        assert c.get("/api/phone-link/all").status_code == 403


def test_pair_all_on_loopback_uses_registry(eyeball_dir, monkeypatch):
    from eyeball import hostservers, pairall

    monkeypatch.setattr(
        hostservers, "live",
        lambda: [hostservers.Entry("alpha", 7400, 1), hostservers.Entry("beta", 7402, 2)],
    )
    replies = {
        7400: (200, {"hosts": ["devbox.ts.net"], "port": 7400, "secure": True,
                     "token": "TA", "pair": "PA"}),
        7402: (409, {"detail": "loopback"}),
    }
    monkeypatch.setattr(pairall, "loopback_fetch", lambda port: replies[port])
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        r = c.get("/api/phone-link/all", headers=DASHBOARD)
    assert r.status_code == 200
    body = r.json()
    assert r.headers["cache-control"] == "no-store"
    assert body["host"] == "devbox.ts.net"
    assert [s["repo"] for s in body["servers"]] == ["alpha"]
    assert body["skipped"] == [
        {"repo": "beta", "port": 7402, "reason": "listens on this machine only"}
    ]
    assert body["link"].startswith("eyeball://connect?host=devbox.ts.net&all=")


def test_pair_all_without_common_host_has_no_link(eyeball_dir, monkeypatch):
    from eyeball import hostservers, pairall

    monkeypatch.setattr(hostservers, "live", lambda: [hostservers.Entry("a", 7400, 1)])
    monkeypatch.setattr(
        pairall, "loopback_fetch",
        lambda port: (200, {"hosts": [], "port": 7400, "secure": False,
                            "token": "T", "pair": "P"}),
    )
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        body = c.get("/api/phone-link/all?host=", headers=DASHBOARD).json()
    assert body["host"] is None and "link" not in body
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        body = c.get("/api/phone-link/all?host=box.lan", headers=DASHBOARD).json()
    assert body["host"] == "box.lan" and "link" in body


def test_pair_all_allowed_on_loopback_with_a_remote_layer(eyeball_dir, monkeypatch):
    # The remote layer is installed, but a loopback caller is not remote.
    from eyeball import hostservers, pairall

    monkeypatch.setattr(hostservers, "live", lambda: [hostservers.Entry("alpha", 7400, 1)])
    monkeypatch.setattr(
        pairall, "loopback_fetch",
        lambda port: (200, {"hosts": ["devbox.ts.net"], "port": 7400, "secure": True,
                            "token": "TA", "pair": "PA"}),
    )
    app = api.create_app(eyeball_dir, remote_token=TOKEN, live_ports=(7400, 7401))
    with TestClient(app, base_url=LOOPBACK_URL, client=("127.0.0.1", 1)) as c:
        r = c.get("/api/phone-link/all", headers=DASHBOARD)
    assert r.status_code == 200
    body = r.json()
    assert [s["repo"] for s in body["servers"]] == ["alpha"]
    assert body["skipped"] == []
    assert body["link"].startswith("eyeball://connect?host=devbox.ts.net&all=")
