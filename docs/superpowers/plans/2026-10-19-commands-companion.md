# Claude's Commands Companion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only dashboard window that shows every Bash command Claude runs inside an eyeball terminal, labelled and streaming live, with per-program muting, a kept history under a per-repo budget, and resume continuity.

**Architecture:** `eyeball serve` observes — never intercepts — the `claude` process in each terminal session through `/proc`: Bash tool calls are its `bash -c … eval '<cmd>'` children, whose stdout/stderr go to `…/<conversation-id>/tasks/<task-id>.output`. A watcher follows those files, fans bytes out to a new owner-only WebSocket, and stores them under `~/.eyeball/<project>-<hash>/commands/`. Two report-only hooks (`PostToolUse`, `PostToolUseFailure`) supply exit status.

**Tech Stack:** Python 3.14, FastAPI, sqlite (`store.py` migrations), pytest; React + TypeScript + Vitest.

**Spec:** `docs/superpowers/specs/2026-10-19-commands-companion-design.md` (mockup: eyeball #113)

## Global Constraints

- Never write to, signal, wrap, or rewrite anything Claude owns. No hook returns `permissionDecision` or `updatedInput`, and hooks print nothing and always exit 0.
- Owner only: every new route and the socket refuse every role but `remoteauth.OWNER`. Testers, probe tokens and the screener get nothing.
- Hook endpoint is locked by the session's existing reply token (`x-eyeball-reply-token`), same as `/replies`.
- Linux only (`terminal._HAS_PROC`). Elsewhere the window says: `Mirroring Claude's commands needs Linux.`
- Unrecognised Claude Bash shape → one line, never a guess: `Can't mirror commands from this Claude Code version.`
- Storage root `~/.eyeball/<project_name>-<sha1(repo root)[:8]>/commands/`; dirs created 0700, files created 0600 (`os.open(..., 0o600)`), never chmod after.
- Budget per repo, config key `commands_budget_mb`, default `1024`; warning at 75%; per-command cap 64 MiB (`64 * 1024 * 1024`).
- Hidden commands are neither shown, streamed nor stored; only `skipped` counts.
- Output rendered as text, never HTML.
- Web dashboard only; no mobile changes.

## Review Focus

1. **A command containing `'`, newlines, or a heredoc.** Claude's `eval '…'` escapes `'` as `'"'"'`; the label must show the command exactly as Claude wrote it. → test in Task 1.
2. **Output that is not UTF-8** (binary from `cat`, a progress bar's half-written multibyte char split across reads). Expect replacement characters, never a crashed watcher or a dropped block. → test in Task 4.
3. **Claude deletes or truncates the `.output` file before the final read** (it cleans up task files). Expect the block to end with what was read, not an exception. → test in Task 4.
4. **Two identical commands running in parallel** (`npm test` twice). Outcome reports must not both land on one block. → test in Task 4.
5. **A viewer that falls behind a fast stream** (a `yes`-like burst). Expect that viewer evicted with close code 1013 like the terminal socket, and the watcher and other viewers unaffected. → test in Task 6.

---

### Task 1: Parse Bash calls and programs

**Files:**
- Create: `src/eyeball/commandparse.py`
- Test: `tests/test_commandparse.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class BashCall: command: str; conversation_id: str; task_id: str; output_path: Path`
  - `parse_bash_call(cmdline: list[str], fd1_target: str) -> BashCall | None` — `None` when it is not Claude's shape at all.
  - `looks_like_claude_bash(cmdline: list[str]) -> bool` — `True` for `bash -c` whose script sources `/.claude/shell-snapshots/`; used to tell "unsupported shape" from "not a Bash call".
  - `programs(command: str) -> list[str]` — unique, in order of appearance.

- [ ] **Step 1: Write the failing tests**

```python
REAL = ["/bin/bash", "-c",
    "source /home/u/.claude/shell-snapshots/snapshot-bash-1-x.sh 2>/dev/null || true && "
    "shopt -u extglob 2>/dev/null || true && eval 'git log | grep '\"'\"'a|b'\"'\"'' "
    "&& pwd -P >| /tmp/claude-a13a-cwd"]
OUT = "/tmp/claude-1000/-media-dev-x/d3fd71c6-c4ff-4a3f-a1db-0ceb56ff1a27/tasks/bxqwaypk1.output"

def test_parses_the_real_shape():
    call = parse_bash_call(REAL, OUT)
    assert call.command == "git log | grep 'a|b'"
    assert call.conversation_id == "d3fd71c6-c4ff-4a3f-a1db-0ceb56ff1a27"
    assert call.task_id == "bxqwaypk1"

def test_multiline_and_heredoc_survive():  # Review Focus 1
    cmd = "cat <<'EOF'\nit's here\nEOF"
    quoted = "'" + cmd.replace("'", "'\"'\"'") + "'"
    argv = ["/bin/bash", "-c", REAL[2].split("eval ")[0] + "eval " + quoted + " && pwd -P >| /tmp/x"]
    assert parse_bash_call(argv, OUT).command == cmd

def test_not_a_tasks_output_file_is_none():
    assert parse_bash_call(REAL, "/dev/pts/9") is None

def test_unknown_shape_is_flagged_not_parsed():
    odd = ["/bin/bash", "-c", "source /h/.claude/shell-snapshots/s.sh && run 'x'"]
    assert parse_bash_call(odd, OUT) is None and looks_like_claude_bash(odd)

@pytest.mark.parametrize("cmd,expected", [
    ("git status", ["git"]),
    ("cd web && npm test", ["cd", "npm"]),
    ("git log | grep fix | head", ["git", "grep", "head"]),
    ("CI=1 npm test", ["npm"]),
    ("grep \"a|b\" f", ["grep"]),
    ("echo $(git rev-parse HEAD) ; ls", ["echo", "ls"]),
    ("a || b & c", ["a", "b", "c"]),
    ("x\ny", ["x", "y"]),
    ("git add . && git commit", ["git"]),
])
def test_programs(cmd, expected):
    assert programs(cmd) == expected
```

- [ ] **Step 2: Run** `uv run pytest tests/test_commandparse.py -v` — Expected: FAIL (module missing).

- [ ] **Step 3: Implement** in `src/eyeball/commandparse.py`. `parse_bash_call`: require `cmdline[1] == "-c"`, find the `eval '` that follows the snapshot preamble, then scan a POSIX single-quoted word where `'"'"'` is a literal `'` (concatenated quoting); the word must be followed by ` && pwd -P`. `fd1_target` must match `^(?P<base>.*/(?P<conv>[0-9a-f-]{36})/tasks/(?P<task>[A-Za-z0-9]+)\.output)$`. `programs`: hand-written scanner (not `shlex`, which does not split on operators) that tracks single/double quotes, `$( … )` and backtick nesting, splits on `|`, `||`, `&&`, `;`, `&`, newline outside them, then per piece skips `NAME=value` words and takes the first word.

- [ ] **Step 4: Run** `uv run pytest tests/test_commandparse.py -v` — Expected: PASS.

- [ ] **Step 5: Commit** `git add src/eyeball/commandparse.py tests/test_commandparse.py && git commit -m "feat(commands): parse Claude's Bash calls and the programs in a command"`

---

### Task 2: History on disk with the budget

**Files:**
- Create: `src/eyeball/commandstore.py`
- Test: `tests/test_commandstore.py`

**Interfaces:**
- Consumes: `config.project_name(eyeball_dir)`.
- Produces:
  - `history_root(eyeball_dir: Path, home: Path | None = None) -> Path` → `<home>/.eyeball/<project_name>-<sha1(str(repo_root.resolve()))[:8]>/commands`
  - `COMMAND_CAP_BYTES = 64 * 1024 * 1024`
  - `class CommandStore(root: Path, budget_bytes: Callable[[], int], running: Callable[[], set[str]] = set, clock=time.time)` — `running` returns the conversation ids with a command still in flight
    - `begin(conversation_id: str, task_id: str, command: str, programs: list[str], started_at: float) -> None`
    - `append(conversation_id: str, task_id: str, data: bytes) -> bool` — `False` once not saved (cap hit, or budget full of kept/running); never raises on a full budget.
    - `finish(conversation_id: str, task_id: str, status: dict) -> None` — `status` is `{"state": "ok"|"failed"|"finished", "exit_code": int|None, "duration": float, "not_saved_bytes": int}`
    - `conversations() -> list[dict]` — `{"id", "started_at", "last_active", "commands", "bytes", "keep"}`, newest first
    - `commands(conversation_id: str) -> list[dict]` — metadata + `"output": str` (decoded `errors="replace"`)
    - `set_keep(conversation_id: str, keep: bool) -> None`
    - `usage() -> dict` → `{"bytes": int, "budget": int, "warn": bool}` (`warn` at ≥ 75%)
    - `enforce(running: set[str]) -> list[str]` — evicts least-recently-active non-kept, non-running conversations until under budget; returns evicted ids.
    - `clear(running: set[str]) -> list[str]` — removes every non-kept, non-running conversation.
  - Layout: `<root>/<conv>/meta.json` (`keep`, `started_at`, `last_active`), `<root>/<conv>/<task>.json`, `<root>/<conv>/<task>.log`.

- [ ] **Step 1: Write the failing tests** (`tmp_path` as root, `budget_bytes=lambda: N`):

```python
def test_files_and_dirs_are_private_from_creation(tmp_path): ...
    # stat modes: dirs 0o700, .log/.json 0o600
def test_history_root_disambiguates_same_named_repos(tmp_path): ...
    # two repos named "app" in different parents → different roots
def test_cap_stops_saving_and_counts_the_rest(tmp_path): ...
    # COMMAND_CAP_BYTES patched to 10: append(b"x"*8) True, append(b"x"*8) False; finish records not_saved_bytes == 6
def test_enforce_evicts_least_recently_active_unkept_first(tmp_path): ...
    # three convs, budget fits two; the oldest last_active one goes; a kept older one stays
def test_enforce_never_evicts_running(tmp_path): ...
def test_kept_count_and_full_of_kept_refuses_saving(tmp_path): ...
    # all kept, over budget: append returns False and nothing is deleted
def test_clear_spares_kept_and_running(tmp_path): ...
def test_usage_warns_at_75_percent(tmp_path): ...
    # budget 100, 74 bytes → warn False; 75 → True
def test_resumed_conversation_appends_and_refreshes_last_active(tmp_path): ...
```

- [ ] **Step 2: Run** `uv run pytest tests/test_commandstore.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `src/eyeball/commandstore.py` per the interface. Size accounting walks the root (`os.scandir`), cached and adjusted on append; `append` calls `enforce(self.running())` when crossing the budget.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(commands): command history on disk under a per-repo budget`

---

### Task 3: Budget setting and the hidden-programs registry

**Files:**
- Modify: `src/eyeball/config.py` (`DEFAULTS`, `save`)
- Modify: `src/eyeball/api.py` (`ConfigBody`, ~line 368)
- Modify: `src/eyeball/store.py` (`_SCHEMA_VERSION = 13`, new table, migration step)
- Test: `tests/test_config.py`, `tests/test_migration.py`, `tests/test_commands_muted.py`

**Interfaces:**
- Produces:
  - `config.DEFAULTS["commands_budget_mb"] = 1024`; `save` rejects a non-int, a bool, or a value outside `64..1048576` with `ValidationError("commands_budget_mb must be a whole number of MB between 64 and 1048576")`.
  - Table `muted_programs(program TEXT PRIMARY KEY, since TEXT NOT NULL, skipped INTEGER NOT NULL DEFAULT 0)`.
  - `store.mute_program(conn, program: str) -> dict`, `store.unmute_program(conn, program: str) -> None`, `store.list_muted(conn) -> list[dict]` (`program`, `since`, `skipped`), `store.muted_set(conn) -> set[str]`, `store.note_skipped(conn, programs: list[str]) -> None` (increments each).

- [ ] **Step 1: Write failing tests** — `test_budget_defaults_to_1024`, `test_budget_rejects_bool_and_out_of_range`, `test_put_config_round_trips_budget` (via `/api/config`), `test_v12_db_migrates_to_13_with_muted_programs` (follow the existing pattern in `tests/test_migration.py`), `test_mute_is_idempotent_and_keeps_since`, `test_note_skipped_counts_per_program`.
- [ ] **Step 2: Run** `uv run pytest tests/test_config.py tests/test_migration.py tests/test_commands_muted.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.** Migration: `if version < 13: conn.execute(_MUTED_TABLE)`; also include `_MUTED_TABLE` in the fresh-schema path the same way `_DEVICES_TABLE` is.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(commands): budget setting and hidden-programs registry`

---

### Task 4: The watcher

**Files:**
- Create: `src/eyeball/commandwatch.py`
- Test: `tests/test_commandwatch.py`

**Interfaces:**
- Consumes: Task 1 `parse_bash_call`, `looks_like_claude_bash`, `programs`; Task 2 `CommandStore`; Task 3 `store.muted_set`, `store.note_skipped`; `terminal.session_members`, `terminal.process_name`, `terminal.Registry`.
- Produces:
  - `POLL_SECONDS = 0.25`
  - `class CommandWatcher(registry: terminal.Registry, store: CommandStore, muted: Callable[[], set[str]], note_skipped: Callable[[list[str]], None], proc: Path = Path("/proc"), clock=time.monotonic)`
    - `async run() -> None` — loop until cancelled; one `tick()` per `POLL_SECONDS`.
    - `async tick() -> None` — discover new calls, read new bytes, close finished ones.
    - `subscribe(session_id: str) -> Subscriber`, `unsubscribe(sub: Subscriber) -> None`; `Subscriber.queue: asyncio.Queue[dict | None]`, maxsize 256, evicted (sentinel `None`, `alive=False`) when full — same discipline as `terminal.Session._deliver`.
    - `snapshot(session_id: str) -> dict` → `{"conversation_id": str|None, "blocks": [...], "unsupported": bool, "usage": {...}}` for a newly attached viewer (blocks of the conversation currently live in that session, from the store plus in-flight ones).
    - `report_outcome(session_id: str, conversation_id: str, command: str, state: str, exit_code: int | None) -> bool`
  - Frames (dicts, JSON-encoded by the route): `{"start": {"id", "command", "programs", "started_at", "background"}}`, `{"output": {"id", "text"}}`, `{"end": {"id", "state", "exit_code", "duration", "saved"}}`, `{"unsupported": true}`, `{"usage": {...}}`. Block `id` is `task_id`.

Discovery: for each session in `registry` whose members include a `claude` process (`process_name`), children of that pid are the pids whose `/proc/<pid>/stat` field 4 (ppid) equals it. For each new child: read `/proc/<pid>/cmdline` (split on `\0`) and `readlink /proc/<pid>/fd/1`; on `ProcessLookupError`/`FileNotFoundError` skip silently. `parse_bash_call` → `None` and `looks_like_claude_bash` → `True` sets `unsupported` for that session (sent once). If `programs(cmd)` are all in `muted()`: `note_skipped`, remember the pid as ignored, send nothing. Otherwise `store.begin`, emit `start`, and follow `output_path` from offset 0 with an incremental UTF-8 decoder (`codecs.getincrementaldecoder("utf-8")(errors="replace")`). Each tick reads up to 64 KiB per file. When the pid is gone, do a final read (missing/truncated file ends the block with what was read), then `end` with `state` from a matched outcome, else `"finished"`. Outcome matching: the oldest unfinished-or-recently-ended (≤ 30 s) block in that conversation with the same command and no outcome yet; an outcome that arrives before the process is seen is held for 30 s. `background` comes from the hook only, so background blocks never take an outcome (the hook route drops them; see Task 5).

- [ ] **Step 1: Write failing tests** using a fake `/proc` tree under `tmp_path` (files `stat`, `cmdline`, and `fd/1` symlinks) and a fake registry exposing one session whose member is a `claude` pid:

```python
async def test_a_new_call_streams_then_ends_finished(...): ...
    # start frame with command + programs; two ticks append output; pid removed → end state "finished"
async def test_outcome_sets_failed_with_exit_code(...): ...
    # report_outcome(..., "failed", 1) before the pid exits → end {"state": "failed", "exit_code": 1}
async def test_outcome_before_discovery_is_held(...): ...
async def test_parallel_identical_commands_take_one_outcome_each(...): ...  # Review Focus 4
async def test_all_muted_is_never_started_or_stored(...): ...
    # muted {"git","grep"}: "git log | grep x" → no frames, nothing on disk, note_skipped(["git","grep"])
async def test_partly_muted_still_shows(...): ...
async def test_non_utf8_and_split_multibyte_are_replaced_not_fatal(...): ...  # Review Focus 2
async def test_output_file_vanishes_before_final_read(...): ...  # Review Focus 3
async def test_unknown_shape_sends_unsupported_once(...): ...
async def test_slow_subscriber_is_evicted_others_continue(...): ...
async def test_a_claude_outside_registry_sessions_is_ignored(...): ...
```

Plus one real-process test, `@pytest.mark.skipif(not terminal._HAS_PROC, ...)`, that spawns `tests/fake_claude.py`-style parent running `bash -c "<Claude-shaped preamble> eval 'echo hi' && pwd -P >| /tmp/x" > <tmp>/<uuid>/tasks/t1.output` and asserts a `start`/`output "hi"`/`end` sequence.

- [ ] **Step 2: Run** `uv run pytest tests/test_commandwatch.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `src/eyeball/commandwatch.py`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(commands): watch Claude's Bash calls through /proc`

---

### Task 5: Report-only hooks

**Files:**
- Modify: `src/eyeball/cli.py` (new `command-done` subcommand next to `reply`/`notify`, ~lines 210–230 and 1220)
- Modify: `src/eyeball/install/setup.py` (`COMMAND_HOOK_COMMAND = "eyeball command-done"`, `_install_command_hooks`, call from `run_init`)
- Test: `tests/test_cli_command_done.py`, `tests/test_install.py`

**Interfaces:**
- Produces: `_send_command_done(stdin_text: str, env) -> None`, `cmd_command_done(_) -> int` (always `0`). Posts to `EYEBALL_REPLY_URL` with `/replies` swapped for `/commands/outcome`, through `_REPLY_OPENER`, body `{"conversation_id": payload["session_id"], "command": tool_input["command"], "state": "ok"|"failed", "exit_code": int|None}`. Sends nothing when `EYEBALL_TERMINAL_SESSION`, URL or token is missing, when `tool_name != "Bash"`, or when `tool_input.run_in_background` is true.
  - `PostToolUse` → `state "ok"`, `exit_code 0`.
  - `PostToolUseFailure` → `state "failed"`, `exit_code` from `re.search(r"[Ee]xit code (\d+)", <error text>)` else `None`.
- Hooks installed: two entries, events `PostToolUse` and `PostToolUseFailure`, `matcher: "Bash"`, `{"type": "command", "command": "eyeball command-done", "async": true}`, through `_install_hook_entry` (idempotent).

- [ ] **Step 0: Capture real payloads.** In a scratch dir with its own `.claude/settings.json` hooking both events to `cat > <scratch>/<event>.json`, run `claude -p "run: true; then run: false"`. Record the actual field names for the error text and `tool_input`; adjust the test fixtures to them. If `PostToolUseFailure` does not exist on this build, drop it and note that failures end as `finished`.
- [ ] **Step 1: Write failing tests** — `test_success_posts_ok_zero`, `test_failure_parses_exit_code`, `test_failure_without_code_posts_none`, `test_background_sends_nothing`, `test_outside_eyeball_sends_nothing`, `test_never_raises_and_prints_nothing` (server down), `test_init_installs_both_hooks_once`.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli_command_done.py tests/test_install.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(commands): report-only hooks for command outcomes`

---

### Task 6: API routes and the commands socket

**Files:**
- Modify: `src/eyeball/api.py` (inside `if terminal:`; watcher started/cancelled in `lifespan`)
- Modify: `src/eyeball/remoteauth.py` (`may_watch_commands(role) -> bool`, owner only)
- Test: `tests/test_commands_api.py` (reuse fixtures/helpers from `tests/test_terminal_api.py`)

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces (all but the hook route: `Depends(_from_the_dashboard)` and `may_watch_commands`, else 403):
  - `POST /api/terminal/sessions/{session_id}/commands/outcome` — reply-token lock exactly like `post_reply`; 16 KiB body cap; calls `watcher.report_outcome`; `{"matched": bool}`.
  - `WS /api/commands/ws?ticket=…` — ticket from the existing `POST /api/terminal/sessions/{id}/ticket`; origin check as `terminal_socket`; on accept sends `{"snapshot": watcher.snapshot(id)}`, then frames from `watcher.subscribe(id)`; eviction closes with code `1013`. The socket accepts no input (anything received is ignored).
  - `GET /api/commands/history` → `{"conversations": store.conversations(), "usage": store.usage()}`
  - `GET /api/commands/history/{conversation_id}` → `{"commands": [...]}`; 404 for unknown; id validated against `^[0-9a-f-]{36}$`.
  - `PUT /api/commands/history/{conversation_id}/keep` body `{"keep": bool}`
  - `POST /api/commands/clear` → `{"removed": [...]}` (running conversations come from the watcher)
  - `GET /api/commands/muted` → `{"muted": [...]}`; `PUT /api/commands/muted/{program}`; `DELETE /api/commands/muted/{program}`
  - Saving `commands_budget_mb` through `PUT /api/config` calls `store.enforce(running)` right away (lowering the budget cleans up immediately).
  - `app.state.commands` = the watcher; `app.state.command_store`; store root `history_root(eyeball_dir)`, budget `config.load(eyeball_dir)["commands_budget_mb"] * 1024 * 1024`, read live.

- [ ] **Step 1: Write failing tests** — `test_routes_absent_without_terminal`, `test_every_route_refuses_tester_and_probe` (parametrised over the routes, tokens as in `tests/test_probe_visibility.py`), `test_outcome_needs_the_reply_token`, `test_socket_sends_snapshot_then_frames` (fake watcher), `test_socket_ignores_input`, `test_slow_viewer_closed_1013` (Review Focus 5), `test_keep_clear_and_mute_round_trip`, `test_bad_conversation_id_is_404`, `test_lowering_the_budget_evicts_now`.
- [ ] **Step 2: Run** `uv run pytest tests/test_commands_api.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.** Start `asyncio.create_task(watcher.run())` in `lifespan` before `yield` (only when `terminal` and `_HAS_PROC`); cancel and await it before `registry.close_all()`.
- [ ] **Step 4: Run** `uv run pytest -q` — Expected: whole suite PASS.
- [ ] **Step 5: Commit** `feat(commands): owner-only routes and live socket`

---

### Task 7: Web client library

**Files:**
- Create: `web/src/lib/commands.ts`, `web/src/lib/commands.test.ts`
- Modify: `web/src/types.ts`

**Interfaces:**
- Produces:
  - Types: `CommandBlock { id: string; command: string; programs: string[]; startedAt: number; background: boolean; output: string; state: 'running'|'ok'|'failed'|'finished'; exitCode: number|null; duration: number|null; saved: boolean }`, `Conversation { id; startedAt; lastActive; commands; bytes; keep }`, `Usage { bytes; budget; warn }`, `MutedProgram { program; since; skipped }`.
  - `applyFrame(state: FeedState, frame: unknown): FeedState` — pure reducer over `{snapshot}`, `{start}`, `{output}`, `{end}`, `{unsupported}`, `{usage}`; unknown frames return `state` unchanged. `FeedState = { conversationId: string|null; blocks: CommandBlock[]; unsupported: boolean; usage: Usage|null }`.
  - `openCommandsSocket(ticket: string): WebSocket` (reuses `wsUrl` shape with path `/api/commands/ws`), `history()`, `conversation(id)`, `setKeep(id, keep)`, `clearHistory()`, `listMuted()`, `mute(program)`, `unmute(program)`, using the `x-eyeball-dashboard` header like `lib/terminal.ts`.
  - `statusLabel(b: CommandBlock, now: number): string` → `running 4s` / `✓ exit 0 · 2.1s` / `✗ exit 1 · 6.2s` / `✗ failed · 6.2s` / `finished · 3.0s`.
  - `formatUsage(u: Usage): string` → `Command history is using 790 MB of 1 GB`.

- [ ] **Step 1: Write failing tests** for `applyFrame` (each frame kind, output appended to the right block, end on unknown id ignored) and each `statusLabel` / `formatUsage` string above.
- [ ] **Step 2: Run** `cd web && npx vitest run src/lib/commands.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): commands client and feed reducer`

---

### Task 8: The window, History, Hidden programs, dock

**Files:**
- Create: `web/src/components/CommandsPanel.tsx`, `web/src/components/CommandsPanel.test.tsx`, `web/src/components/HiddenProgramsPanel.tsx`, `web/src/components/HiddenProgramsPanel.test.tsx`
- Modify: `web/src/lib/windows.ts` (`PanelId` += `'commands' | 'hidden'`, titles `Claude's commands` / `Hidden programs`, base sizes, default placement right of the terminal)
- Modify: `web/src/components/TerminalPanel.tsx` (new optional prop `onActiveChange?: (id: string | null) => void`, called when `activeId` changes)
- Modify: `web/src/App.tsx` (lift active terminal id; render both panels; dock chips `Commands` with badge = blocks shown, `Hidden` with badge = muted count; both only when `terminalOn` and owner)
- Modify: `web/src/styles.css` (block, ticks, status, jump button, warning bar — values from mockup #113)

**Interfaces:**
- Consumes: Task 7.
- Produces: `CommandsPanel({ sessionId: string | null; onCount: (n: number) => void; onOpenHidden: () => void })`, `HiddenProgramsPanel({ onCount: (n: number) => void })`.

Behaviour to pin (mockup #113): `read-only` pill; each block shows `$ command`, status at right, output as text in a `<pre>`, a `don't show:` row with one checkbox per program and a timestamp; ticking calls `mute`, unticking `unmute`, and every checkbox for that program updates; blocks already shown stay. Follows the live end while at the bottom; scrolling up shows `↓ Back to live`. Warning bar from `usage.warn`, with the "not saved" note on blocks where `saved === false`, and when saving has stopped: `Command history is full of kept conversations — untick Keep on one to resume saving.` A **History** toggle lists conversations (started, commands, size, **Keep** checkbox, **Open**), a **Clear history** button with a `window.confirm`, and a **Budget (MB)** number input saved through `PUT /api/config` `{commands_budget_mb}`. Unsupported → the one-line message; no session → `Open a terminal and run Claude in it to see its commands here.`

- [ ] **Step 1: Write failing tests** — `renders_a_block_with_label_status_and_ticks`, `ticking_a_program_mutes_and_updates_every_checkbox`, `back_to_live_appears_when_scrolled_up`, `history_keep_and_clear_confirm`, `budget_input_saves_config`, `unsupported_message`, `output_is_text_not_html` (a block whose output is `<b>x</b>` renders the literal string), `hidden_panel_show_again_unmutes`.
- [ ] **Step 2: Run** `cd web && npx vitest run src/components/CommandsPanel.test.tsx src/components/HiddenProgramsPanel.test.tsx` — Expected: FAIL.
- [ ] **Step 3: Implement.** Socket lifecycle copies `TerminalPanel`'s attach-sequence guard: fetch a ticket immediately before opening, close the old socket synchronously on `sessionId` change, ignore stale handlers; on 1013 offer **Reattach**.
- [ ] **Step 4: Run** `cd web && npx vitest run && npx tsc --noEmit` — Expected: PASS, no type errors.
- [ ] **Step 5: Commit** `feat(web): Claude's commands window, history and hidden programs`

---

### Task 9: Docs and eyeball tasks

**Files:**
- Modify: `README.md` (new section "Claude's commands": what it shows, Linux only, relies on Claude Code internals, storage path, budget, hooks installed by `eyeball init`)
- Modify: `src/eyeball/install/SKILL.md` and `.claude/skills/eyeball/SKILL.md` only if they list installed hooks.

- [ ] **Step 1:** Write the README section.
- [ ] **Step 2:** Rebuild the dashboard bundle the way earlier features did (check `git log --stat` of the last web feature for the static build step), run `uv run pytest -q` and `cd web && npx vitest run` — Expected: all PASS.
- [ ] **Step 3:** File eyeball tasks (feature `commands-companion`), one checkable claim each, against the real dashboard: a live block streams and ends with its status; ticking `git` hides later git-only commands but not `git … | grep`; Hidden programs `Show again` brings them back; History shows a resumed conversation's earlier commands; Keep survives Clear history; the 75% warning bar appears after lowering the budget; a tester token sees no Commands chip.
- [ ] **Step 4: Commit** `docs: Claude's commands companion`

---

**Not in this plan (spec items with no target):** the spec asks what `eyeball purge` does with the history, but this repo has no `purge` command yet, so there is nothing to change. Whoever builds purge must leave `~/.eyeball/<project>-<hash>/commands/` in place by default.
