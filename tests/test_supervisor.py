import asyncio
import json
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
