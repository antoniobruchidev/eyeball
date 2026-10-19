# Files: a read-only tree, a viewer, and files Claude sends you

Date: 2026-10-19. Status: design, awaiting approval.
Mockups: eyeball #123 (desktop), #124 (phone).

## Why

The owner reviews a check and wants to read the files it touched. Today
that means leaving the dashboard for an editor, which is impossible when
reviewing remotely from the phone or from a browser over the tunnel.

The same gap shows up mid-conversation. At home the owner says "show me
the spec" and Claude opens it locally. Remotely there is no way for
Claude to put a file in front of them: a plan, a spec, a Python or TS
file, a screenshot, a recording.

## What this is

One read-only viewer, reached three ways:

1. **From a task.** A check's pane lists its files. Tapping one opens it.
2. **From Claude.** In a session the owner asks for a file. Claude calls
   one eyeball tool, and the file is sent to wherever the owner is looking.
   The phone buzzes and opens it. The dashboard opens it in a window.
3. **From the tree.** A Files window in the dashboard, and a screen in the
   app, for looking around. Each file has a colour by type and its
   `FILETREE.md` summary when there is one.

The viewer shows code with syntax highlighting, renders markdown, displays
images, and plays audio and video. It never edits anything.

## Goals

- The owner reads the current version of any git-tracked file in the repo,
  from the dashboard or the app, local or remote.
- Claude can send the owner a file or a directory from a session. It
  arrives with a buzz on the phone and opens on its own.
- A task's pane lists the files behind it, including ones the task's
  commit changed but Claude did not declare.
- The tree tells file types apart at a glance by colour, and shows each
  file's one-line summary when the repo has `FILETREE.md`.

## Non-goals (this version)

- **Diffs.** The viewer shows the current version only. Per-task diffs
  are the next phase; this design should not block them.
- **Editing**, in any form.
- **Untracked files.** Only files git tracks are served (decided by the
  owner). To show an uncommitted file, Claude `git add`s it first.
- **Files outside the repo.**

## Anti-goals: a failure even if it works

- **A tester or probe token sees source.** The tree, the viewer, task file
  lists and sent files are for the **owner token and the owner's own
  devices only**. Testers and probe testers never see them, not even as a
  count or a disabled button.
- **A secret is served.** `.eyeball/` and anything git does not track are
  never served, and neither are tracked files that look like secrets
  (`.env`, `*.pem`, key files). A path outside the repo, or one reached
  through a symlink pointing outside it, is refused.
- **Agent-written content runs.** Markdown and code are agent-authored, so
  they render inert, with the same rules as `CLAUDE.md` and memories in the
  docs strip. Raw HTML stays text, and no script runs. An `.html` or
  `.svg` file is shown as source text, never rendered.
- **Content leaks through the notification.** A buzz names the repo and
  says a file arrived. The file name and content are fetched after the
  tap, over the authenticated connection, never through Expo or the lock
  screen.

## The parts

### 1. Serving files (server)

- **Tree endpoint.** It returns git-tracked paths (`git ls-files`, from the
  repo root) with size, type category, and, when `FILETREE.md` exists, the
  summary and whether it may be stale.
  - "Stale" means the hash on the manifest line no longer matches the
    file's git blob hash. The manifest's 8-hex hashes appear to be git blob
    hash prefixes (empty files are `e69de29b`); the builder confirms
    against the filetree plugin's script.
  - Files missing from the manifest appear with no summary.
  - A missing or malformed `FILETREE.md` simply means no summaries. The
    tree never depends on it.
- **File endpoint.** It returns one file's content by repo-relative path.
  It serves only if the path is in `git ls-files` and passes the secret
  rules above.
  - Text over about 1 MB returns the first part, flagged as truncated.
  - Images, audio and video stream with range requests.
  - Other binaries return metadata only.
- **Branch and commit** of the working tree come with each file, for the
  viewer's header line. The content is the working-tree version (current
  as on disk), not `HEAD`.
- Every route here is owner-only, using the existing role checks in
  `remoteauth.py`. A restricted token gets the same refusal any other
  owner-only route gives.
- **Which checkout** (decided by the owner): a file is read from the
  checkout it came from. A sent file is read from the sending session's
  checkout, which may be a `.claude/worktrees/...` worktree sharing the main
  server. A task's files are read from the checkout of the task's branch.
  "Tracked", the secret rules, and the header's branch and commit all
  apply per checkout. The server only reads checkouts that are worktrees
  of this repo (`git worktree list`), never an arbitrary directory. The
  tree window shows the main checkout. Whether it can switch between
  worktrees is the builder's call.
- **Testers stop seeing file names** (decided by the owner, in scope).
  Today `/api/tasks` sends shared tasks' `files` and `commit_sha` to tester
  and probe tokens, and accepts a `file_prefix` filter from them. Both are
  stripped or refused for restricted roles, and the web and app tester
  views are checked to cope without them.

### 2. The viewer (dashboard and app)

- **Dashboard:** a floating window, like the others. A sent file opens it
  on top. Several viewers may be open at once (builder's call).
- **App:** a screen pushed over the current one, with Back. A `Tree`
  button shows the file's place in the tree.
- **Header line:** path, branch @ short commit, size or line count,
  language or type, and a `read-only` marker.
- **Rendering by type:**
  - code is syntax-highlighted;
  - markdown is rendered with the same sanitising rules eyeball already
    applies to agent markdown;
  - images fit and zoom;
  - audio and video get a native player;
  - anything else shows name and size.
- **Highlighting** comes from a library bundled with the dashboard and the
  app, not loaded from a CDN (the dashboard works offline on the LAN).

### 3. The tree (dashboard Files window, app Files screen)

- Directories collapse and expand. A filter box matches file names and
  summaries.
- Each file has a **colour dot by type** (palette in mockup #123):
  - Python, TS/TSX, JS, CSS, HTML, Markdown;
  - config (JSON, TOML, YAML);
  - image, audio and video share one colour;
  - lockfiles and everything else are grey.
  - **Test files** show a ring in their language colour instead of a
    filled dot.
- The summary sits under the name in muted text, one line, truncated.
- A summary that may be stale carries a small "summary may be stale" mark.
- With no `FILETREE.md`, the window shows a one-line hint that summaries
  are available, pointing to the install offer (part 6).

### 4. Files behind a task

- **The task's commit is the commit holding the work** (decided by the
  owner). Today `commit_sha` is HEAD at filing, which is usually the commit
  *before* the work (#114–122 all carry `093111b`). The eyeball skill
  changes to tell Claude to commit the work before filing its tasks, so
  `commit_sha` is that commit. The same anchor serves per-task diffs in
  the next phase.
- The task pane gets a Files section: the task's declared `files`, plus
  files changed in the task's commit (`commit_sha` against its parent)
  that were not declared, marked "in the commit, not declared".
- Tasks filed before this change have no trustworthy anchor. For them,
  and for any task whose commit is not reachable, the undeclared list is
  omitted rather than guessed.
- A declared file that is no longer tracked is listed but not openable,
  with a short reason.
- Tapping a file opens the viewer. This shows in the dashboard's check
  pane and the app's check screen, owner and owner's devices only.

### 5. Claude sends a file

- **A new MCP tool** on eyeball's existing MCP server takes a repo-relative
  path (file or directory) and an optional one-line reason. It refuses a
  path the file endpoint would refuse, with the reason.
  - A directory is sent as its slice of the tree.
- **The send is kept** as a new inbox kind next to replies and permission
  notices, so it shows in catch-up after the buzz is gone, with Claude's
  reason line. The inbox table's `kind` check and its `session_id NOT
  NULL` need a migration, because a send may come from a Claude session
  that is not in an eyeball terminal.
- **Phone:** it buzzes "File from <repo>" (push kind `file`). Tapping the
  buzz opens the file directly. If the app is in the foreground, the file
  opens at once.
- **Dashboard:** it opens the viewer on top. If several dashboards are
  open, each one opens it.
- **The "Buzz my phone" switch** controls only the buzz. A send is always
  kept in the inbox, whatever the switch says, unlike replies, which are
  not kept when it is off. Off means no buzz, and the dashboard still
  opens the file. (My call: a send is something the owner asked for, so
  it must not vanish when no dashboard is open. Because the row is always
  written, it can also be the cross-process signal `serve` watches.)
- **The eyeball skill** gains a short section: use this tool when the
  owner asks to see a file. At home Claude may also just open it locally.
  The tool never takes the place of answering in chat.

### 6. Offering the filetree plugin

- `eyeball init` ends by offering the filetree plugin when the repo has no
  `FILETREE.md`. The offer says what the plugin adds (a one-line summary
  per file in the Files window), that it pays off more the bigger the
  repo, and gives the commands to install it (marketplace
  `nekocode/filetree-skill`) and to run `/filetree:init`.
- The eyeball skill tells Claude to make the same offer once, when
  installing eyeball in a repo without `FILETREE.md`.
- Nothing is installed or generated without a yes. The offer is printed
  text and an agent instruction, never an automatic step.
- The Files window hint (part 3) points to the same thing.

## Constraints

- Builds on what exists: floating windows, the app's screens and catch-up,
  the inbox table, push via Expo, `remoteauth` roles, the `mdrender` and
  `Markdown` sanitising, and `gitctx`.
- Python server (FastAPI, sqlite migrations in `store.py` only), React +
  Vite web, Expo app. No new runtime service.
- The MCP server never reaches the dashboard's HTTP API through a shell.
  How a send made in the MCP process reaches `serve` (for the buzz and the
  dashboard) is the builder's call. The existing cross-process change
  detection is the obvious path.

## Left to the builder

- Highlighting library choice (web and app; the app may render via the
  existing DOM-view bridge).
- Exact type-to-colour mapping beyond the mockup, and light-theme values.
- The truncation threshold, and how a truncated text file says so.
- Whether the app's Files screen is reached from the queue header, the
  catch-up screen, or both.
- How many viewer windows the dashboard allows at once.
