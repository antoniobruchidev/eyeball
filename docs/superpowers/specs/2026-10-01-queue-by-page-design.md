# Queue by page, with an attached verdict pane — design

Decided with the user on 2026-10-01. It builds on the floating-windows
dashboard (`2026-10-01-floating-windows-design.md`).

> **Since then** (checked against the code on 2026-10-25):
> - Page rows and their checkboxes gave way to tier/who groups and route chips (2026-10-18 repo-shaped queue).
> - The dock also has Devices, Room and Files (later specs).

## Why

The queue groups tasks by feature, and the Verdict window shows one task at
a time. That task is often a condensed instruction covering several pages
behind one Open button. The human wants to work page by page: open a page,
see every check filed against it, and verdict each check on its own, with
a note either way.

## The Queue window

The Queue window now holds two columns: the list on the left and an
attached pane on the right. It is one window, so it moves, resizes and
scales its text as a unit. Its base size grows to 840×600 so both columns
fit at scale 1.

### The list

- **Zones stay:** Needs your eyes, Screened by Claude, Awaiting fix,
  Verified (with its filter).
- **Page rows.** Inside each zone, tasks are grouped by their exact `path`
  string (`/cart` and `/cart?step=2` are different pages). A page row shows
  the path and a count badge in the same style as the dock chip's. The
  count is the number of that page's tasks in that zone.
- **Previews.** Each preview task (any task with previews) is its own
  row, labelled with its title and the `preview` chip, because previews
  share a placeholder path and are unrelated documents.
- **Order.** Pages appear in the order of their first task in the zone's
  existing task order. Within a page, tasks keep that same order.
- **Checks.** Expanding a page row lists its checks, one per task. Each
  check shows its title and, when it has one, a small chip with its
  `feature`. The screening in-flight hourglass and the failed styling stay
  on the check.
- **Expansion.**
  - When the selection lands on a check, that check's page expands. That
    covers the auto-selection on load, a selection after a verdict, and
    `j`/`k`.
  - Clicking a page row toggles it, including the selected check's page,
    so a click never appears to do nothing. Expansion state is per zone
    and in-memory only.
- **Screening selection.** In "Needs your eyes", each check keeps its
  checkbox, and the zone's select-all checkbox stays. A page row also gets
  a checkbox:
  - checked when all its pending checks are selected;
  - clicking it selects or deselects all of them.
- **Hotkeys.** `j`/`k` move through checks in display order (page by page,
  check by check), across the same set of tasks they cover today.

### The attached pane

- **What it shows.** The selected check only.
- **Screening on top.** When the task has a screening report, the existing
  report appears first. "Adopt into fail note" fills the note in the same
  pane and focuses it.
- **The verdict section,** in this order:
  - the title;
  - what to check;
  - an Open ↗ link to the page (for a dev-server task), or for a preview,
    the version bar stays in the Preview window;
  - the status-aware note label (see Notes);
  - the note box;
  - Pass / Fail;
  - Archive….
- **Note box placeholder:** "Note for the agent (required to fail, optional
  to pass)."
- **Dev-server tasks.** The pane also lists the task's files and its
  branch/commit line, as `TaskPane` does today.
- **Previews.** Selecting a preview task opens the Preview window if it is
  docked.
- **Nothing selected.** The pane says "Pick a check to verdict it." If the
  queue is entirely empty, it says the existing "Nothing to eyeball." line
  instead.

### The dock and hotkeys

- **Panels leave the dock.** Verdict and Screening are removed as panels.
  Stored layouts naming them are already dropped by `readLayout`.
- **The dock is now:** Queue (badge = pending tasks), Preview (badge =
  pending tasks with previews), Services, and Terminal when enabled.
- **`f`** opens the Queue window if it is docked, then focuses the pane's
  note.
- **"Adopt"** fills the note directly, since it now lives in the same pane.
- **`p` and `o`** are unchanged.

## Notes

`tasks.note` holds the note from the latest event. There is no schema
change.

- **Pass with a non-empty note** stores the trimmed note, replacing any
  previous value. A whitespace-only note counts as empty.
- **Pass with an empty note** stores NULL, as today.
- **Fail** is unchanged: a note is required, and the trimmed note is
  stored.
- **Reopen and archive** are unchanged: they append `reopened: …` /
  `archived: …` lines.

The pane labels the note by status:

| Status | Label |
|---|---|
| failed | Failed: {note} |
| passed | Passed — note: {note} |
| pending / screened | Earlier notes: {note} (multi-line, as stored) |
| any status with no note | (nothing shown) |

The agent's view:
- **MCP tools.** `get_eyeball` and `list_eyeballs` already return `note`,
  so nothing changes there.
- **Digest.** The session-start digest keeps quoting notes for failed tasks
  only.
- **SKILL.md** says that a passed task can carry a remark from the human:
  worth reading, not a bug report.

## Agent instructions (SKILL.md, "Writing a task")

Add:

- **One page per task.** A change that affects three pages is three tasks,
  even when the claim is the same. The dashboard groups by page, so the
  human sees them together.
- **`what_to_check` is read cold,** by someone who has not seen the
  conversation. No shorthand. Spell out the steps to reach the state.
- **Use `feature` to tie related tasks across pages,** never one task
  listing several pages.

The change lands in `src/eyeball/install/SKILL.md`. A repo picks it up the
next time `eyeball init` runs there.

## Out of scope

- A verdict history table (the user chose the latest-note model).
- Enforcing one page per task in code. `path` is already a single string;
  the condensing happens in prose.
- Phone layouts.

## Testing

- **pytest**
  - A pass stores a non-empty trimmed note.
  - A pass with an empty or whitespace note stores NULL.
  - A fail without a note is still refused.
- **Vitest**
  - Page grouping: exact-path grouping, a preview is its own row, counts,
    and order.
  - Display order for `j`/`k`.
  - The selected check's page expands when the selection lands on it, and it can still be collapsed.
  - The page-row checkbox selects and deselects its pending checks, and
    shows the checked state.
  - Pane: screening above the verdict when present; status-aware labels;
    "Pick a check" when nothing is selected.
  - The dock no longer lists Verdict or Screening.
- **Eyeball tasks**
  - Page rows expand into checks.
  - The pane sits beside the list and scales with the window.
  - A pass note survives and shows as "Passed — note".
  - Reopen #6 (adopt), #8 (scroll) and #24 (preview chip), whose surfaces
    move.
