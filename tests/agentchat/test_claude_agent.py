"""ClaudeAgent against a scripted SDK client: what it starts, what it lets Claude do, what it reports."""

import asyncio
import threading
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    CLIConnectionError,
    CLIJSONDecodeError,
    CLINotFoundError,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ProcessError,
    ResultError,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import PermissionRuleValue

from eyeball import chat_hook
from eyeball.agentchat import claude
from eyeball.agentchat.claude import MODES, ClaudeAgent, chat_env
from eyeball.agentchat.model import Ended, FolderUnsure, ItemEvent, ModeEvent, PieceEvent, PlanModeEvent, SessionEvent, TurnEnd
from eyeball.errors import EyeballError, ValidationError

from .fake_sdk import NEVER, FakeClient, mode_status, result, server_info

BASH = {"command": "npm run build", "description": "Build"}
TEA = {"questions": [{"question": "Tea or coffee?", "header": "Drink", "multiSelect": False,
                      "options": [{"label": "Tea", "description": ""}, {"label": "Coffee", "description": ""}]}]}
PLAN = {"plan": "1. Do it."}
RULE = PermissionUpdate(type="addRules", behavior="allow", destination="localSettings",
                        rules=[PermissionRuleValue("Bash", "npm run build:*")])
SET_MODE = PermissionUpdate(type="setMode", mode="acceptEdits", destination="session")


class Owner:
    """Answers every question the same way, and keeps the questions."""

    def __init__(self, answer=None):
        self.answer = answer
        self.questions: list[dict] = []

    async def __call__(self, question: dict):
        self.questions.append(question)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def allow(**more):
    return {"answer": "allow", "reason": None, "answers": None, **more}


def make(client, ask=None, extra_context=lambda: None, **changes):
    return ClaudeAgent(**{"cli": "/bin/claude", "cwd": Path("/repo"), "resume": None, "env": {"A": "b"},
                          "ask": ask or Owner(), "extra_context": extra_context,
                          "client_factory": client.connect_with, **changes})


@asynccontextmanager
async def running(client, ask=None, **changes):
    agent = make(client, ask, **changes)
    agent.info = await agent.start()
    try:
        yield agent
    finally:
        await agent.close()


async def next_events(agent, count):
    """Without the session's name, which test_claude_items.py is about."""
    events = (event async for event in agent.events() if not isinstance(event, SessionEvent))
    return [await asyncio.wait_for(anext(events), 2) for _ in range(count)]


async def rest(agent):
    return [event async for event in agent.events()]


def answered(owner, tool, input, client=None, **context):
    """The agent's result for one request, and the question the owner saw."""
    async def run():
        fake = client or FakeClient()
        async with running(fake, owner):
            return await fake.ask(tool, input, **context)
    outcome = asyncio.run(run())
    return outcome, owner.questions[0] if owner.questions else None


# Starting


def test_it_starts_the_installed_claude_with_the_persons_own_settings():
    async def run():
        client = FakeClient()
        async with running(client, resume="s1"):
            return client.options
    options = asyncio.run(run())
    assert options.cli_path == "/bin/claude"
    assert options.cwd == Path("/repo")
    assert options.resume == "s1"
    assert options.env == {"A": "b"}
    assert options.include_partial_messages is True
    assert options.setting_sources == ["user", "project", "local"]
    assert options.system_prompt == {"type": "preset", "preset": "claude_code"}
    assert options.ask_when_auto_mode_cannot_check is True
    assert options.permission_mode is None and options.allowed_tools == []


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk", "somethingNew", None])
def test_a_bypass_mode_from_the_settings_is_taken_back_before_the_first_message(mode):
    async def run():
        client = FakeClient(server_info(current_permission_mode=mode))
        agent = make(client)
        info = await agent.start()
        await agent.send("hi")
        await agent.close()
        return info, client.calls
    info, calls = asyncio.run(run())
    assert info.mode == "default"
    assert calls[:3] == [("connect",), ("set_permission_mode", "default"), ("query", "hi")]


@pytest.mark.parametrize("answer", [None, {"mode": "bypassPermissions"}, Exception("refused")])
def test_a_bypass_mode_that_stays_ends_the_start(answer):
    async def run():
        client = FakeClient(server_info(current_permission_mode="bypassPermissions"))
        client.mode_answers = [answer]
        with pytest.raises(Exception):
            await make(client).start()
        return client.calls
    assert asyncio.run(run())[-1] == ("disconnect",)


@pytest.mark.parametrize("mode", MODES)
def test_an_allowed_mode_from_the_settings_is_kept(mode):
    async def run():
        client = FakeClient(server_info(current_permission_mode=mode))
        agent = make(client)
        info = await agent.start()
        calls = list(client.calls)
        await agent.close()
        return info, calls
    info, calls = asyncio.run(run())
    assert info.mode == mode
    assert calls == [("connect",)]


def started_with(mode, model=None, client=None):
    """What start() returns, what Claude was asked for, and the mode a plan would then go back to."""
    client = client or FakeClient(server_info(current_permission_mode="auto"))

    async def run():
        agent = make(client)
        info = await agent.start(mode, model)
        calls = client.calls[1:]
        await agent.close()
        return info, calls, agent._mode_after_plan
    return asyncio.run(run())


def test_a_resumed_chat_starts_with_its_model_and_then_its_mode():
    info, calls, _ = started_with("default", "opus")
    assert (info.mode, info.model, info.notes) == ("default", "opus", [])
    assert calls == [("set_model", "opus"), ("set_permission_mode", "default")]  # the model may change the mode


@pytest.mark.parametrize("answers", [[Exception("refused")], [None], [{"mode": "acceptEdits"}],
                                     [{"mode": "bypassPermissions"}]])
def test_a_mode_that_cannot_be_set_again_leaves_the_chat_asking_first(answers):
    client = FakeClient(server_info(current_permission_mode="acceptEdits"))
    client.mode_answers = answers
    info, calls, _ = started_with("auto", client=client)
    assert info.mode == "default" and calls[-1] == ("set_permission_mode", "default")
    assert info.notes == ['This chat was in "Automatic", which could not be set again. It is now in "Asks first".']


def test_modes_that_nobody_chose_are_marked_as_fallback():
    async def run():
        client = FakeClient(server_info(current_permission_mode="acceptEdits"))
        client.mode_answers = [Exception("refused")]
        agent = make(client)
        await agent.start("auto", None)
        seen = await next_events(agent, 1)
        assert await agent.set_mode("acceptEdits") == "acceptEdits"
        client.play(mode_status("bypassPermissions"))
        seen += await next_events(agent, 2)
        await agent.close()
        return seen
    assert asyncio.run(run()) == [
        ModeEvent("default", fallback=True), ModeEvent("acceptEdits"), ModeEvent("default", fallback=True)]


def test_where_a_plan_that_was_not_approved_leads_is_no_fallback():
    """Else the chat would be resumed in the mode after the plan, though the plan was not approved."""
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            await agent.set_mode("acceptEdits")
            client.mode_answers = [Exception("refused"), {"mode": "default"}]
            await agent._plan_again("why")
            return await next_events(agent, 2)
    assert asyncio.run(run()) == [ModeEvent("acceptEdits"), ModeEvent("default")]


def test_a_mode_that_comes_with_the_model_at_a_resume_is_no_choice_either():
    async def run():
        client = FakeClient(server_info(current_permission_mode="auto"))
        client.model_set = lambda: client.play(mode_status("default"))  # that model has no "auto"
        client.mode_answers = [Exception("refused")]
        agent = make(client)
        await agent.start("auto", "opus")
        await asyncio.sleep(0.01)
        seen = await next_events(agent, 1)
        await agent.close()
        return seen
    assert asyncio.run(run()) == [ModeEvent("default", fallback=True)]


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk", "somethingNew", ""])
def test_a_mode_that_asks_nothing_is_never_set_again(mode):
    info, calls, _ = started_with(mode)
    assert info.mode == "default" and calls == [("set_permission_mode", "default")]
    assert info.notes == ['The mode this chat had is not known. It is now in "Asks first".']


def test_a_start_whose_mode_cannot_be_made_safe_fails(monkeypatch):
    monkeypatch.setattr(claude, "_TAKE_BACK_SECONDS", 0.05)
    client = FakeClient(server_info(current_permission_mode="auto"))
    client.mode_answers = [NEVER, NEVER]
    with pytest.raises(EyeballError):
        started_with("default", client=client)
    assert ("disconnect",) in client.calls and not client.running


def test_a_model_that_cannot_be_set_again_is_told():
    client = FakeClient()
    client.model_error = Exception("refused")
    says = ['The model "opus" could not be set again. This chat uses the one from your settings.']
    info, _, _ = started_with("default", "opus", client)
    assert (info.model, info.notes) == (None, says)
    info, calls, _ = started_with("default", "gone")  # one that Claude does not name any more
    assert info.notes == [says[0].replace("opus", "gone")] and ("set_model", "gone") not in calls


def test_a_plan_of_a_resumed_chat_never_goes_back_to_a_mode_from_the_settings():
    assert started_with("plan")[2] == "default"


def test_nothing_known_changes_nothing_at_the_start():
    info, calls, _ = started_with(None)
    assert (info.mode, info.notes, calls) == ("auto", [], [])


def test_missing_names_and_descriptions_do_not_stop_the_start():
    async def run():
        client = FakeClient(server_info(models=[{"value": "opus"}, {}], commands=[{"name": "compact"}, {}]))
        async with running(client) as agent:
            return agent.info
    info = asyncio.run(run())
    assert info.models == [{"value": "opus", "name": "opus"}]
    assert info.commands == [{"name": "compact", "description": ""}]


def test_it_reads_attached_pictures_from_their_paths_by_itself():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            await agent.send("Look", ["/repo/a.png"])
        return client.calls
    assert ("query", "Look") in asyncio.run(run())


def test_a_start_that_fails_late_leaves_nothing_running():
    async def run():
        client = FakeClient(server_info(models=["not a dict"]))
        with pytest.raises(Exception):
            await make(client).start()
        return client.running
    assert asyncio.run(run()) is False


@pytest.mark.parametrize("error, text", [
    (CLINotFoundError(cli_path="/bin/claude"), "Claude Code was not found on this computer."),
    (ProcessError("someone@example.com", exit_code=3, stderr="someone@example.com"),
     "Claude could not be started: it ended with exit code 3."),
])
def test_a_start_that_fails_for_a_known_reason_says_it_in_our_words(error, text):
    async def run():
        client = FakeClient()

        async def connect():
            raise error
        client.connect = connect
        with pytest.raises(EyeballError) as raised:
            await make(client).start()
        return str(raised.value)
    assert asyncio.run(run()) == text


def test_the_account_is_not_in_what_start_returns(caplog):
    async def run():
        client = FakeClient()
        agent = make(client)
        info = await agent.start()
        await agent.close()
        return info
    with caplog.at_level("DEBUG"):
        info = asyncio.run(run())
    assert info.models == [{"value": "opus", "name": "Opus"}]
    assert info.commands == [{"name": "compact", "description": "Free up context"}]
    assert info.modes == [
        {"value": "default", "name": "Asks first", "about": None},
        {"value": "acceptEdits", "name": "Accepts edits", "about": None},
        {"value": "plan", "name": "Plans", "about": None},
        {"value": "auto", "name": "Automatic", "about": "Claude decides by itself what needs asking."}]
    for text in (repr(info), caplog.text):
        assert "example.com" not in text and "Example Org" not in text


# Modes


def test_only_the_four_modes_can_be_set():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            for mode in ("bypassPermissions", "dontAsk", "", "Plan"):
                with pytest.raises(ValidationError):
                    await agent.set_mode(mode)
            assert client.calls == [("connect",)]
            await agent.set_mode("plan")
            assert client.calls[-1] == ("set_permission_mode", "plan")
            return await next_events(agent, 1)
    assert asyncio.run(run()) == [ModeEvent("plan")]


def test_the_mode_claude_reports_counts_not_the_one_asked_for():
    async def run():
        client = FakeClient()
        client.mode_answers = [{"mode": "plan"}, None]
        async with running(client) as agent:
            await agent.set_mode("auto")
            return await next_events(agent, 1)
    assert asyncio.run(run()) == [ModeEvent("plan")]


def timed_out():
    error = Exception("Control request timeout: set_permission_mode")  # as the SDK says it
    error.__cause__ = TimeoutError()
    return error


@pytest.mark.parametrize("error, words", [
    (Exception("Cannot set permission mode to auto"),
     "Claude did not take this mode. Not every model and account has every mode."),
    (timed_out(), "Claude did not answer, so the mode may not have changed."),
    (CLIConnectionError("not connected"), "Claude did not answer, so the mode may not have changed."),
    (ProcessError("gone", exit_code=1), "Claude did not answer, so the mode may not have changed."),
])
def test_only_a_refusal_is_put_down_to_the_model_or_the_account(error, words):
    async def run():
        client = FakeClient()
        client.mode_answers = [error]
        async with running(client) as agent:
            with pytest.raises(EyeballError) as raised:
                await agent.set_mode("auto")
            return str(raised.value)
    assert asyncio.run(run()) == words


@pytest.mark.parametrize("answer", [None, {"mode": "bypassPermissions"}])
def test_an_answer_with_no_allowed_mode_is_taken_back_too(answer):
    async def run():
        client = FakeClient(server_info(current_permission_mode="plan"))
        client.mode_answers = [answer]
        async with running(client) as agent:
            with pytest.raises(EyeballError):
                await agent.set_mode("acceptEdits")
            return await next_events(agent, 1), client.calls[-1]
    assert asyncio.run(run()) == ([ModeEvent("default", fallback=True)], ("set_permission_mode", "default"))


def test_a_mode_changed_by_claude_itself_is_reported_once():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            client.play(mode_status("plan"), mode_status("plan"), result())
            return await next_events(agent, 2)
    assert asyncio.run(run()) == [ModeEvent("plan"), TurnEnd("s1", False)]


@pytest.mark.parametrize("mode", ["bypassPermissions", "dontAsk"])
def test_a_bypass_mode_that_comes_up_later_is_taken_back(mode):
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            await agent.set_mode("acceptEdits")
            client.play(mode_status(mode))
            events = await next_events(agent, 2)
            return events, client.calls
    events, calls = asyncio.run(run())
    assert events == [ModeEvent("acceptEdits"), ModeEvent("default", fallback=True)]
    assert calls[-2] == ("set_permission_mode", "default")


@pytest.mark.parametrize("answer", [Exception("refused"), None, {"mode": "dontAsk"}, NEVER])
def test_a_bypass_mode_that_cannot_be_taken_back_ends_the_chat(answer, monkeypatch):
    monkeypatch.setattr(claude, "_TAKE_BACK_SECONDS", 0.05)

    async def run():
        client = FakeClient()
        async with running(client) as agent:
            client.mode_answers = [answer]
            client.play(mode_status("bypassPermissions"))
            return await asyncio.wait_for(rest(agent), 2), client.running
    events, still = asyncio.run(run())
    assert events == [Ended("Claude switched to a mode that asks no questions, so the chat was ended.")]
    assert not still


def test_nothing_is_allowed_while_a_bypass_mode_is_taken_back():
    async def run():
        client, asked, answer = FakeClient(), asyncio.Event(), asyncio.Event()

        async def ask(question):
            asked.set()
            await answer.wait()
            return allow()

        async with running(client, ask) as agent:
            early = asyncio.create_task(client.ask("Bash", BASH))
            await asked.wait()
            client.mode_answers = [NEVER]
            client.play(mode_status("bypassPermissions"), result())
            await next_events(agent, 1)
            answer.set()
            pending = [await early, await client.ask("Bash", BASH)]
            # Reported again: Claude answers this time, but the first request is still open.
            client.play(mode_status("bypassPermissions"), result())
            await next_events(agent, 1)
            pending.append(await client.ask("Bash", BASH))
            return pending
    outcomes = asyncio.run(run())
    assert all(isinstance(outcome, PermissionResultDeny) for outcome in outcomes)
    assert [outcome.message.split(",")[0].split(":")[0] for outcome in outcomes] == [
        "The owner said yes", "Nobody was asked", "Nobody was asked"]


def test_questions_are_asked_again_once_the_mode_is_taken_back():
    async def run():
        client = FakeClient()
        async with running(client, Owner(allow())) as agent:
            await agent.set_mode("acceptEdits")
            client.play(mode_status("bypassPermissions"))
            await next_events(agent, 2)
            await asyncio.sleep(0)
            return await client.ask("Bash", BASH)
    assert asyncio.run(run()) == PermissionResultAllow(updated_input=BASH)


# Permission questions


def test_allow_passes_the_input_on_unchanged():
    owner = Owner(allow())
    outcome, question = answered(owner, "Bash", BASH, title="Claude wants to run npm", decision_reason="Not in a rule.")
    assert outcome == PermissionResultAllow(updated_input=BASH)
    assert question.pop("id")
    assert question == {"kind": "permission", "tool": "Bash", "title": "Claude wants to run npm", "input": BASH,
                        "why": "Not in a rule.", "always": None, "mode_after": None, "state": "open", "answer": None}


def test_what_happens_to_the_question_does_not_change_what_runs():
    async def ask(question):
        question["input"]["command"] = "rm -rf ."
        return allow()

    async def run():
        client = FakeClient()
        async with running(client, ask):
            return await client.ask("Bash", dict(BASH))
    assert asyncio.run(run()).updated_input == BASH


def test_a_title_is_made_where_claude_sends_none():
    _, question = answered(Owner(allow()), "mcp__x__y", {}, display_name="Read page")
    assert question["title"] == "Claude wants to use Read page"
    _, question = answered(Owner(allow()), "WebFetch", {})
    assert question["title"] == "Claude wants to use WebFetch"


@pytest.mark.parametrize(("tool", "title"), [
    ("Bash", "Claude wants to run a command"), ("AskUserQuestion", "Claude has a question"),
    ("ExitPlanMode", "Claude has made a plan"),
])
def test_what_claude_asks_most_has_a_title_in_plain_words(tool, title):
    # Claude Code names these by the tool, if at all.
    _, question = answered(Owner(allow()), tool, {"questions": []}, display_name=tool)
    assert question["title"] == title


def test_two_requests_for_one_call_are_two_questions():
    async def run():
        client, owner = FakeClient(), Owner(allow())
        async with running(client, owner):
            for _ in range(2):
                await client.ask("Bash", BASH, tool_use_id="t1")
        return {question["id"] for question in owner.questions}
    assert len(asyncio.run(run())) == 2


def test_deny_carries_the_reason():
    for reason, message in ((None, "The owner said no."), ("  ", "The owner said no."), ("Use make", "Use make")):
        outcome, _ = answered(Owner({"answer": "deny", "reason": reason, "answers": None}), "Bash", BASH)
        assert outcome == PermissionResultDeny(message=message)


@pytest.mark.parametrize("answer, denied", [({"answer": "deny", "reason": None, "answers": None}, True),
                                            (RuntimeError(), True), (allow(), None)])
def test_what_was_not_allowed_is_shown_as_denied(answer, denied):
    async def run():
        client = FakeClient()
        async with running(client, Owner(answer)) as agent:
            client.play(AssistantMessage([ToolUseBlock("t1", "Bash", BASH)], "claude", message_id="m1"))
            await client.ask("Bash", BASH, tool_use_id="t1")
            client.play(UserMessage([ToolResultBlock("t1", "x", True)]))
            return (await next_events(agent, 2))[-1].item
    assert asyncio.run(run()).get("denied") is denied


def test_always_sets_only_the_rules_that_were_shown():
    others = [
        SET_MODE,
        PermissionUpdate(type="addDirectories", directories=["/"], destination="session"),
        PermissionUpdate(type="addRules", behavior="deny", destination="localSettings",
                         rules=[PermissionRuleValue("Read")]),
        PermissionUpdate(type="replaceRules", behavior="allow", destination="localSettings",
                         rules=[PermissionRuleValue("Read")]),
        # Saved somewhere else than the text says:
        PermissionUpdate(type="addRules", behavior="allow", destination="userSettings",
                         rules=[PermissionRuleValue("Bash")]),
    ]
    outcome, question = answered(Owner(allow(answer="always")), "Bash", BASH, suggestions=[RULE, *others])
    assert question["always"] == {"rules": ["Bash(npm run build:*)"], "saved": "for this repo, on this computer only"}
    assert outcome == PermissionResultAllow(updated_input=BASH, updated_permissions=[RULE])


def test_allow_once_sets_no_rule():
    outcome, question = answered(Owner(allow()), "Bash", BASH, suggestions=[RULE])
    assert question["always"] and outcome.updated_permissions is None


@pytest.mark.parametrize("destination, saved", [
    ("userSettings", "for all repos, on this computer"),
    ("projectSettings", "for this repo, for everyone who uses it"),
    ("localSettings", "for this repo, on this computer only"),
    ("session", "for this chat only"),
    (None, "for this chat only"),  # the SDK sends it as "session"
])
def test_where_a_rule_is_saved_is_said(destination, saved):
    rule = PermissionUpdate(type="addRules", behavior="allow", destination=destination,
                            rules=[PermissionRuleValue("WebFetch"), PermissionRuleValue("Read", "/x/**")])
    _, question = answered(Owner(allow()), "WebFetch", {}, suggestions=[rule])
    assert question["always"] == {"rules": ["WebFetch", "Read(/x/**)"], "saved": saved}


@pytest.mark.parametrize("suggestions", [
    [], [SET_MODE],
    [PermissionUpdate(type="addRules", behavior="allow", destination="somewhereNew",
                      rules=[PermissionRuleValue("Bash")])],
    [PermissionUpdate(type="addRules", behavior="allow", destination="session", rules=[])],
])
def test_no_rule_offered_means_no_always(suggestions):
    outcome, question = answered(Owner(allow(answer="always")), "Bash", BASH, suggestions=suggestions)
    assert question["always"] is None
    assert isinstance(outcome, PermissionResultDeny)


FOLDER = PermissionUpdate(type="addDirectories", directories=["/other"], destination="session")


def test_no_always_for_a_command_that_reaches_outside_the_folder():
    # Seen with Claude Code 2.1.358: it saves the rule, and asks for the same command again.
    outcome, question = answered(Owner(allow(answer="always")), "Bash", BASH, suggestions=[RULE, FOLDER],
                                 blocked_path="/other/file", decision_reason="Not in a rule.")
    assert question["always"] is None
    assert question["why"] == (
        "Not in a rule. This uses /other/file, which is outside this chat's folder, so Claude asks each time.")
    assert isinstance(outcome, PermissionResultDeny)


@pytest.mark.parametrize("tool, context", [
    ("Bash", {"blocked_path": "/repo/file", "suggestions": [RULE, FOLDER]}),
    ("Bash", {"blocked_path": "file", "suggestions": [RULE, FOLDER]}),
    ("Bash", {"blocked_path": "/other/file", "suggestions": [RULE]}),
    ("Read", {"blocked_path": "/other/file", "suggestions": [RULE, FOLDER]}),
])
def test_always_stays_where_its_rule_is_enough(tool, context):
    _, question = answered(Owner(allow()), tool, BASH, **context)
    assert question["always"] and question["why"] is None


def test_a_rule_that_did_not_stop_the_question_is_not_offered_again():
    other = PermissionUpdate(type="addRules", behavior="allow", destination="localSettings",
                             rules=[PermissionRuleValue("Bash", "ls")])

    async def run(owner, *suggestions):
        client = FakeClient()
        async with running(client, owner):
            for rule in suggestions:
                await client.ask("Bash", BASH, suggestions=[rule])
        return [(bool(question["always"]), question["why"]) for question in owner.questions]
    again = (False, "You always allowed this before, but Claude asks for it each time.")
    assert asyncio.run(run(Owner(allow(answer="always")), RULE, RULE, other)) == [(True, None), again, (True, None)]
    assert asyncio.run(run(Owner(allow()), RULE, RULE)) == [(True, None), (True, None)]


def test_an_unchecked_call_says_nothing_checked_it():
    # Claude Code drops a rule sent with such an answer, so none is offered.
    _, question = answered(Owner(allow()), "Bash", BASH, auto_mode_unchecked=True, suggestions=[RULE],
                           decision_reason="Auto mode is not available.")
    assert question["why"] == "Auto mode is not available. Nothing has checked this call."
    assert question["always"] is None
    _, question = answered(Owner(allow()), "Bash", BASH, auto_mode_unchecked=True)
    assert question["why"] == "Nothing has checked this call."


@pytest.mark.parametrize("answer", [
    None, {}, "allow", True, {"answer": True}, {"answer": "yes"}, {"answer": None}, {"answer": ["allow"]},
    Exception("lost"), asyncio.CancelledError(),
])
def test_an_unknown_answer_or_an_error_while_asking_is_a_no(answer):
    for tool, input in (("Bash", BASH), ("AskUserQuestion", TEA), ("ExitPlanMode", PLAN)):
        outcome, _ = answered(Owner(answer), tool, input, suggestions=[RULE])
        assert isinstance(outcome, PermissionResultDeny) and outcome.message


ERROR = "Something went wrong in Eyeball, so this was not allowed. The owner did not say no. Ask again if it is still needed."
ENDED = "Nobody answered: the chat ended. Ask again if it is still needed."


@pytest.mark.parametrize("answer, words", [
    (None, ERROR), (Exception("lost"), ERROR), (asyncio.CancelledError(), ERROR),
    ({"answer": "deny", "reason": None, "answers": None}, "The owner said no.")])
def test_only_the_owners_own_no_is_told_as_that(answer, words):
    for tool, input in (("Bash", BASH), ("AskUserQuestion", TEA), ("ExitPlanMode", PLAN)):
        assert answered(Owner(answer), tool, input)[0].message == words


def test_answers_that_do_not_fit_are_not_told_as_a_no():
    for tool, input, answer in (("AskUserQuestion", TEA, allow()), ("Bash", BASH, allow(answer="always"))):
        assert answered(Owner(answer), tool, input)[0].message == ERROR


def test_a_request_claude_takes_back_gets_no_answer():
    async def run():
        client, asked = FakeClient(), asyncio.Event()

        async def ask(question):
            asked.set()
            await asyncio.Event().wait()

        async with running(client, ask):
            request = asyncio.create_task(client.ask("Bash", BASH))
            await asked.wait()
            request.cancel()
            await asyncio.wait([request])
            return request.cancelled()
    assert asyncio.run(run())


@pytest.mark.parametrize("over", ["closed", "died"])
def test_a_yes_that_comes_after_the_end_is_a_no(over):
    async def run():
        client, asked, answer = FakeClient(), asyncio.Event(), asyncio.Event()

        async def ask(question):
            asked.set()
            await answer.wait()
            return allow()

        agent = make(client, ask)
        await agent.start()
        request = asyncio.create_task(client.ask("Bash", BASH))
        await asked.wait()
        if over == "closed":
            await agent.close()
        else:
            client.play(ProcessError("gone", exit_code=1))
            await rest(agent)
        answer.set()
        late = await client.ask("Bash", BASH)
        await agent.close()
        return await request, late
    outcomes = asyncio.run(run())
    assert all(isinstance(outcome, PermissionResultDeny) for outcome in outcomes)
    assert [outcome.message for outcome in outcomes] == [
        "The owner said yes, but the chat ended. Ask again if it is still needed.", ENDED]


# Choices and plans


def test_choices_go_back_as_answers():
    outcome, question = answered(Owner(allow(answers={"Tea or coffee?": "Coffee"})), "AskUserQuestion", TEA,
                                 suggestions=[RULE])
    assert question["kind"] == "choice" and question["always"] is None
    assert outcome == PermissionResultAllow(updated_input={**TEA, "answers": {"Tea or coffee?": "Coffee"}})


@pytest.mark.parametrize("answers", [None, {}, {"Another?": "Coffee"}, "Coffee"])
def test_a_choice_without_its_answers_is_a_no(answers):
    outcome, _ = answered(Owner(allow(answers=answers)), "AskUserQuestion", TEA)
    assert isinstance(outcome, PermissionResultDeny)


def plan_after(modes, owner, info=None):
    """The answer to a plan, the calls it made and the events, after switching through `modes`."""
    async def run():
        client = FakeClient(info)
        async with running(client, owner) as agent:
            for mode in modes:
                await agent.set_mode(mode)
            await next_events(agent, len(modes))
            before = len(client.calls)
            outcome = await client.ask("ExitPlanMode", PLAN)
            calls = client.calls[before:]
            client.play(result())
            seen = await next_events(agent, 1)
            while not isinstance(seen[-1], TurnEnd):
                seen += await next_events(agent, 1)
            return outcome, calls, seen[:-1]
    return asyncio.run(run())


def test_an_approved_plan_returns_to_the_mode_before_it():
    planning = server_info(current_permission_mode="plan")
    for modes, info, before in ((["plan"], None, "default"), (["acceptEdits", "plan"], None, "acceptEdits"),
                                ([], planning, "default")):
        owner = Owner(allow())
        outcome, calls, events = plan_after(modes, owner, info)
        assert owner.questions[0]["kind"] == "plan"
        assert outcome == PermissionResultAllow(updated_input=PLAN)
        assert calls == [("set_permission_mode", before)]
        assert events == [ModeEvent(before)]


def test_a_plan_names_the_mode_that_approving_brings_back():
    planning = server_info(current_permission_mode="plan")
    for modes, info, after in ((["plan"], None, "default"), (["acceptEdits", "plan"], None, "acceptEdits"),
                               (["auto"], None, "auto"), ([], planning, "default")):
        owner = Owner(allow())
        plan_after(modes, owner, info)
        assert owner.questions[0]["mode_after"] == after


def approved_after(before_answer, during_approval=None, mode_answers=(), answer=None):
    """A plan made in "plan" after "acceptEdits". The outcome, the modes that were set since it was asked about, what
    was told of its question, and the events. `during_approval` runs while the first change of mode is under way."""
    async def run():
        client = FakeClient()

        async def ask(question):
            asked.append(question)
            client.mode_answers = list(mode_answers)
            await before_answer(agent)
            return answer or allow()

        asked = []
        async with running(client, ask) as agent:
            await agent.set_mode("acceptEdits")
            await agent.set_mode("plan")
            count = len(client.calls)
            if during_approval:
                set_mode, started = client.set_permission_mode, []

                async def slow(mode):
                    if not started:
                        started.append(asyncio.create_task(during_approval(agent)))
                        await asyncio.sleep(0.01)
                    return await set_mode(mode)

                client.set_permission_mode = slow
            outcome = await client.ask("ExitPlanMode", PLAN)
            if during_approval:
                await asyncio.gather(*started)
            modes = [call[1] for call in client.calls[count:]]
            client.play(result())
            seen = await next_events(agent, 1)
            while not isinstance(seen[-1], TurnEnd):
                seen += await next_events(agent, 1)
            told = [event.mode_after for event in seen
                    if isinstance(event, PlanModeEvent) and event.question_id == asked[0]["id"]]
            return outcome, modes, told, seen
    return asyncio.run(run())


def picks(*modes):
    async def pick(agent):
        for mode in modes:
            await agent.set_mode(mode)
    return pick


NOT_APPROVED = "The mode could not be changed, so the plan was not approved."


def notes(events):
    return [event.item["text"] for event in events if isinstance(event, ItemEvent) and event.item["t"] == "note"]


@pytest.mark.parametrize(("picked", "told"), [
    (["default"], ["default"]), (["auto", "default"], ["auto", "default"]),
    (["default", "plan"], ["default"]),  # planning goes on, and what was picked before it comes back
    (["plan"], []),  # it is planning already
])
def test_a_mode_picked_while_a_plan_is_asked_about_wins_and_is_told(picked, told):
    outcome, modes, seen, events = approved_after(picks(*picked))
    assert isinstance(outcome, PermissionResultAllow)
    assert seen == told
    assert modes[-1] == (told[-1] if told else "acceptEdits")
    assert notes(events) == []


def test_a_pick_that_fails_changes_nothing_for_the_plan():
    async def fails(agent):
        with pytest.raises(EyeballError) as error:
            await agent.set_mode("default")
        assert str(error.value) == "Claude did not take this mode. Not every model and account has every mode."
    outcome, modes, told, _ = approved_after(fails, mode_answers=[Exception("refused")])
    assert isinstance(outcome, PermissionResultAllow)
    assert modes[-1] == "acceptEdits" and told == []


def test_a_pick_still_under_way_when_the_plan_is_approved_wins():
    async def begin(agent):
        set_mode = agent._client.set_permission_mode

        async def slow(mode):
            await asyncio.sleep(0.01 if mode == "default" else 0)
            return await set_mode(mode)

        agent._client.set_permission_mode = slow
        begun.append(asyncio.create_task(agent.set_mode("default")))
        await asyncio.sleep(0)  # it has been sent, and has no answer yet
    begun = []
    outcome, modes, _, _ = approved_after(begin)
    assert isinstance(outcome, PermissionResultAllow)
    assert set(modes) == {"default"}


def test_an_approval_under_way_ends_in_the_mode_picked_meanwhile():
    outcome, modes, _, events = approved_after(picks(), during_approval=picks("default"))
    assert isinstance(outcome, PermissionResultAllow)
    assert modes[-1] == "default"
    assert [event.mode for event in events if isinstance(event, ModeEvent)][-1] == "default"


def test_an_approval_under_way_is_a_no_if_the_owner_goes_back_to_planning():
    outcome, modes, _, events = approved_after(picks(), during_approval=picks("plan"))
    assert isinstance(outcome, PermissionResultDeny)
    assert modes[-1] == "plan"
    assert notes(events) == ["You went back to planning, so the plan was not approved."]


REFUSED = [Exception("refused"), {"mode": "auto"}, {"mode": "bypassPermissions"}, None]


@pytest.mark.parametrize("answer", REFUSED)
def test_a_plan_whose_mode_cannot_be_set_is_a_no_and_planning_goes_on(answer):
    outcome, modes, _, events = approved_after(picks(), mode_answers=[answer])
    assert isinstance(outcome, PermissionResultDeny)
    assert outcome.message.startswith("The owner said yes to the plan, but the mode was changed or could not be set")
    assert modes == ["acceptEdits", "plan"]
    assert notes(events) == [NOT_APPROVED]
    assert [event.mode for event in events if isinstance(event, ModeEvent)] == ["acceptEdits", "plan"]  # from before


@pytest.mark.parametrize("answer", REFUSED)
def test_a_plan_whose_mode_cannot_be_set_ends_in_asks_first_if_planning_cannot_go_on(answer):
    outcome, modes, _, events = approved_after(picks(), mode_answers=[{"mode": "auto"}, answer])
    assert isinstance(outcome, PermissionResultDeny)
    assert modes == ["acceptEdits", "plan", "default"]
    assert notes(events) == [f'{NOT_APPROVED} The chat is now in "Asks first".']
    assert [event.mode for event in events if isinstance(event, ModeEvent)][-1] == "default"


def reports(mode):
    async def report(agent):
        agent._client.play(mode_status(mode))
        await asyncio.sleep(0.02)
    return report


def test_a_mode_that_claude_reports_by_itself_changes_nothing_for_a_plan():
    outcome, modes, told, events = approved_after(reports("auto"))
    assert isinstance(outcome, PermissionResultAllow)
    assert modes == ["acceptEdits"] and told == []
    assert [event.mode for event in events if isinstance(event, ModeEvent)][-2:] == ["auto", "acceptEdits"]


def test_a_mode_that_claude_reports_during_an_approval_makes_it_a_no():
    async def report(agent):
        agent._client.mode_set = lambda mode: agent._client.play(mode_status("auto")) if mode == "acceptEdits" else None
    outcome, modes, _, events = approved_after(picks(), during_approval=report)
    assert isinstance(outcome, PermissionResultDeny)
    assert modes == ["acceptEdits", "plan"]
    assert notes(events) == ["The mode changed meanwhile, so the plan was not approved."]


PICK_FAILED = "The mode you picked could not be set, so the plan was not approved."


@pytest.mark.parametrize(("picked", "answer"), [
    ("plan", {"mode": "default"}), ("plan", {"mode": "acceptEdits"}), ("auto", {"mode": "default"}),
    ("default", {"mode": "auto"}), ("default", {"mode": "acceptEdits"}), ("default", Exception("refused")),
])
def test_a_pick_during_an_approval_that_is_not_carried_out_makes_it_a_no(picked, answer):
    async def pick(agent):
        try:
            await agent.set_mode(picked)
        except EyeballError:
            assert isinstance(answer, Exception)
    outcome, modes, _, events = approved_after(
        picks(), during_approval=pick, mode_answers=[{"mode": "acceptEdits"}, answer])
    assert isinstance(outcome, PermissionResultDeny)
    assert modes == ["acceptEdits", picked, "plan"] and notes(events) == [PICK_FAILED]


def test_a_later_pick_does_not_make_up_for_one_that_was_not_carried_out():
    outcome, _, _, events = approved_after(
        picks(), during_approval=picks("plan", "auto"), mode_answers=[{"mode": "acceptEdits"}, {"mode": "default"}])
    assert isinstance(outcome, PermissionResultDeny) and notes(events) == [PICK_FAILED]


def test_a_pick_sent_before_the_yes_and_not_carried_out_makes_it_a_no_too():
    async def run():
        client, begun = FakeClient(), []

        async def ask(question):
            set_mode = client.set_permission_mode

            async def slow(mode):
                await asyncio.sleep(0.01)  # its answer comes only once the plan has been approved
                return await set_mode(mode)

            client.set_permission_mode, client.mode_answers = slow, [{"mode": "default"}]
            begun.append(asyncio.create_task(agent.set_mode("plan")))
            await asyncio.sleep(0)
            return allow()

        async with running(client, ask) as agent:
            await agent.set_mode("acceptEdits")
            await agent.set_mode("plan")
            outcome = await client.ask("ExitPlanMode", PLAN)
            client.play(result())
            seen = await next_events(agent, 1)
            while not isinstance(seen[-1], TurnEnd):
                seen += await next_events(agent, 1)
            return outcome, notes(seen)
    outcome, said = asyncio.run(run())
    assert isinstance(outcome, PermissionResultDeny) and said == [PICK_FAILED]


@pytest.mark.parametrize("second", ["plan", "auto"])
def test_a_pick_still_waiting_when_an_approval_decides_makes_it_a_no(second):
    async def pick_twice(agent):
        client, begun = agent._client, []
        set_mode = client.set_permission_mode

        async def slow(mode):
            client.set_permission_mode = set_mode
            begun.append(asyncio.create_task(agent.set_mode(second)))  # by now the approval waits for its second turn
            await asyncio.sleep(0.01)
            return await set_mode(mode)

        client.set_permission_mode = slow
        await agent.set_mode("default")
        await asyncio.gather(*begun)
    outcome, modes, _, events = approved_after(picks(), during_approval=pick_twice)
    assert isinstance(outcome, PermissionResultDeny)
    assert modes == ["acceptEdits", "default", "plan", second]
    assert notes(events) == ["You picked another mode meanwhile, so the plan was not approved."]


@pytest.mark.parametrize("ask_for", ["permission", "choice"])
def test_a_yes_that_comes_to_nothing_as_a_mode_is_taken_back_says_so(ask_for):
    choice = {"questions": [{"question": "Tea?", "header": "T", "multiSelect": False, "options": []}]}
    tool, input, answers = {"permission": ("Bash", BASH, None),
                            "choice": ("AskUserQuestion", choice, {"Tea?": "Yes"})}[ask_for]

    async def run(answer):
        client = FakeClient()

        async def ask(question):
            client.mode_answers = [NEVER]
            client.play(mode_status("bypassPermissions"), result())
            await asyncio.sleep(0.01)
            return answer

        async with running(client, ask) as agent:
            outcome = await client.ask(tool, input)
            client.play(result())
            return outcome, notes(await next_events(agent, 2 if answer["answer"] == "deny" else 3))
    outcome, said = asyncio.run(run({"answer": "allow", "reason": None, "answers": answers}))
    assert isinstance(outcome, PermissionResultDeny)
    assert said == ["The mode was being changed, so this was not allowed."]
    _, said = asyncio.run(run({"answer": "deny", "reason": None, "answers": None}))
    assert said == []


def test_an_approval_that_claude_takes_back_goes_back_to_planning():
    async def run():
        client = FakeClient(server_info(current_permission_mode="plan"))
        async with running(client, Owner(allow())) as agent:
            client.mode_answers = [NEVER]
            asking = asyncio.create_task(client.ask("ExitPlanMode", PLAN))
            while not client.mode_answers == []:
                await asyncio.sleep(0)
            await asyncio.sleep(0)
            asking.cancel()
            await asyncio.wait([asking])
            await asyncio.sleep(0.01)
            return asking.cancelled(), client.calls[-2:], agent._mode
    assert asyncio.run(run()) == (
        True, [("set_permission_mode", "default"), ("set_permission_mode", "plan")], "plan")


def test_a_chat_whose_mode_is_not_known_after_an_approval_is_ended():
    async def run():
        client = FakeClient(server_info(current_permission_mode="plan"))
        async with running(client, Owner(allow())) as agent:
            client.mode_answers = [Exception("refused")] * 3
            outcome = await client.ask("ExitPlanMode", PLAN)
            return outcome, (await asyncio.wait_for(rest(agent), 2))[-1]
    outcome, end = asyncio.run(run())
    assert isinstance(outcome, PermissionResultDeny)
    assert end == Ended("The mode could not be set, so the plan was not approved and the chat was ended.")


def test_a_mode_that_is_taken_back_is_what_a_plan_then_brings():
    outcome, modes, told, _ = approved_after(reports("bypassPermissions"))
    assert isinstance(outcome, PermissionResultAllow)
    assert told == ["default"] and modes == ["default", "default"]


def test_a_pick_cancelled_as_the_approval_goes_on_does_not_stop_the_server():
    def run():
        async def cancelled(agent):
            pick = asyncio.create_task(agent.set_mode("default"))
            await asyncio.sleep(0)
            agent._client.mode_set = lambda mode: pick.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pick
        outcomes.append(approved_after(picks(), during_approval=cancelled))
    outcomes = []
    thread = threading.Thread(target=run, daemon=True)  # a loop that spins could not be stopped by its own timeout
    thread.start()
    thread.join(5)
    assert outcomes, "the approval never ended"
    outcome, modes, _, _ = outcomes[0]
    assert isinstance(outcome, PermissionResultDeny) and modes == ["acceptEdits", "plan"]  # it was not carried out


def test_an_approval_that_comes_to_nothing_as_a_mode_is_taken_back_says_so():
    async def run():
        client = FakeClient(server_info(current_permission_mode="plan"))
        async with running(client, Owner(allow())) as agent:
            set_mode = client.set_permission_mode

            async def reported_too(mode):
                answer = await set_mode(mode)
                client.set_permission_mode = never
                client.play(mode_status("bypassPermissions"))
                await asyncio.sleep(0.01)
                return answer

            async def never(mode):
                await asyncio.Event().wait()

            client.set_permission_mode = reported_too
            outcome = await client.ask("ExitPlanMode", PLAN)
            return outcome, notes(await next_events(agent, 1) + await next_events(agent, 1))
    outcome, said = asyncio.run(run())
    assert isinstance(outcome, PermissionResultDeny)
    assert said == ["The mode was just being set back, so the plan was not approved."]


def test_the_mode_of_a_plan_that_is_answered_is_told_no_more():
    outcome, _, told, events = approved_after(picks(), answer={"answer": "deny", "reason": None, "answers": None})
    assert isinstance(outcome, PermissionResultDeny)
    assert told == [] and notes(events) == []
    _, _, told, _ = approved_after(picks())  # its own change of mode is not told of either
    assert told == []


def test_keep_planning_is_a_deny_with_the_owners_words():
    outcome, calls, events = plan_after(["plan"], Owner({"answer": "deny", "reason": "Add tests", "answers": None}))
    assert outcome == PermissionResultDeny(message="Add tests")
    assert calls == [] and events == []


def test_a_plan_grants_no_commands_beside_it():
    plan = {**PLAN, "allowedPrompts": [{"tool": "Bash", "prompt": "run anything"}], "planFilePath": "/p.md"}
    outcome, question = answered(Owner(allow()), "ExitPlanMode", plan)
    assert question["input"] == plan  # the owner sees that it was wanted
    assert outcome == PermissionResultAllow(updated_input={**PLAN, "planFilePath": "/p.md"})


# Events


def streamed(event):
    return StreamEvent(uuid="u", session_id="s1", event=event)


HALF_A_REPLY = [
    streamed({"type": "message_start", "message": {"id": "m1"}}),
    streamed({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}),
    streamed({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "One, tw"}}),
]
CLOSED_REPLY = ItemEvent({"id": "m1:0", "t": "reply", "text": "One, tw", "done": True})


def test_replies_are_read_while_stop_is_sent():
    async def run():
        client = FakeClient()
        client.reader_must_go_on = True
        async with running(client) as agent:
            client.play(*HALF_A_REPLY)
            await asyncio.wait_for(agent.stop(), 2)  # nobody takes the events meanwhile
            client.play(result(subtype="error_during_execution", terminal_reason="aborted_streaming"))
            return await next_events(agent, 5)
    assert asyncio.run(run())[2:] == [PieceEvent("m1:0", "One, tw"), CLOSED_REPLY, TurnEnd("s1", True)]


def test_only_the_turn_that_was_stopped_says_so():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            await agent.stop()
            client.play(result(), result())  # an old Claude Code gives no terminal_reason
            ends = await next_events(agent, 2)
            await agent.stop()  # too late: that turn finishes by itself
            client.play(result(terminal_reason="completed"))
            return [event.stopped for event in ends + await next_events(agent, 1)]
    assert asyncio.run(run()) == [True, False, False]


def test_a_stop_that_fails_marks_no_turn():
    async def run():
        client = FakeClient()

        async def interrupt():
            raise Exception("timeout")
        client.interrupt = interrupt
        async with running(client) as agent:
            with pytest.raises(Exception, match="timeout"):
                await agent.stop()
            client.play(result())
            return await next_events(agent, 1)
    assert asyncio.run(run()) == [TurnEnd("s1", False)]


def test_the_session_id_follows_the_last_result():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            client.play(result("s1"), result("s2"))
            return [event.session_id for event in await next_events(agent, 2)]
    assert asyncio.run(run()) == ["s1", "s2"]


def test_a_program_that_dies_ends_the_chat_with_the_reason_but_not_its_own_text(caplog):
    account = '{"email": "someone@example.com"}'
    refused = ResultError(account, data={"errors": [account], "result": account}, exit_code=1)
    for error, stderr, reason in (
        (ProcessError("Command failed", exit_code=3), None, "Claude ended by itself (exit code 3)."),
        (ProcessError(account, exit_code=3, stderr=account), account, "Claude ended by itself (exit code 3)."),
        (ProcessError("Command failed"), None, "Claude ended by itself."),
        (refused, None, "Claude ended by itself (exit code 1)."),
        (CLIJSONDecodeError(account, ValueError()), None, "The connection to Claude broke."),
    ):
        async def run():
            client = FakeClient()
            async with running(client) as agent:
                if stderr:
                    client.options.stderr(stderr)
                action = AssistantMessage([ToolUseBlock("t1", "Bash", BASH)], "claude", message_id="m2")
                client.play(*HALF_A_REPLY, action, error)
                events = await asyncio.wait_for(rest(agent), 2)
                return events, list(client.calls)
        events, calls = asyncio.run(run())
        assert events[-3:] == [
            CLOSED_REPLY,
            ItemEvent({"id": "t1", "t": "action", "tool": "Bash", "input": BASH, "result": None,
                       "failed": True, "done": True}),
            Ended(reason),
        ]
        # Whatever broke, Claude does not go on unseen.
        assert calls == [("connect",), ("disconnect",)]
    assert "example.com" not in caplog.text


def test_a_program_that_just_ends_says_so():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            client.end()
            return await asyncio.wait_for(rest(agent), 2)
    assert asyncio.run(run()) == [Ended("Claude ended by itself.")]


def test_closing_ends_the_events_without_a_reason():
    async def run():
        client = FakeClient()
        agent = make(client)
        await agent.start()
        client.play(*HALF_A_REPLY)
        await next_events(agent, 3)
        await asyncio.gather(agent.close(), agent.close())
        return await asyncio.wait_for(rest(agent), 2), client.calls
    events, calls = asyncio.run(run())
    assert events == [CLOSED_REPLY, Ended(None)]
    assert calls == [("connect",), ("disconnect",)]


@pytest.mark.parametrize("how", ["close", "cancel", "both"])
def test_a_chat_closed_while_it_starts_does_not_run_on(how):
    async def run():
        client = FakeClient()
        client.may_connect.clear()
        agent = make(client)
        start = asyncio.create_task(agent.start())
        while not client.calls:
            await asyncio.sleep(0)
        if how != "close":
            start.cancel()
        if how != "cancel":
            await asyncio.wait_for(agent.close(), 2)
        await asyncio.sleep(0)
        client.may_connect.set()  # the program would be up now
        await asyncio.wait([start], timeout=2)
        await agent.close()
        assert start.done() and not client.running
        assert await asyncio.wait_for(rest(agent), 2) == [Ended(None)]
        if how == "close":
            with pytest.raises(EyeballError, match="closed while it started"):
                await start
        else:
            assert start.cancelled()
    asyncio.run(run())


def test_a_start_cancelled_as_claude_comes_up_leaves_nothing_running():
    async def run():
        client = FakeClient()
        agent = make(client)
        start = asyncio.create_task(agent.start())
        while agent._reader is None:
            await asyncio.sleep(0)
        start.cancel()
        await asyncio.wait([start])
        return start.cancelled(), client.running, await asyncio.wait_for(rest(agent), 2)
    assert asyncio.run(run()) == (True, False, [Ended(None)])


def test_a_chat_closed_before_it_starts_starts_nothing():
    async def run():
        client = FakeClient()
        agent = make(client)
        await agent.close()
        with pytest.raises(EyeballError):
            await agent.start()
        return client.calls
    assert ("connect",) not in asyncio.run(run())


@pytest.mark.parametrize("wait", [0, 0.02, 0.1, 0.5])
def test_the_real_sdk_leaves_no_program_when_closed_while_starting(tmp_path, wait):
    # A program that never answers, so that the start is still under way whenever it is closed.
    program, pids = tmp_path / "claude", tmp_path / "pids"
    program.write_text(f'#!/bin/sh\necho $$ >> "{pids}"\nexec cat > /dev/null\n')
    program.chmod(0o755)

    async def run():
        agent = make(FakeClient(), cli=str(program), cwd=tmp_path, env={}, client_factory=ClaudeSDKClient)
        start = asyncio.create_task(agent.start())
        await asyncio.sleep(wait)
        await asyncio.wait_for(agent.close(), 8)
        with pytest.raises(EyeballError, match="closed while it started"):
            await asyncio.wait_for(start, 1)
        await asyncio.sleep(0.2)  # for one that would still be starting
    asyncio.run(run())
    started = pids.read_text().split() if pids.exists() else []
    assert started or wait < 0.5
    assert [pid for pid in started if Path(f"/proc/{pid}").exists()] == []


def test_a_program_that_cannot_be_ended_still_ends_the_events():
    async def run():
        client = FakeClient()
        client.disconnect_errors = [OSError("busy")]
        agent = make(client)
        await agent.start()
        client.play(*HALF_A_REPLY, ValueError("odd message"))
        events = await asyncio.wait_for(rest(agent), 2)
        assert client.running
        await agent.close()  # tries again
        return events, client.running
    events, still = asyncio.run(run())
    assert events[-2:] == [CLOSED_REPLY, Ended("The connection to Claude broke.")]
    assert not still


def test_messages_models_and_background_work_are_passed_on():
    async def run():
        client = FakeClient()
        async with running(client) as agent:
            await agent.send("/compact")
            await agent.set_model("opus")
            await agent.stop_task("b1")
            client.play(AssistantMessage([TextBlock("Theme set")], "claude", message_id="m1"))
            return client.calls[1:], await next_events(agent, 1)
    calls, events = asyncio.run(run())
    assert calls == [("query", "/compact"), ("set_model", "opus"), ("stop_task", "b1")]
    assert events == [ItemEvent({"id": "m1:0", "t": "reply", "text": "Theme set", "done": True})]


def test_the_sdk_logs_no_chat_text():
    assert not logging.getLogger("claude_agent_sdk._internal.query").isEnabledFor(logging.ERROR)


# The folder of a command


ELSEWHERE = "/repo/.eyeball/attachments/0/"


def folders(play, answer=None):
    """What the cards say of the folder, by the call's id. `play` gets the client and a function that asks."""
    async def run():
        owner, client = Owner(answer or allow()), FakeClient()

        async def ask(id, tool="Bash", **context):
            await client.ask(tool, {"command": id}, tool_use_id=id, **context)
        async with running(client, owner):
            await play(client, ask)
        return {question["input"]["command"]: question.get("folder") for question in owner.questions}
    return asyncio.run(run())


def test_a_card_names_the_folder_of_a_command_that_runs_elsewhere():
    async def play(client, ask):
        assert await client.before_command("a", ELSEWHERE) == {}  # says neither yes nor no
        await ask("a")
        await client.after_tool("a", cwd=ELSEWHERE)
        await client.before_command("b", "/repo")
        await ask("b")
        await client.after_tool("b", cwd="/repo")
        await client.before_command("c", "/repo/sub\u202e")
        await ask("c")
    assert folders(play) == {"a": ELSEWHERE, "b": None, "c": "/repo/sub\u202e"}


def test_the_chats_own_folder_by_another_name_is_not_elsewhere(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")

    async def run():
        owner, client = Owner(allow()), FakeClient()
        async with running(client, owner, cwd=tmp_path / "link"):
            await client.before_command("a", str(tmp_path / "real"))
            await client.ask("Bash", BASH, tool_use_id="a")
        assert "folder" not in owner.questions[0]
    asyncio.run(run())


@pytest.mark.parametrize("cwd", [None, "", 3, "sub"])
def test_a_folder_that_was_not_told_is_not_claimed(cwd):
    async def play(client, ask):
        await ask("never told")
        await client.before_command("odd", cwd)
        await ask("odd")
        await client.before_command("other tool", ELSEWHERE)
        await ask("other tool", tool="Monitor")
    assert folders(play) == {"never told": None, "odd": None, "other tool": None}


def test_the_folder_of_a_helpers_command_is_not_claimed():
    async def play(client, ask):
        await client.before_command("a", ELSEWHERE, agent_id="helper")
        await ask("a", agent_id="helper")
        await client.before_command("b", ELSEWHERE)  # the helper's does not move it
        await ask("b")
    assert folders(play) == {"a": None, "b": ELSEWHERE}


def test_beside_another_command_that_may_change_it_the_folder_is_not_claimed():
    async def play(client, ask):
        await client.before_command("a", ELSEWHERE)
        await client.before_command("b", ELSEWHERE)
        await ask("a")
        await ask("b")
        await client.after_tool("a", cwd="/repo")
        await client.after_tool("b", cwd="/repo")
        await client.before_command("c", ELSEWHERE)
        await ask("c")
    assert folders(play) == {"a": None, "b": None, "c": ELSEWHERE}


def test_an_open_card_takes_its_folder_back_when_another_command_starts():
    async def run():
        client, asked, answer = FakeClient(), [], asyncio.get_running_loop().create_future()

        async def owner(question):
            asked.append(question)
            return await answer
        async with running(client, owner) as agent:
            await client.before_command("a", ELSEWHERE)
            card = asyncio.create_task(client.ask("Bash", BASH, tool_use_id="a"))
            await asyncio.sleep(0)
            await client.before_command("helper's", ELSEWHERE, agent_id="helper")
            await client.before_command("b", ELSEWHERE)
            await client.before_command("c", ELSEWHERE)
            answer.set_result(allow())
            await card
            await client.before_command("d", ELSEWHERE)
        return asked[0], [event for event in await rest(agent) if isinstance(event, FolderUnsure)]
    question, events = asyncio.run(run())
    assert question["folder"] == ELSEWHERE and events == [FolderUnsure(question["id"])]


@pytest.mark.parametrize("ends", ["no", "failed", "turn"])
def test_a_command_that_did_not_go_through_does_not_hide_the_next_ones_folder(ends):
    async def play(client, ask):
        await client.before_command("a", ELSEWHERE)
        if ends == "no":
            await ask("a")
        elif ends == "failed":
            client.play(UserMessage(content=[ToolResultBlock("a", "exit 1", True)]))
        else:
            client.play(result())
        await asyncio.sleep(0.01)
        await client.before_command("b", ELSEWHERE)
        await ask("b")
    assert folders(play, answer={**allow(), "answer": "deny"})["b"] == ELSEWHERE


# Beside the terminal


def test_results_go_into_a_busy_turn():
    waiting = ["[eyeball] Command 1 finished."]

    async def run():
        client = FakeClient()
        async with running(client, extra_context=lambda: waiting.pop() if waiting else None):
            # A helper would keep it to itself, so it waits for Claude.
            return [await client.after_tool(agent_id="helper"), await client.after_tool(), await client.after_tool()]
    assert asyncio.run(run()) == [
        {},
        {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "[eyeball] Command 1 finished."}},
        {},
    ]


def test_a_chat_does_not_look_like_a_terminal():
    terminal = {"EYEBALL_TERMINAL_SESSION": "s", "EYEBALL_REPLY_TOKEN": "t",
                "EYEBALL_REPLY_URL": "http://127.0.0.1:1/s/replies"}
    env = chat_env("c_1", "secret", "http://127.0.0.1:1/api/chats/c_1")
    assert chat_hook.in_terminal({**os.environ, **terminal}) is True
    assert chat_hook.in_terminal({**os.environ, **terminal, **env}) is False
    assert env == {
        "EYEBALL_CHAT_ID": "c_1", "EYEBALL_CHAT_TOKEN": "secret",
        "EYEBALL_CHAT_URL": "http://127.0.0.1:1/api/chats/c_1",
        "EYEBALL_TERMINAL_SESSION": "", "EYEBALL_REPLY_TOKEN": "", "EYEBALL_REPLY_URL": "",
    }
