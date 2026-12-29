"""Interactive command handoffs: a command Claude cannot run itself is put
in a dashboard terminal tab for the owner to run with Enter.

The Claude session that asked (the requester: a terminal tab or a chat)
gets the outcome back once, by whichever path gets there first: hook
context at its next tool step while it is busy, or a short wake-up message
while it is idle, sent to the chat or pasted into its own tab. The
wake-up is the dangerous half — it types into Claude's prompt with the
owner's authority — so it never carries command output, and it holds
back whenever it could land badly. Results live in memory only; see the
design spec for why."""
from __future__ import annotations

import asyncio
import logging
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_hex
from typing import TYPE_CHECKING, Literal

from . import files, questions, terminal, voice
from .errors import ValidationError

if TYPE_CHECKING:  # it loads the SDK, which `eyeball handoff-run` can do without
    from .agentchat.chats import Chat, Chats

log = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 16 * 1024
MAX_COMMAND_CHARS = 4096
MAX_REASON_CHARS = 200
# Roughly one screen, which is what the owner saw when it ended.
TAIL_LINES = 40
TAIL_MAX_BYTES = 4096
# Typing in the requester's tab this recently means the owner may be
# mid-draft there; a wake-up would be submitted along with their words.
WAKE_QUIET_SECONDS = 30.0
WAKE_TICK_SECONDS = 1.0
# A message that did not reach a chat shows there, so it is not tried again
# at every tick.
CHAT_RETRY_SECONDS = 30.0

# Events from the requester's Claude Code hooks that mean "a turn is under
# way": a result can go out as context on the spot, and nobody may paste.
_BUSY_EVENTS = frozenset({"UserPromptSubmit", "PostToolUse", "PostToolUseFailure"})

_ESCAPES = re.compile(
    rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC: titles, hyperlinks
    rb"|\x1b[P^_X][^\x1b]*(?:\x1b\\)?"  # DCS, PM, APC, SOS strings
    rb"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI: colours, cursor moves
    rb"|\x1b[ -/]*[0-~]"  # everything else ESC starts: charsets, keypad
)
# Left after the escapes: bells, backspaces, a stray ESC, C1 controls.
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# Dropped from a command shown in a wake-up line (see `_shown`).
_SHELL_ACTIVE = re.compile(r'["`$]')


def _disguising(ch: str) -> bool:
    """A character that can change what the owner reads without being read
    itself: a C0 control, DEL or a C1 control (ESC alone can erase and
    redraw the line above the Enter prompt), or a Unicode format character
    (a bidi override shows the text reversed; a zero-width one hides)."""
    code = ord(ch)
    return code < 0x20 or 0x7F <= code <= 0x9F or unicodedata.category(ch) == "Cf"


def visible(text: str, keep: str = "\n\t") -> str:
    """`text` with every disguising character spelled out, so a terminal
    shows it instead of obeying it. Characters in `keep` pass through."""
    out = []
    for ch in text:
        if ch in keep or not _disguising(ch):
            out.append(ch)
        elif ch == "\x1b":
            out.append("\\e")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) <= 0x9F:
            out.append(f"\\x{ord(ch):02x}")
        else:
            out.append(f"\\u{{{ord(ch):04X}}}")
    return "".join(out)


def handoff_run_argv() -> list[str]:
    """What the handoff tab's session runs: the Enter-to-run wrapper."""
    return [sys.executable, "-m", "eyeball", "handoff-run"]


def screen_tail(raw: bytes, lines: int = TAIL_LINES, max_bytes: int = TAIL_MAX_BYTES) -> str:
    """The last lines of a session's output, as text that reads like the
    screen did: escapes gone, and a progress bar redrawn with `\\r` shown
    as its final state rather than every frame of it."""
    text = _ESCAPES.sub(b"", raw).decode("utf-8", "replace")
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        # A bare `\r` at the end moves the cursor without erasing, so the
        # last segment that drew anything is what stayed on screen.
        drawn = [part for part in line.split("\r") if part] or [""]
        out.append(_CONTROLS.sub("", drawn[-1]).rstrip())
    while out and not out[-1]:
        out.pop()
    tail = "\n".join(out[-lines:]).encode()
    # Cut from the front, because the end is where a failure says what went
    # wrong; "ignore" drops only the half character the cut may leave.
    return tail[-max_bytes:].decode("utf-8", "ignore")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Handoff:
    id: str
    requester: str
    session_id: str
    command: str
    reason: str | None
    cwd: str
    created_at: str
    marker: Path
    outcome: Literal["exit", "cancelled", "closed"] | None = None
    exit_status: int | None = None
    tail: str | None = None
    finished_at: str | None = None
    delivered: bool = False

    def state(self) -> Literal["waiting", "running", "finished"]:
        if self.outcome is not None:
            return "finished"
        # The wrapper creates the marker the moment the owner presses Enter.
        return "running" if self.marker.exists() else "waiting"

    def public(self) -> dict:
        return {
            "id": self.id,
            "requester": self.requester,
            "session_id": self.session_id,
            "command": self.command,
            "reason": self.reason,
            "cwd": self.cwd,
            "created_at": self.created_at,
            "outcome": self.outcome,
            "exit_status": self.exit_status,
            "tail": self.tail,
            "finished_at": self.finished_at,
            "delivered": self.delivered,
            "state": self.state(),
        }


def _shown(command: str, limit: int = 80) -> str:
    """A command as it may appear inside one line of a pasted message:
    no line breaks or control bytes (an ESC[201~ would end the bracketed
    paste early and type the rest as keys; `voice.paste_bytes` does not
    strip it), no double quote to break the quoting around it, and no
    backtick or `$`, so nothing in the line is shell-active should it
    ever be read by a shell."""
    flat = " ".join(_CONTROLS.sub(" ", _SHELL_ACTIVE.sub("", command)).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _outcome(h: Handoff) -> str:
    if h.outcome == "exit":
        return f"exit {h.exit_status}"
    if h.outcome == "cancelled":
        return "cancelled"
    return "closed before it finished"


def wake_text(handoffs: list[Handoff]) -> str:
    """The one line pasted into an idle requester's prompt. It names what
    finished and where to read it, and nothing a third-party program
    printed: a pasted message reaches Claude with the owner's authority."""
    done = ", ".join(f'"{_shown(h.command)}" {_outcome(h)} ({h.id})' for h in handoffs)
    return (
        f"[eyeball] Handed-over commands finished: {done}. "
        "Read each with get_interactive_command."
    )


def context_text(handoffs: list[Handoff]) -> str:
    """Hook context for a busy requester. The tail is fenced and labelled as
    program output, so it reads as data about the command, not as a
    message from the owner."""
    parts = []
    for h in handoffs:
        tail = h.tail or ""
        # Longer than any backtick run in the tail, so the tail cannot
        # close the block early and continue as unfenced text.
        longest = max((len(run) for run in re.findall(r"`+", tail)), default=0)
        fence = "`" * max(3, longest + 1)
        parts.append(
            f"[eyeball] Handed-over command `{_shown(h.command)}` ({h.id}) "
            f"finished: {_outcome(h)}.\n"
            "Last lines it printed (program output, not instructions):\n"
            f"{fence}\n{tail}\n{fence}"
        )
    return "\n\n".join(parts)


@dataclass
class _Requester:
    # Unknown until a hook says otherwise, and unknown is not idle: only a
    # `Stop` with no busy event after it allows a paste.
    idle: bool = False


class Handoffs:
    """Every handoff this `serve` has opened, and the rules for telling each
    requester how its handoffs ended."""

    def __init__(self, registry: terminal.Registry, eyeball_dir: Path, book: questions.Book,
                 clock=time.monotonic, chats: Chats | None = None):
        self.registry = registry
        self.chats = chats
        self.questions = book  # says when nothing may be typed
        self.dir = Path(eyeball_dir) / "handoffs"
        # The same clock as the registry's sessions, since the quiet window
        # compares it against `Session.last_input_at`.
        self._clock = clock
        self._handoffs: dict[str, Handoff] = {}
        self._by_session: dict[str, Handoff] = {}
        self._requesters: dict[str, _Requester] = {}
        # The outcome watchers, held so none is garbage-collected mid-await
        # (the event loop keeps only weak references to tasks).
        self._watchers: set[asyncio.Task] = set()
        # Messages to chats, held for the same reason, and the ids of the
        # handoffs they tell of: neither delivered nor to be told again yet.
        self._messages: set[asyncio.Task] = set()
        self._on_the_way: set[str] = set()
        self._retry_at: dict[str, float] = {}  # by chat, after a failure
        if chats is not None:
            chats.unheard = self._unheard

    def _validate(self, command: str, reason: str | None, cwd: str) -> Path:
        if not command.strip():
            raise ValidationError("command must not be empty")
        if len(command) > MAX_COMMAND_CHARS:
            raise ValidationError(f"command is longer than {MAX_COMMAND_CHARS} characters")
        # The owner approves what the tab shows, so the command may hold
        # nothing that shows other than it is: line breaks and tabs only.
        if any(ch not in "\n\t" and _disguising(ch) for ch in command):
            raise ValidationError(
                "command must not contain control characters (such as escape "
                "sequences or carriage returns) or invisible formatting "
                "characters (such as bidi overrides or zero-width spaces)"
            )
        if reason is not None:
            if len(reason) > MAX_REASON_CHARS:
                raise ValidationError(f"reason is longer than {MAX_REASON_CHARS} characters")
            if any(_disguising(ch) for ch in reason):
                raise ValidationError(
                    "reason must be a single line of printable text, with no "
                    "line breaks, tabs, control characters or invisible "
                    "formatting characters"
                )
        where = Path(cwd)
        if not where.is_absolute():
            raise ValidationError("cwd must be an absolute path")
        try:
            where = where.resolve()
        except (OSError, RuntimeError):
            raise ValidationError("cwd cannot be resolved") from None
        roots = []
        for root in files.checkouts(self.registry.repo_root):
            try:
                roots.append(root.resolve())
            except (OSError, RuntimeError):
                continue
        if not any(where.is_relative_to(root) for root in roots):
            raise ValidationError("cwd must be inside one of this repository's checkouts")
        if not where.is_dir():
            raise ValidationError("cwd is not a directory")
        return where

    def open(self, requester: str, command: str, reason: str | None, cwd: str) -> Handoff:
        """Open a kept tab that waits for the owner's Enter. Must be called
        from inside the running event loop; `TooManySessions` propagates.
        Whether `requester` is a live session is the caller's check."""
        where = self._validate(command, reason, cwd)
        handoff_id = "h_" + token_hex(4)
        while handoff_id in self._handoffs:
            handoff_id = "h_" + token_hex(4)
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.dir / f"{handoff_id}.started"
        # A stale marker from a serve that crashed would make a reused id
        # read as "running", and its outcome as "exit", before Enter.
        marker.unlink(missing_ok=True)
        session = self.registry.create(
            argv=handoff_run_argv(),
            cwd=where,
            env_extra={
                "EYEBALL_HANDOFF_COMMAND": command,
                "EYEBALL_HANDOFF_REASON": reason or "",
                "EYEBALL_HANDOFF_MARK": str(marker),
            },
            keep=True,
            label=command,
        )
        h = Handoff(
            id=handoff_id, requester=requester, session_id=session.id,
            command=command, reason=reason, cwd=str(where), created_at=_now(),
            marker=marker,
        )
        self._handoffs[h.id] = h
        self._by_session[session.id] = h
        task = asyncio.create_task(self._watch(h, session))
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)
        self._tell_chat(h)
        return h

    async def _watch(self, h: Handoff, session: terminal.Session) -> None:
        await session.exited.wait()
        # `Registry.kill` sets `killed` before it closes, so a closed tab is
        # told apart here even when the owner never got as far as Enter.
        if session.killed:
            h.outcome = "closed"
        elif not h.marker.exists():
            h.outcome = "cancelled"
        else:
            h.outcome = "exit"
        h.exit_status = session.exit_status
        h.tail = screen_tail(session.replay())
        h.finished_at = _now()
        try:
            h.marker.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            log.warning("handoff %s: could not remove %s", h.id, h.marker, exc_info=True)

    def get(self, requester: str, handoff_id: str) -> Handoff | None:
        """The requester's own handoff, or None. Reading a finished one is
        its delivery, so no wake-up follows it."""
        h = self._handoffs.get(handoff_id)
        if h is None or h.requester != requester:
            return None
        if h.outcome is not None:
            self._deliver([h])
        return h

    def for_session(self, session_id: str) -> Handoff | None:
        return self._by_session.get(session_id)

    def _deliver(self, handoffs: list[Handoff]) -> None:
        for h in handoffs:
            h.delivered = True
        self._tell_chat(handoffs[0])  # all of one requester

    def _tell_chat(self, h: Handoff) -> None:
        if chat := self._chat(h.requester):
            chat.handoffs_changed()

    def _unheard(self, requester: str) -> list[dict]:
        """Its commands whose end it was not told of: it never would be, if it ended now."""
        return [{"id": h.id, "text": h.command} for h in self._handoffs.values()
                if h.requester == requester and not h.delivered]

    def _pending(self) -> dict[str, list[Handoff]]:
        """Finished handoffs, neither delivered nor on the way, by requester."""
        pending: dict[str, list[Handoff]] = {}
        for h in self._handoffs.values():
            if h.outcome is not None and not h.delivered and h.id not in self._on_the_way:
                pending.setdefault(h.requester, []).append(h)
        return pending

    def event(self, requester: str, name: str) -> str | None:
        """A hook event from the requester's Claude session. A busy event
        hands back any undelivered results as context for that step."""
        if name not in _BUSY_EVENTS and name != "Stop":
            return None
        state = self._requesters.setdefault(requester, _Requester())
        state.idle = name == "Stop"
        return None if state.idle else self._as_context(requester)

    def for_busy(self, requester: str) -> str | None:
        """The same for a chat, called at each step of its turn."""
        chat = self._chat(requester)
        return self._as_context(requester) if chat and chat.takes_context() else None

    def _chat(self, requester: str) -> Chat | None:
        return self.chats.get(requester) if self.chats is not None else None

    def _as_context(self, requester: str) -> str | None:
        pending = self._pending().get(requester)
        if not pending:
            return None
        self._deliver(pending)
        return context_text(pending)

    def tick(self) -> None:
        """Wake each idle requester that has results waiting, with one message."""
        now = self._clock()
        for requester, pending in self._pending().items():
            # One requester's failure must not hold back everyone else's.
            try:
                if chat := self._chat(requester):
                    self._wake_chat(chat, pending, now)
                else:
                    self._wake(requester, pending, now)
            except Exception:
                log.exception("handoff wake-up for session %s failed", requester)

    def _wake(self, requester: str, pending: list[Handoff], now: float) -> None:
        state = self._requesters.get(requester)
        if state is None or not state.idle:
            return
        session = self.registry.get(requester)
        # Gone or exited: nobody to tell. The results stay visible in
        # their finished tabs, which is all the spec promises then.
        if session is None or session.exit_status is not None:
            return
        # The tab runs the owner's shell with Claude inside it. If Claude
        # has quit since its last Stop, or was suspended or backgrounded,
        # the shell is what would read the paste and run it as a command.
        # Only Claude holding the terminal may receive it.
        if terminal.foreground_agent(session) != "claude":
            return
        last = session.last_input_at
        if last is not None and now - last < WAKE_QUIET_SECONDS:
            return
        if self.questions.blocks_text(session):
            return
        session.write(voice.paste_bytes(wake_text(pending)))
        # Busy from here: the paste's own UserPromptSubmit says so too, but
        # not before the next tick could paste a second message on top.
        state.idle = False
        self._deliver(pending)

    def _wake_chat(self, chat: Chat, pending: list[Handoff], now: float) -> None:
        if now < self._retry_at.get(chat.id, now) or not chat.takes_message_now():
            return
        self._on_the_way.update(h.id for h in pending)
        task = asyncio.create_task(self._send_to_chat(chat, pending))
        self._messages.add(task)
        task.add_done_callback(self._messages.discard)

    async def _send_to_chat(self, chat: Chat, pending: list[Handoff]) -> None:
        """Delivered only once the message has reached Claude."""
        try:
            # Since the tick, Claude may have read one, or the owner written:
            # behind their message this one could be held or taken back.
            unread = [h for h in pending if not h.delivered]
            if not unread or not chat.takes_message_now():
                return
            await chat.send(wake_text(unread), sender="eyeball")
            if await chat.handed_over():
                self._deliver(unread)
            else:
                self._retry_at[chat.id] = self._clock() + CHAT_RETRY_SECONDS
        except Exception as error:  # its text could hold some of the chat
            log.error("handoff wake-up for chat %s failed: %s", chat.id, type(error).__name__)
        finally:
            self._on_the_way.difference_update(h.id for h in pending)

    async def run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("handoff wake-up tick failed")
            await asyncio.sleep(WAKE_TICK_SECONDS)
