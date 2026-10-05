import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from eyeball import supervisor as sup
from eyeball.services import Service, Step


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def svc(name="web", start="sleep 30", **kwargs):
    """A one-step service, which is what almost every test here wants.

    Written as a helper rather than repeated so that a change to the step
    shape is one edit, not thirty.
    """
    return Service(name=name, start=(Step(cmd=start),), **kwargs)


def _running_steps(supervisor):
    """The step process a sequence currently has open, if any.

    Deliberately NOT `supervisor._procs`: that dict only ever holds the
    FINAL step, the one eyeball owns. During step 1 of 2 it is empty, so a
    test reading it would find nothing and pass while proving nothing.
    """
    return [p for p in supervisor._step_procs.values() if p.poll() is None]


def run(coro_fn):
    """Drive one Supervisor through an event loop and always close it.

    pyproject turns ResourceWarning into an error, so a child left
    unreaped or a reaper task left pending fails the suite rather than
    printing a warning nobody reads.
    """
    async def main(s):
        try:
            return await coro_fn(s)
        finally:
            await s.aclose()
    return main


def drive(eyeball_dir, coro_fn):
    s = sup.Supervisor(eyeball_dir)
    return asyncio.run(run(coro_fn)(s))


def alive(pid: int) -> bool:
    return sup.process_signature(pid) is not None


def _stat_state(pid: int) -> str | None:
    """The raw state character from /proc/<pid>/stat, or None once the
    pid has no /proc entry at all.

    Unlike `process_signature`/`alive()`, which deliberately treat a
    zombie ('Z') the same as "not running" — the correct behaviour for
    ownership checks, since a zombie cannot be signalled either — this
    tells the two apart. A permanent zombie (a pid slot nothing ever
    calls waitpid on again) is invisible to every `alive()`-based
    assertion in this file, which is exactly how the regression this
    helper exists to catch went unnoticed: `alive(pid) is False` is true
    for both a genuinely reaped pid and a zombie stuck at 'Z' forever.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    _, _, rest = stat.rpartition(")")
    fields = rest.split()
    return fields[0] if fields else None


async def wait_until(predicate, timeout=5.0):
    """Poll `predicate`, yielding to the event loop between checks.

    A plain `time.sleep()` busy-loop here would starve the loop for the
    whole call: this coroutine would never suspend, so nothing else —
    including a Supervisor reaper task polling for the child's exit —
    would get a turn to run until the loop regained control on our own
    return.
    `asyncio.sleep` hands control back each iteration the same way any
    other await does, so a service's exit code can actually arrive.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.05)
    return False


def test_start_records_the_process_and_writes_a_log(eyeball_dir):
    service = svc(start="echo hello-from-service; sleep 30")

    async def go(s):
        await s.start(service)
        assert s.owned("web") is not None
        assert await wait_until(lambda: "hello-from-service" in s.tail("web"))
        pid = s.owned("web").pid
        # Read the state file while the service is still running rather
        # than after the test returns: stop() forgets the service, and
        # the whole point here is to check what start() wrote to disk.
        state = json.loads((eyeball_dir / sup.STATE_FILENAME).read_text())
        await s.stop("web")
        return pid, state

    pid, state = drive(eyeball_dir, go)

    assert state["web"]["pid"] == pid
    assert state["web"]["command"] == service.start[-1].cmd
    assert not alive(pid)


def test_the_command_runs_in_the_configured_cwd(eyeball_dir):
    workdir = eyeball_dir.parent / "apps" / "web"
    workdir.mkdir(parents=True)
    service = svc(start="pwd; sleep 30", cwd="apps/web")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: str(workdir.resolve()) in s.tail("web"))
        await s.stop("web")

    drive(eyeball_dir, go)


def test_starting_twice_does_not_spawn_twice(eyeball_dir):
    service = svc()

    async def go(s):
        await s.start(service)
        first = s.owned("web").pid
        await s.start(service)
        second = s.owned("web").pid
        await s.stop("web")
        return first, second

    first, second = drive(eyeball_dir, go)

    assert first == second


def test_stop_kills_the_whole_process_group(eyeball_dir):
    marker = eyeball_dir.parent / "grandchild.pid"
    service = svc(start=f"sleep 60 & echo $! > {marker}; sleep 60")

    async def go(s):
        await s.start(service)
        leader = s.owned("web").pid
        assert await wait_until(marker.exists)
        grandchild = int(marker.read_text().strip())
        await s.stop("web")
        return leader, grandchild

    leader, grandchild = drive(eyeball_dir, go)

    assert not alive(leader)
    assert not alive(grandchild), "the grandchild outlived its group"


def test_stop_forgets_the_service_so_it_reads_as_down_not_crashed(eyeball_dir):
    service = svc()

    async def go(s):
        await s.start(service)
        await s.stop("web")
        return s.record("web"), s.exit_code("web")

    record, code = drive(eyeball_dir, go)

    assert record is None
    assert code is None


def test_a_service_that_dies_on_its_own_keeps_its_exit_code(eyeball_dir):
    service = svc(start="exit 3")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)
        return s.exit_code("web"), s.record("web") is not None

    code, still_recorded = drive(eyeball_dir, go)

    assert code == 3
    assert still_recorded, "the record must survive so the strip can say 'exited'"


def test_the_tail_is_bounded(eyeball_dir):
    service = svc(start="seq 1 500")

    async def go(s):
        await s.start(service)
        # Not "500" in s.tail(...): the start banner echoes the command
        # itself ("=== eyeball start ...: seq 1 500 ==="), so that
        # substring is already present before the process has produced
        # any output at all. Waiting on the exit code is what actually
        # means "seq is done and every line landed in the log".
        assert await wait_until(lambda: s.exit_code("web") is not None)
        return s.tail("web", lines=5)

    tail = drive(eyeball_dir, go)

    assert tail.strip().splitlines()[-1] == "500"
    assert len(tail.strip().splitlines()) == 5


def test_process_signature_is_none_for_a_pid_that_is_not_running():
    assert sup.process_signature(999_999_999) is None


def test_process_signature_does_not_shell_out_when_proc_is_present(monkeypatch):
    """A missing pid under a present /proc must resolve straight to
    None, never falling through to the `ps` fallback — that fallback
    forks a synchronous subprocess with a 2-second timeout, and exists
    only for platforms that have no /proc at all.
    """
    if not sup._HAS_PROC:
        pytest.skip("this platform has no /proc to test against")

    def boom(pid):
        raise AssertionError("should not shell out to ps when /proc exists")

    monkeypatch.setattr(sup, "_signature_via_ps", boom)

    assert sup.process_signature(999_999_999) is None


def test_process_signature_differs_between_two_processes(eyeball_dir):
    """The start-time field must actually distinguish processes.

    A mutation that reads the wrong /proc field (e.g. the always-zero
    `itrealvalue` instead of `starttime`) would make every process's
    signature the same constant, and this is the test that catches it —
    the only other coverage of process_signature uses a pid that does
    not exist at all, which never reaches this arithmetic.
    """
    a = svc(name="a")
    b = svc(name="b")

    async def go(s):
        await s.start(a)
        sig_a = s.owned("a").signature
        # A real gap between the two starts, not just program order: two
        # processes started back to back could otherwise land in the
        # same clock tick and coincidentally share a signature even with
        # correct arithmetic.
        await asyncio.sleep(0.5)
        await s.start(b)
        sig_b = s.owned("b").signature
        await s.stop("a")
        await s.stop("b")
        return sig_a, sig_b

    sig_a, sig_b = drive(eyeball_dir, go)

    assert sig_a
    assert sig_b
    assert sig_a != sig_b


def test_stop_sends_no_signal_when_the_signature_no_longer_matches(eyeball_dir):
    """A pid alone is not an identity. If the state file's recorded
    signature does not match what is currently running under that pid —
    as it would not after the kernel recycles the pid — stop() must
    never signal it. This is the entire reason `signature` exists.
    """
    decoy = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        state = {
            "web": {
                "name": "web",
                "pid": decoy.pid,
                "pgid": decoy.pid,
                "started_at": "2020-01-01T00:00:00+00:00",
                "signature": "not-the-real-signature",
                "command": "sleep 30",
            }
        }
        (eyeball_dir / sup.STATE_FILENAME).write_text(json.dumps(state))

        async def go(s):
            assert s.owned("web") is None  # signature mismatch: not ours
            await s.stop("web")

        drive(eyeball_dir, go)

        assert alive(decoy.pid), "stop() signalled a process it never verified it owned"
    finally:
        decoy.terminate()
        decoy.wait(timeout=5)


def test_stop_settles_a_reaper_for_a_service_that_died_moments_before(eyeball_dir):
    """If the process exits a moment before stop() is called, owned()
    already reads as gone — a zombie's signature is None — but the
    reaper for it may not have run yet. stop() must drain that reaper
    itself, or it writes an exit code, out of nowhere, onto a service
    the human was already told is stopped.
    """
    service = svc(start="exit 7")

    async def go(s):
        await s.start(service)
        # record(), not owned(): "exit 7" can die before start() even
        # returns, and owned() already reads a zombie as gone.
        pid = s.record("web").pid

        # Confirm the child has actually died at the OS level via a
        # blocking, non-yielding wait — never `await asyncio.sleep()`
        # here, which would let the pending reaper run first and defeat
        # the point: this test exists to prove stop() is safe even when
        # it is not the reaper that notices the exit first.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if sup.process_signature(pid) is None:
                break
            time.sleep(0.01)
        else:
            pytest.fail("service never exited")

        assert s.exit_code("web") is None  # the reaper has not run yet

        await s.stop("web")
        await asyncio.sleep(0.3)  # let a wrongly-surviving reaper run
        return s.record("web"), s.exit_code("web")

    record, code = drive(eyeball_dir, go)

    assert record is None
    assert code is None


def test_settling_a_reaper_that_never_got_a_turn_still_reaps_the_zombie(eyeball_dir):
    """Regression: `_settle_reaper` used to decide whether a reaper was
    safe to cancel by reading `proc.returncode`, a cached attribute only
    `_reap`'s own `poll()`/`wait()` calls ever write. If the reaper task
    had not yet had a single turn on the event loop — reachable exactly
    as in `test_stop_settles_a_reaper_for_a_service_that_died_moments_before`
    above, a command that dies before anything yields back to the loop —
    that read was stale, so the process looked "still running" even
    though it had already exited. `_settle_reaper` would then cancel the
    only task that would ever have polled it and park it in
    `_left_running`, which holds a permanent strong reference: nothing
    ever calls `waitpid` on that pid again for the rest of this
    Supervisor's life, leaving a genuine, permanent zombie — not the
    bounded, eventually-collected kind.

    Both `alive()` and `process_signature()` are the wrong tool to catch
    this: they treat a zombie exactly the same as a fully reaped pid by
    design (see `process_signature`'s own docstring), which is exactly
    why this went unnoticed by every other test in the file. `_stat_state`
    tells the two apart directly from `/proc/<pid>/stat`'s raw state
    character.
    """
    service = svc(start="exit 7")

    async def go(s):
        await s.start(service)
        pid = s.record("web").pid

        # Same non-yielding busy-wait as the reaper-race test above:
        # confirm the child is a zombie at the OS level — not merely
        # "process_signature says gone", which a zombie already satisfies
        # — before `_reap`'s task has ever had a turn to poll() it.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if _stat_state(pid) == "Z":
                break
            time.sleep(0.01)
        else:
            pytest.fail("service never became a zombie")

        await s.stop("web")
        return pid

    pid = drive(eyeball_dir, go)

    assert _stat_state(pid) is None, (
        f"pid {pid} is still visible in /proc after stop() — a permanent "
        "zombie, not a process actually reaped"
    )


def test_starting_again_after_an_unreaped_exit_does_not_orphan_the_new_process(
    eyeball_dir,
):
    """A previous process under this name may have exited with its
    reaper not yet run when start() is called again. If start() does not
    drain that reaper first, it eventually writes the OLD exit code onto
    the NEW, live process — owned() then reads as "exited" and stop()
    short-circuits without ever signalling the process actually holding
    the port.
    """
    dying = svc(start="exit 5")

    async def go(s):
        await s.start(dying)
        # record(), not owned(): "exit 5" can die before start() even
        # returns, and owned() already reads a zombie as gone — the pid
        # is still right there in what was recorded regardless.
        old_pid = s.record("web").pid

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if sup.process_signature(old_pid) is None:
                break
            time.sleep(0.01)
        else:
            pytest.fail("service never exited")
        assert s.exit_code("web") is None  # the reaper has not run yet

        long_lived = svc()
        await s.start(long_lived)
        new_pid = s.owned("web").pid

        # Give the stale reaper every opportunity to run and corrupt
        # bookkeeping for the new process before we rely on it.
        await asyncio.sleep(0.3)

        owned_after = s.owned("web")
        code_after = s.exit_code("web")

        await s.stop("web")
        return new_pid, owned_after, code_after

    new_pid, owned_after, code_after = drive(eyeball_dir, go)

    assert owned_after is not None
    assert owned_after.pid == new_pid
    assert code_after is None
    assert not alive(new_pid), "stop() must still be able to kill the freshly started process"


def test_tail_clamps_to_the_configured_bounds(eyeball_dir):
    """`lines` is clamped, not trusted: a value above MAX_TAIL_LINES must
    not read more than that, and the default must be DEFAULT_TAIL_LINES
    when the caller does not ask for anything specific.
    """
    service = svc(start="seq 1 3000")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)
        return s.tail("web", lines=sup.MAX_TAIL_LINES + 500), s.tail("web")

    clamped, default = drive(eyeball_dir, go)

    assert len(clamped.strip().splitlines()) == sup.MAX_TAIL_LINES
    assert clamped.strip().splitlines()[-1] == "3000"
    assert len(default.strip().splitlines()) == sup.DEFAULT_TAIL_LINES
    assert default.strip().splitlines()[-1] == "3000"


def test_aclose_leaves_a_still_running_service_running_without_warning(eyeball_dir):
    """The one path aclose() exists for: eyeball serve quits while a
    service the human never stopped is still up. That must not raise a
    ResourceWarning (which `filterwarnings = ["error::ResourceWarning"]`
    turns into a suite failure the moment the last reference to the
    `Popen` is dropped) and must not kill the process either — either
    one would defeat "detached".
    """
    service = svc()

    def start_then_close():
        # A local Supervisor, not `drive()`'s: this test needs `s` to
        # actually go out of scope here, inside this helper, the way
        # `eyeball serve` would drop it on the way out — not stay alive
        # for the rest of the test, which would keep `proc` referenced
        # regardless of whether the fix under test works.
        s = sup.Supervisor(eyeball_dir)

        async def body():
            await s.start(service)
            pid = s.owned("web").pid
            await s.aclose()
            return pid

        return asyncio.run(body())

    pid = start_then_close()

    assert alive(pid), "aclose() must not stop a service nobody asked to stop"

    def stop_via_a_fresh_supervisor():
        # Clean up for real, the way an eyeball restart would: a fresh
        # Supervisor re-adopts the still-running process via the state
        # file and signature, then stops it properly.
        s2 = sup.Supervisor(eyeball_dir)

        async def body():
            assert s2.owned("web") is not None, "the record must survive for re-adoption"
            await s2.stop("web")
            await s2.aclose()

        asyncio.run(body())

    stop_via_a_fresh_supervisor()

    assert not alive(pid)


def test_stop_returns_promptly_when_the_signature_does_not_match_a_live_child(
    eyeball_dir, monkeypatch
):
    """A signature that never matches — as if the lookup start() itself
    used to record it had failed, and the `or ""` in start() stored an
    empty string — must not turn stop() into an unbounded wait. owned()
    correctly refuses to touch a process it cannot verify; _settle_reaper
    must not then hang awaiting that very process's own reaper just to
    find out whether it is safe to leave alone.
    """
    service = svc()
    real_signature = sup.process_signature

    def broken_once(pid):
        # Only the recording at start() time is corrupted — restore the
        # real lookup immediately, so everything stop() itself checks
        # afterward (e.g. via owned()) reflects the process's true,
        # ordinary signature. That the two never match is the point.
        monkeypatch.setattr(sup, "process_signature", real_signature)
        return None

    async def go(s):
        monkeypatch.setattr(sup, "process_signature", broken_once)
        await s.start(service)
        assert s.owned("web") is None  # the recorded signature is ""

        pid = s.record("web").pid
        assert alive(pid)  # the child really is running

        # A hard backstop against a true hang, but the real assertion is
        # on elapsed time below: wait_for's own cancel-on-timeout can
        # mask a swallowed CancelledError as "returned normally" rather
        # than raising TimeoutError (that masking is exactly what the
        # pre-fix bug did to the reviewer's own repro — "stop() returned
        # normally after 3 seconds" — so a bare wait_for here would not
        # actually distinguish fixed from broken).
        started = time.monotonic()
        await asyncio.wait_for(s.stop("web"), timeout=10.0)
        elapsed = time.monotonic() - started

        assert elapsed < 1.0, (
            f"stop() took {elapsed:.2f}s — it must not await a live process's "
            "own reaper just to decide it cannot verify ownership"
        )
        assert alive(pid), "stop() must not signal a process it could not verify it owned"
        return pid

    pid = drive(eyeball_dir, go)

    # eyeball has genuinely lost track of this process now (the state
    # record is gone — stop()'s "not verified" branch forgets it same as
    # any other). Clean it up directly rather than leaving a 30-second
    # sleep attached to the test session.
    os.killpg(pid, signal.SIGKILL)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and alive(pid):
        time.sleep(0.02)
    assert not alive(pid)


def test_a_cancelled_stop_propagates_the_cancellation(eyeball_dir):
    """A caller that cancels stop() — a request timeout, or eyeball's own
    shutdown racing an in-flight call — must see that cancellation, not
    have stop() swallow it and return as if nothing happened. That was
    the second half of the hang bug: _settle_reaper used to catch *any*
    CancelledError seen while awaiting a reaper, including one that
    actually belonged to the caller being cancelled out from under it,
    not one it raised by cancelling the reaper itself.

    The reaper here is a stand-in, not a real subprocess: this targets
    _settle_reaper's plain, unguarded `await reaper` specifically (the
    branch for a process already known to have exited), and landing a
    cancellation inside that exact await via real process timing would
    be too narrow a window to hit reliably without flakiness.
    """

    async def go(s):
        class _AlreadyExited:
            returncode = 0

            def poll(self):
                # Real Popen.poll() returns the cached returncode once
                # known, same as here — _settle_reaper now reads poll(),
                # not the bare attribute, so the stand-in must answer it.
                return self.returncode

        s._procs["web"] = _AlreadyExited()
        s._reapers["web"] = asyncio.ensure_future(asyncio.sleep(10))

        task = asyncio.ensure_future(s.stop("web"))
        await asyncio.sleep(0.01)  # let stop() reach _settle_reaper's await
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    drive(eyeball_dir, go)


def test_a_fresh_supervisor_readopts_a_running_service(eyeball_dir):
    service = svc(start="sleep 60")

    async def start_it(s):
        await s.start(service)
        return s.owned("web").pid

    pid = drive(eyeball_dir, start_it)

    # A second Supervisor over the same directory is what an eyeball
    # restart looks like: same state file, no Process objects at all.
    fresh = sup.Supervisor(eyeball_dir)
    assert fresh.adopt() == ["web"]
    assert fresh.owned("web") is not None
    assert fresh.owned("web").pid == pid

    asyncio.run(fresh.stop("web"))
    assert not alive(pid)


def test_adopt_drops_a_service_whose_process_is_gone(eyeball_dir):
    service = svc(start="exit 0")

    async def start_it(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)

    drive(eyeball_dir, start_it)

    fresh = sup.Supervisor(eyeball_dir)
    assert fresh.adopt() == []
    assert fresh.record("web") is None


def test_adopt_refuses_a_recycled_pid_and_never_signals_it(eyeball_dir):
    """The failure this guard exists to prevent.

    `test_stop_sends_no_signal_when_the_signature_no_longer_matches`
    already proves stop() will not signal a stranger whose pid was
    recycled. This test's distinct value is `adopt()` itself: a fresh
    Supervisor — the shape of an `eyeball serve` restart, with no
    Process objects and no prior `owned()` check to have already
    refused the record — must DROP the stale record from the state file
    outright, not merely decline to act on it. A pid outlives the
    process that held it; if eyeball adopted a record on pid alone, a
    restart could hand the Stop button a stranger who happens to have
    inherited the pid of a long-dead dev server.
    """
    stranger = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        eyeball_dir.mkdir(parents=True, exist_ok=True)
        (eyeball_dir / sup.STATE_FILENAME).write_text(json.dumps({
            "web": {
                "name": "web",
                "pid": stranger.pid,
                "pgid": stranger.pid,
                "started_at": "2026-08-18T00:00:00+00:00",
                "signature": "not-the-signature-this-pid-has",
                "command": "npm run dev",
            }
        }))

        s = sup.Supervisor(eyeball_dir)

        assert s.adopt() == []
        assert s.owned("web") is None
        assert s.record("web") is None

        asyncio.run(s.stop("web"))
        assert stranger.poll() is None, "stop() signalled a process it did not start"
    finally:
        stranger.terminate()
        stranger.wait(timeout=5)


def test_adopt_survives_a_corrupt_state_file(eyeball_dir):
    (eyeball_dir / sup.STATE_FILENAME).write_text("{ not json")

    assert sup.Supervisor(eyeball_dir).adopt() == []


# Task 12's actual bug: `BaseSubprocessTransport.__del__` SIGKILLs the
# recorded pid at *interpreter* shutdown, not loop shutdown. Every other
# test in this file drives its Supervisor from inside this same pytest
# process, where the transport stays reachable through the test's own
# local variables (or, post-fix, is never created at all) until long after
# the test itself has returned — none of them can reach the finalizer that
# actually does the killing. Reproducing it needs a genuinely separate
# interpreter that starts a service, calls aclose(), and then RETURNS
# NORMALLY: a clean fall-off-the-end is load-bearing, because a killed
# harness process never runs `Py_FinalizeEx` at all and the test would
# pass vacuously (this is also why `_run_serve_as_subprocess_and_signal`
# in test_cli.py sends a real SIGTERM/SIGINT rather than proc.kill() to
# reproduce it end-to-end).
_ACLOSE_THEN_EXIT_HARNESS = """
import asyncio
import sys

from eyeball import supervisor as sup
from eyeball.services import Service, Step


async def main():
    supervisor = sup.Supervisor(sys.argv[1])
    service = Service(name="web", start=(Step(cmd="sleep 60"),))
    await supervisor.start(service)
    pid = supervisor.owned("web").pid
    await supervisor.aclose()
    print(pid)


asyncio.run(main())
"""


def test_a_clean_interpreter_exit_after_aclose_does_not_kill_the_service(eyeball_dir):
    """Pre-fix, this fails: the harness's own interpreter shutdown SIGKILLs
    the pid it just recorded, so `process_signature` no longer matches the
    signature `start()` wrote down and `adopt()` correctly — but
    unhelpfully — drops it.

    The assertion that matters is on the signature, read from the RECORDED
    pid in the state file the harness wrote, not on "something still
    answers" or "a descendant survived": the grandchild (the real `sleep
    60`, if `/bin/sh` were bash and execed into it) always survives here
    since `/bin/sh` on this machine is dash and forks — asserting that
    would be exactly the false comfort this bug produces. The leader pid
    eyeball actually tracks is what must still be alive.
    """
    result = subprocess.run(
        [sys.executable, "-c", _ACLOSE_THEN_EXIT_HARNESS, str(eyeball_dir)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr

    record = sup.Supervisor(eyeball_dir).record("web")
    assert record is not None, "start() must have recorded the service before aclose()"

    try:
        assert sup.process_signature(record.pid) == record.signature, (
            "the harness's own clean interpreter exit killed the recorded "
            f"pid {record.pid} — BaseSubprocessTransport.__del__ struck again"
        )

        fresh = sup.Supervisor(eyeball_dir)
        assert fresh.adopt() == ["web"]
        assert fresh.owned("web") is not None
        assert fresh.owned("web").pid == record.pid

        asyncio.run(fresh.stop("web"))
        assert not alive(record.pid)
    finally:
        try:
            os.killpg(record.pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass


import http.server
import threading


class _Answering(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(500)  # a 500 still means "the server is there"
        self.end_headers()

    def log_message(self, *_):
        pass


@pytest.fixture
def answering_url():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Answering)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_probe_calls_any_http_answer_up_including_an_error(answering_url):
    assert asyncio.run(sup.probe(answering_url)) is True


def test_probe_calls_a_refused_connection_down():
    # Port 1 on loopback: nothing binds it, so the connection is refused
    # immediately rather than timing out.
    assert asyncio.run(sup.probe("http://127.0.0.1:1/")) is False


def test_probe_calls_a_malformed_url_down_rather_than_raising():
    # `urllib.request.Request(url, ...)` itself raises ValueError for a
    # string with no recognizable scheme — a nonsense `url` field an agent
    # could write into services.json, with nothing upstream validating it
    # as a URL. That construction happens before the request is ever sent,
    # so it must be guarded the same as a connection failure: unreachable
    # is unreachable, not an exception the caller has to survive.
    assert asyncio.run(sup.probe("not a url")) is False


def test_a_service_with_no_url_is_up_as_soon_as_it_is_running(eyeball_dir):
    service = svc(name="worker")

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        pid = s.owned("worker").pid
        # Stop it here, inside the loop that started it: killing the pid
        # after drive() returns would land after aclose() has already
        # closed the loop, and this project's warning filters turn that
        # into a failure rather than a warning.
        await s.stop("worker")
        return row, pid

    row, pid = drive(eyeball_dir, go)

    assert row["state"] == "up"
    assert row["ours"] is True
    assert row["pid"] == pid


def test_a_running_service_whose_url_is_silent_is_starting(eyeball_dir):
    service = svc(url="http://127.0.0.1:1/")

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        await s.stop("web")
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "starting"
    assert row["ours"] is True


def test_an_undeclared_service_that_was_never_started_is_down(eyeball_dir):
    service = svc(url="http://127.0.0.1:1/")

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "down"
    assert row["ours"] is False
    assert row["pid"] is None


def test_a_service_that_died_reports_exited_with_its_code(eyeball_dir):
    service = svc(start="exit 7")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "exited"
    assert row["exit_code"] == 7
    assert row["ours"] is False


def test_the_probe_outranks_the_process(eyeball_dir, answering_url):
    """Something else is holding the port. The page is there to look at."""
    service = svc(start="exit 1", url=answering_url)

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "up"
    assert row["ours"] is False, "we do not own whatever is answering"
    assert row["exit_code"] == 1, "the code stays visible alongside the probe"


def test_the_health_beat_is_probed_instead_of_the_url(eyeball_dir, answering_url):
    """A silent page url does not matter when the health beat answers."""
    service = svc(url="http://127.0.0.1:1/", health_beat=answering_url)

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "up"
    assert row["url"] == "http://127.0.0.1:1/", "the link still opens the page"


def test_a_silent_health_beat_holds_a_running_service_at_starting(eyeball_dir, answering_url):
    service = svc(url=answering_url, health_beat="http://127.0.0.1:1/")

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        await s.stop("web")
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "starting"


def test_status_reports_the_absolute_working_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    service = svc(cwd="apps/web")

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["cwd_abs"] == str((eyeball_dir.parent / "apps" / "web").resolve())
    # Each step in the row carries its own absolute cwd, computed here
    # rather than left for the dashboard to re-derive from step_cwd's
    # inheritance rule.
    assert [step["cmd"] for step in row["start"]] == ["sleep 30"]
    assert row["start"][0]["cwd_abs"] == str(
        (eyeball_dir.parent / "apps" / "web").resolve()
    )


def test_the_fingerprint_ignores_the_uptime_but_not_the_state():
    a = [{"name": "web", "state": "up", "ours": True, "exit_code": None,
          "pid": 1, "started_at": "2026-08-18T00:00:00+00:00",
          "phase": None, "step": None, "failure": None}]
    b = [{"name": "web", "state": "up", "ours": True, "exit_code": None,
          "pid": 2, "started_at": "2026-08-18T09:00:00+00:00",
          "phase": None, "step": None, "failure": None}]
    c = [{"name": "web", "state": "down", "ours": False, "exit_code": None,
          "pid": None, "started_at": None,
          "phase": None, "step": None, "failure": None}]

    assert sup.fingerprint(a) == sup.fingerprint(b)
    assert sup.fingerprint(a) != sup.fingerprint(c)


def test_setup_steps_run_in_order_before_the_last_one(eyeball_dir):
    order = eyeball_dir.parent / "order.txt"
    service = Service(name="web", start=(
        Step(cmd=f"echo one >> {order}"),
        Step(cmd=f"echo two >> {order}"),
        Step(cmd=f"echo three >> {order}; sleep 30"),
    ))

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: order.exists() and
                                len(order.read_text().split()) == 3)
        result = order.read_text().split()
        await s.stop("web")
        return result

    assert drive(eyeball_dir, go) == ["one", "two", "three"]


def test_a_failing_setup_step_aborts_the_sequence(eyeball_dir):
    """Step 3 must never run. Asserted with a file it would have created,
    not by reading internal state."""
    never = eyeball_dir.parent / "never.txt"
    service = Service(name="web", start=(
        Step(cmd="true"),
        Step(cmd="exit 4"),
        Step(cmd=f"touch {never}; sleep 30"),
    ))

    async def go(s):
        await s.start(service)
        return s.owned("web")

    owned = drive(eyeball_dir, go)

    assert owned is None, "nothing should be owned when the sequence aborted"
    assert not never.exists(), "the step after the failure ran anyway"


def test_an_aborted_sequence_says_so_in_the_log(eyeball_dir):
    service = Service(name="web", start=(
        Step(cmd="true"),
        Step(cmd="exit 4"),
        Step(cmd="sleep 30"),
    ))

    async def go(s):
        await s.start(service)
        return s.tail("web")

    log = drive(eyeball_dir, go)

    # Not just "step 2" and "4": the pre-spawn banner for step 2 already
    # contains both ("=== eyeball start step 2/3 ...: exit 4 ===") before
    # its outcome is even known, so those two substrings alone are true
    # whether or not the abort actually fires. The abort message itself,
    # and the absence of the final step's own banner, are what only the
    # abort path produces.
    assert "aborted at step 2/3" in log
    assert "4" in log
    assert "step 3/3" not in log, "the sequence kept going past the failure"


def test_the_last_step_is_the_one_eyeball_owns(eyeball_dir):
    service = Service(name="web", start=(Step(cmd="true"), Step(cmd="sleep 30")))

    async def go(s):
        await s.start(service)
        record = s.record("web")
        await s.stop("web")
        return record

    record = drive(eyeball_dir, go)

    assert record is not None
    assert record.command == "sleep 30"


def test_a_step_runs_in_its_own_directory(eyeball_dir):
    workdir = eyeball_dir.parent / "infra"
    workdir.mkdir()
    service = Service(
        name="web",
        start=(Step(cmd="pwd", cwd="infra"), Step(cmd="sleep 30")),
    )

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: str(workdir.resolve()) in s.tail("web"))
        await s.stop("web")

    drive(eyeball_dir, go)


def test_a_running_sequence_reports_which_step_it_is_on(eyeball_dir):
    service = Service(name="web", start=(
        Step(cmd="sleep 1.5"), Step(cmd="sleep 30"),
    ))

    async def go(s):
        task = asyncio.create_task(s.start(service))
        assert await wait_until(lambda: s.progress("web") is not None)
        seen = s.progress("web")
        [row] = await s.status([service])
        await task
        await s.stop("web")
        return seen, row

    seen, row = drive(eyeball_dir, go)

    assert (seen.index, seen.total) == (1, 2)
    assert seen.cmd == "sleep 1.5"
    assert row["state"] == "starting", "a sequence in flight is starting, not down"
    assert row["phase"] == "start"
    assert row["step"] == {"index": 1, "total": 2, "cmd": "sleep 1.5"}


def test_a_failed_step_is_recorded_with_its_index_and_code(eyeball_dir):
    # The failing step must NOT be the last one: the last step of a
    # sequence is spawned unwaited (see start()'s docstring), so a
    # failure planted there would never be observed by the setup loop
    # this test means to exercise. A trailing step that would prove the
    # abort worked ("sleep 30" never runs) keeps this honest the same
    # way test_a_failing_setup_step_aborts_the_sequence does.
    service = Service(name="web", start=(
        Step(cmd="true"), Step(cmd="exit 4"), Step(cmd="sleep 30"),
    ))

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "exited"
    assert row["failure"] == {
        "phase": "start", "index": 2, "cmd": "exit 4", "exit_code": 4,
        # None: a step reported its own answer, so nothing about this
        # failure happened outside the step loop.
        "error": None,
    }
    assert row["phase"] is None
    assert row["step"] is None


def test_a_timed_out_step_is_recorded_with_no_exit_code(eyeball_dir):
    # Same reason as above: a timeout on the LAST step is never enforced
    # (start()'s docstring: "a timeout only means something for a step
    # this method waits on, and this one it never does"), and a lone
    # `sleep 30` promoted to "final" would also leak as an unstopped
    # process for the rest of the test run. A trailing step makes the
    # timeout step a setup step, which is awaited and killed on overrun.
    service = Service(name="web", start=(
        Step(cmd="sleep 30", timeout=1), Step(cmd="sleep 30"),
    ))

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["failure"]["exit_code"] is None
    assert row["failure"]["index"] == 1


def test_a_last_step_that_exits_zero_is_starting_not_exited(eyeball_dir):
    """`docker compose up -d` returns. That is success, not a crash."""
    service = Service(name="web", start=(Step(cmd="true"),),
                      url="http://127.0.0.1:1/")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") == 0)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "starting"
    assert row["ours"] is False


def test_a_last_step_that_exits_zero_becomes_up_once_something_answers(
    eyeball_dir, answering_url
):
    service = Service(name="web", start=(Step(cmd="true"),), url=answering_url)

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") == 0)
        [row] = await s.status([service])
        return row

    assert drive(eyeball_dir, go)["state"] == "up"


def test_a_failure_is_cleared_by_the_next_start(eyeball_dir):
    failing = Service(name="web", start=(Step(cmd="exit 4"), Step(cmd="sleep 30")))
    working = Service(name="web", start=(Step(cmd="sleep 30"),))

    async def go(s):
        await s.start(failing)
        assert s.failure("web") is not None
        await s.start(working)
        after = s.failure("web")
        await s.stop("web")
        return after

    assert drive(eyeball_dir, go) is None


def test_the_fingerprint_moves_on_progress_and_failure():
    idle = [{"name": "web", "state": "down", "ours": False, "exit_code": None,
             "phase": None, "step": None, "failure": None}]
    running = [{"name": "web", "state": "starting", "ours": False, "exit_code": None,
                "phase": "start", "step": {"index": 1, "total": 2, "cmd": "a"},
                "failure": None}]
    later = [{"name": "web", "state": "starting", "ours": False, "exit_code": None,
              "phase": "start", "step": {"index": 2, "total": 2, "cmd": "b"},
              "failure": None}]
    # Differs from `later` in nothing but `failure`, so this is the only
    # pair in this test that can catch fingerprint() dropping the
    # failure's exit_code from the token — every other pair here also
    # differs in `step`, which would mask that regression on its own.
    failed = [{"name": "web", "state": "starting", "ours": False, "exit_code": None,
               "phase": "start", "step": {"index": 2, "total": 2, "cmd": "b"},
               "failure": {"phase": "start", "index": 2, "cmd": "b", "exit_code": 4}}]

    assert sup.fingerprint(idle) != sup.fingerprint(running)
    assert sup.fingerprint(running) != sup.fingerprint(later)
    assert sup.fingerprint(later) != sup.fingerprint(failed)


def test_stop_runs_the_declared_steps_in_order(eyeball_dir):
    order = eyeball_dir.parent / "stop-order.txt"
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"),),
        stop=(Step(cmd=f"echo first >> {order}"), Step(cmd=f"echo second >> {order}")),
    )

    async def go(s):
        await s.start(service)
        await s.stop("web", service)
        return order.read_text().split()

    assert drive(eyeball_dir, go) == ["first", "second"]


def test_a_failing_stop_step_does_not_abort_the_rest(eyeball_dir):
    """A later step may still get the service down. That is the point."""
    marker = eyeball_dir.parent / "second.txt"
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"),),
        stop=(Step(cmd="exit 9"), Step(cmd=f"touch {marker}")),
    )

    async def go(s):
        await s.start(service)
        await s.stop("web", service)
        return s.failure("web")

    failure = drive(eyeball_dir, go)

    assert marker.exists(), "a failing stop step stopped the sequence"
    assert failure.phase == "stop"
    assert failure.index == 1
    assert failure.exit_code == 9


def test_stop_escalates_to_the_group_kill_when_we_own_a_live_pid(eyeball_dir):
    service = Service(
        name="web",
        start=(Step(cmd="sleep 60"),),
        stop=(Step(cmd="true"),),   # declares a stop that does nothing
    )

    async def go(s):
        await s.start(service)
        pid = s.owned("web").pid
        await s.stop("web", service)
        return pid

    pid = drive(eyeball_dir, go)

    assert not alive(pid), "a stop command that did nothing was not escalated"


def test_stop_signals_nothing_when_we_own_nothing(eyeball_dir):
    """The rule this design rests on: no pid, no signal, ever.

    The decoy's own pid and pgid are written into the state file, the
    same way `test_stop_sends_no_signal_when_the_signature_no_longer_matches`
    plants its decoy — so it is the exact thing `stop()` would signal if
    the ownership check were weakened from `owned()` (verifies the
    signature) down to `record()` (trusts the file on disk). An unrelated
    stranger process, reachable by no code path `stop()` could take,
    would "survive" identically whether that check holds or is deleted —
    which proves nothing. This one is genuinely at risk.

    The failure assertion is the other half: it proves the stop step
    actually ran even though the service is not owned. Ownership gates
    only the group-kill escalation — moving the stop-steps block to run
    after that gate (so it never fires for a service we don't own) would
    leave `s.failure("web")` as None here, which is exactly the container
    regression this task exists to prevent: `docker compose down` never
    firing.
    """
    decoy = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        state = {
            "web": {
                "name": "web",
                "pid": decoy.pid,
                "pgid": decoy.pid,
                "started_at": "2020-01-01T00:00:00+00:00",
                "signature": "not-the-real-signature",
                "command": "sleep 60",
            }
        }
        (eyeball_dir / sup.STATE_FILENAME).write_text(json.dumps(state))

        service = Service(
            name="web",
            start=(Step(cmd="sleep 30"),),
            stop=(Step(cmd="exit 9"),),       # and its stop fails
        )

        async def go(s):
            assert s.owned("web") is None  # signature mismatch: not ours
            await s.stop("web", service)
            return s.failure("web")

        failure = drive(eyeball_dir, go)

        assert alive(decoy.pid), "something was signalled with nothing owned"
        assert failure.exit_code == 9, "the stop step did not run for a service we don't own"
    finally:
        decoy.terminate()
        decoy.wait(timeout=5)


def test_stop_creates_the_logs_directory_for_a_never_started_service(eyeball_dir):
    """The exact case this feature exists for: eyeball adopting a
    container it did not launch. Its first-ever Stop must not crash just
    because `start()`'s own `logs_dir.mkdir()` never ran — there was no
    start() call to run it.
    """
    service = Service(
        name="web",
        start=(Step(cmd="true"),),
        stop=(Step(cmd="true"),),
    )

    async def go(s):
        await s.stop("web", service)  # must not raise FileNotFoundError

    drive(eyeball_dir, go)

    assert (eyeball_dir / "logs" / "web.log").exists()


def test_only_the_first_stop_failure_is_recorded(eyeball_dir):
    """Two failing stop steps: the recorded failure must be the root
    cause (the first one), not whichever ran last — a human debugging a
    stuck container needs to see step 1's exit code, not step 2's, which
    likely only failed because step 1 already left things half torn down.
    """
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"),),
        stop=(Step(cmd="exit 3"), Step(cmd="exit 4")),
    )

    async def go(s):
        await s.start(service)
        await s.stop("web", service)
        return s.failure("web")

    failure = drive(eyeball_dir, go)

    assert failure.index == 1
    assert failure.exit_code == 3


def test_stop_without_steps_still_kills_the_group(eyeball_dir):
    service = svc(start="sleep 60")

    async def go(s):
        await s.start(service)
        pid = s.owned("web").pid
        await s.stop("web", service)
        return pid

    assert not alive(drive(eyeball_dir, go))


def test_stop_interrupts_a_running_start_and_skips_the_rest(eyeball_dir):
    never = eyeball_dir.parent / "never.txt"
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"), Step(cmd=f"touch {never}; sleep 30")),
        stop=(Step(cmd=f"echo stopped >> {eyeball_dir.parent / 'stop.txt'}"),),
    )

    async def go(s):
        task = s.start_in_background(service)
        assert await wait_until(lambda: s.progress("web") is not None)
        await s.stop("web", service)
        assert task.done()
        return (eyeball_dir.parent / "stop.txt").exists()

    ran_stop = drive(eyeball_dir, go)

    assert not never.exists(), "the sequence carried on after being cancelled"
    assert ran_stop, "cancelling a start must still run the stop steps"


def test_stop_in_background_still_interrupts_an_in_flight_start(eyeball_dir):
    """`stop_in_background`'s own in-flight check (added alongside the
    orphaning fix below) is scoped to `_stop_tasks` only, not
    `_sequences`: a Stop that exists to interrupt a start genuinely in
    flight must still be able to start, since interrupting a start is
    the property Stop exists for at all. Nothing pre-populates
    `_stop_tasks` merely because a start is running, so this must not
    be blocked by a guard meant only to dedupe a second, overlapping
    Stop. The direct-call shape of this same scenario is covered by
    `test_stop_interrupts_a_running_start_and_skips_the_rest`; this is
    the same property reached through `stop_in_background` instead.
    """
    service = Service(name="web", start=(Step(cmd="sleep 30"), Step(cmd="sleep 30")))

    async def go(s):
        s.start_in_background(service)
        assert await wait_until(lambda: s.progress("web") is not None)
        task = s.stop_in_background("web", service)
        await task
        return s.owned("web")

    assert drive(eyeball_dir, go) is None


def test_a_cancelled_start_leaves_no_step_running(eyeball_dir):
    service = Service(name="web", start=(Step(cmd="sleep 60"), Step(cmd="sleep 60")))
    seen = {}

    async def go(s):
        s.start_in_background(service)
        assert await wait_until(lambda: s.progress("web") is not None)
        seen["pids"] = [p.pid for p in _running_steps(s)]
        await s.cancel_sequence("web")

    drive(eyeball_dir, go)

    assert seen["pids"], "the test never caught a running step"
    for pid in seen["pids"]:
        assert not alive(pid)


def test_a_service_reports_starting_the_moment_it_is_launched(eyeball_dir):
    """The 202 response must not say `down` for a start that is running.

    Read via `s.phase(...)` directly, with truly no `await` between the
    call and the read — routing this through `await s.status(...)` does
    NOT do that, despite reading like it on the page: `status()`'s own
    `asyncio.gather` is itself a genuine suspension point, and once it
    hands control to the loop, the loop runs the just-created background
    task to completion right there (a single-step start has no internal
    `await` of its own to stop it, and `start()` also sets this same
    phase, redundantly, moments later regardless of where
    `start_in_background` sets it) — before `status()` ever resumes. That
    masks the exact race this test exists to catch: it fails identically
    whether `start_in_background` sets the phase before creating the task
    or a mutant version sets it from inside the coroutine, because by the
    time `status()` reads anything, the task already ran far enough to
    set (and, for a single-step start, immediately clear) it itself.
    """
    service = Service(name="web", start=(Step(cmd="sleep 30"),))

    async def go(s):
        s.start_in_background(service)
        phase = s.phase("web")  # genuinely no await in between
        await s.stop("web", service)
        return phase

    assert drive(eyeball_dir, go) == "start"


def test_starting_an_already_owned_service_is_a_no_op_that_never_touches_phase(
    eyeball_dir,
):
    """This used to depend on `start()`'s own early `if self.owned(...)
    is not None: return` — the double-click-Start path its docstring
    names as the expected case — running *after* `start_in_background`
    had already set `_phase` synchronously, relying on `_finish_start`'s
    backstop to clear it again.

    `start_in_background` now checks ownership itself, before minting an
    attempt number or setting `_phase` at all, and returns `None` without
    creating a task: a 202 body must not claim `starting` for a service
    that is, factually, `up`. Testing that the phase never gets set in
    the first place, not just that something eventually clears it.
    """
    service = svc()

    async def go(s):
        await s.start(service)
        result = s.start_in_background(service)
        phase = s.phase("web")
        await s.stop("web")
        return result, phase

    result, phase = drive(eyeball_dir, go)
    assert result is None
    assert phase is None


def test_a_second_start_in_background_does_not_orphan_the_first(eyeball_dir):
    """`start_in_background` used to have no in-flight check at all: a
    second click while a multi-step sequence was still running
    overwrote `_sequences[name]` with a new task, orphaning the first
    one. The first task's subprocess kept right on running, but
    `cancel_sequence`/`stop()` could only ever find the second
    (freshly created, not-yet-started) one -- so cancelling it was
    instant, and then `stop()` blocked on the per-name lock the
    orphaned first task still held, for as long as its own sequence
    took to run on its own. That defeats "Stop can interrupt a start",
    the property task 5 exists for.

    Reachable as the ordinary case, not an edge case, once /start
    answers 202 immediately: the strip's own busy guard clears the
    moment that response lands, long before the sequence it launched
    has actually finished, so two or three clicks before the first
    settles is normal rather than exotic.
    """
    service = Service(name="web", start=(Step(cmd="sleep 5"), Step(cmd="sleep 30")))

    async def go(s):
        first = s.start_in_background(service)
        second = s.start_in_background(service)
        assert second is first, "a second click must not create a new task"
        assert s._sequences["web"] is first, "the first task must stay tracked"

        started = time.monotonic()
        await s.stop("web", service)
        return time.monotonic() - started

    elapsed = drive(eyeball_dir, go)
    assert elapsed < 2.0, (
        f"stop took {elapsed:.2f}s to interrupt an in-flight start — "
        f"the first start was orphaned and stop() blocked on its lock"
    )


def test_a_second_stop_in_background_does_not_orphan_the_first(eyeball_dir):
    """The mirror of the bug just above, on the stop side.
    `stop_in_background` had no in-flight check either, so a second
    Stop while declared stop steps were still running overwrote
    `_stop_tasks[name]`, leaving the first task's subprocess untracked —
    unreachable by `aclose()`'s own sweep (`for name in
    self._stop_tasks: ...`), which can only ever find whatever the
    *last* click registered, and by the second click's own caller, who
    would believe a fresh stop had launched when the one actually
    running was silently orphaned instead. Two Stop clicks are the
    normal case for exactly the reason two Start clicks are: the 202
    returns instantly and the button comes right back before the
    sequence it launched is done.

    Deliberately does not route this through `aclose()` cutting the
    stop short mid-step, unlike
    `test_aclose_kills_a_stop_step_still_running_in_the_background`
    (which proves a different thing — that `aclose()` itself can find a
    tracked stop task): that pattern leaves the owned process for
    `aclose()` to abandon by design, which is an honest, already-
    documented source of a delayed `ResourceWarning` at interpreter
    shutdown (`aclose()`'s own docstring), not a bug, but not this
    test's concern either. Letting the one, deduplicated task run to
    genuine completion is a stronger proof anyway: `_stop_tasks` must
    still point at something correct, not merely something structurally
    equal.
    """
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"),),
        stop=(Step(cmd="sleep 0.3"),),
    )

    async def go(s):
        await s.start(service)
        first = s.stop_in_background("web", service)
        second = s.stop_in_background("web", service)
        assert second is first, "a second click must not create a new task"
        assert s._stop_tasks["web"] is first, "the first task must stay tracked"

        assert await wait_until(lambda: s.progress("web") is not None)
        await first
        return s.owned("web")

    assert drive(eyeball_dir, go) is None, "the tracked stop task must have actually run"


def test_the_attempt_counter_never_walks_backwards(eyeball_dir):
    """Both done-callbacks' guard (task 6's follow-up fix, 19ecd3f, since
    widened to cover starts and stops with one counter) only protects a
    live attempt if the counter it reads never regresses. It used to:
    `start()`'s commit-time write was unconditional, so a task stamped
    *early* by `start_in_background`'s synchronous pre-stamp but
    committing *late* (after real `await`s inside its own sequence) could
    silently reset the counter down to its own, older number -- even after
    a second, later stamp had already moved it forward. The very next
    stamp after that then collides with the still-pending second attempt's
    number, and the guard (`_attempt.get(name) == attempt`) cannot tell
    that attempt apart from a third one that has genuinely superseded it.
    `stop_in_background`/`stop()` are the same pair of stamps on the same
    counter, so the invariant now covers both kinds.

    Reproduced directly against the counter's own two entry points
    rather than through `start_in_background`'s public in-flight guard
    (the fix directly above, for `test_a_second_start_in_background_...`):
    that guard only prevents two *background* stamps from overlapping
    through that one call, and a guard whose correctness depends on
    another guard's presence is one refactor from being wrong again --
    the counter must hold this invariant on its own regardless of what
    called it.
    """

    async def go(s):
        attempt_a = s._next_attempt("web")         # A stamped first
        attempt_b = s._next_attempt("web")         # B stamped second
        assert (attempt_a, attempt_b) == (1, 2)

        s._reaffirm_attempt("web", attempt_a)      # A commits late
        after_a = s._attempt["web"]

        attempt_c = s._next_attempt("web")         # the next click
        return attempt_b, after_a, attempt_c

    attempt_b, after_a, attempt_c = drive(eyeball_dir, go)

    assert after_a == attempt_b, "A's late commit must not walk the counter back below B's"
    assert attempt_c != attempt_b, "B and C must not collide on the same attempt number"


def test_a_start_cancelled_while_settling_a_reaper_does_not_pin_the_phase(
    eyeball_dir, monkeypatch
):
    """`await self._settle_reaper(...)` sits above `start()`'s own `try`
    — reachable in production via a restart racing a previous reaper's
    drain (that await can genuinely take up to ~0.5s, per
    `_settle_reaper`'s own docstring). A cancellation landing exactly
    there skips the `finally` that would otherwise clear the phase.

    `_settle_reaper` is stubbed to a slow coroutine so the cancellation
    is guaranteed to land in that exact window rather than depending on
    real subprocess/reaper timing to hit a ~0.5s race reliably.
    """
    service = svc()

    async def go(s):
        started = asyncio.Event()

        async def slow_settle(self, name):
            started.set()
            await asyncio.sleep(10)

        monkeypatch.setattr(sup.Supervisor, "_settle_reaper", slow_settle)
        s.start_in_background(service)
        await started.wait()
        await s.cancel_sequence("web")
        return s.phase("web")

    assert drive(eyeball_dir, go) is None


def test_stopping_a_start_that_never_got_a_turn_clears_the_phase(eyeball_dir):
    """`Task.cancel()` on a task that has not yet had its first turn on
    the event loop throws into the coroutine before it runs a single
    line — `start()`'s own `finally` never even begins to exist for such
    a task. Reachable via `start_in_background` immediately followed by
    `stop()` with no intervening await: the exact shape
    `test_a_service_reports_starting_the_moment_it_is_launched` uses to
    prove the phase gets set. This is the same shape, proving it is also
    correctly cleared once the stop cancels a start that never ran.
    """
    service = Service(name="web", start=(Step(cmd="sleep 30"),))

    async def go(s):
        s.start_in_background(service)
        await s.stop("web", service)  # no stop steps declared
        return s.phase("web")

    assert drive(eyeball_dir, go) is None


def test_a_stale_backgrounds_callback_cannot_clobber_a_concurrent_directs_phase(
    eyeball_dir,
):
    """The hazard task 6 makes reachable: `_finish_start`'s old guard was
    `_sequences[name] is task` alone, which only ever catches a *newer
    background* start superseding an older one. A direct `await
    start()` — still how every caller other than the HTTP routes starts
    a service — registers nothing in `_sequences`, so it never trips
    that guard at all.

    Once the routes moved to `start_in_background`, a stale background
    task and a live direct start for the same name can genuinely
    coexist: releasing the per-name lock a finishing background attempt
    held wakes any waiter — a concurrent direct start included — before
    that attempt's own `_finish_start` callback ever runs. Asyncio
    schedules the lock's wakeup, itself triggered inside the finishing
    task's own `finally`, strictly before the callback scheduled once
    the task is actually marked done; a small standalone check of that
    ordering (not shown here) confirms it holds for a plain
    `asyncio.Lock` too, so this is not specific to this class.

    Reproduced by driving that exact interleaving rather than hoping to
    race it: a background start whose first (setup) step fails hands the
    lock to a genuinely separate direct start for the same name — one
    whose own setup step runs long enough to hold a wide, unhurried
    window — before its own callback fires. The wait_until predicate
    below is true only once the direct start has actually committed: it
    clears the background attempt's just-recorded failure at the same
    instant it sets its own phase, so observing that also proves the
    ordering the docstring above claims, not just the final state.
    """
    stale = Service(name="web", start=(Step(cmd="false"), Step(cmd="sleep 30")))
    live = Service(name="web", start=(Step(cmd="sleep 3"), Step(cmd="sleep 30")))

    async def go(s):
        s.start_in_background(stale)
        direct = asyncio.create_task(s.start(live))
        try:
            assert await wait_until(
                lambda: s.phase("web") == "start" and s.failure("web") is None
            ), "the direct start never got a chance to commit"

            # Every chance for the stale task's own callback to run before
            # checking: this is exactly the interleaving that used to lose.
            # The live start's own first step (3s) leaves a wide margin
            # before its own `finally` would clear this legitimately,
            # well clear of this short wait.
            await asyncio.sleep(0.2)
            return s.phase("web")
        finally:
            direct.cancel()
            try:
                await direct
            except asyncio.CancelledError:
                pass

    assert drive(eyeball_dir, go) == "start"


def test_a_background_start_that_raises_records_a_visible_failure(eyeball_dir):
    """`start()` can raise before spawning anything at all — an empty
    `start` tuple (only reachable via a hand-built Service, since
    `services.load()` rejects one) hits the `ValueError` its docstring
    describes. Awaited directly, that surfaces to the caller as an
    exception; backgrounded, nothing ever awaits the task, so without
    `_finish_start` retrieving and recording it, the human would see a
    silent `down` and asyncio would only ever log "Task exception was
    never retrieved" at GC.
    """
    service = Service(name="web", start=())

    async def go(s):
        s.start_in_background(service)
        assert await wait_until(lambda: s.failure("web") is not None)
        [row] = await s.status([service])
        return s.failure("web"), row

    failure, row = drive(eyeball_dir, go)

    assert failure.phase == "start"
    assert row["state"] == "exited", "a swallowed exception must not read as a silent down"


def test_a_background_stop_that_raises_records_a_visible_failure(eyeball_dir, monkeypatch):
    """`stop_in_background`'s done-callback used to only pop `_stop_tasks`
    — an exception `stop()` itself raises (an `OSError` from
    `logs_dir.mkdir`, a spawn failure, an unguarded `killpg` error) had
    no caller left to see it: backgrounded, nothing ever awaits the
    task directly, so it would otherwise vanish into asyncio's own
    "Task exception was never retrieved" log line at GC while the human
    looks at a 202 and a strip that shows nothing wrong. Exactly the
    failure shape `_finish_start`'s own docstring argues at length the
    start side must not have — now true of the stop side too.

    Probed the way the reviewer did: `sequence.spawn` made to raise
    while running a declared stop step.
    """
    service = Service(
        name="web", start=(Step(cmd="sleep 30"),), stop=(Step(cmd="true"),)
    )

    async def go(s):
        await s.start(service)

        def boom(cmd, cwd, log_handle):
            raise OSError("spawn boom")

        monkeypatch.setattr(sup.sequence, "spawn", boom)
        s.stop_in_background("web", service)
        assert await wait_until(lambda: s.failure("web") is not None)
        failure = s.failure("web")

        # The mocked spawn means stop() raised before ever reaching its
        # kill escalation, so the owned "sleep 30" is still running.
        # Undo the mock and stop it for real so this test does not leak
        # a subprocess into aclose()'s "leave a running service running"
        # behaviour.
        monkeypatch.undo()
        await s.stop("web", service)
        return failure

    failure = drive(eyeball_dir, go)

    assert failure.phase == "stop"


def test_a_stale_stops_exception_cannot_land_on_a_later_stops_failure(
    eyeball_dir, monkeypatch
):
    """`_finish_stop`'s pop was identity-guarded against `_stop_tasks`;
    the `_failure` write, right below it, was not — on the mistaken
    claim in its own docstring that no live, differently-sourced
    attempt could still be running to clobber. False the moment two
    backgrounded stops for the same name can overlap: `stop()`'s own
    lock release wakes a second, queued attempt *before* the first's
    done-callback runs (the same lock-release-wakes-a-waiter-before-the-
    callback ordering behind the attempt-counter fix, 19ecd3f), so a
    later stop can commit — even finish successfully — before a stale
    first one's exception is ever retrieved.

    Stop-superseded-by-stop, the direction covered here, is now guarded
    by the same shared attempt counter that covers being superseded by a
    start (`test_a_stale_stops_exception_cannot_land_on_a_live_start`),
    since the later stop bumps that counter when it commits.

    `stop_in_background`'s own in-flight guard (added alongside this
    fix, `test_a_second_stop_in_background_does_not_orphan_the_first`)
    closes the specific two-`stop_in_background`-calls shape the
    reviewer reproduced this with — so this test constructs the second
    attempt one level below that guard instead, the same way
    `test_the_attempt_counter_never_walks_backwards` exercises the
    counter's own invariant beneath `start_in_background`'s guard: a
    guard whose correctness depends on another guard's presence is one
    refactor from being wrong again, and `_finish_stop` must hold this
    on its own.
    """
    stale_service = Service(
        name="web", start=(Step(cmd="sleep 30"),), stop=(Step(cmd="anything"),)
    )
    live_service = Service(name="web", start=(Step(cmd="sleep 30"),), stop=())

    async def go(s):
        await s.start(stale_service)

        def boom(cmd, cwd, log_handle):
            raise OSError("spawn boom")

        monkeypatch.setattr(sup.sequence, "spawn", boom)
        stale = s.stop_in_background("web", stale_service)

        # A later, genuinely different stop attempt for the same name —
        # registered into `_stop_tasks` directly, exactly what a second
        # `stop_in_background` call used to do before its own in-flight
        # guard existed, since testing this identity check must not
        # depend on that guard refusing to let a second one through.
        live = asyncio.create_task(s.stop("web", live_service))
        s._stop_tasks["web"] = live
        live.add_done_callback(lambda t, n="web": s._finish_stop(n, t))

        assert await wait_until(lambda: live.done())
        assert s.failure("web") is None, "the later stop succeeded"

        assert await wait_until(lambda: stale.done())
        # Whichever callback actually ran first, give the stale one
        # every remaining chance to run before reading the final state.
        await asyncio.sleep(0.1)
        return s.failure("web")

    failure = drive(eyeball_dir, go)

    assert failure is None, "a stale stop's exception must not land on a stop that succeeded"


def test_aclose_kills_a_stop_step_still_running_in_the_background(eyeball_dir):
    """`stop_in_background` tasks used to go into no dict at all — unlike
    `start_in_background`'s `_sequences` — so `aclose()` had no way to
    find one still mid-step (a declared stop step is an arbitrary
    command, same as a start step) when the Supervisor was torn down.
    Its subprocess simply outlived the loop that was supposed to own it.

    Both assertions are read immediately after `await s.aclose()`
    returns, inside the same coroutine `aclose()` ran in — not after
    `drive()`'s outer `asyncio.run()` has finished. `asyncio.run()` on
    its own way out cancels every task still pending, which would kill
    this same subprocess regardless of whether `aclose()` itself did
    anything, and reading the pid only after that outer cleanup would
    make this test pass whether or not the fix under test exists.
    """
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"),),
        stop=(Step(cmd="sleep 30"),),
    )

    async def go(s):
        await s.start(service)
        task = s.stop_in_background("web", service)
        assert await wait_until(lambda: s.progress("web") is not None)
        [proc] = _running_steps(s)
        pid = proc.pid
        await s.aclose()
        result = task.done(), pid, alive(pid)
        # aclose() cancels the in-flight stop before it ever reaches its
        # SIGTERM/SIGKILL escalation on the OWNED process (the one
        # `start()` spawned) — by design, the same contract
        # `test_aclose_leaves_a_still_running_service_running_without_warning`
        # exercises directly: aclose() must not kill a service nobody told
        # it to stop, and a stop cut off mid-flight genuinely never
        # finished stopping it. Clean up for real here, or this test
        # leaves a live `sleep 30` on the machine for the rest of its
        # natural 30 seconds.
        await s.stop("web")
        return result

    done, pid, still_alive = drive(eyeball_dir, go)

    assert done, "aclose() returned while a backgrounded stop task was still pending"
    assert not still_alive, "aclose() left a backgrounded stop's step process running"


def test_a_stale_starts_exception_cannot_land_on_a_live_stop(eyeball_dir, monkeypatch):
    """The two done-callbacks used to guard only their own kind of attempt:
    `_finish_start` against a newer *start* (an epoch counted over starts
    alone), `_finish_stop` against a newer *stop* (identity within
    `_stop_tasks`). Neither could see a live attempt of the other kind, and
    both `start()` and `stop()` clear `_failure` on the way in — so a stale
    write landed *after* the live attempt had cleared it, and was the one
    the human ended up reading.

    This is that hazard in the start-to-stop direction, driven rather than
    raced. `sequence.spawn` is made to refuse the start's own step, so the
    background start ends with an exception on its very first turn — before
    the stop, created in the same tick, has committed anything. The stop
    then commits, clears `_failure`, runs its declared step and succeeds;
    only afterwards does the dead start's callback finally run. It used to
    stamp `phase="start"` onto that finished, successful stop, leaving the
    service reading `exited` for a failure that had already been superseded
    — after the stop steps ran and worked.
    """
    service = Service(
        name="web", start=(Step(cmd="sleep 30"),), stop=(Step(cmd="true"),)
    )

    async def go(s):
        real_spawn = sup.sequence.spawn
        spawned = []

        def spawn(cmd, cwd, log_handle):
            spawned.append(cmd)
            if len(spawned) == 1:
                raise PermissionError(1, "start spawn refused")
            return real_spawn(cmd, cwd, log_handle)

        monkeypatch.setattr(sup.sequence, "spawn", spawn)
        s.start_in_background(service)
        stop_task = s.stop_in_background("web", service)
        await stop_task
        # Every remaining chance for the stale start's callback to run
        # before the state is read.
        await asyncio.sleep(0.1)
        [row] = await s.status([service])
        return s.failure("web"), row["state"], spawned

    failure, state, spawned = drive(eyeball_dir, go)

    assert spawned == ["sleep 30", "true"], "the stop step never ran"
    assert failure is None, (
        f"a dead start's exception landed on a stop that succeeded: {failure}"
    )
    assert state != "exited", "a successful stop must not read as a crash"


def test_a_stale_stops_exception_cannot_land_on_a_live_start(eyeball_dir, monkeypatch):
    """The same hazard in the stop-to-start direction, and the reason one
    counter has to cover both kinds rather than two covering one each.

    `_forget` is made to raise (a full disk in `_write_state` is the
    reachable version) so a backgrounded stop ends with an exception. A
    Start clicked while that stop is still running its step queues on the
    per-name lock; releasing that lock wakes the start *before* the stop's
    own done-callback runs, so the start commits, clears `_failure` and is
    genuinely running its first step by the time the stale exception is
    retrieved. Guarded only by identity within `_stop_tasks` — which cannot
    see a start at all — that exception used to land on the live start,
    which then spent the rest of its sequence reporting
    `failure={'phase': 'stop', ...}`: a failure line in the strip, and the
    log pane forced open, for a start that was running fine.
    """
    service = Service(
        name="web",
        start=(Step(cmd="sleep 5"), Step(cmd="sleep 30")),
        stop=(Step(cmd="sleep 0.3"),),
    )

    def full_disk(self, name):
        raise OSError(28, "No space left on device")

    async def go(s):
        monkeypatch.setattr(sup.Supervisor, "_forget", full_disk)
        stop_task = s.stop_in_background("web", service)
        assert await wait_until(lambda: s.progress("web") is not None), (
            "the stop step never started"
        )

        assert s.start_in_background(service) is not None
        assert await wait_until(lambda: stop_task.done())
        # True only once the start has actually committed and reached its
        # own first step, which is the whole window this test is about.
        assert await wait_until(
            lambda: (p := s.progress("web")) is not None and p.cmd == "sleep 5"
        ), "the start never got the lock the stop was holding"
        await asyncio.sleep(0.1)  # every chance for the stale callback

        [row] = await s.status([service])
        failure = s.failure("web")
        await s.cancel_sequence("web")
        return failure, row["failure"]

    failure, row_failure = drive(eyeball_dir, go)

    assert failure is None, (
        f"a dead stop's exception landed on a live start: {failure}"
    )
    assert row_failure is None, "the strip would render that as a failure line"


def test_a_sequence_that_raises_is_recorded_as_itself_not_as_a_step(eyeball_dir):
    """A raise outside the step loop has no step to name and no exit code.

    It used to be recorded as `index=0, exit_code=None` with the exception
    text hidden in `cmd` — but `exit_code is None` is documented, in both
    this module and the dashboard's own types, to mean "killed at its
    timeout", so the strip rendered a `PermissionError` as `step 0 of 3
    timed out`: a step number that does not exist, a cause that is wrong,
    and the one piece of evidence that existed shown nowhere at all.
    `error` says which shape this is, and carries the text as far as the
    row the strip renders from.
    """
    service = Service(name="web", start=())

    async def go(s):
        s.start_in_background(service)
        assert await wait_until(lambda: s.failure("web") is not None)
        [row] = await s.status([service])
        return s.failure("web"), row["failure"]

    failure, row_failure = drive(eyeball_dir, go)

    assert failure.index == 0, "there is no step 0 — the sequence itself failed"
    assert failure.cmd == "", "no step ran, so no command can be named"
    assert failure.exit_code is None
    assert "ValueError" in failure.error and "no start steps" in failure.error
    assert row_failure["error"] == failure.error, (
        "the exception must reach the row the strip renders, or the human "
        "is told a step timed out and shown no reason"
    )


def test_a_start_clicked_during_a_cancel_finds_the_sequence_still_in_flight(eyeball_dir):
    """`cancel_sequence` peeks `_sequences`; it must not pop.

    Popping there and keeping the `await` passes every other test in this
    suite, and reopens the orphaned-start bug verbatim: a Start clicked
    while a cancel is in flight — the ordinary shape now that Stop is
    offered throughout a sequence and both routes answer 202 instantly —
    finds `_sequences` empty, believes nothing is running, and creates a
    second task. The first one keeps running with nothing pointing at it,
    so the next Stop cancels the wrong task and then blocks on the lock the
    orphan still holds.

    The removal is left to `_finish_start`'s own identity-guarded pop for a
    second reason: two callers cancelling the same start concurrently must
    both find the same task and both await its actual end, rather than the
    second finding nothing and returning as if there were nothing left to
    wait for.
    """
    service = Service(name="web", start=(Step(cmd="sleep 30"), Step(cmd="sleep 30")))

    async def go(s):
        first = s.start_in_background(service)
        assert await wait_until(lambda: s.progress("web") is not None)

        cancelling = asyncio.create_task(s.cancel_sequence("web"))
        # One turn is enough to run cancel_sequence up to its own `await
        # task`: the cancellation is issued, and the task it belongs to is
        # still finishing off the step it was waiting on.
        await asyncio.sleep(0)
        assert not first.done(), "the test never caught the cancel in flight"

        second = s.start_in_background(service)
        await cancelling
        return first, second

    first, second = drive(eyeball_dir, go)

    assert second is first, (
        "a Start clicked during a cancel created a second sequence task and "
        "orphaned the one being cancelled"
    )


def test_a_stop_clears_the_failure_the_previous_start_left(eyeball_dir):
    """A failure is cleared when the next sequence of ANY kind begins.

    The start half of that rule has a test of its own
    (`test_a_failure_is_cleared_by_the_next_start`); the stop half had
    none, and deleting `stop()`'s own `_failure.pop` passed the entire
    suite. What it costs: a service whose start failed, then was stopped
    successfully, keeps reading `exited` off the failure of a sequence that
    is over — `status()` resolves a start-phase failure to `exited` ahead
    of everything except the probe — and the strip goes on forcing the log
    pane open for it.
    """
    service = Service(
        name="web",
        start=(Step(cmd="false"), Step(cmd="sleep 30")),
        stop=(Step(cmd="true"),),
    )

    async def go(s):
        await s.start(service)
        assert s.failure("web") is not None, "the failing setup step was not recorded"
        await s.stop("web", service)
        [row] = await s.status([service])
        return s.failure("web"), row["state"]

    failure, state = drive(eyeball_dir, go)

    assert failure is None, "the stop that succeeded left the old verdict standing"
    assert state == "down", "a stopped service must not read as a crash"


def test_a_steps_own_directory_reaches_the_api_row(eyeball_dir):
    """`_step_row` computes each step's `cwd_abs` with `step_cwd`, not the
    service's own `resolved_cwd` — the cross-repo capability this whole
    feature exists for.

    Swapping the two passes everything else: `test_api_services.py`'s stub
    reimplements the rule rather than exercising it, `services.test.ts`
    hand-writes `cwd_abs` values, and every other supervisor test uses
    steps that declare no `cwd` of their own, for which the two functions
    agree by definition. What the swap silently deletes is the per-step
    override, so every copy button in the dashboard would paste a `cd` into
    the wrong repository.
    """
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    (eyeball_dir.parent / "infra").mkdir()
    service = Service(
        name="web",
        cwd="apps/web",
        start=(Step(cmd="docker compose up -d db", cwd="infra"),
               Step(cmd="npm run dev")),
        stop=(Step(cmd="docker compose down", cwd="infra"),),
    )

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)
    service_dir = str((eyeball_dir.parent / "apps" / "web").resolve())
    infra_dir = str((eyeball_dir.parent / "infra").resolve())

    assert row["cwd_abs"] == service_dir
    assert row["start"][0]["cwd_abs"] == infra_dir, (
        "a step's own cwd was dropped in favour of the service's"
    )
    assert row["start"][1]["cwd_abs"] == service_dir, (
        "a step that declares no cwd inherits the service's, not the repo root"
    )
    assert row["stop"][0]["cwd_abs"] == infra_dir


def test_a_deduped_stop_still_cancels_a_start_queued_behind_it(eyeball_dir):
    """A second Stop is deduped into the stop already in flight — and used
    to return before doing anything about a Start queued behind it.

    The queued start is waiting on the per-name lock the stop holds, so the
    moment the stop releases it the service comes straight back up, with
    the human's second Stop click having done nothing at all. That was
    tolerable while Stop-during-a-sequence was a rare click; it is the
    normal one now that the row offers Stop for the whole duration of a
    sequence, which is exactly when a stray Start is most likely to have
    been clicked.
    """
    service = Service(
        name="web",
        start=(Step(cmd="sleep 30"), Step(cmd="sleep 30")),
        stop=(Step(cmd="sleep 0.5"),),
    )

    async def go(s):
        s.start_in_background(service)
        assert await wait_until(lambda: s.progress("web") is not None)

        stopping = s.stop_in_background("web", service)
        # Waits out the stop's own cancel of the start, so the Start below
        # is a genuinely new sequence rather than the in-flight one handed
        # back by `start_in_background`'s own dedupe.
        assert await wait_until(lambda: s.phase("web") == "stop")

        queued = s.start_in_background(service)
        assert queued is not None, "the queued Start was never created"
        again = s.stop_in_background("web", service)
        assert again is stopping, "the second Stop must not create a second stop"

        await stopping
        # Long enough for the queued start to have taken the lock and run
        # its first step, had it survived.
        await asyncio.sleep(0.3)
        result = queued.done(), s.phase("web"), _running_steps(s), s.owned("web")
        await s.cancel_sequence("web")
        return result

    done, phase, running, owned = drive(eyeball_dir, go)

    assert done, "the queued start is still pending — the Stop never reached it"
    assert phase is None, f"a sequence is still in flight after Stop: {phase}"
    assert not running, "the queued start ran a step after the human clicked Stop"
    assert owned is None, "the service came back up after the human clicked Stop"


def test_stop_survives_a_group_it_is_not_allowed_to_signal(eyeball_dir, monkeypatch):
    """`stop()` caught only `ProcessLookupError` around its `killpg` calls,
    while `sequence.terminate_group` catches `(ProcessLookupError,
    PermissionError)` — two idioms for one job. EPERM is the reachable
    difference: a service that changed uid can no longer be signalled by
    the process that spawned it, and the error escaped `stop()` as a
    background task's exception, which then fed straight into the stale-
    failure hazard the two tests above cover.

    Both mean the same thing to this method — this pid is not something
    eyeball can act on any more — so both stop claiming it rather than
    raising.
    """
    service = svc()

    async def go(s):
        await s.start(service)
        proc = s._procs["web"]
        real_killpg = os.killpg
        signals = []

        def killpg(pgid, sig):
            signals.append(sig)
            raise PermissionError(1, "Operation not permitted")

        monkeypatch.setattr(sup.os, "killpg", killpg)
        await s.stop("web", service)  # must not raise
        result = s.owned("web") is None, signals

        # Nothing else will ever kill this child: stop() has forgotten it
        # by design, and aclose() deliberately leaves what it does not own.
        monkeypatch.undo()
        real_killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return result

    forgotten, signals = drive(eyeball_dir, go)

    assert signals == [signal.SIGTERM], "stop() never got as far as signalling"
    assert forgotten, "a pid eyeball can no longer signal must not stay claimed"
