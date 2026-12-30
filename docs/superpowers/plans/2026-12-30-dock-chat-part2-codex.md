# Codex chat in the dashboard: implementation plan (part 2 of 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Codex button in the dock opens chats with the owner's own Codex, with all that a Claude chat has: new, continued or resumed, Copy, files, questions with buttons, plans, background work, to a terminal and back.

**Architecture:** One `codex app-server` per chat, spoken to over stdin and stdout by a new `CodexAgent` that fits the `Agent` protocol of part 1. `Chats`, the routes and the window stay one implementation; what they say or do for Claude only becomes a small description per agent. A second, shared app-server reads lists and old messages.

**Tech Stack:** Python 3.12+ (asyncio, no new package), FastAPI; React 19, TypeScript, vitest; Codex 0.180.0.

**Spec:** `docs/superpowers/specs/2026-12-29-dock-chat-design.md`, above all "Codex, as tried".

## Global Constraints

- Work in `/media/dev/eyeball_tracker-chat`, branch `feat/dock-chat`. **Never push it, never merge it into `main`.**
- Never restart an `eyeball-*` service, never install over the owner's copy. Tests never touch the real home or start the real `codex`; only Task 9 does that, by hand, in a temporary repo.
- Heavy runs one at a time, through `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 <command>`.
- Tests: `env HOME=$(mktemp -d) UV_CACHE_DIR=/home/carpez/.cache/uv /home/carpez/.pyenv/versions/3.14.4/bin/uv run --python 3.13 pytest -q <files>`; web: `cd web && npx vitest run`, `npm run lint`, `npm run build`.
- `codex` is the owner's installed one (`shutil.which("codex")`). Oldest version: `0.180.0`.
- No sign-in is offered and `auth.json` is never read. What `account/*` reports is not asked for, sent on or logged. No chat text, command or protocol line in any log.
- Every start, resume and turn names the sandbox, `approvalPolicy: "on-request"` and `approvalsReviewer: "user"`. If the answer to a start or resume shows anything else, the chat ends with a reason. `danger-full-access`, `never` and `auto_review` are never sent.
- No answer, an error, a lost connection or an unknown request is never a yes.
- Codex is not started with write access before the owner said yes to the trust question for Codex.
- The chat's token goes only into the tool server's `env` in the `config` of start and resume: never into Codex's own environment or arguments.
- `CodexAgent` sends `TurnStart` for each turn and `SessionEvent` once the session is known, and never a `TurnStart` without a `TurnEnd`.
- Claude chats behave and read as before. Texts for people: plain English, "repo" and "computer", no em dashes. The button reads `Codex`, plain text, no logo.
- User-visible changes: one line in `CHANGELOG.md` under `[Unreleased]`, `Added` (Task 8 has it).

## Review Focus

1. Codex dies, or its answer is lost, while it waits for an approval: the question closes as not answered, nothing is allowed, the chat offers Resume (Task 4).
2. The repo's `.codex/config.toml` sets full access or `approval_policy = "never"`: the chat still asks, or does not start (Task 4).
3. Stop is pressed while a plan or choice is open after Codex's own turn has ended: the chat becomes idle and goes on (Task 5).
4. A line from Codex is larger than asyncio's 64 KB default, as with a big command output or picture: it is read whole (Task 2).
5. The session is open in a full-screen `codex` elsewhere: a plain refusal, no half-open chat (Tasks 4, 7).

## Files

| File | Holds |
|---|---|
| `src/eyeball/agentchat/agents.py` | what differs per agent: name, program, maker, sessions, trust, terminal command |
| `src/eyeball/agentchat/codex_rpc.py` | `CodexServer`: the process, requests, answers, notifications, version |
| `src/eyeball/agentchat/codex_items.py` | Codex's items to ours, live and from history |
| `src/eyeball/agentchat/codex.py` | `CodexAgent` |
| `src/eyeball/agentchat/codex_questions.py` | approvals, choices and plans to our questions, answers back |
| `src/eyeball/agentchat/codex_sessions.py` | `CodexReader`: list and history by a shared app-server |
| `src/eyeball/agentchat/codex_trust.py` | what the repo brings for Codex |
| `tests/agentchat/fake_codex.py` | a stand-in program that plays back recorded lines |
| `web/src/components/chat/*`, `App.tsx`, `lib/chatApi.ts`, `lib/windows.ts` | the same window for either agent |
| `scripts/codex-chat-check.py` | the trial with the real Codex, by hand |

What the real Codex sent is in `/media/storage/claude-tmp/codexreal-mhexN5/*.jsonl` (`<` from Codex, `>` to it). Tests get short excerpts, without paths of this computer, plugin lists or account data. The protocol's types: `codex app-server generate-ts --experimental -o <folder>`, ready in `/media/storage/claude-tmp/codex-N3u2bg/ts`.

---

### Task 1: One description per agent

**Files:** Create `agentchat/agents.py`, `tests/agentchat/test_agents.py`. Modify `model.py`, `chats.py`, `claude.py`, `routes.py`, `trust.py`, `api.py:1149`, their tests.

**Interfaces, produced:**

```python
# model.py
class AgentInfo: ...; modes: list[dict]          # {"value", "name", "about": str | None}
class Agent(Protocol):
    async def send(self, text: str, pictures: list[str] = ()) -> None: ...   # paths of attached pictures
# agents.py
@dataclass(frozen=True)
class AgentKind:
    id: str; name: str                            # "claude", "Claude"
    cli: Callable[[], str | None]
    missing: str                                  # "Claude Code was not found on this computer."
    make: Callable[[Chat, Ask], Agent]
    sessions: Callable[[Path], Awaitable[list[dict]]]                 # the rows of `list_claude`
    history: Callable[[list[str], str, str | None], Awaitable[Page]]
    where_open: Callable[[str], dict | None]
    trust: Trust; what_starts: Callable[[Path], dict]; trust_question: str
    terminal: Callable[[str, str], list[str]]     # (cli, session id) -> argv
```

`state()` gains `"modes"` and `"agent_name"`. `add_routes(..., kinds: dict[str, AgentKind])` replaces the constant `AGENT`; `chat_agents` in the config lists the kinds whose `cli()` finds something. Claude's trust file and its contents stay as they are.

- [ ] **Step 1:** Failing tests: `test_two_kinds_have_their_own_trust` (yes for one leaves the other's question), `test_unknown_agent_is_refused` (400), `test_a_session_resumes_with_the_chats_own_kind`, `test_state_names_the_modes`, `test_texts_name_the_agent` (a chat of a kind named "Codex": "Stop Codex or answer it first.", "Codex could not be started. Try again.", "It is not known whether your last message and its files reached Codex.").
- [ ] **Step 2:** Run `tests/agentchat/test_agents.py`: they fail.
- [ ] **Step 3:** Implement. Move Claude's parts into its `AgentKind`; every text in `chats.py` and `routes.py` that says Claude takes the name. `Chat._hand_over` passes the paths of attachments ending in .png, .jpg, .jpeg, .gif or .webp as `pictures`; `ClaudeAgent.send` ignores them.
- [ ] **Step 4:** `pytest tests/agentchat` and the api tests pass; no assertion about Claude's behaviour or texts changed.
- [ ] **Step 5:** Commit `refactor(chat): what differs per agent is in one place`.

### Task 2: Speaking to `codex app-server`

**Files:** Create `codex_rpc.py`, `tests/agentchat/fake_codex.py`, `test_codex_rpc.py`.

**Interfaces, produced:**

```python
OLDEST = (0, 180, 0)
class CodexError(EyeballError): code: int | None      # Codex said no; its text is shown, never logged
class CodexServer:
    def __init__(self, cli: str, cwd: Path, env: dict[str, str],
                 on_note: Callable[[str, dict], None],
                 on_request: Callable[[str, dict], Awaitable[dict | None]],   # None: refuse with an error
                 on_gone: Callable[[], None]) -> None: ...
    async def start(self) -> None                       # initialize, initialized, version
    async def call(self, method: str, params: dict, seconds: float = 60) -> dict
    async def close(self) -> None                       # stdin closed; ended by force after 5 s, with its group
def codex_env() -> dict[str, str]                       # the server's own, without EYEBALL_*, CLAUDE*, CLAUDECODE, AI_AGENT
```

`initialize` sends `clientInfo` `{"name": "eyeball", "title": "Eyeball", "version": <ours>}` and `capabilities: {"experimentalApi": True}`. The version is read from `userAgent` (`eyeball/0.180.0 (...)`).

- [ ] **Step 1:** Failing tests: `test_answers_reach_their_calls` (two calls, answered in reverse), `test_a_line_of_five_megabytes_is_read`, `test_a_request_waits_without_blocking_notes`, `test_an_unknown_request_gets_an_error`, `test_a_handler_that_raises_is_an_error_for_codex`, `test_calls_fail_when_the_program_ends`, `test_an_older_version_is_refused` ("Codex 0.169.1 is too old for the chat. It needs 0.180.0 or newer."), `test_a_version_that_cannot_be_read_is_refused`, `test_close_ends_what_it_started`, `test_nothing_of_a_line_is_logged` (also a broken one), `test_env_has_no_token_and_no_outer_session`.
- [ ] **Step 2:** They fail. **Step 3:** Implement, with a reader of its own instead of `readline`'s limit, and stderr to `/dev/null`. **Step 4:** They pass.
- [ ] **Step 5:** Commit `feat(chat): speak to codex app-server`.

### Task 3: Codex's items as ours

**Files:** Create `codex_items.py`, `test_codex_items.py`. Modify `web/src/lib/chatActions.ts`, `components/chat/ActionInput.tsx`, their tests.

**Interfaces, produced:** `class CodexItems: feed(method: str, params: dict) -> list[Event]; cut_off() -> list[Event]; change_of(item_id: str) -> list[dict] | None` and `history(items: list[dict], files_key: bytes) -> list[dict]`.

| Codex | Ours |
|---|---|
| `userMessage` | live: dropped, the chat has shown it; history: `user`, with attachments by `taken_apart`, a sealed or `FROM_EYEBALL` text as in `claude_items` |
| `agentMessage` + `item/agentMessage/delta` | `reply`; with `questions`: nothing here, see Task 5 |
| `commandExecution` | action `Bash` `{"command", "folder"?}`, the wrapper `/bin/bash -lc '...'` taken off only if it is exactly shell, `-lc` and one argument; result `aggregatedOutput`; `failed` for another exit code than 0; `declined`: `denied` |
| `fileChange` | action `Patch` `{"changes": [{"path", "kind", "moved_to"?, "diff"}]}` |
| `mcpToolCall` | action `mcp__<server>__<tool>` |
| `webSearch`, `imageView`, any other with a name | action by its type, its fields as input |
| `plan` | `reply` in history; live see Task 5 |
| `contextCompaction` | `Compacted` |
| `reasoning`, `sleep`, `hookPrompt` | nothing |
| `error` with `willRetry: false` | note with its message; `codexErrorInfo` `unauthorized`: offer `sign_in` |

- [ ] **Step 1:** Failing tests, one per row, from recorded excerpts; `test_a_piece_before_its_item_starts_it`; `test_history_is_what_was_shown_live` (same recording by both ways gives the same items but for ids of user messages); `test_an_unclosed_action_is_over_after_cut_off`. Web: `summary` says "Changed 2 files" for one `Patch` of two files and "Read 1 file" is not claimed for `Bash`; `ActionInput` shows each path, "new file", "deleted" or "moved to ...", and the diff's lines whole.
- [ ] **Step 2-4:** Fail, implement, pass. **Step 5:** Commit `feat(chat): Codex's messages and actions`.

### Task 4: `CodexAgent`

**Files:** Create `codex.py`, `test_codex_agent.py`.

**Interfaces, consumed:** Tasks 1-3. **Produced:** `CodexAgent(*, cli, cwd, resume, ask, tool: dict, extra_context: Callable[[], str | None], files_key)`, an `Agent`; `eyeball_tool(chat, base_url) -> dict` with `command` `sys.executable`, `args` `["-m", "eyeball", "mcp"]`, `env` `EYEBALL_CHAT_ID`, `EYEBALL_CHAT_TOKEN`, `EYEBALL_CHAT_URL`, `cwd` the repo.

Modes: `workspace` "Works in this repo" (about: "Changes files here and runs commands in Codex's sandbox without asking. Asks before it leaves that.") `workspaceWrite`; `read-only` "Reads only" (about: "Asks before each change.") `readOnly`; `plan` "Plans" `readOnly` with `collaborationMode` `plan`. The first two send `collaborationMode` `default`. `networkAccess` and `writableRoots` are those the start reported, so the owner's configuration counts.

Start: `thread/start` or `thread/resume` (`excludeTurns: true`) with the constraints above, `config: {"mcp_servers.eyeball": tool}`, and `developerInstructions` = the owner's own from `config/read`, if any, then "When a command needs the owner's keyboard (sudo, a password, a login) or they should run it themselves, open it with the eyeball tool open_interactive_command. Never print it for them to copy." The mode is the one kept for the session, else `read-only` if `config/read` says so, else `workspace`. Models from `model/list`, all pages, without `hidden` ones. Commands: `compact`, `clear`, then `skills/list` that are enabled.

Turns: `turn/start` with the text, a `localImage` per picture, and mode and model each time. A message that begins with `/<skill>` goes as `$<skill>` with a `skill` item; `/compact` calls `thread/compact/start`; `/clear`, `/new`, `/reset` start a new thread, whose id comes as `SessionEvent`. After each finished action, `extra_context()` is sent with `turn/steer`, as Claude's hook does.

Background: a command whose item has started and not completed when the turn ends is a `TaskEvent`; its completion ends it. `stop_task` calls `thread/backgroundTerminals/terminate` with its `processId`.

- [ ] **Step 1:** Failing tests against `fake_codex.py`: `test_start_names_sandbox_policy_and_reviewer`; `test_another_sandbox_than_asked_for_ends_the_start` (also policy and reviewer, start and resume); `test_a_turn_gives_start_items_and_end`; `test_each_turn_repeats_mode_and_model`; `test_the_token_is_only_in_the_tools_env`; `test_own_instructions_stay_in_front`; `test_stop_leaves_a_running_command_as_background_work`; `test_a_background_command_can_be_stopped`; `test_clear_gives_a_new_session`; `test_compact_is_a_turn_with_an_end`; `test_a_skill_goes_as_a_skill`; `test_a_path_is_no_command` (`/etc/hosts is wrong`); `test_results_reach_a_running_turn`; `test_codex_that_ends_during_an_approval_allows_nothing`; `test_active_writer` ("This session is open in another program. Close it there first."); `test_not_signed_in` (note that offers `sign_in`); `test_a_failed_turn_says_why` (usage limit).
- [ ] **Step 2-4:** Fail, implement, pass. **Step 5:** Commit `feat(chat): chats with Codex`.

### Task 5: Codex's questions

**Files:** Create `codex_questions.py`, `test_codex_questions.py`. Modify `codex.py`, `web/src/components/chat/ChatQuestion.tsx` and test.

| Codex asks | Card | yes / always / no |
|---|---|---|
| `item/commandExecution/requestApproval` | permission `Bash`, whole command, `folder` if not the chat's, `why` = reason; with `networkApprovalContext` "Codex wants to reach <host>" | `accept` / `acceptWithExecpolicyAmendment` as offered / `decline` |
| `item/fileChange/requestApproval` | permission `Patch` with `change_of(itemId)`; a `grantRoot` is named in `why`; without a known change: no, with a note | `accept` / not offered / `decline` |
| `item/permissions/requestApproval` | permission with each folder and the network named | exactly what was asked, `scope: "turn"` / not offered / `permissions: {}` |
| `mcpServer/elicitation/request` with `_meta.codex_approval_kind` `mcp_tool_call` | permission `mcp__<server>__<tool>` with `tool_params` | `accept` with `content: {}` / not offered / `decline` |
| the same for our own `open_interactive_command` and `get_interactive_command` | none: it runs nothing until the owner presses Enter | `accept` |
| any other elicitation | none | `decline`, and a note that offers the terminal |
| `item/tool/requestUserInput` | choice; `isSecret`: none, empty answers and a note | `answers` by question id |
| `agentMessage` with `questions` | choice | a message with the answers: `turn/steer` while the turn runs, else `turn/start` |
| a `plan` item when its turn ends | plan | mode `workspace` and the turn "Implement the plan." / - / with a reason: a turn with it in plan mode; without: `TurnEnd` |

"Always" shows the rule as "Commands that begin with: ..." and, as where it is saved, "for all repos, in Codex's own rules. They then run outside its sandbox." A denial's reason goes by `turn/steer`: "The owner said no to that, with this reason: ...". While a plan or choice is open after Codex's turn, the adapter holds back `TurnEnd`; `stop()` then closes the question and sends it.

- [ ] **Step 1:** Failing tests: one per row with the exact JSON that goes back; `test_nobody_answered_is_a_no` (each row); `test_serverRequest_resolved_closes_the_question`; `test_a_second_approval_of_one_item_is_a_question_of_its_own` (by `approvalId`); `test_stop_with_an_open_plan_gives_the_turns_end`; `test_an_owner_who_chose_reads_only_before_the_plan_gets_that_mode_after_it`; `test_our_tool_name_on_another_server_is_asked`. Web: the card for `Patch` shows the whole diff before Allow; the rule's text and place are shown before "always" is set.
- [ ] **Step 2-4:** Fail, implement, pass. **Step 5:** Commit `feat(chat): answer Codex with buttons`.

### Task 6: What a repo brings for Codex

**Files:** Create `codex_trust.py`, `test_codex_trust.py`. Modify `brought.py` only to share its walk.

**Produced:** `what_starts(repo_root: Path) -> dict`, the shape of `trust.what_starts` with its `digest`. For every `.codex` folder of the repo: `config.toml`'s MCP servers with their whole command or address, hooks there and in `hooks.json` with "does not run until you review it with /hooks in a terminal", `rules/*.rules` with their text, and all other settings by name and value; `.agents/skills/*/SKILL.md` by name. What cannot be read is listed as that, never left out. The question: "Do you trust the files in this repo? Codex may start commands from them. Codex will also trust this repo in a terminal."

- [ ] **Step 1:** Failing tests: each kind is listed; a folder below the root counts; broken TOML is named; a link out of the repo is named and not followed; control characters are shown as such; a changed rule changes the digest; secrets in a server's `env` are shown by name only, as for Claude.
- [ ] **Step 2-4:** Fail, implement (`tomllib`), pass. **Step 5:** Commit `feat(chat): ask before Codex loads what a repo brings`.

### Task 7: Sessions, and Codex in the routes

**Files:** Create `codex_sessions.py`, `test_codex_sessions.py`. Modify `agents.py`, `routes.py`, `api.py`, `terminal.py` (`KNOWN_AGENTS` stays), `tests/agentchat/test_routes.py`.

**Produced:** `class CodexReader: async list(repo_root) -> list[dict]; async history(session_ids, cwd, before) -> Page; async close()`. It calls only `thread/list` and `thread/items/list`, starts in an empty folder of its own so that no repo's configuration is loaded, and ends after 60 s without use and with Eyeball. List: all pages, `modelProviders: []`, default sources, then the folder filter of `list_claude`; title = `name` or the start of `preview` without an attachment block. History: `sortDirection: "desc"`, pages until 200 items of ours; `before` finds its place by reading on from the newest.

Open in terminal runs `codex resume <id>`. The routes remember the terminal for the session, so the list marks it and leads there until Codex has ended in it. A session open elsewhere shows Codex's refusal.

- [ ] **Step 1:** Failing tests: sessions of a subfolder and a worktree are in, those of a neighbour `repo-2` are not; two pages are joined; a broken row is left out; earlier items neither repeat nor skip; the reader never sends `thread/resume` or `thread/start`; it ends when unused; a list with Codex signed out still works; routes: open, trust, resume, terminal and back, handoff with the chat's token, tester refused, locked device refused, `chat_agents` is `["claude", "codex"]`.
- [ ] **Step 2-4:** Fail, implement, pass with the whole Python suite. **Step 5:** Commit `feat(chat): Codex's sessions and routes`.

### Task 8: The Codex button and window

**Files:** Modify `App.tsx`, `lib/windows.ts`, `lib/workspace.ts`, `lib/hotkeys.ts`, `lib/chatApi.ts`, `lib/watchChats.ts`, `lib/useStartChat.ts`, `lib/useToTerminal.ts`, `components/chat/*`, tests; `CHANGELOG.md`, `docs/chat.md`, `README.md`.

**Produced:** panel id `codex` after `claude`; `ChatPanel`, `ChatMenu`, `ChatView`, `ChatComposer` take `agent: { id: 'claude' | 'codex'; name: string }` and show only its chats; modes and their explanations come from `state.modes`, and the constant `MODES` goes. "Sign in from a terminal" types `codex login --device-auth` for Codex. Each window keeps its own place, tabs and drafts.

- [ ] **Step 1:** Failing tests: the button shows only if `chat_agents` has `codex`; a chat of one agent never appears in the other's window, menu or dot; every text of a Codex window says Codex (render each state and look for "Claude": none); a saved window layout from before still loads; Claude's snapshots are unchanged.
- [ ] **Step 2-4:** Fail, implement, pass: vitest, lint, build.
- [ ] **Step 5:** `CHANGELOG.md`, `Added`: "Chat with Codex from the dock, as with Claude: start or resume a session, answer its questions with buttons, copy any code block and give it files." `docs/chat.md`: a section on Codex with what differs (modes, always, trust, Stop), and the line that says only Claude goes. Commit `feat(web): a Codex button in the dock`.

### Task 9: With the real Codex

**Files:** Create `scripts/codex-chat-check.py`; fixes where needed.

- [ ] **Step 1:** The script, as `scripts/claude-chat-check.py`, in a temporary repo: reply in pieces, approval yes and no with a reason, choice, plan and yes to it, Stop with a command that goes on, background Stop, picture, resume, second writer refused. One line per point. It ends with status 1 if one fails.
- [ ] **Step 2:** Run it three times: all points pass each time.
- [ ] **Step 3:** By hand, a test server with a temporary home but the real `CODEX_HOME`, in a real browser: all of part 1's trial, and what is still untried: the full-screen `codex resume` and back; "always" with a harmless command, after which its line is taken out of `~/.codex/rules/default.rules` again; approval of a permission request; `sudo true` handed to a tab. Correct the design where it differs.
- [ ] **Step 4:** Full Python and web runs. The whole-branch review covers `22000af..HEAD`.
- [ ] **Step 5:** Eyeball checks for the owner. Installing waits for the owner's yes.
