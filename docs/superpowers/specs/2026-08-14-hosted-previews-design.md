# Hosted Previews — Design

**Date:** 2026-08-14
**Status:** Implemented; see below.
**Builds on:** [2026-08-13 Eyeball Tracker design](2026-08-13-eyeball-tracker-design.md)

> **Since then** (checked against the code on 2026-10-25):
> - The preview server also serves `GET /doc/{doc_id}` (2026-08-20 docs strip).
> - `frame-ancestors` also allows the request's own hostname, over http and https (https from 2026-10-14 voice input).

## Problem

An agent can only file an eyeball task against a page that already exists in the running dev server. That leaves three common cases unserved:

1. **Nothing to point at yet.** The agent has designed a component, a layout, or an email template that is not wired into a route.
2. **The app refuses to be framed.** Many frameworks ship `X-Frame-Options: SAMEORIGIN` or a `frame-ancestors` CSP by default, so the dashboard's preview pane shows nothing and the human must pop out to a tab.
3. **The page is behind authentication.** A cookie session usually survives the iframe (same-site, since ports do not affect site), but any redirect to a hosted identity provider does not — `accounts.google.com` sends `X-Frame-Options: DENY` deliberately. The human must sign in in a real tab first, and some flows never frame at all.

Hosted previews let the agent hand over a complete HTML document and have the companion serve it. The task then points at something that always renders, with no dev server, no auth, and no framework headers in the way.

## Non-goals

- Not a static site host. One self-contained document per version; no asset uploads, no multi-file bundles, no routing within a preview.
- Not a replacement for framing the real app. When the agent is verifying real application behavior, `base_url + path` remains correct.
- Not a general publish channel. A preview exists only as part of an eyeball task; there is no way to publish one without something to check.

## Core design decisions

| Decision | Choice | Why |
|---|---|---|
| Model | HTML is an argument to the existing task tools | One call to file a task with its artifact. No URL to juggle, and every preview is something someone is meant to look at. |
| Versioning | Every publish appends a version; verdicts pin one | Keeps the archive honest — see below. Also makes the fix loop a comparison instead of a memory test. |
| Storage | SQLite, not files on disk | One store, one backup, no orphan sweeping, and the HTML travels with the task it belongs to. |
| Isolation | Separate origin + sandboxed iframe + CSP | Agent-authored JavaScript must never be able to reach the dashboard API. See below. |
| Migration | `PRAGMA user_version`, applied in `init_db` | v0.1 databases already exist in real repos and must upgrade in place. |

### Why versioning is not optional

`verdict_preview_id` records which version the human was actually looking at when they passed or failed.

Without it, an agent republishing after a pass leaves a task marked **Verified** whose preview is markup nobody ever saw. The archive is the codebase-wide memory the whole tool exists to provide; a Verified record that silently stops meaning "someone looked at this" degrades it into noise. Pinning the verdict to a version is what keeps that claim true over time.

### The isolation requirement

The parent design's central invariant is that an agent has no code path to mark its own work verified. Hosted previews create a new one if built naively: HTML served from the dashboard's own origin runs JavaScript **written by the agent**, same-origin with the API, which could do

```js
fetch('/api/tasks/7/verdict', {
  method: 'POST',
  headers: {'content-type': 'application/json', 'X-Eyeball-Dashboard': '1'},
  body: '{"verdict": "pass"}',
})
```

and pass its own task the moment the human opens the preview to look at it. Unlike the documented `curl` gap, which needs a shell, this would be the *designed* path and would fire during normal use.

Four independent layers prevent it. Any one would suffice; they are cheap and they fail independently.

1. **Separate origin.** Previews are served on their own port, so the same-origin policy blocks any read of the dashboard API.
2. **`sandbox="allow-scripts"`** and nothing else — notably no `allow-same-origin` — so the document runs in an opaque origin and cannot use even its own.
3. **CSP `connect-src 'none'`**, which kills `fetch`, `XMLHttpRequest`, WebSocket, EventSource and `sendBeacon`; plus **`form-action 'none'`**, because a form submission is *not* covered by `connect-src` and an auto-submitting `<form action="http://localhost:7317/api/…" method="post">` would otherwise be a live bypass.
4. **The API's existing header requirement.** `X-Eyeball-Dashboard` cannot be set on a cross-origin request without a preflight, which fails.

The preview server exposes **no API routes at all** — even if isolation failed, there is nothing on that origin to call.

## Data model

```sql
PRAGMA user_version = 2;   -- 1 (or 0) is the v0.1 shape

CREATE TABLE previews (
  id         INTEGER PRIMARY KEY,
  task_id    INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  version    INTEGER NOT NULL,          -- 1, 2, 3… per task
  html       TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(task_id, version)
);
CREATE INDEX idx_previews_task ON previews(task_id);

ALTER TABLE tasks ADD COLUMN verdict_preview_id INTEGER REFERENCES previews(id);
```

`version` is assigned by the store as `max(version) + 1` for the task, inside the same transaction as the insert.

Tasks are never deleted in this product — `archive` is a status change — so `ON DELETE CASCADE` is correctness insurance rather than a live path.

**Size limit:** 2 MB per document, enforced in the store and rejected with a `ValidationError` naming the actual size. Silent truncation would produce a preview that renders wrong for reasons nobody can see.

## Migration

`init_db` reads `PRAGMA user_version`. At 0 or 1 it applies the migration inside a single transaction and stamps 2. Idempotent, and an existing v0.1 database upgrades on the first `eyeball serve` or `eyeball mcp` with no user action.

This also gives the project the migration hook it currently lacks entirely. It will be needed again.

## MCP surface

No new tools. Two existing signatures gain one optional argument each:

| Tool | Change |
|---|---|
| `create_eyeball(title, path, what_to_check, …, html=None)` | With `html`, publishes version 1 and links it. `path` may be omitted and stores the label `(hosted preview)`. |
| `reopen_eyeball(task_id, reason, html=None)` | With `html`, appends the next version. |

Folding republish into `reopen` is deliberate: the fix loop *is* reopen, and an agent that has fixed something has a new artifact by definition. A separate `publish_preview` tool would let the reason and the artifact drift out of step.

There is still no tool that sets a verdict, and none of these accept a status.

The skill (`install/SKILL.md`) gains guidance on when a hosted preview is the right choice over a real path: when the thing is not routable yet, when the real app refuses to frame, or when reaching it requires a login the human would have to perform first.

## Serving

`eyeball serve` runs two uvicorn apps in one process via `asyncio.gather`:

| App | Port | Routes |
|---|---|---|
| Dashboard | `port` (7317) | REST, SSE, static dashboard |
| Previews | `preview_port` (7318, new config key) | `GET /p/{task_id}/{version}`, `GET /p/{task_id}` (latest) |

Every preview response carries:

```
Content-Security-Policy: default-src 'self' https: data:;
  script-src 'unsafe-inline' 'unsafe-eval' https: data:;
  style-src 'unsafe-inline' https: data:;
  img-src https: data: blob:; font-src https: data:;
  connect-src 'none'; form-action 'none';
  frame-ancestors http://localhost:{port} http://127.0.0.1:{port}
X-Content-Type-Options: nosniff
```

`frame-ancestors` is built from the **configured** dashboard port, not a literal — hardcoding 7317 would silently stop the preview framing for anyone who changed `port` in `config.json`. Both `localhost` and `127.0.0.1` are listed because either may be how the human reached the dashboard, and they are distinct origins.

`https:` and `data:` remain allowed for images, fonts, styles and scripts, so a CDN stylesheet or webfont still works. The agent can *load* assets; it cannot *call* anything.

Because CSP travels with the response, a preview opened in a real browser tab keeps every restriction except the iframe sandbox — and the separate origin still holds.

## Dashboard

A task with previews frames the preview origin rather than `base_url + path`. The `base_url` header field dims, since it has no bearing on that task.

- **Version bar**, shown only when more than one version exists: `v3 latest · v2 · v1`, with the verdicted version marked (*"you passed v2"*).
- **Source toggle**, showing the raw HTML in a monospace pane. It is the first thing wanted when something renders wrong, and it is nearly free.
- **Open ↗** points at the preview URL, unchanged in behavior.

The API's task payload gains `previews: [{id, version, created_at}]` and `verdict_preview_id`, so the frontend routes on whether previews exist rather than by parsing `path`.

## Error handling

| Situation | Behavior |
|---|---|
| HTML over 2 MB | `ValidationError` naming the actual size |
| `html=""` or whitespace | `ValidationError` — an empty preview is a mistake, not a document |
| Unknown task or version on `/p/…` | 404, plain text |
| Preview port already in use | Same message shape the dashboard port already produces |
| Preview server down while dashboard is up | The unconditional "Open ↗" remains; the pane says which port is not answering |

## Testing

**The migration test comes first**, because it is the only change here that can destroy existing user data. Build a v0.1-shaped database with rows in it, run `init_db`, then assert `user_version` is 2, the new table and column exist, and every original row survived byte-for-byte. Also assert re-running `init_db` is a no-op.

Then:

- **Store:** version numbering across appends, the 2 MB cap, empty-HTML rejection, `verdict_preview_id` pinned by `set_verdict`, and that appending a version does not disturb an earlier verdict's pin.
- **Preview app:** serves the stored document; `/p/{id}` resolves to the latest; unknown ids 404. One test asserts the response actually carries `connect-src 'none'` and `form-action 'none'` — an isolation claim nobody checks is an isolation claim that rots.
- **MCP:** `create_eyeball(html=…)` produces version 1; `reopen_eyeball(html=…)` appends version 2; neither accepts a status.
- **Frontend:** the pure function choosing preview URL versus `base_url + path`, and the version-list shaping.
- **End to end:** agent publishes → human passes → agent reopens with new HTML → the passed record still points at the version that was looked at. This is the test of the provenance claim the versioning design exists to support.

## Open decisions deferred

- **Pruning.** Versions accumulate with no cleanup path. At a few hundred KB each this is not urgent, but a `eyeball prune` command trimming previews on archived tasks is the obvious follow-up.
- **Diffing versions.** Showing what changed between v2 and v3 would sharpen the fix loop further; a side-by-side render is the cheap version of it. Not needed to make the feature useful.
- **Framing diagnostics.** `eyeball init` could detect that the target app sends `X-Frame-Options` and say so, rather than leaving the human to discover a blank pane. Related to this feature's motivation but separable from it.
