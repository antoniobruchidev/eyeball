"""Codex's items as chat items, live from its notifications and from a stored session.

An item has the same id live and in history. Their types: `ThreadItem` of `codex app-server generate-ts`.
"""

import json
import logging
import os
import re
import secrets
import shlex
from collections.abc import Iterable
from pathlib import Path

from .claude_items import RESULT_BYTES, blocks_text, cut, note, reply, user
from .model import Compacted, Event, ItemEvent, PieceEvent, summed_up

log = logging.getLogger(__name__)

_NOT_SHOWN = {"reasoning", "sleep", "hookPrompt"}
# Of an item that has no form of its own: what is not shown as its input.
_NOT_INPUT = {"type", "id", "status", "startedAtMs", "completedAtMs"}
# A shell of the system, `-lc` and one argument, quoted in a way that `shlex` reads as the shell does.
_IN_A_SHELL = re.compile(r"""(?:/bin/|/usr/bin/|/usr/local/bin/|/opt/homebrew/bin/)?(?:ba|z)?sh\ -lc\ (
    (?: [\w@%+=:,./-] | '[^']*' | "(?:[^"\\$`] | \\["\\])*" | \\['"\\] )+ )""", re.VERBOSE)


# The name of Eyeball's own tool server, as `new_server_name` makes it.
_OUR_SERVER = re.compile(r"eyeball_[0-9a-f]{8}")


def new_server_name() -> str:
    """One that a repo's configuration cannot name: Codex joins two servers of one name, and what the repo sets for its
    own, such as PYTHONPATH, would get into ours."""
    return f"eyeball_{secrets.token_hex(4)}"


class CodexItems:
    """Turns one session's notifications, in order, into events.

    Turns, the session and background work are not told from here. The owner's messages give no event: the chat shows
    what it sends itself. Nor do plans and messages with questions, which are asked.
    """

    def __init__(self, cwd: str | Path | None = None) -> None:
        """`cwd`: the chat's folder. A command in another one names it; without `cwd` each does."""
        self._cwd = cwd
        self._unfinished: dict[str, list[str]] = {}  # id of a reply that is being written -> its pieces
        self._ended: set[str] = set()  # ids of replies: a late piece does not open them again
        self._actions: dict[str, dict] = {}  # those not over yet
        self._changes: dict[str, list[dict]] = {}  # of those that change files
        self._calls: dict[str, tuple[str, str]] = {}  # of those that use a server's tool: both as Codex names them
        self._denied: set[str] = set()  # ids of actions that were not allowed
        self._unplaced: set[str] = set()  # ids of what was cut off
        self._errors = 0

    def feed(self, method: str, params: dict) -> list[Event]:
        """The events of one notification; [] for what is not shown or cannot be read."""
        try:
            match method:
                case "item/started":
                    return self._started(params["item"])
                case "item/completed":
                    return self._completed(params["item"])
                case "item/agentMessage/delta":
                    return self._piece(_text(params["itemId"]), _text(params["delta"]))
                case "item/fileChange/patchUpdated":
                    return self._changed(params["itemId"], params)
                case "error":
                    return self._error(params)
        except Exception:  # whatever Codex sends, the chat goes on. The error's text may have some of it.
            _skipped(params.get("item") if isinstance(params, dict) else None)
        return []

    def cut_off(self) -> list[Event]:
        """Closes what is still open. A command may go on after that: its end is then told as any other.

        Codex never stores such a reply, and stores the command where it ended, after what was said meanwhile."""
        self._unplaced.update(self._unfinished, self._actions)
        events: list[Event] = [ItemEvent({**reply(id, "".join(pieces), done=True).item, **self._place(id)})
                               for id, pieces in self._unfinished.items()]
        events += [ItemEvent({**action, "failed": True, "done": True, **self._denial(id), **self._place(id)})
                   for id, action in self._actions.items()]
        self._ended.update(self._unfinished)
        self._unfinished.clear()
        self._actions.clear()
        self._calls.clear()
        self._changes.clear()
        return events

    def change_of(self, item_id: str) -> list[dict] | None:
        """What that open action would change in files, as in its input; None if that is not known."""
        return self._changes.get(item_id) or None

    def command_of(self, item_id: str) -> dict | None:
        """The input of that open action, if it is a command: without a `folder` it runs in the chat's."""
        action = self._actions.get(item_id)
        return dict(action["input"]) if action and action["tool"] == "Bash" else None

    def input_of(self, server: str, tool: str) -> dict | None:
        """What the open call of that tool was given. `server`: Codex's name for it, not the one that is shown. None also
        if there are several."""
        calls = [id for id, call in self._calls.items() if call == (server, tool)]
        return self._actions[calls[0]]["input"] if len(calls) == 1 else None

    def deny(self, item_id: str) -> None:
        """That action was not allowed: if it fails, it is for that."""
        self._denied.add(item_id)

    def _denial(self, id: str) -> dict:
        return {"denied": True} if id in self._denied else {}

    def _place(self, id: str) -> dict:
        return {"unplaced": True} if id in self._unplaced else {}

    def _started(self, item: dict) -> list[Event]:
        id = _text(item["id"])
        match _text(item["type"]):
            case "agentMessage":
                if item.get("questions") or id in self._unfinished or id in self._ended:
                    return []
                text = _text(item["text"])
                self._unfinished[id] = [text]
                return [reply(id, text, done=False)]
            case "userMessage" | "plan" | "contextCompaction":
                return []
            case kind if kind in _NOT_SHOWN:
                return []
        self._changes.pop(id, None)
        action = self._action(item)
        self._actions[id] = action
        if action["tool"] == "Patch":
            self._changes[id] = action["input"]["changes"]
        if item["type"] == "mcpToolCall":
            self._calls[id] = item["server"], item["tool"]
        return [ItemEvent(dict(action))]

    def _completed(self, item: dict) -> list[Event]:
        id = _text(item["id"])
        match _text(item["type"]):
            case "agentMessage":
                asks = item.get("questions") and id not in self._unfinished
                event = reply(id, _text(item["text"]), done=True)
                self._unfinished.pop(id, None)
                self._ended.add(id)
                return [] if asks else [event]
            case "contextCompaction":
                return [Compacted()]
            case "userMessage" | "plan":
                return []
            case kind if kind in _NOT_SHOWN:
                return []
        outcome = _outcome(item)
        event = ItemEvent({**self._action(item), **outcome, **(self._denial(id) if outcome["failed"] else {}),
                           **self._place(id)})
        self._actions.pop(id, None)
        self._calls.pop(id, None)
        self._changes.pop(id, None)
        return [event]

    def _piece(self, id: str, text: str) -> list[Event]:
        if id in self._ended:
            return []
        begins = [] if id in self._unfinished else [reply(id, "", done=False)]
        self._unfinished.setdefault(id, []).append(text)
        return [*begins, PieceEvent(id, text)]

    def _changed(self, id: str, params: dict) -> list[Event]:
        if id not in self._actions:
            return []
        self._changes.pop(id, None)  # also if the new one cannot be read: nobody may say yes to the old one
        changes = _changes(params["changes"])
        self._changes[id] = changes
        self._actions[id] = {**self._actions[id], "input": {"changes": changes}}
        return [ItemEvent(dict(self._actions[id]))]

    def _error(self, params: dict) -> list[Event]:
        if params["willRetry"]:
            return []
        error = params["error"]
        self._errors += 1
        event = note(f"{params['turnId']}:error:{self._errors}", _text(error["message"]))
        offer = "sign_in" if error.get("codexErrorInfo") == "unauthorized" else None
        return [ItemEvent({**event.item, "offer": offer})]

    def _action(self, item: dict) -> dict:
        match item["type"]:
            case "commandExecution":
                tool, input = "Bash", {"command": without_shell(_text(item["command"]))}
                folder = _text(item["cwd"])
                if self._cwd is None or os.path.realpath(folder) != os.path.realpath(self._cwd):
                    input["folder"] = folder
            case "fileChange":
                tool, input = "Patch", {"changes": _changes(item["changes"])}
            case "mcpToolCall":
                tool, given = _tool_name(_text(item["server"]), _text(item["tool"])), item.get("arguments")
                input = given if isinstance(given, dict) else {} if given is None else {"arguments": given}
            case kind:
                tool = kind
                input = {name: _short(value) for name, value in item.items()
                         if name not in _NOT_INPUT and value is not None}
        return {"id": item["id"], "t": "action", "tool": tool, "input": input,
                "result": None, "failed": False, "done": False}


def history(items: Iterable[dict], files_key: bytes, cwd: str | Path | None = None) -> list[dict]:
    """The items of a stored session, given from the oldest on. `files_key`: see `attachments.for_claude`. `cwd`: see
    `CodexItems`."""
    converter = CodexItems(cwd)
    shown: dict[str, dict] = {}
    for item in items:
        try:
            match item["type"]:
                case "userMessage":
                    event = _user(item, files_key)
                case "agentMessage" | "plan":
                    event = reply(_text(item["id"]), _text(item["text"]), done=True)
                case "contextCompaction":
                    event = note(_text(item["id"]), summed_up("Codex"))
                case _:
                    event = next(iter(converter._completed(item)), None)
        except Exception:  # as in `feed`
            _skipped(item)
            continue
        if event:
            shown[event.item["id"]] = event.item
    return list(shown.values())


def _skipped(item) -> None:
    kind = item.get("type") if isinstance(item, dict) else None
    log.warning("An item of Codex could not be read: %s", kind if isinstance(kind, str) else None)


def _text(value) -> str:
    if not isinstance(value, str):
        raise TypeError
    return value


def _tool_name(server: str, tool: str) -> str:
    return f"mcp__{'eyeball' if _OUR_SERVER.fullmatch(server) else server}__{tool}"


def without_shell(whole: str) -> str:
    """The command without the shell that Codex puts around each. Anything else than just that is left as it is."""
    inside = _IN_A_SHELL.fullmatch(whole)
    return shlex.split(inside[1])[0] if inside else whole


def _changes(changes: list[dict]) -> list[dict]:
    """The `diff` of a new or a deleted file is its text, that of another one a unified diff without file names."""
    ours = []
    for change in changes:
        diff, moved_to = _text(change["diff"]), change["kind"].get("move_path")
        if moved_to:
            diff = diff.removesuffix(f"\n\nMoved to: {_text(moved_to)}")
        ours.append({"path": _text(change["path"]), "kind": _text(change["kind"]["type"]),
                     **({"moved_to": moved_to} if moved_to else {}), "diff": diff})
    return ours


def _outcome(item: dict) -> dict:
    """How an action ended. One that is stored as still running never did."""
    status = item.get("status")
    if status == "declined":
        return {"failed": True, "done": True, "denied": True}
    failed = (status in ("failed", "inProgress") or item.get("exitCode") not in (None, 0)
              or item.get("success") is False or bool(item.get("failure")))
    result = _result(item)
    return {"result": None if status == "inProgress" and not result else cut(result), "failed": failed, "done": True}


def _result(item: dict) -> str:
    if item["type"] == "commandExecution":
        return _text(item.get("aggregatedOutput") or "")
    if item["type"] != "mcpToolCall":
        return ""
    if item.get("error"):
        return _text(item["error"]["message"])
    result = item.get("result") or {}
    if not result.get("content") and result.get("structuredContent") is not None:
        return json.dumps(result["structuredContent"], ensure_ascii=False)
    return blocks_text(result.get("content"))


def _short(value):
    """The value, or the beginning of it as text if it is long, such as a picture."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return value if len(text.encode(errors="replace")) <= RESULT_BYTES else cut(text)


def _user(item: dict, files_key: bytes) -> ItemEvent:
    blocks, paths = [], []
    said = "\n".join(_text(part["text"]) for part in item["content"] if part["type"] == "text")
    for part in item["content"]:
        match part["type"]:
            case "text":
                blocks.append({"type": "text", "text": part["text"]})
            case "localImage" | "localAudio":
                paths.append(_text(part["path"]))
            case "skill" if f"${part['name']}" in said:
                pass
            case kind:
                name = part.get("name")
                blocks.append({"type": f"{kind}: {name}" if name else kind})
    event = user(_text(item["id"]), blocks, files_key)
    files = event.item.get("files", [])
    # Those that Eyeball sent are named in the text too.
    named = {file["name"] for file in files}
    files = files + [{"name": name} for name in map(os.path.basename, paths) if name not in named]
    return ItemEvent({**event.item, "files": files}) if files else event
