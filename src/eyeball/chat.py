"""The chat with Claude in one terminal: what the owner wrote and what Claude
said, for the phone app. In memory only, and gone with the terminal.

`eyeball chat` (chat_hook.py) reports it from Claude Code's hooks. Each report
is a process of its own that nobody waits for, so they arrive in any order.
Everything here therefore goes by the time an event happened, never by when it
came: the same events give the same chat, whichever arrives first. Nothing here
logs, since every text is the owner's work.
"""
from __future__ import annotations

import math
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import replies
from .errors import ValidationError

OWNER = "owner"
CLAUDE = "claude"

MAX_MESSAGES = 200
MAX_TEXT_BYTES = 256 * 1024
MAX_PARTS = 2000  # of one message; Claude Code sends some lines in each
MAX_ID_CHARS = 200
# For all messages of one terminal; at the other two limits it would be 50 MB.
MAX_CHAT_BYTES = 2 * 1024 * 1024
# What the hook may post: one text, as JSON, and a few short fields.
MAX_EVENT_BYTES = 2 * 1024 * 1024
# Before the text and not after it: there it could end up in a code block.
CUT_NOTE = "*This message is too long to show here. This is only its beginning.*\n\n"
_GAP = "[...]\n"  # in place of parts that have not come

# Two processes started together may note their times the wrong way round, so
# times closer than this say nothing about what came first.
JITTER = 1.0

# Claude Code submits these as prompts too, and so does `handoff.wake_text`.
_FROM_A_PROGRAM = re.compile(
    r"\s*(?:<(?:task-notification|teammate-message|cross-session-message)\b|\[eyeball\] )"
)
# The lines Claude Code puts around text that was pasted, as ours always is.
_PASTE_MARK = re.compile(r'^</?pasted_content id="[^"\n]*">\n?', re.MULTILINE)


def _cut(text: str, limit: int) -> tuple[str, bool]:
    """At most `limit` bytes of `text`, and whether some of it went. What is
    not a character (half a surrogate pair) could never be sent as JSON."""
    raw = text.encode("utf-8", "replace")
    return raw[:limit].decode("utf-8", "ignore"), len(raw) > limit


def _squash(text: str) -> str:
    """For comparing: Stop's text and the parts differ in blank space."""
    return "".join(text.split())


@dataclass(eq=False)
class _Message:
    who: str
    at: float
    turn: str | None
    id: str = field(default_factory=lambda: f"c_{secrets.token_hex(4)}")
    # All of it, or None while there are only parts.
    text: str | None = None
    text_at: float = math.inf
    text_cut: bool = False
    # What has come of it from MessageDisplay, under Claude Code's id for it.
    key: str | None = None
    parts: dict[int, str] = field(default_factory=dict)
    parts_at: float = math.inf
    parts_bytes: int = 0
    parts_cut: bool = False
    last: int | None = None  # the index of its last part, once that has come
    closed: bool = False  # `text` is confirmed by all the parts
    final: bool = False
    # Wall time minus the hooks' clock, taken on receipt: that clock stands
    # still while the computer sleeps.
    offset: float = 0.0
    seq: int = 0
    shown: dict | None = None  # what `messages` gives, until it changes

    def set_text(self, text: str, at: float) -> None:
        self.text, self.text_cut = _cut(text, MAX_TEXT_BYTES)
        self.text_at = at
        self.at = min(at, self.parts_at)

    def add_part(self, index: int, delta: str, final: bool, at: float) -> None:
        self.parts_at = min(self.parts_at, at)
        self.at = min(self.text_at, self.parts_at)
        if index >= MAX_PARTS:
            self.parts_cut = True
            return
        part, cut = _cut(delta, MAX_TEXT_BYTES - self.parts_bytes)
        self.parts[index] = part
        self.parts_bytes += len(part.encode())
        self.parts_cut = self.parts_cut or cut
        if final:
            self.last = index

    def close_if_whole(self) -> None:
        if self.whole():
            if self.text is None:
                self.text, self.text_cut = self.joined(), self.parts_cut
            self.closed = True
            self.parts, self.parts_bytes = {}, 0

    @property
    def size(self) -> int:
        # An empty part takes room too.
        return self.parts_bytes + 100 * len(self.parts) + (len(self.text.encode()) if self.text is not None else 0)

    def blank(self) -> bool:
        """Nothing to show yet, and nothing to know it by."""
        return not self.text and not any(part.strip() for part in self.parts.values())

    def whole(self) -> bool:
        return self.last is not None and all(n in self.parts for n in range(self.last + 1))

    def joined(self) -> str:
        out, expected = [], 0
        for index in sorted(self.parts):
            if index != expected:
                out.append(_GAP)
            out.append(self.parts[index])
            expected = index + 1
        return "".join(out)

    def fits(self, want: str, cut: bool) -> bool:
        """Whether this can be the message that reads `want`, a squashed text,
        by what has come of it so far."""
        if self.text is not None and _squash(self.text) != want:
            return False
        cut = cut or self.parts_cut
        position = expected = 0
        for index in sorted(self.parts):
            piece = _squash(self.parts[index])
            found = position if index == expected else want.find(piece, position)
            if found < 0 or not want.startswith(piece, found):
                # Two texts that were cut need not end at the same place.
                return cut and expected > 0
            position, expected = found + len(piece), index + 1
        return cut or not self.whole() or position == len(want)


class Chat:
    def __init__(self, clock=time.monotonic):
        # The hooks' clock: monotonic time is the same in every process.
        self._clock = clock
        self._entries: list[_Message] = []
        self._by_key: dict[str, _Message] = {}
        # Never goes back, not even for a new conversation: `after` is one.
        self._seq = 0
        self._claude: str | None = None  # Claude Code's id of the conversation
        self._others: dict[str, None] = {}  # ids that are not, or no longer, it
        self._pid: int | None = None  # the Claude that last named itself
        self._reset()

    def _reset(self) -> None:
        # Tells a phone that what it has is of an earlier conversation.
        self.id = secrets.token_hex(4)
        self._entries.clear()
        self._by_key.clear()
        # The latest of each. A prompt and a Stop come with their turn.
        self._asked: tuple[float, str | None] = (-math.inf, None)
        self._stopped: tuple[float, str | None] = (-math.inf, None)
        self._spoke_at = self._ended_at = self._named_at = -math.inf
        self._began = -math.inf
        self._from_start = self._resumed = False
        self._dropped = False

    # -- reading ---------------------------------------------------------------

    @property
    def state(self) -> str:
        """"working" from a prompt until the end of its turn, or of Claude."""
        (asked, turn), (stopped, stopped_turn) = self._asked, self._stopped
        # The next prompt may be stamped before the Stop of the turn before it.
        others = None not in (turn, stopped_turn) and turn != stopped_turn
        waiting = asked > self._ended_at and asked > (stopped - JITTER if others else stopped)
        # A Stop hook of the person's own can send Claude back to work.
        went_on = self._spoke_at > max(stopped, self._ended_at) + JITTER
        gone = self._pid is not None and not alive(self._pid)
        return "working" if (waiting or went_on) and not gone else "idle"

    @property
    def complete(self) -> bool:
        """Whether this is all of the conversation. Otherwise the terminal has
        more: it was continued, its beginning was missed, or it grew too long."""
        return self._from_start and not self._dropped

    def heard_from(self, foreground: int | None) -> bool:
        """Whether the Claude in front has reported itself, which proves that
        it has the hooks. `foreground` is the terminal's foreground group."""
        return self._named_at > self._ended_at and in_group(self._pid, foreground)

    def messages(self, after: int = 0) -> list[dict]:
        """Those that are new or changed since `after`, oldest first."""
        return with_segments(self.changed(after))

    def changed(self, after: int) -> list[dict]:
        """`messages`, still without the segments that take time to make."""
        return [self._show(m) for m in self._entries if m.seq > after and not m.blank()]

    def _show(self, m: _Message) -> dict:
        if m.shown is None:
            text = m.text if m.text is not None else m.joined()
            if m.parts_cut if m.text is None else m.text_cut:
                text = CUT_NOTE + text
            when = datetime.fromtimestamp(m.at + m.offset, timezone.utc)
            m.shown = {
                "seq": m.seq, "id": m.id, "who": m.who, "markdown": text,
                # Only Claude's words are read aloud, and only once all are there.
                "segments": None if m.final and m.who == CLAUDE else [],
                "final": m.final, "at": when.isoformat(),
            }
        return m.shown

    # -- what the hooks report -------------------------------------------------

    def event(self, body: dict, foreground: int | None) -> None:
        """One hook's report. `foreground` is the terminal's foreground group."""
        name, session = body.get("hook_event_name"), body.get("session_id")
        if not (isinstance(name, str) and isinstance(session, str) and session):
            raise ValidationError("not a hook event")
        turn = body.get("prompt_id")
        turn = turn if isinstance(turn, str) else None
        if len(session) > MAX_ID_CHARS or len(turn or "") > MAX_ID_CHARS:
            raise ValidationError("not a hook event")
        at = event_time(body.get("at"), self._clock())
        # Claude Code before 2.1.214 does not say. Then it can fill the chat,
        # but it does not prove that the Claude in front has the hooks.
        pid = event_pid(body.get("pid"))
        act = self._read(name, body, at, turn)
        starts = name == "SessionStart"
        if not self._is_ours(session, name, at, pid, foreground):
            return
        if starts:
            self._start(body.get("source"), at)
        if name == "SessionEnd":
            self._ended_at = max(self._ended_at, at)
        elif pid is not None:
            self._pid, self._named_at = pid, max(self._named_at, at)
        act()
        self._settle()

    def _read(self, name: str, body: dict, at: float, turn: str | None):
        """What to do for the event; ValidationError if it is malformed."""
        if name == "UserPromptSubmit":
            text = _str(body, "prompt")
            if _FROM_A_PROGRAM.match(_PASTE_MARK.sub("", text)):
                return lambda: self._ask(at, turn)
            return lambda: self.add_owner(_PASTE_MARK.sub("", text), at, turn)
        if name == "MessageDisplay":
            key, index, delta = _str(body, "message_id"), body.get("index"), _str(body, "delta")
            if type(index) is not int or index < 0 or len(key) > MAX_ID_CHARS:
                raise ValidationError("not a hook event")
            return lambda: self.add_delta(key, index, delta, body.get("final") is True, at, turn)
        if name in ("Stop", "StopFailure"):
            text = body.get("last_assistant_message")
            return lambda: self.finish(text if isinstance(text, str) else "", at, turn)
        return lambda: None

    def _is_ours(self, session: str, name: str, at: float, pid: int | None,
                 foreground: int | None) -> bool:
        """Whether the event is of the conversation shown here, which another
        one replaces when it starts."""
        if session == self._claude:
            return not self._resumed or at >= self._began - JITTER
        if at < self._began or name == "SessionEnd":
            return False  # late, and from before this one, or the end of another
        another = pid != self._pid and in_group(pid, foreground)
        if session in self._others and name != "SessionStart" and not another:
            return False  # late too, unless `fg` has brought that Claude back
        if self._pid is not None and pid != self._pid and alive(self._pid) and not another:
            # Beside the one we know and not in front: a `claude -p` that
            # Claude itself runs has this terminal's variables as well.
            self._put_aside(session)
            return False
        if self._claude is not None:
            self._put_aside(self._claude)
        self._others.pop(session, None)
        self._claude = session
        self._reset()
        return True

    def _put_aside(self, session: str) -> None:
        self._others[session] = None
        if len(self._others) > 50:
            del self._others[next(iter(self._others))]

    def _start(self, source: object, at: float) -> None:
        if source == "compact":
            return  # the same conversation goes on
        self._began = at
        self._from_start = source in ("startup", "clear")
        self._resumed = not self._from_start
        if self._from_start:
            return  # its id is new, so there is nothing older under it
        at -= JITTER
        self._ended_at = max(self._ended_at, at)
        later = [m for m in self._entries if m.at >= at]
        if len(later) < len(self._entries):  # the same one, taken up again
            self.id = secrets.token_hex(4)
            self._entries = later
            self._by_key = {m.key: m for m in later if m.key is not None}
            self._dropped = False

    def _ask(self, at: float, turn: str | None) -> None:
        self._asked = max(self._asked, (at, turn), key=lambda one: one[0])

    def add_owner(self, text: str, at: float | None = None, turn: str | None = None) -> None:
        at = self._clock() if at is None else at
        self._ask(at, turn)
        if text.strip():
            m = _Message(OWNER, at, turn)
            m.set_text(text, at)
            self._add(m)
        self._settle()

    def add_delta(self, message_id: str, index: int, delta: str, final: bool,
                  at: float | None = None, turn: str | None = None) -> None:
        """One part of what Claude is saying."""
        at = self._clock() if at is None else at
        self._spoke_at = max(self._spoke_at, at)
        m = self._by_key.get(message_id)
        if m is None:
            m = _Message(CLAUDE, at, turn, key=message_id)
            self._add(m)
            self._by_key[message_id] = m
        elif m.closed or index in m.parts:
            return
        new = m.blank()
        m.add_part(index, delta, final, at)
        if new and not m.blank():
            m = self._join_text(m)
        elif m.text is not None and not m.fits(_squash(m.text), m.text_cut):
            self._give_back_text(m)
        m.close_if_whole()
        self._touch(m)
        self._settle()

    def finish(self, text: str, at: float | None = None, turn: str | None = None) -> None:
        """The end of a turn, with the text of its last message."""
        at = self._clock() if at is None else at
        self._stopped = max(self._stopped, (at, turn), key=lambda one: one[0])
        if text.strip():
            said = _Message(CLAUDE, at, turn)
            said.set_text(text, at)
            self._place(said)
        self._settle()

    # -- putting it together ---------------------------------------------------

    def _place(self, said: _Message) -> None:
        """Stop's text, in the message it is of, or as one of its own."""
        want = _squash(said.text)
        m = next((m for m in reversed(self._entries) if self._same_turn(m, said)
                  and not m.blank() and m.fits(want, said.text_cut)), None)
        if m is None:
            self._add(said)
        elif m.text is None:
            m.text, m.text_at, m.text_cut = said.text, said.text_at, said.text_cut
            m.at = min(m.text_at, m.parts_at)
            self._touch(m)

    def _join_text(self, m: _Message) -> _Message:
        """A message whose first words have just come, or the one that Stop has
        already given the text of, if this is it."""
        said = next((s for s in self._entries if s.key is None and self._same_turn(s, m)
                     and m.fits(_squash(s.text), s.text_cut)), None)
        if said is None:
            return m
        # The phone may know that one, so it stays and this one goes.
        self._entries.remove(m)
        self._by_key[m.key] = said
        said.key, said.parts, said.last = m.key, m.parts, m.last
        said.parts_at, said.parts_bytes, said.parts_cut = m.parts_at, m.parts_bytes, m.parts_cut
        said.at = min(said.text_at, said.parts_at)
        return said

    def _give_back_text(self, m: _Message) -> None:
        """The parts began like Stop's text and go on differently, so they are
        an earlier message of that turn, and the text is another's."""
        said = _Message(CLAUDE, m.text_at, m.turn, text=m.text, text_at=m.text_at,
                        text_cut=m.text_cut)
        m.text, m.text_at, m.text_cut, m.final = None, math.inf, False, False
        m.at = m.parts_at
        self._place(said)

    def _same_turn(self, a: _Message, b: _Message) -> bool:
        if a.who != CLAUDE or b.who != CLAUDE:
            return False
        if a.turn is not None and b.turn is not None:
            return a.turn == b.turn
        # Claude Code before it gave ids to prompts.
        low, high = sorted((a.at, b.at))
        return not any(m.who == OWNER and low < m.at < high for m in self._entries)

    def _add(self, m: _Message) -> None:
        m.offset = time.time() - self._clock()
        self._entries.append(m)
        self._touch(m)

    def _touch(self, m: _Message) -> None:
        self._seq += 1
        m.seq, m.shown = self._seq, None

    def _settle(self) -> None:
        """Order, what is final and the limits, after any change."""
        self._entries.sort(key=lambda m: m.at)
        asked = None
        for m in self._entries:
            if m.who == OWNER:
                asked = m
            elif (asked is not None and None not in (asked.turn, m.turn) and asked.turn != m.turn
                    and m.at < asked.at + JITTER):
                # The end of the turn before, stamped after this next prompt.
                m.at = asked.at - 0.001
                self._touch(m)
        self._entries.sort(key=lambda m: m.at)
        over_at = max(self._stopped[0], self._ended_at)
        said_more = False
        for m in reversed(self._entries):
            # Over once Claude says something else or its turn ends, even if
            # its last part never comes: an Esc cuts a message off.
            over = m.who == OWNER or m.text is not None or said_more or m.at <= over_at
            if over and not m.final:
                m.final = True
                self._touch(m)
            said_more = said_more or m.who == CLAUDE
        size = sum(m.size for m in self._entries)
        while len(self._entries) > MAX_MESSAGES or size > MAX_CHAT_BYTES:
            oldest = self._entries.pop(0)
            size -= oldest.size
            if oldest.key is not None:
                del self._by_key[oldest.key]
            self._dropped = True


def with_segments(messages: list[dict]) -> list[dict]:
    """Fills in the segments that `changed` left out. For a long text that can
    take seconds, so the server does it beside its event loop."""
    for message in messages:
        if message["segments"] is None:
            message["segments"] = replies.segments(message["markdown"])
    return messages


def event_time(at: object, now: float) -> float:
    """When a hook says that its event happened, or now if that cannot be."""
    if type(at) not in (int, float) or not 0 <= at < 1e12:
        return now
    return min(float(at), now)


def event_pid(pid: object) -> int | None:
    """The Claude an event is of, if its hook says so."""
    return pid if type(pid) is int and 0 < pid < 2**31 else None


def _str(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise ValidationError("not a hook event")
    return value


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def in_group(pid: int | None, group: int | None) -> bool:
    try:
        return pid is not None and group is not None and os.getpgid(pid) == group
    except OSError:
        return False
