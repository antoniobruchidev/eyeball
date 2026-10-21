# Interactive Commands Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude hands an interactive command to the owner: an MCP tool opens a dashboard terminal tab that runs the command after the owner presses Enter, and the exit code and last lines come back to Claude by themselves. The commands companion is removed.

**Architecture:** A new `handoff.py` owns handed-over commands ("handoffs"): their outcome, a screen-text tail, per-requester busy/idle state, and the wake-up rules. `terminal.Registry` learns kept (read-only after exit) sessions, a cap of 10 and eviction of the oldest finished kept tab. The requester is identified by the reply credentials eyeball already puts in every terminal session's environment: the MCP server and a new sync hook (`eyeball handoffs`) post to `serve` with them. Results reach a busy Claude as hook `additionalContext`; an idle Claude is woken by a bracketed paste into its own session (the voice path), held back by the quiet rules.

**Tech Stack:** Python 3.14, FastAPI, FastMCP, pytest; React + TypeScript + xterm.js, vitest.

**Spec:** `docs/superpowers/specs/2026-10-21-interactive-commands-design.md`

## Global Constraints

- Web dashboard only; no mobile changes.
- Everything exists only under `eyeball serve --terminal`; without it the MCP tool says so.
- Tool works only when Claude runs inside an eyeball terminal tab (`EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN`, `EYEBALL_REPLY_URL` present); otherwise it refuses with: "Claude is not running inside an eyeball terminal tab, so eyeball cannot hand this over. Print the command for the owner instead."
- `MAX_SESSIONS = 10`. Waiting, running and kept finished handoff tabs count; only an all-live set of 10 refuses.
- Nothing runs before the owner presses Enter; the prompt reads `Enter to run, Ctrl-C to cancel`.
- Outcomes: `exit` (with status), `cancelled` (at the Enter prompt), `closed` (tab closed before the command finished). Never conflated.
- The wake-up message never contains command output. Output reaches Claude only as MCP tool data or as hook context labelled as program output.
- Wake-up is held while the owner typed into the requester's tab within the last `WAKE_QUIET_SECONDS = 30.0`, or while a permission prompt is open there.
- New loopback endpoints authenticate with the requester's reply token, compared as bytes (`Session.reply_token_matches`), exactly like `/replies`.
- Results live in memory only.
- `eyeball command-done` remains as a silent no-op exiting 0.
- In `web/`, type-check with `npx tsc --noEmit -p tsconfig.app.json` (plain `tsc --noEmit` checks nothing).
- Work in a worktree made with `git worktree add` from local `main` (origin/main lags; do not use the native EnterWorktree tool).

## Review Focus

1. A command with quotes, `$VAR`, pipes or `&&` runs exactly as the owner would type it → Task 3 test runs `echo "a b" | tr a-z A-Z && exit 3`.
2. The owner closes the requester's own Claude tab, or Claude exits, before the command ends → the result is kept in the finished tab and never pasted anywhere → Task 4 test `test_gone_requester_is_never_woken`.
3. Two commands handed over in one turn both finish while Claude is idle → one wake-up naming both, not two pastes → Task 4 test `test_one_wake_for_two_results`.
4. A full program screen (progress bars, `\r` redraws, colour codes) yields readable tail lines → Task 4 test `test_screen_tail_strips_escapes_and_redraws`.
5. A browser tab that was open before the handoff sees the new tab appear and the terminal window open without a reload → Task 8 test `opens and focuses a handoff tab that appears`.

---

### Task 1: Remove the commands companion

**Files:**
- Delete: `src/eyeball/commandparse.py`, `src/eyeball/commandstore.py`, `src/eyeball/commandwatch.py`, `tests/test_commandparse.py`, `tests/test_commandstore.py`, `tests/test_commandwatch.py`, `tests/test_commands_api.py`, `tests/test_commands_muted.py`, `web/src/components/CommandsPanel.tsx`, `web/src/components/CommandsPanel.test.tsx`, `web/src/lib/commands.ts`, `web/src/lib/commands.test.ts`
- Modify: `src/eyeball/api.py` (watcher in lifespan ~713–745, `app.state.commands`, command store ~2212–2300, `commands_budget_mb` in the config route ~1341), `src/eyeball/cli.py` (`_send_command_done`, `cmd_command_done`, help text ~97 and ~245), `src/eyeball/config.py` (`commands_budget_mb`), `src/eyeball/install/setup.py` (`COMMAND_HOOK_COMMAND`, `_install_command_hooks` and its call), `.claude/settings.json` (drop the two `eyeball command-done` entries), `web/src/App.tsx`, `web/src/types.ts` (`commands_budget_mb`, `CommandBlock` and related), `web/src/lib/windows.ts` (`commands`, `hidden` panel ids), `web/src/lib/workspace.ts` (`commandsAllowed`, `commands` ctx), `README.md`, `FILETREE.md`
- Test: `tests/test_cli_command_done.py` (rewrite), `tests/test_install.py`, `tests/test_config.py`, `web/src/lib/windows.test.ts` (or the existing layout test file)

**Interfaces:**
- Produces: `cmd_command_done(_) -> int` returning 0, reading and discarding stdin, printing nothing.

- [ ] **Step 1: Write the failing tests**
  - `test_cli_command_done.py::test_command_done_is_a_silent_no_op`: run `cli.main(["command-done"])` with a JSON stdin and a fake server env; assert exit 0, empty stdout/stderr, and the fake server got no request.
  - `test_install.py::test_init_no_longer_registers_command_done`: after init, no hook entry in `.claude/settings.json` has `eyeball command-done`.
  - `test_install.py::test_init_leaves_an_existing_command_done_entry_alone`: a pre-existing entry survives init unchanged (merge, never delete; see purge-keeps-db memory).
  - `test_config.py::test_old_commands_budget_key_is_ignored`: `config.json` containing `"commands_budget_mb": 2048` loads without error and `"commands_budget_mb" not in config.load(d)`.
  - web: a saved layout whose `open` list contains `'commands'` and `'hidden'` loads with those ids dropped and the others kept.
- [ ] **Step 2: Run them; expect the install, config and layout tests to fail**
  Run: `uv run pytest tests/test_cli_command_done.py tests/test_install.py tests/test_config.py -q` and `cd web && npx vitest run src/lib`
- [ ] **Step 3: Delete the files and strip the wiring listed above.** Leave any `~/.eyeball/<repo>-<hash>/commands/` history on disk untouched.
- [ ] **Step 4: Verify the whole suite and the type check**
  Run: `uv run pytest -q`, `cd web && npx vitest run && npx tsc --noEmit -p tsconfig.app.json`, and `git grep -n -i "commandwatch\|commandstore\|commandparse\|CommandsPanel\|commands_budget"` → only the 2026-10-19 spec/plan and this plan match.
- [ ] **Step 5: Commit** `refactor: remove the commands companion`

---

### Task 2: Registry — cap 10, kept sessions, eviction, owner input time

**Files:**
- Modify: `src/eyeball/terminal.py` (`MAX_SESSIONS`, `Session.__init__`, `Registry.create`, `Registry.list`, `Registry.kill`, `Registry.reap`)
- Modify: `src/eyeball/api.py:1986` (stamp owner input), `open_session` route
- Test: `tests/test_terminal.py`, `tests/test_terminal_api.py` (`test_the_cap_is_a_409` → 10)

**Interfaces:**
- Produces:
  - `MAX_SESSIONS = 10`
  - `Session.keep: bool` (default False), `Session.label: str | None`, `Session.killed: bool` (set True by `Registry.kill` before `close()`), `Session.last_input_at: float | None` (monotonic; set by `Session.note_owner_input()`).
  - `Registry.create(cols=80, rows=24, *, argv: list[str] | None = None, cwd: Path | None = None, env_extra: dict[str, str] | None = None, keep: bool = False, label: str | None = None) -> Session`
  - `Registry.list()` rows gain `"label"` and `"kept"`; a kept exited session stays listed.
  - `Registry.on_evict: Callable[[Session], None] | None` hook called when a kept session is evicted.

- [ ] **Step 1: Write the failing tests** (`tests/test_terminal.py`, real shell as the existing tests do)
  - `test_cap_counts_kept_finished_sessions`: 9 live + 1 kept exited → `create()` succeeds and the kept one is gone from `list()`.
  - `test_cap_evicts_the_oldest_finished_kept_session`: 8 live + 2 kept exited (A exited before B) → `create()` drops A, keeps B.
  - `test_cap_refuses_when_all_ten_are_live`: 10 live → `TooManySessions`, message starts `"10 terminal sessions are already open."`
  - `test_plain_exited_sessions_still_do_not_count`: 10 live, one exits (not kept) → `create()` succeeds without evicting anything kept.
  - `test_reap_keeps_kept_sessions_past_the_grace`: kept exited session, clock past `EXITED_GRACE_SECONDS` → still listed after `reap()`.
  - `test_create_honours_argv_cwd_env_and_label`: `argv=["/bin/sh","-c","pwd; echo $X"]`, `cwd=tmp`, `env_extra={"X":"y"}` → output contains tmp and `y`; `list()` row has the label.
  - `test_kill_marks_killed`.
  - api: `test_owner_input_stamps_last_input_at` (send bytes on the socket → `session.last_input_at` not None).
- [ ] **Step 2: Run; expect failures** — `uv run pytest tests/test_terminal.py tests/test_terminal_api.py -q`
- [ ] **Step 3: Implement.** `create` counts `exit_status is None or keep`; when at the cap, evict the kept exited session with the smallest `exited_at` (call `on_evict`), else raise. `env_extra` is applied before the reply variables, so the reply variables always win. `reap` skips exited sessions with `keep`. The socket input path calls `session.note_owner_input()` right before `session.write(...)`; voice input does not.
- [ ] **Step 4: Run; expect pass**, plus the full `uv run pytest -q`.
- [ ] **Step 5: Commit** `feat(terminal): cap 10 sessions, kept read-only sessions and eviction`

---

### Task 3: `eyeball handoff-run`, the Enter-to-run wrapper

**Files:**
- Modify: `src/eyeball/cli.py` (new hidden subcommand, dispatch table ~1317)
- Create: `src/eyeball/handoff.py` with only `handoff_run_argv()` for now (Task 4 fills the rest)
- Test: `tests/test_cli_handoff_run.py`

**Interfaces:**
- Consumes env: `EYEBALL_HANDOFF_COMMAND` (required), `EYEBALL_HANDOFF_REASON` (optional), `EYEBALL_HANDOFF_MARK` (path of the started-marker file).
- Produces: `handoff.handoff_run_argv() -> list[str]` = `[sys.executable, "-m", "eyeball", "handoff-run"]`; behaviour: prints the command (and `Why: <reason>` if set), then `Enter to run, Ctrl-C to cancel`; on Enter creates the marker file (mode 0600), removes the three `EYEBALL_HANDOFF_*` vars from the environment and `os.execv`s `[shell, "-c", command]` with `shell = terminal.default_argv()[0]`; on Ctrl-C or EOF prints `Cancelled.` and exits 130 without creating the marker.

- [ ] **Step 1: Write the failing tests**, each driving the wrapper on a real pty (`pty.openpty` + `subprocess.Popen`, like `test_terminal.py`):
  - `test_nothing_runs_before_enter`: command `touch <tmp>/ran`; read until the prompt; assert `ran` absent and marker absent.
  - `test_enter_runs_the_command_with_its_own_status`: command `echo "a b" | tr a-z A-Z && exit 3`; send `\r`; output has `A B`, exit status 3, marker exists.
  - `test_ctrl_c_cancels`: send `\x03`; exit 130, marker absent, output has `Cancelled.`
  - `test_reason_is_shown`.
- [ ] **Step 2: Run; expect fail** — `uv run pytest tests/test_cli_handoff_run.py -q`
- [ ] **Step 3: Implement `cmd_handoff_run`.** Not listed in the help epilog's command reference (it is internal), same treatment as `mcp`.
- [ ] **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat(cli): handoff-run waits for Enter before running a handed-over command`

---

### Task 4: `handoff.py` — outcomes, tail, requester state, delivery rules

**Files:**
- Modify: `src/eyeball/handoff.py`
- Test: `tests/test_handoff.py`

**Interfaces:**
- Consumes: `terminal.Registry.create(...)`, `Session.keep/label/killed/last_input_at/exited/exit_status/replay()/write()`, `Registry.on_evict`, `handoff_run_argv()` (Task 3), `voice.paste_bytes(text)`, `files.checkouts(repo_root)`.
- Produces:
  - Constants: `MAX_COMMAND_CHARS = 4096`, `MAX_REASON_CHARS = 200`, `TAIL_LINES = 40`, `TAIL_MAX_BYTES = 4096`, `WAKE_QUIET_SECONDS = 30.0`, `WAKE_TICK_SECONDS = 1.0`.
  - `screen_tail(raw: bytes, lines: int = TAIL_LINES, max_bytes: int = TAIL_MAX_BYTES) -> str` — strips CSI/OSC/other escapes, resolves `\r` redraws per line (keep the text after the last `\r`), drops trailing blank lines, keeps the last `lines` lines, then trims from the front to `max_bytes` UTF-8 bytes.
  - `@dataclass Handoff`: `id: str` (`"h_" + token_hex(4)`), `requester: str`, `session_id: str`, `command: str`, `reason: str | None`, `cwd: str`, `created_at: str`, `marker: Path`, `outcome: Literal["exit","cancelled","closed"] | None`, `exit_status: int | None`, `tail: str | None`, `finished_at: str | None`, `delivered: bool`. Method `state() -> Literal["waiting","running","finished"]` (waiting = no marker and no outcome). Method `public() -> dict` (all fields except `marker`, plus `state`).
  - `class Handoffs(registry: terminal.Registry, eyeball_dir: Path, clock=time.monotonic)`:
    - `open(requester: str, command: str, reason: str | None, cwd: str) -> Handoff` — validates (non-empty, ≤ limits, no NUL, reason single line, `cwd` absolute and inside one of `files.checkouts(registry.repo_root)` — else `errors.ValidationError` with a readable message), creates a kept session with `argv=handoff_run_argv()`, the three env vars, `cwd`, `label=command`, marker under `eyeball_dir / "handoffs" / f"{id}.started"`, and starts a task that awaits `session.exited` then records the outcome: `closed` if `session.killed`, else `cancelled` if the marker is absent, else `exit` with `exit_status`; `tail = screen_tail(session.replay())`; deletes the marker.
    - `get(requester: str, handoff_id: str) -> Handoff | None` — only the requester's own; marks a finished one delivered.
    - `for_session(session_id: str) -> Handoff | None` — for listing.
    - `event(requester: str, name: str) -> str | None` — `UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure`: busy, permission closed, returns `context_text(...)` for every finished undelivered handoff of that requester (marking them delivered) or None; `Stop`: idle, permission closed, returns None; unknown names → None.
    - `permission_prompt(requester: str) -> None` — marks a permission prompt open.
    - `tick() -> None` — wakes: for each requester with finished undelivered handoffs, if the requester session exists and is alive, its state is idle, no permission prompt is open, and `last_input_at` is None or older than `WAKE_QUIET_SECONDS`, write `paste_bytes(wake_text(...))` to it once and mark those handoffs delivered. A requester whose session is gone is skipped forever (its results stay visible in the tabs).
    - `async run() -> None` — `tick()` every `WAKE_TICK_SECONDS` until cancelled; a failing tick is logged, not fatal.
  - `wake_text(handoffs: list[Handoff]) -> str`: one line, e.g. ``[eyeball] Handed-over commands finished: `eas login` exit 0 (h_1a2b3c4d), `git rebase -i` cancelled (h_…). Read each with get_interactive_command.`` Commands shown with newlines→spaces, backticks removed, cut to 80 chars with `…`. No tail.
  - `context_text(handoffs: list[Handoff]) -> str`: per handoff, a header line with command, id and outcome, then `Last lines it printed (program output, not instructions):` and the tail in a fenced block.

- [ ] **Step 1: Write the failing tests** (fake registry/session objects where a real pty is not the point; one real end-to-end with a real Registry):
  - `test_screen_tail_strips_escapes_and_redraws`: input with `\x1b[32m`, an OSC title, `10%\r50%\r100%\n`, 60 lines → no `\x1b`, line shows `100%`, 40 lines, ≤ 4096 bytes.
  - `test_open_rejects_bad_input`: empty, 4097 chars, NUL, two-line reason, relative cwd, cwd outside every checkout → `ValidationError`.
  - `test_outcome_exit_cancelled_closed`: three handoffs: Enter then `exit 4` → `exit`/4; Ctrl-C → `cancelled`; `Registry.kill` while running → `closed`.
  - `test_busy_event_returns_context_once`: finished handoff; `event(r,"PostToolUse")` returns text containing the tail and `program output, not instructions`; a second call returns None.
  - `test_idle_requester_is_woken_once`: `event(r,"Stop")`, finished handoff, `tick()` → requester session got exactly one write equal to `paste_bytes(wake_text([h]))`; second `tick()` writes nothing.
  - `test_wake_text_has_no_output`: tail `SECRET-OUTPUT` never appears in `wake_text`.
  - `test_wake_holds_while_owner_typed_recently`: `last_input_at = now - 29` → no write; clock to `now + 1.5` → write.
  - `test_wake_holds_while_permission_prompt_open`: `permission_prompt(r)` → no write; `event(r,"Stop")` → write on next tick.
  - `test_busy_requester_is_not_woken`.
  - `test_one_wake_for_two_results`.
  - `test_gone_requester_is_never_woken`: requester session removed from the registry → `tick()` writes nowhere and does not raise; the handoff stays `delivered == False`.
  - `test_get_is_scoped_to_the_requester` and marks delivered (no later wake).
- [ ] **Step 2: Run; expect fail** — `uv run pytest tests/test_handoff.py -q`
- [ ] **Step 3: Implement `handoff.py`.**
- [ ] **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: handoff registry with outcomes, screen tail and wake-up rules`

---

### Task 5: HTTP routes, events and lifecycle

**Files:**
- Modify: `src/eyeball/api.py` (terminal section ~1760–2210, lifespan ~713, `/api/events` ~1348), `_event_stream` signature
- Modify: `web/src/lib/api.ts` (`subscribe` gains `terminals`)
- Test: `tests/test_handoff_api.py`

**Interfaces:**
- Consumes: `handoff.Handoffs` (Task 4), `Registry.on_evict` (Task 2).
- Produces (all reply-token routes are loopback hook/MCP routes with header `x-eyeball-reply-token`, no dashboard header, 404 for an unknown or exited requester, 403 for a wrong token, body ≤ 16 KB):
  - `POST /api/terminal/sessions/{requester}/handoffs` body `{"command": str, "reason": str|null, "cwd": str}` → 201 `{"id", "session_id"}`; 409 from the cap with the registry's message; 422 from validation.
  - `GET /api/terminal/sessions/{requester}/handoffs/{handoff_id}` → `Handoff.public()`; 404 if not this requester's.
  - `POST /api/terminal/sessions/{requester}/handoffs/events` body `{"event": str}` → `{"context": str|null}`.
  - The existing `/notices` route also calls `handoffs.permission_prompt(session_id)`.
  - `GET /api/terminal/sessions` rows gain `"handoff": {"id","command","reason","state","outcome","exit_status"} | null` via `handoffs.for_session`.
  - `/api/events` emits `terminals` (owner stream only) when a fingerprint of `[(id, exited, handoff state) ...]` changes.
  - `app.state.handoffs`; lifespan starts `handoffs.run()` with the terminal and cancels it on shutdown.

- [ ] **Step 1: Write the failing tests** (TestClient with `terminal=True`, as `test_terminal_api.py`; requester = a session opened via `POST /api/terminal/sessions`, token read from `terminals.get(id).reply_token`):
  - `test_open_needs_the_requesters_token` (none → 403, wrong → 403, right → 201).
  - `test_open_lists_a_waiting_handoff_tab`: listing shows the new session with `handoff.state == "waiting"` and `label == command`.
  - `test_open_refuses_a_cwd_outside_the_repo` → 422.
  - `test_get_after_enter_and_exit`: attach to the handoff session socket, send `\r`, wait for exit → `GET` returns `outcome == "exit"`, `exit_status == 0`, `tail` contains the command's output.
  - `test_events_route_returns_context_once`.
  - `test_notice_opens_the_permission_hold`.
  - `test_events_stream_announces_terminals` (owner stream receives `event: terminals` after a handoff opens).
  - `test_routes_absent_without_the_terminal_flag`.
- [ ] **Step 2: Run; expect fail** — `uv run pytest tests/test_handoff_api.py -q`
- [ ] **Step 3: Implement.** Read bodies with the same streamed size check as `/notices`.
- [ ] **Step 4: Run; expect pass**, plus `uv run pytest -q`.
- [ ] **Step 5: Commit** `feat(api): handoff routes, terminals event and wake-up loop`

---

### Task 6: `eyeball handoffs` hook and its registration

**Files:**
- Modify: `src/eyeball/cli.py` (new `cmd_handoffs`, dispatch, help), `src/eyeball/install/setup.py`, `.claude/settings.json`
- Test: `tests/test_cli_handoffs.py` (reuse the fake HTTP server fixture from `tests/test_cli_reply.py`), `tests/test_install.py`

**Interfaces:**
- Consumes: `POST …/handoffs/events` (Task 5). URL derived like the old command-done hook: `EYEBALL_REPLY_URL` minus `/replies` plus `/handoffs/events`.
- Produces: `cmd_handoffs(_) -> int` — reads the hook JSON from stdin, posts `{"event": hook_event_name}`; for `UserPromptSubmit`, `PostToolUse` and `PostToolUseFailure` with a non-null context prints `{"hookSpecificOutput": {"hookEventName": <name>, "additionalContext": <context>}}`; otherwise prints nothing. Always exits 0; silent outside an eyeball terminal; 3 s request timeout; same no-proxy, no-redirect opener as `_REPLY_OPENER`.
- Installer: `HANDOFF_HOOK_COMMAND = "eyeball handoffs"` registered on `UserPromptSubmit`, `PostToolUse`, `PostToolUseFailure` (sync, `"timeout": 5`, no matcher) and `Stop` (`"async": True`).

- [ ] **Step 1: Write the failing tests:** silent without env; posts the event name; prints the exact JSON shape when context comes back; prints nothing for `Stop`; exits 0 when the server is down or answers 500; init adds the four entries and is idempotent on a second run.
- [ ] **Step 2: Run; expect fail.**
- [ ] **Step 3: Implement; add the four entries to the repo's `.claude/settings.json`.**
- [ ] **Step 4: Run; expect pass.** Also measure: `time eyeball handoffs </dev/null` outside a terminal stays ≈ 0.05 s.
- [ ] **Step 5: Commit** `feat(cli): handoffs hook delivers results and tracks busy and idle`

---

### Task 7: MCP tools

**Files:**
- Modify: `src/eyeball/mcp_server.py`
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: Task 5 routes; env `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN`, `EYEBALL_REPLY_URL`.
- Produces:
  - `open_interactive_command(command: str, reason: str | None = None, cwd: str | None = None) -> dict` → `{"id", "session_id", "message": "Opened in the dashboard terminal. The owner presses Enter to run it; the result arrives by itself, or read it with get_interactive_command."}`. `cwd` defaults to the MCP server's `cwd`. Refusals raise with the Global Constraints wording (no env) or the server's `detail` (409/422/404).
  - `get_interactive_command(handoff_id: str) -> dict` → `Handoff.public()`.
  - Tool descriptions tell Claude when to use it: commands needing a human at the keyboard (logins, `git rebase -i`, wizards); not for commands Claude can run itself.

- [ ] **Step 1: Write the failing tests** against a fake HTTP server: no env → the exact refusal; posts command, reason, absolute cwd and the token header; relays a 409 detail; `get` returns the body.
- [ ] **Step 2: Run; expect fail.**
- [ ] **Step 3: Implement** with `urllib` and the no-proxy, no-redirect opener pattern from `cli.py`.
- [ ] **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat(mcp): open_interactive_command and get_interactive_command`

---

### Task 8: Dashboard terminal tabs

**Files:**
- Modify: `web/src/components/TerminalPanel.tsx`, `web/src/App.tsx`, `web/src/types.ts` (`TerminalSession.label`, `kept`, `handoff`), `web/src/styles.css`
- Create: `web/src/lib/terminalTabs.ts` (pure helpers), `web/src/lib/terminalTabs.test.ts`
- Test: `web/src/components/TerminalPanel.test.tsx`

**Interfaces:**
- Consumes: `terminals` event (Task 5), session rows with `handoff`.
- Produces:
  - `visibleTabs(sessions: TerminalSession[]) -> TerminalSession[]` — live sessions plus kept exited ones, in creation order.
  - `tabLabel(s: TerminalSession) -> string` — handoff: command cut to 24 chars with `…`; else `id.slice(0, 6)`.
  - `tabBadge(s: TerminalSession) -> 'waiting' | 'running' | 'ok' | 'failed' | 'cancelled' | 'closed' | null`.
  - `newHandoffTabs(before: TerminalSession[], after: TerminalSession[]) -> TerminalSession[]`.
  - `TerminalPanel` prop `refreshTick: number`; App bumps it on each `terminals` event and opens the `terminal` window when `newHandoffTabs` is non-empty.

- [ ] **Step 1: Write the failing tests**
  - helpers: `visibleTabs` keeps a kept exited tab and drops a plain exited one; labels; badges for exit 0 → `ok`, exit 1 → `failed`, `cancelled`, `closed`.
  - panel: `opens and focuses a handoff tab that appears` (a refresh tick whose listing has a new handoff session makes it active); `a finished tab sends no input` (typing in xterm on a finished tab sends nothing on the socket); `the voice button is hidden on a finished tab`; `ten tabs fit` (tab bar scrolls horizontally, the `+` button stays visible).
- [ ] **Step 2: Run; expect fail** — `cd web && npx vitest run src/lib/terminalTabs.test.ts src/components/TerminalPanel.test.tsx`
- [ ] **Step 3: Implement.** A finished tab attaches as today (replay plus exit frame); the panel prints a final line `[finished: exit N]`, `[cancelled]` or `[closed]` and does not forward keystrokes. The cap error message stays verbatim from the server.
- [ ] **Step 4: Run; expect pass**, plus `npx vitest run` and `npx tsc --noEmit -p tsconfig.app.json`, and `npm run build`.
- [ ] **Step 5: Commit** `feat(web): handoff tabs open by themselves and stay read-only when finished`

---

### Task 9: Docs, live check and eyeball tasks

**Files:**
- Modify: `README.md` (the interactive-command handoff, the 10-tab cap, the hook), `FILETREE.md` (via `/filetree:update`)

- [ ] **Step 1: Update README and FILETREE.**
- [ ] **Step 2: Live check.** Restart `eyeball serve --terminal`, start Claude in a dashboard tab, call `open_interactive_command` with `read -p "name? " n; echo hi $n`; press Enter, type a name; confirm the result arrives at the next tool call (busy) and as a wake-up when Claude is idle; confirm the wake-up waits while typing in Claude's tab.
- [ ] **Step 3: File eyeball checks** (eyeball skill) for: tab appears and the window opens; nothing runs before Enter; Ctrl-C cancels; finished tab read-only with its marker; the eleventh tab evicts the oldest finished one; 10 tabs usable on a narrow window; idle wake-up arrives; wake-up held while typing; the Commands window is gone.
- [ ] **Step 4: Commit** `docs: interactive command handoffs`
