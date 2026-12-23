# Mobile app

`mobile/` is an Expo app for working with your eyeball servers from a
phone. It lists the checks awaiting review (pending and screened), opens one
to read what to check, and passes or fails it with a note. A fail needs a
note, the same rule as on the dashboard. With the owner token it also shows
your services and gives you shells on the dev box. Back to the
[README](../README.md).

Version 1.0.0 is a new layout and needs a fresh install from the new build.
An over-the-air update can't carry an older install across; see
[New builds](#new-builds).

For voice messages to Claude, spoken replies and push notifications, see
[Phone and Claude](phone-and-claude.md).

## Contents

- [Connecting](#connecting)
  - [Serve on a reachable address](#serve-on-a-reachable-address)
  - [Scan the QR code](#scan-the-qr-code)
  - [One code for every repo on the host](#one-code-for-every-repo-on-the-host)
  - [Enter it by hand](#enter-it-by-hand)
  - [After rotating the token](#after-rotating-the-token)
  - [Addresses and encryption](#addresses-and-encryption)
  - [https servers](#https-servers)
- [Using the app](#using-the-app)
  - [Home](#home)
  - [The server screen](#the-server-screen)
  - [Services](#services)
  - [Shells](#shells)
  - [Tablets](#tablets)
  - [The tester token](#the-tester-token)
- [Unlocking the terminal](#unlocking-the-terminal)
- [Building and updating](#building-and-updating)
  - [Over-the-air updates](#over-the-air-updates)
  - [New builds](#new-builds)
  - [Development](#development)

## Connecting

### Serve on a reachable address

The simplest way is `eyeball setup`: say yes when it asks about
[your phone](installing.md#your-phone-and-other-computers). It uses Tailscale,
so the phone needs Tailscale too, signed in to the same account.

You can also turn on **Reach from other devices** yourself, in the Settings of
[the repo manager](manager.md#turn-it-on). Or, without the manager, start
`serve` so that Tailscale devices reach it, which turns on the token (see
[Remote access](remote-access.md)):

```bash
eyeball serve --host tailscale
```

The app connects to each repo, not to the manager.

### Scan the QR code

The dashboard's **Connect phone** button shows a QR code. Open it with the
phone camera, and the app asks you to confirm before adding the server. The
phone is [approved automatically](remote-access.md#who-never-needs-approval).
The button needs a non-loopback `--host`; otherwise it says so.

### One code for every repo on the host

From version 1.1.0 of the app, one scan of **Connect phone** on
[the repo manager's page](manager.md#connect-a-phone) connects the whole
computer. With an older app or without the manager, add every running server in
one scan: on the dev box, tick **All repos on this host** in a dashboard's Connect phone, or
run `eyeball pair-all`. A repo you add later needs a new scan. The link looks
like this:

```
eyeball://connect?host=<host>&all=<base64url JSON>
```

The JSON is a list of `{repo, port, secure, token, pair}`, one per repo, for
example `repo_a` on 7317 and `repo_b` on 7318. The app asks once for
all of them, adds a server for each, and then shows a summary of what was
added and what was skipped. Each `pair` code is one-time and lasts ten
minutes. Repos that can't be paired (listening on this machine only, device
approval off, not answering) are listed as skipped instead. See
[Remote access](remote-access.md#pairing-every-repo-on-this-host) for the
catch with tunnels.

### Enter it by hand

In the app, tap **+ Add server** on Home and enter the dev box's address, the port (7317 unless
`serve` [moved to another one](serving.md#when-a-port-is-busy)), and the
owner token from `~/.config/eyeball/remote_token` on the dev box. The same
token is good for every repo there. A server added this way waits until you
[allow the phone](remote-access.md#a-new-device), for each repo you add.

### After rotating the token

[Rotating the owner token](remote-access.md#rotating-the-token) disconnects
the app from every repo on that machine. Scan the code from Connect phone
again. Upgrading Eyeball on the dev box does not: the app keeps the token it
has until you rotate.

### Addresses and encryption

By default the app talks plain HTTP. Over Tailscale that is fine, because
Tailscale encrypts everything. On another network the token travels
unencrypted, so use one you trust.

Any address works on iOS: an IP, a `.local` name, or a tailnet name such as
`my-box.example.ts.net`. Builds before 2026-10-13 accepted only an IP or a
`.local` name on the LAN.

### https servers

For a server in [TLS mode](tls.md), type `https://<name>` in Host, for
example `https://my-box.example.ts.net`. With no scheme, the app tries
https first.

The app needs its update before TLS is switched on: a build without it
can't connect to an https server. After switching TLS on, re-enter the host
as `https://<name>`, because a saved connection keeps dialing http.

## Using the app

### Home

Home is the first screen: one card per server you have added, with the
repo's name and a status line such as `online · 2 pending · 1 to catch up ·
Claude`. The other states are `offline` (the server is stopped), `token
rejected`, `waiting for approval` and `not allowed`. A card is polled in the
background while the app is open, so one you aren't looking at still
updates. Tap a card to open the server. Long-press it to remove it. **+ Add
server** opens Connect.

The **Catch up** row above the cards opens what you missed across every
server; see [The catch-up screen](phone-and-claude.md#the-catch-up-screen).

### The server screen

A server opens full screen with tabs along the bottom. Which tabs you get
depends on the token:

| Token | Tabs |
|-------|------|
| Owner | Queue, Room, Devices, Files, Services, Shells |
| Tester or probe | Queue, Room |

Room and Devices carry a badge for unread messages and phones waiting for
approval. A tab a token may not have is hidden, and opening it by a link goes
to Queue instead.

The queue is grouped the same way as on the dashboard; see
[The grouped queue](tiers-roles-duties.md#the-grouped-queue). The
[Files](files.md#on-the-phone) tab shows the repo's file tree.

### Services

The Services tab lists the services the repo declares in
`.eyeball/services.json`, each with its state and port. **Start** and
**Stop** ask for the [terminal unlock](#unlocking-the-terminal) on a server
with a terminal password. Tap a row to read its log, which refreshes while
it is open.

### Shells

The Shells tab is a terminal on the dev box, a real shell session as in the
dashboard's [terminal](terminal.md), and it needs `eyeball serve --terminal`,
or **Terminal** turned on in the repo manager's Settings. It sits behind the
[terminal unlock](#unlocking-the-terminal).

- **Carousel.** One shell fills the screen. **Prev** and **Next** move
  between shells (on the last one, **+** opens a new one) and **×** closes the one in front
  (the app asks first, because whatever runs in it ends).
- **Key bar.** Above the on-screen keyboard, one row: **Esc**, **Tab**,
  **Ctrl**, then the four arrows. Ctrl is one-shot: tap it, then the next
  key typed is sent as Ctrl plus that key, so Ctrl then `c` interrupts.
- **Hardware keyboards.** A keyboard attached to the phone or tablet types
  into the shell directly, Esc included, on iOS and on Android.
- **Offline terminal.** The terminal page ships inside the app, so nothing
  loads from the internet.
- **Claude button.** A round button on the right edge talks to Claude in
  that shell, with the [voice messages](phone-and-claude.md#talking-to-claude)
  described elsewhere:
  - at an idle prompt it starts Claude: a tap types `claude --continue` and
    Enter;
  - with Claude in front it is a red microphone;
  - otherwise it is greyed, and tapping it says why: the shell has ended,
    Claude is suspended (type `fg`), a command Claude handed over is
    running, or another program is running.
- **Locking.** Going to the background locks the terminal. The shell shows
  *Locked*, and a tap asks for the unlock again. The shell is still there
  when you are back.

### Tablets

On a tablet (window 768pt or wider), the queue and the check sit side by
side, and giving a verdict moves on to the next check. Shells and Services
fill the width, and the shell's text is a little larger. Tablets rotate
freely and phones stay in portrait. In landscape the key bar is still one
row and the Claude button stays on the right edge.

Tablet support needs a new EAS build (`supportsTablet`,
`expo-screen-orientation`). An over-the-air update can't deliver it.

### The tester token

The [tester token](sharing.md#the-tester-token) works in the app too, with
a *tester* pill in the header.

## Unlocking the terminal

Voice messages, Shells and the Start and Stop buttons of Services all reach
a terminal session, so on a server with a
[terminal password](terminal.md#setting-the-password) the app asks for it
before any of them. The password is asked once per host, after a
pair-all scan too, and when a server needs it.

- The phone asks for a fingerprint, face or the phone's passcode first.
  The password field works only after that succeeds.
- A phone with no screen lock cannot unlock. The app asks you to set one.
- **Remember on this phone** keeps the password in the phone's secure
  store, readable only after a biometric check. Unticking it deletes it.
  If the host's password has changed, the app drops the saved one and
  shows the field.
- One unlock covers every server on the same host.
- The app locks when it goes to the background.
- A shell that was open stays open; unlocking reattaches it.

This needs a new EAS build, because it adds a native module
(`expo-local-authentication`). An over-the-air update can't deliver it.

## Building and updating

### Over-the-air updates

JavaScript-only changes ship over the air. From `mobile/`:

```bash
eas update --channel preview
```

That needs a build that includes `expo-updates`. Builds made before it need
one more `eas build` first.

### New builds

Native changes need a new build, and 1.0.0 is one: install it fresh rather
than updating over an older version. Builds go through EAS with internal
distribution: an ad-hoc build for registered iPhones and an APK for
Android.

```bash
npx eas-cli@latest build --profile preview
```

Features that need a native build: the 1.0 shells (`react-native-webview`),
tablet support, spoken replies
(`expo-speech`, `expo-clipboard`), push notifications
(`expo-notifications`) and the terminal unlock
(`expo-local-authentication`). See [Phone and Claude](phone-and-claude.md).

### Development

Inside `mobile/`:

```bash
npm test
npm run typecheck
```
