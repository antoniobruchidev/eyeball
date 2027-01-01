# Phone follows the dashboard's chats: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Running Claude and Codex chats of the dashboard are in the phone app, live, with questions, messages, voice and buzzes.

**Architecture:** The server writes inbox notices for chats and buzzes, through one new module that `Chats` calls. The app gets a small client for `/api/chats`, the browser's reducer, a socket hook, and one new screen that reuses the app's question card, Markdown and voice parts.

**Tech Stack:** Python 3.13, FastAPI, SQLite; Expo app (React Native, TypeScript, Jest). No new dependency, native or not.

**Spec:** `docs/superpowers/specs/2027-01-01-phone-chats-design.md`; for the chats themselves `docs/superpowers/specs/2026-12-29-dock-chat-design.md`.

## Global Constraints

- Work in the worktree, branch `feat/phone-chats`. Never push, merge, install or restart a service.
- No new package in `mobile/package.json`, no change to `mobile/app.json`: it has to go out as an over-the-air update.
- Nothing is ever allowed by default: an error, a lost connection or an unknown shape never counts as a yes.
- Typed or spoken words never answer a question.
- A notice in the inbox never has a question's command, path, input or title. No chat text in any log or push.
- Every chat route keeps its guards; new ones use the same owner and unlock guards.
- The app works as before with a server that has no `/api/chats` (404), and with a Claude in a terminal.
- A chat's id begins with `c_`. Terminal ids never do.
- Texts for people: plain English, "repo" and "computer", no em dashes. The agent is called by the server's `agent_name`.
- User-visible changes: `CHANGELOG.md` under `[Unreleased]`, written in Task 6.

## Review Focus

- The unlock ends while a chat is open: its text goes from the screen, and it comes back after the unlock. (Task 3)
- The phone was away for an hour: the snapshot replaces what was there, with no hole and nothing twice. (Task 3)
- The question was answered on the computer a moment before the tap: the card says so and nothing else is answered. (Task 4)
- Two questions of one chat at once (Claude's helpers): each has its notice, and answering one leaves the other. (Task 1)
- A very long chat or action result: the page stays usable, and cut text says that it is cut. (Task 5)

---

### Task 1: Chats leave notices and buzz

**Files:**
- Create: `src/eyeball/agentchat/notices.py`
- Modify: `src/eyeball/agentchat/chats.py`, `src/eyeball/agentchat/routes.py`, `src/eyeball/store.py`, `src/eyeball/api.py`
- Test: `tests/agentchat/test_notices.py`, `tests/agentchat/test_routes.py`, `tests/test_store_inbox.py`

**Interfaces:**
- Produces, for `Chats`: `chats.notices: Notices | None = None`, set by `api.create_app`. `Chat` calls, and survives any error of:
  `asked(chat_id: str, agent_name: str, question: dict) -> None`, `over(question_id: str) -> None`,
  `replied(chat_id: str, text: str) -> None`, `read(chat_id: str) -> None`.
- Produces: `Notices(connect: Callable[[], sqlite3.Connection], buzz: Callable[[str], None])`, `Notices.kept() -> set[str]` (inbox ids of open questions), `Notices.item_of(question_id: str) -> str | None`. `buzz` already follows the "Buzz my phone" setting.
- Produces: `store.dismiss_replies(conn, session_id: str) -> None`.
- Produces: `GET /api/chats/{chat_id}/questions` -> `{"questions": [{"question": Question, "item": str | None}]}`, the open ones only, oldest first; `GET /api/chats/{chat_id}/replies/{item_id}/spoken` -> `{"id", "markdown", "segments"}`, 404 unless it is a finished reply that the chat still has. Both need owner and unlock.

- [ ] **Step 1: Write the failing tests** in `test_notices.py`, with the fake agent of `tests/agentchat/fake_agent.py`:
  - `test_a_turn_that_ends_leaves_its_last_reply_and_buzzes_once`: inbox has one `reply`, `session_id == chat.id`, `markdown` the last finished reply's text; buzzes `["reply"]`.
  - `test_no_reply_notice_when_stopped_or_when_a_message_goes_next_or_without_a_reply`
  - `test_a_question_leaves_a_notice_without_its_command`: message `"Claude wants to use Bash"`; `"rm -rf"` of the input is nowhere in the row. For `choice` `"Codex asks you something"`, for `plan` `"Claude has a plan for you"`. The tool's name on one line, at most 60 characters.
  - `test_two_open_questions_have_two_notices_and_an_answer_takes_only_its_own`
  - `test_a_notice_goes_when_the_question_is_taken_back_stopped_or_the_chat_ends`
  - `test_the_owners_next_message_and_closing_put_the_replies_away_and_eyeballs_message_does_not`
  - `test_an_inbox_that_fails_or_a_buzz_that_fails_never_stops_the_chat`
  - `test_reaping_terminals_leaves_the_notices_of_chats` (through `api`: list the terminals, the notice is still there)
  - `test_buzz_off_keeps_the_notice_and_does_not_buzz`
- [ ] **Step 2: Run them, they fail.** `pytest -q tests/agentchat/test_notices.py`
- [ ] **Step 3: Implement.** `replied` is called at `TurnEnd` with `stopped` false, after `_send_next`, if the chat is idle then. `over` goes in `_close_question`. `add_permission_item(..., keep=the chat's other open items)`. `_put_away_stale` and every caller of `_dismiss_other_permissions` while serving keep `notices.kept()` too.
- [ ] **Step 4: Route tests, then the two routes:** `test_open_questions_need_the_unlock_and_name_their_notice`, `test_a_reply_in_spoken_parts`, `test_an_unfinished_reply_has_no_spoken_parts`, and both routes in the existing test that lists which routes testers may see.
- [ ] **Step 5: All of `tests/agentchat`, `tests/test_inbox_api.py`, `tests/test_store_inbox.py`, `tests/test_chat.py`, `tests/test_push.py` pass.**
- [ ] **Step 6: Commit** `feat(chat): a chat's replies and questions reach the phone's inbox`

### Task 2: The app knows which chats run

**Files:**
- Create: `mobile/src/agentChatApi.ts`, `mobile/src/agentChats.ts`
- Modify: `mobile/src/RepoStatusContext.tsx`, `mobile/src/repoStatus.ts`, `mobile/src/forYou.ts`, `mobile/src/serverRoutes.ts`, `mobile/src/inbox.ts`
- Test: `mobile/src/agentChatApi.test.ts`, `mobile/src/agentChats.test.ts`, and the tests beside the changed files

**Interfaces:**
- Consumes: the routes of Task 1 and `/api/chats`.
- Produces `agentChatApi.ts`, types as in `web/src/lib/chatApi.ts` (`ChatItem`, `ChatState`, `ChatFrame`, `ChatQuestion`, `ChatAnswer`, `ChatPage`), plus `agent_name: string`, and:
  `listChats(conn, unlock?): Promise<ChatRow[]>` (`[]` on 404), `chatTicket(conn, id, unlock?): Promise<string>`, `chatSocketUrl(conn, ticket): string`, `earlierItems(conn, id, before, unlock?): Promise<ChatPage>`, `sendMessage(conn, id, text, unlock?): Promise<string>`, `takeBack(conn, id, message, unlock?): Promise<string>`, `stopChat(conn, id, unlock?)`, `answerChat(conn, id, question, answer: ChatAnswer, unlock?)`, `openQuestions(conn, id, unlock?): Promise<{ question: ChatQuestion; item: string | null }[]>`, `spokenReply(conn, id, item, unlock?): Promise<Reply>`, `hearClip(conn, id, clip, unlock?): Promise<string>`. A 404 of these is `ApiError('gone', ...)`, `locked` as elsewhere.
- Produces `agentChats.ts`: `isChatId(id: string | null): boolean`, `chatTitle(row): string` (title, else `New chat`; locked: the agent's name), `chatLine(row): string` (`Asks you something`, `Working`, `Starting`, `Ended`, `Waits for you`), `runningChats(rows): ChatRow[]` (not ended).
- Produces: `RepoStatus.chats: ChatRow[] | null`; `RepoPage` gets `'chat'` (owner only), at `/repo/[key]/chat/[id]`; `chatHref(key, id, item?)` leads there for a chat id and to the terminal's chat otherwise.

- [ ] **Step 1: Failing tests.** `listChats` gives `[]` on 404 and throws on 500; `isChatId('c_1a2b3c4d')` true, `isChatId('ba49ae64424c')` and `isChatId(null)` false; a repo with a working Codex chat and no terminal has the state line `Codex is working`, a resting one `Codex chat open`; For you shows `Codex in my-app asks` for a chat's permission notice and `my-app: Codex has replied` for its reply, each leading to the chat's page; a repo's page names both when Claude and Codex run; a tester may not open `chat`.
- [ ] **Step 2: They fail; implement; they pass.** Chats are polled with the terminals in the same lane and by the same watchers, one failing without the other. The unlock goes along if the phone has one, for the titles.
- [ ] **Step 3: For you's cards for chats.** Where a chat has a permission notice and the phone is unlocked, `openQuestions` is read as `getChat` is for terminals; the `item` pairs notice and question, no guess by time. `AskLine` gets `chat: ChatQuestion | null`. Test: two notices, one question read: one card and one plain line.
- [ ] **Step 4: `npx jest` and `npm run typecheck` pass. Commit** `feat(mobile): the app lists the chats of the dashboard`

### Task 3: Following one chat live

**Files:**
- Create: `mobile/src/chatView.ts`, `mobile/src/chatSocket.ts`, `mobile/src/useAgentChat.ts`
- Test: one test file beside each

**Interfaces:**
- Consumes: Task 2's client.
- Produces `chatView.ts`: `EMPTY_VIEW`, `reduce(view, frame)`, `oldest(view)`, `addEarlier(view, before, page)`, the same as `web/src/lib/chatState.ts`, with its tests carried over.
- Produces `useAgentChat(repo: Pick<OpenRepo, 'conn'>, id: string)`: `{ view: ChatViewState; phase: 'connecting' | 'live' | 'away' | 'locked' | 'gone'; loadEarlier(): Promise<void>; again(): void }`.
- `chatSocket.ts` holds the policy without React: `class ChatLink` with injected `ticket()`, `socket(ticket, events)`, `later(ms, run)`, `onFrame`, `onPhase`; methods `start()`, `pause()`, `resume()`, `unlockChanged(token)`, `dispose()`.

- [ ] **Step 1: Failing tests for `ChatLink`:** a close by 4002 gives `locked`, and a new token connects again; 1013 and any lost connection retry after 1, 2, 5, 5 seconds, back to 1 after a snapshot; a ticket refused with 404 gives `gone` and no retry; `pause` closes and nothing reconnects until `resume`; a frame of an earlier socket is dropped; a frame that is no JSON or of an unknown kind changes nothing.
- [ ] **Step 2: Failing tests for the hook:** the view is emptied when the phone loses its unlock; the app in the background closes the socket, in front opens it; another `id` starts empty.
- [ ] **Step 3: Implement; headers and origin from `terminalSocketHeaders`. All pass, typecheck too. Commit** `feat(mobile): one chat is followed live`

### Task 4: The question card for chats

**Files:**
- Modify: `mobile/src/QuestionCard.tsx`, `mobile/src/ask.ts`, `mobile/src/drawing.ts`
- Create: `mobile/src/ChatQuestionCard.tsx`, `mobile/src/chatAsk.ts`
- Test: beside each; the existing tests of the card stay as they are and pass

**Interfaces:**
- Consumes: `ChatQuestion`, `answerChat`.
- Produces: `<ChatQuestionCard repo conn chat agentName question moved? onUnlock />` and `<ClosedQuestion question agentName />`, one line with what was asked and the answer.
- `QuestionCard` gets what differs as props: how an answer is sent, whether it can be put away (chats: no), and where else it can be answered (chats: "on the computer", with no button).

- [ ] **Step 1: Failing tests.** Every rule of `cardOf` for a chat's question, and:
  - `choice` and `plan` go by `kind`, whatever the tool is called; a `choice` whose shape is unknown can only be denied.
  - Allow sends `{answer: 'allow', reason: null, answers: null}`; a choice sends its `answers`; Deny sends the reason typed, or null.
  - `Always allow...` is there only if `always` is; the first tap opens the exact rules and `saved`, all readable with hidden characters marked, and only `Always allow this` there sends `always`. It obeys the same "whole of it was seen, card stood still" rules as Allow.
  - `why` and `folder` are on the card: `Runs in <folder>`.
  - For a plan the button reads `Approve`, with the mode it sets by its name if `mode_after` is there, and the no `Keep planning`.
  - "Already answered." (409) takes the card away; a lost answer says that it is not known, and the next state decides.
  - An `input` with a key that the card has no place for is shown by name.
- [ ] **Step 2: Implement; all pass, also every older test of the card unchanged. Commit** `feat(mobile): questions of Claude and Codex chats are answered on the phone`

### Task 5: The chat's page

**Files:**
- Create: `mobile/app/repo/[key]/chat/[id].tsx`, `mobile/src/AgentChatPage.tsx`, `mobile/src/ChatRows.tsx`, `mobile/src/chatRows.ts`
- Modify: `mobile/src/ClaudeHome.tsx`, `mobile/src/chat.ts` (`chatPlace`), `mobile/app/repo/[key]/index.tsx`, `mobile/app/(tabs)/index.tsx`, `mobile/src/useClaudeVoice.ts`, `mobile/src/NotificationTaps.tsx` only if a test needs it
- Test: beside each

**Interfaces:**
- Consumes: Tasks 2 to 4.
- Produces: `rowsOf(view): Row[]` in `chatRows.ts`: the items in order, with runs of finished actions folded into one row (`5 steps`), newest at the end.

- [ ] **Step 1: Failing tests, pure part:** folding; a failed or refused action says so; an action's input and result on tap, at most 20,000 characters each, with `Cut here. The whole is on the computer.`; an item of an unknown kind is skipped.
- [ ] **Step 2: Failing tests, page:** replies as Markdown with Copy on code blocks as elsewhere in the app; the open question stands above the field; the page stays at the end while it is there and says `New below` when it is not; Earlier messages loads once per tap; Stop shows while working or asking; a message sent while it works shows as waiting, and can be taken back into the field if that is empty; a failed send keeps the text; voice: record, hear, send, its words go as a message and never into an answer; Play reads one reply by `spokenReply`; `locked` shows only the agent's name and Unlock; `gone` and `ended` say so, with `Resume it on the computer`; commands the agent handed over show as `Codex opened a command for you`, leading to the terminal page; opening a chat puts its reply notices away once they were seen, as in the terminal's chat.
- [ ] **Step 3: The lists.** The repo's row is called `Chats`. Its page lists chats first and terminals after; with exactly one of both together it opens that one. A tapped buzz for a reply or question leads there. For you answers a chat's question in place.
- [ ] **Step 4: Implement; `npx jest`, `npm run typecheck` and `npx expo export --platform ios --platform android --output-dir <temp>` pass. Commit** `feat(mobile): the chats of the dashboard on the phone`

### Task 6: Docs, and a trial against a real server

**Files:**
- Create: `mobile/scripts/chats-check.mts` or a Jest project of its own, whichever runs the app's own modules with less
- Modify: `docs/chat.md`, `docs/phone-and-claude.md`, `docs/mobile-app.md`, `README.md`, `CHANGELOG.md`, `FILETREE.md`

- [ ] **Step 1: The trial.** It starts `eyeball serve` in a throwaway repo and home with the fake agent of the tests, and drives the app's own client, `ChatLink` and reducer: list, follow, send, a question answered by the phone, one answered by another client, Stop, server gone and back, a remote address with password and unlock that ends. Each point prints ok or what went wrong.
- [ ] **Step 2: Docs.** `docs/chat.md` loses "The phone app" under "What is not there yet" and gains what is missing in step 2; `docs/phone-and-claude.md` says what the phone shows of chats and what of terminals.
- [ ] **Step 3: `CHANGELOG.md`, `[Unreleased]`:** Added: the phone app shows running chats with Claude and Codex, live, with their questions, and buzzes for them; needs version 1.1.0 of the app. Fixed: a session in a chat window is no longer missing on the phone.
- [ ] **Step 4: FILETREE.md, full Python and Jest suites, commit** `docs: the phone follows the chats`
