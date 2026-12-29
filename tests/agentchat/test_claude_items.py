"""Claude's messages as chat items: live from the SDK, and from a session's file."""

from claude_agent_sdk import (
    TERMINAL_TASK_STATUSES,
    AssistantMessage,
    ConversationResetMessage,
    ResultMessage,
    SessionMessage,
    StreamEvent,
    SystemMessage,
    TaskNotificationMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from eyeball.agentchat.claude_items import CUT, SUMMED_UP, Items, history
from eyeball.agentchat.model import Compacted, ItemEvent, PieceEvent, SessionEvent, TaskEvent, TurnEnd, TurnStart


def assistant(*blocks, mid="m1", **kw):
    return AssistantMessage(content=list(blocks), model="claude", message_id=mid, **kw)


def stream(event, parent=None):
    return StreamEvent(uuid="u", session_id="s", event=event, parent_tool_use_id=parent)


def message_start(mid="m1"):
    return stream({"type": "message_start", "message": {"id": mid}})


def block_start(index, kind="text"):
    return stream({"type": "content_block_start", "index": index, "content_block": {"type": kind}})


def delta(index, text):
    return stream({"type": "content_block_delta", "index": index,
                   "delta": {"type": "text_delta", "text": text}})


def result(tool_use_id, content, is_error=None, **kw):
    return UserMessage(content=[ToolResultBlock(tool_use_id, content, is_error)], **kw)


def turn_result(denials):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                         session_id="s", permission_denials=denials)


def feed_all(*messages):
    items = Items()
    return [event for message in messages for event in items.feed(message)]


def feed(*messages):
    """Without the session's name, which only its own tests are about."""
    return [event for event in feed_all(*messages) if not isinstance(event, SessionEvent)]


def reply(id, text, done=True):
    return ItemEvent({"id": id, "t": "reply", "text": text, "done": done})


def action(id, tool, input, result=None, failed=False, done=False):
    return ItemEvent({"id": id, "t": "action", "tool": tool, "input": input,
                      "result": result, "failed": failed, "done": done})


def stored(type, content, uuid="u1", mid=None, **kw):
    message = {"role": type, "content": content}
    if mid:
        message["id"] = mid
    return SessionMessage(type=type, uuid=uuid, session_id="s", message=message, **kw)


def test_a_message_that_begins_shows_that_a_turn_runs():
    assert feed(message_start()) == [TurnStart()]
    helper = stream({"type": "message_start", "message": {"id": "h"}}, parent="t1")
    assert feed(helper) == []


def test_a_reply_grows_in_pieces_and_ends_as_the_whole_text():
    assert feed(message_start(), block_start(0), delta(0, "Hel"), delta(0, "lo"),
                assistant(TextBlock("Hello"))) == [
        TurnStart(),
        reply("m1:0", "", done=False),
        PieceEvent("m1:0", "Hel"),
        PieceEvent("m1:0", "lo"),
        reply("m1:0", "Hello"),
    ]


def test_a_reply_without_pieces_is_shown_too():
    assert feed(assistant(TextBlock("Theme set to dark"))) == [reply("m1:0", "Theme set to dark")]


def test_a_message_split_by_block_counts_places_across_the_parts():
    # Claude Code sends one AssistantMessage per content block, all with the same message id.
    events = feed(
        message_start(),
        block_start(0, "thinking"), assistant(ThinkingBlock("hm", "sig")),
        block_start(1), delta(1, "First"), assistant(TextBlock("First")),
        block_start(2, "tool_use"), assistant(ToolUseBlock("t1", "Read", {})),
        block_start(3), delta(3, "Last"), assistant(TextBlock("Last")),
    )
    done = [e.item["id"] for e in events if isinstance(e, ItemEvent) and e.item.get("done")]
    assert done == ["m1:1", "m1:3"]
    assert [e.id for e in events if isinstance(e, PieceEvent)] == ["m1:1", "m1:3"]


def test_a_block_the_sdk_drops_does_not_move_the_places():
    # redacted_thinking is not one of the SDK's block types: its message arrives empty.
    events = feed(message_start(), block_start(0, "redacted_thinking"), assistant(),
                  block_start(1), assistant(TextBlock("Hi")))
    assert events == [TurnStart(), reply("m1:1", "", done=False), reply("m1:1", "Hi")]
    assert feed(assistant(), assistant(TextBlock("Hi"))) == [reply("m1:1", "Hi")]


def test_an_action_opens_with_its_input_and_closes_with_its_result():
    assert feed(assistant(ToolUseBlock("t1", "Bash", {"command": "ls"})), result("t1", "a.py")) == [
        action("t1", "Bash", {"command": "ls"}),
        action("t1", "Bash", {"command": "ls"}, result="a.py", done=True),
    ]


def test_a_failed_action_says_so():
    events = feed(assistant(ToolUseBlock("t1", "Bash", {})), result("t1", "no such file", True))
    assert events[-1] == action("t1", "Bash", {}, result="no such file", failed=True, done=True)


def test_result_blocks_that_are_not_text_are_named():
    content = [{"type": "text", "text": "seen"}, {"type": "image", "source": {}}]
    events = feed(assistant(ToolUseBlock("t1", "Read", {})), result("t1", content))
    assert events[-1].item["result"] == "seen\n[image]"


def test_a_long_result_is_cut_and_says_so():
    events = feed(assistant(ToolUseBlock("t1", "Read", {})), result("t1", "é" * 40_000))
    assert events[-1].item["result"] == "é" * 32_768 + "\n" + CUT
    exact = "x" * 65_536
    events = feed(assistant(ToolUseBlock("t2", "Read", {})), result("t2", exact))
    assert events[-1].item["result"] == exact


def test_what_a_helper_writes_is_not_shown():
    items = Items()
    for message in (
        assistant(TextBlock("x"), ToolUseBlock("t9", "Read", {}), parent_tool_use_id="t1"),
        result("t9", "x", parent_tool_use_id="t1"),
        stream({"type": "message_start", "message": {"id": "h"}}, parent="t1"),
        stream({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
               parent="t1"),
    ):
        assert items.feed(message) == []


def test_thinking_is_not_shown():
    assert feed(message_start(), block_start(0, "thinking"),
                stream({"type": "content_block_delta", "index": 0,
                        "delta": {"type": "thinking_delta", "thinking": "hm"}}),
                assistant(ThinkingBlock("hm", "sig"))) == [TurnStart()]


def test_questions_and_plans_are_not_shown_twice():
    for tool in ("AskUserQuestion", "ExitPlanMode"):
        assert feed(assistant(ToolUseBlock("t1", tool, {})), result("t1", "Coffee")) == []


def test_background_work_starts_and_ends_from_either_message():
    started = TaskStartedMessage(subtype="task_started", data={}, task_id="b1",
                                 description="dev server", uuid="u", session_id="s")
    for status in TERMINAL_TASK_STATUSES:
        for ended in (
            TaskNotificationMessage(subtype="task_notification", data={}, task_id="b1",
                                    status=status, output_file="", summary="over",
                                    uuid="u", session_id="s"),
            TaskUpdatedMessage(subtype="task_updated", data={}, task_id="b1",
                               patch={"status": status}, status=status),
        ):
            assert feed(started, ended) == [TaskEvent("b1", "dev server", True),
                                            TaskEvent("b1", "dev server", False)]
    running = TaskUpdatedMessage(subtype="task_updated", data={}, task_id="b1",
                                 patch={"status": "running"}, status="running")
    assert feed(started, running) == [TaskEvent("b1", "dev server", True)]


def test_errors_become_notes():
    events = feed(assistant(TextBlock("Please run /login"), error="authentication_failed"))
    assert events == [ItemEvent({"id": "m1:0", "t": "note", "offer": "sign_in",
                                 "text": "Claude is not signed in on this computer."})]
    events = feed(assistant(TextBlock("Limit reached, resets at 5pm"), mid="m2", error="rate_limit"))
    assert events == [ItemEvent({"id": "m2:0", "t": "note", "offer": None,
                                 "text": "Limit reached, resets at 5pm"})]


def named(session_id):
    """Each kind of message that names the session, in the order they come in a turn."""
    return [SystemMessage(subtype="init", data={"session_id": session_id}),
            StreamEvent(uuid="u", session_id=session_id, event={"type": "message_start", "message": {"id": "m1"}}),
            assistant(TextBlock("Hi"), session_id=session_id),
            ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                          session_id=session_id)]


def test_the_first_message_that_names_a_session_tells_it_before_all_else():
    for place in range(4):
        events = feed_all(*named("s1")[place:])
        assert events[0] == SessionEvent("s1")
        assert [event for event in events if isinstance(event, SessionEvent)] == [SessionEvent("s1")]
        assert events[-1] == TurnEnd("s1", False)


def test_a_new_session_after_clear_is_told_once():
    reset = ConversationResetMessage(new_conversation_id="c2", uuid="u", session_id="s1")
    events = feed_all(*named("s1"), reset, *named("s2"), *named("s2"))
    assert [event for event in events if isinstance(event, SessionEvent)] == [SessionEvent("s1"), SessionEvent("s2")]
    assert events.index(SessionEvent("s2")) == events.index(TurnEnd("s1", False)) + 1


def test_a_helper_or_a_message_without_a_name_tells_no_session():
    helper = StreamEvent(uuid="u", session_id="h", event={"type": "message_start", "message": {"id": "h"}},
                         parent_tool_use_id="t1")
    assert feed_all(helper, assistant(TextBlock("Hi"), session_id="h", parent_tool_use_id="t1")) == []
    assert feed_all(SystemMessage(subtype="init", data={}), assistant(TextBlock("Hi"))) == [reply("m1:0", "Hi")]


def test_the_end_of_a_turn_names_the_session():
    done = ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                         num_turns=1, session_id="s2")
    assert feed(done) == [TurnEnd("s2", False)]


def test_the_end_of_a_turn_closes_what_was_cut_off():
    done = ResultMessage(subtype="error_during_execution", duration_ms=1, duration_api_ms=1,
                         is_error=True, num_turns=1, session_id="s")
    events = feed(message_start(), assistant(ToolUseBlock("t1", "Bash", {"command": "sleep 9"})),
                  block_start(1), delta(1, "Hel"), delta(1, "lo"), done)
    assert events[-3:] == [
        reply("m1:1", "Hello"),
        action("t1", "Bash", {"command": "sleep 9"}, failed=True, done=True),
        TurnEnd("s", False),
    ]
    # Once: the next turn has nothing left to close.
    assert feed(message_start(), block_start(0), delta(0, "Hi"), done, done)[-2:] == [TurnEnd("s", False)] * 2


def test_a_finished_reply_is_not_closed_again():
    items = Items()
    for message in (message_start(), block_start(0), delta(0, "Hi"), assistant(TextBlock("Hi")),
                    assistant(ToolUseBlock("t1", "Read", {})), result("t1", "x"),
                    message_start("m2"), block_start(0), assistant(TextBlock("No"), mid="m2", error="rate_limit")):
        items.feed(message)
    assert items.cut_off() == []


def test_history_gives_the_same_items_as_live():
    live = feed(
        message_start(),
        block_start(0, "thinking"), assistant(ThinkingBlock("hm", "sig")),
        block_start(1), delta(1, "Looking."), assistant(TextBlock("Looking.")),
        block_start(2, "tool_use"), assistant(ToolUseBlock("t1", "Read", {"file_path": "a"})),
        result("t1", [{"type": "text", "text": "body"}]),
        block_start(3), delta(3, "Done."), assistant(TextBlock("Done.")),
        message_start("m2"),
        block_start(0, "redacted_thinking"), assistant(mid="m2"),
        block_start(1), assistant(TextBlock("Bye."), mid="m2"),
    )
    live_items = {e.item["id"]: e.item for e in live if isinstance(e, ItemEvent)}

    def part(uuid, block, mid="m1"):
        return stored("assistant", [block], uuid=uuid, mid=mid)

    past = history([
        stored("user", "Read a", uuid="p1"),
        part("a1", {"type": "thinking", "thinking": "hm", "signature": "sig"}),
        part("a2", {"type": "text", "text": "Looking."}),
        part("a3", {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a"}}),
        stored("user", [{"type": "tool_result", "tool_use_id": "t1",
                         "content": [{"type": "text", "text": "body"}]}], uuid="r1"),
        part("a4", {"type": "text", "text": "Done."}),
        part("a5", {"type": "redacted_thinking", "data": "x"}, mid="m2"),
        part("a6", {"type": "text", "text": "Bye."}, mid="m2"),
    ])
    assert past[0] == {"id": "p1", "t": "user", "text": "Read a", "from": "owner"}
    assert past[1:] == list(live_items.values())
    assert [item["id"] for item in past[1:]] == ["m1:1", "t1", "m1:3", "m2:1"]


def test_history_leaves_out_what_no_person_wrote():
    past = history([
        stored("user", "<task-notification>x</task-notification>", uuid="a"),
        stored("user", "<local-command-stdout>x</local-command-stdout>", uuid="b"),
        stored("user", "<command-name>/clear</command-name>", uuid="c"),
        stored("user", "<command-message>init</command-message>", uuid="c1"),
        stored("user", "<bash-input>ls</bash-input>", uuid="c2"),
        stored("user", "<bash-stdout>a.py</bash-stdout>", uuid="c3"),
        stored("user", "<bash-stderr>no</bash-stderr>", uuid="c4"),
        stored("user", [{"type": "text", "text": "<system-reminder>x</system-reminder>"}], uuid="d"),
        stored("user", [{"type": "text", "text": "<system-reminder>x</system-reminder>"},
                        {"type": "text", "text": "hello"}], uuid="e"),
        stored("user", "[eyeball] Handed-over commands finished: 1.", uuid="f"),
        stored("user", "<b> is not bold here", uuid="g"),
        stored("user", "from a helper", uuid="h", parent_tool_use_id="t1"),
    ])
    assert past == [
        {"id": "e", "t": "user", "text": "hello", "from": "owner"},
        {"id": "f", "t": "user", "text": "Handed-over commands finished: 1.", "from": "eyeball"},
        {"id": "g", "t": "user", "text": "<b> is not bold here", "from": "owner"},
    ]


def test_history_shows_a_summary_only_as_a_note_and_leaves_out_interruptions():
    summary = "This session is being continued from a previous conversation that ran out of context."
    preamble = "<artifact-content-authored-by-others/>\nThe summarized conversation included ...\n"
    stopped = [{"type": "text", "text": "[Request interrupted by user]"}]
    for_a_tool = [{"type": "text", "text": "[Request interrupted by user for tool use]"}]
    quoting = f'Why does it say "[Request interrupted by user" and "{summary}"?'
    past = history([
        stored("user", summary + " The conversation is summarized below:", uuid="a"),
        stored("user", preamble + summary, uuid="b"),
        stored("user", stopped, uuid="c"),
        stored("user", for_a_tool, uuid="d"),
        stored("user", quoting, uuid="e"),
    ])
    assert past == [{"id": id, "t": "note", "text": SUMMED_UP, "offer": None} for id in "ab"] + [
        {"id": "e", "t": "user", "text": quoting, "from": "owner"}]


def test_compacting_is_told_when_it_happens():
    assert feed(SystemMessage(subtype="compact_boundary", data={"uuid": "u1", "compact_metadata": {}})) == [
        Compacted()]
    assert feed(SystemMessage(subtype="compact_boundary", data={"parent_tool_use_id": "t1"})) == []  # a helper's


def test_an_action_the_owner_denied_says_so_live_and_in_history():
    def use(id):
        return ToolUseBlock(id, "Bash", {})
    items = Items()
    items.feed(assistant(use("t1"), use("t2"), use("t3")))
    items.deny("t1")
    items.deny("t3")
    [denied] = items.feed(result("t1", "The owner said no.", True))
    [failed] = items.feed(result("t2", "exit 1", True))
    assert denied.item["denied"] is True and denied.item["failed"] is True
    assert "denied" not in failed.item
    [cut] = items.cut_off()
    assert cut.item["denied"] is True

    items = Items()  # by a rule of the settings: nobody was asked, and only the end of the turn tells it
    items.feed(assistant(use("t1"), use("t2"), use("t3")))
    items.feed(result("t1", "Permission denied", True))
    items.feed(result("t2", "exit 1", True))
    ended = items.feed(turn_result([{"tool_name": "Bash", "tool_use_id": id} for id in ("t1", "t3", "gone")] + ["odd"]))
    assert [(event.item["id"], event.item.get("denied")) for event in ended if isinstance(event, ItemEvent)] == [
        ("t3", True), ("t1", True)]
    assert isinstance(ended[-1], TurnEnd)
    assert not any(isinstance(event, ItemEvent) for event in items.feed(turn_result([{"tool_use_id": "t1"}])))

    stored_items = history([
        stored("assistant", [{"type": "tool_use", "id": id, "name": "Bash", "input": {}} for id in ("t1", "t2")], mid="m1"),
        stored("user", [{"type": "tool_result", "tool_use_id": id, "content": "no", "is_error": True}
                        for id in ("t1", "t2")], uuid="u1"),
    ], denied={"t1"})
    assert [item.get("denied") for item in stored_items] == [True, None]


def test_an_unknown_message_is_ignored():
    assert feed(SystemMessage(subtype="init", data={}), object()) == []
    assert history([stored("assistant", "not a list", mid="m1")]) == []


def test_an_action_cut_off_in_history_is_closed_where_it_stands():
    items = history([
        stored("assistant", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}], mid="m1"),
        stored("user", "Go on", uuid="u2"),
    ])
    assert items == [action("t1", "Bash", {}, failed=True, done=True).item,
                     {"id": "u2", "t": "user", "text": "Go on", "from": "owner"}]
