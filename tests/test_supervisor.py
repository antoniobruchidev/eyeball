import asyncio
import json
import subprocess
import time

import pytest

from eyeball import supervisor as sup
from eyeball.services import Service


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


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


async def wait_until(predicate, timeout=5.0):
    """Poll `predicate`, yielding to the event loop between checks.

    A plain `time.sleep()` busy-loop here would starve the loop for the
    whole call: this coroutine would never suspend, so nothing else —
    including a Supervisor reaper task waiting on `proc.wait()` — would
    get a turn to run until the loop regained control on our own return.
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
    service = Service(name="web", start="echo hello-from-service; sleep 30")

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
    assert state["web"]["command"] == service.start
    assert not alive(pid)


def test_the_command_runs_in_the_configured_cwd(eyeball_dir):
    workdir = eyeball_dir.parent / "apps" / "web"
    workdir.mkdir(parents=True)
    service = Service(name="web", start="pwd; sleep 30", cwd="apps/web")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: str(workdir.resolve()) in s.tail("web"))
        await s.stop("web")

    drive(eyeball_dir, go)


def test_starting_twice_does_not_spawn_twice(eyeball_dir):
    service = Service(name="web", start="sleep 30")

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
    service = Service(
        name="web",
        start=f"sleep 60 & echo $! > {marker}; sleep 60",
    )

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
    service = Service(name="web", start="sleep 30")

    async def go(s):
        await s.start(service)
        await s.stop("web")
        return s.record("web"), s.exit_code("web")

    record, code = drive(eyeball_dir, go)

    assert record is None
    assert code is None


def test_a_service_that_dies_on_its_own_keeps_its_exit_code(eyeball_dir):
    service = Service(name="web", start="exit 3")

    async def go(s):
        await s.start(service)
        assert await wait_until(lambda: s.exit_code("web") is not None)
        return s.exit_code("web"), s.record("web") is not None

    code, still_recorded = drive(eyeball_dir, go)

    assert code == 3
    assert still_recorded, "the record must survive so the strip can say 'exited'"


def test_the_tail_is_bounded(eyeball_dir):
    service = Service(name="web", start="seq 1 500")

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
    a = Service(name="a", start="sleep 30")
    b = Service(name="b", start="sleep 30")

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
    service = Service(name="web", start="exit 7")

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
    dying = Service(name="web", start="exit 5")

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

        long_lived = Service(name="web", start="sleep 30")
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
    service = Service(name="web", start="seq 1 3000")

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
    transport is dropped) and must not kill the process either — either
    one would defeat "detached".
    """
    service = Service(name="web", start="sleep 30")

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
