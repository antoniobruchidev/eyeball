# The phone follows the chats of the dashboard

Approved by the owner on 2027-01-01. It is the phone part of `2026-12-29-dock-chat-design.md`, whose rules hold here too.

## Why

The phone app knows only a Claude that runs in a terminal. A session in a chat window of the dashboard is not in the app,
does not buzz and can't be answered from it. Since the chats are the better place to work in, the app lost what it was for.

## What the owner gets

**Step 1, this plan:**
- Running chats with Claude and Codex are on each repo's page and on For you.
- One conversation, live in both places: whole transcript, as it is written.
- Write, speak, press Stop.
- Permission questions, choices and plans are answered in either place, and the answer shows in both.
- The phone buzzes when a chat has replied or asks.
- A Claude in a terminal keeps its present page.

**Step 2, later:** start, continue and resume a chat from the phone, attach files, change the mode and model. "Start
Claude" then opens a chat.

## Approaches

1. **The app talks to the chats' own routes (chosen).** The same snapshot, frames and questions as the browser.
2. *The server shows chats as terminal sessions.* Sooner, but Codex's questions, "Always allow" and modes don't fit,
   and it would be replaced soon.

## Server

- A chat leaves a notice in the inbox as a terminal does, with the chat's id as `session_id`: a **reply** when a turn ends
  by itself and nothing more waits to be sent, a **permission** when a question opens. Each buzzes if "Buzz my phone" is on.
- The inbox is read without the unlock. So a question's notice names the agent and the tool, never the command. A reply's
  text is in it, as a terminal's is today.
- A question's notice goes when the question is answered, taken back or the chat ends, wherever that happened. A chat's
  reply notices go when the owner writes in that chat or closes it. (Call.)
- Two reads are added, both behind the unlock: the open questions of a chat, for For you, and a reply in spoken parts.

## App

- It polls `/api/chats` where it polls the terminals. An older server has no such route: then there are no chats.
- An open chat is followed by the websocket with a ticket, as the browser does. It closes in the background and comes back
  in front. Without the unlock nothing of a chat is shown but that it runs, and with the lock what was shown goes.
- The question card keeps all its rules: an answer counts only after the whole of it could be read, and in doubt nothing
  can be allowed. New in it: **Always allow...** with the exact rule in a second step, and a reason for a no.
- Words, typed or spoken, never answer a question: while one is open, the chat itself lets them wait.
- What can't be shown or done here says "on the computer", not "in the terminal".

## Getting it

No native part is new, so phones with 1.1.0 get it over the air. 1.0.0 shows a chat's replies and buzzes, and no more.
