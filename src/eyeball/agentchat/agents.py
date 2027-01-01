"""What differs from agent to agent. The chats and their routes know an agent only by its `AgentKind`."""

import asyncio
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from .. import terminal
from ..errors import Conflict
from . import codex_trust
from .chats import Chat
from .claude import Ask, ClaudeAgent, chat_env, leave_outer_session
from .codex import CodexAgent, eyeball_tool
from .codex_sessions import CodexReader
from .model import Agent
from .reading import HistoryReader, Page
from .sessions import list_claude, whereabouts
from .trust import Trust, what_starts


async def _nothing_runs() -> None:
    pass


@dataclass(frozen=True)
class AgentKind:
    id: str
    name: str  # for people
    cli: Callable[[], str | None]  # the owner's own program
    missing: str  # what is said where there is none
    make: Callable[[Chat, Ask], Agent]
    sessions: Callable[[Path], Awaitable[list[dict]]]  # a repo's, as the rows of `sessions.list_claude`
    history: Callable[[list[str], str, str | None], Awaitable[Page]]  # see `HistoryReader.read`
    reply: Callable[[list[str], str, str], Awaitable[str]]  # see `HistoryReader.reply`
    whereabouts: Callable[[], Callable[[str], dict | None]]  # see `sessions.whereabouts`; off the event loop
    trust: Trust
    what_starts: Callable[[Path], dict]  # see `trust.what_starts`; off the event loop
    trust_question: str  # the window shows it above the list
    terminal: Callable[[str, str], list[str]]  # the program and a session's id -> what goes on with it in a terminal
    # A session's id and the dashboard terminal that was opened with `terminal` for it.
    in_terminal: Callable[[str, str], None] = lambda session_id, terminal_id: None
    close: Callable[[], Awaitable[None]] = _nothing_runs  # ends what runs beside the chats, as the server ends

    def need_cli(self) -> str:
        cli = self.cli()
        if cli is None:
            raise Conflict(self.missing)
        return cli


def claude_kind(*, base_url: str, results_for: Callable[[str], str | None], terminals: terminal.Registry,
                trust: Trust, stopping: Callable[[], bool], files_key: bytes) -> AgentKind:
    """`base_url`: this server's address on this computer. `results_for`: how the commands ended that the chat with that
    id handed over, for Claude to read while it works. `stopping` and `files_key`: see `HistoryReader`."""
    leave_outer_session()

    def make(chat: Chat, ask: Ask) -> ClaudeAgent:
        env = chat_env(chat.id, chat.token, f"{base_url}/api/chats/{chat.id}")
        return ClaudeAgent(cli=kind.need_cli(), cwd=chat.cwd, resume=chat.session_id, env=env, ask=ask,
                           extra_context=lambda: results_for(chat.id))

    async def sessions(repo_root: Path) -> list[dict]:
        return await asyncio.to_thread(list_claude, repo_root)

    reader = HistoryReader(stopping, files_key)
    kind = AgentKind(
        id="claude", name="Claude",
        cli=lambda: shutil.which("claude"),
        missing="Claude Code was not found on this computer.",
        make=make,
        sessions=sessions,
        history=reader.read,
        reply=reader.reply,
        whereabouts=lambda: whereabouts(terminals),
        trust=trust,
        what_starts=what_starts,
        trust_question="Claude will start in this repo and can run what the repo sets up.",
        terminal=lambda cli, session_id: [cli, "--resume", session_id],
    )
    return kind


def codex_kind(*, base_url: str, results_for: Callable[[str], str | None], terminals: terminal.Registry,
               trust: Trust, stopping: Callable[[], bool], files_key: bytes) -> AgentKind:
    """As `claude_kind`. `trust`: a list of its own, since a yes for one agent is none for the other."""
    moved: dict[str, str] = {}  # session -> the terminal that was opened for it last

    def make(chat: Chat, ask: Ask) -> CodexAgent:
        return CodexAgent(cli=kind.need_cli(), cwd=chat.cwd, resume=chat.session_id, ask=ask,
                          tool=eyeball_tool(chat, base_url), extra_context=lambda: results_for(chat.id),
                          files_key=files_key)

    def find_open() -> Callable[[str], dict | None]:
        """Only of the terminals opened from a chat, until Codex has ended there. Codex tells nothing of other places,
        but refuses to open a session that is open in one."""
        live = {session.id for session in terminals.live_sessions()}
        where = {session_id: {"where": "terminal", "terminal_id": terminal_id}
                 for session_id, terminal_id in list(moved.items()) if terminal_id in live}
        return where.get

    reader = CodexReader(lambda: kind.need_cli(), stopping, files_key)
    kind = AgentKind(
        id="codex", name="Codex",
        cli=lambda: shutil.which("codex"),
        missing="Codex was not found on this computer.",
        make=make,
        sessions=reader.list,
        history=reader.history,
        reply=reader.reply,
        whereabouts=find_open,
        trust=trust,
        what_starts=codex_trust.what_starts,
        trust_question=codex_trust.TRUST_QUESTION,
        # Without its shared server, which would run on afterwards, hold the session for a minute and keep the tab's keys.
        terminal=lambda cli, session_id: [cli, "resume", "--no-daemon", session_id],
        in_terminal=moved.__setitem__,
        close=reader.close,
    )
    return kind
