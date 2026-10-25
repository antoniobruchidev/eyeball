# Terminal view and voice in the mobile app — design

Date: 2026-10-14
Status: implemented, then the app's Terminal screen was removed on 2026-10-17; see below.
Builds on: `2026-10-14-voice-input-design.md` (the voice endpoint, the transcriber, owner-only access)

> **Since then** (checked against the code on 2026-10-25):
> - There is no Terminal screen or Terminal button in the app. Voice to Claude is recorded, reviewed and sent from a card in Catch up.
> - The server side (known agents, passive viewers) is unchanged.

## Intent

The owner talks to Claude from the phone app instead of the phone's browser, and sees Claude's reply there.

The app gains:

- a live, read-only view of an eyeball terminal session that is running Claude;
- a mic button that sends speech to that session, using the voice endpoint that already exists.

Both are for the owner (remote) token only.

Other tokens get the microphone later, through a "room" feature in the dashboard. This design only keeps the door open for that; it does not build it.

## Decisions

| Question | Decision |
|---|---|
| Where voice shows in the app | Only when a Claude session is running inside an eyeball terminal |
| Who sees the terminal and the mic in the app | The owner token only. Tester and probe see neither, and the server refuses them, as it does today. |
| How much terminal | A live read-only view (xterm.js) that can be scrolled, pinch-zoomed and panned, plus voice. No typing from the app. |
| Terminal size | The phone is a **passive viewer**: it never votes on the PTY size, so the desktop terminal is never resized by the phone. The app renders the session at its real size, fitted to the screen width. |
| Which sessions the app lists | Only sessions running a known agent. Today that is Claude; Codex and others are added later through a table. |
| Voice target | The session on screen in the app |
| The browser dashboard's mic | Unchanged: enabled for any session, as today |

### Scope of detection: eyeball's own sessions only

The server considers only the sessions in its own terminal registry, the ones opened in the dashboard's Terminal window. Within each one it checks only the processes inside that Linux session (session id = the shell eyeball started).

- A `claude` running anywhere else on the machine is never listed. That includes a desktop terminal, an editor, or a tmux started outside eyeball.
- Voice can only write into the PTY of an eyeball session.
- Known limit: tmux or screen started *inside* an eyeball terminal runs its server in a separate session, so a Claude inside it is not detected. Voice would still reach it through the eyeball terminal, but the app's Terminal button would not appear.

## 1. Server: agent detection

- `terminal.KNOWN_AGENTS = {"claude": "Claude"}` maps an exact process name (`/proc/<pid>/comm`) to a display name.
  - Matching is on `comm`, never on the command line: a shell script that merely mentions "claude" must not count.
  - Measured on this machine: a running Claude Code has `comm` exactly `claude`, and its executable under `~/.local/share/claude/versions/<ver>`.
- `terminal.session_agent(session) -> str | None` returns the key of the first known agent found among the session's live members, or `None`.
  - It returns `None` for an exited session, and where there is no `/proc` (detection cannot work there; it says nothing rather than guessing).
  - It reuses `session_members` (about 8 ms per scan, as measured in that function's docstring).
- `GET /api/terminal/sessions` adds `agent: "claude" | null` to each session in its list.
  - The route stays owner-only. The middleware already refuses tester and probe on every terminal route.
  - The scan runs on each request. The app polls at the queue's rhythm, and the dashboard lists sessions only on demand, so the cost is a few milliseconds per poll.

## 2. Server: passive viewers

- The terminal websocket accepts a `passive=1` query parameter next to `ticket`.
- A passive client:
  - is excluded from the "smallest client wins" size calculation, so attaching or detaching it never changes the PTY size;
  - has its input frames (keystrokes) and resize frames ignored by the server. Read-only is enforced on the server, not just in the UI;
  - still receives the replay buffer and live output like any other viewer.
- **Size frame.** A passive viewer receives a new control frame `{"size": {"cols": C, "rows": R}}`:
  - on attach (right after the replay);
  - whenever the PTY size changes.
  It needs this to render at the real size. Interactive viewers choose the size themselves and do not get the frame. That keeps their stream byte-for-byte what it is today. (Amended while planning: `tests/test_terminal.py`'s helpers read every queued frame as bytes, and no interactive viewer needs the frame.)
- If only passive clients are attached, the PTY keeps the size it had.

## 3. Voice access as one check

- `remoteauth.may_use_voice(role) -> bool`, owner only for now.
- The voice endpoint's handler check and `/api/config`'s `voice` flag both go through it. The room feature later changes this function instead of scattering new role checks.
- No behaviour changes today.

## 4. App: the Terminal screen

### Entry point

- A **Terminal** button on the queue screen. It shows only when all of these hold:
  - the role is owner;
  - `config.terminal` and `config.voice` are true;
  - the sessions list contains at least one session whose `agent` is non-null.
- The sessions list is polled with the existing polling helper, on the queue's rhythm, while the app is in the foreground (the poll lives in the app-wide provider). (Amended during implementation: the spec first said only while the queue screen is visible.)

### The screen (`app/terminal.tsx`)

- **Tabs:** one per agent session, labelled with the agent name and a short session id, e.g. `Claude · 3f2a`. With a single session, no tab bar is shown.
- **The live view** is an Expo DOM component (`'use dom'`) wrapping xterm.js.
  - The terminal is created at the size from the `size` frame and fitted to the screen width by choosing the font size.
  - It can be pinch-zoomed, and panned when zoomed in.
  - It never sends input.
- **The connection is native, not in the web view.**
  - The app opens the websocket itself, using React Native's WebSocket with a `Cookie` header carrying the owner token. A web view's own WebSocket cannot set that header, and the server's remote check needs it before the ticket is looked at.
  - Flow: fetch a ticket through the existing ticket route (one per attach, single use), then open `ws(s)://host:port/api/terminal/ws?ticket=…&passive=1`.
- **Bytes reach the web view by pull, not props.**
  - Props must be serializable, and streaming through prop updates can drop chunks that arrive between renders.
  - So the native side appends incoming output (and size frames) to a buffer.
  - The DOM component calls an exposed async native function, e.g. `pull()`, which returns and clears the pending output as base64, plus the latest size. It calls it on a short interval (about 50 ms) while visible.
- **Reconnect:** if the socket closes while the screen is visible, the app fetches a new ticket and reattaches. The replay buffer restores the screen.
- **The session ends:** the tab shows "session ended", and it disappears from the list on the next poll.

### Voice in the app

- A mic button on the Terminal screen records with `expo-audio`. Tap to start, tap to send, auto-stop at 5 minutes, the same rules as the browser.
- Upload: the recorded file is POSTed as the raw body to `/api/terminal/sessions/{id}/voice` for the session on screen, with the same cookie and dashboard header the app already sends.
  - The server's PyAV decodes the iOS/Android `m4a` (AAC) with no change.
- States: idle → recording (red, timer) → sending → a short status line showing `sent: …`, `nothing heard`, or the server's error. The 409 "session ended" error shows the transcript.
- **Microphone permission:** asked on the first tap. A refusal shows an error, never a stuck state. The recording is always stopped and released when the screen unmounts or the app goes to the background.
- **No HTTPS needed:** a native app's microphone has no secure-origin rule, and the app already allows plain http. App voice therefore works over plain http on the tailnet, and over https when TLS mode is on.

### Native dependencies

- `expo-audio` (recording) is the new native module. DOM components on Expo SDK 56+ run on `@expo/dom-webview`, which ships with `expo`, so `react-native-webview` is not installed. Shipping this needs one new EAS build, not an over-the-air update. (amended during implementation)
- `app.json` gains the microphone permission text through `expo-audio`'s config plugin.
- Versions are installed with `npx expo install`. The recording and DOM APIs are checked against the Expo SDK 57 docs at implementation time, as `mobile/AGENTS.md` requires.

## 5. Unchanged

- The voice endpoint, the transcriber, the paste format, and the 10 MB / 5-minute limits.
- The browser dashboard's terminal and mic. The dashboard ignores the new `size` frame and does not use `passive`.
- TLS mode.

## 6. Testing

### pytest

- **Agent detection:**
  - a session whose child is a program named `claude` reports `agent: "claude"`. In the test, copy or symlink a sleeping binary under the name `claude`, or set the process name with `prctl`, so `comm` is really `claude`;
  - a plain shell reports `null`;
  - a script that only mentions "claude" in its arguments reports `null`;
  - an exited session reports `null`.
- **Passive viewers:**
  - attaching a passive client does not change the PTY size;
  - a passive client's keystrokes and resize frames do not reach the PTY;
  - a passive client receives replay and output;
  - a passive viewer gets a `size` frame on attach and on resize; an interactive viewer gets none.
- **Voice access:** `may_use_voice` is owner-only, and the endpoint and `/api/config` agree with it.
- **Access:** the existing route classification still refuses the sessions route and the websocket to tester and probe.

### jest

- the Terminal button's visibility rules (role, config flags, at least one agent session);
- the session-list filtering;
- the voice upload request (URL, method, headers, raw body);
- the pull buffer: chunks appended between pulls are all delivered, in order, and cleared;
- the mic's state machine, including permission refusal and release on unmount.

### Eyeball tasks, for the owner on the phone

- The Terminal button appears only while Claude runs in an eyeball terminal.
- The live view shows Claude's screen and follows new output.
- The desktop terminal does not change size when the app attaches.
- A spoken sentence from the app lands in Claude and the reply appears in the app view.
- The mic is released when leaving the screen.

## Out of scope

- The "room" and voice for non-owner tokens (only `may_use_voice` prepares for it).
- Typing from the app, and a key bar.
- Detecting agents inside tmux or screen started within an eyeball terminal.
- Agents other than Claude (one row each in `KNOWN_AGENTS` later).
- The browser dashboard following the "only Claude sessions" rule.
