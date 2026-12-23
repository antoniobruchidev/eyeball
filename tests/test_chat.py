"""The chat of one terminal: what Claude's hooks report, in whatever order it
arrives, as one list of messages. And `eyeball chat`, which reports it."""
import io
import json
import os
import random
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from eyeball import chat, chat_hook, cli, replies
from test_cli_reply import _Recorder, server  # noqa: F401  (fixture)

GROUP = os.getpgid(0)  # stands in for "the program in front in the terminal"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def talk(clock):
    return chat.Chat(clock)


def texts(talk, after=0):
    return [(m["who"], m["markdown"]) for m in talk.messages(after)]


def event(name, at, session="s1", **fields):
    return {"hook_event_name": name, "session_id": session, "at": at, "pid": os.getpid(), **fields}


def without_pid(one):
    """As Claude Code before 2.1.214 reports it."""
    return {key: value for key, value in one.items() if key != "pid"}


def send(talk, *events, foreground=GROUP):
    for one in events:
        talk.event(one, foreground)


def start(at=1.0, session="s1", source="startup", **fields):
    return event("SessionStart", at, session, source=source, **fields)


def prompt(text, at, session="s1", **fields):
    return event("UserPromptSubmit", at, session, prompt=text, **fields)


def part(message_id, index, delta, at, final=False, session="s1", **fields):
    return event("MessageDisplay", at, session, message_id=message_id, index=index,
                 delta=delta, final=final, **fields)


def stop(text, at, session="s1", **fields):
    return event("Stop", at, session, last_assistant_message=text, **fields)


# -- one message out of its parts ----------------------------------------------

def test_parts_out_of_order_and_twice_give_one_message(talk):
    talk.add_delta("m", 1, "two\n", False)
    talk.add_delta("m", 0, "one\n", False)
    talk.add_delta("m", 1, "two\n", False)
    talk.add_delta("m", 2, "three", True)
    talk.add_delta("m", 2, "three", True)
    [message] = talk.messages(0)
    assert message["markdown"] == "one\ntwo\nthree"
    assert message["who"] == "claude" and message["final"] is True
    assert set(message) == {"seq", "id", "who", "markdown", "segments", "final", "at"}


def test_segments_are_those_of_a_reply_and_only_of_a_final_message(talk):
    text = "Done.\n\n```\nls\n```\n"
    talk.add_delta("m", 0, text, False)
    assert talk.messages(0)[0]["segments"] == [] and talk.messages(0)[0]["final"] is False
    talk.add_delta("m", 1, "", True)
    assert talk.messages(0)[0]["segments"] == replies.segments(text)


def test_a_gap_is_shown_until_the_part_comes(talk):
    talk.add_delta("m", 0, "one\n", False)
    talk.add_delta("m", 2, "three", True)
    assert talk.messages(0)[0]["markdown"] == "one\n[...]\nthree"
    assert talk.messages(0)[0]["final"] is False
    talk.add_delta("m", 1, "two\n", False)
    assert talk.messages(0)[0]["markdown"] == "one\ntwo\nthree"
    assert talk.messages(0)[0]["final"] is True


def test_a_changed_message_gets_a_new_seq(talk):
    talk.add_owner("hello")
    talk.add_delta("m", 0, "one\n", False)
    seen = max(m["seq"] for m in talk.messages(0))
    assert talk.messages(seen) == []
    before = talk.messages(0)[1]["id"]
    talk.add_delta("m", 1, "two", True)
    [changed] = talk.messages(seen)
    assert changed["id"] == before and changed["markdown"] == "one\ntwo"
    assert changed["seq"] > seen


# -- Stop ----------------------------------------------------------------------

def test_stop_completes_a_message_whose_parts_were_lost(talk):
    talk.add_delta("m", 0, "one\n", False)
    talk.finish("one\ntwo\nthree")
    [message] = talk.messages(0)
    assert message["markdown"] == "one\ntwo\nthree" and message["final"] is True


def test_stop_doubles_nothing(talk):
    talk.add_delta("m", 0, "one\n", False)
    talk.add_delta("m", 1, "", True)
    talk.finish("one")  # without the last line break
    talk.finish("one")  # a second Stop of the same turn
    assert texts(talk) == [("claude", "one\n")]


def test_stop_alone_makes_the_message_and_late_parts_join_it(talk):
    talk.finish("one\ntwo")
    [first] = talk.messages(0)
    talk.add_delta("m", 1, "two", True)
    talk.add_delta("m", 0, "one\n", False)
    [message] = talk.messages(0)
    assert message["markdown"] == "one\ntwo" and message["id"] == first["id"]


def test_a_late_part_of_an_earlier_message_does_not_join_the_last_one(clock, talk):
    send(talk, start(), prompt("go", 2), stop("All good.", 9),
         part("a", 0, "Let me look.\n", 4), part("a", 1, "", 4.1, final=True),
         part("b", 0, "All good.", 8, final=True))
    assert texts(talk) == [("owner", "go"), ("claude", "Let me look.\n"), ("claude", "All good.")]


def test_parts_that_turn_out_to_be_of_another_message_lose_nothing(talk):
    send(talk, start(), prompt("go", 2), stop("Done.\nAll of it.", 9),
         part("a", 0, "Done.\n", 4), part("a", 1, "Now the tests.", 5, final=True))
    assert texts(talk) == [("owner", "go"), ("claude", "Done.\nNow the tests."),
                           ("claude", "Done.\nAll of it.")]


def test_the_same_words_in_two_turns_are_two_messages(talk):
    send(talk, start(), prompt("a", 2), stop("Done.", 3), prompt("b", 4), stop("Done.", 5),
         part("m2", 0, "Done.", 4.9, final=True), part("m1", 0, "Done.", 2.9, final=True))
    assert texts(talk) == [("owner", "a"), ("claude", "Done."), ("owner", "b"), ("claude", "Done.")]


def test_an_empty_stop_ends_the_turn_and_adds_nothing(talk):
    talk.add_owner("go")
    talk.finish("")
    assert texts(talk) == [("owner", "go")] and talk.state == "idle"


TURNS = [
    start(1), prompt("first", 2, prompt_id="p1"),
    part("a", 0, "Looking.\n", 3, prompt_id="p1"), part("a", 1, "", 3.1, final=True, prompt_id="p1"),
    part("b", 0, "It is\n", 4, prompt_id="p1"), part("b", 1, "done", 4.1, final=True, prompt_id="p1"),
    stop("It is\ndone", 4.2, prompt_id="p1"),
    prompt("second", 5, prompt_id="p2"),
    part("c", 0, "It is\n", 6, prompt_id="p2"), part("c", 1, "done", 6.1, final=True, prompt_id="p2"),
    stop("It is\ndone", 6.2, prompt_id="p2"),
]
EXPECTED = [("owner", "first"), ("claude", "Looking.\n"), ("claude", "It is\ndone"),
            ("owner", "second"), ("claude", "It is\ndone")]


@pytest.mark.parametrize("with_ids", [True, False], ids=["prompt_id", "without"])
def test_any_order_of_arrival_gives_the_same_chat(clock, with_ids):
    """In any order at all where Claude Code names the prompt, and else with
    each report up to a second late: the two answers here read the same."""
    events = [e if with_ids else {k: v for k, v in e.items() if k != "prompt_id"} for e in TURNS]
    chance = random.Random(5)

    def arriving():
        if with_ids:
            return chance.sample(events, len(events))
        return sorted(events, key=lambda e: e["at"] + chance.random())

    for _ in range(300):
        talk = chat.Chat(clock)
        known = {}  # what a phone that asks after every event has in the end
        seen = 0
        for one in arriving():
            talk.event(one, GROUP)
            for message in talk.messages(seen):
                known[message["id"]] = message
                seen = max(seen, message["seq"])
        shown = sorted(known.values(), key=lambda m: m["at"])
        assert [(m["who"], m["markdown"]) for m in shown] == EXPECTED
        assert texts(talk) == EXPECTED
        assert all(m["final"] for m in shown)
        assert talk.state == "idle" and talk.complete is True


# -- working or idle -----------------------------------------------------------

def test_state_follows_the_turns_whatever_comes_late(talk):
    assert talk.state == "idle"
    send(talk, start(1), prompt("go", 2))
    assert talk.state == "working"
    send(talk, stop("ok", 5))
    assert talk.state == "idle"
    send(talk, part("m", 0, "ok", 5.01, final=True))  # stamped a moment too late
    assert talk.state == "idle"
    send(talk, prompt("more", 7), stop("ok", 5))
    assert talk.state == "working"


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 2, 0), (2, 0, 1)])
def test_a_stop_does_not_end_the_turn_of_a_queued_prompt(talk, order):
    """Two processes, started at almost the same moment."""
    events = [prompt("one", 2, prompt_id="p1"), stop("ok", 5.01, prompt_id="p1"),
              prompt("two", 5.00, prompt_id="p2")]
    send(talk, start(1), *(events[n] for n in order))
    assert texts(talk) == [("owner", "one"), ("claude", "ok"), ("owner", "two")]
    shown = talk.messages(0)
    assert [m["at"] for m in shown] == sorted({m["at"] for m in shown})
    assert talk.state == "working"
    send(talk, stop("done", 9, prompt_id="p2"))
    assert talk.state == "idle"


def test_a_much_later_stop_ends_the_turn_whatever_its_id(talk):
    """The prompt of that later turn was never reported."""
    send(talk, start(1), prompt("one", 2, prompt_id="p1"), stop("ok", 9, prompt_id="p2"))
    assert talk.state == "idle"


def test_a_message_first_shown_after_a_sleep_has_the_time_it_came(clock, talk, monkeypatch):
    wall = [1_800_000_000.0]
    monkeypatch.setattr(chat.time, "time", lambda: wall[0])
    talk.add_owner("before")
    wall[0] += 3600  # the computer slept: the hooks' clock stood still
    clock.now += 1
    talk.add_owner("after")
    first, second = (datetime.fromisoformat(m["at"]).timestamp() for m in talk.messages(0))
    assert (first, second) == (1_800_000_000.0, 1_800_003_600.0)


def test_claude_going_on_after_a_stop_is_working_again(talk):
    """A Stop hook of the person's own can send Claude back to work."""
    send(talk, start(1), prompt("go", 2), stop("ok", 5), part("n", 0, "And\n", 9))
    assert talk.state == "working"


def test_an_api_error_ends_the_turn_and_is_shown(talk):
    send(talk, start(1), prompt("go", 2),
         event("StopFailure", 5, error="rate_limit", last_assistant_message="API Error: Rate limit"))
    assert talk.state == "idle"
    assert texts(talk) == [("owner", "go"), ("claude", "API Error: Rate limit")]


def test_a_message_cut_off_by_esc_becomes_final_with_the_next_one(talk):
    send(talk, start(1), prompt("go", 2), part("a", 0, "Well\n", 3), prompt("stop", 4))
    assert talk.messages(0)[1]["final"] is False
    seen = max(m["seq"] for m in talk.messages(0))
    send(talk, part("b", 0, "Yes\n", 5))
    assert [(m["markdown"], m["final"]) for m in talk.messages(seen)] == [("Well\n", True), ("Yes\n", False)]


def test_a_claude_that_is_gone_is_not_working(talk):
    dead = subprocess.Popen(["true"])
    dead.wait()
    send(talk, start(1), prompt("go", 2, pid=dead.pid))
    assert talk.state == "idle"


# -- which conversation --------------------------------------------------------

def test_before_any_hook_nothing_is_known(talk):
    assert talk.complete is False and talk.messages(0) == []
    assert talk.heard_from(GROUP) is False


@pytest.mark.parametrize("source, complete", [("startup", True), ("clear", True), ("resume", False),
                                              ("fork", False), ("something new", False)])
def test_a_new_conversation_begins_empty(talk, source, complete):
    send(talk, start(1), prompt("old", 2), stop("ok", 3), event("SessionEnd", 4, reason="clear"))
    first, seen = talk.id, max(m["seq"] for m in talk.messages(0))
    send(talk, start(5, "s2", source))
    assert talk.messages(0) == [] and talk.complete is complete and talk.id != first
    send(talk, prompt("new", 6, "s2"), stop("late", 2.5), event("SessionEnd", 5.01, reason="clear"))
    assert texts(talk, seen) == [("owner", "new")]
    assert talk.state == "working" and talk.heard_from(GROUP)


def test_the_same_conversation_resumed_begins_empty(talk):
    send(talk, start(1), prompt("old", 2), event("SessionEnd", 4, reason="prompt_input_exit"),
         start(5, source="resume"), part("m", 0, "late", 3, final=True))
    assert talk.messages(0) == [] and talk.complete is False


def test_an_earlier_conversation_can_be_taken_up_again(talk):
    send(talk, start(1), start(2, "s2", "clear"), prompt("b", 3, "s2"), start(4, "s1", "resume"),
         prompt("a", 5, "s1"))
    assert texts(talk) == [("owner", "a")]


def test_compaction_changes_nothing(talk):
    send(talk, start(1), prompt("go", 2), start(3, source="compact"))
    assert texts(talk) == [("owner", "go")]
    assert talk.complete is True and talk.state == "working"


def test_a_conversation_whose_beginning_was_not_seen_is_not_complete(talk):
    send(talk, prompt("go", 2))
    assert talk.complete is False and talk.heard_from(GROUP)
    send(talk, start(1))  # it was only late
    assert talk.complete is True and texts(talk) == [("owner", "go")]


def test_a_claude_that_claude_started_stays_out(talk):
    """`claude -p` in Claude's own shell has the same terminal's variables."""
    with subprocess.Popen(["sleep", "60"], start_new_session=True) as nested:
        send(talk, start(1, pid=os.getpid()), prompt("go", 2, pid=os.getpid()),
             start(3, "s2", pid=nested.pid), prompt("inner", 4, "s2", pid=nested.pid))
        nested.kill()
        nested.wait()
    send(talk, part("x", 0, "inner", 5, True, "s2", pid=nested.pid), stop("ok", 6, pid=os.getpid()))
    assert texts(talk) == [("owner", "go"), ("claude", "ok")]
    assert talk.complete is True


def test_a_report_without_a_pid_proves_nothing(talk):
    send(talk, *map(without_pid, (start(1), prompt("go", 2), stop("ok", 3))))
    assert texts(talk) == [("owner", "go"), ("claude", "ok")] and talk.complete is True
    assert talk.heard_from(GROUP) is False


def test_a_nested_claude_without_a_pid_is_no_proof_for_the_one_in_front(talk):
    with subprocess.Popen(["sleep", "60"], start_new_session=True) as known:
        send(talk, start(1, pid=known.pid), foreground=known.pid)
        send(talk, without_pid(start(2, "s2")), without_pid(prompt("inner", 3, "s2")))
        assert talk.heard_from(GROUP) is False and talk.heard_from(known.pid) is True
        assert talk.messages(0) == []
        known.kill()


@pytest.mark.parametrize("pid", [10**30, 2**31, 0, -1, True, "7"])
def test_an_impossible_pid_counts_as_none(talk, pid):
    send(talk, start(1, pid=pid), prompt("go", 2, pid=pid))
    assert texts(talk) == [("owner", "go")] and talk.heard_from(GROUP) is False


@pytest.mark.parametrize("change", [without_pid, dict], ids=["no pid", "pid"])
def test_a_late_stop_after_the_end_does_not_restore_the_proof(talk, change):
    send(talk, start(1), prompt("go", 2), event("SessionEnd", 4, reason="logout"),
         change(stop("ok", 3)))
    assert talk.heard_from(GROUP) is False and texts(talk)[-1] == ("claude", "ok")


def test_a_suspended_claude_brought_back_is_taken_back(talk):
    """Claude, Ctrl-Z, another Claude, and `fg` to the first."""
    with (subprocess.Popen(["sleep", "60"], start_new_session=True) as a,
          subprocess.Popen(["sleep", "60"], start_new_session=True) as b):
        try:
            send(talk, start(1, pid=a.pid), prompt("one", 2, pid=a.pid), foreground=a.pid)
            send(talk, start(3, "s2", pid=b.pid), prompt("two", 4, "s2", pid=b.pid), foreground=b.pid)
            send(talk, stop("late", 2.5, pid=a.pid), foreground=b.pid)
            assert texts(talk) == [("owner", "two")]
            send(talk, event("SessionEnd", 5, "s2", pid=b.pid), foreground=b.pid)
            send(talk, prompt("three", 6, pid=a.pid), foreground=a.pid)
            assert texts(talk) == [("owner", "three")]
            assert talk.complete is False and talk.heard_from(a.pid) is True
        finally:
            a.kill()
            b.kill()


def test_the_end_of_another_claude_does_not_take_over(talk):
    """Claude, Ctrl-Z, another, Ctrl-Z, `fg` to the first, /exit, `fg` to the other."""
    with (subprocess.Popen(["sleep", "60"], start_new_session=True) as a,
          subprocess.Popen(["sleep", "60"], start_new_session=True) as b):
        try:
            send(talk, start(1, pid=a.pid), foreground=a.pid)
            send(talk, start(3, "s2", pid=b.pid), prompt("two", 4, "s2", pid=b.pid), foreground=b.pid)
            send(talk, event("SessionEnd", 5, pid=a.pid), foreground=a.pid)
            send(talk, stop("ok", 6, "s2", pid=b.pid), foreground=b.pid)
            assert texts(talk) == [("owner", "two"), ("claude", "ok")]
            assert talk.complete is True and talk.heard_from(b.pid) is True
        finally:
            a.kill()
            b.kill()


@pytest.mark.parametrize("source", ["startup", "clear"])
@pytest.mark.parametrize("late", [True, False])
def test_a_first_prompt_stamped_before_the_start_is_kept(talk, source, late):
    events = [prompt("go", 5.00, "s2"), start(5.02, "s2", source)]
    send(talk, start(1), *(reversed(events) if late else events))
    assert texts(talk) == [("owner", "go")] and talk.complete is True and talk.state == "working"


@pytest.mark.parametrize("late", [True, False])
def test_a_prompt_stamped_just_before_a_resume_is_kept(talk, late):
    events = [prompt("new", 9.98), start(10, source="resume")]
    send(talk, start(1), prompt("old", 2), stop("ok", 3), *(reversed(events) if late else events))
    assert texts(talk) == [("owner", "new")] and talk.complete is False and talk.state == "working"


def test_a_claude_that_never_reported_is_told_apart(talk):
    """One started later in the same terminal, in a repo without the hooks."""
    with subprocess.Popen(["sleep", "60"], start_new_session=True) as other:
        send(talk, start(1, pid=os.getpid()))
        assert talk.heard_from(GROUP) is True
        assert talk.heard_from(os.getpgid(other.pid)) is False
        other.kill()
    assert talk.heard_from(None) is False


def test_the_end_of_claude_ends_the_proof(talk):
    send(talk, start(1), prompt("go", 2), event("SessionEnd", 3, reason="logout"))
    assert talk.heard_from(GROUP) is False and talk.state == "idle"
    assert texts(talk) == [("owner", "go")] and talk.complete is True


# -- who said it ---------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "<task-notification>\n<task-id>a</task-id>\n</task-notification>",
    "<teammate-message teammate_id=\"x\">hi</teammate-message>",
    "[eyeball] Handed-over commands finished: \"ls\" exit 0 (h_1). Read each with get_interactive_command.",
])
def test_what_a_program_sent_is_not_the_owners(talk, text):
    send(talk, start(1), prompt(text, 2))
    assert talk.messages(0) == [] and talk.state == "working"


def test_the_marks_around_pasted_text_are_not_shown(talk):
    send(talk, start(1), prompt('look:\n<pasted_content id="af8a">\na\nb\n</pasted_content id="af8a">\nok?', 2))
    assert texts(talk) == [("owner", "look:\na\nb\nok?")]


# -- limits --------------------------------------------------------------------

def test_only_the_last_200_messages_stay(talk):
    send(talk, start(1))
    for n in range(201):
        send(talk, prompt(f"{n}", 2 + n))
    kept = texts(talk)
    assert len(kept) == 200 and kept[0] == ("owner", "1") and kept[-1] == ("owner", "200")
    assert talk.complete is False


def test_a_text_over_the_limit_is_cut_and_says_so(talk):
    talk.add_owner("é" * chat.MAX_TEXT_BYTES)
    talk.finish("x" * (chat.MAX_TEXT_BYTES + 1))
    talk.add_owner("x" * chat.MAX_TEXT_BYTES)
    for n in range(5):
        talk.add_delta("m", n, "y" * 100_000, n == 4)
    owner, claude, exact, parts = talk.messages(0)
    for message in (owner, claude, parts):
        assert message["markdown"].startswith(chat.CUT_NOTE)
        assert len(message["markdown"].encode()) <= chat.MAX_TEXT_BYTES + len(chat.CUT_NOTE)
    assert exact["markdown"] == "x" * chat.MAX_TEXT_BYTES
    talk.finish("y" * 500_000)
    assert len(talk.messages(0)) == 4  # it is the same one


def test_a_chat_has_a_limit_as_a_whole(talk):
    send(talk, start(1))
    big = "x" * chat.MAX_TEXT_BYTES
    for n in range(20):
        talk.add_owner(f"{n}" + big)
    kept = talk.messages(0)
    assert sum(len(m["markdown"]) for m in kept) <= chat.MAX_CHAT_BYTES + 20 * len(chat.CUT_NOTE)
    assert 1 < len(kept) < 20 and kept[-1]["markdown"].startswith(chat.CUT_NOTE + "19x")
    assert talk.complete is False


def test_a_message_has_a_limit_of_parts(talk):
    for n in range(chat.MAX_PARTS + 50):
        talk.add_delta("m", n, "x", False)
    [message] = talk.messages(0)
    assert message["markdown"] == chat.CUT_NOTE + "x" * chat.MAX_PARTS
    talk.finish("x" * (chat.MAX_PARTS + 50))  # Stop still has all of it
    [message] = talk.messages(0)
    assert message["markdown"] == "x" * (chat.MAX_PARTS + 50)


def test_empty_parts_count_towards_the_limit_of_the_chat(talk, monkeypatch):
    monkeypatch.setattr(chat, "MAX_CHAT_BYTES", 10_000)
    for n in range(500):
        talk.add_delta(f"m{n % 5}", n // 5, "", False)
    assert sum(len(m.parts) for m in talk._entries) < 200


def test_half_a_character_does_not_spoil_the_chat(talk):
    talk.add_owner("a\ud800b")
    talk.add_delta("m", 0, "\udfff", True)
    assert json.dumps(talk.messages(0), ensure_ascii=False).encode()


@pytest.mark.parametrize("bad", [
    {}, event("MessageDisplay", 2), part("m", -1, "x", 2), part("m", True, "x", 2), part(3, 0, "x", 2),
    part("m", 0, None, 2), prompt(None, 2), prompt("x", 2, "s" * 201),
    prompt("x", 2, prompt_id="p" * 201), part("m" * 201, 0, "x", 2), {"hook_event_name": "Stop"},
])
def test_a_malformed_event_is_refused_and_changes_nothing(talk, bad):
    send(talk, start(1))
    with pytest.raises(chat.ValidationError):
        talk.event(bad, GROUP)
    assert talk.messages(0) == []


@pytest.mark.parametrize("at", [None, "x", True, float("nan"), float("inf"), 1e12, 10**400, -1, -1e11])
def test_an_odd_time_counts_as_now(clock, talk, at):
    send(talk, start(1), prompt("a", at))
    clock.now += 1
    send(talk, prompt("b", 1000.5))
    assert texts(talk) == [("owner", "a"), ("owner", "b")]


# -- the command the hooks run -------------------------------------------------

def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_TOKEN": "tok",
            "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies", "CLAUDE_PID": "77"}


def _sent(payload, env):
    chat_hook.send(io.BytesIO(json.dumps(payload).encode()), env, 12.5)


def test_the_hook_posts_what_the_chat_needs_and_no_more(server):  # noqa: F811
    _sent({**part("m", 0, "Größe\n", 1), "cwd": "/srv/my-app", "transcript_path": "/x"}, _env(server))
    [(path, headers, body)] = _Recorder.received
    assert path == "/api/terminal/sessions/abc/chat/events"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    assert json.loads(body) == {
        "hook_event_name": "MessageDisplay", "session_id": "s1", "message_id": "m", "index": 0,
        "delta": "Größe\n", "final": False, "at": 12.5, "pid": 77}


def test_the_hook_shortens_a_huge_text(server):  # noqa: F811
    _sent(stop("x" * 5_000_000, 1), _env(server))
    [(_, _, body)] = _Recorder.received
    assert chat.MAX_TEXT_BYTES < len(body) < chat.MAX_EVENT_BYTES


@pytest.mark.parametrize("name", ["MessageDisplay", "UserPromptSubmit", "Stop", "SessionStart"])
def test_a_subagent_says_nothing_in_the_chat(server, name):  # noqa: F811
    _sent(event(name, 1, agent_id="agent-1", agent_type="Explore"), _env(server))
    assert _Recorder.received == []
    # `claude --agent` has a type and no id: that one is the owner's Claude.
    _sent(event(name, 1, agent_type="reviewer"), _env(server))
    assert len(_Recorder.received) == 1


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_outside_an_eyeball_terminal_the_hook_does_nothing(server, drop):  # noqa: F811
    env = _env(server)
    del env[drop]
    _sent(stop("hi", 1), env)
    assert _Recorder.received == []


@pytest.mark.parametrize("stdin", [b"", b"{{{", b"[]", b"\xff"])
def test_the_command_is_silent_and_exits_zero(monkeypatch, capfd, stdin):
    for key, value in _env("http://127.0.0.1:9").items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin)))
    assert cli.main(["chat"]) == 0
    assert capfd.readouterr() == ("", "")


def _run(url, payload=None):
    began = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "eyeball", "chat"], capture_output=True, timeout=30,
                          input=json.dumps(payload or stop("hi", 1)).encode(), env={**os.environ, **_env(url)})
    return done, time.monotonic() - began


def test_a_dead_server_is_given_up_at_once():
    done, _ = _run("http://127.0.0.1:9")
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")


def test_a_server_that_does_not_answer_is_given_up_in_time():
    class Silent(BaseHTTPRequestHandler):
        def do_POST(self):
            release.wait(20)

        def log_message(self, *args):
            pass

    release = threading.Event()
    httpd = HTTPServer(("127.0.0.1", 0), Silent)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        done, took = _run(f"http://127.0.0.1:{httpd.server_address[1]}")
    finally:
        release.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join()
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert took < 3 * chat_hook.TIMEOUT + 5


def test_the_command_starts_without_the_heavy_modules():
    """Claude Code starts it several times for each reply."""
    code = ("import sys; sys.argv = ['eyeball', 'chat']\n"
            "from eyeball.__main__ import main\n"
            "assert main() == 0\n"
            "print(*sys.modules)")
    env = {**os.environ, **_env("http://127.0.0.1:9")}
    done = subprocess.run([sys.executable, "-c", code], input=json.dumps(stop("hi", 1)).encode(),
                          capture_output=True, env=env, check=True)
    loaded = set(done.stdout.decode().split())
    assert "eyeball.chat_hook" in loaded
    assert not loaded & {"eyeball.cli", "argparse", "urllib.request", "http.client", "logging",
                         "sqlite3", "ssl", "asyncio", "fastapi", "markdown_it"}


def test_the_installed_command_uses_the_short_way():
    import tomllib
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    scripts = tomllib.loads((root / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["eyeball"] == "eyeball.__main__:main"


def test_other_commands_still_go_to_the_cli(monkeypatch):
    from eyeball import __main__ as entry
    monkeypatch.setattr(cli, "main", lambda: 7)
    monkeypatch.setattr("sys.argv", ["eyeball", "chat", "--help"])
    assert entry.main() == 7
