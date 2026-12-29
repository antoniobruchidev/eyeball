# Interactive commands

Some commands can't run inside Claude's own shell: `sudo`, a password
prompt, `ssh` asking for a passphrase, a login that opens a browser. Others
are yours to run: one Claude is not allowed to, or one you want to run
yourself. With the [terminal](terminal.md) on, Claude opens such a command
for you instead of printing it for you to copy. Back to the [README](../README.md).

## Contents

- [Handing a command over](#handing-a-command-over)
  - [What Claude calls](#what-claude-calls)
  - [Requirements](#requirements)
- [Running it](#running-it)
  - [Nothing runs until you press Enter](#nothing-runs-until-you-press-enter)
  - [Where and how it runs](#where-and-how-it-runs)
- [The result](#the-result)
  - [How the tab ends](#how-the-tab-ends)
  - [What eyeball keeps](#what-eyeball-keeps)
  - [How the result reaches Claude](#how-the-result-reaches-claude)
- [Housekeeping](#housekeeping)
  - [Tabs and the session limit](#tabs-and-the-session-limit)
  - [The old commands companion](#the-old-commands-companion)

## Handing a command over

### What Claude calls

Claude calls the `open_interactive_command` tool with the command, a
one-line reason and its working directory, then carries on with whatever
else it can do. A new tab opens in the Terminal window (the window opens if
it was closed), showing the command and the reason.

### Requirements

- `eyeball serve --terminal`. Without it the tool says so.
- Claude running inside a tab of the dashboard's terminal, or in a
  [chat](chat.md). Claude started anywhere else is told to print the command for
  you instead.
- The `eyeball` MCP server from `eyeball init`.
- For Claude in a terminal tab, the `eyeball handoffs` hook from `eyeball init`.
  Repos set up before this feature need `eyeball init` run again. A chat doesn't
  need the hook.

## Running it

### Nothing runs until you press Enter

The prompt reads `Enter to run, Ctrl-C to cancel`. Only Enter on its own
counts:

- Anything typed before the prompt appeared is discarded.
- A line with other text on it is refused with a reminder, so keystrokes
  meant for another tab, or a voice message, can't start it.
- A command or reason containing control characters (escape sequences,
  carriage returns) or invisible formatting characters is refused, so what
  the tab shows is what runs.

### Where and how it runs

The command runs on this machine, as you, in a shell of its own, so it
can't change Claude's environment. It runs in the directory Claude asked
for when that is inside the repo or one of its worktrees (subdirectories
included). Any other directory is refused. You type your password or answer
the prompt in the tab like in any other terminal.

## The result

### How the tab ends

When the command ends, the tab stays open, read-only, with a marker saying
how it ended:

- its exit status
- `cancelled`, if you pressed Ctrl-C at the Enter prompt
- `closed`, if you closed the tab before the command finished

These are kept apart so Claude never mistakes a cancel for a failure.

### What eyeball keeps

Eyeball keeps the exit status and the last lines of visible output (ANSI
stripped) in memory only, so restarting `eyeball serve` forgets them.
Claude reads them with `get_interactive_command`.

### How the result reaches Claude

It depends on what Claude is doing:

- **Busy**: the `eyeball handoffs` hook hands the result to Claude at its
  next step, labelled as program output.
- **Idle**: eyeball wakes Claude with a short message pasted into its
  terminal tab, the same way [voice input](voice-input.md) does. The
  message never contains the command's output; Claude reads that with
  `get_interactive_command`. The wake-up waits while you have typed into
  Claude's tab in the last 30 seconds, and while a permission prompt is
  open there, then tries again. It works only while `claude` itself holds
  the requesting tab: not after it quit, and not while it is suspended with
  Ctrl-Z or running in the background.
- **Interrupted**: if you stop Claude with Esc, its turn ends without the
  event that marks it idle, so no wake-up comes. The result reaches Claude
  as context at its next step instead.

In a [chat](chat.md) it is simpler. While Claude works, it gets the result at its
next step. Otherwise a message **From Eyeball** appears in the chat and Claude goes
on by itself. It never comes while a question is open.

## Housekeeping

### Tabs and the session limit

Handed-over tabs count toward the
[ten-session limit](terminal.md#the-ten-session-limit). When all ten exist
and some are finished, read-only command tabs, the oldest finished one is
dropped to make room. A new one is refused only when every tab is live.

### The old commands companion

This feature replaces the old commands companion. Its history under
`~/.eyeball/<repo>-<digest>/commands/` is no longer read or written, and you
can delete that directory by hand.
