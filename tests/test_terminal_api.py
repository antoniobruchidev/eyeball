import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import api, config, store
from eyeball import terminal as terminal_mod

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

# An interactive shell, not a `sleep`: Task 7's tests type into this and
# read back what it echoes.
SHELL = ["/bin/sh"]


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def app(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True)
    built.state.terminals.argv = SHELL
    return built


@pytest.fixture
def client(app):
    with TestClient(app, headers=DASHBOARD) as started:
        yield started


def test_routes_absent_without_the_flag(eyeball_dir):
    with TestClient(api.create_app(eyeball_dir), headers=DASHBOARD) as client:
        assert client.get("/api/terminal/sessions").status_code == 404
        assert client.get("/api/config").json()["terminal"] is False


def test_config_reports_the_flag_and_still_refuses_it_on_put(client, eyeball_dir):
    assert client.get("/api/config").json()["terminal"] is True
    saved = client.put(
        "/api/config", json={"base_url": "http://x", "terminal": True}
    ).json()
    assert "terminal" not in saved
    # `ConfigBody` has no `terminal` field, so the smuggled value above is
    # silently dropped by pydantic rather than rejected. `GET /api/config`
    # recomputes `terminal` from app state rather than echoing the file, so
    # it can't tell "pydantic dropped the field" from "the field was
    # accepted but not echoed" — read the persisted config directly to pin
    # that the value never reached the file at all.
    assert "terminal" not in config.load(eyeball_dir)


def test_create_list_and_delete(client):
    created = client.post("/api/terminal/sessions")
    assert created.status_code == 201
    session_id = created.json()["id"]
    assert [s["id"] for s in client.get("/api/terminal/sessions").json()["sessions"]] == [session_id]
    assert client.delete(f"/api/terminal/sessions/{session_id}").status_code == 200
    assert client.get("/api/terminal/sessions").json()["sessions"] == []


def test_a_drive_by_page_cannot_open_a_session(app):
    with TestClient(app) as no_header:
        assert no_header.post("/api/terminal/sessions").status_code == 403


def test_a_drive_by_page_cannot_get_a_ticket(app):
    with TestClient(app, headers=DASHBOARD) as client:
        session_id = client.post("/api/terminal/sessions").json()["id"]
        # Still inside the dashboard client's context, so the session
        # created above is still alive: the second client, built against
        # the same `app` but with no header, must be refused a ticket for
        # a session that genuinely exists — not one already reaped by an
        # outer context's shutdown.
        with TestClient(app) as no_header:
            refused = no_header.post(f"/api/terminal/sessions/{session_id}/ticket")
        assert refused.status_code == 403


def test_ticket_for_an_unknown_session_is_404(client):
    assert client.post("/api/terminal/sessions/nope/ticket").status_code == 404


def test_the_cap_is_a_409(client):
    for _ in range(4):
        assert client.post("/api/terminal/sessions").status_code == 201
    assert client.post("/api/terminal/sessions").status_code == 409


def _read_until(socket, needle: bytes, tries: int = 200) -> bytes:
    seen = bytearray()
    for _ in range(tries):
        message = socket.receive()
        if "bytes" in message and message["bytes"] is not None:
            seen += message["bytes"]
            if needle in seen:
                return bytes(seen)
    raise AssertionError(f"never saw {needle!r}; saw {bytes(seen)!r}")


def test_attach_echoes_what_is_typed(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    client.app.state.terminals.get(session_id)  # sanity: it exists
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"echo round-trip\n")
        assert b"round-trip" in _read_until(socket, b"round-trip")


def test_a_ticket_works_exactly_once(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}"):
        pass
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}"):
            pass
    assert caught.value.code == 1008


def test_no_ticket_is_refused(client):
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect("/api/terminal/ws"):
            pass
    assert caught.value.code == 1008


def test_a_foreign_origin_is_refused(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(
            f"/api/terminal/ws?ticket={ticket}",
            headers={"origin": "https://evil.example"},
        ):
            pass
    assert caught.value.code == 1008


def test_resize_reaches_the_child(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_text(json.dumps({"resize": {"cols": 111, "rows": 33}}))
        socket.send_bytes(b"stty size\n")
        assert b"33 111" in _read_until(socket, b"33 111")


def test_exit_frame_then_close(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"exit 3\n")
        for _ in range(200):
            message = socket.receive()
            if "text" in message and message["text"]:
                assert json.loads(message["text"])["exit"]["status"] == 3
                return
        raise AssertionError("no exit frame arrived")


def test_trailing_output_arrives_before_the_exit_frame(client):
    # Regression for Critical 1: `pump_out` and `wait_for_exit` used to be
    # two independent consumers of the same queue and two independent
    # writers to the same socket, so the exit frame could win a race
    # against the last bytes the shell ever printed. This collects
    # everything in order — unlike `test_exit_frame_then_close`, which
    # returns on the first text frame and would never notice bytes that
    # arrived late.
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"echo TRAILING-MARKER-42; exit 5\n")
        seen_bytes = bytearray()
        exit_status = None
        for _ in range(200):
            message = socket.receive()
            if message.get("bytes") is not None:
                seen_bytes += message["bytes"]
            elif message.get("text"):
                exit_status = json.loads(message["text"])["exit"]["status"]
                break
        else:
            raise AssertionError("no exit frame arrived")
        assert exit_status == 5
        assert b"TRAILING-MARKER-42" in seen_bytes


def test_smaller_client_wins_then_larger_client_regains_size_on_detach(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    big_ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    small_ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={big_ticket}") as big:
        big.send_text(json.dumps({"resize": {"cols": 200, "rows": 50}}))
        with client.websocket_connect(f"/api/terminal/ws?ticket={small_ticket}") as small:
            small.send_text(json.dumps({"resize": {"cols": 40, "rows": 10}}))
            big.send_bytes(b"stty size\n")
            assert b"10 40" in _read_until(big, b"10 40")
        # `small` has detached; the remaining client's own size must be
        # reapplied rather than leaving the pty clipped at the departed
        # client's smaller size. `sleep 0.2` gives the server-side detach
        # (which runs on the disconnect the `with` block just sent) time
        # to land before the command runs, the same pattern
        # `test_winsize_is_what_the_child_sees` in test_terminal.py uses.
        big.send_bytes(b"sleep 0.2; stty size\n")
        assert b"50 200" in _read_until(big, b"50 200")


def test_malformed_frames_are_ignored_and_the_connection_stays_usable(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_text(json.dumps({"resize": {"cols": -1, "rows": 24}}))
        socket.send_text(json.dumps({"resize": "x"}))
        socket.send_text("not json at all")
        socket.send_bytes(b"echo still-alive\n")
        assert b"still-alive" in _read_until(socket, b"still-alive")


def test_eviction_closes_the_socket_and_the_session_survives(client):
    # A slow viewer must not be left attached to a dead `pump_out`
    # forever (the socket would just go silent with no indication
    # anything happened). Nothing in the TestClient harness can actually
    # reproduce a slow *reader* — its outbound transport is an unbounded
    # in-memory stream, so `pump_out` never blocks on `send_bytes` no
    # matter how much this test declines to `receive()` — so eviction is
    # driven by hand through the real `_fan_out`, the same way
    # `tests/test_terminal.py::test_a_client_that_never_drains_is_evicted`
    # does: `CLIENT_QUEUE_FRAMES + 1` calls deterministically cross the
    # cap on the last one, since the queue starts with nothing buffered
    # to seed it. `socket.portal.call(...)` runs that loop on the
    # server's own event loop rather than the test thread — required for
    # touching a `Session` that `pump_out` is concurrently reading from —
    # and, having no `await` inside it, runs atomically: `pump_out`
    # cannot interleave and drain anything mid-loop.
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    session = client.app.state.terminals.get(session_id)
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:

        async def _evict():
            for _ in range(terminal_mod.CLIENT_QUEUE_FRAMES + 1):
                session._fan_out(b"x")

        async def _drain_until_close(timeout: float = 3.0) -> int | None:
            """Read messages until the socket closes, or fail loudly.

            `socket.receive_bytes()`'s underlying read is an unbounded
            anyio memory-stream receive with no timeout of its own: if a
            future regression ever dropped the eviction path's
            `socket.close()`, draining it would block forever instead of
            failing — hanging the whole pytest run, not just this test,
            since there is no pytest-timeout here. `asyncio.timeout`
            turns that hang into one named assertion instead. Three
            seconds is well past what a local eviction ever takes, but
            short enough not to make a real regression expensive to
            discover.
            """
            try:
                async with asyncio.timeout(timeout):
                    while True:
                        message = await socket._send_rx.receive()
                        if message["type"] == "websocket.close":
                            return message.get("code")
            except TimeoutError:
                raise AssertionError(
                    "socket never closed after eviction"
                ) from None

        socket.portal.call(_evict)
        code = socket.portal.call(_drain_until_close)
    assert code == 1013
    # Eviction drops this viewer, not the shell: cross-check the
    # session's own bookkeeping (`exit_status`, set by `_finish()`)
    # against the real OS process, so a bug in that bookkeeping can't
    # leave this assertion passing over a dead child.
    assert session.exit_status is None
    assert session.proc.poll() is None
    assert client.app.state.terminals.get(session_id) is session
