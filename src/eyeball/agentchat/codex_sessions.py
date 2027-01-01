"""A repo's Codex sessions: which there are, and what was said in them.

Codex itself is asked, by a `codex app-server` that opens no session. It starts in an empty folder, so that it loads
nothing of a repo that nobody trusts yet, and ends when nobody has asked it for a minute.
"""

import asyncio
import contextlib
import logging
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

from .. import files
from ..errors import EyeballError, NotFound
from . import codex_items
from .attachments import without_block
from .chats import KEEP_ITEMS
from .claude_items import note
from .codex_rpc import CodexError, CodexServer, codex_env
from .model import cleared, cleared_id
from .reading import Page, unless_ending
from .sessions import can_go_on, check_id

IDLE_SECONDS = 60
LIMIT_SECONDS = 60  # for one list, or one page of a session
_CALL_SECONDS = 30
_PAGE = 100
_TITLE_LENGTH = 200
_NOT_LOADED = "(The output was not loaded.)"
_TOO_LONG = "Reading Codex's sessions took too long. Try again."

log = logging.getLogger(__name__)


class CodexReader:
    def __init__(self, cli: Callable[[], str], stopping: Callable[[], bool] = lambda: False,
                 files_key: bytes = b"") -> None:
        """`cli`: the owner's program; raises if there is none. `stopping` and `files_key`: see `HistoryReader`."""
        self._cli = cli
        self._stopping = stopping
        self._files_key = files_key
        self._program: _Program | None = None  # for the next one who asks
        self._programs: set[_Program] = set()  # that and those not gone yet

    async def history(self, session_ids: list[str], cwd: str, before: str | None = None) -> Page:
        """As `HistoryReader.read`."""
        return await self._limited(lambda: self._history(session_ids, cwd, before))

    async def reply(self, session_ids: list[str], cwd: str, item_id: str) -> str:
        """As `HistoryReader.reply`."""
        return await self._limited(lambda: self._reply(session_ids, cwd, item_id))

    async def close(self) -> None:
        """Ends the program, also for those who wait for an answer. The next one who asks starts it again."""
        await asyncio.gather(*(self._end(program) for program in self._programs))

    async def _limited[T](self, read: Callable[[], Awaitable[T]]) -> T:
        async def limited() -> T:
            try:
                async with asyncio.timeout(LIMIT_SECONDS):
                    return await read()
            except TimeoutError:
                log.warning("Codex's sessions could not be read: it took over %s seconds", LIMIT_SECONDS)
                raise EyeballError(_TOO_LONG) from None
        return await unless_ending(limited(), self._stopping)

    async def _history(self, session_ids: list[str], cwd: str, before: str | None) -> Page:
        """Goes from session to session as `sessions.earlier_history` does for Claude: a change there may be needed here
        too. But a session of Codex's does not tell that it began with /clear."""
        async with self._codex() as codex:
            for place, session_id in enumerate(session_ids):
                try:
                    items, earlier = await self._last_page(codex, session_id, cwd, before)
                except NotFound:
                    continue
                for newer, older in zip(session_ids[place:], session_ids[place + 1:], strict=False):
                    if earlier:
                        break
                    above, earlier = await self._last_page(codex, older, cwd, None)
                    items = [*above, note(cleared_id(newer), cleared("Codex")).item, *items]
                    if any(_can_be_asked_for(item) for item in above):
                        earlier = earlier or older != session_ids[-1]
                        break
                return items, earlier
        raise NotFound("That message is not in this session.")

    async def _last_page(self, codex: CodexServer, session_id: str, cwd: str, before: str | None) -> Page:
        """The last items before the reply or action `before` (None: of all), and whether there are earlier ones. Found
        by reading on from the newest: a cursor of Codex's is not known for an item."""
        newest_first: list[dict] = []
        seen: set[str] = set()
        found = before is None
        params = {"threadId": session_id, "sortDirection": "desc", "limit": _PAGE}
        async for page in codex.pages("thread/items/list", params, _CALL_SECONDS):
            entries = [entry for entry in reversed(page) if isinstance(entry, dict)]
            items = [entry.get("item") for entry in entries]
            without_output = [entry["item"].get("id") for entry in entries
                              if entry.get("outputDeferred") is True and isinstance(entry.get("item"), dict)]
            for item in reversed(await asyncio.to_thread(codex_items.history, items, self._files_key, cwd)):
                if item["id"] in seen:
                    continue
                seen.add(item["id"])
                if item["t"] == "action" and item["id"] in without_output:
                    item = {**item, "result": _NOT_LOADED}
                if found:
                    newest_first.append(item)
                elif item["id"] == before and _can_be_asked_for(item):
                    found = True
            if _start(newest_first) > 0:
                break
        if not found:
            raise NotFound("That message is not in this session.")
        start = _start(newest_first)
        return newest_first[::-1][start:], start > 0

    async def _reply(self, session_ids: list[str], cwd: str, item_id: str) -> str:
        """Read from the newest on, up to where it is."""
        async with self._codex() as codex:
            for session_id in session_ids:
                params = {"threadId": session_id, "sortDirection": "desc", "limit": _PAGE}
                async for page in codex.pages("thread/items/list", params, _CALL_SECONDS):
                    items = [entry.get("item") for entry in reversed(page) if isinstance(entry, dict)]
                    for item in await asyncio.to_thread(codex_items.history, items, self._files_key, cwd):
                        if item["id"] == item_id and item["t"] == "reply":
                            return item["text"]
        raise NotFound("That message is not in this session.")

    async def _list(self, repo_root: Path) -> list[dict]:
        async with self._codex() as codex:
            # Its own filter for a folder matches only that very one. Providers: else only the one that is set now.
            threads = [thread async for page in codex.pages(
                "thread/list", {"modelProviders": [], "limit": _PAGE}, _CALL_SECONDS) for thread in page]
        return await asyncio.to_thread(_rows, threads, repo_root)

    async def list(self, repo_root: Path) -> list[dict]:
        """As `sessions.list_claude`."""
        return await self._limited(lambda: self._list(repo_root))

    # The program

    @contextlib.asynccontextmanager
    async def _codex(self) -> AsyncIterator[CodexServer]:
        """The one that runs, for all who ask at the same time, or a new one."""
        program = self._program
        if program is None or not program.usable:
            program = self._program = _Program(self._cli())
            self._programs.add(program)
        program.users += 1
        program.keep()
        try:
            await asyncio.shield(program.starting)  # goes on for the others if this one leaves
            yield program.server
        except (CodexError, NotFound):
            raise
        except EyeballError:  # it has ended or does not answer
            program.usable = False
            raise
        finally:
            program.users -= 1
            if not program.users:
                program.end_after(IDLE_SECONDS if program.usable else 0, lambda: self._end(program))

    def _end(self, program: "_Program") -> asyncio.Task:
        program.keep()
        program.usable = False
        if program.ending is None:
            program.ending = asyncio.create_task(program.end())
            program.ending.add_done_callback(lambda _: self._programs.discard(program))
        return program.ending


class _Program:
    """One `codex app-server`, its folder, and how many use it."""

    def __init__(self, cli: str) -> None:
        self.users = 0
        self.usable = True
        self.ending: asyncio.Task | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._folder = tempfile.mkdtemp(prefix="eyeball-codex-")
        self.server = CodexServer(cli, Path(self._folder), codex_env(), lambda method, params: None, _refuse, self._gone)
        self.starting = asyncio.create_task(self.server.start())
        self.starting.add_done_callback(self._started)

    def keep(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def end_after(self, seconds: float, end: Callable[[], object]) -> None:
        self.keep()
        self._timer = asyncio.get_running_loop().call_later(seconds, end)

    async def end(self) -> None:
        await self.server.close()
        with contextlib.suppress(OSError):
            os.rmdir(self._folder)

    def _started(self, starting: asyncio.Task) -> None:
        if starting.cancelled() or starting.exception():  # asked for, also if nobody waits for it any more
            self.usable = False

    def _gone(self) -> None:
        self.usable = False


async def _refuse(method: str, params: dict) -> None:
    """Nothing that this one could ask for is given."""


def _can_be_asked_for(item: dict) -> bool:
    """By its id: only these have the same one in a running chat."""
    return item["t"] in ("reply", "action")


def _start(newest_first: list[dict]) -> int:
    """How many of the oldest are left out, so that the page begins with a reply or an action, by which the next one can
    be asked for."""
    if len(newest_first) <= KEEP_ITEMS:
        return 0
    fits = [place for place, item in enumerate(newest_first) if _can_be_asked_for(item)]
    first = max((place for place in fits if place < KEEP_ITEMS), default=None)
    if first is None:
        first = min(fits, default=len(newest_first) - 1)
    return len(newest_first) - 1 - first


def _rows(threads: list, repo_root: Path) -> list[dict]:
    checkouts = files.checkouts(repo_root)
    rows: dict[str, dict] = {}
    unread = 0
    for thread in threads:
        try:
            row = _row(thread)
            if can_go_on(Path(row["cwd"]), checkouts):
                rows.setdefault(row["session_id"], row)
        except Exception:  # whatever Codex gives, the others are listed
            unread += 1
    if unread:
        log.warning("Sessions of Codex that could not be read: %s", unread)
    return sorted(rows.values(), key=lambda row: row["changed"], reverse=True)


def _row(thread: dict) -> dict:
    """The title is empty if there is neither a name nor a text."""
    name, git, changed = thread.get("name"), thread.get("gitInfo"), thread["updatedAt"]
    if not isinstance(changed, int | float):
        raise TypeError
    if not os.path.isabs(thread["cwd"]):  # it would be taken for one in the server's own folder
        raise ValueError
    said = name if isinstance(name, str) and name.strip() else without_block(thread["preview"])
    title = " ".join(said.split())
    branch = git.get("branch") if isinstance(git, dict) else None
    return {"session_id": check_id(thread["id"]),
            "title": title if len(title) <= _TITLE_LENGTH else f"{title[:_TITLE_LENGTH]}…",
            "branch": branch if isinstance(branch, str) else None,
            "cwd": str(Path(thread["cwd"]).resolve()), "changed": changed}
