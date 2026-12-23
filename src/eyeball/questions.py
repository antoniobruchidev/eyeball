"""Claude's open permission questions, and with them whether text may be typed
into a terminal: its Enter would press "Yes" in an open question.

`eyeball ask` (ask_hook.py) reports each question and waits for the answer from
the phone. Nobody reports an answer given in the terminal, so a question counts
as open until something shows that it cannot be: its tool ran, or the turn or
the session it is of went on or ended. In doubt it is open. That costs the owner
a message that is not sent; the other mistake would approve a command.

The hooks are processes of their own, so their reports arrive in any order. As
in `chat`, everything goes by the time an event happened. All of this runs on
the server's event loop, so each call is one step for everybody else.
Nothing here logs: an input can hold a secret.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from secrets import token_hex
from weakref import WeakKeyDictionary

from .ask_hook import question_texts
from .chat import JITTER, MAX_ID_CHARS, alive, event_pid, event_time, in_group
from .errors import ValidationError

# Seconds that a question may stay on the screen after its hook has confirmed
# the answer. The hook prints it within two; Claude Code then takes 0.1.
SETTLE = 3.0
# A hook that has not asked for the answer for so long is not waiting any more.
WAITING = 5.0
# Claude Code sends its notice about six seconds after the question, or later.
NOTICE_AFTER = 5.0
# The `agent` of a question that nobody can tell whose it is. No helper has it.
_NOBODY = ""
MAX_QUESTIONS = 50  # open at once in one terminal
MAX_ANSWER_CHARS = 4000
# What `eyeball ask` may post: 64 KB of input and a few short fields.
MAX_BODY_BYTES = 128 * 1024

_TOOL_EVENTS = ("PostToolUse", "PostToolUseFailure")
_TURN_EVENTS = ("UserPromptSubmit", "Stop", "StopFailure")
_EVENTS = (*_TOOL_EVENTS, *_TURN_EVENTS, "SubagentStop", "SessionStart", "SessionEnd")

_MESSAGES = {
    "AskUserQuestion": "Claude has a question for you",
    "ExitPlanMode": "Claude has a plan for you to approve",
}


def message(tool: str) -> str:
    """For the inbox, which is read without the terminal password."""
    return _MESSAGES.get(tool, f"Claude needs your permission to use {tool}")


@dataclass(eq=False)
class _Question:
    session: str | None  # Claude Code's id of the conversation
    pid: int | None
    agent: str | None  # the helper of Claude's that asks, or None for Claude
    at: float
    # None for one that is known only from Claude Code's late notice, or that
    # had to be refused.
    call: str | None = None
    tool: str = ""
    input: dict = field(default_factory=dict)
    cut: bool = False
    id: str = field(default_factory=lambda: f"q_{token_hex(8)}")
    # `at` for people, taken on receipt: the hooks' clock stands still while the
    # computer sleeps.
    asked_at: str = ""
    seen: float = 0.0  # when its hook last asked for the answer
    hidden: bool = False
    answer: dict | None = None
    taken: float | None = None  # when the hook confirmed that it has the answer
    noticed: bool = False  # Claude Code's own notice of it has come
    closed: float | None = None
    item: str | None = None  # its id in the inbox

    def waiting(self, now: float) -> bool:
        return now - self.seen <= WAITING

    def blocks(self, now: float) -> bool:
        if self.taken is None or now <= self.taken + SETTLE:
            return True
        # An MCP tool may insist on the user. Then a hook's Allow does nothing,
        # so only a report shows that the question is gone.
        return not self.denied and self.tool.startswith("mcp__")

    def answered(self, now: float) -> bool:
        """Not so if the hook went away before it got the answer: then the
        question is still in the terminal."""
        return self.answer is not None and (self.taken is not None or self.waiting(now))

    @property
    def denied(self) -> bool:
        return self.taken is not None and self.answer == {"allow": False}

    def explains(self, session: object, at: float) -> bool:
        """Whether Claude Code's notice from then can be of this question. It
        sends one for each, and only while the question is on the screen."""
        if self.call is None or self.noticed or self.session != session or at < self.at + NOTICE_AFTER:
            return False
        gone = min((one for one in (self.closed, self.taken and self.taken + JITTER) if one is not None),
                   default=at)
        return at <= gone


@dataclass(eq=False)
class _Event:
    name: str
    session: str | None
    pid: int | None
    agent: str | None
    at: float
    call: str | None
    source: str | None

    def same_claude(self, q: _Question) -> bool:
        """A `claude -p` that Claude itself runs reports to this terminal too."""
        if None not in (self.pid, q.pid) and self.pid != q.pid:
            return False
        if q.session in (None, self.session):  # None: a notice that does not say
            return True
        # After /clear or /resume the same process has another conversation.
        # It starts up only once, so a "startup" is of another Claude.
        return self.name == "SessionStart" and self.source != "startup" and self.pid is not None \
            and self.pid == q.pid

    def closes(self, q: _Question) -> bool:
        if not self.same_claude(q):
            return False
        if self.name in _TOOL_EVENTS:
            # Claude waits for this report, so it cannot be stamped too late.
            return q.call is not None and self.call == q.call and self.agent == q.agent and self.at >= q.at
        if self.at <= q.at + JITTER:
            return False
        if self.name == "SubagentStop":
            return q.agent is not None and self.agent == q.agent
        if self.agent is not None:
            return False
        if self.name == "SessionEnd":
            return True
        if self.name == "SessionStart":
            return self.source in ("startup", "resume", "clear") or (
                q.agent is None and self.source != "compact")
        # Helpers run in the background: Claude's turns go on beside them.
        return q.agent is None


class _Terminal:
    def __init__(self):
        self.asked: list[_Question] = []
        # What may turn out to be about a question that is still on its way.
        self.events: deque[_Event] = deque(maxlen=200)
        # Questions that are over, for a notice that comes after that.
        self.over: deque[_Question] = deque(maxlen=MAX_QUESTIONS)
        self.hooked: set[int] = set()  # the Claudes that have `eyeball ask`
        self.over_items: list[str] = []  # inbox items to put away
        # What the last unexplained notice is held as; None if its turn was over.
        self.held: _Question | None = None

    def _put_away(self, q: _Question) -> None:
        if q.item is not None:
            self.over_items.append(q.item)
            q.item = None

    def drop(self, q: _Question) -> None:
        self.asked.remove(q)
        self._put_away(q)

    def taken(self, q: _Question, now: float) -> None:
        q.taken = now
        # A tool that may ask again keeps its item, as it holds text back.
        if q.blocks(now + SETTLE + 1):
            return
        self._put_away(q)

    def close(self, q: _Question, at: float) -> None:
        if q in self.asked:
            self.drop(q)
        q.closed, q.input = at, {}
        self.over.append(q)

    def tidy(self, now: float) -> None:
        for q in list(self.asked):
            if q.pid is not None and not alive(q.pid):
                self.drop(q)
            elif q.denied and not q.blocks(now):
                self.close(q, q.taken + JITTER)

    def hold(self, q: _Question) -> _Question | None:
        """Adds a question that only holds text back, one for each asker.
        Gives the one that does, or None if it is over already."""
        def whose(one: _Question):
            return one.call, one.session, one.pid, one.agent

        same = [one for one in self.asked if whose(one) == whose(q)]
        if any(e.closes(q) for e in self.events):
            return None
        newer = next((one for one in same if one.at >= q.at), None)
        if newer is not None:
            return newer
        q.item = next((one.item for one in same if one.item is not None), None)
        self.asked = [one for one in self.asked if one not in same] + [q]
        return q


class Book:
    """The questions of all terminals of this server. `tab` is a terminal
    session; what is kept of it goes with it."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock  # the hooks' own, as in `chat`
        self._terminals: WeakKeyDictionary[object, _Terminal] = WeakKeyDictionary()

    def _of(self, tab) -> _Terminal:
        terminal = self._terminals.get(tab)
        if terminal is None:
            terminal = self._terminals[tab] = _Terminal()
        terminal.tidy(self._clock())
        return terminal

    # -- may text be typed? ----------------------------------------------------

    def blocks_text(self, tab) -> bool:
        """Whether a question may be on the screen, where Enter would answer it.
        Everything that types into a terminal by itself asks this."""
        now = self._clock()
        return any(q.blocks(now) for q in self._of(tab).asked)

    def heard_from(self, tab, foreground: int | None) -> bool:
        """Whether the Claude in front has shown that it reports its questions.
        `foreground` is the terminal's foreground group."""
        return any(in_group(pid, foreground) for pid in self._of(tab).hooked)

    # -- what the hooks report -------------------------------------------------

    def announce(self, tab, body: dict) -> None:
        """A Claude that has the hook for questions, by its own report."""
        pid = event_pid(body.get("pid"))
        if pid is not None:
            terminal = self._of(tab)
            terminal.hooked = {one for one in terminal.hooked if alive(one)} | {pid}

    def open(self, tab, body: dict) -> str | None:
        """A new question: its id, or None if it is over already."""
        session, tool, call = (_short(body, key) for key in ("session_id", "tool", "call"))
        agent = _short(body, "agent_id") if body.get("agent_id") is not None else None
        tool_input, cut = body.get("input"), body.get("cut")
        if len(call) != 64 or not isinstance(tool_input, dict) or type(cut) is not bool:
            raise ValidationError("not a question")
        terminal, now = self._of(tab), self._clock()
        if len(terminal.asked) >= MAX_QUESTIONS:
            raise ValidationError("too many questions")
        self.announce(tab, body)
        at = event_time(body.get("at"), now)
        asked_at = datetime.fromtimestamp(time.time() - (now - at), timezone.utc).isoformat()
        q = _Question(session, event_pid(body.get("pid")), agent, at, call, tool, tool_input, cut,
                      asked_at=asked_at, seen=now)
        # A tool report is used up by its question; the others may close more.
        closers = sorted((e for e in terminal.events if e.closes(q)), key=lambda e: e.name in _TOOL_EVENTS)
        if closers:
            if closers[0].name in _TOOL_EVENTS:
                terminal.events.remove(closers[0])
            terminal.close(q, closers[0].at)
            return None
        terminal.asked.append(q)
        return q.id

    def refused(self, tab, body: object) -> None:
        """A question that `open` could not take is in the terminal all the
        same, so it holds text back until whoever asks goes on. If that cannot
        be read, until the session ends."""
        body = body if isinstance(body, dict) else {"agent_id": _NOBODY}
        agent, session = body.get("agent_id"), body.get("session_id")
        if agent is not None and not (isinstance(agent, str) and len(agent) <= MAX_ID_CHARS):
            agent = _NOBODY
        self._of(tab).hold(_Question(
            session if isinstance(session, str) and len(session) <= MAX_ID_CHARS else None,
            event_pid(body.get("pid")), agent, event_time(body.get("at"), self._clock())))

    def event(self, tab, name: str, body: dict) -> None:
        """Anything else that a hook reports, which may close questions."""
        if name not in _EVENTS:
            return
        try:
            session, agent, call, source = (
                _short(body, key) if body.get(key) is not None else None
                for key in ("session_id", "agent_id", "call", "source"))
        except ValidationError:
            return
        event = _Event(name, session, event_pid(body.get("pid")), agent,
                       event_time(body.get("at"), self._clock()), call, source)
        terminal = self._of(tab)
        closed = [q for q in terminal.asked if event.closes(q)]
        if name in _TOOL_EVENTS:
            # One report, one question. Of two alike it is the one that the
            # phone allowed, or else the older, which the terminal shows first.
            closed = sorted((q for q in closed if not q.denied), key=lambda q: (q.answer is None, q.at))[:1]
        for q in closed:
            terminal.close(q, event.at)
        if not (closed and name in _TOOL_EVENTS):
            terminal.events.append(event)

    def notice(self, tab, body: dict) -> bool:
        """Claude Code's own notice that a question waits. It comes late and
        does not say which. False if that question is known here; otherwise it
        blocks text until the turn is over. Anything malformed blocks too."""
        terminal = self._of(tab)
        session, at = body.get("session_id"), event_time(body.get("at"), self._clock())
        known = next((q for q in (*terminal.over, *terminal.asked) if q.explains(session, at)), None)
        if known is not None:
            known.noticed = True
            return False
        # The question came some seconds before its notice, so nothing that is
        # stamped after the notice is too close to it.
        terminal.held = terminal.hold(_Question(session, event_pid(body.get("pid")), None, at - JITTER))
        return True

    def poll(self, tab, question_id: str) -> dict:
        """The waiting hook asks for the answer."""
        now = self._clock()
        q = next((q for q in self._of(tab).asked if q.id == question_id), None)
        if q is not None:
            q.seen = now
        return {"id": question_id, "open": q is not None, "answer": q.answer if q is not None else None}

    def taken(self, tab, question_id: str) -> None:
        """The hook has the answer and gives it to Claude now. That it was sent
        to the hook says nothing: the hook may have given up before."""
        q = next((q for q in self._of(tab).asked if q.id == question_id), None)
        if q is not None and q.answer is not None and q.taken is None:
            self._of(tab).taken(q, self._clock())

    # -- the inbox -------------------------------------------------------------

    def keep_item(self, tab, question_id: str, item_id: str | None) -> None:
        for q in self._of(tab).asked:
            if q.id == question_id:
                q.item = item_id

    def keep_notice(self, tab, item_id: str | None) -> None:
        """The item of the notice that `notice` could not explain."""
        terminal = self._of(tab)
        if item_id is None:
            return  # it could not be kept; one from before stays that of the hold
        if terminal.held is not None:
            terminal.held.item = item_id
        else:  # its turn was over before it came
            terminal.over_items.append(item_id)

    def over_items(self, tab) -> list[str]:
        """The items to put away now, each given once: their questions are
        closed, or Claude has the answer."""
        terminal = self._of(tab)
        items, terminal.over_items = terminal.over_items, []
        return items

    def end(self, tab) -> None:
        """The terminal has ended, and with it all it asked."""
        terminal = self._of(tab)
        for q in list(terminal.asked):
            terminal.drop(q)

    def kept_items(self, tab) -> list[str]:
        """The items of all that may still be open, notices too. No other
        permission item of this terminal's has a reason to be there."""
        return [q.item for q in self._of(tab).asked if q.item is not None]

    def open_items(self, tab) -> list[str]:
        """The items of the questions that hooks reported, for a new one that
        must not take their place. Also if an answer is still on its way: the
        question comes back if nobody takes it."""
        return [q.item for q in self._of(tab).asked if q.call is not None and q.item is not None]

    def helper_items(self, tab) -> list[str]:
        """The inbox items of helpers' open questions. Claude's own reply says
        that Claude's questions are over, but not these."""
        return [q.item for q in self._of(tab).asked if q.call is not None and q.agent is not None and q.item is not None]

    # -- the owner -------------------------------------------------------------

    def _shown(self, tab) -> list[_Question]:
        now = self._clock()
        return sorted((q for q in self._of(tab).asked if q.call is not None and not q.answered(now)),
                      key=lambda q: q.at)

    def shown(self, tab, unlocked: bool) -> list[dict]:
        """The open questions, oldest first. What Claude wants to do can hold a
        secret, so without the terminal password there is only the tool."""
        now = self._clock()
        return [{
            "id": q.id, "tool": q.tool, "input": q.input if unlocked else None, "cut": q.cut,
            "answerable": q.answer is None and q.waiting(now), "hidden": q.hidden,
            "at": q.asked_at,
        } for q in self._shown(tab)]

    def hide(self, tab, question_id: str) -> bool:
        """Put the card away. The question stays open for all that matters."""
        q = next((q for q in self._shown(tab) if q.id == question_id), None)
        if q is not None:
            q.hidden = True
        return q is not None

    def answer(self, tab, question_id: str, body: object) -> str | None:
        """Take the owner's answer for the hook to fetch, or say why not."""
        if not isinstance(body, dict) or len(body) != 1 or not (
                type(body.get("allow")) is bool or isinstance(body.get("answers"), dict)):
            raise ValidationError('the body is {"allow": true or false} or {"answers": {question: answer}}')
        q = next((q for q in self._shown(tab) if q.id == question_id), None)
        if q is None:
            return "already_answered"
        if q.answer is not None or not q.waiting(self._clock()):
            return "terminal_only"
        if body.get("allow") is not False:
            if q.cut:
                return "cut"
            if ("answers" in body) != (q.tool == "AskUserQuestion"):
                raise ValidationError("a question with options takes answers, and no other does")
            if "answers" in body:
                _check_answers(body["answers"], question_texts(q.input))
        q.answer = body
        return None


def _short(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not 0 < len(value) <= MAX_ID_CHARS:
        raise ValidationError("not a question")
    return value


def _check_answers(answers: dict, texts: list[str] | None) -> None:
    if texts is None or set(answers) != set(texts):
        raise ValidationError("every question needs its answer")
    for text in answers.values():
        if not isinstance(text, str) or not text.strip():
            raise ValidationError("every question needs its answer")
        if len(text) > MAX_ANSWER_CHARS:
            raise ValidationError(f"an answer is longer than {MAX_ANSWER_CHARS} characters")
        try:
            text.encode()
        except UnicodeEncodeError:
            raise ValidationError("an answer has characters that cannot be sent") from None
