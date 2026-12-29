"""Claude behind a chat: the only place that starts `claude`, and the one that tells it what it may do.

Whatever is unclear here is a no: an answer that is not known, an error while asking, a chat that is over.
"""

import asyncio
import copy
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ProcessError,
    ResultError,
    ResultMessage,
    SystemMessage,
    ToolPermissionContext,
)

from ..errors import EyeballError, ValidationError
from .claude_items import Items
from .model import AgentInfo, Ended, Event, ModeEvent, TurnEnd

Ask = Callable[[dict], Awaitable[dict]]  # Question -> Answer

# `bypassPermissions` and `dontAsk` are left out on purpose: they ask nothing.
MODES = {"default": "Asks first", "acceptEdits": "Accepts edits", "plan": "Plans", "auto": "Automatic"}

_KINDS = {"AskUserQuestion": "choice", "ExitPlanMode": "plan"}
_SAVED = {
    "userSettings": "for all repos, on this computer",
    "projectSettings": "for this repo, for everyone who uses it",
    "localSettings": "for this repo, on this computer only",
    "session": "for this chat only",
}
_NO = "The owner said no."
_NO_ANSWER = "The owner could not be asked."
_UNCHECKED = "Nothing has checked this call."
# The SDK's own limit of 1 MB ends the chat at the first bigger message, such as a picture Claude reads.
_LARGEST_MESSAGE = 64 * 1024 * 1024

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


class ClaudeAgent:
    """One `claude` and its session. See `model.Agent`."""

    def __init__(self, *, cli: str, cwd: Path, resume: str | None, env: dict[str, str], ask: Ask,
                 extra_context: Callable[[], str | None], client_factory=ClaudeSDKClient) -> None:
        self._ask = ask
        self._extra_context = extra_context
        self._client = client_factory(ClaudeAgentOptions(
            cli_path=cli, cwd=cwd, resume=resume, env=env,
            can_use_tool=self._may_use,
            hooks={"PostToolUse": [HookMatcher(hooks=[self._after_tool])]},
            include_partial_messages=True,
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code"},
            ask_when_auto_mode_cannot_check=True,
            max_buffer_size=_LARGEST_MESSAGE,
            stderr=self._note_stderr,  # without this it would go to the server's log
        ))
        self._items = Items()
        self._events: asyncio.Queue[Event] = asyncio.Queue()
        self._reader: asyncio.Task | None = None
        self._disconnecting: asyncio.Task | None = None
        self._taking_back: asyncio.Task | None = None
        self._mode = "default"
        self._mode_before_plan = "default"
        self._stopping = False
        self._closing = False
        self._over = False  # from here on nothing is allowed any more
        self._reason: str | None = None
        self._last_stderr = ""

    async def start(self) -> AgentInfo:
        """Starts Claude. Raises if it cannot, or if it does not leave a mode that asks nothing."""
        try:
            await self._client.connect()
            if self._closing:
                raise EyeballError("The chat was closed while it started.")
            info = await self._client.get_server_info() or {}
            mode = info.get("current_permission_mode")
            self._mode = mode if mode in MODES else await self._set_mode("default")
        except BaseException:
            self._over = True
            await self._disconnect()
            self._events.put_nowait(Ended(None))
            raise
        self._reader = asyncio.create_task(self._read())
        # `info` also holds the account: only what is named here leaves this method. It does not say which model
        # is in use.
        return AgentInfo(
            mode=self._mode,
            model=None,
            models=[{"value": model["value"], "name": model["displayName"]} for model in info.get("models", [])],
            commands=[{"name": command["name"], "description": command["description"]}
                      for command in info.get("commands", [])],
        )

    async def events(self) -> AsyncIterator[Event]:
        """Everything that happens, for one listener, up to and with `Ended`."""
        while True:
            event = await self._events.get()
            yield event
            if isinstance(event, Ended):
                return

    async def send(self, text: str) -> None:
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

    async def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValidationError(f"mode must be one of {', '.join(MODES)}")
        self._note_mode(await self._set_mode(mode))

    async def set_model(self, model: str) -> None:
        await self._client.set_model(model)

    async def close(self) -> None:
        self._closing = self._over = True
        await self._disconnect()
        if self._reader:
            await asyncio.wait([self._reader])

    # Reading

    async def _read(self) -> None:
        """Takes Claude's messages as they come, however slow the listener is: Stop hangs while nobody reads."""
        reason = "Claude ended by itself."
        try:
            async for message in self._client.receive_messages():
                self._follow_mode(message)
                for event in self._items.feed(message):
                    if isinstance(event, TurnEnd):
                        event.stopped = self._was_stopped(message)
                    self._events.put_nowait(event)
        except Exception as error:
            reason = self._why(error)
        self._over = True
        await self._disconnect()  # if only the reading broke, Claude must not go on unseen
        for event in self._items.cut_off():
            self._events.put_nowait(event)
        self._events.put_nowait(Ended(None if self._closing else self._reason or reason))

    def _was_stopped(self, result: ResultMessage) -> bool:
        """Whether Stop ended this turn: it may also have come just after the turn had finished by itself."""
        stopping, self._stopping = self._stopping, False
        reason = result.terminal_reason  # an old Claude Code gives none
        return stopping and (reason is None or reason.startswith("aborted"))

    def _why(self, error: Exception) -> str:
        if isinstance(error, ResultError):
            return f"Claude ended by itself: {'; '.join(error.errors) or error.result or error.subtype}"
        if isinstance(error, ProcessError):
            detail = f": {self._last_stderr}" if self._last_stderr else "."
            return f"Claude ended by itself (exit code {error.exit_code}){detail}"
        return f"The connection to Claude broke: {type(error).__name__}"

    def _note_stderr(self, line: str) -> None:
        self._last_stderr = line.strip() or self._last_stderr

    async def _disconnect(self) -> None:
        """Ends the program, once, whoever asks for it and however often."""
        if self._disconnecting is None:
            self._disconnecting = asyncio.create_task(self._client.disconnect())
        await asyncio.shield(self._disconnecting)

    # Modes

    async def _set_mode(self, mode: str) -> str:
        """Asks for a mode; the one that is then in effect, which may be another."""
        answer = await self._client.set_permission_mode(mode)
        actual = answer["mode"] if answer else None
        if actual not in MODES:
            raise EyeballError("Claude did not change its mode.")
        return actual

    def _note_mode(self, mode: str) -> None:
        if mode == self._mode:
            return
        if mode == "plan":
            self._mode_before_plan = self._mode
        self._mode = mode
        self._events.put_nowait(ModeEvent(mode))

    def _follow_mode(self, message) -> None:
        """Claude Code says when its mode changes: by a plan it begins itself, or by a hook of the settings."""
        mode = message.data.get("permissionMode") if isinstance(message, SystemMessage) else None
        if mode in MODES:
            self._note_mode(mode)
        elif mode is not None:
            # Not awaited: the answer comes only while messages are read.
            self._taking_back = asyncio.create_task(self._take_mode_back())

    async def _take_mode_back(self) -> None:
        try:
            self._note_mode(await self._set_mode("default"))
        except Exception:
            self._reason = "Claude switched to a mode that asks no questions, so the chat was ended."
            self._over = True
            await self._disconnect()

    # Questions

    async def _may_use(self, tool: str, input: dict,
                       context: ToolPermissionContext) -> PermissionResultAllow | PermissionResultDeny:
        """The SDK's `can_use_tool`: Claude Code waits for the answer and runs nothing before a yes."""
        try:
            result = await self._put_to_owner(tool, input, context)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():  # Claude Code has taken the request back
                raise
            result = PermissionResultDeny(message=_NO_ANSWER)
        except Exception:
            result = PermissionResultDeny(message=_NO_ANSWER)
        # The chat may have ended while the owner was thinking.
        return PermissionResultDeny(message=_NO_ANSWER) if self._over else result

    async def _put_to_owner(self, tool: str, input: dict,
                            context: ToolPermissionContext) -> PermissionResultAllow | PermissionResultDeny:
        kind = _KINDS.get(tool, "permission")
        offered = []
        if kind == "permission" and not context.auto_mode_unchecked:  # Claude Code drops a rule for an unchecked call
            offered = _offered_rules(context.suggestions)
        why = context.decision_reason
        if context.auto_mode_unchecked:
            why = f"{why} {_UNCHECKED}" if why else _UNCHECKED
        answer = await self._ask({
            "id": uuid.uuid4().hex,  # not the call's id: one call may be asked about twice
            "kind": kind,
            "tool": tool,
            "title": context.title or f"Claude wants to use {context.display_name or tool}",
            "input": copy.deepcopy(input),
            "why": why,
            "always": _always(offered),
            "state": "open",
            "answer": None,
        })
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
                before = self._mode_before_plan if self._mode == "plan" else self._mode
                self._note_mode(await self._set_mode(before))
                return PermissionResultAllow(updated_input=input)
        return PermissionResultDeny(message=_NO_ANSWER)

    async def _after_tool(self, input: dict, tool_use_id: str | None, context: dict) -> dict:
        """The hook after each action: hands Claude what came in while it works."""
        if "agent_id" in input:  # a helper, which would keep it to itself
            return {}
        text = self._extra_context()
        if not text:
            return {}
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def _offered_rules(suggestions: list[PermissionUpdate]) -> list[PermissionUpdate]:
    """What "always" may set: rules that allow, all saved in the one place that is shown with them.

    Claude Code also suggests other things, such as a mode that accepts all edits: those are never set.
    """
    rules = [update for update in suggestions
             if update.type == "addRules" and update.behavior == "allow" and update.rules and _place(update) in _SAVED]
    return [update for update in rules if _place(update) == _place(rules[0])]


def _place(update: PermissionUpdate) -> str:
    return update.destination or "session"  # as the SDK sends it


def _always(offered: list[PermissionUpdate]) -> dict | None:
    if not offered:
        return None
    return {
        "rules": [f"{rule.tool_name}({rule.rule_content})" if rule.rule_content else rule.tool_name
                  for update in offered for rule in update.rules],
        "saved": _SAVED[_place(offered[0])],
    }


def _answers_fit(answers, input: dict) -> bool:
    asked = {question["question"] for question in input["questions"]}
    return isinstance(answers, dict) and bool(answers) and answers.keys() <= asked
