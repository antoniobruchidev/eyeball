"""The screener runner: one human-clicked batch, one claude session, one browser.

A sibling of supervisor.Supervisor and injectable into create_app the same
way. Unlike services, a screener session is eyeball's own ephemeral job:
serve shutting down kills it, nothing re-adopts it, and an interrupted
batch is settled by backfilling could_not_check.

The session's confinement is structural, not prompted: its MCP config names
exactly two servers (the browser and the batch-scoped report tool), the
tool allowlist covers only those, --disallowedTools pins the built-ins
shut, and --strict-mcp-config keeps anything else from leaking in. The
browser is deliberately NOT walled off from the dashboard — screening on
the human's own screen, dashboard included, is the feature. What stops a
page-driving screener from clicking Pass on its own assignment is the
store's batch-task lock (`store._refuse_if_being_screened`): while a batch
holds a task, no click from anyone can verdict or archive it.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

from . import config, metering, screener_mcp, store
from .errors import Conflict, ValidationError

PROBE_REFUSAL = "probe tasks are run by a person, not the screener"

DEFAULT_TIMEOUT = 600.0

# Screening is looking and judging, not architecting: opus at medium effort
# holds the visual judgment while keeping per-task cost sane (a real batch
# on the session default cost $2.27 for one task).
SCREENER_MODEL = "opus"
SCREENER_EFFORT = "medium"
TOOL_ALLOWLIST = "mcp__browser,mcp__eyeball_report"

# The bridge: the only two harness tools a screening session holds. It may
# discover live local Claude sessions and message them — the human's
# dispatch click is the consent, the meter hard-logs everything sent, and
# the receiving session's own human sees the messages land. The deny-list
# below still pins every built-in shut.
BRIDGE_TOOLS = "ListAgents,SendMessage"

# An allowlist alone does not confine: --allowedTools grants, it never
# revokes, so whatever the user's own permission settings allow — a Bash
# allowlist entry, most likely — rides into the screening session with it.
# A real batch proved this by running `ss -tlnp` and writing a png to the
# repo root. Denies take precedence over every allow, so this is the half
# that makes the confinement structural rather than hopeful.
TOOL_DENYLIST = ",".join((
    "Task", "Bash", "Glob", "Grep", "Read", "Edit", "Write",
    "NotebookEdit", "WebFetch", "WebSearch", "TodoWrite",
))

PROMPT_HEADER = """\
You are a screening agent for the eyeball tracker. A human selected the
tasks below for you to check in a browser — likely the same window they
are watching — before they look themselves.

Work strictly one task at a time, in the order listed: finish a task and
report it before touching the next. The one exception is a task waiting on
a bridge reply: set it aside unreported, continue with the next task, and
return to it when the reply arrives or before the batch ends — whichever
comes first. Open each task's URL in a NEW tab. For each task:
1. Navigate to the task's URL and check exactly what `what_to_check`
   says — interact with the page as needed.
2. If the page is down and the repo declares services, call
   ensure_service(name) to bring the service up (the human's dispatch
   click authorizes this), then retry. Never stop a service.
3. Take a screenshot of anything you cite as evidence.
4. Call report_screening(task_id=..., verdict=..., summary=..., findings=...).

Verdicts: looks_right (it does what the task says), looks_wrong (it
observably does not — say what you saw), could_not_check (you could not
reach or judge it — say why). Report EVERY task, even ones you could not
check: could_not_check with the reason beats silence. Your ceiling is a
pre-screen; a human still decides. Do not record verdicts, archive tasks,
or press buttons in the eyeball dashboard UI — report_screening is your
only reporting channel, and the server refuses verdicts on your batch's
tasks anyway.

A task with a `role:` line is judged as that role of the app, in the
session the human left signed in. If the page is not showing that role's
view, report could_not_check and say so. Never sign in, sign out, or
switch accounts yourself.

A task with a `tier:` line needs an account of the app on that tier (for
example `tier: paid` needs a paid account). A task with a `duties:` line is
judged signed in as an employee with exactly these duties, on a workplace of that tier.
If the session is not on that tier or does not have exactly those duties,
report could_not_check and say so.
Never buy, upgrade, start a trial, or enter payment details.

Live coding-agent sessions may be running on this machine, and you may
collaborate with them. When a task's page is down and ensure_service
cannot fix it (no declared service, or its start failed), or you cannot
judge what_to_check without knowledge of the app: call ListAgents, prefer
sessions whose name suggests this repo, and introduce yourself with
SendMessage — "eyeball's screener for <repo>, batch <n>, task #<id>" —
saying exactly what you need. If a session says it is unrelated,
disengage; do not message the rest at random. Send your message and keep
working the batch: replies arrive between your tool calls. At most a few
exchanges per task. If no reply comes, report could_not_check saying
"asked <session>, no reply before the batch ended". Quote any reply you
acted on verbatim in that task's report — your reports are the only place
the human sees what you were told.
"""


class Screener:
    def __init__(
        self,
        eyeball_dir: Path,
        *,
        live_ports: tuple[int, int] | None = None,
        claude_cmd: list[str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.eyeball_dir = Path(eyeball_dir)
        self.live_ports = live_ports
        self.claude_cmd = claude_cmd or ["claude"]
        self.timeout = timeout
        self.cdp_endpoint: str | None = None
        self._task: asyncio.Task | None = None
        self._batch: dict | None = None
        self._meter: metering.Meter | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._last_finished: dict | None = None

    # -- surface the API reads ------------------------------------------

    def availability(self) -> dict:
        missing = [
            name for name, cmd in (
                ("claude", self.claude_cmd[0]), ("npx", "npx"),
            )
            if shutil.which(cmd) is None
        ]
        if missing:
            return {
                "available": False,
                "reason": f"{' and '.join(missing)} not found on PATH",
            }
        return {"available": True, "reason": None}

    def status(self) -> dict | None:
        if self._batch is not None and self._meter is not None:
            return {
                **self._batch,
                "done_ids": list(self._meter.reported),
                "tokens_so_far": self._meter.output_tokens_so_far,
                "rate_limit": self._meter.rate_limit,
            }
        return self._last_finished

    def fingerprint(self) -> str:
        return json.dumps(self.status(), sort_keys=True, default=str)

    def start_batch(self, task_ids: list[int]) -> dict:
        if self._task is not None and not self._task.done():
            raise Conflict("a screening batch is already running")
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            if store.probe_ids(conn, task_ids):
                raise ValidationError(PROBE_REFUSAL)
            batch = store.create_batch(conn, task_ids)
        finally:
            conn.close()
        self._batch = batch
        self._meter = metering.Meter()
        self._task = asyncio.get_running_loop().create_task(self._run(batch))
        return batch

    async def wait(self) -> None:
        """Test hook: await the running batch, if any."""
        if self._task is not None:
            await self._task

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._kill()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def recover(self) -> None:
        """Settle a batch left `running` by a process that no longer exists.

        The screener never survives a restart by design (see the module
        docstring): nothing re-adopts a running batch the way
        `supervisor.adopt()` re-adopts services, so any `running` row
        found here at construction time cannot belong to *this* process —
        it belongs to one that crashed, was SIGKILLed, or lost power
        mid-batch. Same backfill-then-close shape as `_settle`, just
        without a live `_meter` to attach usage to and reusing the log
        path `_run` would have written to for that batch id.
        """
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            batch = store.current_batch(conn)
            if batch is None:
                return
            batch_id = batch["id"]
            for task_id in store.unreported_task_ids(conn, batch_id):
                store.record_screening(
                    conn, batch_id=batch_id, task_id=task_id,
                    verdict="could_not_check",
                    summary="session ended before reporting this task",
                )
            log_path = self.eyeball_dir / "logs" / f"screener-{batch_id}.log"
            store.finish_batch(
                conn, batch_id, store.BATCH_FAILED, log_path=str(log_path)
            )
        finally:
            conn.close()

    # -- assembly -------------------------------------------------------

    def _mcp_config(self, batch_id: int) -> dict:
        out_dir = screener_mcp.batch_dir(self.eyeball_dir, batch_id)
        browser_args = ["-y", "@playwright/mcp@latest",
                        "--output-dir", str(out_dir)]
        if self.cdp_endpoint:
            browser_args += ["--cdp-endpoint", self.cdp_endpoint]
        else:
            browser_args += ["--isolated", "--headless"]
        return {
            "mcpServers": {
                "browser": {"command": "npx", "args": browser_args},
                "eyeball_report": {
                    "command": sys.executable,
                    "args": ["-m", "eyeball", "mcp",
                             "--screener", str(batch_id),
                             *(["--dashboard-port", str(self.live_ports[0])]
                               if self.live_ports else [])],
                    "cwd": str(self.eyeball_dir.parent),
                },
            }
        }

    def _spawn_cwd(self, batch_id: int) -> str:
        """Where the session runs: the batch's own evidence directory.

        Playwright MCP writes explicitly-named screenshots relative to the
        session's cwd rather than honouring --output-dir, so anywhere else
        scatters evidence the collector then cannot find. The repo is still
        reachable for the report server, whose cwd is set explicitly in the
        MCP config.
        """
        return str(screener_mcp.batch_dir(self.eyeball_dir, batch_id))

    def _command(self, prompt: str, cfg_name: str) -> list[str]:
        """The full claude argv for one batch session.

        Allow the two MCP servers, deny every built-in by name: the allow
        grants nothing beyond the servers, and the deny overrides whatever
        the user's own settings would otherwise let in (see TOOL_DENYLIST).
        """
        return [
            *self.claude_cmd, "-p", prompt,
            "--output-format", "stream-json", "--verbose",
            "--strict-mcp-config", "--mcp-config", cfg_name,
            "--allowedTools", TOOL_ALLOWLIST + "," + BRIDGE_TOOLS,
            "--disallowedTools", TOOL_DENYLIST,
            "--model", SCREENER_MODEL,
            "--effort", SCREENER_EFFORT,
        ]

    def _resolved_url(self, conn, task: dict) -> str:
        previews = store.list_previews(conn, task["id"])
        if previews:
            port = self.live_ports[1] if self.live_ports else 7318
            version = previews[-1]["version"]
            return f"http://127.0.0.1:{port}/p/{task['id']}/{version}"
        base = config.load(self.eyeball_dir)["base_url"].rstrip("/")
        return base + task["path"]

    def _build_prompt(self, conn, task_ids: list[int], batch_id: int | None = None) -> str:
        blocks = [PROMPT_HEADER]
        if batch_id is not None:
            repo_name = self.eyeball_dir.parent.name
            blocks.append(f"repo: {repo_name} · batch {batch_id}\n")
        for task_id in task_ids:
            task = store.get_task(conn, task_id)
            previews = store.list_previews(conn, task_id)
            block = (
                f"## task {task['id']}: {task['title']}\n"
                f"url: {self._resolved_url(conn, task)}\n"
            )
            if task.get("role"):
                block += f"role: {task['role']}\n"
            if task.get("tier"):
                block += f"tier: {task['tier']}\n"
            if task.get("duties"):
                block += f"duties: {', '.join(task['duties'])}\n"
            block += f"what_to_check: {task['what_to_check']}\n"
            if previews:
                block += f"preview_version: {previews[-1]['version']}\n"
            if task["note"]:
                block += f"history:\n{task['note']}\n"
            blocks.append(block)
        return "\n".join(blocks)

    # -- the run --------------------------------------------------------

    def _kill(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    async def _run(self, batch: dict) -> None:
        """Run one batch end to end, and guarantee `_settle` runs exactly once.

        Everything from here down — the setup phase (mkdir, prompt build,
        temp mcp-config) as much as the subprocess itself — sits inside the
        one try/except/finally below. A setup-phase raise (an unwritable
        logs dir, a bad prompt, a full disk on mkstemp) used to escape
        *before* `_settle` was ever reached: `finish_batch` never fired,
        `self._batch`/`self._proc` were never cleared, and because
        `store.create_batch` refuses a new batch while one is still
        `running`, every later `start_batch` raised Conflict forever, with
        no way out short of hand-editing the database. Settling on every
        exit path — including one that never got as far as spawning
        `claude` — is what a sibling of supervisor.start's own
        try/finally-around-the-whole-sequence shape gives for free.
        """
        batch_id = batch["id"]
        logs_dir = self.eyeball_dir / "logs"
        log_path = logs_dir / f"screener-{batch_id}.log"
        cfg_name: str | None = None
        status = store.BATCH_FAILED
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
            screener_mcp.batch_dir(self.eyeball_dir, batch_id).mkdir(
                parents=True, exist_ok=True
            )

            conn = store.connect(config.db_path(self.eyeball_dir))
            try:
                prompt = self._build_prompt(conn, batch["task_ids"], batch_id=batch_id)
            finally:
                conn.close()

            cfg_fd, cfg_name = tempfile.mkstemp(suffix=".json", prefix="eyeball-mcp-")
            with os.fdopen(cfg_fd, "w") as handle:
                json.dump(self._mcp_config(batch_id), handle)

            with open(log_path, "ab") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    *self._command(prompt, cfg_name),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=log,
                    cwd=self._spawn_cwd(batch_id),
                    start_new_session=True,
                )
                loop = asyncio.get_running_loop()
                deadline = loop.time() + self.timeout
                try:
                    while True:
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise asyncio.TimeoutError
                        line = await asyncio.wait_for(
                            self._proc.stdout.readline(), timeout=remaining
                        )
                        if not line:
                            break
                        log.write(line)
                        # stdout is read and logged here while stderr is
                        # handed to the subprocess as this same file's raw
                        # fd, so without a flush after every line the
                        # buffered writes above and the kernel-level writes
                        # below interleave in whatever order each stream
                        # happens to fill its buffer — unreliable order in
                        # a log a human reads to find out what a crashed
                        # session actually did.
                        log.flush()
                        self._meter.feed(line.decode("utf-8", "replace"))
                    await asyncio.wait_for(
                        self._proc.wait(),
                        timeout=max(deadline - loop.time(), 1.0),
                    )
                    status = (
                        store.BATCH_FINISHED
                        if self._proc.returncode == 0
                        else store.BATCH_FAILED
                    )
                except asyncio.TimeoutError:
                    self._kill()
                    await self._proc.wait()
                    status = store.BATCH_TIMED_OUT
        except Exception:
            # A spawn the kernel refused, an unwritable log dir, a setup
            # step that raised before claude ever ran. The batch still
            # gets settled below; the log carries what there is, if
            # anything was written at all.
            self._kill()
            status = store.BATCH_FAILED
        finally:
            if cfg_name is not None:
                os.unlink(cfg_name)
            self._settle(batch_id, status, str(log_path))
            self._proc = None
            self._batch = None

    def _settle(self, batch_id: int, status: str, log_path: str) -> None:
        """Backfill unreported tasks, then close the batch out. Sync and
        idempotent-ish: called exactly once, from _run's finally."""
        conn = store.connect(config.db_path(self.eyeball_dir))
        try:
            for task_id in store.unreported_task_ids(conn, batch_id):
                store.record_screening(
                    conn, batch_id=batch_id, task_id=task_id,
                    verdict="could_not_check",
                    summary="session ended before reporting this task",
                )
            usage = self._meter.result() if self._meter else None
            self._last_finished = store.finish_batch(
                conn, batch_id, status,
                usage=usage,
                cost_usd=usage.get("cost_usd") if usage else None,
                log_path=log_path,
            )
        finally:
            conn.close()
