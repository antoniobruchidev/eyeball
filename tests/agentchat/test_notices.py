"""What chats leave in the phone's inbox, and when the phone buzzes."""

import asyncio
from functools import partial
from pathlib import Path

import pytest

from eyeball import config, store
from eyeball.agentchat.chats import Chats
from eyeball.agentchat.model import ItemEvent, TurnEnd
from eyeball.agentchat.notices import Notices

from .chat_server import ask, new_chat, on_loop
from .fake_agent import FakeAgents, fake_kinds, settle

DONE = TurnEnd("s1", False)
STOPPED = TurnEnd("s1", True)
ALLOW = {"answer": "allow", "reason": None, "answers": None}


def reply(id="r1", text="Hello", done=True):
    return ItemEvent({"id": id, "t": "reply", "text": text, "done": done})


def question(id="q1", **changes):
    return {"id": id, "kind": "permission", "tool": "Bash", "title": "Claude wants to run rm -rf build",
            "input": {"command": "rm -rf build"}, "why": "it deletes build", "always": None, "mode_after": None,
            "state": "open", "answer": None, **changes}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "eyeball.db"
    store.init_db(path)
    return path


def rows(db, kind=None):
    conn = store.connect(db)
    try:
        return [store.get_inbox_item(conn, item["id"]) for item in reversed(store.list_inbox(conn))
                if kind in (None, item["kind"])]
    finally:
        conn.close()


def with_chat(db, test, buzz=None, connect=None):
    """Runs `test(chat, agent, chats, buzzes)` with one open chat whose notices go to `db`."""
    async def run():
        agents, buzzes = FakeAgents(), []
        chats = Chats(fake_kinds(agents))
        chats.notices = Notices(connect or partial(store.connect, db), buzz or buzzes.append)
        chat = await chats.open("claude", Path("/"), None, "", [], False)
        try:
            await asyncio.wait_for(test(chat, agents.made[0], chats, buzzes), 5)
        finally:
            for agent in agents.made:
                agent.open_gates()
            await chats.close_all()
    asyncio.run(run())


async def asking(agent, asked):
    call = asyncio.create_task(agent.ask(asked))
    await settle()
    return call


async def turn(chat, agent, *events, end=DONE):
    await chat.send("go")
    await settle()
    await agent.tell(*events, end)


def test_a_turn_that_ends_leaves_its_last_reply_and_buzzes_once(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply("r1", "First"), reply("r2", "The **last** one"), reply("r3", "half", done=False))
        [row] = rows(db)
        assert (row["kind"], row["session_id"], row["markdown"]) == ("reply", chat.id, "The **last** one")
        assert [part["text"] for part in row["segments"]] == ["The last one"]
        assert buzzes == ["reply"]

    with_chat(db, test)


def test_no_reply_notice_when_stopped_or_when_a_message_goes_next_or_without_a_reply(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply(), end=STOPPED)
        await chat.send("go")
        await settle()
        await chat.send("and then this")
        await agent.tell(reply("r2", "Not the end"), DONE)
        assert chat.state()["status"] == "working"
        await agent.tell(DONE)  # the second turn has no reply of its own
        assert chat.state()["status"] == "idle"
        assert rows(db) == [] and buzzes == []

    with_chat(db, test)


def test_a_blank_reply_does_not_hide_the_real_one_of_the_turn(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply("r1", "The answer"), reply("r2", ""), reply("r3", " \n "))
        assert [row["markdown"] for row in rows(db)] == ["The answer"]

    with_chat(db, test)


def test_a_turn_with_only_a_blank_reply_leaves_no_notice(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply("r1", "  \n"))
        assert rows(db) == [] and buzzes == []

    with_chat(db, test)


@pytest.mark.parametrize("stopped_before", [False, True])
def test_a_turn_that_ends_before_its_message_is_handed_over(db, stopped_before):
    """A message that waits goes next, so there is no notice; one that Stop holds back does not."""
    async def test(chat, agent, chats, buzzes):
        agent.gates["send"] = asyncio.Event()
        await chat.send("go")
        await chat.send("and then this")
        if stopped_before:
            stopping = asyncio.create_task(chat.stop())
            await settle()
        await agent.tell(reply(), DONE)
        assert [row["markdown"] for row in rows(db)] == (["Hello"] if stopped_before else [])
        agent.open_gates()
        if stopped_before:
            await stopping

    with_chat(db, test)


@pytest.mark.parametrize("changes, message", [
    ({}, "Claude wants to use Bash"),
    ({"tool": "mcp__a\nb__" + "x" * 80}, "Claude wants to use " + ("mcp__a b__" + "x" * 80)[:60]),
    ({"kind": "choice", "tool": "AskUserQuestion", "input": {"questions": []}}, "Claude asks you something"),
    ({"kind": "plan", "tool": "ExitPlanMode", "input": {"plan": "rm -rf build"}}, "Claude has a plan for you"),
])
def test_a_question_leaves_a_notice_without_its_command(db, changes, message):
    async def test(chat, agent, chats, buzzes):
        call = await asking(agent, question(**changes))
        [row] = rows(db)
        assert (row["kind"], row["session_id"], row["message"]) == ("permission", chat.id, message)
        assert "rm -rf" not in str(row)
        assert chats.notices.item_of("q1") == row["id"] and chats.notices.kept() == {row["id"]}
        assert buzzes == ["permission"]
        call.cancel()

    with_chat(db, test)


def test_the_notice_names_the_agent(db):
    notices = Notices(partial(store.connect, db), lambda kind: None)
    notices.asked("c_1", "Codex", question(kind="choice"))
    assert [row["message"] for row in rows(db)] == ["Codex asks you something"]


def test_two_open_questions_have_two_notices_and_an_answer_takes_only_its_own(db):
    async def test(chat, agent, chats, buzzes):
        calls = [await asking(agent, question("q1")), await asking(agent, question("q2", tool="Edit"))]
        assert [row["message"] for row in rows(db)] == ["Claude wants to use Bash", "Claude wants to use Edit"]
        chat.answer("q1", ALLOW)
        assert [row["id"] for row in rows(db)] == [chats.notices.item_of("q2")]
        assert chats.notices.item_of("q1") is None and buzzes == ["permission", "permission"]
        calls[1].cancel()

    with_chat(db, test)


@pytest.mark.parametrize("how", ["taken back", "stop", "the program ends", "closed"])
def test_a_notice_goes_when_the_question_is_taken_back_stopped_or_the_chat_ends(db, how):
    async def test(chat, agent, chats, buzzes):
        await chat.send("go")
        await settle()
        call = await asking(agent, question())
        assert len(rows(db)) == 1
        if how == "taken back":
            call.cancel()
            await settle()
        elif how == "stop":
            await chat.stop()
        elif how == "the program ends":
            await agent.die("It crashed.")
        else:
            await chats.close(chat.id)
        assert rows(db) == [] and chats.notices.kept() == set()

    with_chat(db, test)


def test_the_owners_next_message_and_closing_put_the_replies_away_and_eyeballs_message_does_not(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply("r1", "One"))
        await chat.send("a command has ended", sender="eyeball")
        assert [row["markdown"] for row in rows(db)] == ["One"]
        await settle()
        await agent.tell(reply("r2", "Two"), DONE)
        assert [row["markdown"] for row in rows(db)] == ["One", "Two"]
        await chat.send("thanks")
        assert rows(db) == []
        await settle()
        await agent.tell(reply("r3", "Three"), DONE)
        await chats.close(chat.id)
        assert rows(db) == []

    with_chat(db, test)


def test_a_chat_that_eyeball_ends_keeps_its_replies(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply())
        await chats.close(chat.id, "Nobody used this chat for 8 hours.")
        assert [row["markdown"] for row in rows(db)] == ["Hello"]

    with_chat(db, test)


def test_the_end_of_the_server_keeps_the_replies(db):
    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply())
        await chats.close_all()
        assert [row["markdown"] for row in rows(db)] == ["Hello"]

    with_chat(db, test)


@pytest.mark.parametrize("fails", ["inbox", "buzz"])
def test_an_inbox_that_fails_or_a_buzz_that_fails_never_stops_the_chat(db, fails, caplog):
    def broken(*args):
        raise RuntimeError("the words of the chat")

    async def test(chat, agent, chats, buzzes):
        await turn(chat, agent, reply())
        call = await asking(agent, question())
        chat.answer("q1", ALLOW)
        assert await call == ALLOW
        await agent.tell(DONE)
        await chat.send("again")
        await settle()
        assert agent.sent == ["go", "again"] and chat.state()["status"] == "working"
        await chats.close(chat.id)
        assert chats.list() == []
        assert "the words of the chat" not in caplog.text

    with_chat(db, test, buzz=broken if fails == "buzz" else None, connect=broken if fails == "inbox" else None)


def test_reaping_terminals_leaves_the_notices_of_chats(app, here, agents, trusted):
    new_chat(here)
    ask(here, agents.made[0])
    assert here.get("/api/terminal/sessions").status_code == 200
    assert [item["message"] for item in here.get("/api/inbox").json()["items"]] == ["Claude wants to use Bash"]


@pytest.mark.parametrize("on", [True, False])
def test_buzz_off_keeps_the_notice_and_does_not_buzz(app, here, repo, agents, trusted, on):
    buzzes = []
    app.state.pusher.notify = buzzes.append
    config.save(repo / ".eyeball", {"buzz": on})
    chat = new_chat(here)
    here.post(f"/api/chats/{chat}/messages", json={"text": "go"})
    on_loop(here, agents.made[0].tell, reply(), DONE)
    assert [item["kind"] for item in here.get("/api/inbox").json()["items"]] == ["reply"]
    assert buzzes == (["reply"] if on else [])
