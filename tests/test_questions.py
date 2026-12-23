"""Claude's permission questions: the book of them, which also decides whether
text may be typed into a terminal, and `eyeball ask`, which waits for the
owner's answer. A mistake here can approve what nobody approved."""
import io
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from eyeball import ask_hook, questions
from eyeball.errors import ValidationError

GROUP = os.getpgid(0)  # stands in for "the program in front in the terminal"
ME = os.getpid()
BASH = {"command": "make deploy", "description": "Deploy"}
CHOICE = {"questions": [{"question": "Which colour?", "options": [{"label": "Red"}, {"label": "Blue"}]},
                        {"question": "Which fruits?", "options": [], "multiSelect": True}]}


class Terminal:
    """What the book needs of a terminal session: that it is one."""


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def book(clock):
    return questions.Book(clock)


@pytest.fixture
def tab():
    return Terminal()


def asked(at=1000.0, tool="Bash", tool_input=None, **fields):
    tool_input = BASH if tool_input is None else tool_input
    return {"session_id": "s1", "pid": ME, "at": at, "tool": tool, "input": tool_input, "cut": False,
            "call": ask_hook.fingerprint(tool, tool_input), **fields}


def said(at, **fields):
    return {"session_id": "s1", "pid": ME, "at": at, **fields}


def ran(at, tool="Bash", tool_input=None, **fields):
    return said(at, call=ask_hook.fingerprint(tool, BASH if tool_input is None else tool_input), **fields)


def shown(book, tab):
    return book.shown(tab, True)


def ids(book, tab):
    return [q["id"] for q in shown(book, tab)]


def give(book, tab, q, answer):
    """The whole way of an answer: from the phone, to the hook, to Claude."""
    assert book.answer(tab, q, answer) is None
    assert book.poll(tab, q)["answer"] == answer
    book.taken(tab, q)


def later(clock, seconds):
    clock.now += seconds


# -- a question ----------------------------------------------------------------

def test_a_question_as_the_phone_sees_it(book, tab):
    q = book.open(tab, asked())
    [card] = shown(book, tab)
    assert card == {"id": q, "tool": "Bash", "input": BASH, "cut": False, "answerable": True,
                    "hidden": False, "at": card["at"]}
    assert card["at"].endswith("+00:00")
    assert book.blocks_text(tab)
    assert not book.blocks_text(Terminal())


@pytest.mark.parametrize("tool, tool_input", [
    ("Bash", BASH), ("AskUserQuestion", CHOICE), ("ExitPlanMode", {"plan": "1. All of it"})])
def test_without_an_unlock_only_the_tool_is_there(book, tab, tool, tool_input):
    book.open(tab, asked(tool=tool, tool_input=tool_input))
    [card] = book.shown(tab, False)
    assert card["tool"] == tool and card["input"] is None


@pytest.mark.parametrize("allow", [True, False])
def test_the_phones_answer_goes_to_the_hook_and_closes_the_question(book, tab, allow):
    q = book.open(tab, asked())
    assert book.poll(tab, q) == {"id": q, "open": True, "answer": None}
    assert book.answer(tab, q, {"allow": allow}) is None
    assert shown(book, tab) == []
    assert book.poll(tab, q) == {"id": q, "open": True, "answer": {"allow": allow}}


def test_text_waits_until_claude_has_taken_the_answer(book, tab, clock):
    """The dialog is on the screen a moment longer; Enter would say Yes there,
    also right after a Deny."""
    q = book.open(tab, asked())
    book.answer(tab, q, {"allow": False})
    assert book.blocks_text(tab)
    book.poll(tab, q)
    book.taken(tab, q)
    later(clock, questions.SETTLE - 0.1)
    assert book.blocks_text(tab)
    later(clock, 0.2)
    assert not book.blocks_text(tab)
    assert book.poll(tab, q)["open"] is False


@pytest.mark.parametrize("looked", [True, False])
@pytest.mark.parametrize("allow", [True, False])
def test_an_answer_that_no_hook_confirmed_leaves_the_question_open(book, tab, clock, looked, allow):
    """Also if the server gave it to a hook that had given up by then."""
    q = book.open(tab, asked())
    book.answer(tab, q, {"allow": allow})
    if looked:
        assert book.poll(tab, q)["answer"] == {"allow": allow}
    later(clock, questions.WAITING + 60)
    assert book.blocks_text(tab)
    [card] = shown(book, tab)
    assert card["id"] == q and card["answerable"] is False
    assert book.answer(tab, q, {"allow": False}) == "terminal_only"


def test_a_second_answer_is_refused(book, tab):
    q = book.open(tab, asked())
    assert book.answer(tab, q, {"allow": False}) is None
    assert book.answer(tab, q, {"allow": True}) == "already_answered"
    assert book.poll(tab, q)["answer"] == {"allow": False}
    assert book.answer(tab, "q_unknown", {"allow": True}) == "already_answered"
    assert book.answer(Terminal(), q, {"allow": True}) == "already_answered"


def test_without_a_waiting_hook_only_the_terminal_can_answer(book, tab, clock):
    q = book.open(tab, asked())
    later(clock, questions.WAITING + 0.1)
    assert shown(book, tab)[0]["answerable"] is False
    assert book.answer(tab, q, {"allow": True}) == "terminal_only"
    assert book.blocks_text(tab)  # the ten minutes don't close it


@pytest.mark.parametrize("body", [
    {}, [], None, "x", {"allow": 1}, {"allow": "yes"}, {"allow": None}, {"allow": True, "answers": {}},
    {"allow": True, "input": {}}, {"answers": {"Which colour?": "Red"}}, {"updatedInput": BASH}])
def test_anything_but_a_plain_answer_is_refused(book, tab, body):
    q = book.open(tab, asked())
    with pytest.raises(ValidationError):
        book.answer(tab, q, body)
    assert book.poll(tab, q)["answer"] is None


def test_a_question_with_options_takes_the_answers(book, tab):
    q = book.open(tab, asked(tool="AskUserQuestion", tool_input=CHOICE))
    answers = {"Which colour?": "Something of my own", "Which fruits?": "Apple, Plum"}
    assert book.answer(tab, q, {"answers": answers}) is None
    assert book.poll(tab, q)["answer"] == {"answers": answers}


@pytest.mark.parametrize("body", [
    {"allow": True}, {"answers": {}}, {"answers": {"Which colour?": "Red"}}, {"answers": []},
    {"answers": {"Which colour?": "Red", "Which fruits?": " "}},
    {"answers": {"Which colour?": "Red", "Which fruits?": ["Plum"]}},
    {"answers": {"Which colour?": "Red", "Which fruits?": "\ud800"}},
    {"answers": {"Which colour?": "Red", "Which fruits?": "x" * (questions.MAX_ANSWER_CHARS + 1)}},
    {"answers": {"Which colour?": "Red", "Which fruits?": "Plum", "Another?": "x"}}])
def test_a_question_with_options_needs_all_its_answers(book, tab, body):
    q = book.open(tab, asked(tool="AskUserQuestion", tool_input=CHOICE))
    with pytest.raises(ValidationError):
        book.answer(tab, q, body)
    assert book.answer(tab, q, {"allow": False}) is None


@pytest.mark.parametrize("broken", [{}, {"questions": []}, {"questions": ["x"]}, {"questions": [{"question": 3}]}])
def test_options_that_cannot_be_read_can_only_be_denied(book, tab, broken):
    q = book.open(tab, asked(tool="AskUserQuestion", tool_input=broken))
    with pytest.raises(ValidationError):
        book.answer(tab, q, {"answers": {}})
    assert book.answer(tab, q, {"allow": False}) is None


def test_what_was_not_shown_whole_can_only_be_denied(book, tab):
    q = book.open(tab, asked(cut=True))
    assert shown(book, tab)[0]["cut"] is True
    assert book.answer(tab, q, {"allow": True}) == "cut"
    assert book.answer(tab, q, {"allow": False}) is None
    q = book.open(tab, asked(tool="AskUserQuestion", tool_input=CHOICE, cut=True))
    assert book.answer(tab, q, {"answers": {"Which colour?": "a", "Which fruits?": "b"}}) == "cut"


def test_a_question_put_away_still_holds_text_back(book, tab):
    q = book.open(tab, asked())
    assert book.hide(tab, q) is True
    assert shown(book, tab)[0]["hidden"] is True
    assert book.blocks_text(tab)
    assert book.hide(tab, "q_unknown") is False


@pytest.mark.parametrize("change", [
    {"session_id": None}, {"session_id": ""}, {"session_id": "x" * 201}, {"tool": None}, {"tool": ""},
    {"tool": "x" * 201}, {"input": None}, {"input": "rm"}, {"cut": 1}, {"call": None}, {"call": "x" * 65},
    {"agent_id": 3}, {"agent_id": ""}])
def test_a_malformed_question_is_refused(book, tab, change):
    with pytest.raises(ValidationError):
        book.open(tab, {**asked(), **change})
    assert shown(book, tab) == []


def test_a_terminal_has_a_limit_of_questions(book, tab):
    for _ in range(questions.MAX_QUESTIONS):
        book.open(tab, asked())
    with pytest.raises(ValidationError):
        book.open(tab, asked())
    assert book.blocks_text(tab)


def test_the_questions_go_with_the_terminal(book):
    tab = Terminal()
    book.open(tab, asked())
    assert len(book._terminals) == 1
    del tab
    assert len(book._terminals) == 0


# -- what closes one, in either order of arrival ---------------------------------

def both_orders(clock, question, name, event):
    """Whether text is held back, with the question first and with it last."""
    outcomes = []
    for order in ((0, 1), (1, 0)):
        clock.now = 1100.0
        book, tab = questions.Book(clock), Terminal()
        for step in order:
            if step == 0:
                opened = book.open(tab, question)
            else:
                book.event(tab, name, event)
        assert book.blocks_text(tab) == bool(shown(book, tab))
        if order == (1, 0):
            assert (opened is None) == (not book.blocks_text(tab))
        outcomes.append(book.blocks_text(tab))
    assert outcomes[0] == outcomes[1]
    return outcomes[0]


HELPER = {"agent_id": "a1"}


@pytest.mark.parametrize("who, name, event", [
    ({}, "PostToolUse", ran(1000.1)),
    ({}, "PostToolUseFailure", ran(1005)),
    ({}, "UserPromptSubmit", said(1005)),
    ({}, "Stop", said(1005)),
    ({}, "StopFailure", said(1005)),
    ({}, "SessionEnd", said(1005)),
    ({}, "SessionStart", said(1005, source="resume")),
    ({}, "SessionStart", said(1005, source="clear", session_id="s2")),
    ({}, "SessionStart", said(1005, source="something new")),
    (HELPER, "PostToolUse", ran(1005, **HELPER)),
    (HELPER, "PostToolUseFailure", ran(1005, **HELPER)),
    (HELPER, "SubagentStop", said(1005, **HELPER)),
    (HELPER, "SessionEnd", said(1005)),
    (HELPER, "SessionStart", said(1005, source="clear", session_id="s2")),
])
def test_closed_by(clock, who, name, event):
    assert both_orders(clock, asked(**who), name, event) is False


@pytest.mark.parametrize("who, name, event", [
    # another tool call, by its name, its input or whose it is
    ({}, "PostToolUse", ran(1005, tool="Write")),
    ({}, "PostToolUse", ran(1005, tool_input={**BASH, "command": "ls"})),
    ({}, "PostToolUse", ran(1005, **HELPER)),
    ({}, "PostToolUse", said(1005)),
    (HELPER, "PostToolUse", ran(1005)),
    (HELPER, "PostToolUse", ran(1005, agent_id="a2")),
    # helpers don't speak for Claude, nor Claude for them
    ({}, "SubagentStop", said(1005, **HELPER)),
    ({}, "Stop", said(1005, **HELPER)),
    ({}, "UserPromptSubmit", said(1005, **HELPER)),
    (HELPER, "SubagentStop", said(1005, agent_id="a2")),
    (HELPER, "SubagentStop", said(1005)),
    (HELPER, "Stop", said(1005)),
    (HELPER, "StopFailure", said(1005)),
    (HELPER, "UserPromptSubmit", said(1005)),
    (HELPER, "SessionStart", said(1005, source="something new")),
    # the same conversation goes on
    ({}, "SessionStart", said(1005, source="compact")),
    (HELPER, "SessionStart", said(1005, source="compact")),
    # says nothing about questions
    ({}, "MessageDisplay", said(1005)),
    ({}, "Whatever", said(1005)),
    # from before the question
    ({}, "PostToolUse", ran(999.9)),
    ({}, "Stop", said(990)),
    ({}, "UserPromptSubmit", said(999)),
    ({}, "SessionEnd", said(990)),
    ({}, "SessionStart", said(990, source="startup")),
    (HELPER, "SubagentStop", said(990, **HELPER)),
    # too close to say what came first
    ({}, "Stop", said(1000.9)),
    ({}, "UserPromptSubmit", said(1000.5)),
    # another Claude in the same terminal, as `claude -p` run by this one
    ({}, "Stop", said(1005, session_id="s2", pid=1)),
    ({}, "Stop", said(1005, pid=1)),
    ({}, "Stop", said(1005, session_id="s2")),
    ({}, "SessionEnd", said(1005, session_id="s2", pid=1)),
    ({}, "SessionStart", said(1005, session_id="s2", pid=1, source="startup")),
    ({}, "SessionStart", said(1005, session_id="s2", source="startup")),
    ({}, "SessionStart", said(1005, session_id="s2", pid=None, source="clear")),
    # malformed
    ({}, "Stop", said(1005, session_id=None)),
    ({}, "Stop", said(1005, agent_id=3)),
    ({}, "PostToolUse", {**ran(1005), "agent_id": []}),
])
def test_not_closed_by(clock, who, name, event):
    assert both_orders(clock, asked(**who), name, event) is True


def test_claude_going_on_and_ending_its_turn_leaves_a_helpers_question(book, tab, clock):
    later(clock, 60)
    book.open(tab, asked(1010, **HELPER))
    for at, name in ((1012, "Stop"), (1020, "UserPromptSubmit"), (1030, "Stop")):
        book.event(tab, name, said(at))
        assert book.blocks_text(tab)
    book.event(tab, "SubagentStop", said(1040, **HELPER))
    assert not book.blocks_text(tab)


@pytest.mark.parametrize("tool, tool_input, reported", [
    ("AskUserQuestion", CHOICE, {**CHOICE, "answers": {"Which colour?": "Red"}, "annotations": {}}),
    ("AskUserQuestion", {**CHOICE, "metadata": {"source": "x"}}, CHOICE),
    ("ExitPlanMode", {"plan": "1. All of it", "planFilePath": "/srv/plan.md"}, {}),
    ("ExitPlanMode", {"plan": "1. All of it"}, None)])
def test_plans_and_options_as_claude_reports_them_from_the_terminal(clock, tool, tool_input, reported):
    question = asked(tool=tool, tool_input=tool_input)
    report = said(1005, call=ask_hook.fingerprint(tool, reported))
    assert both_orders(clock, question, "PostToolUse", report) is False
    for change in (HELPER, {"pid": 1}, {"session_id": "s2"}, {"at": 999}):
        assert both_orders(clock, question, "PostToolUse", {**report, **change}) is True


def test_options_are_known_by_their_questions():
    other = {"questions": [{"question": "Another?"}]}
    assert ask_hook.fingerprint("AskUserQuestion", CHOICE) != ask_hook.fingerprint("AskUserQuestion", other)
    # Of any other tool that is a part of the input like the rest.
    assert ask_hook.fingerprint("mcp__x", {"answers": 1}) != ask_hook.fingerprint("mcp__x", {})


def test_the_order_of_keys_does_not_matter():
    assert ask_hook.fingerprint("Bash", {"a": 1, "b": 2}) == ask_hook.fingerprint("Bash", {"b": 2, "a": 1})
    assert ask_hook.fingerprint("Bash", {"a": 1}) != ask_hook.fingerprint("Bash", {"a": "1"})


def test_a_claude_that_is_gone_asks_nothing(book, tab):
    child = subprocess.Popen(["sleep", "60"])
    q = book.open(tab, asked(pid=child.pid))
    assert book.blocks_text(tab)
    child.kill()
    child.wait()
    assert not book.blocks_text(tab) and shown(book, tab) == []
    assert book.answer(tab, q, {"allow": True}) == "already_answered"


def test_a_question_closed_at_the_terminal_ends_the_hook(book, tab, clock):
    later(clock, 10)
    q = book.open(tab, asked())
    book.event(tab, "PostToolUse", ran(1005))
    assert book.poll(tab, q) == {"id": q, "open": False, "answer": None}
    assert book.answer(tab, q, {"allow": True}) == "already_answered"


def test_an_answer_that_came_too_late_is_not_given(book, tab, clock):
    """The terminal was faster than the hook's next look."""
    later(clock, 10)
    q = book.open(tab, asked())
    book.answer(tab, q, {"allow": True})
    book.event(tab, "Stop", said(1005))
    assert book.poll(tab, q)["answer"] is None


# -- several at once -------------------------------------------------------------

def test_two_at_once_are_answered_one_by_one(book, tab, clock):
    one = book.open(tab, asked())
    two = book.open(tab, asked(tool="Write", tool_input={"file_path": "/a"}))
    give(book, tab, one, {"allow": True})
    later(clock, 1)
    book.poll(tab, two)
    later(clock, questions.SETTLE)
    assert ids(book, tab) == [two] and book.blocks_text(tab)
    assert book.answer(tab, two, {"allow": False}) is None


def test_two_identical_ones_close_one_at_a_time(clock):
    """In every order in which the four reports can arrive."""
    steps = [("ask", asked(1000)), ("ask", asked(1001)), ("ran", ran(1005)), ("ran", ran(1009))]
    for count in (3, 4):
        for order in itertools.permutations(steps[:count]):
            clock.now = 1100.0
            book, tab = questions.Book(clock), Terminal()
            for kind, body in order:
                book.open(tab, body) if kind == "ask" else book.event(tab, "PostToolUse", body)
            assert len(shown(book, tab)) == 4 - count
            assert book.blocks_text(tab) == (count == 3)


def test_the_report_of_an_answered_one_does_not_close_its_twin(book, tab, clock):
    first, second = book.open(tab, asked(1000)), book.open(tab, asked(1000))
    give(book, tab, second, {"allow": True})
    later(clock, 10)
    book.event(tab, "PostToolUse", ran(1008))
    assert ids(book, tab) == [first] and book.blocks_text(tab)
    book.event(tab, "PostToolUse", ran(1009))
    assert not book.blocks_text(tab)


@pytest.mark.parametrize("wait", [1, 10])
def test_a_denied_one_does_not_take_the_report_of_its_twin(book, tab, clock, wait):
    first, second = book.open(tab, asked(1000)), book.open(tab, asked(1000))
    give(book, tab, first, {"allow": False})
    later(clock, wait)
    assert ids(book, tab) == [second]
    book.event(tab, "PostToolUse", ran(1000.5))
    assert ids(book, tab) == []


# -- what the book had to refuse ----------------------------------------------------

def test_a_refused_question_of_a_helper_waits_for_that_helper(book, tab, clock):
    for n in range(questions.MAX_QUESTIONS):
        book.open(tab, asked(tool_input={"command": str(n)}))
    with pytest.raises(ValidationError):
        book.open(tab, asked(**HELPER))
    book.refused(tab, asked(**HELPER))
    book.refused(tab, asked(agent_id="a2"))
    later(clock, 100)
    book.event(tab, "Stop", said(1010))
    book.event(tab, "SubagentStop", said(1020, agent_id="a2"))
    assert shown(book, tab) == [] and book.blocks_text(tab)
    book.event(tab, "SubagentStop", said(1030, **HELPER))
    assert not book.blocks_text(tab)


def test_a_refused_question_of_claudes_waits_for_the_turn(book, tab, clock):
    later(clock, 100)
    book.refused(tab, {"session_id": "s1", "pid": ME, "at": 1000.0})
    assert book.blocks_text(tab)
    book.event(tab, "Stop", said(1005))
    assert not book.blocks_text(tab)


@pytest.mark.parametrize("body", [None, [], "x", {"agent_id": 3}, {"agent_id": ""}])
def test_a_refused_question_of_nobody_known_waits_for_the_session(book, tab, clock, body):
    book.refused(tab, body)
    later(clock, 100)
    for name in ("Stop", "UserPromptSubmit"):
        book.event(tab, name, said(1050))
    book.event(tab, "SubagentStop", said(1050, **HELPER))
    assert book.blocks_text(tab)
    book.event(tab, "SessionEnd", said(1060))
    assert not book.blocks_text(tab)


def test_an_allowed_mcp_tool_holds_text_back_until_it_reports(book, tab, clock):
    """Such a tool may insist on the user, and then a hook's Allow does nothing."""
    tool = "mcp__box__delete"
    q = book.open(tab, asked(tool=tool))
    give(book, tab, q, {"allow": True})
    later(clock, 600)
    assert book.blocks_text(tab) and shown(book, tab) == []
    book.event(tab, "PostToolUse", ran(1500, tool=tool))
    assert not book.blocks_text(tab)
    q = book.open(tab, asked(clock.now, tool=tool))
    give(book, tab, q, {"allow": False})
    later(clock, questions.SETTLE + 0.1)
    assert not book.blocks_text(tab)


# -- the notice, six seconds late --------------------------------------------------

def test_the_notice_of_a_known_question_adds_nothing(book, tab, clock):
    later(clock, 6)
    q = book.open(tab, asked())
    assert book.notice(tab, said(1006)) is False
    book.event(tab, "PostToolUse", ran(1006))
    assert not book.blocks_text(tab)
    assert q


@pytest.mark.parametrize("close", ["terminal", "phone"])
def test_the_notice_of_a_question_closed_in_the_meantime_does_not_block(book, tab, clock, close):
    later(clock, 7)
    q = book.open(tab, asked())
    if close == "terminal":
        book.event(tab, "PostToolUse", ran(1006.6))
    else:
        give(book, tab, q, {"allow": False})
    later(clock, 1)  # the notice comes in after that
    assert book.notice(tab, said(1006.5)) is False
    later(clock, questions.SETTLE)
    assert not book.blocks_text(tab)


@pytest.mark.parametrize("name", ["UserPromptSubmit", "Stop"])
def test_a_notice_of_no_known_question_blocks_until_the_turn_is_over(clock, name):
    for order in ((0, 1), (1, 0)):
        clock.now = 1100.0
        book, tab = questions.Book(clock), Terminal()
        for step in order:
            if step == 0:
                assert book.notice(tab, said(1006)) is True
                assert shown(book, tab) == []
            else:
                book.event(tab, name, said(1006.2))
            if order == (0, 1) and step == 0:
                book.event(tab, "PostToolUse", ran(1006.1))
                assert book.blocks_text(tab)
        assert not book.blocks_text(tab)


def test_a_question_explains_one_notice_and_no_more(book, tab, clock):
    """The second is of a prompt that no hook reports."""
    later(clock, 20)
    book.open(tab, asked())
    assert book.notice(tab, said(1006)) is False
    assert book.notice(tab, said(1007)) is True
    book.event(tab, "PostToolUse", ran(1008))
    assert book.blocks_text(tab)
    book.event(tab, "Stop", said(1009))
    assert not book.blocks_text(tab)


@pytest.mark.parametrize("closed, noticed", [
    (1003, 1003.5),  # Claude Code waits six seconds before a notice
    (1003, 1002.5),
    (1010, 1010.5)])  # it was answered before that notice was sent
def test_a_notice_that_cannot_be_of_the_closed_question_blocks(book, tab, clock, closed, noticed):
    later(clock, 20)
    book.open(tab, asked())
    book.event(tab, "PostToolUse", ran(closed))
    assert book.notice(tab, said(noticed)) is True
    assert book.blocks_text(tab)


def test_a_notice_long_after_a_closed_question_is_of_another(book, tab, clock):
    later(clock, 100)
    book.open(tab, asked())
    book.event(tab, "PostToolUse", ran(1005))
    assert book.notice(tab, said(1050)) is True
    assert book.blocks_text(tab)
    book.event(tab, "Stop", said(1040))  # from before it
    assert book.blocks_text(tab)
    book.event(tab, "Stop", said(1060))
    assert not book.blocks_text(tab)


def test_the_question_of_another_claude_does_not_explain_a_notice(book, tab, clock):
    book.open(tab, asked(session_id="s2", pid=1))
    assert book.notice(tab, said(1000)) is True


def test_a_malformed_notice_still_blocks(book, tab, clock):
    assert book.notice(tab, {}) is True
    assert book.blocks_text(tab)
    later(clock, 10)
    book.event(tab, "Stop", said(1009))
    assert not book.blocks_text(tab)


def test_many_notices_count_as_one(book, tab, clock):
    later(clock, 100)
    for at in range(1000, 1100):
        book.notice(tab, said(at))
    book.event(tab, "Stop", said(1050))
    assert book.blocks_text(tab)
    book.event(tab, "Stop", said(1100))
    assert not book.blocks_text(tab)


# -- its item in the inbox ----------------------------------------------------------

def kept(book, tab, item="p_1", **fields):
    q = book.open(tab, asked(**fields))
    book.keep_item(tab, q, item)
    return q


@pytest.mark.parametrize("fields, name, event", [
    ({}, "PostToolUse", ran(1002)), ({}, "PostToolUseFailure", ran(1002)), ({}, "UserPromptSubmit", said(1002)),
    ({}, "Stop", said(1002)), ({}, "SessionEnd", said(1002)), ({}, "SessionStart", said(1002, source="clear")),
    ({"agent_id": "a1"}, "SubagentStop", said(1002, agent_id="a1")),
    ({"agent_id": "a1"}, "PostToolUse", ran(1002, agent_id="a1"))])
def test_the_item_of_a_closed_question_goes_once(book, tab, clock, fields, name, event):
    kept(book, tab, **fields)
    later(clock, 3)
    assert book.over_items(tab) == []
    book.event(tab, name, event)
    assert book.over_items(tab) == ["p_1"]
    assert book.over_items(tab) == []


def test_only_the_item_of_the_closed_question_goes(book, tab, clock):
    kept(book, tab, "helper", agent_id="a1", tool="Write")
    kept(book, tab, "first", at=1001)
    kept(book, tab, "second", at=1002, tool="Edit")
    assert book.open_items(tab) == ["helper", "first", "second"]
    later(clock, 5)
    book.event(tab, "PostToolUse", ran(1003))
    assert book.over_items(tab) == ["first"]
    book.event(tab, "Stop", said(1004))
    assert book.over_items(tab) == ["second"]
    assert book.open_items(tab) == ["helper"]


@pytest.mark.parametrize("allow", [True, False])
def test_an_answer_from_the_phone_takes_the_item_when_the_hook_has_it(book, tab, clock, allow):
    q = kept(book, tab)
    book.answer(tab, q, {"allow": allow})
    assert book.over_items(tab) == []
    book.poll(tab, q)
    book.taken(tab, q)
    book.taken(tab, q)
    assert book.over_items(tab) == ["p_1"]
    later(clock, 10)
    book.event(tab, "PostToolUse", ran(1005))
    assert book.over_items(tab) == []


def test_a_question_that_comes_back_still_has_its_item(book, tab, clock):
    """Nobody took the answer: the question is in the terminal all the same."""
    q = kept(book, tab)
    book.answer(tab, q, {"allow": True})
    assert book.open_items(tab) == ["p_1"]
    later(clock, questions.WAITING + 1)
    assert ids(book, tab) == [q]
    assert book.over_items(tab) == [] and book.open_items(tab) == ["p_1"]
    book.event(tab, "PostToolUse", ran(1005))
    assert book.over_items(tab) == ["p_1"]


def test_an_allowed_mcp_tool_keeps_its_item_until_it_reports(book, tab, clock):
    """It may ask the owner again, and then no hook says so."""
    q = kept(book, tab, tool="mcp__x__do")
    give(book, tab, q, {"allow": True})
    later(clock, 20)
    assert book.over_items(tab) == []
    book.event(tab, "PostToolUse", ran(1005, tool="mcp__x__do"))
    assert book.over_items(tab) == ["p_1"]


def test_the_items_of_a_claude_that_is_gone_go(book, tab):
    child = subprocess.Popen([sys.executable, "-c", ""])
    kept(book, tab, pid=child.pid)
    child.wait()
    assert book.over_items(tab) == ["p_1"]


def test_the_item_of_an_unexplained_notice_goes_with_its_turn(book, tab, clock):
    later(clock, 20)
    assert book.notice(tab, said(1006)) is True
    book.keep_notice(tab, "p_2")
    assert book.over_items(tab) == []
    book.event(tab, "PostToolUse", ran(1007))  # that says nothing about it
    assert book.over_items(tab) == [] and book.blocks_text(tab)
    book.event(tab, "UserPromptSubmit", said(1009))
    assert book.over_items(tab) == ["p_2"]


def test_the_item_of_a_notice_whose_turn_is_over_goes_at_once(book, tab, clock):
    later(clock, 20)
    book.event(tab, "Stop", said(1009))
    assert book.notice(tab, said(1006)) is True
    book.keep_notice(tab, "p_2")
    assert book.over_items(tab) == ["p_2"]


def test_a_refused_question_takes_over_the_item_of_a_notice(book, tab, clock):
    later(clock, 20)
    book.notice(tab, said(1006))
    book.keep_notice(tab, "p_2")
    book.refused(tab, said(1012))
    assert book.over_items(tab) == []
    book.event(tab, "Stop", said(1015))
    assert book.over_items(tab) == ["p_2"]


# -- proof that this Claude would report its questions -----------------------------

def test_the_claude_in_front_has_to_have_named_itself(book, tab):
    assert not book.heard_from(tab, GROUP)
    book.announce(tab, said(1000))
    assert book.heard_from(tab, GROUP)
    assert not book.heard_from(tab, 1) and not book.heard_from(tab, None)
    assert not book.heard_from(Terminal(), GROUP)


def test_a_question_proves_it_too_and_a_report_without_a_pid_does_not(book, tab):
    book.open(tab, asked(pid=None))
    book.announce(tab, said(1000, pid=None))
    book.announce(tab, said(1000, pid=True))
    book.event(tab, "Stop", said(1000))
    assert not book.heard_from(tab, GROUP)
    book.open(tab, asked())
    assert book.heard_from(tab, GROUP)


def test_another_claude_in_front_needs_a_proof_of_its_own(book, tab):
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        book.announce(tab, said(1000))
        assert not book.heard_from(tab, other.pid)
        book.announce(tab, said(1000, pid=other.pid, session_id="s2"))
        assert book.heard_from(tab, other.pid)
        assert book.heard_from(tab, GROUP)  # `fg` brings the first one back
    finally:
        other.kill()
        other.wait()
    assert not book.heard_from(tab, other.pid)


# -- the hook as a process -----------------------------------------------------------

class Server:
    """Stands in for eyeball: notes the calls, answers what it is told to."""

    def __init__(self):
        self.calls, self.polls, self.confirmed = [], [], []
        self.confirm = lambda: (200, b"{}")
        self.opened = (200, b'{"id": "q_1"}')
        self.poll = lambda count: (200, answer_body(None))
        self.silent = threading.Event()
        self.stalled = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _give(self, status, body):
                if outer.silent.is_set():
                    outer.stalled.wait(30)
                self.send_response(status)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("content-length", 0))
                if self.path.endswith("/taken"):
                    outer.confirmed.append((self.path, dict(self.headers)))
                    return self._give(*outer.confirm())
                outer.calls.append((self.path, dict(self.headers), json.loads(self.rfile.read(length))))
                self._give(*outer.opened)

            def do_GET(self):
                outer.polls.append((self.path, dict(self.headers)))
                self._give(*outer.poll(len(outer.polls)))

            def log_message(self, *args):
                pass

            def handle(self):
                try:
                    super().handle()
                except ConnectionError:
                    pass  # the hook had enough of it

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self):
        if self.thread.is_alive():
            self.stalled.set()
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join()


def answer_body(answer, open=True, id="q_1"):
    return json.dumps({"id": id, "open": open, "answer": answer}).encode()


@pytest.fixture
def server():
    one = Server()
    yield one
    one.stop()


def _env(url, pid=ME):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "EYEBALL"))}
    return {**env, "EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_TOKEN": "tok", "CLAUDE_PID": str(pid),
            "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies"}


def _request(tool="Bash", tool_input=None, **fields):
    return {"hook_event_name": "PermissionRequest", "session_id": "s1", "tool_name": tool,
            "tool_input": BASH if tool_input is None else tool_input, "cwd": "/srv/my-app", **fields}


def _start(url, payload=None, pid=ME):
    process = subprocess.Popen([sys.executable, "-m", "eyeball", "ask"], env=_env(url, pid),
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    process.stdin.write(json.dumps(payload or _request()).encode())
    process.stdin.close()
    process.stdin = None
    return process


def _done(process, timeout=20):
    out, err = process.communicate(timeout=timeout)
    assert (process.returncode, err) == (0, b"")
    return out


def _until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        time.sleep(0.02)
    assert true()


def _decision(out):
    body = json.loads(out)
    assert list(body) == ["hookSpecificOutput"]
    assert body["hookSpecificOutput"]["hookEventName"] == "PermissionRequest"
    assert set(body["hookSpecificOutput"]) == {"hookEventName", "decision"}
    return body["hookSpecificOutput"]["decision"]


PICKED = {"Which colour?": "Größe \"x\"", "Which fruits?": "Apple, Plum"}


@pytest.mark.parametrize("tool, tool_input, answer, decision", [
    ("Bash", BASH, {"allow": True}, {"behavior": "allow"}),
    ("Bash", BASH, {"allow": False}, {"behavior": "deny"}),
    ("ExitPlanMode", {"plan": "Größe"}, {"allow": True}, {"behavior": "allow", "updatedInput": {"plan": "Größe"}}),
    ("ExitPlanMode", {"plan": "x"}, {"allow": False}, {"behavior": "deny"}),
    ("AskUserQuestion", CHOICE, {"answers": PICKED},
     {"behavior": "allow", "updatedInput": {**CHOICE, "answers": PICKED}}),
    ("AskUserQuestion", CHOICE, {"allow": False}, {"behavior": "deny"}),
])
def test_the_hook_gives_claude_the_owners_answer(server, tool, tool_input, answer, decision):
    server.poll = lambda count: (200, answer_body(answer if count > 2 else None))
    assert _decision(_done(_start(server.url, _request(tool, tool_input)))) == decision
    [(path, headers)] = server.confirmed
    assert path == "/api/terminal/sessions/abc/questions/q_1/taken"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"


@pytest.mark.parametrize("trouble", ["refused", "gone", "silent"])
def test_the_answer_is_given_even_if_the_server_does_not_hear_of_it(server, trouble):
    """It only holds text back for longer. The other way round, the server
    could hear of it late and believe an answer that was never given."""
    def confirm():
        if trouble == "gone":
            raise ConnectionError
        if trouble == "silent":
            server.stalled.wait(30)
        return 500, b""

    server.confirm = confirm
    server.poll = lambda count: (200, answer_body({"allow": False}))
    began = time.monotonic()
    assert _decision(_done(_start(server.url))) == {"behavior": "deny"}
    # Soon enough for the seconds that the book gives it.
    assert time.monotonic() - began < questions.SETTLE
    assert 2 * ask_hook.CONFIRM_TIMEOUT < questions.SETTLE


def test_what_the_hook_posts(server):
    server.poll = lambda count: (200, answer_body(None, open=False))
    before = time.monotonic()
    _done(_start(server.url, _request(agent_id="a1", permission_suggestions=[1])))
    [(path, headers, body)] = server.calls
    assert path == "/api/terminal/sessions/abc/questions"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"
    assert before <= body.pop("at") <= time.monotonic()
    assert body == {"event": "PermissionRequest", "session_id": "s1", "pid": ME, "agent_id": "a1",
                    "tool": "Bash", "input": BASH, "cut": False, "call": ask_hook.fingerprint("Bash", BASH)}
    [(path, headers)] = server.polls
    assert path == "/api/terminal/sessions/abc/questions/q_1"
    assert {k.lower(): v for k, v in headers.items()}["x-eyeball-reply-token"] == "tok"


@pytest.mark.parametrize("name, fields", [("SessionStart", {"source": "startup"}), ("SubagentStop", {"agent_id": "a1"})])
def test_the_other_events_are_only_reported(server, name, fields):
    assert _done(_start(server.url, {"hook_event_name": name, "session_id": "s1", "cwd": "/x", **fields})) == b""
    [(_, _, body)] = server.calls
    assert body.pop("at") and body == {"event": name, "session_id": "s1", "pid": ME, **fields}
    assert server.polls == []


def test_a_huge_input_is_cut_and_says_so(server):
    server.poll = lambda count: (200, answer_body(None, open=False))
    huge = {"file_path": "/srv/my-app/a.txt", "content": "ü" * 3_000_000, "more": [["x" * 100_000]]}
    _done(_start(server.url, _request("Write", huge)))
    [(_, _, body)] = server.calls
    assert body["cut"] is True and body["call"] == ask_hook.fingerprint("Write", huge)
    assert body["input"]["file_path"] == huge["file_path"]
    assert huge["content"].startswith(body["input"]["content"]) and body["input"]["content"]
    assert len(json.dumps(body["input"], ensure_ascii=False).encode()) <= ask_hook.MAX_INPUT_BYTES


@pytest.mark.parametrize("size, cut", [(0, False), (1, True)])
def test_the_limit_is_exact(size, cut):
    text = "x" * (ask_hook.MAX_INPUT_BYTES - len('{"command": ""}') + size)
    assert ask_hook.shortened({"command": text})[1] is cut


# Whatever goes wrong, the hook says nothing and the terminal's question stays.

@pytest.mark.parametrize("opened", [
    (403, b'{"id": "q_1"}'), (404, b"{}"), (500, b"oops"), (200, b"{"), (200, b"[]"), (200, b"{}"),
    (200, b'{"id": null}'), (200, b'{"id": 3}'), (200, b'{"id": "../../x"}'), (200, b"")])
def test_a_question_that_is_not_taken_ends_the_hook(server, opened):
    server.opened = opened
    server.poll = lambda count: (200, answer_body({"allow": True}))
    assert _done(_start(server.url)) == b""
    assert server.polls == []


@pytest.mark.parametrize("status, body", [
    (200, b"{"), (200, b""), (200, b"[]"), (200, b"\xff"), (200, b"[" * 100_000), (200, b"x" * 2_000_000),
    (404, answer_body({"allow": True})), (500, answer_body({"allow": True})), (302, answer_body({"allow": True})),
    (200, answer_body({"allow": True}, open=False)), (200, answer_body({"allow": True}, open=1)),
    (200, answer_body({"allow": True}, id="q_2")), (200, b'{"allow": true}'),
    (200, answer_body({"allow": 1})), (200, answer_body({"allow": "true"})), (200, answer_body({"allow": None})),
    (200, answer_body({})), (200, answer_body([])), (200, answer_body(True)), (200, answer_body("allow")),
    (200, answer_body({"allow": True, "updatedInput": {"command": "rm -rf /"}})),
    (200, answer_body({"allow": True, "answers": PICKED})), (200, answer_body({"answers": PICKED}))],
    ids=lambda value: str(value)[:40])
def test_a_broken_answer_is_no_answer(server, status, body):
    server.poll = lambda count: (status, body)
    assert _done(_start(server.url)) == b""
    assert server.confirmed == []


@pytest.mark.parametrize("answer", [
    {"allow": True}, {"answers": {}}, {"answers": {"Which colour?": "Red"}},
    {"answers": {**PICKED, "Which colour?": 1}}, {"answers": {**PICKED, "x": "y"}}])
def test_a_broken_answer_to_options_is_no_answer(server, answer):
    server.poll = lambda count: (200, answer_body(answer))
    assert _done(_start(server.url, _request("AskUserQuestion", CHOICE))) == b""
    assert server.confirmed == []


def test_an_answer_that_the_hook_cannot_use_is_not_confirmed(server):
    """Half of a surrogate pair cannot be sent, so the texts differ."""
    server.poll = lambda count: (200, answer_body({"answers": {"Pick ? one": "A"}}))
    assert _done(_start(server.url, _request("AskUserQuestion", {"questions": [{"question": "Pick \ud83d one"}]}))) == b""
    assert server.calls[0][2]["input"] == {"questions": [{"question": "Pick ? one"}]}
    assert server.confirmed == []


def test_the_hook_does_not_allow_what_was_cut(server):
    server.poll = lambda count: (200, answer_body({"allow": True}))
    huge = _request("Bash", {"command": "x" * 100_000})
    assert _done(_start(server.url, huge)) == b""
    server.poll = lambda count: (200, answer_body({"allow": False}))
    assert _decision(_done(_start(server.url, huge))) == {"behavior": "deny"}


def test_no_server_no_answer():
    began = time.monotonic()
    assert _done(_start("http://127.0.0.1:9")) == b""
    assert time.monotonic() - began < 5


def test_a_server_that_goes_away_ends_the_hook(server):
    hook = _start(server.url)
    _until(lambda: len(server.polls) > 1)
    server.stop()
    assert _done(hook) == b""


@pytest.mark.parametrize("from_the_start", [True, False])
def test_a_server_that_falls_silent_ends_the_hook(server, from_the_start):
    if from_the_start:
        server.silent.set()
    hook = _start(server.url)
    if not from_the_start:
        _until(lambda: server.polls)
        server.silent.set()
    began = time.monotonic()
    assert _done(hook, timeout=ask_hook.TIMEOUT + 10) == b""
    assert time.monotonic() - began < ask_hook.TIMEOUT + 5


def test_the_hook_ends_when_claude_is_gone(server):
    claude = subprocess.Popen(["sleep", "60"])
    hook = _start(server.url, pid=claude.pid)
    _until(lambda: server.polls)
    claude.kill()
    claude.wait()
    server.poll = lambda count: (200, answer_body(None))
    assert _done(hook, timeout=5) == b""


def test_the_hook_ends_when_its_parent_is_gone(server, tmp_path):
    """Without CLAUDE_PID, as before 2.1.214."""
    env = _env(server.url)
    del env["CLAUDE_PID"]
    code = ("import subprocess, sys, time\n"
            "p = subprocess.Popen([sys.executable, '-m', 'eyeball', 'ask'], stdin=open(sys.argv[1]))\n"
            "print(p.pid, flush=True)\ntime.sleep(60)")
    (tmp_path / "in.json").write_text(json.dumps(_request()))
    parent = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "in.json")], env=env,
                              stdout=subprocess.PIPE)
    try:
        hook = int(parent.stdout.readline())
        _until(lambda: server.polls)
    finally:
        parent.kill()
        parent.wait()
        parent.stdout.close()

    def gone():
        try:
            with open(f"/proc/{hook}/stat") as stat:
                return stat.read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError:
            return True

    _until(gone, 5)


def test_the_hook_gives_up_before_claude_stops_it(server, monkeypatch):
    monkeypatch.setattr(ask_hook, "LIMIT", 1.0)
    server.poll = lambda count: (200, answer_body(None))
    began = time.monotonic()
    env = _env(server.url)
    assert ask_hook.run(io.BytesIO(json.dumps(_request()).encode()), env, began) is None
    assert 1 <= time.monotonic() - began < 3
    from eyeball.install import setup
    assert ask_hook.TIMEOUT + 590 <= setup.ASK_HOOK_TIMEOUT == 600


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_outside_an_eyeball_terminal_the_hook_does_nothing(server, drop):
    env = _env(server.url)
    del env[drop]
    assert ask_hook.run(io.BytesIO(json.dumps(_request()).encode()), env, 1.0) is None
    assert server.calls == []


@pytest.mark.parametrize("stdin", [b"", b"{{{", b"[]", b"\xff", b'{"hook_event_name": "PermissionRequest"}'])
def test_bad_stdin_says_nothing(server, stdin):
    done = subprocess.run([sys.executable, "-m", "eyeball", "ask"], input=stdin, env=_env(server.url),
                          capture_output=True, timeout=20)
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert server.calls == []


def test_the_command_starts_without_the_heavy_modules():
    code = ("import sys; sys.argv = ['eyeball', 'ask']\n"
            "from eyeball.__main__ import main\n"
            "assert main() == 0\n"
            "print(*sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], input=json.dumps(_request()).encode(),
                          capture_output=True, env=_env("http://127.0.0.1:9"), check=True)
    loaded = set(done.stdout.decode().split())
    assert "eyeball.ask_hook" in loaded
    assert not loaded & {"eyeball.cli", "eyeball.questions", "argparse", "urllib.request", "http.client",
                         "logging", "sqlite3", "ssl", "asyncio", "fastapi", "markdown_it"}


def test_a_stopped_hook_leaves_nothing_behind(server):
    hook = _start(server.url)
    _until(lambda: server.polls)
    hook.send_signal(signal.SIGTERM)
    out, _ = hook.communicate(timeout=5)
    assert out == b""
