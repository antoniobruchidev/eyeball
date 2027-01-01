"""What a browser can do with the chats, `/api/chats`, and what a chat's own agent can: open commands for the owner.

Whoever gets past the guards here runs commands on this computer, so they are those of the terminal's routes in
`api.create_app`, in the same order: the dashboard's header, the owner, the unlock. For the agent, which is no browser:
this computer only, and the chat's token. No request body, title or chat text goes to a log from here, nor the text of
an error, which could hold some.
"""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Annotated
from weakref import WeakValueDictionary

import pydantic
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from .. import remoteauth, replies, terminal, termlock, voice
from ..access import TERMINAL_LOCKED_CODE, _is_unlocked, _origin_ok, _owner_only, _unlock_key
from ..bodies import BodyTooLarge, read_capped
from ..errors import Conflict, EyeballError, NotFound, PermissionDenied, TerminalLocked, ValidationError
from ..handoff import MAX_REQUEST_BYTES
from .agents import AgentKind
from .attachments import Folder, TooLarge
from .chats import Chat, Chats, Viewer
from .claude_items import note
from .sessions import check_id

MAX_BODY_BYTES = 64 * 1024
# What `api` has an answer for. Anything else is answered here, or its text would go to the log.
_ANSWERED = (NotFound, ValidationError, PermissionDenied, Conflict, BodyTooLarge, HTTPException)
_JUST_WRITTEN_SECONDS = 60
_LOOK_SECONDS = 1  # how often to look whether a file may still arrive
_STALLED_SECONDS = 60  # with nothing of it coming
_UPLOAD_SECONDS = 3600
_TRY_AGAIN = 1013  # to the browser: come back with a new ticket, or learn that the chat is gone

log = logging.getLogger(__name__)


class _Body(BaseModel):
    """Strict: a request that is only half understood must not start or allow anything."""
    model_config = ConfigDict(extra="forbid", strict=True)


class OpenBody(_Body):
    agent: str
    session_id: str | None = None
    trust: str | None = None  # the digest of the list that the owner said yes to
    anyway: bool = False


class MessageBody(_Body):
    text: str
    files: list[str] = []  # their ids


class AnswerBody(_Body):
    answer: str
    reason: str | None = None
    answers: dict[str, str] | None = None


class SettingsBody(_Body):
    mode: str | None = None
    model: Annotated[str, Field(min_length=1, max_length=200)] | None = None


class TerminalBody(_Body):
    end_background: bool = False
    anyway: bool = False


class _Answer(JSONResponse):
    """JSON in ASCII: agents cut long output, at times through the middle of an emoji, and half a one is not UTF-8."""

    def render(self, content) -> bytes:
        return json.dumps(content).encode("ascii")


class _Route(APIRoute):
    def get_route_handler(self) -> Callable:
        handle = super().get_route_handler()

        async def answer(request: Request):
            try:
                return await handle(request)
            except _ANSWERED:
                raise
            except TooLarge as error:
                return JSONResponse(status_code=413, content={"detail": str(error)})
            except EyeballError as error:
                return JSONResponse(status_code=502, content={"detail": str(error)})
            except Exception as error:  # the SDK's too: they come as they are
                log.error("%s %s failed: %s", request.method, self.path, type(error).__name__)
                return JSONResponse(status_code=502, content={"detail": "That did not work. Try again."})

        return answer


def _needs(what: str, detail: str, **more) -> _Answer:
    """Not done: the owner has to say something first, or go elsewhere."""
    return _Answer(status_code=409, content={"detail": detail, "needs": what, **more})


async def _unless_left[T](request: Request, work: Coroutine[None, None, T]) -> T:
    """What `work` gives; it is ended if the browser leaves meanwhile. The request's body has to be read already."""
    async def until_left() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    working, left = asyncio.create_task(work), asyncio.create_task(until_left())
    try:
        await asyncio.wait([working, left], return_when=asyncio.FIRST_COMPLETED)
        if not working.done():
            raise HTTPException(status_code=499, detail="The browser has left.")
        return working.result()
    finally:
        for task in (working, left):
            task.cancel()
        await asyncio.gather(working, left, return_exceptions=True)


async def _arriving(request: Request, check: Callable[[], None]) -> AsyncIterator[bytes]:
    """The body as it comes. Raises if the browser leaves or sends no more, and what `check` raises, which is asked
    all the while."""
    began = heard = time.monotonic()
    while True:
        receiving = asyncio.create_task(request.receive())
        try:
            while not (await asyncio.wait([receiving], timeout=_LOOK_SECONDS))[0]:
                check()
                if time.monotonic() - heard > _STALLED_SECONDS:
                    raise HTTPException(status_code=408, detail="The upload stopped halfway.")
            message = receiving.result()
        finally:
            receiving.cancel()
        if message["type"] == "http.disconnect":
            raise HTTPException(status_code=499, detail="The browser has left.")
        heard = time.monotonic()
        if heard - began > _UPLOAD_SECONDS:
            raise HTTPException(status_code=408, detail="The upload took too long.")
        check()
        if message.get("body"):
            yield message["body"]
        if not message.get("more_body"):
            return


def add_routes(app: FastAPI, *, chats: Chats, kinds: dict[str, AgentKind], terminals: terminal.Registry,
               tickets: terminal.TicketBook, lock: termlock.TerminalLock, eyeball_dir: Path, voice_client,
               from_dashboard: Callable, unlock_required: Callable,
               open_handoff: Callable[[str, bytes], Awaitable[dict]], read_handoff: Callable[[str, str], dict],
               files: Folder, stopping: Callable[[], bool]) -> None:
    repo_root = Path(eyeball_dir).resolve().parent
    # Held while a session is opened in a chat or moved to a terminal: only one program may write to it.
    session_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
    # The new chat that a yes to the trust question is starting, by the kind's id.
    trusted_starts: dict[str, asyncio.Task[Chat | _Answer]] = {}

    def owner(request: Request) -> None:
        # The second lock: the middleware refuses a tester already.
        _owner_only(request, "a chat with an agent")

    router = APIRouter(prefix="/api/chats", route_class=_Route, default_response_class=_Answer,
                       dependencies=[Depends(from_dashboard), Depends(owner)])
    Unlock = Annotated[str | None, Depends(unlock_required)]

    def still_unlocked(unlock: str | None) -> None:
        """The unlock may have ended since the guard looked, as while the body came in. Counts as activity."""
        if unlock is not None and not lock.book.touch(unlock):
            raise TerminalLocked("locked")

    async def read[B: _Body](request: Request, unlock: str | None, model: type[B]) -> B:
        """The body. Not by FastAPI, whose errors repeat what was sent."""
        raw = await read_capped(request, MAX_BODY_BYTES, "message")
        still_unlocked(unlock)
        try:
            return model.model_validate_json(raw or b"{}")
        except pydantic.ValidationError:
            known = ", ".join(model.model_fields)
            raise ValidationError(f"The body must be JSON with nothing but: {known}.") from None

    def find(chat_id: str) -> Chat:
        chat = chats.get(chat_id)
        if chat is None:
            raise NotFound("There is no such chat.")
        return chat

    # Which there are

    @router.get("")
    async def list_chats(unlocked: Annotated[bool, Depends(_is_unlocked)]):
        rows = []
        for state in chats.list():
            row = {key: value for key, value in state.items() if key not in ("queue", "commands")}
            if not unlocked:  # the title is the owner's first message
                row |= {"title": None, "reason": None, "models": [], "background": [], "handoffs": []}
            rows.append(row)
        return {"chats": rows}

    @router.get("/sessions")
    async def list_sessions(unlock: Unlock, agent: str = ""):
        kind = find_kind(agent)
        rows = await kind.sessions(repo_root)
        find_open = await asyncio.to_thread(kind.whereabouts)
        still_unlocked(unlock)

        def is_open(session_id: str) -> dict | None:
            chat = chat_of(kind, session_id)
            return {"where": "chat", "chat_id": chat.id} if chat else find_open(session_id)

        return {"sessions": [{**row, "title": row["title"] or "Untitled", "open": is_open(row["session_id"])}
                             for row in rows]}

    def find_kind(agent: str) -> AgentKind:
        if agent not in kinds:
            raise ValidationError(f"agent must be {' or '.join(kinds)}")
        return kinds[agent]

    def chat_of(kind: AgentKind, session_id: str) -> Chat | None:
        """The chat in which that session of this agent's runs."""
        return chats.by_session(session_id, kind.id)

    def where_open(kind: AgentKind, session_id: str) -> dict | None:
        return kind.whereabouts()(session_id)

    # Starting and ending

    @router.post("", status_code=201)
    async def open_chat(request: Request, unlock: Unlock):
        body = await read(request, unlock, OpenBody)
        kind = find_kind(body.agent)
        session_id = check_id(body.session_id) if body.session_id is not None else None
        kind.need_cli()
        if session_id is None:
            return await open_new(kind, body, unlock)
        async with session_lock(session_id):
            return await resume(kind, session_id, body, unlock, request)

    def session_lock(session_id: str) -> asyncio.Lock:
        return session_locks.setdefault(session_id, asyncio.Lock())

    @contextlib.asynccontextmanager
    async def session_of(chat_id: str):
        """Holds the session that the chat has. While this waits, /clear may give the chat another one."""
        while True:
            session_id = find(chat_id).session_id or ""
            async with session_lock(session_id):
                if (find(chat_id).session_id or "") == session_id:
                    yield
                    return

    async def without_trust(kind: AgentKind, yes: str | None) -> _Answer | None:
        """The question, unless `yes` is to the list as it is now."""
        starts = await asyncio.to_thread(kind.what_starts, repo_root)
        if yes == starts["digest"]:
            return None
        return _needs("trust", kind.trust_question, starts=starts)

    async def open_new(kind: AgentKind, body: OpenBody, unlock: str | None):
        # One yes sent twice, as by a double click, starts one chat.
        starting = trusted_starts.get(kind.id)
        if body.trust and starting is not None and not starting.done():
            started = await asyncio.shield(starting)
            return started if isinstance(started, _Answer) else _Answer(started.state())
        if await asyncio.to_thread(kind.trust.has, repo_root):
            return (await start(kind, unlock, repo_root)).state()
        if not body.trust:
            return await without_trust(kind, None)
        starting = trusted_starts.get(kind.id)  # another request may have begun one meanwhile
        if starting is None or starting.done():
            starting = trusted_starts[kind.id] = asyncio.create_task(start_if_trusted(kind, body.trust, unlock))
        started = await asyncio.shield(starting)
        return started if isinstance(started, _Answer) else started.state()

    async def start_if_trusted(kind: AgentKind, yes: str, unlock: str | None) -> Chat | _Answer:
        if question := await without_trust(kind, yes):
            return question
        still_unlocked(unlock)
        await asyncio.to_thread(kind.trust.add, repo_root)
        return await start(kind, unlock, repo_root)

    async def resume(kind: AgentKind, session_id: str, body: OpenBody, unlock: str | None, request: Request):
        if chat := chat_of(kind, session_id):
            return await running(chat, session_id)
        rows = await kind.sessions(repo_root)
        row = next((row for row in rows if row["session_id"] == session_id), None)
        if row is None:
            raise NotFound("That session is not one of this repo's.")
        trusted = await asyncio.to_thread(kind.trust.has, repo_root)

        async def refusal(asks_for_trust: bool) -> _Answer | None:
            # Looked at last: whatever opens the session after this is not seen.
            found = await asyncio.to_thread(where_open, kind, session_id)
            if chat := chat_of(kind, session_id):  # it has only now said which session it has
                return await running(chat, session_id)
            if found is None and may_be_a_first_turns(kind, row):
                found = {"where": "unknown"}
            if terminal := elsewhere(kind, found, anyway=True):  # it comes before the question of trust
                return terminal
            if asks_for_trust and (question := await without_trust(kind, body.trust)):
                return question
            return elsewhere(kind, found, body.anyway)

        if refused := await refusal(asks_for_trust=not trusted):
            return refused
        chats.check_room(session_id)
        still_unlocked(unlock)
        if not trusted:
            await asyncio.to_thread(kind.trust.add, repo_root)
        items, earlier = await _unless_left(request, kind.history([session_id], row["cwd"], None))
        # A long session took seconds to read.
        if refused := await refusal(asks_for_trust=False):
            return refused
        return (await start(kind, unlock, Path(row["cwd"]), session_id, row["title"], items, earlier)).state()

    def elsewhere(kind: AgentKind, found: dict | None, anyway: bool) -> _Answer | None:
        """The refusal for a session that `where_open` found. One in a dashboard terminal is never opened twice."""
        if found and found["where"] == "terminal":
            return _needs("terminal", "This session is open in a terminal.", terminal_id=found["terminal_id"])
        if found and not anyway:
            # Codex by its name, as in the window's question before a terminal is opened.
            what = "This" if kind.id == "claude" else f"This {kind.name} session"
            return _needs("anyway", f"{what} seems to be open in another terminal or dashboard. Continue here anyway?",
                          where=found["where"])
        return None

    async def running(chat: Chat, session_id: str) -> _Answer:
        # `open` waits if it is still starting.
        return _Answer((await chats.open(chat.kind.id, chat.cwd, session_id, "", [], False)).state())

    def may_be_a_first_turns(kind: AgentKind, row: dict) -> bool:
        """A new chat's session may be in the list a moment before the chat knows that it is its own."""
        return time.time() - row["changed"] < _JUST_WRITTEN_SECONDS and any(
            state["agent"] == kind.id and state["session_id"] is None and state["status"] in ("working", "asking")
            for state in chats.list())

    async def start(kind: AgentKind, unlock: str | None, cwd: Path, session_id: str | None = None,
                    title: str = "", items: list[dict] = (), earlier: bool = False) -> Chat:
        still_unlocked(unlock)
        return await chats.open(kind.id, cwd, session_id, title, list(items), earlier)

    @router.delete("/{chat_id}")
    async def close_chat(chat_id: str, unlock: Unlock):
        find(chat_id)
        still_unlocked(unlock)
        await chats.close(chat_id)
        return {"ok": True}

    @router.post("/{chat_id}/terminal")
    async def to_terminal(chat_id: str, request: Request, unlock: Unlock):
        kind = find(chat_id).kind
        check_can_move(find(chat_id))
        body = await read(request, unlock, TerminalBody)
        cli = kind.need_cli()
        async with session_of(chat_id):
            found = None
            if find(chat_id).state()["status"] == "ended":  # a live one has the session itself
                found = await asyncio.to_thread(where_open, kind, find(chat_id).session_id)
            # Nothing waits from here to the closing.
            still_unlocked(unlock)
            chat = find(chat_id)
            check_can_move(chat)
            state = chat.state()
            other = chat_of(kind, chat.session_id)
            if other not in (None, chat):
                return _needs("chat", "This session goes on in another chat.", chat_id=other.id)
            if refusal := elsewhere(chat.kind, found, body.anyway):
                return refusal
            background, handoffs = state["background"], state["handoffs"]
            if (background or handoffs) and not body.end_background:
                lost = [f"This ends what {kind.name} still runs in the background."] if background else []
                lost += [f"{kind.name} would not hear how the commands that it handed to you end."] if handoffs else []
                return _needs("end_background", " ".join(lost), background=background, handoffs=handoffs)
            terminals.check_room()
            await chats.close(chat_id)  # returns once the program is gone
            try:
                session = terminals.create(argv=kind.terminal(cli, chat.session_id), cwd=chat.cwd,
                                           label=kind.name)  # labels are shown without an unlock: no title
            except Exception as error:
                log.error("no terminal for a chat's session: %s", type(error).__name__)
                why = f" {error}" if isinstance(error, EyeballError) else ""
                raise EyeballError(f"The chat is closed, but no terminal could be opened.{why} "
                                   "The session is still in the list.") from None
            kind.in_terminal(chat.session_id, session.id)
            return {"terminal_id": session.id}

    def check_can_move(chat: Chat) -> None:
        status = chat.state()["status"]
        if status in ("working", "asking"):
            raise Conflict(f"Stop {chat.kind.name} or answer it first.")
        if status == "ended" and chat.session_id is None:
            raise Conflict("This chat has ended and has no session to open. Start a new one.")
        if status == "starting" or chat.session_id is None:
            raise Conflict(f"There is no session to open yet. Write to {chat.kind.name} first.")

    # What is said in one

    @router.get("/{chat_id}/earlier")
    async def earlier_items(chat_id: str, request: Request, unlock: Unlock, before: str = ""):
        chat = find(chat_id)
        if not chat.sessions():
            raise NotFound("That message is not in this session.")
        try:
            items, earlier = await _unless_left(request, chat.kind.history(chat.sessions(), str(chat.cwd), before))
        except NotFound:
            if not chat.compacted:
                raise
            # A session may be read only from its last summary on, as by Claude's SDK.
            why = f"What came before this was summed up by {chat.kind.name} and cannot be shown here."
            items, earlier = [note(f"before_{before}", why).item], False
        still_unlocked(unlock)
        return {"items": items, "earlier": earlier}

    @router.get("/{chat_id}/questions")
    async def open_questions(chat_id: str, unlock: Unlock):
        """The open ones, each with its notice in the inbox."""
        return {"questions": [
            {"question": question, "item": chats.notices.item_of(question["id"]) if chats.notices else None}
            for question in find(chat_id).open_questions()]}

    @router.get("/{chat_id}/replies/{item_id}/spoken")
    async def spoken_reply(chat_id: str, item_id: str, request: Request, unlock: Unlock):
        chat = find(chat_id)
        markdown = chat.finished_reply(item_id)
        if markdown is None:  # an older one: the session has it
            try:
                markdown = await _unless_left(request, chat.kind.reply(chat.sessions(), str(chat.cwd), item_id))
            except NotFound:
                if not chat.compacted:
                    raise NotFound("There is no such reply.") from None
                raise NotFound(f"This reply was summed up by {chat.kind.name} with what came before it, "
                               "and cannot be read aloud.") from None
            still_unlocked(unlock)
        return {"id": item_id, "markdown": markdown, "segments": replies.segments(markdown)}

    @router.post("/{chat_id}/messages")
    async def send_message(chat_id: str, request: Request, unlock: Unlock):
        find(chat_id)
        body = await read(request, unlock, MessageBody)
        chat = find(chat_id)

        def some_are_gone() -> _Answer:
            known = {file.id for file in chat.files_known(body.files)}
            return _needs("files", "Some files are not on the computer any more. Attach them again, or remove them.",
                          lost=[file_id for file_id in body.files if file_id not in known])

        try:
            if body.files:
                given = chat.files_to_send(body.text, body.files)
                # In the end it may not be sent after all, as when the chat ends now. Then it is only kept for longer.
                lost = await asyncio.to_thread(files.take, given)
                still_unlocked(unlock)
                find(chat_id)
                for file in chat.files_known(lost):
                    chat.forget_file(file.id)
            # Nothing waits from here on.
            message_id = await chat.send(body.text, files=body.files)
        except NotFound:
            find(chat_id)  # or the chat itself is gone
            return some_are_gone()
        return {"id": message_id}

    @router.delete("/{chat_id}/messages/{message_id}")
    async def take_message_back(chat_id: str, message_id: str, unlock: Unlock):
        chat = find(chat_id)
        still_unlocked(unlock)
        message = chat.take_back(message_id)
        await asyncio.to_thread(files.note_unsent, message.files)
        return {"text": message.text, "files": [file.shown() for file in message.files]}

    @router.post("/{chat_id}/attachments", status_code=201)
    async def attach_file(chat_id: str, request: Request, unlock: Unlock, name: str = ""):
        """A file as the raw body, for a message that is sent later."""
        chat = find(chat_id)

        def check() -> None:
            still_unlocked(unlock)
            chat.check_takes_files()
            if stopping():
                raise EyeballError("Eyeball is ending. Attach the file again afterwards.")

        check()
        length = request.headers.get("content-length", "")
        file = await files.receive(name, int(length) if length.isdecimal() else None, _arriving(request, check))
        try:
            check()
            chat.add_file(file)
        except Exception:
            await asyncio.to_thread(files.remove, file.id)
            raise
        return file.shown()

    @router.delete("/{chat_id}/attachments/{file_id}")
    async def remove_file(chat_id: str, file_id: str, unlock: Unlock):
        chat = find(chat_id)
        still_unlocked(unlock)
        file = chat.forget_file(file_id)
        await asyncio.to_thread(files.remove, file.id)
        return {"ok": True}

    @router.post("/{chat_id}/stop")
    async def stop_turn(chat_id: str, unlock: Unlock):
        chat = find(chat_id)
        still_unlocked(unlock)
        await chat.stop()
        return {"ok": True}

    @router.post("/{chat_id}/tasks/{task_id}/stop")
    async def stop_task(chat_id: str, task_id: str, unlock: Unlock):
        chat = find(chat_id)
        still_unlocked(unlock)
        await chat.stop_task(task_id)
        return {"ok": True}

    @router.post("/{chat_id}/questions/{question_id}/answer")
    async def answer_question(chat_id: str, question_id: str, request: Request, unlock: Unlock):
        find(chat_id)
        body = await read(request, unlock, AnswerBody)
        # Nothing waits from here on: the unlock, that the question is open and the answer are one step.
        find(chat_id).answer(question_id, body.model_dump())
        return {"ok": True}

    @router.put("/{chat_id}/settings")
    async def change_settings(chat_id: str, request: Request, unlock: Unlock):
        find(chat_id)
        body = await read(request, unlock, SettingsBody)
        if body.mode is None and body.model is None:
            raise ValidationError("Name a mode or a model.")
        chat = find(chat_id)
        modes = [mode["value"] for mode in chat.state()["modes"]]
        if body.mode is not None and modes and body.mode not in modes:  # none: it is still starting
            raise ValidationError(f"mode must be one of {', '.join(modes)}")
        if body.mode is not None:
            await chat.set_mode(body.mode)
        if body.model is not None:
            await chat.set_model(body.model)
        return {"ok": True}

    @router.post("/{chat_id}/voice")
    async def hear(chat_id: str, request: Request, unlock: Unlock):
        """The words of a clip, for the browser to put in the field. Nothing is sent to the agent."""
        find(chat_id)

        def unavailable(why: str) -> _Answer:
            return _Answer(status_code=503, content={"detail": why, "reason": "voice_unavailable"})

        if voice_client is None:
            return unavailable("voice needs the transcribe service; run eyeball voice-setup")
        try:
            clip = await read_capped(request, voice.MAX_CLIP_BYTES, "recording")
        except BodyTooLarge:
            return _Answer(status_code=413, content={
                "detail": "that recording is over 10 MB; keep clips under about 5 minutes"})
        if not clip:
            raise ValidationError("the recording is empty")
        still_unlocked(unlock)
        try:
            text = await voice_client.transcribe(clip, *voice.clip_name(request.headers.get("content-type")))
        except voice.TranscriptionError as error:
            return unavailable(str(error))
        return {"text": voice.clean_transcript(text)}

    # What its agent asks for

    # Without the guards for browsers: each route here has to call `from_its_agent` first.
    agent_router = APIRouter(prefix="/api/chats", route_class=_Route, default_response_class=_Answer)

    async def from_its_agent(chat_id: str, request: Request, limit: int) -> bytes:
        """The body, once it is known that the chat's own program sent it: the lock of the terminal's hook routes."""
        if remoteauth.is_remote(request.scope):
            raise PermissionDenied("a chat's agent asks from this computer only")
        chat = find(chat_id)
        if chat.state()["status"] == "ended":
            raise NotFound("This chat has ended.")
        if not chat.token_matches(request.headers.get("x-eyeball-chat-token", "").encode("latin-1", "replace")):
            raise PermissionDenied("wrong chat token")
        return await read_capped(request, limit, "request")

    @agent_router.post("/{chat_id}/handoffs", status_code=201)
    async def open_command(chat_id: str, request: Request):
        return await open_handoff(chat_id, await from_its_agent(chat_id, request, MAX_REQUEST_BYTES))

    @agent_router.get("/{chat_id}/handoffs/{handoff_id}")
    async def read_command(chat_id: str, handoff_id: str, request: Request):
        await from_its_agent(chat_id, request, 0)
        return read_handoff(chat_id, handoff_id)

    # Looking on

    @router.post("/{chat_id}/ticket")
    async def issue_ticket(chat_id: str, unlock: Unlock):
        find(chat_id)
        # No activity: a window that lost its connection asks for one by itself.
        if unlock is not None and not lock.book.live(unlock):
            raise TerminalLocked("locked")
        # The ticket carries the unlock it was issued under, so the socket it opens closes when that unlock ends.
        return {"ticket": tickets.issue(chat_id, holder=unlock), "expires_in": tickets.ttl}

    @app.websocket("/api/chats/ws")
    async def chat_socket(socket: WebSocket, ticket: str = ""):
        chat, holder = admit(socket, ticket)
        if chat is None:
            await socket.close(code=1008)  # before accept, and the same whatever was wrong
            return
        await socket.accept()
        locked = asyncio.Event()
        unwatch = _watch(lock, holder, locked)
        viewer = chat.view()
        # The first of these to end says why the socket closes.
        jobs = {asyncio.create_task(_show(socket, viewer, locked)): _TRY_AGAIN,
                asyncio.create_task(_until_left(socket)): None,
                asyncio.create_task(locked.wait()): TERMINAL_LOCKED_CODE}
        try:
            await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            code = TERMINAL_LOCKED_CODE if locked.is_set() else next(jobs[job] for job in jobs if job.done())
        finally:
            chat.leave(viewer)
            unwatch()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
        if code is not None:
            with contextlib.suppress(Exception):  # the browser may be gone already
                await socket.close(code=code)

    def admit(socket: WebSocket, ticket: str) -> tuple[Chat | None, str | None]:
        """As for the terminal's socket. The origin first: a page from elsewhere must not use up a ticket."""
        redeemed = tickets.redeem_full(ticket) if _origin_ok(socket) else None
        if redeemed is None:
            return None, None
        chat_id, holder = redeemed
        if remoteauth.is_remote(socket.scope) and (
                holder is None or not lock.book.valid(holder, _unlock_key(lock, socket.scope))):
            return None, None
        return chats.get(chat_id), holder

    # Not `include_router`, which hides the routes in one entry: the list of all routes, and the test that every one
    # is open or closed to testers on purpose, have to see them.
    app.router.routes.extend([*router.routes, *agent_router.routes])


def _watch(lock: termlock.TerminalLock, holder: str | None, locked: asyncio.Event) -> Callable[[], None]:
    """Sets `locked` when the unlock ends. The book may say so from a worker thread."""
    if holder is None:
        return lambda: None
    loop = asyncio.get_running_loop()

    def ended() -> None:
        with contextlib.suppress(RuntimeError):  # the loop is closed, and the socket with it
            loop.call_soon_threadsafe(locked.set)

    return lock.book.watch(holder, ended)


async def _show(socket: WebSocket, viewer: Viewer, locked: asyncio.Event) -> None:
    """Returns when the viewer was too slow or the chat is gone."""
    while (frame := await viewer.queue.get()) is not None and not locked.is_set():
        await socket.send_text(json.dumps(frame))


async def _until_left(socket: WebSocket) -> None:
    """Whatever the browser sends is dropped: it acts through the routes, each with its guards."""
    while (await socket.receive())["type"] != "websocket.disconnect":
        pass
