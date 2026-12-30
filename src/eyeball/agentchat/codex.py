"""Codex behind a chat: what it is asked for, what it may do, and what it tells.

Each start and each turn names the sandbox, that Codex has to ask, and that the owner is the one it asks. Whatever is
unclear here is a no.
"""

import asyncio
import logging
import os
import re
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..errors import EyeballError, ValidationError
from .claude import Ask
from .claude_items import note, reply
from .codex_items import CodexItems, new_server_name
from .codex_questions import (
    COMMAND,
    FILES,
    INPUT,
    NO,
    Card,
    Unclear,
    card_for,
    is_eyeballs,
    message_card,
    plan_card,
    says_more,
    still_holds,
    yes_unasked,
)
from .codex_rpc import CodexError, CodexServer, codex_env
from .model import (
    NOBODY_ANSWERED_AT_END,
    NOBODY_ANSWERED_AT_STOP,
    AgentInfo,
    Ended,
    Event,
    ItemEvent,
    ModeEvent,
    PlanModeEvent,
    SessionEvent,
    TaskEvent,
    TurnEnd,
    TurnStart,
    cleared,
    cleared_id,
)

if TYPE_CHECKING:
    from .chats import Chat


@dataclass(frozen=True)
class _Mode:
    name: str
    about: str | None
    sandbox: str  # as a start names it
    policy: str  # as a turn names it, and as Codex reports it
    collaboration: str = "default"


MODES = {
    "workspace": _Mode(
        "Works in this repo",
        "Changes files here and runs commands in Codex's sandbox without asking. Asks before it leaves that.",
        "workspace-write", "workspaceWrite"),
    "read-only": _Mode("Reads only", "Asks before each change.", "read-only", "readOnly"),
    "plan": _Mode("Plans", None, "read-only", "readOnly", "plan"),
}
_ASKS = {"approvalPolicy": "on-request", "approvalsReviewer": "user"}
_INSTRUCTIONS = (  # with the very name of our server: a repo may have one that is called eyeball
    "When a command needs the owner's keyboard (sudo, a password, a login) or they should run it themselves, open it "
    "with the tool open_interactive_command of the MCP server {}. Never print it for them to copy.")
_CLEAR = ("clear", "new", "reset")  # one command by its three names
_COMMANDS = [{"name": "compact", "description": "Go on from a summary of what was said so far"},
             {"name": "clear", "description": "Start anew. What was said so far stays in the list of sessions"}]
_COMMAND = re.compile(r"\s*/(\S+)")

_CLOSED_MEANWHILE = "The chat was closed while it started."
_ENDED = "Codex ended by itself."
_OPEN_ELSEWHERE = "This session is open in another program. Close it there first."
_NO_REASON = "Codex could not go on, and did not say why."
_ODD_START = "Codex gave an answer that could not be read, so the chat was ended."
_NOT_NOW = "Codex is working. That can be done only between its turns."
_MODE_LATER = ("Codex goes on in the mode this reply began with. {} counts from your next message. "
               "Press Stop to end this reply.")
_NOT_BEGUN = "Codex did not begin."
_BACKGROUND_STOPPED = "What still ran in the background was stopped."
_BACKGROUND_LEFT = "Something that ran in the background could not be stopped, and is not shown here any more."
_WENT_WRONG = "Something went wrong in Eyeball, so what Codex asked for was not allowed."
_NOT_ANSWERED = "Your answer did not reach Codex. Write it as a message."
_NO_BECAUSE = "The owner said no to that, with this reason: {}"
_BEGIN_THE_PLAN = "Implement the plan."
_BEGIN_SECONDS = 60
_LIST_SECONDS = 20  # for what a chat can do without
_LET_GO_SECONDS = 5  # for each thing asked of a session that is left
_SETTINGS_SECONDS = 10
_OWNER_FIRST_SECONDS = 1  # from a turn's end to one for results alone: a message that waits takes them along

log = logging.getLogger(__name__)


def eyeball_tool(chat: "Chat", base_url: str) -> dict:
    """Eyeball's own tool server, as Codex's configuration has it. The chat's token is in here and nowhere else, so
    that the commands Codex runs do not see it. `base_url`: this server's address on this computer."""
    return {
        # -P: a module of the repo's, which is the folder it starts in, must not run there.
        "command": sys.executable, "args": ["-P", "-m", "eyeball", "mcp"], "cwd": str(chat.cwd),
        "env": {"EYEBALL_CHAT_ID": chat.id, "EYEBALL_CHAT_TOKEN": chat.token,
                "EYEBALL_CHAT_URL": f"{base_url}/api/chats/{chat.id}"},
    }


@dataclass
class _Command:
    """One that has begun and not ended."""
    text: str
    process: str | None  # Codex's own number for it. None for one that did not run yet as it was told of.
    background: bool = False


@dataclass(eq=False)
class _Open:
    """A card that no request of Codex's waits for: a plan, or the questions of a message."""
    card: Card
    task: asyncio.Task | None = None
    asks: bool = True  # not answered yet
    begins: bool = False  # Codex is being asked for the turn that follows from the answer


class CodexAgent:
    """One `codex app-server` and its session, which Codex calls a thread. See `model.Agent`."""

    def __init__(self, *, cli: str, cwd: Path, resume: str | None, ask: Ask, tool: dict,
                 extra_context: Callable[[], str | None], files_key: bytes) -> None:
        """`tool`: see `eyeball_tool`. `extra_context`: what came in for Codex while it works. `files_key`: see
        `attachments.for_claude`."""
        self._cwd = cwd
        self._resume = resume
        self._ask = ask
        self._tool = tool
        self._tool_name: str | None = None  # what that server is called in the present thread
        self._extra_context = extra_context
        self._files_key = files_key
        self._server = CodexServer(cli, cwd, codex_env(), self._on_note, self._on_request, self._on_gone)
        self._events: asyncio.Queue[Event] = asyncio.Queue()
        self._items = CodexItems(cwd)
        # From the owner's configuration, once it is read:
        self._instructions = ""
        self._writing: dict = {}  # what the sandbox leaves open where Codex may write
        self._skills: dict[str, str] = {}  # name -> path
        self._efforts: dict[str, list[str]] = {}  # model -> those it has
        self._mode: str | None = None  # None: not known yet
        self._before_plan: str | None = None  # the mode before "plan", as far as known
        self._told_mode: str | None = None  # the one that Codex has for a turn it begins by itself
        self._next_mode: str | None = None  # the one of the turn that was asked for and has not begun
        self._turn_mode: str | None = None  # the one of the turn that runs
        self._telling_mode: asyncio.Task | None = None
        self._model: str | None = None
        self._effort: str | None = None
        self._thread: str | None = None
        self._listed = False  # whether that thread can be found again: one without a turn is not stored
        self._turn: str | None = None  # the one that runs, or that Codex has said will
        self._last_turn: str | None = None  # the one that ended last
        self._running = False  # from TurnStart to TurnEnd
        self._beginning: asyncio.Future[bool] | None = None  # done once a turn begins, or False: there will be none
        self._stopping = False
        self._turn_ended = asyncio.Event()
        self._plan: dict | None = None  # the item of this turn
        self._open_cards: list[_Open] = []
        self._held_end: TurnEnd | None = None  # of a turn that is over, but for a card that is still open
        self._told: set[str] = set()  # the errors of this turn
        self._late: list[Event] = []  # of items, from between turns: an item would begin one, so they wait for the next
        self._commands: dict[str, _Command] = {}  # by the item's id
        self._not_handed_in: list[str] = []  # results that Codex did not take while it worked
        self._handing_in: set[asyncio.Task] = set()
        self._sending = asyncio.Lock()  # one turn is asked for at a time
        self._own_turn: asyncio.Task | None = None  # waits to give Codex those results in a turn of their own
        self._closing = False
        self._over = False
        self._reason: str | None = None

    async def start(self, mode: str | None = None, model: str | None = None) -> AgentInfo:
        """Starts Codex, with the mode and model that the session had before if they are known. Raises if it cannot, if
        Codex reports other limits than it was asked for, or if the chat is closed meanwhile."""
        try:
            await self._server.start()
            info = await self._open(mode, model)
        except BaseException as error:
            closed = self._closing
            await self.close()
            if closed and isinstance(error, EyeballError):
                raise EyeballError(_CLOSED_MEANWHILE) from error
            raise
        if self._closing:
            raise EyeballError(_CLOSED_MEANWHILE)
        return info

    async def events(self) -> AsyncIterator[Event]:
        """Everything that happens, for one listener, up to and with `Ended`."""
        while True:
            event = await self._events.get()
            yield event
            self._events.task_done()  # so that a question comes after what was told before it
            if isinstance(event, Ended):
                return

    async def send(self, text: str, pictures: list[str] = ()) -> None:
        """Returns once Codex has said which turn it is, which Stop has to know."""
        async with self._sending:
            command = _COMMAND.match(text)
            name = command[1] if command else None
            if name == "compact":
                return await self._compact()
            if name in _CLEAR:
                return await self._clear()
            parts = [_text_part(text), *({"type": "localImage", "path": path} for path in pictures)]
            if name in self._skills:
                parts = [_text_part(f"${name}{text[command.end():]}"), *parts[1:],
                         {"type": "skill", "name": name, "path": self._skills[name]}]
            await self._start_turn(parts)

    async def _start_turn(self, parts: list[dict]) -> None:
        """Also with the results that Codex has not got yet."""
        late, mode = list(self._not_handed_in), self._mode
        self._next_mode = mode
        try:
            answer = await self._server.call("turn/start", {
                "threadId": self._thread, "input": [*parts, *map(_text_part, late)], "model": self._model,
                **self._limits(mode)})
        except BaseException:
            self._next_mode = None
            raise
        self._told_mode = mode
        if self._running:  # it has begun, or the message joined one that Codex had begun
            self._next_mode = None
        del self._not_handed_in[:len(late)]
        turn = _turn_id(answer)
        if self._turn is None and turn != self._last_turn:  # else it has begun already, or is even over
            self._turn = turn

    def _limits(self, mode: str) -> dict:
        """What Codex may do in that mode, and how it works."""
        of = MODES[mode]
        return {
            **_ASKS,
            "sandboxPolicy": {"type": of.policy, **(self._writing if of.policy == "workspaceWrite" else
                                                    {"networkAccess": False})},
            "collaborationMode": {"mode": of.collaboration, "settings": {
                "model": self._model, "reasoning_effort": self._usable_effort(),
                "developer_instructions": None}},  # Codex's own for that mode
        }

    async def stop(self) -> None:
        """Ends the present turn. A command that runs goes on, as background work."""
        self._close_cards()
        async with self._sending:  # a turn may just be asked for
            pass
        turn = self._turn
        if turn is None:
            self._end_held(stopped=True)
            return
        self._stopping = True
        try:
            await self._server.call("turn/interrupt", {"threadId": self._thread, "turnId": turn})
        except BaseException as error:
            if isinstance(error, CodexError) and self._turn != turn:  # it was over just before
                return
            self._stopping = False
            raise

    async def stop_task(self, task_id: str) -> None:
        command, thread = self._commands.get(task_id), self._thread
        if command is None:  # it has just ended
            return
        if not await self._end_command(thread, task_id, command) and thread == self._thread:
            self._command_over(task_id)

    async def set_mode(self, mode: str) -> str:
        """Counts from the next turn on, which is all that Codex offers. The owner is told so if one runs."""
        if mode not in MODES:
            raise ValidationError(f"mode must be one of {', '.join(MODES)}")
        if mode != self._mode:
            if mode == "plan":
                self._before_plan = self._mode
            self._mode = mode
            self._put(ModeEvent(mode))
            for pending in self._open_cards:
                if pending.asks and pending.card.question["kind"] == "plan":
                    self._put(PlanModeEvent(pending.card.question["id"], self._mode_after_plan()))
            if self._running:
                self._say_mode_is_later()
            self._tell_mode()
        return mode

    def _mode_after_plan(self) -> str:
        """The one the owner was in before, or has picked since."""
        return self._mode if self._mode != "plan" else self._before_plan or "read-only"

    def _say_mode_is_later(self) -> None:
        if self._turn_mode not in (None, self._mode):
            self._put(note(f"mode_{uuid.uuid4().hex}", _MODE_LATER.format(MODES[self._mode].name)))

    def _tell_mode(self) -> None:
        """Codex may begin a turn by itself, and that one has to keep to the mode too."""
        if self._thread is not None and (self._telling_mode is None or self._telling_mode.done()):
            self._telling_mode = asyncio.create_task(self._tell_modes())

    async def _tell_modes(self) -> None:
        """One at a time, so that none overtakes a later one, until Codex was told the present one."""
        told = None
        while told != (told := (self._thread, self._mode)):
            thread, mode = told
            try:
                await self._server.call("thread/settings/update", {"threadId": thread, **self._limits(mode)},
                                        _SETTINGS_SECONDS)
            except EyeballError as error:  # each message names it anyway
                log.warning("Codex was not told of a mode: %s", type(error).__name__)
            else:
                if thread == self._thread:
                    self._told_mode = mode

    async def set_model(self, model: str) -> None:
        """Counts from the next turn on."""
        self._model = model

    async def close(self) -> None:
        self._closing = True
        await self._server.close()
        self._finish(None)

    # Starting

    async def _open(self, mode: str | None, model: str | None) -> AgentInfo:
        answer = await self._server.call("config/read", {"cwd": str(self._cwd)})
        config, origins = answer.get("config"), answer.get("origins")
        if not isinstance(config, dict):
            raise EyeballError(_ODD_START)
        origins = origins if isinstance(origins, dict) else {}
        self._read_config(config, origins)
        configured = config.get("model") if isinstance(config.get("model"), str) else None
        models, usual = await self._list_models(configured)
        skills = await self._list_skills()
        notes = []
        # A wider one of the repo's hides what the owner has, which may be read-only.
        sandbox = config.get("sandbox_mode")
        wide = sandbox is None or sandbox != "read-only" and _is_owners(origins, "sandbox_mode")
        usual_mode = "workspace" if wide else "read-only"
        if mode is None:
            mode = usual_mode
        elif mode not in MODES:
            mode = "read-only"
            notes.append(f'The mode this chat had is not known. It is now in "{MODES[mode].name}".')
        known = {None, configured, *(each["value"] for each in models)}
        gone = model if models and model not in known else None
        # The owner may have picked others meanwhile.
        self._mode = self._mode or mode
        self._before_plan = self._before_plan or usual_mode
        self._model = self._model or (usual if gone else model)
        self._thread = await self._open_thread(self._resume)
        if self._told_mode != self._mode:  # another was picked just now
            self._tell_mode()
        if self._resume:
            self._name_session()
        if gone:
            name = next((each["name"] for each in models if each["value"] == self._model), self._model)
            notes.append(f'The model "{gone}" could not be set again. This chat uses "{name}".')
        return AgentInfo(
            mode=self._mode, model=self._model, models=models, commands=[*_COMMANDS, *skills],
            modes=[{"value": value, "name": each.name, "about": each.about} for value, each in MODES.items()],
            notes=notes)

    def _read_config(self, config: dict, origins: dict) -> None:
        """What a repo's own configuration opens does not count, nor what comes from nobody knows where."""
        own = config.get("developer_instructions")
        if isinstance(own, str) and own.strip():
            self._instructions = f"{own}\n\n"
        sandbox = config.get("sandbox_workspace_write")
        sandbox = sandbox if isinstance(sandbox, dict) else {}
        roots = sandbox.get("writable_roots")

        def owners(*path: str) -> bool:
            return _is_owners(origins, "sandbox_workspace_write", *path)

        def excluded(name: str) -> bool:  # this one closes something, so here a repo's own "no" is what does not count
            return sandbox.get(name) is True or sandbox.get(name) is not None and _is_repos(
                origins, "sandbox_workspace_write", name)

        self._writing = {
            "writableRoots": [root for place, root in enumerate(roots if isinstance(roots, list) else [])
                              if isinstance(root, str) and os.path.isabs(root)
                              and owners("writable_roots", str(place))],
            "networkAccess": sandbox.get("network_access") is True and owners("network_access"),
            "excludeTmpdirEnvVar": excluded("exclude_tmpdir_env_var"),
            "excludeSlashTmp": excluded("exclude_slash_tmp"),
        }

    async def _list_models(self, configured: str | None) -> tuple[list[dict], str | None]:
        """Those the owner can pick, and the one Codex takes if none is named."""
        models, usual = [], configured
        for model in await self._list("model/list", {}):
            value, name = model.get("model"), model.get("displayName")
            if not isinstance(value, str) or model.get("hidden"):
                continue
            models.append({"value": value, "name": name if isinstance(name, str) and name else value})
            efforts = model.get("supportedReasoningEfforts")
            if isinstance(efforts, list):
                self._efforts[value] = [each.get("reasoningEffort") for each in efforts if isinstance(each, dict)]
            if model.get("isDefault") is True:
                usual = usual or value
        return models, usual

    async def _list_skills(self) -> list[dict]:
        """As commands. A name that is there twice is the first one's."""
        commands = []
        for entry in await self._list("skills/list", {"cwds": [str(self._cwd)]}):
            skills = entry.get("skills")
            for skill in skills if isinstance(skills, list) else []:
                match skill:
                    case {"name": str(name), "path": str(path), "enabled": True} if (
                            name not in ("compact", *_CLEAR, *self._skills)):
                        about = skill.get("description")
                        self._skills[name] = path
                        commands.append({"name": name, "description": about if isinstance(about, str) else ""})
        return commands

    async def _list(self, method: str, params: dict) -> list[dict]:
        """A list that a chat can do without."""
        try:
            return await self._all_of(method, params, _LIST_SECONDS)
        except EyeballError as error:
            log.warning("Codex did not give a list (%s): %s", method, type(error).__name__)
            return []

    async def _all_of(self, method: str, params: dict, seconds: float) -> list[dict]:
        """All pages of a list."""
        found, cursors, cursor = [], set(), None
        while cursor not in cursors:
            cursors.add(cursor)
            page = await self._server.call(method, {**params, "cursor": cursor} if cursor else params, seconds)
            data = page.get("data")
            found += [each for each in data if isinstance(each, dict)] if isinstance(data, list) else []
            cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None
        return found

    async def _open_thread(self, resume: str | None = None) -> str:
        """Starts a thread, or goes on with one. Its id. Raises `_OtherLimits` if Codex does not keep to what it was
        asked for."""
        asked_mode, tool_name = self._mode, new_server_name()
        mode = MODES[asked_mode]
        params = {"cwd": str(self._cwd), "sandbox": mode.sandbox, **_ASKS,
                  "developerInstructions": self._instructions + _INSTRUCTIONS.format(tool_name),
                  # The folders and what the sandbox leaves open in every mode, also if that is nothing: else those of
                  # the repo's configuration get in, or the ones that a resumed session had. Codex keeps its folders
                  # whatever a turn says.
                  "runtimeWorkspaceRoots": self._folders(),
                  "config": {f"mcp_servers.{tool_name}": self._tool,
                             "sandbox_workspace_write.network_access": self._writing["networkAccess"],
                             "sandbox_workspace_write.writable_roots": self._writing["writableRoots"],
                             "sandbox_workspace_write.exclude_tmpdir_env_var": self._writing["excludeTmpdirEnvVar"],
                             "sandbox_workspace_write.exclude_slash_tmp": self._writing["excludeSlashTmp"]}}
        if self._model:
            params["model"] = self._model
        try:
            if resume:
                answer = await self._server.call("thread/resume", {**params, "threadId": resume, "excludeTurns": True})
            else:
                answer = await self._server.call("thread/start", params)
        except CodexError as error:
            if "already has an active writer" in str(error):
                raise EyeballError(_OPEN_ELSEWHERE) from error
            raise
        sandbox = answer.get("sandbox")
        usable = isinstance(sandbox, dict) and not self._is_wider(sandbox)
        reported = {"sandbox": sandbox.get("type") if usable else None,
                    "approval policy": answer.get("approvalPolicy"), "reviewer": answer.get("approvalsReviewer")}
        asked = {"sandbox": mode.policy, "approval policy": _ASKS["approvalPolicy"],
                 "reviewer": _ASKS["approvalsReviewer"]}
        for what in asked:
            if reported[what] != asked[what]:
                raise _OtherLimits(f"Codex reported another {what} than this chat asked for, so the chat was ended.")
        if not self._asked_for(answer.get("runtimeWorkspaceRoots")):
            raise _OtherLimits("Codex reported other folders than this chat asked for, so the chat was ended.")
        thread, model, effort = answer.get("thread"), answer.get("model"), answer.get("reasoningEffort")
        id = thread.get("id") if isinstance(thread, dict) else None
        if not isinstance(id, str) or not id or not isinstance(model, str):
            raise _OtherLimits(_ODD_START)
        self._model = self._model or model
        self._effort = self._effort or (effort if isinstance(effort, str) else None)
        self._told_mode, self._tool_name = asked_mode, tool_name
        return id

    def _folders(self) -> list[str]:
        """All that Codex may ever write in without asking: the chat's own and those the owner has configured."""
        return list(dict.fromkeys([os.path.abspath(self._cwd), *self._writing["writableRoots"]]))

    def _asked_for(self, folders) -> bool:
        """Whether that list, as Codex reports it, has only such folders. False also if it cannot be read."""
        known = {os.path.realpath(folder) for folder in self._folders()}
        return isinstance(folders, list) and all(
            isinstance(folder, str) and os.path.isabs(folder) and os.path.realpath(folder) in known
            for folder in folders)

    def _is_wider(self, sandbox: dict) -> bool:
        """Whether that sandbox, as Codex reports it, opens more than was asked for, or cannot be read."""
        network = sandbox.get("networkAccess")
        if sandbox.get("type") != "workspaceWrite":
            return network is not False
        if network is not False and not (network is True and self._writing["networkAccess"]):
            return True
        for excludes in ("excludeTmpdirEnvVar", "excludeSlashTmp"):
            if sandbox.get(excludes) is not True and (sandbox.get(excludes) is not False or self._writing[excludes]):
                return True
        return not self._asked_for(sandbox.get("writableRoots"))

    def _usable_effort(self) -> str | None:
        """None: the model's own. Another model than the one it was set for may not have it."""
        return self._effort if self._effort in self._efforts.get(self._model, [self._effort]) else None

    # Commands of the chat

    async def _compact(self) -> None:
        """A turn of its own. During another one it would end that."""
        if self._turn is not None:
            raise EyeballError(_NOT_NOW)
        self._beginning = asyncio.get_running_loop().create_future()
        try:
            await self._server.call("thread/compact/start", {"threadId": self._thread})
            async with asyncio.timeout(_BEGIN_SECONDS):
                begun = await self._beginning
        except TimeoutError:
            begun = False
        finally:
            self._beginning = None
        if not begun:
            raise EyeballError(_NOT_BEGUN)

    async def _clear(self) -> None:
        """Goes on in a new thread, and lets go of the old one, so that another program can open it."""
        try:
            thread = await self._open_thread()
        except _OtherLimits as error:
            self._reason = str(error)
            await self._server.close()
            return
        old, turn, commands = self._thread, self._turn, self._commands
        self._put(TurnStart())
        self._close_cards()
        self._held_end = self._plan = None
        # The latter if Codex had begun a turn by itself: its end is not heard any more.
        for event in [*self._late, *self._items.cut_off()]:
            self._put(event)
        self._thread, self._listed = thread, False
        self._commands, self._late = {}, []
        self._turn_over()
        if self._told_mode != self._mode:
            self._tell_mode()
        # Chats shows the same note, by the same id, once the new session is named. By then more has been said.
        self._put(note(cleared_id(thread), cleared("Codex")))
        await self._let_go(old, turn, commands)
        self._put(TurnEnd(None, False))
        self._hand_in_later()

    async def _let_go(self, thread: str, turn: str | None, commands: dict[str, _Command]) -> None:
        """Also of what it does and runs: nobody would hear of that any more, nor could stop it."""
        if turn is not None:
            await self._try(self._server.call("turn/interrupt", {"threadId": thread, "turnId": turn}, _LET_GO_SECONDS))
        stopped = True
        for id, command in commands.items():
            stopped = await self._try(self._end_command(thread, id, command)) and stopped
            self._put(TaskEvent(id, command.text, False))
        if commands:
            self._put(note(f"stopped_{thread}", _BACKGROUND_STOPPED if stopped else _BACKGROUND_LEFT))
        await self._try(self._server.call("thread/unsubscribe", {"threadId": thread}, _LET_GO_SECONDS))

    async def _try(self, letting_go: Awaitable) -> bool:
        try:
            await letting_go
        except EyeballError as error:
            log.warning("Codex did not let go of a session: %s", type(error).__name__)
            return False
        return True

    async def _end_command(self, thread: str, item_id: str, command: _Command) -> bool:
        """False: it did not run any more."""
        process = command.process or await self._find_process(thread, item_id)
        if process is None:
            return False
        answer = await self._server.call("thread/backgroundTerminals/terminate",
                                         {"threadId": thread, "processId": process}, _LET_GO_SECONDS)
        return answer.get("terminated") is True

    async def _find_process(self, thread: str, item_id: str) -> str | None:
        """None: it does not run any more."""
        running = await self._all_of("thread/backgroundTerminals/list", {"threadId": thread}, _LET_GO_SECONDS)
        process = next((each.get("processId") for each in running if each.get("itemId") == item_id), None)
        return process if isinstance(process, str) else None

    # What Codex tells

    def _put(self, event: Event) -> None:
        if not self._over:  # `Ended` is the last one
            self._events.put_nowait(event)

    def _on_note(self, method: str, params: dict) -> None:
        # Codex's helpers have threads of their own, and one that was left may still have something to say.
        if self._thread is None or params.get("threadId") != self._thread:
            return
        match method:
            case "turn/started":
                self._begin(_turn_id(params))
            case "turn/completed":
                self._complete(params)
            case "error":
                self._fail(params)
            case _:
                events = self._items.feed(method, params)
                self._show(events)
                for event in events:
                    if isinstance(event, ItemEvent) and event.item["t"] == "action":
                        self._follow_action(event.item, params.get("item"))
                if method == "item/completed":
                    self._follow_question(params.get("item"))

    def _begin(self, turn: str | None) -> None:
        self._turn = turn or self._turn
        self._name_session()
        self._running, self._held_end = True, None
        self._turn_mode, self._next_mode = self._next_mode or self._told_mode, None
        self._put(TurnStart())
        late, self._late = self._late, []
        self._show(late)
        self._say_mode_is_later()  # if it was picked after the turn was asked for
        if self._beginning and not self._beginning.done():
            self._beginning.set_result(True)

    def _name_session(self) -> None:
        if not self._listed:
            self._listed = True
            self._put(SessionEvent(self._thread))

    def _show(self, events: list[Event]) -> None:
        if self._running or self._held_end:
            for event in events:
                self._put(event)
        else:
            self._late += events

    def _complete(self, params: dict) -> None:
        turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
        id = _turn_id(params)
        if id is not None and (id == self._last_turn or self._turn is not None and id != self._turn):
            return
        if not self._running:
            self._begin(id)
        status, error = turn.get("status"), turn.get("error")
        if status == "failed" or error:
            self._fail({"turnId": id, "willRetry": False, "error": error})
        for event in self._items.cut_off():
            if isinstance(event, ItemEvent) and event.item["id"] in self._commands:  # it goes on
                event = ItemEvent({**event.item, "failed": False})
                event.item.pop("denied", None)  # a no to a part of it
            self._put(event)
        for item_id, command in self._commands.items():
            if not command.background:
                command.background = True
                self._put(TaskEvent(item_id, command.text, True))
        stopped = self._stopping and status == "interrupted"
        plan, self._plan = self._plan, None
        if plan and (status != "completed" or error or self._stopping):
            self._put(reply(plan["id"], plan["text"], done=True))
            plan = None
        self._turn_over()
        self._last_turn = id
        self._held_end = TurnEnd(self._thread, stopped)
        if plan:
            self._open_card(plan_card(plan["text"], self._mode_after_plan()), self._after_plan)
        self._end_held()

    def _turn_over(self) -> None:
        self._turn = self._turn_mode = None
        self._running = self._stopping = False
        self._told.clear()
        self._turn_ended.set()

    def _end_held(self, stopped: bool = False) -> None:
        """Tells of the turn's end, unless a card keeps it open or another turn is coming."""
        if self._held_end and not self._open_cards and self._turn is None:
            end, self._held_end = self._held_end, None
            self._put(TurnEnd(end.session_id, end.stopped or stopped))
            self._hand_in_later()

    def _fail(self, params: dict) -> None:
        """Codex tells of an error by itself and again as the turn ends. The owner sees it once."""
        if params.get("willRetry"):
            return
        error = params.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        if not isinstance(message, str) or not message:
            if self._told:
                return
            message = _NO_REASON
            params = {**params, "error": {**(error if isinstance(error, dict) else {}), "message": message}}
        if message in self._told:
            return
        if events := self._items.feed("error", params):
            self._told.add(message)
            self._show(events)

    def _follow_action(self, action: dict, item) -> None:
        """`item`: Codex's own, if that is what told of the action."""
        if action["done"]:
            self._command_over(action["id"])
            self._hand_in()
        elif isinstance(item, dict) and item.get("type") == "commandExecution":
            process = item.get("processId")
            self._commands[action["id"]] = _Command(action["input"]["command"],
                                                    process if isinstance(process, str) else None)

    def _command_over(self, id: str) -> None:
        command = self._commands.pop(id, None)
        if command and command.background:
            self._put(TaskEvent(id, command.text, False))

    # What came in while it works

    def _hand_in(self) -> None:
        """After each finished action, as Claude's hook does."""
        if not self._running or self._turn is None or self._stopping:
            return
        if text := self._extra_context():
            self._keep(asyncio.create_task(self._steer(self._turn, text)))

    async def _steer(self, turn: str, text: str) -> None:
        try:
            await self._steer_with(turn, text)
        except EyeballError as error:  # the turn may just have ended. It is told only once, so it is kept.
            log.warning("Codex did not take a result while it worked: %s", type(error).__name__)
            self._not_handed_in.append(text)
            self._hand_in_later()

    async def _steer_with(self, turn: str, text: str) -> None:
        await self._server.call("turn/steer", {
            "threadId": self._thread, "expectedTurnId": turn, "input": [_text_part(text)]})

    def _hand_in_later(self) -> None:
        """Gives Codex the results it did not take a turn of their own, unless the owner's next message comes first."""
        if self._not_handed_in and self._turn is None and not self._held_end and not self._over and (
                self._own_turn is None or self._own_turn.done()):
            self._own_turn = asyncio.create_task(self._hand_in_alone())

    async def _hand_in_alone(self) -> None:
        await asyncio.sleep(_OWNER_FIRST_SECONDS)
        async with self._sending:
            if not self._not_handed_in or self._turn is not None or self._held_end or self._over:
                return
            try:
                await self._start_turn([])
            except EyeballError as error:  # then with the next message
                log.warning("Codex did not take a result: %s", type(error).__name__)

    # What Codex asks

    async def _on_request(self, method: str, params: dict) -> dict | None:
        """The answer to a request of Codex's. None is an error for Codex, never a yes. It is cancelled when Codex takes
        the request back."""
        if method not in NO:
            return None
        answer = None
        try:
            answer = await self._put_to_owner(method, params)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                if method == COMMAND and params.get("approvalId") is None:  # it never ran
                    self._command_over(params.get("itemId"))
                raise
            self._say(_WENT_WRONG)
        except Unclear as unclear:
            self._say(str(unclear), "terminal")
        except Exception as error:  # its text could hold some of the chat
            log.warning("A question of Codex could not be put: %s", type(error).__name__)
            self._say(_WENT_WRONG)
        if answer is not None:
            return answer
        if method in (COMMAND, FILES) and isinstance(id := params.get("itemId"), str):
            self._items.deny(id)
            if params.get("approvalId") is None:  # else it is about a part, and the command may run on
                self._commands.pop(id, None)
        return NO[method]

    async def _put_to_owner(self, method: str, params: dict) -> dict | None:
        """None: a no. Raises `Unclear` for what cannot be asked."""
        thread = self._thread
        if params.get("threadId") == thread and is_eyeballs(method, params, self._tool_name):
            return yes_unasked()
        await self._events.join()
        card = card_for(method, params, self._items, self._cwd, thread, self._tool_name)
        if method == INPUT:
            self._close_same(card)
        answer = await self._ask(card.question)
        if self._over or self._thread != thread:
            return None
        if answer["answer"] == "deny":
            if reason := _own_reason(answer):
                # Begun at once: Codex gets it before the no, and so reads both together.
                self._keep(asyncio.Task(self._tell_reason(reason), loop=asyncio.get_running_loop(), eager_start=True))
            return None
        still_holds(method, params, card, self._items)
        return card.answered(answer)

    async def _tell_reason(self, reason: str) -> None:
        text = _NO_BECAUSE.format(reason)
        if self._turn is not None:
            await self._steer(self._turn, text)
        else:
            self._not_handed_in.append(text)
            self._hand_in_later()

    def _keep(self, task: asyncio.Task) -> None:
        self._handing_in.add(task)
        task.add_done_callback(self._handing_in.discard)

    def _say(self, text: str, offer: str | None = None) -> None:
        self._show([ItemEvent({**note(f"note_{uuid.uuid4().hex}", text).item, "offer": offer})])

    # Plans, and messages with questions: Codex does not wait for these, or not for long

    def _follow_question(self, item) -> None:
        match item:
            case {"type": "plan", "id": str(), "text": str(text)} if text.strip():
                if self._plan and self._plan["id"] != item["id"]:  # only the last one is asked about
                    self._show([reply(self._plan["id"], self._plan["text"], done=True)])
                self._plan = item
            case {"type": "agentMessage", "id": str(id), "text": str(text), "questions": [_, *_]}:
                card = message_card(item)
                if card is None or says_more(item):
                    self._show([reply(id, text, done=True)])
                if card:
                    self._close_same(card)
                    self._open_card(card, self._after_choice)

    def _open_card(self, card: Card, then: Callable[[_Open, dict], Awaitable[None]]) -> None:
        pending = _Open(card)
        self._open_cards.append(pending)
        pending.task = asyncio.create_task(self._ask_openly(pending, then))

    async def _ask_openly(self, pending: _Open, then: Callable[[_Open, dict], Awaitable[None]]) -> None:
        stopped = False
        try:
            await self._events.join()
            question = pending.card.question
            if question["kind"] == "plan":  # it may have changed just now
                question["mode_after"] = self._mode_after_plan()
            answer = await self._ask(question)
            pending.asks = False
            stopped = answer.get("reason") == NOBODY_ANSWERED_AT_STOP
            await then(pending, answer)
        except Exception as error:
            log.warning("An answer did not reach Codex: %s", type(error).__name__)
            self._say(_WENT_WRONG if pending.asks else _NOT_ANSWERED)
        finally:
            if pending in self._open_cards:
                self._open_cards.remove(pending)
                self._end_held(stopped)

    def _close_same(self, card: Card) -> None:
        """An older card that asks the same is not needed any more."""
        for pending in list(self._open_cards):
            if pending.asks and pending.card.texts & card.texts:
                pending.task.cancel()

    def _close_cards(self) -> None:
        """All but one whose turn Codex was asked for already."""
        for pending in list(self._open_cards):
            if not pending.begins:
                self._open_cards.remove(pending)
                pending.task.cancel()

    async def _after_choice(self, pending: _Open, answer: dict) -> None:
        if answer["answer"] == "deny":
            reason = _own_reason(answer)
            text = reason and (reason if self._turn is None else _NO_BECAUSE.format(reason))
        else:
            text = pending.card.message(answer) if pending.card.fits(answer) else None
        if not text:
            return
        if (turn := self._turn) is not None:
            try:
                await self._steer_with(turn, text)
                return
            except EyeballError:
                if self._turn == turn:  # it goes on, but does not take it: after its end, then
                    self._not_handed_in.append(text)
                    return
        await self._begin_with(pending, text)

    async def _after_plan(self, pending: _Open, answer: dict) -> None:
        if answer["answer"] == "allow":
            try:
                await self._begin_with(pending, _BEGIN_THE_PLAN, self._mode_after_plan)
            except EyeballError:
                if pending.begins:
                    await self.set_mode("plan")
                raise
        elif answer["answer"] == "deny" and (reason := _own_reason(answer)):
            await self._begin_with(pending, reason, lambda: "plan")

    async def _begin_with(self, pending: _Open, text: str, mode: Callable[[], str] | None = None) -> None:
        """A turn of its own, also if Codex has begun one by itself meanwhile."""
        async with self._sending:
            while self._turn is not None:
                self._turn_ended.clear()
                await self._turn_ended.wait()
            if mode:
                await self.set_mode(mode())
            pending.begins = True
            await self._start_turn([_text_part(text)])

    # Its end

    def _on_gone(self) -> None:
        self._finish(None if self._closing else self._reason or _ENDED)

    def _finish(self, reason: str | None) -> None:
        """Once, whoever ended it. A turn that ran gets no TurnEnd then: after one, Chats would send what waits."""
        if self._over:
            return
        if self._beginning and not self._beginning.done():
            self._beginning.set_result(False)
        for event in [*self._late, *self._items.cut_off(), Ended(reason)]:
            self._put(event)
        self._over = True
        self._close_cards()
        if self._own_turn:
            self._own_turn.cancel()


class _OtherLimits(EyeballError):
    """This Codex must not go on."""


def _origin(origins: dict, path: tuple[str, ...]) -> str | None:
    """The kind of layer that a value of the configuration comes from. A list has one for each place in it."""
    for end in range(len(path), 0, -1):
        match origins.get(".".join(path[:end])):
            case {"name": {"type": str(kind)}}:
                return kind
    return None


def _is_repos(origins: dict, *path: str) -> bool:
    return _origin(origins, path) == "project"


def _is_owners(origins: dict, *path: str) -> bool:
    """Or an administrator's. False also if it is not known."""
    return _origin(origins, path) not in (None, "project")


def _own_reason(answer: dict) -> str | None:
    """The owner's words for a no. None if there are none, also because nobody answered."""
    reason = (answer.get("reason") or "").strip()
    return reason if reason not in ("", NOBODY_ANSWERED_AT_END, NOBODY_ANSWERED_AT_STOP) else None


def _text_part(text: str) -> dict:
    return {"type": "text", "text": text, "text_elements": []}


def _turn_id(params: dict) -> str | None:
    turn = params.get("turn")
    id = turn.get("id") if isinstance(turn, dict) else None
    return id if isinstance(id, str) else None
