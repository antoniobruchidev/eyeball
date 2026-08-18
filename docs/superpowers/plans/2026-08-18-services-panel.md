# Services Panel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the blank dev-server iframe with a strip of agent-declared services the human can start, stop, and watch, while hosted previews keep their frame.

**Architecture:** A new `services.py` parses and validates `.eyeball/services.json` (agent-written, dashboard-read-only). A new `supervisor.py` spawns each service detached in its own process group, logs it to a file, records it in a state file so it can be re-adopted after an eyeball restart, and reports status from an HTTP probe combined with process liveness. Four new API routes sit behind the existing dashboard-header guard and never accept a command in a request body. The dashboard grows a services strip under the header, and non-hosted tasks lose the iframe in favour of a task-detail pane with a prominent "Open ↗".

**Tech Stack:** Python 3.12+, FastAPI, uvicorn, asyncio subprocess, stdlib `urllib` for probing, pytest. React 19 + TypeScript + Vite, vitest (node environment, no jsdom).

**Spec:** `docs/superpowers/specs/2026-08-18-services-panel-design.md`

## Global Constraints

- Python `>=3.12`. **No new runtime dependencies** — the probe uses stdlib `urllib.request`, not `httpx`.
- **No new frontend dependencies.** Component tests use `renderToStaticMarkup` from `react-dom/server`, which runs in vitest's default node environment. Do not add `jsdom` or `@testing-library/react`.
- `pyproject.toml` sets `filterwarnings = ["error::ResourceWarning"]`. An unclosed file handle or an unreaped child process **fails the test suite**. Every spawned process must be waited on; every log file handle must be closed.
- Service `name` must match `^[A-Za-z0-9._-]{1,40}$` — it is a URL path segment and a log filename.
- Probe timeout: **1.0 second**. SIGTERM→SIGKILL grace period: **5.0 seconds**. Log tail `lines` default **200**, cap **2000**.
- **No request body may ever carry a command.** The browser names a service; the command comes from `.eyeball/services.json` on disk. This is enforced by a test.
- Eyeball **never kills a process it did not start**. A service that is up but not ours gets a copy-the-stop-command affordance instead.
- `eyeball serve` exiting does **not** stop services.
- `.eyeball/` is already fully gitignored — no `.gitignore` changes are needed for the log directory or the state file.
- Existing code style: `from __future__ import annotations` at the top of every module; docstrings explain *why* a thing is the way it is, not what the code says.
- Run backend tests with `uv run pytest`, frontend tests with `cd web && npm test`.

## File Structure

**Created:**

| File | Responsibility |
|---|---|
| `src/eyeball/services.py` | Read and validate `.eyeball/services.json`. Pure: no processes, no network. |
| `src/eyeball/supervisor.py` | Spawn, adopt, probe, stop, tail logs, maintain the state file. All process side effects live here. |
| `tests/test_services_config.py` | Validation matrix for the file format. |
| `tests/test_supervisor.py` | Real trivial processes: lifecycle, group kill, re-adoption, pid-recycle guard. |
| `tests/test_api_services.py` | The four routes, the header guard, 404, 409, no-command-in-body. |
| `web/src/lib/services.ts` | Pure status→label / action mapping. |
| `web/src/lib/services.test.ts` | Unit tests for that mapping. |
| `web/src/components/ServicesStrip.tsx` | The strip: buttons column, tabs, status and instructions halves. |
| `web/src/components/TaskPane.tsx` | The non-hosted stage that replaces the iframe. |
| `web/src/components/TaskPane.test.tsx` | Asserts a non-hosted task renders no iframe. |

**Modified:**

| File | Change |
|---|---|
| `src/eyeball/errors.py` | Add `Conflict`. |
| `src/eyeball/api.py` | Services routes, `Conflict` handler, `_event_stream` services fingerprint, supervisor on `app.state`. |
| `src/eyeball/cli.py` | Hold the app object; print still-running services on exit. |
| `src/eyeball/install/setup.py` | Write `.eyeball/services.json` when absent. |
| `src/eyeball/install/SKILL.md` | New "Declaring services" section. |
| `tests/test_events.py` | Services SSE frame. |
| `tests/test_install.py` | `services.json` is created and an existing one is left alone. |
| `web/src/types.ts` | `Service`, `ServiceState`. |
| `web/src/lib/api.ts` | Services calls; `subscribe` takes named handlers. |
| `web/src/App.tsx` | Render the strip; pick `PreviewPane` vs `TaskPane`. |
| `web/src/components/PreviewPane.tsx` | Hosted-only; delete the slow-load hedge. |
| `web/src/styles.css` | Strip and task-pane styles. |
| `README.md` | Services section; rewrite the framing claim; extend "The one guarantee". |

---
### Task 1: The services file contract

**Files:**
- Create: `src/eyeball/services.py`
- Create: `tests/test_services_config.py`
- Modify: `src/eyeball/install/setup.py` (`_install_state`, around line 50)
- Modify: `src/eyeball/install/SKILL.md` (new section before `## Before you change a UI area`)
- Modify: `tests/test_install.py`

**Interfaces:**
- Consumes: `eyeball.errors.ValidationError`.
- Produces:
  - `services.Service` — frozen dataclass with `name, start, stop, cwd, url, instructions` (all `str`; everything but `name` and `start` defaults to `""`, `cwd` defaults to `"."`).
  - `services.Invalid(ValidationError)` — message is human-facing, rendered verbatim in the dashboard.
  - `services.load(eyeball_dir: Path) -> list[Service]` — raises `Invalid`.
  - `services.path(eyeball_dir: Path) -> Path`
  - `services.resolved_cwd(service: Service, repo_root: Path) -> Path`
  - `services.FILENAME == "services.json"`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_services_config.py`:

```python
import json

import pytest

from eyeball import services


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    return d


def write(eyeball_dir, payload):
    services.path(eyeball_dir).write_text(
        payload if isinstance(payload, str) else json.dumps(payload)
    )


def test_absent_file_is_not_an_error(eyeball_dir):
    assert services.load(eyeball_dir) == []


def test_a_valid_entry_becomes_a_service_with_defaults_filled(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": "apps/web",
         "url": "http://localhost:3000"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"
    assert service.start == "npm run dev"
    assert service.url == "http://localhost:3000"
    assert service.stop == ""
    assert service.instructions == ""


def test_cwd_defaults_to_the_repo_root(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "api", "start": "make run"}]})

    [service] = services.load(eyeball_dir)

    assert service.cwd == "."
    assert services.resolved_cwd(service, eyeball_dir.parent) == eyeball_dir.parent.resolve()


def test_a_relative_cwd_resolves_against_the_repo_root(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": "apps/web"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web"
    ).resolve()


def test_an_absolute_cwd_is_used_as_is(eyeball_dir, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": str(elsewhere)},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.resolved_cwd(service, eyeball_dir.parent) == elsewhere.resolve()


def test_unknown_fields_are_ignored(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "invented_later": {"a": 1}},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.name == "web"


def test_invalid_json_names_the_line(eyeball_dir):
    write(eyeball_dir, '{\n  "services": [\n    {"name": "web",}\n  ]\n}')

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "line 3" in str(caught.value)
    assert "services.json" in str(caught.value)


def test_a_top_level_list_is_rejected(eyeball_dir):
    write(eyeball_dir, [{"name": "web", "start": "npm run dev"}])

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_duplicate_names_are_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "a"},
        {"name": "web", "start": "b"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)


@pytest.mark.parametrize("name", ["../etc", "with space", "", "a" * 41, "we/b"])
def test_an_unusable_name_is_rejected(eyeball_dir, name):
    write(eyeball_dir, {"services": [{"name": name, "start": "a"}]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_start_command_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [{"name": "web", "url": "http://x"}]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "start" in str(caught.value)


def test_a_nonexistent_cwd_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "cwd": "no/such/dir"},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "no/such/dir" in str(caught.value)


def test_a_non_string_field_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": "npm run dev", "url": 3000},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_services_config.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'eyeball.services'`.

- [ ] **Step 3: Write `src/eyeball/services.py`**

```python
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import ValidationError

FILENAME = "services.json"

# A service name is a URL path segment and a log filename before it is
# anything else, so it is validated rather than trusted — the file is
# written by an agent, and "../../etc/passwd" is a name a careless one
# could produce.
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")

_OPTIONAL = ("stop", "cwd", "url", "instructions")


class Invalid(ValidationError):
    """The services file is present but unusable.

    Subclasses ValidationError so the API's existing exception handler
    turns it into a 400 with no second registration. The message is
    human-facing — the dashboard renders it verbatim in the strip — so it
    names the file, the problem and the line, the way `eyeball init` names
    a config file it had to skip.
    """


@dataclass(frozen=True)
class Service:
    name: str
    start: str
    stop: str = ""
    cwd: str = "."
    url: str = ""
    instructions: str = ""


def path(eyeball_dir: Path) -> Path:
    return Path(eyeball_dir) / FILENAME


def resolved_cwd(service: Service, repo_root: Path) -> Path:
    """The absolute directory the command runs in.

    Passed to the child as `cwd=` rather than concatenated into
    `cd … && …`: a path containing a space needs quoting the moment it
    becomes part of a shell string, and the command the agent wrote should
    reach /bin/sh exactly as written. The `cd` form is built only for the
    copy button, where a human pastes it into a terminal. An absolute
    `cwd` wins over the root by the ordinary rules of `Path.__truediv__`.
    """
    return (Path(repo_root) / service.cwd).resolve()


def load(eyeball_dir: Path) -> list[Service]:
    """Every declared service, or `[]` when the file is absent.

    Absent is not an error: a repo nobody has told about its services is
    the normal starting state. Unparseable *is* an error, and it fails the
    whole file rather than skipping the offending entry — a half-applied
    list would show the human a strip that silently omits the one service
    they were looking for, which is worse than showing them the parse
    error.
    """
    file = path(eyeball_dir)
    if not file.exists():
        return []
    try:
        raw = json.loads(file.read_text())
    except json.JSONDecodeError as exc:
        raise Invalid(
            f".eyeball/{FILENAME} is not valid JSON ({exc.msg}, line {exc.lineno})"
        ) from exc
    except OSError as exc:
        raise Invalid(
            f".eyeball/{FILENAME} could not be read ({exc.strerror or exc})"
        ) from exc

    if not isinstance(raw, dict) or not isinstance(raw.get("services"), list):
        raise Invalid(f'.eyeball/{FILENAME} must be an object with a "services" list')

    root = Path(eyeball_dir).parent
    seen: set[str] = set()
    return [_one(entry, i, root, seen) for i, entry in enumerate(raw["services"])]


def _one(entry: object, index: int, root: Path, seen: set[str]) -> Service:
    where = f"services[{index}]"
    if not isinstance(entry, dict):
        raise Invalid(f".eyeball/{FILENAME}: {where} must be an object")

    name = entry.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise Invalid(
            f'.eyeball/{FILENAME}: {where} needs a "name" of letters, digits, '
            f'".", "_" or "-" (up to 40 characters); got {name!r}'
        )
    if name in seen:
        raise Invalid(f'.eyeball/{FILENAME}: two services are named "{name}"')
    seen.add(name)

    start = entry.get("start")
    if not isinstance(start, str) or not start.strip():
        raise Invalid(f'.eyeball/{FILENAME}: service "{name}" needs a "start" command')

    values: dict[str, str] = {}
    for field in _OPTIONAL:
        value = entry.get(field, "")
        if not isinstance(value, str):
            raise Invalid(
                f'.eyeball/{FILENAME}: "{field}" of service "{name}" must be a string'
            )
        values[field] = value
    # Unknown keys are deliberately not rejected: a newer agent writing a
    # richer file must not break an older eyeball.
    if not values["cwd"]:
        values["cwd"] = "."

    service = Service(name=name, start=start, **values)
    if not resolved_cwd(service, root).is_dir():
        raise Invalid(
            f'.eyeball/{FILENAME}: service "{name}" has cwd "{service.cwd}", '
            f"which is not a directory"
        )
    return service
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_services_config.py -v`
Expected: all PASS.

- [ ] **Step 5: Write the failing install tests**

Append to `tests/test_install.py` (match the file's existing fixture style for the repo root — read the top of the file first and reuse whatever it already uses to make a temp repo):

```python
def test_init_writes_an_empty_services_file(tmp_path):
    setup.run_init(tmp_path)

    written = json.loads((tmp_path / ".eyeball" / "services.json").read_text())

    assert written == {"services": []}


def test_init_leaves_an_existing_services_file_alone(tmp_path):
    setup.run_init(tmp_path)
    path = tmp_path / ".eyeball" / "services.json"
    path.write_text('{"services": [{"name": "web", "start": "npm run dev"}]}')

    setup.run_init(tmp_path)

    assert "npm run dev" in path.read_text()
```

- [ ] **Step 6: Run them to verify they fail**

Run: `uv run pytest tests/test_install.py -k services -v`
Expected: FAIL — `FileNotFoundError` on `.eyeball/services.json`.

- [ ] **Step 7: Make init write the file**

In `src/eyeball/install/setup.py`, change the import line to:

```python
from .. import config, services as services_mod, store
```

and add to the end of `_install_state`:

```python
    services_file = services_mod.path(eyeball_dir)
    if not services_file.exists():
        services_file.write_text(json.dumps({"services": []}, indent=2) + "\n")
        actions.append("wrote .eyeball/services.json")
```

- [ ] **Step 8: Run the install tests**

Run: `uv run pytest tests/test_install.py -v`
Expected: all PASS, including the pre-existing ones.

- [ ] **Step 9: Document the contract in the agent skill**

In `src/eyeball/install/SKILL.md`, insert this section immediately before `## Before you change a UI area`:

```markdown
## Declaring services

The dashboard can start and stop the app the human is about to look at, but
only if it knows how. Write `.eyeball/services.json`:

    {
      "services": [
        {
          "name": "web",
          "start": "npm run dev",
          "stop": "",
          "cwd": "apps/web",
          "url": "http://localhost:3000",
          "instructions": "Vite dev server. First run needs `npm ci`."
        }
      ]
    }

`name` and `start` are required. `cwd` is the directory the command runs in
— **always write it explicitly**, repo-relative wherever the directory is
inside the repo, so the file survives the repo being moved. `url` is what
the dashboard probes to decide the service is up; leave it out for a
service that serves nothing, like a queue worker. `stop` is shown to the
human to run by hand, never executed for you.

**Only declare commands you have actually found in the repo** — a
package.json script, a Makefile target, a Procfile line, a compose service.
Never invent one, and never add a service the human did not ask about. A
wrong command here is a button that does something surprising on someone
else's machine.

Keep `instructions` to a sentence or two, written for the human: what this
service is, and anything they need to have done once before it will start.

Rewrite the file when the repo's commands change. The dashboard only reads
it; you are the only writer.
```

- [ ] **Step 10: Commit**

```bash
git add src/eyeball/services.py tests/test_services_config.py \
        src/eyeball/install/setup.py src/eyeball/install/SKILL.md tests/test_install.py
git commit -m "feat: declare services in .eyeball/services.json

The dashboard needs to know how to bring the app under review up. The
agent writes the file, eyeball only reads it. Validation fails the whole
file rather than skipping an entry: a strip that silently omits the one
service the human was looking for is worse than a visible parse error."
```

---
### Task 2: Supervisor — spawn, log, stop

**Files:**
- Create: `src/eyeball/supervisor.py`
- Create: `tests/test_supervisor.py`

**Interfaces:**
- Consumes: `services.Service`, `services.resolved_cwd`.
- Produces:
  - `supervisor.Owned` — frozen dataclass `name, pid, pgid, started_at, signature, command` (all `str` except `pid`/`pgid` which are `int`).
  - `supervisor.process_signature(pid: int) -> str | None`
  - `supervisor.Supervisor(eyeball_dir: Path)` with `async start(service)`, `async stop(name)`, `owned(name) -> Owned | None`, `record(name) -> Owned | None`, `exit_code(name) -> int | None`, `tail(name, lines=200) -> str`, `log_path(name) -> Path`, `async aclose()`.
  - Constants `KILL_GRACE_SECONDS = 5.0`, `DEFAULT_TAIL_LINES = 200`, `MAX_TAIL_LINES = 2000`, `STATE_FILENAME = "services.state.json"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_supervisor.py`:

```python
import asyncio
import json
import os
import signal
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


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_start_records_the_process_and_writes_a_log(eyeball_dir):
    service = Service(name="web", start="echo hello-from-service; sleep 30")

    async def go(s):
        await s.start(service)
        assert s.owned("web") is not None
        assert wait_until(lambda: "hello-from-service" in s.tail("web"))
        return s.owned("web").pid

    pid = drive(eyeball_dir, go)

    state = json.loads((eyeball_dir / sup.STATE_FILENAME).read_text())
    assert state["web"]["pid"] == pid
    assert state["web"]["command"] == service.start
    os.killpg(pid, signal.SIGKILL)


def test_the_command_runs_in_the_configured_cwd(eyeball_dir):
    workdir = eyeball_dir.parent / "apps" / "web"
    workdir.mkdir(parents=True)
    service = Service(name="web", start="pwd; sleep 30", cwd="apps/web")

    async def go(s):
        await s.start(service)
        assert wait_until(lambda: str(workdir.resolve()) in s.tail("web"))
        return s.owned("web").pid

    pid = drive(eyeball_dir, go)
    os.killpg(pid, signal.SIGKILL)


def test_starting_twice_does_not_spawn_twice(eyeball_dir):
    service = Service(name="web", start="sleep 30")

    async def go(s):
        await s.start(service)
        first = s.owned("web").pid
        await s.start(service)
        return first, s.owned("web").pid

    first, second = drive(eyeball_dir, go)

    assert first == second
    os.killpg(first, signal.SIGKILL)


def test_stop_kills_the_whole_process_group(eyeball_dir):
    marker = eyeball_dir.parent / "grandchild.pid"
    service = Service(
        name="web",
        start=f"sleep 60 & echo $! > {marker}; sleep 60",
    )

    async def go(s):
        await s.start(service)
        leader = s.owned("web").pid
        assert wait_until(marker.exists)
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
        assert wait_until(lambda: s.exit_code("web") is not None)
        return s.exit_code("web"), s.record("web") is not None

    code, still_recorded = drive(eyeball_dir, go)

    assert code == 3
    assert still_recorded, "the record must survive so the strip can say 'exited'"


def test_the_tail_is_bounded(eyeball_dir):
    service = Service(name="web", start="seq 1 500")

    async def go(s):
        await s.start(service)
        assert wait_until(lambda: "500" in s.tail("web", lines=sup.MAX_TAIL_LINES))
        return s.tail("web", lines=5)

    tail = drive(eyeball_dir, go)

    assert tail.strip().splitlines()[-1] == "500"
    assert len(tail.strip().splitlines()) == 5


def test_process_signature_is_none_for_a_pid_that_is_not_running():
    assert sup.process_signature(999_999_999) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'eyeball.supervisor'`.

- [ ] **Step 3: Write `src/eyeball/supervisor.py`**

```python
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .services import Service, resolved_cwd

STATE_FILENAME = "services.state.json"
LOGS_DIRNAME = "logs"
KILL_GRACE_SECONDS = 5.0
DEFAULT_TAIL_LINES = 200
MAX_TAIL_LINES = 2000


@dataclass(frozen=True)
class Owned:
    """One process eyeball started, as recorded on disk.

    `signature` is what makes re-adoption safe across an eyeball restart:
    a pid alone is not an identity, because the kernel reuses pids, and
    SIGKILLing a stranger who inherited the pid of a long-dead dev server
    is the worst thing this module could do.
    """

    name: str
    pid: int
    pgid: int
    started_at: str
    signature: str
    command: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def process_signature(pid: int) -> str | None:
    """A token that changes if this pid is reused by a different process.

    On Linux it is field 22 of /proc/<pid>/stat — the process start time in
    clock ticks since boot. Everything before it is positional except
    `comm` (field 2), which is parenthesised and may itself contain spaces
    and parentheses, so the split happens after the LAST ')' rather than on
    whitespace from the left. Where there is no /proc we ask `ps` for the
    same fact.

    None means "no such process", which is also the answer for a process we
    are not allowed to see — indistinguishable and, for our purposes,
    equivalent: we could not signal it either.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return _signature_via_ps(pid)
    except OSError:
        return None
    _, _, rest = stat.rpartition(")")
    fields = rest.split()
    if len(fields) < 20:
        return None
    if fields[0] == "Z":
        # A zombie is not running; it is a slot waiting for its parent to
        # collect a status. Treating it as alive would show a crashed dev
        # server as "up" for as long as nobody reaped it.
        return None
    return fields[19]


def _signature_via_ps(pid: int) -> str | None:
    """Fallback for platforms without /proc, e.g. macOS."""
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


class Supervisor:
    """Every process eyeball started, and nothing else.

    Children are spawned detached (`start_new_session=True`) on purpose:
    quitting `eyeball serve` must not take the human's dev server down with
    it, and an eyeball that crashed must be able to find its way back to
    the processes it started. The state file is what makes that possible;
    `signature` is what makes it safe.
    """

    def __init__(self, eyeball_dir: Path):
        self.eyeball_dir = Path(eyeball_dir)
        self.repo_root = self.eyeball_dir.parent
        self.logs_dir = self.eyeball_dir / LOGS_DIRNAME
        self.state_path = self.eyeball_dir / STATE_FILENAME
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self._exit_codes: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # Keyed by name, not a bare set: `stop` has to await *this*
        # service's reaper before clearing its bookkeeping, or the reaper
        # wakes from the same `proc.wait()` a moment later and writes an
        # exit code back onto a service the human deliberately stopped.
        self._reapers: dict[str, asyncio.Task] = {}

    # ---- paths -------------------------------------------------------

    def log_path(self, name: str) -> Path:
        return self.logs_dir / f"{name}.log"

    # ---- state file --------------------------------------------------

    def _read_state(self) -> dict[str, Owned]:
        try:
            raw = json.loads(self.state_path.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        records: dict[str, Owned] = {}
        for name, value in raw.items():
            try:
                records[name] = Owned(**value)
            except TypeError:
                continue  # a record from a future or broken version
        return records

    def _write_state(self, records: dict[str, Owned]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps({n: asdict(r) for n, r in records.items()}, indent=2) + "\n"
        )

    def record(self, name: str) -> Owned | None:
        """What we last recorded, alive or not. `exited` is read from this."""
        return self._read_state().get(name)

    def owned(self, name: str) -> Owned | None:
        """The record, but only while its process is still the one we started."""
        record = self.record(name)
        if record is None:
            return None
        if name in self._exit_codes:
            return None
        if process_signature(record.pid) != record.signature:
            return None
        return record

    def exit_code(self, name: str) -> int | None:
        return self._exit_codes.get(name)

    def _forget(self, name: str) -> None:
        records = self._read_state()
        records.pop(name, None)
        self._write_state(records)
        self._exit_codes.pop(name, None)
        self._procs.pop(name, None)

    # ---- lifecycle ---------------------------------------------------

    def _lock(self, name: str) -> asyncio.Lock:
        return self._locks.setdefault(name, asyncio.Lock())

    async def start(self, service: Service) -> None:
        """Spawn the service, or do nothing if it is already ours and alive.

        A no-op rather than an error, because the thing that produces a
        second start is a human double-clicking one button.
        """
        async with self._lock(service.name):
            if self.owned(service.name) is not None:
                return

            self.logs_dir.mkdir(parents=True, exist_ok=True)
            with self.log_path(service.name).open("a") as handle:
                handle.write(f"\n=== eyeball start {_now()}: {service.start} ===\n")
                handle.flush()
                proc = await asyncio.create_subprocess_exec(
                    "/bin/sh",
                    "-c",
                    service.start,
                    cwd=str(resolved_cwd(service, self.repo_root)),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=handle,
                    stderr=asyncio.subprocess.STDOUT,
                    # Its own session, so it is a process-group leader and
                    # `killpg` reaches everything `npm run dev` spawns.
                    # DEVNULL on stdin because a dev server that tries to
                    # read a terminal it does not have will otherwise stop
                    # on SIGTTIN and look like a hang.
                    start_new_session=True,
                )

            self._procs[service.name] = proc
            self._exit_codes.pop(service.name, None)
            records = self._read_state()
            records[service.name] = Owned(
                name=service.name,
                pid=proc.pid,
                # start_new_session makes the child a session and group
                # leader, so its pgid is its pid.
                pgid=proc.pid,
                started_at=_now(),
                signature=process_signature(proc.pid) or "",
                command=service.start,
            )
            self._write_state(records)

            self._reapers[service.name] = asyncio.create_task(
                self._reap(service.name, proc)
            )

    async def _reap(self, name: str, proc: asyncio.subprocess.Process) -> None:
        """Wait on the child so it never becomes a zombie.

        This is also the only place an exit *code* is available. After an
        eyeball restart there is no Process object left to ask, so a
        service that died while eyeball was down reports `exited` with no
        code — the honest answer, and its log file still holds the reason.
        """
        code = await proc.wait()
        self._exit_codes[name] = code
        self._procs.pop(name, None)

    async def stop(self, name: str) -> None:
        """SIGTERM the group, then SIGKILL what is left of it.

        The group, not the process: `npm run dev` is a shell that spawns
        the server, and signalling only the leader leaves the real server
        holding the port with nothing pointing at it.
        """
        async with self._lock(name):
            record = self.owned(name)
            if record is None:
                self._forget(name)
                return

            try:
                os.killpg(record.pgid, signal.SIGTERM)
            except ProcessLookupError:
                self._forget(name)
                return

            deadline = asyncio.get_running_loop().time() + KILL_GRACE_SECONDS
            while asyncio.get_running_loop().time() < deadline:
                if process_signature(record.pid) != record.signature:
                    break
                await asyncio.sleep(0.05)

            try:
                # Unconditional, even when the leader is already gone: a
                # grandchild that ignored SIGTERM keeps the group alive,
                # and it is the one still holding the port.
                os.killpg(record.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass

            reaper = self._reapers.pop(name, None)
            if reaper is not None:
                # Await the reaper rather than proc.wait() directly: both
                # would wake on the same exit, and whichever ran second
                # would race _forget. Awaiting it makes the order certain.
                await reaper
            self._forget(name)

    async def aclose(self) -> None:
        """Let the reapers finish. Does not stop anything.

        `eyeball serve` exiting must leave the human's services running —
        this only settles our own bookkeeping so the loop closes without
        pending tasks.
        """
        reapers = list(self._reapers.values())
        self._reapers.clear()
        for reaper in reapers:
            reaper.cancel()
        for reaper in reapers:
            try:
                await reaper
            except asyncio.CancelledError:
                pass

    # ---- logs --------------------------------------------------------

    def tail(self, name: str, lines: int = DEFAULT_TAIL_LINES) -> str:
        """The last `lines` lines of this service's log, or "" if it has none.

        A whole-file read with a bounded deque rather than a seek-from-end:
        dev-server logs are small, and the simple version has no encoding
        edge cases to get wrong.
        """
        lines = max(1, min(int(lines), MAX_TAIL_LINES))
        log = self.log_path(name)
        if not log.exists():
            return ""
        with log.open("r", errors="replace") as handle:
            return "".join(deque(handle, maxlen=lines))
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_supervisor.py -v`
Expected: all PASS. If `test_stop_kills_the_whole_process_group` fails, the cause is almost always a missing `start_new_session=True` — without it the child joins pytest's own group and `killpg` would target the test runner.

- [ ] **Step 5: Confirm nothing leaked**

Run: `uv run pytest -q`
Expected: the full suite passes with no `ResourceWarning` errors. A failure mentioning "subprocess is still running" means a test spawned something it did not kill.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: supervisor that spawns services detached and kills the group

Detached because quitting eyeball must not take the human's dev server
with it. Group kill because \`npm run dev\` is a shell wrapping the real
server, and signalling only the leader leaves the port held."
```

---
### Task 3: Re-adoption across an eyeball restart

**Files:**
- Modify: `src/eyeball/supervisor.py` (add `adopt`)
- Modify: `tests/test_supervisor.py` (append)

**Interfaces:**
- Consumes: `Supervisor`, `Owned`, `process_signature` from Task 2.
- Produces: `Supervisor.adopt() -> list[str]` — prunes the state file of records whose process is gone or whose pid has been reused, and returns the names still ours. Synchronous; safe to call before the event loop exists.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_supervisor.py`:

```python
import subprocess as sp


def test_a_fresh_supervisor_readopts_a_running_service(eyeball_dir):
    service = Service(name="web", start="sleep 60")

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
    service = Service(name="web", start="exit 0")

    async def start_it(s):
        await s.start(service)
        assert wait_until(lambda: s.exit_code("web") is not None)

    drive(eyeball_dir, start_it)

    fresh = sup.Supervisor(eyeball_dir)
    assert fresh.adopt() == []
    assert fresh.record("web") is None


def test_adopt_refuses_a_recycled_pid_and_never_signals_it(eyeball_dir):
    """The failure this guard exists to prevent.

    A pid outlives the process that held it. If eyeball adopted a record
    on pid alone, a restart could hand the Stop button a stranger who
    happens to have inherited the pid of a long-dead dev server.
    """
    stranger = sp.Popen(["sleep", "60"])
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
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k adopt -v`
Expected: FAIL — `AttributeError: 'Supervisor' object has no attribute 'adopt'`.

- [ ] **Step 3: Implement `adopt`**

Add to `Supervisor` in `src/eyeball/supervisor.py`, after `_forget`:

```python
    def adopt(self) -> list[str]:
        """Re-establish ownership of services still running from a past run.

        Called once at startup. A record survives only if its pid exists
        *and* carries the signature we wrote down: a pid is not an
        identity, and adopting on pid alone would eventually point the Stop
        button at a stranger who inherited the pid of a long-dead dev
        server. Anything that fails either check is dropped, so its service
        reports `down` — or `up` with `ours: false`, if a probe still
        answers on its url — rather than pretending we can control it.
        """
        records = self._read_state()
        kept = {
            name: record
            for name, record in records.items()
            if process_signature(record.pid) == record.signature
        }
        if kept != records:
            self._write_state(kept)
        return sorted(kept)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_supervisor.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: re-adopt running services after an eyeball restart

Guarded on the recorded start-time as well as the pid. A pid is not an
identity, and adopting on pid alone eventually points the Stop button at
a stranger who inherited the pid of a long-dead dev server."
```

---

### Task 4: Probing and the combined status

**Files:**
- Modify: `src/eyeball/supervisor.py` (add `probe`, `status`)
- Modify: `tests/test_supervisor.py` (append)

**Interfaces:**
- Consumes: everything from Tasks 2 and 3.
- Produces:
  - `supervisor.PROBE_TIMEOUT = 1.0`
  - `async supervisor.probe(url: str, timeout: float = PROBE_TIMEOUT) -> bool`
  - `async Supervisor.status(services: list[Service]) -> list[dict]` — one dict per service, in the order given, with keys:
    `name, start, stop, cwd, cwd_abs, url, instructions, state, ours, pid, started_at, exit_code`.
    `state` is one of `"down" | "starting" | "up" | "exited"`; `ours` is `bool`; `pid`, `started_at` and `exit_code` are nullable.
  - `supervisor.fingerprint(status: list[dict]) -> str` — the change token the SSE stream compares. Deliberately excludes pid and uptime, which move every tick.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_supervisor.py`:

```python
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


def test_a_service_with_no_url_is_up_as_soon_as_it_is_running(eyeball_dir):
    service = Service(name="worker", start="sleep 30")

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        pid = s.owned("worker").pid
        return row, pid

    row, pid = drive(eyeball_dir, go)

    assert row["state"] == "up"
    assert row["ours"] is True
    assert row["pid"] == pid
    os.killpg(pid, signal.SIGKILL)


def test_a_running_service_whose_url_is_silent_is_starting(eyeball_dir):
    service = Service(name="web", start="sleep 30", url="http://127.0.0.1:1/")

    async def go(s):
        await s.start(service)
        [row] = await s.status([service])
        return row, s.owned("web").pid

    row, pid = drive(eyeball_dir, go)

    assert row["state"] == "starting"
    assert row["ours"] is True
    os.killpg(pid, signal.SIGKILL)


def test_an_undeclared_service_that_was_never_started_is_down(eyeball_dir):
    service = Service(name="web", start="sleep 30", url="http://127.0.0.1:1/")

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "down"
    assert row["ours"] is False
    assert row["pid"] is None


def test_a_service_that_died_reports_exited_with_its_code(eyeball_dir):
    service = Service(name="web", start="exit 7")

    async def go(s):
        await s.start(service)
        assert wait_until(lambda: s.exit_code("web") is not None)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "exited"
    assert row["exit_code"] == 7
    assert row["ours"] is False


def test_the_probe_outranks_the_process(eyeball_dir, answering_url):
    """Something else is holding the port. The page is there to look at."""
    service = Service(name="web", start="exit 1", url=answering_url)

    async def go(s):
        await s.start(service)
        assert wait_until(lambda: s.exit_code("web") is not None)
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["state"] == "up"
    assert row["ours"] is False, "we do not own whatever is answering"
    assert row["exit_code"] == 1, "the code stays visible alongside the probe"


def test_status_reports_the_absolute_working_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    service = Service(name="web", start="sleep 30", cwd="apps/web")

    async def go(s):
        [row] = await s.status([service])
        return row

    row = drive(eyeball_dir, go)

    assert row["cwd_abs"] == str((eyeball_dir.parent / "apps" / "web").resolve())
    assert row["start"] == "sleep 30"


def test_the_fingerprint_ignores_the_uptime_but_not_the_state():
    a = [{"name": "web", "state": "up", "ours": True, "exit_code": None,
          "pid": 1, "started_at": "2026-08-18T00:00:00+00:00"}]
    b = [{"name": "web", "state": "up", "ours": True, "exit_code": None,
          "pid": 2, "started_at": "2026-08-18T09:00:00+00:00"}]
    c = [{"name": "web", "state": "down", "ours": False, "exit_code": None,
          "pid": None, "started_at": None}]

    assert sup.fingerprint(a) == sup.fingerprint(b)
    assert sup.fingerprint(a) != sup.fingerprint(c)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_supervisor.py -k "probe or status or fingerprint" -v`
Expected: FAIL — `AttributeError: module 'eyeball.supervisor' has no attribute 'probe'`.

- [ ] **Step 3: Implement the probe, the status and the fingerprint**

Add near the top of `src/eyeball/supervisor.py`:

```python
import json  # already imported
import urllib.error
import urllib.request

PROBE_TIMEOUT = 1.0


async def probe(url: str, timeout: float = PROBE_TIMEOUT) -> bool:
    """Is anything answering HTTP at `url`?

    Any answer counts, including a 404 or a 500 — an app that is up and
    broken is exactly the thing the human is about to look at, and calling
    it "down" would send them to restart a server that is already running.
    HEAD rather than GET so a heavy page is not fetched every two seconds;
    a server that answers 405 to HEAD is still, unambiguously, answering.

    stdlib urllib rather than httpx: eyeball's runtime dependencies are
    fastapi, uvicorn and fastmcp, and a status dot is not worth a fourth.
    It blocks, so it runs in a thread.
    """

    def check() -> bool:
        request = urllib.request.Request(url, method="HEAD")
        try:
            with urllib.request.urlopen(request, timeout=timeout):
                return True
        except urllib.error.HTTPError:
            return True
        except Exception:
            return False

    return await asyncio.to_thread(check)


def fingerprint(status: list[dict]) -> str:
    """Change token for the SSE stream.

    Only the fields a human would notice changing. pid and started_at are
    excluded deliberately: uptime moves on every tick, and including it
    would push an event every two seconds forever.
    """
    return json.dumps(
        [[r["name"], r["state"], r["ours"], r["exit_code"]] for r in status],
        sort_keys=True,
    )
```

Add to `Supervisor`:

```python
    async def status(self, services: list[Service]) -> list[dict]:
        """One row per declared service, in declaration order.

        The resolution rule, in one place: **the probe outranks the
        process.** A service whose process exited while something else
        still answers its url is `up` with `ours: false` — the port is
        held, so the page is there to look at, and the useful affordance is
        the stop-by-hand command rather than a Start button that will fail
        to bind. `exited` is reserved for "nothing is answering and the
        thing we started is gone", and the exit code stays visible either
        way.
        """
        answers = await asyncio.gather(
            *(probe(s.url) if s.url else _no_url() for s in services)
        )

        rows = []
        for service, answered in zip(services, answers):
            owned = self.owned(service.name)
            record = self.record(service.name)
            code = self.exit_code(service.name)

            if answered is True:
                state = "up"
            elif owned is not None:
                state = "starting" if service.url else "up"
            elif record is not None or code is not None:
                state = "exited"
            else:
                state = "down"

            rows.append({
                "name": service.name,
                "start": service.start,
                "stop": service.stop,
                "cwd": service.cwd,
                "cwd_abs": str(resolved_cwd(service, self.repo_root)),
                "url": service.url,
                "instructions": service.instructions,
                "state": state,
                "ours": owned is not None,
                "pid": owned.pid if owned else None,
                "started_at": owned.started_at if owned else None,
                "exit_code": code,
            })
        return rows
```

and this module-level helper beside `probe`:

```python
async def _no_url() -> None:
    """A service without a url has no probe answer — not a negative one."""
    return None
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_supervisor.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/supervisor.py tests/test_supervisor.py
git commit -m "feat: service status from an HTTP probe plus process state

The probe outranks the process: if something is still answering the url,
the page is there to look at and the human needs the stop-by-hand
command, not a Start button that will fail to bind."
```

---
### Task 5: The HTTP routes

**Files:**
- Modify: `src/eyeball/errors.py`
- Modify: `src/eyeball/api.py`
- Create: `tests/test_api_services.py`

**Interfaces:**
- Consumes: `services.load`, `services.Invalid`, `services.Service`, `Supervisor` (`adopt`, `owned`, `start`, `stop`, `status`, `tail`), `supervisor.DEFAULT_TAIL_LINES`.
- Produces:
  - `errors.Conflict(EyeballError)` → 409.
  - `api.create_app(eyeball_dir, supervisor=None) -> FastAPI` — the second parameter is injectable so tests can substitute a stub, exactly as `_event_stream`'s `poll_seconds` already is. When omitted, a real `Supervisor` is built and `adopt()`ed.
  - Routes `GET /api/services`, `POST /api/services/{name}/start`, `POST /api/services/{name}/stop`, `GET /api/services/{name}/logs?lines=`.

**Why the tests use a stub supervisor:** real spawning is already covered end-to-end in `tests/test_supervisor.py`. `TestClient` drives the app on an event loop in a worker thread, and creating subprocesses from a non-main-thread loop is version-sensitive on Python 3.12. Substituting a stub keeps these tests about routing, guards and status codes — which is what they are for — and keeps them fast.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_api_services.py`:

```python
import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}


class StubSupervisor:
    """Records what the routes asked for. Spawns nothing."""

    def __init__(self):
        self.started = []
        self.stopped = []
        self.owned_names = set()
        self.logs = ""
        self.tail_lines = None

    def adopt(self):
        return []

    def owned(self, name):
        return name if name in self.owned_names else None

    async def start(self, service):
        self.started.append(service)
        self.owned_names.add(service.name)

    async def stop(self, name):
        self.stopped.append(name)
        self.owned_names.discard(name)

    async def status(self, services):
        return [{
            "name": s.name, "start": s.start, "stop": s.stop, "cwd": s.cwd,
            "cwd_abs": f"/abs/{s.cwd}", "url": s.url,
            "instructions": s.instructions,
            "state": "up" if s.name in self.owned_names else "down",
            "ours": s.name in self.owned_names,
            "pid": None, "started_at": None, "exit_code": None,
        } for s in services]

    def tail(self, name, lines=200):
        self.tail_lines = lines
        return self.logs


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": "npm run dev", "stop": "pkill -f vite",
         "url": "http://localhost:3000", "instructions": "Vite."},
        {"name": "worker", "start": "make worker"},
    ]}))
    return d


@pytest.fixture
def stub():
    return StubSupervisor()


@pytest.fixture
def client(eyeball_dir, stub):
    return TestClient(api.create_app(eyeball_dir, supervisor=stub), headers=DASHBOARD)


@pytest.fixture
def drive_by(eyeball_dir, stub):
    return TestClient(api.create_app(eyeball_dir, supervisor=stub))


def test_list_returns_every_declared_service(client):
    body = client.get("/api/services").json()

    assert [s["name"] for s in body["services"]] == ["web", "worker"]
    assert body["error"] is None
    assert body["services"][0]["instructions"] == "Vite."


def test_list_reports_a_broken_file_instead_of_failing(client, eyeball_dir):
    (eyeball_dir / "services.json").write_text('{"services": [{"name": "a",}]}')

    body = client.get("/api/services").json()

    assert body["services"] == []
    assert "services.json" in body["error"]


def test_list_is_readable_without_the_dashboard_header(drive_by):
    assert drive_by.get("/api/services").status_code == 200


def test_start_runs_the_declared_command(client, stub):
    response = client.post("/api/services/web/start")

    assert response.status_code == 200
    assert [s.start for s in stub.started] == ["npm run dev"]
    assert response.json()["state"] == "up"


def test_start_ignores_any_command_in_the_request_body(client, stub):
    """The invariant: the browser names a service, never a command."""
    client.post("/api/services/web/start", json={"start": "touch /tmp/pwned"})

    assert [s.start for s in stub.started] == ["npm run dev"]


def test_start_refuses_a_caller_that_is_not_the_dashboard(drive_by, stub):
    assert drive_by.post("/api/services/web/start").status_code == 403
    assert stub.started == []


def test_stop_refuses_a_caller_that_is_not_the_dashboard(drive_by, stub):
    stub.owned_names.add("web")

    assert drive_by.post("/api/services/web/stop").status_code == 403
    assert stub.stopped == []


def test_stop_stops_a_service_we_own(client, stub):
    stub.owned_names.add("web")

    assert client.post("/api/services/web/stop").status_code == 200
    assert stub.stopped == ["web"]


def test_stop_conflicts_on_a_service_we_did_not_start(client, stub):
    response = client.post("/api/services/web/stop")

    assert response.status_code == 409
    assert "did not start" in response.json()["detail"]
    assert stub.stopped == []


def test_an_unknown_service_is_a_404(client):
    assert client.post("/api/services/nope/start").status_code == 404
    assert client.post("/api/services/nope/stop").status_code == 404
    assert client.get("/api/services/nope/logs").status_code == 404


def test_logs_return_the_tail_as_plain_text(client, stub):
    stub.logs = "listening on :3000\n"

    response = client.get("/api/services/web/logs")

    assert response.status_code == 200
    assert response.text == "listening on :3000\n"
    assert response.headers["content-type"].startswith("text/plain")
    assert stub.tail_lines == 200


def test_logs_pass_the_requested_line_count_through(client, stub):
    client.get("/api/services/web/logs?lines=12")

    assert stub.tail_lines == 12


def test_logs_require_the_dashboard_header(drive_by):
    assert drive_by.get("/api/services/web/logs").status_code == 403
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_api_services.py -v`
Expected: FAIL — `TypeError: create_app() got an unexpected keyword argument 'supervisor'`.

- [ ] **Step 3: Add the `Conflict` error**

Append to `src/eyeball/errors.py`:

```python
class Conflict(EyeballError):
    """Well-formed request, wrong state of the world.

    Distinct from ValidationError because the caller did nothing wrong:
    asking eyeball to stop a service it never started is a reasonable
    request with an answer of "not mine to stop".
    """
```

- [ ] **Step 4: Wire the routes**

In `src/eyeball/api.py`, extend the imports:

```python
from . import config, services as services_mod, store, supervisor as supervisor_mod
from .errors import (
    Conflict,
    NotFound,
    PermissionDenied,
    TransitionError,
    ValidationError,
)
```

Change the signature and add the supervisor, immediately after `app.add_middleware(_NosniffMiddleware)`:

```python
def create_app(eyeball_dir: Path, supervisor=None) -> FastAPI:
    ...
    # Injectable for the same reason `_event_stream`'s poll interval is:
    # the tests for these routes are about guards and status codes, and
    # they should not spawn processes to exercise them.
    if supervisor is None:
        supervisor = supervisor_mod.Supervisor(eyeball_dir)
        supervisor.adopt()
    app.state.supervisor = supervisor
```

Add the `Conflict` handler beside the others:

```python
    @app.exception_handler(Conflict)
    async def _conflict(_: Request, exc: Conflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})
```

Add the routes, before `_mount_static(app)`:

```python
    def _require_service(name: str) -> services_mod.Service:
        for service in services_mod.load(eyeball_dir):
            if service.name == name:
                return service
        raise NotFound(f"no service named {name!r} in .eyeball/services.json")

    @app.get("/api/services")
    async def list_services():
        """Every declared service with its live status.

        A broken services file comes back as `error` with an empty list
        rather than a 4xx: the dashboard asked a perfectly good question,
        and the useful answer is the parse error rendered in the strip
        where the services would have been.
        """
        try:
            declared = services_mod.load(eyeball_dir)
        except services_mod.Invalid as exc:
            return {"services": [], "error": str(exc)}
        return {"services": await supervisor.status(declared), "error": None}

    @app.post(
        "/api/services/{name}/start", dependencies=[Depends(_from_the_dashboard)]
    )
    async def start_service(name: str):
        """Start a declared service.

        Takes no request body, and that is the point: the browser names a
        service, and the command comes from `.eyeball/services.json` on
        disk. A route that accepted a command would make this a remote
        shell on a well-known localhost port.
        """
        service = _require_service(name)
        await supervisor.start(service)
        return (await supervisor.status([service]))[0]

    @app.post(
        "/api/services/{name}/stop", dependencies=[Depends(_from_the_dashboard)]
    )
    async def stop_service(name: str):
        service = _require_service(name)
        if supervisor.owned(name) is None:
            raise Conflict(
                f"eyeball did not start {name!r}, so it will not stop it — "
                f"run its stop command yourself."
            )
        await supervisor.stop(name)
        return (await supervisor.status([service]))[0]

    @app.get(
        "/api/services/{name}/logs", dependencies=[Depends(_from_the_dashboard)]
    )
    def service_logs(name: str, lines: int = supervisor_mod.DEFAULT_TAIL_LINES):
        _require_service(name)
        return PlainTextResponse(supervisor.tail(name, lines))
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_api_services.py -v`
Expected: all PASS.

- [ ] **Step 6: Run the whole backend suite**

Run: `uv run pytest -q`
Expected: PASS. `create_app`'s new parameter has a default, so every existing caller is unaffected.

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/errors.py src/eyeball/api.py tests/test_api_services.py
git commit -m "feat: service routes for status, start, stop and logs

Start and stop take no request body. The browser names a service; the
command comes from the file on disk. A route that accepted a command
would make this a remote shell on a well-known localhost port."
```

---
### Task 6: Push status changes over the existing SSE stream

**Files:**
- Modify: `src/eyeball/api.py` (`_event_stream`, the `/api/events` route)
- Modify: `tests/test_events.py` (append)

**Interfaces:**
- Consumes: `supervisor.fingerprint`, `Supervisor.status`, `services.load`.
- Produces: `api._event_stream(db_path, poll_seconds=POLL_SECONDS, services_snapshot=None)` — `services_snapshot` is an `async () -> str` callable; when `None` the stream behaves exactly as before. Emits `event: services` frames whose `data` is `{"token": "<fingerprint>"}`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_events.py`:

```python
def test_a_services_frame_follows_the_tasks_frame(db_path):
    store.init_db(db_path)

    async def snapshot():
        return "steady"

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            return await _next_frame(gen), await _next_frame(gen)
        finally:
            await gen.aclose()

    tasks_frame, services_frame = asyncio.run(run())

    assert tasks_frame.startswith("event: tasks\n")
    assert services_frame.startswith("event: services\n")
    assert json.loads(services_frame.split("data: ", 1)[1])["token"] == "steady"


def test_a_services_frame_is_pushed_when_the_status_moves(db_path):
    store.init_db(db_path)
    current = {"value": "down"}

    async def snapshot():
        return current["value"]

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            await _next_frame(gen)   # services, first time
            current["value"] = "up"
            return await _next_frame(gen)
        finally:
            await gen.aclose()

    frame = asyncio.run(run())

    assert frame.startswith("event: services\n")
    assert json.loads(frame.split("data: ", 1)[1])["token"] == "up"


def test_a_steady_status_does_not_push_every_tick(db_path):
    """Otherwise uptime alone would make this a two-second heartbeat."""
    store.init_db(db_path)

    async def snapshot():
        return "steady"

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01, services_snapshot=snapshot)
        try:
            await _next_frame(gen)   # tasks
            await _next_frame(gen)   # services
            return await _next_frame(gen, timeout=2.0)
        finally:
            await gen.aclose()

    assert asyncio.run(run()).startswith(":")


def test_the_stream_is_unchanged_without_a_services_snapshot(db_path):
    store.init_db(db_path)

    async def run():
        gen = api._event_stream(db_path, poll_seconds=0.01)
        try:
            return await _next_frame(gen), await _next_frame(gen, timeout=2.0)
        finally:
            await gen.aclose()

    first, second = asyncio.run(run())

    assert first.startswith("event: tasks\n")
    assert second.startswith(":")
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_events.py -v`
Expected: FAIL — `_event_stream() got an unexpected keyword argument 'services_snapshot'`.

- [ ] **Step 3: Teach the stream a second fingerprint**

Replace the body of `_event_stream` in `src/eyeball/api.py` with:

```python
async def _event_stream(
    db_path: Path,
    poll_seconds: float = POLL_SECONDS,
    services_snapshot=None,
):
    """Poll cheap fingerprints and push a frame whenever one moves.

    Two of them now: the tasks table, written by a separate MCP process,
    and the services status, which mixes process liveness with an HTTP
    probe. Both live on the same tick so there is exactly one prober no
    matter how many browser tabs are open — a per-tab poll would hit the
    human's dev server once every two seconds per tab.

    `services_snapshot` is an async callable returning a fingerprint
    string, or None, in which case this behaves exactly as it did before
    services existed. `poll_seconds` stays injectable so tests drive it in
    milliseconds instead of waiting on wall-clock seconds.
    """
    last_token = None
    last_services = None
    keepalive_ticks = 0
    while True:
        conn = store.connect(db_path)
        try:
            token = store.change_token(conn)
        finally:
            conn.close()

        pushed = False
        if token != last_token:
            last_token = token
            pushed = True
            yield f"event: tasks\ndata: {json.dumps({'token': token})}\n\n"

        if services_snapshot is not None:
            snapshot = await services_snapshot()
            if snapshot != last_services:
                last_services = snapshot
                pushed = True
                yield f"event: services\ndata: {json.dumps({'token': snapshot})}\n\n"

        if pushed:
            keepalive_ticks = 0
        else:
            keepalive_ticks += 1
            if keepalive_ticks >= 7:  # ~15s at a 2s poll
                keepalive_ticks = 0
                yield ": keepalive\n\n"
        await asyncio.sleep(poll_seconds)
```

- [ ] **Step 4: Feed it the real snapshot**

Replace the `/api/events` route in `create_app`:

```python
    @app.get("/api/events")
    async def events():
        async def services_snapshot() -> str:
            try:
                declared = services_mod.load(eyeball_dir)
            except services_mod.Invalid as exc:
                # A file that just became unparseable is itself a change
                # the strip needs to hear about.
                return f"invalid:{exc}"
            return supervisor_mod.fingerprint(await supervisor.status(declared))

        return StreamingResponse(
            _event_stream(db, services_snapshot=services_snapshot),
            media_type="text/event-stream",
        )
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_events.py -v`
Expected: all PASS, including the pre-existing ones.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/api.py tests/test_events.py
git commit -m "feat: push service status changes over the existing SSE stream

One prober on the server tick rather than one per open tab: a per-tab
poll would hit the human's dev server every two seconds per tab. The
fingerprint excludes uptime, or a steady service would push forever."
```

---

### Task 7: CLI wiring and the honest exit line

**Files:**
- Modify: `src/eyeball/cli.py` (`cmd_serve`)
- Modify: `tests/test_cli.py` (append)

**Interfaces:**
- Consumes: `api.create_app` (which now builds and adopts a `Supervisor`), `Supervisor.adopt`.
- Produces: `cli._still_running_notice(names: list[str]) -> str | None` — the sentence printed on exit, or `None` when nothing is running. Pure, so it is testable without starting a server.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cli.py`:

```python
def test_no_notice_when_nothing_is_running():
    assert cli._still_running_notice([]) is None


def test_the_notice_names_what_survives_and_says_it_was_deliberate():
    notice = cli._still_running_notice(["web", "worker"])

    assert "web" in notice and "worker" in notice
    assert "does not stop" in notice
```

(If `tests/test_cli.py` does not already `import cli`, add `from eyeball import cli` at the top — check the file's existing import style first and match it.)

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_cli.py -k notice -v`
Expected: FAIL — `AttributeError: module 'eyeball.cli' has no attribute '_still_running_notice'`.

- [ ] **Step 3: Add the notice and hold on to the app**

In `src/eyeball/cli.py`, add above `cmd_serve`:

```python
def _still_running_notice(names: list[str]) -> str | None:
    """What to say on the way out.

    Eyeball deliberately leaves services running when it exits — the human
    was mid-review and their dev server should outlive a Ctrl+C on the
    dashboard. Saying so is the difference between that and a leak.
    """
    if not names:
        return None
    return (
        "Still running: "
        + ", ".join(names)
        + " — eyeball does not stop services when it exits."
    )
```

In `cmd_serve`, give the dashboard app a name so its supervisor is reachable:

```python
    dashboard_app = api.create_app(eyeball_dir)
    dashboard = uvicorn.Server(
        uvicorn.Config(
            dashboard_app,
            host=args.host,
            port=port,
            log_level="warning",
        )
    )
```

and extend the existing `finally` block at the end of `cmd_serve`:

```python
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
        # adopt() re-verifies every recorded pid, so this reports what is
        # genuinely still up rather than what we once started.
        notice = _still_running_notice(dashboard_app.state.supervisor.adopt())
        if notice:
            print(notice)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_cli.py -v`
Expected: all PASS.

- [ ] **Step 5: Check the whole backend suite still passes**

Run: `uv run pytest -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/cli.py tests/test_cli.py
git commit -m "feat: name the services still running when eyeball exits

Leaving them up is deliberate — a Ctrl+C on the dashboard should not
take the human's dev server with it — so the exit says which ports are
still held rather than letting it look like a leak."
```

---
### Task 8: Frontend types, status mapping and API client

**Files:**
- Modify: `web/src/types.ts`
- Create: `web/src/lib/services.ts`
- Create: `web/src/lib/services.test.ts`
- Modify: `web/src/lib/api.ts`

**Interfaces:**
- Consumes: the `GET /api/services` response shape from Task 5.
- Produces:
  - `types.ServiceState = 'down' | 'starting' | 'up' | 'exited'`
  - `types.Service` — `{name, start, stop, cwd, cwd_abs, url, instructions: string; state: ServiceState; ours: boolean; pid: number | null; started_at: string | null; exit_code: number | null}`
  - `lib/services.ts`: `ToggleAction = 'start' | 'stop' | 'copy-stop'`, `toggleAction`, `toggleLabel`, `statusLabel`, `startCommand`, `stopCommand`.
  - `lib/api.ts`: `fetchServices()`, `startService(name)`, `stopService(name)`, `fetchServiceLogs(name, lines?)`, and `subscribe({tasks?, services?})` — **the shape of `subscribe` changes**; Task 9 updates its only caller.

- [ ] **Step 1: Write the failing tests**

Create `web/src/lib/services.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { startCommand, statusLabel, stopCommand, toggleAction, toggleLabel } from './services'
import type { Service } from '../types'

function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web', start: 'npm run dev', stop: '', cwd: 'apps/web',
    cwd_abs: '/repo/apps/web', url: 'http://localhost:3000', instructions: '',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    ...over,
  }
}

describe('toggleAction', () => {
  it('offers to start a service that is down', () => {
    expect(toggleAction(service({ state: 'down' }))).toBe('start')
  })

  it('offers to start a service that died', () => {
    expect(toggleAction(service({ state: 'exited', exit_code: 1 }))).toBe('start')
  })

  it('offers to stop a service we own', () => {
    expect(toggleAction(service({ state: 'up', ours: true }))).toBe('stop')
  })

  it('offers to stop a service we own but is still starting', () => {
    expect(toggleAction(service({ state: 'starting', ours: true }))).toBe('stop')
  })

  it('never offers to kill a process we did not start', () => {
    expect(toggleAction(service({ state: 'up', ours: false }))).toBe('copy-stop')
    expect(toggleLabel(service({ state: 'up', ours: false }))).toBe('Copy stop command')
  })
})

describe('statusLabel', () => {
  it('names the exit code when there is one', () => {
    expect(statusLabel(service({ state: 'exited', exit_code: 7 }))).toBe('exited 7')
  })

  it('says plain "exited" when the code is unknown, as after a restart', () => {
    expect(statusLabel(service({ state: 'exited', exit_code: null }))).toBe('exited')
  })

  it('passes the other states through', () => {
    expect(statusLabel(service({ state: 'starting' }))).toBe('starting')
  })
})

describe('the copyable commands', () => {
  it('prefixes the absolute directory, because a human pastes this', () => {
    expect(startCommand(service())).toBe('cd /repo/apps/web && npm run dev')
  })

  it('is empty when no stop command was declared', () => {
    expect(stopCommand(service())).toBe('')
  })

  it('prefixes the stop command the same way', () => {
    expect(stopCommand(service({ stop: 'pkill -f vite' })))
      .toBe('cd /repo/apps/web && pkill -f vite')
  })
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `./services`.

- [ ] **Step 3: Add the types**

Append to `web/src/types.ts`:

```ts
export type ServiceState = 'down' | 'starting' | 'up' | 'exited'

export interface Service {
  name: string
  start: string
  stop: string
  cwd: string
  cwd_abs: string
  url: string
  instructions: string
  state: ServiceState
  /** True only while eyeball holds a verified live pid for this service. */
  ours: boolean
  pid: number | null
  started_at: string | null
  exit_code: number | null
}
```

- [ ] **Step 4: Write `web/src/lib/services.ts`**

```ts
import type { Service } from '../types'

export type ToggleAction = 'start' | 'stop' | 'copy-stop'

/** What the one button on a service row should do.
 *
 * `copy-stop` is the case worth naming: the service is answering, but
 * eyeball did not start it — the human ran it in their own terminal, or
 * eyeball restarted and could not re-adopt it. Eyeball never kills a
 * process it did not start, so the button hands over the command instead
 * of pretending it can do it. */
export function toggleAction(service: Service): ToggleAction {
  if (service.ours) return 'stop'
  if (service.state === 'up') return 'copy-stop'
  return 'start'
}

export function toggleLabel(service: Service): string {
  const action = toggleAction(service)
  if (action === 'stop') return 'Stop'
  if (action === 'copy-stop') return 'Copy stop command'
  return 'Start'
}

export function statusLabel(service: Service): string {
  if (service.state !== 'exited') return service.state
  // No code means it died while eyeball was not running to catch it.
  return service.exit_code === null ? 'exited' : `exited ${service.exit_code}`
}

/** The command in the form a human pastes into a fresh terminal.
 *
 * Eyeball itself never runs this string — it sets the child's working
 * directory instead, so a path with a space in it needs no quoting. The
 * `cd` prefix exists only for the copy button. */
export function startCommand(service: Service): string {
  return `cd ${service.cwd_abs} && ${service.start}`
}

export function stopCommand(service: Service): string {
  return service.stop ? `cd ${service.cwd_abs} && ${service.stop}` : ''
}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd web && npm test`
Expected: all PASS.

- [ ] **Step 6: Extend the API client**

Append to `web/src/lib/api.ts` (and add `Service` to the existing type import at the top):

```ts
export function fetchServices() {
  return json<{ services: Service[]; error: string | null }>(fetch('/api/services'))
}

/** Start a declared service.
 *
 * No body, deliberately: the server takes the command from
 * `.eyeball/services.json`, and a request that could carry one would make
 * the dashboard a remote shell. */
export function startService(name: string) {
  return json<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/start`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
    }),
  )
}

export function stopService(name: string) {
  return json<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/stop`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
    }),
  )
}

export function fetchServiceLogs(name: string, lines = 200) {
  return fetch(
    `/api/services/${encodeURIComponent(name)}/logs?lines=${lines}`,
    { headers: DASHBOARD_HEADERS },
  ).then(r => {
    if (!r.ok) throw new Error('could not load the log')
    return r.text()
  })
}
```

Replace `subscribe` with:

```ts
/** Subscribe to server-pushed change notifications. Returns an unsubscribe fn.
 *
 * Two event names on one stream: `tasks` when the queue moves, `services`
 * when a service's status does. One EventSource, because the server pushes
 * both off the same tick. */
export function subscribe(handlers: {
  tasks?: () => void
  services?: () => void
}): () => void {
  const source = new EventSource('/api/events')
  if (handlers.tasks) source.addEventListener('tasks', handlers.tasks)
  if (handlers.services) source.addEventListener('services', handlers.services)
  return () => source.close()
}
```

- [ ] **Step 7: Verify the frontend tests and the type check**

Run: `cd web && npm test && npx tsc -b --noEmit`
Expected: tests PASS. `tsc` reports one error in `App.tsx` — `subscribe(refresh)` no longer matches. Task 9 fixes it; leave it failing here and say so in the commit.

- [ ] **Step 8: Commit**

```bash
git add web/src/types.ts web/src/lib/services.ts web/src/lib/services.test.ts web/src/lib/api.ts
git commit -m "feat(web): service types, status mapping and API client

subscribe() now takes named handlers so one EventSource carries both the
tasks and services events. App.tsx does not compile until the next
commit wires it up."
```

---

### Task 9: The services strip

**Files:**
- Create: `web/src/components/ServicesStrip.tsx`
- Modify: `web/src/App.tsx`
- Modify: `web/src/styles.css`

**Interfaces:**
- Consumes: `api.fetchServices/startService/stopService/fetchServiceLogs/subscribe`, `lib/services` helpers, `types.Service`.
- Produces: `<ServicesStrip services={Service[]} error={string | null} onChanged={() => void} />`. It owns the tab selection, the collapse state, the copy feedback and the log disclosure; the parent owns the data and the refetch.

- [ ] **Step 1: Write `web/src/components/ServicesStrip.tsx`**

```tsx
import { useEffect, useState } from 'react'
import * as api from '../lib/api'
import {
  startCommand, statusLabel, stopCommand, toggleAction, toggleLabel,
} from '../lib/services'
import type { Service } from '../types'

const COLLAPSE_KEY = 'eyeball.services.open'

interface Props {
  services: Service[]
  error: string | null
  onChanged: () => void
}

/**
 * The app under review, and the two things a human wants from it: a
 * button, and the truth about whether it is running.
 *
 * The buttons column and the tabs both list every service on purpose —
 * the column is for acting without losing your place, the tab is for
 * reading. Acting on a service focuses its tab, so you end up looking at
 * the logs of the thing you just clicked.
 */
export function ServicesStrip({ services, error, onChanged }: Props) {
  const [open, setOpen] = useState(
    () => window.localStorage.getItem(COLLAPSE_KEY) !== 'closed',
  )
  const [selected, setSelected] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [copied, setCopied] = useState<string | null>(null)
  const [showLogs, setShowLogs] = useState(false)
  const [logs, setLogs] = useState<string | null>(null)

  const active =
    services.find(s => s.name === selected) ?? services[0] ?? null

  useEffect(() => {
    window.localStorage.setItem(COLLAPSE_KEY, open ? 'open' : 'closed')
  }, [open])

  // A log belongs to the service it was read from.
  useEffect(() => {
    setShowLogs(false)
    setLogs(null)
  }, [active?.name])

  // ...and it opens itself when a service dies. "exited 1" with the
  // reason one click away is the case this panel exists for. Written as
  // its own effect so it can only ever open the log — folding it into the
  // reset above would slam shut a log the human opened, every time a
  // status changed underneath them.
  useEffect(() => {
    if (active?.state === 'exited') setShowLogs(true)
  }, [active?.name, active?.state])

  // `services` is in the dependency list so the tail refreshes whenever the
  // status snapshot does — which is what the SSE tick gives us — without a
  // timer of its own.
  useEffect(() => {
    if (!showLogs || !active) return
    let cancelled = false
    api.fetchServiceLogs(active.name)
      .then(text => { if (!cancelled) setLogs(text || '(nothing logged yet)') })
      .catch(() => { if (!cancelled) setLogs('could not load the log') })
    return () => { cancelled = true }
  }, [showLogs, active?.name, services])

  async function copy(text: string, key: string) {
    try {
      await window.navigator.clipboard.writeText(text)
      setCopied(key)
      window.setTimeout(() => setCopied(null), 1500)
    } catch {
      setFailure('could not copy — select the command and copy it by hand')
    }
  }

  async function toggle(service: Service) {
    setSelected(service.name)
    setFailure(null)
    const action = toggleAction(service)
    if (action === 'copy-stop') {
      const command = stopCommand(service)
      if (!command) {
        setFailure(
          `${service.name} is running but eyeball did not start it, and no ` +
          `stop command is declared. Stop it where you started it.`,
        )
        return
      }
      await copy(command, `stop:${service.name}`)
      return
    }
    setBusy(service.name)
    try {
      if (action === 'start') await api.startService(service.name)
      else await api.stopService(service.name)
      onChanged()
    } catch (e) {
      setFailure(e instanceof Error ? e.message : 'could not change the service')
    } finally {
      setBusy(null)
    }
  }

  return (
    <section className={'services' + (open ? '' : ' services--closed')}>
      <div className="services-head">
        <button className="link-button" onClick={() => setOpen(v => !v)}>
          {open ? 'Hide services' : `Services (${services.length})`}
        </button>
        {failure && <span className="error">{failure}</span>}
      </div>

      {open && error && <p className="services-broken">{error}</p>}

      {open && !error && services.length === 0 && (
        <p className="services-empty">
          No services declared. Ask your coding agent to write
          {' '}<code>.eyeball/services.json</code> — the eyeball skill tells it how.
        </p>
      )}

      {open && !error && services.length > 0 && (
        <div className="services-body">
          <ul className="services-list">
            {services.map(service => (
              <li key={service.name}>
                <button
                  className={
                    'service-row' +
                    (service.name === active?.name ? ' service-row--on' : '')
                  }
                  onClick={() => setSelected(service.name)}
                >
                  <span className={`dot dot--${service.state}`} aria-hidden="true" />
                  <span className="service-name">{service.name}</span>
                </button>
                <button
                  className="button service-toggle"
                  disabled={busy === service.name}
                  onClick={() => toggle(service)}
                >
                  {copied === `stop:${service.name}` ? 'Copied' : toggleLabel(service)}
                </button>
              </li>
            ))}
          </ul>

          {active && (
            <div className="service-detail">
              <div className="service-tabs" role="tablist">
                {services.map(service => (
                  <button
                    key={service.name}
                    role="tab"
                    aria-selected={service.name === active.name}
                    className={
                      'service-tab' +
                      (service.name === active.name ? ' service-tab--on' : '')
                    }
                    onClick={() => setSelected(service.name)}
                  >
                    {service.name}
                  </button>
                ))}
              </div>

              <div className="service-panes">
                <div className="service-status">
                  <p className={`pill pill--${active.state}`}>{statusLabel(active)}</p>
                  <dl className="service-facts">
                    <dt>started by</dt>
                    <dd>{active.ours ? 'eyeball' : 'not eyeball'}</dd>
                    {active.url && (
                      <>
                        <dt>url</dt>
                        <dd>
                          <a href={active.url} target="_blank" rel="noreferrer">
                            {active.url}
                          </a>
                        </dd>
                      </>
                    )}
                    {active.pid !== null && (
                      <>
                        <dt>pid</dt>
                        <dd>{active.pid}</dd>
                      </>
                    )}
                    {active.started_at && (
                      <>
                        <dt>since</dt>
                        <dd>{active.started_at}</dd>
                      </>
                    )}
                  </dl>
                  <button className="link-button" onClick={() => setShowLogs(v => !v)}>
                    {showLogs ? 'Hide log' : 'Log'}
                  </button>
                  {showLogs && (
                    <pre className="service-log">{logs ?? 'loading…'}</pre>
                  )}
                </div>

                <div className="service-instructions">
                  {active.instructions && <p>{active.instructions}</p>}
                  <p className="service-command-label">start</p>
                  <div className="service-command">
                    <code>{startCommand(active)}</code>
                    <button
                      className="link-button"
                      onClick={() => copy(startCommand(active), `start:${active.name}`)}
                    >
                      {copied === `start:${active.name}` ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                  {stopCommand(active) && (
                    <>
                      <p className="service-command-label">stop</p>
                      <div className="service-command">
                        <code>{stopCommand(active)}</code>
                        <button
                          className="link-button"
                          onClick={() => copy(stopCommand(active), `stop:${active.name}`)}
                        >
                          {copied === `stop:${active.name}` ? 'Copied' : 'Copy'}
                        </button>
                      </div>
                    </>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
```

- [ ] **Step 2: Wire it into `web/src/App.tsx`**

Add to the imports:

```tsx
import { ServicesStrip } from './components/ServicesStrip'
import type { Config, Counts, Service, Task } from './types'
```

Add state and a loader beside the existing ones:

```tsx
  const [services, setServices] = useState<Service[]>([])
  const [servicesError, setServicesError] = useState<string | null>(null)

  const refreshServices = useCallback(async () => {
    try {
      const body = await api.fetchServices()
      setServices(body.services)
      setServicesError(body.error)
    } catch {
      // A dashboard that cannot reach its own API has a louder problem,
      // already shown by the task refresh. Do not stack a second banner.
      setServicesError(null)
    }
  }, [])
```

Replace the mount effect's subscription:

```tsx
  useEffect(() => {
    refresh()
    refreshServices()
    api.getConfig()
      .then(setConfig)
      .catch(e => setError(e instanceof Error ? e.message : 'failed to load config'))
    return api.subscribe({ tasks: refresh, services: refreshServices })
  }, [refresh, refreshServices])
```

Render the strip immediately after `</header>`:

```tsx
      <ServicesStrip
        services={services}
        error={servicesError}
        onChanged={refreshServices}
      />
```

- [ ] **Step 3: Add the styles**

In `web/src/styles.css`, change the app grid to make room for the strip:

```css
.app { display: grid; grid-template-columns: 360px 1fr;
  grid-template-rows: auto auto 1fr; height: 100vh; }
```

and append:

```css
.services { grid-column: 1 / -1; border-bottom: 1px solid var(--line);
  background: var(--bg-rail); max-height: 42vh; overflow-y: auto; }
.services-head { display: flex; align-items: center; gap: 12px;
  padding: 6px 16px; }
.services-head .link-button { margin-left: 0; }
.services-broken { color: var(--fail); font-size: 13px; margin: 0; padding: 0 16px 12px; }
.services-empty { color: var(--muted); font-size: 13px; margin: 0; padding: 0 16px 12px; }
.services-empty code { font-family: var(--mono); font-size: 12px; }

.services-body { display: grid; grid-template-columns: 33% 1fr; gap: 16px;
  padding: 0 16px 14px; }

.services-list { list-style: none; margin: 0; padding: 0; }
.services-list li { display: flex; align-items: center; gap: 8px;
  padding: 3px 0; }
.service-row { flex: 1; display: flex; align-items: center; gap: 8px;
  background: none; border: 0; color: var(--text); font: inherit;
  text-align: left; padding: 4px 6px; border-radius: 4px; cursor: pointer; }
.service-row:hover { background: #21212880; }
.service-row--on { background: #26262e; }
.service-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.service-toggle { font-size: 13px; padding: 4px 12px; }

.dot { width: 8px; height: 8px; border-radius: 50%; flex: none;
  background: var(--muted); }
.dot--up { background: #5c9e6b; }
.dot--starting { background: var(--accent); }
.dot--exited { background: var(--fail); }
.dot--down { background: #4a4a55; }

.service-detail { min-width: 0; }
.service-tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--line);
  margin-bottom: 10px; overflow-x: auto; }
.service-tab { background: none; border: 0; border-bottom: 2px solid transparent;
  color: var(--muted); font: inherit; font-size: 13px; padding: 6px 10px;
  cursor: pointer; white-space: nowrap; }
.service-tab:hover { color: var(--text); }
.service-tab--on { color: var(--accent); border-bottom-color: var(--accent); }

.service-panes { display: grid; grid-template-columns: 1fr 1fr; gap: 20px;
  min-width: 0; }
.service-status, .service-instructions { min-width: 0; font-size: 13px; }
.service-instructions p { margin: 0 0 8px; }

.pill { display: inline-block; margin: 0 0 8px; padding: 2px 10px;
  border: 1px solid var(--line); border-radius: 999px;
  font-family: var(--mono); font-size: 12px; }
.pill--up { border-color: #5c9e6b; color: #5c9e6b; }
.pill--starting { border-color: var(--accent); color: var(--accent); }
.pill--exited { border-color: var(--fail); color: var(--fail); }
.pill--down { color: var(--muted); }

.service-facts { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px;
  margin: 0 0 8px; }
.service-facts dt { color: var(--muted); }
.service-facts dd { margin: 0; font-family: var(--mono); font-size: 12px;
  overflow: hidden; text-overflow: ellipsis; }
.service-facts a { color: var(--accent); }

.service-log { max-height: 180px; overflow: auto; margin: 8px 0 0;
  background: var(--bg); border: 1px solid var(--line); border-radius: 4px;
  color: var(--text); font-family: var(--mono); font-size: 12px;
  line-height: 1.5; padding: 8px 10px; white-space: pre-wrap; }

.service-command-label { color: var(--muted); font-size: 12px;
  text-transform: uppercase; letter-spacing: .08em; margin: 0 0 2px; }
.service-command { display: flex; align-items: baseline; gap: 10px;
  margin-bottom: 10px; }
.service-command code { flex: 1; background: var(--bg); border: 1px solid var(--line);
  border-radius: 4px; font-family: var(--mono); font-size: 12px;
  padding: 5px 8px; overflow-x: auto; white-space: pre; }
.service-command .link-button { margin-left: 0; }
```

- [ ] **Step 4: Type-check and test**

Run: `cd web && npx tsc -b --noEmit && npm test && npm run lint`
Expected: all clean. The `subscribe` error from Task 8 is now resolved.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/ServicesStrip.tsx web/src/App.tsx web/src/styles.css
git commit -m "feat(web): services strip with per-service up/down, status and instructions

One button per service and a tab per service, because the column is for
acting without losing your place and the tab is for reading. A service
eyeball did not start gets the stop command to copy, never a kill."
```

---
### Task 10: Remove the dev-server iframe

**Files:**
- Create: `web/src/components/TaskPane.tsx`
- Create: `web/src/components/TaskPane.test.tsx`
- Modify: `web/src/components/PreviewPane.tsx`
- Modify: `web/src/App.tsx`
- Modify: `web/src/styles.css`
- Modify: `src/eyeball/install/SKILL.md`

**Interfaces:**
- Consumes: `queue.frameSrc`, `queue.hasPreview`, `types.Task`.
- Produces: `<TaskPane src={string} task={Task} />`. It renders no iframe. Title and "what to check" are **not** repeated here — `VerdictPanel` already renders them directly below.

- [ ] **Step 1: Write the failing test**

Create `web/src/components/TaskPane.test.tsx`:

```tsx
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { TaskPane } from './TaskPane'
import type { Task } from '../types'

function task(over: Partial<Task> = {}): Task {
  return {
    id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'Badge updates',
    status: 'pending', note: null, feature: null, priority: 'normal',
    branch: 'main', commit_sha: 'abcdef1234567890', files: [],
    created_at: '', updated_at: '', resolved_at: null,
    previews: [], verdict_preview_id: null,
    ...over,
  }
}

describe('TaskPane', () => {
  it('frames nothing at all', () => {
    const markup = renderToStaticMarkup(
      <TaskPane src="http://localhost:3000/cart" task={task()} />,
    )

    expect(markup).not.toContain('<iframe')
  })

  it('opens the page under review in a real tab', () => {
    const markup = renderToStaticMarkup(
      <TaskPane src="http://localhost:3000/cart" task={task()} />,
    )

    expect(markup).toContain('href="http://localhost:3000/cart"')
    expect(markup).toContain('target="_blank"')
  })

  it('lists the files the agent named, so you know what changed', () => {
    const markup = renderToStaticMarkup(
      <TaskPane
        src="http://localhost:3000/cart"
        task={task({ files: ['src/Cart.tsx'] })}
      />,
    )

    expect(markup).toContain('src/Cart.tsx')
  })
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `./TaskPane`.

- [ ] **Step 3: Write `web/src/components/TaskPane.tsx`**

```tsx
import type { Task } from '../types'

interface Props {
  src: string
  task: Task
}

/**
 * A dev-server task, with nothing framed.
 *
 * The iframe that used to live here rendered blank, and no version of it
 * could report why: browsers fire `load` on an iframe for error documents
 * too, so an X-Frame-Options refusal, a 404 and a dead dev server were
 * indistinguishable from a successful load. Everything that grew around
 * that — a 3.5-second timer, a "still blank?" hint, an unconditional
 * escape hatch — was scaffolding for a rectangle that mostly showed
 * nothing. Opening the real page in a real tab is what the human did
 * anyway.
 *
 * Title and "what to check" are deliberately absent: VerdictPanel renders
 * them immediately below this, and saying them twice on one screen reads
 * as two different instructions.
 */
export function TaskPane({ src, task }: Props) {
  const commit = task.commit_sha ? task.commit_sha.slice(0, 8) : null

  return (
    <div className="task-pane">
      <a className="button task-open" href={src} target="_blank" rel="noreferrer">
        Open {task.path} ↗
      </a>
      <code className="task-url">{src}</code>

      {task.files.length > 0 && (
        <div className="task-meta">
          <p className="task-meta-label">files</p>
          <ul>
            {task.files.map(file => (
              <li key={file}><code>{file}</code></li>
            ))}
          </ul>
        </div>
      )}

      {(task.branch || commit) && (
        <p className="task-origin">
          filed on {task.branch ?? 'an unknown branch'}
          {commit ? ` @ ${commit}` : ''}
        </p>
      )}
    </div>
  )
}
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `cd web && npm test`
Expected: all PASS.

- [ ] **Step 5: Make `PreviewPane` hosted-only**

In `web/src/components/PreviewPane.tsx`:

1. Delete the `LOAD_HINT_MS` constant, the `slow` state, the `timer` ref, the `useEffect` that sets the timer, the `onLoad` handler, and the trailing `{slow && !showSource && (...)}` paragraph.
2. Delete the `hosted` variable and every `hosted &&` guard — this component now only ever renders for a hosted preview.
3. The iframe's `sandbox` is now unconditional: `sandbox="allow-scripts"`.
4. Replace the component docstring with:

```tsx
/**
 * A hosted preview document, framed.
 *
 * This is the only iframe left. Dev-server pages are not framed at all
 * any more — that frame rendered blank and could not say why — but a
 * hosted preview is a document this tool served itself, from an origin it
 * controls, so it always renders.
 *
 * `sandbox="allow-scripts"` and nothing else. Adding `allow-same-origin`
 * alongside `allow-scripts` would hand agent-authored JavaScript a real
 * origin back, letting that document reach the dashboard API and mark its
 * own task verified — so that combination is never added, no matter how
 * convenient.
 *
 * Source reads through `api.getPreviewSource`, a dashboard-origin route,
 * rather than `fetch(src)` against the preview origin directly: the
 * preview server sends no Access-Control-Allow-Origin (it exists to be
 * unreachable from anywhere, dashboard included), so a cross-origin fetch
 * against it is silently blocked by the browser even though the iframe's
 * `src` navigation to that same URL works fine. It always asks for
 * `selectedVersion` — the version currently on screen — so Source and the
 * iframe never disagree about which version they're showing.
 */
```

5. Keep the `useEffect` that resets `showSource`/`source` on `src` change, the version rail, the Source toggle, and the "Open ↗" link exactly as they are.

- [ ] **Step 6: Choose the pane in `App.tsx`**

Add `hasPreview` to the `./lib/queue` import, and replace the `<PreviewPane .../>` element in the stage with:

```tsx
            {hasPreview(selected) ? (
              <PreviewPane
                src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
                task={selected}
                selectedVersion={displayedVersion}
                onSelectVersion={setSelectedVersion}
              />
            ) : (
              <TaskPane
                src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
                task={selected}
              />
            )}
```

and add `import { TaskPane } from './components/TaskPane'` to the imports. The `o` keybinding and `frameSrc` are unchanged — `frameSrc` already returns `base_url + path` for a task with no previews.

- [ ] **Step 7: Style the new pane**

Append to `web/src/styles.css`:

```css
.task-pane { flex: 1; display: flex; flex-direction: column; align-items: flex-start;
  gap: 12px; padding: 28px 20px; overflow-y: auto; min-height: 0; }
.task-open { font-size: 15px; padding: 10px 22px; }
.task-url { color: var(--muted); font-family: var(--mono); font-size: 12px;
  word-break: break-all; }
.task-meta { font-size: 13px; }
.task-meta-label { color: var(--muted); font-size: 12px; text-transform: uppercase;
  letter-spacing: .08em; margin: 0 0 4px; }
.task-meta ul { list-style: none; margin: 0; padding: 0; }
.task-meta code { font-family: var(--mono); font-size: 12px; }
.task-origin { color: var(--muted); font-size: 12px; margin: 0; }
```

- [ ] **Step 8: Correct the skill's reason for hosted previews**

In `src/eyeball/install/SKILL.md`, under `## Hosted previews`, replace the "Reach for it when:" list with:

```markdown
Reach for it when:

- the thing is not wired into a route yet (a component, a layout, an email)
- reaching the page needs a login the human would have to perform first
- the state you need shown is awkward to reach by clicking — an error page,
  an empty state, a rare combination of data

The dashboard does not frame the running app: a task with a `path` opens in
a real browser tab, and the dashboard can start the app for you if the repo
declares its services. A hosted preview is still framed, because it is a
document this tool served itself.
```

- [ ] **Step 9: Verify the frontend**

Run: `cd web && npx tsc -b --noEmit && npm test && npm run lint`
Expected: all clean. If `tsc` complains about an unused import in `PreviewPane.tsx`, delete it — `hasPreview` and `useRef` may both be unused now.

- [ ] **Step 10: Commit**

```bash
git add web/src/components/TaskPane.tsx web/src/components/TaskPane.test.tsx \
        web/src/components/PreviewPane.tsx web/src/App.tsx web/src/styles.css \
        src/eyeball/install/SKILL.md
git commit -m "feat(web): stop framing the dev server

The frame rendered blank and no version of it could report why — a
browser fires load on an iframe for error documents too, so a refusal, a
404 and a dead server all looked like success. Open the real page in a
real tab instead. Hosted previews keep their frame."
```

---

### Task 11: Documentation and a real run

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Rewrite the parts of the README that describe framing**

In `README.md`:

1. In the **Hosted previews** section, replace the opening sentence
   `Sometimes there is no URL to point at — the component is not routed yet, the app refuses to be framed, or the page is behind a login.`
   with:
   `Sometimes there is no URL to point at — the component is not routed yet, or the page is behind a login.`

2. Add this section immediately before **The one guarantee**:

```markdown
## Services

The dashboard can bring the app under review up and down. A repo declares
its services in `.eyeball/services.json`, which the coding agent writes:

    {
      "services": [
        {
          "name": "web",
          "start": "npm run dev",
          "stop": "",
          "cwd": "apps/web",
          "url": "http://localhost:3000",
          "instructions": "Vite dev server. First run needs `npm ci`."
        }
      ]
    }

The strip under the dashboard header gives each service a button, a status,
and the commands to run it by hand. Status comes from an HTTP probe of
`url` — anything answering, including a 500, counts as up, because an app
that is up and broken is the thing you are about to look at.

Services are started detached and survive `eyeball serve` restarting: the
buttons keep working, because eyeball re-adopts them by pid **and** by
recorded start time, so a recycled pid can never be signalled by mistake.
Quitting eyeball leaves them running, and says which ones.

Eyeball never stops a process it did not start. A service you launched in
your own terminal shows as up, and its button hands you the stop command
instead of killing it.

Logs go to `.eyeball/logs/<name>.log`, tailed in the panel.
```

3. In the **Commands** table, leave `eyeball serve` as it is — it still
   starts both servers.

- [ ] **Step 2: Extend "The one guarantee" with the trust note**

Append to the "What that does *not* claim" paragraph in `README.md`:

```markdown
Nor does it claim that clicking Start is free of trust. That button runs a
command an agent wrote into `.eyeball/services.json`. This grants no new
capability — an agent with a shell can already run anything, and `.mcp.json`
already makes you trust an agent-touched file that executes — but the click
is yours, so the panel shows the exact command next to the button rather
than hiding it behind a label. Read it before you press it, the same way
you would read a PR that touches CI.
```

- [ ] **Step 3: Run everything**

```bash
uv run pytest -q
cd web && npm test && npx tsc -b --noEmit && npm run lint && npm run build
```

Expected: backend suite passes, frontend tests pass, no type or lint errors, and the build writes `src/eyeball/static/`.

- [ ] **Step 4: Drive the real thing**

This is the step the automated tests cannot cover — the strip acting on real processes through a real browser.

```bash
uv tool install . --force
cd /tmp && rm -rf eyeball-smoke && mkdir eyeball-smoke && cd eyeball-smoke
git init -q
eyeball init
cat > .eyeball/services.json <<'EOF'
{
  "services": [
    {
      "name": "site",
      "start": "python3 -m http.server 8099",
      "stop": "pkill -f 'http.server 8099'",
      "cwd": ".",
      "url": "http://localhost:8099/",
      "instructions": "A throwaway static server, for checking the strip."
    },
    {
      "name": "worker",
      "start": "while true; do echo tick; sleep 2; done",
      "cwd": "."
    }
  ]
}
EOF
echo '<h1>hello</h1>' > index.html
eyeball serve
```

Open `http://localhost:7317` and confirm, in order:

1. Both services appear, `site` and `worker`, each `down`.
2. Start `site`. It goes `starting` then `up` within a couple of seconds **without touching the page** — that is the SSE push working.
3. The `site` tab shows the url as a link, a pid, and `started by eyeball`.
4. Open the Log disclosure; it shows the server's output.
5. Stop `site`. It returns to `down` and `curl -sf http://localhost:8099/` fails.
6. Start `worker` (no url). It reports `up` immediately; its log fills with `tick`.
7. Change a service's `start` to `exit 9`, reload, start it: the strip reports `exited 9`.
8. Start `site`, then Ctrl+C `eyeball serve`. It prints the "Still running" line naming `site`. Run `eyeball serve` again: `site` still reads `up` with `started by eyeball`, and the Stop button still works.
9. Start `site` outside eyeball (`python3 -m http.server 8099 &`) while eyeball has never started it: the strip says `up`, `started by: not eyeball`, and the button reads **Copy stop command**. Click it and confirm the clipboard holds `cd <abs> && pkill -f 'http.server 8099'`. Confirm the process is still alive.
10. Break `.eyeball/services.json` (delete a brace). The strip shows the parse error with a line number and no services; the task queue below still works.
11. File a task against a real path and confirm the stage shows the Open ↗ pane with **no iframe**, and that `o` still opens the page.

Kill any leftovers: `pkill -f 'http.server 8099'; pkill -f 'echo tick'`.

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "docs: services panel, and the trust that comes with a Start button

The button runs a command an agent wrote. That is no new capability —
an agent with a shell can already run anything — but the click is the
human's, so say so and show the command."
```

---

## Done when

- `uv run pytest -q` and `cd web && npm test` both pass.
- No iframe renders for a task with a `path`; hosted previews still frame.
- Every service in `.eyeball/services.json` has a working Start/Stop button, a live status, and copyable commands.
- A service eyeball started survives `eyeball serve` restarting, with the Stop button still working.
- Eyeball never signals a process it did not start.
