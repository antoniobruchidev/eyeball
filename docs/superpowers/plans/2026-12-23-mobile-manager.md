# The Phone App and the Repo Manager Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One scan gives the phone every repo of a computer; the app opens on what needs the owner, starts and stops repos, and talks to Claude as in a chat.

**Architecture:** The manager hands out one pairing link, a list with addresses, and machine-wide buzzes. The app stores computers instead of repos, asks the manager for the list and talks to each repo directly with the computer's one token and device secret. Claude Code's hooks feed a chat kept in the repo server's memory, and one waiting hook carries Allow or Deny back.

**Tech Stack:** Python 3.12+/FastAPI/sqlite, React 19/vitest, Expo Router/React Native/jest, Claude Code hooks.

**Spec:** `docs/superpowers/specs/2026-12-23-mobile-manager-design.md`; look and words: draft A in `2026-12-23-mobile-manager-draft.html` beside it.

## Global Constraints

- No text, spoken or typed, goes to a session that may have an open question.
- Nothing is ever allowed by default: any failure means no answer.
- Only an approved owner device may answer a question, never loopback; always with the terminal password.
- Owner token only for list, chat and questions. Testers and probes keep exactly today's rights.
- Hooks never delay or fail Claude: all `async`, exit 0, silent; only the `PermissionRequest` one waits, 600 seconds at most.
- Chat: last 200 messages per terminal session, in memory, gone with the terminal.
- Tokens, secrets, commands and chat texts never go into a log, a push or an address, except the token in the pairing link.
- Phones with today's app keep working against the new server; the new app keeps working with a single repo without a manager.
- App words: "repo" and "computer", never "server". No new native module. Touch targets 44 points.
- One changelog line per change a user notices, under `[Unreleased]`. No private names, hosts or paths.
- All test runs through the sandbox script. Never touch the owner's running services. Pushes, releases and app builds or updates wait for the owner.

## Review Focus

1. A report from a subagent or a parallel tool call arrives while a question is open: the block must stay.
2. The phone answers a second after the owner did at the computer: "Already answered", and no later question is hit.
3. A link from a stranger's computer names ids the phone knows: no entry moves and no old secret is sent.
4. The manager is down, or one repo hangs: the rest of the app stays usable and shows what was last seen.
5. A repo with a thousand checks, ten repos, a very long command or reply: lists stay short, a cut is said.

---

## Part 1: the server

### Task 1: Hold text while Claude asks, and show Review from another device

Small enough to be released by itself as 0.2.2, if the owner wants it sooner.

**Files:**
- Modify: `src/eyeball/api.py` (voice route), `src/eyeball/handoff.py`, `web/src/manager/Adoption.tsx`
- Test: `tests/test_voice_api.py`, `web/src/manager/Adoption.test.tsx`

**Interfaces:**
- Produces: `Handoffs.asking(session_id: str) -> bool`; refusal `409 {"reason": "question_open", "detail": "Claude is asking for permission in that terminal; answer it first"}`

- [ ] **Step 1:** Failing tests: after a permission notice, voice gives 409 `question_open` and writes nothing to the terminal, also if the notice comes while the clip is being transcribed (the text is in the answer, as for the other refusals); after `UserPromptSubmit` or `Stop` it is written again.
- [ ] **Step 2:** Failing web test: with the list of services locked and never read, the page shows "Existing Eyeball services may be here. Unlock to see them." with **Unlock**, only from another device.
- [ ] **Step 3:** Implement, both suites pass. Commit: `fix: a voice message can no longer answer Claude's permission question`.

### Task 2: One link per computer, and one record per phone

**Files:**
- Modify: `src/eyeball/pairall.py`, `src/eyeball/manager_app.py`, `src/eyeball/access.py`, `src/eyeball/machinegate.py`, `src/eyeball/termlock.py`, `web/src/manager/AccessDialogs.tsx`
- Test: `tests/test_pairall.py`, `tests/test_machinegate.py`, `tests/test_manager_api.py`, `web/src/manager/access.test.tsx`

**Interfaces:**
- Produces:
  - `pairall.computer_link(host: str, port: int, secure: bool, token: str, pair: str) -> str`: `eyeball://connect?host=…&manager=<base64url JSON {"port", "secure", "token", "pair"}>`
  - manager `GET /api/phone-link` → `{"link", "host", "app": "1.1.0"}`, unlock as for `/api/phone-link/all`
  - manager `POST /api/devices/replace` with `{"secrets": [str]}` (at most 100) → `{"replaced": int}`; owner device only
  - `MachineGate.replace(new_id: str, secrets: list[bytes]) -> int`

- [ ] **Step 1:** Failing tests for the link: made without any repo; loopback-only manager gives the 409 of `/api/login-link`; tester token refused; the code works once.
- [ ] **Step 2:** Failing tests for `replace`: exactly the records with those secrets go, not one with the same name and user agent; `owner_changed` stays, so a repo imported later still brings allowed devices; the wrong tries of the old records carry over and a locked-out phone stays locked out; a pending or loopback caller is refused; unknown secrets count 0.
- [ ] **Step 3:** Implement. The dialog shows this link and "Needs version 1.1.0 of the app". `/api/phone-link/all` stays for `eyeball pair-all`.
- [ ] **Step 4:** Suites pass. Commit: `feat: Connect phone pairs the whole computer`.

### Task 3: The list with addresses

**Files:**
- Modify: `src/eyeball/catalogue.py`, `web/src/manager/types.ts`
- Test: `tests/test_catalogue.py`

**Interfaces:**
- Produces: `repos[].host: str | None`: the name or address other devices use, `None` where the caller should use the manager's own; `repos[].hooks: "ok" | "old"`

- [ ] **Step 1:** Failing tests: machine settings give `None`; a repo with its own allowed name gives that; one on its own address gives that; loopback-only gives `remote: false`; a repo whose `.claude/settings.json` lacks a hook of Task 5 is `old`, an unreadable file too.
- [ ] **Step 2:** Implement without asking any repo's server. Commit: `feat: the repo list says how to reach each repo`.

### Task 4: Buzzes belong to the computer

**Files:**
- Modify: `src/eyeball/machine.py`, `src/eyeball/push.py`, `src/eyeball/manager_app.py`, `src/eyeball/machinegate.py`, `src/eyeball/api.py`
- Test: `tests/test_machine.py`, `tests/test_push.py`, `tests/test_terminal_api.py`

**Interfaces:**
- Produces: table `push_tokens(token PRIMARY KEY, device_id NOT NULL, at)` in `host.sqlite`, also added to an existing one; manager `POST` and `DELETE /api/push/tokens` with the body of the repo's route; `Machine.push_tokens(owners: set[str]) -> list[str]`

- [ ] **Step 1:** Failing tests: an existing `host.sqlite` of 0.2.1 gains the table, with two processes starting at once; a repo's push goes to the machine's and its own tokens, each once; a forgotten device's token goes with it; `replace` moves a token to the new record; a new device at the manager buzzes with no repo at all; a dead token is dropped.
- [ ] **Step 2:** Failing tests for **Buzz my phone** off: replies, questions and files are kept for the app, and no push is sent.
- [ ] **Step 3:** Implement, suites pass. Commit: `feat: a new repo buzzes the phone from the start`.

### Task 5: Claude's hooks feed a chat

**Files:**
- Create: `src/eyeball/chat.py`
- Modify: `src/eyeball/cli.py` (`eyeball chat`), `src/eyeball/install/setup.py`, `src/eyeball/terminal.py`, `src/eyeball/api.py`
- Test: `tests/test_chat.py`, `tests/test_install.py`, `tests/test_terminal_api.py`

**Interfaces:**
- Produces:
  - `chat.Chat`: `add_owner(text)`, `add_delta(message_id, index, delta, final)`, `finish(text)`, `messages(after: int) -> list[dict]`; a message is `{"seq", "id", "who": "owner"|"claude", "markdown", "segments", "final", "at"}`; `state: "working"|"idle"`
  - hook command `eyeball chat` for `UserPromptSubmit`, `MessageDisplay`, `Stop`, `SessionStart`, `SessionEnd`, posting to `…/sessions/{id}/chat/events` with the reply token
  - `GET /api/terminal/sessions/{id}/chat?after=<seq>` → `{"messages", "state", "questions", "complete"}`; owner token, no unlock; `complete` false without the new hooks or after a continued session
  - `POST /api/terminal/sessions/{id}/message {"text"}` with unlock → `{"injected": true}`; refusals as for voice

- [ ] **Step 1:** Failing tests for `Chat`: parts arriving out of order or twice give one message; the text of `Stop` completes a message whose parts were lost and doubles none; 200 messages, the oldest go; one text over 256 KB is cut and says so; a changed message gets a new `seq`, so `after` finds it.
- [ ] **Step 2:** Failing tests for routes and hook: every hook route refuses a caller that isn't on this computer, also with the right token; tester 403; outside an Eyeball terminal the hook does nothing; with a dead server it exits 0 within its limit; typed text is cleaned as voice is and refused with `not_foreground`, `question_open`, or `hooks_old` where the hooks are missing.
- [ ] **Step 3:** Failing tests for `init`: the hooks are added once and `async`; a second run changes nothing; a person's own hooks stay; `eyeball uninstall` takes them out.
- [ ] **Step 4:** Implement, suites pass. Commit: `feat: a chat with Claude for each terminal`.

### Task 6: Permission questions

**Files:**
- Create: `src/eyeball/questions.py`, `scripts/claude-hooks-check.py`
- Modify: `src/eyeball/cli.py` (`eyeball ask`), `src/eyeball/install/setup.py`, `src/eyeball/api.py`
- Test: `tests/test_questions.py`, `tests/test_terminal_api.py`

**Interfaces:**
- Produces:
  - `questions.Book`: `open(session, tool, tool_input, options) -> Question`, `answer(id, allow: bool) -> bool`, `event(session, name, payload) -> None`, `blocks_text(session) -> bool`, `hide(id)`; replaces `Handoffs.asking` in the text routes, and still counts the old notice
  - a question is `{"id", "tool", "input", "cut": bool, "answerable": bool, "hidden": bool, "at"}`
  - hook command `eyeball ask` for `PermissionRequest`, timeout 600, waiting on `…/sessions/{id}/questions`
  - `POST /api/terminal/sessions/{id}/questions/{qid}/answer {"allow": bool}` and `…/hide`; `409 already_answered`

- [ ] **Step 1:** Run `scripts/claude-hooks-check.py`, a small trial with the real Claude Code in a scratch folder with updates switched off, for the table "To learn first": a late answer, a subagent's question, a question with options, the pace of texts. Write the answers into the spec's table. Apply the right-hand column for each "no".
- [ ] **Step 2:** Failing tests for the book, one per rule of the spec's "Permission questions": closed by the phone's answer; by `PostToolUse` or `PostToolUseFailure` with the same tool and input; by `UserPromptSubmit`, `Stop`, `SessionEnd`; not by another tool's report, a subagent's, `MessageDisplay`, or the end of the wait; hiding keeps the block; two at once are answered one by one; two identical ones close one at a time.
- [ ] **Step 3:** Failing tests for the routes: loopback, a pending device, a tester and a locked device are refused; the hook prints `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}` or `"deny"` only after an answer, and nothing after a dead server, a restart, a timeout or a broken answer.
- [ ] **Step 4:** Failing tests for reading: without an unlock `input` is null and only `tool` is there; with one, all of it up to 64 KB, else `cut`.
- [ ] **Step 5:** Implement, suites pass. Commit: `feat: answer Claude's permission questions from the phone`.

### Task 7: Hooks for repos already set up, and the code at the end of setup

**Files:**
- Modify: `src/eyeball/manager_app.py`, `web/src/manager/RepoRow.tsx`, `src/eyeball/guide/phone.py`, `src/eyeball/guide/finish.py`, `pyproject.toml`
- Create: `src/eyeball/guide/qr.py`
- Test: `tests/test_manager_api.py`, `web/src/manager/RepoRow.test.tsx`, `tests/guide/test_phone.py`

**Interfaces:**
- Consumes: Task 2's link, Task 3's `hooks`
- Produces: `POST /api/repos/{slug}/hooks` with unlock → `{"actions": [str]}`; `qr.draw(text: str, width: int) -> str | None`

- [ ] **Step 1:** Failing tests: a row with old hooks offers **Update for the phone chat**, says that `.claude/settings.json` changes, and does it after a yes; it installs only the hooks; Claude sessions already open need a restart, and it says so.
- [ ] **Step 2:** Failing tests: setup shows the code after the phone step with and without a project, in half blocks readable on dark and light terminals; too narrow a terminal gets the way to the page; output that isn't a terminal never gets the link; Enter goes on.
- [ ] **Step 3:** Implement. For the QR code a small pure-Python library; its licence must fit AGPL. Commit: `feat: setup ends with the code for the phone`.

## Part 2: pairing and the new ways around

### Task 8: Computers in the app

**Files:**
- Create: `mobile/src/computers.ts`, `mobile/src/managerApi.ts`
- Modify: `mobile/src/connectLink.ts`, `mobile/src/servers.ts`, `mobile/src/ServersContext.tsx`, `mobile/src/terminalLock.ts`, `mobile/src/push.ts`, `mobile/app/connect.tsx`
- Test: `mobile/src/computers.test.ts`, `mobile/src/managerApi.test.ts` and the tests of the changed files

**Interfaces:**
- Consumes: Tasks 2 to 4
- Produces:
  - `interface Computer { id: string; name: string; conn: Connection; repos: RepoRow[]; seenAt: number; old: OldSecret[] }`, `interface OldSecret { serverId: string; secret: string }`
  - `parseComputerLink(params): Connection | null`; `mergeComputer(state, computer): State`; `repoConnection(c: Computer, r: RepoRow): Connection | null`
  - `managerApi`: `listRepos`, `startRepo`, `stopRepo`, `restartRepo`, `replaceDevices`, `registerPush`
  - `useServers()` keeps its shape for the screens, fed from computers and single repos

- [ ] **Step 1:** Failing tests for `mergeComputer`: a repo moves with its choices when id and host both match; with another host it stays and the new one is beside it; old secrets go only to that host, and stay stored until the repo has run once; a second scan of the same computer changes its connection and nothing else.
- [ ] **Step 2:** Failing tests: a new repo in the list appears without a scan; a removed one goes; manager away: last list, marked with its time, and its running repos still answer; a rotated token shows "Scan again" for that computer only; storage written by app 1.0.0 is read, and nothing is lost if saving fails halfway.
- [ ] **Step 3:** Failing tests for unlocking: one password opens the manager and all running repos; a stopped or silent one is skipped; one started later is unlocked when needed, by the phone's own lock if that is on.
- [ ] **Step 4:** Implement. Split what is stored if it nears the 2 KB that some secure stores take per entry. `npx tsc --noEmit` and jest pass. Commit: `feat(mobile): one scan pairs the whole computer`.

### Task 9: For you, Repos, and the page of a repo

**Files:**
- Create: `mobile/app/(tabs)/_layout.tsx`, `mobile/app/(tabs)/index.tsx`, `mobile/app/(tabs)/repos.tsx`, `mobile/app/repo/[key]/index.tsx`, `mobile/src/forYou.ts`, `mobile/src/RepoState.tsx`, `mobile/src/Icon.tsx`
- Move: the screens of `mobile/app/server/[key]/` to `mobile/app/repo/[key]/` (`queue` becomes `checks`, `shells` becomes `terminal`)
- Delete: `mobile/app/home.tsx`, `mobile/app/inbox.tsx`, `mobile/app/server/[key]/devices.tsx` with their logic, once nothing uses it
- Test: `mobile/src/forYou.test.ts`, `mobile/src/push.test.ts`, `mobile/src/serverRoutes.test.ts`

**Interfaces:**
- Produces: `forYou(repos: RepoStatus[]): { asks; checks; fresh; working }`, each a list of lines with a route; `badge(f): number`

- [ ] **Step 1:** Failing tests for `forYou`: the spec's order; one line per repo in `checks`, with 1199 checks too; empty parts left out; a repo that doesn't answer keeps its last lines; the badge counts lines of `asks` and `checks`.
- [ ] **Step 2:** Failing tests for ways in: every kind of buzz, warm and cold, opens its item; a device's buzz opens the page with the link, to the manager for an owner's device and to the repo's dashboard for a tester's; addresses of old notifications still lead somewhere; a tester gets Checks and Room only, by link too.
- [ ] **Step 3:** Implement after draft A, light and dark, with drawn icons in place of emoji. Start, Restart, Stop with what ends; the end of the log for a failed repo; removing a computer by a button. Tablets: list left, page right.
- [ ] **Step 4:** Look at each screen in the web build at 320, 390 and 1024 points, with large text and a screen reader's labels. jest and `tsc` pass. Commit: `feat(mobile): the app opens on what needs you`.

## Part 3: the chat in the app

### Task 10: The chat screen

**Files:**
- Create: `mobile/app/repo/[key]/claude/index.tsx`, `mobile/app/repo/[key]/claude/[session].tsx`, `mobile/src/chat.ts`, `mobile/src/QuestionCard.tsx`
- Modify: `mobile/src/api.ts`, `mobile/src/useVoiceMessage.ts`, `mobile/src/forYou.ts`, `mobile/src/claudeButton.ts`
- Test: `mobile/src/chat.test.ts`, `mobile/src/api.test.ts`, `mobile/src/forYou.test.ts`

**Interfaces:**
- Consumes: Tasks 5 and 6
- Produces: `mergeChat(prev, page): Chat`; `api.getChat`, `sendText`, `answerQuestion`, `hideQuestion`

- [ ] **Step 1:** Failing tests for `mergeChat`: a growing message is replaced, not doubled; the order is by `seq`; a restarted server gives a new chat; what was typed stays when sending fails.
- [ ] **Step 2:** Failing tests for the words: `question_open`, `not_foreground`, `hooks_old`, `already_answered`, no password set, an empty chat of a continued session.
- [ ] **Step 3:** Implement: one session opens at once, several are listed first; text field and microphone; Start Claude as the terminal's button does; read aloud on each reply; the terminal one tap away. The list stays where the reader has scrolled to. Polled every second while open, only then.
- [ ] **Step 4:** The card: tool name before the unlock; all of the command after it, scrolling inside, with "cut" said; **Allow once** and **Deny** of equal size, not under where a finger just tapped; disabled while sending; "Only in the terminal" where `answerable` is false.
- [ ] **Step 5:** jest and `tsc` pass, screens looked at as in Task 9. Commit: `feat(mobile): talk to Claude as in a chat`.

### Task 11: Docs, version and the checks for a person

**Files:**
- Modify: `docs/mobile-app.md`, `docs/phone-and-claude.md`, `docs/manager.md`, `docs/remote-access.md`, `docs/installing.md`, `docs/security.md`, `README.md`, `CHANGELOG.md`, `FILETREE.md`, `mobile/app.json` (version 1.1.0)

- [ ] **Step 1:** Write what is true now, for a beginner first. Security: who can answer a question, what a push carries, what a lost phone can read and how to forget it.
- [ ] **Step 2:** Try the whole server side with a stand-in phone in the sandbox: pair with no repo, add one, start it, chat, a question allowed, denied, and answered at the computer first.
- [ ] **Step 3:** Write the owner's checks from the spec's "Testing" with exact steps. Find out whether the installed builds can take an update over the air, or need a new one. If the runtime version follows the app's version, raising it to 1.1.0 rules out the update over the air; the owner chooses then.
- [ ] **Step 4:** Final whole-branch review. Then the owner decides on merge, release, and the app's update or build.
