from __future__ import annotations

import asyncio
import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Ten minutes. Long enough that a slow but healthy migration or image pull
# finishes, short enough that a sequence nobody is watching does not hold a
# service's lock forever. A step may override it; the final start step is
# never subject to it, because a dev server is supposed to run forever.
DEFAULT_STEP_TIMEOUT = 600.0

KILL_GRACE_SECONDS = 5.0

_POLL_SECONDS = 0.1


@dataclass(frozen=True)
class StepOutcome:
    """How a step ended.

    `exit_code is None` exactly when we killed it rather than letting it
    finish — a timeout or a cancellation. A step we killed has no exit
    status worth reporting, and inventing one (127, -9) would read as the
    command's own answer.
    """

    exit_code: int | None
    timed_out: bool


def spawn(cmd: str, cwd: Path, log_handle) -> subprocess.Popen:
    """Start one step. Returns immediately; nothing is waited on here.

    `subprocess.Popen`, never `asyncio.create_subprocess_exec`: the asyncio
    subprocess transport's finaliser SIGKILLs a still-running child at
    interpreter teardown, which once killed services this tool had
    deliberately left running. Popen's finaliser only warns.

    `start_new_session=True` makes the child a session and process-group
    leader, so its pgid is its pid and `killpg` reaches everything it
    spawns — and reaches nothing else, which is what makes killing it safe.

    `stdin` on /dev/null because a command that tries to read a terminal it
    does not have stops on SIGTTIN and looks exactly like a hang.
    """
    return subprocess.Popen(
        ["/bin/sh", "-c", cmd],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


async def terminate_group(proc: subprocess.Popen, grace: float = KILL_GRACE_SECONDS) -> None:
    """SIGTERM the step's group, then SIGKILL what is left of it.

    The group rather than the pid: a step is `/bin/sh -c …`, and signalling
    only the shell leaves the real command running with nothing pointing at
    it. Safe here precisely because `spawn` made this process a session
    leader, so the group holds its descendants and nothing else.

    Idempotent — a step that already finished raises ProcessLookupError,
    which is the answer, not a problem.
    """
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        # `poll()` before returning, like every other exit path here.
        # ProcessLookupError means the step exited in the window between
        # the check above and this signal — a genuine race, not a rarity,
        # since the check exists precisely because steps end on their own
        # — and returning without polling drops the `Popen` with
        # `returncode is None`: an unreaped zombie, and a ResourceWarning
        # at GC that this project's filters turn into a failure of
        # whatever test happens to run next. Harmless in the
        # PermissionError case, where poll() simply finds it still
        # running.
        proc.poll()
        return

    deadline = asyncio.get_running_loop().time() + grace
    while asyncio.get_running_loop().time() < deadline:
        if proc.poll() is not None:
            break
        await asyncio.sleep(_POLL_SECONDS)

    try:
        # Unconditional: a grandchild that ignored SIGTERM keeps the group
        # alive, and it is the one still holding whatever the step opened.
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    proc.poll()  # reap, so the step never lingers as a zombie


async def wait_for(proc: subprocess.Popen, timeout: float | None) -> StepOutcome:
    """Wait for one step, killing it if it overruns or we are cancelled.

    Polling rather than `proc.wait()` in a thread: a thread blocked in
    `waitpid` cannot be cancelled, and `asyncio.run`'s executor shutdown
    would then join it — so a Stop would hang until the step finished on
    its own, which is exactly the case Stop exists for.

    On cancellation the step is killed and the CancelledError re-raised:
    swallowing it would let a cancelled sequence carry on to its next step.
    """
    loop = asyncio.get_running_loop()
    deadline = None if timeout is None else loop.time() + timeout
    try:
        while True:
            code = proc.poll()
            if code is not None:
                return StepOutcome(exit_code=code, timed_out=False)
            if deadline is not None and loop.time() >= deadline:
                await terminate_group(proc)
                return StepOutcome(exit_code=None, timed_out=True)
            await asyncio.sleep(_POLL_SECONDS)
    except asyncio.CancelledError:
        await terminate_group(proc)
        raise
