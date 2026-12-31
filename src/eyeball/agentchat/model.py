"""What a chat is made of, whichever agent is behind it.

Items, questions and answers are plain dicts because they go to the browser as JSON:

    item: {"id": str, "t": "user", "text": str, "from": "owner" | "eyeball"}
           # and "files": [{"name": str}] for one that has some
          {"id": str, "t": "reply", "text": str, "done": bool}
          {"id": str, "t": "action", "tool": str, "input": dict, "result": str | None,
           "failed": bool, "done": bool}  # and "denied": True for one that was not allowed
          {"id": str, "t": "question", "question": Question}
          {"id": str, "t": "note", "text": str, "offer": "sign_in" | "resume" | "terminal" | None}
          # A reply or an action has "unplaced": True if the agent's own file has it not, or not at that place. So
          # nobody can ask for what came before it.
    Question: {"id": str, "kind": "permission" | "choice" | "plan", "tool": str, "title": str,
               "input": dict, "why": str | None, "always": {"rules": [str], "saved": str} | None,
               "mode_after": str | None,  # for a plan: the mode that approving it sets
               "state": "open" | "answered" | "gone", "answer": Answer | None}
              # and "folder": str for a command that is known to run in another folder than the chat's
    Answer: {"answer": "allow" | "always" | "deny", "reason": str | None,
             "answers": {question text: str} | None}
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

# The reason of a no that a question gets as its chat ends, or once it has ended.
NOBODY_ANSWERED_AT_END = "Nobody answered: the chat ended. Ask again if it is still needed."
# The same as the owner presses Stop.
NOBODY_ANSWERED_AT_STOP = "Nobody answered: the owner pressed Stop. Ask again if it is still needed."


def cleared(name: str) -> str:
    """The note after /clear. `name`: the agent's."""
    return f"{name} no longer knows what is above."


def cleared_id(session_id: str) -> str:
    """The id of that note, above what is said in the session that follows."""
    return f"cleared_{session_id}"


def summed_up(name: str) -> str:
    return f"{name} goes on from a summary of what was said before this."


@dataclass
class ItemEvent:
    item: dict  # new, or replaces the one with its id


@dataclass
class PieceEvent:
    id: str
    text: str  # to append to that reply


@dataclass
class TaskEvent:
    id: str
    text: str
    running: bool


@dataclass
class SessionEvent:
    """Which session the program has from now on. Begins and ends no turn. None, as after /clear: a new one that has no
    name yet, and the one before is left."""
    session_id: str | None


@dataclass
class Compacted:
    """The agent goes on from a summary of what was said so far."""


@dataclass
class TurnStart:
    """The agent has begun to work, perhaps by itself. May come several times in one turn."""


@dataclass
class TurnEnd:
    session_id: str | None
    stopped: bool


@dataclass
class ModeEvent:
    mode: str
    fallback: bool = False  # nobody chose it: it is in effect only because another could not be set or kept


@dataclass
class PlanModeEvent:
    """Another mode is what approving that open plan now sets."""
    question_id: str
    mode_after: str


@dataclass
class FolderUnsure:
    """The command of that open question may run in another folder than the question says."""
    question_id: str


@dataclass
class Ended:
    reason: str | None  # None: closed on purpose


Event = (ItemEvent | PieceEvent | TaskEvent | SessionEvent | Compacted | TurnStart | TurnEnd | ModeEvent
         | PlanModeEvent | FolderUnsure | Ended)


@dataclass
class AgentInfo:
    mode: str
    model: str | None
    models: list[dict]  # {"value", "name"}
    commands: list[dict]  # {"name", "description"}
    modes: list[dict]  # {"value", "name", "about": str | None}: those the owner can pick
    notes: list[str] = field(default_factory=list)  # for the owner: what it could not be started with


class Agent(Protocol):
    async def start(self, mode: str | None = None, model: str | None = None) -> AgentInfo:
        """`mode` and `model`: what the session had before; None if that is not known."""
    def events(self) -> AsyncIterator[Event]: ...
    async def send(self, text: str, pictures: list[str] = ()) -> None:
        """`pictures`: the paths of those that are attached. The text names them too."""
    async def stop(self) -> None: ...
    async def stop_task(self, task_id: str) -> None: ...
    async def set_mode(self, mode: str) -> str:
        """The mode that is now in effect, which may be another. Each agent itself has to refuse one that is not among its
        `modes`, with a ValidationError, also while it starts: before that nobody else knows them."""
    async def set_model(self, model: str) -> None: ...
    async def close(self) -> None: ...
