"""Services behind the terminal lock: start, stop and the env file need the
unlock from a remote caller; the list and the logs stay open."""

import pytest
from fastapi.testclient import TestClient

from eyeball import api, termlock
from test_api_services import StubSupervisor
from test_terminal_lock_api import (  # noqa: F401 - fixtures
    DASHBOARD, HOST, LOCKED, LOCKED_OUT, NO_PASSWORD, OWNER_TOK, TESTER_TOK,
    FakePusher, _build, _unlock, _unlocked, gate, lock, voice_client, pusher,
)
from test_api_services import eyeball_dir  # noqa: F401 - services.json fixture

ENV_TEXT = b"FOO=1\n"


@pytest.fixture
def env_file(eyeball_dir):
    path = eyeball_dir.parent / ".env"
    path.write_bytes(ENV_TEXT)
    return path


@pytest.fixture
def stub():
    return StubSupervisor()


@pytest.fixture
def app(eyeball_dir, gate, lock, voice_client, pusher, stub, env_file):
    return _build(
        eyeball_dir, lock, voice_client, pusher,
        remote_token=OWNER_TOK, tester_token=TESTER_TOK, devices=gate, supervisor=stub,
    )


@pytest.fixture
def client(app):
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    follow_redirects=False) as started:
        yield started


REV = api._env_revision(ENV_TEXT)

ACTIONS = {
    "start": lambda c, h: c.post("/api/services/web/start", headers=h),
    "stop": lambda c, h: c.post("/api/services/web/stop", headers=h),
    "env read": lambda c, h: c.get("/api/services/web/env", headers=h),
    "env write": lambda c, h: c.put(
        "/api/services/web/env", json={"revision": REV, "key": "BAR", "value": "2"},
        headers=h,
    ),
    "env key delete": lambda c, h: c.delete(
        f"/api/services/web/env/FOO?revision={REV}", headers=h
    ),
}
EXPECTED_OK = {"start": 202, "stop": 202, "env read": 200, "env write": 200,
               "env key delete": 200}
action_names = pytest.mark.parametrize("action", list(ACTIONS))


@action_names
def test_services_action_refused_remote_without_unlock(client, gate, admit, stub, env_file, action):
    owner, _ = admit(client, gate, OWNER_TOK)
    for headers in (owner, {**owner, api.UNLOCK_HEADER: "made-up"}):
        r = ACTIONS[action](client, headers)
        assert r.status_code == 403 and r.json() == LOCKED
    assert stub.started == [] and stub.stopped == []
    assert env_file.read_bytes() == ENV_TEXT


@action_names
def test_services_action_allowed_with_unlock(client, gate, lock, admit, monkeypatch, action):
    owner, _ = admit(client, gate, OWNER_TOK)
    unlocked = _unlocked(client, owner)
    touched = []
    real_touch = lock.book.touch
    monkeypatch.setattr(lock.book, "touch", lambda t: touched.append(t) or real_touch(t))
    r = ACTIONS[action](client, unlocked)
    assert r.status_code == EXPECTED_OK[action], r.text
    assert touched == [unlocked[api.UNLOCK_HEADER]]  # an accepted call is activity


@action_names
def test_services_action_refused_without_password(client, gate, lock, admit, action):
    owner, _ = admit(client, gate, OWNER_TOK)
    unlocked = _unlocked(client, owner)
    lock.password.clear()
    r = ACTIONS[action](client, unlocked)
    assert r.status_code == 403 and r.json() == {"detail": NO_PASSWORD, "no_password": True}


@action_names
def test_services_action_refused_locked_out(client, gate, lock, admit, stub, action):
    owner, device_id = admit(client, gate, OWNER_TOK)
    earlier = _unlocked(client, owner)
    for _ in range(termlock.PER_DEVICE_LIMIT):
        _unlock(client, owner, "wrong password!")
    token = lock.book.issue(lock.key(device_id))
    for headers in (earlier, {**owner, api.UNLOCK_HEADER: token}):
        r = ACTIONS[action](client, headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT
    assert stub.started == [] and stub.stopped == []


def test_env_read_refused_after_lock(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    unlocked = _unlocked(client, owner)
    assert client.get("/api/services/web/env", headers=unlocked).status_code == 200
    assert client.post("/api/terminal/lock", headers=unlocked).status_code == 204
    r = client.get("/api/services/web/env", headers=unlocked)
    assert r.status_code == 403 and r.json() == LOCKED


@action_names
def test_services_loopback_untouched(app, lock, action):
    lock.password.clear()  # not even "no password" applies on loopback
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    client=("127.0.0.1", 1)) as c:
        r = ACTIONS[action](c, {})
        assert r.status_code == EXPECTED_OK[action], r.text


@action_names
def test_services_gated_without_terminal(eyeball_dir, gate, lock, admit, stub, env_file, action):
    """A repo without `--terminal` is no way around the password."""
    app = api.create_app(eyeball_dir, remote_token=OWNER_TOK, tester_token=TESTER_TOK,
                         devices=gate, push_sender=FakePusher(), supervisor=stub,
                         terminal_lock=lock)
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD) as c:
        owner, _ = admit(c, gate, OWNER_TOK)
        r = ACTIONS[action](c, owner)
        assert r.status_code == 403 and r.json() == LOCKED
        assert stub.started == [] and stub.stopped == []
        assert env_file.read_bytes() == ENV_TEXT
        r = ACTIONS[action](c, _unlocked(c, owner))
        assert r.status_code == EXPECTED_OK[action], r.text


def test_services_list_and_logs_stay_open(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    r = client.get("/api/services", headers=owner)
    assert r.status_code == 200 and [s["name"] for s in r.json()["services"]] == ["web", "worker"]
    assert client.get("/api/services/web/logs", headers=owner).status_code == 200
