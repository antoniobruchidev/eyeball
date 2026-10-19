"""The commands watcher, against a fake /proc tree and one real process.

The fake tree has only what the watcher reads: `<pid>/stat`, `<pid>/cmdline`
and a `<pid>/fd/1` symlink. A process "exits" when its directory is removed.
"""

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from eyeball import commandwatch, terminal
from eyeball.commandstore import CommandStore

CONV = "d3fd71c6-c4ff-4a3f-a1db-0ceb56ff1a27"
CLAUDE_PID = 500
SID = 400


def run(coro):
    return asyncio.run(coro)


def bash_cmdline(command: str) -> list[str]:
    quoted = command.replace("'", "'\"'\"'")
    script = ("source /home/u/.claude/shell-snapshots/snapshot-bash-1-x.sh 2>/dev/null || true && "
              f"shopt -u extglob 2>/dev/null || true && eval '{quoted}' "
              "&& pwd -P >| /tmp/claude-a13a-cwd")
    return ["/bin/bash", "-c", script]


class FakeSession:
    def __init__(self, session_id: str, pid: int):
        self.id = session_id
        self.pid = pid


class FakeRegistry:
    def __init__(self, *sessions):
        self.sessions = list(sessions)

    def live_sessions(self):
        return list(self.sessions)


class FakeProc:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def add(self, pid, comm, ppid, sid, cmdline=None, fd1=None, state="S", start=1):
        d = self.root / str(pid)
        (d / "fd").mkdir(parents=True, exist_ok=True)
        # fields 3..22: state ppid pgrp session ... starttime(22)
        rest = [state, str(ppid), str(pid), str(sid)] + ["0"] * 15 + [str(start)] + ["0"] * 5
        (d / "stat").write_text(f"{pid} ({comm}) " + " ".join(rest) + "\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in (cmdline or [comm])) + b"\0")
        if fd1 is not None:
            os.symlink(fd1, d / "fd" / "1")

    def remove(self, pid):
        shutil.rmtree(self.root / str(pid))


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def env(tmp_path):
    proc = FakeProc(tmp_path / "proc")
    proc.add(SID, "bash", 1, SID)
    proc.add(CLAUDE_PID, "claude", SID, SID)
    tasks = tmp_path / "claude-tmp" / CONV / "tasks"
    tasks.mkdir(parents=True)
    store = CommandStore(tmp_path / "history", lambda: 1 << 30)
    muted: set[str] = set()
    skipped: list[list[str]] = []
    clock = Clock()
    watcher = commandwatch.CommandWatcher(
        FakeRegistry(FakeSession("s1", SID)), store,
        muted=lambda: set(muted), note_skipped=skipped.append,
        proc=proc.root, clock=clock)

    class Env:
        pass

    e = Env()
    e.proc, e.tasks, e.store, e.muted, e.skipped = proc, tasks, store, muted, skipped
    e.clock, e.watcher, e.root = clock, watcher, tmp_path
    return e


def start_call(env, pid, command, task="t1", start=1):
    out = env.tasks / f"{task}.output"
    if not out.exists():
        out.write_bytes(b"")
    env.proc.add(pid, "bash", CLAUDE_PID, pid, cmdline=bash_cmdline(command), fd1=str(out), start=start)
    return out


def drain(sub) -> list[dict]:
    frames = []
    while not sub.queue.empty():
        frames.append(sub.queue.get_nowait())
    return frames


def kinds(frames):
    """Frame kinds in order, leaving out the usage updates that follow ends
    and the conversation frame that precedes a session's first block."""
    return [next(iter(f)) for f in frames if "usage" not in f and "conversation" not in f]


def first_start(frames) -> dict:
    return next(f["start"] for f in frames if "start" in f)


def last_end(frames) -> dict:
    return [f["end"] for f in frames if "end" in f][-1]


def test_a_new_call_streams_then_ends_finished(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "git log | grep x")
        out.write_bytes(b"one\n")
        await env.watcher.tick()
        with out.open("ab") as f:
            f.write(b"two\n")
        await env.watcher.tick()
        env.clock.now += 2.5
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert frames[0] == {"conversation": CONV}
    frames = frames[1:]
    assert kinds(frames) == ["start", "output", "output", "end"]
    start = first_start(frames)
    assert start["id"] == "t1"
    assert start["command"] == "git log | grep x"
    assert start["programs"] == ["git", "grep"]
    assert isinstance(start["started_at"], float)
    assert "background" not in start
    assert frames[1]["output"] == {"id": "t1", "text": "one\n"}
    assert frames[2]["output"] == {"id": "t1", "text": "two\n"}
    end = last_end(frames)
    assert end["id"] == "t1" and end["state"] == "finished" and end["exit_code"] is None
    assert end["duration"] == pytest.approx(2.5)
    assert end["saved"] is True
    [record] = env.store.commands(CONV)
    assert record["output"] == "one\ntwo\n"


def test_unmatched_block_is_finished_in_the_store_after_the_window(env):
    async def go():
        start_call(env, 601, "ls")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        assert CONV in env.watcher.running_conversations()
        env.clock.now += commandwatch.OUTCOME_WINDOW_SECONDS + 1
        await env.watcher.tick()

    run(go())
    [record] = env.store.commands(CONV)
    assert record["state"] == "finished"
    # Nothing is left open, so the conversation is evictable again.
    assert env.store.clear(set()) == [CONV]


def test_outcome_sets_failed_with_exit_code(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "npm test")
        await env.watcher.tick()
        assert env.watcher.report_outcome("s1", CONV, "npm test", "failed", 1) is True
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    end = last_end(frames)
    assert end["state"] == "failed" and end["exit_code"] == 1
    [record] = env.store.commands(CONV)
    assert record["state"] == "failed" and record["exit_code"] == 1


def test_outcome_after_the_process_is_gone_corrects_the_end(env):
    # The hook fires after the shell exits, so a poll often sees the exit first.
    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "true")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        assert env.watcher.report_outcome("s1", CONV, "true", "ok", 0) is True
        return drain(sub)

    frames = run(go())
    ends = [f["end"] for f in frames if "end" in f]
    assert [e["state"] for e in ends] == ["finished", "ok"]
    assert ends[1]["exit_code"] == 0
    [record] = env.store.commands(CONV)
    assert record["state"] == "ok" and record["exit_code"] == 0


def test_outcome_too_late_is_not_matched(env):
    async def go():
        start_call(env, 601, "true")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.clock.now += commandwatch.OUTCOME_WINDOW_SECONDS + 1
        await env.watcher.tick()
        return env.watcher.report_outcome("s1", CONV, "true", "ok", 0)

    assert run(go()) is False
    # The observed block keeps its `finished`; the late report, matching
    # nothing, is a block of its own (R11).
    observed, late = env.store.commands(CONV)
    assert (observed["task_id"], observed["state"]) == ("t1", "finished")
    assert late["task_id"].startswith("hook-") and late["state"] == "ok"


def test_unmatched_outcome_becomes_its_own_block(env):
    # R11: a command too fast for the poll is only ever seen by the hook,
    # and Claude has deleted its .output file by then.
    async def go():
        sub = env.watcher.subscribe("s1")
        matched = env.watcher.report_outcome("s1", CONV, "git status", "failed", 2,
                                             output="fatal: nope\n")
        return matched, drain(sub)

    matched, frames = run(go())
    assert matched is False
    assert frames[0] == {"conversation": CONV}
    frames = frames[1:]
    assert kinds(frames) == ["start", "output", "end"]
    start = first_start(frames)
    assert start["id"].startswith("hook-") and start["command"] == "git status"
    assert start["programs"] == ["git"]
    assert frames[1]["output"] == {"id": start["id"], "text": "fatal: nope\n"}
    end = last_end(frames)
    # The hook does not say how long it took (finding 8): no duration.
    assert end == {"id": start["id"], "state": "failed", "exit_code": 2,
                   "duration": None, "saved": True, "not_saved_bytes": 0}
    [record] = env.store.commands(CONV)
    assert record["task_id"] == start["id"] and record["state"] == "failed"
    assert record["output"] == "fatal: nope\n"
    snap = env.watcher.snapshot("s1")
    assert snap["conversation_id"] == CONV and [b["id"] for b in snap["blocks"]] == [start["id"]]
    # Nothing is left open: the conversation is protected only by its session.
    assert env.store.clear(set()) == [CONV]


def test_unmatched_outcome_without_output_has_no_output_frame(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.watcher.report_outcome("s1", CONV, "true", "ok", 0)
        env.watcher.report_outcome("s1", CONV, "true", "ok", 0)
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start", "end", "start", "end"]
    ids = [f["start"]["id"] for f in frames if "start" in f]
    assert len(set(ids)) == 2


def test_unmatched_all_muted_outcome_is_only_counted(env):
    env.muted.update({"git"})

    async def go():
        sub = env.watcher.subscribe("s1")
        matched = env.watcher.report_outcome("s1", CONV, "git status", "ok", 0, output="clean")
        return matched, drain(sub)

    matched, frames = run(go())
    assert matched is False and frames == []
    assert env.skipped == [["git"]]
    assert env.store.commands(CONV) == []


def test_an_unmatched_outcome_is_not_held_for_a_later_process(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.watcher.report_outcome("s1", CONV, "make", "failed", 2)
        drain(sub)
        start_call(env, 601, "make")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    assert last_end(run(go()))["state"] == "finished"


def test_parallel_identical_commands_take_one_outcome_each(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "npm test", task="t1")
        await env.watcher.tick()
        start_call(env, 602, "npm test", task="t2")
        await env.watcher.tick()
        assert env.watcher.report_outcome("s1", CONV, "npm test", "failed", 1)
        assert env.watcher.report_outcome("s1", CONV, "npm test", "ok", 0)
        # A third report has no block left to land on.
        assert not env.watcher.report_outcome("s1", CONV, "npm test", "ok", 0)
        env.proc.remove(601)
        env.proc.remove(602)
        await env.watcher.tick()
        return drain(sub)

    ends = {f["end"]["id"]: f["end"] for f in run(go()) if "end" in f}
    assert (ends["t1"]["state"], ends["t1"]["exit_code"]) == ("failed", 1)
    assert (ends["t2"]["state"], ends["t2"]["exit_code"]) == ("ok", 0)


def test_outcome_from_another_session_does_not_match(env):
    async def go():
        start_call(env, 601, "ls")
        await env.watcher.tick()
        return env.watcher.report_outcome("other", CONV, "ls", "ok", 0)

    assert run(go()) is False


def test_all_muted_is_never_started_or_stored(env):
    env.muted.update({"git", "grep"})

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "git log | grep x")
        out.write_bytes(b"secret\n")
        await env.watcher.tick()
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == []
    assert env.skipped == [["git", "grep"]]  # counted once, not once per tick
    assert not (env.root / "history").exists() or not any((env.root / "history").iterdir())


def test_partly_muted_still_shows(env):
    env.muted.add("cd")

    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "cd web && npm test")
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert first_start(frames)["programs"] == ["cd", "npm"]
    assert env.skipped == []


def test_non_utf8_and_split_multibyte_are_replaced_not_fatal(env):
    euro = "€".encode()  # three bytes

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "cat blob")
        out.write_bytes(b"\xff\xfe ok " + euro[:2])
        await env.watcher.tick()
        with out.open("ab") as f:
            f.write(euro[2:] + b" and " + euro[:1])
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    text = "".join(f["output"]["text"] for f in frames if "output" in f)
    assert text == "�� ok € and �"
    assert last_end(frames)["state"] == "finished"
    # The store keeps the raw bytes.
    log = env.root / "history" / CONV / "t1.log"
    assert log.read_bytes() == b"\xff\xfe ok " + euro + b" and " + euro[:1]


def test_output_file_vanishes_before_final_read(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "ls")
        out.write_bytes(b"seen\n")
        await env.watcher.tick()
        out.unlink()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start", "output", "end"]
    assert last_end(frames)["state"] == "finished"


def test_output_file_missing_from_the_start(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "ls")
        out.unlink()
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    assert kinds(run(go())) == ["start", "end"]


def test_output_file_truncated_before_final_read(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "ls")
        out.write_bytes(b"0123456789")
        await env.watcher.tick()
        out.write_bytes(b"")
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start", "output", "end"]


def test_unknown_shape_sends_unsupported_once(env):
    weird = ["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/s.sh && run-it-differently"]

    async def go():
        sub = env.watcher.subscribe("s1")
        out = env.tasks / "t1.output"
        env.proc.add(601, "bash", CLAUDE_PID, 601, cmdline=weird, fd1=str(out))
        env.proc.add(602, "bash", CLAUDE_PID, 602, cmdline=weird, fd1=str(out))
        await env.watcher.tick()
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == [{"unsupported": True}]
    assert env.watcher.snapshot("s1")["unsupported"] is True


def test_unrelated_children_are_ignored(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.proc.add(601, "node", CLAUDE_PID, 601, cmdline=["node", "mcp-server.js"], fd1="pipe:[123]")
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == []
    assert env.watcher.snapshot("s1")["unsupported"] is False


def test_slow_subscriber_is_evicted_others_continue(env):
    async def go():
        slow = env.watcher.subscribe("s1")
        fast = env.watcher.subscribe("s1")
        out = start_call(env, 601, "yes")
        await env.watcher.tick()
        got = drain(fast)
        for i in range(commandwatch.SUBSCRIBER_QUEUE_FRAMES + 5):
            with out.open("ab") as f:
                f.write(b"y\n")
            await env.watcher.tick()
            got += drain(fast)
        return slow, fast, got

    slow, fast, got = run(go())
    assert slow.alive is False
    items = []
    while not slow.queue.empty():
        items.append(slow.queue.get_nowait())
    assert items[-1] is None
    assert fast.alive is True
    assert sum(1 for f in got if "output" in f) == commandwatch.SUBSCRIBER_QUEUE_FRAMES + 5


def test_unsubscribe_stops_frames(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.watcher.unsubscribe(sub)
        start_call(env, 601, "ls")
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == []


def test_a_claude_outside_registry_sessions_is_ignored(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.proc.add(700, "zsh", 1, 700)
        env.proc.add(701, "claude", 700, 700)
        out = env.tasks / "t9.output"
        out.write_bytes(b"x")
        env.proc.add(702, "bash", 701, 702, cmdline=bash_cmdline("ls"), fd1=str(out))
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == []
    assert env.store.commands(CONV) == []


def test_snapshot_has_stored_and_in_flight_blocks(env):
    async def go():
        assert env.watcher.snapshot("s1")["conversation_id"] is None
        out = start_call(env, 601, "echo a", task="t1")
        out.write_bytes(b"a\n")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "echo a", "ok", 0)
        env.clock.now += 1
        out2 = start_call(env, 602, "sleep 9", task="t2")
        out2.write_bytes(b"zz")
        await env.watcher.tick()
        return env.watcher.snapshot("s1")

    snap = run(go())
    assert snap["conversation_id"] == CONV
    assert snap["unsupported"] is False
    assert set(snap["usage"]) >= {"bytes", "budget", "warn", "saving"}
    by_id = {b["id"]: b for b in snap["blocks"]}
    assert [b["id"] for b in snap["blocks"]] == ["t1", "t2"]
    assert by_id["t1"]["state"] == "ok" and by_id["t1"]["output"] == "a\n"
    assert by_id["t2"]["state"] == "running" and by_id["t2"]["output"] == "zz"
    assert by_id["t2"]["command"] == "sleep 9"


def test_close_finishes_every_open_block(env):
    async def go():
        start_call(env, 601, "sleep 100")
        await env.watcher.tick()
        env.watcher.close()

    run(go())
    [record] = env.store.commands(CONV)
    assert record["state"] == "finished"
    # Nothing is left open in the store, so only the session protects it.
    assert env.store.clear(set()) == [CONV]


def test_run_ticks_until_cancelled(env, monkeypatch):
    monkeypatch.setattr(commandwatch, "POLL_SECONDS", 0.01)

    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "ls")
        task = asyncio.create_task(env.watcher.run())
        frame = await asyncio.wait_for(sub.queue.get(), 2)
        assert frame == {"conversation": CONV}
        frame = await asyncio.wait_for(sub.queue.get(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return frame

    assert "start" in run(go())
    [record] = env.store.commands(CONV)
    assert record["state"] == "finished"


def test_usage_frame_after_a_block_ends(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "ls")
        out.write_bytes(b"abc")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    usage = [f["usage"] for f in frames if "usage" in f]
    assert usage and usage[-1]["bytes"] == 3


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_real_claude_child_is_mirrored(tmp_path):
    # R6: /proc/<pid>/comm is the basename of what was exec'd, so a bash
    # reached through a symlink named `claude` is "claude" to the watcher.
    claude = tmp_path / "claude"
    os.symlink("/bin/bash", claude)
    tasks = tmp_path / CONV / "tasks"
    tasks.mkdir(parents=True)
    out = tasks / "t1.output"
    cwd_file = tmp_path / "cwd"
    inner = ("source /nonexistent/.claude/shell-snapshots/snapshot-bash-1.sh 2>/dev/null || true "
             f"&& eval 'echo hi; sleep 1' && pwd -P >| {cwd_file}")
    parent_script = f"bash -c \"{inner}\" > {out}; sleep 1"
    parent = subprocess.Popen([str(claude), "-c", parent_script], start_new_session=True)
    store = CommandStore(tmp_path / "history", lambda: 1 << 30)
    watcher = commandwatch.CommandWatcher(
        FakeRegistry(FakeSession("s1", parent.pid)), store,
        muted=set, note_skipped=lambda programs: None)

    async def go():
        sub = watcher.subscribe("s1")
        frames: list[dict] = []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not any("end" in f for f in frames):
            await watcher.tick()
            frames += drain(sub)
            await asyncio.sleep(0.05)
        return frames

    try:
        frames = run(go())
    finally:
        parent.kill()
        parent.wait()
    assert first_start(frames)["command"] == "echo hi; sleep 1"
    assert first_start(frames)["programs"] == ["echo", "sleep"]
    text = "".join(f["output"]["text"] for f in frames if "output" in f)
    assert text == "hi\n"
    assert any(f.get("end", {}).get("state") == "finished" for f in frames)


def test_a_hidden_command_is_counted_once_when_its_outcome_arrives(env):
    env.muted.add("git")

    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "git status")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        # Unmuting in between must not make the hook build a block for it.
        env.muted.clear()
        matched = env.watcher.report_outcome("s1", CONV, "git status", "ok", 0, output="clean")
        return matched, drain(sub)

    matched, frames = run(go())
    assert frames == []
    assert env.skipped == [["git"]]
    assert env.store.commands(CONV) == []
    assert matched is False


def test_a_long_hidden_command_still_swallows_its_outcome(env):
    env.muted.add("sleep")

    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "sleep 60")
        await env.watcher.tick()
        env.clock.now += 60
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.clock.now += 1
        env.watcher.report_outcome("s1", CONV, "sleep 60", "ok", 0)
        return drain(sub)

    assert run(go()) == []
    assert env.skipped == [["sleep"]]


def test_a_hidden_outcome_slot_is_used_once(env):
    env.muted.add("ls")

    async def go():
        start_call(env, 601, "ls")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "ls", "ok", 0)
        # A second, unobserved `ls` is its own hook-only command.
        env.watcher.report_outcome("s1", CONV, "ls", "ok", 0)

    run(go())
    assert env.skipped == [["ls"], ["ls"]]


class RefusingStore(CommandStore):
    def append(self, conversation_id, task_id, data):
        raise OSError(28, "No space left on device")


def test_hook_block_is_finished_when_append_raises(tmp_path):
    store = RefusingStore(tmp_path / "history", lambda: 1 << 30)
    watcher = commandwatch.CommandWatcher(
        FakeRegistry(), store, muted=set, note_skipped=lambda p: None,
        proc=tmp_path / "proc")

    async def go():
        sub = watcher.subscribe("s1")
        watcher.report_outcome("s1", CONV, "make", "failed", 2, output="boom")
        return drain(sub)

    frames = run(go())
    assert last_end(frames)["saved"] is False
    [record] = store.commands(CONV)
    assert record["state"] == "failed" and record["not_saved_bytes"] == 4
    # Finished, so not protected from eviction.
    assert store.clear(set()) == [CONV]


def test_observed_block_is_finished_when_append_raises(env):
    env.store.__class__ = RefusingStore

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "ls")
        out.write_bytes(b"abc")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "ls", "ok", 0)
        return drain(sub)

    frames = run(go())
    assert [f["output"]["text"] for f in frames if "output" in f] == ["abc"]
    assert last_end(frames)["saved"] is False
    [record] = env.store.commands(CONV)
    assert record["state"] == "ok"
    assert env.store.clear(set()) == [CONV]


def test_a_reused_pid_ends_the_old_block_and_starts_a_new_one(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "echo one", task="t1", start=1)
        await env.watcher.tick()
        env.proc.remove(601)
        start_call(env, 601, "echo two", task="t2", start=2)
        await env.watcher.tick()
        return drain(sub)

    frames = [f for f in run(go()) if "usage" not in f]
    assert kinds(frames) == ["start", "start", "end"] or kinds(frames) == ["start", "end", "start"]
    assert [f["start"]["id"] for f in frames if "start" in f] == ["t1", "t2"]
    assert [f["end"]["id"] for f in frames if "end" in f] == ["t1"]


def test_output_past_the_final_read_is_counted_not_saved(env, monkeypatch):
    monkeypatch.setattr(commandwatch, "FINAL_READ_BYTES", 8)

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "yes")
        await env.watcher.tick()
        out.write_bytes(b"y" * 20)
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "yes", "ok", 0)
        return drain(sub)

    frames = run(go())
    assert "".join(f["output"]["text"] for f in frames if "output" in f) == "y" * 8
    assert last_end(frames)["saved"] is False
    [record] = env.store.commands(CONV)
    assert record["not_saved_bytes"] == 12


@pytest.mark.parametrize("observed,reported", [
    ("echo hi\n", "echo hi"),
    ("echo hi", "echo hi\n"),
    ("echo hi  \n\t", "echo hi \n"),
])
def test_outcome_matching_ignores_trailing_whitespace(env, observed, reported):
    # R14: the /proc parse keeps a trailing newline verbatim; the hook's copy
    # might not, and a near-miss would build a second block for one command.
    async def go():
        start_call(env, 601, observed)
        await env.watcher.tick()
        matched = env.watcher.report_outcome("s1", CONV, reported, "ok", 0)
        env.proc.remove(601)
        await env.watcher.tick()
        return matched

    assert run(go()) is True
    [record] = env.store.commands(CONV)
    assert record["state"] == "ok"


def test_a_hidden_outcome_matches_ignoring_trailing_whitespace(env):
    env.muted.add("git")

    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "git status\n")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "git status", "ok", 0, output="clean")
        return drain(sub)

    assert run(go()) == []
    assert env.store.commands(CONV) == []
    # Swallowed by the hidden slot, not counted a second time as a hook block.
    assert env.skipped == [["git"]]


def test_leading_whitespace_still_matters(env):
    async def go():
        start_call(env, 601, "echo hi")
        await env.watcher.tick()
        return env.watcher.report_outcome("s1", CONV, " echo hi", "ok", 0)

    assert run(go()) is False


def test_live_snapshot_is_plain_data_copied_now(env):
    # R15: taken on the loop, handed to a thread; it must share nothing with
    # the watcher's own state.
    async def go():
        out = start_call(env, 601, "yes", task="t1")
        out.write_bytes(b"y\n")
        await env.watcher.tick()
        live = env.watcher.live_snapshot("s1")
        with out.open("ab") as f:
            f.write(b"later\n")
        await env.watcher.tick()
        return live

    live = run(go())
    json.dumps(live)  # plain data all the way down
    assert live["conversation_id"] == CONV
    assert live["running"] == [CONV]
    [block] = live["blocks"]
    assert block["id"] == "t1" and block["state"] == "running"
    # What the block had when copied, not what it has now.
    assert block["output"] == "y\n"


def test_complete_snapshot_reads_finished_blocks_and_skips_the_rest(env):
    async def go():
        out = start_call(env, 601, "echo a", task="t1")
        out.write_bytes(b"a\n")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "echo a", "ok", 0)
        start_call(env, 602, "sleep 9", task="t2").write_bytes(b"zz")
        await env.watcher.tick()
        return env.watcher.live_snapshot("s1")

    live = run(go())
    # Begun after the copy: its start frame is on the way, so the stored
    # record must not show it a second time.
    env.store.begin(CONV, "t3", "late", ["late"], live["cutoff"] + 1)
    snap = commandwatch.complete_snapshot(env.store, live)
    assert [b["id"] for b in snap["blocks"]] == ["t1", "t2"]
    assert snap["blocks"][0]["output"] == "a\n" and snap["blocks"][0]["state"] == "ok"
    assert snap["blocks"][1]["output"] == "zz" and snap["blocks"][1]["state"] == "running"
    assert set(snap) == {"conversation_id", "blocks", "unsupported", "usage"}


# -- final review fixes ---------------------------------------------------

CONV2 = "0f6e5a2b-1111-4222-8333-944455556666"


def test_a_new_conversation_in_the_session_is_announced(env):
    # Finding 2: `/clear` (or a new claude) in the same terminal starts a new
    # conversation; the viewer must drop the old one's blocks.
    async def go():
        sub = env.watcher.subscribe("s1")
        start_call(env, 601, "ls")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        first = drain(sub)
        (env.root / "claude-tmp" / CONV2 / "tasks").mkdir(parents=True)
        out = env.root / "claude-tmp" / CONV2 / "tasks" / "t2.output"
        out.write_bytes(b"")
        env.proc.add(602, "bash", CLAUDE_PID, 602, cmdline=bash_cmdline("pwd"), fd1=str(out))
        await env.watcher.tick()
        start_call(env, 603, "echo same", task="t3")  # back in CONV: announced again
        await env.watcher.tick()
        return first, drain(sub)

    first, later = run(go())
    assert first[0] == {"conversation": CONV}
    assert [f for f in later if "conversation" in f or "start" in f] == [
        {"conversation": CONV2}, later[1], {"conversation": CONV}, later[3]]
    assert later[1]["start"]["id"] == "t2" and later[3]["start"]["id"] == "t3"
    assert len([f for f in first if "conversation" in f]) == 1


def test_a_hook_block_in_a_new_conversation_is_announced(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        env.watcher.report_outcome("s1", CONV, "true", "ok", 0)
        env.watcher.report_outcome("s1", CONV, "true", "ok", 0)
        env.watcher.report_outcome("s1", CONV2, "true", "ok", 0)
        return drain(sub)

    frames = [f for f in run(go()) if "conversation" in f]
    assert frames == [{"conversation": CONV}, {"conversation": CONV2}]


def test_a_new_conversation_clears_unsupported(env):
    weird = ["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/s.sh && run-it"]

    async def go():
        env.proc.add(601, "bash", CLAUDE_PID, 601, cmdline=weird,
                     fd1=str(env.tasks / "t1.output"))
        await env.watcher.tick()
        assert env.watcher.live_snapshot("s1")["unsupported"] is True
        env.watcher.report_outcome("s1", CONV2, "true", "ok", 0)
        return env.watcher.live_snapshot("s1")

    assert run(go())["unsupported"] is False


def test_unsupported_needs_a_tasks_output_target(env):
    # Finding 12: a snapshot-sourcing shell writing to a pipe is a hook or a
    # tool, not a Bash call this version cannot read.
    weird = ["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/s.sh && run-it"]

    async def go():
        sub = env.watcher.subscribe("s1")
        env.proc.add(601, "bash", CLAUDE_PID, 601, cmdline=weird, fd1="pipe:[99]")
        await env.watcher.tick()
        return drain(sub)

    assert run(go()) == []
    assert env.watcher.live_snapshot("s1")["unsupported"] is False


def test_a_deleted_output_file_is_still_a_call(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = env.tasks / "t1.output"
        env.proc.add(601, "bash", CLAUDE_PID, 601, cmdline=bash_cmdline("ls"),
                     fd1=str(out) + " (deleted)")
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start"] and frames[-1]["start"]["id"] == "t1"
    assert env.watcher.live_snapshot("s1")["unsupported"] is False


def test_hook_output_is_used_when_the_block_read_nothing(env):
    # Finding 9: the .output file was gone before the first open, so the
    # observed block has no output; the hook's copy is the only one.
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "git status")
        out.unlink()
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        assert env.watcher.report_outcome("s1", CONV, "git status", "ok", 0,
                                          output="clean\n") is True
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start", "end", "output", "end"]
    assert frames[[next(iter(f)) for f in frames].index("output")]["output"] == {
        "id": "t1", "text": "clean\n"}
    [record] = env.store.commands(CONV)
    assert record["output"] == "clean\n" and record["state"] == "ok"


def test_hook_output_waits_for_a_block_still_running(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "git status")
        out.unlink()
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "git status", "ok", 0, output="clean\n")
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    frames = run(go())
    assert kinds(frames) == ["start", "output", "end"]
    assert env.store.commands(CONV)[0]["output"] == "clean\n"


def test_hook_output_is_ignored_when_the_block_has_its_own(env):
    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "git status")
        out.write_bytes(b"seen\n")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "git status", "ok", 0, output="clean\n")
        return drain(sub)

    frames = run(go())
    assert [f["output"]["text"] for f in frames if "output" in f] == ["seen\n"]
    assert env.store.commands(CONV)[0]["output"] == "seen\n"


def test_hook_blocks_have_no_duration(env):
    env.watcher.report_outcome("s1", CONV, "true", "ok", 0)
    [record] = env.store.commands(CONV)
    assert record["duration"] is None


def test_end_frames_and_snapshots_carry_the_unsaved_count(env, monkeypatch):
    # Finding 7: "not saved" says how much.
    monkeypatch.setattr(commandwatch, "FINAL_READ_BYTES", 8)

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "yes")
        await env.watcher.tick()
        out.write_bytes(b"y" * 20)
        env.proc.remove(601)
        await env.watcher.tick()
        live = env.watcher.live_snapshot("s1")
        env.watcher.report_outcome("s1", CONV, "yes", "ok", 0)
        return drain(sub), live

    frames, live = run(go())
    ends = [f["end"] for f in frames if "end" in f]
    assert [e["not_saved_bytes"] for e in ends] == [12, 12]
    assert live["blocks"][0]["not_saved_bytes"] == 12
    snap = env.watcher.snapshot("s1")
    assert snap["blocks"][0]["not_saved_bytes"] == 12


def test_store_refusals_count_in_the_end_frame(env, monkeypatch):
    from eyeball import commandstore
    monkeypatch.setattr(commandstore, "COMMAND_CAP_BYTES", 5)

    async def go():
        sub = env.watcher.subscribe("s1")
        out = start_call(env, 601, "yes")
        out.write_bytes(b"y" * 9)
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        return drain(sub)

    assert last_end(run(go()))["not_saved_bytes"] == 4


def test_snapshot_tails_long_stored_output(env, monkeypatch):
    # Finding 1: a snapshot must stay small whatever the logs hold.
    monkeypatch.setattr(commandwatch, "LIVE_TAIL_CHARS", 4)

    async def go():
        out = start_call(env, 601, "seq")
        out.write_bytes(b"0123456789")
        await env.watcher.tick()
        env.proc.remove(601)
        await env.watcher.tick()
        env.watcher.report_outcome("s1", CONV, "seq", "ok", 0)
        live_running = None
        out2 = start_call(env, 602, "yes", task="t2")
        out2.write_bytes(b"abcdefgh")
        await env.watcher.tick()
        live_running = env.watcher.live_snapshot("s1")
        return live_running

    live = run(go())
    snap = commandwatch.complete_snapshot(env.store, live)
    stored, running = snap["blocks"]
    assert stored["output"] == "6789" and stored["earlier_bytes"] == 6
    assert running["output"] == "efgh" and running["earlier_bytes"] == 4


def test_snapshot_message_is_the_json_text(env):
    async def go():
        env.watcher.report_outcome("s1", CONV, "true", "ok", 0, output="hi")
        return env.watcher.live_snapshot("s1")

    live = run(go())
    text = commandwatch.snapshot_message(env.store, live, linux=True)
    body = json.loads(text)["snapshot"]
    assert body["linux"] is True and body["blocks"][0]["output"] == "hi"


class UnbegunStore(CommandStore):
    def begin(self, *args, **kwargs):
        raise OSError(28, "No space left on device")


def test_a_hook_block_that_could_not_be_begun_counts_all_its_output(tmp_path):
    store = UnbegunStore(tmp_path / "history", lambda: 1 << 30)
    watcher = commandwatch.CommandWatcher(
        FakeRegistry(), store, muted=set, note_skipped=lambda p: None,
        proc=tmp_path / "proc")

    async def go():
        sub = watcher.subscribe("s1")
        watcher.report_outcome("s1", CONV, "make", "failed", 2, output="boom")
        return drain(sub)

    end = last_end(run(go()))
    assert end["saved"] is False and end["not_saved_bytes"] == 4
