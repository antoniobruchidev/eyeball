# Phone and Claude

The [mobile app](mobile-app.md) can do more than clear the queue: talk to a
Claude session, read its replies aloud, and buzz you when Claude finishes
or asks for permission. These features are for the owner token only.
Back to the [README](../README.md).

## Contents

- [Talking to Claude](#talking-to-claude)
  - [Requirements](#requirements)
  - [Recording a message](#recording-a-message)
  - [Limits](#limits)
- [Spoken replies](#spoken-replies)
  - [Setup](#setup)
  - [Listening](#listening)
  - [Where replies are kept](#where-replies-are-kept)
- [The chat hooks](#the-chat-hooks)
  - [Permission questions](#permission-questions)
- [Phone buzzes](#phone-buzzes)
  - [When it buzzes](#when-it-buzzes)
  - [What the push carries](#what-the-push-carries)
  - [Setup](#setup-1)
  - [Turning buzzes off](#turning-buzzes-off)
- [The catch-up screen](#the-catch-up-screen)
  - [What it lists](#what-it-lists)
  - [How long items stay](#how-long-items-stay)

## Talking to Claude

### Requirements

- `eyeball serve --terminal --voice` (see [Voice input](voice-input.md); the
  transcribe speech service must be running on the computer)
- Claude running directly in a tab of the dashboard's
  [terminal](terminal.md), or in a [shell on the phone](mobile-app.md#shells),
  which is the same terminal. Claude inside tmux or screen isn't detected, so
  its session gets no card.

### Recording a message

The Catch up screen shows a card for the repo with a red record button. If
the repo has more than one Claude session, pick one first.

Tap to record and tap again to stop. The message waits for you to
**Replay**, **Send** or **Discard** it, and nothing is uploaded until you
press Send. The server transcribes the message and types it into the
session. If sending fails, the recording is kept so you can try again.

A native app has no secure-origin rule for the microphone, so this works
over plain http on the tailnet as well as over https.

### Limits

- Going to the background while recording discards the recording. One
  waiting for review is kept.
- A recording stops at 5 minutes and waits for review.
- The Claude button on a phone [shell](mobile-app.md#shells) records to
  the shell in front. The Catch up card records to a Claude session chosen
  there.
- Tester and probe tokens never see the card.

## Spoken replies

### Setup

`eyeball init` installs an async Stop hook that runs `eyeball reply`. A repo
set up before this feature needs `eyeball init` run again.

The hook posts the reply to the eyeball terminal session Claude is running
in, and does nothing for Claude outside an eyeball terminal. It posts to
`127.0.0.1`, so a non-TLS bind to a specific address (for example
`--host ::1`) leaves replies silent. Use `--host tailscale`, `0.0.0.0` or
[TLS](tls.md).

Replies need an app build that includes the native modules `expo-speech`
and `expo-clipboard`; an over-the-air update can't deliver them.

### Listening

Finished replies appear in [Catch up](#the-catch-up-screen). Tap one to
hear it. On iPhone, replies play even in silent mode.

Each spoken piece carries a `language` (English, Italian, Spanish, French,
German or Portuguese; `en`, `it`, `es`, `fr`, `de`, `pt`), so a reply that
switches language is read in the right voice. It is found on the server,
offline, one sentence at a time, by counting common words. A short or
unclear sentence takes the language of the rest of the reply. Code segments
keep `lang`, which is the code's language, not the spoken one.

The app picks the voice installed for each piece's language and falls back
to the default voice when it has none.

Code blocks and tables aren't read out. The voice says "See code block N"
(or "See table N") and stops, and **Continue** resumes. **Copy** copies the
block, **Replay** restarts the reply, **Skip** moves past the part being
spoken, and **Close** ends it.

### Where replies are kept

Only the owner token hears replies. Live replies stay in server memory, the
last 20 per session, and are gone when the session ends or eyeball
restarts. Replies kept for the phone while you are away are stored
separately; see [How long items stay](#how-long-items-stay).

## The chat hooks

`eyeball init` installs async `eyeball chat` hooks for SessionStart,
UserPromptSubmit, MessageDisplay, Stop, StopFailure and SessionEnd. They post
your messages and Claude's texts to the eyeball terminal session Claude is
running in, for a chat in the phone app. Claude never waits for them, and they
do nothing outside an eyeball terminal.

The server keeps the chat in memory, for the owner token only: the last 200
messages of a session, at most 2 MB, until the terminal ends. A repo set up
before this needs `eyeball init` run again, or **Update for the phone chat** on
the repo manager's page, and Claude restarted.

The chat needs Claude Code 2.1.152 or later; older versions warn at every
start that they don't know the MessageDisplay hook. Typing to Claude from the
chat needs 2.1.214 or later.

If you stop Claude with Esc, the chat still says that Claude is working, until
its next turn ends: Claude Code reports a stop only since version 2.1.335, and
older versions warn about a hook for it at every start.

All of Claude's hooks are taken from this computer only.

### Permission questions

`eyeball init` also installs `eyeball ask`. It tells the terminal session at
once that Claude asks for permission, and waits up to ten minutes for an answer
from your phone. The question stays usable in the terminal all that time, and
the first answer counts. After ten minutes, or if anything fails, only the
terminal can answer. Nothing is ever allowed by default.
[Who can answer](security.md#who-can-answer-claude) is in the security page.

- The phone shows all of what Claude wants to do, up to 64 KB. Something longer
  can be denied from the phone, but only the terminal can allow it. Until you
  enter the terminal password it shows only the kind of tool.
- While a question may be open, nothing is typed for you in that terminal,
  spoken or written: the Enter after it would answer "Yes".
- Claude Code doesn't report a No or an Esc in the terminal, so the question
  stays open here. A new message to Claude, typed in the terminal itself, ends
  that. For a question from one of Claude's helpers it lasts until that helper
  or the session ends. Putting the question away on the phone only hides it.
- The notice of a question leaves the phone's list when the question is over,
  wherever it was answered.
- A question that Claude Code reports only by its own notice, such as whether a
  sandboxed command may use the network, holds text back some seconds late and
  until Claude's turn ends. So do all questions in a repo without this hook.
- After you allow a tool of an MCP server from the phone, text is held back until
  that tool has run, because such a tool may still ask in the terminal.

## Phone buzzes

### When it buzzes

- `Reply from <repo>` when Claude finishes in an eyeball terminal session
- `Permission asked from <repo>` as soon as Claude asks for permission. In a
  repo without the [question hook](#permission-questions) it comes after about 6
  seconds or more (Claude Code's own delay)
- `File from <repo>` when Claude [sends you a file](files.md#files-claude-sends-you)
- `Message from <project>` when a tester posts in the [room](sharing.md#the-room)
- a new device waiting for [approval](remote-access.md#a-new-device). One
  that asks at the [repo manager](manager.md) buzzes each phone once, however
  many repos it is connected to, unless every repo has Buzz off

Only Claude sessions started in the dashboard's terminal report replies and
permission prompts, because they are the ones given the reply environment
variables. Nothing plays until you tap.

### What the push carries

The push goes through Expo's push service, so the server needs outbound
internet. It carries the line above, the phone's Expo push token, the id of
the repo's server or of the computer, the kind of item and a sound setting.
The reply text and the permission message stay on the server.

### Setup

`eyeball init` installs the Notification hook (`eyeball notify`, matcher
`permission_prompt`) next to the Stop hook (`eyeball reply`). Run
`eyeball init` again in repos set up before this feature.

The app registers for buzzes per owner repo and asks for notification
permission once. Removing a repo from the app tells its server to stop.

For builds, add push credentials in EAS once (`eas credentials`: an APNs key
for iOS, an FCM V1 key for Android), then make a new build.
`expo-notifications` is native, so an over-the-air update can't add it.

### Turning buzzes off

The dashboard's **Buzz my phone** switch (owner only, on by default, saved
as `buzz` in `.eyeball/config.json`) turns buzzes off while you are at the
desk. While it is off no pushes are sent. Replies, permission questions and
files are still kept and wait in Catch up.

## The catch-up screen

### What it lists

The catch-up screen opens from the Catch up row on Home, which shows the
total waiting, or from a notification tap. It lists what you missed,
grouped by repo: permission requests first, then replies newest first, plus
files Claude sent.

Tap a reply to play it, or **Dismiss** it. A reply played to the end leaves
the list. A permission item shows what Claude is asking; answer it at the
desk.

### How long items stay

The server keeps up to 20 waiting replies per repo, and they survive a
restart. Dismissed items are deleted a week later.
