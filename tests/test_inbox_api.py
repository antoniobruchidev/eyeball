import subprocess
import threading
import time

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, push, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://localhost:7317"
TOKEN = "ExponentPushToken[abc_DEF-123]"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


class RecordingPusher:
    def __init__(self, fail=False):
        self.kinds = []
        self.fail = fail

    def notify(self, kind):
        self.kinds.append(kind)
        if self.fail:
            raise RuntimeError("push exploded")


def _app(eyeball_dir, push_sender=None, **kw):
    built = api.create_app(eyeball_dir, terminal=True,
                           push_sender=push_sender or RecordingPusher(), **kw)
    built.state.terminals.argv = ["/bin/sh"]
    return built


def _session(client):
    sid = client.post("/api/terminal/sessions", headers=DASHBOARD).json()["id"]
    return sid, client.app.state.terminals.get(sid)


def _reply(client, sid, token, text="Done.\n\nAll good."):
    return client.post(f"/api/terminal/sessions/{sid}/replies",
                       headers={"x-eyeball-reply-token": token}, json={"text": text})


def _notice(client, sid, token, message="Claude needs your permission to use Bash"):
    return client.post(f"/api/terminal/sessions/{sid}/notices",
                       headers={"x-eyeball-reply-token": token}, json={"message": message})


def _stored_tokens(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        return store.push_tokens(conn)
    finally:
        conn.close()


# --- the pusher is called after each inbox insert ---------------------------


def test_a_reply_and_a_notice_each_notify_once(eyeball_dir):
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _reply(client, sid, session.reply_token).status_code == 200
        assert _notice(client, sid, session.reply_token).status_code == 200
    assert pusher.kinds == ["reply", "permission"]


def _ask(client, sid, session, **fields):
    from eyeball import ask_hook
    body = {"event": "PermissionRequest", "session_id": "s1", "pid": session.pid, "at": time.monotonic(),
            "tool": "Bash", "input": {"command": "hush-hush"}, "cut": False,
            "call": ask_hook.fingerprint("Bash", {"command": "hush-hush"}), **fields}
    return client.post(f"/api/terminal/sessions/{sid}/questions",
                       headers={"x-eyeball-reply-token": session.reply_token}, json=body)


def test_a_question_buzzes_at_once_and_its_late_notice_does_not(eyeball_dir):
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _ask(client, sid, session, at=time.monotonic() - 6).status_code == 200
        assert pusher.kinds == ["permission"]
        [item] = _waiting(client)
        r = client.post(f"/api/terminal/sessions/{sid}/notices",
                        headers={"x-eyeball-reply-token": session.reply_token},
                        json={"message": "Claude needs your permission", "session_id": "s1",
                              "pid": session.pid, "at": time.monotonic()})
        assert r.status_code == 204
        assert _waiting(client) == [item] and pusher.kinds == ["permission"]
        assert item["kind"] == "permission" and item["session_id"] == sid
        assert item["message"] == "Claude needs your permission to use Bash"
        assert "hush" not in str(client.get(f"/api/inbox/{item['id']}", headers=DASHBOARD).json())
        # As before, the reply at the end of the turn takes it away.
        _reply(client, sid, session.reply_token)
        assert [i["kind"] for i in _waiting(client)] == ["reply"]


def test_a_helpers_question_stays_in_the_inbox_past_claudes_reply(eyeball_dir):
    """Helpers work on after Claude's own turn has ended."""
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 20, agent_id="a1", tool="Write")
        _ask(client, sid, session, at=time.monotonic() - 10)
        assert len(_waiting(client)) == 2
        for _ in range(2):  # Claude's own goes, also with the next reply only the helper's stays
            _reply(client, sid, session.reply_token)
            [left] = [i for i in _waiting(client) if i["kind"] == "permission"]
            assert left["message"] == "Claude needs your permission to use Write"
        assert pusher.kinds == ["permission", "permission", "reply", "reply"]
        client.post(f"/api/inbox/{left['id']}/dismiss", headers=DASHBOARD)
        _reply(client, sid, session.reply_token)
        assert [i["kind"] for i in _waiting(client)] == ["reply"] * 3  # put away by the owner
        # The next helper's question goes with a reply once it is over.
        _ask(client, sid, session, at=time.monotonic() - 5, agent_id="a2")
        client.post(f"/api/terminal/sessions/{sid}/questions", headers={"x-eyeball-reply-token": session.reply_token},
                    json={"event": "SubagentStop", "session_id": "s1", "pid": session.pid, "agent_id": "a2",
                          "at": time.monotonic()})
        _reply(client, sid, session.reply_token)
        assert [i["kind"] for i in _waiting(client)] == ["reply"] * 4


def _event(client, sid, session, name, route="handoffs/events", **fields):
    r = client.post(f"/api/terminal/sessions/{sid}/{route}", headers={"x-eyeball-reply-token": session.reply_token},
                    json={"event": name, "session_id": "s1", "pid": session.pid, "at": time.monotonic(), **fields})
    assert r.status_code < 300, r.text


def _permissions(client):
    return [i["message"].split()[-1] for i in _waiting(client) if i["kind"] == "permission"]


def test_a_question_answered_in_the_terminal_leaves_the_inbox_at_once(eyeball_dir):
    from eyeball import ask_hook
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 20, agent_id="a1", tool="Write")
        _ask(client, sid, session, at=time.monotonic() - 10)
        assert sorted(_permissions(client)) == ["Bash", "Write"]
        _event(client, sid, session, "PostToolUse", call=ask_hook.fingerprint("Bash", {"command": "hush-hush"}))
        assert _permissions(client) == ["Write"]
        _event(client, sid, session, "SubagentStop", route="questions", agent_id="a1")
        assert _permissions(client) == []


def test_a_question_does_not_take_the_place_of_another_open_one(eyeball_dir):
    from eyeball import ask_hook
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 10)
        _ask(client, sid, session, at=time.monotonic() - 9, tool="Edit",
             call=ask_hook.fingerprint("Edit", {"command": "hush-hush"}))
        assert sorted(_permissions(client)) == ["Bash", "Edit"]
        _event(client, sid, session, "PostToolUse", call=ask_hook.fingerprint("Edit", {"command": "hush-hush"}))
        assert _permissions(client) == ["Bash"]
        _event(client, sid, session, "Stop")
        assert _permissions(client) == []


def test_a_question_answered_on_the_phone_leaves_the_inbox_when_claude_has_it(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        q = _ask(client, sid, session).json()["id"]
        client.app.state.questions.answer(session, q, {"allow": True})
        assert _permissions(client) == ["Bash"]
        client.post(f"/api/terminal/sessions/{sid}/questions/{q}/taken", headers={"x-eyeball-reply-token": session.reply_token})
        assert _permissions(client) == []


def test_the_item_of_an_unexplained_notice_goes_when_the_owner_goes_on(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _notice(client, sid, session.reply_token)
        assert _permissions(client) == ["Bash"]
        _event(client, sid, session, "UserPromptSubmit", at=time.monotonic() + 5)
        assert _permissions(client) == []


@pytest.mark.parametrize("look", ["/api/terminal/sessions", "/api/terminal/sessions/{sid}/chat"])
def test_the_question_of_a_claude_that_died_leaves_the_inbox(eyeball_dir, look):
    child = subprocess.Popen(["sleep", "60"])
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, pid=child.pid)
        client.get(look.format(sid=sid), headers=DASHBOARD)
        assert _permissions(client) == ["Bash"]
        child.kill()
        child.wait()
        client.get(look.format(sid=sid), headers=DASHBOARD)
        assert _permissions(client) == []


def test_a_closed_terminal_asks_nothing(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session)
        _reply(client, sid, session.reply_token)
        _ask(client, sid, session, tool="Edit")
        client.delete(f"/api/terminal/sessions/{sid}", headers=DASHBOARD)
        assert [i["kind"] for i in _waiting(client)] == ["reply"]


def test_an_inbox_that_cannot_be_written_does_not_fail_claudes_hook(eyeball_dir, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk")
    monkeypatch.setattr(store, "dismiss_item", boom)
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 10)
        _event(client, sid, session, "Stop")


def _list(client):
    r = client.get("/api/terminal/sessions", headers=DASHBOARD)
    assert r.status_code == 200
    return [row["id"] for row in r.json()["sessions"]]


@pytest.mark.parametrize("terminal", [True, False])
def test_a_restart_takes_the_notices_of_the_terminals_it_ended(eyeball_dir, terminal):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _reply(client, sid, session.reply_token)
        _ask(client, sid, session)
        assert _permissions(client) == ["Bash"]
    again = api.create_app(eyeball_dir, terminal=terminal, push_sender=RecordingPusher())
    with TestClient(again, base_url=LOOPBACK_URL) as client:
        assert [i["kind"] for i in _waiting(client)] == ["reply"]


def test_a_start_that_cannot_write_the_inbox_serves_and_makes_up_for_it(eyeball_dir, monkeypatch):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        _ask(client, *_session(client))
    with monkeypatch.context() as mp:
        def boom(*a, **k):
            raise RuntimeError("disk")
        mp.setattr(store, "dismiss_other_permissions", boom)
        client = TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL)
        client.__enter__()
        assert _list(client) == []
        assert _permissions(client) == ["Bash"]
    try:
        _list(client)
        assert _permissions(client) == []
    finally:
        client.__exit__(None, None, None)


def test_a_dismissal_that_failed_is_made_up_for_at_the_next_look(eyeball_dir, monkeypatch):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 10)
        with monkeypatch.context() as mp:
            def boom(*a, **k):
                raise RuntimeError("disk")
            mp.setattr(store, "dismiss_item", boom)
            _event(client, sid, session, "Stop")
        assert _permissions(client) == ["Bash"]
        assert _list(client) == [sid]
        assert _permissions(client) == []


def test_a_terminal_closed_as_idle_takes_its_notice_along(eyeball_dir):
    from eyeball import terminal
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session)
        session.last_output_at = session.last_used_at = time.monotonic() - terminal.WAITING_IDLE_SECONDS - 60
        # Nothing of the shell's may come after that.
        session._fan_out = lambda chunk: None
        assert _list(client) == []
        assert _permissions(client) == []


def test_a_notice_kept_for_a_terminal_that_had_just_gone_goes(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        conn = store.connect(config.db_path(eyeball_dir))
        try:
            store.add_permission_item(conn, "gone", "Claude needs your permission to use Bash")
        finally:
            conn.close()
        assert _permissions(client) == ["Bash"]
        _list(client)
        assert _permissions(client) == []


def test_a_look_leaves_every_notice_whose_question_may_be_open(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session, at=time.monotonic() - 20, agent_id="a1", tool="Write")
        q = _ask(client, sid, session, at=time.monotonic() - 10).json()["id"]
        # An answer that nobody has fetched yet: the question may come back.
        client.app.state.questions.answer(session, q, {"allow": True})
        other, there = _session(client)
        _notice(client, other, there.reply_token, "Claude needs your permission to use WebFetch")
        for _ in range(3):
            assert sorted(_list(client)) == sorted([sid, other])
            assert sorted(_permissions(client)) == ["Bash", "WebFetch", "Write"]
        _event(client, sid, session, "Stop")
        _list(client)
        assert sorted(_permissions(client)) == ["WebFetch", "Write"]


def test_a_notice_that_could_not_be_kept_does_not_cost_the_one_before(eyeball_dir, monkeypatch):
    """Both are of the one hold on this terminal, which goes on."""
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _notice(client, sid, session.reply_token)
        with monkeypatch.context() as mp:
            def boom(*a, **k):
                raise RuntimeError("disk")
            mp.setattr(store, "add_permission_item", boom)
            _notice(client, sid, session.reply_token)
        _list(client)
        assert _permissions(client) == ["Bash"]


def test_a_look_while_questions_arrive_takes_none_of_them(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        done = threading.Event()

        def look():
            while not done.is_set():
                _list(client)

        looking = threading.Thread(target=look)
        looking.start()
        try:
            for n in range(40):
                assert _ask(client, sid, session, agent_id=f"a{n}").json()["id"]
        finally:
            done.set()
            looking.join()
        assert len(_permissions(client)) == 40


def test_a_question_that_is_over_already_does_not_buzz(eyeball_dir):
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        client.post(f"/api/terminal/sessions/{sid}/handoffs/events",
                    headers={"x-eyeball-reply-token": session.reply_token},
                    json={"event": "Stop", "session_id": "s1", "pid": session.pid, "at": time.monotonic()})
        assert _ask(client, sid, session, at=time.monotonic() - 5).json() == {"id": None}
        assert _waiting(client) == [] and pusher.kinds == []


def test_a_question_with_buzz_off_is_kept_and_silent(eyeball_dir):
    config.save(eyeball_dir, {"buzz": False})
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        _ask(client, sid, session)
        assert len(_waiting(client)) == 1 and pusher.kinds == []


def _waiting(client):
    return client.get("/api/inbox", headers=DASHBOARD).json()["items"]


def test_with_buzz_off_all_is_kept_and_nothing_notified(eyeball_dir):
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        client.put("/api/config", headers=DASHBOARD, json={"buzz": False})
        reply = _reply(client, sid, session.reply_token).json()["id"]
        notice = _notice(client, sid, session.reply_token).json()["id"]
        assert {i["id"]: i["kind"] for i in _waiting(client)} == {
            reply: "reply", notice: "permission"}
    assert pusher.kinds == []


def test_with_buzz_off_what_is_kept_stays_bounded(eyeball_dir):
    config.save(eyeball_dir, {"buzz": False})
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        for n in range(store.INBOX_REPLIES_KEPT + 3):
            _notice(client, sid, session.reply_token)
            _reply(client, sid, session.reply_token, f"Reply {n}")
            _notice(client, sid, session.reply_token)
        kinds = [i["kind"] for i in _waiting(client)]
    assert kinds.count("reply") == store.INBOX_REPLIES_KEPT
    assert kinds.count("permission") == 1


def test_a_failed_inbox_write_does_not_notify(eyeball_dir, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk")
    monkeypatch.setattr(store, "add_reply_item", boom)
    monkeypatch.setattr(store, "add_permission_item", boom)
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _reply(client, sid, session.reply_token).status_code == 200
        assert _notice(client, sid, session.reply_token).status_code == 200
    assert pusher.kinds == []


def test_a_raising_notify_does_not_fail_the_reply_or_notice(eyeball_dir):
    pusher = RecordingPusher(fail=True)
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _reply(client, sid, session.reply_token).status_code == 200
        assert _notice(client, sid, session.reply_token).status_code == 200
    assert pusher.kinds == ["reply", "permission"]


@pytest.mark.parametrize("failure", ["slow", "raise"])
def test_a_slow_or_failing_expo_does_not_hold_up_the_reply(eyeball_dir, failure):
    conn = store.connect(config.db_path(eyeball_dir))
    store.add_push_token(conn, TOKEN)
    conn.close()
    release = threading.Event()
    posted = threading.Event()

    def post(url, payload):
        posted.set()
        if failure == "slow":
            release.wait(2)
            return {"data": [{"status": "ok"}]}
        raise OSError("expo unreachable")

    real = push.Pusher(eyeball_dir, post=post)
    try:
        with TestClient(_app(eyeball_dir, real), base_url=LOOPBACK_URL) as client:
            sid, session = _session(client)
            start = time.monotonic()
            r = _reply(client, sid, session.reply_token)
            elapsed = time.monotonic() - start
            assert r.status_code == 200
            assert elapsed < 1.0
            assert posted.wait(2)
    finally:
        release.set()


def test_create_app_builds_a_real_pusher_by_default(eyeball_dir):
    built = api.create_app(eyeball_dir, terminal=True)
    assert isinstance(built.state.pusher, push.Pusher)


# --- inbox routes -------------------------------------------------------------


def test_inbox_list_get_dismiss_round_trip(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        rid = _reply(client, sid, session.reply_token).json()["id"]
        items = client.get("/api/inbox", headers=DASHBOARD).json()["items"]
        assert [(i["id"], i["kind"], i["first_line"]) for i in items] == [(rid, "reply", "Done.")]
        got = client.get(f"/api/inbox/{rid}", headers=DASHBOARD)
        assert got.status_code == 200
        assert got.json()["markdown"].startswith("Done.")
        r = client.post(f"/api/inbox/{rid}/dismiss", headers=DASHBOARD)
        assert r.status_code == 204
        assert client.get("/api/inbox", headers=DASHBOARD).json()["items"] == []


def test_unknown_inbox_item_is_404(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        assert client.get("/api/inbox/r_nope", headers=DASHBOARD).status_code == 404
        assert client.post("/api/inbox/r_nope/dismiss", headers=DASHBOARD).status_code == 404


def test_inbox_routes_need_the_dashboard_header(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        assert client.get("/api/inbox").status_code == 403
        assert client.get("/api/inbox/x").status_code == 403
        assert client.post("/api/inbox/x/dismiss").status_code == 403
        assert client.post("/api/push/tokens", json={"token": TOKEN}).status_code == 403
        assert client.request("DELETE", "/api/push/tokens", json={"token": TOKEN}).status_code == 403


def test_inbox_handlers_check_the_owner_role(eyeball_dir, monkeypatch):
    # The middleware already refuses a tester every one of these; this is the
    # handler's own check, so a later widening of the middleware is not enough.
    monkeypatch.setattr(remoteauth, "role_of", lambda scope: remoteauth.TESTER)
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        assert client.get("/api/inbox", headers=DASHBOARD).status_code == 403
        assert client.get("/api/inbox/x", headers=DASHBOARD).status_code == 403
        assert client.post("/api/inbox/x/dismiss", headers=DASHBOARD).status_code == 403
        assert client.post("/api/push/tokens", headers=DASHBOARD,
                           json={"token": TOKEN}).status_code == 403
        assert client.request("DELETE", "/api/push/tokens", headers=DASHBOARD,
                              json={"token": TOKEN}).status_code == 403


def test_tester_cookie_is_refused_every_inbox_route(eyeball_dir):
    app = _app(eyeball_dir, remote_token="owner-tok", tester_token="tester-tok")
    client = TestClient(app, base_url="http://localhost", headers=DASHBOARD,
                        follow_redirects=False)
    client.cookies.set(remoteauth.COOKIE, "tester-tok")
    for method, path in [("GET", "/api/inbox"), ("GET", "/api/inbox/x"),
                         ("POST", "/api/inbox/x/dismiss"), ("POST", "/api/push/tokens"),
                         ("DELETE", "/api/push/tokens")]:
        assert client.request(method, path, json={"token": TOKEN}).status_code == 403, path


# --- push tokens ----------------------------------------------------------------


def test_registering_a_token_twice_stores_one_row(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        for _ in range(2):
            r = client.post("/api/push/tokens", headers=DASHBOARD, json={"token": TOKEN})
            assert r.status_code == 204
    assert _stored_tokens(eyeball_dir) == [TOKEN]


def test_unregistering_a_token_removes_it(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        client.post("/api/push/tokens", headers=DASHBOARD, json={"token": TOKEN})
        r = client.request("DELETE", "/api/push/tokens", headers=DASHBOARD, json={"token": TOKEN})
        assert r.status_code == 204
        # unknown token: still 204, nothing to do
        r = client.request("DELETE", "/api/push/tokens", headers=DASHBOARD, json={"token": TOKEN})
        assert r.status_code == 204
    assert _stored_tokens(eyeball_dir) == []


@pytest.mark.parametrize("bad", ["", "abc", "ExponentPushToken[]", "ExponentPushToken[a b]",
                                 "ExponentPushToken[a]x", "ExpoPushToken[a]",
                                 "ExponentPushToken[a]\n"])
def test_a_malformed_token_is_400(eyeball_dir, bad):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        r = client.post("/api/push/tokens", headers=DASHBOARD, json={"token": bad})
        assert r.status_code == 400
        r = client.request("DELETE", "/api/push/tokens", headers=DASHBOARD, json={"token": bad})
        assert r.status_code == 400
    assert _stored_tokens(eyeball_dir) == []


def _send(eyeball_dir):
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        store.add_file_item(conn, path="a.txt", checkout="/x", reason=None,
                            is_dir=False, session_id=None)
    finally:
        conn.close()


def test_send_buzzes_when_on(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    store.init_db(config.db_path(eyeball_dir))
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        _send(eyeball_dir)
        client.app.state.watch_sends_once()
        client.app.state.watch_sends_once()
    assert pusher.kinds == ["file"]


def test_send_kept_but_silent_when_buzz_off(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    store.init_db(config.db_path(eyeball_dir))
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        config.save(eyeball_dir, {"buzz": False})
        _send(eyeball_dir)
        client.app.state.watch_sends_once()
        assert pusher.kinds == []
        items = client.get("/api/inbox", headers=DASHBOARD).json()["items"]
    assert any(i["kind"] == "file" for i in items)


def test_a_send_after_the_newest_row_went_still_buzzes(eyeball_dir):
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        _send(eyeball_dir)
        client.app.state.watch_sends_once()
        conn = store.connect(config.db_path(eyeball_dir))
        try:
            conn.execute("DELETE FROM inbox WHERE kind = 'file'")
            conn.commit()
        finally:
            conn.close()
        _send(eyeball_dir)
        client.app.state.watch_sends_once()
    assert pusher.kinds == ["file", "file"]


def test_a_row_written_mid_tick_buzzes_once(eyeball_dir, monkeypatch):
    pusher = RecordingPusher()
    real = store.file_items_after

    def racing(conn, seq):
        _send(eyeball_dir)  # lands after the tick began, before it reads the rows
        return real(conn, seq)

    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        _send(eyeball_dir)
        monkeypatch.setattr(store, "file_items_after", racing)
        client.app.state.watch_sends_once()
        monkeypatch.setattr(store, "file_items_after", real)
        client.app.state.watch_sends_once()
        client.app.state.watch_sends_once()
    assert pusher.kinds == ["file", "file"]  # once each, not three


def test_a_failed_startup_baseline_does_not_stop_serving(eyeball_dir, monkeypatch):
    pusher = RecordingPusher()
    real = store.latest_file_seq
    calls = []

    def flaky(conn):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db locked")
        return real(conn)

    monkeypatch.setattr(store, "latest_file_seq", flaky)
    _send(eyeball_dir)
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        assert client.get("/api/inbox", headers=DASHBOARD).status_code == 200
        client.app.state.watch_sends_once()  # becomes the baseline: the old row is quiet
        _send(eyeball_dir)
        client.app.state.watch_sends_once()
    assert pusher.kinds == ["file"]


def test_existing_rows_do_not_buzz_on_start(tmp_path):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir()
    store.init_db(config.db_path(eyeball_dir))
    _send(eyeball_dir)
    pusher = RecordingPusher()
    with TestClient(_app(eyeball_dir, pusher), base_url=LOOPBACK_URL) as client:
        client.app.state.watch_sends_once()
    assert pusher.kinds == []
