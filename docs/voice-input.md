# Voice input

`eyeball serve --terminal --voice` adds a microphone button to the
[terminal](terminal.md) window. Record a sentence, and it is transcribed on
this machine by the [transcribe](https://github.com/antoniobruchidev/transcribe#readme)
speech service, then pasted into the active session and
submitted, so you can talk to Claude from a phone. Back to the
[README](../README.md).

The mobile app has its own record button; see
[Speaking](phone-and-claude.md#speaking).

The [chat with Claude or Codex](chat.md#writing) has the button too. There the words go
into the field, and you send them yourself.

## Contents

- [Using it](#using-it)
  - [Recording](#recording)
  - [How the text is typed](#how-the-text-is-typed)
  - [HTTPS is required](#https-is-required)
- [The transcriber](#the-transcriber)
  - [Setting it up](#setting-it-up)
  - [Settings](#settings)
  - [When voice is off](#when-voice-is-off)
  - [Languages, GPUs and models](#languages-gpus-and-models)
- [Limits](#limits)
  - [Who can use it](#who-can-use-it)
  - [Sizes and timeouts](#sizes-and-timeouts)
  - [What is stored](#what-is-stored)

## Using it

### Recording

`--voice` needs `--terminal`, and `serve` says so if it is missing. Press
the button, speak, and press it again. The status in the terminal tab bar
shows `sent: …` with what was heard. An empty transcript sends nothing, and
the status says `nothing heard`.

### How the text is typed

The text goes in as a bracketed paste followed by Enter, so newlines and
tabs in a transcript stay inside the paste instead of acting as keystrokes.
Other control characters are stripped.

### HTTPS is required

Browsers only allow the microphone on https or on localhost. On the laptop,
`http://127.0.0.1` works. In the browser of a phone or another computer you need
[TLS mode](tls.md). Over plain http the button is disabled, with a tooltip
saying HTTPS is needed. The phone app works without it.

## The transcriber

Eyeball does not transcribe anything itself. It sends each clip to
[transcribe](https://github.com/antoniobruchidev/transcribe#readme), a small
speech service that runs on this machine and can be shared by every repo.

### Setting it up

```bash
eyeball setup
```

Say yes when it asks about voice. It installs transcribe if you don't have it,
connects Eyeball to it, and turns voice on for your repos. See
[what it asks](installing.md#voice).

If you installed transcribe yourself, by following its README, you can also just
connect the two:

```bash
eyeball voice-setup
```

This checks that transcribe is installed and set up, asks it for a token for
eyeball, and saves the address and token for you. It never overwrites a token
that still works, and it asks before replacing one. Then turn on **Voice** for
your repos if it is off, in the [manager's Settings](manager.md#for-the-machine)
or with `--voice`, and restart them, on [the repo manager's page](manager.md) or
each `eyeball serve`. Once transcribe is up you don't need to restart eyeball
again: the dashboard turns the microphone back on the next time you switch back
to its window or reload it, and the phone app when you open the repo's **Claude**
or **Terminal** page again.

### Settings

`eyeball voice-setup` writes `transcribe.json` in your eyeball config folder
(`~/.config/eyeball`, or `$XDG_CONFIG_HOME/eyeball`), readable only by you:

```json
{ "url": "http://127.0.0.1:7390", "token": "..." }
```

Every repo on the machine uses it. To give one repo something different, add
a `voice` block to that repo's `.eyeball/config.json`. It wins over the
shared file only when it gives a `token` or `token_file`; without one, the
shared file is used:

```json
{ "voice": { "url": "http://127.0.0.1:7390", "token_file": "~/.config/eyeball/other-token" } }
```

Use `token` for the token itself or `token_file` for a file holding it. The
`url` is optional and defaults to `http://127.0.0.1:7390`.

The old settings from when eyeball ran Whisper itself (`python`, `model`,
`device`, `compute_type`, `language`, `expect_language`,
`fallback_language`) are ignored. `serve` prints one note if it finds them,
and starts normally.

### When voice is off

`serve` prints whether voice is on. When it is off, the dashboard's
microphone button says why and links to the transcribe README; the microphone
button in the phone app says why, without a link:

- not configured: no token yet; run `eyeball voice-setup`
- unreachable: transcribe isn't running, or the address is wrong
- loading: transcribe is up but still loading its model; try again shortly
- error: the message names the cause. transcribe could not load its model
  (see transcribe's log), it refused eyeball's token (run
  `eyeball voice-setup`), or eyeball's voice settings are invalid (`serve`
  printed why when it started). A refused token stays reported until
  transcribe accepts it again.

### Languages, GPUs and models

Eyeball sends no language. Which language is expected, what happens to a
clip in any other language, GPU use and downloading models are all handled
by transcribe (`transcribe setup`, `transcribe download`); see its
[README](https://github.com/antoniobruchidev/transcribe#readme).

## Limits

### Who can use it

Voice is owner only. Tester and probe tokens can't use it.

It goes only to a session where Claude is the program in front. If Claude
is suspended or the terminal sits at a shell prompt, the request is
refused with 409 and nothing is typed. See
[the session list](terminal.md#what-the-session-list-says).

Nothing is typed while Claude may be asking for permission either, since the
Enter after your words would answer "Yes". Voice is refused with 409 from the
moment the question appears until [it is over](phone-and-claude.md#permission-questions).

Eyeball learns of a question from Claude Code's hooks, so voice also needs a
Claude that has them. Otherwise it is refused with 409 and
`"reason": "hooks_old"`, and the answer carries your words as `text`. In a repo
set up with 0.2.1 or older, click **Update for the phone chat** on
[the repo manager's page](manager.md#after-an-upgrade), or run `eyeball init`
again, and restart Claude. Claude Code has to be 2.1.214 or later.

The phone app 1.0.0 still speaks to a Claude without the hooks, as before. There
a question is known only about six seconds after it appears, and a message sent
before that is still typed.

### Sizes and timeouts

- A clip is capped at 10 MB.
- The browser stops recording after 5 minutes.
- A single transcription gets 120 seconds.

### What is stored

Eyeball keeps no audio. A clip is sent to transcribe from memory and is
never written to disk by eyeball, and only the transcript is used.
