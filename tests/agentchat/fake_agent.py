"""A stand-in for an agent: it notes what is called and tells what the test wants told.

Hand `fake_kinds(agents)` to Chats, with `agents = FakeAgents()`; the agents it made are in its `made`.
"""

import asyncio
from pathlib import Path

from eyeball.agentchat.agents import AgentKind
from eyeball.agentchat.model import AgentInfo, Ended
from eyeball.agentchat.trust import Trust
from eyeball.errors import EyeballError, NotFound

MODES = [{"value": value, "name": name, "about": None} for value, name in
         [("default", "Asks first"), ("acceptEdits", "Accepts edits"), ("plan", "Plans"), ("auto", "Automatic")]]


class FakeAgent:
    def __init__(self, chat, ask):
        self.chat = chat
        self.ask = ask
        self.calls: list[tuple] = []
        self.pictures: list[list[str]] = []  # those of each message
        self.modes = MODES
        self.finished: list[str] = []  # method names of the calls that went through
        self.errors: dict[str, Exception] = {}  # method name -> what it raises
        self.gates: dict[str, asyncio.Event] = {}  # method name -> what it waits for
        self.running = False
        self.wanted: tuple = (None, None)  # the mode and model it was started with
        self.start_notes: list[str] = []
        self.starts_in: tuple | None = None  # the mode and model it starts with, if not those wanted
        self.sets_mode: str | None = None  # the mode set_mode() leads to, if not the one asked for
        self._closed = asyncio.Event()
        self._events: asyncio.Queue = asyncio.Queue()

    @property
    def sent(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "send"]

    def open_gates(self) -> None:
        for gate in self.gates.values():
            gate.set()

    async def tell(self, *events) -> None:
        """The program tells these; returns once the chat has taken them in."""
        for event in events:
            self._events.put_nowait(event)
        await settle()

    async def die(self, reason: str) -> None:
        self.running = False
        await self.tell(Ended(reason))

    async def _called(self, *call) -> None:
        self.calls.append(call)
        if gate := self.gates.get(call[0]):
            await gate.wait()
        if error := self.errors.get(call[0]):
            raise error
        self.finished.append(call[0])

    # What model.Agent has:

    async def start(self, mode=None, model=None) -> AgentInfo:
        """As ClaudeAgent's: closed before or meanwhile, it raises."""
        self.wanted = (mode, model)
        if not self._closed.is_set():
            called = asyncio.create_task(self._called("start"))
            closed = asyncio.create_task(self._closed.wait())
            await asyncio.wait([called, closed], return_when=asyncio.FIRST_COMPLETED)
            closed.cancel()
            if called.done():
                called.result()
            else:
                called.cancel()
        if self._closed.is_set():
            raise EyeballError("The chat was closed while it started.")
        self.running = True
        mode, model = self.starts_in or (mode, model)
        return AgentInfo(mode or "default", model, [{"value": "opus", "name": "Opus"}],
                         [{"name": "compact", "description": ""}], self.modes, self.start_notes)

    async def events(self):
        while True:
            event = await self._events.get()
            yield event
            if isinstance(event, Ended):
                return

    async def send(self, text, pictures=()):
        self.pictures.append(list(pictures))
        await self._called("send", text)

    async def stop(self):
        await self._called("stop")

    async def stop_task(self, task_id):
        await self._called("stop_task", task_id)

    async def set_mode(self, mode):
        await self._called("set_mode", mode)
        return self.sets_mode or mode

    async def set_model(self, model):
        await self._called("set_model", model)

    async def close(self):
        self._closed.set()
        await self._called("close")
        if self.running:  # as ClaudeAgent's: no `Ended` without a start
            self.running = False
            self._events.put_nowait(Ended(None))


class FakeAgents:
    def __init__(self, prepare=lambda agent: None):
        self.made: list[FakeAgent] = []
        self._prepare = prepare

    def __call__(self, chat, ask) -> FakeAgent:
        agent = FakeAgent(chat, ask)
        self._prepare(agent)
        self.made.append(agent)
        return agent


def fake_kind(agents: FakeAgents, id="claude", name="Claude", **changes) -> AgentKind:
    """A kind with no sessions, whose program is always there and does not start anything of a repo's."""
    async def sessions(repo_root):
        return []

    async def history(session_ids, cwd, before):
        return [], False

    async def reply(session_ids, cwd, item_id):
        raise NotFound("That message is not in this session.")

    return AgentKind(**{
        "id": id, "name": name, "cli": lambda: f"/bin/{id}", "missing": f"{name} was not found on this computer.",
        "make": agents, "sessions": sessions, "history": history, "reply": reply, "whereabouts": lambda: lambda session_id: None,
        "trust": Trust(Path("/nonexistent/trusted")), "what_starts": lambda repo_root: {"digest": id},
        "trust_question": f"Do you trust this repo with {name}?", "terminal": lambda cli, session_id: [cli, session_id],
        **changes})


def fake_kinds(agents: FakeAgents) -> dict[str, AgentKind]:
    return {"claude": fake_kind(agents)}


async def settle() -> None:
    """Lets everything that can go on without waiting for something outside go on."""
    for _ in range(30):
        await asyncio.sleep(0)
