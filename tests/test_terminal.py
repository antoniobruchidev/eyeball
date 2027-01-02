import asyncio
import json
import os
import re
import shutil
import stat
from pathlib import Path

import pytest

from eyeball import terminal


def run(coro):
    return asyncio.run(coro)


async def read_until(session, needle: bytes, timeout: float = 5.0) -> bytes:
    """Drain a fresh client until `needle` shows up, or fail loudly.

    A PTY hands back bytes when it feels like it, so nothing here may
    assume one write produces one read.
    """
    client = session.attach(80, 24)
    seen = bytearray()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while needle not in seen:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"never saw {needle!r}; saw {bytes(seen)!r}")
            frame = await asyncio.wait_for(client.queue.get(), remaining)
            if frame is None:
                raise AssertionError(
                    f"client was evicted before seeing {needle!r}; saw {bytes(seen)!r}"
                )
            if isinstance(frame, str):
                continue
            seen += frame
        return bytes(seen)
    finally:
        session.detach(client)


def test_shell_output_reaches_the_master(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo hello-from-pty"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert b"hello-from-pty" in await read_until(session, b"hello-from-pty")
        finally:
            await session.close()

    run(go())


def test_winsize_is_what_the_child_sees(tmp_path):
    async def go():
        session = terminal.start_session(
            # Past the attach's repaint nudge, which holds the pty a row
            # short for `REPAINT_NUDGE_SECONDS`.
            "abc123", ["/bin/sh", "-c", "sleep 0.6; stty size"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=100, rows=30,
        )
        try:
            session.set_winsize(120, 40)
            out = await read_until(session, b"40 120")
            assert re.search(rb"40 120", out)
        finally:
            await session.close()

    run(go())


def test_close_kills_the_child(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 60"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        pid = session.pid
        await session.close()
        with pytest.raises(OSError):
            # Reaped and gone: signalling the group must fail, not land on
            # whatever process inherits the pid next.
            os.killpg(pid, 0)

    run(go())


def test_child_runs_in_the_given_directory(tmp_path):
    work = tmp_path / "project"
    work.mkdir()

    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "pwd"],
            cwd=work, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert str(work).encode() in await read_until(session, b"project")
        finally:
            await session.close()

    run(go())


def test_close_escalates_to_sigkill_when_sighup_is_ignored(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "trap '' HUP; echo ready; sleep 60"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        pid = session.pid
        await read_until(session, b"ready")  # the signal is ignored from here on
        # A short grace so the test does not wait out the real
        # KILL_GRACE_SECONDS: this shell ignores the SIGHUP close() sends
        # first, so nothing but the SIGKILL escalation ends it.
        await session.close(grace=0.2)
        # The kill is sent to all at once, but the shell's child may take a
        # moment longer to go than the shell that close() waits for.
        with pytest.raises(OSError):
            for _ in range(200):
                os.killpg(pid, 0)
                await asyncio.sleep(0.01)

    run(go())


def test_write_and_resize_after_natural_exit_do_not_raise(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "exit 0"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            # Wait for the EOF path (`_on_readable` -> `_finish`) to run,
            # so `master_fd` is already -1 by the time write/resize below
            # get called — the case a websocket pump hits routinely, not
            # a rare one.
            await asyncio.wait_for(session.exited.wait(), 5.0)
            session.write(b"x")
            session.set_winsize(80, 24)
        finally:
            await session.close()

    run(go())


def test_attach_replays_recent_output(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo marker-line; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            await read_until(session, b"marker-line")
            # A second viewer arriving late must still see what happened.
            latecomer = session.attach(80, 24)
            replayed = await asyncio.wait_for(latecomer.queue.get(), 5)
            session.detach(latecomer)
            assert b"marker-line" in replayed
        finally:
            await session.close()

    run(go())


def test_replay_buffer_is_bounded(tmp_path):
    async def go():
        # The trim in `_fan_out` only fires once the buffer exceeds
        # BUFFER_BYTES, so the flood below has to clear that bar with a
        # clear margin rather than just approach it. Each line is 63 'A's
        # plus a newline (64 bytes); `count` lines is chosen so the
        # scripted flood is exactly 2 * BUFFER_BYTES -- twice the cap --
        # before the pty's own \n -> \r\n translation adds a little more
        # on top.
        line_len = 64
        count = (2 * terminal.BUFFER_BYTES) // line_len
        assert count * line_len == 2 * terminal.BUFFER_BYTES
        line = "A" * (line_len - 1)
        script = (
            "echo start-marker-unique; "
            f"i=0; while [ $i -lt {count} ]; do echo {line}; i=$((i+1)); done; "
            "echo end-marker-unique; sleep 5"
        )
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", script],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            await read_until(session, b"end-marker-unique", timeout=20)
            replayed = session.replay()
            # Exact, not <=: this is the trim's postcondition, and the
            # marker pair distinguishes a working ring buffer (old bytes
            # fall off the front, new ones land at the back) from one
            # that silently kept the wrong end.
            assert len(replayed) == terminal.BUFFER_BYTES
            assert b"start-marker-unique" not in replayed
            assert b"end-marker-unique" in replayed
        finally:
            await session.close()

    run(go())


def test_a_client_that_never_drains_is_evicted(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            # Eviction is a property of queue capacity, not of shell
            # output -- how many frames a given amount of shell output
            # becomes depends on pty buffering and scheduling nobody here
            # controls. Drive `_fan_out` directly instead: the client's
            # queue starts empty (no buffered replay to seed it, since
            # nothing has been written yet), so CLIENT_QUEUE_FRAMES + 1
            # calls deterministically cross the cap on the last one.
            client = session.attach(80, 24)
            for _ in range(terminal.CLIENT_QUEUE_FRAMES + 1):
                session._fan_out(b"x")
            assert client.alive is False
            assert client not in session._clients
            drained = []
            while True:
                frame = client.queue.get_nowait()
                if frame is None:
                    break
                drained.append(frame)
            # The sentinel must be reachable only after real frames --
            # otherwise a consumer draining in order would never see the
            # backlog that was queued before it was evicted.
            assert drained
        finally:
            await session.close()

    run(go())


def test_start_session_closes_the_log_fd_when_openpty_fails(tmp_path, monkeypatch):
    # No master or slave exist yet on this path -- `log_fd` is the only fd
    # `start_session` has acquired when `pty.openpty()` raises, and it has
    # no Python wrapper (no `ResourceWarning` would ever catch a leak of
    # it), so this checks the process's actual open-fd count rather than
    # relying on the warnings filter the other tests lean on.
    def raise_too_many_open_files():
        raise OSError("simulated: too many open files")

    monkeypatch.setattr(terminal.pty, "openpty", raise_too_many_open_files)
    fd_dir = "/proc/self/fd"
    before = len(os.listdir(fd_dir))
    with pytest.raises(OSError):
        terminal.start_session(
            "abc123", ["/bin/sh"],
            cwd=tmp_path, log_path=tmp_path / "leak.log", cols=80, rows=24,
        )
    assert len(os.listdir(fd_dir)) == before


def _registry(tmp_path, argv=None):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir(exist_ok=True)
    return terminal.Registry(eyeball_dir, argv=argv)


def test_create_lists_and_kills(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            session = registry.create()
            assert len(session.id) == 12
            listed = registry.list()
            assert [s["id"] for s in listed] == [session.id]
            assert listed[0]["exited"] is False
            await registry.kill(session.id)
            assert registry.get(session.id) is None
            assert registry.list() == []
        finally:
            await registry.close_all()

    run(go())


def test_live_sessions_can_be_asked_for_while_a_terminal_is_opened(tmp_path):
    """It is called off the event loop, which may open a terminal meanwhile."""
    registry = _registry(tmp_path)

    class OpensAnother:
        @property
        def exit_status(self):
            registry._sessions["new"] = object()
            return None

    first = registry._sessions["first"] = OpensAnother()
    assert registry.live_sessions() == [first]


def test_session_cap_refuses_one_past_the_limit(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            for _ in range(terminal.MAX_SESSIONS):
                registry.create()
            with pytest.raises(terminal.TooManySessions):
                registry.create()
        finally:
            await registry.close_all()

    run(go())


def test_output_is_logged_0600_under_logs(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "echo audited"])
        try:
            session = registry.create()
            await read_until(session, b"audited")
            log = tmp_path / ".eyeball" / "logs" / f"terminal-{session.id}.log"
            assert b"audited" in log.read_bytes()
            assert stat.S_IMODE(log.stat().st_mode) == 0o600
        finally:
            await registry.close_all()

    run(go())


def test_close_all_leaves_no_children(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        pids = [registry.create().pid for _ in range(2)]
        await registry.close_all()
        for pid in pids:
            with pytest.raises(OSError):
                os.killpg(pid, 0)
        assert registry.list() == []

    run(go())


def _alive(pid: int) -> bool:
    """Is this pid a live process (not a zombie waiting to be reaped)?

    `os.kill(pid, 0)` is not enough on its own here: the processes these
    tests watch are reparented to init when their session leader dies, and
    a zombie still answers signal 0 without error. /proc's state field is
    the fact the assertions actually mean.
    """
    try:
        stat_line = (Path("/proc") / str(pid) / "stat").read_text()
    except FileNotFoundError:
        return False
    return stat_line.rpartition(")")[2].split()[0] != "Z"


async def _wait_gone(pid: int, timeout: float = 5.0) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while _alive(pid) and loop.time() < deadline:
        await asyncio.sleep(0.05)
    return not _alive(pid)


async def _background_pid(session, timeout: float = 5.0) -> int:
    """The pid of a job the shell backgrounded, read out of the shell itself.

    `$!` rather than `pgrep`: this suite runs alongside whatever else is on
    the machine, and a pid matched by command line could belong to someone
    else — killing or asserting on a stranger's process is exactly what
    this fix is meant to avoid. The pattern requires digits, so the pty's
    echo of the typed command (which contains the literal `$!`) cannot
    satisfy it.
    """
    client = session.attach(80, 24)
    seen = bytearray()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    try:
        while True:
            found = re.search(rb"BG-(\d+)-PID", bytes(seen))
            if found:
                return int(found.group(1))
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"no backgrounded pid; saw {bytes(seen)!r}")
            frame = await asyncio.wait_for(client.queue.get(), remaining)
            if frame is None:
                raise AssertionError("evicted before the pid arrived")
            seen += frame
    finally:
        session.detach(client)


def test_a_backgrounded_job_does_not_survive_close_all(tmp_path):
    """Critical 1: `killpg` never reached a shell's background jobs.

    A shell puts `sleep 3001 &` in a NEW process group inside its session,
    so signalling the leader's process group left it running and init
    adopted it. Nothing but a session-wide kill catches this.
    """

    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh"])
        try:
            session = registry.create()
            session.write(b"sleep 3001 & echo BG-$!-PID\n")
            pid = await _background_pid(session)
            assert _alive(pid)
            await registry.close_all()
            assert await _wait_gone(pid), f"backgrounded pid {pid} survived close_all"
        finally:
            await registry.close_all()

    run(go())


def test_a_shell_that_exits_behind_a_held_slave_is_reported_and_killed(tmp_path):
    """Critical 1, second variant: no EOF, so nothing ever noticed the exit.

    The backgrounded job inherits the pty slave, so the master never sees
    EOF when the shell exits — `_on_readable` never fires, `_finish` never
    runs, and the session stayed listed as live with `exit_status` None
    forever while `close()`, gated on `proc.poll() is None`, sent no signal
    at all.
    """

    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh"])
        try:
            session = registry.create()
            session.write(b"sleep 3002 & echo BG-$!-PID\n")
            pid = await _background_pid(session)
            session.write(b"exit 0\n")
            # The shell is gone, but no EOF can arrive while the child
            # holds the slave, so nothing has noticed: this is the state
            # the bug left forever.
            await asyncio.sleep(0.5)
            assert session.exited.is_set() is False
            assert _alive(pid)

            await registry.close_all()
            # Reported: the status is read from the process itself rather
            # than waited for on a pipe that will never close.
            assert session.exited.is_set() is True
            assert session.exit_status == 0
            assert await _wait_gone(pid), f"backgrounded pid {pid} survived close_all"
        finally:
            await registry.close_all()

    run(go())


def test_a_child_that_never_reads_cannot_block_the_loop(tmp_path):
    """Important 2: `os.write` on a blocking master parks the event loop.

    In RAW mode — Claude's TUI, vim, less — a child that is not draining
    its pty makes a large write block until it does; a 100 KB write was
    measured parked past 40 seconds. That is the dashboard, the SSE
    stream, service supervision and every other session parked with it.
    """

    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "stty raw -echo; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            # Let `stty raw` actually take effect: in canonical mode Linux
            # discards the overflow instead of blocking, which is what made
            # the old code look safe.
            await asyncio.sleep(0.5)
            loop = asyncio.get_running_loop()
            ticks = 0

            async def tick():
                nonlocal ticks
                while True:
                    await asyncio.sleep(0.01)
                    ticks += 1

            ticker = asyncio.create_task(tick())
            # Checked BEFORE the write, because a synchronous `os.write` on
            # a blocking fd cannot be interrupted by any timeout this test
            # could set: a regression here would hang the whole pytest run
            # rather than fail one assertion. This turns it back into a
            # named failure.
            assert os.get_blocking(session.master_fd) is False
            started = loop.time()
            # Far more than the pty's own buffer (~64 KB), so the write
            # cannot be absorbed whole however generous the kernel is.
            session.write(b"x" * (1024 * 1024))
            elapsed = loop.time() - started
            await asyncio.sleep(0.2)
            ticker.cancel()
            try:
                await ticker
            except asyncio.CancelledError:
                pass
            assert elapsed < 1.0, f"write blocked the loop for {elapsed:.1f}s"
            # The loop kept running *through* the write's aftermath, which
            # is the part a non-blocking fd alone would not prove.
            assert ticks > 0
        finally:
            await session.close()

    run(go())


def test_close_all_runs_the_graces_concurrently(tmp_path):
    """Important 7: four stubborn sessions must cost one grace, not four.

    Every shell here ignores SIGHUP, so each `close()` waits out its full
    grace before escalating. Sequentially that is `MAX_SESSIONS * grace`;
    a Ctrl+C that unresponsive invites the second Ctrl+C that skips the
    ASGI lifespan — and therefore skips `close_all` — entirely.
    """

    async def go():
        registry = _registry(
            tmp_path, argv=["/bin/sh", "-c", "trap '' HUP; sleep 60"]
        )
        grace = 0.5
        for _ in range(terminal.MAX_SESSIONS):
            registry.create()
        original = terminal.Session.close

        async def short_grace(self, grace=grace):
            return await original(self, grace=grace)

        terminal.Session.close = short_grace
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            await registry.close_all()
        finally:
            terminal.Session.close = original
        elapsed = loop.time() - started
        assert elapsed < grace * (terminal.MAX_SESSIONS - 1), (
            f"close_all took {elapsed:.1f}s for {terminal.MAX_SESSIONS} "
            f"sessions at a {grace}s grace — the graces are not overlapping"
        )

    run(go())


def test_close_all_survives_one_session_failing_to_close(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        bad = registry.create()
        good = registry.create()

        real_close = bad.close

        async def boom(*args, **kwargs):
            raise OSError("simulated close failure")

        bad.close = boom
        try:
            await registry.close_all()

            # The failure on `bad` must not have stopped `good` from being
            # asked to close too.
            with pytest.raises(OSError):
                os.killpg(good.pid, 0)
            assert registry.list() == []
        finally:
            # `close_all` already forgot `bad` — the mock stood in for a
            # real close that never happened, so the test cleans up the
            # child itself rather than leaking it past this test.
            bad.close = real_close
            await bad.close()

    run(go())


def test_shell_defaults_to_the_project_root(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "pwd"])
        try:
            session = registry.create()
            out = await read_until(session, str(tmp_path).encode())
            assert str(tmp_path).encode() in out
        finally:
            await registry.close_all()

    run(go())


def test_ticket_redeems_once_and_only_once():
    book = terminal.TicketBook()
    ticket = book.issue("session-a")
    assert book.redeem(ticket) == "session-a"
    assert book.redeem(ticket) is None


def test_ticket_carries_its_holder():
    book = terminal.TicketBook()
    held = book.issue("session-a", holder="unlock-1")
    loose = book.issue("session-a")
    assert book.redeem_full(held) == ("session-a", "unlock-1")
    assert book.redeem_full(held) is None
    assert book.redeem_full(loose) == ("session-a", None)


def test_ticket_expires():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    ticket = book.issue("session-a")
    now[0] += 10.1
    assert book.redeem(ticket) is None


def test_unknown_and_empty_tickets_are_refused():
    book = terminal.TicketBook()
    book.issue("session-a")
    assert book.redeem("not-a-ticket") is None
    assert book.redeem("") is None


def test_ticket_expires_at_exact_ttl_boundary():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    ticket = book.issue("session-a")
    # Advance clock to exactly the TTL boundary; should be expired
    now[0] += 10.0
    assert book.redeem(ticket) is None


def test_per_session_bound_holds_newest_ticket():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    # Issue many tickets for one session
    tickets = []
    for i in range(terminal.MAX_TICKETS_PER_SESSION + 5):
        ticket = book.issue("session-a")
        tickets.append(ticket)
    # The per-session bound should keep only the newest tickets for this session
    assert len(book._issued) <= terminal.MAX_TICKETS_PER_SESSION
    # The most recently issued ticket must still be redeemable
    assert book.redeem(tickets[-1]) == "session-a"


def test_flood_does_not_evict_other_sessions_tickets():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    # Issue a ticket for the victim session
    victim_ticket = book.issue("victim-session")
    # Now flood with tickets for a different session
    for _ in range(terminal.MAX_OUTSTANDING_TICKETS + 10):
        book.issue("flooder-session")
    # The victim's ticket must still be there and redeemable
    assert book.redeem(victim_ticket) == "victim-session"


def test_global_ceiling_raises_conflict():
    now = [1000.0]
    book = terminal.TicketBook(ttl=10.0, clock=lambda: now[0])
    # Issue tickets for distinct session ids until we reach the global ceiling
    for i in range(terminal.MAX_OUTSTANDING_TICKETS):
        book.issue(f"session-{i}")
    # Now try to issue one more — should raise Conflict
    with pytest.raises(terminal.Conflict):
        book.issue("session-overflow")


def test_an_idle_detached_session_is_reaped(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "sleep 60"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            now[0] += terminal.IDLE_SECONDS + 1
            await registry.reap()
            assert registry.list() == []
            assert session.exit_status is not None
            # Closed by eyeball, not exited by itself: a reaped handoff
            # reads "closed".
            assert session.killed
        finally:
            await registry.close_all()

    run(go())


@pytest.mark.parametrize("in_front, asks, limit", [
    (None, False, terminal.IDLE_SECONDS),
    ("claude", False, terminal.WAITING_IDLE_SECONDS),
    # Claude may have been suspended with its question open.
    (None, True, terminal.WAITING_IDLE_SECONDS),
])
def test_a_waiting_claude_is_kept_for_days(tmp_path, monkeypatch, in_front, asks, limit):
    monkeypatch.setattr(terminal, "foreground_agent", lambda _session: in_front)

    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 60"], now)
        try:
            registry.create()
            now[0] += limit - 1
            await registry.reap(lambda _session: asks)
            assert len(registry.list()) == 1
            now[0] += 2
            await registry.reap(lambda _session: asks)
            assert registry.list() == []
        finally:
            await registry.close_all()

    assert terminal.WAITING_IDLE_SECONDS == 3 * 24 * 60 * 60
    run(go())


def test_use_without_a_socket_starts_the_idle_time_anew(tmp_path):
    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 60"], now)
        try:
            session = registry.create()
            now[0] += terminal.IDLE_SECONDS - 1
            session.note_use()
            now[0] += terminal.IDLE_SECONDS - 1
            await registry.reap()
            assert len(registry.list()) == 1
            now[0] += 2
            await registry.reap()
            assert registry.list() == []
        finally:
            await registry.close_all()

    run(go())


def test_an_attached_session_is_never_reaped(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "sleep 60"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            watcher = session.attach(80, 24)
            now[0] += terminal.IDLE_SECONDS + 1
            await registry.reap()
            assert [s["id"] for s in registry.list()] == [session.id]
            session.detach(watcher)
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_session_lingers_then_goes(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "exit 7"], clock=lambda: now[0]
        )
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            await registry.reap()
            # Still listed: the browser has to be able to show how it ended.
            assert registry.list()[0]["exit_status"] == 7
            now[0] += terminal.EXITED_GRACE_SECONDS + 1
            await registry.reap()
            assert registry.list() == []
        finally:
            await registry.close_all()

    run(go())


def test_concurrent_reap_calls_do_not_race(tmp_path):
    async def go():
        now = [1000.0]
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir, argv=["/bin/sh", "-c", "sleep 60"], clock=lambda: now[0]
        )
        try:
            # Two idle sessions, not one: `reap()` snapshots `self._sessions`
            # once at the top and then yields (at `await session.close()`)
            # partway through its own loop. With only one session, a second
            # `reap()` starting after that yield sees an empty dict and does
            # nothing. With two, the second call can pop and start closing
            # the *other* session before the first call's own loop gets back
            # around to it — which is exactly the interleaving that used to
            # raise `KeyError` out of an unguarded `del`.
            session_a = registry.create()
            session_b = registry.create()
            now[0] += terminal.IDLE_SECONDS + 1

            close_calls = {session_a.id: 0, session_b.id: 0}
            original_a = session_a.close
            original_b = session_b.close

            async def counted_a(*args, **kwargs):
                close_calls[session_a.id] += 1
                return await original_a(*args, **kwargs)

            async def counted_b(*args, **kwargs):
                close_calls[session_b.id] += 1
                return await original_b(*args, **kwargs)

            session_a.close = counted_a
            session_b.close = counted_b

            await asyncio.gather(registry.reap(), registry.reap())

            assert registry.list() == []
            assert close_calls[session_a.id] == 1
            assert close_calls[session_b.id] == 1
        finally:
            await registry.close_all()

    run(go())


async def _agent_after(registry, session, until, timeout: float = 5.0):
    """Poll `session_agent` until `until(agent)` holds; return the agent."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        agent = terminal.session_agent(session)
        if until(agent) or loop.time() > deadline:
            return agent
        await asyncio.sleep(0.05)


def _named_shell(tmp_path, name: str) -> str:
    """A shell reachable under another name, so the child's comm is `name`.

    Not `sleep`: on uutils coreutils (this machine's `sleep`) the multicall
    binary refuses to run under any name but its own and exits at once.
    dash does not care what it is called, so a symlink to it runs as
    `name` and stays alive for the child it forks. A symlink, not a copy,
    so no exec bit is needed on the tmp mount.
    """
    link = tmp_path / name
    link.symlink_to(os.path.realpath(shutil.which("sh")))
    return str(link)


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_session_running_claude_reports_it(tmp_path):
    async def go():
        claude = _named_shell(tmp_path, "claude")
        # `sleep 30; echo done`: a lone command would be exec'd in place by
        # dash, and comm would become `sleep` instead of `claude`.
        registry = _registry(tmp_path, argv=[claude, "-c", "sleep 30; echo done"])
        try:
            session = registry.create()
            agent = await _agent_after(registry, session, lambda a: a == "claude")
            assert agent == "claude"
            assert registry.list()[0]["agent"] == "claude"
        finally:
            await registry.close_all()

    run(go())


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_command_line_that_only_mentions_claude_is_not_an_agent(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30 # claude"])
        try:
            session = registry.create()
            # Wait until sleep is really running, then the answer is settled.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5
            while "sleep" not in {terminal.process_name(p) for p in terminal.session_members(session.pid)}:
                assert loop.time() < deadline, "sleep never started"
                await asyncio.sleep(0.05)
            assert terminal.session_agent(session) is None
            assert registry.list()[0]["agent"] is None
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_session_has_no_agent(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "exit 0"])
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            assert terminal.session_agent(session) is None
        finally:
            await registry.close_all()

    run(go())


async def _foreground_after(session, until, timeout: float = 5.0):
    """Poll `foreground_agent` until `until(agent)` holds; return the agent."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        agent = terminal.foreground_agent(session)
        if until(agent) or loop.time() > deadline:
            return agent
        await asyncio.sleep(0.05)


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_claude_in_the_foreground_is_the_foreground_agent(tmp_path):
    async def go():
        claude = _named_shell(tmp_path, "claude")
        registry = _registry(tmp_path, argv=[claude, "-c", "sleep 30; echo done"])
        try:
            session = registry.create()
            assert await _foreground_after(session, lambda a: a == "claude") == "claude"
        finally:
            await registry.close_all()

    run(go())


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_backgrounded_claude_is_not_the_foreground_agent(tmp_path):
    async def go():
        claude = _named_shell(tmp_path, "claude")
        # Job control on, as in the owner's interactive shell: the
        # backgrounded job gets its own process group and the shell hands
        # the terminal to the foreground `sleep` instead. A paste now would
        # reach that, not Claude.
        script = f"set -m; {claude} -c 'sleep 30; echo done' & sleep 30"
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", script])
        try:
            session = registry.create()
            assert await _agent_after(registry, session, lambda a: a == "claude") == "claude"
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5
            while "sleep" not in {terminal.process_name(p) for p in terminal.session_members(session.pid)}:
                assert loop.time() < deadline, "sleep never started"
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
            assert terminal.foreground_agent(session) is None
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_session_has_no_foreground_agent(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "exit 0"])
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            assert terminal.foreground_agent(session) is None
        finally:
            await registry.close_all()

    run(go())


def test_process_name_of_a_missing_pid_is_none():
    assert terminal.process_name(2**22 + 12345) is None


def test_claude_is_the_only_known_agent_today():
    assert terminal.KNOWN_AGENTS == {"claude": "Claude"}


def _drain_text(client) -> list[str]:
    """Every text (control) frame queued so far, leaving bytes behind."""
    texts, keep = [], []
    while not client.queue.empty():
        item = client.queue.get_nowait()
        client.queue.task_done()
        (texts if isinstance(item, str) else keep).append(item)
    return texts


def test_a_passive_viewer_never_changes_the_size(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=120, rows=40,
        )
        try:
            viewer = session.attach(20, 10, passive=True)
            session.apply_client_size()
            assert session.size == (120, 40)
            session.detach(viewer)
            assert session.size == (120, 40)
        finally:
            await session.close()

    run(go())


def test_a_passive_viewer_gets_the_size_after_the_replay(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo hello; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=100, rows=30,
        )
        try:
            await read_until(session, b"hello")
            viewer = session.attach(80, 24, passive=True)
            first = await asyncio.wait_for(viewer.queue.get(), 5)
            second = await asyncio.wait_for(viewer.queue.get(), 5)
            assert isinstance(first, bytes) and b"hello" in first
            assert json.loads(second) == {"size": {"cols": 100, "rows": 30}}
            session.detach(viewer)
        finally:
            await session.close()

    run(go())


def test_an_interactive_viewer_takes_the_size_and_passive_ones_hear_of_it(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=120, rows=40,
        )
        try:
            viewer = session.attach(80, 24, passive=True)
            _drain_text(viewer)  # the attach-time size frame
            desk = session.attach(100, 30)
            session.apply_client_size()
            assert session.size == (100, 30)
            assert [json.loads(t) for t in _drain_text(viewer)] == [{"size": {"cols": 100, "rows": 30}}]
            assert _drain_text(desk) == []  # interactive viewers never get size frames
            session.detach(desk)
            session.detach(viewer)
        finally:
            await session.close()

    run(go())


def test_an_unchanged_size_sends_no_frame(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            viewer = session.attach(80, 24, passive=True)
            _drain_text(viewer)
            session.set_winsize(80, 24)
            assert _drain_text(viewer) == []
            session.detach(viewer)
        finally:
            await session.close()

    run(go())


def test_each_session_child_sees_its_reply_variables(tmp_path):
    async def go():
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir,
            argv=["/bin/sh", "-c", 'echo "S=$EYEBALL_TERMINAL_SESSION U=$EYEBALL_REPLY_URL T=$EYEBALL_REPLY_TOKEN"; sleep 5'],
            reply_base_url="http://127.0.0.1:7317",
        )
        try:
            a = registry.create()
            out = (await read_until(a, a.reply_token.encode())).decode()
            assert f"S={a.id}" in out
            assert f"U=http://127.0.0.1:7317/api/terminal/sessions/{a.id}/replies" in out
            b = registry.create()
            assert a.reply_token != b.reply_token and len(a.reply_token) >= 40
        finally:
            await registry.close_all()

    run(go())


def test_without_a_base_url_there_is_no_reply_url(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", 'echo "U=[$EYEBALL_REPLY_URL]"; sleep 5'])
        try:
            s = registry.create()
            assert b"U=[]" in await read_until(s, b"U=[]")
        finally:
            await registry.close_all()

    run(go())


def test_children_do_not_inherit_the_variables_of_a_terminal_or_chat_the_server_runs_in(tmp_path, monkeypatch):
    names = ("EYEBALL_REPLY_TOKEN", "EYEBALL_REPLY_URL", "EYEBALL_TERMINAL_SESSION",
             "EYEBALL_CHAT_ID", "EYEBALL_CHAT_TOKEN", "EYEBALL_CHAT_URL")
    for name in names:
        monkeypatch.setenv(name, "stale")
    env = terminal.child_env()
    assert not any(name in env for name in names)


def test_add_reply_stores_segments_and_tells_only_passive_viewers(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            phone = session.attach(80, 24, passive=True)
            desk = session.attach(80, 24)
            while not phone.queue.empty():
                phone.queue.get_nowait(); phone.queue.task_done()
            while not desk.queue.empty():
                desk.queue.get_nowait(); desk.queue.task_done()
            reply = session.add_reply("Hello.\n\n```\nls\n```")
            assert reply["id"].startswith("r_") and len(reply["id"]) == 10
            assert [s["kind"] for s in reply["segments"]] == ["speak", "code"]
            assert session.get_reply(reply["id"]) == reply
            assert json.loads(phone.queue.get_nowait()) == {"reply": {"id": reply["id"]}}
            assert desk.queue.empty()
            session.detach(phone); session.detach(desk)
        finally:
            await session.close()

    run(go())


def test_only_the_last_twenty_replies_are_kept(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            ids = [session.add_reply(f"reply {i}")["id"] for i in range(21)]
            assert session.get_reply(ids[0]) is None
            assert session.get_reply(ids[-1]) is not None
            assert terminal.REPLY_KEEP == 20
        finally:
            await session.close()

    run(go())


def test_reply_token_matches_only_its_own_bytes(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert session.reply_token_matches(session.reply_token.encode())
            assert not session.reply_token_matches(b"")
            assert not session.reply_token_matches(b"nope")
            assert not session.reply_token_matches("é".encode())
        finally:
            await session.close()

    run(go())


# Behaves like Node's tty.WriteStream, which is what Claude Code redraws
# from: it emits 'resize' (and so repaints) only when SIGWINCH finds a size
# different from the one it last saw. A SIGWINCH at an unchanged size is
# ignored, which is why a plain signal on reattach never repainted Claude.
_REPAINT_ON_RESIZE = r"""
import fcntl, signal, struct, sys, termios, time
def size():
    rows, cols = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))[:2]
    return cols, rows
last = size()
def on_winch(*_):
    global last
    now = size()
    if now != last:
        last = now
        sys.stdout.write("REPAINT %dx%d\n" % now)
        sys.stdout.flush()
signal.signal(signal.SIGWINCH, on_winch)
print("READY", flush=True)
while True:
    time.sleep(0.02)
"""


def _repaint_child(tmp_path):
    return terminal.start_session(
        "abc123", ["python3", "-I", "-c", _REPAINT_ON_RESIZE],
        cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
    )


async def _collect_until(client, needle: bytes, timeout: float = 5.0):
    seen, frames = bytearray(), []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while needle not in seen:
        frame = await asyncio.wait_for(client.queue.get(), deadline - loop.time())
        if isinstance(frame, str):
            frames.append(json.loads(frame))
        else:
            seen += frame
    return bytes(seen), frames


def test_a_passive_attach_makes_a_resize_only_app_repaint(tmp_path):
    async def go():
        session = _repaint_child(tmp_path)
        try:
            await read_until(session, b"READY")
            phone = session.attach(80, 24, passive=True)
            try:
                _, frames = await _collect_until(phone, b"REPAINT 80x24")
                # The nudge is invisible to the size the phone is told.
                assert frames == [{"size": {"cols": 80, "rows": 24}}]
                assert session.size == (80, 24)
            finally:
                session.detach(phone)
        finally:
            await session.close()

    run(go())


def test_an_interactive_attach_at_the_same_size_still_repaints(tmp_path):
    async def go():
        session = _repaint_child(tmp_path)
        try:
            await read_until(session, b"READY")
            desk = session.attach(80, 24)
            # api.py votes right after attaching; the vote must not cancel the nudge.
            session.apply_client_size()
            try:
                await _collect_until(desk, b"REPAINT 80x24")
                assert session.size == (80, 24)
            finally:
                session.detach(desk)
        finally:
            await session.close()

    run(go())


def test_a_real_resize_during_the_nudge_lands_at_once(tmp_path):
    async def go():
        session = _repaint_child(tmp_path)
        try:
            await read_until(session, b"READY")
            desk = session.attach(80, 24)
            session.set_winsize(111, 33)
            try:
                # Well inside REPAINT_NUDGE_SECONDS: nothing waits for the restore.
                await _collect_until(desk, b"REPAINT 111x33", timeout=terminal.REPAINT_NUDGE_SECONDS / 2)
                await asyncio.sleep(terminal.REPAINT_NUDGE_SECONDS * 2)
                assert session.size == (111, 33)
                assert terminal.os.get_terminal_size(session.master_fd) == (111, 33)
            finally:
                session.detach(desk)
        finally:
            await session.close()

    run(go())


def _clocked_registry(tmp_path, argv, now):
    eyeball_dir = tmp_path / ".eyeball"
    eyeball_dir.mkdir(exist_ok=True)
    return terminal.Registry(eyeball_dir, argv=argv, clock=lambda: now[0])


async def _kept_exited(registry, now):
    """A kept session that has finished, with a distinct `exited_at`."""
    session = registry.create(argv=["/bin/sh", "-c", "exit 0"], keep=True)
    await asyncio.wait_for(session.exited.wait(), 5)
    now[0] += 1
    return session


def test_cap_counts_kept_finished_sessions(tmp_path):
    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 30"], now)
        try:
            for _ in range(terminal.MAX_SESSIONS - 1):
                registry.create()
            kept = await _kept_exited(registry, now)
            fresh = registry.create()
            ids = [row["id"] for row in registry.list()]
            assert kept.id not in ids
            assert fresh.id in ids
            assert len(ids) == terminal.MAX_SESSIONS
        finally:
            await registry.close_all()

    run(go())


def test_cap_evicts_the_oldest_finished_kept_session(tmp_path):
    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 30"], now)
        try:
            for _ in range(terminal.MAX_SESSIONS - 2):
                registry.create()
            first = await _kept_exited(registry, now)
            second = await _kept_exited(registry, now)
            assert first.exited_at < second.exited_at
            registry.create()
            ids = [row["id"] for row in registry.list()]
            assert first.id not in ids
            assert second.id in ids
        finally:
            await registry.close_all()

    run(go())


def test_cap_refuses_when_all_ten_are_live(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            for _ in range(10):
                registry.create()
            with pytest.raises(terminal.TooManySessions) as raised:
                registry.create()
            assert str(raised.value).startswith("10 terminal sessions are already open.")
        finally:
            await registry.close_all()

    run(go())


def test_plain_exited_sessions_still_do_not_count(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            for _ in range(terminal.MAX_SESSIONS - 1):
                registry.create()
            quick = registry.create(argv=["/bin/sh", "-c", "exit 0"])
            await asyncio.wait_for(quick.exited.wait(), 5)
            registry.create()
            # Nothing kept was evicted, because nothing kept was there; the
            # plain exited one is still listed for the drawer.
            assert quick.id in [row["id"] for row in registry.list()]
        finally:
            await registry.close_all()

    run(go())


def test_reap_keeps_kept_sessions_past_the_grace(tmp_path):
    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 30"], now)
        try:
            kept = await _kept_exited(registry, now)
            plain = registry.create(argv=["/bin/sh", "-c", "exit 0"])
            await asyncio.wait_for(plain.exited.wait(), 5)
            now[0] += terminal.EXITED_GRACE_SECONDS + 1
            await registry.reap()
            ids = [row["id"] for row in registry.list()]
            assert kept.id in ids
            assert plain.id not in ids
        finally:
            await registry.close_all()

    run(go())


def test_create_honours_argv_cwd_env_and_label(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            workdir = tmp_path / "work"
            workdir.mkdir()
            session = registry.create(
                argv=["/bin/sh", "-c", "pwd; echo $X; sleep 5"],
                cwd=workdir,
                env_extra={"X": "marker-y"},
                label="my command",
            )
            seen = await read_until(session, b"marker-y")
            assert str(workdir).encode() in seen
            row = registry.list()[0]
            assert row["label"] == "my command"
            assert row["kept"] is False
        finally:
            await registry.close_all()

    run(go())


def test_env_extra_cannot_override_the_reply_variables(tmp_path):
    async def go():
        registry = _registry(tmp_path)
        try:
            session = registry.create(
                argv=["/bin/sh", "-c", "echo T=$EYEBALL_REPLY_TOKEN; sleep 5"],
                env_extra={"EYEBALL_REPLY_TOKEN": "forged"},
            )
            seen = await read_until(session, b"T=")
            assert b"forged" not in seen
        finally:
            await registry.close_all()

    run(go())


def test_kill_marks_killed(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30"])
        try:
            session = registry.create()
            assert session.killed is False
            await registry.kill(session.id)
            assert session.killed is True
        finally:
            await registry.close_all()

    run(go())


def test_note_owner_input_uses_the_injected_clock(tmp_path):
    async def go():
        now = [1000.0]
        registry = _clocked_registry(tmp_path, ["/bin/sh", "-c", "sleep 30"], now)
        try:
            session = registry.create()
            assert session.last_input_at is None
            now[0] = 1234.5
            session.note_owner_input()
            assert session.last_input_at == 1234.5
        finally:
            await registry.close_all()

    run(go())


async def _at_prompt_after(session, until, timeout: float = 2.0):
    """Poll `at_prompt` until `until(value)` holds or time runs out."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        value = terminal.at_prompt(session)
        if until(value) or loop.time() > deadline:
            return value
        await asyncio.sleep(0.05)


def test_fresh_shell_is_at_prompt(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh"])
        try:
            session = registry.create()
            assert session.is_shell is True
            assert await _at_prompt_after(session, lambda v: v) is True
            assert registry.list()[0]["at_prompt"] is True
            assert registry.list()[0]["foreground_agent"] is None
        finally:
            await registry.close_all()

    run(go())


def test_running_command_is_not_at_prompt(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh"])
        try:
            session = registry.create()
            assert await _at_prompt_after(session, lambda v: v) is True
            session.write(b"sleep 5\n")
            assert await _at_prompt_after(session, lambda v: not v) is False
        finally:
            await registry.close_all()

    run(go())


def test_handoff_style_session_is_never_at_prompt(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh"])
        try:
            session = registry.create(argv=["sleep", "5"])
            assert session.is_shell is False
            await asyncio.sleep(0.2)
            assert terminal.at_prompt(session) is False
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_shell_is_not_at_prompt(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "exit 0"])
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            assert terminal.at_prompt(session) is False
        finally:
            await registry.close_all()

    run(go())


def test_strip_clipboard_writes_drops_osc52_only():
    bel = b"\x1b]52;c;aGVsbG8=\x07"
    st = b"\x1b]52;p;d29ybGQ=\x1b\\"
    title = b"\x1b]0;my title\x07"
    data = b"before " + bel + b"middle " + st + title + b" after"
    assert terminal.strip_clipboard_writes(data) == b"before middle " + title + b" after"


def test_strip_clipboard_writes_keeps_an_unfinished_one():
    # Cut off at the end of the buffer: the rest arrives live, and that
    # copy is a real one, so the start must still reach the viewer.
    data = b"text \x1b]52;c;aGVs"
    assert terminal.strip_clipboard_writes(data) == data


def test_replay_does_not_repeat_a_clipboard_write(tmp_path):
    async def go():
        # A copy happened once, live. Replaying it to a viewer who switches
        # back to this tab would overwrite whatever they copied since.
        session = terminal.start_session(
            "abc123",
            ["/bin/sh", "-c", r"printf 'copied\033]52;c;aGVsbG8=\007-done\n'; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            await read_until(session, b"-done")
            latecomer = session.attach(80, 24)
            replayed = await asyncio.wait_for(latecomer.queue.get(), 5)
            session.detach(latecomer)
            assert b"copied-done" in replayed
            assert b"\x1b]52;" not in replayed
        finally:
            await session.close()

    run(go())
