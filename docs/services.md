# Services

The dashboard can start and stop the app under review. A repo declares its
services in `.eyeball/services.json`, and the coding agent writes that
file. Back to the [README](../README.md).

## Contents

- [Declaring services](#declaring-services)
  - [services.json](#servicesjson)
  - [Docker containers](#docker-containers)
  - [Starting with serve](#starting-with-serve)
- [The services strip](#the-services-strip)
  - [Buttons and status](#buttons-and-status)
  - [Logs](#logs)
- [Start and stop steps](#start-and-stop-steps)
  - [Starting](#starting)
  - [Stopping](#stopping)
  - [Services eyeball did not start](#services-eyeball-did-not-start)
- [Process lifetime](#process-lifetime)
  - [Surviving a restart of serve](#surviving-a-restart-of-serve)
  - [What a restart can lose](#what-a-restart-can-lose)
- [The .env editor](#the-env-editor)
  - [Opening a file](#opening-a-file)
  - [How edits are written](#how-edits-are-written)
  - [Which file can be edited](#which-file-can-be-edited)

## Declaring services

### services.json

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
      "health_beat": "http://localhost:8082/healthz",
      "env_file": "config/.env.local"
    }
  ]
}
```

A service may also have no start or stop steps at all, for example a
backend in another repo declared only so you can edit its `.env`.

### Docker containers

`container` (optional) is for a service that runs in Docker. The panel then
shows `docker logs` for that container instead of eyeball's own log. Use the
exact container name from `docker ps`:

```json
{"name": "backend", "start": [{"cmd": "docker compose up -d"}],
 "url": "http://localhost:8000", "container": "myapp-backend-1"}
```

The user running eyeball needs access to Docker (the `docker` group).

### Starting with serve

`"autostart": true` starts the service when `eyeball serve` starts, the same
as clicking Start. It is meant for what nothing else brings back after a
reboot, such as a dev server; a container with a restart policy doesn't
need it. It defaults to `false`.

A service that is already up is left alone: one eyeball still holds from a
previous run, or one whose probe (`health_beat`, else `url`) answers. A
service with neither a held process nor anything to probe is started.
`serve` prints `autostart: starting <names>` for what it started.

```json
{"name": "backend", "autostart": true,
 "start": [{"cmd": "daphne -p 8082 app.asgi:application"}],
 "url": "http://localhost:8082"}
```

To run `serve` itself at boot, use [the repo manager](manager.md#at-boot), or
see [Running at startup](serving.md#running-at-startup).

A repo that the manager runs finds programs such as node and docker on the
`PATH` in the manager's [Settings](manager.md#for-the-machine). A `PATH` under
**Environment** in the repo's own [Settings](manager.md#for-one-repo) wins
over it. A repo moved from a service of your own often has one, because the
[unit template](serving.md#running-at-startup) sets it; remove it there to use
the machine's. If a step fails with "command not found" but works in your
terminal, look at these two first.

## The services strip

### Buttons and status

The strip under the dashboard header gives each service a start/stop
button, a status, its live log and an **Edit .env** button. The panel shows
the exact command next to the button, so you can read it before you press
it (see [Security model](security.md#starting-a-service-is-your-click)).

From another device, Start, Stop and **Edit .env** need the
[terminal password](terminal.md#what-is-gated), also when the terminal is
off. The status and the log don't.

Status comes from an HTTP probe of `health_beat`, or of `url` when the
service declares no health beat. Any answer counts as up, including a 500,
because an app that is up and broken is exactly what you are about to look
at.

### Logs

Logs go to `.eyeball/logs/<name>.log` and are tailed in the panel. A
process left running in a plain terminal tab has no log eyeball can read.
Start it under `tee`, tmux or Docker instead.

## Start and stop steps

### Starting

Start steps run in order, and each must succeed before the next one runs.
A step that fails aborts the sequence, and nothing already done is undone:
eyeball never reverses something it wasn't told how to reverse.

Only the last start step may keep running. A foreground dev server stays
alive and eyeball holds it. A command like `docker compose up -d` returns,
and the probe decides when the service is up. A last step that exits zero
is success, not a crash.

### Stopping

Stop steps run in order too, but a failing step does not abort the rest.
The point of a stop is to get the service down, and a later step may still
manage it.

When eyeball holds a process of its own and the stop steps leave it alive,
it kills that process's group. It does this only for a process it spawned.

### Services eyeball did not start

Eyeball only signals processes it started itself. It will still stop
services it didn't start: if the repo declares stop steps, clicking Stop
runs them. That is the only way to stop a container, and it works just as
well on something you launched in your own terminal.

A service with no stop steps and no process of eyeball's gets no button.
The row tells you to stop it where you started it.

## Process lifetime

### Surviving a restart of serve

Services start detached and survive `eyeball serve` restarting. The buttons
keep working because eyeball re-adopts each service by pid and by recorded
start time, so a recycled pid is never signalled by mistake.

Quitting eyeball leaves services running and lists which ones. This doesn't
depend on how eyeball's own process ends: SIGKILLing `eyeball serve` is
fine for the services.

### What a restart can lose

On any exit, including a clean one, eyeball loses the exit code of a
service that dies in the short window while eyeball itself is shutting
down. Eyeball stops watching on the way out, so whatever reaps that service
next (init, or eyeball's re-adoption on the next start) has no code to
report. You get the log file and an "exited" status.

## The .env editor

### Opening a file

**Edit .env** opens the file `env_file` names, or `<cwd>/.env` by default.
It shows one row per assignment: the key, the value masked until you ask to
see it, and edit and delete buttons. A file that doesn't exist yet opens as
one empty row, so the first thing you can do is create it.

A change reaches a running service only when the service restarts, and the
modal says so.

### How edits are written

An edit rewrites exactly one line. Comments, blank lines, ordering,
`export` prefixes, quoting style and line endings stay as they were,
because the writer never rebuilds the file from what it parsed.

Some values can't be rewritten safely: one that spans lines, like a PEM
key, or one that a later assignment overrides. Those are shown with the
reason, not hidden or mangled.

Writes keep the file's permissions, create new files at mode `0600`, and
follow a symlink instead of replacing it. The [docs strip](docs-strip.md)
follows symlinks for its reads in the same way. Planting such a link needs
write access to the repo, and an agent with that access can already read
the target directly, so following it grants nothing new.

### Which file can be edited

The browser never sends a path. The request names a service, and the file
comes from `services.json`, confined to the repo root, the service's `cwd`
or a step's `cwd`.
