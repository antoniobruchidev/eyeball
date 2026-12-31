"""Two kinds of agent side by side: what each has of its own."""

import asyncio
from dataclasses import replace

import pytest

from eyeball.agentchat.chats import Chats
from eyeball.agentchat.model import Compacted, SessionEvent, TaskEvent, TurnEnd
from eyeball.agentchat.trust import Trust
from eyeball.errors import EyeballError, NotFound

from .chat_server import OTHER, SESSION, ask, digest, new_chat, on_loop, wait_for, write_session
from .fake_agent import FakeAgents, fake_kind, settle
from .test_chats import ALLOW, attached

pytestmark = pytest.mark.usefixtures("claude")

MODES = [{"value": "workspace", "name": "Works in this repo", "about": "Asks before it leaves the repo."},
         {"value": "read", "name": "Reads only", "about": None}]


class Codex(FakeAgents):
    """A second kind with one session, and what was asked of it."""

    def __init__(self, tmp_path, cwd):
        super().__init__(self._begin)
        self.read, self.open_in = [], None
        self.row = {"session_id": OTHER, "title": "Its own", "branch": None, "cwd": str(cwd), "changed": 0.0}
        self.kind = fake_kind(
            self, "codex", "Codex", sessions=self._sessions, history=self._history, cli=lambda: "/bin/echo",
            whereabouts=lambda: lambda session_id: self.open_in, trust=Trust(tmp_path / "trusted_by_codex.json"),
            terminal=lambda cli, session_id: [cli, "resume", session_id])

    @staticmethod
    def _begin(agent):
        agent.modes, agent.starts_in = MODES, ("workspace", None)

    async def _sessions(self, repo_root):
        return [self.row]

    async def _history(self, session_ids, cwd, before):
        self.read.append((session_ids, cwd, before))
        return [{"id": "r1", "t": "reply", "text": "from Codex", "done": True}], False


@pytest.fixture
def codex(app, repo, tmp_path):
    made = Codex(tmp_path, repo)
    app.state.chat_kinds["codex"] = made.kind
    return made


@pytest.fixture
def codex_trusted(codex, repo):
    codex.kind.trust.add(repo)


def with_codex(test):
    """Runs `test(chat, agent, chats)` with one open chat of a kind named Codex."""
    async def run():
        made = FakeAgents(Codex._begin)
        chats = Chats({"codex": fake_kind(made, "codex", "Codex")})
        chat = await chats.open("codex", "/", None, "", [], False)
        try:
            await asyncio.wait_for(test(chat, made.made[0], chats), 5)
        finally:
            made.made[0].errors.clear()
            made.made[0].open_gates()
            await chats.close_all()
    asyncio.run(run())


def notes(chat):
    return [item["text"] for item in chat.snapshot()["items"] if item["t"] == "note"]


def test_two_kinds_have_their_own_trust(here, repo, agents, codex):
    asked = here.post("/api/chats", json={"agent": "codex"})
    assert (asked.status_code, asked.json()["needs"]) == (409, "trust")
    assert (asked.json()["detail"], asked.json()["starts"]) == ("Do you trust this repo with Codex?", {"digest": "codex"})
    claudes = digest(here)
    assert here.post("/api/chats", json={"agent": "codex", "trust": claudes}).json()["needs"] == "trust"
    new_chat(here, agent="codex", trust="codex")
    assert here.post("/api/chats", json={"agent": "claude"}).json()["needs"] == "trust" and agents.made == []
    new_chat(here, trust=claudes)
    new_chat(here, agent="codex")
    assert (len(agents.made), len(codex.made)) == (1, 2)


def test_two_kinds_are_asked_about_at_once(here, agents, codex):
    """A yes for one does not give the chat that a yes for the other is just starting."""
    claudes, gate = digest(here), asyncio.Event()
    codex._prepare = lambda agent: (codex._begin(agent), agent.gates.update(start=gate))
    first = here.portal.start_task_soon(asyncio.to_thread, lambda: new_chat(here, agent="codex", trust="codex"))
    wait_for(lambda: codex.made and codex.made[0].calls)
    second = here.portal.start_task_soon(asyncio.to_thread, lambda: new_chat(here, trust=claudes))
    try:
        chat = second.result(5)
    finally:
        here.portal.call(gate.set)
    assert first.result(5) != chat and len(agents.made) == len(codex.made) == 1


def test_unknown_agent_is_refused(here, codex):
    for answer in (here.post("/api/chats", json={"agent": "gemini"}), here.get("/api/chats/sessions?agent=gemini")):
        assert (answer.status_code, answer.json()["detail"]) == (400, "agent must be claude or codex")


def test_only_installed_agents_are_offered(app, here, codex):
    assert here.get("/api/config").json()["chat_agents"] == ["claude", "codex"]
    app.state.chat_kinds["codex"] = replace(codex.kind, cli=lambda: None)
    assert here.get("/api/config").json()["chat_agents"] == ["claude"]
    answer = here.post("/api/chats", json={"agent": "codex"})
    assert (answer.status_code, answer.json()["detail"]) == (409, "Codex was not found on this computer.")


def test_each_kind_lists_its_own_sessions(here, repo, home, codex, codex_trusted, trusted):
    write_session(home, repo)
    codex.open_in = {"where": "elsewhere"}

    def listed(agent):
        rows = here.get(f"/api/chats/sessions?agent={agent}").json()["sessions"]
        return [(row["session_id"], row["open"]) for row in rows]

    assert listed("claude") == [(SESSION, None)] and listed("codex") == [(OTHER, {"where": "elsewhere"})]
    chat = new_chat(here, agent="codex", session_id=OTHER, anyway=True)
    assert listed("codex") == [(OTHER, {"where": "chat", "chat_id": chat})]


def test_a_session_resumes_with_the_chats_own_kind(app, here, repo, agents, codex, codex_trusted, trusted):
    chat = new_chat(here, agent="codex", session_id=OTHER)
    [agent] = codex.made
    assert agents.made == [] and agent.chat.session_id == OTHER and codex.read == [([OTHER], str(repo), None)]
    assert agent.chat.snapshot()["items"][0]["text"] == "from Codex"
    again = here.post("/api/chats", json={"agent": "codex", "session_id": OTHER})
    assert (again.status_code, again.json()["id"], again.json()["agent"]) == (200, chat, "codex")
    # It is no session of Claude's.
    assert here.post("/api/chats", json={"agent": "claude", "session_id": OTHER}).status_code == 404
    assert here.get(f"/api/chats/{chat}/earlier?before=r1").json()["items"][0]["text"] == "from Codex"
    assert codex.read[1:] == [([OTHER], str(repo), "r1")]
    on_loop(here, agent.die, "Codex ended by itself.")
    codex.open_in = {"where": "elsewhere"}
    assert here.post(f"/api/chats/{chat}/terminal").json()["needs"] == "anyway"
    moved = here.post(f"/api/chats/{chat}/terminal", json={"anyway": True})
    assert moved.status_code == 200, moved.text
    tab = app.state.terminals.get(moved.json()["terminal_id"])
    assert tab.label == "Codex"
    wait_for(lambda: f"resume {OTHER}".encode() in tab.replay())


def test_a_first_turn_of_one_kind_says_nothing_of_the_others_sessions(here, repo, home, agents, codex, codex_trusted, trusted):
    write_session(home, repo)  # just now
    here.post(f"/api/chats/{new_chat(here, agent='codex')}/messages", json={"text": "hello"})
    new_chat(here, session_id=SESSION)


def test_state_names_the_modes(here, agents, codex, codex_trusted, trusted):
    chat = new_chat(here, agent="codex")
    state = codex.made[0].chat.state()
    assert (state["agent"], state["agent_name"], state["mode"], state["modes"]) == ("codex", "Codex", "workspace", MODES)
    assert here.put(f"/api/chats/{chat}/settings", json={"mode": "read"}).status_code == 200
    refused = here.put(f"/api/chats/{chat}/settings", json={"mode": "plan"})
    assert (refused.status_code, refused.json()["detail"]) == (400, "mode must be one of workspace, read")
    assert ("set_mode", "plan") not in codex.made[0].calls
    new_chat(here)
    assert agents.made[0].chat.state()["agent_name"] == "Claude"


def test_texts_name_the_agent(here, codex, codex_trusted):
    chat = new_chat(here, agent="codex")
    [agent] = codex.made

    def to_terminal(**body):
        return here.post(f"/api/chats/{chat}/terminal", json=body).json()["detail"]

    assert to_terminal() == "There is no session to open yet. Write to Codex first."
    answer = ask(here, agent)
    assert to_terminal() == "Stop Codex or answer it first."
    here.post(f"/api/chats/{chat}/questions/q1/answer", json=ALLOW)
    answer.result(5)
    on_loop(here, agent.tell, SessionEvent(OTHER), TaskEvent("t1", "npm run dev", True))
    assert to_terminal() == "This ends what Codex still runs in the background."
    agent.chat._unheard = lambda chat_id: [{"id": "h1", "text": "login"}]
    on_loop(here, agent.tell, TaskEvent("t1", "", False))
    assert to_terminal() == "Codex would not hear how the commands that it handed to you end."


def test_the_note_on_what_is_out_of_reach_names_the_agent(app, here, repo, codex, codex_trusted):
    async def nothing(session_ids, cwd, before):
        if before is None:
            return [], False
        raise NotFound("That message is not in this session.")

    app.state.chat_kinds["codex"] = replace(codex.kind, history=nothing)
    chat = new_chat(here, agent="codex", session_id=OTHER)
    on_loop(here, codex.made[0].tell, Compacted())
    [note] = here.get(f"/api/chats/{chat}/earlier?before=r9").json()["items"]
    assert note["text"] == "What came before this was summed up by Codex and cannot be shown here."


def test_a_start_that_fails_names_the_agent(here, codex, codex_trusted):
    codex._prepare = lambda agent: agent.errors.update(start=RuntimeError("someone@example.com"))
    answer = here.post("/api/chats", json={"agent": "codex"})
    assert (answer.status_code, answer.json()["detail"]) == (502, "Codex could not be started. Try again.")


def test_the_notes_in_a_chat_name_the_agent():
    async def run(chat, agent, chats):
        await agent.tell(Compacted(), SessionEvent("s1"), TurnEnd("s2", False))
        assert notes(chat) == ["Codex goes on from a summary of what was said before this.",
                               "Codex no longer knows what is above."]
        [file] = attached(chat, "a.png")
        agent.gates["send"] = asyncio.Event()
        await chat.send("Look", files=[file.id])
        await settle()
        await agent.die("Codex ended by itself.")
        assert "It is not known whether your last message and its files reached Codex." in notes(chat)
    with_codex(run)


def test_a_session_is_looked_for_among_its_own_kinds_chats_only():
    async def run():
        made = {"claude": FakeAgents(), "codex": FakeAgents()}
        chats = Chats({id: fake_kind(agents, id, id.title()) for id, agents in made.items()})
        codex = await chats.open("codex", "/", "s1", "", [], False)
        claude = await chats.open("claude", "/", "s1", "", [], False)
        assert [chat.kind.id for chat in (codex, claude)] == ["codex", "claude"]
        assert await chats.open("codex", "/", "s1", "", [], False) is codex
        assert (chats.by_session("s1", "claude"), chats.by_session("s1", "codex")) == (claude, codex)
        new = await chats.open("claude", "/", None, "", [], False)
        await made["claude"].made[1].tell(SessionEvent("s1"))  # another of its kind has it
        assert new.session_id is None
        await made["codex"].made[0].die("Codex ended by itself.")
        again = await chats.open("codex", "/", "s1", "", [], False)
        assert again is not codex and chats.by_session("s1", "claude") is claude
        await chats.close_all()
    asyncio.run(asyncio.wait_for(run(), 5))


def test_an_end_that_fails_names_the_agent():
    async def run(chat, agent, chats):
        agent.errors["close"] = RuntimeError("stuck")
        with pytest.raises(EyeballError, match="^Codex could not be ended. Try again.$"):
            await chats.close(chat.id)
    with_codex(run)
