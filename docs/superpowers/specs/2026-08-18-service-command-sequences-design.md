# Service command sequences: ordered steps, and services eyeball does not own

Date: 2026-08-18
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The `instructions` field is no longer read, and service tabs show only the log: the instructions half and its copy buttons are gone.
> - With no stop steps there is no copy-stop button; the row says to stop it where it was started.

## Problem

The services strip assumes a service is one long-running foreground process
that eyeball spawns and holds a pid for. Two common shapes break that
assumption:

- **A container.** `docker compose up -d` returns immediately. Nothing
  stays in the foreground to own, and killing a process group stops
  nothing — the containers outlive it. The previous design accepted this
  in writing: "a service declared as `docker compose up` leaves its
  containers running when the foreground process is killed, and for that
  kind of service the copy affordance is the real answer, not the button."
- **A service that needs setting up first.** Bring a database up, run
  migrations, then start the app. Possibly from different directories, and
  in a larger project possibly from different repositories.

Both need the same thing: an ordered sequence of commands, each with its
own working directory, and a lifecycle driven by those commands rather than
by a pid eyeball happens to hold.

The current `stop` field is declared but never executed — it exists only to
be copied by hand. That is the other half of the gap: for a container, the
declared stop command is the *only* correct way to stop the service, and
eyeball refuses to run it.

## What we are building

`start` and `stop` become ordered lists of steps. Eyeball runs them, in
order, each in its own directory. A service whose start command returns
becomes first-class: eyeball owns no pid, status comes from the probe, and
stopping means running the declared stop steps.

Decisions already settled:

- **Always a list.** No single-string form. Existing files must be
  rewritten, and failing to parse one is a loud, actionable error.
- **The last start step is not waited on.** That is what lets one model
  serve both a foreground dev server and a command that returns.
- **A last step exiting zero means `starting`, not `exited`.** Only a
  non-zero exit is a crash.
- **A failed START step aborts the sequence and reports. Nothing is
  undone.** Cleanup is the human clicking Stop, which runs the stop steps.
  Stop steps are the exception and keep going — see below.
- **Steps are cancellable, and carry a default timeout** of 10 minutes,
  overridable per step.
- **Declared stop steps are executed.** This reverses a promise currently
  written into the agent skill.
- **Escalation only when eyeball owns a verified pid.** Otherwise there is
  nothing to escalate to.

## The contract

```json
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
      "instructions": "Django + channels. Needs the db container up first."
    }
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `name` | yes | Unchanged. `^[A-Za-z0-9._-]{1,40}$`. |
| `start` | yes | Non-empty list of steps, run in order. |
| `stop` | no | List of steps, run in order. **Now executed**, not merely displayed. |
| `cwd` | no | Default working directory for every step. Defaults to `.`. |
| `url` | no | Probed for status, unchanged. |
| `instructions` | no | Unchanged. |

A step is `{"cmd": str, "cwd": str?, "timeout": int?}`. `cmd` is required and
non-empty. `cwd` defaults to the service's `cwd`, and may be relative
(resolved against the repo root) or absolute — which is what makes a
cross-repo step expressible. `timeout` is in seconds and overrides
`DEFAULT_STEP_TIMEOUT`. Unknown step keys are ignored, as elsewhere in this
file.

### Validation

Added to the existing rules:

- `start` absent, not a list, or empty → `Invalid`.
- a step that is not an object, or whose `cmd` is missing or blank →
  `Invalid`, naming the service and the step's index.
- a step whose resolved `cwd` is not a directory → `Invalid`, naming the
  service, the step index and the path.
- `timeout` present and not a positive integer → `Invalid`.

### The migration

A file in the old shape — `"start": "npm run dev"` — must fail with an
actionable message, not a type error:

    .eyeball/services.json: service "web" has a string "start"; it must now
    be a list of steps. Rewrite it as [{"cmd": "npm run dev"}].

The same for a string `stop`. The dashboard never writes this file, so
there is no silent auto-upgrade: the agent that owns the file rewrites it.

## The lifecycle engine

### How a step runs

Every step, in either phase, is spawned exactly as a service is spawned
today: `/bin/sh -c <cmd>`, with `cwd` set on the child rather than
concatenated into the command, `stdin` on `/dev/null`, output appended to
the service's log, and `start_new_session=True`. That last part is not
incidental — a step abandoned at its timeout, or cancelled by a Stop, has
its whole process group killed, and only a session leader's group is safe
to signal.

### Starting

Steps run in order. Steps 1..n-1 are **waited on**: each must exit zero
before the next begins, and each is subject to its timeout. The final step
is **spawned and not waited on**.

That asymmetry is the whole mechanism. It needs nothing declared to
distinguish the two shapes:

- `daphne …` as the last step stays alive. Eyeball owns its pid, and
  everything already built applies unchanged — the log file, the exit code,
  the `/proc` start-time signature guard, re-adoption across a restart, and
  the process-group kill.
- `docker compose up -d` as the last step exits zero. Eyeball owns nothing.
  The probe decides when the service is up.

The timeout therefore does not apply to the final start step, because a
foreground dev server is supposed to run forever. A `timeout` declared on
that step is ignored rather than rejected — the same list of steps may
legitimately be reordered, and a field that becomes an error on move would
be a trap. A final step that neither
serves nor exits leaves the service reading `starting`, which the human can
see and cancel.

**A last step exiting zero means `starting`, not `exited`.** Without this,
every container-backed service would flash `exited 0` at the moment it
succeeded.

**A step exiting non-zero aborts the sequence.** Remaining steps do not
run. Nothing is undone — eyeball never reverses something it was not told
how to reverse — and the failure is recorded with the step's index, its
command and its exit code.

### Stopping

All stop steps are waited on, in order, each with its timeout. A stop step
that fails does not abort the rest: the point of a stop sequence is to get
the service down, and later steps may still achieve it. Every failure is
recorded and reported.

Then, and **only if eyeball owns a verified live pid**, escalation: if that
pid is still alive after the stop steps and `KILL_GRACE_SECONDS`, fall back
to the existing TERM-then-KILL of its process group. If eyeball owns
nothing there is nothing to escalate to, and the stop steps' exit codes and
output are the answer the human needs.

### Cancelling

Clicking Stop while a start sequence is running aborts it: the step
currently running is signalled, the remaining steps never run, and then the
stop steps execute. That click is the human's authorisation to clean up —
which is exactly what the *failure* path deliberately does not do on its
own.

This requires a mechanism the supervisor does not have yet. A start
sequence holds the service's per-name lock for its whole duration, so a
stop that merely waited for the lock would block for minutes. The
supervisor tracks the in-flight sequence per service as a cancellable
`asyncio.Task`; stop cancels it, awaits it, and only then takes the lock
and runs the stop steps.

### Logs

Every step appends to the service's existing log file behind a banner
naming the phase, the step's index and its command. Stop steps included.
One file per service remains the rule.

## Status

The row gains three fields:

```
phase:   "start" | "stop" | null      # what eyeball is doing
step:    {index, total, cmd} | null   # only while a sequence runs
failure: {phase, index, cmd, exit_code} | null   # see below
```

`failure` records the first failing step of the most recent sequence, in
either phase, and is cleared when the next sequence of any kind begins for
that service. Only a failure whose `phase` is `"start"` makes the service
read `exited` — a stop step that failed leaves the state to the probe,
because a service that would not stop is still, factually, up.

`state` keeps meaning *is the service serving*; the new fields mean *what
eyeball is doing*. Keeping them separate avoids a fifth state for
"stopping", which would conflate the two.

### Resolution order

1. the probe answers → `up` (`ours` = we hold a verified live pid)
2. a start sequence is in flight → `starting`
3. `failure.phase == "start"` → `exited`, code from the failing step
4. eyeball owns a live pid → `starting` if `url` is declared, else `up`
5. a nonzero exit code → `exited`; a record or exit code 0 → `starting`
6. otherwise → `down`

Rule 2 is load-bearing. During setup steps eyeball owns nothing and nothing
is serving, so without it a multi-step start would read `down` while
actively running.

`fingerprint()` gains `phase`, the step index and the failure exit code.
All three move only on real transitions, so this does not reintroduce the
per-tick heartbeat the fingerprint exists to prevent.

## Routes

`POST /api/services/{name}/start` can no longer be synchronous — a sequence
may run for minutes. It validates, launches the sequence as a tracked
background task, and returns **202** with the current status. The strip
watches the rest over SSE. `POST .../stop` behaves the same way.

A second start while one is running remains a no-op returning current
status, as today. A stop while a start is running cancels it, per above.

Everything else is unchanged: both routes stay behind the
`X-Eyeball-Dashboard` guard, and **neither takes a request body**. The
browser names a service; the commands come from the file on disk.

## The strip

The service row gains a progress line while a sequence runs —
`step 2/4 · python manage.py migrate` — and its button reads `Stop`, since
that is what cancels.

The status half of the tab shows the same progress, and on failure shows
`step 2 of 4 failed (exit 1)` with the command. The log opens itself,
reusing the auto-open that already fires on `exited`.

The instructions half renders the whole sequence: each step numbered with
its resolved directory and command, individually copyable, plus a copy-all
producing one `cd <dir> && <cmd>` line per step, which pastes into a
terminal and runs in order.

`toggleAction` is unchanged in shape. A service that is up but not ours now
offers a real `Stop` when stop steps are declared, because running them
signals nothing eyeball did not spawn. It falls back to `Copy stop command`
only when no stop steps exist.

## Documentation

### SKILL.md — suggest, then confirm

The agent must not write these commands from inference alone. The
instruction becomes: **derive candidates from the repo, present them to the
human, and write the file only after the human confirms.**

Concretely, the skill tells the agent to:

- gather candidates from what is actually in the repo — package.json
  scripts, Makefile targets, a Procfile, a compose file — and never invent
  one;
- **show the human the proposed sequence before writing it**: each step's
  command, its directory, and the order, as a numbered list;
- ask explicitly about what it cannot see — the order steps must run in,
  any step in another repository, and the stop commands, which are rarely
  discoverable from a repo at all;
- write `.eyeball/services.json` only once the human has confirmed, and
  re-confirm the same way when the commands change.

It must also retract its own sentence promising that `stop` is "shown to
the human to run by hand, never executed for you". Stop steps are now
executed, one click, no per-click confirmation — the human already
confirmed them at declaration time, which is what the suggest-and-confirm
flow above exists to guarantee.

### README

The services section is rewritten for sequences, including the container
example, since that is the shape the old design could not express.

The claim "Eyeball never stops a process it did not start" needs care
again. It remains true in the literal sense — eyeball still signals nothing
it did not spawn — but it now *stops* services it did not start, by running
commands the repo declared. The sentence must say exactly that, because the
project's value rests on its claims being literally true.

The one guarantee is untouched: nothing here lets an agent mark its own
work verified. No MCP tool reaches these routes, and both require the
dashboard header for the same reason verdicts do.

## Testing

The tests that matter most are about what must *not* happen:

- step 2 failing leaves step 3 unrun — asserted with a marker file the step
  would have created, not by inspecting internal state;
- a service eyeball does not own, whose stop steps fail, is signalled
  **not at all**;
- a service eyeball does own, whose stop steps leave it alive, escalates to
  the group kill.

Then the mechanism itself: a last step that exits zero reports `starting`
and not `exited`, and reports `up` once a probe answers; a step abandoned at
its timeout is reported as a failure with its index; a cancel mid-sequence
signals the running step, skips the rest, and runs the stop steps; an
old-shape file fails with the rewrite instruction naming the service.

Frontend: the status-to-label mapping for `phase`, `step` and `failure`, and
`renderToStaticMarkup` assertions for the progress line and the failure
line, alongside the strip's existing three.

## Effect on the port-discovery design

`docs/superpowers/specs/2026-08-18-port-discovery-design.md` is largely
superseded. Running a declared stop command stops a container, or a service
the human started in their own terminal, without signalling anything
eyeball did not spawn — which is most of what discovery was for, by a safer
route.

Discovery is left covering one case: a bare foreground process, started
outside eyeball, with no stop steps declared. That may still be worth
building, but it is a fallback rather than the answer. Its spec should be
rewritten against this shape or withdrawn, and that decision should wait
until this design is built and used.

## Out of scope

- Parallel steps. Sequences are ordered and serial.
- Rolling back a partially completed start automatically.
- Health checks beyond the existing HTTP probe.
- Per-step logs in separate files. One log per service stands.
