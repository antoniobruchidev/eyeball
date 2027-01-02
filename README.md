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
  - [Install Eyeball](#install-eyeball)
  - [Optional extras](#optional-extras)
  - [Set up a repository](#set-up-a-repository)
  - [Run at startup](#run-at-startup)
  - [Install the phone app](#install-the-phone-app)
  - [Upgrade](#upgrade)
  - [Uninstall](#uninstall)
  - [From source](#from-source)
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
- With the terminal on, you talk to Claude or Codex in a window of the dashboard, copy
  code with one click and answer their questions with buttons.
- In the phone app you follow those chats too, and a Claude in a terminal: write
  or speak, and answer their permission questions. It has your terminal, files
  and services, and starts and stops your repos.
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

### Install Eyeball

Eyeball runs on Linux; macOS is next. Open a terminal, paste this, and press
Enter:

```bash
curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
```

If it says that `curl` is not found, run `sudo apt install curl` first.

1. It downloads Eyeball and installs it for your user. You don't need git,
   Node.js or a particular version of Python.
2. It asks a few questions, to set up Claude Code, your first project, your
   phone and voice. Press Enter to skip any of them.
3. It opens [the repo manager](docs/manager.md), the page where you add, start
   and open your projects.

You can [read the script first](docs/installing.md#read-it-first).
[Installing Eyeball](docs/installing.md) explains every question, the
[supported systems](docs/installing.md#supported-systems) and
[what is written where](docs/installing.md#what-is-written-where). To add later
what you skipped, run `eyeball setup`.

You install Eyeball once per machine, not once per project. The repos you track
don't need to be Python projects, and they don't carry Eyeball in their
dependencies.

### Optional extras

- [Claude Code](https://claude.com/claude-code), the agent Eyeball is made to
  work with. Setup offers to install it. Any MCP client can file checks through
  `eyeball mcp`, but the hooks are Claude Code's.
- [Tailscale](https://tailscale.com/), to reach Eyeball from your phone or
  another computer. Setup offers to install it. See
  [Remote access](docs/remote-access.md).
- [transcribe](https://github.com/antoniobruchidev/transcribe), to talk to
  Claude by voice. Setup offers to install it. See
  [Voice input](docs/voice-input.md).
- A Chromium-family browser on `PATH`, for the
  [owned browser window](docs/serving.md#the-owned-browser-window) of
  `eyeball serve`.

### Set up a repository

`eyeball setup` does this for your first project. For more, use **Add repo** on
[the repo manager's page](docs/manager.md#add-and-set-up), at
<http://127.0.0.1:7307>. A repo it runs always keeps its ports.

You can also do it by hand, without the manager:

```bash
cd ~/code/my-app
eyeball init
eyeball serve
```

Open <http://localhost:7317>. If that port is busy, `serve` moves to a
spare one and prints the address it chose.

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
  [interactive commands](docs/interactive-commands.md) to Claude, and
  `eyeball chat` hooks that [report the chat](docs/phone-and-claude.md#the-chat-hooks),
  and `eyeball ask` hooks that bring Claude's
  [permission questions](docs/phone-and-claude.md#permission-questions) to your phone
- offers the [filetree plugin](docs/files.md#filetreemd-summaries) when the
  repo has no `FILETREE.md`

It merges into existing config files and loudly skips any file it can't
parse. Running it again is safe. Run it again after an upgrade that adds a
hook.

### Run at startup

On Linux with systemd, setup installs the repo manager as a service that starts
with the machine. If the machine starts your services only once you log in, it
shows you one `sudo loginctl` command that changes that. On the manager's page,
tick **at boot** for each repo that should start too.

If you skipped setup, `eyeball manager install` does the same for the manager.
See [The repo manager](docs/manager.md), also for macOS and Linux without
systemd, where nothing starts at boot.

If you already run repos in systemd services of your own, the manager can
[take them over](docs/manager.md#moving-services-you-set-up-yourself). You
can also keep them, or write one by hand: see
[A systemd user unit](docs/serving.md#a-systemd-user-unit).

Don't also run `eyeball serve` by hand in a repo that runs as a service: the
two fight over the port.

### Install the phone app

On Android, open this file on the phone and install it:
[eyeball-1.1.0.apk](https://github.com/antoniobruchidev/eyeball/releases/download/v0.4.0/eyeball-1.1.0.apk).
It is not in the Play Store, so Android asks you to allow your browser to install
apps. Small updates then arrive by themselves; for a new version you install a new
file.

On an iPhone, ask Antonio for a TestFlight invite, through
[antoniobruchi.dev](https://antoniobruchi.dev). Without the app, open Eyeball in the phone's browser, with Tailscale on.

To connect the phone:

1. Run `eyeball setup` and say yes to using Eyeball from your phone. It sets up
   Tailscale, a private and encrypted network between your devices, and a
   terminal password. If you did this during the install, skip it.
2. Install Tailscale on the phone too, sign in to the same account, and leave
   it on.
3. Scan the QR code that setup ends with, with the phone's camera, and confirm
   in the app. It needs version 1.1.0 of the app. For a new code, click
   **Connect phone** on the repo manager's page. One code connects the whole
   computer, also repos you add later.

Without the manager, run `eyeball serve --host tailscale` in the repo and click
**Connect phone** in its dashboard. To do without Tailscale, see
[Remote access](docs/remote-access.md#the-supported-setup). The details are in
[Mobile app](docs/mobile-app.md#connecting).

### Upgrade

Run the install command again. For a release it shows both versions, and for an
Eyeball that you installed from a folder or from git, where that came from. Then
it asks. Your checks, history and settings stay.

```bash
curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
```

It restarts the repo manager, and asks before it restarts your repos, because
that ends their open terminals. Restart anything you started yourself, such as
an `eyeball serve` in a terminal, the way you started it.

If you use the phone app, then click **Update for the phone chat** on the manager's
page for each repo that offers it, and start Claude there again. Without that, the
app has no chat for a Claude in a terminal; see
[After updating Eyeball](docs/phone-and-claude.md#after-updating-eyeball). The app
itself is updated [separately](docs/mobile-app.md#coming-from-10). See also
[how to go back](docs/installing.md#go-back-to-the-version-before).

**From 0.1.0.** You installed that one from a folder, so the command asks
whether to replace it with the release. After that, run `eyeball init` again in
each repo to get the new hooks and instructions for Claude, and restart what you
started yourself: an `eyeball serve` in a terminal, or a service such as
`eyeball@my-app`. Setup lists these at the end but never restarts them, because
that closes the terminals open in Eyeball.

All repos on a machine now share one login token and one list of your devices.
Phones that are connected stay connected. Until you rotate the token, each repo
also accepts its old one; see
[The old token of each repo](docs/remote-access.md#the-old-token-of-each-repo).
To go back to 0.1.0, take [these steps](docs/installing.md#go-back-to-010).
Other devices now need the [terminal password](docs/terminal.md#what-is-gated)
for more than the terminal, so set one if you have not.

### Uninstall

```bash
eyeball uninstall
```

It lists what it will remove and asks first. Your checks, their history and your
settings stay, unless you type `delete` when it offers that. See
[Uninstall](docs/installing.md#uninstall).

### From source

For working on Eyeball itself, or to try it on a Mac. macOS should work, but
hasn't been tested, and has [limits](docs/terminal.md#what-is-not-cleaned-up).
You need git, [uv](https://docs.astral.sh/uv/), and Node.js 20.19+ or 22.12+
with npm, because the web page isn't checked in.

```bash
git clone https://github.com/antoniobruchidev/eyeball.git
cd eyeball
(cd web && npm ci && npm run build)     # build the web page
uv tool install --force --no-binary-package claude-agent-sdk .   # puts `eyeball` on your PATH
eyeball setup
```

The long option keeps out a second copy of Claude Code (about 312 MB) that one of
the libraries would bring along. Eyeball uses the one you have.

If your shell can't find `eyeball` afterwards, run `uv tool update-shell` and
open a new shell.

On a Mac, say no to the phone question of setup and don't use
`--host tailscale`: Eyeball can't find a Mac's Tailscale address yet. See
[The supported setup](docs/remote-access.md#the-supported-setup).

To upgrade, pull and run the build and install lines again. Then
[restart what runs](docs/manager.md#after-an-upgrade). The install command at
the top would replace your copy with the release, after asking.

## Usage

### Commands you run

| Command | What it does |
|---|---|
| `eyeball setup` | Asks what you want to use and [sets it up](docs/installing.md#what-it-asks). Run it again to add what you skipped. |
| `eyeball uninstall` | [Removes Eyeball](docs/installing.md#uninstall) from the computer and from the projects in the repo manager. Your history stays unless you type `delete`. |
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
| `eyeball reply` | The Stop hook, for the finished [replies on your phone](docs/phone-and-claude.md#spoken-replies) |
| `eyeball notify` | The Notification hook, for [permission buzzes](docs/phone-and-claude.md#phone-buzzes) |
| `eyeball handoffs` | The hook that delivers [interactive command](docs/interactive-commands.md) results |
| `eyeball chat` | The hooks that [report the chat](docs/phone-and-claude.md#the-chat-hooks) |
| `eyeball ask` | The hooks that bring [permission questions](docs/phone-and-claude.md#permission-questions) to your phone |
| `eyeball command-done` | Old PostToolUse hooks. It does nothing. |

### Common serve invocations

```bash
eyeball serve                                     # local only, on this machine
eyeball serve --no-window                         # no owned browser window
eyeball serve --terminal                          # add a shell window
eyeball serve --terminal --voice                  # plus a microphone button (needs transcribe)
eyeball serve --host tailscale                    # also from your Tailscale devices, token required
eyeball serve --host tailscale --tester --probe   # also print tester and probe logins
eyeball serve --host tailscale --allowed-host my-box.example.ts.net
eyeball serve --host 0.0.0.0                      # from every network this computer is on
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

- [Installing Eyeball](docs/installing.md): what the install command does and
  asks, upgrading, going back, uninstalling, and what is written where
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
- [Chat with Claude or Codex](docs/chat.md): sessions, questions and code blocks in a
  window of the dashboard, without a terminal
- [Interactive commands](docs/interactive-commands.md): commands Claude
  hands to you to run
- [Voice input](docs/voice-input.md): talk to Claude through the terminal,
  only while Claude is the program in front; speech is transcribed by the
  separate transcribe service

### The phone app

- [Mobile app](docs/mobile-app.md): connecting with one scan, finding your way
  in it, the terminal, starting and stopping repos, tablets and builds
- [Phone and Claude](docs/phone-and-claude.md): chats with Claude and Codex,
  writing and speaking, answering permission questions, replies read aloud, and
  buzzes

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
