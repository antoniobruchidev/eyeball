# Claude chat in the dashboard: implementation plan (part 1 of 3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Claude button in the dashboard's dock opens chats with the owner's own Claude Code, without a terminal: new, continued or resumed, with Copy on every code block and buttons for questions.

**Architecture:** The repo's server starts `claude` through the Claude Agent SDK, one program per chat. A new package `eyeball/agentchat/` turns its messages into neutral items (Codex joins in part 2) and keeps chats, queue and questions. Browsers read a chat over a one-way websocket and act through ordinary routes.

**Tech Stack:** Python 3.12+, FastAPI, `claude-agent-sdk` 0.2.205; React 19, TypeScript, vitest.

**Spec:** `docs/superpowers/specs/2026-12-29-dock-chat-design.md`

## Global Constraints

- Work in `/media/dev/eyeball_tracker-chat`, branch `feat/dock-chat`. **Never push it, never merge it into `main`**: the repo is public and the owner waits for Anthropic's answer.
- Never restart an `eyeball-*` service, never install over the owner's copy, never touch the real home. Try things with a temporary home and `scratchpad` repos.
- Tests: `env HOME=$(mktemp -d) UV_CACHE_DIR=/home/carpez/.cache/uv /home/carpez/.pyenv/versions/3.14.4/bin/uv run --python 3.13 pytest -q <files>`; web: `cd web && npx vitest run`, `npm run lint`, `npm run build`.
- `claude` is always the owner's installed one (`shutil.which("claude")`, passed as `cli_path`). The SDK's bundled copy (312 MB) is never installed.
- No sign-in is offered and no credential is read. The account data the SDK reports (`email`, `organization`) never leaves the server and is never logged. No chat text in any log.
- Owner only; exists only where the terminal is on; another device needs the terminal password (`_unlock_required`).
- Never offer or stay in `bypassPermissions` or `dontAsk`. No answer, an error or a lost connection is never a yes.
- Limits: 10 running chats; ended after 8 hours without use, after 3 days while a question or background work is open; 200 messages shown at first.
- Texts for people: plain English, "repo" and "computer", no em dashes. The dock button reads `Claude`, plain text, no logo.
- Known flake, on `main` too: `TerminalPanel.test.tsx` "finished tab" tests.

## Review Focus

1. The owner's settings start Claude in `bypassPermissions`: the chat must start in "Asks first" instead (Task 2).
2. `/clear` gives the chat a new session id: Open in terminal and the session list must use the new one (Tasks 2, 3).
3. A message such as `/etc/hosts is wrong` or `/tmp is full` is not a command and must be sendable (Task 11).
4. Two windows answer one question at the same moment: one answer counts, the other gets "Already answered" (Task 3).
5. A reply is still being written inside an open code fence: no Copy that would give half a block (Task 7).

## Files

| File | Holds |
|---|---|
| `src/eyeball/agentchat/__init__.py` | nothing |
| `src/eyeball/agentchat/model.py` | items, questions, answers, events, the `Agent` protocol |
| `src/eyeball/agentchat/claude_items.py` | Claude's messages to items, live and from history |
| `src/eyeball/agentchat/claude.py` | `ClaudeAgent`, the only file that starts the SDK |
| `src/eyeball/agentchat/chats.py` | `Chat` and `Chats`: queue, questions, viewers, limits |
| `src/eyeball/agentchat/sessions.py` | session list, history, where a session is open |
| `src/eyeball/agentchat/trust.py` | what the owner trusts, kept outside the repo |
| `src/eyeball/agentchat/routes.py` | `/api/chats/*` |
| `web/src/lib/clipboard.ts` | exists; Copy goes through `copyOnClick` |
| `web/src/components/CopyButton.tsx` | the one Copy button |
| `web/src/lib/chatApi.ts`, `chatState.ts`, `useChat.ts` | types and calls, pure reducer, socket |
| `web/src/components/chat/` | `ChatPanel`, `ChatView`, `ChatItems`, `ChatQuestion`, `ChatComposer`, `ChatMenu`, `ChatBar` |

---

### Task 1: Items, and Claude's messages as items

**Files:** Create `agentchat/__init__.py`, `model.py`, `claude_items.py`; `tests/agentchat/__init__.py`, `tests/agentchat/test_claude_items.py`. Modify `pyproject.toml`, `uv.lock`.

**Interfaces, produced** (`model.py`; items and questions are plain dicts because they go out as JSON):

```python
# item: {"id": str, "t": "user", "text": str, "from": "owner" | "eyeball"}
#       {"id": str, "t": "reply", "text": str, "done": bool}
#       {"id": str, "t": "action", "tool": str, "input": dict, "result": str | None, "failed": bool, "done": bool}
#       {"id": str, "t": "question", "question": Question}
#       {"id": str, "t": "note", "text": str, "offer": "sign_in" | "resume" | "terminal" | None}
# Question: {"id": str, "kind": "permission" | "choice" | "plan", "tool": str, "title": str, "input": dict,
#            "why": str | None, "always": {"rules": [str], "saved": str} | None,
#            "state": "open" | "answered" | "gone", "answer": Answer | None}
# Answer: {"answer": "allow" | "always" | "deny", "reason": str | None, "answers": {question text: str} | None}

@dataclass
class ItemEvent: item: dict            # new, or replaces the one with its id
@dataclass
class PieceEvent: id: str; text: str   # to append to that reply
@dataclass
class TaskEvent: id: str; text: str; running: bool
@dataclass
class TurnEnd: session_id: str | None; stopped: bool
@dataclass
class ModeEvent: mode: str
@dataclass
class Ended: reason: str | None        # None: closed on purpose
Event = ItemEvent | PieceEvent | TaskEvent | TurnEnd | ModeEvent | Ended

@dataclass
class AgentInfo: mode: str; model: str | None; models: list[dict]; commands: list[dict]
# models: {"value", "name"}; commands: {"name", "description"}

class Agent(Protocol):
    async def start(self) -> AgentInfo: ...
    def events(self) -> AsyncIterator[Event]: ...
    async def send(self, text: str) -> None: ...
    async def stop(self) -> None: ...
    async def stop_task(self, task_id: str) -> None: ...
    async def set_mode(self, mode: str) -> None: ...
    async def set_model(self, model: str) -> None: ...
    async def close(self) -> None: ...
```

`claude_items.py`: `class Items: def feed(self, message) -> list[Event]` for live SDK messages; `def history(messages: list[SessionMessage]) -> list[dict]`.

- [ ] **Step 1:** Add `"claude-agent-sdk==0.2.205"` to `dependencies` and `[tool.uv]` with `no-binary-package = ["claude-agent-sdk"]`; run `uv lock`. Check: `uv sync` in a fresh `UV_PROJECT_ENVIRONMENT`, then `find <env> -path '*_bundled/claude'` prints nothing.
- [ ] **Step 2: Failing tests**, built from real SDK dataclasses (`AssistantMessage`, `UserMessage`, `StreamEvent`, ...):

```python
def test_a_reply_grows_in_pieces_and_ends_as_the_whole_text()
    # message_start m1, content_block_start 0 text, two text_delta, AssistantMessage(message_id="m1", [TextBlock("Hello")])
    # -> ItemEvent reply id "m1:0" text "" done False; PieceEvent("m1:0","Hel"); PieceEvent("m1:0","lo");
    #    ItemEvent reply id "m1:0" text "Hello" done True
def test_a_reply_without_pieces_is_shown_too()          # as /config answers: only an AssistantMessage
def test_an_action_opens_with_its_input_and_closes_with_its_result()   # id is the tool_use_id
def test_a_failed_action_says_so()                      # ToolResultBlock.is_error -> failed True
def test_result_blocks_that_are_not_text_are_named()    # an image block -> "[image]"
def test_what_a_helper_writes_is_not_shown()            # parent_tool_use_id set -> []
def test_thinking_is_not_shown()
def test_questions_and_plans_are_not_shown_twice()      # tools AskUserQuestion, ExitPlanMode -> no action item
def test_background_work_starts_and_ends_from_either_message()
    # TaskStartedMessage -> TaskEvent(running=True); TaskNotificationMessage or TaskUpdatedMessage with a status in
    # TERMINAL_TASK_STATUSES -> TaskEvent(running=False)
def test_errors_become_notes()
    # error "authentication_failed" -> note "Claude is not signed in on this computer." offer "sign_in"
    # "rate_limit" -> note with Claude's own text, offer None
def test_history_gives_the_same_items_as_live()         # same conversation both ways, ids of replies and actions equal
def test_history_leaves_out_what_no_person_wrote()
    # user texts starting <task-notification, <local-command-, <command-name>, <system-reminder> are dropped;
    # "[eyeball] " -> from "eyeball"
def test_an_unknown_message_is_ignored()
```

- [ ] **Step 3:** Run them; expected: import error. Then implement both files. A result text over 64 KiB is cut with `CUT = "[This is only the beginning.]"` as its last line.
- [ ] **Step 4:** Run; expected: all pass. Commit `feat: Claude's messages as chat items`.

### Task 2: ClaudeAgent

**Files:** Create `agentchat/claude.py`, `tests/agentchat/fake_sdk.py`, `tests/agentchat/test_claude_agent.py`, `scripts/claude-chat-check.py`.

**Interfaces, produced:**

```python
Ask = Callable[[dict], Awaitable[dict]]        # Question -> Answer
class ClaudeAgent:                              # implements Agent
    def __init__(self, *, cli: str, cwd: Path, resume: str | None, env: dict[str, str],
                 ask: Ask, extra_context: Callable[[], str | None], client_factory=ClaudeSDKClient): ...
MODES = {"default": "Asks first", "acceptEdits": "Accepts edits", "plan": "Plans", "auto": "Automatic"}
def chat_env(chat_id: str, token: str, url: str) -> dict[str, str]
```

Options passed to the SDK: `cli_path`, `cwd`, `resume`, `env`, `can_use_tool`, `hooks={"PostToolUse": [...]}`, `include_partial_messages=True`, `setting_sources=["user","project","local"]`, `system_prompt={"type":"preset","preset":"claude_code"}`, `ask_when_auto_mode_cannot_check=True`. `chat_env` sets `EYEBALL_CHAT_ID`, `EYEBALL_CHAT_TOKEN`, `EYEBALL_CHAT_URL` and sets `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN`, `EYEBALL_REPLY_URL` to `""` (the SDK merges over the server's own environment, so leaving them out is not enough).

- [ ] **Step 1: Failing tests** with a scripted `FakeClient` (records calls, plays messages, can call `can_use_tool`):

```python
async def test_a_bypass_mode_from_the_settings_is_taken_back_before_the_first_message()
    # server info current_permission_mode "bypassPermissions" (and "dontAsk") -> set_permission_mode("default")
    # called before any query; AgentInfo.mode == "default"
async def test_only_the_four_modes_can_be_set()          # set_mode("bypassPermissions") -> ValidationError, nothing sent
async def test_the_account_is_not_in_what_start_returns()
async def test_allow_passes_the_input_on_unchanged()     # PermissionResultAllow(updated_input == input)
async def test_deny_carries_the_reason()                 # default "The owner said no."
async def test_always_sets_only_the_rules_that_were_shown()
    # suggestions: addRules/allow Bash "npm run build:*" to localSettings, and setMode acceptEdits
    # -> question.always == {"rules": ["Bash(npm run build:*)"], "saved": "for this repo, on this computer only"}
    # -> on "always" updated_permissions holds the first, never the setMode
async def test_no_rule_offered_means_no_always()         # question.always is None; Task 3 refuses such an answer
async def test_choices_go_back_as_answers()              # updated_input["answers"] == {"Tea or coffee?": "Coffee"}
async def test_an_approved_plan_returns_to_the_mode_before_it()   # ModeEvent("default"), set_permission_mode called
async def test_keep_planning_is_a_deny_with_the_owners_words()
async def test_an_error_while_asking_is_a_no()           # ask raises -> PermissionResultDeny
async def test_an_unchecked_call_says_nothing_checked_it()        # auto_mode_unchecked -> why ends "Nothing has checked this call."
async def test_replies_are_read_while_stop_is_sent()     # FakeClient.interrupt waits until the reader took one more message
async def test_the_session_id_follows_the_last_result()  # after /clear a new id -> TurnEnd.session_id is the new one
async def test_a_program_that_dies_ends_the_chat_with_the_reason()   # receive raises ProcessError -> Ended("...")
async def test_results_go_into_a_busy_turn()             # hook returns additionalContext == extra_context()
def test_a_chat_does_not_look_like_a_terminal()          # chat_hook.in_terminal({**os.environ, **chat_env(...)}) is False
```

`saved` texts by destination: `userSettings` "for all repos, on this computer"; `projectSettings` "for this repo, for everyone who uses it"; `localSettings` as above; `session` "for this chat only".

- [ ] **Step 2:** Run, see them fail, implement. `start()` connects, reads `get_server_info()`, fixes the mode, starts one reader task over `receive_messages()` that feeds an `asyncio.Queue`; `events()` drains it. Question titles: `title` from the context, else `Claude wants to use {display_name or tool}`.
- [ ] **Step 3:** `scripts/claude-chat-check.py`: the trial from the spec's table with the real Claude in a temporary repo, one line `ok`/`FAILED` per row: list, allow, deny with reason, choice, plan, stop and go on, `claude -p --resume` and back, result into a busy turn, background work. It uses `ClaudeAgent`, not the SDK directly. Run it once; expected: all `ok`. It uses the owner's plan, so not in the test suite.
- [ ] **Step 4:** Tests pass. Commit `feat: start and answer Claude from a program`.

### Task 3: Chats

**Files:** Create `agentchat/chats.py`, `tests/agentchat/fake_agent.py`, `tests/agentchat/test_chats.py`.

**Interfaces, produced:**

```python
MAX_CHATS = 10; IDLE_SECONDS = 8 * 3600; WAITING_SECONDS = 3 * 24 * 3600; KEEP_ITEMS = 200
class Chat:
    id: str                 # "c_" + 8 hex
    agent_name: str         # "claude"
    session_id: str | None
    cwd: Path
    token: str              # secrets.token_urlsafe(32), for the program's own calls
    def state(self) -> dict # {"id","agent","session_id","title","branch","status","mode","model","models","commands",
                            #  "queue":[{"id","text"}],"background":[{"id","text"}],"reason"}
                            # status: "starting" | "idle" | "working" | "asking" | "ended"
    def snapshot(self) -> dict            # {"f":"snapshot","state":...,"items":[...],"earlier":bool}
    def view(self) -> Viewer; def leave(self, viewer) -> None   # Viewer.queue: asyncio.Queue[dict | None], None = too slow
    async def send(self, text: str, sender: str = "owner") -> str      # id of the queued message
    def take_back(self, message_id: str) -> str                         # its text; Conflict if already sent
    async def stop(self) -> None
    def answer(self, question_id: str, answer: dict) -> None
    async def set_mode(self, mode: str) -> None; async def set_model(self, model: str) -> None
    async def stop_task(self, task_id: str) -> None
class Chats:
    def __init__(self, make_agent: Callable[[Chat, Ask], Agent], clock=time.monotonic)
    async def open(self, agent: str, cwd: Path, resume: str | None, title: str, items: list[dict], earlier: bool) -> Chat
    def get(self, chat_id: str) -> Chat | None; def list(self) -> list[dict]
    def by_session(self, session_id: str) -> Chat | None
    async def close(self, chat_id: str) -> None; async def close_all(self) -> None; async def reap(self) -> None
```

A chat holds its last `KEEP_ITEMS` items; what is older comes from Claude's own file (Task 4). A cut never leaves a user message as the oldest item, since only replies and actions have the same id in both places.

Frames to viewers: `snapshot`; `{"f":"item","item"}`; `{"f":"piece","id","text"}`; `{"f":"state","state"}`. A viewer that is 256 frames behind gets `None` and reconnects to a fresh snapshot.

- [ ] **Step 1: Failing tests** with a `FakeAgent` driven by the test:

```python
async def test_a_message_while_working_waits_and_goes_out_after_the_turn()
async def test_a_waiting_message_can_be_taken_back_but_a_sent_one_cannot()      # Conflict("That message has been sent.")
async def test_a_question_holds_the_queue()
async def test_the_first_answer_counts()                 # second -> Conflict("Already answered.")
async def test_always_without_a_rule_is_refused()        # ValidationError, question stays open
async def test_choice_answers_must_name_its_questions()  # unknown or missing text -> ValidationError, stays open
async def test_stop_closes_open_questions_as_a_no_and_keeps_the_chat()          # state "gone", status "idle"
async def test_stop_keeps_waiting_messages_and_does_not_send_them()             # they stay in queue until the next send or take_back
async def test_two_questions_at_once_are_answered_each_on_its_own()             # a helper's beside Claude's
async def test_a_new_viewer_gets_everything_and_then_only_what_is_new()         # no gap, no duplicate
async def test_a_long_chat_keeps_200_items_and_says_there_are_earlier_ones()     # oldest is a reply or an action
async def test_a_slow_viewer_is_let_go_and_others_are_not()
async def test_the_eleventh_chat_is_refused()
    # Conflict("10 chats are already open. Close one before starting another.")
async def test_two_opens_of_one_session_give_one_chat()                         # concurrent
async def test_idle_limits()   # 8 h idle ends; open question or background work: 3 days; working never; a viewer counts as use
async def test_a_dead_program_leaves_the_reason_and_no_open_question()          # note with offer "resume"
async def test_the_title_is_the_first_message_until_there_is_a_better_one()     # 60 characters
```

- [ ] **Step 2:** Run, fail, implement, run, pass. Commit `feat: running chats with a queue and questions`.

### Task 4: Sessions, where they are open, and trust

**Files:** Create `agentchat/sessions.py`, `agentchat/trust.py`, `tests/agentchat/test_sessions.py`, `tests/agentchat/test_trust.py`.

**Interfaces, produced:**

```python
def list_claude(repo_root: Path) -> list[dict]
    # {"session_id","title","branch","cwd","changed": epoch seconds}, newest first
def claude_history(session_id: str, cwd: str, before: str | None = None) -> tuple[list[dict], bool]
    # the KEEP_ITEMS items before the reply or action with that id (None: the last ones), and whether there are
    # earlier ones; an id that is not there -> NotFound
def check_id(session_id: str) -> str            # a UUID, else ValidationError
def where_open(session_id: str, terminals: terminal.Registry) -> dict | None
    # {"where":"terminal","terminal_id"} | {"where":"elsewhere"} | {"where":"unknown"} | None
class Trust:
    def __init__(self, path: Path)              # termlock.config_dir() / "trusted_repos.json"
    def has(self, repo_root: Path) -> bool; def add(self, repo_root: Path) -> None
def what_starts(repo_root: Path) -> dict        # {"hooks": [command], "servers": [{"name","command"}]}
```

`list_claude` calls `claude_agent_sdk.list_sessions()` without a folder (0.03 s for the owner's 38) and keeps those whose `cwd` resolves inside one of `files.checkouts(repo_root)`, but not inside `.eyeball` (the screener's runs). `where_open` reads `$CLAUDE_CONFIG_DIR` or `~/.claude`, `sessions/*.json`, and counts a record only if its `pid` lives and its `entrypoint` is not `sdk-py`; the pid among `terminal.session_members(s.pid)` of a live terminal means "terminal"; a dashboard terminal whose Claude has no readable record means "unknown".

- [ ] **Step 1: Failing tests:** list keeps repo, subfolder and present worktree, leaves out a neighbour whose name begins the same (`/x/repo2` for `/x/repo`), a gone worktree and `.eyeball/screenings/3`; sorted newest first; history of 450 items gives 200, 200, 50 with `earlier` True, True, False; `check_id("../x")` raises; each `where_open` result, with a dead pid and an unreadable file giving None or "unknown" as above; trust is kept outside the repo, holds the resolved path, is mode 0600, survives a broken file as "not trusted"; `what_starts` reads hooks of `.claude/settings.json` and `settings.local.json` and servers of `.mcp.json`, and says nothing of environment values in them.
- [ ] **Step 2:** Run, fail, implement, pass. Commit `feat: a repo's Claude sessions, where they are open, and trust`.

### Task 5: Routes

**Files:** Create `agentchat/routes.py`, `tests/agentchat/test_routes.py`. Modify `api.py` (`create_app`, `lifespan` at 786, `get_config` at 1101), `manager_app.py:184` (`open_sessions`), `tests/test_manager.py`.

**Interfaces, produced:** `def add_routes(app, *, chats, trust, terminals, tickets, lock, eyeball_dir, voice_client, from_dashboard, unlock_required) -> None`; `app.state.chats` (None without a terminal). All need the owner role, `_from_the_dashboard` and, where marked *, `_unlock_required`:

| Route | Body, answer |
|---|---|
| `GET /api/chats` | `{"chats":[state]}` without texts: no `queue`, no `commands` |
| `GET /api/chats/sessions?agent=claude` * | `{"sessions":[row + "open": where_open or {"where":"chat","chat_id"} or null]}` |
| `POST /api/chats` * | `{"agent","session_id"?, "trust"?: true, "anyway"?: true}` -> 201 state |
| `DELETE /api/chats/{id}` * | 200 |
| `POST /api/chats/{id}/ticket` *, `WS /api/chats/ws?ticket=` | as the terminal's; the socket only sends |
| `GET /api/chats/{id}/earlier?before=<item id>` * | `{"items","earlier"}` |
| `POST /{id}/messages` *, `DELETE /{id}/messages/{mid}` * | `{"text"}` -> `{"id"}`; `{"text"}` |
| `POST /{id}/stop` *, `POST /{id}/tasks/{tid}/stop` * | 200 |
| `POST /{id}/questions/{qid}/answer` * | Answer; 409 "Already answered." |
| `PUT /{id}/settings` * | `{"mode"?,"model"?}` |
| `POST /{id}/terminal` * | `{"end_background"?: true}` -> `{"terminal_id"}` |
| `POST /{id}/voice` * | the clip -> `{"text"}`; types nothing |

`POST /api/chats` refuses with 409 and `needs`: `"trust"` (+ `starts`: `what_starts`), `"terminal"` (+ `terminal_id`), `"anyway"` (+ `where`: "elsewhere" or "unknown"). A session with a running chat returns that chat, 200. A new chat never gets "anyway". `POST /{id}/terminal`: 409 while working or asking ("Stop Claude or answer it first."), 409 `needs: "end_background"` with the list, else closes the chat, waits for its program to be gone, then `terminals.create(argv=[cli, "--resume", session_id], cwd=chat.cwd, label=title)`. `/api/config` gains `chat_agents`: `["claude"]` for the owner if the terminal is on and `claude` is found, else `[]`.

- [ ] **Step 1: Failing tests**, with `FakeAgent`:

```python
def test_only_the_owner()                       # tester, probe -> 403 on every route above, config chat_agents == []
def test_another_device_needs_the_terminal_password()       # each * route -> locked answer
def test_without_a_terminal_there_are_no_chats()            # 404, chat_agents == []
def test_the_first_chat_asks_for_trust_and_starts_nothing() # make_agent never called; again with trust -> 201; then no question
def test_a_session_open_in_a_terminal_sends_you_there()
def test_an_unclear_session_warns_and_anyway_goes_on()
def test_a_session_of_another_repo_is_not_found()           # 404, even with its right id
def test_the_socket_gives_the_snapshot_then_news_and_takes_nothing()
def test_the_socket_closes_when_the_unlock_ends()           # code 4002
def test_a_page_from_elsewhere_gets_no_socket()             # Origin -> 1008, ticket not spent
def test_open_in_terminal_ends_the_program_first()          # order recorded: closed, then created with argv
def test_open_in_terminal_names_background_work()
def test_voice_gives_words_and_sends_nothing()
def test_no_answer_holds_the_account()                      # "email" nowhere in any response
def test_serve_ending_ends_every_program()                  # lifespan -> chats.close_all()
def test_restart_counts_chats_too()                         # manager open_sessions: 2 terminals + 1 chat == 3; older repo without /api/chats counts terminals
```

- [ ] **Step 2:** Run, fail, implement (copy the terminal socket's order: Origin, ticket, unlock, `lock.book.watch`), pass; also run `tests/test_terminal_api.py tests/test_terminal_lock_api.py tests/test_manager.py tests/test_tester_access.py`. Commit `feat: routes for chats with Claude`.

### Task 6: Commands for the owner, from a chat

**Files:** Modify `mcp_server.py:473-513`, `handoff.py` (`Handoffs`), `agentchat/routes.py`, `agentchat/claude.py` wiring; tests in `tests/test_mcp_server.py`, `tests/test_handoff.py`, `tests/agentchat/test_routes.py`.

**Interfaces:** `_handoff_call` uses `EYEBALL_CHAT_URL` + `/handoffs` with header `x-eyeball-chat-token` when `EYEBALL_CHAT_ID` is set, else the terminal's. New routes `POST /api/chats/{id}/handoffs`, `GET /api/chats/{id}/handoffs/{hid}`: from this computer only, chat token, same bodies as the terminal's. `Handoffs.__init__` gains `chats: Chats | None = None`; `Handoffs.for_busy(requester) -> str | None` returns `context_text` of finished ones and marks them delivered; `tick` sends `wake_text` to an idle chat by `chat.send(text, sender="eyeball")`.

- [ ] **Step 1: Failing tests:** a chat opens a tab and the result arrives as an "eyeball" message when idle; into the running turn when busy; not while a question is open; never twice; a wrong token is 403 and another device is refused; a chat that has ended loses nothing (the tab still shows the result); a terminal requester behaves as before (existing tests unchanged).
- [ ] **Step 2:** Run, fail, implement, pass. The refusal text `_NOT_IN_TERMINAL` now says "a dashboard terminal tab or chat". Commit `feat: Claude opens commands from a chat too`.

### Task 7: Copy on every code block

**Files:** Create `web/src/components/CopyButton.tsx`, `CopyButton.test.tsx`. Modify `Markdown.tsx`, `lib/markdown.ts`, their tests, `styles.css`.

**Interfaces, produced:** `<CopyButton text={string} what="code" | "reply" />`; `<Markdown copy writing />` (`copy`: a header with language and Copy on each code block; `writing`: the text is not finished). `Block` code gains `lang?: string` and `open?: boolean` (the last fence has no end yet).

- [ ] **Step 1: Failing tests:** click calls `copyOnClick` with exactly ``"  a\n\n\tb"`` for a fence holding that; label "Copied" for two seconds; when refused, "Select the text and copy it."; without `copy` nothing changes for tasks and files; with `writing` an unfinished fence has no Copy, a finished one before it has; indented code and code in a list have Copy; `lang` of ` ```ts title=x` is `ts`.
- [ ] **Step 2:** Run, fail, implement, pass. The button is always visible and does not scroll away with a wide block. Commit `feat(web): copy button for code blocks`.

### Task 8: The Claude window

**Files:** Create `web/src/lib/chatApi.ts`, `chatState.ts`, `useChat.ts`, `components/chat/ChatPanel.tsx`, `ChatView.tsx`, `ChatItems.tsx`, `ChatComposer.tsx` and a test beside each. Modify `lib/windows.ts` (panel `claude`, title `Claude`, size 640 x 640), `App.tsx`, `types.ts`, `styles.css`.

**Interfaces, produced:** in `chatApi.ts` the types of Task 1 and 3 (`ChatItem`, `ChatQuestion`, `ChatAnswer`, `ChatState`, `ChatFrame`, `SessionRow`) and one function per route: `listChats, listChatSessions, openChat, closeChat, chatTicket, earlier, sendMessage, takeBack, stopChat, stopTask, answerQuestion, changeSettings, toTerminal, speak`; refusals with `needs` throw `class NeedsError extends Error { needs; details }`, locked ones `LockedError`. `chatState.ts`: `reduce(view: ChatViewState, frame: ChatFrame): ChatViewState`. `useChat(id): { view, connected }`.

- [ ] **Step 1: Failing tests:** reducer: item replaces by id, piece appends, a snapshot replaces all; hook: a dropped socket reconnects after 1, 2, 5, then every 5 seconds with a new ticket, and 4002 locks instead; panel: tabs with a dot for "asking", closing a working tab asks "Claude is still working. End it?", the unlock prompt appears as in the terminal; items: actions in a row fold to "Read 3 files, ran 1 command", opened they show command, diff and result; replies use `<Markdown document copy writing={!done}>` with a Copy for the whole; "Earlier messages" at the top asks with the id of the oldest reply or action and puts nothing on the page twice; composer: Enter sends, Shift+Enter does not, Enter while composing (IME) does not, waiting messages can be taken back into the field, Stop shows while working, the draft survives changing tabs; the view follows new text only while scrolled to the end.
- [ ] **Step 2:** Run, fail, implement, pass, lint, build. A stored layout from before (without `claude`) still loads: test in `windows.test.ts`. Commit `feat(web): a window to talk to Claude`.

### Task 9: Questions

**Files:** Create `components/chat/ChatQuestion.tsx` and test. Modify `ChatItems.tsx`, `ChatPanel.tsx`, `styles.css`.

- [ ] **Step 1: Failing tests:** a Bash question shows the whole command, a 300-line one in a scrolling box with "300 lines" above it; Edit and Write show the change, removed and added lines apart; another tool shows its input as text; buttons Allow once, Deny, and "Always allow..." only with a rule: its click first shows the exact rules and `saved`, then "Set this rule"; Deny offers a reason and works without one; one choice, several choices, own words, and two questions on one card, sent only once each has an answer; a plan shown whole with Approve and Keep planning; after "Already answered" the card shows the answer that counted; `gone` shows "No longer asked"; no key answers a question unless its button has the focus; the dock's Claude chip and the tab show a dot while a question is open.
- [ ] **Step 2:** Run, fail, implement, pass. Commit `feat(web): answer Claude's questions with buttons`.

### Task 10: From the dock to a chat

**Files:** Create `components/chat/ChatMenu.tsx` and test. Modify `Dock.tsx` (item gains `menu?: ReactNode`), `App.tsx`, `styles.css`.

- [ ] **Step 1: Failing tests:** no Claude chip when `chat_agents` lacks it; the chip opens a menu with New chat, Continue last with that session's title, Resume session; with chats running it also has "Open window"; the list shows title, branch and date, newest first, marks those open, and has a field to filter it once there are more than ten; no sessions: Continue last is off and the list says "No sessions in this repo yet."; Continue last on a session open in a terminal opens the Terminal window on that tab, on a running chat its tab; "trust" shows what would start and "Trust this repo" goes on with the same choice, Cancel starts nothing; "anyway" shows "This seems to be open in another terminal. Continue here anyway?"; Escape and a click outside close the menu, arrows move in it; on a locked device the unlock prompt comes first and the choice goes on after it.
- [ ] **Step 2:** Run, fail, implement, pass. Commit `feat(web): start, continue and resume Claude from the dock`.

### Task 11: The bar, commands, voice, and moving to a terminal

**Files:** Create `components/chat/ChatBar.tsx` and test. Modify `ChatComposer.tsx`, `VoiceButton.tsx` (prop `onText?: (text: string) => void`, then it calls `speak` and sends nothing), `App.tsx`.

- [ ] **Step 1: Failing tests:** the bar shows branch, mode (names of `MODES`) and model, and changes them; a refused change shows the reason and the old value; Open in terminal is off while working or asking, names background work first, then opens the Terminal window on the new tab and closes the chat's; background work is listed with Stop each; `/` at the start lists matching commands, Tab and Enter take one; `/login` (not among them) is not sent: "/login works only in a terminal.", with Open in terminal and Send anyway; `/etc/hosts is wrong` is sent as it is, `/tmp is full` gets Send anyway; a note with offer "sign_in" opens a terminal tab running `claude`, "resume" starts the session again in the same tab; voice puts its words at the cursor of the draft and never sends.
- [ ] **Step 2:** Run, fail, implement, pass, lint, build. Commit `feat(web): modes, commands, voice and moving a chat to a terminal`.

### Task 12: Whole thing, docs, and a real try

**Files:** Create `docs/chat.md`. Modify `README.md` (docs list, and `--no-binary-package claude-agent-sdk` in "From source"), `docs/terminal.md`, `docs/interactive-commands.md`, `docs/security.md`, `scripts/install.sh:567` (same option) and `tests/test_install_sh.py`, `CHANGELOG.md`, `FILETREE.md`.

- [ ] **Step 1:** `docs/chat.md`: starting, sessions, one place at a time, questions, what the trust question means, limits, that it uses the owner's own Claude Code and plan. One `Added` line in the changelog: "Talk to Claude in a window of the dashboard, without a terminal: start, continue or resume a session from the dock, copy any code block with one click, and answer Claude's questions with buttons."
- [ ] **Step 2:** All Python tests, all web tests, lint, build. Expected: green, apart from the known flake.
- [ ] **Step 3:** Try it for real: `eyeball serve --terminal` from this worktree on a spare port, temporary home for Eyeball's own files (`XDG_CONFIG_HOME`), a scratch repo, the real `claude`, and Chrome through Playwright: new chat, a code block copied over plain http and compared byte by byte, a question answered in one of two pages, a choice, a plan, Stop, Open in terminal **with the full-screen Claude** and back (the spec's untried row: write the outcome into its table), serve ended in the middle of a reply and the session resumed. Run `scripts/claude-chat-check.py` again.
- [ ] **Step 4:** File the owner's checks with `create_eyeball` and `checkout` set to this worktree: copying on a Mac, questions, moving to a terminal and back, two windows. Commit `docs: chats with Claude`.

Installing on the owner's computer is a step of its own, after their yes: it restarts every repo and ends every open terminal.
