# Who's at the door, what testers see, and a room to talk in

Date: 2026-10-17. Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The app is 0.4.0.
> - Share buttons sit on tier/who groups and on single tasks; page groups are gone (2026-10-18 repo-shaped queue).
> - Room voice notes are capped at 4 MiB.

## Why

The owner hands tokens to testers, and a token can leak. Today a valid
token is the whole key: anyone holding it is in, silently, on any device,
and the owner finds out only by luck. The owner wants to **know when
someone connects**, decide on the spot whether that is someone they
expect, and if not, **rotate the token and throw them out** from the
dashboard.

Once testers are in, the owner wants two more things. First, **a room** to
talk with them in: tell them what to test, send login credentials, and hear
what they noticed outside their tasks. A voice note they recognise doubles
as a human identity check. Second, **control over what testers see**:
tasks start hidden from the tester token and are handed out deliberately.

## Goals

1. **Devices.** The first time a new device uses any token from outside
   the machine, it waits until the owner allows it from the dashboard.
   Allowed devices are remembered and need no second approval. The owner
   can see every device, forget one (it is kicked out at once), and
   rotate a token (everyone on the old token is kicked out).
2. **Sharing.** The tester token sees only the tasks the owner shared. A
   Share button is on each role group, each role-and-page group and each
   single task. The owner token is never filtered: it mirrors the local
   dashboard.
3. **The room.** Each repo's dashboard and app have one chat room where
   the owner and the testers send typed messages and recorded voice notes.

Built in this order, as three parts, because the room and sharing both
lean on knowing which device is which.

## Non-goals

- Live push-to-talk. That comes later, on top of the room.
- More than one room per repo, private messages, or threads.
- Recognising a device by what it says about itself. Device details
  (browser, phone model, IP) are shown to the owner as hints only; the
  device secret is what identifies it.
- Changing how loopback works: a request from this machine is still the
  owner and is never asked for approval.
- Accounts, user names or passwords. Tokens and devices remain the model.

## Anti-goals

- **A stolen token alone gets in.** After part 1, a token without an
  approved device key reaches only the "waiting for approval" screen.
- **Approval happens without the owner.** No device is ever let in
  automatically, by timeout or otherwise, except the owner's own phone
  scanning the dashboard's QR code (below), which is the owner acting.
- **Room content leaves the server.** Messages and voice notes stay on
  the owner's machine. A buzz carries only "Message from <repo>", never
  text, as with replies.
- **Credentials in plain view.** A message marked secret is never shown
  until tapped and never appears in a buzz or a preview line.
- **The owner token gets less.** Nothing here hides anything from the
  owner token.

## Constraints and facts the design rests on

- Auth lives in `src/eyeball/remoteauth.py`: raw-ASGI
  `RemoteAuthMiddleware` in front of http and websocket scopes. Loopback
  clients (`127.0.0.1`, `::1`) are the owner with no token. Remote clients
  present the token as the `eyeball_remote` cookie (the browser after
  `/login`, the app by hand-setting the `Cookie` header). Tokens are
  compared in bytes with `compare_digest`.
- Three tokens: owner (`.eyeball/remote_token`), tester
  (`.eyeball/tester_token`, with `--tester`), probe
  (`.eyeball/probe_token`, with `--probe`). Tester and probe are both
  `RESTRICTED` and held to the deny-by-default `tester_may` allowlist.
  Every route must be classified in `tests/test_tester_access.py`.
- A tunnel that forwards from this machine (for example a reverse proxy on
  localhost) arrives as loopback and so as the owner. This is how it is
  today and this design does not change it; the README should say so next
  to the device section.
- The dashboard hears live changes through `GET /api/events` (SSE). The
  terminal is a websocket. Both are long-lived, so kicking a device means
  closing its open streams as well as refusing its next request.
- Tokens are read at `eyeball serve` start-up and passed into the
  middleware. Rotation from the dashboard means the middleware's tokens
  must be replaceable while the server runs.
- The app (0.3.0, `expo-updates` on channel `preview`) can take JS-only
  changes over the air. Phones still on 0.1.0 have no updates and will
  sit at the waiting screen until they get the new app.
- The phone QR link is `eyeball://connect?host&port&secure&token` from
  `GET /api/phone-link` (owner only).
- sqlite is at schema v8. Each part that needs storage adds a migration.
- The push path already exists: `Pusher.notify(kind)` sends one Expo push
  per registered owner phone, with title only.

## Part 1: devices, rotate, kick

**How a device is recognised**

- When a remote request carries a valid token but no device key the
  server knows, the server mints a device: a random secret, of which it
  keeps only a hash; the token kind; the user agent; the IP; and the time
  it was first seen. The device starts **pending**. The client keeps the
  secret: the browser in an `eyeball_device` cookie (HttpOnly,
  SameSite=Lax), the app in SecureStore per server, sent as an extra
  cookie in its hand-set `Cookie` header.
- A pending device gets only a "waiting for approval" response: a small
  page in the browser that rechecks every few seconds, and a distinct
  JSON refusal the app recognises and shows as "Waiting for the owner to
  let this phone in". Nothing else is reachable.
- An **allowed** device with its matching token gets in exactly as today.
  A device secret with the wrong token kind (an allowed tester device now
  presenting the owner token, say) is a new device and waits again.
- A **denied** device is refused with a plain "not allowed" and is not
  asked about again. If the same browser tries again, it is the same
  device.
- Loopback requests are never asked and never minted.

**What the owner sees**

- When a device appears, every open owner dashboard (local and remote
  owner devices) shows a prompt that stays until answered: "A new device
  wants in with the **tester** token: iPhone, Safari, from 192.168.1.40,
  just now." It has a name field, prefilled from the user agent (for
  example "iPhone Safari"), and **Allow** and **Deny** buttons. If
  several are waiting, each has its own prompt.
- The owner's phone hears it too: a buzz, "Device waiting at <repo>".
  Tapping it opens that repo's devices screen in the app.
- **Approving from the phone** (owner's decision): once the owner's phone
  is itself an allowed owner device, the app can do what the dashboard
  does: the same Allow / Deny prompt with a name field, and a Devices
  screen per server with the list, Forget and Rotate. Tester and probe
  devices never see any of it.
- A **Devices** panel lists every device: name, token kind, state, last
  seen, first IP and last IP. Each allowed device has **Forget**. Each
  denied one has **Forget** (so it may ask again).
- A remembered device that comes back after being quiet for ten minutes
  or more shows a small passing notice: "Marco's iPhone connected
  (tester)". This is the "someone connected" signal for known devices.
- **Rotate** per token kind, in the Devices panel: confirms first, writes
  a new token to the file, swaps it into the running server, forgets
  every device on that token kind and closes their open streams. The
  dashboard then shows the new token and login link to pass on. Rotating
  the owner token also breaks the owner's phone connections; the panel
  says so and offers the Connect phone QR code next.

**Kicking**

- Forget and Rotate close that device's open SSE streams and terminal
  websockets at once, and its next request gets the waiting or refused
  response. It must not keep receiving events it had already subscribed
  to.

**The owner's phone**

- Scanning the dashboard's Connect phone QR code approves the phone with
  no prompt. The QR link carries a one-time pairing code, valid for ten
  minutes, that the app presents on its first request; the server then
  marks that new device allowed and names it after the phone. Typing the
  token into the app by hand goes through the normal prompt.

**The preview server**

- The preview server on `--preview-port` holds the same line: it lets in
  only allowed devices (the `eyeball_device` cookie is per host, so it
  reaches both ports), never mints devices itself, and honours Forget and
  Rotate exactly as the dashboard does. Otherwise a stolen token could
  still read previews.

**Push tokens belong to a device**

- A push token registered from an owner device is tied to that device.
  Forgetting the device, or rotating the owner token, drops its push
  tokens, so a forgotten phone stops buzzing.

**On the day this ships**

- No migration and no grace period (owner's decision: no remote device
  has connected yet). Every remote device, the owner's phone included,
  goes through approval from the first request; the owner's phone is
  approved by scanning the QR code at the desk.

**Who may manage devices**

- The owner role only (loopback and allowed owner devices). Tester and
  probe tokens reach none of it, and all new routes are classified as
  refused in `tests/test_tester_access.py`.

## Part 2: sharing tasks with testers

- A task gains a shared state, off by default. The **tester and probe**
  tokens see only shared tasks, everywhere a task can show: the task
  list, the event stream, previews, verdicts, screener progress and the
  app. An unshared task does not exist for them; asking for it by id
  answers as if it did not exist.
- The owner token, local or remote, sees everything, as today.
- **Share** buttons, owner only:
  - on each role group in the queue, sharing every task now in it;
  - on each role-and-page group, sharing every task now in that page
    group;
  - on each single task.
  Each has an **Unshare** counterpart. A group's button shows whether all,
  some or none of its tasks are shared.
- What a group shares is what the owner sees in it at that moment,
  including role-less tasks shown there. Tasks filed later into a shared
  group start hidden until shared.
- Reopening, editing or republishing a task keeps its shared state.
- Existing tasks start **unshared** when this ships, so a tester who
  could see tasks before sees none until the owner shares them.

## Part 3: the room

**People only**

- The room is between people. Claude's replies and voice dictation stay
  owner-only as today; the old "room" comments on `may_use_voice` and
  `may_hear_replies` in `remoteauth.py` are not this room and should be
  updated so they don't mislead.

**Who is in it**

- One room per repo server. Members: the owner (loopback dashboard and
  allowed owner devices, shown as "You" on owner screens and "Owner" on
  everyone else's) and every allowed tester and probe device, each shown
  by the name it was given at approval.
- Forgetting a device removes it from the room; its past messages stay,
  labelled with its name.

**What can be sent**

- Typed messages, up to 4,000 characters, plain text with links
  clickable.
- Voice notes recorded in the dashboard (browser microphone) or the app
  (`expo-audio`, already in the app), up to two minutes, played back in
  place.
- Any message or voice note can be marked **secret**: it shows blurred
  ("Secret, tap to show") until tapped, and is never used as a preview
  line or in a notification.
- Any message or voice note, secret or not, can be **deleted for
  everyone** by its sender device or by the owner. Deleting removes the
  text or audio from the server.
- The owner can clear the whole room.

**Where it shows**

- In the dashboard: a Room window in the existing dock, with an unread
  count on its dock button. In the app: a Room button in each server's
  tab, opening that server's room, with an unread badge.
- New messages arrive live through the existing event stream.

**Notifications**

- A message or voice note from someone else buzzes the owner's phone:
  "Message from <repo>", nothing more, through the existing push path and
  the same Buzz switch.
- Room messages are buzz-only: they do not go into the phone's catch-up
  inbox; the Room screen and its badge are where they wait.
- Testers get unread badges while their app or dashboard is open. They
  are not registered for pushes in this work.

**Access**

- Room routes are open to owner, tester and probe roles, and only to
  allowed devices (part 1). They are added to the tester allowlist
  explicitly and classified in `tests/test_tester_access.py`.
- Voice notes are stored as files under `.eyeball/`, served only through
  the room routes, never as static files.

## Left to the builder

- Storage shape of devices, shares and room messages; the migrations.
- How rotation swaps tokens in the running middleware, and how open
  streams are tracked per device so they can be closed.
- The waiting page's look, the Devices panel and Room window layouts, and
  the app's waiting and Room screens.
- The audio format for voice notes, as long as both the browser and the
  app can record and play it.
- How unread counts are tracked per device.

## Calls made without the owner (check these)

- Devices waiting and approval in the app open from the buzz into that
  repo's devices screen.
- Device approval covers all three tokens, owner included; loopback is
  never asked.
- A device presenting a different token kind is a new device.
- Denied devices stay denied until forgotten.
- A device waiting buzzes the owner's phone.
- A remembered device's return is announced after ten quiet minutes.
- Rotate forgets every device on that token kind.
- The dashboard QR code approves the owner's phone with no prompt; a
  hand-typed token goes through the prompt.
- The probe token is filtered by sharing just like the tester token.
- Existing tasks start unshared.
- Sharing a role group includes the role-less tasks shown in it.
- Room members are the owner plus tester and probe devices; only the
  owner's phone buzzes for room messages.
- The room is people-only; testers do not get Claude's replies or dictation.
- Any message can be deleted for everyone by its sender or the owner.
- Room messages are buzz-only, not in the catch-up inbox.
- The preview server enforces devices too and never mints them.
- Forgetting a device drops its push tokens.
- Limits: 4,000 characters per message, two minutes per voice note.
- Secret messages can be deleted for everyone by sender or owner; the
  owner can clear the room.
