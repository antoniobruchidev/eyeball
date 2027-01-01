# Security model

Eyeball makes one guarantee: **nothing an agent is given can mark its own
work verified.** This page explains what enforces it, and what it does not
claim. Back to the [README](../README.md).

## Contents

- [The guarantee](#the-guarantee)
  - [What enforces it](#what-enforces-it)
  - [What agents can do](#what-agents-can-do)
- [What it does not claim](#what-it-does-not-claim)
  - [An agent with a shell](#an-agent-with-a-shell)
  - [Starting a service is your click](#starting-a-service-is-your-click)
- [The terminal lock](#the-terminal-lock)
  - [What it protects against](#what-it-protects-against)
  - [What it does not](#what-it-does-not)
  - [Pairing all repos at once](#pairing-all-repos-at-once)
  - [Voice goes only to Claude](#voice-goes-only-to-claude)
  - [Who can answer Claude](#who-can-answer-claude)
  - [The chat in the dashboard](#the-chat-in-the-dashboard)
- [The phone](#the-phone)
  - [What a push carries](#what-a-push-carries)
  - [If you lose the phone](#if-you-lose-the-phone)
- [The repo manager](#the-repo-manager)
  - [What reaches it can run commands](#what-reaches-it-can-run-commands)
  - [One token for every repo](#one-token-for-every-repo)
- [Installing](#installing)
  - [What you trust when you install](#what-you-trust-when-you-install)
  - [Where Eyeball listens](#where-eyeball-listens)
- [The screener](#the-screener)
  - [The screener tops out at screened](#the-screener-tops-out-at-screened)
  - [Its browser can reach the dashboard](#its-browser-can-reach-the-dashboard)
  - [The owned window's debugging port](#the-owned-windows-debugging-port)
  - [Messages to other Claude sessions](#messages-to-other-claude-sessions)
- [Elsewhere](#elsewhere)
  - [Related pages](#related-pages)

## The guarantee

### What enforces it

- No MCP tool sets a task to `passed`, and no MCP-reachable argument does.
- `store.set_verdict` refuses any actor that isn't a human.
- The installed skill forbids agents from reaching the dashboard's HTTP
  endpoint by any other route.

### What agents can do

Agents file tasks, read verdicts, and reopen tasks after fixing them.
Closing the loop is yours.

## What it does not claim

### An agent with a shell

An agent with a shell can `curl` the dashboard, and no design can stop
that: a token in the page is a token it can read. The guarantee is that
nothing hands it that capability and the skill tells it not to, the same
footing as everything else you trust an agent not to do.

The mutating endpoints do require a non-safelisted header. That closes the
drive-by case: a page you happen to have open can't clear your queue on a
well-known localhost port.

### Starting a service is your click

Clicking Start runs a command an agent wrote into
[`.eyeball/services.json`](services.md). This grants no new capability (an
agent with a shell can already run anything, and `.mcp.json` already makes
you trust an agent-touched file that executes), but the click is yours. So
the panel shows the exact command next to the button instead of hiding it
behind a label. Read it before you press it, the way you would read a PR
that touches CI.

From a remote device, Start, Stop and the env file (reading, writing and
deleting a key) also need the
[terminal unlock](terminal.md#what-is-gated). The env file can hold secrets,
so reading it is gated too. The service list and logs stay open.

Dispatching a screening is not gated. The screener can start a declared
service the screening needs, and it does that through loopback, so the
lock does not apply. A remote owner without an unlock can therefore start a
service indirectly, by dispatching a screening that needs it.

## The terminal lock

### What it protects against

The [terminal lock](terminal.md#the-remote-lock) is a second password for
remote devices. It protects against a lost or stolen approved device, and
against a stolen login cookie or token. Either one alone doesn't open the
terminal, let another device in, or start and stop repos and services.

There is one exception: an approved device can still dispatch a screening
without an unlock, and the screener may start a declared service for it. See
[Starting a service is your click](#starting-a-service-is-your-click). If you
lose a device, see [If you lose the phone](#if-you-lose-the-phone).

### What it does not

- It does not stop a local agent with a shell. That case is above, and
  nothing here changes it.
- It does not cover loopback. A tunnel or reverse proxy that connects from
  localhost makes every visitor loopback, so it bypasses both the token and
  the terminal lock. Use a tunnel that connects from its own address.
- It does not lock the rest of the remote dashboard, such as Files.

### Pairing all repos at once

[`eyeball pair-all`](remote-access.md#pairing-every-repo-on-this-host) and
**Connect phone** with all repos produce one link that carries the owner token
and a fresh pair code for each repo. A repo's dashboard gives it out on this
machine only. **Connect phone** on the manager's page gives a link with the
token and one pair code for the whole computer, also to an approved device of
yours that has entered the terminal password. That device could let another one
in anyway.

The same limit applies as above: a tunnel that forwards to `127.0.0.1`
counts as this machine, and anyone coming through one can produce the link.
Use a tunnel that connects from its own address.

### Voice goes only to Claude

[Voice input](voice-input.md) types into a terminal session, so it is
refused unless Claude is the program in front in that session. A suspended
Claude, a shell prompt or a handoff command tab would otherwise receive
the words as shell input. The check runs before the clip is read and again
after it is transcribed, since the foreground can change in between.

Typed and spoken messages also need a Claude whose hooks report its permission
questions, because the Enter after the words would answer an open one with
"Yes". Only voice from version 1.0.0 of the phone app goes without that.

### Who can answer Claude

Claude's [permission questions](phone-and-claude.md#permission-questions) can be
answered in the terminal, or from a remote device of yours that you approved and
that has entered the terminal password. Without a terminal password on the host,
only the terminal can answer. Testers, probes and anything on this computer
itself are refused, the local dashboard included: Claude's own commands run here
and must not approve themselves with one call. That is a hurdle and not a wall,
because a program running as you can reach the terminal anyway.

An answer names one question and counts once. It carries only yes, no or your
choices, never a command: Claude runs what it asked for. Nothing is ever allowed
by default, and a yes allows one thing once. Commands never go into a push or a
log.

This is about a Claude in a terminal. The next part is about the other kind.

### The chat in the dashboard

A [chat with Claude or Codex](chat.md) can run commands, so it has the locks of the
terminal: it exists only where the terminal is on, it is for you alone, and another
device needs the terminal password. Until then that device sees that a chat is
there, whether the agent works or waits for an answer, and the chat's branch, mode,
model and session id. It gets no title, no text, no question and nothing of
what runs in the background, and can upload no file.

The notices for the phone are the exception: an approved device reads them without
the password, as it does those of a Claude in a terminal. The notice of a reply
holds the reply's text. The notice of a question names the agent and the tool,
never what is asked about. No push carries either.

On the computer itself nothing is asked, as with the terminal. So a program that
runs as you could answer a question there. That is no new way in: it can already
type into a terminal of the dashboard.

- No answer, an error or a lost connection is never a yes. An answer names one
  question and counts once.
- The modes of Claude Code that ask nothing are not offered. If Claude Code
  switches to one by itself, Eyeball switches it back, or ends the chat.
- For Codex, full access, never asking and its automatic reviewer are not offered. If Codex
  reports other limits than the chat asked for, the chat ends. In **Works in this repo** it
  changes files of the repo and runs commands without asking, inside its own sandbox, and
  asks before it leaves that. An "always" for a command is saved in Codex's own rules: it
  counts for all repos, and such commands then run outside the sandbox. The card says so
  first.
- A repo's own hooks and servers start only after you said that you
  [trust it](chat.md#do-you-trust-this-repo). One yes counts for the repo and all
  its worktrees. The question shows what starts, what the settings allow, and the
  skills and agents of the folder this dashboard belongs to, not those of each
  worktree. If the list is not complete, the question says so.
- That question is asked for each agent apart, and for Codex before Codex starts in the repo.
  To list its sessions, Codex is started before that, in an empty folder, where it loads
  nothing of the repo. A yes for Codex also makes Codex trust the repo in a terminal. Hooks
  of the repo run in Codex only once you have reviewed them there with `/hooks`. See [Trust, for Codex](chat.md#trust-for-codex).
- Eyeball never reads the credentials of Codex and offers no sign-in for it.
- Your messages, the agent's replies, session titles, the files you attach with their names, and
  account data are not written to any log of Eyeball.
- [Files you attach](chat.md#giving-claude-files) are saved in the repo's
  `.eyeball/attachments`, which only you can enter, and are never executable. Each has a folder of its
  own, so none replaces another, and no link is followed there. Only the chat a file was given
  to can send it.
- The agent is told of the files in a block with a seal, made with a key in
  `~/.config/eyeball/attachments_key`. A resumed chat takes only a block with a right seal for
  files, and shows any other as the text it is. This does not protect against a program that runs
  as you: it can read that key and make such a block.
- What is in a file is not checked. The agent reads it, and it can hold words that are meant to
  lead it astray, as a web page can. Attach a file you don't trust only in a mode that asks,
  which for Codex is **Reads only**.
- Pictures and links in a reply load nothing by themselves, since that could send
  something out.

## The phone

### What a push carries

A push passes through Expo and then Apple or Google, and can show on a locked
screen. It carries a line such as "Permission asked from my-app", with the name of
the repo or computer, plus an id and what kind of thing it is. It never carries
what Claude wrote, a command, a token or an address of your computer. See
[Phone buzzes](phone-and-claude.md#what-the-push-carries).

### If you lose the phone

The app itself has no lock. What stands between a finder and your computer is the
phone's screen lock and your [terminal password](terminal.md#the-remote-lock).

Somebody who can open the phone, but doesn't know the terminal password, can
use the app, and any browser on the phone in which you signed in.

**They can read:**

- your checks, with their pages, pictures and history
- the chat with a Claude in a terminal, the replies in your notices, also those
  of [dashboard chats](#the-chat-in-the-dashboard), the files Claude sent you,
  and the [commands it handed to you](interactive-commands.md)
- the files git tracks in your repos, except `.env`, keys and the like
- the `CLAUDE.md` files and Claude's memory files that the
  [docs strip](docs-strip.md) shows
- the room, with its voice messages
- the list and logs of your services, the list of your repos with the end of the
  log of one that failed, and the list of your devices

**They can do:**

- pass, fail and archive checks, and show them to
  [testers](sharing.md) or hide them. Claude reads the note of a failed check, at
  the latest when it next starts in that repo
- start a [screening](screener.md), which
  [can start a service](#starting-a-service-is-your-click) that it needs
- write in the room, and delete messages or all of it
- dismiss what Claude left for you, turn the buzzes of a repo off, and have
  another phone buzz
- change a repo's base address and its list of roles
- deny or forget your devices, which shuts those out

**They need the terminal password** to use the terminal, write or speak to Claude,
see what a permission question is about or answer it, start or stop repos and
press Start or Stop for a service, read or change a service's env file, add, set
up or remove repos and change their settings, let a device in, connect another
phone, or change the token.

The note of a failed check needs no password, so with it a finder can tell Claude
something in your name, and Claude may act on it. It still asks you before anything
that needs your permission. If you noticed the loss late, look through the failed
checks.

If you ticked **Remember on this phone**, the phone holds that password too. It
gives it out only for a fingerprint or face it knows, not for the passcode.

Do this as soon as you miss the phone, **on each computer** the app was connected
to:

1. Open the repo manager and click **Devices**.
2. Click **Forget** beside the phone. If you ever signed in to Eyeball in the
   phone's browser, that is an entry of its own: forget it too. If the
   manager shows no list, or you don't use it, use **Devices** in a repo's
   dashboard.
3. Click **Rotate owner token**, always. It shuts out whatever you overlooked in
   step 2, and the token on the phone no longer opens anything. All your other
   phones and browsers then have to
   [connect again](remote-access.md#rotating-the-token).
4. If somebody may know the terminal password, set a new one with
   `eyeball terminal-password`.

Then remove the phone from Tailscale as well, on the **Machines** page of
[its website](https://login.tailscale.com/admin/machines). The phone is signed in
to your account there, so until then it can still reach your other devices, not
only Eyeball.

## The repo manager

### What reaches it can run commands

A server on loopback without `--terminal` can't be used to open a shell. The
[repo manager](manager.md) can turn the terminal on for a repo and start it,
so anything that reaches the manager over loopback can in effect run commands
as you. A local agent with a shell could do that already. Web pages can't: the
same [Host check](remote-access.md#the-host-check) and
[guard header](remote-access.md#the-guard-header) protect the manager.

A reverse proxy or tunnel on the same machine is different. It connects from
localhost, so every visitor counts as you, without a token, an approval or a
password. Never put one in front of the manager or of a repo.

From another device, the manager needs the owner token and an approved device
to show the list, and the terminal password for [everything that changes
something](manager.md#what-needs-the-terminal-password), except to deny or
forget a device. It doesn't accept tester and probe tokens.

### One token for every repo

One owner token opens every repo on the machine, so a leaked one concerns all
of them. It isn't enough by itself: a new device still needs your approval,
and then the terminal password for what [that
guards](terminal.md#what-is-gated). If it leaks, [rotate
it](remote-access.md#rotating-the-token).

An approval counts for every repo too, and so does taking it back. Changes to
your devices reach the other servers at once for new requests, and within
about two seconds for connections that are open.

## Installing

### What you trust when you install

[The install command](installing.md) runs a script from antoniobruchi.dev, which
downloads a release from GitHub. The checksums published next to the release
catch a damaged download. They don't help against somebody who controls the
GitHub account or the website, because those could change the checksums or the
script too. See
[What the checksums protect against](installing.md#what-the-checksums-protect-against).

The script runs as your user and refuses to run as root. Setup shows each `sudo`
command and waits for a yes.

### Where Eyeball listens

After an install, Eyeball answers on the computer itself. If you say yes to
using it from other devices, it also answers on your Tailscale network, and
setup turns that on only once there is a terminal password. Setup never opens
Eyeball to the Wi-Fi or the internet, but it keeps address settings that you
saved before. You can open it more widely yourself, with
[**Every network this computer is on**](manager.md#for-the-machine) or
`--host 0.0.0.0`.

## The screener

### The screener tops out at screened

Nothing the [screener](screener.md) is given can mark its own work
verified either. `store.record_screening` can never produce `passed`: its
only status effect is `pending → screened`. That is enforced in the store
itself, next to the verdict check, not left to whichever caller invokes it.

The screener reads agent-written pages, so a page could in principle talk
it into a rosy report. That is why its ceiling is `screened`, and why the
badge means "pre-checked", never "verified".

### Its browser can reach the dashboard

The screener's browser can load the dashboard, because screening on your
own screen is the feature. So a screening session could in principle drive
UI it has no business driving. What it structurally can't do is close its
own loop: while a batch runs, the store refuses verdicts and archives on
that batch's tasks no matter whose click asks, and `record_screening` still
tops out at `screened`. The rest of the defence is that every tab it opens
is on your screen while you watch.

### The owned window's debugging port

The [owned window's](serving.md#the-owned-browser-window) CDP endpoint is
the same kind of door as the `curl` case above. It is loopback-only, on a
random unpublished port, but any process on the machine can reach it, and
attaching to it drives the dashboard as you. This grants nothing an agent
with a shell didn't already have. It is named here so it isn't left
implicit.

### Messages to other Claude sessions

`SendMessage` can reach any live local Claude session, not only ones
eyeball started. That includes a session in a repo that never ran
`eyeball init`, which carries none of the skill's rules for receiving
bridge messages. A screener talked into something by hostile page content
could carry that content into a message to such a session.

What makes this acceptable:

- The harness wraps every cross-session message as untrusted input, never
  as consent.
- The receiving session's own permissions still gate everything it does
  about the request.
- The person working that session sees the message land.
- Everything the screener sends is logged verbatim, summary field included.

Compared with the browser the screener already has, which can reach the
open internet and not just a local session someone is watching, this is
the safer of the two channels, not a new worst one.

## Elsewhere

### Related pages

- [Before you expose it](remote-access.md#before-you-expose-it): the login
  token, plain HTTP and the terminal on a network
- [The Host check](remote-access.md#the-host-check): DNS rebinding
- [Why it is sandboxed](docs-strip.md#why-it-is-sandboxed) and
  [Hosted preview isolation](hosted-previews.md#isolation): agent-written
  content in the browser
