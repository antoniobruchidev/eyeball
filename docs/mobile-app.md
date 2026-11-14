# Mobile app

`mobile/` is a small Expo app for clearing the queue from a phone. It lists
the checks awaiting review (pending and screened), opens one to read what to
check, and passes or fails it with a note. A fail needs a note, the same
rule as on the dashboard. Back to the [README](../README.md).

For voice messages to Claude, spoken replies and push notifications, see
[Phone and Claude](phone-and-claude.md).

## Contents

- [Connecting](#connecting)
  - [Serve on a reachable address](#serve-on-a-reachable-address)
  - [Scan the QR code](#scan-the-qr-code)
  - [One code for every repo on the host](#one-code-for-every-repo-on-the-host)
  - [Enter it by hand](#enter-it-by-hand)
  - [Addresses and encryption](#addresses-and-encryption)
  - [https servers](#https-servers)
- [Using the app](#using-the-app)
  - [Repo tabs](#repo-tabs)
  - [Tablets](#tablets)
  - [The tester token](#the-tester-token)
- [Unlocking the terminal](#unlocking-the-terminal)
- [Building and updating](#building-and-updating)
  - [Over-the-air updates](#over-the-air-updates)
  - [New builds](#new-builds)
  - [Development](#development)

## Connecting

### Serve on a reachable address

Start `serve` on a non-loopback host, which turns on the token (see
[Remote access](remote-access.md)):

```bash
eyeball serve --host 0.0.0.0
```

### Scan the QR code

The dashboard's **Connect phone** button shows a QR code. Open it with the
phone camera, and the app asks you to confirm before adding the server. The
phone is [approved automatically](remote-access.md#who-never-needs-approval).
The button needs a non-loopback `--host`; otherwise it says so.

### One code for every repo on the host

On the dev box, tick **All repos on this host** in Connect phone, or run
`eyeball pair-all`, to add every running server in one scan. The link looks
like this:

```
eyeball://connect?host=<host>&all=<base64url JSON>
```

The JSON is a list of `{repo, port, secure, token, pair}`, one per repo, for
example `repo_a` on 7317 and `repo_b` on 7318. The app asks once, then adds
a tab for each. Each `pair` code is one-time and lasts ten minutes.
Repos that can't be paired (listening on this machine only, device
approval off, not answering) are listed as skipped instead. See
[Remote access](remote-access.md#pairing-every-repo-on-this-host) for the
catch with tunnels.

### Enter it by hand

In the app, tap `+` and enter the dev box's address, the port (7317 unless
`serve` [moved to another one](serving.md#when-a-port-is-busy)), and the
token from `.eyeball/remote_token`.

### Addresses and encryption

By default the app talks plain HTTP, so the token crosses the network
unencrypted. Use it on a network you trust, or over Tailscale, which
encrypts it.

Any address works on iOS: an IP, a `.local` name, or a tailnet name such as
`yourbox.tailnet.ts.net`. Builds before 2026-10-13 accepted only an IP or a
`.local` name on the LAN.

### https servers

For a server in [TLS mode](tls.md), type `https://<name>` in Host, for
example `https://yourbox.tailnet.ts.net`. With no scheme, the app tries
https first.

The app needs its update before TLS is switched on: a build without it
can't connect to an https server. After switching TLS on, re-enter the host
as `https://<name>`, because a saved connection keeps dialing http.

## Using the app

### Repo tabs

The app keeps one tab per repo. Each tab has a badge with the number of
checks awaiting review and is polled in the background while the app is
open, so a tab you aren't looking at still updates. A tab whose server is
stopped shows offline, and one whose token was rejected says so.
Long-press a tab to remove it.

The queue is grouped the same way as on the dashboard; see
[The grouped queue](tiers-roles-duties.md#the-grouped-queue). The
[Files](files.md#on-the-phone) screen opens from the queue header.

### Tablets

On a tablet (window 768pt or wider), the queue and the check sit side by
side, and giving a verdict moves on to the next check. Phones stay in
portrait.

Tablet support needs a new EAS build (`supportsTablet`,
`expo-screen-orientation`). An over-the-air update can't deliver it.

### The tester token

The [tester token](sharing.md#the-tester-token) works in the app too, with
a *tester* pill in the header.

## Unlocking the terminal

Voice messages go into a terminal session, so on a server with a
[terminal password](terminal.md#setting-the-password) the app asks for it
before it records. The app has no terminal view of its own.

- The phone asks for a fingerprint, face or the phone's passcode first.
  The password field works only after that succeeds.
- A phone with no screen lock cannot unlock. The app asks you to set one.
- **Remember on this phone** keeps the password in the phone's secure
  store, readable only after a biometric check. Unticking it deletes it.
  If the host's password has changed, the app drops the saved one and
  shows the field.
- One unlock covers every server on the same host.
- The app locks when it goes to the background.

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

Native changes need a new build. Builds go through EAS with internal
distribution: an ad-hoc build for registered iPhones and an APK for
Android.

```bash
npx eas-cli@latest build --profile preview
```

Features that need a native build: tablet support, spoken replies
(`expo-speech`, `expo-clipboard`), push notifications
(`expo-notifications`) and the terminal unlock
(`expo-local-authentication`). See [Phone and Claude](phone-and-claude.md).

### Development

Inside `mobile/`:

```bash
npm test
npm run typecheck
```
