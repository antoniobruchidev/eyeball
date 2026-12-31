"""The cards that no request of Codex's waits for: a plan, and the questions of a message.

They may be open after Codex's own turn. For the chat that turn then goes on: its end is held back until the last card
is closed, or another turn begins.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..errors import EyeballError
from .claude import Ask
from .claude_items import reply
from .codex_questions import Card, message_card, plan_card, says_more
from .model import NOBODY_ANSWERED_AT_END, NOBODY_ANSWERED_AT_STOP, Event, PlanModeEvent, TurnEnd

NO_BECAUSE = "The owner said no to that, with this reason: {}"
_BEGIN_THE_PLAN = "Implement the plan."

log = logging.getLogger(__name__)


def own_reason(answer: dict) -> str | None:
    """The owner's words for a no. None if there are none, also because nobody answered."""
    reason = (answer.get("reason") or "").strip()
    return reason if reason not in ("", NOBODY_ANSWERED_AT_END, NOBODY_ANSWERED_AT_STOP) else None


@dataclass(eq=False)
class _Open:
    card: Card
    turn: str | None  # the one it came in
    task: asyncio.Task | None = None
    asked: bool = False  # the owner may see it
    answered: bool = False
    begins: bool = False  # Codex is being asked for the turn that follows from the answer


@dataclass(frozen=True)
class Codex:
    """What the cards need of the agent."""
    ask: Ask
    settled: Callable[[], Awaitable[None]]  # all that was told is in the chat
    show: Callable[[list[Event]], None]
    end: Callable[[TurnEnd], None]
    went_wrong: Callable[[bool], None]  # tells the owner; True: with an answer that was given
    turn: Callable[[], str | None]  # the one that runs
    steer: Callable[[str, str], Awaitable[None]]  # turn, text
    later: Callable[[str], None]  # hands a text in once the turn is over
    # A turn with that text, once none runs. The mode is asked for, and the last one called, just before.
    begin: Callable[[str, Callable[[], str] | None, Callable[[], None]], Awaitable[None]]
    mode_after_plan: Callable[[], str]


class OpenCards:
    def __init__(self, codex: Codex) -> None:
        self._codex = codex
        self._open: list[_Open] = []
        self._plan: dict | None = None  # the item of this turn
        self._held: TurnEnd | None = None

    @property
    def holding(self) -> bool:
        """Codex's turn is over, but not for the chat."""
        return self._held is not None

    def follow(self, item) -> None:
        """An item that is complete."""
        match item:
            case {"type": "plan", "id": str(), "text": str(text)} if text.strip():
                if self._plan and self._plan["id"] != item["id"]:  # only the last one is asked about
                    self._show_plan(self._plan)
                self._plan = item
            case {"type": "agentMessage", "id": str(id), "text": str(text), "questions": [_, *_]}:
                card = message_card(item)
                if card is None or says_more(item):
                    self._codex.show([reply(id, text, done=True)])
                if card:
                    self._put(card, self._after_choice)  # first, so that the turn stays open
                    self._replace(lambda older: older.card is not card and older.card.texts & card.texts)

    def asks_again(self, card: Card) -> None:
        """Codex now waits for the answer to this choice: that is instead of all it asked in messages of this turn."""
        turn = self._codex.turn()
        self._replace(lambda older: older.card.question["kind"] == "choice"
                      and (older.turn == turn or older.card.texts & card.texts))

    def begun(self) -> None:
        """Another turn has. That one's end counts."""
        self._held = None

    def turn_over(self, end: TurnEnd, well: bool) -> None:
        """`well`: so that its plan can be asked about."""
        self._held = end
        plan, self._plan = self._plan, None
        if plan and well:
            self._put(plan_card(plan["text"], self._codex.mode_after_plan()), self._after_plan)
        elif plan:
            self._show_plan(plan)
        self.release()

    def release(self, stopped: bool = False) -> None:
        """Tells of the turn's end, unless a card keeps it open or another turn is coming."""
        if self._held and not self._open and self._codex.turn() is None:
            end, self._held = self._held, None
            self._codex.end(TurnEnd(end.session_id, end.stopped or stopped))

    def close(self) -> None:
        """All but one whose turn Codex was asked for already."""
        for pending in list(self._open):
            if not pending.begins:
                self._take_away(pending)

    def forget(self) -> None:
        """The session is another one."""
        self.close()
        self._held = self._plan = None

    def mode_picked(self) -> None:
        for pending in self._open:
            if pending.card.question["kind"] == "plan" and not pending.answered:
                self._codex.show([PlanModeEvent(pending.card.question["id"], self._codex.mode_after_plan())])

    def _show_plan(self, plan: dict) -> None:
        self._codex.show([reply(plan["id"], plan["text"], done=True)])

    def _put(self, card: Card, then: Callable[[_Open, dict], Awaitable[None]]) -> None:
        pending = _Open(card, self._codex.turn())
        self._open.append(pending)
        pending.task = asyncio.create_task(self._ask(pending, then))

    def _take_away(self, pending: _Open) -> None:
        self._open.remove(pending)  # here: a task that never began does nothing any more, also not at its end
        pending.task.cancel()

    def _replace(self, is_old: Callable[[_Open], object]) -> None:
        for pending in [each for each in self._open if is_old(each)]:
            if pending.asked:  # it may have its answer, and its task not know yet: that one runs first
                asyncio.get_running_loop().call_soon(self._drop, pending)
            else:
                self._drop(pending)

    def _drop(self, pending: _Open) -> None:
        if pending in self._open and not pending.answered:
            self._take_away(pending)
            self.release()

    async def _ask(self, pending: _Open, then: Callable[[_Open, dict], Awaitable[None]]) -> None:
        stopped = False
        try:
            await self._codex.settled()
            question = pending.card.question
            if question["kind"] == "plan":  # it may have changed just now
                question["mode_after"] = self._codex.mode_after_plan()
            pending.asked = True
            answer = await self._codex.ask(question)
            pending.answered = True
            stopped = answer.get("reason") == NOBODY_ANSWERED_AT_STOP
            await then(pending, answer)
        except Exception as error:  # its text could hold some of the chat
            log.warning("An answer did not reach Codex: %s", type(error).__name__)
            self._codex.went_wrong(pending.answered)
        finally:
            if pending in self._open:
                self._open.remove(pending)
                self.release(stopped)

    async def _after_choice(self, pending: _Open, answer: dict) -> None:
        turn = self._codex.turn()
        if answer["answer"] == "deny":
            reason = own_reason(answer)
            text = reason and (reason if turn is None else NO_BECAUSE.format(reason))
        else:
            text = pending.card.message(answer) if pending.card.fits(answer) else None
        if not text:
            return
        if turn is not None:
            try:
                return await self._codex.steer(turn, text)
            except EyeballError:
                if self._codex.turn() == turn:  # it goes on, but does not take it
                    return self._codex.later(text)
        await self._begin(pending, text)

    async def _after_plan(self, pending: _Open, answer: dict) -> None:
        if answer["answer"] == "allow":
            await self._begin(pending, _BEGIN_THE_PLAN, self._codex.mode_after_plan)
        elif answer["answer"] == "deny" and (reason := own_reason(answer)):
            await self._begin(pending, reason, lambda: "plan")

    async def _begin(self, pending: _Open, text: str, mode: Callable[[], str] | None = None) -> None:
        def begins() -> None:
            pending.begins = True
        await self._codex.begin(text, mode, begins)
