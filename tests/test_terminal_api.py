import asyncio
import json
import os
import threading
import time
import urllib.request

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import api, ask_hook, config, questions, remoteauth, store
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


# TestClient's own default is `http://testserver`, and with `--terminal`
# on that Host is refused — which is the point of `_HostGuardMiddleware`
# and is pinned by `test_a_rebound_host_is_refused` below. Every client
# here therefore speaks to the app under a name the app actually answers
# to, the same way a browser on the machine would.
LOOPBACK_HOST = "localhost:7317"
LOOPBACK_URL = f"http://{LOOPBACK_HOST}"


def _dial_under_a_real_host(client):
    """Make the test client send the `Host` a browser would.

    Starlette's TestClient hardcodes `Host: testserver` on websocket
    handshakes whatever `base_url` says, and with `--terminal` on an
    unrecognised Host is refused — that is the whole of
    `_HostGuardMiddleware`. A browser always sends the host it dialled;
    this makes the test client do the same without every call site
    repeating it, while still letting a test override it deliberately.
    """
    original = client.websocket_connect

    def connect(url, *args, **kwargs):
        headers = {"host": LOOPBACK_HOST, **(kwargs.pop("headers", None) or {})}
        return original(url, *args, headers=headers, **kwargs)

    client.websocket_connect = connect
    return client


@pytest.fixture
def client(app):
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as started:
        yield _dial_under_a_real_host(started)


def test_routes_absent_without_the_flag(eyeball_dir):
    with TestClient(api.create_app(eyeball_dir), headers=DASHBOARD) as client:
        assert client.get("/api/terminal/sessions").status_code == 404
        assert client.get("/api/config").json()["terminal"] is False
        # The socket is the scope that matters — an HTTP 404 says nothing
        # about whether the websocket route exists, and the websocket is
        # the one that carries keystrokes.
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/api/terminal/ws?ticket=x"):
                pass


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
    with TestClient(app, base_url=LOOPBACK_URL) as no_header:
        assert no_header.post("/api/terminal/sessions").status_code == 403


def test_a_drive_by_page_cannot_get_a_ticket(app):
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        session_id = client.post("/api/terminal/sessions").json()["id"]
        # Still inside the dashboard client's context, so the session
        # created above is still alive: the second client, built against
        # the same `app` but with no header, must be refused a ticket for
        # a session that genuinely exists — not one already reaped by an
        # outer context's shutdown.
        with TestClient(app, base_url=LOOPBACK_URL) as no_header:
            refused = no_header.post(f"/api/terminal/sessions/{session_id}/ticket")
        assert refused.status_code == 403


def test_ticket_for_an_unknown_session_is_404(client):
    assert client.post("/api/terminal/sessions/nope/ticket").status_code == 404


def test_the_cap_is_a_409(client):
    for _ in range(10):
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
    # The refusal is only half of it: the ticket is single-use, so
    # redeeming before checking Origin would spend a legitimate tab's
    # ticket on a request that was always going to be refused, forcing it
    # to mint another. Without this assertion the two checks could be
    # reordered and the test would still pass.
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"echo unspent\n")
        assert b"unspent" in _read_until(socket, b"unspent")


def test_a_rebound_host_is_refused(client, app):
    """Important 6: DNS rebinding defeats every other guard here.

    Under rebinding the browser thinks the attacker's page and this server
    share an origin, so the dashboard header rides along with no preflight
    and `_origin_ok` passes — the attacker's Origin really does match the
    attacker's Host. `Host` is the header the attack cannot forge.
    """
    rebound = {"host": "evil.example", "origin": "http://evil.example"}
    assert client.post("/api/terminal/sessions", headers=rebound).status_code == 421

    # And the socket, which is the scope that would carry the keystrokes.
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(
            f"/api/terminal/ws?ticket={ticket}", headers=rebound
        ):
            pass
    assert caught.value.code == 1008


def test_the_bound_host_and_ip_literals_are_allowed(eyeball_dir):
    """The allowlist has to leave the real ways in open.

    An IP literal is always allowed: there is no DNS lookup to rebind for
    one, so an attacker's page can never produce it, and it is how a
    `--host 0.0.0.0` bind is reached from another device.
    """
    built = api.create_app(eyeball_dir, terminal=True, bind_host="0.0.0.0")
    built.state.terminals.argv = SHELL
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as c:
        assert c.get("/api/terminal/sessions").status_code == 200
        assert c.get(
            "/api/terminal/sessions", headers={"host": "100.64.0.7:7317"}
        ).status_code == 200
        assert c.get(
            "/api/terminal/sessions", headers={"host": "[::1]:7317"}
        ).status_code == 200
        assert c.get(
            "/api/terminal/sessions", headers={"host": "0.0.0.0:7317"}
        ).status_code == 200


def test_a_named_allowed_host_is_accepted(eyeball_dir):
    """`--allowed-host` extends the allowlist by exact name, with the same
    port handling the bound host already gets — a browser dialling the
    MagicDNS name with or without an explicit port must both work.
    """
    built = api.create_app(
        eyeball_dir, terminal=True, bind_host="0.0.0.0",
        allowed_hosts=["yourbox.tailnet.ts.net"],
    )
    built.state.terminals.argv = SHELL
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as c:
        assert c.get(
            "/api/terminal/sessions", headers={"host": "yourbox.tailnet.ts.net"}
        ).status_code == 200
        assert c.get(
            "/api/terminal/sessions",
            headers={"host": "yourbox.tailnet.ts.net:7317"},
        ).status_code == 200


def test_a_host_not_on_the_allowlist_is_still_refused(eyeball_dir):
    """Naming one host does not open the door to every host — only the
    exact name passed to `--allowed-host` is admitted."""
    built = api.create_app(
        eyeball_dir, terminal=True, bind_host="0.0.0.0",
        allowed_hosts=["yourbox.tailnet.ts.net"],
    )
    built.state.terminals.argv = SHELL
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as c:
        assert c.get(
            "/api/terminal/sessions",
            headers={"host": "otherbox.tailnet.ts.net"},
        ).status_code == 421


def test_an_attacker_host_is_refused_even_with_a_legitimate_name_allowed(eyeball_dir):
    """The point of the whole feature: naming a real host must not widen
    the guard into accepting a name an attacker controls.
    """
    built = api.create_app(
        eyeball_dir, terminal=True, bind_host="0.0.0.0",
        allowed_hosts=["yourbox.tailnet.ts.net"],
    )
    built.state.terminals.argv = SHELL
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as c:
        rebound = {"host": "evil.example", "origin": "http://evil.example"}
        assert c.post(
            "/api/terminal/sessions", headers=rebound
        ).status_code == 421
        # And the legitimate name still works alongside the refusal above.
        assert c.get(
            "/api/terminal/sessions", headers={"host": "yourbox.tailnet.ts.net"}
        ).status_code == 200


def test_a_suffix_of_an_allowed_host_is_not_a_match(eyeball_dir):
    """Pins the invariant the whole allowlist rests on: membership is exact,
    never a suffix or subdomain check.

    A mutation of `_host_is_allowed` from `name in allowed` to something
    like `name == a or name.endswith("." + a)` would pass every other test
    here — the existing negative cases (`otherbox.tailnet.ts.net`,
    `evil.example`) are not subdomains of anything allowed, so nothing
    would notice. The case that actually matters: `localhost` is in the
    allowlist unconditionally, with or without `--allowed-host`, and
    `evil.localhost` is a registrable, resolvable name on many resolvers
    — exactly the rebinding-to-RCE door this guard exists to hold shut.
    If suffix matching ever crept in, that name would be silently
    admitted.
    """
    built = api.create_app(
        eyeball_dir, terminal=True, bind_host="0.0.0.0",
        allowed_hosts=["yourbox.tailnet.ts.net"],
    )
    built.state.terminals.argv = SHELL
    with TestClient(built, base_url="http://127.0.0.1:7317", headers=DASHBOARD) as c:
        # A subdomain of a name --allowed-host actually listed.
        assert c.get(
            "/api/terminal/sessions",
            headers={"host": "evil.yourbox.tailnet.ts.net"},
        ).status_code == 421
        # A subdomain of `localhost`, which is allowed unconditionally —
        # the case that matters most, since it needs no flag at all.
        assert c.get(
            "/api/terminal/sessions", headers={"host": "evil.localhost"}
        ).status_code == 421
        # A name that merely ends with an allowed name, no dot boundary
        # at all — not even the shape of a subdomain.
        assert c.get(
            "/api/terminal/sessions",
            headers={"host": "notyourbox.tailnet.ts.net"},
        ).status_code == 421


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


def test_an_unparseable_resize_is_dropped_rather_than_clamped(client):
    """One client's size is everyone's size, so garbage must change nothing.

    `_clamp_size` used to coerce an unreadable value to its floor, which
    meant `{"cols": "abc", "rows": "abc"}` reflowed every attached viewer
    to a 2x2 pty. Numeric out-of-range values are still clamped — that is
    a size, just an impossible one.
    """
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:

        async def _read_until_or_timeout(needle: bytes, timeout: float = 3.0) -> bytes:
            """Like `_read_until`, but a needle that never arrives fails
            loudly instead of hanging.

            `_read_until` bounds its own iteration count, but each
            iteration calls `socket.receive()`, which blocks on an
            unbounded anyio memory-stream read with no timeout of its
            own. Against pre-fix code — where a garbage resize silently
            reflowed the pty to 2x2 instead of leaving it alone — `stty
            size` never prints "25 90" again, and this test hung until
            something outside pytest killed it, rather than reporting the
            regression. Same fix as `_drain_until_close` above:
            `asyncio.timeout` turns the hang into one named assertion.
            """
            seen = bytearray()
            try:
                async with asyncio.timeout(timeout):
                    while True:
                        message = await socket._send_rx.receive()
                        if message.get("bytes") is not None:
                            seen += message["bytes"]
                            if needle in seen:
                                return bytes(seen)
            except TimeoutError:
                raise AssertionError(
                    f"never saw {needle!r}; saw {bytes(seen)!r}"
                ) from None

        socket.send_text(json.dumps({"resize": {"cols": 90, "rows": 25}}))
        socket.send_bytes(b"stty size\n")
        assert b"25 90" in socket.portal.call(_read_until_or_timeout, b"25 90")
        socket.send_text(json.dumps({"resize": {"cols": "abc", "rows": "abc"}}))
        socket.send_bytes(b"stty size\n")
        # Unchanged: the frame was dropped whole, not read as "the
        # smallest terminal you can make".
        assert b"25 90" in socket.portal.call(_read_until_or_timeout, b"25 90")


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


def test_sessions_list_reports_the_agent_field(client):
    client.post("/api/terminal/sessions")
    sessions = client.get("/api/terminal/sessions").json()["sessions"]
    assert sessions[0]["agent"] is None  # the fixture runs /bin/sh


def _ticket(client, session_id):
    return client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]


def test_a_passive_socket_gets_a_size_frame_and_cannot_type(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    session = client.app.state.terminals.get(session_id)
    written = []
    real_write = session.write
    session.write = lambda data: written.append(data)
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}&passive=1") as socket:
        size = None
        for _ in range(50):
            message = socket.receive()
            if message.get("text"):
                size = json.loads(message["text"])["size"]
                break
        assert size is not None and set(size) == {"cols", "rows"}
        socket.send_bytes(b"echo typed\n")
        socket.send_text(json.dumps({"resize": {"cols": 33, "rows": 11}}))
        # A round trip on an interactive socket proves the passive frames were
        # processed (and dropped) before we look.
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}") as desk:
        desk.send_bytes(b"echo done-marker\n")
    session.write = real_write
    assert b"echo done-marker\n" in written
    assert b"echo typed\n" not in written
    assert session.size != (33, 11)


def test_an_interactive_socket_gets_no_size_frame(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}") as socket:
        socket.send_bytes(b"echo plain\n")
        seen_text = []
        seen = bytearray()
        for _ in range(200):
            message = socket.receive()
            if message.get("text"):
                seen_text.append(message["text"])
            if message.get("bytes"):
                seen += message["bytes"]
                # Once in the echoed command, once in its output.
                if seen.count(b"plain") >= 2:
                    break
        assert seen_text == []


def test_owner_input_stamps_last_input_at(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    session = client.app.state.terminals.get(session_id)
    assert session.last_input_at is None
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        socket.send_bytes(b"echo stamped\n")
        _read_until(socket, b"stamped")
    assert session.last_input_at is not None


def test_attaching_to_an_exited_kept_session_replays_then_sends_the_exit_frame(client):
    # A finished handoff tab stays listed; opening it must still show its
    # scrollback and then say it ended, so the dashboard can mark it done.
    async def run_to_the_end():
        session = client.app.state.terminals.create(
            argv=["/bin/sh", "-c", "echo kept-output; exit 3"], keep=True
        )
        async with asyncio.timeout(10):
            await session.exited.wait()
        return session

    session = client.portal.call(run_to_the_end)
    assert session.exit_status == 3
    ticket = _ticket(client, session.id)
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        seen = b""
        exit_frame = None
        while exit_frame is None:
            message = socket.receive()
            if message.get("bytes"):
                seen += message["bytes"]
            elif message.get("text"):
                exit_frame = json.loads(message["text"])
        assert b"kept-output" in seen
        assert exit_frame == {"exit": {"status": 3}}


def test_list_reports_foreground_and_prompt(client):
    opened = client.post("/api/terminal/sessions").json()
    assert opened["foreground_agent"] is None
    assert isinstance(opened["at_prompt"], bool)
    row = client.get("/api/terminal/sessions").json()["sessions"][0]
    assert row["foreground_agent"] is None  # the fixture runs /bin/sh
    assert isinstance(row["at_prompt"], bool)


# -- the chat with Claude --------------------------------------------------------

HOOK_ROUTES = [
    ("POST", "replies", {"text": "hi"}),
    ("POST", "notices", {"message": "Claude needs your permission"}),
    ("POST", "handoffs", {"command": "true", "reason": None, "cwd": "/"}),
    ("POST", "handoffs/events", {"event": "Stop"}),
    ("GET", "handoffs/h_00000000", None),
    ("POST", "chat/events", {"hook_event_name": "SessionStart", "session_id": "s1"}),
    ("POST", "questions", {"event": "SessionStart", "session_id": "s1"}),
    ("GET", "questions/q_00000000", None),
    ("POST", "questions/q_00000000/taken", None),
]


@pytest.fixture
def claude_in_front(monkeypatch):
    # The shell stands in for Claude: it is what the terminal has in front.
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: "claude")


def _open(client):
    """A session, what is written to it, and a way to report as its hooks do."""
    session_id = client.post("/api/terminal/sessions").json()["id"]
    session = client.app.state.terminals.get(session_id)
    written = []
    session.write = written.append

    def hook(name, path="chat/events", claude="s1", **fields):
        body = {"hook_event_name": name, "session_id": claude, "pid": session.pid, **fields} if name else fields
        r = client.post(f"/api/terminal/sessions/{session_id}/{path}", json=body,
                        headers={"x-eyeball-reply-token": session.reply_token})
        assert r.status_code < 300, r.text
        if name == "SessionStart" and path == "chat/events":  # `eyeball ask` runs then too
            hook(None, "questions", event=name, session_id=claude, pid=body["pid"], at=body.get("at"))
        return r

    return f"/api/terminal/sessions/{session_id}", written, hook


def _remote(app, token):
    client = TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD)
    client.cookies.set(remoteauth.COOKIE, token)
    return client


@pytest.fixture
def shared_app(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True, remote_token="owner-tok",
                           tester_token="tester-tok", probe_token="probe-tok")
    built.state.terminals.argv = SHELL
    return built


def _here(app):
    return TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD, client=("127.0.0.1", 5000))


@pytest.mark.parametrize("method, path, body", HOOK_ROUTES)
def test_hook_routes_refuse_another_computer_even_with_the_token(shared_app, method, path, body):
    with _here(shared_app) as here:
        session_id = here.post("/api/terminal/sessions").json()["id"]
        url = f"/api/terminal/sessions/{session_id}/{path}"
        token = {"x-eyeball-reply-token": shared_app.state.terminals.get(session_id).reply_token}
        away = _remote(shared_app, "owner-tok")
        for claimed in ({}, {"x-forwarded-for": "127.0.0.1"}):
            r = away.request(method, url, json=body, headers={**token, **claimed})
            assert r.status_code == 403
            assert r.json() == {"detail": "Claude's hooks report from this computer only"}
        # The same call from here gets past the lock (the made-up handoff and
        # its folder outside the repo are then refused for what they are).
        assert here.request(method, url, json=body, headers=token).status_code not in (401, 403)


@pytest.mark.parametrize("path, headers, status", [
    ("chat/events", {}, 403), ("chat/events", {"x-eyeball-reply-token": "wrong"}, 403),
    ("questions", {}, 403), ("questions", {"x-eyeball-reply-token": "wrong"}, 403)])
def test_a_chat_event_needs_the_sessions_token(client, path, headers, status):
    url, _, _ = _open(client)
    assert client.post(f"{url}/{path}", json={}, headers=headers).status_code == status


def test_a_malformed_or_huge_chat_event_is_refused(client):
    url, _, _ = _open(client)
    session = client.app.state.terminals.get(url.rsplit("/", 1)[1])
    token = {"x-eyeball-reply-token": session.reply_token}
    for body in (b"[]", b"{", b"{}", b"\xff", b"[" * 200_000):
        assert client.post(f"{url}/chat/events", content=body, headers=token).status_code == 400
    big = b"x" * (2 * 1024 * 1024 + 1)
    assert client.post(f"{url}/chat/events", content=big, headers=token).status_code == 413


def test_the_chat_as_the_phone_reads_it(client, claude_in_front):
    url, _, hook = _open(client)
    empty = client.get(f"{url}/chat").json()
    assert empty == {"chat": empty["chat"], "messages": [], "state": "idle", "questions": [],
                     "complete": False}
    hook("SessionStart", source="startup")
    hook("UserPromptSubmit", prompt="run the tests")
    got = client.get(f"{url}/chat").json()
    assert got["state"] == "working" and got["complete"] is True
    seen = got["messages"][-1]["seq"]
    hook("MessageDisplay", message_id="m", index=0, delta="They pass.", final=True)
    hook("Stop", last_assistant_message="They pass.")
    got = client.get(f"{url}/chat?after={seen}").json()
    [message] = got["messages"]
    assert message["markdown"] == "They pass." and message["who"] == "claude" and message["final"]
    assert message["segments"][0]["text"] == "They pass."
    assert got["state"] == "idle"


def test_the_chat_is_not_the_replies(client, claude_in_front):
    """The older way, for reading aloud and Catch up, stays as it was."""
    url, _, hook = _open(client)
    hook(None, "replies", text="They pass.")
    assert client.get(f"{url}/chat").json()["messages"] == []
    hook("Stop", last_assistant_message="They pass.")
    assert len(client.app.state.terminals.get(url.rsplit("/", 1)[1]).replies) == 1


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_the_chat_is_the_owners(shared_app, token):
    with _here(shared_app) as here:
        url = f"/api/terminal/sessions/{here.post('/api/terminal/sessions').json()['id']}"
        away = _remote(shared_app, token)
        assert away.get(f"{url}/chat").status_code == 403
        assert away.post(f"{url}/message", json={"text": "hi"}).status_code == 403
        assert _remote(shared_app, "owner-tok").get(f"{url}/chat").status_code == 200


def test_the_chat_handlers_check_the_role_themselves(client, monkeypatch):
    url, written, _ = _open(client)
    monkeypatch.setattr(remoteauth, "may_chat", lambda role: False)
    assert client.get(f"{url}/chat").status_code == 403
    assert client.post(f"{url}/message", json={"text": "hi"}).status_code == 403
    assert written == []


def test_chat_routes_need_the_dashboard_header_and_a_session(client):
    url, _, _ = _open(client)
    client.headers.pop(api.DASHBOARD_HEADER)
    assert client.get(f"{url}/chat").status_code == 403
    assert client.post(f"{url}/message", json={"text": "hi"}).status_code == 403
    assert client.get("/api/terminal/sessions/nope/chat", headers=DASHBOARD).status_code == 404
    assert client.post("/api/terminal/sessions/nope/message", json={"text": "hi"},
                       headers=DASHBOARD).status_code == 404


def test_a_typed_message_is_cleaned_pasted_and_submitted(client, claude_in_front):
    url, written, hook = _open(client)
    hook("SessionStart", source="startup")
    r = client.post(f"{url}/message", json={"text": " fix it\x1b[201~\x03\nplease "})
    assert (r.status_code, r.json()) == (200, {"injected": True})
    assert written == [b"\x1b[200~fix it\nplease\x1b[201~\r"]
    # It is in the chat once Claude has it, not before.
    assert client.get(f"{url}/chat").json()["messages"] == []


@pytest.mark.parametrize("content, status", [
    (b'{"text": ""}', 400), (b'{"text": " \\u0007 "}', 400), (b'{"text": 3}', 400), (b"[]", 400),
    (b'"x"', 400), (b"{", 400), (b"[" * 60_000, 400), (b'{"text": "\\ud800"}', 400),
    (b'{"text": "' + b"x" * 65536 + b'"}', 413)])
def test_a_message_that_cannot_be_typed_is_refused(client, claude_in_front, content, status):
    url, written, hook = _open(client)
    hook("SessionStart", source="startup")
    assert client.post(f"{url}/message", content=content).status_code == status
    assert written == []


def _refused(client, url):
    r = client.post(f"{url}/message", json={"text": "hi"})
    assert r.status_code == 409 and r.json()["detail"]
    return r.json()["reason"]


def test_a_typed_message_is_refused_when_it_could_do_harm(client, monkeypatch, claude_in_front):
    url, written, hook = _open(client)
    assert _refused(client, url) == "hooks_old"
    hook("SessionStart", source="startup")
    hook(None, "notices", message="Claude needs your permission to use Bash")
    assert _refused(client, url) == "question_open"
    hook(None, "handoffs/events", event="Stop")
    hook("SessionEnd", reason="logout")
    assert _refused(client, url) == "hooks_old"  # the Claude in front is another
    monkeypatch.setattr(terminal_mod, "foreground_agent", lambda _session: None)
    assert _refused(client, url) == "not_foreground"
    assert written == []


def test_a_claude_that_does_not_name_itself_gets_no_typed_text(client, claude_in_front):
    """Before 2.1.214: its reports could be of any Claude in that terminal."""
    url, written, hook = _open(client)
    hook("SessionStart", source="startup", pid=None)
    r = client.post(f"{url}/message", json={"text": "hi"})
    assert r.status_code == 409 and r.json()["reason"] == "hooks_old"
    assert "update Claude Code" in r.json()["detail"] and written == []


def test_a_claude_without_the_hooks_makes_the_chat_incomplete(client, claude_in_front, monkeypatch):
    url, _, hook = _open(client)
    hook("SessionStart", source="startup")
    assert client.get(f"{url}/chat").json()["complete"] is True
    monkeypatch.setattr(terminal_mod, "foreground_group", lambda _session: 1)  # another program
    assert client.get(f"{url}/chat").json()["complete"] is False


def test_a_message_to_an_ended_session_is_409(client, claude_in_front):
    url, written, _ = _open(client)
    client.app.state.terminals.get(url.rsplit("/", 1)[1]).exit_status = 0
    assert client.post(f"{url}/message", json={"text": "hi"}).status_code == 409
    client.app.state.terminals.get(url.rsplit("/", 1)[1]).exit_status = None
    assert written == []


@pytest.mark.parametrize("bind, tls", [
    ("127.0.0.1", None), ("tailscale", None), ("0.0.0.0", None),
    ("tailscale", "100.64.0.7"), ("0.0.0.0", "100.64.0.7"), ("100.64.0.7", "100.64.0.7")])
def test_the_hooks_reach_every_kind_of_server_over_loopback(bind, tls, eyeball_dir):
    """They call 127.0.0.1 over plain http, so something must answer there."""
    from eyeball import cli
    built = api.create_app(eyeball_dir, terminal=True, live_ports=(7317, 7318), bind_host=bind)
    assert built.state.terminals.reply_base_url == "http://127.0.0.1:7317"
    assert any(one.app == "dashboard" and not one.tls and one.host in ("127.0.0.1", "0.0.0.0")
               for one in cli._listeners(bind, 7317, 7318, tls if bind != "tailscale" else None))


# -- Claude's permission questions ------------------------------------------------

BASH = {"command": "make deploy # hush-hush"}


def _ask(client, url, hook, ago=0.0, tool="Bash", tool_input=None, **fields):
    session = client.app.state.terminals.get(url.rsplit("/", 1)[1])
    tool_input = BASH if tool_input is None else tool_input
    r = hook(None, "questions", event="PermissionRequest", session_id="s1", pid=session.pid,
             at=time.monotonic() - ago, tool=tool, input=tool_input, cut=False,
             call=ask_hook.fingerprint(tool, tool_input), **fields)
    return r.json()["id"]


def _poll(client, url, question):
    token = client.app.state.terminals.get(url.rsplit("/", 1)[1]).reply_token
    return client.get(f"{url}/questions/{question}", headers={"x-eyeball-reply-token": token}).json()


def test_a_question_holds_text_back_until_its_tool_ran(client, claude_in_front):
    url, written, hook = _open(client)
    hook("SessionStart", source="startup")
    question = _ask(client, url, hook)
    [card] = client.get(f"{url}/chat").json()["questions"]
    assert card["id"] == question and card["input"] == BASH and card["answerable"] is True
    assert _poll(client, url, question) == {"id": question, "open": True, "answer": None}
    assert _refused(client, url) == "question_open"
    pid = client.app.state.terminals.get(url.rsplit("/", 1)[1]).pid
    report = {"event": "PostToolUse", "session_id": "s1", "pid": pid}
    hook(None, "handoffs/events", **report, call=ask_hook.fingerprint("Bash", {"command": "ls"}))
    assert _refused(client, url) == "question_open"
    hook(None, "handoffs/events", **report, call=ask_hook.fingerprint("Bash", BASH))
    assert client.get(f"{url}/chat").json()["questions"] == []
    assert _poll(client, url, question)["open"] is False
    assert client.post(f"{url}/message", json={"text": "hi"}).json() == {"injected": True}
    assert len(written) == 1


@pytest.mark.parametrize("path, name", [
    ("chat/events", "UserPromptSubmit"), ("chat/events", "Stop"), ("chat/events", "StopFailure"),
    ("chat/events", "SessionEnd"), ("handoffs/events", "Stop"), ("handoffs/events", "UserPromptSubmit")])
def test_the_end_of_the_turn_closes_claudes_question_but_not_a_helpers(client, path, name):
    url, _, hook = _open(client)
    pid = client.app.state.terminals.get(url.rsplit("/", 1)[1]).pid
    _ask(client, url, hook, ago=5)
    helper = _ask(client, url, hook, ago=5, agent_id="a1")
    if path == "chat/events":
        hook(name, prompt="go on")
    else:
        hook(None, path, event=name, session_id="s1", pid=pid)
    left = [q["id"] for q in client.get(f"{url}/chat").json()["questions"]]
    assert left == ([] if name == "SessionEnd" else [helper])
    hook(None, "questions", event="SubagentStop", session_id="s1", pid=pid, agent_id="a1")
    assert client.get(f"{url}/chat").json()["questions"] == []


def test_typed_text_needs_proof_of_the_question_hook_as_well(client, claude_in_front):
    """A repo set up when only the chat hooks existed."""
    url, written, hook = _open(client)
    pid = client.app.state.terminals.get(url.rsplit("/", 1)[1]).pid
    session = client.app.state.terminals.get(url.rsplit("/", 1)[1])
    client.post(f"{url}/chat/events", headers={"x-eyeball-reply-token": session.reply_token},
                json={"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup", "pid": pid})
    assert _refused(client, url) == "hooks_old"
    hook(None, "questions", event="SessionStart", session_id="s1", pid=pid)
    assert client.post(f"{url}/message", json={"text": "hi"}).status_code == 200
    assert len(written) == 1


def _hours_later(client, url, hours):
    """As if nothing had been printed and nobody had been here for so long."""
    session = client.app.state.terminals.get(url.rsplit("/", 1)[1])
    _until(session.replay)  # the shell has shown its prompt, so nothing more comes
    session.last_output_at -= hours * 3600
    session.last_used_at -= hours * 3600


def _listed(client, url):
    rows = client.get("/api/terminal/sessions").json()["sessions"]
    return url.rsplit("/", 1)[1] in [row["id"] for row in rows]


def test_the_first_look_in_the_morning_leaves_a_question_open(client):
    url, _, hook = _open(client)
    question = _ask(client, url, hook)
    _hours_later(client, url, 9)
    assert _listed(client, url)
    assert _poll(client, url, question)["open"] is True
    _hours_later(client, url, 64)  # 73 in all
    assert not _listed(client, url)


def test_reading_the_chat_and_writing_to_claude_are_use(client, claude_in_front):
    url, written, hook = _open(client)
    hook("SessionStart", source="startup")
    for use in (lambda: client.get(f"{url}/chat"),
                lambda: client.post(f"{url}/message", json={"text": "hi"})):
        _hours_later(client, url, 71)
        assert use().status_code == 200
        _hours_later(client, url, 71)
        assert _listed(client, url)
    assert len(written) == 1
    # A look at the list is none.
    _hours_later(client, url, 2)
    assert not _listed(client, url)


def test_a_malformed_question_is_refused_and_still_holds_text_back(client, claude_in_front):
    url, _, hook = _open(client)
    hook("SessionStart", source="startup", at=time.monotonic() - 60)
    session = client.app.state.terminals.get(url.rsplit("/", 1)[1])
    token = {"x-eyeball-reply-token": session.reply_token}
    own = json.dumps({"event": "PermissionRequest", "session_id": "s1", "at": time.monotonic() - 5}).encode()
    assert client.post(f"{url}/questions", content=own, headers=token).status_code == 400
    assert _refused(client, url) == "question_open"
    hook("Stop")
    assert client.post(f"{url}/message", json={"text": "hi"}).status_code == 200


@pytest.mark.parametrize("body, status", [
    (b"[]", 400), (b"{", 400), (b"[" * 100_000, 400), (b"{}", 400), (b'{"event": 3}', 400),
    (b"x" * 200_000, 413)], ids=lambda value: str(value)[:20])
def test_an_unreadable_question_is_refused_and_still_holds_text_back(client, claude_in_front, body, status):
    url, _, hook = _open(client)
    hook("SessionStart", source="startup")
    token = {"x-eyeball-reply-token": client.app.state.terminals.get(url.rsplit("/", 1)[1]).reply_token}
    assert client.post(f"{url}/questions", content=body, headers=token).status_code == status
    assert _refused(client, url) == "question_open"


@pytest.mark.parametrize("path", ["answer", "hide"])
def test_a_program_on_this_computer_cannot_answer(client, shared_app, path):
    """Claude's own commands run here."""
    body = {"allow": True}
    url, _, hook = _open(client)
    question = _ask(client, url, hook)
    r = client.post(f"{url}/questions/{question}/{path}", json=body)
    assert r.status_code == 403
    assert _poll(client, url, question)["answer"] is None
    with _here(shared_app) as here:
        url, _, hook = _open(here)
        question = _ask(here, url, hook)
        assert here.post(f"{url}/questions/{question}/{path}", json=body).status_code == 403
        # Nor a token without a device that was let in, whoever holds it.
        for token in ("owner-tok", "tester-tok", "probe-tok"):
            away = _remote(shared_app, token)
            assert away.post(f"{url}/questions/{question}/{path}", json=body).status_code == 403
        assert _poll(here, url, question)["answer"] is None
        assert here.get(f"{url}/chat").json()["questions"][0]["hidden"] is False


def test_an_unlock_without_an_approved_device_does_not_answer(shared_app, unlock_header):
    """A server that lets no device in by hand has none to trust."""
    with _here(shared_app) as here:
        url, _, hook = _open(here)
        question = _ask(here, url, hook)
        away = _remote(shared_app, "owner-tok")
        unlocked = unlock_header(shared_app)
        assert away.get(f"{url}/chat", headers=unlocked).json()["questions"][0]["input"] == BASH
        r = away.post(f"{url}/questions/{question}/answer", json={"allow": True}, headers=unlocked)
        assert r.status_code == 403
        assert _poll(here, url, question)["answer"] is None


def test_the_real_hook_waits_at_the_real_server(eyeball_dir):
    """`eyeball ask` as a process, against the app on a port of its own."""
    import subprocess
    import sys
    import uvicorn
    built = api.create_app(eyeball_dir, terminal=True)
    built.state.terminals.argv = SHELL
    server = uvicorn.Server(uvicorn.Config(built, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _until(lambda: server.started)
        base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        made = opener.open(urllib.request.Request(f"{base}/api/terminal/sessions", method="POST",
                                                  headers=DASHBOARD))
        session = built.state.terminals.get(json.loads(made.read())["id"])
        env = {**os.environ, "EYEBALL_TERMINAL_SESSION": session.id, "EYEBALL_REPLY_TOKEN": session.reply_token,
               "EYEBALL_REPLY_URL": f"{base}/api/terminal/sessions/{session.id}/replies",
               "CLAUDE_PID": str(os.getpid())}
        book = built.state.questions
        for answer, behavior in (({"allow": True}, "allow"), ({"allow": False}, "deny"), (None, None)):
            hook = subprocess.Popen([sys.executable, "-m", "eyeball", "ask"], env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            hook.stdin.write(json.dumps({"hook_event_name": "PermissionRequest", "session_id": "s1",
                                         "tool_name": "Bash", "tool_input": BASH}).encode())
            hook.stdin.close()
            hook.stdin = None
            _until(lambda: book.shown(session, True))
            [card] = book.shown(session, True)
            if answer is not None:
                assert book.answer(session, card["id"], answer) is None
            else:
                server.should_exit = True  # a restart of the server
            out, err = hook.communicate(timeout=20)
            assert (hook.returncode, err) == (0, b"")
            if behavior is None:
                assert out == b""
            else:
                assert json.loads(out) == {"hookSpecificOutput": {
                    "hookEventName": "PermissionRequest", "decision": {"behavior": behavior}}}
    finally:
        server.should_exit = True
        thread.join(20)


def test_a_deny_that_a_stalled_server_gave_to_nobody_blocks_text(eyeball_dir):
    """The hook gave up while the server stood still. Its last call is
    answered afterwards, when nobody reads that any more."""
    import asyncio
    import subprocess
    import sys
    import uvicorn
    built = api.create_app(eyeball_dir, terminal=True)
    built.state.terminals.argv = SHELL
    server = uvicorn.Server(uvicorn.Config(built, host="127.0.0.1", port=0, log_level="error"))
    loops = []

    async def serve():
        loops.append(asyncio.get_running_loop())
        await server.serve()

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()

    def on_the_loop(do):
        done = []
        loops[0].call_soon_threadsafe(lambda: done.append(do()))
        _until(lambda: done, 20)
        return done[0]

    try:
        _until(lambda: server.started)
        base = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        made = opener.open(urllib.request.Request(f"{base}/api/terminal/sessions", method="POST",
                                                  headers=DASHBOARD))
        session = built.state.terminals.get(json.loads(made.read())["id"])
        env = {**os.environ, "EYEBALL_TERMINAL_SESSION": session.id, "EYEBALL_REPLY_TOKEN": session.reply_token,
               "EYEBALL_REPLY_URL": f"{base}/api/terminal/sessions/{session.id}/replies",
               "CLAUDE_PID": str(os.getpid())}
        book = built.state.questions
        hook = subprocess.Popen([sys.executable, "-m", "eyeball", "ask"], env=env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE)
        hook.stdin.write(json.dumps({"hook_event_name": "PermissionRequest", "session_id": "s1",
                                     "tool_name": "Bash", "tool_input": BASH}).encode())
        hook.stdin.close()
        hook.stdin = None
        _until(lambda: on_the_loop(lambda: book.shown(session, True)))

        def deny_and_stall():
            [card] = book.shown(session, True)
            assert book.answer(session, card["id"], {"allow": False}) is None
            time.sleep(ask_hook.TIMEOUT + ask_hook.PAUSE + 1)
            return True

        assert on_the_loop(deny_and_stall)
        out, _ = hook.communicate(timeout=20)
        assert out == b""
        time.sleep(questions.SETTLE + 0.5)
        assert on_the_loop(lambda: book.blocks_text(session))
        _until(lambda: on_the_loop(lambda: book.shown(session, True)))
        assert on_the_loop(lambda: book.shown(session, True))[0]["answerable"] is False
    finally:
        server.should_exit = True
        thread.join(20)


def _until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.02)
    assert true()


def test_no_chat_text_reaches_a_log(client, claude_in_front, caplog):
    caplog.set_level("DEBUG")
    url, _, hook = _open(client)
    hook("SessionStart", source="startup")
    hook("UserPromptSubmit", prompt="hush-hush")
    client.post(f"{url}/message", json={"text": "hush-hush"})
    client.get(f"{url}/chat")
    assert "hush-hush" not in caplog.text
