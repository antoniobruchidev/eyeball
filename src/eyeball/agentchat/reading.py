"""Reads what was said in a session, in a program of its own.

A long session's file takes seconds and more than a gigabyte to read, which Python then does not all give back. So a
short-lived child reads it, one at a time per server, and hands over the one page that was asked for.
"""

import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
from collections.abc import Callable, Coroutine

from ..errors import EyeballError, NotFound

LIMIT_SECONDS = 60
_CHILD_SECONDS = LIMIT_SECONDS + 5  # the child's own limit, for when the server was killed and cannot end it
_LOOK_SECONDS = 0.25  # how often to look whether the server is ending
# -P: the folder it is started from must not be a source of modules.
_COMMAND = (sys.executable, "-P", "-m", "eyeball.agentchat.reading")
# Where git and Claude's files are, and Eyeball itself. No keys and tokens.
_NEEDED = ("PATH", "HOME", "CLAUDE_CONFIG_DIR", "PYTHONPATH")
_FAILED = "What was said in this session could not be read. Try again."
_TOO_LONG = "Reading what was said in this session took too long. Try again."
_ENDING = "Eyeball is ending. Open the session again afterwards."

log = logging.getLogger(__name__)

Page = tuple[list[dict], bool]


async def unless_ending[T](work: Coroutine[None, None, T], stopping: Callable[[], bool]) -> T:
    """What `work` gives. Raises if the server is ending. If this is cancelled, the work has ended when it returns."""
    reading = asyncio.create_task(work)
    try:
        while not reading.done():
            if stopping():
                raise EyeballError(_ENDING)
            await asyncio.wait([reading], timeout=_LOOK_SECONDS)
        return reading.result()
    finally:
        if not reading.done():
            reading.cancel()
            await asyncio.wait([reading])


class HistoryReader:
    def __init__(self, stopping: Callable[[], bool] = lambda: False, files_key: bytes = b"") -> None:
        """`stopping`: whether the server is ending, which waits for its requests and so would wait for the child.
        `files_key`: see `attachments.for_claude`."""
        self._stopping = stopping
        self._files_key = files_key
        self._turn: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None

    async def read(self, session_ids: list[str], cwd: str, before: str | None = None) -> Page:
        """The last page of the first session, or the one before the item `before`, which may also be in one of the
        others: see `sessions.earlier_history`. If this is cancelled, the child has ended when it returns."""
        answer = await unless_ending(self._in_turn(session_ids, cwd, before=before), self._stopping)
        return answer["items"], answer["earlier"]

    async def reply(self, session_ids: list[str], cwd: str, item_id: str) -> str:
        """The text of the reply with that id in one of these sessions. As `read`."""
        answer = await unless_ending(self._in_turn(session_ids, cwd, reply=item_id), self._stopping)
        return answer["reply"]

    async def _in_turn(self, session_ids: list[str], cwd: str, **wanted: str | None) -> dict:
        async with self._lock():
            try:
                async with asyncio.timeout(LIMIT_SECONDS):
                    code, out = await _run({"session_ids": session_ids, "cwd": cwd, **wanted,
                                             "files_key": self._files_key.hex()})
            except TimeoutError:
                log.warning("A session could not be read: it took over %s seconds", LIMIT_SECONDS)
                raise EyeballError(_TOO_LONG) from None
        try:
            answer = json.loads(out) if code == 0 else None
            if answer == "not found":
                raise NotFound("That message is not in this session.")
            if not {"reply"} <= answer.keys() and not {"items", "earlier"} <= answer.keys():
                raise KeyError
            return answer
        except (ValueError, TypeError, KeyError, AttributeError):
            log.warning("A session could not be read: exit code %s", code)
            raise EyeballError(_FAILED) from None

    def _lock(self) -> asyncio.Lock:
        """One for each event loop: an app that is started again has another."""
        loop = asyncio.get_running_loop()
        if self._turn is None or self._turn[0] is not loop:
            self._turn = loop, asyncio.Lock()
        return self._turn[1]


async def _run(asked: dict) -> tuple[int, bytes]:
    try:
        # Apart from the terminal and in a group of its own, with the git it calls.
        child = await asyncio.create_subprocess_exec(
            *_COMMAND, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,  # an error's text could hold some of the chat
            env={name: os.environ[name] for name in _NEEDED if name in os.environ}, cwd="/", start_new_session=True)
    except OSError as error:
        log.warning("A session could not be read: %s", type(error).__name__)
        raise EyeballError(_FAILED) from None
    try:
        out, _ = await child.communicate(json.dumps(asked).encode())
        return child.returncode, out
    finally:
        if child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            await child.wait()


def _main() -> None:
    signal.signal(signal.SIGALRM, signal.SIG_DFL)  # ends it at once, whatever it is doing
    signal.alarm(_CHILD_SECONDS)
    from .sessions import claude_reply, earlier_history  # only the child needs them

    asked = json.load(sys.stdin)
    session_ids, cwd = asked["session_ids"], asked["cwd"]
    try:
        if "reply" in asked:
            answer = {"reply": claude_reply(session_ids, cwd, asked["reply"])}
        else:
            items, earlier = earlier_history(session_ids, cwd, asked["before"], bytes.fromhex(asked["files_key"]))
            answer = {"items": items, "earlier": earlier}
    except NotFound:
        answer = "not found"
    json.dump(answer, sys.stdout)  # in ASCII: a text may hold half an emoji


if __name__ == "__main__":
    _main()
