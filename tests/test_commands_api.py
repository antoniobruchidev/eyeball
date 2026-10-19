"""The commands routes and socket: owner only, reply-token-locked hook route,
snapshot-then-frames socket that ignores input and drops a slow viewer."""

import asyncio
import json
import os
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import api, commandwatch, config, remoteauth, store
from eyeball import terminal as terminal_mod
from eyeball.commandstore import CommandStore, history_root

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
SHELL = ["/bin/sh"]
LOOPBACK_HOST = "localhost:7317"
LOOPBACK_URL = f"http://{LOOPBACK_HOST}"
TOKENS = dict(remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok")

CONV_A = "aaaaaaaa-0000-4000-8000-000000000001"
CONV_B = "bbbbbbbb-0000-4000-8000-000000000002"
UNKNOWN = "cccccccc-0000-4000-8000-000000000003"

# Every commands route but the hook's, with a body that would succeed.
OWNER_ROUTES = [
    ("GET", "/api/commands/history", None),
    ("GET", f"/api/commands/history/{CONV_A}", None),
    ("PUT", f"/api/commands/history/{CONV_A}/keep", {"keep": True}),
    ("GET", f"/api/commands/history/{CONV_A}/t1/output", None),
    ("POST", "/api/commands/clear", None),
    ("GET", "/api/commands/muted", None),
    ("PUT", "/api/commands/muted/git", None),
    ("DELETE", "/api/commands/muted/git", None),
]


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / "repo" / ".eyeball"
    d.mkdir(parents=True)
    store.init_db(config.db_path(d))
    return d


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


def _make_app(eyeball_dir, home, **kw):
    built = api.create_app(eyeball_dir, terminal=True, home=home, **kw)
    built.state.terminals.argv = SHELL
    return built


@pytest.fixture
def app(eyeball_dir, home):
    return _make_app(eyeball_dir, home)


def _dial_under_a_real_host(client):
    # As tests/test_terminal_api.py: the Host guard refuses `testserver`.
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


def _seed(eyeball_dir, home, conversation, output=b"hi\n", task="t1", size=None):
    """A finished command on disk, written as the watcher would."""
    s = CommandStore(history_root(eyeball_dir, home), lambda: 1 << 40)
    s.begin(conversation, task, "echo hi", ["echo"], 1.0)
    s.append(conversation, task, output)
    s.finish(conversation, task, {"state": "ok", "exit_code": 0, "duration": 0.1,
                                  "not_saved_bytes": 0})
    if size is not None:
        # Sparse: the store counts st_size, and the test need not write it.
        os.truncate(history_root(eyeball_dir, home) / conversation / f"{task}.log", size)


def _ticket(client) -> tuple[str, str]:
    session_id = client.post("/api/terminal/sessions").json()["id"]
    ticket = client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]
    return session_id, ticket


class FakeWatcher:
    """Just the watcher surface the routes use. `frames` are queued on
    subscribe, so they are waiting the moment the snapshot has gone."""

    def __init__(self, frames=(), live=None):
        self.frames = list(frames)
        self.live = live or {"conversation_id": None, "blocks": [], "unsupported": False,
                             "running": [], "cutoff": 0.0}
        self.subscribed: list[commandwatch.Subscriber] = []
        self.unsubscribed: list[commandwatch.Subscriber] = []
        self.outcomes: list[tuple] = []
        self.running = False
        self.closed = False

    def subscribe(self, session_id):
        sub = commandwatch.Subscriber(session_id)
        for f in self.frames:
            sub.queue.put_nowait(f)
        self.subscribed.append(sub)
        return sub

    def unsubscribe(self, sub):
        self.unsubscribed.append(sub)

    def live_snapshot(self, session_id):
        return dict(self.live)

    def report_outcome(self, *args, **kwargs):
        self.outcomes.append((args, kwargs))
        return True

    def running_conversations(self):
        return set()

    async def run(self):
        self.running = True
        try:
            await asyncio.Event().wait()
        finally:
            self.closed = True


# -- presence and roles --------------------------------------------------


def test_routes_absent_without_terminal(eyeball_dir, home):
    built = api.create_app(eyeball_dir, home=home)
    assert built.state.commands is None and built.state.command_store is None
    with TestClient(built, headers=DASHBOARD) as c:
        for method, path, body in OWNER_ROUTES:
            # 405 is the static mount's answer to a non-GET it cannot serve.
            assert c.request(method, path, json=body).status_code in (404, 405), path
        assert c.post("/api/terminal/sessions/x/commands/outcome",
                      json={}).status_code in (404, 405)
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/commands/ws?ticket=x"):
                pass


def _remote(app, token):
    c = TestClient(app, base_url="http://localhost", headers=DASHBOARD, follow_redirects=False)
    c.cookies.set(remoteauth.COOKIE, token)
    return c


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
@pytest.mark.parametrize("method,path,body", OWNER_ROUTES)
def test_every_route_refuses_tester_and_probe(eyeball_dir, home, token, method, path, body):
    _seed(eyeball_dir, home, CONV_A)
    app = _make_app(eyeball_dir, home, **TOKENS)
    r = _remote(app, token).request(method, path, json=body)
    assert r.status_code == 403
    # Nothing was changed on the way to the refusal.
    assert _remote(app, "owner-tok").get("/api/commands/muted").json() == {"muted": []}
    assert app.state.command_store.conversations()[0]["keep"] is False


@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_socket_refuses_tester_and_probe(eyeball_dir, home, token):
    app = _make_app(eyeball_dir, home, **TOKENS)
    with pytest.raises(WebSocketDisconnect) as closed:
        with _remote(app, token).websocket_connect("/api/commands/ws?ticket=x"):
            pass
    assert closed.value.code == 1008


def _as_role(app, role):
    """The app with every request already labelled `role`, as the remote
    lock would label it, but with no lock in front: the routes' own check
    is what is under test, not the middleware's path rules."""
    async def labelled(scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            scope[remoteauth.ROLE_KEY] = role
        await app(scope, receive, send)
    return labelled


@pytest.mark.parametrize("role", [remoteauth.TESTER, remoteauth.PROBE])
@pytest.mark.parametrize("method,path,body", OWNER_ROUTES)
def test_each_route_checks_the_role_itself(app, role, method, path, body):
    with TestClient(_as_role(app, role), base_url=LOOPBACK_URL, headers=DASHBOARD) as c:
        assert c.request(method, path, json=body).status_code == 403


@pytest.mark.parametrize("role", [remoteauth.TESTER, remoteauth.PROBE])
def test_socket_checks_the_role_itself(app, role):
    app.state.commands = FakeWatcher()
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as owner:
        _, ticket = _ticket(owner)
        # Not entered: entering would run the app's lifespan a second time.
        c = _dial_under_a_real_host(TestClient(_as_role(app, role), base_url=LOOPBACK_URL))
        with pytest.raises(WebSocketDisconnect) as closed:
            with c.websocket_connect(f"/api/commands/ws?ticket={ticket}"):
                pass
    assert closed.value.code == 1008
    assert app.state.commands.subscribed == []
    # Refused before the ticket was spent: the owner's tab can still use it.
    assert app.state.tickets.redeem(ticket) is not None


def test_the_dashboard_header_is_required(app):
    with TestClient(app, base_url=LOOPBACK_URL) as c:
        for method, path, body in OWNER_ROUTES:
            assert c.request(method, path, json=body).status_code == 403, path


def test_may_watch_commands_is_owner_only():
    assert remoteauth.may_watch_commands(remoteauth.OWNER)
    assert not remoteauth.may_watch_commands(remoteauth.TESTER)
    assert not remoteauth.may_watch_commands(remoteauth.PROBE)
    assert not remoteauth.may_watch_commands("screener")


# -- the hook route ------------------------------------------------------


def _outcome(**over):
    return {"conversation_id": CONV_A, "command": "echo hi", "state": "ok",
            "exit_code": 0, "output": "hi\n", **over}


def test_outcome_needs_the_reply_token(client, app):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    session = app.state.terminals.get(session_id)
    url = f"/api/terminal/sessions/{session_id}/commands/outcome"
    # The hook sends no dashboard header; the token is the lock.
    with TestClient(app, base_url=LOOPBACK_URL) as hook:
        assert hook.post(url, json=_outcome()).status_code == 403
        assert hook.post(url, json=_outcome(),
                         headers={"x-eyeball-reply-token": "wrong"}).status_code == 403
        assert app.state.command_store.conversations() == []
        r = hook.post(url, json=_outcome(),
                      headers={"x-eyeball-reply-token": session.reply_token})
    assert r.status_code == 200
    # No observed block to match, so the outcome became its own (R11).
    assert r.json() == {"matched": False}
    [record] = app.state.command_store.commands(CONV_A)
    assert record["command"] == "echo hi" and record["output"] == "hi\n"
    assert record["state"] == "ok" and record["exit_code"] == 0


def test_outcome_for_an_unknown_session_is_404(client):
    r = client.post("/api/terminal/sessions/nope/commands/outcome", json=_outcome(),
                    headers={"x-eyeball-reply-token": "x"})
    assert r.status_code == 404


def test_outcome_passes_every_field_to_the_watcher(client, app):
    app.state.commands = fake = FakeWatcher()
    session_id = client.post("/api/terminal/sessions").json()["id"]
    token = app.state.terminals.get(session_id).reply_token
    r = client.post(f"/api/terminal/sessions/{session_id}/commands/outcome",
                    json=_outcome(state="failed", exit_code=2, output=None),
                    headers={"x-eyeball-reply-token": token})
    assert r.json() == {"matched": True}
    assert fake.outcomes == [((session_id, CONV_A, "echo hi", "failed", 2),
                              {"output": None})]


@pytest.mark.parametrize("body", [
    _outcome(conversation_id="../../etc"),
    _outcome(conversation_id=7),
    _outcome(command=None),
    _outcome(state="finished"),
    _outcome(exit_code="1"),
    _outcome(exit_code=True),
    _outcome(output=5),
])
def test_a_malformed_outcome_is_400(client, app, body):
    app.state.commands = fake = FakeWatcher()
    session_id = client.post("/api/terminal/sessions").json()["id"]
    token = app.state.terminals.get(session_id).reply_token
    r = client.post(f"/api/terminal/sessions/{session_id}/commands/outcome", json=body,
                    headers={"x-eyeball-reply-token": token})
    assert r.status_code == 400
    assert fake.outcomes == []


def test_outcome_body_cap_fits_the_hooks_largest_output(client, app):
    app.state.commands = fake = FakeWatcher()
    session_id = client.post("/api/terminal/sessions").json()["id"]
    token = app.state.terminals.get(session_id).reply_token
    url = f"/api/terminal/sessions/{session_id}/commands/outcome"
    headers = {"x-eyeball-reply-token": token}
    # R16: the hook cuts output at 1 MiB; the JSON around it rides on top.
    full = json.dumps(_outcome(output="x" * (1024 * 1024), command="c" * 4096))
    assert client.post(url, content=full, headers=headers).status_code == 200
    assert fake.outcomes[0][0][2] == "c" * 4096
    assert fake.outcomes[0][1]["output"] == "x" * (1024 * 1024)
    too_big = json.dumps(_outcome(output="x" * (1024 * 1024 + 64 * 1024)))
    assert client.post(url, content=too_big, headers=headers).status_code == 413
    assert len(fake.outcomes) == 1


# -- the socket ----------------------------------------------------------


def test_socket_sends_snapshot_then_frames(client, app):
    frames = [{"start": {"id": "t1", "command": "ls", "programs": ["ls"], "started_at": 1.0}},
              {"output": {"id": "t1", "text": "a\n"}},
              {"end": {"id": "t1", "state": "ok", "exit_code": 0, "duration": 0.1,
                       "saved": True}}]
    live_block = {"id": "t0", "command": "sleep 9", "programs": ["sleep"], "started_at": 0.5,
                  "output": "z", "state": "running", "exit_code": None, "duration": None,
                  "saved": True}
    app.state.commands = fake = FakeWatcher(frames, live={
        "conversation_id": CONV_A, "blocks": [live_block], "unsupported": False,
        "running": [CONV_A], "cutoff": 2.0})
    session_id, ticket = _ticket(client)
    with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
        first = json.loads(ws.receive_text())
        usage = first["snapshot"].pop("usage")
        assert first == {"snapshot": {"conversation_id": CONV_A, "blocks": [live_block],
                                      "unsupported": False,
                                      "linux": terminal_mod._HAS_PROC}}
        assert usage["budget"] == 1024 * 1024 * 1024
        assert [json.loads(ws.receive_text()) for _ in frames] == frames
    assert [s.session_id for s in fake.subscribed] == [session_id]
    assert fake.unsubscribed == fake.subscribed


def test_snapshot_says_when_mirroring_needs_linux(client, app, monkeypatch):
    app.state.commands = FakeWatcher()
    monkeypatch.setattr(terminal_mod, "_HAS_PROC", False)
    _, ticket = _ticket(client)
    with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
        assert json.loads(ws.receive_text())["snapshot"]["linux"] is False


def test_socket_snapshot_from_the_real_watcher(client, app):
    session_id, ticket = _ticket(client)
    with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
        snap = json.loads(ws.receive_text())["snapshot"]
    assert snap["conversation_id"] is None and snap["blocks"] == []
    assert snap["usage"]["budget"] == 1024 * 1024 * 1024


def test_socket_ignores_input(client, app, monkeypatch):
    frames = [{"output": {"id": "t1", "text": "a"}}, {"output": {"id": "t1", "text": "b"}}]
    app.state.commands = fake = FakeWatcher(frames)
    session_id, ticket = _ticket(client)
    writes = []
    monkeypatch.setattr(app.state.terminals.get(session_id), "write", writes.append)
    with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
        ws.receive_text()
        ws.send_text("not json")
        ws.send_text(json.dumps({"resize": {"cols": 1, "rows": 1}}))
        ws.send_bytes(b"rm -rf /\r")
        assert [json.loads(ws.receive_text()) for _ in frames] == frames
    assert fake.outcomes == []
    # Nothing reached the shell either.
    assert writes == []


def test_socket_refuses_a_bad_ticket_and_a_foreign_origin(client, app):
    app.state.commands = fake = FakeWatcher()
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/api/commands/ws?ticket=nope"):
            pass
    assert closed.value.code == 1008
    _, ticket = _ticket(client)
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/api/commands/ws?ticket={ticket}",
                                      headers={"origin": "http://evil.example"}):
            pass
    assert closed.value.code == 1008
    assert fake.subscribed == []


def test_a_ticket_opens_one_socket_only(client, app):
    app.state.commands = FakeWatcher()
    _, ticket = _ticket(client)
    with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
        ws.receive_text()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/commands/ws?ticket={ticket}"):
            pass


class FloodingWatcher(commandwatch.CommandWatcher):
    """The real watcher, flooding the new viewer past its queue the moment
    it subscribes: what a `yes` does to a viewer that cannot keep up."""

    def subscribe(self, session_id):
        sub = super().subscribe(session_id)
        self.others = super().subscribe(session_id)
        # One past full: the last frame evicts it.
        for i in range(commandwatch.SUBSCRIBER_QUEUE_FRAMES + 1):
            self._deliver(sub, {"output": {"id": "t1", "text": str(i)}})
        return sub


def test_slow_viewer_closed_1013(client, app):
    real = app.state.commands
    app.state.commands = flood = FloodingWatcher(
        real._registry, real._store, muted=set, note_skipped=lambda _p: None)
    session_id, ticket = _ticket(client)
    received = []
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
            ws.receive_text()  # the snapshot
            while True:
                received.append(ws.receive_text())
    assert closed.value.code == 1013
    # What was queued before the eviction still went out, then the close.
    assert len(received) == commandwatch.SUBSCRIBER_QUEUE_FRAMES - 1
    # The watcher carries on with its other viewer.
    assert flood._subscribers[session_id] == {flood.others}
    flood._send(session_id, {"output": {"id": "t1", "text": "still here"}})
    assert flood.others.alive


# -- history, keep, clear, mute -----------------------------------------


def test_keep_clear_and_mute_round_trip(client, app, eyeball_dir, home, monkeypatch):
    _seed(eyeball_dir, home, CONV_A)
    _seed(eyeball_dir, home, CONV_B)
    app.state.command_store._sizes = None  # seeded behind its back

    history = client.get("/api/commands/history").json()
    assert {c["id"] for c in history["conversations"]} == {CONV_A, CONV_B}
    assert history["usage"]["bytes"] == 6
    [command] = client.get(f"/api/commands/history/{CONV_A}").json()["commands"]
    assert command["command"] == "echo hi" and command["output"] == "hi\n"

    assert client.put(f"/api/commands/history/{CONV_A}/keep",
                      json={"keep": True}).json() == {"keep": True}
    # B is running, by the watcher's account, so it survives a clear too.
    monkeypatch.setattr(app.state.commands, "running_conversations", lambda: {CONV_B})
    assert client.post("/api/commands/clear").json() == {"removed": []}
    monkeypatch.setattr(app.state.commands, "running_conversations", set)
    assert client.post("/api/commands/clear").json() == {"removed": [CONV_B]}
    assert client.put(f"/api/commands/history/{CONV_A}/keep",
                      json={"keep": False}).json() == {"keep": False}
    assert client.post("/api/commands/clear").json() == {"removed": [CONV_A]}
    assert client.get("/api/commands/history").json()["conversations"] == []

    assert client.get("/api/commands/muted").json() == {"muted": []}
    muted = client.put("/api/commands/muted/git").json()
    assert muted["program"] == "git" and muted["skipped"] == 0
    # A program may be a path; %2F keeps the client from normalising it.
    assert client.put("/api/commands/muted/.%2Frun.sh").json()["program"] == "./run.sh"
    assert [m["program"] for m in client.get("/api/commands/muted").json()["muted"]] == \
        ["./run.sh", "git"]
    # The watcher reads the same registry.
    assert app.state.commands._muted() == {"git", "./run.sh"}
    assert client.delete("/api/commands/muted/git").status_code == 200
    assert client.delete("/api/commands/muted/.%2Frun.sh").status_code == 200
    assert client.get("/api/commands/muted").json() == {"muted": []}


@pytest.mark.parametrize("program,status", [
    ("a" * 257, 400), ("git%00", 400), ("git%09", 400), ("%20git", 400),
    # The router's own pattern stops at a newline, before the route's check.
    ("git%0Als", 404),
])
def test_a_bad_program_name_is_refused(client, program, status):
    assert client.put(f"/api/commands/muted/{program}").status_code == status
    assert client.get("/api/commands/muted").json() == {"muted": []}


def test_keep_needs_a_bool(client, eyeball_dir, home):
    _seed(eyeball_dir, home, CONV_A)
    assert client.put(f"/api/commands/history/{CONV_A}/keep",
                      json={"keep": "yes"}).status_code == 422


@pytest.mark.parametrize("conversation", [UNKNOWN, "not-a-conversation", "A" * 36,
                                          "." * 36, CONV_A[:-1] + "g"])
def test_bad_conversation_id_is_404(client, eyeball_dir, home, conversation):
    _seed(eyeball_dir, home, CONV_A)
    assert client.get(f"/api/commands/history/{conversation}").status_code == 404
    assert client.put(f"/api/commands/history/{conversation}/keep",
                      json={"keep": True}).status_code == 404


def test_lowering_the_budget_evicts_now(client, app, eyeball_dir, home):
    mib = 1024 * 1024
    _seed(eyeball_dir, home, CONV_A, size=40 * mib)
    _seed(eyeball_dir, home, CONV_B, size=40 * mib)
    # B is the more recently active one.
    for cid, at in ((CONV_A, 1.0), (CONV_B, 2.0)):
        meta = history_root(eyeball_dir, home) / cid / "meta.json"
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "last_active": at}))
    app.state.command_store._sizes = None  # seeded behind its back
    assert client.put("/api/config", json={"commands_budget_mb": 64}).status_code == 200
    assert [c["id"] for c in app.state.command_store.conversations()] == [CONV_B]
    usage = client.get("/api/commands/history").json()["usage"]
    assert usage == {"bytes": 40 * mib, "budget": 64 * mib, "warn": False, "saving": True,
                     "kept_bytes": 0}


def test_the_budget_is_read_live(client, app, eyeball_dir):
    config.save(eyeball_dir, {"commands_budget_mb": 128})
    assert app.state.command_store.usage()["budget"] == 128 * 1024 * 1024


# -- the watcher's lifetime ----------------------------------------------


def test_watcher_runs_for_the_app_lifetime(app, monkeypatch):
    monkeypatch.setattr(terminal_mod, "_HAS_PROC", True)
    app.state.commands = fake = FakeWatcher()
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD):
        assert fake.running
    assert fake.closed


def test_watcher_is_not_started_without_proc(app, monkeypatch):
    monkeypatch.setattr(terminal_mod, "_HAS_PROC", False)
    app.state.commands = fake = FakeWatcher()
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD) as c:
        # The routes are still there; only the mirroring is off.
        assert c.get("/api/commands/history").status_code == 200
    assert not fake.running


def test_the_real_watcher_finishes_blocks_before_the_shells_close(app, monkeypatch):
    order = []
    real_close = app.state.commands.close
    monkeypatch.setattr(app.state.commands, "close",
                        lambda: (order.append("watcher"), real_close()))
    real_close_all = app.state.terminals.close_all

    async def close_all():
        order.append("terminals")
        await real_close_all()

    monkeypatch.setattr(app.state.terminals, "close_all", close_all)
    monkeypatch.setattr(terminal_mod, "_HAS_PROC", True)
    with TestClient(app, base_url=LOOPBACK_URL, headers=DASHBOARD):
        pass
    assert order == ["watcher", "terminals"]


# -- R15: the snapshot is copied on the loop, only the disk read is threaded --


@pytest.fixture
def watched(tmp_path, client, app):
    """The real watcher over a fake /proc, attached to a real session, ticked
    by hand on the app's own loop (`client.portal`)."""
    from test_commandwatch import CLAUDE_PID, CONV, SID, FakeProc, FakeRegistry, \
        FakeSession, start_call

    session_id, ticket = _ticket(client)
    proc = FakeProc(tmp_path / "proc")
    proc.add(SID, "bash", 1, SID)
    proc.add(CLAUDE_PID, "claude", SID, SID)
    tasks = tmp_path / "claude-tmp" / CONV / "tasks"
    tasks.mkdir(parents=True)
    watcher = commandwatch.CommandWatcher(
        FakeRegistry(FakeSession(session_id, SID)), app.state.command_store,
        muted=set, note_skipped=lambda _p: None, proc=proc.root)
    app.state.commands = watcher

    class W:
        pass

    w = W()
    w.watcher, w.ticket, w.conv, w.proc, w.tasks = watcher, ticket, CONV, proc, tasks
    w.session_id = session_id
    w.start = lambda pid, command, task: start_call(w, pid, command, task=task)
    w.tick = lambda: client.portal.call(watcher.tick)
    return w


def test_a_chunk_during_the_log_read_appears_exactly_once(watched, client, monkeypatch):
    # A finished block (read from disk) and a running one (copied on the loop).
    done = watched.start(601, "echo a", "t1")
    done.write_bytes(b"a\n")
    watched.tick()
    watched.proc.remove(601)
    watched.tick()
    # Its outcome finishes it in the store, so the snapshot reads it from disk.
    assert client.portal.call(_async, watched.watcher.report_outcome, watched.session_id,
                              watched.conv, "echo a", "ok", 0) is True
    running = watched.start(602, "yes", "t2")
    running.write_bytes(b"one\n")
    watched.tick()

    entered, release = threading.Event(), threading.Event()
    real = commandwatch.complete_snapshot

    def slow(store_, live):
        entered.set()
        assert release.wait(5)
        return real(store_, live)

    monkeypatch.setattr(commandwatch, "complete_snapshot", slow)
    with client.websocket_connect(f"/api/commands/ws?ticket={watched.ticket}") as ws:
        assert entered.wait(5)
        # While the thread reads: a new chunk, streamed AND appended to the log.
        with running.open("ab") as f:
            f.write(b"two\n")
        watched.tick()
        assert "two" in watched.watcher._store.commands(watched.conv)[-1]["output"]
        release.set()
        snap = json.loads(ws.receive_text())["snapshot"]
        frame = json.loads(ws.receive_text())
    by_id = {b["id"]: b for b in snap["blocks"]}
    assert by_id["t1"]["output"] == "a\n"
    assert by_id["t2"]["output"] == "one\n"
    assert frame == {"output": {"id": "t2", "text": "two\n"}}


def test_the_thread_gets_plain_data_only(watched, client, monkeypatch):
    watched.start(602, "yes", "t2").write_bytes(b"one\n")
    watched.tick()
    loop_thread = []
    seen = []
    real = commandwatch.complete_snapshot

    def spy(store_, live):
        seen.append((threading.current_thread(), store_, live))
        return real(store_, live)

    client.portal.call(_async, lambda: loop_thread.append(threading.current_thread()))
    monkeypatch.setattr(commandwatch, "complete_snapshot", spy)
    with client.websocket_connect(f"/api/commands/ws?ticket={watched.ticket}") as ws:
        ws.receive_text()
    [(thread, store_, live)] = seen
    assert thread is not loop_thread[0]
    assert store_ is watched.watcher._store
    json.dumps(live)  # no watcher objects inside, only plain data
    assert not any(isinstance(v, commandwatch.CommandWatcher) for v in live.values())


async def _async(fn, *args):
    return fn(*args)


def test_a_failed_snapshot_read_closes_the_socket(client, app, monkeypatch, caplog):
    app.state.commands = FakeWatcher()

    def broken(store_, live):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(commandwatch, "complete_snapshot", broken)
    _, ticket = _ticket(client)
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/api/commands/ws?ticket={ticket}") as ws:
            ws.receive_text()
    assert closed.value.code == 1011
    assert "disk on fire" in caplog.text
    assert app.state.commands.unsubscribed == app.state.commands.subscribed


# -- final review fixes ---------------------------------------------------


def test_history_open_tails_each_log(client, eyeball_dir, home, monkeypatch):
    # Finding 1: "Open" on a conversation of huge logs stays small.
    monkeypatch.setattr(commandwatch, "LIVE_TAIL_CHARS", 4)
    _seed(eyeball_dir, home, CONV_A, output=b"0123456789")
    [command] = client.get(f"/api/commands/history/{CONV_A}").json()["commands"]
    assert command["output"] == "6789" and command["earlier_bytes"] == 6


def test_one_commands_whole_output_on_demand(client, eyeball_dir, home, monkeypatch):
    monkeypatch.setattr(commandwatch, "LIVE_TAIL_CHARS", 4)
    _seed(eyeball_dir, home, CONV_A, output=b"0123456789\xff")
    r = client.get(f"/api/commands/history/{CONV_A}/t1/output")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    # The bytes as stored: the browser decodes, never the server.
    assert r.content == b"0123456789\xff"


@pytest.mark.parametrize("conversation,task", [
    (CONV_A, "nope"), (CONV_A, "a.b"), (CONV_A, "..%2Ft1"), (CONV_A, "meta"),
    (UNKNOWN, "t1"), ("not-a-conversation", "t1"),
])
def test_whole_output_for_a_bad_id_is_404(client, eyeball_dir, home, conversation, task):
    _seed(eyeball_dir, home, CONV_A)
    assert client.get(f"/api/commands/history/{conversation}/{task}/output").status_code == 404


def test_history_reads_the_running_set_on_the_loop(client, app, eyeball_dir, home, monkeypatch):
    # Finding 5: the thread must not walk the watcher's dicts.
    _seed(eyeball_dir, home, CONV_A, size=65 * 1024 * 1024)
    app.state.command_store._sizes = None
    config.save(eyeball_dir, {"commands_budget_mb": 64})
    loop_thread, seen = [], []
    client.portal.call(_async, lambda: loop_thread.append(threading.current_thread()))

    def running():
        seen.append(threading.current_thread())
        return {CONV_A}

    monkeypatch.setattr(app.state.commands, "running_conversations", running)
    usage = client.get("/api/commands/history").json()["usage"]
    assert seen == loop_thread
    assert usage["saving"] is False  # the set it was handed protects CONV_A


def test_the_snapshot_is_serialised_off_the_loop(watched, client, monkeypatch):
    # Finding 1: json.dumps of a big snapshot must not run on the loop.
    watched.start(602, "yes", "t2").write_bytes(b"one\n")
    watched.tick()
    loop_thread, seen = [], []
    real = commandwatch.snapshot_message

    def spy(store_, live, linux):
        seen.append(threading.current_thread())
        return real(store_, live, linux)

    client.portal.call(_async, lambda: loop_thread.append(threading.current_thread()))
    monkeypatch.setattr(commandwatch, "snapshot_message", spy)
    with client.websocket_connect(f"/api/commands/ws?ticket={watched.ticket}") as ws:
        snap = json.loads(ws.receive_text())["snapshot"]
    assert snap["blocks"][0]["output"] == "one\n"
    assert len(seen) == 1 and seen[0] is not loop_thread[0]
