# Claude's commands — a read-only companion for the terminal

Date: 2026-10-19 · Status: built, then removed; replaced by interactive commands (2026-10-21) · Mockup: eyeball #113

> **Since then** (checked against the code on 2026-10-25):
> - None of this exists any more. `eyeball command-done` survives only as a retired no-op.

## Why

Claude is doing more and more on its own, and narrating less of it. The
shell is where that work actually happens. The owner wants to watch it — to
follow along and learn from it — not to supervise or intervene. When Claude
runs inside one of eyeball's terminals, the dashboard should show every
Bash command Claude runs, labelled with the exact command, with its output
streaming live, in a window next to the terminal.

Claude Code's own screen only shows a collapsed preview of each command's
output; this is the full thing.

## Goals

- Every Bash command Claude runs inside an eyeball terminal opens a block in
  a **Claude's commands** window: `$ <exact command>`, the output streaming
  live, then the outcome (`✓ exit 0 · 2.1s`, `✗ exit 1 · 6.2s`).
- Per-program muting ("don't show"), reversible through a registry.
- A history of past conversations, kept on disk under a per-repo budget
  (default 1 GB), with a per-conversation **Keep** that protects it from
  every kind of cleanup.
- A resumed Claude conversation picks its history back up automatically.

## Non-goals

- **The phone app.** Web dashboard only for this version (owner's decision).
  The phone comes later.
- **Claude started outside an eyeball terminal.** Not mirrored. Nothing
  happens, and nothing errors.
- Any input. No typing, no buttons that act on a command.

## Anti-goals — failure even if it technically works

- **Interfering with Claude's shells in any way.** No rewriting commands, no
  wrapping them, no writing to their stdin, files, or terminal, no signals.
  The companion reads; it never writes to anything Claude owns.
- **Changing Claude Code's permission behaviour.** No hook may return a
  permission decision or `updatedInput`. (Investigated and rejected: a
  PreToolUse rewrite needs `permissionDecision: "allow"` to apply silently,
  which would skip the owner's permission prompt for every command, and
  permission rules are evaluated against the rewritten command, so
  `Bash(git status)` allow rules would stop matching.)
- **Leaking output.** Command output carries secrets (env dumps, tokens in
  logs). Testers, probe tokens, the screener, and anyone but the owner never
  see it.

## How capture works (decided)

Observed on this machine (Claude Code, 2026-10-19), from inside a Bash tool
call:

```
cmdline: /bin/bash -c source ~/.claude/shell-snapshots/snapshot-bash-….sh 2>/dev/null || true
         && shopt -u extglob … && eval '<the exact command>' && pwd -P >| /tmp/claude-…-cwd
fd 1, 2: /tmp/claude-1000/<project-slug>/<conversation-id>/tasks/<task-id>.output
parent:  the `claude` process (a member of eyeball's PTY session)
own sid: a new session (setsid), no controlling tty
```

The same holds for `run_in_background` commands: the process is a direct
child of `claude`, and its `.output` file grows as it runs (verified: three
`tick` lines visible two seconds into a six-second loop).

So eyeball **observes** rather than intercepts:

1. For each live terminal session whose agent is Claude (`session_agent`
   already finds the `claude` pid via `/proc`), poll the `claude` process's
   children.
2. A child is a Bash tool call when its cmdline matches the shape above and
   its fd 1 resolves to a `…/<conversation-id>/tasks/<task-id>.output` file.
3. The **command** is the argument to `eval '…'`, un-quoted (Claude escapes
   `'` inside it as `'"'"'`). The **conversation id** is the path segment
   before `tasks/`. The **task id** is the file's basename.
4. Follow the `.output` file from byte 0 (it may already hold output by the
   time the process is seen) and stream new bytes to viewers until the
   process is gone, then do a final read.
5. **Exit status** comes from report-only hooks (below). The block shows
   `✗ exit N` when a code can be read, `✗ failed` when the hook says it
   failed but no code can be read, and `finished · Ns` when no report
   arrives at all *(fallback ladder is my call)*.

The hooks: `eyeball command-done`, installed by `eyeball init` alongside the
existing Stop and Notification hooks, on **both** `PostToolUse` and
`PostToolUseFailure` with matcher `Bash` *(the second hook is my call: a
failing command may fire only the failure event, and its code may only be
in an error string such as "Exit code 1" — parsing that is another
reliance on internals, handled with the same never-guess rule)*.
Each is `async: true`, always exits 0, prints nothing, and returns no
decision. It posts the hook's `session_id`, the command, and whatever
exit/interrupt information the event carries to a loopback endpoint locked
by the session's existing `EYEBALL_REPLY_TOKEN` (same lock as `/replies`
and `/notices`). It is a no-op when `EYEBALL_TERMINAL_SESSION` is unset.
The builder should confirm the actual payloads on the installed Claude Code
before relying on any field.

**Background commands** (`run_in_background`): the hook fires when the
command is launched, not when it ends, so its report is never taken as the
outcome. A background block stays `running` until its process is gone,
then shows `finished · Ns` with no exit code *(my call)*.

**This relies on Claude Code internals** (the cmdline shape and the
`.output` file), not a documented interface. When a Claude child process
looks like a Bash call but doesn't match the expected shape, the window
shows one line — "Can't mirror commands from this Claude Code version" —
and keeps watching. It never guesses.

Linux only (`/proc`). Elsewhere the window says the feature needs Linux.

## Muting (decided)

- Each block has a `don't show:` row with **one tick per program** in the
  command.
- **Programs** are found by splitting the command the way the shell would:
  on `|`, `&&`, `||`, `;`, `&` and newlines that are not inside quotes. In
  each piece the program is the first word after any leading `VAR=value`
  assignments. Contents of `$( … )` and backticks do not count. `cd` is a
  program like any other.
- **Rule:** a command is shown unless **every** program in it is muted.
  `cd web && npm test` shows if either `cd` or `npm` is unmuted;
  `git log | grep fix` disappears only when both `git` and `grep` are ticked.
  Any number of pieces works the same way.
- Muting a program mutes it everywhere it appears (all `git` commands, not
  just `git status`).
- Ticking does not reach back: blocks already on screen stay.
- A command that is hidden **vanishes entirely**: it is not shown, not
  stored, and not streamed. Only a count is kept. *(My call, from the
  mockup; owner approved the mockup.)*
- **Registry** ("Hidden programs"): per repo, persisted in eyeball's
  database, survives restarts. Each row: program, when it was hidden, how
  many commands it has skipped, **Show again**. Opened from the commands
  window's bar and from a **Hidden** chip in the dock.

## History, storage, and the 1 GB budget (decided)

- History is keyed by **Claude's conversation id**, not by eyeball terminal.
  `claude --resume` / `--continue` keeps the conversation id (Claude Code
  docs: only `/branch` and `--fork-session` mint new ones), so a resumed
  conversation shows its earlier commands above the new ones. A fresh
  conversation in the same terminal starts empty.
- Stored under `~/.eyeball/<repo folder name>-<short hash of the repo path>/commands/` (the folder name, not the dashboard label, so renaming the tab never orphans history)
  *(the hash suffix is my call: two checkouts with the same folder name must
  not share a folder)*. Directories 0700, files 0600, created that way, never
  chmodded after.
- **Budget: per repo**, default **1 GB**, changeable from a setting in the
  web dashboard (owner only). It is a limit eyeball enforces, not space
  reserved up front. Each repo's `eyeball serve` manages only its own
  folder; no server ever touches another repo's history.
- **Warning at 75%** of that repo's budget: a bar in the commands window —
  "Command history is using 790 MB of 1 GB".
- **Lowering the budget** below current usage triggers the same cleanup as
  filling up *(my call)*.
- **When full**, delete this repo's **oldest non-kept conversations first**
  *("oldest" means least recently active, so a resumed conversation counts
  as fresh — my call)*. Never a conversation with a command still running.
- **Keep**: one checkbox per conversation. A kept conversation is exempt
  from both automatic cleanup and **Clear history**. **Kept conversations
  count toward the budget.** If everything left is kept and the budget is
  full, recording stops and the warning bar says so and asks the owner to
  untick something; it resumes on its own once there is room.
- **Clear history**: a dashboard button that deletes this project's
  non-kept, non-running conversations, after a confirmation *(confirm is my
  call)*. It does not touch the hidden-programs registry.
- **One runaway command**: per-command output is capped at 64 MB; past
  that the block says how much more was produced and stops storing it
  *(cap and number are my call — without one, a single `yes` can evict
  every other conversation)*.
- **Saving stopped ≠ watching stopped.** When saving stops (budget full of
  kept conversations, or a command past its cap), live streaming to the
  browser carries on and the block is marked "not saved" *(my call)*. The
  live path must therefore not depend on the on-disk log.

## The window (decided, per mockup #113)

- A floating window, **Claude's commands**, with a `read-only` pill, beside
  the Claude terminal. With several Claude terminals open, the window
  **follows the terminal tab being viewed**; the History view lists every
  conversation regardless *(my call; the owner left it open)*. It follows the existing `FloatingWindow` / dock
  conventions. A **Commands** dock chip with a count of blocks shown.
- Blocks: `$ command` header, status on the right (`● running 4s`,
  `✓ exit 0 · 2.1s`, `✗ exit 1 · 6.2s`, `finished · 3.0s` when no status
  arrived), output below, the `don't show:` ticks and a timestamp at the
  bottom.
- Follows the live end while scrolled to the bottom; scrolling up stops the
  jump and shows **↓ Back to live**.
- A **History** view inside the window: one row per conversation — when it
  started, how many commands, size on disk, **Keep**, **Open** (loads that
  conversation's commands read-only).
- Output is rendered as text, never HTML. Commands aren't on a tty so
  colour codes are rare; handle them as the builder sees fit (strip or
  render), but never as markup.

## Access

Owner only — the same gate as `may_hear_replies`. Testers, probe tokens and
the screener get neither the window, the history, the registry, nor the
endpoints. The hook endpoint is loopback-only and locked by the per-session
reply token.

## Left to the builder

- Polling interval and mechanism for discovering children (a few hundred ms
  is plenty), and how the file is followed.
- How live bytes reach the browser: a new frame type on the existing
  terminal WebSocket or a separate socket. Either way it must use the
  existing ticket scheme and the owner gate.
- How the PostToolUse report is matched to the observed process (the
  conversation id plus the command text, most recent unmatched, is the
  obvious key; parallel identical commands may tie — pick a sensible rule).
- Schema for the registry and the per-conversation metadata, and whether
  metadata lives in the DB or next to the logs.
- What `eyeball purge` does with `~/.eyeball/<project>/commands/`.
  Constraint: it must follow the existing rule that purge keeps history by
  default.
- Exact copy of banners and empty states.
