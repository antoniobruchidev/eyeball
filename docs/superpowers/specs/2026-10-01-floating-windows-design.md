# Floating windows dashboard — design

Decided with the user on 2026-10-01. The goal is to replace the fixed grid
dashboard with a ComfyUI-style workspace.

> **Since then** (checked against the code on 2026-10-25):
> - The Verdict and Screening windows were folded into the Queue window (2026-10-01 queue by page).
> - Devices, Room and Files windows were added (2026-10-17 devices, sharing, room; 2026-10-19 filetree viewer).

## Layout

- **Fixed:** the header (title, base URL, docs chips, error, flash). Nothing
  else is pinned.
- **Canvas:** everything between the header and the dock. When no window is
  showing, the canvas holds a single hint pointing at the dock and nothing
  else.
- **Dock:** a bar at the bottom of the page with one chip per panel. Clicking
  a collapsed chip opens that panel as a window; clicking the chip of an
  open window brings it to the front.
- **Panels:** Queue, Preview, Verdict, Screening, Services, Terminal. Every
  one starts collapsed on a fresh layout.

## Windows

- Drag by the title bar. Resize from any edge or corner. Minimum 240×140.
- The title-bar collapse button sends the window back to the dock.
- Clicking anywhere in a window brings it to the front.
- Windows stay inside the canvas, and part of the title bar always stays
  reachable, including after the browser is resized.
- Open/closed state, position, size and stacking order persist in
  localStorage. Storage failures are swallowed, the same as the existing
  terminal-height and services-collapse preferences.
- While any drag or resize is in progress, a transparent shield covers the
  page so the preview iframe cannot swallow pointer events.

## Text scaling

- Queue, Verdict, Screening and Services scale their content with CSS
  `zoom`. The factor is `sqrt(area / base area)`, clamped to 0.85–1.6.
- The terminal scales by setting xterm's `fontSize` (13 × the factor), then
  re-fitting and sending the new size to the pty. `zoom` would break
  xterm's cell measurement.
- The preview is never scaled: it is the page under review.

## Panel specifics

- **Preview:** only renders for a task with previews. Its chip is disabled
  for other tasks but stays open in the layout, so it comes back when a
  preview task is selected. Badge: number of pending tasks with previews.
- **Queue:** badge shows the number of pending tasks. Failed tasks are
  excluded because they are waiting on the agent, not the human.
- **Verdict:** holds `TaskPane` (the link-out for dev-server tasks) above
  `VerdictPanel`. With nothing selected, it shows the old "Nothing to
  eyeball" message.
- **Screening:** the report, or "No screening report for this task."
- **Services:** the strip loses its own Hide/Show toggle, which the dock
  replaces.
- **Terminal:** only in the dock when `config.terminal` is on. The drawer's
  own open/close, height grip and one-row peek are removed; the window does
  those jobs.

## Hotkeys

- `j`/`k` also open the Queue window.
- `f` opens the Verdict window, then focuses the note.
- "Adopt into fail note" opens the Verdict window, then adopts the text.
- `p` and `o` are unchanged; neither needs a window.

## Out of scope

- Phone layouts: native Android and iOS apps are planned instead.
- New dependencies: dragging uses hand-rolled pointer events.
