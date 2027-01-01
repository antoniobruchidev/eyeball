"""The remote terminal lock: unlock routes and the gate on terminal routes."""

import json
import logging
import threading
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import access, api, ask_hook, config, questions, remoteauth, store, termlock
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
    assert touched == []  # attaching is no activity
    ticket = r.json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner) as socket:
        socket.send_bytes(b"\x1b[?1;2c")
        socket.send_text(json.dumps({"resize": {"cols": 90, "rows": 30}}))
        socket.send_bytes(b"\x15echo remote-ok\n")
        _read_until(socket, b"remote-ok")
    assert len(touched) == 1 and set(touched) == {body["token"]}  # input is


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
    client.app.state.questions.announce(session, {"pid": session.pid})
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


# -- Claude's permission questions ------------------------------------------------

BASH = {"command": "make deploy"}


def _ask(client, session_id, tool="Bash", tool_input=None, cut=False):
    """A question, as `eyeball ask` reports it from this computer."""
    session = client.app.state.terminals.get(session_id)
    tool_input = tool_input or BASH
    return client.app.state.questions.open(session, {
        "session_id": "s1", "pid": session.pid, "at": time.monotonic(), "tool": tool, "input": tool_input,
        "cut": cut, "call": ask_hook.fingerprint(tool, tool_input)})


def _fetched(client, session_id, question):
    return client.app.state.questions.poll(client.app.state.terminals.get(session_id), question)["answer"]


@pytest.fixture
def asking(client, gate, admit):
    """An approved device, its headers with an unlock, and an open question."""
    owner, device_id = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    question = _ask(client, session_id)
    return owner, headers, session_id, question, f"/api/terminal/sessions/{session_id}"


@pytest.mark.parametrize("allow", [True, False])
def test_an_approved_unlocked_device_answers_once(client, asking, allow):
    owner, headers, session_id, question, url = asking
    r = client.post(f"{url}/questions/{question}/answer", json={"allow": allow}, headers=headers)
    assert r.status_code == 200 and r.json() == {"answered": True}
    assert client.get(f"{url}/chat", headers=headers).json()["questions"] == []
    r = client.post(f"{url}/questions/{question}/answer", json={"allow": not allow}, headers=headers)
    assert r.status_code == 409 and r.json()["reason"] == "already_answered"
    assert _fetched(client, session_id, question) == {"allow": allow}
    r = client.post(f"{url}/questions/q_unknown/answer", json={"allow": True}, headers=headers)
    assert r.status_code == 409 and r.json()["reason"] == "already_answered"


def test_an_answer_that_was_taken_is_use(client, asking):
    _, headers, session_id, question, url = asking
    session = client.app.state.terminals.get(session_id)
    session.last_used_at = 0.0
    r = client.post(f"{url}/questions/q_unknown/answer", json={"allow": True}, headers=headers)
    assert r.status_code == 409 and session.last_used_at == 0.0
    client.post(f"{url}/questions/{question}/answer", json={"allow": False}, headers=headers)
    assert session.last_used_at > 0.0


@pytest.mark.parametrize("path", ["answer", "hide"])
def test_answering_needs_the_unlock_of_this_very_device(client, gate, admit, asking, lock, path):
    owner, headers, session_id, question, url = asking
    other, _ = admit(client, gate, OWNER_TOK)
    stolen = {**other, api.UNLOCK_HEADER: headers[api.UNLOCK_HEADER]}
    for wrong in (owner, {**owner, api.UNLOCK_HEADER: "nonsense"}, stolen):
        r = client.post(f"{url}/questions/{question}/{path}", json={"allow": True}, headers=wrong)
        assert r.status_code == 403 and r.json() == LOCKED
    assert _fetched(client, session_id, question) is None
    assert client.get(f"{url}/chat", headers=owner).json()["questions"][0]["hidden"] is False


@pytest.mark.parametrize("path", ["answer", "hide"])
def test_without_a_terminal_password_nobody_answers(client, asking, lock, path):
    owner, headers, session_id, question, url = asking
    lock.password.clear()
    r = client.post(f"{url}/questions/{question}/{path}", json={"allow": True}, headers=headers)
    assert r.status_code == 403 and r.json()["detail"] == NO_PASSWORD
    assert _fetched(client, session_id, question) is None
    [card] = client.get(f"{url}/chat", headers=headers).json()["questions"]
    assert card["input"] is None


@pytest.mark.parametrize("path", ["answer", "hide"])
@pytest.mark.parametrize("who", ["tester", "pending", "denied", "loopback", "no header"])
def test_who_may_not_answer(client, app, gate, admit, asking, who, path):
    owner, headers, session_id, question, url = asking
    unlock = {api.UNLOCK_HEADER: headers[api.UNLOCK_HEADER]}
    caller = client
    if who == "tester":
        wrong, _ = admit(client, gate, TESTER_TOK)
    elif who == "pending":
        wrong = {"cookie": owner["cookie"].split(";")[0]}
    elif who == "denied":
        wrong, device_id = admit(client, gate, OWNER_TOK)
        gate.deny(device_id)
    elif who == "loopback":
        caller, wrong = TestClient(app, base_url=f"http://{HOST}", client=("127.0.0.1", 5000)), {
            **DASHBOARD, **headers}
    else:
        caller, wrong = TestClient(app, base_url=f"http://{HOST}"), headers
    r = caller.post(f"{url}/questions/{question}/{path}", json={"allow": True}, headers={**unlock, **wrong})
    assert r.status_code in (401, 403)
    assert _fetched(client, session_id, question) is None
    assert client.get(f"{url}/chat", headers=headers).json()["questions"][0]["hidden"] is False


def test_the_answer_handler_checks_the_role_itself(client, asking, monkeypatch):
    owner, headers, session_id, question, url = asking
    monkeypatch.setattr(remoteauth, "may_chat", lambda role: False)
    assert client.post(f"{url}/questions/{question}/answer", json={"allow": True}, headers=headers).status_code == 403
    assert _fetched(client, session_id, question) is None


def test_an_unlock_that_ends_while_the_answer_is_sent_takes_nothing(client, asking, lock, monkeypatch):
    owner, headers, session_id, question, url = asking

    def body():
        yield b'{"allow": '
        lock.book.revoke(headers[api.UNLOCK_HEADER])
        yield b"true}"

    r = client.post(f"{url}/questions/{question}/answer", content=body(), headers=headers)
    assert r.status_code == 403 and r.json() == LOCKED
    assert _fetched(client, session_id, question) is None


def test_two_phones_answer_at_once_and_one_counts(client, gate, admit, asking):
    owner, headers, session_id, _, url = asking
    second = _unlocked(client, admit(client, gate, OWNER_TOK)[0])
    for _ in range(10):
        question = _ask(client, session_id)
        both, results = threading.Barrier(2), []

        def one(who, allow):
            both.wait()
            r = client.post(f"{url}/questions/{question}/answer", json={"allow": allow}, headers=who)
            results.append((r.status_code, allow))

        threads = [threading.Thread(target=one, args=args) for args in ((headers, True), (second, False))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert sorted(status for status, _ in results) == [200, 409]
        [winner] = [allow for status, allow in results if status == 200]
        assert _fetched(client, session_id, question) == {"allow": winner}


@pytest.mark.parametrize("tool, tool_input", [
    ("Bash", BASH), ("ExitPlanMode", {"plan": "All of it"}),
    ("AskUserQuestion", {"questions": [{"question": "Which?"}]})])
def test_a_locked_phone_sees_only_the_tool(client, asking, tool, tool_input):
    owner, headers, session_id, _, url = asking
    question = _ask(client, session_id, tool, tool_input)
    locked = client.get(f"{url}/chat", headers=owner).json()["questions"][-1]
    assert (locked["id"], locked["tool"], locked["input"]) == (question, tool, None)
    assert client.get(f"{url}/chat", headers=headers).json()["questions"][-1]["input"] == tool_input


def test_options_are_answered_with_their_answers(client, asking):
    owner, headers, session_id, _, url = asking
    question = _ask(client, session_id, "AskUserQuestion", {"questions": [{"question": "Which?"}]})
    answer = f"{url}/questions/{question}/answer"
    assert client.post(answer, json={"allow": True}, headers=headers).status_code == 400
    assert client.post(answer, json={"answers": {"Which?": "Red"}}, headers=headers).status_code == 200
    assert _fetched(client, session_id, question) == {"answers": {"Which?": "Red"}}


@pytest.mark.parametrize("content, status", [
    (b"", 400), (b"[]", 400), (b"{", 400), (b'{"allow": 1}', 400), (b"[" * 60_000, 400),
    (b'{"allow": true, "x": 1}', 400), (b"x" * 70_000, 413)])
def test_a_broken_answer_is_refused(client, asking, content, status):
    owner, headers, session_id, question, url = asking
    r = client.post(f"{url}/questions/{question}/answer", content=content, headers=headers)
    assert r.status_code == status
    assert _fetched(client, session_id, question) is None


def test_the_reasons_why_only_the_terminal_can_answer(client, asking, monkeypatch):
    owner, headers, session_id, _, url = asking
    question = _ask(client, session_id, cut=True)
    r = client.post(f"{url}/questions/{question}/answer", json={"allow": True}, headers=headers)
    assert r.status_code == 409 and r.json()["reason"] == "cut"
    monkeypatch.setattr(questions, "WAITING", -1)
    r = client.post(f"{url}/questions/{question}/answer", json={"allow": False}, headers=headers)
    assert r.status_code == 409 and r.json()["reason"] == "terminal_only"
    assert client.get(f"{url}/chat", headers=headers).json()["questions"][-1]["answerable"] is False


def test_no_command_and_no_answer_reaches_a_log(client, app, asking, caplog):
    caplog.set_level("DEBUG")
    owner, headers, session_id, _, url = asking
    session = client.app.state.terminals.get(session_id)
    token = {"x-eyeball-reply-token": session.reply_token}
    here = TestClient(app, base_url=f"http://{HOST}", client=("127.0.0.1", 5000))
    for tool, tool_input, answer in (
            ("Bash", {"command": "hush-hush"}, {"allow": True}),
            ("AskUserQuestion", {"questions": [{"question": "hush-hush?"}]}, {"answers": {"hush-hush?": "hush-hush!"}})):
        made = here.post(f"{url}/questions", headers=token, json={
            "event": "PermissionRequest", "session_id": "s1", "pid": session.pid, "at": time.monotonic(),
            "tool": tool, "input": tool_input, "cut": False, "call": ask_hook.fingerprint(tool, tool_input)})
        question = made.json()["id"]
        assert "hush-hush" in client.get(f"{url}/chat", headers=headers).text
        r = client.post(f"{url}/questions/{question}/answer", json=answer, headers=headers)
        assert r.status_code == 200
        assert here.get(f"{url}/questions/{question}", headers=token).json()["answer"] == answer
        assert here.post(f"{url}/questions/{question}/taken", headers=token).status_code == 200
    assert "hush-hush" not in caplog.text


def test_a_card_put_away_stays_a_question(client, asking):
    owner, headers, session_id, question, url = asking
    r = client.post(f"{url}/questions/{question}/hide", headers=headers)
    assert r.status_code == 200 and r.json() == {"hidden": True}
    assert client.get(f"{url}/chat", headers=headers).json()["questions"][0]["hidden"] is True
    assert client.app.state.questions.blocks_text(client.app.state.terminals.get(session_id))
    r = client.post(f"{url}/questions/q_unknown/hide", headers=headers)
    assert r.status_code == 409 and r.json()["reason"] == "already_answered"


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


def test_coming_back_by_itself_is_no_use_of_the_unlock(client, gate, lock, admit):
    """A page that loses its connection again and again, with nobody there, must lock."""
    clock = FakeClock()
    lock.book = termlock.UnlockBook(lock.password, clock=clock)
    owner, _ = admit(client, gate, OWNER_TOK)
    headers = _unlocked(client, owner)
    session_id = _new_session(client, headers)
    issued = clock.now
    lock.book.touch(headers[access.UNLOCK_HEADER])

    def come_back():
        return client.post(f"/api/terminal/sessions/{session_id}/ticket", headers=headers)

    for _ in range(2):
        clock.now += 250
        ticket = come_back().json()["ticket"]
        with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}", headers=owner) as socket:
            socket.send_text('{"resize": {"cols": 90, "rows": 30}}')
            socket.receive()
    clock.now = issued + termlock.IDLE_SECONDS + 1
    r = come_back()
    assert (r.status_code, r.json()) == (403, LOCKED)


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
