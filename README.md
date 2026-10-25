# Eyeball Tracker

A per-repo queue of things a human needs to look at in a browser, shared
between coding agents and the person reviewing their work.

An agent finishes a feature it cannot see. It files an eyeball task: a page
to open, one thing to check, and why. You clear the queue whenever you like
— no AI session required. When you fail something, your note becomes a
scoped bug report the agent reads at the start of its next session.

## Where it fits

Brainstorming decides what to build; eyeball keeps track of whether it was
built right.

When the idea is still vague, a brainstorming workflow (questions, competing
approaches, mockups to point at) is the right tool: it is how you find out
what you want. Once something exists, eyeball takes over. Every "go look at
this" becomes a numbered task with a checklist, your pass or fail and its
note are recorded on it (pinned to the exact version, for a hosted preview),
and the history stays with the repo — so
neither you nor the next session has to remember what was approved, what was
rejected, and why.

Use both: brainstorm when you need to, and ask for previews and reviews when
there is something to look at.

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

The terminal needs a WebSocket implementation, which is why `websockets` is
a declared dependency — the base `uvicorn` install does not include one.

```bash
# 2. in each repo you want to track
cd ~/code/my-app
eyeball init
eyeball serve                           # dashboard on http://localhost:7317
```

`init` creates `.eyeball/`, installs the agent skill into
`.claude/skills/eyeball/`, registers the MCP server in `.mcp.json` as
`eyeball mcp`, and adds a SessionStart hook that tells every new agent
session what is outstanding, a Stop hook (`eyeball reply`) and a Notification
hook (`eyeball notify`, matcher `permission_prompt`) that feed the phone app
(see Phone buzzes), plus an `eyeball handoffs` hook that carries the results
of [interactive commands](#interactive-commands) back to Claude. It merges into existing config files, and
skips — loudly — any it cannot parse. Safe to re-run.

To upgrade after pulling: rebuild the dashboard and `uv tool install . --force`.

## Commands

| Command | What it does |
|---|---|
| `eyeball serve` | Starts two servers: the dashboard (`port`) and the preview host (`preview_port`), both from `.eyeball/config.json`. Give each repository its own pair (say 7327/7328) so two dashboards never collide. If the configured pair is busy, serve moves to a spare pair (57317/57318, 57327/57328, …) and says so — except with `--port`/`--preview-port`, `--tester`, `--probe` or TLS, where it fails instead, because a tester's firewall, a phone or a tailnet rule names that exact port. Also opens the owned browser window — see [The owned browser window](#the-owned-browser-window). |
| `eyeball mcp` | MCP stdio server. Started by your agent, not by you. |
| `eyeball mcp --screener <batch>` | The screener's report server for one batch. Started by eyeball, not by you. |
| `eyeball digest` | Prints outstanding eyeballs. Always exits 0. |
| `eyeball init` | Sets up a repo. Safe to re-run. |
| `eyeball serve --terminal` | As above, plus a terminal window in the dashboard. Off by default — see [The terminal](#the-terminal). |

## Tiers, roles and duties

Eyeball sits on any repo, so the repo describes how its checks vary. The
agent proposes, you agree, and it writes the declaration to
`.eyeball/config.json` with `declare_eyeball_dimensions` (each list or map it
is given replaces the whole one, so the agent reads the file first). It never touches
eyeball's database; tasks are stored against the description.

Plain roles, as before:

```json
{ "roles": ["guest", "customer", "admin"] }
```

Or, when a workplace names its own roles and only the permissions matter,
ordered tiers plus duties. A duty maps to the lowest tier where it exists.
A gym-management app:

```json
{
  "tiers": ["free", "extra", "pro", "max"],
  "duties": {
    "classes": "free",
    "bookings": "free",
    "coaching": "pro",
    "analytics": "max"
  }
}
```

A repo declares roles or duties, never both. Everyone in a gym may
book a class and check members in; once it is booked, only
someone with the classes duty may edit it. The agent files that as one
task per tier it applies to, with no duties for the first and
`duties=["classes"]` for the second. A coaching check exists only from `pro`.
Tasks name duties, never an invented persona.

The queue, on the dashboard and in the mobile app, is grouped by tier and
then by who, with labels like `Max · employee with bookings + coaching duties`
and an `Any tier` group for checks that do not depend on the plan. You sign
in once per group and work through it. Groups with no checks are hidden, and
a repo that declares nothing shows one flat list. A row of route chips, one
per page, filters every group at once: several can be on, tapping an active
chip turns it off, and none on means no filter. Logins for the test
accounts are passed to you in the room chat, never stored in a task.

Removing a tier, role or duty is refused while open tasks use it; verified
tasks keep their value under an "(undeclared)" label. Tasks filed with the
old paid flag appear as tier `paid` until the agent re-files them under your
own tiers. The tester token sees the queue but cannot change the
declaration.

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
          "health_beat": "http://localhost:8082/healthz",
          "env_file": "config/.env.local"
        }
      ]
    }

The strip under the dashboard header gives each service a button, a status,
its live log, and an Edit .env button. Status comes from an HTTP probe of
`health_beat`, or of `url` when the service declares no health beat — anything answering, including a 500, counts as up, because an app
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
symlink rather than replacing it — a deliberate choice the docs strip below
also makes for its reads: a `CLAUDE.md` or memory file that is itself a
symlink is followed to wherever it points, same as here. Planting such a
link needs write access to the repo or the memory directory, and an agent
with that access already reads the target directly, so following it grants
nothing an agent with a shell doesn't already have.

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

`container` (optional): for a service eyeball does not start that runs in
Docker. The services panel then shows `docker logs` for that container
instead of eyeball's own log. Use the exact container name (`docker ps`):

```json
{"name": "backend", "start": [{"cmd": "docker compose up -d"}],
 "url": "http://localhost:8000", "container": "myapp-backend-1"}
```

The user running eyeball needs access to docker (the `docker` group).
A process left running in a plain terminal tab has no log eyeball can read;
start it under `tee`, tmux or Docker instead.

## The docs strip

A strip above the queue lists the same things a coding agent reads at the
start of its session: this repo's `CLAUDE.md` and its project memories, and
the same for each declared service. The roots are not free-form — they are
the repo the strip runs from, and the cwds `services.json` already
declares — agent-written, human-confirmed before it's written — each
promoted to its git toplevel, because a declared `apps/api` means the agent
works in that repo and `CLAUDE.md` lives at the top. Per root, only
`CLAUDE.md` and the memory directory's own `*.md` files are read — nothing
above a toplevel, nothing else inside one.

Each doc is a chip, grouped under its scope — the repo, or a service by
name — titled from a memory file's own frontmatter where it carries one.
It is a viewer: clicking a chip opens the doc in a modal, and there is
nothing on the strip to edit or write back.

The doc still has to be trusted the way a hosted preview does, and for the
same reason: it is agent-authored content a human is about to open on the
strength of an agent's word that it is worth reading. So it renders on the
preview origin, not the dashboard's — the same jail hosted previews use —
in a sandboxed iframe with no `allow-same-origin`, and the markdown itself
is parsed with raw HTML disabled, so a `<script>` tag sitting in a memory
file arrives on the page as escaped text, never as a tag. Rendered
unsanitized on the dashboard, that markdown would be an XSS running on the
dashboard's own origin — able to click Pass on a task itself. The listing
API strips paths and roots before it answers, too: a chip's whole address,
as far as the browser knows, is an opaque id, and resolving one is a fresh
discovery pass on every request rather than a lookup into stored state, so
a file that has since been deleted 404s honestly instead of serving a
registry ghost.

## The screener

Every pending task gets a checkbox, the queue header gets a select-all, and
picking at least one turns on an **"Eyeball with Claude (n)"** button. Click
it and eyeball spawns a Claude session — one browser, one batch, however
many tasks you selected — to open each task's URL, check what
`what_to_check` says, and report back.

`screened` is what that report can produce: a status of its own, sitting
between `pending` and the verdicts, not a verdict itself. It is a pre-check,
not a pass — treat a screened task exactly like a pending one until you
have looked yourself. Only you set `passed`. Editing the task, or an agent
republishing a preview onto it, knocks it straight back to `pending`,
because whatever the screener saw is no longer what is there.

The session cannot reach past looking, reporting, and starting what it
needs. Its `claude -p` process runs with `--strict-mcp-config` and exactly
two MCP servers: a Playwright browser, and `eyeball mcp --screener
<batch>`, a server scoped to that one batch's task ids with two tools —
`report_screening`, which cannot write a task past `screened`, and
`ensure_service`, which starts a declared service through the same route
as your Start button (never stops one) so a task whose app is down gets
brought up instead of written off. Bash and every other built-in tool are
explicitly denied, not merely unlisted.

The session also holds two harness tools — `ListAgents` and
`SendMessage` — so it can discover other live Claude sessions on the
machine and ask one to bring an app up or answer a question it cannot
judge alone. Everything the screener *sends* is hard-logged by the
runner straight off the session stream, not taken on the screener's word
for it, and shown as a collapsible bridge log under the last-run line.
The audit is asymmetric and openly so: a reply is not itself part of
that stream, so what the screener *heard* only surfaces where it quotes
the reply back into a task's report; on the other end, the session it
messaged shows the exchange to whichever human is watching it, as it
happens.

The browser is deliberately *not* walled off from the dashboard: screening
happens in the window you are watching, tasks open as tabs beside your
queue, and a task about eyeball's own UI is as screenable as any other.
What stops a page-driving screener from passing its own assignment is the
store: while a batch holds a task, the verdict and archive routes refuse
everyone — you included — until the batch settles. Tasks are screened
strictly one at a time, in the order you selected them.

A finished batch shows a one-line summary: total tokens and cost, read
straight off the session's own `stream-json` output, and context-fill —
how full the model's context window got — as a percentage. Behind that
line sits a rough, `~`-labelled per-task split, attributed by which task's
report call closed out a run of turns; it is an estimate, because the
session reads the whole prompt once and interleaves work across tasks, and
it is labelled as one rather than shown as if it were exact.

### The owned browser window

By default `eyeball serve` opens its own Chromium: an app-mode window, no
tab strip, on a profile dedicated to eyeball and never your daily browser.
Screening then happens inside that window, in front of you, rather than in
a headless browser you cannot see. Pass `--no-window` to refuse it; without
a display or without a Chromium-family browser on `PATH` it falls back the
same way on its own, printing the dashboard URL with a one-line reason.

The window's lifetime is coupled to serve's in both directions. Closing the
window is the same as Ctrl+C on the terminal: services keep running, and a
screening batch in flight is killed, with whatever it had not yet reported
backfilled `could_not_check`. Serve shutting down closes the window in
turn.

## Remote access

`eyeball serve --host 127.0.0.1` (the default) needs nothing beyond this
section: loopback is trusted, as ever, and none of what follows applies.
`eyeball serve --host 0.0.0.0` turns on a token, because a dashboard that
can clear your queue is now reachable by more than the machine it runs on.

The supported posture is `--host 0.0.0.0` behind a private, encrypted path
— Tailscale, WireGuard, or any TLS tunnel — with eyeball's token as the
lock on the door at the end of it, not the encryption itself: bind
`0.0.0.0`, reach it over the tunnel at whatever address that gives you (a
Tailscale box's `100.x.x.x` tailnet address, say), and the token guards
every client that isn't loopback, tunnel or not. Binding a specific
non-loopback IP instead — `--host 100.x.x.x` to name only the tailnet
address, rather than every interface — is not supported in plain http mode:
it unbinds `127.0.0.1` entirely, and three local flows depend on something
listening there — the screener's own browser loading preview URLs over
loopback, `ensure_service` probing loopback to find services eyeball
already started, and the owned window `serve` opens, which connects to
`--host` directly and so would arrive from a non-loopback address and hit
the login page on every restart. `--host 0.0.0.0` keeps the loopback
listener alongside the public one, so all three keep working exactly as
they do today; let your firewall or tailnet ACLs be the reach limit, not a
narrower bind address. The supported way to get a specific bind is TLS
mode, below, which keeps its own plain-http listener on loopback.

How it works: on a non-loopback bind, serve loads or creates
`.eyeball/remote_token` — written `0600` from the first byte, reused across
restarts — and prints a login URL next to the dashboard and preview URLs it
already prints:

```
Eyeball dashboard on http://0.0.0.0:7317
Previews served on   http://0.0.0.0:7318
remote login:        http://0.0.0.0:7317/login?token=…
```

Reach those from the tailnet (or tunnel) address instead of `0.0.0.0`
itself — `0.0.0.0` means "every interface this machine has," not an
address anything else can dial. When the machine is on Tailscale, serve
prints its `100.x.y.z` tailnet address in place of `0.0.0.0` for you.

Pass `--allowed-host` (see [The terminal](#the-terminal)) and the URLs are
printed with that name in place of `0.0.0.0`, which saves rewriting them by
hand on a phone:

```
Eyeball dashboard on http://yourbox.tailnet.ts.net:7317
Previews served on   http://yourbox.tailnet.ts.net:7318
remote login:        http://yourbox.tailnet.ts.net:7317/login?token=…
```

Only a wildcard bind is substituted, and only the first name given. A
specific `--host` is an address you chose and can dial, so it is printed as
you typed it. Note the scheme: eyeball speaks plain **http**, so a browser
that quietly upgrades to `https` reaches nothing — a TLS handshake into a
plain HTTP server shows up as `Invalid HTTP request received` in the serve
log, not as a refusal from any of eyeball's own guards.

Opening that URL, or posting the token into the plain form `/login` serves
otherwise, sets one cookie that covers both the dashboard and the preview
port — cookies aren't port-scoped, and the two ports already share a
browser tab. A request that arrives with neither the cookie nor a
`token=` gets bounced to `/login` on GET or refused outright on anything
else. Loopback clients skip all of this, exactly as before.

To rotate the token, delete `.eyeball/remote_token` and restart serve: the
next non-loopback bind writes a fresh one, and every cookie issued against
the old one stops working.

Four honesty notes, worth reading before you point this at a real network:

- The token file sits in the repo, readable by any local agent — which
  grants it nothing new: a local agent can already `curl` loopback with the
  same guard header the dashboard's mutating endpoints already require. The
  token's threat model is the network, not the machine.
- Eyeball still speaks plain HTTP. The token is a lock, not a cloak: on an
  untrusted network it travels visibly. Pair it with the Tailscale/WireGuard
  path above, or any TLS tunnel — binding to a hostile network without one
  is the same class of choice the `--host` flag already lets you make.
- The guard header keeps its CSRF role unchanged; the login cookie is
  authentication layered on top of it, not a replacement for it.
- With `--terminal`, the remote token stops guarding a review queue and
  starts guarding a shell on this machine. Two things follow. A tailnet
  ACL restricting who can reach the dashboard's port stops being optional
  — a tailnet is a device perimeter, not a person perimeter, and by
  default every node you own can reach every port on every other one. And
  `tailscale funnel` must never be pointed at this port: `serve` keeps
  traffic inside the tailnet, `funnel` puts it on the public internet with
  the token as the only lock left.
- Eyeball checks the `Host` header on every `serve`, terminal or not, and
  refuses a name it does not serve under. That is the only defence there
  is against DNS rebinding — a page you visit pointing its own domain at
  this machine, which the browser then treats as same-origin with
  eyeball. Loopback needs no login, so without the check that page could
  read and pass your queue, read your tracked source through the Files
  routes, and with `--terminal` run commands. The practical consequence:
  reach a remote dashboard by IP (`http://100.x.y.z:7317`), not by a
  MagicDNS, tunnel or other DNS name, unless you say so — loopback names
  and the host you bound to are the only ones accepted by default, because
  no allowlist can tell an arbitrary name from an attacker's on its own.
  `--allowed-host` (repeatable) adds exact names to that list:

  ```
  eyeball serve --host 0.0.0.0 --allowed-host yourbox.tailnet.ts.net
  ```

  This is no weaker than the IP-only default — rebinding needs a domain
  the attacker controls, and that domain is never the one you typed on
  your own command line. It is exact-name matching only: no wildcards,
  no `*.ts.net`, and an empty or wildcard-looking value refuses to start
  rather than being admitted as something it isn't. A name that is not
  on the list gets `421 Misdirected Request`.

### Who's at the door

A valid token is not enough from another machine: each browser or phone
must also be approved. The first time a device shows a good token it waits
on a "Waiting for the owner" page, and the Devices panel on the dashboard
lists it as pending (with a push to your phone if Buzz is on). Name it and
choose **Allow**, or **Deny** to keep it out. A device that comes back after
ten minutes of silence is mentioned in the panel.

- **Forget** removes a device and cuts any stream it has open; it has to
  be approved again to return.
- **Rotate** makes a new token of one kind (owner, tester or probe), shows
  it once, and forgets that kind's other devices. Everyone else on the
  old token is signed out; the device you rotated from stays signed in.
- Scanning the Connect phone QR code approves that phone automatically:
  the code in the link works once and expires after ten minutes. Nothing
  else is ever approved without you.
- Requests that arrive from this machine, or through a tunnel that forwards
  from localhost, count as loopback: they are the owner and are never asked.
  Use a tunnel that connects from its own address (Tailscale, WireGuard),
  not one proxying from this host.

### Sharing with a tester

`eyeball serve --host 0.0.0.0 --tester` also prints a **tester login** line.
The tester token (`.eyeball/tester_token`, 0600; delete it and restart to
rotate) opens tasks, previews, screenshots, docs, service status and logs,
and verdicts — recorded as *tester*, and shown that way on the dashboard.
It never opens the terminal (even with `--terminal`), service start/stop,
the env editor, archive, screener runs or config changes. Those are refused by the
server, not just hidden. Of the services, a tester sees only each one's
name, state, URL and log: no commands, paths or failure detail.

**Sharing with testers.** A tester sees only the tasks you have shared, and
so does the probe token; you always see everything. Every task starts
unshared, including every task that existed before this feature. Sharing
is a server rule, not a dashboard filter: an unshared task is missing from
the tester's list, counts, live updates, screener progress and screenshots,
and opening or judging it by id gets the same "no eyeball task" answer as an
id that does not exist. Reopening, editing or republishing a task keeps it
shared. The owner shares and unshares with `POST /api/tasks/share`
(`{"ids": [...], "shared": true}`, at most 1,000 ids at a time).

- Logs can contain whatever a service prints, secrets included; a tester
  reads them.
- The tester can read every doc the docs strip shows: this repo's
  CLAUDE.md and Claude memory files, and those of repos a service runs in.
- Verdicts keep only the latest one, so a tester's verdict replaces an
  earlier owner verdict on the same task (shown as "Verdict by a tester").
  A probe-token verdict is recorded as the probe token's ("Verdict by the
  probe token") and likewise replaces an earlier owner verdict.
- Requests from this machine itself are always the owner. Reach eyeball
  over a network tunnel (Tailscale, WireGuard), never through a reverse
  proxy running on the same host — that would make every visitor the owner.
- `--tester` needs a non-loopback `--host`. Without the flag, a leftover
  `tester_token` file grants nothing.

### Probe token

`eyeball serve --host 0.0.0.0 --probe` also prints a **probe login** line.
Probe tasks (`kind="probe"`) ask a person to step around the UI, for
example by running a request from the browser's developer console against
their local dev server, to confirm the backend refuses what the frontend
never shows.

- The probe token (`.eyeball/probe_token`) has the tester's rights and also
  sees probe tasks. Delete the file and restart to rotate it.
- `--probe` is independent of `--tester`: either, both, or neither can be on.
- The tester token never receives probes. A tester can tell hidden tasks
  exist (gaps in task ids) but never what they say.
- Probes are human-only: the screener refuses them.

### The room

Each repo has one chat room between you and the testers and probes you have let in: short text messages and voice notes of up to two minutes. Everyone allowed in can read it, post, and delete their own messages; you can delete any message or clear the whole room (`DELETE /api/room`, owner only). Voice notes are stored as `.m4a` files in `.eyeball/room/`, which is private to you.

A message from a tester buzzes your phone as "Message from {project}" while the Buzz switch is on. The push never carries the text, and a message marked secret is never shown in a preview or the inbox.

### TLS

TLS mode serves the dashboard and the previews over https, which a phone
needs before its browser will allow the microphone (see Voice input under
The terminal). It is built for a Tailscale certificate, though any
certificate that matches the name you reach the box by works.

```bash
sudo tailscale cert <machine>.<tailnet>.ts.net
sudo chown "$USER" <machine>.<tailnet>.ts.net.crt <machine>.<tailnet>.ts.net.key
eyeball serve --host 0.0.0.0 --terminal --voice \
  --allowed-host <machine>.<tailnet>.ts.net \
  --tls-cert <machine>.<tailnet>.ts.net.crt \
  --tls-key <machine>.<tailnet>.ts.net.key
```

`tailscale cert` run under `sudo` leaves the key root-owned and mode 0600,
which `serve` (running as you) cannot read, hence the `chown`. Alternatively,
run `sudo tailscale set --operator=$USER` once, and from then on
`tailscale cert <machine>.<tailnet>.ts.net` works without `sudo` and writes
files you own.

`--tls-cert` and `--tls-key` can instead be `tls_cert` and `tls_key` in
`.eyeball/config.json`; the flags win when both are set. Like `voice`, these
are server-only keys: the dashboard's settings save neither returns nor
erases them, and no HTTP request can change them. `serve` refuses to start,
before it binds anything, if only one of the two is given, if either file is
unreadable, if `--host` is loopback, or if there is no `--allowed-host`. The
first `--allowed-host` must be the certificate's name; it is also the host
in the URLs `serve` prints.

What it binds: https on the machine's Tailscale address (with
`--host 0.0.0.0` that is looked up for you; pass `--host <ip>` to name an
address yourself), and plain http on `127.0.0.1` only, for both the
dashboard and the previews. Nothing binds `0.0.0.0`, so nothing is
reachable on the LAN without Tailscale. The loopback listener is why the
screener, `ensure_service` and the owned window keep working here where a
bare specific `--host` would break them. Ports never move to a spare pair
in this mode: a phone and your tailnet ACL name exact ports, so if the pair
is taken, `serve` fails instead of wandering. Allow the same port numbers
over https in the ACL that you allowed over http.

Tailscale certificates last 90 days. Run `tailscale cert` again before the
old one expires and restart `serve`; it reads the files once at startup.

Two limits worth knowing:

- A phone that went to sleep can leave an idle https connection open, and
  on Ctrl+C `serve` waits for it to close. That wait can run to about 30
  seconds before shutdown finishes.
- A task with no hosted preview shows its `base_url` in the preview frame,
  and an https dashboard blocks that frame as mixed content when the URL is
  plain http. Use Open ↗ to open it in its own tab. Hosted previews and
  docs are served over https too and load normally.

## Mobile app

`mobile/` is a small Expo app for clearing the queue from a phone on the
same LAN. It does three things: lists the checks awaiting review (pending
and screened), opens one to read what to check, and passes or fails it
with a note. A fail needs a note, the same rule as the dashboard.

To connect it:

1. Serve with `eyeball serve --host 0.0.0.0`, which turns on the token.
2. In the app, enter the dev box's LAN IP, the port (7317 unless serve fell
   back to another one), and the token from `.eyeball/remote_token`.

The dashboard's Connect phone button is the quicker way: it shows a QR
code, you open it with the phone camera, and the app asks to confirm
before adding the server. It needs the server bound to a non-loopback
host (`--host 0.0.0.0`); otherwise the button says so.

The app keeps one tab per repo. Each tab shows a badge for the checks
awaiting review and is polled in the background while the app is open, so
a tab you are not looking at still updates. A tab whose server is stopped
shows offline; one whose token was rejected says so. `+` adds a server by
hand, and long-pressing a tab removes it.

By default the app talks plain HTTP, so the token crosses the LAN
unencrypted. Use it on a network you trust, or over Tailscale, which
encrypts it. On iOS any
address works: an IP, a `.local` name, or a tailnet name such as
`yourbox.tailnet.ts.net` (builds before 2026-10-13 accepted only an IP or
a `.local` name on the LAN).

For a server in TLS mode (see Remote access), type `https://<name>` in Host,
for example `https://yourbox.tailnet.ts.net`. With no scheme the app tries
https first. The app needs its update before TLS is switched on: a build
without it cannot connect to an https server. After switching TLS on,
re-enter the host as `https://<name>` in the app: a connection saved
earlier keeps dialing http.

On a tablet (window 768pt or wider) the queue and the check sit side by side,
and a verdict moves on to the next check. Phones stay portrait. The tester
token works here too, with a *tester* pill in the header. Tablet support needs
a new EAS build (`supportsTablet`, `expo-screen-orientation`); an OTA update
won't deliver it.

JavaScript-only changes ship over the air: `eas update --channel preview`
from `mobile/`. That needs a build that includes `expo-updates`; builds
made before it need one more `eas build` first, and native changes still
need a new build.

Development (inside `mobile/`): `npm test`, `npm run typecheck`. Builds go
through EAS (`npx eas-cli@latest build --profile preview`), using internal
distribution: an ad-hoc build for registered iPhones and an APK for
Android.

### Talking to Claude

When `eyeball serve` runs with `--terminal --voice` and Claude is running
directly in an eyeball terminal, the owner's Catch up screen shows a card
for that repo with a red record button. If the repo has more than one
Claude session, pick one first. Tap to record and tap again to stop; the
message waits for you to `Replay` it, `Send` it, or `Discard` it. Nothing
is uploaded until you press `Send`. The server transcribes the message and
types it into the session. If sending fails, the recording is kept so you
can try again. The tester and probe tokens never see the card.

A native app has no secure-origin rule for the microphone, so this works
over plain http on the tailnet as well as over https. Going to the
background while recording discards the recording; one waiting for review
is kept. A recording stops at 5 minutes and waits for review.

Claude running inside tmux or screen is not detected, so its session does
not get a card. The app has no terminal view; the desktop dashboard still
has one.

### Spoken replies

`eyeball init` installs an async Stop hook that runs `eyeball reply`, so a
repo set up before this feature needs `eyeball init` run again. The hook
posts the reply to the eyeball terminal session Claude is running in, and
does nothing for Claude outside an eyeball terminal. In the app, finished
replies appear in Catch up; tap one to hear it. Code blocks and tables are
not read out: the voice says "See code block N" (or "See table N") and
stops, and Continue resumes. Copy copies the block; Replay restarts the
reply, Skip moves past the part being spoken, and Close ends it.

Only the owner token hears replies. The live ones stay in server memory, the
last 20 per session, and are gone when the session ends or eyeball restarts
(replies kept for the phone are separate; see Phone buzzes).
The hook posts to `127.0.0.1`, so a non-TLS bind to a specific address
(for example `--host ::1`) leaves replies silent; use `0.0.0.0` or TLS.

It needs a new app build for the native modules `expo-speech` and
`expo-clipboard`; an OTA update won't deliver it. On iPhone, replies play
even in silent mode.

### Phone buzzes

The phone buzzes `Reply from <repo>` when Claude finishes in an eyeball
terminal session, and `Permission asked from <repo>` when Claude has waited
on a permission prompt for about 6 seconds or more (Claude Code's own
delay). The push goes through Expo's push service, so the server needs
outbound internet. It carries that line, the phone's Expo push token, the
server's id, the kind of item (reply or permission) and a sound setting;
the reply text and the permission message stay on the server.
Nothing plays until you tap.

Only Claude sessions started in the dashboard's terminal report: they are
the ones given the reply environment variables. `eyeball init` installs the
Notification hook (`eyeball notify`, matcher `permission_prompt`) next to
the Stop hook (`eyeball reply`); run `eyeball init` again in repos set up
before this feature.

The dashboard's *Buzz my phone* switch (owner only, on by default, saved as
`buzz` in `.eyeball/config.json`) turns it off while you are at the desk:
no pushes are sent and nothing is kept for later, so the app's Catch up
screen gets no replies while it is off.

The catch-up screen (the icon in the tab row, with the total waiting; a
notification tap opens it) lists what you missed, grouped by repo:
permission requests first, replies newest first. Tap a reply to play it, or
Dismiss it; a reply played to the end leaves the list. A permission item
shows what Claude is asking; answer it at the desk. The server keeps up to 20 waiting
replies per repo, and they survive a restart. Dismissed items are deleted
a week later.

The app registers for buzzes per owner repo and asks for notification
permission once. Removing a repo tells its server to stop.

One-time setup for builds: add push credentials in EAS (`eas credentials`:
an APNs key for iOS, an FCM V1 key for Android), then make a new build.
`expo-notifications` is native, so an OTA update can't add it.

## The terminal

`eyeball serve --terminal` puts a shell in a Terminal window, opened from
the dock at the bottom of the dashboard. It opens in the project root — the directory holding
`.eyeball/`, `.claude/` and your git checkout, which is where `claude`
expects to run — and it is a real PTY, so Claude's TUI, Ctrl-C, and job
control all work.

Sessions outlive the browser tab. Start Claude on your laptop, close the
lid, open the dashboard on your phone, and you are back in the same
session with its scrollback; the running process never knew you left.
Attached clients are mirrored rather than isolated — everyone attached
sees the same output and can type — and the pty takes the smallest
attached client's size; a laptop and a phone attached together is the
common case, not a limit, and the sizing rule works the same over any
number of clients, reflowing the largest view down to the smallest rather
than wrapping unreadably on the smallest. A resize message outside sane
bounds is clamped, not rejected, so a stray value from the browser can't
crash the pty; one that isn't a number at all is dropped whole rather
than read as a request for the smallest terminal there is, since one
client's size is every attached client's size.

A viewer that stops draining its output — a tab backgrounded on a slow
connection, say — is dropped rather than allowed to stall the pty for
everyone else attached to it: its socket is closed with code 1013, the
session keeps running untouched, and the terminal window shows a Reattach button
in its place. That is a different event from the session ending, and the
terminal window tells the two apart rather than presenting a dropped viewer as a
dead shell.

A session with nothing attached and no output for eight hours is closed;
a session whose shell has exited stays listed for a minute so you can see
how it ended. Neither is a timer: both are checked the next time the
dashboard asks for the session list, which is the honest way to read it —
a session nobody's dashboard ever queries again lives, idle, until
`eyeball serve` itself exits.

Sessions do not outlive `eyeball serve`: stopping eyeball sends SIGHUP to
every session — what a closing terminal sends, and what an interactive shell
already knows how to handle — then SIGKILLs whatever is left five seconds
later, the same grace-then-SIGKILL shape the services eyeball supervises get,
though those start with SIGTERM instead. Every session closes at once rather
than one after another, so four stubborn shells cost one five-second grace
and not twenty.

"Every session" means the whole terminal session, not just the shell:
`sleep 60 &` and anything else you backgrounded goes with it, because a
shell puts each background job in its own process group and signalling the
shell's group alone would have left them running under init. Three things
this does not cover, and they are worth knowing:

- a `SIGKILL`ed `eyeball serve` runs no cleanup at all and orphans
  everything, sessions and background jobs alike;
- on a system with no `/proc` — macOS — the session cannot be enumerated,
  so the shell dies and its background jobs do not;
- a process that has deliberately left the session (`setsid`, `nohup`
  patterns, a daemon that daemonises properly) is no longer part of it,
  and eyeball does not chase it.

At most ten sessions exist at once. An eleventh open attempt is refused,
409, with the message the terminal window shows verbatim: "10 terminal sessions are
already open. Close one before starting another." (Handed-over command tabs,
described under [Interactive commands](#interactive-commands), count toward
the ten, but a finished one is dropped to make room before anything is
refused.) The × on a session's tab
is how you make room — it closes that session outright, no confirmation,
the same SIGHUP-then-SIGKILL as `eyeball serve` stopping, just aimed at one
session instead of all of them.

Collapsing the window to the dock disconnects this viewer only; sessions
keep running and reattach when you open it again. Making the window bigger
also makes the text bigger, and the session is told its new size.

Each session writes `.eyeball/logs/terminal-<id>.log`, mode 0600, capped
at 16 MB with a marker line when a session's output is long enough to hit
that cap. It records output, not keystrokes — output is the honest record
of what happened, and logging what you type would capture what you enter
at prompts that do not echo. **It does contain any secret that was ever
displayed on screen.**

The flag is a flag and not a `config.json` key on purpose: config is
writable over HTTP, so a key would mean the capability to spawn shells
could be switched on by a request. Only whoever starts `serve` decides.

With `--terminal` on, `serve` prints a warning next to the dashboard URLs
saying that anyone who can open the dashboard can run commands on this
machine — and, on a non-loopback bind, a second line that this includes
every device that can reach the host, pointing at tailnet ACLs as the
restriction. If you start `--terminal` and do not see those lines, look
again; they are expected, not an error.

### Interactive commands

Some commands cannot run inside Claude's own shell: `sudo`, a password
prompt, `ssh` asking for a passphrase, a login that opens a browser. With
the terminal on, Claude can hand such a command to you instead of printing
it for you to copy. It calls the `open_interactive_command` tool with the
command, a one-line reason and its working directory, and carries on with
whatever else it can do.

A new tab opens in the Terminal window (and the window opens if it was
closed) showing the command and the reason. **Nothing runs until you press
Enter**; the prompt reads `Enter to run, Ctrl-C to cancel`. Only Enter on
its own counts: anything typed before the prompt appeared is discarded, and
a line with other text on it is refused with a reminder, so keystrokes meant
for another tab or a voice message cannot start it. A command or reason
containing control characters (escape sequences, carriage returns) or
invisible formatting characters is refused, so what the tab shows is what
runs. The command then runs on this machine, as you, in a shell of its own,
so it cannot change Claude's environment, and it runs in the directory Claude
asked for when that is inside the repo or one of its worktrees
(subdirectories included; any other directory is refused). You type your
password or answer the prompt in the tab like in any other.

When the command ends the tab stays open, read-only, with a marker saying how
it ended: its exit status, `cancelled` if you pressed Ctrl-C at the Enter
prompt, or `closed` if you closed the tab before the command finished. The
three are kept apart so Claude never mistakes a cancel for a failure. Eyeball
keeps the exit status and the last lines of visible output (ANSI stripped)
in memory only, so a restart of `eyeball serve` forgets them, and Claude can
read them later with `get_interactive_command`.

How the result gets back to Claude depends on what it is doing:

- **Busy**: the `eyeball handoffs` hook, installed by `eyeball init`, hands
  the result to Claude at its next step, labelled as program output. Repos set
  up before this feature need `eyeball init` run again.
- **Idle**: eyeball wakes Claude with a short message pasted into its
  terminal tab, the same way voice input does. The message never contains
  the command's output; Claude reads that with `get_interactive_command`. The
  wake-up waits while you have typed into Claude's tab in the last 30 seconds
  and while a permission prompt is open there, then tries again. It works only
  while `claude` itself holds the requesting tab: not after it quit, and not
  while it is suspended with Ctrl-Z or running in the background.
- **Interrupted**: if you stop Claude with Esc, its turn ends without the
  event that marks it idle, so no wake-up comes; the result reaches Claude as
  context at its next step instead.

This needs `eyeball serve --terminal` (without it the tool says so) and
Claude running inside a tab of the dashboard's terminal; Claude started
anywhere else is told to print the command for you instead. Handed-over
tabs count toward the ten-session cap. When all ten exist and some are
finished read-only command tabs, the oldest finished one is dropped to
make room; only when every tab is live is a new one refused.

This replaces the old commands companion. Its history under
`~/.eyeball/<repo>-<digest>/commands/` is no longer read or written, and you
can delete that directory by hand.

### Voice input

`eyeball serve --terminal --voice` adds a microphone button to the terminal
window. Record a sentence, and it is transcribed on this machine with
faster-whisper, then pasted into the active session and submitted, so you can
talk to Claude from a phone. The status in the terminal tab bar shows
`sent: …` with what was heard. An empty transcript sends nothing, and the
status says `nothing heard`. The text goes in as a bracketed paste followed by
Enter, so newlines and tabs in a transcript stay inside the paste rather than
acting as keystrokes. Other control characters are stripped.
`--voice` needs `--terminal` and `serve` says so if it is missing.

Browsers only expose the microphone on https or on localhost. On the
laptop, `http://127.0.0.1` works; from a phone you need TLS mode (see
Remote access), and over plain http the button is disabled with a tooltip
saying HTTPS is needed.

eyeball does not depend on faster-whisper. The transcriber is a small worker
run by a Python that has it installed, named in the server-only `voice` block
of `.eyeball/config.json`. Every key is optional; these are the defaults:

```json
{
  "voice": {
    "python": "~/.pyenv/versions/backend/bin/python",
    "model": "Systran/faster-whisper-large-v3",
    "device": "cpu",
    "compute_type": "int8",
    "language": null,
    "expect_language": null,
    "fallback_language": null
  }
}
```

`language: null` lets Whisper detect it. To speak mostly one language and
sometimes another, set `expect_language` and `fallback_language` together,
say `"it"` and `"en"`: a clip detected as anything but Italian is
transcribed again forced to English, which costs almost nothing because
Whisper detects the language before it decodes. A fixed `language` wins
over both. On an AMD card, the ROCm build of CTranslate2 (published on its
GitHub releases page, not on PyPI) also takes `device: "cuda"`. For a GPU, set `device` to `cuda`
and `compute_type` to something like `float16`; that needs a GPU build of
CTranslate2 in the Python you named. The worker loads the model from the
local Hugging Face cache only (`HF_HUB_OFFLINE=1`), so download it once
beforehand. It starts on the first clip, which can take a minute on CPU
while the model loads; after that a clip takes a few seconds on CPU.

Limits: voice is owner only, so tester and probe tokens cannot use it. A
clip is capped at 10 MB, the browser stops recording after 5 minutes, and a
single transcription is given 60 seconds. Audio is written to
`.eyeball/voice/` (mode 0600) only for the length of the request and is
deleted afterwards, success or failure; nothing is kept.

## Files

The dashboard has a `Files` window: the repo's tree with a colour dot per
file type, one-line summaries from `FILETREE.md`, a mark on files whose
summary is stale, and a filter. Clicking a file opens a read-only viewer
window: highlighted code, rendered markdown, images, audio and video.
`.html` and `.svg` files show as source, never run. A check's pane lists its
declared files plus any the check's commit changed but did not declare.

Claude can send you a file. `show_eyeball_file(path, reason?)` takes a
repo-relative file or directory that is tracked and not secret-shaped
(`.env`, keys, `.eyeball/`); anything else is refused with the reason. The
file waits in the catch-up inbox, the phone buzzes "File from <repo>" (when
*Buzz my phone* is on) and opens it, and an open dashboard opens a viewer.
It is read from the sending session's checkout, worktrees included. The
phone app has a Files screen from the queue header, a file screen, check
files, and file rows in catch-up.

This is owner only. Tester and probe tokens never see any of it, and no
longer receive a task's files, commit or branch.

`eyeball init` offers the [filetree plugin](https://github.com/nekocode/filetree-skill)
when the repo has no `FILETREE.md`; it writes the summaries.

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

The guarantee has a sibling now: nothing the screener is given can mark its
own work verified either. `store.record_screening` can never produce
`passed` — its only status effect is `pending → screened` — and that is
enforced in the store itself, the same place the verdict check lives, not
left to whichever caller happens to invoke it. The screener reads
agent-authored pages, so a page could in principle talk it into a rosy
report; that is exactly why its ceiling stops at `screened`, and why the
badge means "pre-checked", never "verified".

Two more honesty notes, same footing as the ones above. First: the
screener's browser can load the dashboard — that is the feature, screening
on your own screen — so a screening session could in principle drive UI it
has no business driving. What it structurally cannot do is close its own
loop: while a batch runs, the store refuses verdicts and archives on that
batch's tasks no matter whose click asks, and `record_screening` still
tops out at `screened`. The rest of the defence is that every tab it opens
is on your screen while you watch. Second: the owned window's CDP endpoint
is a door of the same kind as the `curl` case above — loopback-only, on a
random unpublished port, but reachable by any process on the machine, and
attaching to it drives the dashboard as you. This grants nothing new an
agent with a shell did not already have; it is named here rather than left
implicit. Third: `SendMessage` can reach any live local Claude session, not
only ones eyeball started — including a session in a repo that never ran
`eyeball init` and so carries none of this skill's receiving-side rules
about the bridge. A screener talked into something by hostile page content
could carry that content into a message to such a session. What's accepted:
the harness wraps every cross-session message as untrusted input, never as
consent; the receiving session's own permissions still gate everything it
does about the ask; the human working that session sees it land; and
everything the screener sends is hard-logged verbatim, summary field
included. Weighed against the browser it already had — which could reach
the open internet, not just a local, human-watched session — this is the
better of the two exfiltration channels, not a new worst one. It is named
here rather than left implicit.

## Development

Work on eyeball itself from a clone of this repo, where `uv sync` gives you
the dev environment and `uv run eyeball …` runs the working tree:

```bash
uv sync
uv run pytest              # backend
cd web && npm test         # frontend logic
cd web && npm run build    # rebuild the dashboard into src/eyeball/static/
```
