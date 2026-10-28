"""Two servers on one host name must not overwrite each other's cookies.

Browsers scope cookies by host, not port, so every dashboard on
`box.tailnet.ts.net` shares one jar. Each server names its cookies after
its own server id; the bare names stay readable for the phone app, which
writes its cookie header by hand.
"""

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store
from eyeball.devices import DeviceGate

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
TOKEN = "owner-tok"


def _server(tmp_path, name):
    d = tmp_path / name / ".eyeball"
    d.mkdir(parents=True)
    store.init_db(config.db_path(d))
    gate = DeviceGate(config.db_path(d))
    app = api.create_app(d, remote_token=TOKEN + name, devices=gate)
    return d, gate, TestClient(app, headers=DASHBOARD, follow_redirects=False)


def _set_cookie_names(response):
    return [c.split("=", 1)[0] for c in response.headers.get_list("set-cookie")]


def test_keyring_names_its_cookies_after_the_server(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    keyring = remoteauth.Keyring(d, "tok")
    sid = config.server_id(d)
    assert keyring.cookie == f"eyeball_remote_{sid}"
    assert keyring.device_cookie == f"eyeball_device_{sid}"


def test_a_keyring_without_a_directory_keeps_the_bare_names():
    keyring = remoteauth.Keyring(None, "tok")
    assert keyring.cookie == remoteauth.COOKIE
    assert keyring.device_cookie == remoteauth.DEVICE_COOKIE


def test_login_sets_the_server_scoped_cookie(tmp_path):
    d, _, client = _server(tmp_path, "a")
    with client:
        r = client.get(f"/login?token={TOKEN}a")
    assert _set_cookie_names(r) == [f"eyeball_remote_{config.server_id(d)}"]


def test_a_new_device_gets_the_server_scoped_cookie(tmp_path):
    d, _, client = _server(tmp_path, "a")
    with client:
        r = client.get("/api/tasks", headers={"cookie": f"eyeball_remote={TOKEN}a"})
    assert r.status_code == 403
    assert _set_cookie_names(r) == [f"eyeball_device_{config.server_id(d)}"]


def test_two_servers_on_one_host_keep_their_own_devices(tmp_path):
    a_dir, a_gate, a = _server(tmp_path, "a")
    b_dir, b_gate, b = _server(tmp_path, "b")
    jar = {}

    def visit(client, gate, d, name):
        cookie = "; ".join(f"{k}={v}" for k, v in jar.items())
        r = client.get("/api/tasks", headers={"cookie": cookie} if cookie else {})
        for raw in r.headers.get_list("set-cookie"):
            k, _, rest = raw.partition("=")
            jar[k] = rest.split(";", 1)[0]
        return r

    with a, b:
        # Each server: log in, get a pending device, the owner allows it.
        for client, gate, d, name in ((a, a_gate, a_dir, "a"), (b, b_gate, b_dir, "b")):
            r = client.get(f"/login?token={TOKEN}{name}")
            k, _, rest = r.headers["set-cookie"].partition("=")
            jar[k] = rest.split(";", 1)[0]
            assert visit(client, gate, d, name).status_code == 403
            gate.allow(gate.list()[0]["id"], "Laptop")

        # Back to the first: still allowed, no new device minted.
        assert visit(a, a_gate, a_dir, "a").status_code == 200
        assert visit(b, b_gate, b_dir, "b").status_code == 200
    assert len(a_gate.list()) == 1 and len(b_gate.list()) == 1


def test_the_bare_names_still_work_for_the_app(tmp_path):
    d, gate, client = _server(tmp_path, "a")
    with client:
        first = client.get("/api/tasks", headers={"cookie": f"eyeball_remote={TOKEN}a"})
        secret = first.headers["x-eyeball-device"]
        gate.allow(gate.list()[0]["id"], "Phone")
        r = client.get(
            "/api/tasks",
            headers={"cookie": f"eyeball_remote={TOKEN}a; eyeball_device={secret}"},
        )
    assert r.status_code == 200


def test_the_scoped_cookie_wins_over_a_bare_one_from_another_server(tmp_path):
    d, gate, client = _server(tmp_path, "a")
    sid = config.server_id(d)
    with client:
        first = client.get("/api/tasks", headers={"cookie": f"eyeball_remote_{sid}={TOKEN}a"})
        secret = first.headers["x-eyeball-device"]
        gate.allow(gate.list()[0]["id"], "Laptop")
        r = client.get("/api/tasks", headers={"cookie": (
            f"eyeball_remote=someone-elses; eyeball_device=someone-elses; "
            f"eyeball_remote_{sid}={TOKEN}a; eyeball_device_{sid}={secret}"
        )})
    assert r.status_code == 200
    assert r.headers.get_list("set-cookie") == []
    assert len(gate.list()) == 1
