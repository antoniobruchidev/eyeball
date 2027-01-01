# Chat with Claude or Codex

Talk to Claude or Codex in a window of the dashboard, without a terminal: start or
resume a session from the dock, copy any code block with one click, and answer
its questions with buttons. The [phone app](#on-the-phone) follows the chats that
are running. Back to the [README](../README.md).

This guide speaks of Claude. A chat with Codex works the same way, but for what
[Codex](#codex) lists.

## Contents

- [Before you start](#before-you-start)
  - [What it needs](#what-it-needs)
  - [Your own Claude Code and plan](#your-own-claude-code-and-plan)
- [Starting a chat](#starting-a-chat)
  - [From the dock](#from-the-dock)
  - [Do you trust this repo](#do-you-trust-this-repo)
- [Talking](#talking)
  - [Writing](#writing)
  - [Giving Claude files](#giving-claude-files)
  - [Copying](#copying)
  - [Commands that start with a slash](#commands-that-start-with-a-slash)
  - [Modes and models](#modes-and-models)
  - [Background work](#background-work)
- [Claude's questions](#claudes-questions)
  - [Yes, always and no](#yes-always-and-no)
  - [Choices and plans](#choices-and-plans)
  - [Clicks that do not count](#clicks-that-do-not-count)
- [Sessions](#sessions)
  - [One place at a time](#one-place-at-a-time)
  - [To a terminal and back](#to-a-terminal-and-back)
  - [When a chat ends](#when-a-chat-ends)
- [Codex](#codex)
  - [What Codex needs](#what-codex-needs)
  - [Trust, for Codex](#trust-for-codex)
  - [Its modes](#its-modes)
  - [Its questions, and always](#its-questions-and-always)
  - [Stop, and what goes on](#stop-and-what-goes-on)
  - [Its commands and sessions](#its-commands-and-sessions)
- [On the phone](#on-the-phone)
- [Privacy and other devices](#privacy-and-other-devices)
  - [What is kept](#what-is-kept)
  - [From another device](#from-another-device)
- [What is not there yet](#what-is-not-there-yet)

## Before you start

### What it needs

- The [terminal](terminal.md) turned on for the repo: `eyeball serve
  --terminal`, or **Terminal** in the repo's Settings in
  [the repo manager](manager.md#settings). A chat can run commands just as a
  terminal can, so the two are turned on together.
- Claude Code installed on the computer. Without it the dock has no **Claude**
  button. For Codex see [What Codex needs](#what-codex-needs).

Only you, the owner, can use it. [Testers](sharing.md) never see it.

### Your own Claude Code and plan

Eyeball starts the `claude` that is installed on your computer. It works with
your sign-in, your settings, your plugins and skills, and what you write counts
toward your own plan, as in a terminal. Eyeball brings no Claude of its own,
offers no sign-in and never reads your credentials.

The chat runs `claude` through Anthropic's Agent SDK. Anthropic's terms say what
your plan covers; see its page on
[legal and compliance](https://code.claude.com/docs/en/legal-and-compliance). With
an API key set up in Claude Code, the chat uses that instead.

If Claude isn't signed in, the chat says so and offers **Sign in from a
terminal**. That opens a terminal tab with `claude`, where you sign in once.
Then write your message again.

## Starting a chat

### From the dock

Click **Claude** in the dock:

- **New chat** starts a new session.
- **Continue last** goes on with the newest session of this repo.
- **Resume session** lists all of them, also those you started in a terminal.
  The list holds the sessions of the repo, its subfolders and its worktrees.
- **Open window** shows the chats that are open.

Each chat is a tab in the Claude window. An orange dot on the button and on the
tab says that Claude waits for your answer.

Closing the window or the browser stops nothing. Closing a tab ends that chat,
and asks first if something would be lost. The session stays in the list.

### Do you trust this repo

A repo can bring its own hooks and MCP servers, which are commands that Claude
Code runs by itself. Its settings can also let Claude do things without asking
you. So before the first chat in a repo Eyeball asks whether you trust it, and
nothing starts before your yes. The question lists:

- **What would start:** hooks, helper commands, plugins and MCP servers.
- **What its settings change:** commands and tools that are allowed without asking,
  the mode Claude starts in, more folders it may use, the names of variables that are
  set, MCP servers that are approved beforehand, and what loosens Claude Code's
  sandbox or switches off your hooks. Also after how many days Claude Code deletes old
  sessions, and which instruction files it leaves out. A variable's value is not shown, since it may
  be a secret.
- **The skills, agents and workflows it brings**, also older command files, each by name. Beside
  a name stands what its own header allows or starts once it is used: tools that are
  allowed without asking, hooks, an agent's own servers, a mode that asks less, or a
  first message that an agent sends by itself. A workflow is a script that starts helpers
  of Claude, and is named as that. All these come first. What a skill says about itself
  is not shown.

They are looked for in the repo's `.claude` folder and in those of the folders inside it.
If the dashboard belongs to a subfolder, those of the folders above count too, up to the
repo's top. A worktree that has no skills, commands or agents of its own gets those of the
main checkout.
Links out of the repo are named. The words of a skill are not checked: they tell Claude
what to do, and can hold commands that run when it is used, if they are allowed by then.
If a repo is too large to look through, or something can't be read, the question says so.
Something also counts as unreadable if Claude Code might read it differently from Eyeball.

Claude Code may leave out some of what is listed, depending on its version and on
whether you have trusted the repo in a terminal. A setting that Eyeball can't read is
named as such.

- Say yes only if you know where the repo comes from.
- If the list changes between the question and your yes, Eyeball asks again with the
  new one.
- One yes counts for the repo and all its worktrees, also for ones you add later.
  The list shows the settings, skills, agents and workflows of the folder this
  dashboard belongs to. A worktree on another branch can have other ones, and those are
  not shown.
- Eyeball doesn't ask again when any of this changes later.
- To take it back, remove the repo's folder from `trusted_repos.json` in
  `~/.config/eyeball`.

Claude Code has a trust question of its own in a terminal. It asks that one too
the first time you open the repo there.

## Talking

### Writing

Enter sends, Shift+Enter makes a new line. You can write while Claude works: the
message waits its turn, and **Take back** puts it into the field again until
then.

**Stop** ends what Claude is doing now and keeps the chat. Messages that waited
are held back until you send another one.

With [voice input](voice-input.md) set up there is a microphone beside the
field. What you say goes into the field, so you can read it before you send it.

### Giving Claude files

The paper clip beside the field attaches files from the device you are on, also
from another computer or a phone's browser. You can also paste a picture or a file
into the field, or drop files on the chat. Each one is listed above the field while it
uploads. You can send once all of them have arrived, with or without text. If one
fails, it says why: try it again or remove it.

- A message can have 10 files, and a file 50 MB.
- **Take back** brings a message's files back with its text.
- A command such as `/compact` takes no files. Send them in a message first.
- After **Resume** the page uploads files that were not sent once more. One that came
  from another device or an earlier page has to be attached again.
- If a message could not be handed to Claude, it is above the field again with its files:
  take it back, or it goes with your next one. If Claude ended just then, the chat may not
  know whether the message arrived, and says that.
- If you paste a table or a text from an office program, only its text goes in, and not the
  picture that such a program adds.

The files are saved on the computer that Eyeball runs on, in the repo's
`.eyeball/attachments` folder, which git ignores. Claude is told where they are and
reads them there, so it can also work with them. It is asked to leave them as they are, to unpack
or convert in a new temporary folder, and to put what you want to keep in the repo. That is a
request: what Claude writes among them all the same is deleted with them. A name can change a little: signs
that could be mistaken for something else become `_`.

Claude Code reads files in the folder a session was started in without asking, unless your
settings say otherwise. If the session belongs to a subfolder or another worktree, the files
lie outside of that, and Claude may ask before it reads them.

A file you sent goes after about 30 days, one you never sent after about a day: Eyeball looks
once a day, and when it starts. Copy what you want to
keep to another place. All files together can take 1 GB. When the folder is full, delete
what you no longer need in it.

### Copying

Every code block has its own **Copy**, and so has every reply. You get exactly
the text of the block, without line numbers or prompt signs. A reply that is still
being written has its **Copy** once it is done, or once the chat has ended. It also works on a
plain `http` page from another computer; only there, Windows line ends become
plain ones.

If a reply or a block of code has characters that you can't see, such as one that
turns the writing direction, a line under it names them. Copy takes them along.

A link shows its address beside its words. If the words themselves look like an
address and it goes to another one, you see the real one first.

### Commands that start with a slash

Type `/` to see Claude's commands, such as `/compact` or `/clear`. After `/clear`
Claude no longer knows what was said before, although you can still read it above
until the chat ends: the chat says so at that place. If you resume it later, it begins
after the `/clear` and says that. What was said before is a session of its own in the
list. The chat also says where Claude went on from a summary,
as after `/compact`, or by itself in a long chat.
A command that Claude doesn't have here, such as `/login`, works only in a
terminal: the chat says so and offers to go there.

### Modes and models

The bar at the top has two menus. The first says how much Claude asks:

| Mode | What it means |
|---|---|
| Asks first | Claude asks before it changes a file or runs a command that your settings don't allow already. |
| Accepts edits | Claude changes files in the repo without asking, and runs simple file commands such as `mkdir` and `touch`. It asks for the rest. |
| Plans | Claude changes nothing and makes a plan for you to approve. |
| Automatic | Claude decides by itself what needs asking. Not every model and account has it. |

There is no mode here that asks nothing at all.

A new chat starts in the mode and with the model that your Claude Code settings
name, your own or the repo's. If they name a mode that asks nothing, it starts in Asks first.

A resumed chat goes on in the mode and with the model it had. If one of them can't
be set again, the chat says so, and without its mode it is in Asks first. The next
time you resume it, Eyeball tries again. The chat also tells you if your choice
couldn't be saved.

A session that this dashboard has not had in a chat, such as one from a terminal,
starts like a new one. In a terminal, Claude starts as your settings say.

Eyeball keeps the modes and models of each repo in a file of its own in
`~/.config/eyeball/chat_settings`, outside the repo, so that Claude can't change
there how much it asks. A damaged one is put aside with `.broken-...` at the end of
its name. As long as that is there, a session whose mode isn't known is resumed in
Asks first and says so. Delete the file that was put aside to end that.

### Background work

Claude can leave something running after a reply, such as a dev server. The bar
lists it, each with its own **Stop**. The Stop beside the field leaves it alone.
When it finishes, Claude may start to write again by itself.

## Claude's questions

### Yes, always and no

When Claude needs your permission, a card shows the whole command or change. If a command runs
in another folder than the chat, because Claude went there before, the card names that folder.
If it names none, it is the chat's own, or Eyeball could not tell, as for a command of one of
Claude's helpers.

- **Allow once** allows this one thing.
- **Always allow...** appears when Claude Code offers a rule. It shows the exact
  rule and where it is saved, and sets it only after a second click. For a command
  that uses a file outside the chat's folder there is no such button: Claude Code
  asks for those each time, whatever the rule, and the card says so. It also says so
  if Claude asks again for something that you always allowed in this chat.
- **Deny** says no. You can write a reason, which Claude reads.

What your settings already allow is not asked about.

A question stays open until you answer it or stop Claude. No answer, a lost
connection or an error is never a yes. With the dashboard open in two windows you
can answer in either, and the first answer counts.

### Choices and plans

When Claude asks you to choose, the card has its options and a field for your own
words. A plan is shown whole, with **Approve** and **Keep planning**. The card
says which mode the chat goes to after you approve.

### Clicks that do not count

An answer counts only if its button has stood still in front of you for half a
second. This keeps a click that you meant for something else from becoming a yes.
So if you come from another program, or have just scrolled, the first click may
only bring the message that it came too soon. Click again.

## Sessions

### One place at a time

Two Claudes in one session would lose each other's messages, so Eyeball keeps a
session open in one place:

- One that is open in a chat or in a terminal of the dashboard is marked in the
  list. A click takes you there. For Codex only a terminal that you opened from a chat
  is marked.
- One that seems to be open elsewhere, such as in a terminal outside Eyeball or in
  a chat of another dashboard, brings a warning first. It is your call then.
- If Claude runs in a dashboard terminal and Eyeball can't tell which session it
  has, as while it asks its first questions there, you get the same warning.

### To a terminal and back

**Open in terminal** ends the chat and opens the same session in a
[terminal](terminal.md) tab. While Claude works or asks, stop it or answer it
first. If something still runs in the background, you are told that it ends. Claude
can also have handed you commands in terminal tabs that are not done. The tabs stay,
but Claude would not hear how the commands end, so they are named first.

To come back, leave Claude in the terminal with `/exit`, then choose the session
under **Resume session**. Nothing is lost in either direction. Codex is left with
`/quit`; see [Its commands and sessions](#its-commands-and-sessions).

### When a chat ends

- A restart of Eyeball ends all chats, as it ends all terminals. Click **Resume**
  in the chat, or find the session in the list. A reply that was cut off may be
  missing its end. Codex keeps no such reply, so copy what you need of it before you
  click **Resume**. On another device, type the terminal password again: the chat
  still shows what was said and what was not sent, as long as you don't reload the
  page.
- A question that was open then is a no, and Claude is told that nobody answered it,
  not that you said no. Codex takes it that you ended its turn.
- A chat that nobody uses ends after eight hours. If Claude waits for an answer,
  or something runs in the background, it is three days. Looking at a chat
  doesn't count as use. You can resume it.
- At most ten chats run at once.

A resumed chat shows the last 200 messages. **Earlier messages** brings the ones
before, back to the last summary Claude went on from: what is older can't be shown.

## Codex

**Codex** in the dock has a menu and a window of its own. Its chats, tabs and drafts are
apart from Claude's.

### What Codex needs

- Codex 0.180.0 or newer, installed on the computer. Without Codex the dock has no
  **Codex** button. An older one is refused, and the chat names the version it needs.
- Your own sign-in. Eyeball offers none and never reads your credentials. If Codex isn't
  signed in, **Sign in from a terminal** opens a terminal tab with
  `codex login --device-auth`, which gives you a code to type in a browser, also one on
  another device.

### Trust, for Codex

Codex has a question of trust of its own: a yes for Claude is none for Codex. It is asked
before Codex starts in the repo, and lists what the repo brings in `.codex` and `.agents`:
programs, MCP servers, hooks, settings, rules, skills and agents. It also lists the plugin
marketplaces that the repo names, in `.agents`, `.claude-plugin` and `.cursor-plugin`. A variable that makes
programs run something each time they start, such as `BASH_ENV`, is among what would start, with
its value. To list its sessions, Codex is started before that, in an empty folder, where it
loads nothing of the repo.

- **After your yes, Codex trusts the repo in a terminal too.**
- The repo's hooks still don't run until you review them with `/hooks` in a terminal.
- If anything is missing from the list, a line above it says so. Commands may be among
  what is missing, so say yes only if you know where the repo comes from.
- To take a yes back, remove the repo's folder from `trusted_repos_codex.json` in
  `~/.config/eyeball`. Codex keeps its own note of it in `~/.codex/config.toml`.

### Its modes

| Mode | What it means |
|---|---|
| Works in this repo | Codex changes files here and runs commands in its sandbox without asking. It asks before it leaves that. |
| Reads only | Codex asks before each change. |
| Plans | Codex changes nothing and makes a plan for you to approve. |

A new chat starts in **Works in this repo**, or in **Reads only** if your own Codex
configuration says so. Full access and never asking are not offered, whatever a
configuration says. If Codex reports other limits than the chat asked for, the chat ends.

A mode that you pick while Codex works counts from your next message. The chat says so.

### Its questions, and always

- A change of files is shown with each file and its lines.
- If Codex asks for more, such as a host on the network or another folder to write in, the
  card names it. Look at that before you say yes.
- **Always allow...** covers commands that begin the same way. The rule is saved in
  Codex's own rules and counts **for all repos**, and such commands then run **outside its
  sandbox**. The card shows the rule and says this before you set it.
- What Eyeball can't show in full gets a no by itself, and the chat says so. If it is
  needed, do it in a terminal.
- A plan or a choice stays open after Codex has stopped working, until you answer it or
  press **Stop**.

### Stop, and what goes on

**Stop** ends what Codex says and does, but a command that already runs goes on. The bar
then lists it as background work, with its own **Stop**. Closing the tab ends it too.
Codex does not keep a reply that was stopped: it is gone once you open the session again.

If a command is stopped, Codex can leave empty folders named `.aws`, `.agents` and `.codex`
in the repo. git doesn't show them, and you can delete them.

### Its commands and sessions

- `/compact`, `/clear` (also as `/new` or `/reset`) and your skills as `/name` work here.
  The rest needs a terminal.
- After `/clear` the new session starts with your next message. Until then **Open in terminal**
  is off, and if the chat ends, it offers **New chat** instead of **Resume**. What was said before
  stays in the list of sessions.
- A session that is open in another program can't be opened a second time, as Codex
  itself refuses it. Close it there first.
- **Open in terminal** goes on with `codex resume --no-daemon`. After `/quit` you can go on in
  the chat at once.
- If you type `codex` in a terminal without `--no-daemon`, it starts a shared server of Codex's
  own, which runs on after `/quit` and holds the session for about a minute. Until then the chat
  is refused. If you typed it in a dashboard terminal, that server keeps the variables of that tab
  for as long as it runs, and ends when Eyeball is restarted.

## On the phone

Start a chat in the dashboard, then go on with it from anywhere. The
[phone app](phone-and-claude.md#chats-of-the-dashboard) lists the running chats,
shows one as it is written, sends your words, typed or spoken, stops the agent and
answers its questions. The phone buzzes when a chat has replied or asks. It is
the same chat in both places, and the first answer to a question counts.

This needs version 1.1.0 of the app and an Eyeball newer than 0.3.0. With
Eyeball 0.3.0 the app lists the chats, follows them, and you can write, speak,
stop and answer in an open chat; the buzzes, the entries on **For you** and
**Play** are missing.

## Privacy and other devices

### What is kept

The record of what is said in your chats is Claude Code's own files on your computer. Eyeball copies
one thing of it: a finished reply, as a notice for your phone. The repo's history keeps up to 20
unseen replies, and one that you have seen for about a week more. Of each session it notes only the
mode and the model, in `~/.config/eyeball/chat_settings`.
[Files you attach](#giving-claude-files) are kept for about 30 days. Your messages, the files and their names, Claude's replies, the titles of
sessions and the data of your account are never written to Eyeball's logs. Once a
session is in a terminal, the [log of that terminal](terminal.md#session-logs) holds what was on
its screen.

Links and pictures in a reply load nothing by themselves.

### From another device

In a browser on another device the chat needs the
[terminal password](terminal.md#the-remote-lock), with the same lock as the
terminal. Until you enter it, that device sees that a chat is there, whether Claude
works or waits for you, and the chat's branch, mode, model and session id. It sees no
title, no text, no files and nothing of what runs in the background.

The exception is the notices for your phone, which are read without the password. The notice of a
reply holds the reply's text. The notice of a question names the agent and the tool, never the
command.

On the computer itself nothing is asked. See
[Security](security.md#the-chat-in-the-dashboard).

## What is not there yet

- **On the phone**, you can't start, continue or resume a chat, attach files, or
  change the mode or the model. Do that in the dashboard.
- **Pictures in the chat.** One that you attach is listed by its name, and not shown.
