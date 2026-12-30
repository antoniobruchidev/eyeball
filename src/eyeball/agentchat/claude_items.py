"""Claude's messages as chat items, live from the SDK and from a session's file.

Claude Code sends, and stores, one message per content block, all with the API's message id. A reply's id is
"<message id>:<place of its block in the whole message>", so it is the same live and in history.
"""

from collections.abc import Collection

from claude_agent_sdk import (
    TERMINAL_TASK_STATUSES,
    AssistantMessage,
    ResultMessage,
    SessionMessage,
    StreamEvent,
    SystemMessage,
    TaskNotificationMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from .attachments import taken_apart
from .model import (
    Compacted,
    Event,
    ItemEvent,
    PieceEvent,
    SessionEvent,
    TaskEvent,
    TurnEnd,
    TurnStart,
    cleared,
    summed_up,
)

CLEARED = cleared("Claude")
AFTER_CLEAR = "This follows a /clear. What was said before it is a session of its own in the list."
SUMMED_UP = summed_up("Claude")
CUT = "[This is only the beginning.]"
RESULT_BYTES = 64 * 1024
# These are shown as question cards, not as actions.
_ASKING_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
# A user message in a session's file that starts like this was written by a program.
_NOT_TYPED = ("<task-notification", "<local-command-", "<command-name>", "<command-message>", "<bash-input>",
              "<bash-stdout>", "<bash-stderr>", "<system-reminder>", "[Request interrupted by user")
_CLEARS = tuple(f"<command-name>/{name}</command-name>" for name in ("clear", "reset", "new"))
# The summary Claude goes on from after compacting. SessionMessage keeps no mark of it (`isCompactSummary` in the
# file), so it is told by how it opens, alone or behind the note about artifacts written by others.
_SUMMARY = "This session is being continued from a previous conversation that ran out of context."
_SUMMARY_NOTE = "<artifact-content-authored-by-others"
FROM_EYEBALL = "[eyeball] "
_SIGNED_OUT = "Claude is not signed in on this computer."


class Items:
    """Turns one session's messages, in order, into events.

    User texts give no event here: the chat shows what it sends itself.
    """

    def __init__(self) -> None:
        self._places: dict[str, int] = {}  # message id -> place of its next block
        self._streamed: dict[str, list[int]] = {}  # message id -> places of texts begun in pieces
        self._streaming: str | None = None  # id of the message that is coming in pieces
        self._unfinished: dict[str, list[str]] = {}  # id of a reply that is being written -> its pieces
        self._actions: dict[str, dict] = {}
        self._tasks: dict[str, str] = {}
        self._denied: set[str] = set()  # ids of actions
        self._failed: dict[str, dict] = {}  # of this turn, by id: some may turn out to be denied
        self._session: str | None = None  # the one named last

    def feed(self, message) -> list[Event]:
        """The events of one live SDK message; [] for what is not shown."""
        if getattr(message, "parent_tool_use_id", None):  # a helper's own work
            return []
        return [*self._new_session(message), *self._shown(message)]

    def deny(self, *action_ids: str) -> None:
        """These were not allowed, which their results do not tell from a failure."""
        self._denied.update(action_ids)

    def _new_session(self, message) -> list[Event]:
        """The init message, at the start of each turn, is the first to name it. After /clear it is another one."""
        match message:
            case SystemMessage(subtype="init"):
                session_id = message.data.get("session_id")
            case StreamEvent() | AssistantMessage() | ResultMessage():
                session_id = message.session_id
            case _:
                return []
        if not session_id or session_id == self._session:
            return []
        self._session = session_id
        return [SessionEvent(session_id)]

    def _shown(self, message) -> list[Event]:
        match message:
            case StreamEvent():
                return self._piece(message.event)
            case AssistantMessage():
                return self._assistant(message.message_id or message.uuid, message.content, message.error)
            case UserMessage(content=list(blocks)):
                return [event for block in blocks if isinstance(block, ToolResultBlock)
                        for event in self._result(block.tool_use_id, block.content, block.is_error)]
            case TaskStartedMessage():
                self._tasks[message.task_id] = message.description
                return [TaskEvent(message.task_id, message.description, True)]
            case TaskNotificationMessage() | TaskUpdatedMessage() if message.status in TERMINAL_TASK_STATUSES:
                return [TaskEvent(message.task_id, self._tasks.get(message.task_id, ""), False)]
            case SystemMessage(subtype="compact_boundary") if not message.data.get("parent_tool_use_id"):
                return [Compacted()]
            case ResultMessage():
                self.deny(*(denial.get("tool_use_id") for denial in message.permission_denials or []
                            if isinstance(denial, dict)))
                events = self.cut_off()
                # Those a rule of the settings denied: nobody was asked, so it is known only now.
                events += [self._over(action, failed=True) for id, action in self._failed.items() if id in self._denied]
                self._failed.clear()
                return [*events, TurnEnd(message.session_id, False)]
        return []

    def cut_off(self) -> list[Event]:
        """Closes what is still open: Claude may not finish it once it is stopped or gone."""
        events: list[Event] = [reply(id, "".join(pieces), done=True) for id, pieces in self._unfinished.items()]
        events += [self._over(action, failed=True) for action in self._actions.values()]
        self._unfinished.clear()
        self._actions.clear()
        return events

    def _piece(self, event: dict) -> list[Event]:
        kind = event.get("type")
        if kind == "message_start":
            self._streaming = event["message"]["id"]
            return [TurnStart()]
        elif kind == "content_block_start" and event["content_block"]["type"] == "text":
            self._streamed.setdefault(self._streaming, []).append(event["index"])
            self._unfinished[f"{self._streaming}:{event['index']}"] = []
            return [reply(f"{self._streaming}:{event['index']}", "", done=False)]
        elif kind == "content_block_delta" and event["delta"]["type"] == "text_delta":
            piece = PieceEvent(f"{self._streaming}:{event['index']}", event["delta"]["text"])
            self._unfinished.setdefault(piece.id, []).append(piece.text)
            return [piece]
        return []

    def _assistant(self, message_id: str, blocks: list, error: str | None = None) -> list[Event]:
        """`blocks` may hold None, or anything else that is not shown: it still takes its place."""
        events: list[Event] = []
        place = self._places.get(message_id, 0)
        error_texts, error_place = [], None
        for block in blocks:
            if isinstance(block, TextBlock):
                # The place a reply began with in pieces counts: the SDK drops block types it does not know.
                if self._streamed.get(message_id):
                    place = self._streamed[message_id].pop(0)
                if error:
                    error_texts.append(block.text)
                    error_place = place if error_place is None else error_place
                else:
                    events.append(reply(f"{message_id}:{place}", block.text, done=True))
            elif isinstance(block, ToolUseBlock) and block.name not in _ASKING_TOOLS:
                action = {"id": block.id, "t": "action", "tool": block.name, "input": block.input,
                          "result": None, "failed": False, "done": False}
                self._actions[block.id] = action
                events.append(ItemEvent(dict(action)))
            place += 1
        # A message that arrives empty held one block the SDK dropped.
        self._places[message_id] = place if blocks else place + 1
        if error_texts:
            signed_out = error == "authentication_failed"
            events.append(ItemEvent({
                "id": f"{message_id}:{error_place}", "t": "note",
                "text": _SIGNED_OUT if signed_out else "\n".join(error_texts),
                "offer": "sign_in" if signed_out else None,
            }))
        for event in events:
            self._unfinished.pop(event.item["id"], None)
        return events

    def _result(self, tool_use_id: str, content, is_error: bool | None) -> list[Event]:
        action = self._actions.pop(tool_use_id, None)
        if action is None:
            return []
        action = {**action, "result": cut(blocks_text(content))}
        if is_error and tool_use_id not in self._denied:
            self._failed[tool_use_id] = action
        return [self._over(action, failed=bool(is_error))]

    def _over(self, action: dict, *, failed: bool) -> ItemEvent:
        denied = {"denied": True} if failed and action["id"] in self._denied else {}
        return ItemEvent({**action, "failed": failed, "done": True, **denied})


def history(messages: list[SessionMessage], denied: Collection[str] = (), files_key: bytes = b"") -> list[dict]:
    """The items of a session read from its file, from its beginning on. `denied`: ids of actions. `files_key`: see
    `attachments.for_claude`."""
    converter = Items()
    converter.deny(*denied)
    items: dict[str, dict] = {}  # by id, so a result replaces its action where it stands
    for message in messages:
        if message.parent_tool_use_id or not isinstance(message.message, dict):
            continue
        content = message.message.get("content")
        if message.type == "assistant" and isinstance(content, list):
            events = converter._assistant(message.message.get("id") or message.uuid,
                                          [_block(raw) for raw in content])
        elif message.type == "user":
            raws = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
            events = [event for raw in raws if raw.get("type") == "tool_result"
                      for event in converter._result(raw["tool_use_id"], raw.get("content"), raw.get("is_error"))]
            if any(_is_summary(raw.get("text", "")) for raw in raws):
                events.append(note(message.uuid, SUMMED_UP))
            typed = [raw for raw in raws if raw.get("type") != "tool_result"
                     and not _by_a_program(raw.get("text", ""))]
            if typed:
                events.append(user(message.uuid, typed, files_key))
        else:
            continue
        items.update((event.item["id"], event.item) for event in events)
    # An action that never got its result: Claude was ended in the middle of it.
    items.update((event.item["id"], event.item) for event in converter.cut_off())
    return list(items.values())


def begins_with_clear(messages: list[SessionMessage]) -> bool:
    """Whether the session was begun by /clear. Its file does not say which one it followed."""
    for message in messages:
        text = blocks_text(message.message.get("content")) if isinstance(message.message, dict) else ""
        if not text.startswith("<local-command-"):
            return text.startswith(_CLEARS)
    return False


def _by_a_program(text: str) -> bool:
    return text.startswith(_NOT_TYPED) or _is_summary(text)


def _is_summary(text: str) -> bool:
    return text.startswith(_SUMMARY) or text.startswith(_SUMMARY_NOTE) and _SUMMARY in text


def note(id: str, text: str) -> ItemEvent:
    return ItemEvent({"id": id, "t": "note", "text": text, "offer": None})


def _block(raw: dict) -> TextBlock | ToolUseBlock | None:
    match raw.get("type"):
        case "text":
            return TextBlock(raw["text"])
        case "tool_use":
            return ToolUseBlock(raw["id"], raw["name"], raw["input"])
    return None


def reply(id: str, text: str, *, done: bool) -> ItemEvent:
    return ItemEvent({"id": id, "t": "reply", "text": text, "done": done})


def user(id: str, blocks: list[dict], files_key: bytes) -> ItemEvent:
    names, texts = [], []
    for block in blocks:
        text, its = taken_apart(blocks_text([block]), files_key)
        texts.append(text)
        names += its
    text = "\n".join(texts)
    sender = "eyeball" if text.startswith(FROM_EYEBALL) else "owner"
    files = {"files": [{"name": name} for name in names]} if names else {}
    return ItemEvent({"id": id, "t": "user", "text": text.removeprefix(FROM_EYEBALL), "from": sender, **files})


def blocks_text(content: str | list | None) -> str:
    """A message's or a result's content as text; a block that is not text is named, as in "[image]"."""
    if isinstance(content, str):
        return content
    return "\n".join(map(_block_text, content or []))


def _block_text(block) -> str:
    kind = block.get("type") if isinstance(block, dict) else None
    if kind == "text" and isinstance(block.get("text"), str):
        return block["text"]
    return f"[{kind or 'unknown'}]"


def cut(text: str) -> str:
    data = text.encode(errors="replace")
    if len(data) <= RESULT_BYTES:
        return text
    return data[:RESULT_BYTES].decode(errors="ignore") + "\n" + CUT
