# Several repos in the app, and a buzz when Claude answers

Date: 2026-10-16. Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The app's Terminal screen was removed on 2026-10-17, so it no longer opens from a chip or a permission item; permission rows in Catch up are not tappable.

## Why

The owner gives Claude a task from the phone, pockets the phone and goes
about their day — possibly with tasks running in several repos at once,
each repo with its own eyeball server. When Claude finishes, or stops to
ask permission, the phone should buzz and say **which repo** it was, so
they know without opening anything and without anything playing aloud in a
meeting or on a bus. Later they pick the phone up, see everything waiting
grouped by repo, decide which repo comes first, and listen to the reply
then or later.

Today the app knows one server, hears a reply only while that server's
Terminal screen is open, keeps only a transient "reply ready ▶" chip for
the latest reply, and goes silent in the background.

## Goals

- The app holds several eyeball servers, one tab per repo, added by
  scanning a QR code from the dashboard and removed by hand when the
  testing job is done.
- Tabs that are not on screen keep polling while the app is open and show
  a badge.
- A push notification, while the app is in the background, when a Claude
  session in any connected repo (1) finishes a reply or (2) is waiting on a
  permission prompt. The text is only **"Reply from <repo>"** or
  **"Permission asked from <repo>"**.
- A catch-up screen listing everything waiting, grouped by repo, where a
  reply can be played now or left for later.

## Non-goals

- Answering a permission prompt from the phone. The phone tells you it is
  waiting; you answer in the terminal (desktop, or the app's Terminal
  screen, which stays view-only in this work).
- Notifications for new eyeball tasks, or for Claude's "waiting for your
  input" reminder (`idle_prompt`).
- Notifications for Claude sessions run outside eyeball's own terminal
  sessions: only those get the reply env vars the hooks need.
- Keeping replies forever.

## Anti-goals

- Anything played aloud while the app is in the background or the phone
  is pocketed. Notification taps open the app; they never autoplay.
- Reply text, tool names or commands leaving the owner's server through
  Expo, Apple or Google. A push carries only the event kind and the repo
  name (plus an opaque server key, below).
- A deep link that silently adds a server: anything that adds a server
  goes through a confirmation the owner taps.

## Constraints and facts the design rests on

- Connection today: `{host, port, token, secure?}` in SecureStore under
  `eyeball.connection` (`mobile/src/connection.ts`). Per-server prefs
  (role pick, tier, speaker) are already keyed by `pickKey(conn)`, a hash
  of host:port (`mobile/src/roles.ts`).
- One `QueueProvider` drives everything from a single `conn`, polling
  `GET /api/tasks` and `GET /api/terminal/sessions` every 5 s, only in the
  foreground.
- The app's `eyeball` URL scheme is declared in `app.json` but nothing
  handles incoming links yet.
- Replies: the Stop hook runs `eyeball reply` (async), which posts
  `last_assistant_message` with the per-session `EYEBALL_REPLY_TOKEN` to
  `POST /api/terminal/sessions/{id}/replies`; the server keeps the last 20
  per session **in memory** and tells passive socket viewers. Fetching a
  reply is owner-only (`may_hear_replies`).
- There is no project name anywhere in the API; the app knows a server only
  by host:port.
- Claude Code's **Notification** hook receives `message`, `title`,
  `notification_type`; a hooks `matcher` of `"permission_prompt"` limits it
  to permission prompts. That event fires only after the prompt has waited
  ~6 s, so approving at the desk in time does not buzz the phone.
  No hook fires when a prompt is answered (a manual deny produces nothing).
- iOS suspends background JS, so a buzz has to be a real push: the server
  sends it through Expo's push service. This needs outbound internet from
  the server, the `expo-notifications` module (a **new native build**), and
  push credentials in EAS (an APNs key for iOS, an FCM V1 key for Android)
  — a one-time setup step for the owner.
- Tokens: the owner token is `.eyeball/remote_token`; tester and probe
  tokens exist and must not gain anything here.

## The design

Two parts, one design, built in order, each shipped as its own EAS build
(owner's decision). The app has no over-the-air updates today, so **A's
build adds `expo-updates`** with an update channel and `runtimeVersion`;
from then on JS-only changes (including the keep-awake fix already on
main) reach the phone with `eas update`. **B** still needs one more build,
because `expo-notifications` is native. The owner sets up the update
channel in EAS during A, and push credentials during B.

### Part A — several repos, one tab each

**Server**

- `GET /api/config` also returns `server_id`: a random id generated once
  into `.eyeball/server_id`. It is the app's identity for a server, so the
  same repo added under two names (LAN address and tailnet name) is one
  tab, one push registration and one buzz. Adding a server whose id is
  already known updates that entry's host, port and token instead of
  adding a tab. Per-server prefs move from `pickKey` keys to `server_id`
  keys on migration.
- `GET /api/config` also returns `project`: the repo directory's name
  (owner's call: the folder name is what they recognise; overridable by a
  `"project"` key in `.eyeball/config.json`).
- Dashboard: a **Connect phone** button (owner only) opens a dialog with a
  QR code for
  `eyeball://connect?host=<host>&port=<port>&secure=<0|1>&token=<owner token>`
  and the same values in text for typing by hand. The host is prefilled
  with the name the phone should use, in this order: the host the
  dashboard was opened on if it is not loopback; else the name on the
  server's TLS certificate in `.eyeball/` (the tailnet name); else the
  machine's hostname. The field is editable and the QR follows it.
  QR rendering is a small client-side library in `web/` (builder's pick).

**App**

- Connections become a list in SecureStore (`eyeball.connections`), each
  entry keyed by `server_id`. On first launch the old `eyeball.connection`
  becomes the first entry and the old key is deleted.
- `eyeball://connect?...` opens a confirmation: "Add **<project>** at
  <host>:<port>?" — fetched live from `/api/config` with the token, so a
  bad token or unreachable host fails here, not later. Confirm adds it (or
  updates the entry with the same `server_id`) and opens its tab.
  The camera app scanning the QR is what opens the link; the app needs no
  camera feature. The existing manual form stays, now adding a server.
- A tab row across the top of the queue screen, one tab per server,
  labelled with its `project`. The selected tab drives the existing queue,
  check and Terminal screens exactly as today's single connection does.
- Every tab polls while the app is in the foreground (as today, 5 s) and
  shows a badge: pending checks now; in part B also unheard replies and
  open permission requests.
- A server that does not answer shows its tab as **offline** (dimmed, no
  badge); it is never removed automatically. A 401 shows "token rejected"
  on that tab only.
- **Remove**: long-press a tab → "Remove <project>". It forgets the
  connection and its prefs, and in part B first tells the
  server to forget this phone's push token (best effort). Removing the
  last server returns to the connect screen.

### Part B — the inbox and the buzz

**Server**

- An **inbox** in sqlite (replies currently live in memory and die with the
  server; this makes "listen later" survive a restart). One row per item:
  id, kind (`reply` | `permission`), terminal session id, created_at, the
  reply markdown and segments (reply) or the hook's `message` (permission),
  and when it was dismissed. Capped at the latest 20 undismissed replies
  per repo; older ones are dropped.
- Replies arriving through the existing route are written to the inbox as
  well as handed to the live socket as today.
- A new `eyeball notify` CLI command, installed by `eyeball init` like the
  reply hook: a Notification hook with `"matcher": "permission_prompt"`,
  `"async": true`. It posts the hook's `message` with the session's reply
  token to a new `POST /api/terminal/sessions/{id}/notices`. Same rules as
  `eyeball reply`: silent no-op without the env vars, always exits 0.
- A permission item is closed automatically when that session's next reply
  arrives or a newer permission item replaces it, and can be dismissed by
  hand. (No hook says a prompt was answered, so a prompt approved on the
  desktop may stay listed until Claude's turn ends — accepted.)
- Owner-only routes: list the inbox, dismiss an item, fetch a reply (the
  existing fetch route reads from the inbox so old replies still play), and
  register / unregister a push token.
- **Buzz switch** (owner's decision): the dashboard has a switch, e.g.
  "Buzz my phone", stored in `.eyeball/` so it survives a restart. While it
  is off — the owner is at the desk — no push is sent, and new replies and
  permission requests are not added to the inbox (they are being watched
  live; the Terminal screen's chip still works as today). On by default.
- **Push**: while the buzz switch is on, each new inbox item sends one Expo push per
  registered token: title "Reply from <project>" or "Permission asked from
  <project>", no body text, data `{server: <server_id>, kind}`. Failures are
  logged and never block the reply route. Tokens Expo reports as
  unregistered are dropped.

**App**

- `expo-notifications`: on each owner-role server, register this phone's
  Expo push token after asking for notification permission once.
  Tester/probe tokens never register.
- A **catch-up** screen, reached from an icon in the tab row carrying the
  total count, showing every waiting item grouped by repo; within a repo,
  open permission requests first, then replies newest first. Each reply
  shows its age and first line; tapping plays it with the existing reply
  player (code-block stops, Copy, Continue). Each item can be dismissed.
  A reply that has been played to the end is dismissed.
  Tapping a permission item opens that repo's Terminal on that session.
- Tapping a notification opens the catch-up screen with that repo's group
  in view. Nothing plays until the owner taps.
- The Terminal screen's "reply ready ▶" chip keeps working as today; a
  reply heard there is dismissed in the inbox too.
- In the foreground, no system notification is shown; badges update.

## Left to the builder

- Tab row look and how it scrolls with many repos; the catch-up screen's
  layout; the QR library; sqlite schema details; how the reply player is
  shared between the Terminal sheet and the catch-up screen.
- Whether a permission notice also reaches the live Terminal socket.
- Exact polling of inbox counts (piggy-backing on the 5 s poll is fine).

## Calls made without the owner (check these)

- The buzz switch is per server (one per repo dashboard), on by default,
  and when off the inbox skips new items as well as the push.
- A stable `server_id` in `.eyeball/` identifies a server, not host:port.
- Repo name = the folder name, overridable in `.eyeball/config.json`.
- QR host prefill order (dashboard host → TLS cert name → hostname).
- Deep links always confirm before adding a server.
- 20 waiting replies per repo; permission items close on the session's
  next reply.
- Permission requests sort above replies inside a repo.
- Playing a reply to the end dismisses it.
- `idle_prompt` is not notified.
