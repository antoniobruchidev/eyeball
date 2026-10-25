# Eyeball Tracker — Design

**Date:** 2026-08-13
**Status:** Implemented. Much has changed since; see below.

> **Since then** (checked against the code on 2026-10-25):
> - Not localhost-only any more: `--host` with a token login, tester and probe tokens, and TLS (2026-08-20 remote access, 2026-10-12 tester token and probe tasks, 2026-10-14 voice input).
> - Statuses gained `screened` (2026-08-20 screener). With no filter the list is failed, then pending, then screened.
> - `set_verdict` accepts `human`, `tester` and `probe` actors (2026-10-12 tester token, probe tasks).
> - MCP tools take `task_id`, not `id`.
> - The CLI also has `notify`, `reply`, `handoffs` and `handoff-run` (2026-10-14 spoken replies, 2026-10-16 multi-server inbox, 2026-10-21 interactive commands).
> - `init` gitignores the whole `.eyeball/` directory, not just the DB.
> - The split view with the app iframed is gone: the dashboard is floating windows (2026-08-18 services panel, 2026-10-01 floating windows).
> - The queue is grouped by tier and who, with route chips, not by `feature` (2026-10-01 queue by page, 2026-10-18 repo-shaped queue).
> - A busy port no longer fails `serve`: it moves to a spare pair (57317/57318, stepping by 10), except with `--port`/`--preview-port`, `--tester`, `--probe` or TLS.

## Problem

A coding agent finishes a feature with a visual or interactive surface. It cannot verify that surface itself. Today that verification happens in chat: the agent says "please check localhost:3000/checkout", the human looks, replies "the button overlaps", and the exchange evaporates when the session ends. The next session starts blind.

Two costs follow:

1. **The human is gated on a live AI session.** Verification has to happen while the agent is waiting, not when the human has ten free minutes.
2. **The agent has no memory of what has been verified.** It cannot answer "what did I ship that nobody ever looked at?" or "is anything in `src/checkout/` unverified?"

Eyeball Tracker is a per-repo local app plus MCP server that turns those chat exchanges into durable records both sides can read asynchronously.

## Non-goals

- Not a screenshot-diffing or automated visual regression tool. A human's eyes are the assertion.
- Not a browser automation tool. It navigates to a page and gets out of the way.
- Not a general issue tracker. Every task is a single visual/interactive claim about a specific page.
- Not multi-user or networked. Localhost, one machine, one repo.

## Core design decisions

| Decision | Choice | Why |
|---|---|---|
| Deployment | One instance per repo | State travels with the code it describes. No cross-project leakage, no project-id plumbing. |
| Verdicts | `pending` → `passed` \| `failed` + note | A rejection with a note is a bug report already scoped to a page and an expectation. This is the tool's main value, not the checkbox. |
| Lifecycle | Passed = archived, not deleted; explicitly re-openable | The archive *is* the codebase-wide memory. No auto-re-arm on file change — a whitespace edit re-opening tasks would train everyone to ignore the queue. |
| Review UX | Split view, live app in iframe | Removes the tab-flip between "what am I checking" and "the thing I'm checking". |
| Stack | Python (FastAPI + SQLite + FastMCP) + React dashboard | Matches the other Python services in this workspace. |
| Agent awareness | Skill + SessionStart hook | The skill teaches judgment; the hook guarantees the agent never starts a session unaware of pending human feedback. |

### The central invariant

**Nothing the agent is given can set a task to `passed`.** There is no MCP tool, and no MCP-reachable argument, that marks a task verified; `store.set_verdict` rejects any actor that is not `"human"`, and `api.py` — the dashboard's own surface — is its only caller.

This is not a permissions nicety — it is the reason the tool is trustworthy. An agent able to mark its own work eyeballed would produce a queue that says everything is fine while nothing has been looked at.

The honest boundary: an agent with a shell can POST to the dashboard's verdict endpoint, and nothing served over loopback can prevent that — any secret the page holds is a secret the agent can read. So the invariant is scoped to what it can actually hold: **no capability handed to the agent reaches a passing verdict**, and the skill states the prohibition explicitly, the same footing as everything else an agent is trusted not to do. The mutating POST routes require a non-safelisted `X-Eyeball-Dashboard` header, which is not a defence against the shell but does close the drive-by browser case: with no CORS middleware on a well-known localhost port, a Content-Type-less POST from any page you visit would otherwise be a CORS-simple request that FastAPI parses as JSON.

A corollary the skill must enforce: **creating an eyeball task is not verification.** The agent may not report a feature as working on the strength of having filed a task about it. The skill carries the endpoint prohibition alongside it.

## Architecture

One Python package, `eyeball`, installed per repo. All state lives under the repo root:

```
.eyeball/db.sqlite       # WAL mode; two processes share it
.eyeball/config.json     # { "base_url": "http://localhost:3000", "port": 7317 }
```

Three entry points:

| Command | Role |
|---|---|
| `eyeball serve` | FastAPI: REST + SSE + serves the built React dashboard. Runs standalone with no AI session. |
| `eyeball mcp` | FastMCP stdio server. Same SQLite file. |
| `eyeball init` | Scaffolds `.eyeball/`, registers the MCP server in `.mcp.json`, installs the skill, installs the SessionStart hook, gitignores the DB. Idempotent: re-running merges into existing `.mcp.json`/`settings.json` rather than overwriting, and never clobbers an existing `config.json` or DB. |
| `eyeball digest` | Prints the session digest. Used by the hook; also useful by hand. |

### Module boundaries

```
src/eyeball/
  store.py        # THE ONLY MODULE THAT TOUCHES SQLITE
  gitctx.py       # repo root, branch, commit sha
  config.py       # load/save .eyeball/config.json
  api.py          # FastAPI routes + SSE
  mcp_server.py   # FastMCP tool definitions
  cli.py          # serve | mcp | init | digest
  install/        # skill markdown, hook script, .mcp.json snippet templates
  static/         # built dashboard (build output)
web/              # Vite + React source
tests/
```

`store.py` is the single definition of what a status transition means. `api.py` and `mcp_server.py` are both thin adapters over it, and neither knows the other exists.

**The MCP server is not an HTTP client of the web server.** It opens the SQLite file directly. Consequences: agents can file tasks whether or not the dashboard is running; there is no port-discovery problem; there is no serialization format shared between two processes that could drift.

Both processes therefore write to one SQLite file. Handled with WAL journal mode, `busy_timeout` of 5000ms, and short transactions — no long-held write locks anywhere in the codebase. Contention is inherently low: one human clicking, one agent occasionally writing.

## Data model

```sql
CREATE TABLE tasks (
  id            INTEGER PRIMARY KEY,
  title         TEXT NOT NULL,
  path          TEXT NOT NULL,      -- '/checkout?step=2'
  what_to_check TEXT NOT NULL,
  status        TEXT NOT NULL,      -- pending | passed | failed | archived
  note          TEXT,               -- human's feedback; required when failing
  feature       TEXT,               -- free-text grouping label
  priority      TEXT NOT NULL DEFAULT 'normal',  -- high | normal | low
  branch        TEXT,
  commit_sha    TEXT,
  files         TEXT,               -- JSON array of repo-relative paths
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  resolved_at   TEXT
);
CREATE INDEX idx_tasks_status  ON tasks(status);
CREATE INDEX idx_tasks_feature ON tasks(feature);
```

`branch` and `commit_sha` are captured automatically at creation time by `gitctx.py`, not supplied by the agent. If the repo is not a git repo, both are null and everything else works.

`files` holds repo-relative paths. It exists to answer "is anything unverified in `src/checkout/`?" — matched by prefix, not by content.

### Status transitions

| From | To | Actor | Rule |
|---|---|---|---|
| `pending` | `passed` | Human only | — |
| `pending` | `failed` | Human only | Note required, non-empty |
| `failed` | `pending` | Agent (`reopen_eyeball`) | "I fixed it, look again"; reason recorded |
| `passed` | `pending` | Agent (`reopen_eyeball`) | "I changed this area" |
| any non-archived | `archived` | Agent or human | Task obsolete (feature removed, misfiled) |

Any other transition is rejected by `store.py` with a clear error. `archived` is terminal and hidden from all default queries.

The human may also re-verdict an already-resolved task from the dashboard (`passed` → `failed`, `failed` → `passed`); the same note rule applies. Only `archived` tasks are immutable.

## MCP surface

| Tool | Signature | Notes |
|---|---|---|
| `create_eyeball` | `(title, path, what_to_check, feature?, priority?, files?) -> id` | Captures branch/commit automatically. |
| `list_eyeballs` | `(status?, feature?, path_prefix?, file_prefix?) -> tasks[]` | Default (no args) returns `failed` then `pending`. `archived` is excluded unless explicitly requested via `status='archived'`. |
| `get_eyeball` | `(id) -> task` | |
| `reopen_eyeball` | `(id, reason) -> task` | The fix→recheck loop. |
| `update_eyeball` | `(id, title?, path?, what_to_check?, feature?, priority?, files?)` | Cannot touch `status` or `note`. |
| `archive_eyeball` | `(id, reason)` | |

No tool accepts `status='passed'`. `update_eyeball` rejects `status` entirely.

### REST API

The dashboard's surface, mirroring the same store:

- `GET  /api/tasks?status=&feature=` — list
- `POST /api/tasks/{id}/verdict` — `{ verdict: "pass" | "fail", note?: string }`; 400 if `fail` with empty note
- `POST /api/tasks/{id}/archive`
- `GET  /api/config` / `PUT /api/config` — read/edit `base_url`
- `GET  /api/events` — SSE stream of task create/update events

## Dashboard

Served at `http://localhost:7317` by `eyeball serve`. Split view.

**Left rail — the queue.** Grouped by `feature`, sorted by priority then age, in three zones:

- **Needs your eyes** (`pending`) — the actual work, expanded
- **Awaiting fix** (`failed`) — collapsed count; already rejected, ball is with the agent
- **Verified** (`passed`) — collapsed archive, searchable

**Right — the live app**, iframed at `base_url + path`. Selecting a task navigates it.

`base_url` is editable inline in the header. Dev server ports change constantly; that must not require editing a config file.

**Verdict panel**, under the selected task: `what_to_check` rendered large, then **Pass** / **Fail**. Fail opens a note field and will not submit empty.

**Keyboard:** `j`/`k` navigate, `p` pass, `f` fail, `o` pop out to a real browser tab.

**Live updates:** SSE pushes newly created tasks into an open dashboard, so tasks filed mid-session appear without a refresh.

**Framing fallback:** if the target page refuses to be framed (`X-Frame-Options` / `frame-ancestors`), the pane detects the failed load and swaps to an "Open ↗" card. Dev servers rarely block framing, but the tool must degrade rather than show a blank rectangle.

## The skill

Installed by `eyeball init` to `.claude/skills/eyeball/SKILL.md`. Its substance, in priority order:

1. **One task = one checkable claim.** "Check the checkout page" is useless. "Cart badge count updates without a page refresh after adding an item" is a task. This is where tools of this kind rot, so it leads.
2. `what_to_check` states an **observable outcome**, never an implementation detail.
3. `path` includes whatever query params or state are needed to actually reach the thing.
4. **Before** modifying a UI area: `list_eyeballs(file_prefix=…)` to see what is known-good and what is outstanding.
5. **Failed tasks are pre-scoped bug reports.** Read them first. Fix, then `reopen_eyeball(id, reason)` — never file a fresh duplicate, which would sever the history.
6. **Creating a task is not verification.** Never report a feature as working because a task exists for it.

## The hook

`eyeball init` installs a SessionStart hook that runs `eyeball digest`, which reads SQLite directly (no server required) and emits:

```
Eyeball: 2 FAILED awaiting fix, 5 pending review.
  #12 /cart      "Cart badge live-updates" — "badge only updates after refresh"
  #14 /checkout  "Mobile layout"           — "pay button overlaps footer at 375px"
```

Requirements:

- Silent (no output) when there is nothing pending or failed.
- **Always exits 0**, including when `.eyeball/db.sqlite` is missing, corrupt, or locked. A tracker that can break session startup is worse than no tracker.
- Guarded by a short timeout.

## Error handling

| Situation | Behavior |
|---|---|
| MCP tool called with no `.eyeball/` present | Error naming the fix: "run `eyeball init` in the repo root" |
| Fail verdict with empty note | 400 (REST) / tool error, with the reason |
| Agent attempts `status='passed'` | Rejected at the `store.py` layer, not just the adapter |
| Illegal transition (e.g. `archived` → `pending`) | Rejected with current and attempted status named |
| DB locked | `busy_timeout` 5000ms, then a clear error |
| Port already in use on `serve` | Fail fast, name the port and the config key |
| Not a git repo | `branch`/`commit_sha` null; everything else works |
| Page refuses framing | Fallback "Open ↗" card |

## Testing

- **`store.py` — TDD, the priority.** Transition legality table, fail-requires-note, *agent-cannot-pass*, `file_prefix`/`path_prefix` filters, archived exclusion from defaults.
- **`api.py`** — FastAPI `TestClient`: verdict endpoint validation, config round-trip, SSE emits on create.
- **`mcp_server.py`** — tools are thin wrappers; test registration, and that `create_eyeball` captures git context against a fixture repo (and degrades when there isn't one).
- **`gitctx.py`** — fixture repo with a known branch and commit; plus the non-repo case.
- **Frontend** — logic kept thin; Vitest over the grouping/sorting pure functions only. No heavy component tests.
- **End-to-end smoke** — `init` → MCP `create_eyeball` → REST verdict → `digest` reflects it. One test, covering the seam that matters: two processes, one file.

## Open decisions deferred

- Auto-re-arm of passed tasks on file change. Rejected for v1 as too noisy; the `files` column is stored so it stays possible later.
- Priority-based notifications / desktop alerts. Not needed while the dashboard is a tab you keep open.
