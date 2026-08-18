# Service Command Sequences Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a service an ordered sequence of commands rather than a single foreground process, so a container-backed or multi-step service can be started and stopped from the dashboard.

**Architecture:** `start` and `stop` become lists of `{cmd, cwd?, timeout?}` steps. A new `sequence.py` knows how to spawn and wait for one step; `supervisor.py` composes steps into a sequence, keeps ownership of the final start step when it stays alive, and records which step failed. The last start step is deliberately not waited on — that single asymmetry is what lets one model serve both `npm run dev` (stays alive, owned) and `docker compose up -d` (returns, owned by nobody, status from the probe).

**Tech Stack:** Python 3.12+, FastAPI, uvicorn, stdlib `subprocess`/`asyncio`, pytest. React 19 + TypeScript + Vite, vitest (node environment, no jsdom).

**Spec:** `docs/superpowers/specs/2026-08-18-service-command-sequences-design.md`

## Global Constraints

- Python `>=3.12`. **No new runtime dependencies** — fastapi, uvicorn, fastmcp only.
- **No new frontend dependencies.** Component tests use `renderToStaticMarkup` from `react-dom/server` in vitest's default node environment. Do not add jsdom or `@testing-library/react`.
- `pyproject.toml` escalates BOTH `ResourceWarning` and `pytest.PytestUnraisableExceptionWarning` to errors. An unreaped child, an unclosed handle, or a leaked transport **fails the suite**. Never add a warning suppression.
- Every step is spawned `/bin/sh -c <cmd>` with `cwd=` set on the child (never concatenated into the command), `stdin=DEVNULL`, output appended to the service's log, and `start_new_session=True`.
- `subprocess.Popen`, never `asyncio.create_subprocess_exec`. The asyncio transport's finaliser SIGKILLs a still-running child at interpreter teardown; that bug has already been fixed once here and must not return.
- `DEFAULT_STEP_TIMEOUT = 600.0` seconds. `KILL_GRACE_SECONDS = 5.0` (existing).
- Service `name` matches `^[A-Za-z0-9._-]{1,40}$`.
- **No request body on any service route.** The browser names a service; commands come from the file on disk.
- Docstrings explain *why*, not *what*. A docstring describing behaviour the code lacks is a defect, not a nitpick.
- Backend: `uv run pytest -q` (284 tests pass at the start of this plan). Frontend: `cd web && npm test` (47), `npx tsc -b`, `npm run lint`, `npm run build`.

## File Structure

**Created:**

| File | Responsibility |
|---|---|
| `src/eyeball/sequence.py` | Spawn one step, wait for it with a timeout, kill its group. Knows nothing about services or ownership. |
| `tests/test_sequence.py` | Real processes: exit codes, timeout, cancellation, group kill. |

**Modified:**

| File | Change |
|---|---|
| `src/eyeball/services.py` | `Step` dataclass; `start`/`stop` become tuples of steps; validation; the old-shape migration error. |
| `src/eyeball/supervisor.py` | Run sequences; record `phase`/`step`/`failure`; the exit-zero rule; stop steps; escalation; cancellable sequence tasks. |
| `src/eyeball/api.py` | `start`/`stop` return 202 and run in the background; stop cancels a running start. |
| `src/eyeball/install/SKILL.md` | Suggest-then-confirm workflow; the new schema; retract "never executed for you". |
| `tests/test_services_config.py` | Sequence validation and the migration message. |
| `tests/test_supervisor.py` | Sequence behaviour, failure recording, escalation, cancellation. |
| `tests/test_api_services.py` | 202, background execution, cancel-on-stop. |
| `web/src/types.ts` | `Step`, `SequencePhase`, `StepProgress`, `StepFailure`; `Service` gains `phase`, `step`, `failure`. |
| `web/src/lib/services.ts` | `progressLabel`, `failureLabel`, `stepCommand`; `statusLabel` unchanged in shape. |
| `web/src/lib/services.test.ts` | Tests for the above. |
| `web/src/components/ServicesStrip.tsx` | Progress line, failure line, the whole sequence in the instructions pane, copy-all. |
| `web/src/components/ServicesStrip.test.tsx` | Progress and failure assertions. |
| `README.md` | Services section rewritten for sequences; the never-stops sentence corrected. |

---

### Task 1: The step runner

**Files:**
- Create: `src/eyeball/sequence.py`
- Create: `tests/test_sequence.py`

**Interfaces:**
- Consumes: nothing from this plan. Standalone.
- Produces:
  - `sequence.DEFAULT_STEP_TIMEOUT = 600.0`
  - `sequence.StepOutcome` — frozen dataclass `exit_code: int | None`, `timed_out: bool`. `exit_code` is `None` exactly when the step was killed rather than allowed to finish.
  - `sequence.spawn(cmd: str, cwd: Path, log_handle) -> subprocess.Popen`
  - `async sequence.wait_for(proc, timeout: float | None) -> StepOutcome`
  - `async sequence.terminate_group(proc, grace: float = 5.0) -> None`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_sequence.py`:

```python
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
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_sequence.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'eyeball.sequence'`.

- [ ] **Step 3: Write `src/eyeball/sequence.py`**

```python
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_sequence.py -v`
Expected: all PASS.

- [ ] **Step 5: Verify nothing leaked**

Run: `uv run pytest -q` then `pgrep -af 'sleep 30'` and `ps -eo stat,pid,args | awk '$1 ~ /^Z/'`
Expected: 284 + 10 tests pass; both sweeps empty. A `ResourceWarning: subprocess N is still running` **during** a test is a real leak; the ones printed after the summary line are pre-existing supervisor-test shutdown noise.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/sequence.py tests/test_sequence.py
git commit -m "feat: a step runner that can be cancelled and timed out

Polling rather than a thread blocked in waitpid: that thread cannot be
cancelled, and asyncio.run's executor shutdown joins it, so a Stop would
hang until the step finished on its own — the exact case Stop exists for."
```

---
### Task 2: The schema, and the supervisor adapted to it

This is the widest task in the plan: changing `Service.start` from a string to a sequence breaks every construction site at once, so the schema and its consumer must land together or the suite is red in between.

**Files:**
- Modify: `src/eyeball/services.py`
- Modify: `src/eyeball/supervisor.py` (`start`)
- Modify: `tests/test_services_config.py`
- Modify: `tests/test_supervisor.py`
- Modify: `tests/test_api_services.py`

**Interfaces:**
- Consumes: `sequence.spawn`, `sequence.wait_for`, `sequence.DEFAULT_STEP_TIMEOUT` from Task 1.
- Produces:
  - `services.Step` — frozen dataclass `cmd: str`, `cwd: str = ""` (empty means inherit the service's), `timeout: int | None = None`.
  - `services.Service` — `name: str`, `start: tuple[Step, ...]`, `stop: tuple[Step, ...] = ()`, `cwd: str = "."`, `url: str = ""`, `instructions: str = ""`.
  - `services.step_cwd(step, service, repo_root) -> Path`
  - `services.resolved_cwd(service, repo_root) -> Path` (unchanged)

**Deliberate seam:** in this task a failing setup step aborts the sequence and writes a line to the log, but records nothing in the status row — `phase`, `step` and `failure` arrive in Task 3. Stop is also untouched here and still only kills the group; executing stop steps is Task 4. Both are called out so a reviewer does not read them as omissions.

- [ ] **Step 1: Rewrite the config tests for sequences**

Replace the body of `tests/test_services_config.py` (keep its `eyeball_dir` fixture and `write` helper exactly as they are) with these tests:

```python
def test_absent_file_is_not_an_error(eyeball_dir):
    assert services.load(eyeball_dir) == []


def test_a_sequence_becomes_steps_in_order(eyeball_dir):
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [{
        "name": "web",
        "start": [
            {"cmd": "docker compose up -d db", "cwd": "infra"},
            {"cmd": "python manage.py migrate"},
            {"cmd": "daphne -p 8082 app.asgi:application"},
        ],
        "stop": [{"cmd": "docker compose down", "cwd": "infra"}],
        "url": "http://localhost:8082",
    }]})

    [service] = services.load(eyeball_dir)

    assert [s.cmd for s in service.start] == [
        "docker compose up -d db",
        "python manage.py migrate",
        "daphne -p 8082 app.asgi:application",
    ]
    assert service.start[0].cwd == "infra"
    assert service.start[1].cwd == "", "an unset step cwd inherits, it does not copy"
    assert [s.cmd for s in service.stop] == ["docker compose down"]


def test_stop_defaults_to_no_steps(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": [{"cmd": "npm run dev"}]}]})

    [service] = services.load(eyeball_dir)

    assert service.stop == ()


def test_a_step_inherits_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web"
    ).resolve()


def test_a_step_directory_overrides_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [{
        "name": "web", "cwd": "apps/web",
        "start": [{"cmd": "docker compose up", "cwd": "infra"}],
    }]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == (
        eyeball_dir.parent / "infra"
    ).resolve()


def test_an_absolute_step_directory_is_used_as_is(eyeball_dir, tmp_path):
    elsewhere = tmp_path / "other-repo"
    elsewhere.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "make run", "cwd": str(elsewhere)}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.step_cwd(service.start[0], service, eyeball_dir.parent) == elsewhere.resolve()


def test_a_string_start_says_exactly_how_to_rewrite_it(eyeball_dir):
    """The migration. An old file must not fail with a type error."""
    write(eyeball_dir, {"services": [{"name": "web", "start": "npm run dev"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    message = str(caught.value)
    assert "web" in message
    assert '[{"cmd": "npm run dev"}]' in message


def test_a_string_stop_says_exactly_how_to_rewrite_it(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "stop": "pkill -f vite"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert '[{"cmd": "pkill -f vite"}]' in str(caught.value)


def test_an_empty_start_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "start": []}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_start_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "url": "http://x"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "start" in str(caught.value)


def test_a_step_without_a_command_is_rejected_by_index(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "a"}, {"cwd": "."}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "[1]" in str(caught.value)


def test_a_step_with_a_nonexistent_directory_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "cwd": "no/such/dir"}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


@pytest.mark.parametrize("timeout", [0, -1, "30", 1.5, True])
def test_a_timeout_that_is_not_a_positive_integer_is_rejected(eyeball_dir, timeout):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "timeout": timeout}]},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_timeout_is_kept_when_it_is_valid(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "timeout": 30}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.start[0].timeout == 30


def test_unknown_step_fields_are_ignored(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev", "invented_later": 1}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.start[0].cmd == "npm run dev"


def test_invalid_json_names_the_line(eyeball_dir):
    write(eyeball_dir, '{\n  "services": [\n    {"name": "web",}\n  ]\n}')

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "line 3" in str(caught.value)


def test_a_top_level_list_is_rejected(eyeball_dir):
    write(eyeball_dir, [{"name": "web", "start": [{"cmd": "npm run dev"}]}])

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_duplicate_names_are_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "a"}]},
        {"name": "web", "start": [{"cmd": "b"}]},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)


@pytest.mark.parametrize("name", ["../etc", "with space", "", "a" * 41, "we/b"])
def test_an_unusable_name_is_rejected(eyeball_dir, name):
    write(eyeball_dir, {"services": [{"name": name, "start": [{"cmd": "a"}]}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_nonexistent_service_cwd_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "cwd": "no/such/dir"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


def test_a_non_string_field_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "url": 3000},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_services_config.py -v`
Expected: most FAIL — `TypeError` on `Service.__init__` or `AttributeError: module 'eyeball.services' has no attribute 'step_cwd'`.

- [ ] **Step 3: Rewrite the schema in `src/eyeball/services.py`**

Replace `_OPTIONAL`, `Service`, and add `Step` and `step_cwd`:

```python
_OPTIONAL = ("cwd", "url", "instructions")


@dataclass(frozen=True)
class Step:
    """One command in a service's start or stop sequence.

    `cwd` is empty rather than "." when unset, so "inherit the service's
    directory" is distinguishable from "the repo root" — a service whose
    own cwd is `apps/web` must not have every step silently relocated to
    the root.
    """

    cmd: str
    cwd: str = ""
    timeout: int | None = None


@dataclass(frozen=True)
class Service:
    name: str
    # Tuples, not lists: the dataclass is frozen, and a mutable default
    # would make two services share one sequence.
    start: tuple[Step, ...]
    stop: tuple[Step, ...] = ()
    cwd: str = "."
    url: str = ""
    instructions: str = ""


def step_cwd(step: Step, service: Service, repo_root: Path) -> Path:
    """Where this step runs.

    Its own `cwd` when it declares one, otherwise the service's. A
    cross-repo step declares an absolute path, which wins over the repo
    root by the ordinary rules of `Path.__truediv__` — that is what makes
    a sequence spanning two checkouts expressible at all.
    """
    if step.cwd:
        return (Path(repo_root) / step.cwd).resolve()
    return resolved_cwd(service, repo_root)
```

Add the sequence parsers:

```python
def _sequence(
    raw: object, name: str, field: str, root: Path, service_cwd: str, required: bool
) -> tuple[Step, ...]:
    if isinstance(raw, str):
        # The migration. An old file must say what to do, not fail with a
        # type error three frames deep.
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has a string "{field}"; it '
            f"must now be a list of steps. Rewrite it as "
            f'[{{"cmd": "{raw}"}}].'
        )
    if raw is None and not required:
        return ()
    if not isinstance(raw, list):
        raise Invalid(
            f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a list of steps'
        )
    if required and not raw:
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" needs at least one "{field}" step'
        )
    return tuple(
        _step(entry, i, name, field, root, service_cwd) for i, entry in enumerate(raw)
    )


def _step(
    entry: object, index: int, name: str, field: str, root: Path, service_cwd: str
) -> Step:
    where = f'"{field}"[{index}] of service "{name}"'
    if not isinstance(entry, dict):
        raise Invalid(f".eyeball/{FILENAME}: {where} must be an object")

    cmd = entry.get("cmd")
    if not isinstance(cmd, str) or not cmd.strip():
        raise Invalid(f'.eyeball/{FILENAME}: {where} needs a non-empty "cmd"')

    cwd = entry.get("cwd", "")
    if not isinstance(cwd, str):
        raise Invalid(f'.eyeball/{FILENAME}: "cwd" of {where} must be a string')

    timeout = entry.get("timeout")
    if timeout is not None and (
        isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0
    ):
        raise Invalid(
            f'.eyeball/{FILENAME}: "timeout" of {where} must be a positive integer'
        )

    where_dir = (Path(root) / (cwd or service_cwd)).resolve()
    if not where_dir.is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: {where} has cwd "{cwd or service_cwd}", '
            f"which is not a directory"
        )
    # Unknown keys are deliberately not rejected: a newer agent writing a
    # richer file must not break an older eyeball.
    return Step(cmd=cmd, cwd=cwd, timeout=timeout)
```

In `_one`, replace the `start` handling and the `_OPTIONAL` loop's tail. The service's own `cwd` must be resolved and validated **before** the steps, because a step with no `cwd` inherits it:

```python
    values: dict[str, str] = {}
    for field in _OPTIONAL:
        value = entry.get(field, "")
        if not isinstance(value, str):
            raise Invalid(
                f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a string'
            )
        values[field] = value
    if not values["cwd"]:
        values["cwd"] = "."

    if not (Path(root) / values["cwd"]).resolve().is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has cwd "{values["cwd"]}", '
            f"which is not a directory"
        )

    start = _sequence(entry.get("start"), name, "start", root, values["cwd"], required=True)
    stop = _sequence(entry.get("stop"), name, "stop", root, values["cwd"], required=False)
    return Service(name=name, start=start, stop=stop, **values)
```

Delete the old string-`start` check and the old post-construction `resolved_cwd(...).is_dir()` check that this replaces.

- [ ] **Step 4: Run the config tests**

Run: `uv run pytest tests/test_services_config.py -v`
Expected: all PASS.

- [ ] **Step 5: Give the other test files a construction helper**

Every `Service(...)` in `tests/test_supervisor.py` now needs a sequence. Add this helper near the top of that file, just below the `eyeball_dir` fixture, and rewrite every `Service(name=…, start="…")` call site to use it:

```python
def svc(name="web", start="sleep 30", **kwargs):
    """A one-step service, which is what almost every test here wants.

    Written as a helper rather than repeated so that a change to the step
    shape is one edit, not thirty.
    """
    return Service(name=name, start=(Step(cmd=start),), **kwargs)
```

Import `Step` alongside `Service`. For example `Service(name="web", start="sleep 30", url="http://127.0.0.1:1/")` becomes `svc(url="http://127.0.0.1:1/")`, and `Service(name="worker", start="sleep 30")` becomes `svc(name="worker")`.

In `tests/test_api_services.py`, the `eyeball_dir` fixture writes a services file; rewrite its two services:

```python
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "stop": [{"cmd": "pkill -f vite"}],
         "url": "http://localhost:3000", "instructions": "Vite."},
        {"name": "worker", "start": [{"cmd": "make worker"}]},
    ]}))
```

Its `StubSupervisor.status` returns `s.start` and `s.stop` in the row; those are now tuples of `Step`, so change it to emit the shapes the API will really send — `[{"cmd": st.cmd, "cwd": st.cwd, "timeout": st.timeout} for st in s.start]` and the same for `s.stop`. Any test asserting on `start` as a string must assert on the list instead.

- [ ] **Step 6: Add the supervisor's sequence test**

Append to `tests/test_supervisor.py`:

```python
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
    service = Service(name="web", start=(Step(cmd="true"), Step(cmd="exit 4")))

    async def go(s):
        await s.start(service)
        return s.tail("web")

    log = drive(eyeball_dir, go)

    assert "step 2" in log
    assert "4" in log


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
```

- [ ] **Step 7: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k "step or sequence or aborted" -v`
Expected: FAIL — `start()` still treats `service.start` as a string.

- [ ] **Step 8: Teach the supervisor to run a sequence**

In `src/eyeball/supervisor.py`, add `from . import sequence` and `from .services import Service, Step, resolved_cwd, step_cwd` to the imports, then replace the body of `start` after `await self._settle_reaper(service.name)`:

```python
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            total = len(service.start)
            with self.log_path(service.name).open("a") as handle:
                *setup, final = service.start

                for number, step in enumerate(setup, start=1):
                    handle.write(
                        f"\n=== eyeball start step {number}/{total} "
                        f"{_now()}: {step.cmd} ===\n"
                    )
                    handle.flush()
                    proc = sequence.spawn(
                        step.cmd, step_cwd(step, service, self.repo_root), handle
                    )
                    outcome = await sequence.wait_for(
                        proc, step.timeout or sequence.DEFAULT_STEP_TIMEOUT
                    )
                    if outcome.exit_code != 0:
                        # Nothing is undone: eyeball never reverses
                        # something it was not told how to reverse. The
                        # human's Stop is what runs the cleanup steps.
                        handle.write(
                            f"=== eyeball start aborted at step {number}/{total}: "
                            f"{'timed out' if outcome.timed_out else f'exit {outcome.exit_code}'} ===\n"
                        )
                        handle.flush()
                        return

                handle.write(
                    f"\n=== eyeball start step {total}/{total} "
                    f"{_now()}: {final.cmd} ===\n"
                )
                handle.flush()
                # Not waited on. That asymmetry is the whole mechanism: a
                # dev server stays alive and is owned from here, while
                # `docker compose up -d` exits and leaves the probe to say
                # when the service is up.
                proc = sequence.spawn(
                    final.cmd, step_cwd(final, service, self.repo_root), handle
                )
```

Then, in the ownership bookkeeping immediately below, change `command=service.start` to `command=final.cmd`.

- [ ] **Step 9: Run the full backend suite**

Run: `uv run pytest -q`
Expected: all PASS. If `tests/test_e2e*.py` or `tests/test_install.py` construct a service, fix those call sites the same way.

- [ ] **Step 10: Commit**

```bash
git add src/eyeball/services.py src/eyeball/supervisor.py tests/
git commit -m "feat: a service is an ordered sequence of steps

The last step is not waited on, which is what lets one model serve both
a foreground dev server and a command that returns. An old string-shaped
file fails with the exact rewrite rather than a type error."
```

---
### Task 3: Progress, failure, and the status resolution order

**Files:**
- Modify: `src/eyeball/supervisor.py`
- Modify: `tests/test_supervisor.py`

**Interfaces:**
- Consumes: Task 2's `Service`/`Step`, Task 1's `StepOutcome`.
- Produces:
  - `supervisor.StepProgress` — frozen dataclass `index: int`, `total: int`, `cmd: str`.
  - `supervisor.StepFailure` — frozen dataclass `phase: str` (`"start"`/`"stop"`), `index: int`, `cmd: str`, `exit_code: int | None` (None means timed out).
  - `Supervisor.phase(name) -> str | None`, `.progress(name) -> StepProgress | None`, `.failure(name) -> StepFailure | None`
  - `status()` rows gain `phase`, `step` (`{index, total, cmd}` or null) and `failure` (`{phase, index, cmd, exit_code}` or null).
  - `fingerprint()` includes phase, step index and failure exit code.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_supervisor.py`:

```python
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
    service = Service(name="web", start=(Step(cmd="true"), Step(cmd="exit 4")))

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "exited"
    assert row["failure"] == {
        "phase": "start", "index": 2, "cmd": "exit 4", "exit_code": 4,
    }
    assert row["phase"] is None
    assert row["step"] is None


def test_a_timed_out_step_is_recorded_with_no_exit_code(eyeball_dir):
    service = Service(name="web", start=(Step(cmd="sleep 30", timeout=1),))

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

    assert sup.fingerprint(idle) != sup.fingerprint(running)
    assert sup.fingerprint(running) != sup.fingerprint(later)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k "progress or failed_step or timed_out_step or exits_zero or cleared or fingerprint_moves" -v`
Expected: FAIL — `AttributeError: 'Supervisor' object has no attribute 'progress'`.

- [ ] **Step 3: Record progress and failure**

Add to `src/eyeball/supervisor.py`, beside `Owned`:

```python
@dataclass(frozen=True)
class StepProgress:
    index: int
    total: int
    cmd: str


@dataclass(frozen=True)
class StepFailure:
    """The first step that failed in the most recent sequence.

    `exit_code is None` means the step was killed at its timeout rather
    than finishing — there is no status the command produced, and
    inventing one would read as its own answer.
    """

    phase: str
    index: int
    cmd: str
    exit_code: int | None
```

Add to `__init__`:

```python
        self._phase: dict[str, str] = {}
        self._progress: dict[str, StepProgress] = {}
        self._failure: dict[str, StepFailure] = {}
```

Add the accessors beside `exit_code`:

```python
    def phase(self, name: str) -> str | None:
        return self._phase.get(name)

    def progress(self, name: str) -> StepProgress | None:
        return self._progress.get(name)

    def failure(self, name: str) -> StepFailure | None:
        return self._failure.get(name)
```

In `start`, immediately after taking the lock and settling the reaper, clear the previous sequence's verdict and mark the phase:

```python
            self._failure.pop(service.name, None)
            self._phase[service.name] = "start"
```

Set `self._progress[service.name] = StepProgress(number, total, step.cmd)` before each setup step and before the final one (with `number = total`). On the abort path record the failure and clear the phase:

```python
                        self._failure[service.name] = StepFailure(
                            phase="start", index=number, cmd=step.cmd,
                            exit_code=outcome.exit_code,
                        )
```

Wrap the whole sequence body in `try: … finally:` that clears `self._phase.pop(service.name, None)` and `self._progress.pop(service.name, None)`, so a raise cannot leave a service reading `starting` forever.

- [ ] **Step 4: Rewrite the status resolution order**

Replace the state decision inside `status()` with this, and give it the docstring:

```python
            # Order matters, and each rule earns its place:
            #  1. the probe outranks everything — if something answers, the
            #     human can look at the page, whatever we think we know
            #  2. a sequence in flight owns nothing and serves nothing yet,
            #     so without this a multi-step start would read `down`
            #     while actively running
            #  3. only a START failure is a crash; a stop step that failed
            #     leaves a service that is, factually, still up
            #  5. a zero exit is NOT a crash — `docker compose up -d`
            #     returns, and calling that `exited 0` would flash a
            #     failure at the moment it worked
            #  6. so a record with no failing code means "we ran it, and
            #     nothing answers yet"
            failure = self._failure.get(service.name)
            if answered is True:
                state = "up"
            elif self._phase.get(service.name) == "start":
                state = "starting"
            elif failure is not None and failure.phase == "start":
                state = "exited"
            elif owned is not None:
                state = "starting" if service.url else "up"
            elif code is not None and code != 0:
                state = "exited"
            elif record is not None or code == 0:
                state = "starting"
            else:
                state = "down"
```

and add the three fields to the row:

```python
                "phase": self._phase.get(service.name),
                "step": (
                    {"index": p.index, "total": p.total, "cmd": p.cmd}
                    if (p := self._progress.get(service.name)) else None
                ),
                "failure": (
                    {"phase": failure.phase, "index": failure.index,
                     "cmd": failure.cmd, "exit_code": failure.exit_code}
                    if failure else None
                ),
```

Replace the row's `start` and `stop` — which were strings — with the whole
sequence, each step carrying the absolute directory it will run in, so the
dashboard never re-derives the resolution rules:

```python
                "start": [self._step_row(st, service) for st in service.start],
                "stop": [self._step_row(st, service) for st in service.stop],
```

with the helper beside `status`:

```python
    def _step_row(self, step: Step, service: Service) -> dict:
        return {
            "cmd": step.cmd,
            "cwd": step.cwd,
            "cwd_abs": str(step_cwd(step, service, self.repo_root)),
            "timeout": step.timeout,
        }
```

`cwd_abs` is what the copy buttons paste, and it is computed here because
`step_cwd`'s inheritance rule — empty means the service's directory, not the
repo root — is exactly the kind of thing two implementations would drift on.

`exit_code` on the row keeps its current meaning — the final step's code when we have one.

Extend `fingerprint` to include the new fields, still excluding pid and uptime:

```python
    return json.dumps(
        [
            [
                r["name"], r["state"], r["ours"], r["exit_code"],
                r["phase"],
                None if r["step"] is None else r["step"]["index"],
                None if r["failure"] is None else r["failure"]["exit_code"],
            ]
            for r in status
        ],
        sort_keys=True,
    )
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_supervisor.py -v` then `uv run pytest -q`
Expected: all PASS. `test_a_service_that_dies_on_its_own_keeps_its_exit_code` still passes because its code is 7, not 0.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: report which step is running, and which one failed

A zero exit from the last step is success, not a crash: docker compose
up -d returns, and calling that 'exited 0' would flash a failure at the
exact moment the service came up."
```

---

### Task 4: Executing stop steps, and escalating only when we own a pid

**Files:**
- Modify: `src/eyeball/supervisor.py` (`stop`)
- Modify: `tests/test_supervisor.py`

**Interfaces:**
- Consumes: everything from Tasks 1-3.
- Produces: `Supervisor.stop(name, service=None)` — the optional `service` supplies the stop steps. Called without one (as existing tests do) it behaves exactly as today: kill the group we own, and nothing else.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_supervisor.py`:

```python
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
    """The rule this design rests on: no pid, no signal, ever."""
    stranger = sp.Popen(["sleep", "60"], start_new_session=True)
    try:
        service = Service(
            name="web",
            start=(Step(cmd="true"),),        # returns, so we own nothing
            stop=(Step(cmd="exit 9"),),       # and its stop fails
        )

        async def go(s):
            await s.start(service)
            assert await wait_until(lambda: s.exit_code("web") == 0)
            await s.stop("web", service)

        drive(eyeball_dir, go)

        assert stranger.poll() is None, "something was signalled with nothing owned"
    finally:
        stranger.terminate()
        stranger.wait(timeout=5)


def test_stop_without_steps_still_kills_the_group(eyeball_dir):
    service = svc(start="sleep 60")

    async def go(s):
        await s.start(service)
        pid = s.owned("web").pid
        await s.stop("web", service)
        return pid

    assert not alive(drive(eyeball_dir, go))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k "stop_runs or failing_stop or escalates or signals_nothing" -v`
Expected: FAIL — `stop()` takes only a name.

- [ ] **Step 3: Implement**

Change the signature to `async def stop(self, name: str, service: Service | None = None) -> None` and insert, at the top of the locked body and **before** the existing ownership handling:

```python
            self._failure.pop(name, None)
            if service is not None and service.stop:
                self._phase[name] = "stop"
                total = len(service.stop)
                try:
                    with self.log_path(name).open("a") as handle:
                        for number, step in enumerate(service.stop, start=1):
                            self._progress[name] = StepProgress(number, total, step.cmd)
                            handle.write(
                                f"\n=== eyeball stop step {number}/{total} "
                                f"{_now()}: {step.cmd} ===\n"
                            )
                            handle.flush()
                            proc = sequence.spawn(
                                step.cmd, step_cwd(step, service, self.repo_root), handle
                            )
                            outcome = await sequence.wait_for(
                                proc, step.timeout or sequence.DEFAULT_STEP_TIMEOUT
                            )
                            # Unlike a start, a failing stop step does not
                            # abort: the point of the sequence is to get the
                            # service down, and a later step may still
                            # manage it. Only the first failure is kept.
                            if outcome.exit_code != 0 and name not in self._failure:
                                self._failure[name] = StepFailure(
                                    phase="stop", index=number, cmd=step.cmd,
                                    exit_code=outcome.exit_code,
                                )
                finally:
                    self._phase.pop(name, None)
                    self._progress.pop(name, None)
```

The existing body then follows unchanged — and that is exactly the escalation rule, because it already begins with `record = self.owned(name)` and returns early when we own nothing. Add a sentence to `stop`'s docstring saying so: escalation to the group kill happens if and only if we hold a verified live pid, because if we hold none there is nothing to escalate to and the stop steps' exit codes are the answer.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_supervisor.py -v` then `uv run pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: run declared stop steps, escalate only when we own a pid

A container is stopped by its command, not by a signal. And if we hold
no pid there is nothing to escalate to — the stop steps' exit codes are
the answer, not a reason to start signalling."
```

---
### Task 5: Cancelling a sequence

**Files:**
- Modify: `src/eyeball/supervisor.py`
- Modify: `tests/test_supervisor.py`

**Interfaces:**
- Produces:
  - `Supervisor.start_in_background(service) -> asyncio.Task` — marks the phase synchronously so a caller that returns immediately still reports `starting`, then tracks the task.
  - `Supervisor.stop_in_background(name, service) -> asyncio.Task`
  - `async Supervisor.cancel_sequence(name) -> None`
  - `stop()` cancels any in-flight start **before** taking the lock.

- [ ] **Step 1: Write the failing tests**

```python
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
    """The 202 response must not say `down` for a start that is running."""
    service = Service(name="web", start=(Step(cmd="sleep 30"),))

    async def go(s):
        s.start_in_background(service)
        [row] = await s.status([service])       # no await in between
        await s.stop("web", service)
        return row

    assert drive(eyeball_dir, go)["phase"] == "start"
```

`_running_steps` is a helper for the second test — add it beside `svc`:

```python
def _running_steps(supervisor):
    """The step process a sequence currently has open, if any.

    Deliberately NOT `supervisor._procs`: that dict only ever holds the
    FINAL step, the one eyeball owns. During step 1 of 2 it is empty, so a
    test reading it would find nothing and pass while proving nothing.
    """
    return [p for p in supervisor._step_procs.values() if p.poll() is None]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k "interrupts or cancelled_start or the_moment" -v`
Expected: FAIL — `AttributeError: 'Supervisor' object has no attribute 'start_in_background'`.

- [ ] **Step 3: Implement**

Add two dicts to `__init__`:

```python
        self._sequences: dict[str, asyncio.Task] = {}
        # The step a sequence is waiting on right now. Distinct from
        # `_procs`, which holds only the final start step — the one eyeball
        # goes on to own. Without this, nothing can see or reason about a
        # setup step while it runs.
        self._step_procs: dict[str, subprocess.Popen] = {}
```

In both `start` and `stop`, record each waited step in `_step_procs[name]`
immediately after `sequence.spawn` and clear it in the same `finally` that
clears the phase and the progress, so a cancelled sequence leaves nothing
behind.

Then add:

```python
    def start_in_background(self, service: Service) -> asyncio.Task:
        """Launch a start sequence and return at once.

        The phase is set here, synchronously, rather than inside the
        coroutine: the HTTP route returns as soon as this call does, and a
        202 whose body said `down` for a service that is starting would be
        wrong on the one field the human is watching.
        """
        self._phase[service.name] = "start"
        task = asyncio.create_task(self.start(service))
        self._sequences[service.name] = task
        task.add_done_callback(
            lambda t, n=service.name: (
                self._sequences.pop(n, None)
                if self._sequences.get(n) is t
                else None
            )
        )
        return task

    def stop_in_background(self, name: str, service: Service | None) -> asyncio.Task:
        return asyncio.create_task(self.stop(name, service))

    async def cancel_sequence(self, name: str) -> None:
        """Abandon an in-flight start.

        Cancelling propagates into `sequence.wait_for`, which kills the step
        currently running and re-raises — so the sequence cannot carry on to
        its next step, and `start`'s own `finally` clears the phase. Awaiting
        the task here is what makes the caller's next act safe: without it,
        a stop would take the lock while a dying start still held it.
        """
        task = self._sequences.pop(name, None)
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
```

In `stop`, before `async with self._lock(name)`:

```python
        # Before the lock, deliberately: a start sequence holds this
        # service's lock for its whole duration, so a stop that merely
        # waited for it would block for as long as the start takes.
        await self.cancel_sequence(name)
```

In `aclose`, cancel any live sequences the same way before settling reapers.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_supervisor.py -v` (repeat 3×) then `uv run pytest -q`
Expected: all PASS, no flakes, no lingering `sleep` processes.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: Stop can interrupt a start sequence

Cancelling happens before the lock, because a start holds it for the
whole sequence and a stop that waited for it would block for minutes."
```

---

### Task 6: Routes that return before the work finishes

**Files:**
- Modify: `src/eyeball/api.py`
- Modify: `tests/test_api_services.py`

**Interfaces:**
- Consumes: `start_in_background`, `stop_in_background`, `cancel_sequence`, `status`.
- Produces: `POST /api/services/{name}/start` and `.../stop` both return **202** with the current status row. Neither takes a body. `stop` 409s only when there is genuinely nothing to do.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_api_services.py`, and extend `StubSupervisor` with `start_in_background`, `stop_in_background` and `cancel_sequence` recording their calls:

```python
def test_start_returns_202_and_does_not_wait(client, stub):
    response = client.post("/api/services/web/start")

    assert response.status_code == 202
    assert [s.name for s in stub.started] == ["web"]


def test_start_still_ignores_any_command_in_the_body(client, stub):
    client.post("/api/services/web/start", json={"cmd": "touch /tmp/pwned"})

    assert [step.cmd for step in stub.started[0].start] == ["npm run dev"]


def test_stop_returns_202_and_passes_the_declared_steps(client, stub):
    stub.owned_names.add("web")

    response = client.post("/api/services/web/stop")

    assert response.status_code == 202
    assert stub.stopped[0][0] == "web"
    assert [step.cmd for step in stub.stopped[0][1].stop] == ["pkill -f vite"]


def test_stop_works_on_a_service_we_do_not_own_when_it_declares_steps(client, stub):
    """The container case: nothing owned, but the repo says how to stop it."""
    assert client.post("/api/services/web/stop").status_code == 202
    assert stub.stopped


def test_stop_conflicts_only_when_there_is_nothing_to_do(client, stub):
    response = client.post("/api/services/worker/stop")   # no stop steps declared

    assert response.status_code == 409
    assert stub.stopped == []


def test_the_row_carries_the_whole_sequence(client):
    [web, _] = client.get("/api/services").json()["services"]

    assert [step["cmd"] for step in web["start"]] == ["npm run dev"]
    assert web["start"][0]["cwd_abs"].endswith(web["cwd"].lstrip("."))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_api_services.py -v`
Expected: FAIL — 200 where 202 was expected, and `AttributeError` on the stub's new methods.

- [ ] **Step 3: Implement**

Replace the two route bodies in `src/eyeball/api.py`:

```python
    @app.post(
        "/api/services/{name}/start", dependencies=[Depends(_from_the_dashboard)]
    )
    async def start_service(name: str):
        """Launch a service's start sequence and return at once.

        202, not 200: a sequence may bring a database up and run migrations
        before anything serves, which can take minutes. The request cannot
        hold that open, so the strip watches the rest over SSE.

        Still no request body, and that remains the point: the browser names
        a service, and the commands come from `.eyeball/services.json` on
        disk. A route that accepted one would make this a remote shell on a
        well-known localhost port.
        """
        service = _require_service(name)
        supervisor.start_in_background(service)
        return JSONResponse(
            status_code=202, content=(await supervisor.status([service]))[0]
        )

    @app.post(
        "/api/services/{name}/stop", dependencies=[Depends(_from_the_dashboard)]
    )
    async def stop_service(name: str):
        """Stop a service: run its declared stop steps, then escalate.

        The ownership check is no longer the whole rule. A container-backed
        service is stopped by its command and eyeball owns no pid at all —
        so the refusal is now narrower and more honest: 409 only when there
        is genuinely nothing to do, meaning we hold no pid AND the repo
        declared no way to stop it. Signalling is still confined to a pid we
        spawned ourselves.

        Ordering trap, documented rather than fixed in this pass:
        `_require_service` runs FIRST, so a service deleted from
        `services.json` while eyeball was running it answers 404, not
        "stopped".
        """
        service = _require_service(name)
        if supervisor.owned(name) is None and not service.stop:
            raise Conflict(
                f"eyeball did not start {name!r} and no stop steps are "
                f"declared for it, so there is nothing it can do — stop it "
                f"where you started it."
            )
        supervisor.stop_in_background(name, service)
        return JSONResponse(
            status_code=202, content=(await supervisor.status([service]))[0]
        )
```

Existing tests in this file assert `stub.stopped == ["web"]`; `stopped` now
records `(name, service)` pairs, so update those assertions to
`[name for name, _ in stub.stopped] == ["web"]`. Existing tests asserting a
200 on start or stop become 202.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_api_services.py -v` then `uv run pytest -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/api.py tests/test_api_services.py
git commit -m "feat: start and stop return 202 and run in the background

A sequence may take minutes. The refusal narrows with it: 409 only when
we hold no pid AND nothing declared how to stop it."
```

---
### Task 7: Frontend types and labels

**Files:**
- Modify: `web/src/types.ts`, `web/src/lib/services.ts`, `web/src/lib/services.test.ts`

**Interfaces:**
- Produces: `types.Step` (`{cmd, cwd, cwd_abs, timeout}`), `types.SequencePhase`, `types.StepProgress`, `types.StepFailure`; `Service.start: Step[]`, `Service.stop: Step[]`, `Service.phase`, `.step`, `.failure`. In `lib/services.ts`: `progressLabel`, `failureLabel`, `stepCommand`, `allStepCommands`.

- [ ] **Step 1: Write the failing tests**

Rewrite the `service()` factory in `web/src/lib/services.test.ts` to the new shape and add:

```ts
function step(cmd: string, cwd = '', cwd_abs = '/repo'): Step {
  return { cmd, cwd, cwd_abs, timeout: null }
}

function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web',
    start: [step('npm run dev', '', '/repo/apps/web')],
    stop: [],
    cwd: 'apps/web', cwd_abs: '/repo/apps/web',
    url: 'http://localhost:3000', instructions: '',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    phase: null, step: null, failure: null,
    ...over,
  }
}

describe('progressLabel', () => {
  it('names the step and how far along it is', () => {
    expect(progressLabel(service({
      phase: 'start', step: { index: 2, total: 4, cmd: 'python manage.py migrate' },
    }))).toBe('step 2/4 · python manage.py migrate')
  })

  it('is null when nothing is running', () => {
    expect(progressLabel(service())).toBeNull()
  })
})

describe('failureLabel', () => {
  it('names the failing step out of the sequence it belongs to', () => {
    expect(failureLabel(service({
      start: [step('a'), step('b'), step('c')],
      failure: { phase: 'start', index: 2, cmd: 'b', exit_code: 4 },
    }))).toBe('step 2 of 3 failed (exit 4)')
  })

  it('says timed out when there is no exit code', () => {
    expect(failureLabel(service({
      start: [step('a')],
      failure: { phase: 'start', index: 1, cmd: 'a', exit_code: null },
    }))).toBe('step 1 of 1 timed out')
  })

  it('counts a stop failure against the stop sequence', () => {
    expect(failureLabel(service({
      stop: [step('x'), step('y')],
      failure: { phase: 'stop', index: 2, cmd: 'y', exit_code: 1 },
    }))).toBe('stop step 2 of 2 failed (exit 1)')
  })

  it('is null when there is no failure', () => {
    expect(failureLabel(service())).toBeNull()
  })
})

describe('the copyable commands', () => {
  it('prefixes each step with the directory it runs in', () => {
    expect(stepCommand(step('npm run dev', '', '/repo/apps/web')))
      .toBe('cd /repo/apps/web && npm run dev')
  })

  it('joins a whole sequence into pasteable lines', () => {
    expect(allStepCommands([
      step('docker compose up -d', 'infra', '/repo/infra'),
      step('npm run dev', '', '/repo/apps/web'),
    ])).toBe('cd /repo/infra && docker compose up -d\ncd /repo/apps/web && npm run dev')
  })
})
```

Keep every existing `toggleAction` / `toggleLabel` / `statusLabel` test, adapting only the factory.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npm test`
Expected: FAIL — `progressLabel` is not exported.

- [ ] **Step 3: Add the types**

In `web/src/types.ts`:

```ts
export interface Step {
  cmd: string
  /** Empty means "inherit the service's directory" — not "the repo root". */
  cwd: string
  cwd_abs: string
  timeout: number | null
}

export type SequencePhase = 'start' | 'stop'

export interface StepProgress { index: number; total: number; cmd: string }

export interface StepFailure {
  phase: SequencePhase
  index: number
  cmd: string
  /** Null means the step was killed at its timeout, so it produced none. */
  exit_code: number | null
}
```

and on `Service`, replace `start: string` / `stop: string` with `start: Step[]` / `stop: Step[]`, and add:

```ts
  /** What eyeball is doing, as distinct from what the service is doing. */
  phase: SequencePhase | null
  step: StepProgress | null
  failure: StepFailure | null
```

- [ ] **Step 4: Add the labels**

In `web/src/lib/services.ts`, replace `startCommand`/`stopCommand` with:

```ts
/** The command in the form a human pastes into a fresh terminal.
 *
 * Eyeball itself never runs this string — it sets the child's working
 * directory instead, so a path with a space in it needs no quoting. The
 * `cd` prefix exists only for the copy button. */
export function stepCommand(step: Step): string {
  return `cd ${step.cwd_abs} && ${step.cmd}`
}

export function allStepCommands(steps: Step[]): string {
  return steps.map(stepCommand).join('\n')
}

export function progressLabel(service: Service): string | null {
  if (!service.step) return null
  const { index, total, cmd } = service.step
  return `step ${index}/${total} · ${cmd}`
}

/** What went wrong, counted against the sequence it belongs to.
 *
 * The failure carries an index but not a total, because the total is
 * whichever sequence it came from — a stop failure counted against the
 * start steps would read as a different step entirely. */
export function failureLabel(service: Service): string | null {
  const failure = service.failure
  if (!failure) return null
  const total = failure.phase === 'stop' ? service.stop.length : service.start.length
  const prefix = failure.phase === 'stop' ? 'stop step' : 'step'
  const outcome =
    failure.exit_code === null ? 'timed out' : `failed (exit ${failure.exit_code})`
  return `${prefix} ${failure.index} of ${total} ${outcome}`
}
```

`toggleAction` needs one change: a service that is up but not ours offers a real `stop` when `service.stop.length > 0`, because running declared steps signals nothing we did not spawn. It falls back to `copy-stop` only when the sequence is empty:

```ts
export function toggleAction(service: Service): ToggleAction {
  if (service.ours) return 'stop'
  if (service.state === 'up') return service.stop.length ? 'stop' : 'copy-stop'
  return 'start'
}
```

Add a test pinning that: an `up`/`ours:false` service **with** stop steps yields `stop`, and **without** them still yields `copy-stop`.

- [ ] **Step 5: Verify**

Run: `cd web && npm test && npx tsc -b`
Expected: tests PASS. `tsc` reports errors in `ServicesStrip.tsx`, which Task 8 fixes — that is expected and should be said in the commit message.

- [ ] **Step 6: Commit**

```bash
git add web/src/types.ts web/src/lib/services.ts web/src/lib/services.test.ts
git commit -m "feat(web): types and labels for step sequences

A service that is up but not ours now offers a real Stop when the repo
declared how — running its steps signals nothing we did not spawn.
ServicesStrip does not compile until the next commit."
```

---

### Task 8: The strip shows the sequence

**Files:**
- Modify: `web/src/components/ServicesStrip.tsx`, `web/src/components/ServicesStrip.test.tsx`, `web/src/styles.css`

- [ ] **Step 1: Write the failing tests**

Append to `web/src/components/ServicesStrip.test.tsx` (reusing its existing `renderToStaticMarkup` harness and service factory):

```tsx
it('shows which step a running sequence is on', () => {
  const markup = renderToStaticMarkup(
    <ServicesStrip services={[service({
      state: 'starting', phase: 'start',
      step: { index: 2, total: 3, cmd: 'python manage.py migrate' },
    })]} error={null} onChanged={() => {}} />,
  )

  expect(markup).toContain('step 2/3')
  expect(markup).toContain('python manage.py migrate')
})

it('names the step that failed', () => {
  const markup = renderToStaticMarkup(
    <ServicesStrip services={[service({
      state: 'exited',
      start: [step('a'), step('b')],
      failure: { phase: 'start', index: 2, cmd: 'b', exit_code: 4 },
    })]} error={null} onChanged={() => {}} />,
  )

  expect(markup).toContain('step 2 of 2 failed (exit 4)')
})

it('lists every step of the sequence, not just the first', () => {
  const markup = renderToStaticMarkup(
    <ServicesStrip services={[service({
      start: [step('docker compose up -d', 'infra', '/repo/infra'),
              step('npm run dev', '', '/repo/web')],
    })]} error={null} onChanged={() => {}} />,
  )

  expect(markup).toContain('docker compose up -d')
  expect(markup).toContain('npm run dev')
})

it('offers a real Stop for a service it did not start when steps are declared', () => {
  const markup = renderToStaticMarkup(
    <ServicesStrip services={[service({
      state: 'up', ours: false, stop: [step('docker compose down')],
    })]} error={null} onChanged={() => {}} />,
  )

  expect(markup).toContain('Stop')
  expect(markup).not.toContain('Copy stop command')
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npm test`
Expected: FAIL — the component renders `service.start` as a string.

- [ ] **Step 3: Update the component**

Import `allStepCommands`, `failureLabel`, `progressLabel`, `stepCommand` in place of `startCommand`/`stopCommand`.

Add the progress line to the service row, under the name:

```tsx
                  {progressLabel(service) && (
                    <span className="service-progress">{progressLabel(service)}</span>
                  )}
```

Add the failure line to the status half, above the facts list:

```tsx
                  {failureLabel(active) && (
                    <p className="service-failure">{failureLabel(active)}</p>
                  )}
```

Extend the auto-open effect so a failed sequence opens its log too — the reason is one click away and hiding it makes the human hunt for something we already have:

```tsx
  useEffect(() => {
    if (active?.state === 'exited' || active?.failure) setShowLogs(true)
  }, [active?.name, active?.state, active?.failure])
```

Replace the instructions half's single start/stop commands with the whole sequence:

```tsx
                  <div className="service-sequence">
                    <p className="service-command-label">
                      start
                      <button
                        className="link-button"
                        onClick={() => copy(allStepCommands(active.start), `start:${active.name}`)}
                      >
                        {copied === `start:${active.name}` ? 'Copied' : 'Copy all'}
                      </button>
                    </p>
                    <ol className="service-steps">
                      {active.start.map((s, i) => (
                        <li key={i}>
                          <code>{stepCommand(s)}</code>
                          <button
                            className="link-button"
                            onClick={() => copy(stepCommand(s), `start:${active.name}:${i}`)}
                          >
                            {copied === `start:${active.name}:${i}` ? 'Copied' : 'Copy'}
                          </button>
                        </li>
                      ))}
                    </ol>
                  </div>
```

and the same block for `active.stop`, rendered only when `active.stop.length > 0`, with `stop:` keys. Keep the row button's `row-stop:` key distinct from these, so copying a command never relabels the row button.

- [ ] **Step 4: Style it**

Append to `web/src/styles.css`:

```css
.service-progress { display: block; color: var(--muted); font-family: var(--mono);
  font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.service-failure { color: var(--fail); font-size: 13px; margin: 0 0 8px; }
.service-steps { list-style: decimal; margin: 0 0 10px; padding-left: 20px; }
.service-steps li { display: list-item; margin-bottom: 4px; }
.service-steps code { display: inline-block; width: calc(100% - 48px);
  background: var(--bg); border: 1px solid var(--line); border-radius: 4px;
  font-family: var(--mono); font-size: 12px; padding: 4px 8px;
  overflow-x: auto; white-space: pre; vertical-align: middle; }
.service-steps .link-button { margin-left: 4px; }
.service-command-label { display: flex; align-items: baseline; gap: 8px; }
```

- [ ] **Step 5: Verify**

Run: `cd web && npm test && npx tsc -b && npm run lint && npm run build`
Expected: all clean; `tsc` errors from Task 7 are resolved.

- [ ] **Step 6: Commit**

```bash
git add web/src/components/ServicesStrip.tsx web/src/components/ServicesStrip.test.tsx web/src/styles.css
git commit -m "feat(web): show the sequence, the step running, and the one that failed"
```

---

### Task 9: Documentation

**Files:**
- Modify: `src/eyeball/install/SKILL.md`, `README.md`

- [ ] **Step 1: Rewrite the skill's services section**

Replace the whole `## Declaring services` section of `src/eyeball/install/SKILL.md` with:

```markdown
## Declaring services

The dashboard can start and stop the app the human is about to look at, but
only if it knows how. A service is an ordered sequence of commands — bring a
database up, run migrations, then start the app — each with its own
directory. Write `.eyeball/services.json`:

    {
      "services": [
        {
          "name": "web",
          "start": [
            {"cmd": "docker compose up -d db", "cwd": "../infra"},
            {"cmd": "python manage.py migrate"},
            {"cmd": "daphne -p 8082 app.asgi:application"}
          ],
          "stop": [
            {"cmd": "docker compose down", "cwd": "../infra"}
          ],
          "cwd": ".",
          "url": "http://localhost:8082",
          "instructions": "Django + channels. Needs the db container up."
        }
      ]
    }

`name` and a non-empty `start` are required. Steps run in order and each
must succeed before the next begins; a step's `cwd` defaults to the
service's, and may be absolute, which is how a step in another repository
is expressed. The **last** start step is the one that may keep running — a
dev server that stays in the foreground, or a command like
`docker compose up -d` that returns and leaves the container serving.
Either works, and you do not declare which.

`stop` steps **are executed** when the human clicks Stop. That is the only
way to stop a container, and it is why a service that eyeball did not start
can still be stopped from the dashboard.

**Ask the human. Do not write this file from inference alone.**

1. Gather candidates from what is actually in the repo — package.json
   scripts, Makefile targets, a Procfile, a compose file. Never invent a
   command.
2. **Show the human the proposed sequence before writing it**: each step's
   command, the directory it runs in, and the order, as a numbered list.
3. Ask about what you cannot see. The order steps must run in, any step
   that lives in another repository, and the stop commands — which are
   rarely discoverable from a repo at all.
4. Write the file only once they have confirmed, and confirm the same way
   whenever the commands change.

A wrong command here is a button that does something surprising on someone
else's machine, which is why the human confirms it once rather than
confirming every click afterwards.

Keep `instructions` to a sentence or two, written for the human: what this
service is, and anything they need to have done once before it will start.

The dashboard only reads this file; you are the only writer.
```

- [ ] **Step 2: Verify the install tests**

Run: `uv run pytest tests/test_install.py -q`
Expected: PASS. If a test asserts on removed SKILL.md text, update the assertion to something the new text genuinely says.

- [ ] **Step 3: Rewrite the README's services section**

Replace the `## Services` section's JSON example with the sequence form above, and replace this paragraph —

> Eyeball never stops a process it did not start. A service you launched in
> your own terminal shows as up, and its button hands you the stop command
> instead of killing it.

— with:

```markdown
Eyeball signals only processes it started itself. It will, though, *stop*
services it did not start: if the repo declares stop steps, clicking Stop
runs them, which is the only way to stop a container and works just as well
on something you launched in your own terminal. A service with no stop steps
and no process of ours still hands you the command to run instead.

When eyeball does hold a process of its own and the stop steps leave it
alive, it escalates to killing that process's group — but only that one,
and only because it spawned it.
```

Add a sentence to the Services section explaining the last-step rule, since it is the thing a reader will otherwise get wrong:

```markdown
Steps run in order and each must succeed before the next. The last start
step is the only one allowed to keep running: a foreground dev server stays
alive and eyeball holds it, while a command like `docker compose up -d`
returns and the probe decides when the service is up. A last step that exits
zero is success, not a crash.
```

- [ ] **Step 4: Full verification**

```bash
uv run pytest -q
cd web && npm test && npx tsc -b && npm run lint && npm run build
```

- [ ] **Step 5: Drive it for real**

```bash
uv tool install . --force
cd /tmp && rm -rf seq-smoke && mkdir seq-smoke && cd seq-smoke && git init -q && eyeball init
mkdir -p infra
cat > .eyeball/services.json <<'EOF'
{
  "services": [
    {
      "name": "site",
      "start": [
        {"cmd": "echo preparing; sleep 1"},
        {"cmd": "python3 -m http.server 8099"}
      ],
      "stop": [{"cmd": "pkill -f 'http.server 8099'"}],
      "url": "http://localhost:8099/",
      "instructions": "Two steps, the second stays in the foreground."
    },
    {
      "name": "detached",
      "start": [{"cmd": "nohup python3 -m http.server 8098 >/dev/null 2>&1 &"}],
      "stop": [{"cmd": "pkill -f 'http.server 8098'"}],
      "url": "http://localhost:8098/"
    },
    {
      "name": "broken",
      "start": [{"cmd": "true"}, {"cmd": "exit 4"}, {"cmd": "sleep 300"}]
    }
  ]
}
EOF
echo '<h1>hi</h1>' > index.html
eyeball serve
```

At `http://localhost:7317`, confirm in order:

1. `site` shows `step 1/2 · echo preparing` while starting, then reaches `up`.
2. `detached` — whose start command returns — reaches `up` and reads `not eyeball`, **not** `exited 0`. This is the container case and the single most important thing to see.
3. `broken` reports `step 2 of 3 failed (exit 4)`, its log opens by itself, and `sleep 300` never appears in `pgrep`.
4. Stop `site`; port 8099 stops answering.
5. Stop `detached`; port 8098 stops answering even though eyeball never owned a pid for it.
6. Start `site`, then click Stop while it is on step 1 — the sequence aborts and the stop steps run.
7. The instructions pane lists both of `site`'s steps with their directories, and Copy all yields two pasteable `cd … && …` lines.

Clean up: `pkill -f 'http.server 809'`.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/install/SKILL.md README.md
git commit -m "docs: sequences, and asking the human before writing them

The agent proposes the steps and their order; the human confirms once.
That confirmation is what earns stop steps the right to run on one click."
```

---

## Done when

- A service whose start command returns reads `up`, never `exited 0`.
- A container-backed service can be stopped from the dashboard.
- A failing step aborts the sequence, names itself, and leaves later steps unrun.
- Stop interrupts a running start and then runs the stop steps.
- Eyeball still signals only processes it spawned.
- `uv run pytest -q` and `cd web && npm test` both pass.
