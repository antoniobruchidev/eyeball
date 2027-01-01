"""A repo's Claude sessions: which there are, what was said in them, and where one is open already.

Everything here reads files and processes, so call it off the event loop. What was said is read through `reading`.
"""

import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from claude_agent_sdk import get_session_messages, list_sessions

from .. import files, supervisor, terminal
from ..errors import NotFound, ValidationError
from .attachments import without_block
from .chats import KEEP_ITEMS
from .claude_items import AFTER_CLEAR, CLEARED, begins_with_clear, history, note
from .model import cleared_id

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
# The entry point of a Claude started by the SDK, as the chats of every Eyeball server are.
_BY_THE_SDK = "sdk-py"


def list_claude(repo_root: Path) -> list[dict]:
    """The sessions of the repo, its subfolders and its present worktrees, newest first."""
    checkouts = files.checkouts(repo_root)
    rows = []
    for session in list_sessions():
        if session.cwd is None:
            continue
        cwd = Path(session.cwd).resolve()
        if not can_go_on(cwd, checkouts):
            continue
        rows.append({"session_id": session.session_id, "title": without_block(session.summary), "branch": session.git_branch,
                     "cwd": str(cwd), "changed": session.last_modified / 1000})
    return sorted(rows, key=lambda row: row["changed"], reverse=True)


def can_go_on(cwd: Path, checkouts: list[Path]) -> bool:
    """Whether a session of that folder is one of the repo's. `cwd`: resolved."""
    inside = [cwd.relative_to(checkout) for checkout in checkouts if cwd.is_relative_to(checkout)]
    # Under .eyeball are Eyeball's own runs, such as the screener's. A folder that is gone cannot go on.
    return bool(inside) and not any(".eyeball" in path.parts for path in inside) and cwd.is_dir()


def claude_history(session_id: str, cwd: str, before: str | None = None,
                   files_key: bytes = b"") -> tuple[list[dict], bool]:
    """The last items before the reply or action `before` (None: of all), and whether there are earlier ones.

    A page begins with a reply or an action, as a running chat's items do: only their ids are the same there.
    """
    messages = get_session_messages(session_id, cwd)
    items = history(messages, _denied(session_id), files_key)
    if begins_with_clear(messages):
        items.insert(0, note(cleared_id(session_id), AFTER_CLEAR).item)
    if before is not None:
        end = next((place for place, item in enumerate(items)
                    if item["id"] == before and item["t"] in ("reply", "action")), None)
        if end is None:
            raise NotFound("That message is not in this session.")
        items = items[:end]
    too_many = len(items) - KEEP_ITEMS
    start = 0
    if too_many > 0:
        start = next((place for place in range(too_many, len(items)) if items[place]["t"] in ("reply", "action")), 0)
    return items[start:], start > 0


def _denied(session_id: str) -> set[str]:
    """The ids of the session's actions that were not allowed. The SDK leaves out the mark that Claude Code's file has."""
    denied = set()
    for path in _claude_home().glob(f"projects/*/{session_id}.jsonl"):
        try:
            with path.open(encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    if '"toolDenialKind"' not in line:
                        continue
                    try:
                        denied |= {block["tool_use_id"] for block in json.loads(line)["message"]["content"]
                                   if block.get("type") == "tool_result"}
                    except (ValueError, TypeError, KeyError, AttributeError):  # only what a chat says of it depends on this
                        continue
        except OSError:
            continue
    return denied


def earlier_history(session_ids: list[str], cwd: str, before: str | None,
                    files_key: bytes = b"") -> tuple[list[dict], bool]:
    """As `claude_history`, for a chat that went from session to session by /clear. `session_ids`: the newest first.

    `codex_sessions.CodexReader._history` does the same for Codex: a change here may be needed there too."""
    for place, session_id in enumerate(session_ids):
        try:
            items, earlier = claude_history(session_id, cwd, before, files_key)
        except NotFound:
            continue
        # Up to one with a reply or an action, by which the next page can be asked for.
        for newer, older in zip(session_ids[place:], session_ids[place + 1:], strict=False):
            if earlier:
                break
            above, earlier = claude_history(older, cwd, files_key=files_key)
            items = [*above, note(cleared_id(newer), CLEARED).item,
                     *(item for item in items if item["id"] != cleared_id(newer))]
            if any(item["t"] in ("reply", "action") for item in above):
                earlier = earlier or older != session_ids[-1]
                if older != session_ids[-1]:  # what it followed comes with the next page
                    items = [item for item in items if item["id"] != cleared_id(older)]
                break
        return items, earlier
    raise NotFound("That message is not in this session.")


def claude_reply(session_ids: list[str], cwd: str, item_id: str) -> str:
    """The text of the reply with that id in one of these sessions. `codex_sessions.CodexReader._reply` is Codex's."""
    for session_id in session_ids:
        for item in history(get_session_messages(session_id, cwd)):
            if item["id"] == item_id and item["t"] == "reply":
                return item["text"]
    raise NotFound("That message is not in this session.")


def check_id(session_id: str) -> str:
    """The id as Claude writes it, in lower case."""
    if not _UUID.fullmatch(session_id):
        raise ValidationError("A session id is a UUID.")
    return session_id.lower()


def whereabouts(terminals: terminal.Registry) -> Callable[[str], dict | None]:
    """Looks at what runs now, once. What it gives says for any session where a program has it open: in a dashboard
    terminal, elsewhere, or None.

    "unknown": Claude runs in a dashboard terminal and which session it has cannot be told.
    Claude's records of running sessions are not documented, so doubt is never taken for None.
    """
    records = _records()
    live = terminals.live_sessions()
    members = {pid: session.id for session in live for pid in terminal.session_members(session.pid)}
    doubt = (any(pid not in records and terminal.process_name(pid) in terminal.KNOWN_AGENTS for pid in members)
             or bool(live) and not terminal._HAS_PROC)  # a terminal's processes cannot be listed here

    def find(session_id: str) -> dict | None:
        pids = [pid for pid, record in records.items() if record["sessionId"] == session_id]
        for pid in pids:
            if pid in members:
                return {"where": "terminal", "terminal_id": members[pid]}
        if any(not _is_a_chat_here(pid, records[pid]) for pid in pids):
            return {"where": "elsewhere"}
        return {"where": "unknown"} if doubt else None

    return find


def _claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _is_a_chat_here(pid: int, record: dict) -> bool:
    """Whether it is the program of one of this server's own chats, which know their sessions themselves. One of another
    server's, or one that a crashed server left behind, is not: its parent is another process. Not for a program in a
    terminal, which is this server's child too."""
    return record.get("entrypoint") == _BY_THE_SDK and supervisor.parent_pid(pid) == os.getpid()


def _records() -> dict[int, dict]:
    """Claude's readable records of the sessions that run now, by pid."""
    records = {}
    for path in _claude_home().glob("sessions/*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            pid, _ = int(record["pid"]), str(record["sessionId"])
        except (OSError, ValueError, TypeError, KeyError):
            continue
        signature = supervisor.process_signature(pid)
        if signature is None:  # it has ended
            continue
        # Where the signature is a number it is the start time Claude notes too: another one means the pid is reused.
        started = record.get("procStart")
        if started and signature.isdigit() and str(started) != signature:
            continue
        records[pid] = record
    return records
