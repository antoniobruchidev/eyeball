"""One owner token and one owner cookie for every server on the machine.

Tester and probe tokens stay per repo, and so does a repo's own old
`remote_token`: it keeps working there until the owner rotates, and signing
in with it never reveals the machine's token.
"""

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, preview_app, store
from eyeball.devices import DeviceGate
from eyeball.machine import Machine
from eyeball.remoteauth import Keyring

DASHBOARD = {api.DASHBOARD_HEADER: "1"}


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

    def send(self, method, path, client=None, **cookies):
        client = client or self.client
        client.cookies.clear()
        return client.request(method, path, headers={"cookie": _header(cookies)})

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
    r = server.get("/api/phone-link", **cookies)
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
    r = a.get("/api/phone-link", eyeball_remote=a.legacy)
    assert r.json()["token"] == a.legacy
    assert machine.token() not in _everything(r)


def test_the_phone_link_gives_the_owner_the_machine_token(machine, a):
    r = a.get("/api/phone-link", eyeball_remote=machine.token())
    assert r.json()["token"] == machine.token()
    # Loopback is the owner whatever stale cookie the browser holds.
    local = TestClient(a.app, headers=DASHBOARD, client=("127.0.0.1", 5000))
    r = local.get("/api/phone-link", headers={"cookie": f"eyeball_remote={a.legacy}"})
    assert r.json()["token"] == machine.token()


def test_a_legacy_login_still_rotates_its_own_testers(a):
    r = a.send("POST", "/api/tokens/tester/rotate", eyeball_remote=a.legacy)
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

    r = a.send("POST", "/api/tokens/owner/rotate", **jar)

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

    r = a.send("POST", "/api/tokens/owner/rotate",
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

    r = a.send("POST", "/api/tokens/owner/rotate", **jar)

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

    a.keyring.identify = identify_then_rotate
    r = a.get("/api/phone-link", eyeball_remote=old.decode())
    assert r.status_code == 403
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
        assert _set_cookies(r) == {}


def test_owner_and_tester_devices_live_in_one_jar(tmp_path, machine):
    """The owner's device cookie never stands in for the tester's."""
    gate = DeviceGate(machine.db)
    a = Server(tmp_path, "a", gate)
    jar = {f"eyeball_device_m{machine.id}": "owner-secret",
           f"eyeball_remote_{a.sid}": a.tester}
    jar |= _set_cookies(a.get("/api/tasks", **jar))
    gate.allow(gate.list()[0]["id"], "Tablet")
    assert a.get("/api/tasks", **jar).status_code == 200


# -- building a keyring ----------------------------------------------------

def test_cookie_names(tmp_path, machine):
    d = tmp_path / ".eyeball"
    d.mkdir()
    sid = config.server_id(d)
    ring = Keyring(d, machine=machine)
    assert ring.cookie_for("owner") == f"eyeball_remote_m{machine.id}"
    assert ring.device_cookie_for("owner") == f"eyeball_device_m{machine.id}"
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
