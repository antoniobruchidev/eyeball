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
  - [Upgrade](#upgrade)
- [Usage](#usage)
  - [Commands you run](#commands-you-run)
  - [Commands Claude Code runs](#commands-claude-code-runs)
  - [Common serve invocations](#common-serve-invocations)
- [Documentation](#documentation)
  - [Reviewing work](#reviewing-work)
  - [Running the app under review](#running-the-app-under-review)
  - [Reaching eyeball from elsewhere](#reaching-eyeball-from-elsewhere)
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

### Requirements

- [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer
- Node.js and npm, to build the dashboard (the built dashboard is not
  checked in)
- Optional: a Chromium-family browser on `PATH`, for the
  [owned browser window](docs/serving.md#the-owned-browser-window)

### Install the tool

You install eyeball once per machine, not once per project. Most of the
repos you track are not Python projects, and none of them should carry a
dev tool in their dependencies just to be reviewed.

```bash
git clone <this repo> eyeball_tracker && cd eyeball_tracker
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
eyeball serve                           # dashboard on http://localhost:7317
```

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

### Upgrade

From your clone, after pulling:

```bash
(cd web && npm ci && npm run build)
uv tool install . --force
```

## Usage

### Commands you run

| Command | What it does |
|---|---|
| `eyeball init` | Sets up the repo in the current directory. Safe to re-run. |
| `eyeball serve` | Starts the dashboard and the preview server, and opens the [owned browser window](docs/serving.md#the-owned-browser-window). See [Serving the dashboard](docs/serving.md). |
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
| `eyeball terminal-password` | Sets or clears the [terminal password](docs/terminal.md#the-remote-lock) remote devices need |
| `eyeball command-done` | Old PostToolUse hooks. It does nothing. |

### Common serve invocations

```bash
eyeball serve                                   # local only, on this machine
eyeball serve --no-window                       # no owned browser window
eyeball serve --terminal                        # add a shell window
eyeball serve --terminal --voice                # plus a microphone button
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

### Reaching eyeball from elsewhere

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
  only while Claude is the program in front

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
build it and change it for noncommercial use, but not sell it. The official
app is the one in the App Store and Google Play.

For a commercial licence to either part, get in touch through
[antoniobruchi.dev](https://antoniobruchi.dev).
