# Voice input for the terminal — design

Date: 2026-10-14
Status: implemented and merged; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The Expo app records voice for Claude, now from a card in Catch up (2026-10-14 app terminal voice, then the Terminal screen's removal on 2026-10-17).
> - Testers may POST verdicts and room messages (2026-10-17 devices, sharing, room).
> - The recorder lives in `web/src/components/VoiceButton.tsx` and `web/src/lib/voice.ts`; there is no `useVoiceRecorder` hook.
> - Voice config also has `expect_language` and `fallback_language`.

## Intent

The owner drives Claude Code from a phone, inside an eyeball terminal session, and typing on a phone is slow. This feature adds a record button to the dashboard's terminal window. The owner talks, Whisper transcribes the speech on this machine, and the transcript is pasted into the active terminal session and submitted, as if typed and followed by Enter.

The feature is only for the owner. Transcription runs locally; audio never leaves the machine.

## Decisions

| Question | Decision |
|---|---|
| Who may use it | The owner role only. Tester and probe tokens never can. Loopback is owner, as everywhere else. |
| Client | The web dashboard (`web/`), opened in the phone's browser. Not the Expo app. |
| HTTPS (the browser only allows the mic on a secure origin) | eyeball serves TLS itself, using certificate files from `tailscale cert`: https on the tailnet address, plus plain http kept on `127.0.0.1` for the local flows (§1). `tailscale serve` is rejected because it proxies from loopback, and the middleware treats loopback as owner. |
| The mobile app | It learns https. It is a JS-only change, but the app needs an update (EAS) before TLS is switched on (§7). |
| Whisper runtime | faster-whisper with `Systran/faster-whisper-large-v3` on the **CPU** (int8), run by a configured external Python (default: the `backend` pyenv). A GPU build of CTranslate2 later is a config change (`device`), not a redesign. |
| What happens to the transcript | Paste and submit, hands-free: a bracketed paste followed by `\r`. No preview step. |
| Where transcription and injection happen | On the server, in one request (approach A below). |
| Which session receives the text | The terminal tab that was active when recording **started**. |

### Approaches considered

- **A. The server transcribes and injects (chosen).** One `POST` carries the audio. The server transcribes it, writes it to the session's PTY, and returns the text. It still works if the phone's websocket dropped during recording (screen dimming, a backgrounded tab).
- **B. The server transcribes, the browser types it.** The text returns to the browser, which sends it over the terminal websocket. Rejected: the injection silently fails whenever that socket is reconnecting, which on a phone is exactly when you have been talking for a while.

Transcription still lives in its own module (`voice.py`), so a later transcribe-only endpoint is cheap if one is ever wanted.

## 1. HTTPS

### Why two listeners per port

Three local flows dial plain `http://127.0.0.1`, and the README's remote-access section already explains why they can't lose it:

- the screener's own browser, which loads preview URLs (`screener.py:280`);
- `ensure_service`, which probes the dashboard (`screener_mcp.py:128`);
- the owned window `serve` opens.

The tailscale certificate doesn't cover `127.0.0.1`, and a loopback client is the owner without a token. So TLS cannot simply replace http on the ports.

In TLS mode, therefore, **each port gets two listeners**:

- **https on the TLS address.** This is for the phone, the laptop and the mobile app. Clients arrive from tailnet IPs, so the token and roles apply unchanged.
- **plain http on `127.0.0.1`.** This is for the three local flows, which keep working byte-for-byte as today.

The dashboard needs both listeners, and so does the preview server: an https dashboard frames previews, and a browser blocks an http frame inside an https page as mixed content.

### Options and validation

- New options on `eyeball serve`: `--tls-cert PATH` and `--tls-key PATH`.
  - They can also come from `.eyeball/config.json` (`tls_cert`, `tls_key`); the flags win.
  - `~` is expanded.
- All of the following are refused before any side effect, each with a clean one-line error:
  - one option without the other;
  - a missing or unreadable file;
  - TLS with a loopback `--host`;
  - TLS without `--allowed-host`.
- **TLS needs a name.** The first `--allowed-host` must be the name on the certificate (`<machine>.<tailnet>.ts.net`). It is the host printed in the https URLs and accepted by the host guard. With TLS, `--allowed-host` therefore takes effect even without `--terminal`, and the "no effect" warning is not printed.
- **The TLS address:**
  - With `--host 0.0.0.0`, it is this machine's tailnet address (`_tailnet_address()`); if the machine is not on Tailscale, serve exits with "TLS needs a specific address: pass --host <ip>".
  - With a specific `--host`, it is that address.
  - In TLS mode nothing binds `0.0.0.0`, so the dashboard is no longer reachable from the LAN without Tailscale. serve prints this as a note.
- **Ports never move in TLS mode** (as with `--tester`/`--probe`): the phone and the ACL name exact ports. On a bind failure, the existing message names both ports.

### Implementation points

- **Servers:** `cmd_serve` builds four `uvicorn.Server`s instead of two: dashboard and previews, each with `ssl_certfile`/`ssl_keyfile` on the TLS address, and each again without TLS on `127.0.0.1`. The run loop handles a list of servers instead of a fixed pair. When one ends, all are told to exit; `dashboard_app.state.should_stop` is true once **any** dashboard server is exiting.
- **Owned window:** in TLS mode it opens `http://127.0.0.1:{port}`, the loopback listener.
- **Printed URLs:** with TLS on, serve prints `https://{name}:{port}` for the dashboard and previews, and in the owner, tester and probe login lines.
- **Preview CSP:** `preview_app.build_csp` adds `https://{hostname}:{dashboard_port}` to `frame-ancestors`, next to the http origin it already derives from `Host`. Otherwise the https dashboard could not frame its previews.
- **Frame URLs:** the dashboard builds preview and doc frame URLs with the page's own protocol (`window.location.protocol`) instead of a hard-coded `http:`. A page on https frames https previews; a page on loopback http frames http previews.
- **Unchanged:** the token cookie is per host, not per port, so it already reaches both https ports.
- **Not writable remotely:** `tls_cert` / `tls_key` cannot be set through `PUT /api/config`; they name files the server reads at startup.

### Known limit

When a task has no hosted preview, its frame loads the app's own `base_url` (usually `http://localhost:…`). On an https page that frame is blocked as mixed content. `Open ↗` in a new tab still works. The README says so.

### README

A short section on the one-time setup:

1. `sudo tailscale cert <machine>.<tailnet>.ts.net`, then `sudo chown "$USER"` on the `.crt` and `.key` (the key is written root-owned, 0600, and `serve` runs as the user). Or run `sudo tailscale set --operator=$USER` once and use `tailscale cert` without sudo.
2. `eyeball serve --host 0.0.0.0 --terminal --voice --allowed-host <machine>.<tailnet>.ts.net --tls-cert … --tls-key …`
3. Open `https://<machine>.<tailnet>.ts.net:<port>/login?token=…` on the phone.

It also covers renewal (the cert lasts 90 days; rerun `tailscale cert` and restart serve) and the mobile app's https host field (§7).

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
  - TLS validation:
    - loopback `--host` is refused;
    - a missing `--allowed-host` is refused;
    - `0.0.0.0` with no tailnet address is refused.
  - The server plan in TLS mode is four listeners: https on the TLS address and http on `127.0.0.1`, for both ports.
  - The owned window opens `http://127.0.0.1:{port}` in TLS mode.
  - `build_csp` lists the https dashboard origin in `frame-ancestors`.
- **TLS for real:** an end-to-end test with a self-signed cert generated by `openssl` in a temp dir, skipped if `openssl` is missing. It checks that the https listener answers on a non-loopback address with the token enforced, and that the `127.0.0.1` http listener answers as owner.

### vitest

- `frameSrc`/`docSrc` follow the page protocol (https page → https frame URL).
- mobile: `parseConnection` scheme handling; `connect()` tries https then falls back to http on unreachable only, never after a 403.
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

## 7. The mobile app learns https

TLS mode takes plain http off the tailnet address, and the Expo app dials only `http://host:port` (`mobile/src/api.ts` `baseUrl`). So the app gains https:

- `Connection` gains `secure?: boolean`.
- `parseConnection` reads a scheme typed in the host field:
  - `https://name` gives `secure: true`;
  - `http://…` gives `secure: false`;
  - no scheme leaves it `undefined`.
- `baseUrl` uses `https` when `secure` is true.
- `connect()` resolves an `undefined` scheme by trying https first, then falling back to http **only** when https was unreachable (never after a 403). It returns the connection it actually used, `secure` included. The caller saves that, so later requests skip the probe.
- Saved connections from older builds have no `secure` field and load as `undefined`, so the next connect probes once.
- With TLS, the host must be the certificate's name (an IP fails certificate validation). The connect screen's hint says so.
- Shipping: an EAS update or build. This is the owner's step, listed in the plan's handoff; it is not done by the agent.

## Out of scope

- A GPU runtime: possible later, through `voice.device` once a ROCm build of CTranslate2 exists.
- Voice in the Expo mobile app (it only gains https, §7).
- A preview or edit step before sending.
- Streaming or partial transcription while recording.
- Keeping audio or transcripts.
