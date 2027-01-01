"""The running chats: what waits to be sent, what is asked, who looks on, and when a chat ends.

All of it runs in one event loop, so whatever happens without an `await` in between happens at once for every browser.
Items and frames are never changed once they are made, only replaced: viewers may still have to send them.
"""

import asyncio
import contextlib
import copy
import logging
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .. import gitctx
from ..errors import Conflict, EyeballError, NotFound, ValidationError
from .attachments import MOST_FILES, Attachment, for_claude
from .claude_items import FROM_EYEBALL, note
from .model import (
    NOBODY_ANSWERED_AT_END,
    NOBODY_ANSWERED_AT_STOP,
    Agent,
    AgentInfo,
    Compacted,
    Ended,
    Event,
    FolderUnsure,
    ItemEvent,
    ModeEvent,
    PieceEvent,
    PlanModeEvent,
    SessionEvent,
    TaskEvent,
    TurnEnd,
    TurnStart,
    cleared,
    cleared_id,
    summed_up,
)
from .notices import Notices
from .settings import UNREADABLE

if TYPE_CHECKING:  # it needs this module
    from .agents import AgentKind

MAX_CHATS = 10
IDLE_SECONDS = 8 * 3600
WAITING_SECONDS = 3 * 24 * 3600
KEEP_ITEMS = 200

_TITLE_LENGTH = 60
_FRAMES_BEHIND = 256
_CLEAR = ("/clear", "/reset", "/new")  # one command by its three names
_PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_COMMAND = re.compile(r"\s*/[\w:-]+(\s|$)")  # a path has another slash
NOT_SAVED = ("The mode and model of this chat could not be saved. After a restart of Eyeball, look at them before you go "
             "on.")
_CLOSED_MEANWHILE = "The chat was closed while it started."
# A no that is not the owner's. It says so, or the agent takes it for one, quotes it and stops asking.
_ENDED = {"answer": "deny", "reason": NOBODY_ANSWERED_AT_END, "answers": None}
_STOPPED = {"answer": "deny", "reason": NOBODY_ANSWERED_AT_STOP, "answers": None}

log = logging.getLogger(__name__)


@dataclass(eq=False)
class Viewer:
    """One browser that looks on. In its queue are the frames for it, a snapshot first. None is the last thing in it:
    the viewer was too slow, and may come back for a new snapshot, or the chat is gone."""
    queue: asyncio.Queue[dict | None] = field(default_factory=asyncio.Queue)


@dataclass(frozen=True)
class _Message:
    id: str
    text: str
    sender: str
    files: tuple[Attachment, ...] = ()


def _message_id() -> str:
    return f"m_{secrets.token_hex(4)}"


class Settings(Protocol):
    """See `settings.SessionSettings`."""
    def get(self, session_id: str) -> tuple[str | None, str | None]: ...
    def put(self, session_id: str, mode: str, model: str | None) -> bool: ...
    def touch(self, session_id: str) -> None: ...


class Chat:
    """One agent's program and what is said with it. Made by `Chats`."""

    def __init__(self, kind: "AgentKind", cwd: Path, session_id: str | None, title: str, items: list[dict],
                 earlier: bool, clock: Callable[[], float], holder: Callable[[str], "Chat | None"],
                 settings: Settings | None = None, unheard: Callable[[str], list[dict]] = lambda chat_id: [],
                 files_key: bytes = b"", notices: Callable[[], Notices | None] = lambda: None) -> None:
        self.id = f"c_{secrets.token_hex(4)}"
        self.kind = kind
        self.session_id = session_id
        self.compacted = False
        self.cwd = cwd
        self.token = secrets.token_urlsafe(32)
        self._cleared: list[str] = []  # the sessions it had before /clear
        self._session_named = False  # by the program itself
        self._clearing = False  # the message sent last was /clear
        self._agent: Agent | None = None
        self._clock = clock
        self._holder = holder  # of a session: the chat of this kind that has it
        self._settings = settings
        self._unheard = unheard
        self._files_key = files_key
        self._notices = notices
        self._reply: str | None = None  # the last finished one with text of the turn that runs
        # By id, those that the owner gave to this chat. Only here is it known which may be sent, and where they are.
        self._unsent_files: dict[str, Attachment] = {}
        self._sent_files: set[str] = set()  # also of messages that wait
        self._kept: tuple[str | None, str | None] = (None, None)  # the mode and model to resume it with
        self._save_failed = False
        self._last_used = clock()
        self._title = title
        self._new_title = False  # after /clear: the owner's next message gives one
        self._branch: str | None = None
        self._info: AgentInfo | None = None  # None: still starting
        self._mode: str | None = None
        self._model: str | None = None
        self._items: dict[str, dict] = {item["id"]: item for item in copy.deepcopy(items)}
        self._earlier = earlier
        self._waiting: list[_Message] = []
        self._held: set[str] = set()  # ids of messages that waited at Stop: they stay until the owner sends another
        self._turn_runs = False
        self._stopping = False  # from Stop to the end of the turn
        self._open: dict[str, asyncio.Future] = {}  # id of an open question -> where its answer goes
        self._background: dict[str, str] = {}
        self._over = False
        self._reason: str | None = None
        self._viewers: set[Viewer] = set()
        self._sending: asyncio.Task | None = None
        self._not_begun: _Message | None = None  # what `_sending` has not even started to hand over
        self._interrupting: asyncio.Task | None = None
        self._listening: asyncio.Task | None = None
        self._looking_up: asyncio.Task | None = None
        # These are for `Chats`:
        self._starting: asyncio.Task | None = None
        self._start_error: str | None = None
        self._openers = 0  # how many wait for the start
        self._handed_out = False  # whether one of them has got the chat
        self._closing: asyncio.Task | None = None
        self._gone = False  # the program has ended
        self._dropped = False  # off the list: no viewer is told anything any more

    def state(self) -> dict:
        return {
            "id": self.id,
            "agent": self.kind.id,
            "agent_name": self.kind.name,
            "session_id": self.session_id,
            "title": self._title,
            "branch": self._branch,
            "status": self._status(),
            "mode": self._mode,
            "modes": self._info.modes if self._info else [],
            "model": self._model,
            "models": self._info.models if self._info else [],
            "commands": self._info.commands if self._info else [],
            "queue": [{"id": message.id, "text": message.text, "held": message.id in self._held,
                       "files": [file.shown() for file in message.files]}
                      for message in self._waiting],
            "background": [{"id": id, "text": text} for id, text in self._background.items()],
            "handoffs": [] if self._over else self._unheard(self.id),
            "reason": self._reason,
        }

    def sessions(self) -> list[str]:
        """The one it has and those from before each /clear, the newest first."""
        return [id for id in (self.session_id, *reversed(self._cleared)) if id]

    def token_matches(self, supplied: bytes) -> bool:
        # Bytes on both sides: compare_digest raises on text that is not ASCII.
        return secrets.compare_digest(supplied, self.token.encode())

    def snapshot(self) -> dict:
        return {"f": "snapshot", "state": self.state(), "items": list(self._items.values()), "earlier": self._earlier}

    def _status(self) -> str:
        if self._over:
            return "ended"
        if self._info is None:
            return "starting"
        if self._open:
            return "asking"
        return "working" if self._turn_runs else "idle"

    # Viewers

    def view(self) -> Viewer:
        """A viewer whose queue holds a snapshot, and from now on what is new."""
        viewer = Viewer()
        viewer.queue.put_nowait(self.snapshot())
        if self._dropped:
            viewer.queue.put_nowait(None)
        else:
            self._viewers.add(viewer)
        return viewer

    def leave(self, viewer: Viewer) -> None:
        self._viewers.discard(viewer)

    def _tell(self, frame: dict) -> None:
        for viewer in list(self._viewers):
            if viewer.queue.qsize() < _FRAMES_BEHIND:
                viewer.queue.put_nowait(frame)
                continue
            while not viewer.queue.empty():
                viewer.queue.get_nowait()
            self._let_go(viewer)

    def _let_go(self, viewer: Viewer) -> None:
        self._viewers.discard(viewer)
        viewer.queue.put_nowait(None)

    def _tell_state(self) -> None:
        self._used()
        self._tell({"f": "state", "state": self.state()})

    def handoffs_changed(self) -> None:
        """What `Chats.unheard` says of this chat is another now. That is no use of the chat."""
        self._tell({"f": "state", "state": self.state()})

    def _used(self) -> None:
        """Something was done here, by the owner or the agent. Looking on is not use, nor is connecting: a dashboard
        that is left open does that by itself, again after each lost connection."""
        self._last_used = self._clock()

    def _overdue(self) -> str | None:
        """Why the chat has to end now, if it was not used for too long."""
        status = self._status()
        if status in ("starting", "working"):
            return None
        waits = self._open or self._background
        if self._clock() - self._last_used < (WAITING_SECONDS if waits else IDLE_SECONDS):
            return None
        how_long = f"{WAITING_SECONDS // 86400} days" if waits else f"{IDLE_SECONDS // 3600} hours"
        return f"Nobody used this chat for {how_long}."

    # Items

    def _put(self, item: dict) -> None:
        """Shows a new item, or a new version of one."""
        self._items[item["id"]] = item
        self._cut()
        self._tell({"f": "item", "item": item})

    def _cut(self) -> None:
        """Lets go of what is too old, up to a reply or an action, whose ids are the same in the agent's own file.

        What is still going on stays: an open question by itself, an unfinished reply or action with all after it.
        """
        items = list(self._items.values())
        too_many = len(items) - KEEP_ITEMS
        if too_many <= 0:
            oldest = next((item for item in items if item["t"] in ("reply", "action")), {})
            if not (self._earlier and oldest.get("unplaced")):  # else the earlier ones could not be asked for
                return
        start = next((place for place, item in enumerate(items)
                      if item["t"] in ("reply", "action") and (
                          place >= too_many and not item.get("unplaced") or not item["done"])), 0)
        kept = [item for item in items[:start] if item["id"] in self._open] + items[start:]
        if len(kept) < len(items):
            self._items = {item["id"]: item for item in kept}
            self._earlier = True

    def _note(self, text: str, offer: str | None = None) -> None:
        self._put({**note(f"n_{secrets.token_hex(4)}", text).item, "offer": offer})

    # Notices for the phone

    def _notify(self, tell: Callable[[Notices], None]) -> None:
        """The chat goes on whatever becomes of its notices."""
        try:
            if notices := self._notices():
                tell(notices)
        except Exception as error:  # its text could hold some of the chat
            log.warning("A chat's notice for the phone failed: %s", type(error).__name__)

    # Messages

    async def send(self, text: str, sender: str = "owner", files: list[str] = ()) -> str:
        """Sends a message, or lets it wait while a turn runs or a question is open. `files`: ids. Its id."""
        self._check_not_over()
        if not text.strip() and not files:
            raise ValidationError("a message cannot be empty")
        message = _Message(_message_id(), text, sender, self.files_to_send(text, files))
        for file in message.files:
            del self._unsent_files[file.id]
            self._sent_files.add(file.id)
        self._waiting.append(message)
        if sender == "owner":
            self._held.clear()
            self._notify(lambda notices: notices.read(self.id))
        self._send_next()
        self._tell_state()
        return message.id

    def takes_message_now(self) -> bool:
        """Whether a message of Eyeball's would go to the program at once, with no wait."""
        return self._status() == "idle" and not self._sending

    async def handed_over(self) -> bool:
        """Waits for the message that is on its way. Whether it reached the program."""
        sending = self._sending
        if sending is None:
            return False
        await asyncio.wait([sending])
        return not sending.cancelled() and sending.result()

    def takes_context(self) -> bool:
        """Whether the program can be given something within its turn: not while it asks, nor once Stop was pressed."""
        return not (self._over or self._open or self._stopping)

    def take_back(self, message_id: str) -> _Message:
        """The message, whose files can be sent again."""
        for message in self._waiting:
            if message.id == message_id:
                self._waiting.remove(message)
                for file in message.files:
                    self._sent_files.discard(file.id)
                    self._unsent_files[file.id] = file
                self._tell_state()
                return message
        if message_id in self._items:
            raise Conflict("That message has been sent.")
        raise NotFound("That message is not waiting any more.")

    # Files

    def check_takes_files(self) -> None:
        self._check_not_over()

    def add_file(self, file: Attachment) -> None:
        """One that has arrived whole for this chat."""
        self._check_not_over()
        self._unsent_files[file.id] = file
        self._used()

    def forget_file(self, file_id: str) -> Attachment:
        """Takes away one that was not sent."""
        if file_id in self._sent_files:
            raise Conflict("That file has been sent.")
        if file_id not in self._unsent_files:
            raise NotFound("There is no such file.")
        return self._unsent_files.pop(file_id)

    def files_known(self, file_ids: list[str]) -> list[Attachment]:
        """Those of them that this chat has and that can be sent."""
        return [self._unsent_files[id] for id in file_ids if id in self._unsent_files]

    def files_to_send(self, text: str, file_ids: list[str]) -> tuple[Attachment, ...]:
        """These, if a message can go with them."""
        self._check_not_over()
        if len(file_ids) > MOST_FILES:
            raise ValidationError(f"A message can have at most {MOST_FILES} files.")
        if len(set(file_ids)) != len(file_ids):
            raise ValidationError("A file is named twice.")
        if file_ids and _COMMAND.match(text):
            raise ValidationError("A command takes no files. Send the files in a message first, then the command.")
        if not self._sent_files.isdisjoint(file_ids):
            raise Conflict("These files were sent already, perhaps with this same message. Look in the chat.")
        files = self.files_known(file_ids)
        if len(files) != len(file_ids):
            raise NotFound("There is no such file.")
        return tuple(files)

    def _send_next(self) -> None:
        """Sends the first waiting message if it can go now. Whoever calls this tells the state."""
        if self._status() != "idle" or self._sending:
            return
        message = next((message for message in self._waiting if message.id not in self._held), None)
        if message is None:
            return
        self._waiting.remove(message)
        words = message.text.split() or [", ".join(file.name for file in message.files)]
        clears = words[0] in _CLEAR
        if self._new_title and message.sender == "owner" and not clears:
            self._title, self._new_title = "", False
        self._new_title = self._new_title or clears
        self._title = self._title or " ".join(words)[:_TITLE_LENGTH]
        self._turn_runs = True
        self._clearing = clears
        shown = message.text.removeprefix(FROM_EYEBALL) if message.sender == "eyeball" else message.text
        files = {"files": [{"name": file.name} for file in message.files]} if message.files else {}
        self._put({"id": message.id, "t": "user", "text": shown, "from": message.sender, **files})
        # In a task of its own: a browser that leaves must not cut a message in half.
        self._not_begun = message
        self._sending = asyncio.create_task(self._hand_over(message))

    async def _hand_over(self, message: _Message) -> bool:
        """Whether the program has got it."""
        arrived, self._not_begun = False, None
        try:
            await self._agent.send(for_claude(message.text, message.files, self._files_key),
                                   [file.path for file in message.files if file.name.lower().endswith(_PICTURES)])
            arrived = True
        except Exception as error:
            log.warning("A message did not reach the program: %s", type(error).__name__)
            self._not_sent(message)
        except asyncio.CancelledError:
            if message.files and self._reason:  # the program ended by itself
                self._note(f"It is not known whether your last message and its files reached {self.kind.name}.")
            raise
        finally:
            self._sending = None
        if self._status() == "idle":  # the turn never began, or is over already
            self._send_next()
            self._tell_state()
        return arrived

    def _not_sent(self, message: _Message) -> None:
        """Says so. What the chat alone cannot give back is among the waiting ones again: files, and once the chat is over
        also a text, which the session does not have. By another id, since it stays above too, as what was tried."""
        back = message.files or self._over and message.sender == "owner"
        if back:
            self._waiting.insert(0, replace(message, id=_message_id()))
        if not self._over:
            self._turn_over()
            self._hold_waiting()
        self._note("This message could not be sent." + (" It is below again." if back else ""))
        self._tell_state()

    def _hold_waiting(self) -> None:
        self._held = {message.id for message in self._waiting}

    def _turn_over(self) -> None:
        self._turn_runs = self._stopping = False
        self._reply = None

    async def stop(self) -> None:
        """Ends the turn that runs and answers what is asked with no. What waits is held until the owner sends another.

        Between turns the program is left alone: it would end its background work instead.
        """
        if self._over or not (self._turn_runs or self._open) or self._stopping and self._interrupting:
            return
        self._hold_waiting()
        self._stopping = self._turn_runs
        self._close_questions()
        self._tell_state()
        if not self._stopping:
            return
        # In a task of its own: it goes on even if the one who asked is gone.
        interrupting = self._interrupting = asyncio.create_task(self._interrupt())
        await asyncio.wait([interrupting])
        if not interrupting.cancelled() and (error := interrupting.result()):
            raise error

    async def _interrupt(self) -> Exception | None:
        """Returns what went wrong, since there may be nobody left to raise it to."""
        error = None
        if self._sending:  # or Stop would overtake the message
            await asyncio.wait([self._sending])
        if self._stopping:
            try:
                await self._agent.stop()
            except Exception as raised:
                error = raised
        if self._interrupting is asyncio.current_task():  # else a later turn is being stopped already
            self._interrupting = None
            if error:
                self._stopping = False
        return error

    # Questions

    async def _ask(self, question: dict) -> dict:
        """The agent's way to ask: waits for the owner's answer. A chat that is over or stopping answers no."""
        if self._over or self._stopping:
            return dict(_ENDED if self._over else _STOPPED)
        question = copy.deepcopy(question)
        id = question["id"]
        answer = self._open[id] = asyncio.get_running_loop().create_future()
        self._put({"id": id, "t": "question", "question": question})
        self._notify(lambda notices: notices.asked(self.id, self.kind.name, question))
        self._tell_state()
        try:
            return await answer
        finally:
            if id in self._open:  # the program has taken the question back
                self._close_question(id, "gone", None)
                self._send_next()
                self._tell_state()

    def answer(self, question_id: str, answer: dict) -> None:
        """The owner's answer. The first one counts; one that does not fit is refused and the question stays open."""
        item = self._items.get(question_id)
        if item is None or item["t"] != "question":
            raise NotFound("There is no such question.")
        question = item["question"]
        if question["state"] == "answered":
            raise Conflict("Already answered.")
        waiting = self._open.get(question_id)
        if waiting is None or waiting.done():  # done: taken back just now
            raise Conflict("This is no longer asked.")
        checked = _checked(answer, question)
        waiting.set_result(checked)
        self._close_question(question_id, "answered", checked)
        self._send_next()
        self._tell_state()

    def _close_question(self, id: str, state: str, answer: dict | None) -> None:
        del self._open[id]
        item = self._items[id]
        self._put({**item, "question": {**item["question"], "state": state, "answer": answer}})
        self._notify(lambda notices: notices.over(id))

    def open_questions(self) -> list[dict]:
        """The oldest first."""
        return [self._items[id]["question"] for id in self._open]

    def finished_reply(self, item_id: str) -> str | None:
        """The text of that reply; None if the list has nothing by that id, as for an older one."""
        item = self._items.get(item_id)
        if item is None:
            return None
        if item["t"] != "reply" or not item["done"]:
            raise NotFound("There is no such reply.")
        return item["text"]

    def _close_questions(self) -> None:
        for id, waiting in list(self._open.items()):
            if not waiting.done():
                waiting.set_result(dict(_ENDED if self._over else _STOPPED))
            self._close_question(id, "gone", None)

    # Settings and background work

    async def set_mode(self, mode: str) -> None:
        """The state follows when the program says which mode it is in: it may be another."""
        self._check_not_over()
        self._keep_settings(mode=await self._agent.set_mode(mode))
        self._used()

    async def set_model(self, model: str) -> None:
        self._check_not_over()
        await self._agent.set_model(model)
        self._model = model
        self._keep_settings(model=model)
        self._tell_state()

    def _keep_settings(self, mode: str | None = None, model: str | None = None) -> None:
        """For when the session is resumed: what is in effect, but for what nobody chose. After a mode that could not be
        set again, that one is still kept, and tried the next time."""
        self._kept = mode or self._kept[0], model or self._kept[1]
        if self._settings is None or not self.session_id or self._kept[0] in (None, UNREADABLE):
            return
        saved = self._settings.put(self.session_id, *self._kept)
        if not saved and not self._save_failed:
            self._note(NOT_SAVED)
        self._save_failed = not saved

    async def stop_task(self, task_id: str) -> None:
        if task_id not in self._background:
            raise NotFound("That is not running any more.")
        await self._agent.stop_task(task_id)

    def _check_not_over(self) -> None:
        if self._over:
            raise Conflict("This chat has ended.")

    async def _read_branch(self) -> None:
        self._branch, _ = await asyncio.to_thread(gitctx.capture, self.cwd)

    async def _look_up_branch(self) -> None:
        before = self._branch
        await self._read_branch()
        if self._branch != before:
            self._tell_state()

    # The program

    def _begin(self, info: AgentInfo) -> None:
        self._info, self._mode, self._model = info, info.mode, info.model
        if self._kept[0] is None:
            self._keep_settings(info.mode, info.model)
        elif self._settings is not None and self.session_id:
            self._settings.touch(self.session_id)
        for text in info.notes:
            self._note(text)
        self._listening = asyncio.create_task(self._listen())
        self._send_next()
        self._tell_state()

    async def _listen(self) -> None:
        try:
            async for event in self._agent.events():
                self._take(event)
        except Exception as error:  # its text could hold some of the chat
            log.error("A chat ends, since an event could not be taken in: %s", type(error).__name__)
            try:
                self._end("Something went wrong in this chat.")
            finally:
                self._gone = await self._end_program()

    async def _end_program(self) -> bool:
        """Whether it has ended."""
        try:
            await self._agent.close()
        except Exception as error:
            log.warning("A chat's program could not be ended: %s", type(error).__name__)
            return False
        return True

    def _take(self, event: Event) -> None:
        if self._over:  # only the program's end still counts
            self._gone = self._gone or isinstance(event, Ended)
            return
        match event:
            case TurnStart():
                self._note_turn()
            case ItemEvent():
                self._put(copy.deepcopy(event.item))
                self._note_turn()
                if event.item["t"] == "reply" and event.item["done"] and event.item["text"].strip():
                    self._reply = event.item["text"]
            case PieceEvent():
                if item := self._items.get(event.id):
                    self._items[event.id] = {**item, "text": item["text"] + event.text}
                self._tell({"f": "piece", "id": event.id, "text": event.text})
                self._note_turn()
            case TaskEvent():
                if event.running:
                    self._background[event.id] = event.text
                else:
                    self._background.pop(event.id, None)
                self._tell_state()
            case ModeEvent():
                self._mode = event.mode
                if not event.fallback:
                    self._keep_settings(mode=event.mode)
                self._tell_state()
            case PlanModeEvent():
                if event.question_id in self._open:
                    item = self._items[event.question_id]
                    self._put({**item, "question": {**item["question"], "mode_after": event.mode_after}})
            case FolderUnsure():
                if event.question_id in self._open:
                    item = self._items[event.question_id]
                    asked = {key: value for key, value in item["question"].items() if key != "folder"}
                    self._put({**item, "question": asked})
            case Compacted():
                self.compacted = True
                self._note(summed_up(self.kind.name))
            case SessionEvent(session_id=None):
                if self.session_id:
                    self._cleared.append(self.session_id)
                    self.session_id = None
                    self._tell_state()
            case SessionEvent():
                if self._take_session(event.session_id):
                    self._tell_state()
            case TurnEnd():
                if event.session_id:
                    self._take_session(event.session_id)
                reply = self._reply
                self._turn_over()
                self._send_next()
                # A message may wait although idle: the one before it is still being handed over.
                waits = any(message.id not in self._held for message in self._waiting)
                if reply is not None and not event.stopped and self._status() == "idle" and not waits:
                    self._notify(lambda notices: notices.replied(self.id, reply))
                self._tell_state()
                if self._looking_up:
                    self._looking_up.cancel()
                self._looking_up = asyncio.create_task(self._look_up_branch())  # the agent may have changed it
            case Ended():
                self._gone = True
                self._end(event.reason)

    def _take_session(self, session_id: str) -> bool:
        """Whether it is a new one. Never one that another chat has: that one may be writing to it. It is asked for
        again at the end of each turn."""
        named, self._session_named = self._session_named, True
        if session_id == self.session_id:
            return False
        if self._holder(session_id):
            log.warning("A chat's program has the session of another chat.")
            return False
        # A program that was only just started could also give the session it goes on with another id.
        if self.session_id and (named or self._clearing):
            self._cleared.append(self.session_id)
            self._put(note(cleared_id(session_id), cleared(self.kind.name)).item)
        self.session_id = session_id
        self._keep_settings()
        return True

    def _note_turn(self) -> None:
        """A turn may also begin without a message, as when background work is done."""
        if not self._turn_runs:
            self._turn_runs = True
            self._tell_state()

    def _end(self, reason: str | None) -> None:
        """Nothing is asked, sent or allowed any more."""
        if self._over:
            return
        self._over = True
        self._reason = reason
        self._turn_over()
        self._background.clear()
        self._close_questions()
        for task in (self._sending, self._interrupting, self._looking_up):
            if task:
                task.cancel()
        if self._not_begun:
            self._not_sent(self._not_begun)
            self._not_begun = None
        if reason:
            self._note(reason, "resume")
        self._tell_state()


class Chats:
    def __init__(self, kinds: Mapping[str, "AgentKind"], clock: Callable[[], float] = time.monotonic,
                 settings: Settings | None = None, files_key: bytes = b"") -> None:
        self._kinds = kinds  # by id
        self._files_key = files_key  # see `attachments.for_claude`
        self._settings = settings  # what each session's last chat had
        self._clock = clock
        # The commands that a chat handed to the owner and has not heard the end of: {"id", "text"} each.
        self.unheard: Callable[[str], list[dict]] = lambda chat_id: []
        self.notices: Notices | None = None  # set by `api.create_app`
        self._chats: dict[str, Chat] = {}  # a chat being closed stays in here until its program has ended
        self._closed = False

    async def open(self, agent: str, cwd: Path, resume: str | None, title: str, items: list[dict],
                   earlier: bool) -> Chat:
        """A new chat, or the running one of the session `resume`. `agent`: a kind's id. Raises EyeballError
        if the program cannot start."""
        while resume is not None and (chat := self._holder(resume, agent)):
            if not chat._over:
                return await self._opened(chat)
            await self.close(chat.id)  # two programs must not write to one session
        self.check_room()
        chat = Chat(self._kinds[agent], cwd, resume, title, items, earlier, self._clock,
                    lambda session_id: self._holder(session_id, agent), self._settings,
                    lambda chat_id: self.unheard(chat_id), self._files_key, lambda: self.notices)
        try:
            chat._agent = chat.kind.make(chat, chat._ask)
        except Exception as error:
            raise EyeballError(_why_not_started(chat, error)) from error
        self._chats[chat.id] = chat
        chat._starting = asyncio.create_task(self._start(chat))
        return await self._opened(chat)

    def check_room(self, resume: str | None = None) -> None:
        """Raises if no chat could be opened now. `resume`: its session, whose ended chat would make room."""
        self._check_not_closed()
        if sum(not chat._gone and (resume is None or chat.session_id != resume)
               for chat in self._chats.values()) >= MAX_CHATS:
            raise Conflict(f"{MAX_CHATS} chats are already open. Close one before starting another.")

    def get(self, chat_id: str) -> Chat | None:
        return self._chats.get(chat_id)

    def list(self) -> list[dict]:
        return [chat.state() for chat in self._chats.values()]

    def by_session(self, session_id: str, agent: str) -> Chat | None:
        """The chat in which that session runs, or is just being started. `agent`: the kind's id."""
        chat = self._holder(session_id, agent)
        return chat if chat and not chat._over else None

    async def close(self, chat_id: str, reason: str | None = None) -> None:
        """Ends a chat; returns once its program has ended. If that fails the chat stays, to try again. `reason`: for
        those who look on, if it was not the owner who closed it."""
        chat = self._chats.get(chat_id)
        if chat is None:
            return
        if chat._closing is None or chat._closing.done():
            chat._end(reason)
            if reason is None and not self._closed:  # the owner's doing: the replies are seen
                chat._notify(lambda notices: notices.read(chat.id))
            chat._closing = asyncio.create_task(self._close(chat))
        if not await asyncio.shield(chat._closing):  # goes on even if the one who asked is gone
            raise EyeballError(f"{chat.kind.name} could not be ended. Try again.")

    async def close_all(self) -> None:
        """Ends all chats, for good: none can be opened afterwards, except after `reopen`."""
        self._closed = True
        await asyncio.gather(*(self.close(id) for id in self._chats), return_exceptions=True)

    def reopen(self) -> None:
        """As new again, for a server that starts once more. What could not be ended belongs to the loop that is gone."""
        self._closed = False
        self._chats.clear()

    async def reap(self) -> None:
        """Ends the chats that nobody has used for too long."""
        for chat in [*self._chats.values()]:
            if reason := chat._overdue():  # asked only now: ending the one before takes time
                with contextlib.suppress(EyeballError):  # tried again the next time
                    await self.close(chat.id, reason)

    def _holder(self, session_id: str, agent: str) -> Chat | None:
        """The chat whose program may be writing to that session, also one that is being closed."""
        return next((chat for chat in self._chats.values()
                     if chat.session_id == session_id and chat.kind.id == agent and not chat._gone), None)

    async def _opened(self, chat: Chat) -> Chat:
        """Waits for the start, together with whoever else opens the same session."""
        chat._openers += 1
        try:
            await asyncio.wait([chat._starting])
        except asyncio.CancelledError:
            if chat._openers == 1 and not chat._handed_out:  # nobody wants it any more
                with contextlib.suppress(EyeballError):
                    await self.close(chat.id)
            raise
        finally:
            chat._openers -= 1
        if chat._start_error:
            raise EyeballError(chat._start_error)
        self._check_not_closed()
        if chat._closing:
            raise EyeballError(_CLOSED_MEANWHILE)
        chat._handed_out = True
        return chat

    async def _start(self, chat: Chat) -> None:
        """Never raises: what went wrong is in `_start_error`, for all who wait."""
        try:
            await chat._read_branch()
            if self._settings is not None and chat.session_id:
                chat._kept = self._settings.get(chat.session_id)
            info = None if chat._over else await chat._agent.start(*chat._kept)
        except (Exception, asyncio.CancelledError) as error:
            if not chat._over:
                chat._start_error = _why_not_started(chat, error)
                chat._end(chat._start_error)
                self._drop(chat)
                return
        if chat._over:  # whoever closes it also takes it off the list
            chat._start_error = _CLOSED_MEANWHILE
        else:
            chat._begin(info)

    async def _close(self, chat: Chat) -> bool:
        """Whether the program has ended."""
        if not await chat._end_program():
            return False
        await asyncio.wait([chat._starting])
        if chat._listening:
            await asyncio.wait([chat._listening])
        self._drop(chat)
        return True

    def _check_not_closed(self) -> None:
        if self._closed:
            raise Conflict("Eyeball is ending. Start the chat again afterwards.")

    def _drop(self, chat: Chat) -> None:
        chat._gone = chat._dropped = True
        self._chats.pop(chat.id, None)
        for viewer in list(chat._viewers):
            chat._let_go(viewer)


def _why_not_started(chat: Chat, error: BaseException) -> str:
    if isinstance(error, EyeballError):
        return str(error)
    # Not its text, which may repeat what the program printed.
    log.warning("A chat's program could not be started: %s", type(error).__name__)
    return f"{chat.kind.name} could not be started. Try again."


def _checked(answer: dict, question: dict) -> dict:
    """The answer with only what belongs in it. Raises if it does not fit the question."""
    if not isinstance(answer, dict) or answer.get("answer") not in ("allow", "always", "deny"):
        raise ValidationError("answer must be allow, always or deny")
    reason = answer.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ValidationError("reason must be text")
    if answer["answer"] == "always" and not question["always"]:
        raise ValidationError("There is no rule here that could always allow this.")
    answers = None
    if question["kind"] == "choice" and answer["answer"] != "deny":
        answers = answer.get("answers")
        asked = {each["question"] for each in question["input"]["questions"]}
        if not asked or not isinstance(answers, dict) or answers.keys() != asked:
            raise ValidationError("answers must name each question, and no other")
        if not all(isinstance(text, str) and text.strip() for text in answers.values()):
            raise ValidationError("Each question needs an answer.")
    return {"answer": answer["answer"], "reason": reason, "answers": dict(answers) if answers else None}
