# The phone app and the repo manager: design

Date: 2026-12-23. Status: approved by the owner on 2026-12-23.

## Intent

Scan one code, and the phone has every repo of that computer: running, stopped, and those added later. The owner's
words: "if phone connects with the owner token it should be paired to every repo, not only one."

The app also gets a simpler way around. Today each repo is an app of its own with up to six equal tabs, what waits
for the owner is spread over Catch up, Queue and Room, and changing repo means going out first. The owner called the
navigation confusing and chose the draft "What needs you", with Claude as a chat.

## Goals

- One scan per computer, never again for a new or stopped repo. It works before there is any project.
- The app opens on what needs the owner, from all repos.
- Start, stop and restart a repo from the phone, behind the terminal password.
- Talk to Claude as in a chat, and answer its permission questions there.

## Not goals

- Adding repos, machine or repo settings, and managing devices on the phone. The manager's page does that, also in a
  phone's browser. The Devices tab goes, so the app no longer lets a new device in.
- An Android download for everybody, or the app stores.
- Changes for testers and probes, beyond the same look.

It would be a failure if a message meant for Claude answered a permission question, or if a phone that works today
lost its repos without a clear way back.

## Decided by the owner

- The app gets the list from the manager and talks to each repo directly.
- See and open every repo, plus start, stop and restart.
- The draft "What needs you", with the Claude chat.

## Approaches

**Chosen: the list from the manager, the repos directly.** Queue, room, files, terminal and voice keep their
connections. If the manager is down, repos the phone knows still open. The phone must reach the manager's port and the
repos' ports, which Tailscale allows.

*Everything through the manager:* one port, but it would relay terminals, voice and files, and its restart would cut
every open shell. *Repos tell the phone about each other:* the smallest change, but it can't start a stopped repo.

For the chat, three sources were weighed:

- **Chosen: Claude Code's hooks.** They are documented, and Eyeball installs some already.
- Claude's session files: Anthropic documents their format as internal and changing between versions.
- Reading the terminal's screen: a guess, and wrong where it matters most.

## Pairing

- **Connect phone** on the manager gives one link with the manager's address, the owner token and one one-time code.
  It names no repos. Making it asks for the terminal password from another device, as now.
- The phone keeps, per computer, one address, one token and one device secret. It uses them for the manager and all
  its repos. The server already has one owner token and one approval for the whole machine.
- `eyeball setup` ends with this code in the terminal after the phone step, also without a project.
- The code needs an app that knows it. The page says which version. (Call: no second code for older apps.)
- **Phones paired today** go on working until they scan. After the scan, a repo the app already has moves under its
  computer with its choices, if both the server's id and the host are the same. The id alone proves nothing: testers
  know it. A repo that matches only by id stays where it is, and the new one is added beside it.
- **One phone is one device again.** The app shows its old device secrets to that same host only, and the server
  replaces exactly those records by the new one. This is an operation of its own, not Forget: it touches no other
  device, however similar, and doesn't make later repos ask for approval. The phone keeps an old secret until its repo
  has started once with it. Wrong password tries carry over, so scanning again buys no new guesses.
- **Connect to a single repo**, with an address and a token, stays for testers, probes and computers without the
  manager. So does a single repo's own Connect phone code.
- After the owner rotates the token, each computer needs one new scan. The app says so in place of its repos.

## Ways around the app

Two tabs. Pages open on top of them, with Back.

### For you

What waits, from all computers, in this order; empty parts are not shown:

1. **Claude asks**: one card per open question, with the answers on it.
2. **To check**: one line per repo with its count and first check. Never a line per check: a repo can have a thousand.
3. **New**: replies not yet read, files Claude sent, room messages.
4. **Going on**: repos where Claude is working.

The badge counts 1 and 2 by line. It replaces Catch up; everything Catch up can do is reached from here, reading
aloud included. A buzz opens the item itself. A buzz about a new device opens a page that says who asks, with a link
that opens the right place in the phone's browser: the manager's page for a device of the owner, the repo's dashboard
for a tester or probe, since only that repo knows those. (Call.)

### Repos

All repos, grouped by computer, with their state in words and what waits. A stopped or failed repo is there too. If a
computer doesn't answer, its repos stay listed as last seen, marked so. Connect a computer is here, and so is removing
one, with a visible button instead of a long press.

### A repo

One page: Claude, Checks, Room; under Tools: Terminal, Files, Services; then Restart and Stop. A tester sees only
Checks and Room. A repo that isn't running shows why, and Start. A failed one shows the end of its log.

Stop and Restart first say what ends: the open terminals, and Claude in them. Start, stop and restart need the
terminal password, by the app's existing unlock. Without a password on the computer the app says how to set one.

A repo that the manager lists as `outdated` says at the top of its page, and of its old replies page: "This repo still
runs the Eyeball from before the update. Restart it for the chat and its buzzes.", with Restart below.

On tablets the list stays on the left and the page is on the right. Words and look follow the approved draft:
"repo" and "computer", never "server".

## The Claude chat

- One chat per Claude session in an Eyeball terminal. With several in a repo, the page lists them first.
- It shows the owner's messages, Claude's texts as they come, and one quiet line while Claude works. Not each command.
- **Writing:** a text field and the microphone. Voice is as today: record, replay, send or discard. Both need the
  terminal password.
- If Claude isn't running, **Start Claude** does what the terminal's Claude button does.
- **Read aloud** on each reply, with today's player.
- The terminal of the same session is one tap away.

The server keeps the last 200 messages per session in memory, as it does replies today. They go when the terminal
ends. A session that was continued begins with an empty chat, which says that earlier messages are in the terminal.
Only the owner token gets any of it. (Calls.)

A terminal with Claude in front, or with an open question, is closed after three days without use, not after eight
hours like others: the chat holds no socket, so nothing else shows that somebody is there. Reading the chat, a
message and an answer count as use. (Ruling after the final review.)

Reading the chat needs no terminal password, as with replies today. A command may hold a secret, so a question shows
only the repo and the kind of tool until the app is unlocked. (Call.)

The hooks report: a message was sent, Claude said something, Claude finished, Claude asks. A slow or missing server
must never delay Claude: all of them run in the background, except the one that waits for an answer.

### Permission questions

Claude Code has an official hook that may answer for the owner. Tried with version 2.1.357 on 2026-12-23: while the
hook waits, the question stays usable in the terminal; an answer from the hook goes through in about a second; an
answer in the terminal goes through while the hook still waits, and that hook is not told.

- The card shows the tool and all of what it wants to do, such as the whole command, never a shortened one without
  saying so. The answers are **Allow once** and **Deny**. "Always allow" is only in the terminal. (Call.)
- Only an approved phone or other device can answer, never a program on the computer itself: Claude's own commands run
  there and must not approve themselves by one call. This is a hurdle, not a wall, because a program of the owner's
  user can reach the terminal anyway. The dashboard doesn't answer; it has the terminal.
- An answer needs the terminal password and names the exact question. An answer to one that is no longer open is
  refused, and the app says "Already answered".
- The hook waits up to ten minutes. After that only the terminal can answer, and the card says so.
- **No text, spoken or typed, goes to a session that may have an open question.** Text ends with Enter, which would
  choose the first answer. The app says to answer first. This also closes the same gap in today's voice messages.
- Each question is tracked on its own. It counts as closed after an answer from the phone was taken, when that same
  tool call reports that it ran, or when the session reports a new message, the end of its turn or its end. Reports
  from helpers or other tool calls don't close it, nor do the ten minutes. A helper's question closes by the phone's
  answer, by that helper's own tool report or end, or when the session ends, never by what Claude itself reports.
- The notice of a question goes with the question. Whatever leaves one behind (a restart, a terminal closed as idle, a
  failed write), the server puts it away at its start and whenever terminals are listed: every notice without a live
  terminal and an open question or announcement behind it. A notice card in the app has **Dismiss**, which answers nothing.
- Questions with options are answered on the card, with the options or the owner's own words. A plan is shown whole.
- A Deny or Esc at the computer may report nothing. The card can then be put away, but this only hides it. Text is
  allowed again after something was written in the terminal itself, which the app offers to open.
- In a repo without the new hooks nothing can be sent, typed or spoken: a spoken message could answer Yes. The words of
  a spoken one are given back. The same goes for voice from the dashboard. App 1.0.0 doesn't say that it asks for this
  care, so its voice works as before, held back from the moment Claude's permission notice arrives, which is some
  seconds late. (Ruling after the final review; it changes "voice works as today".)
- If anything fails, no answer is given and the terminal's question stays. Nothing is ever allowed by default.

When Claude asks the owner to choose between options, the chat shows the question and options. Whether the phone can
answer it is learned first (below); otherwise it opens the terminal.

## Server parts

- The manager's list already has a repo's port, https and server id. It gains the address, because a repo can have one
  of its own. A repo that listens only on the computer is listed as such.
- **Buzzes belong to the computer, not to a repo.** The phone registers once, with the manager, and every repo uses
  that. A repo added later buzzes from its first question.
- **Buzz my phone** off stops the buzz only. Questions and replies are still kept and shown in the app; today they are
  lost. (Call.)
- One entry of the terminal password unlocks the manager and all running repos. One that is stopped or doesn't answer
  is skipped and never keeps the rest locked. A repo started later is unlocked when it is first needed.
- The app asks the manager for the list, and each running repo for what waits there, as it does now. (Call: the
  manager goes on asking no repo, so one that hangs can't hold up the list.)
- Every device route keeps its checks: owner only, terminal password, device approval. The hook routes ask for the
  session's own token, as now, and from now on also refuse calls from other computers.
- Repos set up earlier need the new hooks: `eyeball init` adds them. The manager's page shows which repos lack them,
  with a button that does it. It changes `.claude/settings.json`, which is often in git, so it asks first. Without
  them the chat shows finished replies only, and says why.

## Learned from the real Claude Code

Tried with 2.1.357 on 2026-12-23 by `scripts/claude-hooks-check.py`, which repeats all of it for a new version.

| Question | Answer |
|---|---|
| Does a late answer from the hook, after one in the terminal, do nothing? | Yes, also when the next question is open. |
| Do questions from Claude's helpers (subagents) arrive the same way? | Yes, marked with `agent_id`. Helpers run in the background: **Claude's own turn may end, and new messages go through, while a helper's question is open.** |
| Can the hook answer when Claude offers options? | Yes, now documented: `updatedInput` with `answers`, several joined by commas, own words too. A plan needs `updatedInput` with the same input. |
| Do Claude's texts still appear without delay with the hook in the background? | Yes, in several parts; all parts together are the text of Stop. |
| What is reported after Esc on a question? | Nothing. |
| Does a question carry the id of its tool call? | No. The later report has the same input. **Not so when answered in the terminal: options come back with `answers` and `annotations` added, a plan with no input at all.** |
| Are several questions asked at once? | No, the next is reported once the one before is answered. |
| How long is a question on the screen after a Deny from the hook? | About 0.1 seconds. |
| Does the end of a helper say which Claude it was? | Yes, its hook has the same `CLAUDE_PID` as Claude's own, and `agent_id`. |
| Is anything reported while Claude's question is open? | Only the notice after 6 seconds. A background command that ends waits until the answer; a message queued earlier was reported when it was sent. |

## Testing

- Server and app logic in the normal suites, with a stand-in for Claude that sends what the hooks were seen to send.
- One small check with the real Claude Code, run by hand, that repeats the trial above. It is for new versions.
- Screens: a real phone, by the owner, as eyeball checks: scan, a repo added later, start and stop, the chat, voice,
  Allow and Deny, an answer at the computer, a buzz, moving from today's app.

## Order

Three parts, each useful by itself: the server's side; pairing with the new navigation; the chat with questions. The
app needs no new native module, but an update over the air reaches only builds of the same version, so 1.1.0 is a new build.

A release, a push and an app build or update each wait for the owner's yes.
