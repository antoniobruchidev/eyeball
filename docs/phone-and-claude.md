# Phone and Claude

With the [phone app](mobile-app.md) you follow Claude from anywhere: read what it
writes, write or speak to it, answer when it asks for permission, and have the
phone buzz when it needs you. All this is for you as the owner, not for
[testers](sharing.md). Back to the [README](../README.md).

## Contents

- [What you need](#what-you-need)
  - [After updating Eyeball](#after-updating-eyeball)
  - [Which Claude Code](#which-claude-code)
- [The chat](#the-chat)
  - [Reading](#reading)
  - [Writing](#writing)
  - [Speaking](#speaking)
  - [Starting Claude](#starting-claude)
  - [What it doesn't show](#what-it-doesnt-show)
- [Permission questions](#permission-questions)
  - [Answering](#answering)
  - [When only Deny is possible](#when-only-deny-is-possible)
  - [Answering at the computer](#answering-at-the-computer)
- [Spoken replies](#spoken-replies)
- [Phone buzzes](#phone-buzzes)
  - [When it buzzes](#when-it-buzzes)
  - [What the push carries](#what-the-push-carries)
  - [Turning buzzes off](#turning-buzzes-off)
- [How it works](#how-it-works)
  - [The chat hooks](#the-chat-hooks)
  - [How long items stay](#how-long-items-stay)

## What you need

1. The app, [connected to your computer](mobile-app.md#connecting).
2. A [terminal password](terminal.md#setting-the-password), and **Terminal**
   turned on in [the repo manager's Settings](manager.md#for-the-machine). If you
   say yes to your phone in `eyeball setup`, it asks for both. To speak, turn on
   **Voice** too; see [Voice input](voice-input.md).
3. Claude running in an Eyeball [terminal](terminal.md), in the dashboard or in
   the app. A Claude in another terminal program, or inside tmux or screen, is
   not in the app.

A repo you add now has all the rest. A repo you set up with an older Eyeball needs
the steps below.

### After updating Eyeball

Do this once after an update to a version with the chat:

1. Restart every repo, on [the repo manager's page](manager.md#after-an-upgrade)
   or in the app, which says so on the page of a repo that still needs it. This
   ends the terminals open in them.
2. In each repo you had set up before, click **Update for the phone chat** in its
   row. Without the repo manager, run `eyeball init` in the repo. Both add to
   `.claude/settings.json` what Claude Code needs to report to Eyeball.
3. Start Claude again. One that was running before doesn't report the chat.

Until you do, the app shows Claude's finished replies only, sends no message,
typed or spoken, and a question can be answered only at the computer. Version
1.0.0 of the app still sends voice messages.

### Which Claude Code

`claude --version` in a terminal tells you what you have.

| Version | What works |
|---|---|
| 2.1.214 or later | Everything on this page. It was tried with 2.1.357. |
| 2.1.152 or later | The same, except that messages from the phone are refused, typed and spoken, and the app says so. Not tried. |
| Older | Claude's texts don't appear while it writes, and messages from the phone are refused. Claude Code warns at every start that it doesn't know the MessageDisplay hook. What else works was not tried: update Claude Code. |

## The chat

### Reading

Open a repo and tap **Claude**. If Claude runs in one terminal, its chat opens at
once. If it runs in several, pick one. You see your messages and Claude's, as they
are written, and whether Claude is working. **Listen** under a finished reply
[reads it aloud](#spoken-replies).

### Writing

Type under **Write to Claude** and tap **Send**. The first time, the app asks for
the [terminal password](mobile-app.md#unlocking-the-terminal).

A message is held back, and stays in the field, while Claude may be asking for
permission. The Enter after your words would answer "Yes". Two cases remain:

- A message sent in the very instant in which a question appears, before Eyeball
  has heard of it (some hundredths of a second), can reach the question.
- If somebody has a half-typed line in the terminal at the computer, your message
  is added to that line and sent with it.

### Speaking

Tap the microphone, speak, and tap again to stop. The message waits for you to
**Replay**, **Send** or **Discard** it, and nothing leaves the phone until you tap
Send. Your computer turns it into text and gives it to Claude. If sending fails,
the recording is kept.

- A recording stops at 5 minutes and waits for you.
- If the app goes to the background while you record, the recording is thrown
  away. One that waits for you is kept.
- The app may use the microphone over plain http too. A browser may not.

### Starting Claude

Where Claude isn't running, tap **Start Claude**. It opens a new terminal and runs
`claude --continue` there, which goes on with your last conversation in that repo.

### What it doesn't show

- It keeps the last 200 messages of a terminal, in the computer's memory only.
  They are gone when the terminal ends or the repo restarts. Older ones are in the
  terminal itself.
- It shows what you and Claude say, not the commands and changes in between. See
  those in the [terminal](mobile-app.md#terminal).
- After you stop Claude with Esc at the computer, the chat may go on saying that
  Claude is working, until your next message.
- A repo that runs over plain http on
  [one specific address](remote-access.md#why-not-a-specific-address), or on `::`,
  has no chat, no replies and no questions on the phone.

## Permission questions

When Claude wants to do something that needs your permission, the app shows it on
a card, in the chat and first on **For you**. The question is open in the terminal
too, and the first answer counts. **Nothing is ever allowed by itself**: if you
don't answer, or anything fails, Claude goes on waiting in the terminal.

### Answering

Only you can answer: from a phone you approved, after the
[terminal password](mobile-app.md#unlocking-the-terminal). Before that, the card
shows which tool Claude wants to use and nothing more. See
[Who can answer](security.md#who-can-answer-claude).

The card shows all of what Claude wants to do: the whole command, the change to a
file, the plan, or the choices. Scroll to the end of a long one, because **Allow
once** works only then.

- **Allow once** allows this one thing, once. The next time, Claude asks again.
  The app has no "always allow".
- **Deny** refuses it, and Claude goes on without it.
- For a plan the buttons are **Approve** and **Keep planning**. For a choice, pick
  an answer or write your own under **Something else**, then tap **Send**.
- **Put away** hides the card and answers nothing. The question stays open in the
  terminal.

The phone can answer for about ten minutes. After that the card says **Only in the
terminal now**.

### When only Deny is possible

Something that the card can't show whole can't be allowed there: more than 64 KB,
or text with too many characters that have to be spelled out because they can't be
seen, such as a file of over 1000 lines with Windows line ends. You can deny it on
the phone, or allow it in the terminal.

### Answering at the computer

If you answer **Yes** in the terminal, the card and its notice go from the phone
once Claude has done it. For a command that runs for ten minutes that is ten
minutes later. Until then the card still has its buttons, but **Deny** there stops
nothing: the command is running already. To stop it, press Esc in the terminal.

Claude Code doesn't report a **No** or an Esc there. The card and its notice then
may stay, and messages from the phone are held back, until you write Claude a new
message in the terminal itself.

Some other cases hold messages back a little longer:

- After you allow a tool of an MCP server (an add-on for Claude) on the phone,
  until that tool has run, because it may ask again in the terminal.
- After a question that Claude Code only announces, such as whether a command may
  use the network, until Claude's turn ends. You answer those in the terminal.
- After a **No** to one of Claude's helpers (subagents), until that helper or the
  session ends.

## Spoken replies

Tap **Listen** under a reply in the chat, or on a reply that is listed on the
repo's **Claude** page. Nothing plays before you tap. On iPhone it plays in silent
mode too.

Code and tables aren't read out. The voice says "See code block 1" and stops:

- **Continue** goes on after it
- **Copy** copies it
- **Replay** starts the reply again
- **Skip** goes past what is being said
- **Close** ends it

Each sentence is read in its own language, if the phone has a voice for it:
English, Italian, Spanish, French, German or Portuguese. Your computer works out
the language, without the internet. A short or unclear sentence takes the language
of the rest of the reply.

## Phone buzzes

### When it buzzes

- **Reply from my-app**: Claude has finished
- **Permission asked from my-app**: Claude asks for permission
- **File from my-app**: Claude [sent you a file](files.md#files-claude-sends-you)
- **Message from my-app**: a tester wrote in the [room](sharing.md#the-room)
- **Device waiting at ...**: a phone or browser asks
  [to be let in](remote-access.md#a-new-device)
- **Device locked out at ...**: a device gave
  [five wrong passwords](terminal.md#wrong-passwords)

Tap one and the app opens what it is about. The app asks once whether it may send
you notifications. Say yes, or allow them later in the phone's settings.

A phone connected with the code of the whole computer buzzes for all of its repos,
also those you add later. After an update of Eyeball a repo has to be restarted
first. A repo that listens only on the computer itself doesn't buzz.

### What the push carries

A push goes over the internet, through Expo's push service and then Apple's or
Google's. It carries the line above, with the name of the repo or computer, plus
the id of that repo or computer, what kind of thing it is, and the phone's push
address. What Claude wrote, the command it asks about and your messages stay on
your computer; the app gets them from there when you open it.

### Turning buzzes off

**Buzz my phone**, in a repo's dashboard, turns off the buzzes of that repo, for
example while you are at the desk. Replies, questions and files are still kept and
wait on **For you**. For a new device at the repo manager the phone still buzzes,
unless all repos have it off.

## How it works

You don't need this to use the app.

### The chat hooks

A hook is a command that Claude Code runs by itself at certain moments. `eyeball
init` and **Update for the phone chat** put these in the repo's
`.claude/settings.json`:

| Hook | What it does |
|---|---|
| `eyeball chat` | Reports your messages and Claude's texts as they come |
| `eyeball ask` | Reports a permission question, and waits up to ten minutes for an answer from your phone |
| `eyeball reply` | Hands over the finished reply, to be listed and read aloud |
| `eyeball notify` | Reports a permission question that Claude Code only announces |

They report to the Eyeball on the same computer, over `127.0.0.1`, and only for a
Claude in an Eyeball terminal. If something goes wrong they end silently. Of
these, Claude waits only for `eyeball ask`, and its question is open in the
terminal all that time.

Eyeball keeps at most 2 MB of chat per terminal.

### How long items stay

What Claude left for you is kept in the repo's history until you have seen it: up
to 20 replies and 20 files per repo, also over a restart. A reply goes from the
list when you read it in the chat, hear it to the end or tap **Dismiss**. The
notice of a question goes when the question is over, its terminal has ended or the
repo was restarted. **Dismiss** on such a notice only takes it off the list; it
answers nothing.
