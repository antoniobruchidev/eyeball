# Terminal lock: a separate password for remote terminal access

Date: 2026-11-14. Status: design, awaiting owner approval.

## Intent

The owner is worried about **unwanted remote access**, not about the agent
escaping its rules. Today a remote device needs the login token plus one
Allow in the Devices panel; after that it is the owner, and with
`--terminal` it has a shell on this machine for as long as its cookie
lives. A lost phone or an unattended laptop that was approved once is a
shell.

The terminal should **start locked on every remote device** and open only
after a second, separate secret: a terminal password. On the phone it
behaves like a banking app: it locks whenever the app goes to the
background, and unlocking goes through the phone's biometrics, with an
option to remember the password behind them.

## Goals

- Every remote path that can put input into, attach to, create or close a
  terminal session requires a current unlock.
- The unlock is a separate terminal password, not the OS account password,
  so a compromised phone with a remembered password exposes the terminal,
  not the user's login/ssh/sudo password.
- Mobile app: locks on background; biometric gate before the password
  field; optional "Remember on this phone" that auto-fills after a
  biometric match.
- Browser: same password prompt, unlock held only in page memory.
- Brute force is bounded per device and globally.

## Non-goals

- Loopback is unchanged: requests from this machine (and tunnels that
  forward from localhost) remain the owner and never see the lock. Anything
  local can already run commands.
- Not locking the rest of the remote dashboard (services **Start**, Files,
  config, and the Devices panel apart from the device-creating actions
  gated below). That is a possible later step ("approach C"
  below), named here so it is not mistaken for covered.
- Not defending against a local agent with a shell (see
  `docs/security.md`, "An agent with a shell").
- No WebAuthn/passkeys in the browser.

## Anti-goals (failure even if it "works")

- Any remote way to type into a session without an unlock — in particular
  the voice route, which writes straight into the PTY.
- A locked-out device able to clear its own lockout, or change/clear the
  terminal password, from the dashboard.
- The password, or anything that verifies offline as cheaply as the
  password, sent to or stored by the browser.
- Remote terminal silently open because no password was ever set.

## Constraints and facts from the codebase

- Every socket attach already goes through one HTTP POST:
  `POST /api/terminal/sessions/{id}/ticket` (`api.py`, `TicketBook` in
  `terminal.py`). The websocket redeems the single-use ticket.
- Voice (`POST /api/terminal/sessions/{id}/voice`) does **not** use a
  ticket; it transcribes and calls `session.write(...)` directly. The phone
  app uses it with no terminal socket open.
- Who is asking: `remoteauth.role_of(scope)` and `remoteauth.device_of(scope)`
  (None for loopback). Owner-only checks already exist (`may_use_voice`).
- Settings that could widen access must not be writable over HTTP
  (`docs/serving.md`, "Why some settings are flags only"). The terminal
  password follows the same rule: CLI only.
- The mobile app is Expo (SDK 57) and already depends on
  `expo-secure-store`. `expo-local-authentication` is a new native module,
  so this needs a new EAS build, not only an OTA update.
- Several repo servers run on the host (`eyeball@<repo>` user units), and
  the phone has one tab per server.

## Approaches considered

- **A. One password check at the door, for every remote attach and voice
  (chosen).** The server verifies the terminal password and hands the
  device a short-lived unlock; ticket issue and voice require it. One
  mechanism covers new sessions, reattach, handed-over command tabs and
  voice. Shells still start exactly as today (project root, owner's env).
- **B. A real `su -l` in new sessions, plus an eyeball check for reattach.**
  Rejected: two mechanisms and two experiences; command tabs and voice
  still need A; `su -l` moves to `$HOME` and resets the environment.
- **C. Put the second secret on the whole remote dashboard.** Broader than
  asked; kept as a later step.

Also decided in conversation: a re-login on every remote attach rather
than only for new sessions (so a lost phone can't just reattach to a
logged-in Claude session), and a **separate terminal password** instead of
the OS password via PAM (because the phone may remember it).

## The design

### The password (CLI)

- `eyeball terminal-password` prompts twice with hidden input
  (`getpass`), and stores a salted `hashlib.scrypt` hash (parameters
  recorded alongside the hash) in `~/.config/eyeball/terminal_password`
  (honour `XDG_CONFIG_HOME`), mode 0600 from creation. One password for the
  user, shared by every repo's server (owner's decision).
- `eyeball terminal-password --clear` removes the file.
- No HTTP route can set, change, clear or read it.
- Running servers pick up a change without a restart (re-read the file's
  mtime on each verify, or equivalent). A change or clear **revokes every
  current unlock** on every server.
- Minimum length: 8 characters (builder may adjust; refuse obviously empty
  input).

### Unlocking (server)

- `POST /api/terminal/unlock` with the password in the JSON body, owner
  role, remote device only (loopback gets a no-op success so clients need
  no special case). Guarded by the existing dashboard header like other
  mutating routes.
- On a match it returns an **unlock token**: random, held in server memory
  only, bound to that device id, plus `expires_in`. Never persisted.
- *(Builder-check call)* Unlocks are **per client, not per device**: each
  successful unlock mints its own token, a device may hold several (two
  browser tabs, say), and each has its own idle timer. `/api/terminal/lock`
  revokes only the token it is called with. Device-level events (Forget,
  Rotate, password change, lockout) revoke every token of that device. A
  socket is closed when the token it was ticketed with ends.
- The token expires after **10 minutes without terminal activity from that
  device** (activity = a ticket issued, a voice clip accepted, or input over
  a socket attached with that token). It is also revoked by: Forget or
  Rotate of the device, a password change/clear, `serve` restart, and an
  explicit `POST /api/terminal/lock` (clients call it on background/hide,
  best effort).
- An open socket whose device's unlock expires or is revoked is closed with
  a distinct close code, and the window shows "Locked" with an unlock
  prompt, not "session ended" and not the 1013 Reattach state. The session
  itself keeps running.
- The client sends the token as a header (`X-Eyeball-Terminal-Unlock`) on
  the gated routes.

### What is gated (remote owner devices)

Require a valid unlock token for the calling device:

- create a session, close a session (×), issue a ticket,
- voice into a session,
- any other route a remote device can use to write into or attach to a
  session, including handoff tabs' input (they attach via tickets).

**Device-creating actions** (owner's decision, after the builder check
showed a locked-out device could otherwise pair a fresh device and get five
more tries): from remote devices, these also require a current unlock and
are refused to a locked-out device:

- Connect phone (minting a pairing code, and the token in its response),
- Allow on a pending device,
- Rotate of any token kind.

Forget and Deny stay ungated: they only remove access. Loopback is
unaffected. The dashboard's Connect phone and Devices panel show the same
unlock prompt as the Terminal window when needed.

Not gated: listing sessions (names/state only), reading spoken replies
(`GET .../replies/{id}`, the phone's catch-up screen), and the routes
Claude itself calls from inside a session (replies, notices, handoffs,
authenticated by the session's reply token from loopback).

Tester and probe tokens stay refused from the terminal entirely, as today.

### With no password set

With `--terminal` on and no password file, every gated route refuses remote
devices with 403 and a message: "Set a terminal password on the host with
`eyeball terminal-password` to use the terminal remotely." Loopback works as
today. `serve`'s startup warning on a non-loopback bind says whether a
terminal password is set.

### Brute-force limits

- Per device: 5 wrong passwords lock that device out of unlocking. The
  lockout clears only from **loopback** or from **another device that is
  currently unlocked** (Devices panel action). A locked-out device cannot
  clear itself.
- Global, across all devices and servers on the host: more than 20 wrong
  passwords in an hour refuses remote unlocks for the rest of that hour.
  The counter, and each device's lockout, are shared by every server on
  the host and survive restarts: kept in a 0600 file next to the password
  file (format and locking are the builder's call). Lockouts are keyed by
  device id, which is per server.
- Compare hashes in constant time. Wrong attempts are logged with the
  device name; the owner gets a Buzz on a device lockout if Buzz is on.

### Browser

- The Terminal window starts locked for remote viewers: a password field
  and Unlock button inside the window.
- The unlock token lives in JS memory only (not localStorage, not a
  cookie), so a reload locks. When the page is hidden for more than a short
  grace (builder's call, ≤ 1 minute) the client drops the token and calls
  `/api/terminal/lock`.
- On loopback the window looks and behaves exactly as today.

### Phone app

The app has no terminal view today; its only gated use is voice
(`sendVoiceClip`, from `ClaudeVoiceCard` on the Inbox, which lists sessions
from every server). This work gates voice; it does not add a phone
terminal view. *(Builder-check finding.)*

- New dependency `expo-local-authentication`. Requires a new EAS build.
- **Locks on background:** on `AppState` becoming `background` (not
  `inactive`, and ignored while the biometric prompt itself is up: iOS Face
  ID sends the app to `inactive` and Android reports `background` during
  system dialogs, as `useVoiceMessage.ts` already notes), the app drops
  every unlock token and any typed password, and calls `/api/terminal/lock`
  best effort. The voice card shows as locked.
- **Unlock prompt** on the voice card, shown when the user records while
  locked:

  ```
  ┌──────────────────────────────┐
  │  🔒 Terminal locked            │
  │   [ Unlock with fingerprint ]  │
  │   Password  [••••••••      ]   │
  │   ☑ Remember on this phone     │
  │                [ Unlock ]      │
  └──────────────────────────────┘
  ```

  The biometric (or device passcode fallback) prompt comes first; the
  password field is usable only after it succeeds.
- **Remember on this phone:** stores the terminal password in
  `expo-secure-store` with `requireAuthentication: true`, keyed by host so
  all repo tabs on that host share it. Next time: biometric → read → POST
  unlock automatically. Unticking deletes it. If the server rejects a
  remembered password (changed on the host), delete it and show the field.
- *(Builder-check call)* One unlock covers every server on the same host:
  after the biometric check the app sends the password (typed, or read
  from the store) to each of that host's servers it talks to, and keeps a
  typed password in memory only until the app goes to the background.
- A phone with no biometrics enrolled falls back to the device passcode.
  *(Builder-check call)* A phone with **no screen lock at all** cannot
  unlock the terminal: the card says to set a screen lock. The biometric
  gate is the point of the phone design, and a phone with no lock offers
  no gate.

### Docs and tests

- Update `docs/terminal.md`, `docs/remote-access.md` ("With the terminal
  on"), `docs/security.md`, `docs/mobile-app.md`, and the README feature
  list; sync `FILETREE.md`.
- Server tests for every gated route (remote without/with/expired/revoked
  token, loopback untouched, no-password-set refusal, lockout and who can
  clear it, password change revokes unlocks). Web and mobile unit tests for
  lock-on-hide/background and the remember flow.
- Eyeball tasks for the human-visible parts (browser lock prompt, phone
  biometric unlock, background lock, remember flow, locked socket state).

## Left to the builder

- Exact scrypt parameters, file format, and how servers notice a change.
- Close code number and copy for the locked state.
- Hidden-page grace in the browser (≤ 1 minute).
- Where the global failure counter lives.
- Component structure in web and mobile.
