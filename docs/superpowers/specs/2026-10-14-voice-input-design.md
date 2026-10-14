# Voice input for the terminal — design

Date: 2026-10-14
Status: approved design, not yet implemented

## Intent

The owner drives Claude Code from a phone, inside an eyeball terminal session, and typing on a phone is slow. This feature adds a record button to the dashboard's terminal window. The owner talks, Whisper transcribes the speech on this machine, and the transcript is pasted into the active terminal session and submitted, as if typed and followed by Enter.

The feature is only for the owner. Transcription runs locally; audio never leaves the machine.

## Decisions

| Question | Decision |
|---|---|
| Who may use it | The owner role only. Tester and probe tokens never can. Loopback is owner, as everywhere else. |
| Client | The web dashboard (`web/`), opened in the phone's browser. Not the Expo app. |
| HTTPS (the browser only allows the mic on a secure origin) | eyeball serves TLS itself, using certificate files from `tailscale cert`. `tailscale serve` is rejected because it proxies from loopback, and the middleware treats loopback as owner. |
| Whisper runtime | faster-whisper with `Systran/faster-whisper-large-v3` on the **CPU** (int8), run by a configured external Python (default: the `backend` pyenv). A GPU build of CTranslate2 later is a config change (`device`), not a redesign. |
| What happens to the transcript | Paste and submit, hands-free: a bracketed paste followed by `\r`. No preview step. |
| Where transcription and injection happen | On the server, in one request (approach A below). |
| Which session receives the text | The terminal tab that was active when recording **started**. |

### Approaches considered

- **A. The server transcribes and injects (chosen).** One `POST` carries the audio. The server transcribes it, writes it to the session's PTY, and returns the text. It still works if the phone's websocket dropped during recording (screen dimming, a backgrounded tab).
- **B. The server transcribes, the browser types it.** The text returns to the browser, which sends it over the terminal websocket. Rejected: the injection silently fails whenever that socket is reconnecting, which on a phone is exactly when you have been talking for a while.

Transcription still lives in its own module (`voice.py`), so a later transcribe-only endpoint is cheap if one is ever wanted.

## 1. HTTPS

- New options on `eyeball serve`: `--tls-cert PATH` and `--tls-key PATH`. They can also come from `.eyeball/config.json` (`tls_cert`, `tls_key`); the flags win.
- Both or neither: one without the other is a startup error, raised before any side effect.
- They are passed to uvicorn as `ssl_certfile` / `ssl_keyfile` **for the dashboard server only**. The preview server stays as it is.
- Missing or unreadable files are a clean startup error, not a traceback.
- With TLS on, serve prints `https://` for the dashboard URL and the login lines (owner, tester, probe).
- Client IPs stay real, so `RemoteAuthMiddleware` and every role work unchanged.
- `tls_cert` / `tls_key` are **not** writable through `PUT /api/config`: they name files the server reads at startup.
- The README gets a short section covering the one-time setup: `tailscale cert <machine>.<tailnet>.ts.net`, pointing serve at the two files, and opening `https://<machine>.<tailnet>.ts.net:<port>/login?token=…`. It also covers renewal: the cert lasts 90 days; rerun `tailscale cert` and restart serve.

## 2. Enabling voice

- Voice is opt-in: `eyeball serve --terminal --voice`. `--voice` without `--terminal` is a startup error.
- Settings live in a `voice` object in `.eyeball/config.json`. Defaults:

  ```json
  "voice": {
    "python": "~/.pyenv/versions/backend/bin/python",
    "model": "Systran/faster-whisper-large-v3",
    "device": "cpu",
    "compute_type": "int8",
    "language": null
  }
  ```

  `language: null` means Whisper auto-detects; a code such as `"en"` or `"it"` pins it.
- The `voice` object is **not** writable through `PUT /api/config`, for the same reason `terminal` is not: `python` names a program the server runs. It is read from the file at startup only.
- At startup with `--voice`, serve checks that `voice.python` exists and is executable, and errors out cleanly if not. It does **not** load the model at startup.
- `GET /api/config` reports a response-only `voice: true|false`. Like `terminal`, it is `false` for restricted roles, and false unless both the terminal and voice are on.

## 3. The worker

### `src/eyeball/voice_worker.py`

A standalone script run by `voice.python`. It must import nothing from eyeball, because it runs in another environment; it uses only the stdlib and `faster_whisper`.

- **Arguments:** `--model`, `--device`, `--compute-type`, `--language`.
- **Startup:**
  - sets `HF_HUB_OFFLINE=1` before importing, so it only ever loads from the local HF cache;
  - loads `WhisperModel` once;
  - prints `{"ready": true}` on stdout, or `{"error": "..."}` and exits non-zero.
- **Protocol:** one JSON object per line.
  - Request on stdin: `{"id": n, "path": "/abs/file"}`.
  - Reply on stdout: `{"id": n, "text": "..."}` or `{"id": n, "error": "..."}`.
- **Transcription:**
  - `vad_filter=True`, so silence and noise at the edges do not hallucinate text;
  - joins segment texts and strips whitespace;
  - an error in one request is a reply, not a crash.
- **Logs:** stderr is for logs only; eyeball forwards it to its logger.

### `src/eyeball/voice.py`

The `Transcriber` class owns the worker process.

- **Lazy start:** the worker starts on the first request and waits for `ready`. Model load can take tens of seconds on CPU; the first-request timeout allows for it, at 120 s.
- **One request at a time:** an `asyncio.Lock` serialises requests, so a second clip waits for the first.
- **Timeouts:**
  - per request, 60 s after the worker is ready;
  - on timeout the worker is killed and the request fails;
  - the next request starts a fresh worker.
- **Crash:** if the worker exits or prints garbage, the request fails with a clear message, and the next request restarts it.
- **Audio files:**
  - the uploaded audio is written to a temp file under `.eyeball/voice/` with mode 0600;
  - its path is passed to the worker;
  - the file is deleted after the reply, success or not.
  - Audio is never kept.
- **Shutdown:** `close()` terminates the worker. The app's shutdown hook calls it, next to `terminals.close_all()`.

## 4. The endpoint

`POST /api/terminal/sessions/{session_id}/voice`

- **Registration:** only when both the terminal and voice are on. Otherwise the route does not exist (404), matching how terminal routes are installed only with `--terminal`.
- **Access, in two independent layers:**
  1. The middleware already refuses every `/api/*` POST to tester and probe tokens (403), and unauthenticated remote clients (401).
  2. The handler also checks `remoteauth.role_of(request.scope) == OWNER` and answers 403 otherwise. "Owner only" must not depend on the allowlist alone.
- **Body:** raw audio bytes; the `Content-Type` is ignored, because PyAV sniffs the container.
  - The body is read in a stream and stops with 413 above **10 MB**, without buffering the rest.
  - An empty body is 400.
- **Session:** an unknown session is 404; an exited session is 409.
  - The session is looked up **again after transcription**. It may have exited during the seconds Whisper took; then it is 409 with the transcript in the body, so the text is not lost.
- **Errors:**
  - transcription failure or timeout: 503 with the worker's message;
  - worker busy past the lock: the request waits, it is not refused.
- **Success:**
  - If the transcript is empty after stripping: nothing is written, and the response is `{"text": "", "injected": false}`.
  - Otherwise the server writes `b"\x1b[200~" + text.encode() + b"\x1b[201~" + b"\r"` through `Session.write` and responds `{"text": text, "injected": true}`.
  - Before that, the text is sanitised: any `\x1b[201~` inside it is removed, so a transcript cannot end the paste early. Other control characters except `\n` and `\t` are removed too.

## 5. The UI

In `web/src/components/TerminalPanel.tsx`, plus a small `useVoiceRecorder` hook in its own file.

- **Placement:** a mic button in the terminal tab bar.
  - Rendered only when `config.voice` is true.
  - If `window.isSecureContext` is false, or `navigator.mediaDevices` is missing, the button is shown disabled, with a tooltip: "voice needs HTTPS — see README".
- **Recording:**
  - Tap to start: the hook records with `MediaRecorder`, letting the browser pick its format (Safari gives mp4/AAC, Chrome gives webm/Opus) and remembering the active session id.
  - Tap again to stop: the clip is uploaded to that session's voice endpoint.
- **States:**
  - **idle**
  - **recording:** red button and an elapsed-time counter. Recording stops automatically at 5 minutes, well under the 10 MB limit.
  - **transcribing:** spinner; the button is disabled.
  - **done:** a toast with the injected text for about 4 s, or "nothing heard" for an empty transcript.
  - **error:** a toast with the server message (for example the 409 "session exited", which includes the transcript so it can be copied).
- **Cleanup:**
  - the mic's tracks are stopped after every recording, so the phone's recording indicator turns off;
  - a denied mic permission becomes an error toast, not a stuck state.
- **Session changes:** switching tabs while recording does not change the target; the text goes to the session where recording started.

## 6. Testing

### pytest

The tests never load Whisper: `Transcriber` points at a fake worker script that echoes canned replies, hangs, or crashes on demand.

- **Endpoint auth:**
  - the owner cookie succeeds;
  - tester and probe cookies get 403;
  - no cookie from a remote client gets 401;
  - loopback is owner.
- **Defence in depth:** a request that reaches the handler with a non-owner role in scope gets 403 even if the middleware let it through.
- **Route registration:** the route is absent without `--voice`, and absent without `--terminal`.
- **Limits:** 413 above 10 MB (streaming is not fully read); 400 for an empty body.
- **Session state:** 404 for an unknown session; 409 for an exited session; 409 with the transcript when the session exits during transcription.
- **Injection:**
  - the exact bytes written to the PTY, including the paste markers and `\r`;
  - an embedded `\x1b[201~` is stripped;
  - an empty transcript writes nothing.
- **Worker:**
  - starts lazily;
  - after a crash, the next request restarts it;
  - a timeout kills it;
  - `close()` terminates it;
  - temp audio files are deleted after success and after failure.
- **Config:**
  - `/api/config` reports `voice` correctly per role;
  - `PUT /api/config` cannot set `voice`, `tls_cert` or `tls_key`.
- **CLI:**
  - `--voice` without `--terminal` is an error;
  - `--tls-cert` without `--tls-key` is an error;
  - a missing cert file is a clean error;
  - URLs print as `https://` when TLS is on.

### vitest

- The mic button is hidden when `voice` is false, and disabled in an insecure context.
- State transitions, with `MediaRecorder` and `fetch` mocked.
- The upload goes to the session that was active at start.

### Manual, by the agent

One real run of `voice_worker.py` on a short recorded clip, on CPU with large-v3 int8. It records model load time and per-clip latency in the implementation notes.

### Eyeball tasks, for the owner on the phone

- Over HTTPS, the mic permission prompt appears and recording works.
- A spoken sentence lands in Claude's input box and is submitted.
- The toasts read correctly.
- The disabled state shows over plain http.

## Out of scope

- A GPU runtime: possible later, through `voice.device` once a ROCm build of CTranslate2 exists.
- Voice in the Expo mobile app.
- A preview or edit step before sending.
- Streaming or partial transcription while recording.
- Keeping audio or transcripts.
