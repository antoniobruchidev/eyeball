# Eyeball Tracker

Eyeball is a per-repo queue of things a person needs to check in a browser.
Coding agents and the person reviewing their work share it.

An agent finishes a feature it cannot see, so it files an eyeball task: a
page to open, one thing to check, and why. You clear the queue whenever you
like, and you don't need an AI session to do it. When you fail a task, your
note becomes a scoped bug report that the agent reads at the start of its
next session.

## Contents

- [Overview](#overview)
  - [What it does](#what-it-does)
  - [Where it fits](#where-it-fits)
- [Installation](#installation)
  - [Requirements](#requirements)
  - [Install the tool](#install-the-tool)
  - [Set up a repository](#set-up-a-repository)
  - [Run at startup](#run-at-startup)
  - [Install the phone app](#install-the-phone-app)
  - [Upgrade](#upgrade)
- [Usage](#usage)
  - [Commands you run](#commands-you-run)
  - [Commands Claude Code runs](#commands-claude-code-runs)
  - [Common serve invocations](#common-serve-invocations)
- [Documentation](#documentation)
  - [Reviewing work](#reviewing-work)
  - [Running the app under review](#running-the-app-under-review)
  - [Running and reaching eyeball](#running-and-reaching-eyeball)
  - [The terminal](#the-terminal)
  - [The phone app](#the-phone-app)
  - [Reference](#reference)
- [Licence](#licence)

## Overview

### What it does

- Agents file checks through an MCP server: a URL or a hosted HTML preview,
  what to look at, and why.
- You pass or fail each check in a browser dashboard, or in the phone app.
  Your note stays on the task.
- The phone app also shows your services, gives you shells on the dev box
  and talks to Claude, with a card per server and tablet support.
- Every new agent session starts with a digest of what failed and what is
  still waiting.
- No agent can mark its own work verified. See
  [Security model](docs/security.md).

### Where it fits

Brainstorming decides what to build. Eyeball tracks whether it was built
right.

While an idea is still vague, a brainstorming workflow (questions, competing
approaches, mockups to point at) is the right tool, because it is how you
find out what you want. Once something exists, eyeball takes over. Every
"go look at this" becomes a numbered task with a checklist. Your pass or
fail and its note are recorded on the task, pinned to the exact version
when it is a hosted preview. The history stays with the repo, so neither you
nor the next session has to remember what was approved, what was rejected,
and why.

## Installation

These steps take a fresh machine to a running dashboard, wired into one of
your repos, with the phone app connected if you want it.

### Requirements

- Linux. macOS should work, with the terminal limits listed in
  [The terminal](docs/terminal.md). Windows is not supported.
- Python 3.12 or newer, and [uv](https://docs.astral.sh/uv/) to install it.
- Node.js 20.19+ or 22.12+ and npm, to build the dashboard once. The built
  dashboard isn't checked in.
- [Claude Code](https://claude.com/claude-code), the agent `eyeball init`
  wires up. Any MCP client can file checks through `eyeball mcp`, but the
  hooks are Claude Code's.
- Optional: a Chromium-family browser on `PATH`, for the
  [owned browser window](docs/serving.md#the-owned-browser-window).
- Optional: [Tailscale](https://tailscale.com/), to reach the dashboard from
  your phone away from home. See [Remote access](docs/remote-access.md).

Voice input needs the separate
[transcribe](https://github.com/antoniobruchidev/transcribe) service on the
same machine; its README covers the install and connecting it to eyeball.
Everything else works without it.

### Install the tool

You install eyeball once per machine, not once per project. The repos you
track don't need to be Python projects, and they don't carry eyeball in
their dependencies.

```bash
git clone https://github.com/antoniobruchidev/eyeball.git
cd eyeball
(cd web && npm ci && npm run build)     # build the dashboard
uv tool install .                       # puts `eyeball` on your PATH
```

If your shell can't find `eyeball` afterwards, run `uv tool update-shell`
and open a new shell. `uv` installs tool executables to `~/.local/bin`.

### Set up a repository

In each repo you want to track:

```bash
cd ~/code/my-app
eyeball init
eyeball serve
```

Open <http://localhost:7317>. If that port is busy, `serve` moves to a
spare one and prints the address it chose.

With more than one repo, or to have them start at boot, use
[the repo manager](docs/manager.md) instead: `eyeball manager install`, then
add, set up and start each repo from one page. A repo it runs always keeps
its ports.

Then start Claude Code in the same repo. It picks up the eyeball skill and
the MCP server, and files a check whenever it changes something it can't see.

`init` does the following:

- creates `.eyeball/` (config and database) and updates `.gitignore`
- installs the agent skill into `.claude/skills/eyeball/`
- registers the MCP server in `.mcp.json` as `eyeball mcp`
- adds the Claude Code hooks: a SessionStart digest of outstanding checks,
  a Stop hook (`eyeball reply`) and a Notification hook (`eyeball notify`)
  for the [phone app](docs/phone-and-claude.md#phone-buzzes), and an
  `eyeball handoffs` hook that returns the results of
  [interactive commands](docs/interactive-commands.md) to Claude
- offers the [filetree plugin](docs/files.md#filetreemd-summaries) when the
  repo has no `FILETREE.md`

It merges into existing config files and loudly skips any file it can't
parse. Running it again is safe. Run it again after an upgrade that adds a
hook.

### Run at startup

On Linux with systemd, install the repo manager once:

```bash
eyeball manager install
```

It prints the address of its page, <http://127.0.0.1:7307>. Add your repos
there, start them, and tick **at boot** for the ones that should start with
the machine. If it prints a `loginctl` command, run that once, so that they
start before anybody logs in. See [The repo manager](docs/manager.md), also
for macOS and Linux without systemd, where nothing starts at boot.

If you already run repos in systemd services of your own, the manager can
[take them over](docs/manager.md#moving-services-you-set-up-yourself). You
can also keep them, or write one by hand: see
[A systemd user unit](docs/serving.md#a-systemd-user-unit).

Don't also run `eyeball serve` by hand in a repo that runs as a service: the
two fight over the port.

### Install the phone app

The phone app isn't in the App Store or Google Play yet. For Android there
is a preview build: download the APK from the Eyeball page on
[antoniobruchi.dev](https://antoniobruchi.dev) and open it on the phone.
Android asks you to allow installs from the app you opened it with (the
browser or file manager), under **Install unknown apps**. Allow it, then
install.

There is no preview build for iOS.

To connect the phone, the dashboard has to listen on an address the phone
can reach. That also turns on the access token:

```bash
eyeball serve --host 0.0.0.0
```

1. In the dashboard, click **Connect phone**.
2. Scan the QR code with the phone's camera and confirm in the app.

With the repo manager, turn on **Reach from other devices** in its Settings
instead, restart what it asks you to, and click **Connect phone** there: one
code connects every running repo.

With the phone on the same network as the computer, that's all. To reach
the dashboard from anywhere, put both on Tailscale. The app talks plain
HTTP unless you set up [TLS](docs/tls.md), so stay on a network you trust
or on Tailscale, which encrypts the traffic. The details are in
[Mobile app](docs/mobile-app.md#connecting).

### Upgrade

From your clone, after pulling:

```bash
(cd web && npm ci && npm run build)
uv tool install . --force
```

Then restart what runs:

- the repo manager: `systemctl --user restart eyeball-manager`, or see
  [Without systemd, and macOS](docs/manager.md#without-systemd-and-macos)
- its repos: from [its page](docs/manager.md#after-an-upgrade)
- anything else, such as services of your own or an `eyeball serve` in a
  terminal: the way you started it

**From 0.1.0.** All repos on a machine now share one login token and one list
of your devices. Phones that are connected stay connected. Until you rotate
the token, each repo also accepts its old one; see
[The old token of each repo](docs/remote-access.md#the-old-token-of-each-repo).
Read it also before you go back to 0.1.0.
Other devices now need the
[terminal password](docs/terminal.md#what-is-gated) for more than the
terminal, so set one if you have not.

## Usage

### Commands you run

| Command | What it does |
|---|---|
| `eyeball init` | Sets up the repo in the current directory. Safe to re-run. |
| `eyeball serve` | Starts the dashboard and the preview server, and opens the [owned browser window](docs/serving.md#the-owned-browser-window). See [Serving the dashboard](docs/serving.md). |
| `eyeball manager` | Runs the [repo manager](docs/manager.md), one page for all your repos, in this terminal. |
| `eyeball manager install` | Runs the manager as a service. `uninstall` removes only that service; your repos, settings and history stay. |
| `eyeball manager reset-network` | Sets the machine's address back to this computer only, if its settings [locked you out](docs/manager.md#locked-out-by-the-address-settings). |
| `eyeball terminal-password` | Sets, or with `--clear` removes, the [terminal password](docs/terminal.md#the-remote-lock) other devices need. |
| `eyeball voice-setup` | Connects eyeball to the transcribe service, for [voice input](docs/voice-input.md#setting-it-up). |
| `eyeball pair-all [--host NAME]` | Prints one link that pairs the phone app with every eyeball server on this host. See [Remote access](docs/remote-access.md#pairing-every-repo-on-this-host). |
| `eyeball digest` | Prints the failed, pending and screened checks. Always exits 0. |
| `eyeball <command> --help` | Shows a command's full description and examples. |

### Commands Claude Code runs

You don't run these yourself. Your agent or its hooks call them.

| Command | Started by |
|---|---|
| `eyeball mcp` | Your agent, as its MCP stdio server |
| `eyeball mcp --screener <batch>` | The dashboard, as the [screener's](docs/screener.md) report server for one batch |
| `eyeball reply` | The Stop hook, for [spoken replies](docs/phone-and-claude.md#spoken-replies) |
| `eyeball notify` | The Notification hook, for [permission buzzes](docs/phone-and-claude.md#phone-buzzes) |
| `eyeball handoffs` | The hook that delivers [interactive command](docs/interactive-commands.md) results |
| `eyeball command-done` | Old PostToolUse hooks. It does nothing. |

### Common serve invocations

```bash
eyeball serve                                   # local only, on this machine
eyeball serve --no-window                       # no owned browser window
eyeball serve --terminal                        # add a shell window
eyeball serve --terminal --voice                # plus a microphone button (needs transcribe)
eyeball serve --host 0.0.0.0                    # reachable over Tailscale/WireGuard, token required
eyeball serve --host 0.0.0.0 --tester --probe   # also print tester and probe logins
eyeball serve --host 0.0.0.0 --allowed-host box.tailnet.ts.net
```

Each flag is covered in [Serving the dashboard](docs/serving.md),
[Remote access](docs/remote-access.md) and [TLS](docs/tls.md).

## Documentation

### Reviewing work

- [Tiers, roles and duties](docs/tiers-roles-duties.md): how the queue
  groups checks by plan and by who can see a page
- [Hosted previews](docs/hosted-previews.md): HTML documents an agent hands
  over when there is no URL to open
- [The screener](docs/screener.md): a Claude session that pre-checks
  selected tasks in a browser you can watch
- [The docs strip](docs/docs-strip.md): the CLAUDE.md and memory files your
  agents read
- [Files](docs/files.md): the repo file browser, and files Claude sends you

### Running the app under review

- [Services](docs/services.md): start and stop buttons, live logs and the
  `.env` editor

### Running and reaching eyeball

- [The repo manager](docs/manager.md): one page to add, set up, start and
  open every repo on a machine
- [Serving the dashboard](docs/serving.md): ports, the owned window and
  every `serve` flag
- [Remote access](docs/remote-access.md): the login token, allowed hosts and
  device approval
- [Sharing with testers](docs/sharing.md): tester and probe tokens, shared
  tasks and the room chat
- [TLS](docs/tls.md): https on a Tailscale certificate

### The terminal

- [The terminal](docs/terminal.md): a real shell in the dashboard, locked
  behind a separate password on remote devices (which also guards services)
- [Interactive commands](docs/interactive-commands.md): commands Claude
  hands to you to run
- [Voice input](docs/voice-input.md): talk to Claude through the terminal,
  only while Claude is the program in front; speech is transcribed by the
  separate transcribe service

### The phone app

- [Mobile app](docs/mobile-app.md): connecting (one code can pair every
  repo on the host), a card per server, the queue, services and shells on
  the dev box, tablets and builds
- [Phone and Claude](docs/phone-and-claude.md): voice messages, spoken
  replies (read in each sentence's language) and push notifications

### Reference

- [Security model](docs/security.md): what eyeball guarantees, and what it
  does not
- [Development](docs/development.md): working on eyeball itself

## Licence

The server (`src/eyeball/`), the web dashboard (`web/`) and the rest of this
repository outside `mobile/` are licensed under the
[GNU Affero General Public License, version 3 only](LICENSE), with one
[additional term](LICENSE-ADDITIONAL-TERMS.md) under its section 7(b): any
copy that runs with a user interface keeps the visible "Built on Eyeball by
Antonio Bruchi" link.

The phone app in `mobile/` is source-available under the
[PolyForm Noncommercial License 1.0.0](mobile/LICENSE.md): you can read it,
build it and change it for noncommercial use, but not sell it.

For a commercial licence to either part, get in touch through
[antoniobruchi.dev](https://antoniobruchi.dev).
