import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

from test_terminal_api import DASHBOARD, LOOPBACK_URL, _dial_under_a_real_host, _read_until

TOKEN = "x-eyeball-reply-token"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def client(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True)
    with TestClient(built, base_url=LOOPBACK_URL, headers=DASHBOARD) as started:
        yield _dial_under_a_real_host(started)


@pytest.fixture
def requester(client):
    """A plain terminal tab standing in for the one Claude runs in."""
    session_id = client.post("/api/terminal/sessions").json()["id"]
    token = client.app.state.terminals.get(session_id).reply_token
    return session_id, {TOKEN: token}


def open_handoff(client, requester, command="echo handed-over", **extra):
    session_id, headers = requester
    body = {"command": command, "reason": "needs a tty", "cwd": str(client.app.state.handoffs.registry.repo_root)}
    body.update(extra)
    return client.post(f"/api/terminal/sessions/{session_id}/handoffs", json=body, headers=headers)


def rows(client):
    return {r["id"]: r for r in client.get("/api/terminal/sessions").json()["sessions"]}


def test_open_needs_the_requesters_token(client, requester):
    session_id, headers = requester
    url = f"/api/terminal/sessions/{session_id}/handoffs"
    body = {"command": "true", "reason": None, "cwd": str(client.app.state.handoffs.registry.repo_root)}
    assert client.post(url, json=body).status_code == 403
    assert client.post(url, json=body, headers={TOKEN: "wrong"}).status_code == 403
    made = client.post(url, json=body, headers=headers)
    assert made.status_code == 201
    assert set(made.json()) == {"id", "session_id"}


def test_an_unknown_requester_is_404(client):
    url = "/api/terminal/sessions/nope/handoffs"
    assert client.post(url, json={"command": "true", "cwd": "/"}, headers={TOKEN: "x"}).status_code == 404


def test_an_oversized_body_is_413(client, requester):
    session_id, headers = requester
    big = {"command": "x" * 20000, "reason": None, "cwd": "/"}
    assert client.post(f"/api/terminal/sessions/{session_id}/handoffs", json=big, headers=headers).status_code == 413


def test_open_lists_a_waiting_handoff_tab(client, requester):
    made = open_handoff(client, requester).json()
    row = rows(client)[made["session_id"]]
    assert row["label"] == "echo handed-over"
    assert row["kept"] is True
    assert row["handoff"] == {
        "id": made["id"], "command": "echo handed-over", "reason": "needs a tty",
        "state": "waiting", "outcome": None, "exit_status": None,
    }
    assert rows(client)[requester[0]]["handoff"] is None


def test_open_refuses_a_cwd_outside_the_repo(client, requester):
    assert open_handoff(client, requester, cwd="/").status_code == 422


def test_the_cap_is_a_409(client, requester):
    for _ in range(9):
        assert open_handoff(client, requester).status_code == 201
    assert open_handoff(client, requester).status_code == 409


def test_get_after_enter_and_exit(client, requester):
    session_id, headers = requester
    made = open_handoff(client, requester, command="echo handed-over; exit 0").json()
    ticket = client.post(f"/api/terminal/sessions/{made['session_id']}/ticket").json()["ticket"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={ticket}") as socket:
        _read_until(socket, b"Enter to run")
        socket.send_bytes(b"\r")
        _read_until(socket, b"handed-over\r\n")
    url = f"/api/terminal/sessions/{session_id}/handoffs/{made['id']}"
    deadline = time.monotonic() + 10
    while True:
        got = client.get(url, headers=headers).json()
        if got["outcome"] or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert got["outcome"] == "exit"
    assert got["exit_status"] == 0
    assert "handed-over" in got["tail"]
    assert rows(client)[made["session_id"]]["handoff"]["state"] == "finished"


def test_get_is_the_requesters_own(client, requester):
    made = open_handoff(client, requester).json()
    other = client.post("/api/terminal/sessions").json()["id"]
    other_headers = {TOKEN: client.app.state.terminals.get(other).reply_token}
    url = f"/api/terminal/sessions/{other}/handoffs/{made['id']}"
    assert client.get(url, headers=other_headers).status_code == 404
    mine = f"/api/terminal/sessions/{requester[0]}/handoffs/{made['id']}"
    assert client.get(mine).status_code == 403
    assert client.get(mine, headers=requester[1]).json()["id"] == made["id"]


def test_events_route_returns_context_once(client, requester):
    session_id, headers = requester
    made = open_handoff(client, requester).json()
    client.delete(f"/api/terminal/sessions/{made['session_id']}")
    url = f"/api/terminal/sessions/{session_id}/handoffs/events"
    deadline = time.monotonic() + 10
    while True:
        first = client.post(url, json={"event": "PostToolUse"}, headers=headers)
        if first.json()["context"] or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert made["id"] in first.json()["context"]
    assert client.post(url, json={"event": "PostToolUse"}, headers=headers).json() == {"context": None}
    assert client.post(url, json={"event": "PostToolUse"}).status_code == 403
    assert client.post(url, json={"event": 3}, headers=headers).status_code == 422


def wakeups_after(client, requester, monkeypatch, notice_headers, question=None):
    """Finish a handoff, let the requester go idle (a prompt opened after the
    Stop, as a real one would), tick, and return what was pasted."""
    session_id, headers = requester
    handoffs = client.app.state.handoffs
    written = []
    monkeypatch.setattr(handoffs.registry.get(session_id), "write", written.append)
    # The requester here is a plain shell; the wake-up only types into Claude.
    monkeypatch.setattr("eyeball.terminal.foreground_agent", lambda _s: "claude")
    made = open_handoff(client, requester).json()
    client.delete(f"/api/terminal/sessions/{made['session_id']}")
    deadline = time.monotonic() + 10
    while handoffs.for_session(made["session_id"]).outcome is None and time.monotonic() < deadline:
        time.sleep(0.05)
    client.post(f"/api/terminal/sessions/{session_id}/handoffs/events", json={"event": "Stop"}, headers=headers)
    client.post(f"/api/terminal/sessions/{session_id}/notices", json={"message": "m"}, headers=notice_headers)
    if question is not None:
        r = client.post(f"/api/terminal/sessions/{session_id}/questions", json=question, headers=headers)
        assert r.json()["id"]
    handoffs.tick()
    return written


def test_a_question_holds_the_wakeup_until_it_is_over(client, requester, monkeypatch):
    session_id, headers = requester
    pid = client.app.state.terminals.get(session_id).pid
    question = {"session_id": "s1", "pid": pid, "call": "0" * 64, "event": "PermissionRequest", "agent_id": "a1", "at": time.monotonic() - 5, "tool": "Bash",
                "input": {"command": "ls"}, "cut": False}
    written = wakeups_after(client, requester, monkeypatch, {}, question)
    assert written == []
    client.post(f"/api/terminal/sessions/{session_id}/questions", headers=headers,
                json={"event": "SubagentStop", "session_id": "s1", "pid": pid, "agent_id": "a1"})
    client.app.state.handoffs.tick()
    assert len(written) == 1


def test_notice_opens_the_permission_hold(client, requester, monkeypatch):
    assert wakeups_after(client, requester, monkeypatch, requester[1]) == []


def test_a_notice_without_the_token_holds_nothing(client, requester, monkeypatch):
    # Also the control: with no hold, the same setup does paste.
    assert len(wakeups_after(client, requester, monkeypatch, {})) == 1


def test_events_stream_announces_terminals(client, requester, eyeball_dir):
    state = client.app.state

    async def snapshot():
        return api.terminals_fingerprint(state.terminals, state.handoffs)

    async def run():
        gen = api._event_stream(
            config.db_path(eyeball_dir), poll_seconds=0.01, terminals_snapshot=snapshot,
        )
        try:
            frame = ""
            while not frame.startswith("event: terminals"):
                frame = await asyncio.wait_for(gen.__anext__(), 1.0)
            first = frame
            # The first frame is the connect-time baseline; only a change
            # after it proves the stream follows the registry.
            open_handoff(client, requester)
            frame = ""
            while not frame.startswith("event: terminals"):
                frame = await asyncio.wait_for(gen.__anext__(), 1.0)
            return first, frame
        finally:
            await gen.aclose()

    first, second = asyncio.run(run())
    assert json.loads(first.split("data: ", 1)[1])["token"] != json.loads(second.split("data: ", 1)[1])["token"]


def _route_frames(client, role=None):
    """The frames the real /api/events route sends in its first tick, as
    the given role (None: the owner)."""
    from eyeball import remoteauth
    from starlette.requests import Request

    route = next(r for r in client.app.routes if getattr(r, "path", None) == "/api/events")
    scope = {"type": "http", "headers": []}
    if role is not None:
        scope[remoteauth.ROLE_KEY] = role

    async def run():
        response = await route.endpoint(Request(scope))
        gen = response.body_iterator
        frames = []
        try:
            while True:
                frames.append(await asyncio.wait_for(gen.__anext__(), 0.5))
        except asyncio.TimeoutError:
            pass
        finally:
            await gen.aclose()
        return frames

    return asyncio.run(run())


def test_the_route_sends_terminals_to_the_owner_only(client, requester):
    from eyeball import remoteauth

    open_handoff(client, requester)
    assert any(f.startswith("event: terminals") for f in _route_frames(client))
    assert not any("event: terminals" in f for f in _route_frames(client, remoteauth.TESTER))


def test_the_terminals_fingerprint_moves_with_a_handoff(client, requester):
    state = client.app.state
    before = api.terminals_fingerprint(state.terminals, state.handoffs)
    made = open_handoff(client, requester).json()
    mid = api.terminals_fingerprint(state.terminals, state.handoffs)
    assert mid != before
    client.delete(f"/api/terminal/sessions/{made['session_id']}")
    assert api.terminals_fingerprint(state.terminals, state.handoffs) != mid


def test_routes_absent_without_the_terminal_flag(eyeball_dir):
    built = api.create_app(eyeball_dir)
    assert built.state.handoffs is None
    with TestClient(built, headers=DASHBOARD) as plain:
        assert plain.get("/api/terminal/sessions/a/handoffs/h_1").status_code == 404
        assert plain.get("/api/terminal/sessions").status_code == 404
