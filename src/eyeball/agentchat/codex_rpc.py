"""Speaks to `codex app-server`: the only place that starts `codex`. One JSON object per line, both ways.

What the lines mean is not known here. None of them goes to a log, since they hold what was said and done.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from ..errors import EyeballError
from .claude import OF_ANOTHER_SESSION

OLDEST = (0, 180, 0)
# Without the delay a session that was let go stays locked for a minute, for every other program.
_ARGS = ("-c", "thread_unload_delay_secs=0", "app-server")
_NEEDS = "needs {}.{}.{} or newer.".format(*OLDEST)
_UNREADABLE_VERSION = f"The version of Codex could not be read. The chat {_NEEDS}"
_NOT_STARTED = "Codex could not be started."
_ENDED = "Codex has ended."
# As a version from before `app-server` does, which has no way to say its number.
_ENDED_AT_ONCE = f"Codex ended as soon as it was started. It may be too old: the chat {_NEEDS}"
_NO_ANSWER = "Codex did not answer in time."
_ODD_ANSWER = "Codex gave an answer that could not be read."
_REFUSED = "Codex refused, and did not say why."
_END_SECONDS = 5  # for ending by itself once its stdin is closed
_LAST_WORDS_SECONDS = 1  # for what is still on its way after it ended; a program it started may hold its stdout open
_GIVE_UP_SECONDS = 1  # for the handlers of open requests, once they are cancelled

# The codes that JSON-RPC has for these.
_UNKNOWN = {"code": -32601, "message": "Eyeball does not know this request."}
_WENT_WRONG = {"code": -32603, "message": "Eyeball could not answer this."}

log = logging.getLogger(__name__)


class CodexError(EyeballError):
    """Codex said no. Its text is for the owner, never for a log."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


def codex_env() -> dict[str, str]:
    """The server's own environment, without Eyeball's keys and without what tells of a Claude's session."""
    return {name: value for name, value in os.environ.items()
            if not name.startswith(("EYEBALL_", "CLAUDE")) and name not in OF_ANOTHER_SESSION}


class CodexServer:
    """One `codex app-server`.

    `on_note` gets what Codex tells, `on_request` what it asks. Both are called in the order of the lines, but a request
    may take its time: the lines after it are read meanwhile. If its answer is None or it raises, Codex gets an error. It
    is cancelled when Codex ends, or says that the request is resolved; then no answer is sent. `call` returns only after
    the lines that came together with its answer were handed over, so a note may be there before the caller knows the
    answer. `on_gone` is called once, whoever ended the program, but not if it never ran. It comes after everything else:
    calls have failed and handlers have ended, but for one that does not give up in time.
    """

    def __init__(self, cli: str, cwd: Path, env: dict[str, str], on_note: Callable[[str, dict], None],
                 on_request: Callable[[str, dict], Awaitable[dict | None]], on_gone: Callable[[], None]) -> None:
        self._cli = cli
        self._cwd = cwd
        self._env = env
        self._on_note = on_note
        self._on_request = on_request
        self._on_gone = on_gone
        self._spawning = asyncio.Lock()
        self._transport: asyncio.SubprocessTransport | None = None
        self._watcher: asyncio.Task | None = None
        self._closing = asyncio.Event()
        self._silent = asyncio.Event()  # its stdout has ended
        self._deaf = asyncio.Event()  # its stdin has ended, by us or by itself
        self._exited = asyncio.Event()
        self._over = False  # from here on nothing is sent any more
        self._gone = False
        self._line: list[bytes] = []  # the parts so far of one that has not ended
        self._last_id = 0
        self._calls: dict[int, asyncio.Future[dict | None]] = {}  # the line with the answer; None: there will be none
        self._answering: dict[asyncio.Task, str] = {}  # with the request's id, as `_key` has it
        self._taken_back: set[asyncio.Task] = set()  # those of them whose answer nobody waits for any more

    async def start(self) -> None:
        """Raises if it cannot be started, is too old, or is closed meanwhile. Then nothing of it is left."""
        from ..cli import eyeball_version  # which imports the whole server

        async with self._spawning:
            if self._closing.is_set():
                raise EyeballError(_ENDED)
            try:
                # In a group of its own: `codex` may be a script that starts the real one.
                await asyncio.get_running_loop().subprocess_exec(
                    lambda: _Pipes(self), self._cli, *_ARGS, cwd=self._cwd, env=self._env,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,  # it could hold some of the chat
                    start_new_session=True)
            except OSError as error:
                log.warning("Codex could not be started: %s", type(error).__name__)
                raise EyeballError(_NOT_STARTED) from error
            self._watcher = asyncio.create_task(self._watch())
        try:
            try:
                answer = await self.call("initialize", {
                    "clientInfo": {"name": "eyeball", "title": "Eyeball", "version": eyeball_version()},
                    "capabilities": {"experimentalApi": True},
                })
            except CodexError:
                raise
            except EyeballError as error:
                if self._over and not self._closing.is_set():
                    raise EyeballError(_ENDED_AT_ONCE) from error
                raise
            _check_version(answer.get("userAgent"))
            self._send({"method": "initialized"})
        except BaseException:
            await self.close()
            raise

    async def call(self, method: str, params: dict, seconds: float = 60) -> dict:
        """Raises CodexError if Codex says no, and EyeballError if there is no answer."""
        if self._transport is None or self._over:
            raise EyeballError(_ENDED)
        self._last_id += 1
        id = self._last_id
        self._calls[id] = asyncio.get_running_loop().create_future()
        try:
            self._send({"id": id, "method": method, "params": params})
            async with asyncio.timeout(seconds):
                answer = await self._calls[id]
        except TimeoutError:
            raise EyeballError(_NO_ANSWER) from None
        finally:
            del self._calls[id]
        if answer is None:
            raise EyeballError(_ENDED)
        return _result(answer)

    async def pages(self, method: str, params: dict, seconds: float = 60) -> AsyncIterator[list]:
        """A list, page by page. `seconds`: for each. Raises as `call`."""
        cursors, cursor = set(), None
        while cursor not in cursors:
            cursors.add(cursor)
            page = await self.call(method, {**params, "cursor": cursor} if cursor else params, seconds)
            data = page.get("data")
            yield data if isinstance(data, list) else []
            cursor = page.get("nextCursor") if isinstance(page.get("nextCursor"), str) else None

    async def close(self) -> None:
        """Ends the program and what it runs. Returns when it has ended."""
        self._closing.set()
        async with self._spawning:  # it may just be coming up
            pass
        if self._watcher:
            await asyncio.wait([self._watcher])

    # Its end

    async def _watch(self) -> None:
        """Waits until it ends or has to be ended, and sees to it that nothing is left."""
        try:
            await _first(self._closing, self._silent, self._deaf, self._exited)
            if not self._closing.is_set():
                await _within(_LAST_WORDS_SECONDS, self._silent)
            by_itself = not self._closing.is_set()
            self._hang_up()
            await _within(_END_SECONDS, self._exited)
        finally:
            if not self._exited.is_set():
                self._kill_group()
        await self._exited.wait()
        await _within(_LAST_WORDS_SECONDS, self._silent)
        if by_itself:
            log.warning("Codex ended by itself: exit code %s", self._transport.get_returncode())
        self._transport.close()
        self._gone = True
        await asyncio.sleep(0)  # the calls that failed say so first
        if self._answering:
            await asyncio.wait(list(self._answering), timeout=_GIVE_UP_SECONDS)
        self._tell(self._on_gone)

    def _hang_up(self) -> None:
        self._over = True
        for answer in self._calls.values():
            if not answer.done():
                answer.set_result(None)
        for task in self._answering:
            task.cancel()
        self._transport.get_pipe_transport(0).close()

    def _kill_group(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS says the latter of one that has ended
            os.killpg(self._transport.get_pid(), signal.SIGKILL)

    # From `_Pipes`

    def has_started(self, transport: asyncio.SubprocessTransport) -> None:
        self._transport = transport  # not only when start() goes on: lines may come before that, and its end

    def has_exited(self) -> None:
        self._kill_group()  # what it left behind; at once, before its number can be another's
        self._exited.set()

    def is_deaf(self) -> None:
        self._deaf.set()

    def is_silent(self) -> None:
        self._silent.set()

    def take(self, data: bytes) -> None:
        """What came from its stdout. A line may be of any length: a picture is one, and so is a long session."""
        if self._gone:
            return
        first, *others = data.split(b"\n")
        self._line.append(first)
        for other in others:
            line, self._line = b"".join(self._line), [other]
            self._take_line(line)

    # Lines

    def _send(self, message: dict) -> None:
        self._write(json.dumps(message))

    def _write(self, line: str) -> None:
        if not self._over:
            self._transport.get_pipe_transport(0).write(line.encode() + b"\n")

    def _take_line(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (ValueError, RecursionError):
            message = None
        match message:
            case {"method": str(method), "id": id}:
                # Begun at once, so that no later line overtakes it.
                task = asyncio.Task(self._answer(id, method, _params(message)), loop=asyncio.get_running_loop(),
                                    eager_start=True)
                self._answering[task] = _key(id)
                task.add_done_callback(self._forget)
            case {"method": str(method)}:
                if method == "serverRequest/resolved":
                    self._take_back(_params(message).get("requestId"))
                self._tell(self._on_note, method, _params(message))
            case {"id": int(id)} if "method" not in message:
                answer = self._calls.get(id)
                if answer and not answer.done():
                    answer.set_result(message)
            case _:
                log.warning("A line from Codex could not be read")

    def _take_back(self, id) -> None:
        """Codex does not wait for the answer to this request any more."""
        for task, key in self._answering.items():
            if key == _key(id):
                self._taken_back.add(task)
                task.cancel()

    def _forget(self, task: asyncio.Task) -> None:
        del self._answering[task]
        self._taken_back.discard(task)

    async def _answer(self, id, method: str, params: dict) -> None:
        if self._over:
            return
        try:
            result = await self._on_request(method, params)
            line = json.dumps({"id": id, "error": _UNKNOWN} if result is None else {"id": id, "result": result})
        except (Exception, asyncio.CancelledError) as error:
            if self._over or asyncio.current_task() in self._taken_back:
                return
            log.warning("A request from Codex could not be answered: %s", type(error).__name__)
            line = json.dumps({"id": id, "error": _WENT_WRONG})
        if asyncio.current_task() not in self._taken_back:  # its handler may have answered all the same
            self._write(line)

    def _tell(self, callback: Callable, *args) -> None:
        try:
            callback(*args)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as error:  # also a CancelledError, which is not meant for us
            _log_unhandled(error)


class _Pipes(asyncio.SubprocessProtocol):
    """Not asyncio's own streams: those have a limit for a line, and wait with the program's end for its stdout's."""

    def __init__(self, server: CodexServer) -> None:
        self._server = server

    def connection_made(self, transport: asyncio.SubprocessTransport) -> None:
        self._server.has_started(transport)

    def pipe_data_received(self, fd: int, data: bytes) -> None:
        try:
            self._server.take(data)
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException as error:  # asyncio would log it with its text, and before Python 3.13 with the data
            _log_unhandled(error)

    def pipe_connection_lost(self, fd: int, exc: Exception | None) -> None:
        if fd == 0:
            self._server.is_deaf()
        elif fd == 1:
            self._server.is_silent()

    def process_exited(self) -> None:
        self._server.has_exited()


async def _first(*events: asyncio.Event) -> None:
    waiting = [asyncio.create_task(event.wait()) for event in events]
    try:
        await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in waiting:
            task.cancel()


async def _within(seconds: float, event: asyncio.Event) -> None:
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(seconds):
            await event.wait()


def _log_unhandled(error: BaseException) -> None:
    log.warning("What Codex sent could not be handled: %s", type(error).__name__)


def _key(id) -> str:
    """1 and "1" are two ids."""
    return json.dumps(id)


def _params(message: dict) -> dict:
    params = message.get("params")
    return params if isinstance(params, dict) else {}


def _result(answer: dict) -> dict:
    match answer:
        case {"error": dict(error)}:
            message, code = error.get("message"), error.get("code")
            raise CodexError(message if isinstance(message, str) and message else _REFUSED,
                             code if isinstance(code, int) else None)
        case {"error": error} if error is not None:
            raise CodexError(_REFUSED)
        case {"result": dict(result)}:
            return result
        case {"result": None}:
            return {}
    raise EyeballError(_ODD_ANSWER)


def _check_version(user_agent) -> None:
    """From "eyeball/0.180.0 (...)": the name is ours, the number Codex's."""
    found = re.match(r"[^/\s]+/(\d+)\.(\d+)\.(\d+)", user_agent) if isinstance(user_agent, str) else None
    if not found:
        raise EyeballError(_UNREADABLE_VERSION)
    if tuple(map(int, found.groups())) < OLDEST:
        raise EyeballError(f"Codex {'.'.join(found.groups())} is too old for the chat. It {_NEEDS}")
