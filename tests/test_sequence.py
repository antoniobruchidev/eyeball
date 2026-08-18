import asyncio
import os
import subprocess
import time

import pytest

from eyeball import sequence as seq


@pytest.fixture
def log(tmp_path):
    handle = (tmp_path / "svc.log").open("a")
    yield handle
    handle.close()


def tail(tmp_path):
    return (tmp_path / "svc.log").read_text()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_a_step_that_succeeds_reports_zero(tmp_path, log):
    async def go():
        proc = seq.spawn("echo hello-step", tmp_path, log)
        return await seq.wait_for(proc, timeout=5.0)

    outcome = asyncio.run(go())

    assert outcome.exit_code == 0
    assert outcome.timed_out is False
    assert "hello-step" in tail(tmp_path)


def test_a_step_that_fails_reports_its_code(tmp_path, log):
    async def go():
        proc = seq.spawn("exit 3", tmp_path, log)
        return await seq.wait_for(proc, timeout=5.0)

    assert asyncio.run(go()).exit_code == 3


def test_a_step_runs_in_the_directory_it_was_given(tmp_path, log):
    workdir = tmp_path / "elsewhere"
    workdir.mkdir()

    async def go():
        proc = seq.spawn("pwd", workdir, log)
        return await seq.wait_for(proc, timeout=5.0)

    asyncio.run(go())

    assert str(workdir.resolve()) in tail(tmp_path)


def test_a_step_cannot_read_a_terminal(tmp_path, log):
    """A step that reads stdin must fail fast, not stop on SIGTTIN."""
    async def go():
        proc = seq.spawn("read line", tmp_path, log)
        return await asyncio.wait_for(seq.wait_for(proc, timeout=5.0), timeout=5.0)

    outcome = asyncio.run(go())

    assert outcome.exit_code is not None
    assert outcome.timed_out is False


def test_a_step_that_overruns_its_timeout_is_killed_and_reported(tmp_path, log):
    async def go():
        proc = seq.spawn("sleep 30", tmp_path, log)
        started = time.monotonic()
        outcome = await seq.wait_for(proc, timeout=0.3)
        return outcome, time.monotonic() - started, proc.pid

    outcome, elapsed, pid = asyncio.run(go())

    assert outcome.timed_out is True
    assert outcome.exit_code is None
    assert elapsed < 5.0, "wait_for did not give up at the timeout"
    assert not alive(pid), "the timed-out step was left running"


def test_a_timed_out_step_takes_its_children_with_it(tmp_path, log):
    marker = tmp_path / "grandchild.pid"

    async def go():
        proc = seq.spawn(f"sleep 30 & echo $! > {marker}; sleep 30", tmp_path, log)
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        await seq.wait_for(proc, timeout=0.3)
        return proc.pid, int(marker.read_text().strip())

    leader, grandchild = asyncio.run(go())

    assert not alive(leader)
    assert not alive(grandchild), "the grandchild outlived its group"


def test_cancelling_a_wait_kills_the_step_and_propagates(tmp_path, log):
    """Stop must be able to interrupt a step, and the caller must see it."""
    async def go():
        proc = seq.spawn("sleep 30", tmp_path, log)
        task = asyncio.create_task(seq.wait_for(proc, timeout=None))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return proc.pid

    pid = asyncio.run(go())

    assert not alive(pid), "a cancelled step was left running"


def test_no_timeout_means_wait_as_long_as_it_takes(tmp_path, log):
    async def go():
        proc = seq.spawn("sleep 0.2; exit 5", tmp_path, log)
        return await seq.wait_for(proc, timeout=None)

    assert asyncio.run(go()).exit_code == 5


def test_terminate_group_is_a_no_op_on_a_finished_step(tmp_path, log):
    async def go():
        proc = seq.spawn("true", tmp_path, log)
        await seq.wait_for(proc, timeout=5.0)
        await seq.terminate_group(proc)   # must not raise

    asyncio.run(go())


def test_a_step_that_ends_as_we_signal_it_is_still_reaped(tmp_path, log, monkeypatch):
    """The early return on a failed `killpg` used to skip the `proc.poll()`
    every other exit path here performs.

    ProcessLookupError on that call is a genuine race, not a rarity: the
    check above it exists precisely because steps end on their own, and one
    that ends in the window between the check and the signal takes this
    branch. Returning without polling drops the `Popen` with `returncode is
    None` — an unreaped child, and a ResourceWarning at GC which this
    project's filters turn into a failure of whatever test happens to run
    next, far from the cause.

    Forced rather than raced: `killpg` is stubbed to stall long enough for
    the step to exit on its own before it reports the pid as gone.
    """
    async def go():
        proc = seq.spawn("sleep 0.05", tmp_path, log)

        def killpg(pgid, sig):
            time.sleep(0.3)  # the step exits inside this window
            raise ProcessLookupError(3, "No such process")

        monkeypatch.setattr(seq.os, "killpg", killpg)
        await seq.terminate_group(proc)
        return proc.returncode

    assert asyncio.run(go()) is not None, (
        "a step we could not signal was dropped without being reaped"
    )
