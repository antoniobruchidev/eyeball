# Eyeball uses transcribe — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eyeball stops running its own Whisper worker and sends every voice clip to the shared `transcribe` service; without transcribe, voice is off and says how to get it.

**Architecture:** A small async HTTP client (`transcribe_client.py`) posts clips to transcribe's OpenAI-compatible `/v1/audio/transcriptions` and probes `/healthz`. Voice settings come from a user-level file shared by every eyeball server (`~/.config/eyeball/transcribe.json`), overridable per repo. The server reports a `voice_status` next to the existing `voice` flag; the dashboard and the phone show why voice is off. A new `eyeball voice-setup` command connects eyeball to transcribe (running `transcribe setup`, which asks the preferred language with English as fallback, when transcribe is not set up yet).

**Tech Stack:** Python 3.14, FastAPI, httpx (async client), React/TypeScript dashboard (vitest), Expo app (jest).

**Spec:** `/media/dev/transcribe/docs/superpowers/specs/2026-11-24-transcribe-design.md`, sections "Eyeball changes" and "Settled after the builder check" → "Eyeball". Owner additions (2026-11-24): eyeball's install path asks the preferred language by writing it into transcribe's config (via `transcribe setup`), so one place decides; eyeball keeps no language setting.

## Global Constraints

- Eyeball never imports faster-whisper, never starts a Whisper process, and sends no `language` field: transcribe's preferred/fallback rule decides.
- Transcribe endpoint: `POST <url>/v1/audio/transcriptions`, multipart `file` (with the clip's original filename/extension and content type) and `response_format=json`; header `Authorization: Bearer <token>`; reply `{"text": ...}`; errors `{"error": {"message", "type", "code"}}`. Health: `GET <url>/healthz` (no token) → `{"ok", "model", "loaded", "error"?}`.
- Default URL `http://127.0.0.1:7390`. Clip cap stays 10 MB (`voice.MAX_CLIP_BYTES`); request timeout 120 s.
- `voice_status` values exactly: `"ready"`, `"loading"`, `"unreachable"`, `"error"`, `"not_configured"`. `voice` stays a boolean and is `true` only when status is `ready` (the shipped 1.0 phone app reads only `voice`).
- Help link shown when voice is off: `https://github.com/antoniobruchidev/transcribe#readme`.
- Old voice keys (`python`, `model`, `device`, `compute_type`, `language`, `expect_language`, `fallback_language`) are ignored with one startup warning naming them; they never stop the server from starting.
- Voice stays owner-only and behind the terminal unlock, exactly as today; the transcribe token never appears in logs, API responses or the dashboard.
- Never reach the dashboard's HTTP endpoints from a shell (eyeball skill rule); tests use the in-process app.
- Every user-visible change adds a line to `CHANGELOG.md` `[Unreleased]` in the same commit (CLAUDE.md rule).
- Public repo: no private names, hostnames or IPs in code, tests or docs.

## Review Focus

1. transcribe restarted or started after eyeball: the next clip must work without restarting eyeball (status re-probed after a failure and when stale) — Task 1 `test_status_recovers_after_transcribe_comes_back`, Task 3 `test_voice_works_after_transcribe_starts_late`.
2. A revoked or wrong transcribe token: status `error` with a message that says the token was refused, not "not running" — Task 1 `test_401_is_error_not_unreachable`.
3. A repo whose config.json still has only the old voice keys (the owner's eight servers): server starts, one warning, voice uses the shared file if present — Task 2 `test_legacy_keys_warn_and_fall_through`, Task 3 `test_serve_starts_with_legacy_voice_block`.
4. The phone's m4a and the dashboard's webm clips: filename/extension and content type are forwarded so transcribe's decoder recognises them — Task 1 `test_clip_sent_with_filename_and_type`.
5. An unlock that ends while transcribe is working still refuses to type (existing behaviour must survive the rewrite) — Task 3 keeps/ports `test_unlock_expiring_mid_transcription_refuses`.

---

### Task 1: transcribe client

**Files:**
- Create: `src/eyeball/transcribe_client.py`, `tests/test_transcribe_client.py`
- Modify: `pyproject.toml` (add `httpx>=0.27` to dependencies)

**Interfaces:**
- Produces: `class TranscribeClient(url: str, token: str, *, timeout: float = 120.0, transport: httpx.AsyncBaseTransport | None = None)` with
  - `async transcribe(audio: bytes, filename: str, content_type: str) -> str` — raises `voice.TranscriptionError(message)` (keep the class in `voice.py`) with human messages: unreachable → `"transcribe is not running at <url>"`; 401 → `"transcribe refused eyeball's token; run eyeball voice-setup"`; 413 → `"that recording is too large for transcribe"`; 503 `model_loading` → `"transcribe is still loading its model; try again in a moment"`; 503 `queue_full` → `"transcribe is busy; try again in a moment"`; 504 → `"transcribe took too long"`; other → transcribe's `error.message`.
  - `async probe() -> str` — GET /healthz; returns a `voice_status` value (`ready` when ok and loaded, `loading` when ok and not loaded, `error` when ok is false, `unreachable` on connection failure/timeout of 3 s).
  - `status: str` (last known) and `async current_status() -> str` that re-probes when the last probe is older than 10 s or the last request failed.
  - `async aclose()`.
- Every failed `transcribe` sets status from the failure (connection → `unreachable`, 401 → `error`, 503 model_loading → `loading`).

- [ ] **Step 1: Write failing tests** (httpx `MockTransport`): `test_clip_sent_with_filename_and_type` (asserts multipart file name `clip.m4a`, content type `audio/mp4`, bearer header, no `language` field), `test_returns_text`, `test_unreachable_message_and_status`, `test_401_is_error_not_unreachable`, `test_loading_and_queue_full_messages`, `test_probe_statuses` (ready/loading/error/unreachable), `test_status_recovers_after_transcribe_comes_back` (unreachable, then transport answers → `current_status()` is `ready` after the failure), `test_token_never_in_exception_text`.
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_transcribe_client.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(voice): client for the transcribe service`.

### Task 2: voice settings

**Files:**
- Modify: `src/eyeball/config.py`, `tests/test_config.py` (or the existing server-settings test file)

**Interfaces:**
- Produces: `@dataclass VoiceSettings(url: str, token: str)`; `user_config_dir()` is the existing `termlock.config_dir()` (`$XDG_CONFIG_HOME/eyeball`, default `~/.config/eyeball`) — reuse it, do not add a second resolver; `load_voice(eyeball_dir: Path) -> VoiceSettings | None`: per-repo `config.json` `"voice": {"url", "token" | "token_file"}` wins; else `user_config_dir()/transcribe.json` `{"url", "token"}`; `url` defaults to `http://127.0.0.1:7390`; `token_file` is read (path expanded); no token anywhere → `None`. `legacy_voice_keys(eyeball_dir) -> list[str]` returns the old keys present. `load_server()` keeps `tls_cert`/`tls_key` and drops the old voice defaults/validation (no more `VOICE_DEFAULTS`).
- `save_voice_user(url: str, token: str) -> Path` writes `transcribe.json` atomically with mode 0600 (used by Task 4).

- [ ] **Step 1: Write failing tests:** `test_repo_block_wins_over_user_file`, `test_user_file_used_when_repo_has_none`, `test_token_file_is_read`, `test_no_token_is_none`, `test_default_url`, `test_legacy_keys_warn_and_fall_through` (only old keys in the repo → `legacy_voice_keys` lists them and `load_voice` uses the user file), `test_save_voice_user_is_0600`, `test_bad_shapes_raise_validation_error` (voice not an object, url not text).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(voice): voice settings point at transcribe`.

### Task 3: server wiring and removal of the worker

**Files:**
- Delete: `src/eyeball/voice_worker.py`, `tests/test_voice_worker.py`, `tests/fake_voice_worker.py`
- Modify: `src/eyeball/voice.py` (keep `clean_transcript`, `paste_bytes`, `TranscriptionError`, `MAX_CLIP_BYTES`, paste constants; remove `Transcriber`, `worker_argv`, `WORKER`, timeouts), `src/eyeball/cli.py` (`_transcriber_for` → builds a `TranscribeClient` from `load_voice`, never fails start; startup line; legacy warning; remove `kill_now` backstop), `src/eyeball/api.py` (`app.state.transcriber` → `app.state.voice_client`; config GET adds `voice_status` and `voice_help`; voice endpoint passes filename/content type; aclose in lifespan), `tests/test_voice.py`, `tests/test_voice_api.py`, `tests/voice_fakes.py`
- Modify: `CHANGELOG.md` (`### Changed`: "Voice input now uses the separate transcribe service, so several apps share one loaded speech model.")

**Interfaces:**
- Consumes: `TranscribeClient` (Task 1), `load_voice`, `legacy_voice_keys` (Task 2).
- Produces (HTTP, owner only — tester/probe tokens never get the fields): `GET /api/config` gains `voice_status: str` (only when the server was started with `--voice`) and `voice_help: str` (the Global Constraints URL, only when status is not `ready`); `voice` is `true` only when status is `ready`. `/api/terminal/sessions/{id}/voice`: when the client is absent → 503 `{"detail": "voice needs the transcribe service; run eyeball voice-setup", "reason": "voice_unavailable"}`; a `TranscriptionError` → 503 with its message and `"reason": "voice_unavailable"`. The clip's filename comes from the request's `Content-Type` (`audio/mp4` → `clip.m4a`, `audio/webm` → `clip.webm`, `audio/ogg` → `clip.ogg`, `audio/wav` → `clip.wav`, else `clip.bin`).
- Startup lines: `voice: on — transcribe at <url> (<status>)`, or `voice: off — transcribe is not set up; run eyeball voice-setup`; with legacy keys present: `note: config.json voice keys <keys> are ignored now; voice uses the transcribe service` (once).

- [ ] **Step 1: Port and write failing tests:** in `tests/test_voice_api.py` replace the subprocess fake with a fake `TranscribeClient` (`voice_fakes.py`); keep every existing behaviour test (owner only, Claude in front, 10 MB cap, session ended while talking, `test_unlock_expiring_mid_transcription_refuses`); add `test_config_reports_voice_status_for_owner_only`, `test_voice_flag_true_only_when_ready`, `test_voice_help_when_not_ready`, `test_endpoint_503_when_transcribe_down_with_reason`, `test_content_type_maps_to_filename`, `test_voice_works_after_transcribe_starts_late` (fake client unreachable, then ready → second clip types), `test_serve_starts_with_legacy_voice_block` (cli serve setup with only old keys: no exception, warning printed once), `test_no_whisper_process_started` (no subprocess spawned on a clip).
- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/test_voice.py tests/test_voice_api.py -q` → FAIL.
- [ ] **Step 3: Implement**, removing the worker files and every reference (`grep -rn "voice_worker\|Transcriber\|worker_argv" src tests` must be empty).
- [ ] **Step 4: Run** the full server suite once: `systemd-run --user --scope -p MemoryMax=3G .venv/bin/python -m pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat(voice)!: send clips to transcribe; remove the built-in Whisper worker`.

### Task 4: `eyeball voice-setup`

**Files:**
- Create: `src/eyeball/voice_setup.py`, `tests/test_voice_setup.py`
- Modify: `src/eyeball/cli.py` (subcommand + help text), `CHANGELOG.md` (`### Added`: "`eyeball voice-setup` connects eyeball to the transcribe service and, the first time, asks your preferred language (English is the fallback).")

**Interfaces:**
- Consumes: `save_voice_user`, `user_config_dir` (Task 2), `TranscribeClient.probe` (Task 1).
- Produces: `run_voice_setup(*, which: Callable[[str], str | None], run: Callable[[list[str]], int], capture: Callable[[list[str]], str], probe: Callable[[str], str], say: Callable[[str], None], ask: Callable[[str], str], url: str = "http://127.0.0.1:7390") -> int`. Steps:
  1. `which("transcribe")` missing → say how to install it (`uv tool install git+https://github.com/antoniobruchidev/transcribe`, then `transcribe setup`) and the README link; return 1.
  2. transcribe not set up yet (its `config.json` has no `preferred_language`; read path from `transcribe`'s own config dir, `$TRANSCRIBE_CONFIG_DIR` or `~/.config/transcribe`) → say "transcribe will now ask your preferred language; anything recognised as another language is transcribed in English", then `run(["transcribe", "setup"])`; non-zero → return 1.
  3. Token: if `transcribe.json` already holds one and `probe` + a test call accept it, keep it. Otherwise `capture(["transcribe", "token", "add", "eyeball"])`; if transcribe says the app exists, ask before `transcribe token revoke eyeball` + add again (a revoked token breaks any other eyeball that held it; say so). Save with `save_voice_user(url, token)`.
  4. `probe(url)`; not `ready` → say whether transcribe is not running (`systemctl --user enable --now transcribe`) or loading; return 0 either way (settings are saved).
  5. Say: restart eyeball servers to pick it up (`systemctl --user restart 'eyeball@*'` when units exist) — print, never run.
- The token is never printed.

- [ ] **Step 1: Write failing tests** with injected fakes: `test_missing_transcribe_explains_install`, `test_first_time_runs_transcribe_setup_after_language_note`, `test_already_set_up_skips_setup`, `test_existing_token_kept_when_accepted`, `test_new_token_saved_0600_and_not_printed`, `test_existing_app_asks_before_revoke`, `test_not_running_hint`, `test_restart_hint_printed_not_run`.
- [ ] **Step 2–4:** Run → FAIL, implement, run → PASS.
- [ ] **Step 5: Commit** `feat(voice): eyeball voice-setup`.

### Task 5: dashboard shows why voice is off

**Files:**
- Modify: `web/src/types.ts`, `web/src/App.tsx`, `web/src/components/TerminalPanel.tsx`, `web/src/components/VoiceButton.tsx`, tests `web/src/components/TerminalPanelVoice.test.tsx`, `web/src/components/VoiceButton.test.tsx`
- Modify: `CHANGELOG.md` (`### Changed`: "When voice is off, the dashboard's microphone says why and links to the transcribe install guide.")

**Interfaces:**
- Consumes: `voice_status`, `voice_help` (Task 3).
- Produces: when `voice_status` is present and not `ready`, the terminal shows the mic button disabled with a tooltip and an inline link: `not_configured` → "Voice needs the transcribe service — set it up"; `unreachable` → "transcribe is not running"; `loading` → "transcribe is loading its model"; `error` → "transcribe refused eyeball — run eyeball voice-setup". Absent `voice_status` (server without `--voice`, tester, older server) → no button, as today.

- [ ] **Step 1: Write failing tests** for each status's label, the link target, and "absent → no button".
- [ ] **Step 2–4:** `cd web && npx vitest run src/components/TerminalPanelVoice.test.tsx src/components/VoiceButton.test.tsx` → FAIL, implement, → PASS; then `npm run build`.
- [ ] **Step 5: Commit** `feat(web): the mic says why voice is off`.

### Task 6: phone shows why voice is off

**Files:**
- Modify: `mobile/src/api.ts` (`terminalFlagsOf` → `{ terminal, voice, voiceStatus?: string }`), `mobile/src/claudeButton.ts` (the off reason), `mobile/app/server/[key]/shells.tsx`, tests `mobile/src/claudeButton.test.ts`, `mobile/src/api.test.ts`
- Modify: `CHANGELOG.md` (`### Changed`: "On the phone, the Claude button says when voice is off because transcribe is missing or not running.")

**Interfaces:**
- When Claude is in front but `voice` is false and `voiceStatus` is present, the Claude button is greyed with reason: `not_configured` → "Voice needs transcribe on the computer"; `unreachable` → "transcribe is not running on the computer"; `loading` → "transcribe is loading; try again in a moment"; `error` → "transcribe refused eyeball; run eyeball voice-setup". Without `voiceStatus` (older server) behaviour is unchanged.

- [ ] **Step 1: Write failing tests** for each reason and the unchanged older-server case.
- [ ] **Step 2–4:** `cd mobile && npx jest src/claudeButton.test.ts src/api.test.ts` → FAIL, implement, → PASS; `npx tsc --noEmit`.
- [ ] **Step 5: Commit** `feat(mobile): the Claude button says why voice is off`.

### Task 7: docs, then the owner's switch-over (controller)

**Files:**
- Modify: `docs/voice-input.md` (rewrite "The transcriber": transcribe service, `eyeball voice-setup`, shared `~/.config/eyeball/transcribe.json`, per-repo override, statuses, language rule lives in transcribe), `README.md` (voice line), `docs/phone-and-claude.md` (voice needs transcribe), `FILETREE.md` (removed/added files)

- [ ] **Step 1:** Update the docs above; no private names or hosts.
- [ ] **Step 2: Commit** `docs: voice runs through transcribe`.
- [ ] **Step 3 (controller, after merge, each step confirmed with the owner first):** on the owner's machine: `uv tool install /media/dev/transcribe` with the ROCm CTranslate2 build, `transcribe setup` (preferred language `it`), `systemctl --user enable --now transcribe`, `eyeball voice-setup`, rebuild the dashboard, `uv tool install --reinstall /media/dev/eyeball_tracker`, `systemctl --user restart 'eyeball@*'`; confirm one Whisper model in GPU memory (`rocm-smi --showmemuse`) and that voice works from two repos.
- [ ] **Step 4 (controller):** file eyeball checks: the dashboard mic tooltip per status; the phone's Claude-button reason when transcribe is stopped; an Italian voice message through the phone that lands in Claude in Italian; an English one that lands in English.
