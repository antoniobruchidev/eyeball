"""Claude behind a chat: the only place that starts `claude`, and the one that tells it what it may do.

Whatever is unclear here is a no: an answer that is not known, an error while asking, a chat that is over.
"""

import asyncio
import copy
import logging
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from pathlib import Path

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    CLINotFoundError,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ProcessError,
    ResultMessage,
    SystemMessage,
    ToolPermissionContext,
    ToolResultBlock,
    UserMessage,
)
from claude_agent_sdk.types import PermissionRuleValue

from ..errors import EyeballError, ValidationError
from .claude_items import Items
from .model import NOBODY_ANSWERED_AT_END, AgentInfo, Ended, Event, FolderUnsure, ItemEvent, ModeEvent, PlanModeEvent, TurnEnd

Ask = Callable[[dict], Awaitable[dict]]  # Question -> Answer

# `bypassPermissions` and `dontAsk` are left out on purpose: they ask nothing.
MODES = {"default": "Asks first", "acceptEdits": "Accepts edits", "plan": "Plans", "auto": "Automatic"}
_ABOUT = {"auto": "Claude decides by itself what needs asking."}

_KINDS = {"AskUserQuestion": "choice", "ExitPlanMode": "plan"}
# In place of the tools' names, which say little to a person.
_TITLES = {
    "Bash": "Claude wants to run a command",
    "AskUserQuestion": "Claude has a question",
    "ExitPlanMode": "Claude has made a plan",
}
_SAVED = {
    "userSettings": "for all repos, on this computer",
    "projectSettings": "for this repo, for everyone who uses it",
    "localSettings": "for this repo, on this computer only",
    "session": "for this chat only",
}
_NO = "The owner said no."
# What Claude is told where the owner did not say no: it would quote that as the owner's word and stop asking.
_ASK_AGAIN = "Ask again if it is still needed."
_WENT_WRONG = f"Something went wrong in Eyeball, so this was not allowed. The owner did not say no. {_ASK_AGAIN}"
_NOT_ASKED_NOW = f"Nobody was asked: the mode was just being changed. {_ASK_AGAIN}"
_YES_AT_END = f"The owner said yes, but the chat ended. {_ASK_AGAIN}"
_YES_IN_CHANGE = f"The owner said yes, but the mode was just being changed, so this was not allowed. {_ASK_AGAIN}"
_YES_TO_PLAN = f"The owner said yes to the plan, but the mode was changed or could not be set, so it is not approved. {_ASK_AGAIN}"
_MODE_UNCHANGED = "Claude did not change its mode."
_MODE_REFUSED = "Claude did not take this mode. Not every model and account has every mode."
_MODE_UNANSWERED = "Claude did not answer, so the mode may not have changed."
_PLAN_WITHOUT_MODE = "The mode could not be changed, so the plan was not approved."
_PLANNING_AGAIN = "You went back to planning, so the plan was not approved."
_PLAN_WHILE_TAKING_BACK = "The mode was just being set back, so the plan was not approved."
_PLAN_AFTER_FAILED_PICK = "The mode you picked could not be set, so the plan was not approved."
_PLAN_BEFORE_PICK = "You picked another mode meanwhile, so the plan was not approved."
_PLAN_AFTER_OTHER_CHANGE = "The mode changed meanwhile, so the plan was not approved."
_YES_WHILE_TAKING_BACK = "The mode was being changed, so this was not allowed."
_PLAN_OF_ENDED_CHAT = "The chat ended, so the plan was not approved."
_ENDED_FOR_BYPASS = "Claude switched to a mode that asks no questions, so the chat was ended."
_ENDED_WITH_PLAN = "The mode could not be set, so the plan was not approved and the chat was ended."
_UNCHECKED = "Nothing has checked this call."
_OUTSIDE = "This uses {path}, which is outside this chat's folder, so Claude asks each time."
_ASKS_ANYWAY = "You always allowed this before, but Claude asks for it each time."
_TAKE_BACK_SECONDS = 5  # the SDK itself would wait a minute
# The SDK's own limit of 1 MB ends the chat at the first bigger message, such as a picture Claude reads.
_LARGEST_MESSAGE = 64 * 1024 * 1024

# What Claude Code gives the programs it starts, to tell them of its own session. A server that was started by a Claude, as
# in its terminal or by a hook, would hand it on, and the chats' Claude would take itself for a part of that session: its
# child, with its id, its inbox and the key to that. By name, and not all that begins with CLAUDE: an owner sets others on
# purpose, such as CLAUDE_CONFIG_DIR, CLAUDE_CODE_TMPDIR, CLAUDE_ENV_FILE, CLAUDE_CODE_USE_BEDROCK or a sign-in token.
# From code.claude.com/docs/en/env-vars and hooks, and from what 2.1.358 was seen to set.
OF_ANOTHER_SESSION = (
    "CLAUDECODE", "AI_AGENT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_PID", "CLAUDE_EFFORT",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_PERSONS_COREDUMP_FILTER",
    "CLAUDE_JOB_DIR", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA",
    "CLAUDE_CODE_SDK_READS_SESSION_STATE", "CLAUDE_AGENT_SDK_VERSION", "CLAUDE_CODE_REMOTE",
    "CLAUDE_CODE_REMOTE_SESSION_ID",
)

log = logging.getLogger(__name__)
# The SDK logs a line of Claude's output that it cannot read. Chat text stays out of every log.
logging.getLogger("claude_agent_sdk").setLevel(logging.CRITICAL)


def chat_env(chat_id: str, token: str, url: str) -> dict[str, str]:
    """What Claude's environment gets on top of the server's own.

    The terminal's variables are emptied, not left out, since the server may itself run in a terminal: with them the
    hooks of the phone's chat would report every message and question a second time.
    """
    return {
        "EYEBALL_CHAT_ID": chat_id, "EYEBALL_CHAT_TOKEN": token, "EYEBALL_CHAT_URL": url,
        "EYEBALL_TERMINAL_SESSION": "", "EYEBALL_REPLY_TOKEN": "", "EYEBALL_REPLY_URL": "",
    }


def leave_outer_session() -> None:
    """Drops what this process inherited of another Claude's session. From the process itself, since the SDK hands its
    whole environment on, and can add to it or empty a variable but not leave one out."""
    for name in OF_ANOTHER_SESSION:
        os.environ.pop(name, None)


class ClaudeAgent:
    """One `claude` and its session. See `model.Agent`."""

    def __init__(self, *, cli: str, cwd: Path, resume: str | None, env: dict[str, str], ask: Ask,
                 extra_context: Callable[[], str | None], client_factory=ClaudeSDKClient) -> None:
        self._ask = ask
        self._extra_context = extra_context
        self._client = client_factory(ClaudeAgentOptions(
            cli_path=cli, cwd=cwd, resume=resume, env=env,
            can_use_tool=self._may_use,
            hooks={"PreToolUse": [HookMatcher(matcher="Bash", hooks=[self._before_command])],
                   "PostToolUse": [HookMatcher(hooks=[self._after_tool])]},
            include_partial_messages=True,
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code"},
            ask_when_auto_mode_cannot_check=True,
            max_buffer_size=_LARGEST_MESSAGE,
            stderr=lambda line: None,  # without this it would go to the server's log
        ))
        self._cwd = cwd
        # Where each command of Claude's own starts that has not ended yet, by the call's id. None: not certain.
        self._folders: dict[str, str | None] = {}
        self._folder_cards: set[str] = set()  # ids of the open questions that name one
        self._items = Items()
        self._events: asyncio.Queue[Event] = asyncio.Queue()
        self._reader: asyncio.Task | None = None
        self._disconnecting: asyncio.Task | None = None
        self._launching: asyncio.Task | None = None
        self._launch_cancelled = False
        self._taking_back: set[asyncio.Task] = set()  # while there is one, Claude may be in a mode that asks nothing
        self._falling_back: set[asyncio.Task] = set()  # those of them that end a mode nobody may have
        self._mode = "default"  # the one in effect, whoever set it
        self._chosen_mode = "default"  # the last one the owner picked or approved, or that was taken back to
        self._mode_after_plan = "default"  # the last of those that was not "plan"
        self._failed_picks = 0  # picks of the owner's that were not carried out as asked, so far
        self._picks_under_way = 0  # those that wait for their turn too
        self._changing_mode = asyncio.Lock()  # the owner's changes, one at a time and in their order
        self._open_plans: set[str] = set()  # ids of the questions
        self._always_allowed: set[tuple[str, str]] = set()  # the rules the owner set here, and where they are saved
        self._resuming = False  # while the mode and model of before are being set
        self._stopping = False
        self._closing = False
        self._over = False  # from here on nothing is allowed any more
        self._reason: str | None = None

    async def start(self, mode: str | None = None, model: str | None = None) -> AgentInfo:
        """Starts Claude, with the mode and model that the session had before if they are known. Raises if it cannot,
        if it does not leave a mode that asks nothing, or if the chat is closed meanwhile."""
        if not self._closing:
            self._launching = asyncio.create_task(self._launch())
            try:
                await asyncio.wait([self._launching])
            except asyncio.CancelledError:
                await self.close()  # it may just have come up
                raise
            finally:
                if self._reader is None:
                    self._over = True
                    self._events.put_nowait(Ended(None))
        if self._closing:
            raise EyeballError("The chat was closed while it started.")
        try:
            started = self._launching.result()
        except CLINotFoundError as error:
            raise EyeballError("Claude Code was not found on this computer.") from error
        except ProcessError as error:
            if error.exit_code is None:
                raise
            raise EyeballError(f"Claude could not be started: it ended with exit code {error.exit_code}.") from error
        self._resuming = True
        try:
            return await self._as_before(started, mode, model)
        except BaseException:
            await self.close()
            raise
        finally:
            self._resuming = False

    async def _as_before(self, started: AgentInfo, mode: str | None, model: str | None) -> AgentInfo:
        """Sets what the session had before. A mode that cannot be set leaves "Asks first", not the one of the owner's
        settings, which may ask less."""
        notes = []
        if model is not None and not await self._try_model(model, started.models):
            notes.append(f'The model "{model}" could not be set again. This chat uses the one from your settings.')
            model = None
        if mode is not None and not await self._try_mode_of_before(mode):
            had = f'This chat was in "{MODES[mode]}", which could not be set again.' if mode in MODES else (
                "The mode this chat had is not known.")
            notes.append(f'{had} It is now in "{MODES["default"]}".')
        return replace(started, mode=self._mode, model=model, notes=notes)

    async def _try_model(self, model: str, models: list[dict]) -> bool:
        if models and model not in [each["value"] for each in models]:
            return False
        try:
            async with asyncio.timeout(_TAKE_BACK_SECONDS):
                await self._client.set_model(model)
        except Exception as error:
            log.warning("Claude did not change its model: %s", type(error).__name__)
            return False
        return True

    async def _try_mode_of_before(self, mode: str) -> bool:
        """Whether that mode is set; else it is "default". Raises if neither can be."""
        self._mode_after_plan = "default"  # not the one of the settings: which mode was before a plan is not known
        async with self._changing_mode:
            if mode in MODES and await self._try_mode(mode, _TAKE_BACK_SECONDS) == mode:
                self._note_mode(mode)
                self._choose_mode(mode)
                return True
            await asyncio.wait([self._take_mode_back("default", reason=_MODE_UNCHANGED)])
        if self._over:
            raise EyeballError(self._reason or "Claude ended by itself.")
        return False

    async def _launch(self) -> AgentInfo:
        """In a task of its own, since the SDK ends a program that is only half started if its connect() is cancelled,
        and not by disconnect()."""
        try:
            await self._client.connect()
            info = await self._client.get_server_info() or {}
            mode = info.get("current_permission_mode")
            if mode not in MODES:
                mode = await self._set_mode("default")
            if mode is None:
                raise EyeballError(_MODE_UNCHANGED)
            # `info` also holds the account: only what is named here leaves this method. It does not say which model
            # is in use.
            started = AgentInfo(
                mode=mode,
                model=None,
                models=[{"value": model["value"], "name": model.get("displayName") or model["value"]}
                        for model in info.get("models") or [] if model.get("value")],
                commands=[{"name": command["name"], "description": command.get("description") or ""}
                          for command in info.get("commands") or [] if command.get("name")],
                modes=[{"value": value, "name": name, "about": _ABOUT.get(value)} for value, name in MODES.items()],
            )
        except BaseException:
            await self._disconnect()
            raise
        self._mode = mode
        self._choose_mode(mode)
        self._reader = asyncio.create_task(self._read())
        return started

    async def _stop_launching(self) -> None:
        if not self._launch_cancelled:  # once: a second time would cut short the SDK's cleaning up
            self._launch_cancelled = True
            self._launching.cancel()
        await asyncio.wait([self._launching])
        if not self._launching.cancelled():
            self._launching.exception()  # looked at, or asyncio logs it; start() says that the chat was closed

    async def events(self) -> AsyncIterator[Event]:
        """Everything that happens, for one listener, up to and with `Ended`."""
        while True:
            event = await self._events.get()
            yield event
            if isinstance(event, Ended):
                return

    async def send(self, text: str, pictures: list[str] = ()) -> None:
        """Claude opens the pictures itself, from the paths in the text."""
        await self._client.query(text)

    async def stop(self) -> None:
        """Ends the present turn. Only for a chat that is working: between turns Claude Code would end background
        work instead."""
        self._stopping = True
        try:
            await self._client.interrupt()
        except BaseException:
            self._stopping = False
            raise

    async def stop_task(self, task_id: str) -> None:
        await self._client.stop_task(task_id)

    async def set_mode(self, mode: str) -> str:
        """The mode that is now in effect, which may be another."""
        if mode not in MODES:
            raise ValidationError(f"mode must be one of {', '.join(MODES)}")
        actual = None
        self._picks_under_way += 1
        try:
            async with self._changing_mode:
                try:
                    actual = await self._set_mode(mode)
                except Exception as error:
                    log.warning("Claude did not change its mode: %s", type(error).__name__)
                    raise EyeballError(_MODE_REFUSED if _is_refusal(error) else _MODE_UNANSWERED) from error
                if actual is None:
                    self._take_mode_back("default", reason=_ENDED_FOR_BYPASS)
                    raise EyeballError(_MODE_UNCHANGED)
                self._note_mode(actual)
                # Another mode than the one picked is not the owner's choice.
                self._choose_mode(mode if actual == mode else "default")
                return actual
        finally:
            self._picks_under_way -= 1
            if actual != mode:
                self._failed_picks += 1

    async def set_model(self, model: str) -> None:
        await self._client.set_model(model)

    async def close(self) -> None:
        self._closing = self._over = True
        if self._launching:
            await self._stop_launching()
        try:
            await self._disconnect()
        finally:
            if self._reader:
                await asyncio.wait([self._reader])

    # Reading

    async def _read(self) -> None:
        """Takes Claude's messages as they come, however slow the listener is: Stop hangs while nobody reads."""
        reason = "Claude ended by itself."
        try:
            async for message in self._client.receive_messages():
                self._follow_mode(message)
                self._follow_commands(message)
                for event in self._items.feed(message):
                    if isinstance(event, TurnEnd):
                        event.stopped = self._was_stopped(message)
                    self._events.put_nowait(event)
        except Exception as error:
            reason = self._why(error)
        self._over = True
        for task in self._taking_back:
            task.cancel()
        try:
            await self._try_disconnect()  # if only the reading broke, Claude must not go on unseen
        finally:
            for event in self._items.cut_off():
                self._events.put_nowait(event)
            self._events.put_nowait(Ended(None if self._closing else self._reason or reason))

    def _was_stopped(self, result: ResultMessage) -> bool:
        """Whether Stop ended this turn: it may also have come just after the turn had finished by itself."""
        stopping, self._stopping = self._stopping, False
        reason = result.terminal_reason  # an old Claude Code gives none
        return stopping and (reason is None or reason.startswith("aborted"))

    def _why(self, error: Exception) -> str:
        """In our own words: the error's text repeats what Claude printed, and that may hold the account."""
        log.warning("A chat's Claude ended: %s", type(error).__name__)
        if not isinstance(error, ProcessError):
            return "The connection to Claude broke."
        code = "" if error.exit_code is None else f" (exit code {error.exit_code})"
        return f"Claude ended by itself{code}."

    async def _disconnect(self) -> None:
        """Ends the program, once, whoever asks for it and however often; again only if it failed."""
        done = self._disconnecting
        if done is None or done.done() and (done.cancelled() or done.exception()):
            self._disconnecting = asyncio.create_task(self._client.disconnect())
        await asyncio.shield(self._disconnecting)

    async def _try_disconnect(self) -> None:
        try:
            await self._disconnect()
        except Exception as error:
            log.warning("Claude could not be ended: %s", type(error).__name__)

    # Modes
    #
    # Each change of the owner's holds the lock until Claude has answered, a pick as well as an approval. An approval
    # then takes the lock a second time: the lock is fair, so the picks made up to then have been dealt with. If one of
    # them was not carried out as asked, or if another pick waits behind the approval by now, the approval is a no.
    # What Claude Code reports by itself, and the taking back of a mode, do not wait for the lock.

    async def _set_mode(self, mode: str) -> str | None:
        """Asks for a mode; the one that is then in effect, which may be another. None: not one of `MODES`."""
        answer = await self._client.set_permission_mode(mode)
        actual = answer["mode"] if answer else None
        return actual if actual in MODES else None

    async def _try_mode(self, mode: str, seconds: float | None = None) -> str | None:
        """As `_set_mode`; None also if Claude refuses, or does not answer in time."""
        try:
            async with asyncio.timeout(seconds):
                return await self._set_mode(mode)
        except Exception as error:
            log.warning("Claude did not change its mode: %s", type(error).__name__)
            return None

    def _note_mode(self, mode: str) -> None:
        if mode != self._mode:
            self._mode = mode
            self._events.put_nowait(ModeEvent(mode, fallback=self._resuming or bool(self._falling_back)))

    def _choose_mode(self, mode: str) -> None:
        self._chosen_mode = mode
        if mode in ("plan", self._mode_after_plan):
            return
        self._mode_after_plan = mode
        for id in self._open_plans:
            self._events.put_nowait(PlanModeEvent(id, mode))

    async def _end_planning(self) -> str | None:
        """Sets the mode after a plan. A mode that the owner picks meanwhile wins. If the plan must not be carried
        out: why."""
        begun, failed_picks = False, self._failed_picks
        try:
            async with self._changing_mode:
                if self._nothing_allowed():
                    return self._why_nothing_allowed()
                begun, mode = True, self._mode_after_plan
                if self._failed_picks != failed_picks:
                    return await self._plan_again(_PLAN_AFTER_FAILED_PICK)
                if await self._try_mode(mode) != mode:
                    return await self._plan_again(_PLAN_WITHOUT_MODE)
                self._note_mode(mode)
                self._choose_mode(mode)
            await asyncio.sleep(0)  # the lock does not wait for a pick that was just cancelled: let it end first
            async with self._changing_mode:
                if self._nothing_allowed():
                    return self._why_nothing_allowed()
                if self._failed_picks != failed_picks:
                    return await self._plan_again(_PLAN_AFTER_FAILED_PICK)
                if self._picks_under_way:
                    return await self._plan_again(_PLAN_BEFORE_PICK)
                if self._mode != self._chosen_mode:
                    return await self._plan_again(_PLAN_AFTER_OTHER_CHANGE)
                return _PLANNING_AGAIN if self._mode == "plan" else None
        except asyncio.CancelledError:  # Claude Code has taken the request back
            if begun and not self._taking_back:
                self._take_mode_back("plan", "default", reason=_ENDED_WITH_PLAN)
            raise

    async def _plan_again(self, why: str) -> str:
        """For a plan that is not approved after all. What to tell the owner; if the chat had to be ended, the reason
        for that says it too, since nothing is shown after it."""
        await asyncio.wait([self._take_mode_back("plan", "default", reason=_ENDED_WITH_PLAN)])
        if self._over or self._mode == "plan":
            return why
        return f'{why} The chat is now in "{MODES[self._mode]}".'

    def _follow_mode(self, message) -> None:
        """Claude Code says when its mode changes: by a plan it begins itself, or by a hook of the settings."""
        mode = message.data.get("permissionMode") if isinstance(message, SystemMessage) else None
        if mode in MODES:
            self._note_mode(mode)
        elif mode is not None:
            self._take_mode_back("default", reason=_ENDED_FOR_BYPASS)

    def _take_mode_back(self, *modes: str, reason: str) -> asyncio.Task:
        """Asks for these modes until one is in effect; without one the chat is ended. Until then nothing is allowed."""
        # Not awaited where messages are read: the answer comes only while they are.
        task = asyncio.create_task(self._back_to(modes, reason))
        self._taking_back.add(task)
        task.add_done_callback(self._taking_back.discard)
        if modes == ("default",):  # not after a plan that was not approved: there it counts as the owner's no
            self._falling_back.add(task)
            task.add_done_callback(self._falling_back.discard)
        return task

    async def _back_to(self, modes: tuple[str, ...], reason: str) -> None:
        for mode in modes:
            if await self._try_mode(mode, _TAKE_BACK_SECONDS) == mode:
                self._note_mode(mode)
                self._choose_mode(mode)
                return
        if self._over:
            return
        self._reason = reason
        self._over = True
        await self._try_disconnect()

    # Questions

    async def _may_use(self, tool: str, input: dict,
                       context: ToolPermissionContext) -> PermissionResultAllow | PermissionResultDeny:
        """The SDK's `can_use_tool`: Claude Code waits for the answer and runs nothing before a yes."""
        result = await self._decide(tool, input, context)
        if isinstance(result, PermissionResultDeny) and context.tool_use_id:
            self._items.deny(context.tool_use_id)
            self._folders.pop(context.tool_use_id, None)
        if isinstance(result, PermissionResultAllow) and result.updated_permissions:
            self._always_allowed |= _rules(result.updated_permissions)
        return result

    async def _decide(self, tool: str, input: dict,
                      context: ToolPermissionContext) -> PermissionResultAllow | PermissionResultDeny:
        if self._nothing_allowed():
            return PermissionResultDeny(message=NOBODY_ANSWERED_AT_END if self._over else _NOT_ASKED_NOW)
        try:
            result = await self._put_to_owner(tool, input, context)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():  # Claude Code has taken the request back
                raise
            result = PermissionResultDeny(message=_WENT_WRONG)
        except Exception:
            result = PermissionResultDeny(message=_WENT_WRONG)
        # That may have changed while the owner was thinking.
        if self._nothing_allowed() and isinstance(result, PermissionResultAllow):
            if not self._over:  # else the chat says that it has ended
                self._put_note(_YES_WHILE_TAKING_BACK)
            return PermissionResultDeny(message=_YES_AT_END if self._over else _YES_IN_CHANGE)
        return result

    def _put_note(self, text: str) -> None:
        self._events.put_nowait(ItemEvent({"id": uuid.uuid4().hex, "t": "note", "text": text, "offer": None}))

    def _nothing_allowed(self) -> bool:
        return self._over or bool(self._taking_back)

    def _why_nothing_allowed(self) -> str:
        return _PLAN_OF_ENDED_CHAT if self._over else _PLAN_WHILE_TAKING_BACK

    async def _put_to_owner(self, tool: str, input: dict,
                            context: ToolPermissionContext) -> PermissionResultAllow | PermissionResultDeny:
        kind = _KINDS.get(tool, "permission")
        offered = []
        if kind == "permission" and not context.auto_mode_unchecked:  # Claude Code drops a rule for an unchecked call
            offered = _offered_rules(context.suggestions)
        more = _UNCHECKED if context.auto_mode_unchecked else None
        # Claude Code would save these rules, and ask again all the same.
        if offered and self._reaches_outside(tool, context):
            offered, more = [], _OUTSIDE.format(path=context.blocked_path)
        elif offered and _rules(offered) <= self._always_allowed:
            offered, more = [], _ASKS_ANYWAY
        why = " ".join(filter(None, [context.decision_reason, more])) or None
        id = uuid.uuid4().hex  # not the call's id: one call may be asked about twice
        if kind == "plan":
            self._open_plans.add(id)
        question = {
            "id": id,
            "kind": kind,
            "tool": tool,
            "title": context.title or _TITLES.get(tool) or f"Claude wants to use {context.display_name or tool}",
            "input": copy.deepcopy(input),
            "why": why,
            "always": _always(offered),
            "mode_after": self._mode_after_plan if kind == "plan" else None,
            "state": "open",
            "answer": None,
        }
        if folder := self._other_folder(tool, context.tool_use_id):
            question["folder"] = folder
            self._folder_cards.add(id)
        try:
            answer = await self._ask(question)
        finally:
            self._open_plans.discard(id)
            self._folder_cards.discard(id)
        match kind, answer["answer"]:
            case _, "deny":
                return PermissionResultDeny(message=(answer.get("reason") or "").strip() or _NO)
            case "permission", "allow":
                return PermissionResultAllow(updated_input=input)
            case "permission", "always" if offered:
                return PermissionResultAllow(updated_input=input, updated_permissions=offered)
            case "choice", "allow" if _answers_fit(answer.get("answers"), input):
                return PermissionResultAllow(updated_input={**input, "answers": answer["answers"]})
            case "plan", "allow":
                # First the mode, then the yes: if it cannot be set, the plan is not carried out.
                if problem := await self._end_planning():
                    self._put_note(problem)
                    return PermissionResultDeny(message=_YES_AT_END if self._over else _YES_TO_PLAN)
                # `allowedPrompts` asks for commands to be allowed with the plan. The owner said yes to the plan only.
                return PermissionResultAllow(
                    updated_input={key: value for key, value in input.items() if key != "allowedPrompts"})
        return PermissionResultDeny(message=_WENT_WRONG)  # an answer that does not fit the question

    def _reaches_outside(self, tool: str, context: ToolPermissionContext) -> bool:
        """Whether a command is asked about for a file outside the chat's folder. Only the folder would allow that, which
        is more than this command, so it is not offered. For a tool such as Read its rule is enough."""
        if tool != "Bash" or not context.blocked_path or all(s.type != "addDirectories" for s in context.suggestions):
            return False
        folder = Path(os.path.realpath(self._cwd))
        return not Path(os.path.realpath(folder / context.blocked_path)).is_relative_to(folder)

    # Claude Code keeps the folder of a `cd` for the commands after it. A question does not say where its command runs, but
    # the hook just before it does.

    async def _before_command(self, input: dict, tool_use_id: str | None, context: dict) -> dict:
        """The hook before each command. It decides nothing."""
        if "agent_id" in input or not tool_use_id:  # nothing says where a helper's command runs
            return {}
        folder = input.get("cwd")
        certain = isinstance(folder, str) and os.path.isabs(folder)
        if self._folders:  # one of them may still change it for another
            certain = False
            self._folders = dict.fromkeys(self._folders)
            for id in self._folder_cards:
                self._events.put_nowait(FolderUnsure(id))
            self._folder_cards.clear()
        self._folders[tool_use_id] = folder if certain else None
        return {}

    def _follow_commands(self, message) -> None:
        """Also one that failed or was not allowed has a result, but not the hook after it."""
        if isinstance(message, ResultMessage):
            self._folders.clear()
        elif isinstance(message, UserMessage) and isinstance(message.content, list):
            for block in message.content:
                if isinstance(block, ToolResultBlock):
                    self._folders.pop(block.tool_use_id, None)

    def _other_folder(self, tool: str, tool_use_id: str | None) -> str | None:
        """Where this command runs, if that is known and is not the chat's own folder."""
        folder = self._folders.get(tool_use_id) if tool == "Bash" else None
        if folder is None or os.path.realpath(folder) == os.path.realpath(self._cwd):
            return None
        return folder

    async def _after_tool(self, input: dict, tool_use_id: str | None, context: dict) -> dict:
        """The hook after each action: hands Claude what came in while it works."""
        self._folders.pop(tool_use_id, None)
        if "agent_id" in input:  # a helper, which would keep it to itself
            return {}
        text = self._extra_context()
        if not text:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def _is_refusal(error: Exception) -> bool:
    """Whether Claude Code itself said no. The SDK has no class for that: it raises a bare Exception, and for a timeout
    one too, but with its cause. A lost connection has a class of its own."""
    return type(error) is Exception and not isinstance(error.__cause__, TimeoutError)


def _offered_rules(suggestions: list[PermissionUpdate]) -> list[PermissionUpdate]:
    """What "always" may set: rules that allow, all saved in the one place that is shown with them.

    Claude Code also suggests other things, such as a mode that accepts all edits: those are never set.
    """
    rules = [update for update in suggestions
             if update.type == "addRules" and update.behavior == "allow" and update.rules and _place(update) in _SAVED]
    return [update for update in rules if _place(update) == _place(rules[0])]


def _place(update: PermissionUpdate) -> str:
    return update.destination or "session"  # as the SDK sends it


def _rules(updates: list[PermissionUpdate]) -> set[tuple[str, str]]:
    return {(_place(update), _written(rule)) for update in updates for rule in update.rules}


def _written(rule: PermissionRuleValue) -> str:
    return f"{rule.tool_name}({rule.rule_content})" if rule.rule_content else rule.tool_name


def _always(offered: list[PermissionUpdate]) -> dict | None:
    if not offered:
        return None
    return {
        "rules": [_written(rule) for update in offered for rule in update.rules],
        "saved": _SAVED[_place(offered[0])],
    }


def _answers_fit(answers, input: dict) -> bool:
    asked = {question["question"] for question in input["questions"]}
    return isinstance(answers, dict) and bool(answers) and answers.keys() <= asked
