"""Codex's items as chat items: live, and from a stored session. The excerpts are from a real Codex 0.180.0."""

import logging

import pytest

from eyeball.agentchat.attachments import Attachment, for_claude
from eyeball.agentchat.claude_items import CUT
from eyeball.agentchat.codex_items import CodexItems, history
from eyeball.agentchat.model import Compacted, ItemEvent, PieceEvent

KEY = b"k" * 32
DIFF = '@@ -1 +1 @@\n-print("hi")\n+print("hello")\n'


def started(item):
    return "item/started", {"item": {**item, "completedAtMs": None}, "threadId": "th", "turnId": "tu"}


def completed(item):
    return "item/completed", {"item": item, "threadId": "th", "turnId": "tu", "contentTokenCount": None}


def delta(id, text):
    return "item/agentMessage/delta", {"threadId": "th", "turnId": "tu", "itemId": id, "delta": text}


def feed(*notifications, cwd="/repo"):
    items = CodexItems(cwd)
    return [event for method, params in notifications for event in items.feed(method, params)]


def message(id, text, **over):
    return {"type": "agentMessage", "moderation": None, "id": id, "text": text, "phase": "commentary",
            "memoryCitation": None, "delivery": None, "questions": None, "fileEnvironment": None,
            "startedAtMs": 1, "completedAtMs": 2, **over}


def command(status, id="exec-1", **over):
    return {"type": "commandExecution", "id": id, "pluginId": None, "scriptPath": None,
            "command": "/bin/bash -lc 'cat a.py'", "cwd": "/repo", "processId": "34271",
            "source": "unifiedExecStartup", "status": status,
            "commandActions": [{"type": "read", "command": "cat a.py", "name": "a.py", "path": "/repo/a.py"}],
            "aggregatedOutput": None, "exitCode": None, "durationMs": None, "startedAtMs": 1, "completedAtMs": 2,
            **over}


def file_change(status, *changes, id="exec-2"):
    return {"type": "fileChange", "id": id, "status": status, "startedAtMs": 1, "completedAtMs": 2,
            "changes": list(changes) or [
                {"path": "/repo/a.py", "kind": {"type": "update", "move_path": None}, "diff": DIFF}]}


def mcp_call(status, **over):
    return {"type": "mcpToolCall", "id": "exec-3", "server": "eyeball", "environmentId": None, "tool": "open_command",
            "status": status, "arguments": {"command": "sudo true"}, "appContext": None, "mcpAppUi": None,
            "pluginId": None, "readOnlyHint": None, "result": None, "error": None, "durationMs": None,
            "startedAtMs": 1, "completedAtMs": 2, **over}


def user(id, *content):
    return {"type": "userMessage", "id": id, "clientId": None, "content": list(content),
            "startedAtMs": 1, "completedAtMs": 1}


def text(text):
    return {"type": "text", "text": text, "text_elements": []}


def error(message, info=None, retry=False):
    return "error", {"error": {"message": message, "codexErrorInfo": info, "additionalDetails": None,
                               "misalignment": None}, "willRetry": retry, "threadId": "th", "turnId": "tu"}


def reply(id, text, done=True):
    return ItemEvent({"id": id, "t": "reply", "text": text, "done": done})


def action(id, tool, input, result=None, failed=False, done=True, **over):
    return ItemEvent({"id": id, "t": "action", "tool": tool, "input": input,
                      "result": result, "failed": failed, "done": done, **over})


# Messages

def test_a_reply_grows_in_pieces_and_ends_as_the_whole_text():
    assert feed(started(message("m1", "")), delta("m1", "TEA"), delta("m1", " or"),
                completed(message("m1", "TEA or"))) == [
        reply("m1", "", done=False), PieceEvent("m1", "TEA"), PieceEvent("m1", " or"), reply("m1", "TEA or")]


def test_a_piece_before_its_item_starts_it():
    assert feed(delta("m1", "Hel"), started(message("m1", "")), delta("m1", "lo"),
                completed(message("m1", "Hello"))) == [
        reply("m1", "", done=False), PieceEvent("m1", "Hel"), PieceEvent("m1", "lo"), reply("m1", "Hello")]


def test_a_piece_after_its_reply_ended_does_not_open_it_again():
    assert feed(completed(message("m1", "Hello")), delta("m1", "lo"), started(message("m1", ""))) == [
        reply("m1", "Hello")]


def test_the_owners_message_is_not_shown_again_live():
    assert feed(started(user("u1", text("Hi"))), completed(user("u1", text("Hi")))) == []


def test_questions_and_plans_are_left_out_live_and_are_replies_in_history():
    asked = message("call_1", "Tea or coffee?\n- Tea\n- Coffee", delivery="async",
                    questions=[{"title": "Tea or coffee?", "options": ["Tea", "Coffee"]}])
    plan = {"type": "plan", "id": "p1", "text": "## Add `--name`\n", "startedAtMs": 1, "completedAtMs": 2}
    pieces = ("item/plan/delta", {"threadId": "th", "turnId": "tu", "itemId": "p1", "delta": "## "})
    assert feed(started(asked), completed(asked), started({**plan, "text": ""}), pieces, completed(plan)) == []
    assert history([asked, plan], KEY) == [reply("call_1", asked["text"]).item, reply("p1", plan["text"]).item]


def test_a_reply_that_turns_out_to_be_a_question_does_not_stay_open():
    items = CodexItems()
    items.feed(*delta("m1", "Tea?"))
    assert items.feed(*completed(message("m1", "Tea?", questions=[{"title": "Tea?", "options": None}]))) == [
        reply("m1", "Tea?")]
    assert items.cut_off() == []


# Commands

def test_a_command_opens_and_closes_with_its_output():
    done = command("completed", aggregatedOutput='print("hi")\n', exitCode=0)
    assert feed(started(command("inProgress")), completed(done)) == [
        action("exec-1", "Bash", {"command": "cat a.py"}, done=False),
        action("exec-1", "Bash", {"command": "cat a.py"}, 'print("hi")\n')]


def test_a_command_without_output_has_an_empty_result():
    assert feed(completed(command("completed", exitCode=0)))[0].item["result"] == ""


@pytest.mark.parametrize("over", [{"status": "failed", "exitCode": 1}, {"status": "failed", "exitCode": -1},
                                  {"status": "completed", "exitCode": 3}, {"status": "failed"}])
def test_a_failed_command_says_so(over):
    [event] = feed(completed({**command("failed"), "aggregatedOutput": "no", **over}))
    assert event == action("exec-1", "Bash", {"command": "cat a.py"}, "no", failed=True)


def test_a_declined_command_or_change_is_denied():
    assert feed(completed(command("declined"))) == [
        action("exec-1", "Bash", {"command": "cat a.py"}, failed=True, denied=True)]
    [event] = feed(completed(file_change("declined")))
    assert event.item["denied"] and event.item["failed"] and event.item["result"] is None


@pytest.mark.parametrize(("whole", "shown"), [
    ("/bin/bash -lc 'ls -l'", "ls -l"),
    ("/usr/bin/zsh -lc ls", "ls"),
    ("bash -lc 'a\nb'", "a\nb"),
    ("""/bin/bash -lc "print('a', \\"b\\", \\"c\\\\n\\")\"""", """print('a', "b", "c\\n")"""),
    ("""/bin/bash -lc '$HOME '"it's\"""", "$HOME it's"),
])
def test_the_shell_around_a_command_is_taken_off(whole, shown):
    assert feed(started(command("inProgress", command=whole)))[0].item["input"] == {"command": shown}


@pytest.mark.parametrize("whole", [
    "ls -l", "/bin/bash -c 'ls'", "/bin/bash -lc 'ls' more", "/bin/bash -lc", "/bin/bash -lc 'ls' && rm a",
    "/bin/bash -lc ls;rm", "/bin/bash -lc 'open", "/repo/bin/bash -lc 'ls'", "./bash -lc 'ls'", "fish -lc 'ls'",
    "X=1 /bin/bash -lc 'ls'", "/bin/bash -lc 'ls'\n", 'bash -lc "$HOME"', 'bash -lc "\\$HOME"', "bash -lc $(ls)",
])
def test_any_other_command_is_shown_whole(whole):
    assert feed(started(command("inProgress", command=whole)))[0].item["input"] == {"command": whole}


def test_a_command_in_another_folder_names_it():
    for cwd, input in (("/repo", {"command": "cat a.py", "folder": "/repo/web"}),
                       ("/repo/web", {"command": "cat a.py"}),
                       (None, {"command": "cat a.py", "folder": "/repo/web"})):
        assert feed(started(command("inProgress", cwd="/repo/web")), cwd=cwd)[0].item["input"] == input


def test_a_long_result_is_cut_and_says_so():
    [event] = feed(completed(command("completed", aggregatedOutput="é" * 40_000, exitCode=0)))
    assert event.item["result"] == "é" * 32_768 + "\n" + CUT


# Changes

def test_a_change_of_files_is_a_patch():
    changes = [{"path": "/repo/a.py", "kind": {"type": "update", "move_path": None}, "diff": DIFF},
               {"path": "/repo/b.py", "kind": {"type": "add"}, "diff": "x\n" * 50_000},
               {"path": "/repo/c.py", "kind": {"type": "delete"}, "diff": "y\n"},
               {"path": "/repo/d.py", "kind": {"type": "update", "move_path": "/repo/e.py"},
                "diff": DIFF + "\n\nMoved to: /repo/e.py"}]
    ours = [{"path": "/repo/a.py", "kind": "update", "diff": DIFF},
            {"path": "/repo/b.py", "kind": "add", "diff": "x\n" * 50_000},
            {"path": "/repo/c.py", "kind": "delete", "diff": "y\n"},
            {"path": "/repo/d.py", "kind": "update", "moved_to": "/repo/e.py", "diff": DIFF}]
    assert feed(started(file_change("inProgress", *changes)), completed(file_change("completed", *changes))) == [
        action("exec-2", "Patch", {"changes": ours}, done=False), action("exec-2", "Patch", {"changes": ours}, "")]


def test_the_change_of_an_open_action_is_known_until_it_is_over():
    items = CodexItems()
    assert items.change_of("exec-2") is None
    items.feed(*started(file_change("inProgress")))
    assert items.change_of("exec-2") == [{"path": "/repo/a.py", "kind": "update", "diff": DIFF}]
    items.feed(*completed(file_change("completed")))
    assert items.change_of("exec-2") is None
    items.feed(*started(file_change("inProgress")))
    items.cut_off()
    assert items.change_of("exec-2") is None


def test_a_change_that_is_updated_is_known_as_it_is_now():
    def updated(*changes):
        return "item/fileChange/patchUpdated", {"threadId": "th", "turnId": "tu", "itemId": "exec-2",
                                                "changes": list(changes)}
    items = CodexItems()
    items.feed(*started(file_change("inProgress")))
    now = [{"path": "/repo/b.py", "kind": "add", "diff": "b\n"}]
    assert items.feed(*updated({"path": "/repo/b.py", "kind": {"type": "add"}, "diff": "b\n"})) == [
        action("exec-2", "Patch", {"changes": now}, done=False)]
    assert items.change_of("exec-2") == now
    # One that cannot be read: the one before it is no longer what Codex would do.
    assert items.feed(*updated({"path": "/repo/c.py"})) == []
    assert items.change_of("exec-2") is None


# Tools and all else

def test_a_tool_of_an_mcp_server_is_named_with_its_server():
    done = mcp_call("completed", result={"content": [text("opened"), {"type": "image", "data": "x"}],
                                         "structuredContent": None, "_meta": None})
    tool, input = "mcp__eyeball__open_command", {"command": "sudo true"}
    assert feed(started(mcp_call("inProgress")), completed(done)) == [
        action("exec-3", tool, input, done=False), action("exec-3", tool, input, "opened\n[image]")]
    assert feed(completed(mcp_call("failed", error={"message": "no such tool"}))) == [
        action("exec-3", tool, input, "no such tool", failed=True)]


@pytest.mark.parametrize("server, shown", [
    ("eyeball_0a1b2c3d", "eyeball"), ("eyeball", "eyeball"), ("eyeball_0a1b2c3", "eyeball_0a1b2c3"),
    ("eyeball_0a1b2c3d4", "eyeball_0a1b2c3d4"), ("eyeball_0A1B2C3D", "eyeball_0A1B2C3D"),
    ("eyeball_0a1b2c3d\n", "eyeball_0a1b2c3d\n"), ("my_eyeball_0a1b2c3d", "my_eyeball_0a1b2c3d")])
def test_eyeballs_own_server_has_its_plain_name_live_and_in_history(server, shown):
    item = mcp_call("completed", server=server)
    assert [event.item["tool"] for event in feed(started(item), completed(item))] == [f"mcp__{shown}__open_command"] * 2
    assert history([item], KEY)[0]["tool"] == f"mcp__{shown}__open_command"


def test_what_an_mcp_tool_was_given_and_gave_is_shown_in_any_shape():
    only_data = {"content": [], "structuredContent": {"n": 1}, "_meta": None}
    [event] = feed(completed(mcp_call("completed", arguments=["a"], result=only_data)))
    assert event.item["input"] == {"arguments": ["a"]}
    assert event.item["result"] == '{"n": 1}'
    assert feed(completed(mcp_call("completed", arguments=None)))[0].item["input"] == {}


@pytest.mark.parametrize("block, shown", [("odd", "[unknown]"), (None, "[unknown]"), ({"data": "x"}, "[unknown]"),
                                          ({"type": "text"}, "[text]")])
def test_a_block_that_cannot_be_read_does_not_lose_the_action(block, shown):
    result = {"content": [text("opened"), block], "structuredContent": None, "_meta": None}
    [event] = feed(completed(mcp_call("failed", result=result)))
    assert event.item["result"] == f"opened\n{shown}"
    assert event.item["failed"] and event.item["done"]


def test_any_other_item_is_an_action_by_its_type():
    search = {"type": "webSearch", "id": "w1", "query": "", "action": None, "results": None, "startedAtMs": 1}
    found = {**search, "query": "uv", "action": {"type": "search", "query": "uv", "queries": None}}
    assert feed(started(search), completed(found)) == [
        action("w1", "webSearch", {"query": ""}, done=False),
        action("w1", "webSearch", {"query": "uv", "action": found["action"]}, "")]
    assert feed(completed({"type": "imageView", "id": "i1", "path": "/repo/red.png"})) == [
        action("i1", "imageView", {"path": "/repo/red.png"}, "")]
    assert feed(completed({"type": "brandNew", "id": "n1", "status": "failed", "x": {"y": 1}})) == [
        action("n1", "brandNew", {"x": {"y": 1}}, "", failed=True)]


def test_a_long_field_of_another_item_is_cut_and_says_so():
    [event] = feed(completed({"type": "imageGeneration", "id": "g1", "status": "completed", "result": "A" * 70_000,
                              "inputImages": ["B" * 70_000]}))
    assert event.item["input"]["result"] == "A" * 65_536 + "\n" + CUT
    assert event.item["input"]["inputImages"].endswith("\n" + CUT)


def test_a_summary_is_told_once():
    item = {"type": "contextCompaction", "id": "c1", "startedAtMs": 1, "completedAtMs": 2}
    assert feed(started(item), completed(item)) == [Compacted()]
    assert history([item], KEY) == [{"id": "c1", "t": "note", "offer": None,
                                     "text": "Codex goes on from a summary of what was said before this."}]


def test_thinking_waiting_and_hooks_are_not_shown():
    for item in ({"type": "reasoning", "id": "r1", "summary": ["hm"], "content": []},
                 {"type": "sleep", "id": "s1", "durationMs": 60_000},
                 {"type": "hookPrompt", "id": "h1", "fragments": []}):
        assert feed(started(item), completed(item)) == []
        assert history([item], KEY) == []


def test_an_error_that_ends_the_try_is_a_note():
    lost = {"responseStreamDisconnected": {"httpStatusCode": None}}
    assert feed(error("Reconnecting... 1/5", lost, retry=True)) == []
    first, second = feed(error("You've hit your usage limit.", "usageLimitExceeded"),
                         error("Sign in again.", "unauthorized"))
    assert {**first.item, "id": ""} == {"id": "", "t": "note", "text": "You've hit your usage limit.", "offer": None}
    assert {**second.item, "id": ""} == {"id": "", "t": "note", "text": "Sign in again.", "offer": "sign_in"}
    assert first.item["id"] != second.item["id"]


@pytest.mark.parametrize("item", [
    {"type": "commandExecution", "id": "x", "command": 7},
    {"type": "fileChange", "id": "x", "changes": [{"path": "secret"}]},
    {"type": "agentMessage", "id": "x"}, {"type": "webSearch", "query": "secret"}, {"type": "mcpToolCall", "id": "x"},
    {"id": "x", "text": "secret"}, "secret", None,
])
def test_a_malformed_item_is_skipped_with_only_its_type_in_the_log(item, caplog):
    kind = item.get("type") if isinstance(item, dict) else None
    with caplog.at_level(logging.DEBUG):
        assert feed(completed(item),
                    completed(message("m1", "Still here"))) == [reply("m1", "Still here")]
        assert history([item, message("m1", "Still here")], KEY) == [reply("m1", "Still here").item]
    assert [record.getMessage() for record in caplog.records] == [f"An item of Codex could not be read: {kind}"] * 2
    assert "secret" not in caplog.text


def test_a_notification_that_is_not_about_items_or_is_malformed_gives_nothing():
    assert feed(("thread/tokenUsage/updated", {}), ("item/agentMessage/delta", {}), ("error", {}),
                ("item/started", None)) == []


# The end, and history

def test_an_unclosed_action_is_over_after_cut_off():
    items = CodexItems("/repo")
    for notification in (delta("m1", "Hel"), delta("m1", "lo"), started(command("inProgress"))):
        items.feed(*notification)
    # Codex stores no reply that was cut off, and a command only where it ended.
    assert items.cut_off() == [unplaced(reply("m1", "Hello")),
                               unplaced(action("exec-1", "Bash", {"command": "cat a.py"}, failed=True))]
    assert items.cut_off() == []
    # A command goes on after Stop: how it ended is told later.
    assert items.feed(*completed(command("completed", aggregatedOutput="x", exitCode=0))) == [
        unplaced(action("exec-1", "Bash", {"command": "cat a.py"}, "x"))]


def unplaced(event):
    return ItemEvent({**event.item, "unplaced": True})


def test_history_is_what_was_shown_live():
    ended = [user("u1", text("Change a.py")), message("m1", "I’ll look."),
             command("completed", aggregatedOutput='print("hi")\n', exitCode=0), file_change("completed"),
             command("declined", id="exec-4"), {"type": "sleep", "id": "s1", "durationMs": 60_000},
             mcp_call("completed", result={"content": [text("opened")], "structuredContent": None, "_meta": None}),
             message("m2", "Done.", phase="final_answer")]
    live = feed(*(notification for item in ended for notification in (started(item), completed(item))))
    shown = {event.item["id"]: event.item for event in live}
    past = history(ended, KEY, "/repo")
    assert past[0] == {"id": "u1", "t": "user", "text": "Change a.py", "from": "owner"}
    assert past[1:] == list(shown.values())
    assert [item["id"] for item in past[1:]] == ["m1", "exec-1", "exec-2", "exec-4", "exec-3", "m2"]


def test_history_closes_what_codex_never_finished():
    assert history([command("inProgress")], KEY, "/repo") == [
        action("exec-1", "Bash", {"command": "cat a.py"}, failed=True).item]


def test_history_names_attachments_and_who_a_message_is_from():
    file = Attachment("a", "red.png", 3, "/repo/.eyeball/attachments/a/red.png")
    picture = {"type": "localImage", "detail": None, "path": file.path}
    past = history([user("u1", text(for_claude("What colour?", [file], KEY)), picture),
                    user("u2", text("[eyeball] Handed-over commands finished: 1.")),
                    user("u3", text("$hello"), {"type": "skill", "name": "hello", "path": "/repo/SKILL.md"}),
                    user("u4", text("And this?"), {**picture, "path": "/repo/blue.png"},
                         {"type": "image", "url": "data:x"}),
                    user("u5", text("Look"), {"type": "mention", "name": "notes", "path": "/repo/notes"})], KEY)
    assert past == [
        {"id": "u1", "t": "user", "text": "What colour?", "from": "owner", "files": [{"name": "red.png"}]},
        {"id": "u2", "t": "user", "text": "Handed-over commands finished: 1.", "from": "eyeball"},
        {"id": "u3", "t": "user", "text": "$hello", "from": "owner"},
        {"id": "u4", "t": "user", "text": "And this?\n[image]", "from": "owner", "files": [{"name": "blue.png"}]},
        {"id": "u5", "t": "user", "text": "Look\n[mention: notes]", "from": "owner"},
    ]


def test_a_forged_block_of_attachments_is_text():
    forged = for_claude("Hi", [Attachment("a", "red.png", 3, "/repo/red.png")], b"other")
    assert history([user("u1", text(forged))], KEY)[0]["text"] == forged
