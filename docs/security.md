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
  - [Pair all repos is a loopback action](#pair-all-repos-is-a-loopback-action)
  - [Voice goes only to Claude](#voice-goes-only-to-claude)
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

From a remote device on a server started with `--terminal`, Start, Stop and
the env file (reading, writing and deleting a key) also need the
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
against a stolen login cookie or token. Either one alone no longer opens
the terminal.

### What it does not

- It does not stop a local agent with a shell. That case is above, and
  nothing here changes it.
- It does not cover loopback. A tunnel or reverse proxy that connects from
  localhost makes every visitor loopback, so it bypasses both the token and
  the terminal lock. Use a tunnel that connects from its own address.
- It does not lock the rest of the remote dashboard, such as Files.
  Services are locked only on a server started with `--terminal`.

### Pair all repos is a loopback action

[`eyeball pair-all`](remote-access.md#pairing-every-repo-on-this-host) and
the "All repos on this host" box in Connect phone produce one link that
carries every repo's owner token and a fresh pair code for each. The route
behind it refuses every remote caller, so a paired phone can't mint
another.

The same limit applies as above: a tunnel that forwards to `127.0.0.1`
counts as this machine. Anyone coming through such a tunnel can produce a
pair-all link, and with it every repo's owner token. That is the same
trust model as before (a loopback caller already has each repo's token
file), but pair-all makes it one request instead of many. Use a tunnel that
connects from its own address, as above.

### Voice goes only to Claude

[Voice input](voice-input.md) types into a terminal session, so it is
refused unless Claude is the program in front in that session. A suspended
Claude, a shell prompt or a handoff command tab would otherwise receive
the words as shell input. The check runs before the clip is read and again
after it is transcribed, since the foreground can change in between.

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
