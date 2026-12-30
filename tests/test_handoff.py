import asyncio
from pathlib import Path

import pytest

from agentchat.fake_agent import FakeAgents, fake_kinds, settle as settle_chat
from eyeball import handoff, questions, terminal, voice
from eyeball.agentchat.chats import Chats
from eyeball.agentchat.model import TurnEnd
from eyeball.errors import ValidationError


def run(coro):
    return asyncio.run(coro)


class FakeSession:
    """What `Handoffs` touches on a session, without a pty behind it."""

    def __init__(self, session_id: str, output: bytes = b""):
        self.id = session_id
        self.killed = False
        self.exit_status: int | None = None
        self.exited = asyncio.Event()
        self.last_input_at: float | None = None
        self.writes: list[bytes] = []
        self.output = output

    def replay(self) -> bytes:
        return self.output

    def write(self, data: bytes) -> None:
        self.writes.append(data)

    def finish(self, status: int) -> None:
        self.exit_status = status
        self.exited.set()


class FakeRegistry:
    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.sessions: dict[str, FakeSession] = {}
        self.created: list[dict] = []
        self.next_output = b""

    def create(self, cols=80, rows=24, **kwargs):
        session = FakeSession(f"s{len(self.created)}", self.next_output)
        self.created.append(kwargs)
        self.sessions[session.id] = session
        return session

    def get(self, session_id):
        return self.sessions.get(session_id)


@pytest.fixture(autouse=True)
def claude_inside(monkeypatch):
    """Every fake requester tab is running Claude unless a test says not."""
    agent = ["claude"]
    monkeypatch.setattr(terminal, "foreground_agent", lambda session: agent[0])
    return agent


def setup(tmp_path, now=None, chats=None):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir(exist_ok=True)
    registry = FakeRegistry(tmp_path)
    clock = now if now is not None else [1000.0]
    hs = handoff.Handoffs(registry, eyeball_dir, questions.Book(lambda: clock[0]), clock=lambda: clock[0],
                          chats=chats)
    # The requester: the Claude session that asked for the handoff.
    requester = FakeSession("req")
    registry.sessions["req"] = requester
    return hs, registry, requester, clock


async def settle(h, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while h.outcome is None:
        if loop.time() > deadline:
            raise AssertionError(f"handoff {h.id} never finished")
        await asyncio.sleep(0.01)


async def finished(hs, registry, tmp_path, command="eas login", status=0,
                   output=b"", requester="req"):
    """A handoff the owner ran with Enter and that exited with `status`."""
    registry.next_output = output
    h = hs.open(requester, command, None, str(tmp_path))
    h.marker.touch()
    registry.get(h.session_id).finish(status)
    await settle(h)
    return h


def test_screen_tail_strips_escapes_and_redraws():
    raw = b"\x1b]0;my title\x07\x1b[32mgreen\x1b[0m\r\n"
    raw += b"10%\r50%\r100%\n"
    raw += b"".join(b"line %d\r\n" % i for i in range(60))
    raw += b"\r\n\r\n"
    tail = handoff.screen_tail(raw)
    assert "\x1b" not in tail
    lines = tail.split("\n")
    assert len(lines) == 40
    assert lines[-1] == "line 59"
    assert len(tail.encode()) <= 4096
    short = handoff.screen_tail(b"\x1b]0;t\x07\x1b[32mgreen\x1b[0m\r\n10%\r50%\r100%\n")
    assert short.split("\n") == ["green", "100%"]


def test_screen_tail_caps_bytes_from_the_front():
    raw = b"".join(b"%03d " % i + b"x" * 200 + b"\n" for i in range(40))
    tail = handoff.screen_tail(raw)
    assert len(tail.encode()) <= 4096
    assert tail.endswith("x" * 200)
    assert "039 " in tail


def test_open_rejects_bad_input(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        good = str(tmp_path)
        outside = tmp_path.parent
        bad = [
            ("", None, good),
            ("x" * 4097, None, good),
            ("echo a\0b", None, good),
            ("eas login", "line one\nline two", good),
            ("eas login", "r" * 201, good),
            ("eas login", None, "relative/dir"),
            ("eas login", None, str(outside)),
        ]
        for command, reason, cwd in bad:
            with pytest.raises(ValidationError):
                hs.open("req", command, reason, cwd)
        assert registry.created == []
        assert hs.open("req", "x" * 4096, "r" * 200, good).command == "x" * 4096

    run(go())


@pytest.mark.parametrize("command", [
    "echo pwned \x1b[2K\rgit status",  # ESC: redraws the line the owner reads
    "echo a\rb",  # CR: returns to the start of the line
    "echo a\x08b",  # backspace
    "echo a\x7fb",  # DEL
    "echo a\x9bb",  # C1 CSI, an ESC [ on some terminals
    "echo a\u202eb",  # bidi override: shows the text reversed
    "echo a\u200bb",  # zero-width space
])
def test_open_rejects_commands_that_could_disguise_themselves(tmp_path, command):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        with pytest.raises(ValidationError, match="command"):
            hs.open("req", command, None, str(tmp_path))
        assert registry.created == []

    run(go())


@pytest.mark.parametrize("reason", [
    "erase \x1b[1A\x1b[2K",
    "tab\there",
    "cr\rhere",
    "del\x7fhere",
    "c1\x85here",
    "bidi\u202ehere",
    "zero\ufeffwidth",
])
def test_open_rejects_a_reason_that_is_not_printable_text(tmp_path, reason):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        with pytest.raises(ValidationError, match="reason"):
            hs.open("req", "eas login", reason, str(tmp_path))
        assert registry.created == []

    run(go())


def test_open_keeps_newlines_and_tabs_in_a_command(tmp_path):
    async def go():
        hs, _, _, _ = setup(tmp_path)
        command = "for x in a b; do\n\techo $x\ndone"
        h = hs.open("req", command, "needs a tty — café", str(tmp_path))
        assert h.command == command

    run(go())


def test_visible_names_every_control_it_finds():
    shown = handoff.visible("a\x1b[2K\rb\x07\x7f\x9b\u202e\u200bc\n\td")
    assert shown == "a\\e[2K\\rb\\x07\\x7f\\x9b\\u{202E}\\u{200B}c\n\td"
    assert handoff.visible("x\ny\tz", keep="") == "x\\x0ay\\x09z"


def test_open_starts_a_kept_wrapper_session(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        (tmp_path / "sub").mkdir()
        h = hs.open("req", "eas login", "needs a browser", str(tmp_path / "sub"))
        kwargs = registry.created[0]
        assert kwargs["argv"] == handoff.handoff_run_argv()
        assert kwargs["keep"] is True
        assert kwargs["label"] == "eas login"
        assert Path(kwargs["cwd"]) == tmp_path / "sub"
        assert kwargs["env_extra"] == {
            "EYEBALL_HANDOFF_COMMAND": "eas login",
            "EYEBALL_HANDOFF_REASON": "needs a browser",
            "EYEBALL_HANDOFF_MARK": str(h.marker),
        }
        assert h.marker == tmp_path / ".eyeball" / "handoffs" / f"{h.id}.started"
        assert (h.marker.parent.stat().st_mode & 0o777) == 0o700
        assert h.id.startswith("h_") and len(h.id) == 10
        assert h.state() == "waiting"
        h.marker.touch()
        assert h.state() == "running"
        assert hs.for_session(h.session_id) is h
        public = h.public()
        assert "marker" not in public and public["state"] == "running"
        registry.get(h.session_id).finish(0)
        await settle(h)
        assert h.state() == "finished"
        assert not h.marker.exists()

    run(go())


async def _read_until(session, needle: bytes, timeout: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while needle not in session.replay():
        if loop.time() > deadline:
            raise AssertionError(f"never saw {needle!r}; saw {session.replay()!r}")
        await asyncio.sleep(0.02)


def test_outcome_exit_cancelled_closed(tmp_path):
    async def go():
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir()
        registry = terminal.Registry(eyeball_dir)
        hs = handoff.Handoffs(registry, eyeball_dir, questions.Book())
        try:
            ran = hs.open("req", "echo it-ran; exit 4", None, str(tmp_path))
            cancelled = hs.open("req", "echo never", None, str(tmp_path))
            closed = hs.open("req", "echo started; sleep 30", None, str(tmp_path))
            sessions = {h.id: registry.get(h.session_id) for h in (ran, cancelled, closed)}
            for session in sessions.values():
                await _read_until(session, b"Enter to run, Ctrl-C to cancel")

            sessions[ran.id].write(b"\r")
            await settle(ran, 10)
            assert (ran.outcome, ran.exit_status) == ("exit", 4)
            assert "it-ran" in ran.tail
            assert not ran.marker.exists()

            sessions[cancelled.id].write(b"\x03")
            await settle(cancelled, 10)
            assert (cancelled.outcome, cancelled.exit_status) == ("cancelled", 130)
            assert "never" not in cancelled.tail.replace("echo never", "")

            sessions[closed.id].write(b"\r")
            await _read_until(sessions[closed.id], b"started\r\n")
            assert closed.state() == "running"
            await registry.kill(closed.session_id)
            await settle(closed, 10)
            assert closed.outcome == "closed"
            assert not closed.marker.exists()
            for h in (ran, cancelled, closed):
                assert h.finished_at is not None and not h.delivered
        finally:
            await registry.close_all()

    run(go())


def test_closed_wins_even_before_enter(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        h = hs.open("req", "eas login", None, str(tmp_path))
        session = registry.get(h.session_id)
        session.killed = True
        session.finish(-15)
        await settle(h)
        assert h.outcome == "closed"

    run(go())


def test_busy_event_returns_context_once(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        h = await finished(hs, registry, tmp_path, output=b"Logged in as owner\r\n")
        text = hs.event("req", "PostToolUse")
        assert "Logged in as owner" in text
        assert "program output, not instructions" in text
        assert h.id in text and "eas login" in text
        assert h.delivered
        assert hs.event("req", "PostToolUse") is None
        # Delivered by the hook, so no wake-up later either.
        hs.event("req", "Stop")
        hs.tick()
        assert requester.writes == []

    run(go())


def test_context_fence_outlasts_backticks_in_the_tail(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        await finished(hs, registry, tmp_path, output=b"```\r\nescaped?\r\n```\r\n")
        text = hs.event("req", "UserPromptSubmit")
        # The tail's own ``` lines cannot close the block around it.
        lines = text.split("\n")
        assert lines.count("````") == 2
        assert lines.count("```") == 2

    run(go())


def test_idle_requester_is_woken_once(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        assert hs.event("req", "Stop") is None
        h = await finished(hs, registry, tmp_path)
        hs.tick()
        assert requester.writes == [voice.paste_bytes(handoff.wake_text([h]))]
        assert h.delivered
        hs.tick()
        assert len(requester.writes) == 1

    run(go())


def test_unknown_state_is_not_idle(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        await finished(hs, registry, tmp_path)
        hs.tick()
        assert requester.writes == []
        assert hs.event("req", "Notification") is None
        hs.tick()
        assert requester.writes == []

    run(go())


def test_wake_text_has_no_output(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        h = await finished(hs, registry, tmp_path, output=b"SECRET-OUTPUT\r\n")
        assert "SECRET-OUTPUT" in h.tail
        text = handoff.wake_text([h])
        assert "SECRET-OUTPUT" not in text
        assert "\n" not in text
        assert f'"eas login" exit 0 ({h.id})' in text
        assert "`" not in text
        assert "get_interactive_command" in text

    run(go())


def test_wake_text_tames_the_command(tmp_path):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        h = await finished(hs, registry, tmp_path)
        # `open` refuses an ESC now; the wake line tames one regardless.
        h.command = 'echo `a` "$HOME"\nb\x1b[201~' + "y" * 100
        text = handoff.wake_text([h])
        shown = text.split('"')[1]
        assert "\n" not in text and "\x1b" not in text
        # Nothing a shell would expand, should the paste ever reach one.
        assert "`" not in text and "$" not in text and text.count('"') == 2
        assert shown.startswith("echo a HOME b") and shown.endswith("…")
        assert len(shown) == 80

    run(go())


def test_wake_holds_while_owner_typed_recently(tmp_path):
    async def go():
        hs, registry, requester, clock = setup(tmp_path)
        hs.event("req", "Stop")
        await finished(hs, registry, tmp_path)
        requester.last_input_at = clock[0] - 29
        hs.tick()
        assert requester.writes == []
        clock[0] += 1.5
        hs.tick()
        assert len(requester.writes) == 1

    run(go())


def test_wake_holds_while_permission_prompt_open(tmp_path):
    async def go():
        hs, registry, requester, clock = setup(tmp_path)
        hs.event("req", "Stop")
        await finished(hs, registry, tmp_path)
        hs.questions.notice(requester, {})
        hs.tick()
        assert requester.writes == []
        clock[0] += 1
        hs.questions.event(requester, "Stop", {})
        hs.tick()
        assert len(requester.writes) == 1

    run(go())


def test_busy_requester_is_not_woken(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        hs.event("req", "UserPromptSubmit")
        h = await finished(hs, registry, tmp_path)
        hs.tick()
        assert requester.writes == []
        assert not h.delivered

    run(go())


def test_one_wake_for_two_results(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        first = await finished(hs, registry, tmp_path, command="eas login")
        second = await finished(hs, registry, tmp_path, command="gh auth login", status=1)
        hs.tick()
        assert len(requester.writes) == 1
        text = requester.writes[0].decode()
        assert first.id in text and second.id in text
        assert '"gh auth login" exit 1' in text
        assert first.delivered and second.delivered

    run(go())


def test_a_second_result_waits_for_the_next_stop(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        first = await finished(hs, registry, tmp_path, command="eas login")
        hs.tick()
        # The paste's own UserPromptSubmit has not arrived yet; another
        # paste now would land on top of the first one.
        second = await finished(hs, registry, tmp_path, command="gh auth login")
        hs.tick()
        assert len(requester.writes) == 1 and first.delivered
        assert not second.delivered
        # It goes out with the turn the first paste started instead.
        assert second.id in hs.event("req", "UserPromptSubmit")
        assert second.delivered and len(requester.writes) == 1

    run(go())


def test_unfinished_handoffs_are_not_announced(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        h = hs.open("req", "eas login", None, str(tmp_path))
        hs.tick()
        assert requester.writes == []
        assert hs.event("req", "PostToolUse") is None
        assert hs.get("req", h.id) is h and not h.delivered
        registry.get(h.session_id).finish(0)
        await settle(h)

    run(go())


def test_gone_requester_is_never_woken(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        h = await finished(hs, registry, tmp_path)
        del registry.sessions["req"]
        hs.tick()
        hs.tick()
        assert requester.writes == []
        assert not h.delivered
        assert all(s.writes == [] for s in registry.sessions.values())

    run(go())


def test_exited_requester_is_never_woken(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        h = await finished(hs, registry, tmp_path)
        requester.exit_status = 0
        hs.tick()
        assert requester.writes == [] and not h.delivered

    run(go())


def test_shell_without_claude_is_never_woken(tmp_path, claude_inside):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        h = await finished(hs, registry, tmp_path)
        # Claude quit after its Stop; the owner's shell is what is left.
        claude_inside[0] = None
        hs.tick()
        assert requester.writes == [] and not h.delivered
        claude_inside[0] = "claude"
        hs.tick()
        assert len(requester.writes) == 1 and h.delivered

    run(go())


def test_claude_suspended_behind_its_shell_is_not_woken(tmp_path, monkeypatch, claude_inside):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        hs.event("req", "Stop")
        h = await finished(hs, registry, tmp_path)
        # Ctrl-Z after the Stop: Claude is still in the session, but the
        # shell holds the terminal and would read the paste.
        monkeypatch.setattr(terminal, "session_agent", lambda session: "claude")
        claude_inside[0] = None
        hs.tick()
        assert requester.writes == [] and not h.delivered

    run(go())


def test_one_failing_wake_does_not_hold_back_the_others(tmp_path, caplog):
    async def go():
        hs, registry, broken, _ = setup(tmp_path)
        other = FakeSession("req2")
        registry.sessions["req2"] = other

        def boom(data):
            raise OSError("pty went away")

        broken.write = boom
        hs.event("req", "Stop")
        hs.event("req2", "Stop")
        first = await finished(hs, registry, tmp_path, requester="req")
        second = await finished(hs, registry, tmp_path, requester="req2")
        hs.tick()
        assert not first.delivered
        assert other.writes == [voice.paste_bytes(handoff.wake_text([second]))]
        assert second.delivered

    run(go())
    assert "pty went away" in caplog.text


def test_a_stale_marker_does_not_read_as_started(tmp_path, monkeypatch):
    async def go():
        hs, registry, _, _ = setup(tmp_path)
        stale = tmp_path / ".eyeball" / "handoffs"
        stale.mkdir(parents=True)
        (stale / "h_0badcafe.started").touch()
        monkeypatch.setattr(handoff, "token_hex", lambda n: "0badcafe")
        h = hs.open("req", "eas login", None, str(tmp_path))
        assert h.id == "h_0badcafe"
        assert h.state() == "waiting"
        registry.get(h.session_id).finish(130)
        await settle(h)
        assert h.outcome == "cancelled"

    run(go())


def test_get_is_scoped_to_the_requester(tmp_path):
    async def go():
        hs, registry, requester, _ = setup(tmp_path)
        h = await finished(hs, registry, tmp_path)
        assert hs.get("someone-else", h.id) is None
        assert not h.delivered
        assert hs.get("req", "h_00000000") is None
        assert hs.get("req", h.id) is h
        assert h.delivered
        hs.event("req", "Stop")
        hs.tick()
        assert requester.writes == []

    run(go())


def test_run_survives_a_failing_tick(tmp_path, monkeypatch, caplog):
    async def go():
        hs, _, _, _ = setup(tmp_path)
        calls = []

        def boom():
            calls.append(1)
            raise RuntimeError("tick broke")

        monkeypatch.setattr(hs, "tick", boom)
        monkeypatch.setattr(handoff, "WAKE_TICK_SECONDS", 0.01)
        task = asyncio.create_task(hs.run())
        while len(calls) < 2:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())
    assert "tick broke" in caplog.text


# A chat that asked

QUESTION = {"id": "q1", "kind": "permission", "tool": "Bash", "title": "Claude wants to run a command",
            "input": {"command": "npm test"}, "why": None, "always": None, "state": "open", "answer": None}
ALLOW = {"answer": "allow", "reason": None, "answers": None}


def with_chat(tmp_path, test):
    """Runs `test(chat, agent, hs, finish, clock)`; `finish(...)` is a command of that chat that has ended."""
    async def go():
        agents = FakeAgents()
        chats = Chats(fake_kinds(agents))
        hs, registry, _, clock = setup(tmp_path, chats=chats)
        chat = await chats.open("claude", tmp_path, None, "", [], False)

        async def finish(**options):
            return await finished(hs, registry, tmp_path, requester=chat.id, **options)

        try:
            await asyncio.wait_for(test(chat, agents.made[0], hs, finish, clock), 10)
        finally:
            agents.made[0].open_gates()
            await chats.close_all()
    run(go())


async def tick(hs):
    hs.tick()
    await settle_chat()


def test_an_idle_chat_is_told_once_and_without_output(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        first, second = await finish(output=b"SECRET"), await finish(command="ssh box")
        hs.tick()
        hs.tick()  # before the first message is on its way
        await settle_chat()
        assert agent.sent == [handoff.wake_text([first, second])]
        assert "SECRET" not in agent.sent[0]
        [item] = chat.snapshot()["items"]
        assert item["from"] == "eyeball" and item["text"].startswith("Handed-over commands finished")
        assert first.delivered and second.delivered
        assert hs.for_busy(chat.id) is None
        await agent.tell(TurnEnd("s1", False))
        await tick(hs)
        assert len(agent.sent) == 1
    with_chat(tmp_path, go)


def test_a_busy_chat_gets_the_result_in_its_turn_once(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        await chat.send("hi")
        h = await finish(output=b"Logged in\r\n")
        await tick(hs)
        assert agent.sent == ["hi"] and chat.state()["queue"] == [] and not h.delivered
        assert hs.for_busy("c_other") is None
        assert hs.for_busy(chat.id) == handoff.context_text([h])
        assert h.delivered and hs.for_busy(chat.id) is None
        await agent.tell(TurnEnd("s1", False))
        await tick(hs)
        assert agent.sent == ["hi"]
    with_chat(tmp_path, go)


def test_a_turn_that_ends_before_the_hook_leaves_the_result_to_the_tick(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        await chat.send("hi")
        h = await finish()
        await agent.tell(TurnEnd("s1", False))
        await tick(hs)
        assert agent.sent == ["hi", handoff.wake_text([h])]
    with_chat(tmp_path, go)


@pytest.mark.parametrize("taken_back", [False, True])
def test_an_open_question_in_a_chat_holds_the_result(tmp_path, taken_back):
    async def go(chat, agent, hs, finish, clock):
        await chat.send("hi")
        asked = asyncio.create_task(agent.ask(QUESTION))
        await settle_chat()
        h = await finish()
        await tick(hs)
        assert hs.for_busy(chat.id) is None
        assert agent.sent == ["hi"] and chat.state()["queue"] == [] and not h.delivered
        if taken_back:
            asked.cancel()
            await settle_chat()
        else:
            chat.answer("q1", ALLOW)
        assert h.id in hs.for_busy(chat.id)
    with_chat(tmp_path, go)


def test_a_question_outside_a_turn_holds_the_message_too(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        asked = asyncio.create_task(agent.ask(QUESTION))
        await settle_chat()
        h = await finish()
        await tick(hs)
        assert agent.sent == []
        chat.answer("q1", ALLOW)
        await asked
        await tick(hs)
        assert agent.sent == [handoff.wake_text([h])]
    with_chat(tmp_path, go)


def test_a_stopped_chat_is_told_after_the_turn_and_what_stop_held_stays(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        await chat.send("hi")
        await chat.send("later")
        h = await finish()
        await chat.stop()
        assert hs.for_busy(chat.id) is None  # the turn that would read it is ending
        await agent.tell(TurnEnd("s1", True))
        await tick(hs)
        assert agent.sent == ["hi", handoff.wake_text([h])]
        assert [message["text"] for message in chat.state()["queue"]] == ["later"]
    with_chat(tmp_path, go)


def test_a_message_on_its_way_is_not_sent_or_handed_out_again(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        agent.gates["send"] = asyncio.Event()
        h = await finish()
        await tick(hs)
        assert not h.delivered
        await tick(hs)
        assert hs.for_busy(chat.id) is None
        agent.open_gates()
        await settle_chat()
        assert h.delivered and agent.sent == [handoff.wake_text([h])]
    with_chat(tmp_path, go)


def test_a_message_of_the_owner_that_is_faster_goes_first(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        h = await finish()
        hs.tick()
        await chat.send("hi")
        await settle_chat()
        assert agent.sent == ["hi"] and chat.state()["queue"] == []
        assert h.id in hs.for_busy(chat.id)
    with_chat(tmp_path, go)


def test_a_result_read_before_the_message_goes_is_not_announced(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        h = await finish()
        hs.tick()
        assert hs.get(chat.id, h.id) is h
        await settle_chat()
        assert agent.sent == []
    with_chat(tmp_path, go)


def test_a_send_that_fails_is_tried_again_but_not_every_second(tmp_path, caplog):
    async def go(chat, agent, hs, finish, clock):
        agent.errors["send"] = RuntimeError("SECRET")
        h = await finish()
        await tick(hs)
        assert not h.delivered and len(agent.sent) == 1
        await tick(hs)
        assert len(agent.sent) == 1
        del agent.errors["send"]
        clock[0] += handoff.CHAT_RETRY_SECONDS
        await tick(hs)
        assert h.delivered and agent.sent == [handoff.wake_text([h])] * 2
        assert "SECRET" not in caplog.text and h.command not in caplog.text
    with_chat(tmp_path, go)


@pytest.mark.parametrize("closed", [False, True])
def test_a_chat_that_is_over_is_told_nothing(tmp_path, closed, caplog):
    async def go(chat, agent, hs, finish, clock):
        if closed:
            await hs.chats.close(chat.id)
        else:
            await agent.die("Claude ended by itself.")
        h = await finish(output=b"done")
        await tick(hs)
        assert agent.sent == [] and hs.for_busy(chat.id) is None
        assert hs.for_session(h.session_id) is h and h.state() == "finished"
        assert (h.tail, h.delivered) == ("done", False) and caplog.text == ""
    with_chat(tmp_path, go)


def test_a_chat_that_ends_while_it_is_told_raises_nothing(tmp_path, caplog):
    async def go(chat, agent, hs, finish, clock):
        agent.gates["send"] = asyncio.Event()
        h = await finish()
        await tick(hs)
        await agent.die("Claude ended by itself.")
        await tick(hs)
        assert not h.delivered and len(agent.sent) == 1 and caplog.text == ""
    with_chat(tmp_path, go)


def test_a_chat_names_the_commands_whose_end_claude_has_not_heard_of(tmp_path):
    async def go(chat, agent, hs, finish, clock):
        viewer = chat.view()

        def told():
            """The commands in the last state that a browser got."""
            last = None
            while not viewer.queue.empty():
                last = viewer.queue.get_nowait()
            return last and [row["text"] for row in last["state"]["handoffs"]]

        assert told() == []
        waiting = hs.open(chat.id, "eas login", None, str(tmp_path))
        assert chat.state()["handoffs"] == [{"id": waiting.id, "text": "eas login"}]
        assert told() == ["eas login"]
        await chat.send("hi")
        done = await finish(command="make")
        assert told() == ["eas login", "make"]  # it has ended, but Claude does not know
        assert done.id in hs.for_busy(chat.id)
        assert told() == ["eas login"]
        read = await finish(command="make again")
        hs.get(chat.id, read.id)
        assert told() == ["eas login"]
        await agent.tell(TurnEnd("s1", False))
        sent = await finish(command="make more")
        assert "make more" in str(told())
        await tick(hs)
        assert sent.delivered and told() == ["eas login"]
        await agent.die("Claude ended by itself.")
        assert chat.state()["handoffs"] == []  # it hears of nothing any more, whatever the owner does
    with_chat(tmp_path, go)
