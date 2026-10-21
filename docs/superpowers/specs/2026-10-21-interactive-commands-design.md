# Interactive commands handed to the owner — design

Date: 2026-10-21. Status: awaiting owner approval.

## Intent

Claude cannot drive interactive commands: `eas login`, `git rebase -i`,
setup wizards, anything that asks questions or needs arrow keys. Today
Claude prints them and the owner copies them into a terminal. Instead,
Claude calls an eyeball MCP tool that opens a new tab in the dashboard's
terminal window with the command already there; the owner drives it like
any shell. When the command ends, Claude gets its exit code and last
lines on its own and carries on — without waiting for it, and woken up
if it had already gone idle.

This replaces the commands companion (2026-10-19), which the owner tried
and rejected: one merge produced an endless list of commands to review.
The companion is removed as part of this work.

## Goals

- An MCP tool Claude calls with a command line (and an optional one-line
  reason shown to the owner). It returns at once; Claude keeps working.
- The command runs in a new dashboard terminal tab, on the eyeball
  machine, as the owner, in the repo root, in its own shell — never in
  Claude's shells, so it cannot change Claude's environment.
- When the command ends, eyeball records its exit code and its last
  lines of visible output (plain text, ANSI stripped) and gets them to
  the Claude session that asked.
- If that Claude session is busy, the result reaches it at its next step.
  If it is idle (turn finished), eyeball wakes it by submitting a short
  message into its terminal session, the path voice input already uses.
- The finished tab stays open, read-only, showing what happened.
- The command runs in Claude's working directory at the time of the call
  (often a git worktree), not necessarily where `serve` started.
  **My call:** the MCP call carries that cwd, and the server accepts it
  only if it is the repo root or a worktree of the same repository
  (same git common dir); otherwise it refuses.
- The terminal cap rises from 4 to 10 (`MAX_SESSIONS`,
  `src/eyeball/terminal.py:68`). Command tabs count toward it.
- When a new tab would exceed the cap and finished read-only command tabs
  exist, the oldest finished one is dropped and the new one opens. Only
  when every tab is live does the cap refuse.
- The commands companion goes away entirely: watcher, history store,
  routes, `eyeball command-done` hook and its registration, the
  dashboard window, its config (`commands_budget_mb`), docs and tests.

## Non-goals

- The phone app. Web dashboard only for now; the phone comes later.
- Solving logins that need a browser on the client device. A browser a
  command opens appears on the eyeball machine — fine at the desk.
  Device-code logins (`gh auth login`) print a URL and code; making those
  links tappable on the phone is a phone-phase concern.
- Changing Claude's own shell (`source venv/bin/activate`, `export`).
  These only affect the tab, by construction.
- Claude typing into the tab after it opens. Once open, the tab is the
  owner's.

## Anti-goals

- Anything that floods the owner with things to review (what killed the
  companion). One tab per request, nothing else appears.
- A wake-up message that lands on an open Claude permission prompt and
  answers it, or is otherwise submitted somewhere the owner did not
  expect.
- A command starting without the owner seeing what it is (see
  "Confirmation" below).
- Losing the result: a command that finishes while Claude is busy, idle,
  or after the owner closed the tab must still be reported, and a tab
  closed early must read as "closed before it finished", not a failure.

## Constraints and existing facts

- The terminal exists only under `eyeball serve --terminal`. Without it
  the tool refuses with a clear message.
- The MCP server is a separate process (`eyeball mcp`, a child of
  `claude`). It reaches `serve` only over loopback HTTP.
- Sessions started from an eyeball terminal tab carry
  `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN` and `EYEBALL_REPLY_URL`
  (`terminal.py:946`); Claude's hooks and its MCP server inherit them.
  This is how the tool knows who is asking and where to deliver.
- **Builder's call (mine):** the tool only works when Claude itself runs
  inside an eyeball terminal tab — that is the only case where eyeball
  can identify and wake the requester. Outside one, the tool refuses and
  says to print the command instead.
- Today an exited session is dropped 60 s after exit
  (`EXITED_GRACE_SECONDS`, `Registry.reap`), and exited sessions do not
  count toward the cap. Command tabs need to outlive that grace (until
  evicted or closed by the owner) and must count toward the cap while
  kept.
- The dashboard currently hides exited sessions from the tab bar
  (`TerminalPanel.tsx` filters `!s.exited`); finished command tabs must
  stay listed and render read-only (no input sent, replayed scrollback
  shown, a clear "finished, exit N" marker).
- Remote access, the Host guard, ticket-gated WebSockets and owner-only
  rules apply unchanged; the new HTTP endpoint is authorised by the
  requester's reply token, compared as bytes like the existing ones.
- 10 sessions × 4 tickets = 40, under `MAX_OUTSTANDING_TICKETS = 64`.
  Log cap is 16 MB per session (≈160 MB worst case). The tab bar must
  stay usable with 10 tabs, including on narrow widths.

## How it works (decided)

1. Claude calls the tool with `command` and optional `reason`.
2. The MCP server posts to `serve` with the requester's reply token. The
   server creates a session that runs the command through the owner's
   shell (so the exit status is the command's own), labels the tab with
   the command, and returns a short id. The tool returns that id
   immediately with "opened in the dashboard terminal; the result will
   arrive by itself".
3. The owner drives the tab. When the child exits, the server stores the
   result for the requester: command, exit code (or "closed by the owner
   before it finished"), and the last ~40 lines of screen text, capped in
   bytes. The tab becomes read-only.
4. Delivery:
   - **Busy requester:** a hook in the requester's Claude session picks
     up pending results at its next step and adds them as context, then
     marks them delivered.
   - **Idle requester:** eyeball submits a short message into the
     requester's terminal session, e.g. ``[eyeball] `eas login` finished
     with exit 0. Read the result with <tool> <id>.``. **My call:** the
     wake-up never carries command output, because a submitted message
     reaches Claude with the owner's authority and the output comes from
     third-party programs. The output reaches Claude only as tool data
     (the read tool) or as hook context clearly labelled as command
     output. Idle means Claude's last turn ended
     (the Stop hook already reports this) and no prompt has been
     submitted since, and no permission prompt is open.
   - A result is delivered once, by whichever path gets there first.
   - If the requester session is gone, the result stays visible in the
     finished tab and nowhere else.
5. A tool reads a result by id. It is the main way the output lines
   reach Claude after a wake-up, and lets Claude check on demand.
6. Results live in memory only. **My call:** the requester's Claude runs
   inside an eyeball terminal and dies with `serve`, so nobody is left to
   deliver to after a restart; running command tabs die with `serve` too.
7. `eyeball command-done` stays as a silent no-op command so repos
   initialised earlier, whose settings still register it, don't break;
   `eyeball init` stops registering it.

## Left to the builder

- Exact tool names, payload shapes and route paths.
- Which hook events carry busy/idle state (e.g. adding `UserPromptSubmit`
  to mark busy) and which hook delivers pending results, keeping each
  hook fast and silent outside eyeball terminals, as the existing ones are.
- How screen text is extracted (strip escapes from the log tail, or
  replay into a terminal emulator) as long as it reads like what the
  owner saw.
- The read-only tab's visual treatment and the eviction notice wording.
- Order of work; removing the companion first is fine.

## Confirmation (owner's decision)

Nothing runs until the owner presses Enter. The session runs a small
eyeball wrapper that prints the command (and the reason, if given) and
"Enter to run, Ctrl-C to cancel", then execs the command through the
owner's shell on Enter. The session model stays "the child's exit ends
the command": the exit status is the command's own, and a cancel at the
prompt is reported as "cancelled by the owner" (distinct from a failure
and from "closed before it finished"). A tab still waiting for Enter is
live and counts toward the cap. This holds even when the eyeball MCP
tools are allow-listed and Claude Code shows no permission prompt.

## Wake-up safety (owner's decision)

The wake-up stays automatic but holds back when it could land badly:
it is not submitted while the owner has typed into the requester's tab
within the last ~30 seconds, or while a permission prompt is open there.
Eyeball retries after the hold; if the requester becomes busy meanwhile,
the result goes out through the next-step hook instead. Residual risk
accepted: an old, untouched draft or an open menu may still catch the
message.
