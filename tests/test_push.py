import asyncio
import http.client
import logging
import socket
import sqlite3
import threading
import time
import urllib.error

import pytest

from eyeball import config, push, store
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.remoteauth import OWNER

TOKEN_A = "ExponentPushToken[aaa]"
TOKEN_B = "ExponentPushToken[bbb]"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


def _tokens(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.push_tokens(conn)
    finally:
        conn.close()


def _register(eyeball_dir, *tokens):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        for t in tokens:
            store.add_push_token(conn, t)
    finally:
        conn.close()


def test_a_permission_message_carries_a_title_and_no_body():
    [msg] = push.messages(["ExponentPushToken[a]"], "permission", "demo", "s1")
    assert msg == {
        "to": "ExponentPushToken[a]",
        "title": "Permission asked from demo",
        "data": {"server": "s1", "kind": "permission"},
        "sound": "default",
    }
    assert "body" not in msg


def test_a_reply_message_says_reply_from_the_project():
    [msg] = push.messages([TOKEN_A], "reply", "demo", "s1")
    assert msg["title"] == "Reply from demo"
    assert msg["data"] == {"server": "s1", "kind": "reply"}


def test_a_device_message_names_the_project():
    [msg] = push.messages([TOKEN_A], "device", "demo", "s1")
    assert msg["title"] == "Device waiting at demo"
    assert msg["data"] == {"server": "s1", "kind": "device"}
    assert "body" not in msg


def test_a_message_message_names_the_project():
    [msg] = push.messages([TOKEN_A], "message", "demo", "s1")
    assert msg["title"] == "Message from demo"
    assert msg["data"] == {"server": "s1", "kind": "message"}
    assert "body" not in msg


def test_send_returns_the_tokens_expo_says_are_not_registered():
    calls = []

    def post(url, payload):
        calls.append((url, payload))
        return {"data": [
            {"status": "ok", "id": "x"},
            {"status": "error", "message": "gone", "details": {"error": "DeviceNotRegistered"}},
        ]}

    msgs = push.messages([TOKEN_A, TOKEN_B], "reply", "p", "s")
    assert push.send(msgs, post=post) == [TOKEN_B]
    assert calls == [(push.EXPO_URL, msgs)]


def test_other_errors_do_not_drop_the_token():
    def post(url, payload):
        return {"data": [{"status": "error", "details": {"error": "MessageRateExceeded"}}]}

    assert push.send(push.messages([TOKEN_A], "reply", "p", "s"), post=post) == []


def _refused(error):
    return {"status": "error", "message": f'"{TOKEN_A}" refused', "details": {"error": error}}


def test_a_refused_push_is_one_warning_line_without_the_token(caplog):
    msgs = push.messages([TOKEN_A, TOKEN_B], "reply", "p", "s")
    with caplog.at_level(logging.WARNING, logger="eyeball"):
        push.send(msgs, post=lambda *_: {"data": [_refused("InvalidCredentials")] * 2})
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert "InvalidCredentials" in record.getMessage()
    assert "ExponentPushToken" not in caplog.text


@pytest.mark.parametrize("ticket", [
    {"status": "error"},
    {"status": "error", "details": "no"},
    _refused(f"bad {TOKEN_A}"),
    _refused(["x"]),
])
def test_a_refusal_without_a_plain_reason_is_still_logged(caplog, ticket):
    msgs = push.messages([TOKEN_A], "reply", "p", "s")
    with caplog.at_level(logging.WARNING, logger="eyeball"):
        assert push.send(msgs, post=lambda *_: {"data": [ticket]}) == []
    [record] = caplog.records
    assert "no reason given" in record.getMessage()
    assert "ExponentPushToken" not in caplog.text


def test_a_phone_that_is_gone_is_no_warning(caplog):
    msgs = push.messages([TOKEN_A], "reply", "p", "s")
    with caplog.at_level(logging.WARNING, logger="eyeball"):
        assert push.send(msgs, post=lambda *_: {"data": [_refused("DeviceNotRegistered")]}) == [TOKEN_A]
    assert caplog.records == []


def test_send_chunks_at_a_hundred_messages():
    sizes = []

    def post(url, payload):
        sizes.append(len(payload))
        return {"data": [{"status": "ok"} for _ in payload]}

    tokens = [f"ExponentPushToken[t{i}]" for i in range(250)]
    push.send(push.messages(tokens, "reply", "p", "s"), post=post)
    assert sizes == [100, 100, 50]


def test_send_with_nothing_posts_nothing():
    def post(url, payload):
        raise AssertionError("should not post")

    assert push.send([], post=post) == []


def _run(pusher, kind):
    async def go():
        pusher.notify(kind)
        await asyncio.gather(*list(pusher._pending))
    asyncio.run(go())


def test_notify_sends_to_every_registered_token_and_drops_dead_ones(eyeball_dir):
    _register(eyeball_dir, TOKEN_A, TOKEN_B)
    sent = []

    def post(url, payload):
        sent.extend(payload)
        return {"data": [
            {"status": "ok"} if m["to"] == TOKEN_A
            else {"status": "error", "details": {"error": "DeviceNotRegistered"}}
            for m in payload
        ]}

    _run(push.Pusher(eyeball_dir, post=post), "reply")
    assert sorted(m["to"] for m in sent) == [TOKEN_A, TOKEN_B]
    assert {m["data"]["server"] for m in sent} == {config.server_id(eyeball_dir)}
    assert {m["title"] for m in sent} == {f"Reply from {config.project_name(eyeball_dir)}"}
    assert _tokens(eyeball_dir) == [TOKEN_A]


def test_notify_without_tokens_sends_nothing(eyeball_dir):
    def post(url, payload):
        raise AssertionError("should not post")

    _run(push.Pusher(eyeball_dir, post=post), "reply")


@pytest.mark.parametrize("error", [
    urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution")),
    TimeoutError("timed out"),
    ConnectionResetError("reset by peer"),
    http.client.RemoteDisconnected("closed"),
])
def test_a_network_failure_is_one_warning_line_and_swallowed(eyeball_dir, caplog, error):
    _register(eyeball_dir, TOKEN_A)

    def post(url, payload):
        raise error

    with caplog.at_level(logging.WARNING, logger="eyeball"):
        _run(push.Pusher(eyeball_dir, post=post), "reply")
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert record.getMessage().startswith("could not send a reply push: ")
    assert _tokens(eyeball_dir) == [TOKEN_A]


def test_a_bug_in_the_send_still_logs_its_traceback(eyeball_dir, caplog):
    _register(eyeball_dir, TOKEN_A)

    def post(url, payload):
        raise ValueError("bad payload")

    with caplog.at_level(logging.WARNING, logger="eyeball"):
        _run(push.Pusher(eyeball_dir, post=post), "reply")
    [record] = caplog.records
    assert record.levelno == logging.ERROR
    assert record.exc_info is not None
    assert "bad payload" in caplog.text
    assert _tokens(eyeball_dir) == [TOKEN_A]


def test_a_network_failure_off_the_loop_is_one_warning_line(eyeball_dir, caplog):
    _register(eyeball_dir, TOKEN_A)

    def post(url, payload):
        raise urllib.error.URLError("no route")

    with caplog.at_level(logging.WARNING, logger="eyeball"):
        push.Pusher(eyeball_dir, post=post)._send_logged("reply")
    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert record.exc_info is None


def test_notify_returns_before_a_slow_send_finishes(eyeball_dir):
    _register(eyeball_dir, TOKEN_A)
    release = threading.Event()
    done = []

    def post(url, payload):
        release.wait(2)
        done.append(True)
        return {"data": [{"status": "ok"}]}

    pusher = push.Pusher(eyeball_dir, post=post)

    async def go():
        start = time.monotonic()
        pusher.notify("reply")
        elapsed = time.monotonic() - start
        assert elapsed < 0.5
        assert done == []
        release.set()
        await asyncio.gather(*list(pusher._pending))
        assert done == [True]
        assert pusher._pending == set()

    asyncio.run(go())


def test_notify_outside_an_event_loop_does_not_raise(eyeball_dir, caplog):
    def post(url, payload):
        raise AssertionError("should not post")

    with caplog.at_level(logging.ERROR, logger="eyeball"):
        push.Pusher(eyeball_dir, post=post).notify("reply")


def test_notify_from_a_worker_thread_sends_on_the_bound_loop(eyeball_dir):
    # A sync FastAPI route runs on a worker thread with no running loop.
    _register(eyeball_dir, TOKEN_A)
    posted = threading.Event()

    def post(url, payload):
        posted.set()
        return {"data": [{"status": "ok"}]}

    pusher = push.Pusher(eyeball_dir, post=post)

    async def go():
        pusher.bind(asyncio.get_running_loop())
        await asyncio.to_thread(pusher.notify, "message")
        for _ in range(100):
            if pusher._pending or posted.is_set():
                break
            await asyncio.sleep(0.01)
        await asyncio.gather(*list(pusher._pending))

    asyncio.run(go())
    assert posted.is_set()


def test_notify_with_no_loop_at_all_still_sends(eyeball_dir):
    _register(eyeball_dir, TOKEN_A)
    posted = threading.Event()

    def post(url, payload):
        posted.set()
        return {"data": [{"status": "ok"}]}

    push.Pusher(eyeball_dir, post=post).notify("reply")
    assert posted.wait(3)


def test_push_file_title():
    [msg] = push.messages([TOKEN_A], "file", "eyeball_tracker", "sid")
    assert msg["title"] == "File from eyeball_tracker"
    assert msg["data"] == {"server": "sid", "kind": "file"}


def test_lockout_push_title():
    [msg] = push.messages([TOKEN_A], "lockout", "eyeball_tracker", "sid")
    assert msg["title"] == "Device locked out at eyeball_tracker"
    assert msg["data"] == {"server": "sid", "kind": "lockout"}


# -- the computer's phones -------------------------------------------------


@pytest.fixture
def machine():
    m = Machine()
    gate = MachineGate(m, None)
    code = gate.mint_pairing().encode()
    m.phone = gate.check(OWNER, b"", "UA", "10.0.0.2", pair=code).device["id"]
    return m


def _push(pusher, kind="reply"):
    sent = []

    def post(url, payload):
        sent.extend(payload)
        return {"data": [{"status": "ok"}] * len(payload)}

    pusher._post = post
    _run(pusher, kind)
    return sent


def test_a_repo_buzzes_the_computers_phones_and_its_own_each_once(eyeball_dir, machine):
    _register(eyeball_dir, TOKEN_A, TOKEN_B)
    machine.add_push_token(TOKEN_B, machine.phone)
    machine.add_push_token("ExponentPushToken[ccc]", machine.phone)
    sent = _push(push.Pusher(eyeball_dir, machine=machine))
    assert sorted(m["to"] for m in sent) == [TOKEN_A, TOKEN_B, "ExponentPushToken[ccc]"]
    assert {m["data"]["server"] for m in sent} == {config.server_id(eyeball_dir)}


def test_a_new_repo_buzzes_the_computers_phone_from_the_start(eyeball_dir, machine):
    machine.add_push_token(TOKEN_A, machine.phone)
    assert [m["to"] for m in _push(push.Pusher(eyeball_dir, machine=machine))] == [TOKEN_A]


@pytest.mark.parametrize("change", [
    "DELETE FROM devices", "UPDATE devices SET state = 'denied'",
])
def test_a_phone_that_an_older_eyeball_turned_away_is_not_buzzed(eyeball_dir, machine, change):
    """0.2.1 knows nothing of the tokens here and leaves them."""
    machine.add_push_token(TOKEN_A, machine.phone)
    conn = store.connect(machine.db)
    conn.execute(change)
    conn.commit()
    conn.close()
    assert _push(push.Pusher(eyeball_dir, machine=machine)) == []


def _claim(eyeball_dir, token, device_id):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        store.add_push_token(conn, token, device_id)
    finally:
        conn.close()


@pytest.mark.parametrize("kind", ["denied", "forgotten"])
def test_a_repo_does_not_buzz_its_own_phone_once_turned_away(eyeball_dir, machine, kind):
    _claim(eyeball_dir, TOKEN_A, machine.phone)
    _register(eyeball_dir, TOKEN_B)  # from before devices existed
    pusher = push.Pusher(eyeball_dir, machine=machine)
    assert sorted(m["to"] for m in _push(pusher)) == [TOKEN_A, TOKEN_B]
    gate = MachineGate(machine, None)
    gate.deny(machine.phone) if kind == "denied" else gate.forget(machine.phone)
    assert [m["to"] for m in _push(pusher)] == [TOKEN_B]
    assert _tokens(eyeball_dir) == [TOKEN_A, TOKEN_B]


def test_a_dead_token_that_cannot_be_removed_does_not_stop_the_others(
    eyeball_dir, machine, monkeypatch, caplog
):
    _register(eyeball_dir, TOKEN_A, TOKEN_B)
    machine.add_push_token(TOKEN_A, machine.phone)
    machine.add_push_token(TOKEN_B, machine.phone)
    dead = {"status": "error", "details": {"error": "DeviceNotRegistered"}}
    real = machine.remove_push_token

    def locked_once(token):
        if token == TOKEN_A:
            raise sqlite3.OperationalError("database is locked")
        real(token)

    monkeypatch.setattr(machine, "remove_push_token", locked_once)

    def post(url, payload):
        return {"data": [dead] * len(payload)}

    with caplog.at_level(logging.WARNING, logger="eyeball"):
        _run(push.Pusher(eyeball_dir, post=post, machine=machine), "reply")
        assert _tokens(eyeball_dir) == []
        assert machine.push_tokens({machine.phone}) == [TOKEN_A]
        machine.add_push_token(TOKEN_B, machine.phone)
        push.notify_machine(machine, [], "device", {machine.phone}, post=post)
    assert machine.push_tokens({machine.phone}) == [TOKEN_A]
    assert len(caplog.records) == 2
    for record in caplog.records:
        assert record.levelno == logging.WARNING and record.exc_info is None
        assert "could not send" not in record.getMessage()
    assert "ExponentPushToken" not in caplog.text


def test_a_dead_token_is_dropped_wherever_it_is_stored(eyeball_dir, machine):
    _register(eyeball_dir, TOKEN_A, TOKEN_B)
    machine.add_push_token(TOKEN_B, machine.phone)
    machine.add_push_token("ExponentPushToken[ccc]", machine.phone)
    dead = {"status": "error", "details": {"error": "DeviceNotRegistered"}}

    def post(url, payload):
        return {"data": [{"status": "ok"} if m["to"] == TOKEN_A else dead for m in payload]}

    _run(push.Pusher(eyeball_dir, post=post, machine=machine), "reply")
    assert _tokens(eyeball_dir) == [TOKEN_A]
    assert machine.push_tokens({machine.phone}) == []


def test_a_damaged_machine_database_does_not_silence_the_repos_phones(eyeball_dir, machine):
    _claim(eyeball_dir, TOKEN_A, machine.phone)
    for path in machine.dir.glob("host.sqlite*"):
        path.write_bytes(b"not a database" * 100)
    assert [m["to"] for m in _push(push.Pusher(eyeball_dir, machine=machine))] == [TOKEN_A]
