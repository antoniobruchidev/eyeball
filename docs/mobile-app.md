# Mobile app

With the phone app you clear your checks, talk to Claude and Codex and answer
their questions away from the computer. It also gives you a terminal, your files and
your services, and it can start and stop your repos. Back to the
[README](../README.md).

This page is about version 1.1.0 of the app. How to get it is in
[Install the phone app](../README.md#install-the-phone-app). If you have 1.0.0,
see [Coming from 1.0](#coming-from-10).

Two words are used all over the app. A **repo** is a project folder that you
use Eyeball in. A **computer** is the machine your repos are on, where
[the repo manager](manager.md) runs. The repo manager is the page on which you
add, start and open your repos.

Chatting with Claude or Codex, answering their questions, and the buzzes on your
phone are in [Phone and Claude](phone-and-claude.md).

## Contents

- [Connecting](#connecting)
  - [Before you scan](#before-you-scan)
  - [Scan the QR code](#scan-the-qr-code)
  - [A single repo](#a-single-repo)
  - [After rotating the token](#after-rotating-the-token)
  - [Addresses and encryption](#addresses-and-encryption)
- [Using the app](#using-the-app)
  - [For you](#for-you)
  - [Repos](#repos)
  - [Start, stop and restart](#start-stop-and-restart)
  - [A repo's page](#a-repos-page)
  - [Services](#services)
  - [Terminal](#terminal)
  - [A new device asks](#a-new-device-asks)
  - [Tablets](#tablets)
  - [The tester token](#the-tester-token)
- [Unlocking the terminal](#unlocking-the-terminal)
- [Coming from 1.0](#coming-from-10)
- [Building and updating](#building-and-updating)
  - [Over-the-air updates](#over-the-air-updates)
  - [New builds](#new-builds)
  - [Development](#development)

## Connecting

### Before you scan

The phone must be able to reach your computer. `eyeball setup` arranges that:
say yes when it asks about
[your phone](installing.md#your-phone-and-other-computers). It uses Tailscale, a
private and encrypted network between your own devices. Install Tailscale on the
phone too, sign in to the same account, and leave it on.

You can also turn on **Reach from other devices** yourself, in
[the repo manager's Settings](manager.md#turn-it-on).

### Scan the QR code

1. On the computer, open the repo manager, <http://127.0.0.1:7307>.
2. Click **Connect phone**.
3. Point the phone's camera at the code and open the link.
4. The app asks whether to add the computer. Tap **Add**.

One scan connects the whole computer. Its repos appear in the app by themselves,
also stopped ones and those you add later. The code works once and for ten
minutes, and the phone is
[approved automatically](remote-access.md#who-never-needs-approval). If the code
is too old, the app offers **Add and wait**: the phone then waits until you
[allow it](remote-access.md#a-new-device) on the computer.

You can connect up to 16 computers, each with one scan.

### A single repo

You can also connect one repo without its computer, for example when you don't
use the repo manager, or as a [tester](#the-tester-token). Start it so that the
phone can reach it:

```bash
eyeball serve --host tailscale
```

Then click **Connect phone** in the repo's dashboard and scan that code. To type
it in instead, tap **+** in the app, then **Connect to a single repo**, and
enter:

- **Address**: the computer's address
- **Port**: 7317, unless `serve`
  [printed another one](serving.md#when-a-port-is-busy)
- **Token**: the owner token, from `~/.config/eyeball/remote_token` on the
  computer

A repo you type in waits until you
[allow the phone](remote-access.md#a-new-device). Such a repo is listed under
**Connected on their own**. The app can't start or stop it, because the repo
manager does that.

To add every running repo of a computer without the repo manager, use
[`eyeball pair-all`](remote-access.md#pairing-every-repo-on-this-host).

### After rotating the token

[Rotating the owner token](remote-access.md#rotating-the-token) disconnects your
phones. The app then says **Scan its code again** at each computer: scan
**Connect phone** once more. For a repo connected on its own, open it and tap
**Enter its new token**. Updating Eyeball on the computer doesn't disconnect
anything.

### Addresses and encryption

By default the app talks plain HTTP. Over Tailscale that is fine, because
Tailscale encrypts everything. On another network the token travels
unencrypted, so use one you trust.

If your computer uses [https](tls.md), the code holds the right address. When
you type a repo in, enter the `https://` name, for example
`https://my-box.example.ts.net`. If you turn https on later, the app notices it by
itself. If you turn it off, remove the computer in the app, then scan its code
again.

A repo with https of its own, on a computer that otherwise uses plain http, is
listed by its address if it has no
[allowed host name](remote-access.md#allowed-host-names). Its certificate may not
hold for the address, and then the app can't open the repo until you add the name.

## Using the app

The app has two tabs, **For you** and **Repos**. **+** at the top connects
another computer or repo.

### For you

What waits for you, from all repos together:

- **Questions of Claude and Codex** come first, each on a card you can
  [answer](phone-and-claude.md#its-questions)
- **To check**: one line for each repo with [checks](tiers-roles-duties.md) to
  do
- **New**: replies from Claude and Codex, files Claude sent you, and messages in
  the room
- **Going on**: the repos where Claude runs or a chat is open
- **Your computers**: a device that asks to be let in, and a computer or repo
  that doesn't answer or needs a new scan

Tap a line to go there. If there is nothing, it says so.

### Repos

Every repo, grouped by its computer, with its state in words: running, stopped,
or why it can't be reached. A repo that listens only on the computer itself is
listed too, and says so. **...** beside the computer's name opens its page, with
its address and **Remove from this phone**.

### Start, stop and restart

A repo of a connected computer has **Start**, or **Restart** and **Stop**, on its
page. They need the [terminal password](#unlocking-the-terminal). Before it stops
or restarts a repo, the app asks first: its terminals and chats end. If a repo
could not start, its page shows the end of its log.

A repo that was started outside the repo manager, such as with `eyeball serve`,
can only be stopped where it was started.

### A repo's page

| Row | What is there |
|---|---|
| **Chats** | The [chats of the dashboard](phone-and-claude.md#chats-of-the-dashboard) with Claude or Codex, and [a Claude in a terminal](phone-and-claude.md#a-claude-in-a-terminal), to read, write, speak and answer |
| **Checks** | What waits for your eyes. Open one, read what to check, and pass or fail it. A fail needs a note, as in the dashboard. [The groups](tiers-roles-duties.md#the-grouped-queue) are the same too. |
| **Room** | Messages with your [testers](sharing.md#the-room) |
| **Terminal** | [Below](#terminal) |
| **Files** | The repo's [files](files.md#on-the-phone) |
| **Services** | [Below](#services) |

### Services

The services the repo declares in [`.eyeball/services.json`](services.md), each
with its state and port. **Start** and **Stop** need the
[terminal password](#unlocking-the-terminal). Tap a row to read its log, which
refreshes while it is open.

### Terminal

A real terminal on your computer, the same one as in the
[dashboard](terminal.md). It needs **Terminal** turned on in the repo manager's
Settings, or `eyeball serve --terminal`, and it is behind the
[terminal password](#unlocking-the-terminal).

- **Several terminals.** One fills the screen. **Prev** and **Next** move
  between them. On the last one, **+** opens a new one. **×** closes the one in
  front; the app asks first, because what runs in it ends.
- **Keys.** The row above the keyboard has **Esc**, **Tab**, **Ctrl** and the
  arrows. Tap Ctrl, then a letter: Ctrl then `c` interrupts.
- **A real keyboard** attached to the phone or tablet types into the terminal
  directly.
- **The round button** at the right edge is for Claude. At a waiting prompt it
  starts Claude: it clears the line you had begun, and runs `claude --continue`,
  which goes on with your last conversation. With Claude in front it is a
  microphone, to [speak to Claude](phone-and-claude.md#speaking). When it is
  grey, tap it to read why.
- **Locking.** When the app goes to the background, the terminal shows *Locked*.
  Whatever runs in it goes on. Unlock and you are back.

### A new device asks

When another phone or browser asks to be let in, the app shows which one.
**Open in the browser** opens the page where you allow or deny it. Forgetting a
device and changing a token are done there too, not in the app.

### Tablets

On a tablet the list of **For you** or **Repos** stays on the left, and what you
open stands beside it. If there is room, as on most tablets held sideways, the
checks and the open check stand side by side as well. Tablets turn freely;
phones stay upright.

### The tester token

The app also works with a [tester or probe token](sharing.md#the-tester-token),
as a [single repo](#a-single-repo). Such a repo has **Checks** and **Room** only.

## Unlocking the terminal

The [terminal password](terminal.md#setting-the-password) is a second lock, for
everything that can run something on your computer: the terminal, writing and
speaking to Claude or Codex, answering their questions, and starting and stopping
repos and services. Reading a chat of the dashboard needs it too. The app asks
for it when it is needed.

- First the phone asks for your fingerprint, your face or the phone's passcode,
  then for the password. A phone without a screen lock can't unlock: set one in
  the phone's settings.
- Enter it once, and the computer with all its running repos is unlocked.
- **Remember on this phone** keeps the password in the phone's secure store, so
  that next time your fingerprint or face is enough. Untick it to delete it.
- The app locks when it goes to the background, and after ten minutes without
  use. You can make both longer on the dashboard. See [How long an unlock lasts](terminal.md#how-long-an-unlock-lasts).
- Five wrong passwords [lock the phone out](terminal.md#wrong-passwords).

If the computer has no terminal password yet, set one there with
`eyeball terminal-password`.

## Coming from 1.0

Version 1.1.0 is a new app to install, not an update that arrives by itself.
Install it over the old one: your connected repos stay.

1. [Update Eyeball](installing.md#upgrade) on the computer first, with the steps
   listed there for Claude.
2. Install the new app.
3. [Scan the code](#scan-the-qr-code) of the repo manager once. The repos you had
   move under their computer.

Version 1.0.0 of the app keeps working with the new Eyeball, as before: checks,
room, files, services, terminal, voice messages, spoken replies and buzzes. What
it doesn't get: one scan for the whole computer, repos that appear by themselves,
starting and stopping repos, the chat, and answering Claude's questions. Of the
[chats of the dashboard](chat.md) it buzzes, reads out replies and says that one
asks, and no more. It can't read the code on the repo manager's page: use **Connect phone** in a repo's
dashboard instead.

The new app also works with an Eyeball that is not updated yet, repo by repo,
without the chat and the questions. Of the chats of the dashboard: with Eyeball
0.3.0 it lists them, follows them, and you can write, speak, stop and answer in
an open chat; buzzes for them, their entries on **For you** and **Play** need a
newer Eyeball. Before 0.3.0 it lists none.

## Building and updating

This part is for people who build the app themselves, from `mobile/`.

### Over-the-air updates

An update over the air replaces the app's JavaScript without a new install:

```bash
eas update --channel preview
```

It reaches only builds with the same `version` in `mobile/app.json`
(`runtimeVersion` follows it). So an update published from 1.1.0 is never
offered to an installed 1.0.0: those phones need the new build.

### New builds

Raising the version, a new native module and a change of the texts in
`mobile/app.json` need a new build:

```bash
npx eas-cli@latest build --profile preview
```

That makes an APK for Android, and an iPhone build that installs only on the
iPhones you registered with Expo. For buzzes, add push credentials once
(`eas credentials`: an APNs key for iOS, an FCM V1 key for Android) before you
build.

The APK for everybody is built with `--profile public --platform android`. It
follows an update channel of its own, `public`, so what you send to `preview` to try
it never reaches it.

### Development

Inside `mobile/`:

```bash
npm test
npm run typecheck
```
