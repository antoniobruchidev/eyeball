# Sharing with testers

Besides your owner token, eyeball can hand out two restricted tokens: one
for testers and one for probe tasks. Unlike the owner token, they belong to
one repo. Both need a non-loopback `--host` (see
[Remote access](remote-access.md)). Back to the [README](../README.md).

## Contents

- [The tester token](#the-tester-token)
  - [Turning it on](#turning-it-on)
  - [With the repo manager](#with-the-repo-manager)
  - [What a tester can do](#what-a-tester-can-do)
  - [What a tester can read](#what-a-tester-can-read)
  - [Tester verdicts](#tester-verdicts)
- [Shared tasks](#shared-tasks)
  - [Tasks start unshared](#tasks-start-unshared)
  - [Sharing and unsharing](#sharing-and-unsharing)
- [The probe token](#the-probe-token)
  - [Probe tasks](#probe-tasks)
  - [Turning it on](#turning-it-on-1)
  - [What it sees](#what-it-sees)
- [The room](#the-room)
  - [Messages and voice notes](#messages-and-voice-notes)
  - [Notifications](#notifications)
- [Rules that apply to both tokens](#rules-that-apply-to-both-tokens)
  - [This machine is always the owner](#this-machine-is-always-the-owner)
  - [Leftover token files](#leftover-token-files)

## The tester token

### Turning it on

```bash
eyeball serve --host tailscale --tester
```

The tester's device has to be on your Tailscale network too. For another private
network, use [`--host 0.0.0.0`](remote-access.md#the-supported-setup).

`serve` also prints a **tester login** line. The token lives in
`.eyeball/tester_token` (mode 0600). Delete the file and restart `serve` to
rotate it, or use **Rotate** in the [Devices
panel](remote-access.md#forget-and-rotate). A tester's device is approved like
any other ([Approving devices](remote-access.md#approving-devices)), for this
repo only.

### With the repo manager

For a repo that [the manager](manager.md#for-one-repo) runs, tick **Testers**
or **Probe** in the repo's Settings on the manager's page, then restart the
repo. Other devices must be able to reach it. Its log doesn't show the login
link, so send the tester the repo's address and the token from
`.eyeball/tester_token` (or `.eyeball/probe_token`). They open the address and
paste the token.

### What a tester can do

A tester can open tasks, previews, screenshots, docs, service status and
logs, and give verdicts.

A tester can't use the terminal (even with `--terminal`), service start and
stop, the `.env` editor, archive, screener runs or config changes, including
the [tier and role declaration](tiers-roles-duties.md). The server refuses
these; they are not just hidden. Of the services, a tester sees only each
one's name, state, URL and log: no commands, paths or failure detail.

The [Files](files.md) window and a task's files, commit and branch are
owner only.

### What a tester can read

- Logs contain whatever a service prints, secrets included, and a tester
  reads them.
- A tester can read every doc the [docs strip](docs-strip.md) shows: this
  repo's `CLAUDE.md` and memory files, and those of repos a service runs in.

### Tester verdicts

A verdict is recorded as *tester* and shown that way on the dashboard
("Verdict by a tester"). Only the latest verdict is kept, so a tester's
verdict replaces an earlier owner verdict on the same task.

## Shared tasks

### Tasks start unshared

A tester sees only the tasks you have shared, and so does the probe token.
You always see everything. Every task starts unshared, including every task
that existed before sharing was added.

Sharing is a server rule, not a dashboard filter. An unshared task is
missing from the tester's list, counts, live updates, screener progress and
screenshots. Opening or judging it by id gets the same "no eyeball task"
answer as an id that doesn't exist.

### Sharing and unsharing

Reopening, editing or republishing a task keeps it shared. The owner shares
and unshares with `POST /api/tasks/share`:

```json
{"ids": [12, 13], "shared": true}
```

At most 1,000 ids per request.

## The probe token

### Probe tasks

Probe tasks (`kind="probe"`) ask a person to step around the UI, for
example by running a request from the browser's developer console against
their local dev server, to confirm the backend refuses what the frontend
never shows. Probes are human-only: the [screener](screener.md) refuses
them.

### Turning it on

```bash
eyeball serve --host tailscale --probe
```

`serve` also prints a **probe login** line. The token lives in
`.eyeball/probe_token`. Delete the file and restart to rotate it.
`--probe` is independent of `--tester`: either, both or neither can be on.

### What it sees

The probe token has the tester's rights and also sees probe tasks. Its
verdicts are recorded as the probe token's ("Verdict by the probe token")
and, like a tester's, replace an earlier owner verdict.

The tester token never receives probes. A tester can tell hidden tasks
exist (there are gaps in the task ids) but never what they say.

## The room

### Messages and voice notes

Each repo has one chat room between you and the testers and probes you have
let in: short text messages and voice notes of up to two minutes. Everyone
allowed in can read, post, and delete their own messages. You can delete any
message, or clear the whole room with `DELETE /api/room` (owner only).

Voice notes are stored as `.m4a` files in `.eyeball/room/`, which is
private to you. Logins for test accounts belong here, never in a task.

### Notifications

A message from a tester buzzes your phone as "Message from {project}" while
the [Buzz switch](phone-and-claude.md#turning-buzzes-off) is on. The push
never carries the text, and a message marked secret is never shown in a
preview or the inbox.

## Rules that apply to both tokens

### This machine is always the owner

Requests from this machine are always the owner. Reach eyeball over a
network tunnel (Tailscale, WireGuard), never through a reverse proxy on the
same host, which would make every visitor the owner.

### Leftover token files

`--tester` and `--probe` need a non-loopback `--host`. Without the flag, a
leftover `tester_token` or `probe_token` file grants nothing.
