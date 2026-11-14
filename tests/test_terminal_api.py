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
