# Editing a service's .env from the dashboard

Date: 2026-08-19
Status: approved design, ready for an implementation plan

## Problem

A service's configuration lives in a `.env` file the dashboard cannot see.
Changing one means leaving the dashboard, finding the file, and coming back —
and for a cross-repo service, finding it somewhere else entirely. The strip
already knows where each service runs and can start and stop it; the one
thing it cannot do is the edit you most often want to make before restarting.

## What we are building

Each service row gains an **Edit .env** button beside its start/stop toggle.
It opens a modal listing the file as KEY and VALUE rows: values masked, each
row revealable, editable and deletable, with a `+` for new keys. A service
whose file does not exist yet opens an empty modal and creates the file on
first save.

Decisions already settled:

- **The file is preserved, not rewritten.** Comments, blank lines, ordering
  and `export` prefixes survive an edit, because only the edited line is
  touched.
- **Values are masked by default**, revealed per row.
- **The file is named by an optional `env_file` field** in `services.json`,
  constrained to directories this service legitimately touches.
- **A real modal**, the dashboard's first.
- **A stale file is refused, not clobbered.**
- **A service with no `env_file`** still gets the button. The server treats
  the file as `<service cwd>/.env` — the same default everywhere, so `GET`
  reports that path with `exists: false` and the first write creates it. No
  field is added to `services.json`; the default is computed, not stored.

## Security position

This is the first route that serves secrets, so the reasoning is recorded
rather than assumed.

The existing `X-Eyeball-Dashboard` guard already covers the main risk: a
cross-origin page cannot read the response, because the preflight fails and
no `Access-Control-Allow-Origin` is sent. That is the same protection
verdicts have. An agent with a shell can already read the file, so the route
grants it nothing new — the same honesty the README states about `curl`.
Hosted previews run sandboxed on a separate origin without
`allow-same-origin`, so agent-authored HTML cannot reach the dashboard's DOM
to scrape it.

What is new is that values render on screen, where they are shoulder-surfable
and land in screenshots. Masking by default closes that at the cost of one
click when you genuinely need to read a value — which is rarer than needing
to change one.

### The invariant that must not be weakened

`start` and `stop` take no request body, because a body could carry a
*command*. These routes must take one: the value is browser-originated by
definition. What survives is the rule underneath — **the browser never names
a path.** It names a service and a key; the file comes from `services.json`
on disk. Same shape, different noun, and the route docstrings say so, so that
a later reader does not conclude the body rule was relaxed.

## The contract

`services.json` gains one optional field:

```json
{
  "name": "api",
  "start": [{"cmd": "daphne -p 8082 app.asgi:application"}],
  "cwd": "apps/api",
  "env_file": "apps/api/.env",
  "url": "http://localhost:8082"
}
```

`env_file` resolves exactly as a step's `cwd` does — relative against the
repo root, absolute as-is — so the schema has one resolution rule rather than
two.

### Validation

Both rules fail the whole file at load, with a message naming the service and
the path, matching how the rest of this file behaves:

- **Location.** The resolved path must sit inside the repo root, inside this
  service's own resolved `cwd`, or inside one of its steps' resolved
  directories. Those are the places the service legitimately touches; a
  cross-repo service can therefore point at `../infra/.env`, while
  `~/.aws/credentials` is rejected. `Path.resolve()` follows symlinks before
  the check, so a symlink out of the tree is caught rather than followed.
- **Name.** The basename must be `.env`, `.env.<something>`, or
  `<something>.env`. The button says "Edit .env"; it must not be able to
  become "edit any file in the repo".

A path that does not exist is valid — the modal creates it on first save. A
path that resolves to a directory is not.

## Reading and writing the file

A new pure module, `src/eyeball/envfile.py`, operating on **text** rather than
on a parsed model:

```
parse(text)               -> list[Entry]
set_value(text, key, val) -> text
remove(text, key)         -> text
```

`Entry` carries the key, the value, its line index, its quote style and
whether it had an `export` prefix.

Working on text is what makes "preserve everything" true by construction
rather than by diligence: comments, blank lines, ordering and prefixes
survive because nothing ever rewrites them. `set_value` rewrites exactly one
line, or appends when the key is absent. `remove` drops exactly one line.

Writes go through a temp file in the same directory and an `os.replace`, so
an interrupted save cannot leave a half-written `.env` — the failure mode
that would stop a service booting at all. The supervisor's state file already
works this way.

Quoting: a value is written bare when it can be, and quoted when it contains
whitespace, `#`, a quote character, or is empty. An entry that was already
quoted keeps its quote style where the new value still fits it.

**Multi-line values.** A quote opened and not closed on the same line — a PEM
key, typically — is something a line-based parser cannot safely edit. Such a
block is marked unparseable: it stays byte-identical in the file and appears
in the modal as a non-editable row explaining why. This is how "preserve
everything" is honoured without pretending we can model something we cannot.

## The API

Three routes, all behind `Depends(_from_the_dashboard)`:

| Route | Purpose |
|---|---|
| `GET /api/services/{name}/env` | `{path, exists, revision, entries: [{key, value, editable, reason}]}` |
| `PUT /api/services/{name}/env` | body `{revision, key, value}` — set or append |
| `DELETE /api/services/{name}/env/{key}?revision=…` | remove one key |

`path` is the absolute resolved path, always returned, because the modal
shows it and the human should never have to guess which file they changed.

### Injection guards

We are writing lines into a file, so two inputs are constrained rather than
escaped:

- the key must match `^[A-Za-z_][A-Za-z0-9_]*$`; otherwise a crafted key
  writes arbitrary lines
- a value containing a newline is **rejected**, not escaped, because
  multi-line is already the case declared unrepresentable above

Both answer 400 with a message the modal can show.

### Stale detection

`revision` is a SHA-256 of the file's bytes. A file that does not exist has
the distinct sentinel `"absent"`, which is what makes creation safe: two tabs
that both opened an empty modal both hold `"absent"`, so whichever saves
second finds a real hash where it expected the sentinel and is refused.

`PUT` and `DELETE` require it, and a mismatch answers **409 carrying the
current entries**, so the modal shows what changed rather than only refusing.
The response of a successful write carries the new revision, so a modal left
open can keep editing without reloading.

## The modal

Opened from an **Edit .env** button on the service row, beside the toggle.

The absolute path sits at the top. Below it, one row per entry: the key as
static text, the value masked as bullets, and three controls — reveal, Edit,
Delete.

- **Edit** turns the value into an input and the button into **Save**; Esc
  abandons that row without writing.
- **Delete** is a two-step inline confirm, matching the strip's existing
  pattern rather than firing on the first click.
- **A missing file** opens with a single empty KEY/VALUE row and a `+`.
- **`+`** appends another empty row.
- **Unparseable blocks** render greyed with their reason and no controls.

The modal carries one standing line: changes do not reach a running service
until it restarts. Without it, the first thing anyone hits is editing a value
and wondering why nothing happened.

Esc and a backdrop click close it, focus is trapped while it is open, and
focus returns to the button that opened it. This is the dashboard's first
modal, so that machinery arrives with it.

## The skill

Two additions to `install/SKILL.md`.

**Confirming a location, not just a command.** The suggest-then-confirm flow
covers commands. A cross-repo step directory and an `env_file` need their own
sentence, because a path is far easier to wave through than a command, and
declaring one lets the human edit that file from the dashboard forever after.
The agent quotes the absolute path and says what declaring it enables.

**Offering to start the dashboard.** The skill currently mentions
`eyeball serve` only as where the human clears the queue, followed by "do not
wait on a verdict". That is right for a task and wrong for a preview: a
preview is the live instrument, so having published one the agent should say
so and suggest running `eyeball serve`. It must not name a port — fallback
may put the dashboard on 57317 — so the instruction is to run it and open the
URL it prints.

## Testing

The parser is where the value is:

- comments, blank lines and ordering survive a write
- an `export` prefix survives
- quote style is preserved, and a value is requoted only when it must be
- a multi-line block stays byte-identical and is reported non-editable
- setting an absent key appends; removing one drops exactly one line

Then validation — a path outside the allowed roots, a non-env basename, and a
symlink escape, each rejected by name — and the API: 409 on a stale revision,
key and value injection refused, the header guard enforced, and no body able
to change which file is touched.

Frontend: static rendering asserts the path is shown, values are masked, and
an unparseable row states its reason. The modal's interactions are
read-verified, as the strip's are; this project has no DOM test environment
by design and is not gaining one here.

## Out of scope

- Editing any file that is not an env file.
- Restarting a service automatically after an edit.
- History, diffing or undo. The file is the record.
- Editing more than one env file per service.
