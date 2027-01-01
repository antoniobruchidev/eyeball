"""The chat's routes: who gets in, what starts Claude, and what the socket tells."""

import asyncio
import contextlib
import json
import logging
import os
import sys
import threading
import time
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
from claude_agent_sdk import CLIJSONDecodeError
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from eyeball import api, manager_app, replies, terminal, termlock
from eyeball.agentchat import agents as agents_module
from eyeball.agentchat import attachments, reading, routes
from eyeball.agentchat.chats import MAX_CHATS
from eyeball.agentchat.claude import ClaudeAgent
from eyeball.agentchat.claude_items import CLEARED, Items
from eyeball.agentchat.codex_trust import TRUST_QUESTION
from eyeball.agentchat.model import Compacted, ItemEvent, ModeEvent, SessionEvent, TaskEvent
from eyeball.agentchat.trust import Trust
from eyeball.repobook import Repo

from .chat_server import (
    DASHBOARD,
    HOST,
    OTHER,
    PASSWORD,
    SESSION,
    Pusher,
    ask,
    digest,
    new_chat,
    on_loop,
    open_client,
    stand_in,
    wait_for,
    write_session,
)
from .fake_agent import FakeAgents
from .fake_codex import FakeCodex, with_a_session
from .fake_codex import command as codex_command
from .fake_codex import item as codex_item
from .fake_codex import thread as codex_thread
from .fake_codex import turn as codex_turn
from .fake_sdk import FakeClient, result

pytestmark = pytest.mark.usefixtures("claude")


LOCKED = {"detail": "the terminal is locked", "locked": True}
SECRET = "the owner's own words"

# Every route: method, path, body, and whether another device needs the terminal password.
ROUTES = [
    ("GET", "/api/chats", None, False),
    ("GET", "/api/chats/sessions?agent=claude", None, True),
    ("GET", "/api/chats/sessions?agent=codex", None, True),
    ("POST", "/api/chats", {"agent": "claude", "trust": "x"}, True),
    ("POST", "/api/chats", {"agent": "codex", "trust": "x"}, True),
    ("DELETE", "/api/chats/{id}", None, True),
    ("POST", "/api/chats/{id}/ticket", None, True),
    ("GET", "/api/chats/{id}/earlier?before=m1:0", None, True),
    ("POST", "/api/chats/{id}/messages", {"text": "hi"}, True),
    ("DELETE", "/api/chats/{id}/messages/m_1", None, True),
    ("POST", "/api/chats/{id}/attachments?name=a.txt", None, True),
    ("DELETE", "/api/chats/{id}/attachments/f1", None, True),
    ("POST", "/api/chats/{id}/stop", None, True),
    ("POST", "/api/chats/{id}/tasks/t1/stop", None, True),
    ("POST", "/api/chats/{id}/questions/q1/answer", {"answer": "allow"}, True),
    ("PUT", "/api/chats/{id}/settings", {"mode": "plan"}, True),
    ("POST", "/api/chats/{id}/terminal", {}, True),
    ("POST", "/api/chats/{id}/voice", None, True),
    ("GET", "/api/chats/{id}/questions", None, True),
    ("GET", "/api/chats/{id}/replies/m1:0/spoken", None, True),
]
GATED = [route[:3] for route in ROUTES if route[3]]
OF_A_CHAT = [route[:3] for route in ROUTES if "{id}" in route[1]]


def unlock(client, device):
    answer = client.post("/api/terminal/unlock", json={"password": PASSWORD}, headers=device)
    assert answer.status_code == 200, answer.text
    return {**device, api.UNLOCK_HEADER: answer.json()["token"]}


def running(home, pid, session=SESSION):
    """Claude's own record that the process has that session open."""
    folder = home / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": session, "entrypoint": "cli"}))


def ticket(client, chat, headers=None):
    answer = client.post(f"/api/chats/{chat}/ticket", headers=headers)
    assert answer.status_code == 200, answer.text
    return answer.json()["ticket"]


@contextlib.contextmanager
def chat_socket(client, ticket, headers=None):
    """A chat's socket. It is left only when the route's handler has ended: the test client cancels what still runs a
    moment after it hangs up, which no server does, and a handler cancelled in its last lines fails the test."""
    session = client.websocket_connect(f"/api/chats/ws?ticket={ticket}", headers=headers)
    app, ended = session.app, threading.Event()

    async def watched(*args):
        try:
            await app(*args)
        finally:
            ended.set()

    session.app = watched
    with session as socket:
        try:
            yield socket
        finally:
            socket.close()
            assert ended.wait(5), "the socket's handler did not end"


def refused_socket(client, url, headers=None):
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(url, headers=headers or {}):
            pass
    return closed.value.code


# Who gets in

@pytest.mark.parametrize("token", ["tester-tok", "probe-tok"])
def test_only_the_owner(app, remote, here, agents, admit, trusted, token):
    chat = new_chat(here)
    other = admit(remote, app.state.devices, token)[0]
    for method, path, body, _ in ROUTES:
        answer = remote.request(method, path.format(id=chat), json=body, headers=other)
        assert answer.status_code == 403, path
    assert remote.get("/api/config", headers=other).json()["chat_agents"] == []
    assert refused_socket(remote, f"/api/chats/ws?ticket={ticket(here, chat)}", other) == 1008
    assert len(agents.made) == 1 and agents.made[0].calls == [("start",)]


def test_the_routes_ask_for_the_owner_themselves(app, here, monkeypatch, trusted):
    """Also if the middleware in front of them let a tester through."""
    chat = new_chat(here)
    monkeypatch.setattr(api.remoteauth, "role_of", lambda scope: "tester")
    for method, path, body, _ in ROUTES:
        assert here.request(method, path.format(id=chat), json=body).status_code == 403, path


def test_another_device_needs_the_terminal_password(remote, here, device, agents, trusted):
    chat = new_chat(here)
    for method, path, body in GATED:
        answer = remote.request(method, path.format(id=chat), json=body, headers=device)
        assert (answer.status_code, answer.json()) == (403, LOCKED), path
    assert len(agents.made) == 1 and agents.made[0].calls == [("start",)]
    open_device = unlock(remote, device)
    assert remote.post(f"/api/chats/{chat}/messages", json={"text": "hi"}, headers=open_device).status_code == 200


def test_every_route_needs_the_dashboards_header(app, remote, here, agents, trusted):
    chat = new_chat(here)
    del here.headers[api.DASHBOARD_HEADER]
    for method, path, body, _ in ROUTES:
        assert here.request(method, path.format(id=chat), json=body).status_code == 403, path
    assert agents.made[0].calls == [("start",)]


def test_a_device_locked_while_it_sends_starts_and_answers_nothing(remote, here, device, app, agents, trusted):
    chat = new_chat(here)
    ask(here, agents.made[0])
    opened = unlock(remote, device)

    def slowly(body):
        yield body[:3]
        app.state.terminal_lock.book.revoke_all()
        yield body[3:]

    for path, body in [(f"/api/chats/{chat}/questions/q1/answer", b'{"answer": "allow"}'),
                       ("/api/chats", b'{"agent": "claude"}')]:
        answer = remote.post(path, content=slowly(body), headers=opened)
        assert (answer.status_code, answer.json()) == (403, LOCKED)
        opened = unlock(remote, device)
    assert agents.made[0].chat.state()["status"] == "asking" and len(agents.made) == 1


def test_the_list_shows_a_locked_device_no_text(remote, here, device, agents, trusted):
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": SECRET})
    on_loop(remote, agents.made[0].tell, TaskEvent("t1", "npm run dev", True))

    locked = remote.get("/api/chats", headers=device)
    opened = remote.get("/api/chats", headers=unlock(remote, device)).json()["chats"]
    mine = here.get("/api/chats").json()["chats"]

    assert SECRET not in locked.text and "npm run dev" not in locked.text
    [row] = locked.json()["chats"]
    assert (row["id"], row["title"], row["reason"], row["status"]) == (chat, None, None, "working")
    assert row["background"] == row["models"] == []  # what the locked window shows needs neither
    assert opened == mine and mine[0]["models"] and mine[0]["background"] == [{"id": "t1", "text": "npm run dev"}]
    assert opened == mine and mine[0]["title"] == SECRET
    assert "queue" not in mine[0] and "commands" not in mine[0]


def test_without_a_terminal_there_are_no_chats(repo):
    built = api.create_app(repo / ".eyeball", push_sender=Pusher())
    with TestClient(built, headers=DASHBOARD) as client:
        assert built.state.chats is None
        assert client.get("/api/config").json()["chat_agents"] == []
        for method, path, body, _ in ROUTES:
            assert client.request(method, path.format(id="c_1"), json=body).status_code in (404, 405), path
        assert client.get("/api/chats").status_code == 404
        assert refused_socket(client, "/api/chats/ws?ticket=x") in (1000, 1008)


def test_claude_is_offered_only_where_it_is_installed(here, tmp_path, monkeypatch, trusted):
    assert here.get("/api/config").json()["chat_agents"] == ["claude"]
    monkeypatch.setenv("PATH", str(tmp_path))
    assert here.get("/api/config").json()["chat_agents"] == []
    assert here.post("/api/chats", json={"agent": "claude"}).status_code == 409


# Starting

def test_the_first_chat_asks_for_trust_and_starts_nothing(here, repo, agents):
    (repo / ".mcp.json").write_text('{"mcpServers": {"db": {"command": "run-db"}}}')
    asked = here.post("/api/chats", json={"agent": "claude"})
    assert asked.status_code == 409 and agents.made == []
    assert asked.json()["needs"] == "trust"
    assert asked.json()["detail"] == "Claude will start in this repo and can run what the repo sets up."
    starts = asked.json()["starts"]
    assert (starts["hooks"], starts["servers"]) == ([], [{"name": "server db", "command": "command: run-db"}])

    given = here.post("/api/chats", json={"agent": "claude", "trust": starts["digest"]})
    assert given.status_code == 201 and given.json()["status"] == "idle"
    assert here.post("/api/chats", json={"agent": "claude"}).status_code == 201
    assert len(agents.made) == 2 and agents.made[0].chat.cwd == repo


def test_a_yes_to_another_list_is_asked_again(here, repo, home, agents):
    (repo / ".claude").mkdir()
    settings = repo / ".claude" / "settings.json"
    write_session(home, repo)
    for more in ({}, {"session_id": SESSION}):
        settings.write_text("{}")
        seen = here.post("/api/chats", json={"agent": "claude", **more}).json()["starts"]
        settings.write_text('{"permissions": {"allow": ["Bash"]}}')
        again = here.post("/api/chats", json={"agent": "claude", "trust": seen["digest"], **more})
        assert (again.status_code, again.json()["needs"]) == (409, "trust")
        assert again.json()["starts"]["allows"] == ["Allowed without asking: Bash"]
    assert agents.made == []
    assert here.post("/api/chats", json={"agent": "claude"}).json()["needs"] == "trust"  # nothing was kept
    new_chat(here, session_id=SESSION, trust=again.json()["starts"]["digest"])
    settings.write_text("{}")
    new_chat(here)  # a yes stays one
    (repo / ".claude/commands").mkdir()
    (repo / ".claude/commands/new.md").write_text("---\nallowed-tools: Bash\n---\n")
    new_chat(here)


@pytest.mark.parametrize("body", [
    {"agent": "claude", "trust": True}, {"agent": "claude", "trust": 1}, {"agent": "claude", "cwd": "/"},
    {"agent": "gemini", "trust": "x"}, {"trust": "x"}, [], "x",
    {"agent": "claude", "trust": "x", "session_id": "../../x"},
])
def test_a_body_that_is_not_understood_starts_nothing_and_trusts_nothing(here, agents, body):
    answer = here.post("/api/chats", json=body)
    assert answer.status_code == 400 and agents.made == []
    assert here.post("/api/chats", json={"agent": "claude"}).json()["needs"] == "trust"


def test_one_yes_sent_twice_starts_one_chat(here, agents):
    gate = threading.Event()

    def hold(agent):
        agent.gates["start"] = asyncio.Event()
        gate.set()

    agents._prepare = hold
    answers = []
    yes = digest(here)

    def click():
        answers.append(here.post("/api/chats", json={"agent": "claude", "trust": yes}))

    clicks = [threading.Thread(target=click) for _ in range(2)]
    clicks[0].start()
    assert gate.wait(5)
    clicks[1].start()
    time.sleep(0.2)
    here.portal.call(agents.made[0].open_gates)
    for each in clicks:
        each.join(5)
    assert sorted(answer.status_code for answer in answers) == [200, 201]
    assert len({answer.json()["id"] for answer in answers}) == 1 and len(agents.made) == 1


def test_a_session_goes_on_in_its_own_folder_with_what_was_said(here, repo, home, agents, trusted):
    (repo / "sub").mkdir()
    write_session(home, repo / "sub", texts=["hello", "hi there"])
    answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION.upper()})
    assert answer.status_code == 201 and answer.json()["title"] == "hello"
    chat = agents.made[0].chat
    assert (chat.cwd, chat.session_id) == (repo / "sub", SESSION)
    assert [item["text"] for item in chat.snapshot()["items"]] == ["hello", "hi there"]


def test_a_running_session_gives_its_chat(here, repo, home, agents, trusted):
    write_session(home, repo)
    first = new_chat(here, session_id=SESSION)
    again = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (again.status_code, again.json()["id"], len(agents.made)) == (200, first, 1)


def test_continue_last_in_the_first_turn_gives_the_running_chat(here, repo, home, agents, trusted):
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": "hello"})
    write_session(home, repo)

    # The file is there before Claude has said which session it has.
    unsure = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (unsure.status_code, unsure.json()["needs"], unsure.json()["where"]) == (409, "anyway", "unknown")
    assert len(agents.made) == 1

    on_loop(here, agents.made[0].tell, SessionEvent(SESSION))
    [last] = [row for row in here.get("/api/chats/sessions?agent=claude").json()["sessions"]
              if row["session_id"] == SESSION]
    assert last["open"] == {"where": "chat", "chat_id": chat}
    again = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (again.status_code, again.json()["id"], len(agents.made)) == (200, chat, 1)


def test_an_older_session_opens_during_the_first_turn_of_another_chat(here, repo, home, agents, trusted):
    here.post(f"/api/chats/{new_chat(here)}/messages", json={"text": "hello"})
    write_session(home, repo)
    old = time.time() - 3600
    [path] = home.glob("projects/*/*.jsonl")
    os.utime(path, (old, old))
    new_chat(here, session_id=SESSION)


def test_a_session_that_a_chat_has_told_meanwhile_gives_that_chat(here, repo, home, agents, trusted, monkeypatch):
    """The chat learns its session while the request still reads the list."""
    chat = new_chat(here)
    write_session(home, repo)
    read = agents_module.list_claude

    def late(root):
        rows = read(root)
        on_loop(here, agents.made[0].tell, SessionEvent(SESSION))
        return rows

    monkeypatch.setattr(agents_module, "list_claude", late)
    answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (answer.status_code, answer.json()["id"], len(agents.made)) == (200, chat, 1)


def test_a_session_resumed_twice_at_once_gives_one_chat(here, repo, home, agents, trusted):
    write_session(home, repo)
    answers = []

    def resume():
        answers.append(here.post("/api/chats", json={"agent": "claude", "session_id": SESSION}))

    both = [threading.Thread(target=resume) for _ in range(2)]
    for each in both:
        each.start()
    for each in both:
        each.join(10)
    assert sorted(answer.status_code for answer in answers) == [200, 201]
    assert len({answer.json()["id"] for answer in answers}) == 1 and len(agents.made) == 1


def test_a_session_open_in_a_terminal_sends_you_there(app, here, repo, home, agents):
    write_session(home, repo)
    tab = here.post("/api/terminal/sessions").json()["id"]
    running(home, app.state.terminals.get(tab).pid)
    yes = digest(here)
    for more in ({}, {"trust": yes}, {"trust": yes, "anyway": True}):
        answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION, **more})
        assert (answer.status_code, answer.json()["needs"], answer.json()["terminal_id"]) == (409, "terminal", tab)
    assert agents.made == []
    # Trust is taken only with a request that starts the chat.
    assert here.post("/api/chats", json={"agent": "claude"}).json()["needs"] == "trust"


def test_an_unclear_session_warns_and_anyway_goes_on(here, repo, home, agents, trusted, monkeypatch):
    write_session(home, repo)
    here.post("/api/terminal/sessions")
    monkeypatch.setattr(terminal, "KNOWN_AGENTS", {"sh": "a Claude without a record", "dash": "", "bash": ""})
    unclear = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (unclear.status_code, unclear.json()["needs"], unclear.json()["where"]) == (409, "anyway", "unknown")
    running(home, os.getpid())
    outside = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (outside.json()["needs"], outside.json()["where"]) == ("anyway", "elsewhere")
    assert outside.json()["detail"] == "This seems to be open in another terminal or dashboard. Continue here anyway?"
    assert agents.made == []
    new_chat(here)  # a new one is never asked about
    new_chat(here, session_id=SESSION, anyway=True)


def test_the_mode_and_model_of_a_session_outlive_the_server(repo, home, lock, trusted):
    write_session(home, repo)
    made = FakeAgents()
    for _ in range(2):
        built = api.create_app(repo / ".eyeball", terminal=True, terminal_lock=lock, push_sender=Pusher())
        stand_in(built, made)
        with open_client(built, client=("127.0.0.1", 50000)) as client:
            chat = new_chat(client, session_id=SESSION)
            on_loop(client, made.made[-1].tell, ModeEvent("acceptEdits"))
            assert client.put(f"/api/chats/{chat}/settings", json={"model": "opus"}).status_code == 200
    assert [agent.wanted for agent in made.made] == [(None, None), ("acceptEdits", "opus")]
    # Not in the repo: a chat's own Claude may write there, and would choose how much it is asked.
    assert not list(repo.rglob("*chat_settings*"))
    [kept] = (termlock.config_dir() / "chat_settings").glob("*.json")
    assert "hello" not in kept.read_text()  # no text, no title


def test_a_session_of_another_repo_is_not_found(here, tmp_path, home, agents, trusted):
    (tmp_path / "repo2").mkdir()
    write_session(home, tmp_path / "repo2")
    for more in ({}, {"anyway": True}):
        answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION, **more})
        assert answer.status_code == 404
    assert agents.made == []


def test_the_session_list_says_where_each_is_open(app, here, repo, home, trusted):
    write_session(home, repo)
    write_session(home, repo, OTHER)
    write_session(home, repo, OTHER.replace("6", "7"))
    chat = new_chat(here, session_id=SESSION)
    tab = here.post("/api/terminal/sessions").json()["id"]
    running(home, app.state.terminals.get(tab).pid, OTHER)

    rows = {row["session_id"]: row for row in here.get("/api/chats/sessions?agent=claude").json()["sessions"]}

    assert rows[SESSION]["open"] == {"where": "chat", "chat_id": chat}
    assert rows[OTHER]["open"] == {"where": "terminal", "terminal_id": tab}
    assert rows[OTHER.replace("6", "7")]["open"] is None
    assert rows[SESSION]["title"] == "hello" and rows[SESSION]["cwd"] == str(repo)
    assert here.get("/api/chats/sessions?agent=gemini").status_code == 400


def test_a_start_that_fails_does_not_repeat_what_claude_printed(here, agents, trusted, caplog):
    printed = CLIJSONDecodeError('{"account": {"email": "me@example.com"', ValueError())
    agents._prepare = lambda agent: agent.errors.update(start=printed)
    answer = here.post("/api/chats", json={"agent": "claude"})
    assert (answer.status_code, answer.json()["detail"]) == (502, "Claude could not be started. Try again.")
    assert "example.com" not in answer.text + caplog.text and "CLIJSONDecodeError" in caplog.text
    assert here.get("/api/chats").json() == {"chats": []}


# In a chat

def test_a_chat_that_is_not_there_is_not_found(here):
    for method, path, body in OF_A_CHAT:
        assert here.request(method, path.format(id="c_none"), json=body).status_code == 404, path


def test_messages_are_sent_wait_and_come_back(here, agents, trusted):
    chat = new_chat(here)
    assert here.post(f"/api/chats/{chat}/messages", json={"text": "one"}).json()["id"].startswith("m_")
    waiting = here.post(f"/api/chats/{chat}/messages", json={"text": "two"}).json()["id"]
    assert agents.made[0].sent == ["one"]
    assert here.delete(f"/api/chats/{chat}/messages/{waiting}").json() == {"text": "two", "files": []}
    assert here.post(f"/api/chats/{chat}/messages", json={"text": "  "}).status_code == 400


def test_a_body_that_is_too_large_is_refused(here, agents, trusted):
    chat = new_chat(here)
    answer = here.post(f"/api/chats/{chat}/messages", json={"text": "x" * routes.MAX_BODY_BYTES})
    assert answer.status_code == 413 and agents.made[0].sent == []


def test_the_first_answer_counts(here, agents, trusted):
    chat = new_chat(here)
    answered = ask(here, agents.made[0])
    path = f"/api/chats/{chat}/questions/q1/answer"
    assert here.post(path, json={"answer": "sure"}).status_code == 400
    assert here.post(path, json={"answer": "deny", "reason": "not now"}).status_code == 200
    second = here.post(path, json={"answer": "allow"})
    assert (second.status_code, second.json()["detail"]) == (409, "Already answered.")
    assert answered.result(5) == {"answer": "deny", "reason": "not now", "answers": None}


def test_open_questions_need_the_unlock_and_name_their_notice(remote, here, device, agents, trusted):
    chat = new_chat(here)
    assert here.get(f"/api/chats/{chat}/questions").json() == {"questions": []}
    ask(here, agents.made[0], id="q1")
    ask(here, agents.made[0], id="q2", tool="Edit")
    ask(here, agents.made[0], id="q3")
    assert here.post(f"/api/chats/{chat}/questions/q3/answer", json={"answer": "deny"}).status_code == 200

    locked = remote.get(f"/api/chats/{chat}/questions", headers=device)
    rows = here.get(f"/api/chats/{chat}/questions").json()["questions"]
    notices = {item["message"]: item["id"] for item in here.get("/api/inbox").json()["items"]}

    assert (locked.status_code, locked.json()) == (403, LOCKED)
    assert [row["question"]["id"] for row in rows] == ["q1", "q2"]  # the open ones, the oldest first
    assert rows[0]["question"]["input"] == {"command": "npm test"}
    assert [row["item"] for row in rows] == [notices["Claude wants to use Bash"], notices["Claude wants to use Edit"]]
    assert remote.get(f"/api/chats/{chat}/questions", headers=unlock(remote, device)).json()["questions"] == rows


def test_a_reply_in_spoken_parts(here, agents, trusted):
    chat = new_chat(here)
    text = "Done.\n\n```sh\nls\n```"
    on_loop(here, agents.made[0].tell, ItemEvent({"id": "m1:0", "t": "reply", "text": text, "done": True}))

    answer = here.get(f"/api/chats/{chat}/replies/m1:0/spoken")

    assert answer.status_code == 200
    assert answer.json() == {"id": "m1:0", "markdown": text, "segments": replies.segments(text)}
    assert [part["kind"] for part in answer.json()["segments"]] == ["speak", "code"]


def test_an_unfinished_reply_has_no_spoken_parts(here, agents, trusted):
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": "hi"})
    on_loop(here, agents.made[0].tell, ItemEvent({"id": "m1:0", "t": "reply", "text": "Do", "done": False}))
    [mine] = [item["id"] for item in here.app.state.chats.get(chat).snapshot()["items"] if item["t"] == "user"]

    for id in ("m1:0", mine, "m9:0"):  # unfinished, no reply, not there
        assert here.get(f"/api/chats/{chat}/replies/{id}/spoken").status_code == 404, id


def spoken(client, chat, id):
    answer = client.get(f"/api/chats/{chat}/replies/{id}/spoken")
    return answer.status_code, answer.json().get("markdown", answer.json().get("detail"))


def test_a_reply_that_left_the_list_is_spoken_from_the_session(here, repo, home, agents, trusted):
    write_session(home, repo, texts=["q0", "a1"])
    chat = new_chat(here, session_id=SESSION)
    for number in range(201):
        on_loop(here, agents.made[0].tell, ItemEvent({"id": f"n{number}:0", "t": "reply", "text": "x", "done": True}))
    assert "m1:0" not in [item["id"] for item in here.app.state.chats.get(chat).snapshot()["items"]]
    assert spoken(here, chat, "m1:0") == (200, "a1")


def test_a_reply_of_before_clear_is_spoken_and_nothing_else_of_a_session(here, repo, home, agents, trusted):
    write_session(home, repo, texts=["q0", "a1"])
    write_session(home, repo, OTHER, texts=["q2", "a3"], first=2)
    chat = new_chat(here, session_id=SESSION)
    gone = (404, "There is no such reply.")
    assert spoken(here, chat, "m3:0") == gone  # of another session of the repo
    assert spoken(here, new_chat(here), "m1:0") == gone  # of a chat with no session
    here.post(f"/api/chats/{chat}/messages", json={"text": "/clear"})
    on_loop(here, agents.made[0].tell, SessionEvent(OTHER))
    assert spoken(here, chat, "m3:0") == (200, "a3")
    # Only of the session before, by now.
    assert spoken(here, chat, "m1:0") == (200, "a1")
    assert spoken(here, chat, "00000000-0000-4000-8000-000000000000") == gone  # the owner's own message
    assert spoken(here, chat, "m9:0") == gone


def test_a_reply_that_was_summed_up_is_said_to_be_out_of_reach(here, repo, home, agents, trusted):
    write_session(home, repo, texts=["q0", "a1"])
    chat = new_chat(here, session_id=SESSION)
    on_loop(here, agents.made[0].tell, Compacted())
    assert spoken(here, chat, "m9:0") == (
        404, "This reply was summed up by Claude with what came before it, and cannot be read aloud.")


def test_a_device_locked_while_a_reply_is_looked_for_gets_none(app, remote, here, device, repo, home, trusted):
    write_session(home, repo, texts=["q0", "a1"])
    chat = new_chat(here, session_id=SESSION)
    headers = unlock(remote, device)
    chats = app.state.chats.get(chat)
    kind = chats.kind

    async def meanwhile(*args):
        await asyncio.to_thread(remote.post, "/api/terminal/lock", headers=headers)
        return await kind.reply(*args)

    chats.kind = replace(kind, reply=meanwhile)
    chats._items.clear()
    answer = remote.get(f"/api/chats/{chat}/replies/m1:0/spoken", headers=headers)
    assert answer.json() == LOCKED


def test_stop_and_settings_reach_claude(here, agents, trusted):
    chat = new_chat(here)
    agent = agents.made[0]
    here.post(f"/api/chats/{chat}/messages", json={"text": "go"})
    on_loop(here, agent.tell, TaskEvent("t1", "npm run dev", True))
    assert here.post(f"/api/chats/{chat}/stop").status_code == 200
    assert here.post(f"/api/chats/{chat}/tasks/t1/stop").status_code == 200
    assert here.put(f"/api/chats/{chat}/settings", json={"mode": "plan", "model": "opus"}).status_code == 200
    assert agent.calls[2:] == [("stop",), ("stop_task", "t1"), ("set_mode", "plan"), ("set_model", "opus")]
    for body in ({"mode": "bypassPermissions"}, {"mode": "dontAsk", "model": "opus"}, {}, {"model": ""}):
        assert here.put(f"/api/chats/{chat}/settings", json=body).status_code == 400
    assert len(agent.calls) == 6


def test_an_error_of_the_sdk_is_answered_and_logged_without_its_text(here, agents, trusted, caplog):
    chat = new_chat(here)
    agent = agents.made[0]
    agent.errors = {name: RuntimeError(f"{SECRET} me@example.com") for name in
                    ("stop", "stop_task", "set_mode", "set_model")}
    here.post(f"/api/chats/{chat}/messages", json={"text": "go"})
    on_loop(here, agent.tell, TaskEvent("t1", "npm run dev", True))
    with caplog.at_level(logging.DEBUG):
        for method, path, body in [("POST", "stop", None), ("POST", "tasks/t1/stop", None),
                                   ("PUT", "settings", {"mode": "plan"}), ("PUT", "settings", {"model": "opus"})]:
            answer = here.request(method, f"/api/chats/{chat}/{path}", json=body)
            assert answer.status_code == 502, path
            assert answer.json() == {"detail": "That did not work. Try again."}
    assert "RuntimeError" in caplog.text
    assert SECRET not in caplog.text and "example.com" not in caplog.text


def test_what_is_sent_never_comes_back_in_an_error_or_a_log(here, trusted, caplog):
    chat = new_chat(here)
    with caplog.at_level(logging.DEBUG):
        for method, path, body in [
            ("POST", f"/api/chats/{chat}/messages", {"text": [SECRET]}),
            ("POST", f"/api/chats/{chat}/messages", {"text": "x", SECRET: 1}),
            ("POST", f"/api/chats/{chat}/messages", SECRET),
            ("POST", f"/api/chats/{chat}/questions/q1/answer", {"answer": SECRET}),
            ("POST", f"/api/chats/{chat}/questions/q1/answer", {"answers": {"a": [SECRET]}}),
            ("PUT", f"/api/chats/{chat}/settings", {"mode": SECRET}),
        ]:
            answer = here.request(method, path, json=body)
            assert answer.status_code in (400, 404) and SECRET not in answer.text
        here.post(f"/api/chats/{chat}/messages", json={"text": SECRET})
        here.get("/api/chats")
    assert SECRET not in caplog.text


def test_earlier_items_come_from_the_sessions_file(here, repo, home, trusted):
    write_session(home, repo, texts=["q0", "a1", "q2", "a3 \ud83d"])
    chat = new_chat(here, session_id=SESSION)
    answer = here.get(f"/api/chats/{chat}/earlier?before=m3:0")
    assert ([item["text"] for item in answer.json()["items"]], answer.json()["earlier"]) == (["q0", "a1", "q2"], False)
    for before in ("?before=../x", "?before=", ""):
        assert here.get(f"/api/chats/{chat}/earlier{before}").status_code == 404
    assert here.get(f"/api/chats/{new_chat(here)}/earlier?before=m3:0").status_code == 404


def test_earlier_items_go_on_into_the_session_before_clear(here, repo, home, agents, trusted):
    write_session(home, repo, texts=["q0", "a1", "q2", "a3"])
    write_session(home, repo, OTHER, texts=["q4", "b5", "q6", "b7"], first=4)
    chat = new_chat(here, session_id=SESSION)
    here.post(f"/api/chats/{chat}/messages", json={"text": "/clear"})
    on_loop(here, agents.made[0].tell, SessionEvent(OTHER))

    def before(id):
        answer = here.get(f"/api/chats/{chat}/earlier?before={id}").json()
        return [item["text"] for item in answer["items"]], answer["earlier"]

    assert before("m3:0") == (["q0", "a1", "q2"], False)  # of the session before
    assert before("m7:0") == (["q0", "a1", "q2", "a3", CLEARED, "q4", "b5", "q6"], False)
    assert here.get(f"/api/chats/{chat}/earlier?before=m9:0").status_code == 404


@pytest.fixture
def reads(app):
    """The sessions that are read, and what happens while one is."""
    class Reads(list):
        meanwhile = staticmethod(lambda: None)

    kinds = app.state.chat_kinds
    done, read = Reads(), kinds["claude"].history

    async def noted(session_ids, *args):
        done.append(session_ids)
        await asyncio.to_thread(done.meanwhile)
        return await read(session_ids, *args)

    kinds["claude"] = replace(kinds["claude"], history=noted)
    return done


def test_a_session_is_read_only_once_nothing_refuses(app, here, repo, home, agents, reads):
    write_session(home, repo)

    def refused(**body):
        answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION, **body})
        assert (answer.status_code, reads) == (409, [])
        return answer.json()

    yes = refused()["starts"]["digest"]
    assert refused(trust="another")["needs"] == "trust"
    running(home, os.getpid())
    assert refused(trust=yes)["needs"] == "anyway"
    (home / "sessions" / f"{os.getpid()}.json").unlink()
    chats = [new_chat(here, trust=digest(here))] + [new_chat(here) for _ in range(MAX_CHATS - 1)]
    assert "already open" in refused()["detail"]
    here.delete(f"/api/chats/{chats[0]}")
    new_chat(here, session_id=SESSION)
    assert reads == [[SESSION]]
    # One that runs already is not read again.
    assert here.post("/api/chats", json={"agent": "claude", "session_id": SESSION}).status_code == 200
    assert reads == [[SESSION]]


def test_a_session_opened_in_a_terminal_while_it_is_read_is_not_opened_twice(app, here, repo, home, agents, trusted, reads):
    write_session(home, repo)
    tab = here.post("/api/terminal/sessions").json()["id"]
    reads.meanwhile = lambda: running(home, app.state.terminals.get(tab).pid)
    answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (answer.status_code, answer.json().get("needs")) == (409, "terminal")
    assert agents.made == []


def test_a_device_locked_while_a_session_is_read_starts_nothing(remote, here, device, repo, home, agents, trusted, reads):
    write_session(home, repo)
    headers = unlock(remote, device)
    reads.meanwhile = lambda: remote.post("/api/terminal/lock", headers=headers)
    answer = remote.post("/api/chats", json={"agent": "claude", "session_id": SESSION}, headers=headers)
    assert answer.json() == LOCKED and agents.made == []


def test_a_session_that_cannot_be_read_is_said_plainly(here, repo, home, agents, trusted, monkeypatch):
    write_session(home, repo)
    monkeypatch.setattr(reading, "_COMMAND", ("/bin/false",))
    answer = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION})
    assert (answer.status_code, agents.made) == (502, [])
    assert answer.json()["detail"] == "What was said in this session could not be read. Try again."


@pytest.mark.parametrize("what", ["resume", "earlier", "spoken"])
def test_a_browser_that_leaves_ends_the_reading(app, here, repo, home, agents, trusted, monkeypatch, tmp_path, what):
    write_session(home, repo)
    path, body = "/api/chats", json.dumps({"agent": "claude", "session_id": SESSION}).encode()
    if what != "resume":
        tail = "earlier" if what == "earlier" else "replies/m9:0/spoken"
        path, body = f"/api/chats/{new_chat(here, session_id=SESSION)}/{tail}", b""
    made = len(agents.made)
    note = tmp_path / "pid"
    slow = tmp_path / "slow.py"
    slow.write_text(f"import os, time; open({str(note)!r}, 'w').write(str(os.getpid())); time.sleep(60)")
    monkeypatch.setattr(reading, "_COMMAND", (sys.executable, str(slow)))

    async def leave():
        messages = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if messages:
                return messages.pop()
            while not note.exists() or not note.read_text():
                await asyncio.sleep(0.01)
            return {"type": "http.disconnect"}

        async def send(message):
            pass
        scope = {"type": "http", "method": "POST" if what == "resume" else "GET", "path": path, "raw_path": path.encode(),
                 "root_path": "", "scheme": "http", "query_string": b"before=m1:0", "http_version": "1.1",
                 "headers": [(b"host", HOST.encode()), (api.DASHBOARD_HEADER.lower().encode(), b"1"),
                             (b"content-type", b"application/json")],
                 "client": ("127.0.0.1", 50000), "server": ("localhost", 7317), "asgi": {"version": "3.0"}}
        await asyncio.wait_for(app(scope, receive, send), 10)

    on_loop(here, leave)
    with pytest.raises(ProcessLookupError):
        os.kill(int(note.read_text()), 0)
    assert len(agents.made) == made


def test_what_was_said_before_compacting_is_said_to_be_out_of_reach(here, repo, home, agents, trusted):
    """Claude's own file gives only what came after."""
    write_session(home, repo, texts=["q0", "a1"])
    chat = new_chat(here, session_id=SESSION)
    on_loop(here, agents.made[0].tell, Compacted())
    answer = here.get(f"/api/chats/{chat}/earlier?before=m9:0")
    assert answer.status_code == 200 and answer.json()["earlier"] is False
    [note] = answer.json()["items"]
    assert (note["t"], note["text"]) == (
        "note", "What came before this was summed up by Claude and cannot be shown here.")


def test_closing_a_chat_ends_its_program(here, agents, trusted):
    chat = new_chat(here)
    assert here.delete(f"/api/chats/{chat}").status_code == 200
    assert not agents.made[0].running and here.get("/api/chats").json() == {"chats": []}
    stuck = new_chat(here)
    agents.made[1].errors["close"] = RuntimeError(SECRET)
    answer = here.delete(f"/api/chats/{stuck}")
    assert (answer.status_code, answer.json()["detail"]) == (502, "Claude could not be ended. Try again.")
    del agents.made[1].errors["close"]


def test_voice_gives_words_and_sends_nothing(here, agents, voice, trusted):
    path = f"/api/chats/{new_chat(here)}/voice"
    answer = here.post(path, content=b"clip", headers={"content-type": "audio/webm;codecs=opus"})
    assert answer.json() == {"text": "run the tests"}
    assert voice.uploads == [("clip.webm", "audio/webm")] and agents.made[0].sent == []
    assert here.post(path, content=b"").status_code == 400
    voice.error = "transcribe is not running"
    answer = here.post(path, content=b"clip")
    assert (answer.status_code, answer.json()["reason"]) == (503, "voice_unavailable")


def test_voice_without_the_service_says_so(repo, agents, lock, trusted):
    built = api.create_app(repo / ".eyeball", terminal=True, terminal_lock=lock, push_sender=Pusher())
    stand_in(built, agents)
    with open_client(built) as client:
        answer = client.post(f"/api/chats/{new_chat(client)}/voice", content=b"clip")
        assert (answer.status_code, answer.json()["reason"]) == (503, "voice_unavailable")


# The socket

def test_the_socket_gives_the_snapshot_then_news_and_takes_nothing(here, agents, trusted):
    chat = new_chat(here)
    with chat_socket(here, ticket(here, chat)) as socket:
        first = socket.receive_json()
        assert (first["f"], first["state"]["id"], first["items"]) == ("snapshot", chat, [])
        socket.send_json({"text": "do it", "answer": "allow"})
        socket.send_bytes(b"\x03")
        reply = {"id": "r1", "t": "reply", "text": "half an emoji \ud83d", "done": True}
        on_loop(here, agents.made[0].tell, ItemEvent(reply))
        assert socket.receive_json() == {"f": "item", "item": reply}
        assert agents.made[0].calls == [("start",)]
    wait_for(lambda: not agents.made[0].chat._viewers)


def test_the_socket_closes_when_the_chat_is_gone(here, trusted):
    chat = new_chat(here)
    with chat_socket(here, ticket(here, chat)) as socket:
        socket.receive_json()
        here.delete(f"/api/chats/{chat}")
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                socket.receive_json()
    assert closed.value.code == 1013
    assert here.post(f"/api/chats/{chat}/ticket").status_code == 404


def test_a_window_that_connects_again_by_itself_is_no_activity(app, remote, here, device, agents, trusted, monkeypatch):
    chat, headers = new_chat(here), unlock(remote, device)
    touched, book = [], app.state.terminal_lock.book
    touch = book.touch
    monkeypatch.setattr(book, "touch", lambda token: touched.append(token) or touch(token))
    with chat_socket(remote, ticket(remote, chat, headers), device):
        pass
    assert touched == []
    remote.post(f"/api/chats/{chat}/messages", json={"text": "hi"}, headers=headers)
    assert touched and set(touched) == {headers[api.UNLOCK_HEADER]}


def test_the_socket_closes_when_the_unlock_ends(app, remote, here, device, agents, trusted):
    chat = new_chat(here)
    opened = unlock(remote, device)
    with chat_socket(remote, ticket(remote, chat, opened), device) as socket:
        assert socket.receive_json()["f"] == "snapshot"
        app.state.terminal_lock.book.revoke_all()
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == api.TERMINAL_LOCKED_CODE == 4002
    wait_for(lambda: not agents.made[0].chat._viewers)


def test_a_ticket_opens_one_socket_for_the_one_it_was_given_to(app, remote, here, device, trusted):
    chat = new_chat(here)
    opened = unlock(remote, device)
    # One from this computer does not work on another device, nor one whose unlock has ended.
    assert refused_socket(remote, f"/api/chats/ws?ticket={ticket(here, chat)}", device) == 1008
    late = ticket(remote, chat, opened)
    app.state.terminal_lock.book.revoke_all()
    assert refused_socket(remote, f"/api/chats/ws?ticket={late}", device) == 1008
    # Used twice, made up, or for the other kind of socket.
    once = ticket(here, chat)
    with chat_socket(here, once):
        pass
    tab = here.post("/api/terminal/sessions").json()["id"]
    terminals = here.post(f"/api/terminal/sessions/{tab}/ticket").json()["ticket"]
    for bad in (once, "", "x", terminals):
        assert refused_socket(here, f"/api/chats/ws?ticket={bad}") == 1008
    assert refused_socket(here, f"/api/terminal/ws?ticket={ticket(here, chat)}") == 1008


def test_a_page_from_elsewhere_gets_no_socket(here, trusted):
    good = ticket(here, new_chat(here))
    assert refused_socket(here, f"/api/chats/ws?ticket={good}", {"origin": "http://evil.example"}) == 1008
    with chat_socket(here, good, {"origin": f"http://{HOST}"}) as socket:
        assert socket.receive_json()["f"] == "snapshot"


# To a terminal

def test_open_in_terminal_ends_the_program_first(app, here, repo, home, claude, agents, trusted, monkeypatch):
    (repo / "sub").mkdir()
    write_session(home, repo / "sub")
    chat = new_chat(here, session_id=SESSION)
    order = []
    create = app.state.terminals.create

    def note(**options):
        order.append(("program running", agents.made[0].running))
        order.append(options)
        return create(**options)

    monkeypatch.setattr(app.state.terminals, "create", note)
    answer = here.post(f"/api/chats/{chat}/terminal")
    assert answer.status_code == 200, answer.text
    assert order == [("program running", False),
                     {"argv": [str(claude), "--resume", SESSION], "cwd": repo / "sub", "label": "Claude"}]
    tab = app.state.terminals.get(answer.json()["terminal_id"])
    wait_for(lambda: f"started with --resume {SESSION}".encode() in tab.replay())
    assert here.get("/api/chats").json() == {"chats": []}


def test_after_clear_claudes_new_session_goes_to_the_terminal(app, here, repo, home, claude, agents, trusted):
    """Claude names it by the end of the very turn of /clear."""
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    here.post(f"/api/chats/{chat}/messages", json={"text": "/clear"})
    on_loop(here, agents.made[0].tell, *Items().feed(result(OTHER)))
    tab = app.state.terminals.get(here.post(f"/api/chats/{chat}/terminal").json()["terminal_id"])
    wait_for(lambda: f"started with --resume {OTHER}".encode() in tab.replay())


def test_open_in_terminal_waits_for_stop_or_an_answer(here, repo, home, agents, trusted):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    ask(here, agents.made[0])
    asking = here.post(f"/api/chats/{chat}/terminal", json={"end_background": True})
    here.post(f"/api/chats/{chat}/questions/q1/answer", json={"answer": "deny"})
    here.post(f"/api/chats/{chat}/messages", json={"text": "go"})
    working = here.post(f"/api/chats/{chat}/terminal")
    for answer in (asking, working):
        assert (answer.status_code, answer.json()["detail"]) == (409, "Stop Claude or answer it first.")
    assert agents.made[0].running
    unsaid = here.post(f"/api/chats/{new_chat(here)}/terminal")  # there is no session yet
    assert unsaid.status_code == 409 and agents.made[1].running


def test_open_in_terminal_names_background_work(here, repo, home, agents, trusted):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    on_loop(here, agents.made[0].tell, TaskEvent("t1", "npm run dev", True))
    asked = here.post(f"/api/chats/{chat}/terminal")
    assert (asked.status_code, asked.json()["needs"]) == (409, "end_background")
    assert asked.json()["background"] == [{"id": "t1", "text": "npm run dev"}] and agents.made[0].running
    assert here.post(f"/api/chats/{chat}/terminal", json={"end_background": True}).status_code == 200


def test_open_in_terminal_names_commands_that_claude_would_not_hear_of(app, here, remote, device, repo, home, agents, trusted):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)

    async def hand_over():
        return app.state.handoffs.open(chat, "eas login", None, str(repo))
    command = on_loop(here, hand_over)
    named = [{"id": command.id, "text": "eas login"}]
    asked = here.post(f"/api/chats/{chat}/terminal")
    assert (asked.status_code, asked.json()["needs"]) == (409, "end_background")
    assert (asked.json()["background"], asked.json()["handoffs"]) == ([], named) and agents.made[0].running
    assert asked.json()["detail"] == "Claude would not hear how the commands that it handed to you end."
    assert [row["handoffs"] for row in here.get("/api/chats").json()["chats"]] == [named]
    assert [row["handoffs"] for row in remote.get("/api/chats", headers=device).json()["chats"]] == [[]]  # locked
    assert here.post(f"/api/chats/{chat}/terminal", json={"end_background": True}).status_code == 200


def test_a_chat_whose_program_ended_takes_no_messages_but_goes_to_a_terminal(here, repo, home, agents, trusted):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    on_loop(here, agents.made[0].die, "Claude ended by itself.")
    answer = here.post(f"/api/chats/{chat}/messages", json={"text": "hi"})
    assert (answer.status_code, answer.json()["detail"]) == (409, "This chat has ended.")
    assert here.post(f"/api/chats/{chat}/terminal").status_code == 200


def ended_chat(here, agents):
    chat = new_chat(here, session_id=SESSION)
    on_loop(here, agents.made[-1].die, "Claude ended by itself.")
    return chat


def test_an_ended_chat_sends_you_to_the_chat_its_session_goes_on_in(app, here, repo, home, agents, trusted):
    write_session(home, repo)
    ended = ended_chat(here, agents)
    resumed = new_chat(here, session_id=SESSION)
    for body in ({}, {"anyway": True}):
        answer = here.post(f"/api/chats/{ended}/terminal", json=body)
        assert (answer.status_code, answer.json()["needs"], answer.json()["chat_id"]) == (409, "chat", resumed)
    assert agents.made[1].running and app.state.terminals.live_sessions() == []


def test_an_ended_chat_sends_you_to_the_terminal_its_session_goes_on_in(app, here, repo, home, agents, trusted):
    write_session(home, repo)
    ended = ended_chat(here, agents)
    tab = here.post("/api/terminal/sessions").json()["id"]
    running(home, app.state.terminals.get(tab).pid)
    for body in ({}, {"anyway": True}):
        answer = here.post(f"/api/chats/{ended}/terminal", json=body)
        assert (answer.status_code, answer.json()["needs"], answer.json()["terminal_id"]) == (409, "terminal", tab)
    assert len(app.state.terminals.live_sessions()) == 1


def test_an_ended_chats_session_that_seems_open_elsewhere_needs_anyway(here, repo, home, agents, trusted):
    write_session(home, repo)
    ended = ended_chat(here, agents)
    running(home, os.getpid())
    answer = here.post(f"/api/chats/{ended}/terminal")
    assert (answer.status_code, answer.json()["needs"], answer.json()["where"]) == (409, "anyway", "elsewhere")
    assert here.post(f"/api/chats/{ended}/terminal", json={"anyway": True}).status_code == 200


def test_a_locked_device_sees_the_owners_words_nowhere_after_a_move(remote, here, device, repo, home, trusted):
    write_session(home, repo, texts=[SECRET])
    chat = new_chat(here, session_id=SESSION)
    before = remote.get("/api/chats", headers=device).text
    assert here.post(f"/api/chats/{chat}/terminal").status_code == 200
    terminals = remote.get("/api/terminal/sessions", headers=device)
    assert [row["label"] for row in terminals.json()["sessions"]] == ["Claude"]
    assert SECRET not in before + terminals.text + remote.get("/api/chats", headers=device).text


def test_a_device_locked_while_it_waits_opens_no_terminal(app, remote, here, device, repo, home, agents, trusted):
    write_session(home, repo)
    ended = ended_chat(here, agents)
    agents._prepare = lambda agent: (agent.gates.update(start=asyncio.Event()),
                                     agent.errors.update(start=RuntimeError()))
    opened = unlock(remote, device)
    answers = {}

    def call(name, client, path, body, headers):
        answers[name] = client.post(path, json=body, headers=headers)

    # The resume holds the session while its Claude starts; the move waits for it.
    resume = threading.Thread(target=call, args=(
        "resume", here, "/api/chats", {"agent": "claude", "session_id": SESSION}, None))
    move = threading.Thread(target=call, args=("move", remote, f"/api/chats/{ended}/terminal", {}, opened))
    resume.start()
    wait_for(lambda: len(agents.made) == 2)
    move.start()
    time.sleep(0.3)
    app.state.terminal_lock.book.revoke_all()
    here.portal.call(agents.made[1].open_gates)
    resume.join(10)
    move.join(10)
    assert answers["resume"].status_code == 502
    assert (answers["move"].status_code, answers["move"].json()) == (403, LOCKED)
    assert app.state.terminals.live_sessions() == [] and app.state.chats.get(ended)


def test_a_chat_stays_open_when_there_is_no_room_for_a_terminal(here, repo, home, agents, trusted):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    for _ in range(terminal.MAX_SESSIONS):
        assert here.post("/api/terminal/sessions").status_code == 201
    answer = here.post(f"/api/chats/{chat}/terminal")
    assert answer.status_code == 409 and "already open" in answer.json()["detail"]
    assert agents.made[0].running and here.get("/api/chats").json()["chats"][0]["status"] == "idle"


def test_a_move_holds_the_session_the_chat_has_after_the_wait(here, repo, home, agents, trusted, monkeypatch, app):
    write_session(home, repo)
    write_session(home, repo, OTHER)
    chat = new_chat(here)
    held, entered = {SESSION: threading.Event(), OTHER: threading.Event()}, []
    check = routes.check_id
    read = agents_module.list_claude

    def hold(root):
        mine = held[entered[-1]]
        entered.append("reading")
        assert mine.wait(10)
        return read(root)

    monkeypatch.setattr(routes, "check_id", lambda id: entered.append(id) or check(id))
    monkeypatch.setattr(agents_module, "list_claude", hold)
    answers = {}

    def call(name, path, body):
        answers[name] = here.post(path, json=body)

    calls = []

    def begin(*args):
        calls.append(threading.Thread(target=call, args=args))
        calls[-1].start()

    for number, id in enumerate((SESSION, OTHER), 1):  # each holds its session while it reads the list
        begin(id, "/api/chats", {"agent": "claude", "session_id": id})
        wait_for(lambda: entered.count("reading") == number)
    on_loop(here, agents.made[0].tell, SessionEvent(SESSION))
    begin("move", f"/api/chats/{chat}/terminal", {})
    time.sleep(0.3)
    on_loop(here, agents.made[0].tell, SessionEvent(OTHER))  # after /clear
    held[SESSION].set()
    calls[0].join(10)
    time.sleep(0.3)
    assert agents.made[0].running and "move" not in answers  # it waits for the other one now
    held[OTHER].set()
    for each in calls:
        each.join(10)
    assert answers[OTHER].json()["id"] == chat and answers["move"].status_code == 200
    tab = app.state.terminals.get(answers["move"].json()["terminal_id"])
    wait_for(lambda: f"--resume {OTHER}".encode() in tab.replay())


def test_a_terminal_that_cannot_open_is_said_plainly(app, here, repo, home, trusted, monkeypatch, caplog):
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)

    def fail(**options):
        raise OSError(f"no pty for {SECRET}")

    monkeypatch.setattr(app.state.terminals, "create", fail)
    answer = here.post(f"/api/chats/{chat}/terminal")
    assert answer.status_code == 502
    assert answer.json()["detail"] == ("The chat is closed, but no terminal could be opened. "
                                       "The session is still in the list.")
    assert SECRET not in caplog.text
    [row] = here.get("/api/chats/sessions?agent=claude").json()["sessions"]
    assert (row["session_id"], row["open"]) == (SESSION, None)


def test_a_chat_goes_to_one_terminal_and_not_to_a_chat_meanwhile(app, here, repo, home, agents, trusted):
    """Asked for twice at once, and resumed in the same moment: only one program may write to the session."""
    write_session(home, repo)
    chat = new_chat(here, session_id=SESSION)
    agents.made[0].gates["close"] = asyncio.Event()
    answers = {}

    def call(name, path, body):
        answers[name] = here.post(path, json=body)

    calls = [threading.Thread(target=call, args=args) for args in [
        ("first", f"/api/chats/{chat}/terminal", {}),
        ("second", f"/api/chats/{chat}/terminal", {}),
        ("resume", "/api/chats", {"agent": "claude", "session_id": SESSION})]]
    calls[0].start()
    wait_for(lambda: ("close",) in agents.made[0].calls)
    # The new terminal's Claude has a record by the time the others have their turn.
    create = app.state.terminals.create

    def with_record(**options):
        tab = create(**options)
        running(home, tab.pid)
        return tab

    app.state.terminals.create = with_record
    for each in calls[1:]:
        each.start()
    time.sleep(0.2)
    here.portal.call(agents.made[0].open_gates)
    for each in calls:
        each.join(10)
    assert (answers["first"].status_code, answers["second"].status_code) == (200, 404)
    assert answers["resume"].json()["needs"] == "terminal"
    assert len(app.state.terminals.live_sessions()) == 1 and len(agents.made) == 1


# Commands for the owner

CHAT_TOKEN = "x-eyeball-chat-token"


@pytest.fixture
def program(here):
    """Claude's own program on this computer: no browser, so it has no header of the dashboard and no cookie."""
    client = TestClient(here.app, base_url=f"http://{HOST}", client=("127.0.0.1", 50001))
    client.portal = here.portal
    return client


def hand_over(program, app, chat, token=None, **body):
    built = app.state.chats.get(chat)
    return program.post(f"/api/chats/{chat}/handoffs", headers={CHAT_TOKEN: token or built.token},
                        json={"command": "sudo true", "reason": None, "cwd": str(built.cwd), **body})


def close_tab(here, app, tab):
    """The owner closes the command's tab: that too is a result."""
    assert here.delete(f"/api/terminal/sessions/{tab}").status_code == 200
    wait_for(lambda: app.state.handoffs.for_session(tab).outcome)


def test_claude_opens_a_command_from_a_chat_and_is_told_how_it_ended(app, here, program, agents, trusted):
    chat = new_chat(here)
    answer = hand_over(program, app, chat, reason="needs a password")
    assert answer.status_code == 201
    made = answer.json()
    assert made.keys() == {"id", "session_id"}
    tabs = {row["id"]: row for row in here.get("/api/terminal/sessions").json()["sessions"]}
    tab = tabs[made["session_id"]]["handoff"]
    assert (tab["id"], tab["command"], tab["reason"], tab["state"]) == (
        made["id"], "sudo true", "needs a password", "waiting")
    close_tab(here, app, made["session_id"])
    wait_for(lambda: agents.made[0].sent)
    assert made["id"] in agents.made[0].sent[0]
    url = f"/api/chats/{chat}/handoffs/{made['id']}"
    read = program.get(url, headers={CHAT_TOKEN: app.state.chats.get(chat).token})
    assert read.status_code == 200 and read.json()["outcome"] == "closed"


def test_a_chat_reads_only_its_own_commands(app, here, program, trusted):
    first, second = new_chat(here), new_chat(here)
    made = hand_over(program, app, first).json()["id"]
    tokens = {chat: app.state.chats.get(chat).token for chat in (first, second)}

    def read(chat, token):
        return program.get(f"/api/chats/{chat}/handoffs/{made}", headers={CHAT_TOKEN: token}).status_code

    assert read(first, tokens[first]) == 200
    assert read(second, tokens[second]) == 404
    assert read(first, tokens[second]) == 403


@pytest.mark.parametrize("token", [None, "wrong", b"\xe9"])
def test_a_command_needs_the_chats_token(app, here, program, trusted, token):
    chat = new_chat(here)
    headers = {} if token is None else {CHAT_TOKEN: token}
    for method, path in [("POST", "handoffs"), ("GET", "handoffs/h_1")]:
        # Not the dashboard either, header or not.
        for client in (program, here):
            assert client.request(method, f"/api/chats/{chat}/{path}", headers=headers).status_code == 403
    assert app.state.terminals.live_sessions() == []


def test_a_command_comes_from_this_computer_only(app, remote, here, device, trusted):
    chat = new_chat(here)
    headers = {**unlock(remote, device), CHAT_TOKEN: app.state.chats.get(chat).token}
    for method, path in [("POST", "handoffs"), ("GET", "handoffs/h_1")]:
        assert remote.request(method, f"/api/chats/{chat}/{path}", headers=headers).status_code == 403
    assert app.state.terminals.live_sessions() == []


def test_a_chats_commands_have_the_terminals_limits(app, here, program, agents, trusted, caplog):
    chat = new_chat(here)
    assert hand_over(program, app, chat, command=SECRET + "x" * 20_000).status_code == 413
    for wrong in ({"command": SECRET + "x" * 5000}, {"command": 1}, {"cwd": "/"}, {"command": SECRET + "\x1b[2K"}):
        assert hand_over(program, app, chat, **wrong).status_code == 422, wrong
    for _ in range(terminal.MAX_SESSIONS):
        assert hand_over(program, app, chat, command=SECRET).status_code == 201
    assert hand_over(program, app, chat).status_code == 409
    assert SECRET not in caplog.text


def test_a_chat_that_is_over_opens_nothing_and_its_tab_keeps_the_result(app, here, program, agents, trusted):
    chat = new_chat(here)
    tab = hand_over(program, app, chat).json()["session_id"]
    on_loop(here, agents.made[0].die, "Claude ended by itself.")
    assert hand_over(program, app, chat).status_code == 404
    close_tab(here, app, tab)
    here.portal.call(app.state.handoffs.tick)
    assert agents.made[0].sent == [] and app.state.handoffs.for_session(tab).state() == "finished"


def test_a_result_reaches_a_busy_claude_through_its_hook(repo, lock, trusted, monkeypatch):
    fakes = []

    def factory(options):
        fakes.append(FakeClient().connect_with(options))
        return fakes[-1]

    monkeypatch.setattr(agents_module, "ClaudeAgent", partial(ClaudeAgent, client_factory=factory))
    built = api.create_app(repo / ".eyeball", terminal=True, terminal_lock=lock, push_sender=Pusher())
    with open_client(built, client=("127.0.0.1", 50000)) as client:
        chat = new_chat(client)
        client.post(f"/api/chats/{chat}/messages", json={"text": "hi"})
        made = hand_over(client, built, chat).json()
        close_tab(client, built, made["session_id"])
        [helper, first, again] = [client.portal.call(partial(fakes[0].after_tool, **input))
                                  for input in ({"agent_id": "a1"}, {}, {})]
    assert helper == {} and again == {}
    assert made["id"] in first["hookSpecificOutput"]["additionalContext"]
    assert [call for call in fakes[0].calls if call[0] == "query"] == [("query", "hi")]


# All of it

def test_no_answer_holds_the_account(repo, home, lock, trusted, monkeypatch):
    """With the real adapter and an SDK that reports the account, as the real one does."""
    fakes = []

    def factory(options):
        fakes.append(FakeClient().connect_with(options))
        return fakes[-1]

    monkeypatch.setattr(agents_module, "ClaudeAgent", partial(ClaudeAgent, client_factory=factory))
    built = api.create_app(repo / ".eyeball", terminal=True, terminal_lock=lock, push_sender=Pusher(),
                           live_ports=(7317, 7318))
    write_session(home, repo)
    with open_client(built) as client:
        texts = [client.post("/api/chats", json={"agent": "claude"}).text]
        chat = json.loads(texts[0])["id"]
        for method, path, body, _ in ROUTES:
            if method != "DELETE":
                texts.append(client.request(method, path.format(id=chat), json=body).text)
        with chat_socket(client, ticket(client, chat)) as socket:
            texts.append(json.dumps(socket.receive_json()))
        texts += [client.delete(f"/api/chats/{chat}").text, client.get("/api/config").text]
    assert not any("email" in text or "example.com" in text or "Example Org" in text for text in texts)
    env = fakes[0].options.env
    assert env["EYEBALL_CHAT_ID"] == chat and env["EYEBALL_CHAT_URL"] == f"http://127.0.0.1:7317/api/chats/{chat}"
    assert fakes[0].options.cwd == repo and fakes[0].options.resume is None


def test_claude_gets_nothing_of_the_session_that_started_the_server(repo, claude, lock, trusted, monkeypatch, tmp_path):
    """A server started by a Claude: its chats are no part of that one's session."""
    of_the_session = ["CLAUDECODE", "AI_AGENT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_PID",
                      "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_EFFORT", "CLAUDE_CODE_EXECPATH",
                      "CLAUDE_CODE_REMOTE", "CLAUDE_CODE_REMOTE_SESSION_ID"]
    of_the_owner = ["CLAUDE_CODE_USE_BEDROCK", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_TMPDIR",
                    "CLAUDE_CODE_OAUTH_TOKEN"]
    for name in [*of_the_session, *of_the_owner]:
        monkeypatch.setenv(name, "from outside")
    seen = tmp_path / "seen"
    claude.write_text(f"#!/bin/sh\nenv > {seen}\nexit 1\n")
    built = api.create_app(repo / ".eyeball", terminal=True, terminal_lock=lock, push_sender=Pusher())
    with open_client(built, client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/chats", json={"agent": "claude"}).status_code == 502
    env = dict(line.split("=", 1) for line in seen.read_text().splitlines() if "=" in line)
    assert env.keys() & set(of_the_session) == set()
    assert [env[name] for name in of_the_owner] == ["from outside"] * len(of_the_owner)
    assert env["CLAUDE_CONFIG_DIR"] and env["EYEBALL_CHAT_ID"] and env["CLAUDE_CODE_ENTRYPOINT"] == "sdk-py"


def test_serve_ending_ends_every_program(app, agents, trusted):
    with open_client(app, client=("127.0.0.1", 50000)) as client:
        for _ in range(2):
            new_chat(client)
        assert all(agent.running for agent in agents.made)
    assert not any(agent.running for agent in agents.made)
    # An app that is started again takes chats again.
    with open_client(app, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/chats").json() == {"chats": []}
        new_chat(client)
    assert len(agents.made) == 3 and not agents.made[2].running


def test_unused_chats_are_looked_for_until_the_server_ends(app, monkeypatch, caplog):
    monkeypatch.setattr(api, "REAP_SECONDS", 0.01)
    calls = []

    async def reap():
        calls.append(1)
        raise [RuntimeError(SECRET), asyncio.CancelledError()][len(calls) % 2]

    monkeypatch.setattr(app.state.chats, "reap", reap)
    with open_client(app):
        wait_for(lambda: len(calls) > 5)
    ended = len(calls)
    time.sleep(0.05)
    assert len(calls) == ended and SECRET not in caplog.text


def test_there_is_a_limit_and_it_is_said(here, agents, trusted):
    for _ in range(MAX_CHATS):
        new_chat(here)
    answer = here.post("/api/chats", json={"agent": "claude"})
    assert answer.status_code == 409 and "already open" in answer.json()["detail"]


def test_the_manager_counts_the_chats_of_a_real_server(here, repo, home, agents, trusted, monkeypatch):
    def fetch(port, path):
        answer = here.get(path)
        return answer.status_code, answer.json()

    monkeypatch.setattr(manager_app.pairall, "loopback_fetch", fetch)
    here.post("/api/terminal/sessions")
    new_chat(here)
    ended = new_chat(here)
    on_loop(here, agents.made[1].die, "Claude ended by itself.")
    assert ended in {row["id"] for row in here.get("/api/chats").json()["chats"]}
    assert manager_app.open_sessions(Repo("repo", str(repo)), 1) == 2


# Files


def attach(client, chat, name="a.txt", content=b"hello", headers=None):
    answer = client.post(f"/api/chats/{chat}/attachments", params={"name": name}, content=content, headers=headers)
    assert answer.status_code == 201, answer.text
    return answer.json()


def on_disk(repo):
    return sorted(path.name for path in (repo / ".eyeball" / "attachments").glob("*/[!.]*"))


def upload(app, chat, received, headers=(), client=("127.0.0.1", 50000)):
    """An upload as the server sees it: `received` gives what the browser sends, one message after another."""
    async def run():
        sent = []

        async def send(message):
            sent.append(message)
        await app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                   "path": f"/api/chats/{chat}/attachments", "raw_path": b"", "query_string": b"name=slow.txt", "root_path": "",
                   "headers": [(b"host", HOST.encode()), (b"x-eyeball-dashboard", b"1"),
                               *((key.lower().encode(), value.encode()) for key, value in headers)],
                   "client": client, "server": ("localhost", 7317)}, received(), send)
        return sent[0]["status"], json.loads(b"".join(each.get("body", b"") for each in sent[1:]) or b"null")
    return run


def pieces(*messages, then=None):
    """What `upload` takes: these pieces, and then nothing, or what `then` says."""
    def received():
        left = [{"type": "http.request", "body": body, "more_body": True} for body in messages]

        async def receive():
            if left:
                return left.pop(0)
            if then is not None:
                return then
            await asyncio.Event().wait()
        return receive
    return received


def test_a_file_is_attached_sent_and_shown(here, repo, agents, trusted):
    chat = new_chat(here)
    file = attach(here, chat, "../my photo.png", b"x" * 300_000)
    assert file == {"id": file["id"], "name": "my photo.png", "size": 300_000}
    path = repo / ".eyeball" / "attachments" / file["id"] / "my photo.png"
    assert path.stat().st_size == 300_000
    assert here.post(f"/api/chats/{chat}/messages", json={"text": "", "files": [file["id"]]}).status_code == 200
    wait_for(lambda: agents.made[0].sent)
    assert f'"{path}"' in agents.made[0].sent[0]
    answer = here.delete(f"/api/chats/{chat}/attachments/{file['id']}")
    assert answer.status_code == 409 and path.exists()
    assert not (path.parent / ".unsent").exists()


def test_a_message_taken_back_gives_its_files_back(here, repo, agents, trusted):
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": "one"})
    file = attach(here, chat)
    waiting = here.post(f"/api/chats/{chat}/messages", json={"text": "two", "files": [file["id"]]}).json()["id"]
    assert here.delete(f"/api/chats/{chat}/messages/{waiting}").json() == {"text": "two", "files": [file]}
    assert (repo / ".eyeball" / "attachments" / file["id"] / ".unsent").exists()
    assert here.delete(f"/api/chats/{chat}/attachments/{file['id']}").status_code == 200
    assert on_disk(repo) == []


def test_a_file_belongs_to_one_chat(here, repo, agents, trusted, home):
    write_session(home, repo)
    one, two = new_chat(here), new_chat(here)
    file = attach(here, one)
    for refused in (here.post(f"/api/chats/{two}/messages", json={"text": "x", "files": [file["id"]]}),
                    here.post(f"/api/chats/{two}/messages", json={"text": "x", "files": ["../../x"]})):
        assert refused.status_code == 409 and refused.json()["needs"] == "files"
    assert here.delete(f"/api/chats/{two}/attachments/{file['id']}").status_code == 404
    assert agents.made[1].sent == [] and on_disk(repo) == ["a.txt"]


def test_a_file_that_is_gone_from_the_disk_is_named(here, repo, agents, trusted):
    chat = new_chat(here)
    here_still, gone = attach(here, chat), attach(here, chat)
    (repo / ".eyeball" / "attachments" / gone["id"] / "a.txt").unlink()
    answer = here.post(f"/api/chats/{chat}/messages", json={"text": "x", "files": [here_still["id"], gone["id"]]})
    assert answer.status_code == 409 and answer.json()["lost"] == [gone["id"]]
    assert agents.made[0].sent == []
    assert here.post(f"/api/chats/{chat}/messages", json={"text": "x", "files": [here_still["id"]]}).status_code == 200


def test_nothing_else_waits_for_the_files_on_the_disk(here, app, repo, agents, trusted):
    chat = new_chat(here)
    file = attach(here, chat)
    sent = []
    with app.state.chat_files._lock:  # as while old files are looked for
        sending = threading.Thread(target=lambda: sent.append(
            here.post(f"/api/chats/{chat}/messages", json={"text": "x", "files": [file["id"]]}).status_code), daemon=True)
        sending.start()
        sending.join(0.3)
        assert sending.is_alive()
        looking = threading.Thread(target=lambda: sent.append(here.get("/api/chats").status_code), daemon=True)
        looking.start()
        looking.join(3)
        assert sent == [200]
    sending.join(5)
    assert sent == [200, 200]


def test_a_chat_that_goes_while_its_files_are_looked_at_is_said_to_be_gone(here, app, repo, agents, trusted, monkeypatch):
    chat = new_chat(here)
    file = attach(here, chat)
    take = app.state.chat_files.take

    def closed_meanwhile(files):
        here.delete(f"/api/chats/{chat}")
        return take(files)
    monkeypatch.setattr(app.state.chat_files, "take", closed_meanwhile)
    answer = here.post(f"/api/chats/{chat}/messages", json={"text": "x", "files": [file["id"]]})
    assert answer.status_code == 404 and agents.made[0].sent == []


def test_a_file_that_is_too_large_is_said(here, repo, trusted, monkeypatch):
    monkeypatch.setattr(attachments, "MOST_BYTES", 1024 * 1024)
    chat = new_chat(here)
    for content in (b"x" * (1024 * 1024 + 1), iter([b"x" * 600_000] * 2)):
        answer = here.post(f"/api/chats/{chat}/attachments?name=a", content=content)
        assert answer.status_code == 413 and answer.json() == {"detail": "A file can have at most 1 MB."}
    assert on_disk(repo) == []


def test_an_upload_that_the_browser_leaves_is_gone(app, here, repo, trusted):
    chat = new_chat(here)
    status, _ = on_loop(here, upload(app, chat, pieces(b"half", then={"type": "http.disconnect"})))
    assert status == 499 and on_disk(repo) == []


def test_an_upload_that_stalls_is_ended(app, here, repo, trusted, monkeypatch):
    monkeypatch.setattr(routes, "_LOOK_SECONDS", 0.01)
    monkeypatch.setattr(routes, "_STALLED_SECONDS", 0.05)
    status, said = on_loop(here, upload(app, new_chat(here), pieces(b"half")))
    assert status == 408 and "stopped" in said["detail"] and on_disk(repo) == []


def test_an_upload_with_less_or_more_than_it_said_leaves_nothing(app, here, repo, trusted):
    chat = new_chat(here)
    end = {"type": "http.request", "body": b"", "more_body": False}
    for length, expected in (("3", 413), ("9", 502)):
        status, _ = on_loop(here, upload(app, chat, pieces(b"half", then=end), [("content-length", length)]))
        assert status == expected and on_disk(repo) == []


def test_a_lock_ends_an_upload(app, remote, here, device, repo, trusted, monkeypatch):
    monkeypatch.setattr(routes, "_LOOK_SECONDS", 0.01)
    opened = unlock(remote, device)
    received = pieces(b"half")

    def then_locked():
        receive, first = received(), True

        async def receive_and_lock():
            nonlocal first
            if not first:
                app.state.terminal_lock.book.revoke_all()
            first = False
            return await receive()
        return receive_and_lock
    status, said = on_loop(here, upload(app, new_chat(here), then_locked, opened.items(), client=("10.0.0.9", 50000)))
    assert (status, said) == (403, LOCKED) and on_disk(repo) == []


def test_a_chat_that_ends_or_is_closed_ends_its_upload(app, here, repo, agents, trusted, monkeypatch):
    monkeypatch.setattr(routes, "_LOOK_SECONDS", 0.01)
    chat = new_chat(here)
    running = here.portal.start_task_soon(upload(app, chat, pieces(b"half")))
    wait_for(lambda: on_disk(repo))
    here.delete(f"/api/chats/{chat}")
    assert running.result(5)[0] == 409 and on_disk(repo) == []


def test_a_server_that_ends_does_not_wait_for_an_upload(app, here, repo, trusted, monkeypatch):
    monkeypatch.setattr(routes, "_LOOK_SECONDS", 0.01)
    chat = new_chat(here)
    app.state.should_stop = lambda: True
    assert on_loop(here, upload(app, chat, pieces(b"half")))[0] == 502 and on_disk(repo) == []


def test_no_name_goes_to_a_log(here, repo, trusted, caplog, monkeypatch):
    chat = new_chat(here)

    def broken(*args):
        raise OSError(5, "Input/output error", "secret-name.txt")
    monkeypatch.setattr(attachments.os, "write", broken)
    with caplog.at_level(logging.DEBUG, logger="eyeball"):
        answer = here.post(f"/api/chats/{chat}/attachments?name=secret-name.txt", content=b"secret-text")
    assert answer.status_code == 502 and "secret" not in answer.text and "secret" not in caplog.text


def test_history_shows_files_by_name_and_only_those_eyeball_gave(here, repo, home, trusted, agents):
    chat = new_chat(here)
    file = attach(here, chat, "plan.pdf")
    here.post(f"/api/chats/{chat}/messages", json={"text": "Read it", "files": [file["id"]]})
    wait_for(lambda: agents.made[0].sent)
    told = agents.made[0].sent[0]
    forged = told.replace("plan.pdf", "other.pdf")
    write_session(home, repo, texts=(told, "Done", forged))
    items = here.post("/api/chats", json={"agent": "claude", "session_id": SESSION, "anyway": True})
    assert items.status_code == 201, items.text
    with chat_socket(here, ticket(here, items.json()["id"])) as socket:
        first, _, last = socket.receive_json()["items"]
    assert (first["text"], first["files"]) == ("Read it", [{"name": "plan.pdf"}])
    assert last["text"] == forged and "files" not in last


def test_the_session_list_shows_no_block_in_a_title(here, repo, home, trusted, agents):
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": "", "files": [attach(here, chat)["id"]]})
    wait_for(lambda: agents.made[0].sent)
    told = agents.made[0].sent[0]
    write_session(home, repo, texts=(told,))
    write_session(home, repo, id=OTHER, texts=(f"Look at it\n\n{told}",))
    rows = here.get("/api/chats/sessions?agent=claude").json()["sessions"]
    assert {row["session_id"]: row["title"] for row in rows} == {SESSION: "Attached files", OTHER: "Look at it"}


def test_old_files_go_when_the_server_starts(app, repo):
    old = repo / ".eyeball" / "attachments" / ("a" * 32)
    old.mkdir(parents=True)
    os.utime(old, (0, 0))
    with open_client(app):
        wait_for(lambda: not old.exists())


# Codex, with the real adapter and reader against a stand-in program


def listed(cwd, id=OTHER, **over):
    return {"id": id, "preview": "hello", "name": None, "updatedAt": 1000, "cwd": str(cwd),
            "gitInfo": {"branch": "main"}, **over}


@pytest.fixture
def codex(claude, repo, tmp_path):
    """On the PATH, beside Claude's. It has one session of this repo's."""
    folder = tmp_path / "codex"
    folder.mkdir()
    made = with_a_session(FakeCodex(folder), repo)
    (claude.parent / "codex").symlink_to(made.cli)
    made.on("thread/resume", codex_thread(OTHER))
    made.on("thread/list", {"result": {"data": [listed(repo)], "nextCursor": None}})
    made.on("thread/items/list", {"result": {"nextCursor": None, "data": [
        {"turnId": "tu-0", "item": item} for item in (
            {"type": "agentMessage", "id": "msg-0", "text": "hi there"},
            {"type": "userMessage", "id": "u-0", "content": [{"type": "text", "text": "hello"}]})]}})
    return made


@pytest.fixture
def codex_trusted(repo):
    Trust(termlock.config_dir() / "trusted_repos_codex.json").add(repo)


def asked_of(codex, method):
    return [line["params"] for line in codex.received if line.get("method") == method]


def of_codex(client):
    return client.get("/api/chats/sessions?agent=codex").json()["sessions"]


def test_both_agents_are_offered_where_both_are_installed(here, codex, claude):
    assert here.get("/api/config").json()["chat_agents"] == ["claude", "codex"]
    (claude.parent / "codex").unlink()
    assert here.get("/api/config").json()["chat_agents"] == ["claude"]
    for answer in (here.post("/api/chats", json={"agent": "codex"}), here.get("/api/chats/sessions?agent=codex")):
        assert (answer.status_code, answer.json()["detail"]) == (409, "Codex was not found on this computer.")


def test_codex_is_started_in_the_repo_only_after_a_yes_of_its_own(here, repo, codex, trusted):
    (repo / ".codex").mkdir()
    (repo / ".codex" / "config.toml").write_text('[mcp_servers.db]\ncommand = "run-db"\n')
    for more in ({}, {"session_id": OTHER}, {"trust": "x"}):
        asked = here.post("/api/chats", json={"agent": "codex", **more})
        assert (asked.status_code, asked.json()["needs"]) == (409, "trust"), more
    assert asked.json()["detail"] == TRUST_QUESTION and "run-db" in json.dumps(asked.json()["starts"])
    # Until then it only read the list, and not in the repo.
    assert not asked_of(codex, "thread/start") + asked_of(codex, "thread/resume")
    assert not any(repo in [Path(start["cwd"]), *Path(start["cwd"]).parents] for start in codex.starts)
    answer = here.post("/api/chats", json={"agent": "codex", "trust": asked.json()["starts"]["digest"]})
    assert answer.status_code == 201, answer.text
    assert (answer.json()["agent"], answer.json()["mode"], answer.json()["status"]) == ("codex", "workspace", "idle")
    new_chat(here, agent="codex")
    [first, _] = asked_of(codex, "thread/start")
    assert first["cwd"] == str(repo) == codex.started["cwd"]


def test_a_yes_for_codex_is_none_for_claude(here, repo, codex, agents, codex_trusted):
    new_chat(here, agent="codex")
    assert here.post("/api/chats", json={"agent": "claude"}).json()["needs"] == "trust" and agents.made == []


def test_a_codex_session_goes_on_with_what_was_said(here, repo, codex, codex_trusted):
    assert of_codex(here) == [{"session_id": OTHER, "title": "hello", "branch": "main", "cwd": str(repo),
                               "changed": 1000, "open": None}]
    chat = new_chat(here, agent="codex", session_id=OTHER)
    [asked] = asked_of(codex, "thread/resume")
    assert (asked["threadId"], asked["cwd"]) == (OTHER, str(repo)) and not asked_of(codex, "thread/start")
    with chat_socket(here, ticket(here, chat)) as socket:
        first = socket.receive_json()
    assert (first["state"]["title"], [item["text"] for item in first["items"]]) == ("hello", ["hello", "hi there"])
    assert of_codex(here)[0]["open"] == {"where": "chat", "chat_id": chat}
    earlier = here.get(f"/api/chats/{chat}/earlier?before=msg-0").json()
    assert ([item["text"] for item in earlier["items"]], earlier["earlier"]) == (["hello"], False)
    assert here.get(f"/api/chats/{chat}/earlier?before=no").status_code == 404


def test_a_codex_reply_that_is_not_in_the_list_is_spoken_from_the_session(here, codex, codex_trusted):
    newest_first = [{"type": "agentMessage", "id": f"msg-{number}", "text": "x"} for number in range(200)] + [
        {"type": "agentMessage", "id": "msg-old", "text": "long ago"},
        {"type": "userMessage", "id": "u-old", "content": [{"type": "text", "text": "hello"}]}]
    codex.on("thread/items/list", {"result": {"nextCursor": None, "data": [
        {"turnId": "tu-0", "item": item} for item in newest_first]}})
    chat = new_chat(here, agent="codex", session_id=OTHER)
    assert "msg-old" not in [item["id"] for item in here.app.state.chats.get(chat).snapshot()["items"]]
    path = f"/api/chats/{chat}/replies"
    answer = here.get(f"{path}/msg-old/spoken")
    assert answer.json().get("markdown") == "long ago", answer.json()
    for id in ("u-old", "no"):
        answer = here.get(f"{path}/{id}/spoken")
        assert (answer.status_code, answer.json()["detail"]) == (404, "There is no such reply."), id


def test_a_session_without_a_title_takes_it_from_the_first_message(app, here, repo, codex, codex_trusted):
    codex.on("thread/list", {"result": {"data": [listed(repo, preview="")], "nextCursor": None}})
    assert of_codex(here)[0]["title"] == "Untitled"
    chat = new_chat(here, agent="codex", session_id=OTHER)
    here.post(f"/api/chats/{chat}/messages", json={"text": "Fix the tests"})
    assert app.state.chats.get(chat).state()["title"] == "Fix the tests"


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_a_device_locked_while_the_list_is_read_gets_none(app, remote, here, device, repo, home, codex, agent):
    write_session(home, repo)
    headers = unlock(remote, device)
    kinds = app.state.chat_kinds
    read = kinds[agent].sessions

    async def locked_meanwhile(root):
        rows = await read(root)
        app.state.terminal_lock.book.revoke_all()
        return rows

    kinds[agent] = replace(kinds[agent], sessions=locked_meanwhile)
    answer = remote.get(f"/api/chats/sessions?agent={agent}", headers=headers)
    assert (answer.status_code, answer.json()) == (403, LOCKED)


def test_a_codex_session_open_in_another_program_shows_codexs_refusal(here, codex, codex_trusted):
    codex.on("thread/resume", {"error": {"code": -32600, "message": f"thread {OTHER} already has an active writer"}})
    answer = here.post("/api/chats", json={"agent": "codex", "session_id": OTHER})
    assert (answer.status_code, answer.json()["detail"]) == (
        502, "This Codex session is open in another program. Close it there first. After it was "
             "closed in a terminal, Codex can hold it for about a minute more.")
    assert here.get("/api/chats").json() == {"chats": []}


def test_a_codex_session_that_may_be_open_is_named_as_codexs(here, repo, codex, codex_trusted):
    codex.on("turn/start", {"result": {"turn": codex_turn()}})  # it does not begin, so the chat knows no session yet
    chat = new_chat(here, agent="codex")
    here.post(f"/api/chats/{chat}/messages", json={"text": "hello"})
    codex.on("thread/list", {"result": {"data": [listed(repo, updatedAt=time.time())], "nextCursor": None}})
    unsure = here.post("/api/chats", json={"agent": "codex", "session_id": OTHER})
    assert (unsure.status_code, unsure.json()["needs"], unsure.json()["detail"]) == (409, "anyway", (
        "This Codex session seems to be open in another terminal or dashboard. Continue here anyway?"))


def test_a_codex_session_goes_to_a_terminal_and_back(app, here, repo, codex, claude, codex_trusted):
    chat = new_chat(here, agent="codex", session_id=OTHER)
    program = codex.started["pid"]
    # In a terminal another stand-in runs, until it is told to end.
    (claude.parent / "codex").unlink()
    (claude.parent / "codex").write_text('#!/bin/sh\necho "started with $*"\nread end\n')
    (claude.parent / "codex").chmod(0o755)
    moved = here.post(f"/api/chats/{chat}/terminal")
    assert moved.status_code == 200, moved.text
    with pytest.raises(ProcessLookupError):
        os.kill(program, 0)
    tab = app.state.terminals.get(moved.json()["terminal_id"])
    wait_for(lambda: f"started with resume --no-daemon {OTHER}".encode() in tab.replay())
    assert tab.label == "Codex"

    (claude.parent / "codex").unlink()
    (claude.parent / "codex").symlink_to(codex.cli)
    assert of_codex(here)[0]["open"] == {"where": "terminal", "terminal_id": tab.id}
    for more in ({}, {"anyway": True}):
        refused = here.post("/api/chats", json={"agent": "codex", "session_id": OTHER, **more}).json()
        assert (refused["needs"], refused["terminal_id"]) == ("terminal", tab.id)
    tab.write(b"\n")  # Codex ends
    wait_for(lambda: of_codex(here)[0]["open"] is None)
    new_chat(here, agent="codex", session_id=OTHER)


def test_after_clear_codexs_old_session_does_not_go_to_a_terminal(here, codex, codex_trusted):
    codex.on("thread/start", codex_thread("th-2"))
    codex.on("thread/items/list", {"result": {"data": [
        {"item": {"type": "agentMessage", "id": id, "text": id}} for id in ("r2", "r1")], "nextCursor": None}})
    chat = new_chat(here, agent="codex", session_id=OTHER)
    here.post(f"/api/chats/{chat}/messages", json={"text": "/clear"})
    wait_for(lambda: asked_of(codex, "thread/unsubscribe"))
    wait_for(lambda: here.get("/api/chats").json()["chats"][0]["status"] == "idle")
    refused = here.post(f"/api/chats/{chat}/terminal")
    assert (refused.status_code, refused.json()["detail"]) == (
        409, "There is no session to open yet. Write to Codex first.")
    assert here.get("/api/chats").json()["chats"][0]["session_id"] is None
    # What stands above can still be asked for, and the old session opened by itself.
    earlier = here.get(f"/api/chats/{chat}/earlier?before=r2").json()
    assert [item["text"] for item in earlier["items"]] == ["r1"]
    assert new_chat(here, agent="codex", session_id=OTHER) != chat


def test_an_ended_chat_without_a_session_does_not_ask_for_a_message(here, codex, codex_trusted):
    codex.on("thread/start", codex_thread("th-2"))
    chat = new_chat(here, agent="codex", session_id=OTHER)
    here.post(f"/api/chats/{chat}/messages", json={"text": "/clear"})
    wait_for(lambda: here.get("/api/chats").json()["chats"][0]["session_id"] is None)
    codex.play({"exit": 3})
    wait_for(lambda: here.get("/api/chats").json()["chats"][0]["status"] == "ended")
    refused = here.post(f"/api/chats/{chat}/terminal")
    assert (refused.status_code, refused.json()["detail"]) == (
        409, "This chat has ended and has no session to open. Start a new one.")


def test_codex_opens_a_command_with_the_token_of_its_chat(app, here, repo, codex, codex_trusted, monkeypatch):
    chat = new_chat(here, agent="codex")
    [asked] = asked_of(codex, "thread/start")
    [tool] = [value for key, value in asked["config"].items() if key.startswith("mcp_servers.")]
    given = tool["env"]
    assert given["EYEBALL_CHAT_ID"] == chat and given["EYEBALL_CHAT_URL"].endswith(f"/api/chats/{chat}")
    assert given["EYEBALL_CHAT_TOKEN"] not in json.dumps(codex.starts)
    body = {"command": "sudo true", "reason": None, "cwd": str(repo)}
    for token, status in (("wrong", 403), (given["EYEBALL_CHAT_TOKEN"], 201)):
        answer = here.post(f"/api/chats/{chat}/handoffs", headers={CHAT_TOKEN: token}, json=body)
        assert answer.status_code == status
    here.post(f"/api/chats/{chat}/messages", json={"text": "hi"})
    wait_for(lambda: app.state.chats.get(chat).state()["session_id"] == "th-1")
    close_tab(here, app, answer.json()["session_id"])
    codex.play(codex_item("started", codex_command()), codex_item("completed", codex_command("completed", code=0)))
    wait_for(lambda: asked_of(codex, "turn/steer"))
    assert answer.json()["id"] in asked_of(codex, "turn/steer")[0]["input"][0]["text"]


def test_codexs_programs_end_with_the_server(app, codex, codex_trusted):
    with open_client(app, client=("127.0.0.1", 50000)) as client:
        new_chat(client, agent="codex", session_id=OTHER)
        assert len(codex.starts) == 2
    for start in codex.starts:
        with pytest.raises(ProcessLookupError):
            os.kill(start["pid"], 0)
    with open_client(app, client=("127.0.0.1", 50000)) as client:  # an app that is started again reads again
        assert len(of_codex(client)) == 1


def test_a_session_of_one_agent_is_no_session_of_the_other(here, repo, home, agents, codex, codex_trusted, trusted):
    write_session(home, repo)
    chat = new_chat(here, agent="codex", session_id=OTHER)
    assert here.post("/api/chats", json={"agent": "claude", "session_id": OTHER}).status_code == 404
    assert here.post("/api/chats", json={"agent": "codex", "session_id": SESSION}).status_code == 404
    # Nor if both should have one of the same name.
    write_session(home, repo, OTHER)
    other = new_chat(here, session_id=OTHER)
    assert other != chat and agents.made[0].chat.kind.id == "claude"


def test_refusals_name_no_agent_where_none_is_known(remote, here, device, trusted, monkeypatch):
    chat = new_chat(here)
    elsewhere = remote.post(f"/api/chats/{chat}/handoffs", headers={**device, CHAT_TOKEN: "x"})
    assert elsewhere.json() == {"detail": "a chat's agent asks from this computer only"}
    monkeypatch.setattr(api.remoteauth, "role_of", lambda scope: "tester")
    assert here.get("/api/chats").json() == {"detail": "a chat with an agent is for the owner only"}


def test_nothing_of_codex_goes_to_a_log(here, codex, codex_trusted, caplog):
    codex.on("thread/list", {"result": {"data": [{"preview": SECRET}], "nextCursor": None}})
    codex.then("thread/list", {"error": {"code": 1, "message": SECRET}})
    with caplog.at_level(logging.DEBUG):
        assert of_codex(here) == []
        assert here.get("/api/chats/sessions?agent=codex").status_code == 502
        chat = new_chat(here, agent="codex")
        here.post(f"/api/chats/{chat}/messages", json={"text": SECRET})
        wait_for(lambda: asked_of(codex, "turn/start"))
    assert SECRET not in caplog.text
