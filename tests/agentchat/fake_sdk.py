"""A stand-in for `ClaudeSDKClient`: it notes what is called and plays what the test puts in.

Hand `FakeClient(...).connect_with` to ClaudeAgent as its `client_factory`.
"""

import asyncio

from claude_agent_sdk import ResultMessage, SystemMessage, ToolPermissionContext

_END = object()
NEVER = object()


def server_info(**changes) -> dict:
    return {
        "current_permission_mode": "default",
        "commands": [{"name": "compact", "description": "Free up context", "argumentHint": ""}],
        "models": [{"value": "opus", "displayName": "Opus", "description": "For hard work"}],
        "account": {"email": "someone@example.com", "organization": "Example Org"},
        **changes,
    }


def result(session_id="s1", **changes) -> ResultMessage:
    return ResultMessage(**{"subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False,
                            "num_turns": 1, "session_id": session_id, **changes})


def mode_status(mode: str) -> SystemMessage:
    """What Claude Code sends whenever its mode changes, whoever changed it."""
    return SystemMessage(subtype="status", data={"status": None, "permissionMode": mode})


class FakeClient:
    def __init__(self, info: dict | None = None):
        self.info = info or server_info()
        self.options = None
        self.calls: list[tuple] = []
        self.mode_answers: list = []  # instead of the mode asked for; exceptions are raised, NEVER does not come
        self.mode_set = lambda mode: None  # called just before the answer to a mode asked for goes out
        self.model_error: Exception | None = None
        self.model_set = lambda: None  # called just before the answer goes out
        self.running = False  # from the end of connect() on, as with the real one
        self.may_connect = asyncio.Event()  # connect() waits for it
        self.may_connect.set()
        self.disconnect_errors: list[Exception] = []
        self.reader_must_go_on = False  # interrupt() returns only after one more message was read
        self._messages: asyncio.Queue = asyncio.Queue()
        self._read = asyncio.Event()

    def connect_with(self, options):
        self.options = options
        return self

    def play(self, *messages) -> None:
        """Messages for the reader; an exception is raised there, as when the program dies."""
        for message in messages:
            self._messages.put_nowait(message)

    def end(self) -> None:
        self._messages.put_nowait(_END)

    async def ask(self, tool: str, input: dict, **context):
        """Claude Code asks whether it may use a tool."""
        return await self.options.can_use_tool(tool, input, ToolPermissionContext(**context))

    async def before_command(self, id: str, cwd: str, **input) -> dict:
        [matcher] = self.options.hooks["PreToolUse"]
        assert matcher.matcher == "Bash"
        return await self._hook(matcher, "PreToolUse", id, cwd=cwd, **input)

    async def after_tool(self, id: str = "t1", **input) -> dict:
        [matcher] = self.options.hooks["PostToolUse"]
        return await self._hook(matcher, "PostToolUse", id, **input)

    async def _hook(self, matcher, event: str, id: str, **input) -> dict:
        [hook] = matcher.hooks
        return await hook({"hook_event_name": event, "tool_name": "Bash", "tool_use_id": id, **input}, id, {"signal": None})

    # What ClaudeSDKClient has:

    async def connect(self) -> None:
        self.calls.append(("connect",))
        await self.may_connect.wait()
        self.running = True

    async def disconnect(self) -> None:
        self.calls.append(("disconnect",))
        if not self.running:  # the real one finds nothing to end while connect() is still starting the program
            return
        if self.disconnect_errors:
            raise self.disconnect_errors.pop(0)
        self.running = False
        self.end()

    async def get_server_info(self) -> dict:
        return self.info

    async def receive_messages(self):
        while (message := await self._messages.get()) is not _END:
            if isinstance(message, Exception):
                raise message
            yield message
            self._read.set()  # the reader came back for the next one

    async def query(self, prompt: str) -> None:
        self.calls.append(("query", prompt))

    async def interrupt(self) -> None:
        self.calls.append(("interrupt",))
        if self.reader_must_go_on:
            self._read.clear()
            self.play(SystemMessage(subtype="status", data={}))
            await self._read.wait()

    async def set_permission_mode(self, mode: str) -> dict | None:
        self.calls.append(("set_permission_mode", mode))
        answer = self.mode_answers.pop(0) if self.mode_answers else {"mode": mode}
        if answer is NEVER:
            await asyncio.Event().wait()
        if isinstance(answer, Exception):
            raise answer
        self.mode_set(mode)
        return answer

    async def set_model(self, model: str) -> None:
        self.calls.append(("set_model", model))
        if self.model_error:
            raise self.model_error
        self.model_set()
        await asyncio.sleep(0)

    async def stop_task(self, task_id: str) -> None:
        self.calls.append(("stop_task", task_id))
