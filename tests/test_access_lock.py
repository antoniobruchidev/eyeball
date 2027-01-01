"""The terminal lock on a remote server without a terminal, and machine-wide."""

import time

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store, termlock
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.remoteauth import Keyring
from test_api_services import StubSupervisor, eyeball_dir  # noqa: F401 - fixture
from test_terminal_lock_api import (  # noqa: F401 - fixtures
    DASHBOARD, HOST, LOCKED, LOCKED_OUT, NO_PASSWORD, OWNER_TOK, PASSWORD, TESTER_TOK,
    FakePusher, _lock_out, _pending_id, _unlock, _unlocked, gate, lock, pusher,
)


@pytest.fixture
def app(eyeball_dir, gate, lock, pusher):
    (eyeball_dir.parent / ".env").write_text("FOO=1\n")
    return api.create_app(
        eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK, devices=gate,
        push_sender=pusher, supervisor=StubSupervisor(), terminal_lock=lock,
    )


def _client(app, **kw):
    return TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                      follow_redirects=False, **kw)


@pytest.fixture
def client(app):
    with _client(app) as started:
        yield started


CALLS = {
    "allow": lambda c, h, pending: c.post(
        f"/api/devices/{pending}/allow", json={"name": "New"}, headers=h),
    "rotate": lambda c, h, pending: c.post("/api/tokens/tester/rotate", headers=h),
    "phone_link": lambda c, h, pending: c.get("/api/phone-link", headers=h),
    "service_start": lambda c, h, pending: c.post("/api/services/web/start", headers=h),
    "env_read": lambda c, h, pending: c.get("/api/services/web/env", headers=h),
}
calls = pytest.mark.parametrize("call", list(CALLS))


@calls
def test_remote_action_without_a_terminal_needs_the_password(client, gate, lock, admit, call):
    owner, _ = admit(client, gate, OWNER_TOK)
    pending = _pending_id(client, gate)
    act = CALLS[call]

    lock.password.clear()
    r = act(client, owner, pending)
    assert (r.status_code, r.json()) == (403, {"detail": NO_PASSWORD, "no_password": True})

    lock.password.set(PASSWORD)
    r = act(client, owner, pending)
    assert (r.status_code, r.json()) == (403, LOCKED)
    assert next(d for d in gate.list() if d["id"] == pending)["state"] == "pending"

    r = act(client, _unlocked(client, owner), pending)
    assert r.status_code in (200, 202), r.text


def test_unlock_route_exists_without_the_terminal(client, gate, lock, pusher, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    unlocked = _unlocked(client, owner)
    assert client.get("/api/phone-link", headers=unlocked).status_code == 200
    assert client.post("/api/terminal/lock", headers=unlocked).status_code == 204
    r = client.get("/api/phone-link", headers=unlocked)
    assert (r.status_code, r.json()) == (403, LOCKED)
    _lock_out(client, owner)
    r = _unlock(client, owner)
    assert (r.status_code, r.json()) == (423, LOCKED_OUT)
    assert pusher.kinds.count("lockout") == 1


def test_the_shell_itself_stays_off(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    # The static mount answers what no route does: never a session.
    r = client.post("/api/terminal/sessions", headers=_unlocked(client, owner))
    assert r.status_code in (404, 405)


def test_config_reports_the_lock_without_the_terminal(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    body = client.get("/api/config", headers=owner).json()
    assert (body["terminal"], body["terminal_lock"]) == (False, "required")
    lock.password.clear()
    assert client.get("/api/config", headers=owner).json()["terminal_lock"] == "no_password"
    tester, _ = admit(client, gate, TESTER_TOK)
    assert client.get("/api/config", headers=tester).json()["terminal_lock"] == "none"


@calls
def test_loopback_is_never_asked(app, gate, lock, call):
    lock.password.clear()
    with _client(app, client=("127.0.0.1", 1)) as c:
        assert c.get("/api/config").json()["terminal_lock"] == "none"
        pending = gate.check(remoteauth.OWNER, b"", "a phone", "10.0.0.9").device["id"]
        r = CALLS[call](c, {}, pending)
        assert r.status_code in (200, 202), r.text


def test_a_loopback_server_has_no_lock_at_all(eyeball_dir):
    app = api.create_app(eyeball_dir, supervisor=StubSupervisor(), push_sender=FakePusher())
    assert app.state.terminal_lock is None
    with _client(app) as c:
        assert c.post("/api/terminal/unlock", json={"password": "x"}).status_code in (404, 405)
        assert c.post("/api/services/web/start").status_code == 202


def test_deny_and_forget_need_no_password(client, gate, lock, admit):
    lock.password.clear()
    owner, _ = admit(client, gate, OWNER_TOK)
    pending = _pending_id(client, gate)
    assert client.post(f"/api/devices/{pending}/deny", headers=owner).status_code == 200
    assert client.delete(f"/api/devices/{pending}", headers=owner).status_code == 204


# -- one machine, several repos --------------------------------------------


class Repo:
    """One repo's dashboard, wired the way serve wires a remote one."""

    def __init__(self, root, name):
        self.dir = root / name / ".eyeball"
        self.dir.mkdir(parents=True)
        store.init_db(config.db_path(self.dir))
        self.machine = Machine()
        self.gate = MachineGate(self.machine, config.db_path(self.dir))
        self.app = api.create_app(
            self.dir, keyring=Keyring(self.dir, machine=self.machine), devices=self.gate,
            machine=self.machine, push_sender=FakePusher(),
        )
        self.lock = self.app.state.terminal_lock
        self.client = _client(self.app)


@pytest.fixture
def a(tmp_path):
    return Repo(tmp_path, "a")


@pytest.fixture
def b(tmp_path):
    return Repo(tmp_path, "b")


@pytest.fixture
def token():
    termlock.PasswordFile(termlock.config_dir() / "terminal_password").set(PASSWORD)
    return Machine().token()


def test_wrong_passwords_count_across_repos(a, b, token, admit):
    phone, device_id = admit(a.client, a.gate, token)
    counts = [_unlock(c, phone, "wrong password!").json()["remaining"]
              for c in (a.client, a.client, a.client, b.client, b.client)]
    assert counts == [4, 3, 2, 1, 0]
    for repo in (a, b):
        r = _unlock(repo.client, phone)
        assert (r.status_code, r.json()) == (423, LOCKED_OUT)
        [row] = repo.client.get("/api/devices", headers=phone).json()["devices"]
        assert row["id"] == device_id and row["locked_out"] is True


def test_an_unlock_holds_on_its_own_server_only(a, b, token, admit):
    phone, _ = admit(a.client, a.gate, token)
    unlocked = _unlocked(a.client, phone)
    assert a.client.get("/api/phone-link", headers=unlocked).status_code == 200
    r = b.client.get("/api/phone-link", headers=unlocked)
    assert (r.status_code, r.json()) == (403, LOCKED)


def test_a_lockout_from_before_the_move_still_holds(tmp_path, token):
    """`import_repo` files it under the machine's id; the lock must look there."""
    d = tmp_path / "old" / ".eyeball"
    d.mkdir(parents=True)
    store.init_db(config.db_path(d))
    from eyeball.devices import DeviceGate

    old = DeviceGate(config.db_path(d))
    minted = old.check(remoteauth.OWNER, b"", "phone", "10.0.0.9")
    old.allow(minted.device["id"], "Phone")
    before = termlock.TerminalLock.default(config.server_id(d))
    for _ in range(termlock.PER_DEVICE_LIMIT):
        before.ledger.record_failure(before.key(minted.device["id"]))
    machine = Machine()
    machine.import_repo(d)
    app = api.create_app(d, keyring=Keyring(d, machine=machine), machine=machine,
                         devices=MachineGate(machine, config.db_path(d)),
                         push_sender=FakePusher())
    cookie = f"eyeball_remote={token}; eyeball_device={minted.new_secret}"
    assert _unlock(_client(app), {"cookie": cookie}).status_code == 423


def _one_phone_twice(repo, token, admit):
    """Two allowed records the list shows as one entry; (headers, id) each."""
    return admit(repo.client, repo.gate, token), admit(repo.client, repo.gate, token)


def test_a_grouped_entry_is_locked_out_if_any_member_is(a, token, admit):
    (older, older_id), (newer, newer_id) = _one_phone_twice(a, token, admit)
    _lock_out(a.client, older)
    [row] = a.client.get("/api/devices", headers=newer).json()["devices"]
    assert (row["id"], row["count"], set(row["ids"])) == (newer_id, 2, {older_id, newer_id})
    assert row["locked_out"] is True


@pytest.mark.parametrize("named", ["older", "newer"])
def test_clearing_a_grouped_entry_clears_every_member(a, token, admit, named):
    (older, older_id), (newer, newer_id) = _one_phone_twice(a, token, admit)
    laptop, laptop_id = admit(a.client, a.gate, token)
    a.gate.allow(laptop_id, "Laptop")
    _lock_out(a.client, older)
    _lock_out(a.client, newer)
    target = {"older": older_id, "newer": newer_id}[named]
    r = a.client.post(f"/api/devices/{target}/clear-lockout", headers=_unlocked(a.client, laptop))
    assert r.status_code == 204
    assert not any(a.lock.ledger.is_locked_out(a.lock.key(i)) for i in (older_id, newer_id))


def test_a_device_cannot_clear_its_own_entry_through_another_member(a, token, admit):
    (older, older_id), (newer, newer_id) = _one_phone_twice(a, token, admit)
    _lock_out(a.client, newer)
    unlocked = _unlocked(a.client, older)
    for target in (newer_id, older_id):
        r = a.client.post(f"/api/devices/{target}/clear-lockout", headers=unlocked)
        assert r.status_code == 403
        assert r.json() == {"detail": "a device cannot clear its own lockout"}
    assert a.lock.ledger.is_locked_out(a.lock.key(newer_id))


def test_a_running_server_hears_of_a_forget_made_elsewhere(a, b, token, admit):
    """The lifespan runs the gate's watch: the unlock ends with the device."""
    with a.client:
        phone, device_id = admit(a.client, a.gate, token)
        held = _unlocked(a.client, phone)[api.UNLOCK_HEADER]
        b.gate.forget(device_id)
        deadline = time.monotonic() + 5
        while a.lock.book.touch(held) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not a.lock.book.touch(held)


# -- how long an unlock lasts -------------------------------------------------

TIMES = "/api/terminal/lock-times"


def test_the_longer_unlock_is_set_only_with_the_password(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    assert client.get(TIMES, headers=owner).json() == {"long": False}
    r = client.put(TIMES, json={"long": True}, headers=owner)
    assert (r.status_code, r.json()) == (403, LOCKED)
    assert not lock.times.is_long()

    unlocked = _unlocked(client, owner)
    r = client.put(TIMES, json={"long": True}, headers=unlocked)
    assert r.json() == {"long": True, "expires_in": 28800, "hidden_seconds": None, "background_seconds": 1800}
    assert client.get(TIMES, headers=owner).json() == {"long": True}
    now = time.monotonic()
    lock.book._clock = lambda: now + 3600
    assert client.get("/api/phone-link", headers=unlocked).status_code == 200  # the one that set it
    body = _unlock(client, owner).json()
    assert body.pop("token")
    assert body == {"expires_in": 28800, "hidden_seconds": None, "background_seconds": 1800}


def test_an_unlock_says_the_short_times(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    lock.password.set(PASSWORD)
    body = _unlock(client, owner).json()
    assert body.pop("token")
    assert body == {"expires_in": 600, "hidden_seconds": 30, "background_seconds": 0}


def test_a_locked_out_device_cannot_set_the_longer_unlock(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    lock.password.set(PASSWORD)
    unlocked = _unlocked(client, owner)
    _lock_out(client, owner)
    r = client.put(TIMES, json={"long": True}, headers=unlocked)
    assert (r.status_code, r.json()) == (423, LOCKED_OUT)
    assert not lock.times.is_long()


@pytest.mark.parametrize("body", [{}, {"long": "true"}, {"long": 1}, {"long": None}])
def test_the_longer_unlock_is_on_or_off(client, gate, lock, admit, body):
    owner, _ = admit(client, gate, OWNER_TOK)
    lock.password.set(PASSWORD)
    assert client.put(TIMES, json=body, headers=_unlocked(client, owner)).status_code == 422
    assert not lock.times.is_long()


def test_a_tester_neither_reads_nor_sets_the_times(client, lock):
    client.cookies.set(remoteauth.COOKIE, TESTER_TOK)
    assert client.get(TIMES).status_code == 403
    assert client.put(TIMES, json={"long": True}).status_code == 403
    assert not lock.times.is_long()
