"""Chats against a scripted agent: queue, questions, viewers, limits."""

import asyncio
import json
import logging
import subprocess
from pathlib import Path

import pytest
from claude_agent_sdk import SessionMessage

from eyeball.agentchat.attachments import Attachment, taken_apart
from eyeball.agentchat.chats import IDLE_SECONDS, KEEP_ITEMS, NOT_SAVED, WAITING_SECONDS, Chats
from eyeball.agentchat.claude_items import CLEARED, SUMMED_UP, history
from eyeball.agentchat.model import Compacted, FolderUnsure, ItemEvent, ModeEvent, PieceEvent, PlanModeEvent, SessionEvent, TaskEvent, TurnEnd, TurnStart
from eyeball.agentchat.settings import UNREADABLE, SessionSettings
from eyeball.errors import Conflict, EyeballError, NotFound, ValidationError

from .fake_agent import MODES, FakeAgents, fake_kinds, settle

ALLOW = {"answer": "allow", "reason": None, "answers": None}
DENY = {"answer": "deny", "reason": None, "answers": None}
ENDED = {**DENY, "reason": "Nobody answered: the chat ended. Ask again if it is still needed."}
HALTED = {**DENY, "reason": "Nobody answered: the owner pressed Stop. Ask again if it is still needed."}
RULE = {"rules": ["Bash(npm test)"], "saved": "for this chat only"}
DONE = TurnEnd("s1", False)
STOPPED = TurnEnd("s1", True)


def question(id="q1", **changes):
    return {"id": id, "kind": "permission", "tool": "Bash", "title": "Claude wants to run a command",
            "input": {"command": "npm test"}, "why": None, "always": None, "mode_after": None, "state": "open", "answer": None, **changes}


def choice(*texts, id="q1"):
    return question(id, kind="choice", tool="AskUserQuestion",
                    input={"questions": [{"question": text, "options": []} for text in texts]})


def reply(id="r1", text="Hello", done=True):
    return ItemEvent({"id": id, "t": "reply", "text": text, "done": done})


def action(id="a1", done=True):
    return ItemEvent({"id": id, "t": "action", "tool": "Bash", "input": {}, "result": None, "failed": False,
                      "done": done})


async def start(chats, resume=None, title="", items=(), earlier=False, cwd=Path("/")):
    return await chats.open("claude", cwd, resume, title, list(items), earlier)


def with_chat(test, **opening):
    """Runs `test(chat, agent, chats)` with one open chat."""
    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        chat = await start(chats, **opening)
        try:
            await asyncio.wait_for(test(chat, agents.made[0], chats), 5)
        finally:
            for agent in agents.made:
                agent.open_gates()  # a test that failed leaves them shut
            await chats.close_all()
    asyncio.run(run())


async def asking(agent, asked):
    """The agent's waiting call for a question that is now open."""
    call = asyncio.create_task(agent.ask(asked))
    await settle()
    return call


def items(chat):
    return chat.snapshot()["items"]


def card(chat, id="q1"):
    return next(item["question"] for item in items(chat) if item["id"] == id)


def waiting(chat):
    return [message["text"] for message in chat.state()["queue"]]


def frames(viewer):
    got = []
    while not viewer.queue.empty():
        got.append(viewer.queue.get_nowait())
    return got


# Messages


def test_a_message_goes_out_at_once_and_is_shown():
    async def run(chat, agent, chats):
        assert chat.state()["status"] == "idle"
        id = await chat.send("Hi")
        await settle()
        assert agent.sent == ["Hi"]
        assert items(chat) == [{"id": id, "t": "user", "text": "Hi", "from": "owner"}]
        assert chat.state()["status"] == "working"
        await agent.tell(DONE)
        assert chat.state()["status"] == "idle"
    with_chat(run)


def test_a_message_while_working_waits_and_goes_out_after_the_turn():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        await chat.send("three")
        await settle()
        assert agent.sent == ["one"]
        assert waiting(chat) == ["two", "three"]
        await agent.tell(DONE)
        assert agent.sent == ["one", "two"]
        assert waiting(chat) == ["three"]
        await agent.tell(DONE)
        assert agent.sent == ["one", "two", "three"]
    with_chat(run)


def test_a_turn_that_is_over_before_its_message_was_handed_over_sends_the_next():
    async def run(chat, agent, chats):
        agent.gates["send"] = asyncio.Event()
        await chat.send("one")
        await chat.send("two")
        await agent.tell(DONE)
        assert agent.sent == ["one"]
        agent.gates["send"].set()
        await settle()
        assert agent.sent == ["one", "two"]
    with_chat(run)


def test_messages_from_several_browsers_at_once_go_out_one_per_turn():
    async def run(chat, agent, chats):
        await asyncio.gather(*(chat.send(str(number)) for number in range(3)))
        await settle()
        assert agent.sent == ["0"]
        assert waiting(chat) == ["1", "2"]
    with_chat(run)


def test_a_waiting_message_can_be_taken_back_but_a_sent_one_cannot():
    async def run(chat, agent, chats):
        sent = await chat.send("one")
        waits = await chat.send("two")
        assert chat.take_back(waits).text == "two"
        assert waiting(chat) == []
        with pytest.raises(Conflict, match="^That message has been sent.$"):
            chat.take_back(sent)
        with pytest.raises(NotFound):  # another browser was first
            chat.take_back(waits)
        await agent.tell(DONE)
        assert agent.sent == ["one"]
    with_chat(run)


def test_an_empty_message_is_refused():
    async def run(chat, agent, chats):
        with pytest.raises(ValidationError):
            await chat.send(" \n")
        assert chat.state()["status"] == "idle"
    with_chat(run)


def test_a_message_from_eyeball_is_shown_as_in_history():
    async def run(chat, agent, chats):
        await chat.send("[eyeball] Commands finished.", sender="eyeball")
        await settle()
        assert agent.sent == ["[eyeball] Commands finished."]
        [item] = items(chat)
        assert (item["text"], item["from"]) == ("Commands finished.", "eyeball")
    with_chat(run)


def test_a_turn_claude_begins_itself_holds_messages_too():
    async def run(chat, agent, chats):
        await agent.tell(reply("r1", "", done=False))
        assert chat.state()["status"] == "working"
        await chat.send("one")
        await settle()
        assert agent.sent == []
        await agent.tell(DONE)
        assert agent.sent == ["one"]
    with_chat(run)


def test_a_turn_claude_begins_itself_can_be_stopped_while_it_still_thinks():
    async def run(chat, agent, chats):
        viewer = chat.view()
        frames(viewer)
        await agent.tell(TurnStart(), TurnStart())
        assert chat.state()["status"] == "working"
        assert len(frames(viewer)) == 1
        await chat.send("one")
        await settle()
        assert agent.sent == []
        await chat.stop()
        assert agent.calls[-1] == ("stop",)
        await agent.tell(STOPPED)
        assert chat.state()["status"] == "idle"
    with_chat(run)


def test_a_message_that_does_not_reach_the_program_is_said_and_holds_the_rest(caplog):
    async def run(chat, agent, chats):
        agent.errors["send"] = RuntimeError("pipe with secret text")
        await chat.send("one")
        await chat.send("two")
        await settle()
        assert [item["t"] for item in items(chat)] == ["user", "note"]
        assert chat.state()["status"] == "idle"
        assert waiting(chat) == ["two"]
        del agent.errors["send"]
        await chat.send("three")
        await settle()
        assert agent.sent == ["one", "two"]
    caplog.set_level(logging.DEBUG)
    with_chat(run)
    assert "secret" not in caplog.text


# Questions


def test_a_question_holds_the_queue():
    async def run(chat, agent, chats):
        await chat.send("one")
        call = await asking(agent, question())
        assert chat.state()["status"] == "asking"
        await chat.send("two")
        await agent.tell(DONE)  # the question is a helper's, which goes on
        assert chat.state()["status"] == "asking"
        assert agent.sent == ["one"]
        chat.answer("q1", ALLOW)
        await settle()
        assert await call == ALLOW
        assert agent.sent == ["one", "two"]
    with_chat(run)


def test_the_first_answer_counts():
    async def run(chat, agent, chats):
        await chat.send("one")
        call = await asking(agent, question())
        chat.answer("q1", {"answer": "deny", "reason": "Not now"})
        with pytest.raises(Conflict, match="^Already answered.$"):
            chat.answer("q1", ALLOW)
        counted = {"answer": "deny", "reason": "Not now", "answers": None}
        assert await call == counted
        assert card(chat) == question(state="answered", answer=counted)
        assert chat.state()["status"] == "working"
    with_chat(run)


def test_an_open_plan_follows_the_mode_that_its_approval_would_set():
    async def run(chat, agent, chats):
        viewers = [chat.view(), chat.view()]
        plan = question(kind="plan", tool="ExitPlanMode", input={"plan": "Do it"}, mode_after="acceptEdits")
        call = await asking(agent, plan)
        sent = [frames(viewer) for viewer in viewers]
        before = json.dumps(sent)
        await agent.tell(PlanModeEvent("q1", "default"))
        for viewer in viewers:
            assert [frame["item"]["question"] for frame in frames(viewer)] == [{**plan, "mode_after": "default"}]
        assert json.dumps(sent) == before
        chat.answer("q1", ALLOW)
        assert await call == ALLOW
        answered = card(chat)
        # One that comes late does not open the question again.
        await agent.tell(PlanModeEvent("q1", "auto"), PlanModeEvent("unknown", "auto"))
        assert card(chat) == answered == {**plan, "mode_after": "default", "state": "answered", "answer": ALLOW}
    with_chat(run)


def test_always_without_a_rule_is_refused():
    async def run(chat, agent, chats):
        call = await asking(agent, question())
        with pytest.raises(ValidationError):
            chat.answer("q1", {"answer": "always"})
        assert card(chat)["state"] == "open"
        assert not call.done()
        ruled = await asking(agent, question("q2", always=RULE))
        chat.answer("q2", {"answer": "always"})
        assert (await ruled)["answer"] == "always"
        chat.answer("q1", DENY)
        await call
    with_chat(run)


@pytest.mark.parametrize("answer", [
    None, {}, "allow", {"answer": None}, {"answer": "yes"}, {"answer": True}, {"answer": ["allow"]},
    {"answer": "allow", "reason": 1},
])
def test_an_unknown_answer_is_refused_and_the_question_stays_open(answer):
    async def run(chat, agent, chats):
        call = await asking(agent, question())
        with pytest.raises(ValidationError):
            chat.answer("q1", answer)
        await settle()
        assert card(chat) == question()
        assert not call.done()
        chat.answer("q1", DENY)
        assert await call == DENY
    with_chat(run)


@pytest.mark.parametrize("answers", [
    None, {}, [], "Tea", {"Drink?": "Tea"}, {"Drink?": "Tea", "Food?": ""}, {"Drink?": "Tea", "Food?": "  "},
    {"Drink?": "Tea", "Food?": ["Bread"]}, {"Drink?": "Tea", "Food?": None},
    {"Drink?": "Tea", "Food?": "Bread", "Music?": "Jazz"},
])
def test_choice_answers_must_name_its_questions(answers):
    async def run(chat, agent, chats):
        call = await asking(agent, choice("Drink?", "Food?"))
        with pytest.raises(ValidationError):
            chat.answer("q1", {"answer": "allow", "answers": answers})
        assert card(chat)["state"] == "open"
        assert not call.done()
        good = {"answer": "allow", "reason": None, "answers": {"Drink?": "Tea", "Food?": "Bread"}}
        chat.answer("q1", good)
        assert await call == good
    with_chat(run)


def test_a_choice_that_asks_nothing_cannot_be_allowed():
    async def run(chat, agent, chats):
        call = await asking(agent, choice())
        with pytest.raises(ValidationError):
            chat.answer("q1", {"answer": "allow", "answers": {}})
        chat.answer("q1", DENY)
        assert await call == DENY
    with_chat(run)


def test_an_unknown_question_is_not_found():
    async def run(chat, agent, chats):
        with pytest.raises(NotFound):
            chat.answer("q9", ALLOW)
    with_chat(run)


def test_two_questions_at_once_are_answered_each_on_its_own():
    async def run(chat, agent, chats):
        await chat.send("one")
        first = await asking(agent, question("q1"))
        second = await asking(agent, question("q2"))
        chat.answer("q2", ALLOW)
        assert await second == ALLOW
        assert not first.done()
        assert chat.state()["status"] == "asking"
        chat.answer("q1", DENY)
        assert await first == DENY
        assert chat.state()["status"] == "working"
    with_chat(run)


def test_a_question_the_program_takes_back_is_gone():
    async def run(chat, agent, chats):
        await chat.send("one")
        call = await asking(agent, question())
        call.cancel()
        with pytest.raises(Conflict):  # before the chat has even noticed
            chat.answer("q1", ALLOW)
        await settle()
        assert call.cancelled()
        assert card(chat) == question(state="gone")
        assert chat.state()["status"] == "working"
        with pytest.raises(Conflict):
            chat.answer("q1", ALLOW)
    with_chat(run)


# Stop


def test_stop_closes_open_questions_as_a_no_and_keeps_the_chat():
    async def run(chat, agent, chats):
        await chat.send("one")
        calls = [await asking(agent, question(id)) for id in ("q1", "q2")]
        await chat.stop()
        assert [await call for call in calls] == [HALTED, HALTED]
        assert agent.calls[-1] == ("stop",)
        await agent.tell(STOPPED)
        assert card(chat, "q1") == question("q1", state="gone")
        assert card(chat, "q2") == question("q2", state="gone")
        assert chat.state()["status"] == "idle"
        assert chats.get(chat.id) is chat
        await chat.send("two")
        await settle()
        assert agent.sent == ["one", "two"]
    with_chat(run)


def test_stop_keeps_waiting_messages_and_does_not_send_them():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        third = await chat.send("three")
        await chat.stop()
        await agent.tell(STOPPED)
        assert agent.sent == ["one"]
        assert waiting(chat) == ["two", "three"]
        chat.take_back(third)
        await settle()
        assert agent.sent == ["one"]
        await chat.send("four")
        await settle()
        assert agent.sent == ["one", "two"]
        assert waiting(chat) == ["four"]
    with_chat(run)


def test_only_the_owner_releases_what_stop_held():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        await chat.send("three")
        await chat.stop()
        await agent.tell(STOPPED)
        await chat.send("result", sender="eyeball")
        await settle()
        assert agent.sent == ["one", "result"]
        await agent.tell(DONE)
        assert agent.sent == ["one", "result"]
        assert waiting(chat) == ["two", "three"]
        assert chat.state()["status"] == "idle"
        await chat.send("four")
        for _ in range(3):
            await agent.tell(DONE)
        assert agent.sent == ["one", "result", "two", "three", "four"]
    with_chat(run)


def test_eyeball_messages_after_stop_wait_for_the_turn_and_then_pass_the_held_ones():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        await chat.send("before", sender="eyeball")  # waiting when Stop comes, so held too
        await chat.stop()
        await chat.send("first", sender="eyeball")
        await chat.send("second", sender="eyeball")
        await settle()
        assert agent.sent == ["one"]
        await agent.tell(STOPPED)
        assert agent.sent == ["one", "first"]
        await agent.tell(DONE)
        assert agent.sent == ["one", "first", "second"]
        await agent.tell(DONE)
        assert waiting(chat) == ["two", "before"]
    with_chat(run)


def test_an_eyeball_message_waits_in_order_when_nothing_is_held():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        await chat.send("result", sender="eyeball")
        await chat.send("three")
        for _ in range(3):
            await agent.tell(DONE)
        assert agent.sent == ["one", "two", "result", "three"]
    with_chat(run)


def test_stop_holds_messages_also_if_the_turn_just_ended_by_itself():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.send("two")
        await chat.stop()
        await agent.tell(DONE)
        assert agent.sent == ["one"]
    with_chat(run)


def test_stop_between_turns_leaves_the_program_alone():
    async def run(chat, agent, chats):
        await agent.tell(TaskEvent("t1", "Dev server", True))
        await chat.stop()
        call = await asking(agent, question())  # a helper's, while no turn runs
        await chat.stop()
        assert await call == HALTED
        assert ("stop",) not in agent.calls
        assert chat.state()["background"] == [{"id": "t1", "text": "Dev server"}]
    with_chat(run)


def test_a_question_that_comes_while_stopping_is_a_no():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.stop()
        assert await agent.ask(question()) == HALTED
        assert chat.state()["status"] == "working"
        await agent.tell(STOPPED)
        call = await asking(agent, question("q2"))
        assert chat.state()["status"] == "asking"
        chat.answer("q2", ALLOW)
        assert await call == ALLOW
    with_chat(run)


def test_two_stops_at_once_interrupt_once():
    async def run(chat, agent, chats):
        await chat.send("one")
        await asyncio.gather(chat.stop(), chat.stop())
        assert agent.calls.count(("stop",)) == 1
    with_chat(run)


def test_stop_waits_for_a_message_that_is_on_its_way():
    async def run(chat, agent, chats):
        agent.gates["send"] = asyncio.Event()
        await chat.send("one")
        stopping = asyncio.create_task(chat.stop())
        await settle()
        assert ("stop",) not in agent.calls
        agent.gates["send"].set()
        await stopping
        assert agent.calls[-2:] == [("send", "one"), ("stop",)]
    with_chat(run)


@pytest.mark.parametrize("held_up", ["send", "stop"])
def test_a_stop_goes_on_if_the_one_who_asked_is_gone(held_up):
    async def run(chat, agent, chats):
        gate = agent.gates[held_up] = asyncio.Event()
        await chat.send("one")
        stopping = asyncio.create_task(chat.stop())
        await settle()
        stopping.cancel()
        await settle()
        assert stopping.cancelled()
        gate.set()
        await settle()
        assert agent.calls == [("start",), ("send", "one"), ("stop",)]
        assert agent.finished[-1] == "stop"
        await chat.stop()  # the turn still runs
        assert agent.calls.count(("stop",)) == 2
    with_chat(run)


def test_a_second_stop_goes_through_if_the_turn_still_runs():
    async def run(chat, agent, chats):
        await chat.send("one")
        await chat.stop()
        await chat.stop()
        assert agent.calls.count(("stop",)) == 2
        await agent.tell(STOPPED)
        await chat.stop()
        assert agent.calls.count(("stop",)) == 2
    with_chat(run)


def test_a_stop_still_under_way_does_not_keep_the_next_turn_from_being_stopped():
    async def run(chat, agent, chats):
        gate = agent.gates["stop"] = asyncio.Event()
        await chat.send("one")
        first = asyncio.create_task(chat.stop())
        await settle()
        await agent.tell(STOPPED)
        await chat.send("two")
        second = asyncio.create_task(chat.stop())
        await settle()
        assert agent.calls.count(("stop",)) == 2
        gate.set()
        await asyncio.gather(first, second)
    with_chat(run)


def test_closing_ends_a_stop_that_hangs():
    async def run(chat, agent, chats):
        agent.gates["stop"] = asyncio.Event()
        await chat.send("one")
        stopping = asyncio.create_task(chat.stop())
        await settle()
        await chats.close(chat.id)
        await stopping
    with_chat(run)


def test_a_stop_that_fails_can_be_tried_again():
    async def run(chat, agent, chats):
        await chat.send("one")
        agent.errors["stop"] = EyeballError("no")
        with pytest.raises(EyeballError):
            await chat.stop()
        assert chat.state()["status"] == "working"
        del agent.errors["stop"]
        await chat.stop()
        assert agent.calls.count(("stop",)) == 2
    with_chat(run)


# Viewers


def test_a_new_viewer_gets_everything_and_then_only_what_is_new():
    async def run(chat, agent, chats):
        await chat.send("one")
        await agent.tell(reply("r1", "", done=False), PieceEvent("r1", "He"))
        viewer = chat.view()
        await agent.tell(PieceEvent("r1", "llo"), reply("r1", "Hello"))
        first, *news = frames(viewer)
        assert first["f"] == "snapshot"
        assert first["state"]["status"] == "working"
        assert first["items"][1:] == [reply("r1", "He", done=False).item]  # not changed by the piece after it
        assert news == [{"f": "piece", "id": "r1", "text": "llo"}, {"f": "item", "item": reply("r1", "Hello").item}]
        assert items(chat)[1:] == [reply("r1", "Hello").item]
        chat.leave(viewer)
        await agent.tell(DONE)
        assert frames(viewer) == []
    with_chat(run)


def test_frames_do_not_change_after_they_were_sent():
    async def run(chat, agent, chats):
        viewer = chat.view()
        await chat.send("one")
        call = await asking(agent, question())
        await chat.send("two")
        got = frames(viewer)
        before = json.dumps(got)
        chat.answer("q1", ALLOW)
        await call
        await agent.tell(TaskEvent("t1", "Dev server", True), ModeEvent("plan"), DONE)
        assert json.dumps(got) == before
        event = action()
        await agent.tell(event)
        event.item["input"]["command"] = "changed later"
        assert items(chat)[-1]["input"] == {}
    with_chat(run)


def test_a_slow_viewer_is_let_go_and_others_are_not():
    async def run(chat, agent, chats):
        slow, quick = chat.view(), chat.view()
        frames(quick)
        await agent.tell(reply("r1", "", done=False))
        frames(quick)
        seen = []
        for number in range(300):
            await agent.tell(PieceEvent("r1", f"{number} "))
            seen += frames(quick)
        assert [frame["text"] for frame in seen] == [f"{number} " for number in range(300)]
        assert frames(slow) == [None]
        assert frames(chat.view())[0]["items"][0]["text"] == "".join(frame["text"] for frame in seen)
    with_chat(run)


def test_a_viewer_is_told_when_the_chat_is_closed():
    async def run(chat, agent, chats):
        viewer = chat.view()
        frames(viewer)
        await chats.close(chat.id)
        *_, state, last = frames(viewer)
        assert state["state"]["status"] == "ended"
        assert last is None
    with_chat(run)


def test_a_viewer_of_a_chat_that_is_gone_is_let_go():
    async def run(chat, agent, chats):
        await chats.close(chat.id)
        snapshot, last = frames(chat.view())
        assert snapshot["state"]["status"] == "ended"
        assert last is None
    with_chat(run)


# Items


def test_an_action_claude_died_in_does_not_keep_a_resumed_chat_from_being_cut():
    action = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}
    died_in = {"id": "m1", "role": "assistant", "content": [action]}
    old = history([SessionMessage(type="assistant", uuid="u1", session_id="s0", message=died_in)])

    async def run(chat, agent, chats):
        await agent.tell(*(reply(f"r{number}") for number in range(KEEP_ITEMS + 50)))
        assert len(items(chat)) == KEEP_ITEMS
    with_chat(run, resume="s0", items=old)


def test_a_long_chat_keeps_200_items_and_says_there_are_earlier_ones():
    async def run(chat, agent, chats):
        for number in range(KEEP_ITEMS // 2):
            await chat.send(f"m{number}")
            await agent.tell(reply(f"r{number}"), DONE)
        assert len(items(chat)) == KEEP_ITEMS
        assert chat.snapshot()["earlier"] is False
        await agent.tell(action("a1"))
        kept = items(chat)
        assert chat.snapshot()["earlier"] is True
        assert (len(kept), kept[0]["id"], kept[-1]["id"]) == (KEEP_ITEMS, "r0", "a1")
        await agent.tell(action("a2"))  # now a user message would be the oldest
        kept = items(chat)
        assert (len(kept), kept[0]["id"], kept[-1]["id"]) == (KEEP_ITEMS - 1, "r1", "a2")
    with_chat(run)


def test_what_the_agents_own_file_has_not_there_is_never_the_oldest():
    """Earlier ones are asked for by the oldest, which then would not be found."""
    async def run(chat, agent, chats):
        await agent.tell(reply("r0"), ItemEvent({**reply("cut").item, "unplaced": True}),
                         *(reply(f"s{number}") for number in range(KEEP_ITEMS - 1)))
        kept = items(chat)
        assert (len(kept), kept[0]["id"], chat.snapshot()["earlier"]) == (KEEP_ITEMS - 1, "s0", True)
    with_chat(run)


def test_an_unplaced_one_that_was_the_oldest_goes_also_from_a_chat_that_is_not_too_long():
    async def run(chat, agent, chats):
        cut = ItemEvent({**action("cmd").item, "unplaced": True})
        await agent.tell(action("cmd", done=False), *(reply(f"s{number}") for number in range(KEEP_ITEMS - 1)))
        await agent.tell(cut)
        kept = items(chat)
        assert (len(kept), kept[0]["id"], chat.snapshot()["earlier"]) == (KEEP_ITEMS - 1, "s0", True)
    with_chat(run, items=[reply("r0").item], earlier=True, resume="s0")


def test_an_unplaced_one_stays_where_all_is_there():
    async def run(chat, agent, chats):
        await agent.tell(ItemEvent({**reply("cut").item, "unplaced": True}), reply("r1"))
        assert [item["id"] for item in items(chat)] == ["cut", "r1"] and not chat.snapshot()["earlier"]
    with_chat(run)


def test_an_open_question_and_an_unfinished_action_are_never_cut():
    async def run(chat, agent, chats):
        call = await asking(agent, question())
        await agent.tell(*(reply(f"r{number}") for number in range(KEEP_ITEMS)))
        assert chat.snapshot()["earlier"] is False
        await agent.tell(action("long", done=False), *(reply(f"s{number}") for number in range(KEEP_ITEMS + 50)))
        kept = [item["id"] for item in items(chat)]
        assert kept[:3] == ["q1", "long", "s0"]
        assert chat.snapshot()["earlier"] is True
        await agent.tell(action("long"))
        chat.answer("q1", ALLOW)
        await call
        await agent.tell(reply("last"))
        assert len(items(chat)) == KEEP_ITEMS
    with_chat(run)


def test_a_resumed_chat_begins_with_its_history():
    old = [{"id": "r0", "t": "reply", "text": "Old", "done": True}]

    async def run(chat, agent, chats):
        snapshot = chat.snapshot()
        assert (snapshot["items"], snapshot["earlier"]) == (old, True)
        assert (chat.session_id, chat.state()["title"]) == ("s0", "Release notes")
        await chat.send("one")
        assert chat.state()["title"] == "Release notes"
    with_chat(run, resume="s0", title="Release notes", items=old, earlier=True)


# State


def test_the_title_is_the_first_message_until_there_is_a_better_one():
    async def run(chat, agent, chats):
        assert chat.state()["title"] == ""
        await chat.send("Why does\n the copy fail? " + "x" * 100)
        await chat.send("Another")
        title = chat.state()["title"]
        assert title.startswith("Why does the copy fail? xxx")
        assert len(title) == 60
    with_chat(run)


def test_the_state_has_all_the_window_needs():
    async def run(chat, agent, chats):
        assert chat.state() == {
            "id": chat.id, "agent": "claude", "agent_name": "Claude", "modes": MODES,
            "session_id": None, "title": "", "branch": None, "status": "idle",
            "mode": "default", "model": None, "models": [{"value": "opus", "name": "Opus"}],
            "commands": [{"name": "compact", "description": ""}], "queue": [], "background": [], "handoffs": [],
            "reason": None}
        assert chats.list() == [chat.state()]
        assert chat.id.startswith("c_") and len(chat.id) == 10
        assert len(chat.token) >= 43
        assert agent.chat is chat
    with_chat(run)


def test_mode_model_and_background_work():
    async def run(chat, agent, chats):
        await chat.set_mode("plan")
        assert chat.state()["mode"] == "default"  # the program says which mode it is really in
        await agent.tell(ModeEvent("plan"))
        assert chat.state()["mode"] == "plan"
        await chat.set_model("opus")
        assert chat.state()["model"] == "opus"
        agent.errors["set_model"] = EyeballError("no")
        with pytest.raises(EyeballError):
            await chat.set_model("other")
        assert chat.state()["model"] == "opus"
        await agent.tell(TaskEvent("t1", "Dev server", True), TaskEvent("t2", "Helper", True))
        await chat.stop_task("t1")
        assert ("stop_task", "t1") in agent.calls
        await agent.tell(TaskEvent("t1", "", False))
        assert chat.state()["background"] == [{"id": "t2", "text": "Helper"}]
        with pytest.raises(NotFound):
            await chat.stop_task("t1")
    with_chat(run)


def test_the_session_is_the_one_of_the_latest_turn():
    async def run(chat, agent, chats):
        assert chats.by_session("s0", "claude") is chat
        await agent.tell(TurnEnd("s1", False))
        assert chats.by_session("s0", "claude") is None
        assert chats.by_session("s1", "claude") is chat
        assert chat.state()["session_id"] == "s1"
        await agent.tell(TurnEnd(None, False))
        assert chat.session_id == "s1"
    with_chat(run, resume="s0")


def test_a_new_chat_has_its_session_in_the_first_turn():
    async def run(chat, agent, chats):
        await chat.send("one")
        viewer = chat.view()
        viewer.queue.get_nowait()
        await agent.tell(SessionEvent("s1"))
        assert chats.by_session("s1", "claude") is chat and chat.state()["status"] == "working"
        assert viewer.queue.get_nowait() == {"f": "state", "state": chat.state()}
        assert await start(chats, resume="s1") is chat
        await agent.tell(SessionEvent("s1"))
        assert viewer.queue.empty()  # nothing new
        await agent.tell(DONE)
        await agent.tell(SessionEvent("s2"))  # after /clear
        assert (chats.by_session("s1", "claude"), chats.by_session("s2", "claude")) == (None, chat)
        assert chat.state()["status"] == "idle"  # it begins no turn, as it ended none
    with_chat(run)


def test_two_chats_never_have_one_session():
    async def run(first, agent, chats):
        second = await start(chats, resume="s1")
        await agent.tell(SessionEvent("s1"), TurnEnd("s1", False))
        assert first.session_id is None and chats.by_session("s1", "claude") is second
        await chats.close(second.id)
        await agent.tell(TurnEnd("s1", False))  # the next turn asks again
        assert chats.by_session("s1", "claude") is first
    with_chat(run)


def test_the_branch_follows_the_folder(tmp_path):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-b", "main")

    async def run(chat, agent, chats):
        assert chat.state()["branch"] == "main"
        git("symbolic-ref", "HEAD", "refs/heads/feature")
        await agent.tell(DONE)
        while chat.state()["branch"] != "feature":  # with_chat gives up after a while
            await asyncio.sleep(0.01)
    with_chat(run, cwd=tmp_path)


# Opening and closing


def test_the_eleventh_chat_is_refused():
    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        opened = await asyncio.gather(*(start(chats) for _ in range(11)), return_exceptions=True)
        [refused] = [each for each in opened if isinstance(each, Exception)]
        assert isinstance(refused, Conflict)
        assert str(refused) == "10 chats are already open. Close one before starting another."
        assert len(chats.list()) == len(agents.made) == 10
        await agents.made[0].die("gone")  # no longer running
        await start(chats)
        await chats.close(agents.made[1].chat.id)
        await start(chats)
        with pytest.raises(Conflict):
            await start(chats)
        await chats.close_all()
        assert chats.list() == []
        assert not any(agent.running for agent in agents.made)
    asyncio.run(run())


def test_two_opens_of_one_session_give_one_chat():
    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        first, second = await asyncio.gather(start(chats, "s0"), start(chats, "s0"))
        assert first is second is await start(chats, "s0")
        assert len(agents.made) == 1
        assert await start(chats) is not await start(chats)
        await chats.close_all()
    asyncio.run(run())


def gated(agent):
    agent.gates["start"] = asyncio.Event()


async def until_starting(agents):
    while not agents.made or ("start",) not in agents.made[-1].calls:
        await asyncio.sleep(0.001)


@pytest.mark.parametrize("error, text", [
    (RuntimeError("someone@example.com"), "Claude could not be started. Try again."),
    (TimeoutError(), "Claude could not be started. Try again."),
    (EyeballError("Claude did not change its mode."), "Claude did not change its mode."),
    (asyncio.CancelledError(), "Claude could not be started. Try again."),
])
def test_a_failed_start_is_told_to_all_and_leaves_nothing(error, text):
    async def run():
        agents = FakeAgents(gated)
        chats = Chats(fake_kinds(agents))
        opens = [asyncio.create_task(start(chats, "s0")) for _ in range(2)]
        await until_starting(agents)
        [agent] = agents.made
        assert chats.list()[0]["status"] == "starting"
        viewer = agent.chat.view()
        agent.errors["start"] = error
        agent.gates["start"].set()
        outcomes = await asyncio.gather(*opens, return_exceptions=True)
        assert [(type(each), str(each)) for each in outcomes] == [(EyeballError, text)] * 2
        assert chats.list() == []
        assert chats.by_session("s0", "claude") is None
        assert frames(viewer)[-1] is None
        assert asyncio.all_tasks() == {asyncio.current_task()}
    asyncio.run(run())


def test_an_agent_that_cannot_be_made_leaves_nothing():
    def fail(agent):
        raise RuntimeError("not installed")

    async def run():
        chats = Chats(fake_kinds(FakeAgents(fail)))
        with pytest.raises(EyeballError, match="could not be started. Try again."):
            await start(chats)
        assert chats.list() == []
    asyncio.run(run())


def test_a_start_nobody_waits_for_any_more_leaves_nothing():
    async def run():
        agents = FakeAgents(gated)
        chats = Chats(fake_kinds(agents))
        first, second = (asyncio.create_task(start(chats, "s0")) for _ in range(2))
        await until_starting(agents)
        first.cancel()
        await settle()
        assert first.cancelled()
        assert len(chats.list()) == 1  # the second still waits for it
        second.cancel()
        await asyncio.wait([second])
        assert second.cancelled()
        assert chats.list() == []
        assert not agents.made[0].running
        assert asyncio.all_tasks() == {asyncio.current_task()}
    asyncio.run(run())


def test_cancelling_a_second_open_leaves_a_running_chat_alone():
    async def run(chat, agent, chats):
        again = asyncio.create_task(start(chats, "s0"))
        await asyncio.sleep(0)
        again.cancel()
        await asyncio.wait([again])
        assert chats.get(chat.id) is chat
        assert chat.state()["status"] == "idle"
    with_chat(run, resume="s0")


@pytest.mark.parametrize("begun", [False, True])
def test_a_chat_closed_while_it_starts_leaves_nothing(begun):
    async def run():
        agents = FakeAgents(gated)
        chats = Chats(fake_kinds(agents))
        opening = asyncio.create_task(start(chats, "s0"))
        if begun:
            await until_starting(agents)
        else:
            await asyncio.sleep(0)
        await chats.close(chats.list()[0]["id"])
        with pytest.raises(EyeballError, match="closed while it started"):
            await opening
        assert chats.list() == []
        assert not agents.made[0].running
        assert asyncio.all_tasks() == {asyncio.current_task()}
    asyncio.run(run())


def test_a_session_is_opened_again_only_once_its_program_is_gone():
    async def run(chat, agent, chats):
        agent.gates["close"] = asyncio.Event()
        closing = [asyncio.create_task(chats.close(chat.id)) for _ in range(2)]
        await settle()
        opening = asyncio.create_task(start(chats, "s0"))
        await asyncio.sleep(0.05)
        assert not opening.done()
        assert len(chats.list()) == 1
        assert chats.by_session("s0", "claude") is None
        agent.gates["close"].set()
        new = await opening
        await asyncio.gather(*closing)
        assert agent.calls.count(("close",)) == 1
        assert new is not chat
        assert chats.by_session("s0", "claude") is new
    with_chat(run, resume="s0")


def test_closing_goes_on_if_the_one_who_asked_is_gone():
    async def run(chat, agent, chats):
        agent.gates["close"] = asyncio.Event()
        closing = asyncio.create_task(chats.close(chat.id))
        await settle()
        closing.cancel()
        await settle()
        agent.gates["close"].set()
        await settle()
        assert chats.list() == []
        assert not agent.running
    with_chat(run)


def test_a_program_that_cannot_be_ended_keeps_its_chat():
    async def run(chat, agent, chats):
        agent.errors["close"] = RuntimeError("no")
        with pytest.raises(EyeballError):
            await chats.close(chat.id)
        with pytest.raises(EyeballError):  # two programs would write to one session
            await start(chats, "s0")
        assert chats.get(chat.id) is chat
        del agent.errors["close"]
        assert await start(chats, "s0") is not chat
        assert chats.get(chat.id) is None
    with_chat(run, resume="s0")


def test_closing_all_goes_on_past_one_that_cannot_be_ended():
    async def run(chat, agent, chats):
        other = await start(chats)
        agent.errors["close"] = RuntimeError("no")
        await chats.close_all()
        assert chats.get(other.id) is None
        assert chats.get(chat.id) is chat
        del agent.errors["close"]
    with_chat(run)


def test_events_after_the_end_change_nothing():
    async def run(chat, agent, chats):
        agent.gates["close"] = asyncio.Event()
        closing = asyncio.create_task(chats.close(chat.id))
        await settle()
        viewer = chat.view()
        before = chat.snapshot()
        await agent.tell(TurnStart(), reply(), PieceEvent("r1", "x"), TaskEvent("t1", "Dev server", True),
                         ModeEvent("plan"), TurnEnd("s9", False))
        assert chat.snapshot() == before
        assert len(frames(viewer)) == 1
        assert not [task for task in asyncio.all_tasks() if "branch" in repr(task.get_coro())]
        agent.gates["close"].set()
        await closing
    with_chat(run)


def test_nothing_is_opened_once_all_are_closed():
    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        running = await start(chats, "s0")
        closing = await start(chats, "s1")
        gate = agents.made[1].gates["close"] = asyncio.Event()
        first = asyncio.create_task(chats.close(closing.id))
        await settle()
        waits = asyncio.create_task(start(chats, "s1"))  # for the old program of its session
        starts = asyncio.create_task(start(chats))
        await settle()
        ending = asyncio.create_task(chats.close_all())
        joins = asyncio.create_task(start(chats, "s0"))
        await settle()
        gate.set()
        opened = await asyncio.gather(waits, starts, joins, return_exceptions=True)
        await asyncio.gather(first, ending)
        assert [isinstance(each, EyeballError) for each in opened] == [True] * 3
        with pytest.raises(EyeballError):
            await start(chats)
        assert running.state()["status"] == "ended"
        assert chats.list() == []
        assert len(agents.made) == 3
        assert not any(agent.running for agent in agents.made)
        assert asyncio.all_tasks() == {asyncio.current_task()}
    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_chat_closed_just_as_it_came_up_is_not_handed_out():
    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        opening = asyncio.create_task(start(chats))
        while not (agents.made and agents.made[0].running):
            await asyncio.sleep(0)
        await chats.close_all()
        with pytest.raises(EyeballError):
            await opening
    asyncio.run(run())


def test_the_owners_no_and_one_that_nobody_gave_are_told_apart():
    """Claude quotes a no as the owner's, and stops asking."""
    async def run(chat, agent, chats):
        for each in (question(), choice(), question("q1", kind="plan", mode_after="default")):
            call = await asking(agent, {**each, "id": f"mine-{each['kind']}"})
            chat.answer(f"mine-{each['kind']}", {"answer": "deny"})
            assert await call == DENY
        calls = [await asking(agent, {**each, "id": f"open-{each['kind']}"})
                 for each in (question(), choice(), question("q1", kind="plan", mode_after="default"))]
        await chats.close_all()
        assert [await call for call in calls] == [ENDED] * 3
    with_chat(run)


def test_closing_answers_open_questions_with_no():
    async def run(chat, agent, chats):
        call = await asking(agent, question())
        await chats.close(chat.id)
        assert await call == ENDED
        assert card(chat)["state"] == "gone"
        assert await agent.ask(question("q2")) == ENDED
    with_chat(run)


def test_a_dead_program_leaves_the_reason_and_no_open_question():
    async def run(chat, agent, chats):
        viewer = chat.view()
        await chat.send("one")
        await chat.send("two")
        await agent.tell(TaskEvent("t1", "Dev server", True))
        call = await asking(agent, question())
        await agent.die("Claude ended by itself.")
        assert await call == ENDED
        state = chat.state()
        assert (state["status"], state["reason"], state["background"]) == ("ended", "Claude ended by itself.", [])
        assert card(chat)["state"] == "gone"
        note = items(chat)[-1]
        assert (note["t"], note["text"], note["offer"]) == ("note", "Claude ended by itself.", "resume")
        assert None not in frames(viewer)
        assert chats.get(chat.id) is chat
        assert agent.sent == ["one"]
        assert chat.take_back(state["queue"][0]["id"]).text == "two"
        with pytest.raises(Conflict):
            await chat.send("three")
        with pytest.raises(Conflict):
            await chat.set_mode("plan")
        await chat.stop()
        assert ("stop",) not in agent.calls
        assert chats.by_session("s0", "claude") is None
        assert await start(chats, "s0") is not chat
    with_chat(run, resume="s0")


# Limits


def test_idle_limits():
    async def run():
        now = 0
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents), clock=lambda: now)
        names = ("idle", "asking", "background", "working", "dead")
        chat = {name: await start(chats, title=name) for name in names}
        agent = {name: agents.made[place] for place, name in enumerate(names)}
        call = await asking(agent["asking"], question())
        await agent["background"].tell(TaskEvent("t1", "Dev server", True))
        await chat["working"].send("one")
        for each in chat.values():
            each.view()
        await agent["dead"].die("gone")

        async def left():
            await chats.reap()
            return {state["title"] for state in chats.list()}

        now = IDLE_SECONDS - 1
        assert await left() == set(names)
        now = IDLE_SECONDS
        assert await left() == {"asking", "background", "working"}  # looking on is not use
        now = WAITING_SECONDS
        assert await left() == {"working"}
        assert await call == ENDED
        await agent["working"].tell(DONE)  # idle from now on
        now += IDLE_SECONDS - 1
        assert await left() == {"working"}
        now += 1
        assert await left() == set()
    asyncio.run(run())


def test_a_browser_that_keeps_coming_back_does_not_keep_a_chat():
    async def run():
        now = 0
        chats = Chats(fake_kinds(FakeAgents()), clock=lambda: now)
        chat = await start(chats)
        viewer = chat.view()
        for now in range(3600, IDLE_SECONDS, 3600):
            chat.leave(viewer)
            viewer = chat.view()
            await chats.reap()
        assert len(chats.list()) == 1
        now = IDLE_SECONDS
        await chats.reap()
        assert chats.list() == []
    asyncio.run(run())


@pytest.mark.parametrize("change", ["set_mode", "set_model"])
def test_a_changed_setting_counts_as_use(change):
    async def run():
        now = 0
        chats = Chats(fake_kinds(FakeAgents()), clock=lambda: now)
        chat = await start(chats)
        now = IDLE_SECONDS - 1
        await getattr(chat, change)("plan")
        now = 2 * IDLE_SECONDS - 2
        await chats.reap()
        assert len(chats.list()) == 1
        now += 1
        await chats.reap()
        assert chats.list() == []
    asyncio.run(run())


@pytest.mark.parametrize("waits, seconds, reason", [
    (False, IDLE_SECONDS, "Nobody used this chat for 8 hours."),
    (True, WAITING_SECONDS, "Nobody used this chat for 3 days."),
])
def test_a_chat_that_ends_unused_says_so_to_whoever_looks_on(waits, seconds, reason):
    async def run():
        now = 0
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents), clock=lambda: now)
        chat = await start(chats)
        if waits:
            await agents.made[0].tell(TaskEvent("t1", "Dev server", True))
        viewer = chat.view()
        now = seconds
        await chats.reap()
        frames = []
        while (frame := viewer.queue.get_nowait()) is not None:
            frames.append(frame)
        assert frames[-1]["f"] == "state"
        assert (frames[-1]["state"]["status"], frames[-1]["state"]["reason"]) == ("ended", reason)
        assert [(f["item"]["text"], f["item"]["offer"]) for f in frames if f["f"] == "item"] == [(reason, "resume")]
    asyncio.run(run())


def test_the_state_says_which_messages_stop_holds():
    async def run(chat, agent, chats):
        def held():
            return {message["text"]: message["held"] for message in chat.state()["queue"]}

        await chat.send("one")
        await chat.send("two")
        assert held() == {"two": False}
        viewer = chat.view()
        await chat.stop()
        assert held() == {"two": True}
        assert frames(viewer)[-1]["state"]["queue"][0]["held"] is True
    with_chat(run)


def test_the_end_of_background_work_counts_as_use():
    async def run():
        now = 0
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents), clock=lambda: now)
        await start(chats)
        await agents.made[0].tell(TaskEvent("t1", "Dev server", True))
        now = 2 * IDLE_SECONDS
        await agents.made[0].tell(TaskEvent("t1", "", False))
        await chats.reap()
        assert len(chats.list()) == 1
        await chats.close_all()
    asyncio.run(run())


def test_reaping_looks_at_each_chat_just_before_it_ends_it():
    async def run():
        now = 0
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents), clock=lambda: now)
        first, second = await start(chats), await start(chats)
        agents.made[0].gates["close"] = asyncio.Event()
        now = IDLE_SECONDS
        reaping = asyncio.create_task(chats.reap())
        await settle()
        await second.send("one")
        agents.made[0].gates["close"].set()
        await reaping
        assert [state["id"] for state in chats.list()] == [second.id]
        await chats.close_all()
    asyncio.run(run())


def test_no_chat_text_in_the_log(caplog):
    async def run(chat, agent, chats):
        await chat.send("very secret")
        await agent.tell(reply("r1", "very secret"))
        agent.errors["close"] = RuntimeError("very secret")
        with pytest.raises(EyeballError):
            await chats.close(chat.id)
        del agent.errors["close"]
    caplog.set_level(logging.DEBUG)
    with_chat(run)
    assert "RuntimeError" in caplog.text
    assert "secret" not in caplog.text


# What a session is resumed with

class Remembered(dict):
    saves = True

    def get(self, session_id):
        return super().get(session_id, (None, None))

    def put(self, session_id, mode, model):
        self[session_id] = (mode, model)
        return self.saves

    def touch(self, session_id):
        pass


def test_a_session_is_resumed_with_the_mode_and_model_its_chat_had():
    async def run():
        agents, remembered = FakeAgents(), Remembered()
        chats = Chats(fake_kinds(agents), settings=remembered)
        chat = await start(chats)
        first = agents.made[0]
        assert first.wanted == (None, None) and remembered == {}  # it has no session yet
        await first.tell(SessionEvent("s1"))
        assert remembered == {"s1": ("default", None)}
        await first.tell(ModeEvent("plan"))
        await chat.set_model("opus")
        await first.tell(SessionEvent("s2"))  # after /clear
        await first.tell(ModeEvent("acceptEdits"))
        assert remembered == {"s1": ("plan", "opus"), "s2": ("acceptEdits", "opus")}
        await chats.close(chat.id)

        again = await start(chats, resume="s2")
        assert agents.made[1].wanted == ("acceptEdits", "opus")
        assert (again.state()["mode"], again.state()["model"]) == ("acceptEdits", "opus")
        await start(chats, resume="s9")
        assert agents.made[2].wanted == (None, None)
        await chats.close_all()
    asyncio.run(run())


def test_what_could_not_be_set_again_is_not_forgotten():
    """The next resume tries once more."""
    async def run():
        def fall_back(agent):
            agent.start_notes.append("The mode is another.")
            agent.starts_in = ("default", None)
        remembered = Remembered(s1=("auto", "opus"))
        agents = FakeAgents(fall_back)
        chats = Chats(fake_kinds(agents), settings=remembered)
        chat = await start(chats, resume="s1")
        agent = agents.made[0]
        await agent.tell(ModeEvent("default", fallback=True))
        assert chat.state()["mode"] == "default" and remembered == {"s1": ("auto", "opus")}
        await agent.tell(SessionEvent("s1"), SessionEvent("s2"))  # after /clear
        assert remembered["s2"] == ("auto", "opus")

        await chat.set_model("haiku")
        assert remembered["s2"] == ("auto", "haiku")
        await chat.set_mode("default")  # now the owner says it: no event comes, since it is in effect already
        assert remembered["s2"] == ("default", "haiku")
        await chats.close_all()
    asyncio.run(run())


def test_the_mode_that_a_pick_led_to_is_kept_and_a_failed_pick_is_not():
    async def test(chat, agent, chats):
        remembered = chat._settings = Remembered()
        await agent.tell(SessionEvent("s1"))
        agent.sets_mode = "plan"
        await chat.set_mode("auto")
        assert remembered["s1"] == ("plan", None)
        agent.errors["set_mode"] = EyeballError("no")
        with pytest.raises(EyeballError):
            await chat.set_mode("auto")
        assert remembered["s1"] == ("plan", None)
    with_chat(test)


def test_a_choice_that_could_not_be_saved_is_told_once():
    async def test(chat, agent, chats):
        remembered = chat._settings = Remembered()
        await agent.tell(SessionEvent("s1"))
        remembered.saves = False
        await chat.set_mode("plan")
        await chat.set_model("opus")
        assert note_texts(chat) == [NOT_SAVED]
        remembered.saves = True
        await chat.set_mode("auto")
        remembered.saves = False
        await chat.set_mode("plan")
        assert note_texts(chat) == [NOT_SAVED, NOT_SAVED]
    with_chat(test)


def test_what_could_not_be_set_again_is_said_in_the_chat():
    async def run():
        agents = FakeAgents(lambda agent: agent.start_notes.append("The mode is another."))
        chats = Chats(fake_kinds(agents))
        chat = await start(chats, resume="s1")
        assert [(item["t"], item["text"]) for item in items(chat)] == [("note", "The mode is another.")]
        await chats.close_all()
    asyncio.run(run())


# What Claude no longer knows

def note_texts(chat):
    return [item["text"] for item in items(chat) if item["t"] == "note"]


def test_after_clear_the_chat_says_what_claude_no_longer_knows():
    async def test(chat, agent, chats):
        await chat.send("hi")
        await agent.tell(SessionEvent("s1"), reply(), DONE)
        assert note_texts(chat) == []
        await chat.send("/clear")
        await agent.tell(SessionEvent("s2"), TurnEnd("s2", False))
        assert note_texts(chat) == [CLEARED] and items(chat)[-1]["t"] == "note"
        assert chat.sessions() == ["s2", "s1"]
    with_chat(test)


def test_after_clear_the_owners_next_message_is_the_title():
    async def test(chat, agent, chats):
        for text, title in (("hi", "hi"), ("/clear", "hi"), ("/new", "hi")):
            await chat.send(text)
            await agent.tell(DONE)
            assert chat.state()["title"] == title
        await chat.send("a result", sender="eyeball")
        await agent.tell(DONE)
        assert chat.state()["title"] == "hi"
        for text in ("Something else", "more"):
            await chat.send(text)
            await agent.tell(DONE)
            assert chat.state()["title"] == "Something else"
    with_chat(test)


def test_clear_as_the_first_message_of_a_resumed_chat_is_told_too():
    async def test(chat, agent, chats):
        await chat.send("/clear")
        await agent.tell(SessionEvent("s2"))
        assert note_texts(chat) == [CLEARED]
    with_chat(test, resume="s1", items=[reply().item])


def test_a_resumed_session_that_only_got_another_id_is_not_said_to_be_forgotten():
    async def test(chat, agent, chats):
        await chat.send("hi")
        await agent.tell(SessionEvent("s2"))
        assert note_texts(chat) == [] and chat.sessions() == ["s2"]
    with_chat(test, resume="s1", items=[reply().item])


def test_compacting_is_said_in_the_chat():
    async def test(chat, agent, chats):
        assert not chat.compacted
        await agent.tell(Compacted())
        assert note_texts(chat) == [SUMMED_UP] and chat.compacted
        assert chat.state()["status"] == "idle"
    with_chat(test)


# When something in Eyeball itself goes wrong

SECRET = "the owner's own words"


@pytest.mark.parametrize("close_fails", [False, True])
def test_an_event_that_cannot_be_taken_ends_the_chat_and_its_program(monkeypatch, caplog, close_fails):
    async def run(chat, agent, chats):
        await chat.send("Hi")
        await asking(agent, question())
        if close_fails:
            agent.errors["close"] = RuntimeError(SECRET)
        await agent.tell(ItemEvent({"text": SECRET}))  # no id
        state = chat.state()
        assert (state["status"], state["reason"]) == ("ended", "Something went wrong in this chat.")
        assert items(chat)[-1]["offer"] == "resume" and card(chat)["state"] == "gone"
        assert ("close",) in agent.calls and agent.running == close_fails
        # A program that may still run holds its place, and closing the chat tries again.
        assert (chats._holder("s1", "claude") is None) != close_fails
        agent.errors.clear()
        await chats.close(chat.id)
        assert chats.list() == [] and not agent.running
        assert "KeyError" in caplog.text and SECRET not in caplog.text
    with_chat(run, resume="s1")


# A mode that nobody knows any more


def test_the_marker_for_an_unreadable_mode_is_never_kept_as_a_mode(tmp_path):
    path = tmp_path / "chat_settings.json"
    path.write_text("{")

    async def run():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents), settings=SessionSettings(path))
        chat = await start(chats, resume="s1")
        agent = agents.made[0]
        assert agent.wanted == (UNREADABLE, None)
        await chat.set_model("opus")
        await agent.tell(TurnStart(), SessionEvent("s2"), TurnEnd("s2", False))
        assert not path.exists() or UNREADABLE not in path.read_text()
        await chat.set_mode("acceptEdits")  # now it is known
        assert SessionSettings(path).get("s2") == ("acceptEdits", "opus")
        await chats.close_all()
    asyncio.run(run())


# Files


KEY = b"k" * 32


def attached(chat, *names):
    """Files that have arrived for the chat."""
    files = [Attachment(name[0] * 32, name, 3, f"/repo/.eyeball/attachments/{name[0] * 32}/{name}") for name in names]
    for file in files:
        chat.add_file(file)
    return files


def shown(*files):
    return [file.shown() for file in files]


def with_files(test):
    """As `with_chat`, with a key that the test knows."""
    async def run(chat, agent, chats):
        chat._files_key = KEY
        await test(chat, agent)
    with_chat(run)


def test_files_go_with_a_message_and_are_shown_by_name():
    async def run(chat, agent):
        files = attached(chat, "a.png", "b.txt")
        id = await chat.send("Look", files=[file.id for file in files])
        await settle()
        assert taken_apart(agent.sent[0], KEY) == ("Look", ["a.png", "b.txt"]) and files[0].path in agent.sent[0]
        assert items(chat) == [{"id": id, "t": "user", "text": "Look", "from": "owner",
                                "files": [{"name": "a.png"}, {"name": "b.txt"}]}]
        assert "/repo" not in json.dumps(chat.snapshot())
    with_files(run)


def test_files_go_without_text_and_name_the_chat():
    async def run(chat, agent):
        await chat.send(" ", files=[attached(chat, "a.png")[0].id])
        await settle()
        assert agent.sent[0].startswith("<eyeball-attachments ")
        assert chat.state()["title"] == "a.png"
        with pytest.raises(ValidationError):
            await chat.send(" ")
    with_files(run)


def test_a_waiting_message_names_its_files_and_gives_them_back():
    async def run(chat, agent):
        await chat.send("one")
        file, = attached(chat, "a.png")
        waits = await chat.send("two", files=[file.id])
        assert chat.state()["queue"] == [{"id": waits, "text": "two", "held": False, "files": shown(file)}]
        with pytest.raises(Conflict, match="already"):
            await chat.send("again", files=[file.id])
        with pytest.raises(Conflict):
            chat.forget_file(file.id)
        message = chat.take_back(waits)
        assert (message.text, message.files) == ("two", (file,))
        await chat.send("three", files=[file.id])
        await agent.tell(DONE)
        assert taken_apart(agent.sent[1], KEY) == ("three", ["a.png"])
    with_files(run)


def test_only_files_of_this_chat_go_and_each_once():
    async def run(chat, agent):
        one, two = attached(chat, "a.png", "b.png")
        with pytest.raises(NotFound):
            await chat.send("x", files=["f" * 32])
        with pytest.raises(ValidationError):
            await chat.send("x", files=[one.id, one.id])
        assert chat.forget_file(two.id) == two
        for call in (lambda: chat.forget_file(two.id), lambda: chat.forget_file("f" * 32)):
            with pytest.raises(NotFound):
                call()
        assert agent.sent == [] and chat.state()["queue"] == []
        await chat.send("x", files=[one.id])
        await agent.tell(DONE)
        with pytest.raises(Conflict):
            chat.forget_file(one.id)
        with pytest.raises(Conflict):
            await chat.send("x", files=[one.id])
    with_files(run)


def test_a_message_has_at_most_ten_files():
    async def run(chat, agent):
        files = attached(chat, *(f"{digit}.png" for digit in "0123456789a"))
        with pytest.raises(ValidationError, match="10 files"):
            await chat.send("x", files=[file.id for file in files])
        await chat.send("x", files=[file.id for file in files[:10]])
    with_files(run)


@pytest.mark.parametrize("text", ["/clear", " /compact and keep this", "/my-skill:do\nit"])
def test_a_command_takes_no_files(text):
    async def run(chat, agent):
        file, = attached(chat, "a.png")
        with pytest.raises(ValidationError, match="command"):
            await chat.send(text, files=[file.id])
        await chat.send("/tmp/x is a path", files=[file.id])
    with_files(run)


def test_a_chat_that_is_over_takes_no_file():
    async def run(chat, agent):
        await agent.die("Claude ended by itself.")
        with pytest.raises(Conflict):
            attached(chat, "a.png")
    with_files(run)


def test_the_agent_gets_the_paths_of_the_pictures():
    async def run(chat, agent):
        files = attached(chat, "a.png", "b.JPG", "c.jpeg", "d.gif", "e.webp", "f.svg", "g.txt", "png")
        await chat.send("Look", files=[file.id for file in files])
        await agent.tell(DONE)
        await chat.send("Hi")
        await settle()
        assert agent.pictures == [[file.path for file in files[:5]], []]
    with_files(run)


def test_a_message_with_files_that_does_not_reach_the_program_can_be_sent_again():
    async def run(chat, agent):
        file, = attached(chat, "a.png")
        agent.errors["send"] = RuntimeError("no pipe")
        sent = await chat.send("Look", files=[file.id])
        await chat.send("two")
        await settle()
        [back, two] = chat.state()["queue"]
        assert back == {"id": back["id"], "text": "Look", "held": True, "files": shown(file)} and back["id"] != sent
        assert two["held"] and "below" in items(chat)[-1]["text"]
        assert chat.take_back(back["id"]).files == (file,)
        del agent.errors["send"]
        await chat.send("Look again", files=[file.id])
        await agent.tell(DONE)
        assert [taken_apart(text, KEY) for text in agent.sent[1:]] == [("two", []), ("Look again", ["a.png"])]
    with_files(run)


def test_files_that_did_not_reach_a_program_that_died_are_not_shown_as_sent():
    async def run(chat, agent):
        file, = attached(chat, "a.png")
        gate = agent.gates["send"] = asyncio.Event()
        agent.errors["send"] = RuntimeError("no pipe")
        await chat.send("Look", files=[file.id])
        await settle()
        viewer = chat.view()
        gate.set()
        await agent.die("Claude ended by itself.")
        [back] = chat.state()["queue"]
        assert (back["text"], back["files"]) == ("Look", shown(file))
        while not viewer.queue.empty():
            frame = viewer.queue.get_nowait()
        assert frame["state"]["queue"] == [back]
    with_files(run)


@pytest.mark.parametrize("named", [True, False])
def test_a_message_that_was_never_handed_over_is_kept_when_the_chat_ends(named):
    async def run(chat, agent):
        files = attached(chat, "a.png") if named else []
        await chat.send("Look", files=[file.id for file in files])
        chat._end("Claude ended by itself.")  # before anything else gets its turn
        await settle()
        assert agent.sent == []
        assert [(each["text"], each["files"]) for each in chat.state()["queue"]] == [("Look", shown(*files))]
        notes = [item["text"] for item in items(chat) if item["t"] == "note"]
        assert notes[0].startswith("This message could not be sent.") and notes[1:] == ["Claude ended by itself."]
    with_files(run)


def test_a_message_of_eyeballs_that_was_never_handed_over_does_not_become_the_owners():
    async def run(chat, agent):
        await chat.send("[eyeball] Command 1 finished.", sender="eyeball")
        chat._end("Claude ended by itself.")
        await settle()
        assert agent.sent == [] and chat.state()["queue"] == []
    with_files(run)


def test_a_folder_that_is_not_certain_any_more_leaves_the_open_card():
    async def run(chat, agent, chats):
        call = await asking(agent, question(folder="/repo/sub"))
        assert card(chat)["folder"] == "/repo/sub"
        await agent.tell(FolderUnsure("q1"), FolderUnsure("q2"))
        assert "folder" not in card(chat) and card(chat)["state"] == "open"
        chat.answer("q1", ALLOW)
        assert (await call)["answer"] == "allow"
    with_chat(run)


def test_where_it_is_not_known_whether_the_files_arrived_the_chat_says_so():
    async def run(chat, agent):
        agent.gates["send"] = asyncio.Event()
        await chat.send("Look", files=[attached(chat, "a.png")[0].id])
        await settle()
        await agent.die("Claude ended by itself.")
        assert chat.state()["queue"] == []
        assert any("not known whether" in item.get("text", "") for item in items(chat))
    with_files(run)


def test_files_stay_with_the_chat_after_clear():
    async def run(chat, agent):
        file, = attached(chat, "a.png")
        await agent.tell(SessionEvent("s1"))
        await chat.send("/clear")
        await agent.tell(SessionEvent("s2"), TurnEnd("s2", False))
        await chat.send("x", files=[file.id])
        await settle()
        assert taken_apart(agent.sent[1], KEY)[1] == ["a.png"]
    with_files(run)


def test_a_text_that_looks_like_a_block_reaches_claude_as_text():
    async def run(chat, agent):
        await chat.send("<eyeball-attachments>")
        await settle()
        assert agent.sent == ["&lt;eyeball-attachments>"] and items(chat)[0]["text"] == "<eyeball-attachments>"
    with_files(run)
