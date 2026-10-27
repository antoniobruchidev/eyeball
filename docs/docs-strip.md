# The docs strip

A strip above the queue lists the same documents a coding agent reads at
the start of its session: the repo's `CLAUDE.md` and its project memories,
and the same for each declared service. Back to the [README](../README.md).

## Contents

- [What it lists](#what-it-lists)
  - [Roots](#roots)
  - [Files read per root](#files-read-per-root)
- [Reading a doc](#reading-a-doc)
  - [Chips](#chips)
  - [Read-only viewer](#read-only-viewer)
- [Why it is sandboxed](#why-it-is-sandboxed)
  - [Rendering on the preview origin](#rendering-on-the-preview-origin)
  - [No paths in the browser](#no-paths-in-the-browser)

## What it lists

### Roots

The roots are not free-form. They are the repo the strip runs from, plus
the `cwd`s that [`services.json`](services.md#servicesjson) declares (which
the agent writes and you confirm). Each root is promoted to its git
toplevel: a declared `apps/api` means the agent works in that repo, and
`CLAUDE.md` lives at its top.

### Files read per root

Per root, only `CLAUDE.md` and the memory directory's own `*.md` files are
read. Nothing above a toplevel, and nothing else inside one. A file that is
a symlink is followed to its target.

## Reading a doc

### Chips

Each doc is a chip, grouped under its scope (the repo, or a service by
name). A memory file is titled from its own frontmatter when it has one.

### Read-only viewer

Clicking a chip opens the doc in a modal. There is nothing on the strip to
edit or write back.

## Why it is sandboxed

### Rendering on the preview origin

These docs are agent-written content that you open because an agent says
it is worth reading, so they get the same treatment as
[hosted previews](hosted-previews.md#isolation). They render on the preview
origin, not the dashboard's, in a sandboxed iframe without
`allow-same-origin`. The markdown is parsed with raw HTML disabled, so a
`<script>` tag in a memory file shows up as escaped text, never as a tag.

Rendered unsanitized on the dashboard, that markdown would be an XSS on the
dashboard's own origin, able to click Pass on a task by itself.

### No paths in the browser

The listing API strips paths and roots before it answers. To the browser a
chip's whole address is an opaque id. Each request resolves the id with a
fresh discovery pass, not a lookup into stored state, so a file deleted
since the listing returns 404 instead of stale content.
