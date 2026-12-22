"""One owner token and one owner cookie for every server on the machine.

Tester and probe tokens stay per repo, and so does a repo's own old
`remote_token`: it keeps working there until the owner rotates, and signing
in with it never reveals the machine's token.
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, preview_app, remoteauth, store
from eyeball.devices import DeviceGate
from eyeball.machine import Machine
from eyeball.remoteauth import Keyring, RemoteAuthMiddleware
from test_cli_tls import _free_port, _lan_address

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
PASSWORD = "correct horse"


class Server:
    """One repo's dashboard and previews, sharing one keyring as serve does."""

    def __init__(self, root, name, gate=None):
        self.dir = root / name / ".eyeball"
        self.dir.mkdir(parents=True)
        store.init_db(config.db_path(self.dir))
        self.sid = config.server_id(self.dir)
        self.legacy = f"legacy-{name}"
        (self.dir / "remote_token").write_text(self.legacy + "\n")
        self.tester = f"tester-{name}"
        (self.dir / "tester_token").write_text(self.tester + "\n")
        # Its own Machine, as each server is its own process: nothing may
        # depend on sharing one object's memory.
        self.keyring = Keyring(self.dir, tester=self.tester, machine=Machine())
        self.app = api.create_app(self.dir, keyring=self.keyring, devices=gate)
        self.client = _client(self.app)
        self.previews = _client(
            preview_app.create_preview_app(self.dir, 1, keyring=self.keyring, devices=gate)
        )

    def get(self, path="/api/devices", client=None, **cookies):
        """A request carrying exactly these cookies, as `name=value`."""
        return self.send("GET", path, client, **cookies)

    def send(self, method, path, client=None, unlock=None, **cookies):
        client = client or self.client
        client.cookies.clear()
        headers = {"cookie": _header(cookies)}
        if unlock is not None:
            headers[api.UNLOCK_HEADER] = unlock
        return client.request(method, path, headers=headers)

    def unlock(self, **cookies):
        """Type the terminal password with these cookies; the unlock token."""
        self.app.state.terminal_lock.password.set(PASSWORD)
        self.client.cookies.clear()
        r = self.client.post("/api/terminal/unlock", json={"password": PASSWORD},
                             headers={"cookie": _header(cookies)})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    def send_unlocked(self, method, path, **cookies):
        return self.send(method, path, unlock=self.unlock(**cookies), **cookies)

    def login(self, token, client=None):
        client = client or self.client
        client.cookies.clear()
        return client.get("/login", params={"token": token})


def _client(app):
    return TestClient(app, headers=DASHBOARD, follow_redirects=False)


def _header(cookies):
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def _set_cookies(response):
    pairs = [c.split(";", 1)[0] for c in response.headers.get_list("set-cookie")]
    return dict(p.split("=", 1) for p in pairs)


def _everything(response):
    return f"{response.headers.multi_items()} {response.text}"


def _role(server, **cookies):
    """The role these cookies get: an owner-only route answers a tester 403
    and sends a stranger to the login page."""
    r = server.get("/api/inbox", **cookies)
    return {200: "owner", 403: "tester", 303: None}[r.status_code]


@pytest.fixture
def machine():
    return Machine()


@pytest.fixture
def a(tmp_path):
    return Server(tmp_path, "a")


@pytest.fixture
def b(tmp_path):
    return Server(tmp_path, "b")


# -- signing in ------------------------------------------------------------

def test_one_login_covers_both_servers(machine, a, b):
    r = a.login(machine.token())
    assert r.status_code == 303
    cookies = _set_cookies(r)
    assert cookies == {f"eyeball_remote_m{machine.id}": machine.token()}
    assert _role(a, **cookies) == "owner"
    assert _role(b, **cookies) == "owner"


def test_the_login_form_works_too(machine, a):
    r = a.client.post("/login", data={"token": machine.token()})
    assert _set_cookies(r) == {f"eyeball_remote_m{machine.id}": machine.token()}


def test_the_previews_app_takes_the_same_login(machine, a, b):
    cookies = _set_cookies(a.login(machine.token(), a.previews))
    assert cookies == {f"eyeball_remote_m{machine.id}": machine.token()}
    # 404: let in, and nothing lives at that path.
    assert b.get("/nothing", b.previews, **cookies).status_code == 404
    legacy = a.login(a.legacy, a.previews)
    assert _set_cookies(legacy) == {f"eyeball_remote_{a.sid}": a.legacy}
    assert machine.token() not in _everything(legacy)


def test_tester_login_stays_per_repo(machine, a, b):
    cookies = _set_cookies(a.login(a.tester))
    assert cookies == {f"eyeball_remote_{a.sid}": a.tester}
    assert _role(a, **cookies) == "tester"
    assert _role(b, **cookies) is None
    assert _role(b, eyeball_remote=a.tester) is None


def test_bare_cookie_still_works_for_the_app(machine, a, b):
    assert _role(a, eyeball_remote=machine.token()) == "owner"
    assert _role(a, eyeball_remote=a.legacy) == "owner"
    assert _role(b, eyeball_remote=a.legacy) is None


def test_owner_wins_over_a_tester_cookie_in_the_same_jar(machine, a):
    jar = {
        f"eyeball_remote_{a.sid}": a.tester,
        f"eyeball_remote_m{machine.id}": machine.token(),
    }
    assert _role(a, **jar) == "owner"


def test_a_dead_machine_cookie_does_not_hide_a_live_one(machine, a):
    dead = {f"eyeball_remote_m{machine.id}": "rotated-away"}
    assert _role(a, **dead) is None
    assert _role(a, **dead, **{f"eyeball_remote_{a.sid}": a.tester}) == "tester"
    assert _role(a, **dead, eyeball_remote=machine.token()) == "owner"


@pytest.mark.parametrize("supplied", ["", "\xff\xfe", "wrong"])
def test_bad_credentials_are_an_ordinary_refusal(machine, a, supplied):
    assert a.login(supplied.encode("latin-1")).status_code in (200, 403)
    header = f"eyeball_remote_m{machine.id}={supplied}".encode("latin-1")
    assert a.client.get("/api/tasks", headers={"cookie": header}).status_code == 303


# -- a repo's own old token ------------------------------------------------

def test_legacy_token_is_owner_on_its_own_repo_only(a, b):
    cookies = {f"eyeball_remote_{a.sid}": a.legacy}
    assert _role(a, **cookies) == "owner"
    r = b.get("/api/tasks", **cookies)
    assert (r.status_code, r.headers["location"]) == (303, "/login")
    assert b.login(a.legacy).status_code == 403


def test_legacy_login_does_not_hand_out_the_machine_token(machine, a):
    r = a.login(a.legacy)
    assert r.status_code == 303
    assert _set_cookies(r) == {f"eyeball_remote_{a.sid}": a.legacy}
    assert machine.token() not in _everything(r)


def test_the_phone_link_gives_a_legacy_login_only_what_it_already_has(machine, a):
    r = a.send_unlocked("GET", "/api/phone-link", eyeball_remote=a.legacy)
    assert r.json()["token"] == a.legacy
    assert machine.token() not in _everything(r)


def test_the_phone_link_gives_the_owner_the_machine_token(machine, a):
    r = a.send_unlocked("GET", "/api/phone-link", eyeball_remote=machine.token())
    assert r.json()["token"] == machine.token()
    # Loopback is the owner whatever stale cookie the browser holds.
    local = TestClient(a.app, headers=DASHBOARD, client=("127.0.0.1", 5000))
    r = local.get("/api/phone-link", headers={"cookie": f"eyeball_remote={a.legacy}"})
    assert r.json()["token"] == machine.token()


def test_a_legacy_login_still_rotates_its_own_testers(a):
    r = a.send_unlocked("POST", "/api/tokens/tester/rotate", eyeball_remote=a.legacy)
    assert r.status_code == 200
    assert (a.dir / "tester_token").read_text().strip() == r.json()["token"]


def test_no_legacy_file_is_needed_or_created(tmp_path, machine):
    d = tmp_path / ".eyeball"
    d.mkdir()
    ring = Keyring(d, machine=machine)
    assert ring.role_for(machine.token().encode()) == "owner"
    assert ring.role_for(b"anything") is None
    assert ring.role_for(b"") is None
    assert not (d / "remote_token").exists()


def test_an_empty_or_unreadable_legacy_file_opens_nothing(a):
    path = a.dir / "remote_token"
    path.write_text("\n")
    assert a.keyring.role_for(b"") is None
    path.write_bytes(b"\xff\xfe")
    assert a.keyring.role_for(b"\xff\xfe") is None
    path.unlink()
    path.mkdir()
    assert a.keyring.role_for(b"x") is None


# -- rotation --------------------------------------------------------------

def test_rotate_ends_legacy_and_old_tokens_everywhere(machine, a, b):
    old = machine.token()
    assert _role(a, eyeball_remote=old) == _role(b, eyeball_remote=old) == "owner"
    assert _role(b, eyeball_remote=b.legacy) == "owner"

    new = a.keyring.rotate("owner")

    assert new == machine.token() != old
    for server in (a, b):
        assert _role(server, eyeball_remote=old) is None
        assert _role(server, eyeball_remote=server.legacy) is None
        assert server.login(old).status_code == 403
        assert server.login(server.legacy).status_code == 403
        assert _role(server, eyeball_remote=new) == "owner"
        assert _role(server, eyeball_remote=server.tester) == "tester"
    # Rotation is the machine's: the repo's own file is not rewritten.
    assert (a.dir / "remote_token").read_text().strip() == a.legacy


def test_rotating_from_the_browser_refreshes_the_machine_cookie(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a, b = Server(tmp_path, "a", gate), Server(tmp_path, "b", gate)
    jar = {f"eyeball_remote_m{machine.id}": machine.token()}
    jar |= _set_cookies(a.get(**jar))
    gate.allow(gate.list()[0]["id"], "Laptop")
    old = machine.token()

    r = a.send_unlocked("POST", "/api/tokens/owner/rotate", **jar)

    assert r.status_code == 200
    assert _set_cookies(r) == {f"eyeball_remote_m{machine.id}": machine.token()}
    assert machine.token() != old
    assert a.get(**jar).status_code == 303
    jar |= _set_cookies(r)
    assert a.get(**jar).status_code == b.get(**jar).status_code == 200


def test_the_app_can_rotate_from_a_legacy_token(tmp_path, machine):
    """A phone connected before the machine token existed holds the repo's
    old one; it saves the token the rotation answers with."""
    gate = DeviceGate(machine.db)
    a, b = Server(tmp_path, "a", gate), Server(tmp_path, "b", gate)
    secret = a.get(eyeball_remote=a.legacy).headers["x-eyeball-device"]
    gate.allow(gate.list()[0]["id"], "Phone")
    before = machine.token()

    r = a.send_unlocked("POST", "/api/tokens/owner/rotate",
                        eyeball_remote=a.legacy, eyeball_device=secret)

    assert r.status_code == 200
    new = r.json()["token"]
    assert r.json() == {"kind": "owner", "token": machine.token()}
    assert new != before
    for server in (a, b):
        assert server.get(eyeball_remote=new, eyeball_device=secret).status_code == 200
        r = server.get(eyeball_remote=a.legacy, eyeball_device=secret)
        assert (r.status_code, r.headers["location"]) == (303, "/login")


def test_a_legacy_browser_that_rotates_gets_the_machine_cookie(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a, b = Server(tmp_path, "a", gate), Server(tmp_path, "b", gate)
    jar = _set_cookies(a.login(a.legacy))
    jar |= _set_cookies(a.get(**jar))
    gate.allow(gate.list()[0]["id"], "Laptop")

    r = a.send_unlocked("POST", "/api/tokens/owner/rotate", **jar)

    assert r.status_code == 200
    assert _set_cookies(r) == {f"eyeball_remote_m{machine.id}": machine.token()}
    jar |= _set_cookies(r)  # the dead legacy cookie stays in the jar beside it
    assert a.get(**jar).status_code == b.get(**jar).status_code == 200


def test_a_rotation_during_a_request_does_not_leak_the_new_token(machine, a):
    """The caller proved the old token; the new one is not theirs to have."""
    old = machine.token().encode()
    real = a.keyring.identify

    def identify_then_rotate(scope):
        role = real(scope)
        machine.rotate_token()
        return role

    unlock = a.unlock(eyeball_remote=old.decode())
    a.keyring.identify = identify_then_rotate
    r = a.send("GET", "/api/phone-link", unlock=unlock, eyeball_remote=old.decode())
    assert r.status_code == 403
    assert r.json() == {"detail": "the owner token was just rotated; sign in again"}
    assert machine.token() not in _everything(r)


# -- device cookies --------------------------------------------------------

def test_an_owner_device_is_named_after_the_machine_and_a_testers_is_not(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    owner = a.get(eyeball_remote=machine.token())
    assert list(_set_cookies(owner)) == [f"eyeball_device_m{machine.id}"]
    tester = a.get("/api/tasks", eyeball_remote=a.tester)
    assert list(_set_cookies(tester)) == [f"eyeball_device_{a.sid}"]


@pytest.mark.parametrize("name", ["eyeball_device_m{machine}", "eyeball_device_{sid}",
                                  "eyeball_device"])
def test_an_approved_owner_device_is_known_by_any_of_its_cookie_names(tmp_path, machine, name):
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    secret = a.get(eyeball_remote=machine.token()).headers["x-eyeball-device"]
    gate.allow(gate.list()[0]["id"], "Laptop")
    device = {name.format(machine=machine.id, sid=a.sid): secret}
    for client, path, status in ((a.client, "/api/devices", 200),
                                 (a.previews, "/nothing", 404)):
        r = a.get(path, client, eyeball_remote=machine.token(), **device)
        assert r.status_code == status
        # Only the repo-named one is a browser's from before the machine had
        # its own; the bare one is the app's, which keeps its own jar.
        moved = {f"eyeball_device_m{machine.id}": secret} if "sid" in name else {}
        assert _set_cookies(r) == moved
        assert "x-eyeball-device" not in r.headers


def test_owner_and_tester_devices_live_in_one_jar(tmp_path, machine):
    """The owner's device cookie never stands in for the tester's."""
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    jar = {f"eyeball_device_m{machine.id}": "owner-secret",
           f"eyeball_remote_{a.sid}": a.tester}
    jar |= _set_cookies(a.get("/api/tasks", **jar))
    gate.allow(gate.list()[0]["id"], "Tablet")
    assert a.get("/api/tasks", **jar).status_code == 200


def _browser_approved_on(server, gate, machine):
    """A jar as an older version left it: an owner device let in under the
    repo's cookie name, and since then a sign-in with the machine token."""
    secret = server.get(eyeball_remote=machine.token()).headers["x-eyeball-device"]
    gate.allow(gate.list()[0]["id"], "Laptop")
    return {f"eyeball_device_{server.sid}": secret,
            f"eyeball_remote_m{machine.id}": machine.token()}


def test_a_browser_approved_on_one_repo_is_known_on_the_next(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a, c = Server(tmp_path, "a", gate), Server(tmp_path, "c", gate)
    jar = _browser_approved_on(a, gate, machine)
    secret = jar[f"eyeball_device_{a.sid}"]

    first = a.get(**jar)
    assert first.status_code == 200
    assert _set_cookies(first) == {f"eyeball_device_m{machine.id}": secret}
    assert "x-eyeball-device" not in first.headers
    [raw] = first.headers.get_list("set-cookie")
    assert raw.split("; ", 1)[1] == "HttpOnly; SameSite=Lax; Path=/; Max-Age=31536000"
    jar |= _set_cookies(first)

    for server in (c, a):
        r = server.get(**jar)
        assert r.status_code == 200
        assert _set_cookies(r) == {}  # moved once, not on every request
    assert len(gate.list()) == 1


def test_a_browser_stuck_behind_a_pending_machine_cookie_recovers(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a, c = Server(tmp_path, "a", gate), Server(tmp_path, "c", gate)
    jar = _browser_approved_on(a, gate, machine)
    waiting = c.get(**jar)  # C before A: nothing here is known to C yet
    assert waiting.status_code == 403
    jar |= _set_cookies(waiting)
    assert jar[f"eyeball_device_m{machine.id}"] != jar[f"eyeball_device_{a.sid}"]

    for server in (a, c, a):
        r = server.get(**jar)
        assert r.status_code == 200
        jar |= _set_cookies(r)
    assert jar[f"eyeball_device_m{machine.id}"] == jar[f"eyeball_device_{a.sid}"]


@pytest.mark.parametrize("denied_name, other_name", [
    ("eyeball_device_{sid}", "eyeball_device_m{machine}"),
    ("eyeball_device", "eyeball_device_{sid}"),
])
def test_a_denied_device_gets_no_second_try_from_another_cookie(
    tmp_path, machine, denied_name, other_name
):
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    secret = a.get(eyeball_remote=machine.token()).headers["x-eyeball-device"]
    gate.deny(gate.list()[0]["id"])
    names = {"sid": a.sid, "machine": machine.id}
    r = a.get(eyeball_remote=machine.token(), **{
        denied_name.format(**names): secret, other_name.format(**names): "unknown"})
    assert (r.status_code, r.json()) == (403, {"detail": "device_denied"})
    assert [d["state"] for d in gate.list()] == ["denied"]
    assert "x-eyeball-device" not in r.headers


def test_a_testers_device_never_opens_the_owners_door(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    tester = a.get("/api/tasks", eyeball_remote=a.tester).headers["x-eyeball-device"]
    gate.allow(gate.list()[0]["id"], "Tablet")
    jar = {f"eyeball_device_{a.sid}": tester, "eyeball_device": "unknown"}
    r = a.get(eyeball_remote=machine.token(), **jar)
    assert (r.status_code, r.json()) == (403, {"detail": "device_pending"})
    # A new owner device of its own, not the tester's secret moved over.
    moved = _set_cookies(r)
    assert list(moved) == [f"eyeball_device_m{machine.id}"]
    assert tester not in moved.values()


def test_a_server_without_a_repo_does_not_move_the_apps_cookie(machine):
    """There the server's own cookie name is the bare one, the app's."""
    gate = DeviceGate(machine.db)

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    client = _client(RemoteAuthMiddleware(
        inner, keyring=Keyring(None, machine=machine), devices=gate))
    login = f"eyeball_remote={machine.token()}"
    r = client.get("/api/x", headers={"cookie": login})
    gate.allow(gate.list()[0]["id"], "Phone")
    client.cookies.clear()
    r = client.get("/api/x", headers={
        "cookie": f"{login}; eyeball_device={r.headers['x-eyeball-device']}"})
    assert r.status_code == 200
    assert _set_cookies(r) == {}


def _browser(jar, response, scheme):
    """What a browser keeps of an answer: http cannot replace a Secure cookie."""
    for raw in response.headers.get_list("set-cookie"):
        name, value = raw.split(";", 1)[0].split("=", 1)
        if scheme == "https" or not jar.get(name, ("", False))[1]:
            jar[name] = (value, "; Secure" in raw)


def _sent(jar, scheme):
    return {k: v for k, (v, secure) in jar.items() if scheme == "https" or not secure}


@pytest.mark.parametrize("order", [("https", "http"), ("http", "https")])
def test_one_browser_is_let_in_once_per_scheme(tmp_path, machine, order):
    """Cookies know the host but not the port, and a repo with a certificate
    of its own can be on the same host name as one without."""
    gate = DeviceGate(machine.db)
    jar = {f"eyeball_remote_m{machine.id}": (machine.token(), False)}
    clients = {}
    for scheme in order:
        server = Server(tmp_path, scheme, gate)
        clients[scheme] = TestClient(server.app, base_url=f"{scheme}://testserver",
                                     headers=DASHBOARD, follow_redirects=False)
        r = server.get(client=clients[scheme], **_sent(jar, scheme))
        assert r.status_code == 403
        _browser(jar, r, scheme)
        gate.allow(gate.list()[0]["id"], f"Laptop {scheme}")
        for _ in range(2):
            assert server.get(client=clients[scheme], **_sent(jar, scheme)).status_code == 200
    # Neither took the other's place.
    for scheme, client in clients.items():
        assert server.get(client=client, **_sent(jar, scheme)).status_code == 200
    assert len(gate.list()) == 2


def test_an_owner_device_from_before_moves_to_the_https_name(tmp_path, machine):
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    client = TestClient(a.app, base_url="https://testserver", headers=DASHBOARD,
                        follow_redirects=False)
    jar = _browser_approved_on(a, gate, machine)
    r = a.get(client=client, **jar)
    assert r.status_code == 200
    assert _set_cookies(r) == {f"eyeball_device_m{machine.id}_s": jar[f"eyeball_device_{a.sid}"]}
    assert "; Secure" in r.headers["set-cookie"]
    assert _set_cookies(a.get(client=client, **jar, **_set_cookies(r))) == {}


# -- building a keyring ----------------------------------------------------

def test_cookie_names(tmp_path, machine):
    d = tmp_path / ".eyeball"
    d.mkdir()
    sid = config.server_id(d)
    ring = Keyring(d, machine=machine)
    assert ring.cookie_for("owner") == f"eyeball_remote_m{machine.id}"
    assert ring.device_cookie_for("owner") == f"eyeball_device_m{machine.id}"
    assert ring.device_cookie_for("owner", secure=True) == f"eyeball_device_m{machine.id}_s"
    assert ring.device_cookie_for("tester", secure=True) == ring.device_cookie
    for kind in ("tester", "probe"):
        assert ring.cookie_for(kind) == ring.cookie == f"eyeball_remote_{sid}"
        assert ring.device_cookie_for(kind) == ring.device_cookie == f"eyeball_device_{sid}"
    plain = Keyring(d, "tok")
    assert plain.cookie_for("owner") == plain.cookie
    assert plain.device_cookie_for("owner") == plain.device_cookie


def test_a_keyring_needs_exactly_one_owner_source(machine):
    with pytest.raises(ValueError):
        Keyring(None)
    with pytest.raises(ValueError):
        Keyring(None, "tok", machine=machine)


def test_a_keyring_without_a_repo_can_rotate_the_machine_token(machine):
    ring = Keyring(None, machine=machine)
    assert ring.enabled("owner") and not ring.enabled("tester")
    assert ring.rotate("owner") == ring.token("owner") == machine.token()


@pytest.mark.parametrize("kind", ["tester", "probe"])
def test_tester_token_equal_to_the_machine_token_is_refused(machine, kind):
    with pytest.raises(ValueError):
        Keyring(None, machine=machine, **{kind: machine.token()})


@pytest.mark.parametrize("kind", ["tester", "probe"])
def test_tester_token_equal_to_a_live_legacy_token_is_refused(tmp_path, machine, kind):
    """It would sign the tester in as the owner."""
    (tmp_path / "remote_token").write_text("same\n")
    with pytest.raises(ValueError):
        Keyring(tmp_path, machine=machine, **{kind: "same"})
    machine.rotate_token()
    ring = Keyring(tmp_path, machine=machine, **{kind: "same"})
    assert ring.role_for(b"same") == kind


def test_without_a_machine_only_the_first_cookie_present_counts(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    ring = Keyring(d, "tok")
    jar = f"{ring.cookie}=stale; eyeball_remote=tok".encode()
    assert ring.identify({"headers": [(b"cookie", jar)]}) is None


# -- real servers ----------------------------------------------------------

@contextmanager
def _serving(repo):
    """A real `eyeball serve` on every interface; yields its port.

    Loopback is then the owner at the machine, any other address a remote.
    The subprocess inherits the test's own $XDG_CONFIG_HOME."""
    (repo / ".eyeball").mkdir(parents=True, exist_ok=True)
    store.init_db(config.db_path(repo / ".eyeball"))
    port, preview_port = _free_port("0.0.0.0"), _free_port("0.0.0.0")
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "serve", "--no-window", "--host", "0.0.0.0",
         "--port", str(port), "--preview-port", str(preview_port)],
        cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/config", timeout=1).close()
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise AssertionError(proc.stderr.read() if proc.poll() is not None else "timeout")
                time.sleep(0.05)
        yield port
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise


@pytest.fixture
def address():
    found = _lan_address()
    if found is None:
        pytest.skip("no non-loopback IPv4 address")
    return found


def _call(host, port, path, method="GET", body=None, **cookies):
    """(status, headers, json body) of one request to a real server."""
    request = urllib.request.Request(
        f"http://{host}:{port}{path}", method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={**DASHBOARD, "content-type": "application/json", "cookie": _header(cookies)},
    )
    try:
        response = urllib.request.urlopen(request, timeout=5)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read()
        return response.status, response.headers, json.loads(raw) if raw else None


def _machine_token_file():
    return Path(os.environ["XDG_CONFIG_HOME"]) / "eyeball" / "remote_token"


def test_two_real_servers_share_signin_and_forget(tmp_path, address):
    with _serving(tmp_path / "a") as a, _serving(tmp_path / "b") as b:
        # Both read the one token in the test's own config directory.
        token = _machine_token_file().read_text().strip()
        assert not (tmp_path / "a" / ".eyeball" / "remote_token").exists()

        status, headers, body = _call(address, a, "/api/tasks", eyeball_remote=token)
        assert (status, body) == (403, {"detail": "device_pending"})
        phone = {"eyeball_remote": token, "eyeball_device": headers["x-eyeball-device"]}
        assert _call(address, b, "/api/tasks", **phone)[0] == 403
        [waiting] = _call("127.0.0.1", a, "/api/devices")[2]["devices"]
        device = f"/api/devices/{waiting['id']}"
        assert _call("127.0.0.1", a, f"{device}/allow", "POST", {"name": "Phone"})[0] == 200
        assert _call(address, b, "/api/tasks", **phone)[0] == 200

        stream = urllib.request.urlopen(urllib.request.Request(
            f"http://{address}:{b}/api/events", headers={"cookie": _header(phone)}), timeout=10)
        opened, ended = threading.Event(), threading.Event()

        def read():
            try:
                while stream.readline():
                    opened.set()
            except (OSError, ValueError):
                pass  # cut mid-chunk
            ended.set()

        threading.Thread(target=read, daemon=True).start()
        assert opened.wait(5)
        assert not ended.is_set()
        assert _call("127.0.0.1", a, device, "DELETE")[0] == 204
        assert ended.wait(3)
        assert _call(address, b, "/api/tasks", **phone)[2] == {"detail": "device_pending"}


def test_a_repo_from_0_1_0_keeps_its_phone(tmp_path, address):
    d = tmp_path / ".eyeball"
    d.mkdir()
    db = config.db_path(d)
    store.init_db(db)
    (d / "remote_token").write_text("old-token\n")
    before = DeviceGate(db)
    known = before.check(remoteauth.OWNER, b"", "phone", "10.0.0.9")
    before.allow(known.device["id"], "Phone")
    with _serving(tmp_path) as port:
        status, _, _ = _call(address, port, "/api/devices",
                             eyeball_remote="old-token", eyeball_device=known.new_secret)
        assert status == 200
        assert _machine_token_file().read_text().strip() != "old-token"
    assert (d / "remote_token").read_text() == "old-token\n"
