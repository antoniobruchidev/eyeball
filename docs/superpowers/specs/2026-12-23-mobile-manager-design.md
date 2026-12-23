# The phone app and the repo manager: design

Date: 2026-12-23. Status: draft, waiting for the owner's approval.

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
  computer with its choices, matched by the server's id. The app hands the server its old device secrets, and the
  server deletes those records, so that one phone is one device again.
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
aloud included. A buzz opens the item itself. A buzz about a new device opens a page that says to let it in on the
manager's page.

### Repos

All repos, grouped by computer, with their state in words and what waits. A stopped or failed repo is there too. If a
computer doesn't answer, its repos stay listed as last seen, marked so. Connect a computer is here, and so is removing
one, with a visible button instead of a long press.

### A repo

One page: Claude, Checks, Room; under Tools: Terminal, Files, Services; then Restart and Stop. A tester sees only
Checks and Room. A repo that isn't running shows why, and Start. A failed one shows the end of its log.

Stop and Restart first say what ends: the open terminals, and Claude in them. Start, stop and restart need the
terminal password, by the app's existing unlock. Without a password on the computer the app says how to set one.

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

The hooks report: a message was sent, Claude said something, Claude finished, Claude asks. A slow or missing server
must never delay Claude: all of them run in the background, except the one that waits for an answer.

### Permission questions

Claude Code has an official hook that may answer for the owner. Tried with version 2.1.357 on 2026-12-23: while the
hook waits, the question stays usable in the terminal; an answer from the hook goes through in about a second; an
answer in the terminal goes through while the hook still waits, and that hook is not told.

- The card shows the tool and all of what it wants to do, such as the whole command, never a shortened one without
  saying so. The answers are **Allow once** and **Deny**. "Always allow" is only in the terminal. (Call.)
- An answer needs the terminal password and names the exact question. An answer to one that is no longer open is
  refused, and the app says "Already answered".
- The hook waits up to ten minutes. After that only the terminal can answer, and the card says so.
- Whatever else the session reports afterwards closes the question. A Deny or Esc at the computer may report nothing,
  so the card can be put away by hand.
- **No text, spoken or typed, goes to a session with an open question.** Text ends with Enter, which would choose the
  first answer. The app says to answer first. This also closes the same gap in today's voice messages.
- If anything fails, no answer is given and the terminal's question stays. Nothing is ever allowed by default.

When Claude asks the owner to choose between options, the chat shows the question and options. Whether the phone can
answer it is learned first (below); otherwise it opens the terminal.

## Server parts

- The manager's list gains what the app needs to reach a repo: its port, https or not, and the server's id.
- The app asks the manager for the list, and each running repo for what waits there, as it does now. (Call: the
  manager goes on asking no repo, so one that hangs can't hold up the list.)
- Every device route keeps its checks: owner only, terminal password, device approval. The hook routes stay on this
  computer only, with the session's own token.
- Repos set up earlier need the new hooks: `eyeball init` adds them. The manager's page shows which repos lack them,
  with a button that does it. It changes `.claude/settings.json`, which is often in git, so it asks first. Without
  them the chat shows finished replies only, and says why.

## To learn first

| Question | If not |
|---|---|
| Does a late answer from the hook, after one in the terminal, do nothing? | The server holds it back as soon as the session reports anything. |
| Do questions from Claude's helpers (subagents) arrive the same way? | They are answered in the terminal. |
| Can the hook answer when Claude offers options? The format is not documented. | The card opens the terminal. |
| Do Claude's texts still appear without delay with the hook in the background? | Only finished replies are shown. |

## Testing

- Server and app logic in the normal suites, with a stand-in for Claude that sends what the hooks were seen to send.
- One small check with the real Claude Code, run by hand, that repeats the trial above. It is for new versions.
- Screens: a real phone, by the owner, as eyeball checks: scan, a repo added later, start and stop, the chat, voice,
  Allow and Deny, an answer at the computer, a buzz, moving from today's app.

## Order

Three parts, each useful by itself: the server's side; pairing with the new navigation; the chat with questions. The
app needs no new native module, so it can come as an update to the installed app, if that build can take it.

A release, a push and an app build or update each wait for the owner's yes.
