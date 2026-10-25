# Services panel: remove the dev-server iframe, run the app instead

Date: 2026-08-18
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - `start` and `stop` are lists of steps, and stop steps run (2026-08-18 service command sequences). Start and stop return 202.
> - The `instructions` field, the instructions half and the `Copy stop command` toggle are gone.
> - The strip's own collapse toggle is gone; services live in a floating window (2026-10-01 floating windows).

## Problem

The dashboard frames the page under review in an iframe. For dev-server
tasks that frame renders blank, and the reason is not observable from
JavaScript: browsers fire `load` on an iframe for error documents too, so
an `X-Frame-Options` refusal, a 404, and a dead dev server are
indistinguishable from a successful load. `PreviewPane` already carries a
long comment saying exactly this, plus a 3.5-second timer and an
unconditional "Open ↗" escape hatch built around it. The frame is not
earning the space it takes.

Worse, the most common cause is one the dashboard could actually fix and
does not: the app under review is not running. Today the human finds a
blank rectangle, guesses, switches to a terminal, and remembers which
command starts which service.

## What we are building

Replace the dev-server frame with a services strip: for each service the
repo declares, a button that brings it up or down, its live status, and the
instructions for running it by hand. Hosted previews keep their iframe.

Scope decisions, already settled:

- Only the **dev-server** frame is removed. Hosted previews are served from
  eyeball's own origin under a sandbox, they are not affected, and the
  whole hosted-previews feature stays.
- A repo may declare **many services**. Everything below is per-service.
- Services are declared by the **coding agent** in a file it writes. The
  dashboard reads that file and never writes it.
- Status comes from an **HTTP probe** when a service declares a url, plus
  process state when eyeball owns the process.
- Eyeball spawns services **detached** and re-adopts them after a restart.
- Instructions are always available to **copy** and run by hand, whether or
  not eyeball can run them for you.

## The contract: `.eyeball/services.json`

```json
{
  "services": [
    {
      "name": "web",
      "start": "npm run dev",
      "stop": "",
      "cwd": "apps/web",
      "url": "http://localhost:3000",
      "instructions": "Vite dev server. First run needs `npm ci`."
    }
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Unique. Must match `^[A-Za-z0-9._-]{1,40}$` — it is a URL path segment and a log filename, so it is validated, not trusted. |
| `start` | yes | Shell command. Run as `/bin/sh -c <start>`. |
| `stop` | no | **Display only.** The command a human runs to stop this by hand. |
| `cwd` | no | Directory the command runs in. Relative resolves against the repo root; absolute is used as-is. Defaults to `.`. |
| `url` | no | Probed for status. A service without one (a worker, a queue) reports process state only. |
| `instructions` | no | Short, human-facing prose shown in the panel. |

Unknown fields are ignored, so a newer agent writing a richer file does not
break an older eyeball.

### cwd is set, never concatenated

The executed form passes `cwd=` to the subprocess rather than prefixing
`cd … && ` onto the command string: no quoting to get wrong when a path
contains a space, and the shell string stays exactly what the agent wrote.
The *copied* form is the one that gets the prefix, because that is what a
human pastes into a fresh terminal:

    cd /abs/path/to/app && npm run dev

The resolved absolute path is shown in the panel next to the command, so
the human can see where the thing will run before clicking.

The skill instructs the agent to prefer repo-relative paths and to always
write `cwd` explicitly, even when it is `.`.

### stop is display-only

For a service eyeball started, Down kills the process group; the configured
`stop` string is not executed. This has one honest limit worth stating: a
service declared as `docker compose up` leaves its containers running when
the foreground process is killed, and for that kind of service the copy
affordance is the real answer, not the button. The panel does not pretend
otherwise.

### Failure modes of the file itself

- **Absent** — the strip says no services are declared and points at the
  skill. Not an error.
- **Invalid JSON or invalid schema** — the strip shows one loud line naming
  the parse error and its line number, and no services. Nothing is
  partially applied. This mirrors the posture `eyeball init` already takes
  when it skips a config file it cannot parse.

`.eyeball/` is already fully gitignored, so `services.json`, the state
file, and the log directory need no gitignore changes.

## Status model

Per service:

```
state:      "down" | "starting" | "up" | "exited"
ours:       bool          # eyeball owns a verified live pid
pid:        int | null
started_at: iso8601 | null
exit_code:  int | null    # set only in "exited"
```

- With a `url`: any HTTP response at all — including 4xx and 5xx — means
  `up`. Connection refused, or no answer within a 1-second timeout, means
  `down`. The app being broken is a thing the human is about to look at; it
  is not the same as the app being off.
- `starting` means eyeball spawned it, the process is alive, and the probe
  has not answered yet. With no `url`, `starting` collapses immediately to
  `up`.
- `exited` means eyeball spawned it and the process is gone. The exit code
  and the last log lines are kept until the next start — a dev server that
  dies three seconds in is precisely the case this panel exists for.
- **The probe outranks the process** when they disagree. A service whose
  process exited while something else still answers its url reports `up`
  with `ours: false`, not `exited`: the port is held, so the human can look
  at the page, and the stop-by-hand affordance is the useful one. `exited`
  is shown only when the probe also says down, or when there is no `url`.
  The exit code stays visible alongside either reading.
- A service that probes `up` while `ours` is false is one the human started
  in another terminal, or one whose re-adoption failed. Its toggle becomes
  a copy button for the stop command. Eyeball never kills a process it did
  not start.

Probing happens once on the server, on the existing SSE tick — not once per
open browser tab.

## Process ownership

Spawn: `/bin/sh -c <start>`, `cwd=<resolved>`, `start_new_session=True`,
stdout and stderr redirected to `.eyeball/logs/<name>.log` (appended, with
a start banner so successive runs are separable).

State: `.eyeball/services.state.json` records `{name, pid, pgid,
started_at, command}` for every service eyeball started.

Re-adoption: on startup eyeball re-adopts each recorded service whose
process is still alive, verifying **both** that the pid exists **and** that
its start-time matches what was recorded — read from `/proc/<pid>/stat` on
Linux, and from `ps -o lstart= -p <pid>` where there is no `/proc`. Without
that second check a recycled pid could receive a SIGKILL intended for a
long-dead dev server. A pid that fails either check is dropped from the
state file, and its service reverts to `down`, or to `up` with
`ours: false` if the probe still answers.

Stop: SIGTERM to the process group, then SIGKILL after a 5-second grace
period, so
`npm run dev`'s children die with it rather than surviving as orphans
holding the port.

Shutdown: `eyeball serve` exiting does **not** stop services. It prints a
line naming what is still running, so the human knows the ports are still
held.

Concurrency: a per-name lock. A double-click on Start is a no-op that
returns the current status rather than spawning twice or erroring.

## Modules

Two new modules, split so the parsing is testable without spawning
anything:

- `src/eyeball/services.py` — read and validate `services.json`. Pure:
  bytes in, validated service records or a structured error out.
- `src/eyeball/supervisor.py` — spawn, adopt, probe, kill, tail logs,
  maintain the state file. Owns all process and filesystem side effects.

## HTTP API

All mutating routes sit behind the existing `X-Eyeball-Dashboard` header
check, exactly as verdicts and archives do.

| Route | Purpose |
|---|---|
| `GET /api/services` | `{services: [...with status...], error: null \| "<parse error>"}` |
| `POST /api/services/{name}/start` | Start it. No-op if already up. Returns the service's status. |
| `POST /api/services/{name}/stop` | Stop it. 409 if eyeball does not own it. |
| `GET /api/services/{name}/logs?lines=200` | `text/plain` tail. `lines` defaults to 200, capped at 2000. |

Unknown `name` is a 404.

**The invariant: no request body ever carries a command.** The browser
names a service; the command comes from the file on disk. This is stated in
the code and enforced by a test, because it is the difference between a
dashboard that runs your declared services and one that is a remote shell
on a well-known localhost port.

## Server-sent events

`_event_stream` already polls a cheap fingerprint of the tasks table and
pushes `event: tasks` when it moves. It gains a second fingerprint over the
computed services status and pushes `event: services` when *that* moves, on
the same 2-second tick. The strip is therefore pushed like everything else,
and the probe has exactly one caller.

## Dashboard layout

The strip spans both grid columns, directly under the header. It is
collapsible, starts expanded, and remembers its state in `localStorage`.

- **Left column, 33% width** — one row per service: status dot, name, and a
  single toggle button whose label is the action. `Start` when the service
  is down, `Stop` when eyeball owns it, and `Copy stop command` when it is
  up but not ours — eyeball never offers to kill a process it did not
  start.
- **Right column** — a tab per service. The tab body splits into two equal
  halves:
  - **Status half** — state pill (`up`, `starting`, `down`, `exited 1`),
    whether eyeball owns it, the url as a link, pid and uptime, and a Logs
    disclosure showing the tail, re-read every two seconds while open. Not
    on the SSE tick: that only fires when the status fingerprint moves, and
    a log that is merely growing under a service sitting at `up` moves
    nothing — the pane would freeze on the startup banner.
  - **Instructions half** — the `instructions` prose, then the exact
    commands as code with copy buttons: `cd <abs cwd> && <start>` and the
    stop line. For a service that is up but not ours, the stop line is the
    primary affordance.

Starting or stopping a service also focuses its tab, so the human is
looking at the logs of the thing they just clicked.

## Removing the frame

`PreviewPane` keeps its iframe **only** for hosted-preview tasks. The
versions rail, the Source view, and the `sandbox="allow-scripts"` reasoning
are untouched.

A new `TaskPane` component serves non-hosted tasks: title, path, what to
check, feature, files, branch and commit, and a prominent Open ↗ that opens
`base_url + path` in a real tab. `App.tsx` chooses between the two on
`hasPreview(task)`. `frameSrc` and the `o` keybinding are unchanged.

The 3.5-second `slow` timer and the "Still blank? The page may refuse to be
framed" hint are deleted from the non-hosted path. That hedge existed only
for the case being removed.

## Agent-facing changes

`install/SKILL.md` gains a services section telling the agent to:

- derive services from what is actually in the repo — package.json scripts,
  Makefile, Procfile, compose file — and never invent a command it has not
  seen;
- never add a service the human did not ask for;
- always write `cwd` explicitly, repo-relative where possible;
- keep `instructions` short and aimed at a human, not at itself.

`eyeball init` writes `.eyeball/services.json` containing `{"services": []}`
when the file is absent, and leaves an existing file alone.

## Trust

Clicking Start runs a command an agent wrote. This grants no new
capability — an agent with a shell can already run anything, and `.mcp.json`
already makes you trust an agent-touched file that executes — but the click
is the human's, so the panel renders the exact command next to the button
rather than hiding it behind a label, and the README says so plainly in the
same voice as the existing note about an agent being able to `curl` the
dashboard.

The "one guarantee" is unaffected: nothing here lets an agent mark its own
work verified. There is no MCP tool that starts or stops a service, and the
start and stop routes require the dashboard header for the same reason
verdicts do.

## Testing

Backend, TDD, before the implementation:

- `test_services_config.py` — valid file; absent file; invalid JSON;
  duplicate names; illegal name characters; missing `start`; nonexistent
  `cwd`; unknown fields ignored.
- `test_supervisor.py` — real trivial processes only. Start captures status
  and logs; stop kills the whole group (a process that spawns a grandchild;
  both must be gone); a nonzero exit surfaces as `exited 1` with the code;
  re-adoption works across a fresh supervisor instance; the pid-recycle
  guard refuses to adopt when the recorded start-time does not match.
- `test_api_services.py` — the four routes; the dashboard-header
  requirement on start and stop; 404 on an unknown name; a request body
  cannot smuggle a command.
- `test_events.py` — a `services` frame is emitted when status moves.

Frontend:

- unit tests for the status-to-label mapping;
- a component test asserting a non-hosted task renders no iframe at all.

## Documentation

README: rewrite the claim that the dashboard frames the page under review,
add a Services section covering `services.json` and the panel, and extend
"The one guarantee" with the trust note above.

## Out of scope

- Editing `services.json` from the browser. The dashboard reads it.
- An MCP tool for declaring services. The agent writes the file directly.
- Log rotation, log search, or streaming logs to the browser. A tail on
  demand is enough.
- Dependency ordering or health gates between services. Each button starts
  exactly one service.
