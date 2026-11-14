# Voice input

`eyeball serve --terminal --voice` adds a microphone button to the
[terminal](terminal.md) window. Record a sentence, and it is transcribed on
this machine with faster-whisper, then pasted into the active session and
submitted, so you can talk to Claude from a phone. Back to the
[README](../README.md).

The mobile app has its own record button; see
[Talking to Claude](phone-and-claude.md#talking-to-claude).

## Contents

- [Using it](#using-it)
  - [Recording](#recording)
  - [How the text is typed](#how-the-text-is-typed)
  - [HTTPS is required](#https-is-required)
- [The transcriber](#the-transcriber)
  - [Configuration](#configuration)
  - [Languages](#languages)
  - [GPUs](#gpus)
  - [Downloading the model](#downloading-the-model)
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
`http://127.0.0.1` works. From a phone you need [TLS mode](tls.md). Over
plain http the button is disabled, with a tooltip saying HTTPS is needed.

## The transcriber

### Configuration

Eyeball doesn't depend on faster-whisper. The transcriber is a small worker
run by a Python that has it installed, named in the
[server-only](serving.md#why-some-settings-are-flags-only) `voice` block of
`.eyeball/config.json`. Every key is optional. These are the defaults:

```json
{
  "voice": {
    "python": "~/.pyenv/versions/backend/bin/python",
    "model": "Systran/faster-whisper-large-v3",
    "device": "cpu",
    "compute_type": "int8",
    "language": null,
    "expect_language": null,
    "fallback_language": null
  }
}
```

### Languages

`language: null` lets Whisper detect the language. A fixed `language` wins
over the two keys below.

To speak mostly one language and sometimes another, set `expect_language`
and `fallback_language` together, say `"it"` and `"en"`. A clip detected as
anything but Italian is transcribed again, forced to English. This costs
almost nothing, because Whisper detects the language before it decodes.

### GPUs

For a GPU, set `device` to `cuda` and `compute_type` to something like
`float16`. That needs a GPU build of CTranslate2 in the Python you named.
On an AMD card, the ROCm build of CTranslate2 (published on its GitHub
releases page, not on PyPI) also takes `device: "cuda"`.

### Downloading the model

The worker loads the model from the local Hugging Face cache only
(`HF_HUB_OFFLINE=1`), so download it once beforehand. The worker starts on
the first clip, which can take a minute on CPU while the model loads. After
that, a clip takes a few seconds on CPU.

## Limits

### Who can use it

Voice is owner only. Tester and probe tokens can't use it.

It goes only to a session where Claude is the program in front. If Claude
is suspended or the terminal sits at a shell prompt, the request is
refused with 409 and nothing is typed. See
[the session list](terminal.md#what-the-session-list-says).

### Sizes and timeouts

- A clip is capped at 10 MB.
- The browser stops recording after 5 minutes.
- A single transcription gets 60 seconds.

### What is stored

Audio is written to `.eyeball/voice/` (mode 0600) only for the length of the
request and deleted afterwards, success or failure. Nothing is kept.
