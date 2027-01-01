# Phone and Claude

With the [phone app](mobile-app.md) you follow Claude and Codex from anywhere:
read what they write, write or speak to them, answer when they ask for
permission, and have the phone buzz when they need you. All this is for you as
the owner, not for [testers](sharing.md). Back to the [README](../README.md).

The app knows two kinds of conversation:

- a [chat of the dashboard](#chats-of-the-dashboard), with Claude or Codex
- a [Claude in a terminal](#a-claude-in-a-terminal)

## Contents

- [What you need](#what-you-need)
  - [After updating Eyeball](#after-updating-eyeball)
  - [Which Claude Code](#which-claude-code)
- [Chats of the dashboard](#chats-of-the-dashboard)
  - [Following one](#following-one)
  - [Writing to it](#writing-to-it)
  - [Its questions](#its-questions)
  - [What the phone can't do yet](#what-the-phone-cant-do-yet)
- [A Claude in a terminal](#a-claude-in-a-terminal)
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
3. Something to follow: a [chat](chat.md) that runs in the dashboard, or Claude
   running in an Eyeball [terminal](terminal.md), in the dashboard or in the app.
   A Claude in another terminal program, or inside tmux or screen, is not in the
   app.

For the chats of the dashboard you need version 1.1.0 of the app and an Eyeball
newer than 0.3.0. With Eyeball 0.3.0 the app lists the chats, follows them, and
lets you write, speak, stop and answer in an open chat, but the phone doesn't
buzz for them, **For you** shows nothing of them and **Play** doesn't work.
Before 0.3.0 the app lists no chats. Version 1.0.0 of the app buzzes for them,
reads out their replies and says that one asks, but can't open or answer a chat.

For a Claude in a terminal, a repo you add now has all the rest. A repo you set up
with an older Eyeball needs the steps below.

### After updating Eyeball

This is for a Claude in a terminal. Chats of the dashboard need none of it. Do it
once after an update to a version with the phone chat:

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

## Chats of the dashboard

A [chat](chat.md) that you started in the dashboard is also in the app, for as
long as it runs. It is one conversation in both places.

### Following one

Open a repo and tap **Chats**. The running chats are listed there, together with
the Claudes in terminals. If there is only one of all these, it opens at once.
**For you** shows a chat that asks or has replied.

A chat shows the whole conversation, as it is written. Steps such as commands and
changes of files are folded into one line: tap it to see them. **Earlier
messages** brings older ones, and **Play** under a finished reply
[reads it aloud](#spoken-replies). For an old reply your computer first looks it
up in the session, which can take a moment. Very long input or output of a step
is cut, and says so.

In a chat with Claude you can't go back past the last time the conversation was
summed up (after `/compact`, or by itself in a long chat), also in a chat that
was resumed. A reply from before that which the chat no longer lists can't be
read aloud either.

Reading a chat needs the
[terminal password](mobile-app.md#unlocking-the-terminal). Before you enter it,
the app shows only that the chat is there and what it is doing. When the app
locks, what the chat showed goes from the screen, and it is back once you unlock.
Reading or watching alone doesn't keep the phone unlocked: 10 minutes after the
last thing you did, such as writing or answering, it asks for the password again. You
can [make that longer](terminal.md#how-long-an-unlock-lasts).

Replies that came to the phone as notices are read without the password: their
first lines show on **For you** and the Chats list, and a reply of a chat that is
over can be read and heard there from its card.

### Writing to it

Type in the field and tap **Send**, or tap the microphone and
[speak](#speaking). While the agent works, a message waits its turn, and **Take
back** returns it to the field. One with files can only be taken back on the
computer. **Stop** ends what the agent is doing and keeps the chat; messages that
waited are held back until you send another.

When the agent hands you a command to run, the chat has a button that takes you
to its [terminal tab](interactive-commands.md).

### Its questions

A question stands on a card at the foot of the chat and on **For you**. It is
open in the dashboard too, and the first answer counts. **Nothing is ever allowed
by itself.** A message, typed or spoken, never answers a question: it waits until
the question is answered.

The card follows the rules of
[a terminal's questions](#permission-questions): only you, after the password,
and **Allow** only after you could read all of it. Beyond that:

- **Always allow...** appears when the agent offers a rule. It shows the exact
  rule and where it is saved, and sets it only after a second tap. Read
  [what it means for Codex](chat.md#its-questions-and-always), where it counts for
  all repos.
- A yes that lasts longer than this once says so on its button.
- With **Deny** you can write a reason, which the agent reads.
- The card of a chat's question can't be put away, and the question stays until
  it is answered, however long that takes, or the chat ends. While the app is
  locked, **For you** shows only its notice, which you can dismiss; that answers
  nothing.

### What the phone can't do yet

In the app you can't start, continue or resume a chat, attach files, or change
the mode or the model. Neither can you close a chat, sign in, or stop what runs
in its background. Do that in the dashboard. **Start Claude** in the app starts
a Claude in a terminal.

## A Claude in a terminal

The rest of this section, and [Permission questions](#permission-questions), are
about a Claude that runs in a terminal. What [Speaking](#speaking) says holds for
chats of the dashboard too.

### Reading

Open a repo and tap **Chats**. If Claude runs in one terminal and no chat of the
dashboard runs, it opens at once. Otherwise pick it from the list. You see your messages and Claude's, as they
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
  has no chat with a Claude in a terminal on the phone, and none of its replies and
  questions. Chats of the dashboard work there.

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
  For a terminal's question the app has no "always allow".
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

Tap **Play** under a reply in a chat of the dashboard, or **Listen** under one of
a Claude in a terminal or on a reply that is listed on the repo's **Chats** page.
Nothing plays before you tap. On iPhone it plays in silent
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

- **Reply from my-app**: Claude has finished, in a terminal, or a chat of the
  dashboard has replied and nothing more waits to be sent to it. Not after
  **Stop**.
- **Permission asked from my-app**: Claude or Codex asks for permission, or a
  chat has a choice or a plan for you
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
address. What Claude or Codex wrote, the command it asks about and your messages
stay on your computer; the app gets them from there when you open it.

### Turning buzzes off

**Buzz my phone**, in a repo's dashboard, turns off the buzzes of that repo, for
example while you are at the desk. Replies, questions and files are still kept and
wait on **For you**. For a new device at the repo manager the phone still buzzes,
unless all repos have it off.

## How it works

You don't need this to use the app.

### The chat hooks

A chat of the dashboard needs no hooks: the app talks to the same chat as the
dashboard does. What follows is for a Claude in a terminal.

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

The notices of a chat of the dashboard go the same way. Those of its replies also
go when you write to the chat or close it, and that of a question when the
question is answered, here or on the computer, or the chat ends. A reply of a chat
that Eyeball ended by itself stays until you have seen it or put it away.
