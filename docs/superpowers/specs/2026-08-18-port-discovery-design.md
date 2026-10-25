# Port discovery: stopping a service eyeball did not start

Date: 2026-08-18
Status: never built. Largely superseded by declared stop steps (2026-08-18 service command sequences).

## Problem

The services strip has one dead end. A service the human started in their
own terminal — or one eyeball started before a restart that lost the state
file — reports `up` with `ours: false`, and its button degrades to copying
the stop command. Eyeball can see the service is running and can tell the
human what to type, but cannot act.

The rule producing that is deliberate and correct as far as it goes:
eyeball never signals a process it did not start, because the pid it would
signal belongs to the human's terminal rather than to us. What the rule
lacks is a way for the human to say "this one is mine, and here is how to
recognise it".

## What we are building

A service may declare `process` — the program name expected to hold its
port. When it does, and the human clicks Stop on a service eyeball does not
own, eyeball finds the pid listening on that port, shows the human exactly
what it found, and stops it only after an explicit confirmation of that
specific pid.

Decisions already settled:

- **The port comes from `url`.** No new port field. One number, one place,
  no way for two declarations to disagree.
- **Discovery never claims ownership.** `ours` keeps meaning "we hold a pid
  we spawned". A discovered process is a lookup result, not an adoption.
- **The signal targets the process group only when the pid leads one.**
  Otherwise it targets the pid alone.
- **The confirmation is an inline two-step in the strip**, matching the
  archive flow, not a browser modal.
- **Discovery is opt-in per service.** No `process`, no discovery.
- **`/proc` first, `lsof` where there is no `/proc`.** No new dependency.

## What this does not fix

A service deleted from `services.json` while eyeball is running it is still
unreachable — `_require_service` runs before anything else, so there is no
declaration left to discover it by. That trap, already documented in
`stop_service`'s docstring, is unchanged here.

## The contract

`.eyeball/services.json` gains one optional field:

```json
{
  "name": "web",
  "start": "daphne -p 8082 app.asgi:application",
  "process": "daphne",
  "url": "http://localhost:8082"
}
```

`process` is a plain substring, matched case-sensitively against the
discovered pid's command line. **Not a regex** — a regex out of an
agent-written file is a footgun with no upside for this job.

### Validation

Two new rules, both loud failures at load, matching how the rest of this
file behaves. A declaration that can never do anything should say so rather
than sitting inert:

- `process` set and `urlsplit(url).port` is `None` → `Invalid`. There is no
  port to look on.
- `process` set and the url's host is not loopback (`localhost`,
  `127.0.0.1`, `::1`) → `Invalid`. A service at
  `http://staging.example.com:8082` is not a local process, and "the pid on
  8082 here" would find something else entirely.

`process` without these problems is otherwise free-form. An empty string is
the same as absent.

### Derived status field

`Supervisor.status()` gains `can_discover: bool` — true when `process` is
declared and a port is derivable. The dashboard uses it to choose the
button's action, so the client never re-derives the port-parsing rules.

This is read off the declaration alone. It runs no discovery and touches no
process table, so it is free to compute on every status poll.

## The discovery module

New file `src/eyeball/discover.py`. Two functions, no state.

```
find_listener(port: int) -> int | None
cmdline(pid: int) -> str
```

**`find_listener`, on Linux:** parse `/proc/net/tcp` and `/proc/net/tcp6`
for rows in state `0A` (LISTEN) whose local port matches, collecting their
socket inodes; then walk `/proc/<pid>/fd/` for a `socket:[inode]` symlink.
This sees only the current user's processes, which is the correct limit —
we could not signal another user's process anyway.

**Where there is no `/proc`:** `lsof -ti tcp:<port> -sTCP:LISTEN`, first pid.

**`cmdline`:** `/proc/<pid>/cmdline` with NULs replaced by spaces, falling
back to `ps -o args= -p <pid>`.

Both functions are **total**. A missing tool, a nonzero exit, a permission
error, a malformed line, a vanished pid — all yield `None` or `""`. Nothing
in this module may raise into a route.

Both block, so callers invoke them through `asyncio.to_thread`, exactly as
`probe()` does. This is not optional: a synchronous fork on the event loop
is a cost this codebase has already measured and documented once.

`supervisor._HAS_PROC` is renamed `HAS_PROC` and imported here, so "does
this box have `/proc`" is decided in one place.

Discovery runs **only on the stop path** — never in `status()`, and never
on the SSE tick. Scanning the process table every two seconds to render a
button would be a poor trade.

## The routes

Discovery gets its own routes rather than overloading `stop`, which keeps
`stop` meaning "stop what we own". Both sit behind the existing
`X-Eyeball-Dashboard` guard.

| Route | Purpose |
|---|---|
| `GET /api/services/{name}/listener` | Run discovery. No side effects. |
| `POST /api/services/{name}/stop-listener?expect_pid=<n>` | Re-discover, re-check, then signal. `expect_pid` is required. |

`GET /listener` always answers with the same four keys, so the dashboard has
one shape to render:

```json
{"pid": 4471, "cmdline": "daphne -p 8082 app.asgi:application",
 "matches": true, "reason": null}
```

`pid` and `cmdline` are null when nothing was found. `matches` is true only
when a pid was found AND its command line contains the declared `process`.
`reason` is a human-readable sentence whenever `matches` is false, and null
otherwise — it is what the strip shows the human when the button cannot
proceed.

### Why `expect_pid` is a query parameter, and why it is a guard

The browser must not be able to name a pid to kill. That would be the same
class of hole as accepting a command in a request body — the reason
`start` and `stop` take no body at all.

So `expect_pid` is **a guard, not an instruction**. The server independently
discovers the pid and refuses unless the two agree. It closes the race where
the port changes hands between the human reading the confirmation and
clicking it, and it keeps the server as the only thing that decides what
gets signalled.

It is a query parameter rather than a body specifically so that no one
later reads this code and concludes bodies are acceptable on these routes.

### Refusals

The two routes report failure differently, on purpose. **`GET /listener`
never refuses** — a failed lookup is an answer, not an error, and the strip
renders `reason` in place of the confirmation. Only an unknown service name
is a 404.

**`POST /stop-listener` refuses with 409**, carrying the evidence, in every
one of these cases:

- no `process` declared for this service
- nothing listening on the port
- a pid was found but its command line does not contain `process` — say
  what was found: *pid 4471 is `nginx -g daemon off;`, which does not look
  like `daphne`*
- `expect_pid` no longer matches what is listening
- the service is in fact ours, which should have gone to `stop`

An unknown service name is 404, as elsewhere.

### The signal

SIGTERM, then SIGKILL after `KILL_GRACE_SECONDS`, targeting:

- **the process group**, when `os.getpgid(pid) == pid` — the process leads
  its own group, so the group holds its descendants and nothing else
- **the pid alone** otherwise

The second case is the whole reason this is not simply `killpg`. A pid we
merely found may sit in a group we did not create — a shell's job control,
or worse — and signalling it could reach processes the human never
associated with this service.

This is the one place eyeball signals something it did not start, so it
writes a `logger.warning` naming the service, the pid and the command line.
If it ever kills something surprising, there must be a record of what it
aimed at.

Nothing is written to the state file. The service reads `down` on the next
status poll.

## The strip

`toggleAction` gains a fourth outcome: a service that is `up`, not ours,
and `can_discover` yields `find-stop` rather than `copy-stop`.

Clicking it fetches the listener, then the row becomes an inline two-step
in the style of the archive flow:

    Stop pid 4471 (daphne -p 8082 app.asgi…)?   [Confirm] [Cancel]

Confirm posts with `expect_pid`; Cancel restores the row. The command line
is truncated for display but the full text is in the title attribute.

If discovery finds nothing, or finds a mismatch, the row shows the reason
and falls back to `Copy stop command`. That fallback never disappears — it
is the answer whenever discovery cannot help, and remains the whole story
for a service with no `process` declared.

## Testing

`find_listener` can be verified exactly, with no mocking: bind a real
listening socket inside the test process on an ephemeral port and assert it
returns `os.getpid()`. Also assert `None` for a free port, and that
malformed `/proc/net/tcp` content does not raise.

**The signal target needs care.** Split `_signal_target(pid) -> ("group" |
"pid", int)` into its own function and test it directly. Test real
signalling **only** against a process group the test created itself. The
non-leader case must never be exercised by actually signalling: a pid that
does not lead its own group inherits pytest's, and killing that is exactly
the hazard this design exists to prevent.

Routes get a 409 matrix against a stub discover module, covering every
refusal above plus the success path and its choice of signal target.

Frontend: `toggleAction`'s new `find-stop` outcome in `services.test.ts`,
and `renderToStaticMarkup` assertions for the confirmation row alongside
the strip's existing three.

## Documentation

`SKILL.md` gains a paragraph in the services section: declare `process`
only when you know the program that will hold the port, and know that
declaring it makes the service stoppable from the dashboard after a human
confirmation.

README's flat claim —

> Eyeball never stops a process it did not start.

— becomes false and must be rewritten to something exact: eyeball never
stops a process it did not start *unless the repo declared what to look for
and the human confirmed the specific pid*, and it still never guesses.
Getting that sentence right is part of this work, not a footnote to it. The
project's value rests on its claims being literally true.

The one guarantee is untouched: nothing here lets an agent mark its own work
verified. There is no MCP tool that reaches these routes, and both require
the dashboard header for the same reason verdicts do.

## Out of scope

- Discovering a service by process name alone, with no port.
- Recovering a service deleted from `services.json` while running.
- Re-adopting a discovered process as `ours`, with its logs.
- Non-TCP services — a unix socket has no port to look on.
