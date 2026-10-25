# The docs strip: CLAUDE.md and memories on the dashboard

Date: 2026-08-20
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The docs strip is a set of chips in the header (2026-10-01 floating windows).

## Problem

What an agent session knows about a repo lives in files the dashboard
cannot show: the repo's CLAUDE.md, and the project memory Claude Code keeps
under `~/.claude/projects/<slug>/memory/`. Reviewing them means leaving the
dashboard and knowing where to look — and for a cross-repo service, knowing
where to look somewhere else entirely. The human reviewing an agent's work
should be able to read the agent's contract and notebook next to the queue
it produced.

## What we are building

A **docs strip** in the dashboard header area: one chip group per
authorized root — this repo first, then each declared service — listing
that root's CLAUDE.md and project memory files. Clicking a doc opens a
modal that renders the file as native-feeling formatted markdown.

Decisions already settled:

- **Viewer only.** No editing, no deleting. CLAUDE.md and memories are the
  agent's contract and notebook; they change through the agent or an
  editor, and the dashboard reads them.
- **Roots derive from what is already authorized.** This repo, plus each
  declared service's `cwd` and step `cwd`s — agent-written and
  human-confirmed through the existing services.json flow — each promoted
  to its git toplevel. No new field in services.json.
- **Rendering happens on the preview origin**, never the dashboard's own —
  the same jail agent-authored preview HTML already renders in.
- **Native markdown styling.** The rendered page carries an inlined
  markdown stylesheet — headings, code blocks, tables, lists styled like a
  proper markdown viewer, light/dark via `prefers-color-scheme`, palette
  matched to the dashboard.

## Security position

CLAUDE.md and memory files are agent-authored content. Rendered
unsanitized on the dashboard origin, a hostile fragment in one of them
would be an XSS that can click Pass — the drive-by class this project
exists to guard against. So they render where hostile content already
renders:

- **The preview origin**, in a sandboxed iframe without
  `allow-same-origin`, under the preview host's CSP. A malicious memory
  file lands in the same jail a malicious preview lands in; one rule
  covers both: *agent-authored content renders on the preview origin.*
- **Raw HTML is disabled in the renderer.** markdown-it-py runs with
  `html=False`, so `<script>` in a source file arrives as escaped text,
  not markup. The sandbox and CSP are belt-and-braces above that, not the
  only wall.
- **The browser never names a path.** `/api/docs` returns opaque
  deterministic ids (hashes of resolved paths, computed server-side); the
  render route resolves ids to paths from its own registry. Nothing in any
  request can point the reader outside the discovered set.
- Exposure model matches previews: the render route is localhost-only and
  header-free (an iframe cannot send custom headers), and cross-origin
  pages cannot read its responses. The listing route, which reveals file
  names and titles, is dashboard-guarded like the env routes.

## Doc discovery

A new module, `docsources.py`:

- **Roots**: the repo root, then each declared service's `cwd_abs` and
  every step's `cwd_abs`, deduplicated, each promoted to its git toplevel
  (`git -C <dir> rev-parse --show-toplevel`; a non-git dir stands as
  itself). Promotion to the toplevel is the one step that leaves the
  literally-authorized directory, and it is deliberate: a declared
  `apps/api` cwd means the agent works in that repo, and CLAUDE.md lives
  at repo roots. Nothing above the toplevel is ever touched.
- **Per root**: `<root>/CLAUDE.md` if present; the memory directory
  `~/.claude/projects/<slug>/memory/` if present, where `slug` is the
  root's absolute path with every character outside `[A-Za-z0-9]` mapped
  to `-` (verified against Claude Code's own layout: this repo's
  `/media/dev/eyeball_tracker` → `-media-dev-eyeball-tracker`). From the
  memory dir: `MEMORY.md` first, then every other `*.md` file, sorted by
  name. Nothing else is read — no recursion, no other extensions.
- **Titles**: CLAUDE.md and MEMORY.md by filename; memory files by their
  frontmatter `name:` (fallback filename), with frontmatter `description:`
  carried as a hover subtitle. Frontmatter parsing is a few lines of
  splitting, not a YAML dependency: `name:` and `description:` values on
  their own lines between `---` fences.
- **Groups**: `{scope: "repo" | <service name>, root, docs: [...]}` where
  a doc is `{id, kind: "claude_md" | "memory_index" | "memory", title,
  description, mtime}`. A root contributing nothing yields no group. A
  broken services.json contributes only the repo group — the strip's
  existing error rendering already covers saying why.

Ids are `sha256(resolved path)[:16]`, computed at listing time and
recomputed at render time from a fresh discovery pass — the registry is
derived state, never stored, so a doc deleted between listing and click
404s honestly.

## Server surface

- `GET /api/docs` (dashboard app, `Depends(_from_the_dashboard)`): the
  groups above. Reads are fresh per request; no caching, no SSE — the
  modal refetches when opened.
- `GET /doc/{id}` (preview app): resolves the id against a fresh
  discovery pass, reads the file, renders markdown-it-py (`html=False` —
  already in the environment as a transitive dependency, promoted to a
  declared one in pyproject.toml because we now import it),
  wraps it in a standalone document with the inlined markdown stylesheet,
  and serves it with the preview host's hardening (nosniff; CSP permitting
  inline styles and nothing networked; the dashboard frames it sandboxed).
  Unknown id or unreadable file → 404/plain-text reason, the preview
  host's existing not-found shape.
- **Link rewriting**, in the renderer:
  - A relative link to `<something>.md` (MEMORY.md's index links) rewrites
    to `/doc/{id}` of that sibling file when it is in the discovered set,
    and renders as plain text when it is not.
  - `[[name]]` wikilinks link to the memory file whose frontmatter `name:`
    (or filename stem) matches, same-group only; an unmatched `[[name]]`
    renders as inline code, matching how memory conventions treat
    not-yet-written links.
  - Absolute and external URLs pass through untouched; the sandbox and CSP
    decide what they can do (navigation from a sandboxed frame opens
    nothing without `allow-popups`, which stays off).

## Dashboard UI

- A **docs strip** row in the header area beside the services strip: per
  group, a small scope label ("repo", then service names) followed by doc
  chips — `CLAUDE.md`, `MEMORY.md`, then memory titles; `description` as
  the chip's `title` hover. Kind shows as a subtle glyph, not words.
- Clicking a chip opens a **modal** (EnvModal's pattern: overlay, Escape
  closes) whose body is an `<iframe>` at the preview-origin `/doc/{id}`
  URL, sandboxed exactly as PreviewPane frames previews, `src` built the
  same way (`window.location.hostname` + `preview_port` — the same ::1
  trap applies and the same rule avoids it).
- No docs anywhere → no strip. The strip fetches `/api/docs` on mount and
  on modal open; it does not poll.

## Deliberately not in v1

- Editing or deleting anything (viewer only, settled above).
- User-level files (`~/.claude/CLAUDE.md`) — personal, cross-project
  content stays off a repo dashboard.
- Nested CLAUDE.md discovery inside a repo (root only; nesting can come
  when a repo that uses it appears).
- Watching files for changes (fresh reads per open are enough for docs
  that change a few times a day).
- Search across memories.

## Testing

- **docsources**: slug derivation (including `_` → `-`); toplevel
  promotion (a subdir cwd finds its repo's CLAUDE.md); confinement (a
  service cwd outside every git repo contributes only itself; nothing
  above a toplevel is read); frontmatter title/description extraction;
  deterministic ids; deleted-between-list-and-render 404s.
- **Renderer**: a fixture containing `<script>alert(1)</script>` arrives
  escaped in the output HTML (the load-bearing test); relative-md and
  wikilink rewriting; unmatched links degrade as specified; stylesheet
  inlined; CSP header present.
- **API**: `/api/docs` guarded (drive-by client 403s); groups shape;
  broken services.json still yields the repo group.
- **Web**: strip renders groups and chips from a fixture payload; modal
  opens with a sandboxed iframe pointed at the preview origin; no-docs
  renders nothing.
