# Spoken replies in the mobile app — design

Date: 2026-10-14
Status: implemented, then reworked when the app's Terminal screen was removed on 2026-10-17; see below.
Builds on: `2026-10-14-app-terminal-voice-design.md` (the app's Terminal screen, passive viewers, owner-only voice)

> **Since then** (checked against the code on 2026-10-25):
> - There is no Terminal screen, speaker toggle, "reply ready" chip or reply sheet. Replies play when tapped in Catch up.
> - Replies are also kept in a sqlite inbox, not only in memory (2026-10-16 multi-server inbox).

## Intent

The owner talks to Claude from the phone app, and now hears the answer.

When Claude finishes a reply in an eyeball terminal, the app reads it aloud on the Terminal screen. The reply is split into ordered segments. Prose is spoken. At each code block or table the app says "See code block N", pauses, shows the block, and waits for **Continue**.

It is for the owner token only, like voice input. A future dashboard "room" may widen it through one check.

## Decisions

| Question | Decision |
|---|---|
| Source of the reply text | A Claude Code **Stop hook**, using its `last_assistant_message` field (documented: "the text content of Claude's final response … use this field rather than reading `transcript_path`"). The terminal output is never scraped. |
| Delaying Claude | Never: the hook is `"async": true`, so Claude does not wait for it, and the hook always exits 0. |
| Linking a reply to its terminal | Environment variables set by eyeball in each terminal session; hooks inherit Claude's environment (documented). |
| Who hears replies | The owner only, through `remoteauth.may_hear_replies(role)`. |
| Voice | The phone's own text-to-speech (`expo-speech`). No server-side audio. |
| When it speaks | Only on the app's Terminal screen, in the foreground, for the session on screen. |
| Auto-play | A speaker toggle on the Terminal screen, remembered between launches. On: a new reply plays at once. Off: a "reply ready ▶" chip, and one tap plays it. |
| Layout | A bottom sheet over the lower part of the live view while a reply plays. |
| Storage | In memory on the server: the last 20 replies per session. They are gone on restart or when the session ends. |
| Delivery | A small `{"reply": {"id": …}}` notice to passive viewers on the terminal socket. The app fetches the full reply over HTTP. |
| Interrupted replies | Stop does not fire on Esc (documented), so an interrupted reply is never spoken. API errors fire `StopFailure`, which is not hooked. |
| Browser dashboard | Unchanged; it ignores the `reply` frame like it ignores `size`. |

## 1. Linking a reply to its terminal

`terminal.child_env()` gains a per-session form. Each session's child gets:

- `EYEBALL_TERMINAL_SESSION` — the session id;
- `EYEBALL_REPLY_URL` — `http://127.0.0.1:<dashboard port>/api/terminal/sessions/<id>/replies`. Loopback http exists in TLS mode too, so the hook never needs a certificate;
- `EYEBALL_REPLY_TOKEN` — a random secret (`secrets.token_urlsafe(32)`), generated per session and held by the `Session`.

A Claude started anywhere else has none of these, and its hook does nothing.

Where the URL comes from: `terminal.Registry` gains an optional `reply_base_url`. `api.create_app` passes `http://127.0.0.1:<live dashboard port>` when it knows the live ports, which is when serve runs. Without it (tests, or an embedded app with no live ports), `EYEBALL_REPLY_URL` is not set and the hook stays silent. The token is always generated, so the POST route can still be tested directly.

## 2. The hook

- **Installation.** `eyeball init` adds a Stop hook to the repo's `.claude/settings.json`, merged exactly the way the existing SessionStart digest hook is (`install/setup.py:_install_hook`). Existing hooks are preserved, malformed values are reported, and it is idempotent:

  ```json
  {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "eyeball reply", "async": true}]}]}}
  ```

  There is no uninstall command yet. The queued `purge` follow-up must remove this hook along with the digest hook.
- **`eyeball reply`** is a new CLI subcommand. It:
  - reads the hook JSON from stdin;
  - exits 0 silently when `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_URL` or `EYEBALL_REPLY_TOKEN` is missing, or when `last_assistant_message` is missing or empty;
  - otherwise POSTs `{"text": last_assistant_message}` to `EYEBALL_REPLY_URL` with the header `x-eyeball-reply-token: <token>` and a 5 s timeout;
  - **always exits 0**, whatever happens, including an unreachable server or bad JSON. A Stop hook that exits 2 would send Claude back to work.
- It uses only the standard library (`urllib`), so there is no `jq` or `curl` dependency.

## 3. Server

### The segmenter (`src/eyeball/replies.py`)

`segments(markdown: str) -> list[dict]` is a pure function built on `markdown-it-py`, which is already a dependency (`mdrender.py`). It applies the agreed rules:

| Input | Output |
|---|---|
| A fenced or indented code block | `{"kind": "code", "n": N, "lang": "<info or ''>", "text": "<code>"}`. N counts code blocks from 1. |
| A table | `{"kind": "table", "n": N, "text": "<the table's source lines>"}`. N counts tables from 1. |
| Paragraphs, headings, lists | Prose, accumulated into `{"kind": "speak", "text": …}`, one segment per paragraph or block. Two code blocks in a row give two stops. |
| Inline code | Its text, with `_` and `-` read as spaces (`load_server` → "load server"). |
| A file path in prose (inline code or plain text containing `/` and ending in a file name) | Only the file name, with the dot spoken: `src/eyeball/config.py` → "config dot py". |
| Emphasis, headings, links | Formatting dropped. A link's text is kept and its URL dropped. |
| List items | Spoken in order as sentences. |
| HTML | Dropped. |

Empty `speak` segments are never emitted. A reply with no prose and no blocks yields `[]`.

### Storage

- `Session` holds `replies: collections.deque(maxlen=20)` of `{"id", "created_at", "segments", "markdown"}`.
- Ids are `r_` followed by 8 random hex characters.
- Replies are dropped with the session.

### `POST /api/terminal/sessions/{id}/replies`

- **Authentication** is the `x-eyeball-reply-token` header, compared with that session's token in bytes, constant-time:
  - a missing or wrong token is 403;
  - an unknown or exited session is 404.
  - This request comes from the hook on loopback, so it carries no dashboard header and no cookie. The token is what stops other local programs from injecting text that will be spoken aloud.
- **Body:** `{"text": str}`, capped at 256 KB (413 above). Empty text gives 204 and nothing is stored.
- **Effect:** segment, store, then send `{"reply": {"id": "<id>"}}` to that session's **passive** viewers only, through the same `_deliver` path as size frames. It responds `{"id": …}`.
- **Remote access:** the route is under `/api`, so the tester and probe tokens are refused by the middleware (classified in `tests/test_tester_access.py`). A remote owner reaching it would still need the per-session token.

### `GET /api/terminal/sessions/{id}/replies/{reply_id}`

- Uses the dashboard header and requires `remoteauth.may_hear_replies(role)` (owner only).
- Returns `{"id", "created_at", "segments", "markdown"}`; 404 when the session or the reply is gone.

### `remoteauth.may_hear_replies(role) -> bool`

- Owner only today, with deny by default.
- Kept separate from `may_use_voice`, because hearing and speaking may be widened separately for the room.

## 4. App

- **The speaker toggle** (🔈/🔇) lives in the Terminal screen's header and is saved with `expo-secure-store` per connection, like the role pick.
- **Reply notice.** `TerminalStream.pushText` recognises `{"reply": {"id"}}` and queues the id. The Terminal screen fetches the reply (`GET …/replies/{id}`) with the existing request helpers.
  - Speaker on: the sheet opens and plays.
  - Speaker off: a "reply ready ▶" chip appears above the view, and tapping it opens the sheet and plays.
- **The player** is a pure state machine (`replyPlayer.ts`), tested like `voiceState`:
  - states: `idle` → `speaking(i)` → `waiting(i)` (at a code or table segment) → … → `done`;
  - events: `start`, `utteranceDone`, `continue`, `skip` (to the next segment), `replay` (from segment 0), `close`, `background`;
  - a reply that arrives while another plays is queued and starts after `done` or `close`.
- **Speech.**
  - `speak` segments are passed to `Speech.speak(text, { onDone })`.
  - At a `code` or `table` segment the app speaks "See code block N" (or "See table N") with a 600 ms pause before and after, shows the block, and moves to `waiting`.
  - Pauses are timers between utterances.
- **The bottom sheet** shows:
  - the text being spoken;
  - at a block: the block in monospace, scrollable, with **Copy** (clipboard) and **Continue**;
  - always: **Replay**, **Skip**, **Close**.
  - It covers the lower part of the live view and closes on `done` or **Close**.
- **Stopping.** Going to the background (AppState `'background'`) or leaving the screen stops speech (`Speech.stop()`) and closes the sheet. The reply stays fetchable for Replay while it is among the session's last 20.
- **Native module.** `expo-speech` requires one more EAS build. `expo-clipboard` for Copy, if it is not already present, also comes with `npx expo install`. Before the build, the gates include `npx expo export` for both platforms and `npx expo-doctor`.

## 5. Unchanged

- The voice-input endpoint and transcriber.
- The terminal byte stream.
- The browser dashboard.
- TLS mode.

## 6. Testing

### pytest

- **Segmenter:**
  - prose then code then prose → speak, code(1), speak;
  - two code blocks in a row → two stops;
  - a table → table(1);
  - inline code → underscores spoken as spaces;
  - a path → "config dot py";
  - a link → its text only;
  - a heading and a list → spoken;
  - empty input → `[]`;
  - the code block keeps its language and exact text.
- **POST replies:**
  - a right token stores and notifies passive viewers only, never interactive ones;
  - a wrong or missing token → 403;
  - an unknown session → 404;
  - a body over 256 KB → 413;
  - empty text → 204 and nothing stored;
  - after 21 posts only the last 20 are kept.
- **GET reply:** the owner gets it; tester and probe are refused; an unknown id → 404.
- **Environment:** a terminal session's child sees the three variables (`echo` them through the PTY), and two sessions get different tokens.
- **`eyeball reply`:**
  - without the variables it does nothing and exits 0;
  - with them it posts the text and the token to a test server;
  - with the server down it exits 0;
  - with bad stdin it exits 0.
- **`eyeball init`:** adds the Stop hook once, keeps existing hooks, and is idempotent.

### jest

- The player state machine: every transition, including background, close and the queueing of a second reply.
- The reply fetch request.
- `TerminalStream` recognising the reply notice.

### Eyeball tasks, for the owner on the phone

- A real Claude reply is spoken.
- A reply with code stops at "See code block 1", shows the block, and resumes on Continue.
- The speaker toggle off shows the chip.
- Backgrounding stops the speech.

## Out of scope

- Server-side voices (Piper, Kokoro).
- Speaking with the phone locked or the app in the background.
- Replies in the browser dashboard.
- Subagent replies (`SubagentStop`).
- Persisting replies across a server restart.
- A spoken summary written by Claude instead of the reply itself.
