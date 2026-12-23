"""The remote terminal lock: unlock routes and the gate on terminal routes."""

import logging
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import access, api, config, remoteauth, store, termlock
from eyeball import terminal as terminal_mod
from eyeball.devices import DeviceGate
from voice_fakes import FakeTranscribeClient

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
OWNER_TOK = "owner-tok"
TESTER_TOK = "tester-tok"
PASSWORD = "correct horse"
HOST = "localhost:7317"
NO_PASSWORD = (
    "Set a terminal password on the host with `eyeball terminal-password`. "
    "Remote devices need it to use the terminal, approve devices, connect a "
    "phone, rotate tokens, control services and open environment files."
)
LOCKED = {"detail": "the terminal is locked", "locked": True}
LOCKED_OUT = {
    "detail": "this device is locked out of the terminal; clear it from another "
    "unlocked device or on the host",
    "locked_out": True,
}


class FakePusher:
    def __init__(self):
        self.kinds = []

    def notify(self, kind):
        self.kinds.append(kind)


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def gate(eyeball_dir):
    return DeviceGate(config.db_path(eyeball_dir))


@pytest.fixture
def lock(tmp_path):
    built = termlock.TerminalLock(tmp_path / "cfg", "srv")
    built.password.set(PASSWORD)
    return built


@pytest.fixture
def pusher():
    return FakePusher()


@pytest.fixture
def voice_client():
    return FakeTranscribeClient(text="run the tests")


def _build(eyeball_dir, lock, voice_client=None, pusher=None, **kw):
    app = api.create_app(
        eyeball_dir, terminal=True, terminal_lock=lock,
        voice=True, voice_client=voice_client or FakeTranscribeClient(),
        push_sender=pusher or FakePusher(), **kw,
    )
    app.state.terminals.argv = ["/bin/sh"]
    return app


@pytest.fixture
def app(eyeball_dir, gate, lock, voice_client, pusher):
    return _build(
        eyeball_dir, lock, voice_client, pusher,
        remote_token=OWNER_TOK, tester_token=TESTER_TOK, devices=gate,
    )


def _with_host(client):
    """TestClient sends `Host: testserver` on websocket handshakes; the
    terminal's Host guard refuses it. Send the host a browser would."""
    original = client.websocket_connect

    def connect(url, *args, **kwargs):
        headers = {"host": HOST, **(kwargs.pop("headers", None) or {})}
        return original(url, *args, headers=headers, **kwargs)

    client.websocket_connect = connect
    return client


@pytest.fixture
def client(app):
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    follow_redirects=False) as started:
        yield _with_host(started)


def _unlock(client, device, password=PASSWORD):
    return client.post("/api/terminal/unlock", json={"password": password}, headers=device)


def _unlocked(client, device) -> dict:
    """The device's headers plus a fresh unlock token."""
    r = _unlock(client, device)
    assert r.status_code == 200, r.text
    return {**device, api.UNLOCK_HEADER: r.json()["token"]}


def _new_session(client, headers) -> str:
    r = client.post("/api/terminal/sessions", headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _read_until(socket, needle: bytes, tries: int = 200) -> bytes:
    seen = bytearray()
    for _ in range(tries):
        message = socket.receive()
        if message.get("bytes"):
            seen += message["bytes"]
            if needle in seen:
                return bytes(seen)
    raise AssertionError(f"never saw {needle!r}; saw {bytes(seen)!r}")


def _close_code(socket, tries: int = 200) -> int:
    for _ in range(tries):
        message = socket.receive()
        if message["type"] == "websocket.close":
            return message["code"]
    raise AssertionError("the socket never closed")


# -- loopback -----------------------------------------------------------------


def test_loopback_needs_no_unlock(eyeball_dir, lock):
    app = _build(eyeball_dir, lock)
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD) as c:
        _with_host(c)
        assert _unlock(c, {}).json() == {"token": None, "expires_in": None}
        session_id = _new_session(c, {})
        ticket = c.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
        with c.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
            socket.send_bytes(b"echo loop-ok\n")
            _read_until(socket, b"loop-ok")
        assert c.delete(f"/api/terminal/sessions/{session_id}").status_code == 200
        assert c.get("/api/config").json()["terminal_lock"] == "none"


def test_a_loopback_client_of_a_remote_server_needs_no_unlock(app, lock):
    """The auth layer marks loopback clients as the owner too; they are
    still loopback, and the lock never applies to them."""
    lock.password.clear()  # not even "no password" applies
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    client=("127.0.0.1", 1)) as c:
        session_id = _new_session(c, {})
        assert c.post(f"/api/terminal/sessions/{session_id}/ticket").status_code == 200
        assert c.get("/api/config").json()["terminal_lock"] == "none"
        assert _unlock(c, {}).json() == {"token": None, "expires_in": None}


# -- the gate -----------------------------------------------------------------


def test_remote_ticket_without_unlock_is_locked(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    session_id = _new_session(client, _unlocked(client, owner))
    r = client.post(f"/api/terminal/sessions/{session_id}/ticket", headers=owner)
    assert r.status_code == 403 and r.json() == LOCKED
    r = client.post(f"/api/terminal/sessions/{session_id}/ticket",
                    headers={**owner, api.UNLOCK_HEADER: "made-up"})
    assert r.status_code == 403 and r.json() == LOCKED


def test_unlock_then_ticket_and_attach_work(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    r = _unlock(client, owner)
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["token"], str) and body["token"]
    assert body["expires_in"] == 600
    headers = {**owner, api.UNLOCK_HEADER: body["token"]}
    session_id = _new_session(client, headers)

    touched = []
    real_touch = lock.book.touch
    lock.book.touch = lambda token: (touched.append(token), real_touch(token))
    r = client.post(f"/api/terminal/sessions/{session_id}/ticket", headers=headers)
    assert r.status_code == 200
    assert touched == [body["token"]]  # a ticket is activity
    ticket = r.json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner) as socket:
        socket.send_bytes(b"echo remote-ok\n")
        _read_until(socket, b"remote-ok")
    assert len(touched) >= 2 and set(touched) == {body["token"]}  # so is input


def test_a_ticket_dies_with_its_unlock(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket",
                         headers=headers).json()["ticket"]
    lock.book.revoke(headers[api.UNLOCK_HEADER])
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner):
            pass


def test_a_loopback_ticket_does_not_open_a_remote_socket(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    session_id = _new_session(client, _unlocked(client, owner))
    ticket = client.app.state.tickets.issue(session_id)  # no holder: loopback's
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner):
            pass


def test_voice_requires_unlock(client, gate, lock, voice_client, admit, monkeypatch):
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: "claude")
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    written = []
    client.app.state.terminals.get(session_id).write = written.append
    url = f"/api/terminal/sessions/{session_id}/voice"

    r = client.post(url, content=b"audio", headers=owner)
    assert r.status_code == 403 and r.json() == LOCKED
    assert written == [] and voice_client.clips == []

    touched = []
    real_touch = lock.book.touch
    lock.book.touch = lambda token: (touched.append(token), real_touch(token))
    r = client.post(url, content=b"audio", headers=headers)
    assert r.status_code == 200 and r.json()["injected"] is True
    assert written == [b"\x1b[200~run the tests\x1b[201~\r"]
    assert touched == [headers[api.UNLOCK_HEADER]]


def test_a_typed_message_requires_unlock_and_reading_the_chat_does_not(
    client, gate, lock, admit, monkeypatch
):
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: "claude")
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    session = client.app.state.terminals.get(session_id)
    session.chat.event({"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup",
                        "pid": session.pid},
                       terminal_mod.foreground_group(session))
    written = []
    session.write = written.append
    url = f"/api/terminal/sessions/{session_id}"

    r = client.post(f"{url}/message", json={"text": "go on"}, headers=owner)
    assert r.status_code == 403 and r.json() == LOCKED
    assert written == []
    assert client.get(f"{url}/chat", headers=owner).json()["complete"] is True
    r = client.post(f"{url}/message", json={"text": "go on"}, headers=headers)
    assert r.status_code == 200 and r.json() == {"injected": True}
    assert written == [b"\x1b[200~go on\x1b[201~\r"]


def test_voice_revoked_while_transcribing_writes_nothing(
    client, gate, lock, voice_client, admit, monkeypatch
):
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: "claude")
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    written = []
    client.app.state.terminals.get(session_id).write = written.append

    async def lock_it():
        lock.book.revoke(headers[api.UNLOCK_HEADER])

    voice_client.during = lock_it
    r = client.post(f"/api/terminal/sessions/{session_id}/voice", content=b"a", headers=headers)
    assert r.status_code == 403 and r.json() == LOCKED
    assert written == []


def test_create_and_close_session_require_unlock(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    r = client.post("/api/terminal/sessions", headers=owner)
    assert r.status_code == 403 and r.json() == LOCKED
    assert client.app.state.terminals.list() == []

    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    r = client.delete(f"/api/terminal/sessions/{session_id}", headers=owner)
    assert r.status_code == 403 and r.json() == LOCKED
    assert client.app.state.terminals.get(session_id) is not None
    assert client.delete(f"/api/terminal/sessions/{session_id}",
                         headers=headers).status_code == 200


def test_list_sessions_and_replies_stay_open(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    session_id = _new_session(client, _unlocked(client, owner))
    reply = client.app.state.terminals.get(session_id).add_reply("done")
    r = client.get("/api/terminal/sessions", headers=owner)
    assert r.status_code == 200 and [s["id"] for s in r.json()["sessions"]] == [session_id]
    r = client.get(f"/api/terminal/sessions/{session_id}/replies/{reply['id']}", headers=owner)
    assert r.status_code == 200 and r.json()["id"] == reply["id"]


# -- unlocking ----------------------------------------------------------------


def test_wrong_password_counts_down_then_423(client, gate, lock, pusher, admit, caplog):
    owner, device_id = admit(client, gate, OWNER_TOK)
    earlier = _unlocked(client, owner)
    session_id = _new_session(client, earlier)
    caplog.set_level(logging.WARNING, logger="eyeball")
    for remaining in (4, 3, 2, 1, 0):
        r = _unlock(client, owner, "wrong password!")
        assert r.status_code == 403  # never 401: the app reads that as a bad token
        assert r.json() == {"detail": "wrong password", "remaining": remaining}
    assert "Admitted" in caplog.text
    r = _unlock(client, owner)
    assert r.status_code == 423 and r.json() == LOCKED_OUT
    assert lock.ledger.is_locked_out(lock.key(device_id))
    assert pusher.kinds.count("lockout") == 1  # ("device" is the admit knocking)
    # the lockout revoked the token the device already held
    r = client.post(f"/api/terminal/sessions/{session_id}/ticket", headers=earlier)
    assert r.status_code == 403 and r.json() == LOCKED


def test_a_lockout_does_not_buzz_with_buzz_off(client, gate, pusher, admit, eyeball_dir):
    config.save(eyeball_dir, {"buzz": False})
    owner, _ = admit(client, gate, OWNER_TOK)
    for _ in range(termlock.PER_DEVICE_LIMIT):
        _unlock(client, owner, "wrong password!")
    assert "lockout" not in pusher.kinds


def test_a_right_password_resets_the_count(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    for _ in range(3):
        _unlock(client, owner, "wrong password!")
    assert _unlock(client, owner).status_code == 200
    assert _unlock(client, owner, "wrong password!").json()["remaining"] == 4


def test_global_block_429_even_with_correct_password(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    for i in range(termlock.GLOBAL_LIMIT + 1):
        lock.ledger.record_failure(f"elsewhere:{i}")
    r = _unlock(client, owner)
    assert r.status_code == 429
    assert r.json() == {"detail": "too many wrong passwords; try again later"}


def test_no_password_message_is_exact(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    lock.password.clear()
    expected = {"detail": NO_PASSWORD, "no_password": True}
    r = _unlock(client, owner)
    assert r.status_code == 403 and r.json() == expected
    r = client.post("/api/terminal/sessions", headers=headers)
    assert r.status_code == 403 and r.json() == expected


def test_lock_revokes_only_that_token(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    first = _unlocked(client, owner)
    second = _unlocked(client, owner)
    session_id = _new_session(client, first)
    r = client.post("/api/terminal/lock", headers=first)
    assert r.status_code == 204
    ticket = f"/api/terminal/sessions/{session_id}/ticket"
    assert client.post(ticket, headers=first).json() == LOCKED
    assert client.post(ticket, headers=second).status_code == 200
    assert client.post("/api/terminal/lock", headers=owner).status_code == 204


def test_token_from_device_a_rejected_for_device_b(client, gate, admit):
    a, _ = admit(client, gate, OWNER_TOK)
    b, _ = admit(client, gate, OWNER_TOK)
    a_unlocked = _unlocked(client, a)
    r = client.post("/api/terminal/sessions",
                    headers={**b, api.UNLOCK_HEADER: a_unlocked[api.UNLOCK_HEADER]})
    assert r.status_code == 403 and r.json() == LOCKED


def test_revoke_closes_open_socket(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket",
                         headers=headers).json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner) as socket:
        socket.send_bytes(b"echo before-lock\n")
        _read_until(socket, b"before-lock")
        lock.book.revoke(headers[api.UNLOCK_HEADER])  # from this, a foreign thread
        assert _close_code(socket) == api.TERMINAL_LOCKED_CODE == 4002
    session = client.app.state.terminals.get(session_id)
    assert session is not None and session.exit_status is None  # the shell lives on


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize("how", ["idle", "password_changed"])
def test_a_dead_unlock_cannot_type_before_the_sweep(client, gate, lock, admit, how):
    clock = FakeClock()
    lock.book = termlock.UnlockBook(lock.password, clock=clock)
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket",
                         headers=headers).json()["ticket"]
    session = client.app.state.terminals.get(session_id)
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner) as socket:
        written = []
        session.write = written.append
        if how == "idle":
            clock.now += termlock.IDLE_SECONDS + 1
        else:
            lock.password.set("another password")  # as from another process
        socket.send_bytes(b"echo too-late\n")
        assert _close_code(socket) == api.TERMINAL_LOCKED_CODE
    assert written == []


def test_config_reports_terminal_lock(client, gate, lock, admit, eyeball_dir):
    owner, _ = admit(client, gate, OWNER_TOK)
    assert client.get("/api/config", headers=owner).json()["terminal_lock"] == "required"
    lock.password.clear()
    assert client.get("/api/config", headers=owner).json()["terminal_lock"] == "no_password"
    with TestClient(api.create_app(eyeball_dir)) as plain:  # a loopback serve
        assert plain.get("/api/config").json()["terminal_lock"] == "none"


def test_tester_still_refused_entirely(eyeball_dir, lock):
    app = _build(eyeball_dir, lock, remote_token=OWNER_TOK, tester_token=TESTER_TOK)
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD) as c:
        c.cookies.set(remoteauth.COOKIE, TESTER_TOK)
        for path in ("/api/terminal/unlock", "/api/terminal/lock"):
            r = c.post(path, json={"password": PASSWORD})
            assert r.status_code == 403
            assert r.text == remoteauth.TESTER_REFUSAL.decode()
        assert c.get("/api/config").json()["terminal_lock"] == "none"


def test_unlock_needs_the_dashboard_header(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    client.headers.pop(api.DASHBOARD_HEADER)
    assert _unlock(client, owner).status_code == 403
    assert client.post("/api/terminal/lock", headers=owner).status_code == 403


# -- the sweep ----------------------------------------------------------------


def test_the_sweep_survives_a_failure(eyeball_dir, lock, monkeypatch, caplog):
    monkeypatch.setattr(access, "UNLOCK_SWEEP_SECONDS", 0.01)
    calls = []

    def sweep():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    lock.book.sweep = sweep
    with TestClient(_build(eyeball_dir, lock)):
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
    assert len(calls) >= 3
    assert "boom" in caplog.text


# -- device-creating actions ------------------------------------------------


def _lock_out(client, device):
    for _ in range(termlock.PER_DEVICE_LIMIT):
        _unlock(client, device, "wrong password!")


def _pending_id(client, gate) -> str:
    """A new device knocks; returns its pending id."""
    from conftest import _remote_cookies

    client.get("/api/tasks", headers=_remote_cookies(OWNER_TOK))
    return gate.list()[0]["id"]


def test_phone_link_allow_rotate_require_unlock_remotely(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    pending = _pending_id(client, gate)
    for headers in (owner, {**owner, api.UNLOCK_HEADER: "made-up"}):
        r = client.get("/api/phone-link", headers=headers)
        assert r.status_code == 403 and r.json() == LOCKED
        r = client.post(f"/api/devices/{pending}/allow", json={"name": "New"}, headers=headers)
        assert r.status_code == 403 and r.json() == LOCKED
        r = client.post("/api/tokens/tester/rotate", headers=headers)
        assert r.status_code == 403 and r.json() == LOCKED
    unlocked = _unlocked(client, owner)
    assert client.get("/api/phone-link", headers=unlocked).status_code == 200
    r = client.post(f"/api/devices/{pending}/allow", json={"name": "New"}, headers=unlocked)
    assert r.status_code == 200
    assert client.post("/api/tokens/tester/rotate", headers=unlocked).status_code == 200


def test_device_actions_say_when_no_password_is_set(client, gate, lock, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    unlocked = _unlocked(client, owner)
    lock.password.clear()
    r = client.get("/api/phone-link", headers=unlocked)
    assert r.status_code == 403 and r.json() == {"detail": NO_PASSWORD, "no_password": True}


def test_phone_link_works_on_loopback_without_unlock(app, gate, lock):
    lock.password.clear()
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    client=("127.0.0.1", 1)) as c:
        assert c.get("/api/phone-link").status_code == 200
        pending = gate.check(remoteauth.OWNER, b"", "a phone", "10.0.0.9").device["id"]
        r = c.post(f"/api/devices/{pending}/allow", json={"name": "New"})
        assert r.status_code == 200
        assert c.post("/api/tokens/tester/rotate").status_code == 200


def test_forget_and_deny_stay_ungated(client, gate, admit):
    owner, _ = admit(client, gate, OWNER_TOK)
    pending = _pending_id(client, gate)
    assert client.post(f"/api/devices/{pending}/deny", headers=owner).status_code == 200
    assert client.delete(f"/api/devices/{pending}", headers=owner).status_code == 204


def test_locked_out_device_cannot_use_device_creating_actions(client, gate, lock, admit):
    owner, device_id = admit(client, gate, OWNER_TOK)
    earlier = _unlocked(client, owner)
    pending = _pending_id(client, gate)
    _lock_out(client, owner)
    # Even a token that somehow survived the lockout's revoke is refused.
    token = lock.book.issue(lock.key(device_id))
    for headers in (earlier, {**owner, api.UNLOCK_HEADER: token}):
        r = client.get("/api/phone-link", headers=headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT
        r = client.post(f"/api/devices/{pending}/allow", json={"name": "New"}, headers=headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT
        r = client.post("/api/tokens/tester/rotate", headers=headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT


def test_locked_out_device_cannot_clear_itself(client, gate, lock, admit):
    owner, device_id = admit(client, gate, OWNER_TOK)
    _lock_out(client, owner)
    token = lock.book.issue(lock.key(device_id))
    for headers in (owner, {**owner, api.UNLOCK_HEADER: token}):
        r = client.post(f"/api/devices/{device_id}/clear-lockout", headers=headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT
    assert lock.ledger.is_locked_out(lock.key(device_id))


def test_locked_out_caller_cannot_clear_another_devices_lockout(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, b_id = admit(client, gate, OWNER_TOK)
    b_unlocked = _unlocked(client, b)
    _lock_out(client, a)
    _lock_out(client, b)
    token = lock.book.issue(lock.key(b_id))
    for headers in (b_unlocked, {**b, api.UNLOCK_HEADER: token}):
        r = client.post(f"/api/devices/{a_id}/clear-lockout", headers=headers)
        assert r.status_code == 423 and r.json() == LOCKED_OUT
    assert lock.ledger.is_locked_out(lock.key(a_id))


def test_other_unlocked_device_clears_lockout(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, _ = admit(client, gate, OWNER_TOK)
    _lock_out(client, a)
    path = f"/api/devices/{a_id}/clear-lockout"
    r = client.post(path, headers=b)  # b is not unlocked
    assert r.status_code == 403 and r.json() == LOCKED
    assert lock.ledger.is_locked_out(lock.key(a_id))
    assert client.post(path, headers=_unlocked(client, b)).status_code == 204
    assert not lock.ledger.is_locked_out(lock.key(a_id))
    assert _unlock(client, a).status_code == 200


def test_loopback_clears_lockout(app, gate, lock, admit):
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD) as remote:
        a, a_id = admit(remote, gate, OWNER_TOK)
        _lock_out(remote, a)
    with TestClient(app, base_url=f"http://{HOST}", headers=DASHBOARD,
                    client=("127.0.0.1", 1)) as c:
        assert c.post(f"/api/devices/{a_id}/clear-lockout").status_code == 204
    assert not lock.ledger.is_locked_out(lock.key(a_id))


def test_clear_lockout_needs_the_dashboard_header(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, _ = admit(client, gate, OWNER_TOK)
    _lock_out(client, a)
    unlocked = _unlocked(client, b)
    client.headers.pop(api.DASHBOARD_HEADER)
    r = client.post(f"/api/devices/{a_id}/clear-lockout", headers=unlocked)
    assert r.status_code == 403
    assert lock.ledger.is_locked_out(lock.key(a_id))


def test_forget_revokes_that_devices_unlocks(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, b_id = admit(client, gate, OWNER_TOK)
    a_token = _unlocked(client, a)[api.UNLOCK_HEADER]
    b_token = _unlocked(client, b)[api.UNLOCK_HEADER]
    assert client.delete(f"/api/devices/{a_id}", headers=b).status_code == 204
    assert not lock.book.valid(a_token, lock.key(a_id))
    assert lock.book.valid(b_token, lock.key(b_id))


def test_rotate_revokes_forgotten_devices_unlocks(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, b_id = admit(client, gate, OWNER_TOK)
    a_unlocked = _unlocked(client, a)
    b_token = _unlocked(client, b)[api.UNLOCK_HEADER]
    assert client.post("/api/tokens/owner/rotate", headers=a_unlocked).status_code == 200
    assert not lock.book.valid(b_token, lock.key(b_id))
    # the caller's device is kept, and so is its unlock
    assert lock.book.valid(a_unlocked[api.UNLOCK_HEADER], lock.key(a_id))


def test_device_list_shows_locked_out(client, gate, lock, admit):
    a, a_id = admit(client, gate, OWNER_TOK)
    b, b_id = admit(client, gate, OWNER_TOK)
    _lock_out(client, a)
    rows = {d["id"]: d for d in client.get("/api/devices", headers=b).json()["devices"]}
    assert rows[a_id]["locked_out"] is True
    assert rows[b_id]["locked_out"] is False
