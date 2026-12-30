"""What differs from agent to agent. The chats and their routes know an agent only by its `AgentKind`."""

import asyncio
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from .. import terminal
from ..errors import Conflict
from .chats import Chat
from .claude import Ask, ClaudeAgent, chat_env, leave_outer_session
from .model import Agent
from .reading import HistoryReader, Page
from .sessions import list_claude, whereabouts
from .trust import Trust, what_starts


@dataclass(frozen=True)
class AgentKind:
    id: str
    name: str  # for people
    cli: Callable[[], str | None]  # the owner's own program
    missing: str  # what is said where there is none
    make: Callable[[Chat, Ask], Agent]
    sessions: Callable[[Path], Awaitable[list[dict]]]  # a repo's, as the rows of `sessions.list_claude`
    history: Callable[[list[str], str, str | None], Awaitable[Page]]  # see `HistoryReader.read`
    whereabouts: Callable[[], Callable[[str], dict | None]]  # see `sessions.whereabouts`; off the event loop
    trust: Trust
    what_starts: Callable[[Path], dict]  # see `trust.what_starts`; off the event loop
    trust_question: str
    terminal: Callable[[str, str], list[str]]  # the program and a session's id -> what goes on with it in a terminal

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

    kind = AgentKind(
        id="claude", name="Claude",
        cli=lambda: shutil.which("claude"),
        missing="Claude Code was not found on this computer.",
        make=make,
        sessions=sessions,
        history=HistoryReader(stopping, files_key).read,
        whereabouts=lambda: whereabouts(terminals),
        trust=trust,
        what_starts=what_starts,
        trust_question="Do you trust the files in this repo? They may start commands and allow things without asking.",
        terminal=lambda cli, session_id: [cli, "--resume", session_id],
    )
    return kind
