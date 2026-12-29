# Claude and Codex chats in the dashboard: design

Date: 2026-12-29. Status: approved by the owner on 2026-12-29.

"(Call.)" marks what the owner did not decide and can overrule.

## Intent

Talk to Claude and Codex in a window made for it, not in a terminal. The owner's words: copying and pasting from the
terminal kept failing, so "our own gui (compatible with both claude and codex), a button to copy for every codeblock,
and everything that makes it easier to use", started "with dedicated claude/codex buttons in the dock", with
"choices by both harnesses".

## Goals

- From the dock to a running chat in two clicks: new, the last one, or one from a list.
- Every code block can be copied with one click, in any browser, also over plain http.
- Permission questions, choices and plans are answered with buttons.
- A session moves between chat and terminal without losing anything.
- The same chat on the phone, as the last step.

## Not goals

- Replacing the terminal. It stays as it is.
- Sessions from outside this repo.
- Signing in to Claude or Codex, or touching their credentials.
- Agents other than these two.

It would be a failure if a chat ran something the owner had not allowed, if two places wrote to one session and
messages were lost, or if Copy gave anything but the exact text.

## Decided by the owner

- Buttons in the dock: Claude or Codex, then New chat, Continue last, or Resume session with a list.
- Only sessions of the repo that the dashboard belongs to.
- Eyeball talks to each agent directly.
- No terminal behind the chat; on dashboard and phone; a session can move to a terminal and back, and is open in one
  place at a time. (Approved with this design.)

## Approaches

**Chosen: each agent directly.** `claude` through Anthropic's Python library (Claude Agent SDK), `codex` through its
`app-server`, the interface of OpenAI's own editor extension. The most control over choices, approvals and sessions,
for two connections to maintain.

*One shared protocol (ACP):* one connection for both, but two more fast-changing packages in between, and a wait for
them whenever an agent adds something. *The phone's present chat, which listens to a Claude in a terminal:* much is
built, but it sees only what Claude reports, Codex would need work of its own, and it needs a terminal.

## What it looks like

```
Dock:  [ Queue ] [ Files ] [ Terminal ] [ Claude • ] [ Codex ]
                                          |
                                          New chat
                                          Continue last    Copy on a Mac
                                          Resume session >

+- Claude ----------------------------------------------------- _ x -+
| Copy on a Mac  x | Release notes • x |  +                           |
| main  -  Asks first v  -  Opus v                  Open in terminal  |
|--------------------------------------------------------------------|
|                                    You: why does the copy fail?     |
| Browsers refuse it on plain http. This is the call:                 |
|  +- ts ------------------------------------------------- Copy -+    |
|  | await navigator.clipboard.writeText(text)                   |    |
|  +-------------------------------------------------------------+    |
|  > Read 3 files, ran 1 command                                      |
|  +- Claude wants to run a command ----------------------------+     |
|  | npm run build                                               |    |
|  | [ Allow once ]  [ Always allow... ]  [ Deny ]               |    |
|  +-------------------------------------------------------------+    |
|--------------------------------------------------------------------|
| Write to Claude...                                  (mic)  [ Send ] |
+--------------------------------------------------------------------+
```

- One window for Claude and one for Codex, each with its chats as tabs, like the Terminal window. (Call.)
- The dock buttons are plain text: Anthropic restricts use of its names and logos in a product's branding. A dot on
  the button and the tab says that something waits for an answer.
- A button shows only if that program is installed on the computer. (Call.)
- **Replies** come in as they are written, as formatted text. Each has Copy for all of it. Each code block has its own
  Copy, always in view, which gives the block's exact text without prompt signs or line numbers. It uses the way of
  `lib/clipboard.ts`, which also works over plain http.
- **What the agent does** is one folded line per run of actions; opened, it shows each command, change and result.
- **Writing:** Enter sends, Shift+Enter makes a new line. (Call.) Text can be sent while the agent works; it waits its
  turn and can be taken back until then. **Stop** ends the present turn and keeps the chat.
- A draft stays in its tab while the page is open. The microphone puts its words in the field, to be read before they
  are sent. (Call: unlike the terminal, which sends at once.)
- `/` lists the agent's commands. One that only works in a terminal says so and offers Open in terminal.
- Pictures are not in the first version. (Call.)

## Sessions

- The list comes from the agent itself: Claude's library and Codex's `thread/list`. It holds the sessions of the repo,
  its subfolders and its present git worktrees, also those started in a terminal, newest first, with title, date and
  branch where known. The library's own filter misses subfolders, so Eyeball filters the full list by folder.
  Eyeball's own automatic runs, such as the screener's, are left out.
- **Continue last** takes the newest. If it is open somewhere, it goes there.
- A resumed chat shows the last 200 messages and loads earlier ones on request. Eyeball keeps no copy of any chat: the
  agent's own files are the record.
- A session continues in the folder it was started in. Sessions of a worktree that is gone are not listed. (Call.)
- Closing the window or the browser stops nothing. Closing a tab ends the agent's program, after a question if it is
  working; the session stays in the list.
- **Background work** (a dev server, a helper) can go on after a reply. The window lists it, each with its own Stop;
  the Stop of a turn leaves it alone. Closing the tab or Open in terminal first names what would end. (Call.)
- A restart of Eyeball ends running chats. They are in the list afterwards. The restart notices that count open
  terminals count these too.
- At most 10 chats run at once. One without use ends after eight hours; one that waits for an answer, or has
  background work, after three days. (Call.)

### One place at a time

- **Open in terminal** ends the chat's program, then opens a dashboard tab with `claude --resume <id>` or
  `codex resume <id>`. While the agent works or asks, it says to stop or answer first.
- A session open in a dashboard terminal is marked so in the list, and a click goes to that tab. Once Claude has ended
  there, it can be resumed in the chat.
- Eyeball tells this from Claude's own record of running sessions (`~/.claude/sessions`), whose process it finds among
  the terminal's, and from the phone chat's hooks where a repo has them. The record is not documented, so nothing
  relies on it alone: where Claude runs in a dashboard terminal and its session can't be told, resuming any session
  warns first. A new chat never does. (Call.)
- One open outside Eyeball gets the same warning where the record shows it: "This seems to be open in another terminal or dashboard.
  Continue here anyway?" Codex refuses a second writer by itself.
- Several browser windows and the phone may show one chat. They are viewers of the same program, and an answer in one
  shows in all.

## Questions

- The agent asks what it would ask in a terminal. The same settings apply, those of the user, the project and the
  local file, so what is always allowed there is allowed here, with the same hooks, plugins and skills.
- **Trust.** In a terminal Claude first asks whether to trust a new folder; started by a program it does not, and the
  project's hooks run at once. So the first chat in a repo asks this in the window, names the hooks and servers the
  project would start, and starts nothing before a yes. Eyeball remembers it for the repo and its worktrees. (Call.)
- A card shows all of what it wants to do: the whole command, or the change as a diff. Nothing is shortened without
  saying so.
- **Allow once** and **Deny**, with room for a reason, are always there. **Always allow...** appears when the agent
  offers a rule, and shows the exact rule and where it is saved before it is set. (Call.)
- **Choices** show the options, one or several, and a field for the owner's own words. **Plans** are shown whole, with
  Approve and Keep planning.
- Every question stays open until it is answered or the turn ends. No answer, a lost connection or an error never
  counts as a yes.
- An answer names its question. One that comes second is refused with "Already answered".
- The mode (asks first, accepts edits, plans, and automatic where the account has it) can be changed in the window. The
  mode that skips all questions is not offered. (Call.)
- Codex can ask its choices only through a part that OpenAI calls experimental, off by default in its normal mode.
  Eyeball turns it on where the installed version has it. Elsewhere Codex asks in plain text and the owner answers in
  plain text.

## Who may use it

- The owner only, never testers or probes. Another device needs the terminal password and its approval, by the same
  lock as the terminal, because a chat can run commands. It exists only where the terminal is turned on.
- On the computer itself nothing is asked, as with the terminal. So a program of the owner's user could answer a
  question there. That is no new way in: it can already type into a dashboard terminal.
- Chat text is never written to Eyeball's logs. Pictures and links in replies load nothing by themselves, since that
  could send data out.

## Working with the rest of Eyeball

- `open_interactive_command` works from a chat. The tab opens in the Terminal window, and the result comes to the chat
  by itself: at once if the agent is idle, which starts a new turn as in the terminal today, and otherwise when it can
  take it. It is shown as coming from Eyeball. It never arrives while a question is open.
- The hooks of the phone's present chat (`eyeball chat`, `ask`, `reply`, `notify`) must do nothing in these chats, or
  every message and question would come twice. Today they and `open_interactive_command` go by the same variables in the
  environment, so chats get their own, which only the tool knows. The result
  of a command reaches a busy Claude through a hook inside Eyeball's own program (tried), not through `eyeball handoffs`.
- The phone's rule that a question can't be answered from the computer itself does not hold for these chats (see "Who
  may use it").
- Until the phone step, a chat's questions don't buzz the phone, which could not answer them. (Call.)

## Server parts

- **One list of events for both agents:** message, piece of a message, action, question, state, end. One adapter per
  agent turns its own into these; window and phone know only these.
- **Chats belong to the repo's server**, beside its terminals. A browser follows a chat by a websocket with the
  terminal's tickets, and gets what it missed when it comes back.
- **Claude:** the library starts the owner's installed and signed-in `claude`, never a copy of its own. The library
  brings one of 312 MB, so it is installed from its source package, which has none (tried); every way of
  installing Eyeball has to see to that. Eyeball never shows a
  sign-in: if `claude` is not signed in, the chat offers a terminal tab in which the owner does it.
- **Codex:** `codex app-server` over stdin and stdout. Its commands may change between versions, so Eyeball checks the
  version at start and names the one it needs.
- If an agent's program ends by itself, the chat shows the reason and Resume.

## Tried with the real Claude Code (2.1.358, library 0.2.205)

| Question | Answer |
|---|---|
| Are sessions from a terminal in the list? | Yes, with title, date, branch and folder. |
| Do permission questions, choices and plans come to the program, and does it answer them? | Yes, all three. A denial's reason reaches Claude. |
| Does Stop work, and does the chat go on? | Yes, at once. It hangs if nobody reads the replies meanwhile. |
| Chat, then command line, then chat? | Yes, same id, nothing lost. Tried with `claude -p --resume` and, from the finished window, with the full-screen `claude --resume` and back. The first time in a repo that one asks its own questions about trust and MCP servers. |
| Can a running session be told? | Yes: a record with `sdk-py` for a chat and `cli` for a terminal, gone once closed. |

**Not tried: anything with Codex.** It is not installed on the owner's computer. All about it here is from its
documentation and source. The Codex step begins with the same trial and changes this document if needed.

## Before a public release

Anthropic doesn't allow other products to offer its sign-in or use its plans for their users without approval. It does
allow a person to use their own plan with the unmodified `claude`, which is what this does, but does not speak of an
open source program like Eyeball. The library is also under Anthropic's Commercial Terms. Ask Anthropic before a public
release contains this. Using it on the owner's own computer doesn't wait for that.

**Until there is an answer** the code stays on its own branch, not pushed, since the repo is public and people install
from it. It is installed only on the owner's computer. Other releases go on without it. Afterwards it comes in as a
normal part. (Decided by the owner on 2026-12-29.)

## Testing

- The adapters against stand-ins that play back what the real programs were seen to send.
- One script with the real Claude, run by hand for new versions, that repeats the trial above. The same for Codex.
- The window in a real browser, by eyeball checks: copying on a Mac and over http, a question answered in one of two
  windows, moving to a terminal and back, a restart in the middle of a reply.

## Order

1. **Claude on the dashboard**, all of the above. Built on the phone app's branch, whose question cards and rules it
   shares.
2. **Codex** in the same window. Needs Codex installed and signed in here.
3. **The phone** moves to these chats, with buzzes. Version 1.1.0 can come out before, as it is. A Claude in a terminal
   keeps its present phone chat.

Each part is a plan of its own. A merge, a push and a release each wait for the owner's yes.
