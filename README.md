# Eyeball Tracker

A per-repo queue of things a human needs to look at in a browser, shared
between coding agents and the person reviewing their work.

An agent finishes a feature it cannot see. It files an eyeball task: a page
to open, one thing to check, and why. You clear the queue whenever you like
— no AI session required. When you fail something, your note becomes a
scoped bug report the agent reads at the start of its next session.

## Install

Eyeball is installed **once per machine**, not once per project. The repos
you track are mostly not Python projects, and none of them should carry a
dev tool in their dependencies to be looked at.

```bash
# 1. from a clone of this repo — build the dashboard, then install the tool
git clone <this repo> eyeball_tracker && cd eyeball_tracker
(cd web && npm ci && npm run build)     # the dashboard is not checked in
uv tool install .                       # puts `eyeball` on your PATH
```

If your shell cannot find `eyeball` afterwards, run `uv tool update-shell`
and open a new shell — `uv` installs tool executables to `~/.local/bin`.

```bash
# 2. in each repo you want to track
cd ~/code/my-app
eyeball init
eyeball serve                           # dashboard on http://localhost:7317
```

`init` creates `.eyeball/`, installs the agent skill into
`.claude/skills/eyeball/`, registers the MCP server in `.mcp.json` as
`eyeball mcp`, and adds a SessionStart hook that tells every new agent
session what is outstanding. It merges into existing config files, and
skips — loudly — any it cannot parse. Safe to re-run.

To upgrade after pulling: rebuild the dashboard and `uv tool install . --force`.

## Commands

| Command | What it does |
|---|---|
| `eyeball serve` | Starts two servers: the dashboard (`port`) and the preview host (`preview_port`), both from `.eyeball/config.json`. |
| `eyeball mcp` | MCP stdio server. Started by your agent, not by you. |
| `eyeball digest` | Prints outstanding eyeballs. Always exits 0. |
| `eyeball init` | Sets up a repo. Safe to re-run. |

## Hosted previews

Sometimes there is no URL to point at — the component is not routed yet, or
the page is behind a login. An agent can hand over a complete HTML document
instead:

    create_eyeball(title=…, what_to_check=…, html="<!doctype html>…")

The companion serves it on its own port (`preview_port`, default 7318) and the
dashboard frames it. Every republish is kept as a new version, and the version
you passed or failed stays pinned to your verdict — so "Verified" keeps meaning
you looked at *that* document.

Hosted documents are isolated from the dashboard: a separate origin, a
sandboxed iframe, and a Content-Security-Policy. Stylesheets, fonts, images
and scripts still load from a CDN — a preview has to be able to look like
the real thing — but the document cannot make network calls of its own: no
`fetch`, `XMLHttpRequest`, WebSocket, `EventSource`, `sendBeacon` or form
submission, and so no way to reach this tool's API.

## Services

The dashboard can bring the app under review up and down. A repo declares
its services in `.eyeball/services.json`, which the coding agent writes:

    {
      "services": [
        {
          "name": "web",
          "start": [
            {"cmd": "docker compose up -d db", "cwd": "../infra"},
            {"cmd": "python manage.py migrate"},
            {"cmd": "daphne -p 8082 app.asgi:application"}
          ],
          "stop": [
            {"cmd": "docker compose down", "cwd": "../infra"}
          ],
          "cwd": ".",
          "url": "http://localhost:8082",
          "env_file": "config/.env.local",
          "instructions": "Django + channels. Needs the db container up."
        }
      ]
    }

The strip under the dashboard header gives each service a button, a status,
the commands to run it by hand, and an Edit .env button. Status comes from an HTTP probe of
`url` — anything answering, including a 500, counts as up, because an app
that is up and broken is the thing you are about to look at.

Start steps run in order and each must succeed before the next: one that
fails aborts the sequence, and nothing already done is undone, because
eyeball never reverses something it was not told how to reverse. Stop steps
run in order too, but a failing one does **not** abort the rest — the point
of a stop is to get the service down, and a later step may still manage it.
The last start step is the only one allowed to keep running: a foreground
dev server stays alive and eyeball holds it, while a command like
`docker compose up -d` returns and the probe decides when the service is up.
A last step that exits zero is success, not a crash.

Each service also gets an **Edit .env** button, including one with no start
or stop button at all — a backend in another repo, declared purely for this.
It opens the file `env_file` names, or `<cwd>/.env` by default, as one row
per assignment: the key, the value masked until you ask to see it, and edit
and delete. A file that does not exist yet opens as one empty row, so the
first thing you can do is create it.

An edit rewrites exactly one line. Comments, blank lines, ordering, `export`
prefixes, quoting style and line endings are all left as they were, because
the writer never rebuilds the file from what it parsed. A value it cannot
safely rewrite — one that spans lines, like a PEM key, or one a later
assignment overrides — is shown with the reason rather than hidden or
mangled. Writes keep the file's permissions, create at `0600`, and follow a
symlink rather than replacing it.

The path is never sent by the browser: the request names a service, and the
file comes from `services.json`, confined to the repo root, the service's
`cwd`, or a step's `cwd`. A change reaches a running service only when it
restarts, and the modal says so.

Services are started detached and survive `eyeball serve` restarting: the
buttons keep working, because eyeball re-adopts them by pid **and** by
recorded start time, so a recycled pid can never be signalled by mistake.
Quitting eyeball leaves them running, and says which ones. Nothing about
their survival depends on how eyeball's own process ends — SIGKILLing
`eyeball serve` itself is fine for the services. What is lost, on any
exit including a clean one, is the exit code of a service that happens to
die in the same narrow window eyeball itself is going down: eyeball stops
watching for it on the way out, so whatever reaps that service next (init,
or eyeball's own re-adoption on the next restart) has no code to report,
just the log file and an "exited" status.

Eyeball signals only processes it started itself. It will, though, *stop*
services it did not start: if the repo declares stop steps, clicking Stop
runs them, which is the only way to stop a container and works just as well
on something you launched in your own terminal. A service with no stop steps
and no process of ours gets no button at all: the row says to stop it where
you started it, which is the whole of what eyeball honestly knows.

When eyeball does hold a process of its own and the stop steps leave it
alive, it escalates to killing that process's group — but only that one,
and only because it spawned it.

Logs go to `.eyeball/logs/<name>.log`, tailed in the panel.

## The one guarantee

**Nothing an agent is given can mark its own work verified.** There is no
MCP tool that sets a task to `passed` and no MCP-reachable argument that
does, `store.set_verdict` refuses any actor that is not a human, and the
installed skill forbids agents from reaching the dashboard's HTTP endpoint
by any other route. Agents file tasks, read verdicts, and reopen tasks
after fixing them. Closing the loop is yours.

What that does *not* claim: an agent with a shell can `curl` the dashboard,
and no design can stop it — a token in the page is a token it can read. The
guarantee is that nothing hands it that capability and the skill tells it
not to, which is the same footing as every other thing you trust an agent
not to do. The mutating endpoints do require a non-safelisted header, which
closes the drive-by case: a page you happen to have open cannot clear your
queue on a well-known localhost port.

Nor does it claim that clicking Start is free of trust. That button runs a
command an agent wrote into `.eyeball/services.json`. This grants no new
capability — an agent with a shell can already run anything, and `.mcp.json`
already makes you trust an agent-touched file that executes — but the click
is yours, so the panel shows the exact command next to the button rather
than hiding it behind a label. Read it before you press it, the same way
you would read a PR that touches CI.

## Development

Work on eyeball itself from a clone of this repo, where `uv sync` gives you
the dev environment and `uv run eyeball …` runs the working tree:

```bash
uv sync
uv run pytest              # backend
cd web && npm test         # frontend logic
cd web && npm run build    # rebuild the dashboard into src/eyeball/static/
```
