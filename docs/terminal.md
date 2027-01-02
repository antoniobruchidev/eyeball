# The terminal

`eyeball serve --terminal` puts a shell in a Terminal window, opened from
the dock at the bottom of the dashboard. It is off by default and owner
only. For a repo that [the repo manager](manager.md#settings) runs, turn on
**Terminal** in its Settings instead of using the flag. Back to the
[README](../README.md).

## Contents

- [Using it](#using-it)
  - [Where it opens](#where-it-opens)
  - [Window size and text size](#window-size-and-text-size)
  - [Copying and pasting](#copying-and-pasting)
- [Sessions](#sessions)
  - [Sessions outlive the browser tab](#sessions-outlive-the-browser-tab)
  - [Several viewers at once](#several-viewers-at-once)
  - [Slow viewers are dropped](#slow-viewers-are-dropped)
  - [The ten-session limit](#the-ten-session-limit)
  - [What the session list says](#what-the-session-list-says)
- [When sessions end](#when-sessions-end)
  - [Idle and exited sessions](#idle-and-exited-sessions)
  - [When serve stops](#when-serve-stops)
  - [What is not cleaned up](#what-is-not-cleaned-up)
- [The remote lock](#the-remote-lock)
  - [Setting the password](#setting-the-password)
  - [What is gated](#what-is-gated)
  - [How long an unlock lasts](#how-long-an-unlock-lasts)
  - [Wrong passwords](#wrong-passwords)
- [Logs and safety](#logs-and-safety)
  - [Session logs](#session-logs)
  - [Why it is a flag](#why-it-is-a-flag)
  - [The startup warning](#the-startup-warning)

## Using it

### Where it opens

The shell opens in the project root: the directory holding `.eyeball/`,
`.claude/` and your git checkout, which is where `claude` expects to run.
It is a real PTY, so Claude's TUI, Ctrl-C and job control all work.

These build on it: [interactive commands](interactive-commands.md) that
Claude hands to you, [voice input](voice-input.md), and the
[chat with Claude or Codex](chat.md), a window to talk to them without a terminal. A
chat moves into a terminal tab with **Open in terminal**, and back.

### Window size and text size

Making the window bigger also makes the text bigger, and the session is
told its new size. Collapsing the window to the dock disconnects this
viewer only. Sessions keep running and reattach when you open it again.

### Copying and pasting

Drag to select, then copy with Cmd+C on a Mac. While Claude or another
program uses the mouse itself, hold Shift while dragging, or Option on a Mac.

Claude can also copy by itself. A browser may refuse that, always on a plain
`http` page from another computer. A **Copy** button then appears above the
terminal. In the [chat](chat.md#copying) every code block has one.

## Sessions

### Sessions outlive the browser tab

Start Claude on your laptop, close the lid, open the dashboard on your
phone, and you are back in the same session with its scrollback. The
running process never knew you left.

### Several viewers at once

Attached viewers are mirrored, not isolated: everyone attached sees the
same output and can type. The phone app is one of them: its
[Terminal page](mobile-app.md#terminal) attaches to the same sessions. The PTY
takes the smallest attached viewer's size, so a laptop and a phone attached
together reflow to the phone's size instead of wrapping unreadably. This works
the same for any number of viewers.

A resize message outside sane bounds is clamped, not rejected, so a stray
value from the browser can't crash the PTY. One that isn't a number at all
is dropped, because one viewer's size is every viewer's size.

### Slow viewers are dropped

A viewer that stops reading its output (a background tab on a slow
connection, say) is dropped so it can't stall the PTY for everyone else.
Its socket is closed with code 1013, the session keeps running, and the
terminal window shows a **Reattach** button. The window tells this apart
from the session ending and never shows a dropped viewer as a dead shell.

### A lost connection

If the connection drops, as when your computer slept or changed networks, the
terminal window says **Connection lost** and connects again by itself. The session
goes on meanwhile. What you type before it is back is not sent. On another device
it asks for the terminal password first if the unlock has ended, as it has after a
sleep.

### The ten-session limit

At most ten sessions exist at once. An eleventh is refused with 409 and the
message the window shows word for word: "10 terminal sessions are already
open. Close one before starting another."

Handed-over [command tabs](interactive-commands.md#tabs-and-the-session-limit)
count toward the ten, but a finished one is dropped to make room before
anything is refused.

The × on a session's tab closes that session immediately, with no
confirmation. It sends the same SIGHUP-then-SIGKILL as `serve` stopping,
aimed at one session.

### What the session list says

Each row from `GET /api/terminal/sessions`, and the response that creates
a session, carries two fields about what is in front:

- `foreground_agent`: the agent that is the foreground program in that
  terminal, or null when it is something else (a shell prompt, a
  suspended Claude, an editor).
- `at_prompt`: true only for a plain shell session sitting at its prompt. A
  [handoff](interactive-commands.md) command tab is never at a prompt.

[Voice input](voice-input.md) uses the first. It is refused with 409
("Claude is not the program in front in that terminal; nothing was sent")
unless Claude is the foreground program. The check runs before the clip is
read and again after transcription. Both refusals carry
`"reason": "not_foreground"`, so a client can tell them from the other 409s
(a session that ended) without matching the message. In the second case the
409 also carries the transcript as `text`, so nothing the person said is
lost.

## When sessions end

### Idle and exited sessions

- A session with nothing attached, no output and no use for eight hours is
  closed. With Claude in front, or a question of Claude's open, it is three
  days. Reading its chat on the phone, a message to Claude and an answer count
  as use.
- A session whose shell has exited stays listed for a minute so you can see
  how it ended.

Neither is a timer. Both are checked the next time the dashboard asks for
the session list, so a session nobody's dashboard queries again stays
alive, idle, until `eyeball serve` exits.

### When serve stops

Sessions don't outlive `eyeball serve`. Stopping it sends SIGHUP to every
session (what a closing terminal sends, and what an interactive shell knows
how to handle), then SIGKILLs whatever is left five seconds later. All
sessions close at once, so four stubborn shells cost one five-second wait,
not twenty seconds.

The repo manager's page counts the open sessions, and the
[chats](chat.md#when-a-chat-ends), and asks before it stops or restarts a repo.

This covers the whole terminal session, not just the shell. `sleep 60 &`
and anything else you put in the background goes with it, because a shell
puts each background job in its own process group.

### What is not cleaned up

- A SIGKILLed `eyeball serve` runs no cleanup and leaves everything
  running, sessions and background jobs alike.
- On a system with no `/proc`, such as macOS, the session's processes can't
  be listed, so the shell dies and its background jobs don't.
- A process that deliberately left the session (`setsid`, `nohup`
  patterns, a daemon that daemonizes properly) is no longer part of it, and
  eyeball doesn't chase it.

## The remote lock

A device that reaches the dashboard over the network starts with the terminal
locked. It opens only after the terminal password, a second secret on top of
the login token and the Allow. The password also guards other actions, on
every server that other devices can reach, with or without a terminal.
Requests from this machine never ask. The phone side is in [Mobile
app](mobile-app.md#unlocking-the-terminal), which also covers [the terminal on
the phone](mobile-app.md#terminal). The threat model is in
[Security](security.md#the-terminal-lock).

### Setting the password

```bash
eyeball terminal-password          # asks twice, input hidden
eyeball terminal-password --clear  # removes it
```

- It is set from the command line only, with this command or in
  [`eyeball setup`](installing.md#your-phone-and-other-computers). No dashboard
  route can set, change, clear or read it.
- There is one password per user, shared by every repo's server and the repo
  manager. The hash (scrypt, never the password) is in `terminal_password`
  in `$XDG_CONFIG_HOME/eyeball`, which is `~/.config/eyeball` by default,
  mode 0600.
- It must be at least 8 characters.
- A change or a clear takes effect without a restart and ends every unlock.
- With no password set, remote devices are refused everything it guards.
  They are not let in.
- `serve` warns at startup when other devices can reach it and no password is
  set.

### What is gated

For a remote device, these need an unlock:

- creating a session, closing one, and attaching to one
- from the phone app, writing to Claude, and seeing what a
  [permission question](phone-and-claude.md#permission-questions) is about or
  answering it
- [voice input](voice-input.md)
- everything in the dashboard's [chat with Claude or Codex](chat.md#from-another-device),
  its titles too. The one exception is the
  [notices for the phone](chat.md#from-another-device)
- Connect phone, Allow on a pending device, and Rotate
- [Services](services.md): Start, Stop, and reading, writing or deleting a
  key in the env file
- on the [repo manager's page](manager.md#what-needs-the-terminal-password),
  everything but looking at the list, Deny and Forget

This holds with the terminal off too: letting a device in counts for every
repo on the machine, so one repo without the password would open all of them.
A locked device gets 403, and a locked-out one 423.

These are not gated: opening a repo and its queue, its files, the session list,
the service list and logs, reading the chat with Claude and its replies, Forget
and Deny. Forget and Deny only
remove access.

### How long an unlock lasts

An unlock counts for one server: the manager and each repo ask once. The
phone app does this for you: you enter the password once for a computer and all
its running repos. An unlock ends after:

- 10 minutes without terminal activity. Looking at a terminal is none, and neither
  is a window that connects again by itself
- the page hidden for 30 seconds, in the browser
- your computer waking from sleep, in the browser
- the app going to the background, on the phone
- a page reload, or **Lock now** at the top of the page
- Forget or Rotate of that device
- a password change or clear
- a restart of that server

**Stay unlocked longer**, in the Devices panel, makes three of these longer: 8
hours without activity, a hidden page doesn't lock, and the phone app locks after 30
minutes in the background. It is off until you turn it on, which needs the terminal
password, and it counts for every repo and device of the computer. A device that is
unlocked already follows with its next unlock. When you turn it off, such a device
still locks after 10 minutes without activity. The phone app does this from version
1.1.0 on, with its latest update; an older one goes on locking at once.

With it on, lock the screen of your devices when you leave them: whoever gets to one
whose screen is open can run commands on your computer. Browsers don't tell a page
that the screen was locked, only a sleep can be noticed. So a computer whose screen
was locked without sleeping is still unlocked here when you come back to it.

A session whose unlock ends keeps running. Its window shows Locked and the
unlock prompt, not "session ended", and hides what the shell said.

### Wrong passwords

- 5 wrong passwords lock a device out, of every repo on the machine and the
  manager together. Clear it with **Clear lockout** in the Devices panel, on
  this machine or on another device that is unlocked. A device cannot clear
  its own. A phone that connected each repo separately counts as one device per
  repo.
- More than 20 wrong passwords in an hour, across the whole host, refuse
  every remote unlock, and stay refused while more than 20 wrong
  passwords fall within the last hour (a rolling window).
- The counters survive restarts and are shared by every repo's server on
  the host.
- If the counter file is corrupt, every remote unlock is refused until you
  delete it.

## Logs and safety

### Session logs

Each session writes `.eyeball/logs/terminal-<id>.log`, mode 0600, capped at
16 MB with a marker line when a session's output reaches the cap. It
records output, not keystrokes: output is the record of what happened, and
logging keystrokes would capture what you type at prompts that don't echo.
**The log does contain any secret that was ever displayed on screen.**

### Why it is a flag

The terminal is a flag and not a `config.json` key on purpose. Config is
writable over HTTP, so a key would let a request switch on the ability to
spawn shells. Only whoever starts `serve` decides, or for a repo in the
[repo manager](manager.md#settings), its owner on the manager's page. See
[Why some settings are flags only](serving.md#why-some-settings-are-flags-only).

### The startup warning

With `--terminal` on, `serve` prints a warning next to the dashboard URLs:
anyone who can open the dashboard can run commands on this machine. On a
non-loopback bind, a second line says this includes every device that can
reach the host, and points at tailnet ACLs as the restriction (see
[With the terminal on](remote-access.md#with-the-terminal-on)). If you
start `--terminal` and don't see those lines, look again: they are
expected, not an error.
