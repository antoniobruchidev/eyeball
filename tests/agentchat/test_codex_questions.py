"""What Codex asks, as cards for the owner, and what goes back. The requests are from a real Codex 0.180.0, but for
rights, the network and `grantRoot`, which are from its types."""

import asyncio
import copy
import json
import logging
from contextlib import asynccontextmanager

import pytest

from eyeball.agentchat import codex as codex_module
from eyeball.agentchat.model import (
    NOBODY_ANSWERED_AT_END,
    NOBODY_ANSWERED_AT_STOP,
    ItemEvent,
    ModeEvent,
    PlanModeEvent,
    TaskEvent,
    TurnEnd,
    TurnStart,
)
from eyeball.errors import Conflict

from .fake_codex import HERE, READ, begins, command, ends, item, message, note, request, turn
from .fake_codex import thread as thread_answer
from .test_codex_agent import SECRET, becomes, chatting, items, notes, run, running, sent

ALWAYS = {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": ["touch", "/data/a b"]}}
DIFF = "@@ -1 +1 @@\n-print(\"hello\")\n+print(\"bye\")\n"
SAVED = "for all repos, in Codex's own rules. They then run outside its sandbox"
TEA = {"id": "drink", "header": "Drink", "question": "Would you like tea or coffee?", "isOther": True,
       "isSecret": False, "options": [{"label": "Tea (Recommended)", "description": "Choose tea."},
                                      {"label": "Coffee", "description": "Choose coffee."}]}
TEA_CARD = {"question": TEA["question"], "header": "Drink", "multiSelect": False, "options": TEA["options"]}
STOPPED = {"answer": "deny", "reason": NOBODY_ANSWERED_AT_STOP, "answers": None}

COMMAND, FILES = "item/commandExecution/requestApproval", "item/fileChange/requestApproval"
RIGHTS, SERVER = "item/permissions/requestApproval", "mcpServer/elicitation/request"
INPUT = "item/tool/requestUserInput"


def yes(**over):
    return {"answer": "allow", "reason": None, "answers": None, **over}


def no(reason=None):
    return yes(answer="deny", reason=reason)


def a_command(**over):
    return {"kind": "command", "threadId": "th-1", "turnId": "tu-1", "itemId": "exec-1", "startedAtMs": 1,
            "environmentId": "local", "reason": "Do you approve touching it?",
            "command": "/bin/bash -lc \"touch '/data/a b'\"", "cwd": HERE[0],
            "commandActions": [{"type": "unknown", "command": "touch '/data/a b'"}],
            "proposedExecpolicyAmendment": ["touch", "/data/a b"],
            "availableDecisions": ["accept", ALWAYS, "cancel"], **over}


def a_change(**over):
    return {"threadId": "th-1", "turnId": "tu-1", "itemId": "exec-2", "startedAtMs": 1, "reason": None,
            "grantRoot": None, **over}


def rights(network=None, files=None, **over):
    return {"threadId": "th-1", "turnId": "tu-1", "itemId": "exec-4", "environmentId": "local", "startedAtMs": 1,
            "cwd": HERE[0], "reason": "To build.", "permissions": {"network": network, "fileSystem": files}, **over}


def a_tool(server="notes", tool="send", params={"to": "all"}, meta={}, **over):
    params = {} if params is None else {"tool_params": params, "tool_params_display": [
        {"name": name, "value": value, "display_name": name} for name, value in params.items()]}
    return {"threadId": "th-1", "turnId": "tu-1", "serverName": server, "environmentId": None, "mode": "form",
            "_meta": {"codex_approval_kind": "mcp_tool_call", "persist": ["session", "always"], "tool_name": tool,
                      "tool_description": "Sends", **params, **meta},
            "message": f'Allow the {server} MCP server to run tool "{tool}"?',
            "requestedSchema": {"type": "object", "properties": {}}, **over}


def an_input(*questions, **over):
    return {"threadId": "th-1", "turnId": "tu-1", "itemId": "exec-5", "questions": list(questions) or [TEA],
            "isBlocking": False, "autoResolutionMs": None, **over}


def file_item(status="inProgress", diff=DIFF, id="exec-2"):
    return {"type": "fileChange", "id": id, "status": status,
            "changes": [{"path": "/repo/a.py", "kind": {"type": "update", "move_path": None}, "diff": diff}]}


CHANGES = {"changes": [{"path": "/repo/a.py", "kind": "update", "diff": DIFF}]}


def asking(*questions, id="call-1", text=None):
    """A message with questions: (title, options) each."""
    questions = questions or (("Tea or coffee?", ["Tea", "Coffee"]),)
    text = text or "\n".join(line for title, options in questions
                             for line in [title, *(f"- {option}" for option in options or [])])
    return {"type": "agentMessage", "id": id, "text": text, "phase": "final_answer", "delivery": "async",
            "questions": [{"title": title, "options": options} for title, options in questions]}


def a_plan(text="## Do it\n", id="plan-1"):
    return {"type": "plan", "id": id, "text": text}


class Owner:
    """Answers with what was put in, in turn; without one the question stays open. What came is in `asked`, and in
    `taken_back` the questions whose asking was cancelled."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []
        self.taken_back = []
        self._waiting = {}

    async def __call__(self, question):
        self.asked.append(copy.deepcopy(question))
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        self._waiting[question["id"]] = waiting = asyncio.get_running_loop().create_future()
        try:
            return await waiting
        except asyncio.CancelledError:
            self.taken_back.append(question)
            raise

    def answers_now(self, answer, place=-1):
        self._waiting[self.asked[place]["id"]].set_result(answer)

    async def is_asked(self, times=1):
        await until(lambda: len(self.asked) >= times)


async def until(true):
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.005)


@asynccontextmanager
async def at_work(codex, owner, mode=None, **changes):
    """In a turn."""
    async with running(codex, mode, ask=owner, **changes) as chat:
        await chat.agent.send("hi")
        await chat.until(TurnStart)
        yield chat


def asks(codex, method, params, owner, *before):
    """The answer to that request, and the notes in the chat."""
    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(*before, {"send": request(77, method, **params)})
            answer = await codex.gets(id=77)
            codex.play(ends())
            return answer["result"], notes(await chat.until(TurnEnd))
    return run(test())


def steered(codex):
    return [params["input"][0]["text"] for params in sent(codex, "turn/steer")]


def started(codex):
    return [params["input"][0]["text"] for params in sent(codex, "turn/start")]


# Commands


@pytest.mark.parametrize("answer, back", [
    (yes(), {"decision": "accept"}), (yes(answer="always"), {"decision": ALWAYS}), (no(), {"decision": "decline"}),
    (yes(answer="odd"), {"decision": "decline"})])
def test_a_command(codex, answer, back):
    owner = Owner(answer)
    assert asks(codex, COMMAND, a_command(), owner) == (back, [])
    [question] = owner.asked
    assert question.pop("id")
    assert question == {
        "kind": "permission", "tool": "Bash", "title": "Codex wants to run a command",
        "input": {"command": "touch '/data/a b'"}, "why": "Do you approve touching it?",
        "always": {"rules": ["Commands that begin with: touch '/data/a b'"], "saved": SAVED},
        "mode_after": None, "state": "open", "answer": None}


def test_a_command_that_is_more_than_a_shell_and_its_text_is_shown_as_it_is(codex):
    owner = Owner(no())
    asks(codex, COMMAND, a_command(command="/bin/bash -lc 'ls' extra"), owner)
    assert owner.asked[0]["input"] == {"command": "/bin/bash -lc 'ls' extra"}


@pytest.mark.parametrize("folder", ["/elsewhere", "sub"])
def test_a_command_in_another_folder_names_it(codex, folder):
    owner = Owner(no())
    asks(codex, COMMAND, a_command(cwd=folder), owner)
    assert owner.asked[0]["folder"] == folder


def test_a_request_without_the_command_takes_that_of_its_item(codex):
    owner = Owner(yes())
    back, _ = asks(codex, COMMAND, a_command(command=None, cwd=None), owner, item("started", command()))
    assert back == {"decision": "accept"}
    assert owner.asked[0]["input"] == {"command": "sleep 300"} and owner.asked[0]["folder"] == "/repo"


ENTRY = {"path": {"type": "path", "path": "/data"}, "access": "write"}


@pytest.mark.parametrize("over", [
    {"command": None}, {"command": ""}, {"command": 5}, {"cwd": None}, {"kind": "writeStdin"}, {"kind": "humanCommand"},
    {"newField": {"wide": True}}, {"availableDecisions": ["acceptForSession", "cancel"]}, {"reason": 5},
    {"additionalPermissions": {"network": None, "fileSystem": None, "camera": True}},
    {"networkApprovalContext": {"host": "example.com"}}, {"networkApprovalContext": {"host": "", "protocol": "https"}},
    {"networkApprovalContext": {"host": "example.com", "protocol": "https", "also": "*"}}, {"itemId": None},
    {"threadId": "th-of-a-helper"}])
def test_a_command_that_is_not_fully_understood_is_a_no_that_says_so(codex, over):
    owner = Owner()
    back, told = asks(codex, COMMAND, a_command(**over), owner)
    assert back == {"decision": "decline"} and not owner.asked
    assert len(told) == 1 and "terminal" in told[0]


def test_the_note_offers_the_terminal(codex):
    async def test():
        async with at_work(codex, Owner()) as chat:
            codex.play({"send": request(77, COMMAND, **a_command(command=None))}, ends())
            return items(await chat.until(TurnEnd))
    [told] = run(test())
    assert told["t"] == "note" and told["offer"] == "terminal"


def test_a_field_that_is_empty_widens_nothing(codex):
    back, _ = asks(codex, COMMAND, a_command(newField=None, additionalPermissions=None), Owner(yes()))
    assert back == {"decision": "accept"}


def test_the_rights_a_command_also_wants_are_shown(codex):
    owner = Owner(yes())
    more = {"network": {"enabled": True}, "fileSystem": {"read": None, "write": ["/data"]}}
    back, _ = asks(codex, COMMAND, a_command(additionalPermissions=more, environmentId="box"), owner)
    assert back == {"decision": "accept"}
    assert owner.asked[0]["input"] == {"command": "touch '/data/a b'", "environment": "box",
                                       "also asks for": {"may write in": ["/data"], "may use the network": True}}
    assert owner.asked[0]["always"] is None


@pytest.mark.parametrize("more", [{"network": {"enabled": True}}, {"fileSystem": {"entries": [
    {"path": {"type": "special", "value": {"kind": "project_roots"}}, "access": "write"}]}}])
@pytest.mark.parametrize("over", [{"cwd": "/elsewhere"}, {"cwd": None}])  # the latter: that of its item, /repo
def test_more_rights_for_a_command_in_another_folder_are_a_no(codex, more, over):
    owner = Owner()
    back, told = asks(codex, COMMAND, a_command(additionalPermissions=more, **over), owner, item("started", command()))
    assert back == {"decision": "decline"} and len(told) == 1 and not owner.asked


@pytest.mark.parametrize("item_known", [True, False])
def test_the_network(codex, item_known):
    owner = Owner(yes())
    params = a_command(networkApprovalContext={"host": "example.com", "protocol": "https"}, command=None, cwd=None)
    before = [item("started", command())] if item_known else []
    back, told = asks(codex, COMMAND, params, owner, *before)
    if not item_known:
        assert back == {"decision": "decline"} and len(told) == 1 and not owner.asked
        return
    [question] = owner.asked
    assert back == {"decision": "accept"}
    assert question["title"] == "Codex wants to reach example.com" and question["always"] is None
    assert question["input"] == {"command": "sleep 300", "host": "example.com", "protocol": "https"}


@pytest.mark.parametrize("words, shown", [
    (["git"], "git"), (["a", "", "b c", "x\ny"], "a '' 'b c' 'x\ny'")])
def test_a_rule_shows_its_words(codex, words, shown):
    owner = Owner(yes(answer="always"))
    offered = {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": words}}
    back, _ = asks(codex, COMMAND, a_command(availableDecisions=["accept", offered],
                                             proposedExecpolicyAmendment=words), owner)
    assert owner.asked[0]["always"]["rules"] == [f"Commands that begin with: {shown}"]
    assert back == {"decision": offered}


def rule(words, **more):
    return {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": words, **more}}


@pytest.mark.parametrize("decisions", [
    None, ["accept"], ["accept", "acceptForSession"], ["accept", rule([])], ["accept", rule(["touch", 5])],
    ["accept", rule("touch")], ["accept", rule(["rm"])], ["accept", rule(["touch", "/data/a b"], all=True)],
    ["accept", {**ALWAYS, "more": 1}], ["accept", ALWAYS, ALWAYS],
    ["accept", {"applyNetworkPolicyAmendment": {"network_policy_amendment": {"host": "*", "action": "allow"}}}]])
def test_always_is_offered_only_as_the_rule_that_is_known(codex, decisions):
    owner = Owner(yes(answer="always"))
    back, _ = asks(codex, COMMAND, a_command(availableDecisions=decisions), owner)
    assert owner.asked[0]["always"] is None and back == {"decision": "decline"}


def test_a_second_approval_of_one_item_is_a_question_of_its_own(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner):
            codex.play({"send": request(77, COMMAND, **a_command())},
                       {"send": request(78, COMMAND, **a_command(approvalId="ap-2", command="/bin/bash -lc 'ls'"))})
            await owner.is_asked(2)
            owner.answers_now(yes(), 1)
            second = await codex.gets(id=78)
            assert not [line for line in codex.received if line.get("id") == 77]
            owner.answers_now(no(), 0)
            return second["result"], (await codex.gets(id=77))["result"]
    assert run(test()) == ({"decision": "accept"}, {"decision": "decline"})
    first, second = owner.asked
    assert first["id"] != second["id"] and second["input"] == {"command": "ls"}


# A no


def test_a_reason_goes_into_the_running_turn(codex):
    back, _ = asks(codex, COMMAND, a_command(), Owner(no("use the name b2")))
    assert back == {"decision": "decline"}
    assert steered(codex) == ["The owner said no to that, with this reason: use the name b2"]
    assert sent(codex, "turn/steer")[0]["expectedTurnId"] == "tu-1"


@pytest.mark.parametrize("kind, unfinished", [
    (COMMAND, command(process=None)), (FILES, file_item())])
@pytest.mark.parametrize("status", ["failed", "declined", None])
def test_what_was_not_allowed_reads_as_denied(codex, kind, unfinished, status):
    params = a_command() if kind == COMMAND else a_change()

    async def test():
        async with at_work(codex, Owner(no())) as chat:
            codex.play(item("started", unfinished), {"send": request(77, kind, **params)})
            await codex.gets(id=77)
            codex.play(*([item("completed", {**unfinished, "status": status})] if status else []), ends())
            return await chat.until(TurnEnd)
    told = run(test())
    last = items(told)[-1]
    assert last["failed"] and last["done"] and last["denied"]
    assert not [event for event in told if isinstance(event, TaskEvent)]  # it never ran


def test_a_command_that_ran_after_all_does_not_read_as_denied(codex):
    async def test():
        async with at_work(codex, Owner(no())) as chat:
            codex.play(item("started", command()), {"send": request(77, COMMAND, **a_command(approvalId="ap-1"))})
            await codex.gets(id=77)
            codex.play(item("completed", command("completed", code=0)), ends())
            return items(await chat.until(TurnEnd))[-1]
    last = run(test())
    assert not last["failed"] and "denied" not in last


# Files


@pytest.mark.parametrize("answer, back", [(yes(), "accept"), (yes(answer="always"), "decline"), (no(), "decline")])
def test_a_file_change(codex, answer, back):
    owner = Owner(answer)
    assert asks(codex, FILES, a_change(), owner, item("started", file_item())) == ({"decision": back}, [])
    [question] = owner.asked
    assert (question["kind"], question["tool"], question["title"]) == ("permission", "Patch", "Codex wants to change files")
    assert question["input"] == CHANGES and question["always"] is None and question["why"] is None


def test_a_folder_for_the_whole_session_is_named(codex):
    owner = Owner(no())
    asks(codex, FILES, a_change(reason="More.", grantRoot="/data"), owner, item("started", file_item()))
    asked = owner.asked[0]
    assert asked["why"] == "More."
    assert asked["input"]["also asks for, until this session ends"] == {"may write in": ["/data"]}


@pytest.mark.parametrize("over", [{"itemId": "exec-9"}, {"grantRoot": 5}, {"grantRoots": ["/"]}])
def test_a_file_change_that_is_not_known_is_a_no(codex, over):
    owner = Owner()
    back, told = asks(codex, FILES, a_change(**over), owner, item("started", file_item()))
    assert back == {"decision": "decline"} and len(told) == 1 and not owner.asked


def test_a_yes_to_a_change_that_became_another_is_a_no(codex):
    owner = Owner()
    other = file_item(diff="@@ -1 +1 @@\n-a\n+b\n")["changes"]

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(item("started", file_item()), {"send": request(77, FILES, **a_change())})
            await owner.is_asked()
            codex.play({"send": note("item/fileChange/patchUpdated", threadId="th-1", itemId="exec-2", changes=other)})
            await chat.until(ItemEvent, 2)
            owner.answers_now(yes())
            return (await codex.gets(id=77))["result"], notes(chat.told)
    back, _ = run(test())
    assert back == {"decision": "decline"}


# Rights


FULL = {"read": ["/r"], "write": ["/w"], "globScanMaxDepth": 3, "entries": [
    ENTRY, {"path": {"type": "glob_pattern", "pattern": "/x/**"}, "access": "deny"},
    {"path": {"type": "special", "value": {"kind": "root"}}, "access": "read"},
    {"path": {"type": "special", "value": {"kind": "project_roots", "subpath": "sub"}}, "access": "write"},
    {"path": {"type": "special", "value": {"kind": "slash_tmp"}}, "access": "write"}]}


@pytest.mark.parametrize("answer", [yes(), no(), yes(answer="always")])
def test_rights(codex, answer):
    owner = Owner(answer)
    back, told = asks(codex, RIGHTS, rights({"enabled": True}, FULL), owner)
    asked = {"network": {"enabled": True}, "fileSystem": FULL} if answer == yes() else {}
    assert back == {"permissions": asked, "scope": "turn"} and told == []
    [question] = owner.asked
    assert question["title"] == "Codex wants more rights until this turn ends" and question["why"] == "To build."
    assert question["kind"] == "permission" and question["always"] is None
    assert question["input"] == {
        "may read in": ["/r", "/ (everything on this computer)"],
        "may write in": ["/w", "/data", "sub, in each folder of this chat", "/tmp"], "may not open": ["/x/**"],
        "depth of the search for patterns": 3, "may use the network": True}


def test_rights_that_are_not_asked_for_are_not_given(codex):
    back, _ = asks(codex, RIGHTS, rights(files={"read": None, "write": ["/w"]}), Owner(yes()))
    assert back == {"permissions": {"fileSystem": {"read": None, "write": ["/w"]}}, "scope": "turn"}


ROOTS = {"entries": [{"path": {"type": "special", "value": {"kind": "project_roots"}}, "access": "write"}]}


@pytest.mark.parametrize("network, files, over", [
    (None, None, {}), ({"enabled": None}, None, {}), ({"enabled": True, "hosts": ["*"]}, None, {}),
    ("all", None, {}), (None, {"write": "/w"}, {}), (None, {"write": ["w"]}, {}), (None, {"write": ["/w"], "exec": True}, {}),
    (None, {"entries": [{**ENTRY, "access": "own"}]}, {}), (None, {"entries": [{**ENTRY, "recursive": True}]}, {}),
    (None, {"entries": [{"path": {"type": "special", "value": {"kind": "unknown", "path": "x"}}, "access": "read"}]}, {}),
    ({"enabled": True}, None, {"cwd": "/elsewhere"}), ({"enabled": True}, None, {"cwd": "sub"}),
    ({"enabled": True}, None, {"cwd": None}), (None, ROOTS, {"cwd": "/elsewhere"}),
    ({"enabled": True}, None, {"scope": "session"}), ({"enabled": True}, None, {"permissions": None})])
def test_rights_that_are_not_understood_are_a_no(codex, network, files, over):
    owner = Owner()
    back, told = asks(codex, RIGHTS, rights(network, files, **over), owner)
    assert back == {"permissions": {}, "scope": "turn"} and len(told) == 1 and not owner.asked


# Tools of servers


@pytest.mark.parametrize("answer, back", [
    (yes(), {"action": "accept", "content": {}}), (no(), {"action": "decline", "content": None}),
    (yes(answer="always"), {"action": "decline", "content": None})])
def test_a_servers_tool(codex, answer, back):
    owner = Owner(answer)
    assert asks(codex, SERVER, a_tool(), owner) == (back, [])
    [question] = owner.asked
    assert (question["kind"], question["tool"], question["input"]) == ("permission", "mcp__notes__send", {"to": "all"})
    assert question["title"] == "Codex wants to use send of notes" and question["always"] is None
    assert question["why"] == 'Allow the notes MCP server to run tool "send"?'


def test_a_tool_without_its_input_takes_that_of_its_item(codex):
    owner = Owner(yes())
    call = {"type": "mcpToolCall", "id": "exec-3", "server": "notes", "tool": "send", "status": "inProgress",
            "arguments": {"to": "me"}}
    back, _ = asks(codex, SERVER, a_tool(params=None), owner, item("started", call))
    assert back["action"] == "accept" and owner.asked[0]["input"] == {"to": "me"}


def test_a_tool_does_not_take_the_input_of_another_server_that_is_shown_alike(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            call = {"type": "mcpToolCall", "id": "exec-3", "server": "eyeball_00000000", "tool": "send",
                    "status": "inProgress", "arguments": {"to": "me"}}
            codex.play(item("started", call),
                       {"send": request(77, SERVER, **a_tool(chat.agent._tool_name, params=None))})
            return (await codex.gets(id=77))["result"]
    assert run(test())["action"] == "decline" and not owner.asked


@pytest.mark.parametrize("over", [
    {"_meta": None}, {"_meta": {"codex_approval_kind": "other"}}, {"mode": "url", "url": "https://example.com"},
    {"meta": {"tool_name": None}}, {"params": None}, {"meta": {"grants": "all"}}, {"wide": True},
    {"requestedSchema": {"type": "object", "properties": {"password": {"type": "string"}}}}])
def test_anything_else_that_a_server_wants_is_a_no(codex, over):
    owner = Owner()
    back, told = asks(codex, SERVER, a_tool(**over), owner)
    assert back == {"action": "decline", "content": None} and not owner.asked
    assert len(told) == 1 and "terminal" in told[0]


@pytest.mark.parametrize("tool, params", [("open_interactive_command", {"command": "sudo true"}),
                                          ("get_interactive_command", {"handoff_id": "h"})])
def test_eyeballs_own_terminal_tools_are_not_asked_about(codex, tool, params):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play({"send": request(77, SERVER, **a_tool(chat.agent._tool_name, tool, params))})
            return (await codex.gets(id=77))["result"]
    assert run(test()) == {"action": "accept", "content": {}} and not owner.asked


def test_eyeballs_other_tools_are_asked_about(codex):
    owner = Owner(yes())

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play({"send": request(77, SERVER, **a_tool(chat.agent._tool_name, "create_eyeball"))})
            return (await codex.gets(id=77))["result"]
    assert run(test())["action"] == "accept"
    [question] = owner.asked
    assert question["tool"] == "mcp__eyeball__create_eyeball" and question["why"] is None
    assert question["title"] == "Codex wants to use create_eyeball of Eyeball"


@pytest.mark.parametrize("server", ["eyeball", "eyeball_00000000", "EyeBall", "eye-ball", "eyebail", "\u0435yeball",
                                    "eyeba11_12345678"])
def test_our_tool_name_on_another_server_is_asked(codex, server):
    owner = Owner(no())
    back, _ = asks(codex, SERVER, a_tool(server, "open_interactive_command"), owner)
    assert back["action"] == "decline"
    [question] = owner.asked
    assert question["tool"] == f"mcp__{server}__open_interactive_command"
    assert question["why"].endswith("This server is not Eyeball's own.")


# Choices in a request


@pytest.mark.parametrize("answer, back", [
    (yes(answers={TEA["question"]: "Coffee"}), {"drink": {"answers": ["Coffee"]}}), (no(), {}),
    (yes(), {}), (yes(answers={"another": "x"}), {})])
def test_a_choice(codex, answer, back):
    owner = Owner(answer)
    assert asks(codex, INPUT, an_input(), owner) == ({"answers": back}, [])
    [question] = owner.asked
    assert (question["kind"], question["title"]) == ("choice", "Codex has a question")
    assert question["input"] == {"questions": [TEA_CARD]}


def test_two_questions_with_one_text_do_not_mix(codex):
    owner = Owner(yes(answers={"1. Which?": "a", "2. Which?": "b", "3. Else?": "c"}))
    questions = [{**TEA, "id": id, "question": text, "options": None}
                 for id, text in (("x", "Which?"), ("y", "Which?"), ("z", "Else?"))]
    back, _ = asks(codex, INPUT, an_input(*questions), owner)
    assert back == {"answers": {"x": {"answers": ["a"]}, "y": {"answers": ["b"]}, "z": {"answers": ["c"]}}}
    assert owner.asked[0]["input"]["questions"][0] == {"question": "1. Which?", "header": "Drink", "multiSelect": False}


@pytest.mark.parametrize("questions, over", [
    ([{**TEA, "isSecret": True}], {}), ([TEA, {**TEA, "id": "b", "isSecret": True}], {}), ([TEA, TEA], {}),
    ([{**TEA, "options": [TEA["options"][0], {**TEA["options"][0], "description": "Another."}]}], {}),
    ([{**TEA, "question": None}], {}), ([{**TEA, "options": ["Tea"]}], {}), ([{**TEA, "sendTo": "x"}], {}),
    ([TEA], {"sharedWith": "all"})])
def test_a_choice_that_cannot_be_put_is_not_answered(codex, questions, over):
    owner = Owner()
    back, told = asks(codex, INPUT, an_input(*questions, **over), owner)
    assert back == {"answers": {}} and len(told) == 1 and not owner.asked


# Whatever happens, nobody has said yes


ROWS = [(COMMAND, a_command, {"decision": "decline"}), (FILES, a_change, {"decision": "decline"}),
        (RIGHTS, lambda: rights({"enabled": True}), {"permissions": {}, "scope": "turn"}),
        (SERVER, a_tool, {"action": "decline", "content": None}), (INPUT, an_input, {"answers": {}})]


@pytest.mark.parametrize("answer", [STOPPED, {**STOPPED, "reason": NOBODY_ANSWERED_AT_END}, RuntimeError("no"),
                                    asyncio.CancelledError(), None])
@pytest.mark.parametrize("method, params, back", ROWS)
def test_nobody_answered_is_a_no(codex, method, params, back, answer):
    owner = Owner(answer)
    answered, _ = asks(codex, method, params(), owner, item("started", file_item()))
    assert answered == back and len(owner.asked) == 1
    assert not steered(codex)  # those are not the owner's words


@pytest.mark.parametrize("method, params, back", ROWS)
def test_serverRequest_resolved_closes_the_question(codex, method, params, back):
    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await codex.gets("turn/start")
            codex.play(item("started", file_item()), {"send": request(77, method, **params())})
            await becomes(chat, "asking")
            codex.play({"send": note("serverRequest/resolved", threadId="th-1", requestId=77)})
            await becomes(chat, "working")
            return chat.snapshot()["items"][-1]
    shown = run(test())
    assert shown["question"]["state"] == "gone" and shown["question"]["answer"] is None
    assert not [line for line in codex.received if line.get("id") == 77]


def test_codex_that_ends_during_an_approval_allows_nothing(codex):
    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await codex.gets("turn/start")
            codex.play(item("started", command()), {"send": request(77, COMMAND, **a_command())})
            await becomes(chat, "asking")
            codex.play({"exit": 3})
            await becomes(chat, "ended")
            return chat.snapshot()["items"]
    [question] = [each["question"] for each in run(test()) if each["t"] == "question"]
    assert question["state"] == "gone"
    assert not [line for line in codex.received if line.get("id") == 77]


def test_a_card_comes_after_what_was_told_before_it(codex):
    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await codex.gets("turn/start")
            codex.play({"raw": "\n".join(json.dumps(action["send"]) for action in [
                item("completed", message("I will ask.")), item("started", command()),
                {"send": request(77, COMMAND, **a_command())}])})
            await becomes(chat, "asking")
            return [each["t"] for each in chat.snapshot()["items"]]
    assert run(test()) == ["user", "reply", "action", "question"]


def test_stop_with_an_open_approval_says_no_first(codex):
    async def test():
        async with chatting(codex) as chat:
            await chat.send("hi")
            await codex.gets("turn/start")
            codex.play(item("started", command(process=None)), {"send": request(77, COMMAND, **a_command())})
            await becomes(chat, "asking")
            await chat.stop()
            await becomes(chat, "idle")
            return chat.state(), chat.snapshot()["items"]
    state, shown = run(test())
    order = [line.get("method", line.get("id")) for line in codex.received]
    assert order[-2:] == [77, "turn/interrupt"] and not steered(codex)
    assert [each.get("denied") for each in shown if each["t"] == "action"] == [True]


# Choices in a message


def test_an_answer_goes_into_the_turn_that_waits_for_it(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(item("started", asking()), item("completed", asking()))
            await owner.is_asked()
            owner.answers_now(yes(answers={"Tea or coffee?": "Coffee"}))
            await codex.gets("turn/steer")
            codex.play(ends())
            return await chat.until(TurnEnd)
    told = run(test())
    assert steered(codex) == ["Coffee"] and len(started(codex)) == 1 and items(told) == []
    assert owner.asked[0]["kind"] == "choice" and owner.asked[0]["title"] == "Codex has a question"
    assert owner.asked[0]["input"] == {"questions": [{
        "question": "Tea or coffee?", "multiSelect": False,
        "options": [{"label": "Tea"}, {"label": "Coffee"}]}]}


@pytest.fixture
def two_turns(codex):
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends(id="tu-2"))
    return codex


async def left_open(codex, chat, owner, *played):
    """Codex's turn ends with a card open."""
    codex.play(*played, ends())
    await owner.is_asked()
    await until(lambda: chat.agent._turn is None)
    await asyncio.sleep(0.05)
    assert TurnEnd("th-1", False) not in chat.told


def test_an_answer_after_the_turn_begins_the_next(two_turns):
    owner = Owner()

    async def test():
        async with at_work(two_turns, owner) as chat:
            await left_open(two_turns, chat, owner, item("completed", asking(("Tea?", ["Yes", "No"]), ("Milk?", None))))
            owner.answers_now(yes(answers={"Tea?": "Yes", "Milk?": "a drop"}))
            return await chat.until(TurnEnd)
    told = run(test())
    assert started(two_turns) == ["hi", "Tea?\nYes\n\nMilk?\na drop"] and not steered(two_turns)
    assert [event for event in told if isinstance(event, (TurnStart, TurnEnd))] == [
        TurnStart(), TurnStart(), TurnEnd("th-1", False)]


def test_a_no_after_the_turn_just_ends_it(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            await left_open(codex, chat, owner, item("completed", asking()))
            owner.answers_now(no())
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", False) and started(codex) == ["hi"]


def test_a_no_with_a_reason_after_the_turn_is_a_message(two_turns):
    owner = Owner()

    async def test():
        async with at_work(two_turns, owner) as chat:
            await left_open(two_turns, chat, owner, item("completed", asking()))
            owner.answers_now(no("Water."))
            await chat.until(TurnEnd)
    run(test())
    assert started(two_turns) == ["hi", "Water."]


def test_an_answer_as_the_turn_ends_is_not_lost(two_turns):
    two_turns.on("turn/steer", ends(), {"error": {"code": -32600, "message": "no active turn"}})
    owner = Owner(yes(answers={"Tea or coffee?": "Coffee"}))

    async def test():
        async with at_work(two_turns, owner) as chat:
            two_turns.play(item("completed", asking()))
            return await chat.until(TurnEnd)
    told = run(test())
    assert started(two_turns) == ["hi", "Coffee"]
    assert [type(event) for event in told if isinstance(event, (TurnStart, TurnEnd))] == [TurnStart, TurnStart, TurnEnd]


def test_an_answer_that_cannot_be_sent_is_told_and_ends_the_turn(codex):
    codex.then("turn/start", {"error": {"code": 1, "message": "no"}})
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            await left_open(codex, chat, owner, item("completed", asking()))
            owner.answers_now(yes(answers={"Tea or coffee?": "Coffee"}))
            return await chat.until(TurnEnd)
    told = run(test())
    assert notes(told) == ["Your answer did not reach Codex. Write it as a message."]
    assert told[-1] == TurnEnd("th-1", False)


def at_once(*played):
    """All of these lines in one piece, so that nothing else happens between them."""
    return {"raw": "\n".join(json.dumps(each["send"]) for each in played)}


@pytest.mark.parametrize("again, by_message, closes", [
    ("Tea or coffee? ", True, True), ("Which file?", True, False), ("Tea or coffee? ", False, True),
    ("Which file?", False, True)])
def test_a_newer_question_closes_the_older_card(codex, again, by_message, closes):
    owner = Owner()

    async def test():
        async with at_work(codex, owner):
            codex.play(item("completed", asking()))
            await owner.is_asked()
            codex.play(item("completed", asking((again, None), id="call-2")) if by_message else
                       {"send": request(77, INPUT, **an_input({**TEA, "question": again}))})
            await owner.is_asked(2)
            await asyncio.sleep(0.02)
            return [question["id"] for question in owner.taken_back]
    assert run(test()) == ([owner.asked[0]["id"]] if closes else [])


def test_a_request_closes_all_older_choices_of_its_turn_and_nothing_else(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner):
            codex.play({"send": request(76, COMMAND, **a_command())}, item("completed", asking(("One?", None))),
                       item("completed", asking(("Two?", None), id="call-2")))
            await owner.is_asked(3)
            codex.play({"send": request(77, INPUT, **an_input())})
            await owner.is_asked(4)
            await until(lambda: len(owner.taken_back) == 2)
            await asyncio.sleep(0.02)
            return [question["kind"] for question in owner.taken_back]
    assert run(test()) == ["choice", "choice"]


def test_a_request_of_a_later_turn_leaves_the_choice_of_an_earlier_one(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            await left_open(codex, chat, owner, item("completed", asking()))
            codex.play(begins("tu-own"), {"send": request(77, INPUT, **an_input({**TEA, "question": "Which file?"}))})
            await owner.is_asked(2)
            await asyncio.sleep(0.02)
            return list(owner.taken_back)
    assert run(test()) == []


def test_the_turns_end_comes_after_the_same_question_twice_at_once(codex):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(at_once(item("completed", asking()), item("completed", asking(id="call-2")), ends()))
            await owner.is_asked()
            await asyncio.sleep(0.02)
            assert TurnEnd("th-1", False) not in chat.told
            owner.answers_now(no())
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", False)
    assert len(owner.asked) == 1 and not owner.taken_back


@pytest.mark.parametrize("by_message", [True, False])
def test_an_answer_just_given_goes_out_although_a_newer_question_comes(codex, by_message):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(item("completed", asking()))
            await owner.is_asked()
            owner.answers_now(yes(answers={"Tea or coffee?": "Coffee"}))
            if by_message:
                chat.agent._on_note("item/completed", item("completed", asking(id="call-2"))["send"]["params"])
            else:  # begun at once, as CodexServer does
                task = asyncio.Task(chat.agent._on_request(INPUT, an_input()), loop=asyncio.get_running_loop(),
                                    eager_start=True)
            await codex.gets("turn/steer")
            await owner.is_asked(2)
            if not by_message:
                task.cancel()
    run(test())
    assert steered(codex) == ["Coffee"]


@pytest.mark.parametrize("odd", [{"title": 5}, "Tea?", {"title": "Tea?", "options": [5]},
                                 {"title": "Tea?", "options": ["Yes", "Yes "]}])
def test_questions_that_cannot_be_read_are_a_reply(codex, odd):
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play(item("completed", {**asking(), "questions": [odd]}), ends())
            return items(await chat.until(TurnEnd))
    [shown] = run(test())
    assert shown["t"] == "reply" and shown["text"] == "Tea or coffee?\n- Tea\n- Coffee" and not owner.asked


def test_what_else_a_message_with_questions_says_is_shown(codex):
    async def test():
        async with at_work(codex, Owner()) as chat:
            codex.play(item("completed", asking(text="The tests pass now.\nTea or coffee?\n- Tea\n- Coffee")))
            await chat.until(ItemEvent)
            return items(chat.told)
    assert [each["text"] for each in run(test())] == ["The tests pass now.\nTea or coffee?\n- Tea\n- Coffee"]


# Plans


@pytest.fixture
def planning(codex):
    codex.on("thread/start", thread_answer(sandbox=READ))
    codex.then("turn/start", {"result": {"turn": turn(id="tu-2")}}, begins("tu-2"), ends(id="tu-2"))
    return codex


def modes(codex):
    return [(params["sandboxPolicy"]["type"], params["collaborationMode"]["mode"])
            for params in sent(codex, "turn/start")]


def test_a_yes_to_a_plan_begins_it(planning):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("started", a_plan("")), item("completed", a_plan()))
            owner.answers_now(yes())
            return await chat.until(TurnEnd)
    told = run(test())
    [question] = owner.asked
    assert (question["kind"], question["title"]) == ("plan", "Codex has made a plan")
    assert question["input"] == {"plan": "## Do it\n"} and question["mode_after"] == "workspace"
    assert started(planning) == ["hi", "Implement the plan."]
    assert modes(planning) == [("readOnly", "plan"), ("workspaceWrite", "default")]
    assert ModeEvent("workspace") in told and items(told) == []
    assert [type(event) for event in told if isinstance(event, (TurnStart, TurnEnd))] == [TurnStart, TurnStart, TurnEnd]


def test_an_owner_who_chose_reads_only_before_the_plan_gets_that_mode_after_it(planning):
    owner = Owner()

    async def test():
        async with running(planning, "read-only", ask=owner) as chat:
            await chat.agent.set_mode("plan")
            await chat.agent.send("hi")
            await left_open(planning, chat, owner, item("completed", a_plan()))
            owner.answers_now(yes())
            await chat.until(TurnEnd)
    run(test())
    assert owner.asked[0]["mode_after"] == "read-only"
    assert modes(planning)[1] == ("readOnly", "default")


def test_a_mode_picked_while_the_plan_is_open_is_the_one_after_it(planning):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("completed", a_plan()))
            await chat.agent.set_mode("read-only")
            await chat.until(PlanModeEvent(owner.asked[0]["id"], "read-only"))
            owner.answers_now(yes())
            await chat.until(TurnEnd)
    run(test())
    assert modes(planning)[1] == ("readOnly", "default")


@pytest.mark.parametrize("reason", ["Shorter.", None])
def test_a_no_to_a_plan(planning, reason):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("completed", a_plan()))
            owner.answers_now(no(reason))
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", False)
    assert started(planning) == (["hi", "Shorter."] if reason else ["hi"])
    assert set(modes(planning)) == {("readOnly", "plan")}


def test_a_plan_that_could_not_be_begun_goes_back_to_planning(codex):
    codex.on("thread/start", thread_answer(sandbox=READ))
    codex.then("turn/start", {"error": {"code": 1, "message": "no"}})
    owner = Owner()

    async def test():
        async with at_work(codex, owner, "plan") as chat:
            await left_open(codex, chat, owner, item("completed", a_plan()))
            owner.answers_now(yes())
            return await chat.until(TurnEnd)
    told = run(test())
    assert [event for event in told if isinstance(event, ModeEvent)] == [ModeEvent("workspace"), ModeEvent("plan")]
    assert len(notes(told)) == 1


@pytest.mark.parametrize("status", ["failed", "interrupted"])
def test_the_plan_of_a_turn_that_did_not_end_well_is_only_shown(planning, status):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            planning.play(item("completed", a_plan()), ends(status))
            return await chat.until(TurnEnd)
    told = run(test())
    assert {"id": "plan-1", "t": "reply", "text": "## Do it\n", "done": True} in items(told) and not owner.asked


def test_a_plan_waits_for_a_turn_that_codex_began_itself(planning):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("completed", a_plan()))
            planning.play(begins("tu-own"))
            await chat.until(TurnStart, 2)
            owner.answers_now(yes())
            await asyncio.sleep(0.05)
            assert started(planning) == ["hi"]
            planning.play(ends(id="tu-own"))
            return await chat.until(TurnEnd)
    told = run(test())
    assert started(planning) == ["hi", "Implement the plan."]
    assert [type(event) for event in told if isinstance(event, (TurnStart, TurnEnd))] == [TurnStart] * 3 + [TurnEnd]


@pytest.mark.parametrize("open_card", [a_plan(), asking()])
def test_stop_with_an_open_plan_gives_the_turns_end(planning, open_card):
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("completed", open_card))
            await chat.agent.stop()
            return await chat.until(TurnEnd)
    assert run(test())[-1] == TurnEnd("th-1", True)
    assert len(owner.taken_back) == 1 and started(planning) == ["hi"] and not sent(planning, "turn/interrupt")


def test_stop_as_an_answer_begins_a_turn_ends_that(planning):
    planning._rules["turn/start"][1] = ()  # no answer yet
    planning._save()
    owner = Owner()

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            await left_open(planning, chat, owner, item("completed", a_plan()))
            owner.answers_now(yes())
            await planning.gets("turn/start", times=2)
            stopping = asyncio.create_task(chat.agent.stop())
            await asyncio.sleep(0.05)
            planning.play({"result": {"turn": turn(id="tu-2")}, "to": "turn/start"}, begins("tu-2"))
            await planning.gets("turn/interrupt")
            planning.play(ends("interrupted", id="tu-2"))
            await stopping
            return await chat.until(TurnEnd)
    planning.on("turn/interrupt", {"result": {}})
    assert run(test())[-1] == TurnEnd("th-1", True)
    assert sent(planning, "turn/interrupt") == [{"threadId": "th-1", "turnId": "tu-2"}]


def test_a_chat_asks_until_the_plan_is_answered(planning):
    async def test():
        async with chatting(planning) as chat:
            await chat.set_mode("plan")
            await chat.send("hi")
            await planning.gets("turn/start")
            planning.play(item("completed", a_plan()), ends())
            await becomes(chat, "asking")
            await chat.send("and this")
            question = chat.snapshot()["items"][-1]["question"]
            chat.answer(question["id"], yes())
            await planning.gets("turn/start", times=2)
            await planning.gets("turn/start", times=3)
            return chat.state()["mode"]
    planning.on("thread/start", thread_answer())
    assert run(test()) == "workspace"
    assert started(planning) == ["hi", "Implement the plan.", "and this"]


@pytest.mark.parametrize("card", [a_plan(), asking()])
def test_stop_in_a_chat_with_a_card_after_the_turn(planning, card):
    planning.on("thread/start", thread_answer())

    async def test():
        async with chatting(planning) as chat:
            await chat.send("hi")
            await planning.gets("turn/start")
            planning.play(item("completed", card), ends())
            await becomes(chat, "asking")
            await asyncio.sleep(0.05)
            await chat.stop()
            await becomes(chat, "idle")
            return chat.snapshot()["items"][-1]["question"]["state"]
    assert run(test()) == "gone"
    assert started(planning) == ["hi"] and not sent(planning, "turn/interrupt")


def test_results_wait_while_a_plan_is_open(planning, monkeypatch):
    monkeypatch.setattr(codex_module, "_OWNER_FIRST_SECONDS", 0.02)
    planning.on("turn/steer", {"error": {"code": 1, "message": "not now"}})
    results, owner = ["[eyeball] It is done."], Owner()

    async def test():
        async with at_work(planning, owner, "plan", extra_context=lambda: results.pop() if results else None) as chat:
            planning.play(item("completed", command("completed", code=0)))
            await planning.gets("turn/steer")
            await left_open(planning, chat, owner, item("completed", a_plan()))
            await asyncio.sleep(0.1)
            assert started(planning) == ["hi"]
            owner.answers_now(no())
            await planning.gets("turn/start", times=2)
    run(test())
    assert started(planning) == ["hi", "[eyeball] It is done."]


@pytest.mark.parametrize("answer", [STOPPED, {**STOPPED, "reason": NOBODY_ANSWERED_AT_END}, RuntimeError("no"),
                                    asyncio.CancelledError(), yes(answer="odd")])
@pytest.mark.parametrize("card", [a_plan(), asking()])
def test_nobody_answered_begins_nothing(planning, card, answer):
    owner = Owner(answer)

    async def test():
        async with at_work(planning, owner, "plan") as chat:
            planning.play(item("completed", card), ends())
            told = await chat.until(TurnEnd)
            await asyncio.sleep(0.05)
            return told
    told = run(test())
    assert len(owner.asked) == 1 and started(planning) == ["hi"] and not steered(planning)
    assert not [event for event in told if isinstance(event, ModeEvent)]


def test_a_command_whose_question_was_taken_back_is_no_background_work(codex):
    async def test():
        async with at_work(codex, Owner()) as chat:
            codex.play(item("started", command(process=None)), {"send": request(77, COMMAND, **a_command())})
            await until(lambda: chat.agent._ask.asked)
            codex.play(ends("interrupted"), {"send": note("serverRequest/resolved", threadId="th-1", requestId=77)})
            await chat.until(TaskEvent("exec-1", "sleep 300", False))
            return chat.agent._commands
    assert run(test()) == {}


def test_nothing_that_is_asked_is_logged(codex, caplog):
    caplog.set_level(logging.DEBUG)
    codex.on("turn/steer", {"error": {"code": 1, "message": SECRET}})
    owner = Owner(RuntimeError(SECRET), no(SECRET), yes(answers={SECRET: SECRET}))

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play({"send": request(77, COMMAND, **a_command(reason=SECRET))})
            await codex.gets(id=77)
            codex.play({"send": request(78, COMMAND, **a_command(command=SECRET))},
                       {"send": request(79, COMMAND, **a_command(**{SECRET: SECRET}))})
            await codex.gets(id=79)
            codex.play(item("completed", asking((SECRET, None))))
            await codex.gets("turn/steer", times=2)
            codex.play(ends())
            await chat.until(TurnEnd)
    run(test())
    assert caplog.records and SECRET not in caplog.text


def test_a_yes_after_another_session_began_is_a_no(codex):
    codex.then("thread/start", thread_answer("th-2"))
    owner = Owner()

    async def test():
        async with at_work(codex, owner) as chat:
            codex.play({"send": request(77, COMMAND, **a_command())}, item("completed", asking()))
            await owner.is_asked(2)
            await chat.agent.send("/clear")
            owner.answers_now(yes(), 0)
            await chat.until(TurnEnd)
            return (await codex.gets(id=77))["result"], len(owner.taken_back)
    assert run(test()) == ({"decision": "decline"}, 1)


def test_the_owners_yes_reaches_only_the_card_it_was_given_to(codex):
    """Through the chat, with two cards open at once, one that Codex takes back and one that it ends with."""
    def wants(id, text):
        return {"send": request(id, COMMAND, **a_command(itemId=f"exec-{id}", command=f"/bin/bash -lc '{text}'"))}

    def answers():
        return [line for line in codex.received if "method" not in line]

    async def test():
        async with chatting(codex) as chat:
            def cards():
                return [each["question"] for each in chat.snapshot()["items"] if each["t"] == "question"]

            async def refused(place):
                with pytest.raises(Conflict):
                    chat.answer(cards()[place]["id"], {"answer": "allow"})
                await asyncio.sleep(0.05)

            await chat.send("hi")
            await codex.gets("turn/start")
            codex.play(wants(7, "touch a"), wants(8, "touch b"))
            await until(lambda: len(cards()) == 2)
            assert [card["input"] for card in cards()] == [{"command": "touch a"}, {"command": "touch b"}]
            chat.answer(cards()[1]["id"], {"answer": "allow"})
            await codex.gets(id=8)
            await refused(1)
            yes_to_second = [{"id": 8, "result": {"decision": "accept"}}]
            assert answers() == yes_to_second and [card["state"] for card in cards()] == ["open", "answered"]

            codex.play({"send": note("serverRequest/resolved", threadId="th-1", requestId=7)})
            await until(lambda: cards()[0]["state"] == "gone")
            await refused(0)
            assert answers() == yes_to_second

            codex.play(wants(9, "touch c"))
            await until(lambda: len(cards()) == 3)
            codex.play({"exit": 3})
            await becomes(chat, "ended")
            await refused(2)
            assert answers() == yes_to_second and cards()[2]["state"] == "gone"
    run(test())
