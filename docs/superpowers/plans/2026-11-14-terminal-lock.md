# Terminal Lock Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remote devices must unlock the terminal (and device-creating actions) with a separate terminal password; the phone adds a biometric gate, locks on background and can remember the password.

**Architecture:** A new `termlock` module owns the password file, a host-wide failure ledger and an in-memory unlock book. `api.py` gates the terminal, voice and device-creating routes on a per-client unlock token sent in `X-Eyeball-Terminal-Unlock`; loopback bypasses everything. Web and mobile hold the token in memory only.

**Tech Stack:** Python 3 / FastAPI / pytest (`uv run pytest`); React + vitest (`cd web && npm test`); Expo SDK 57 + jest (`cd mobile && npm test`), new `expo-local-authentication`.

**Spec:** `docs/superpowers/specs/2026-11-14-terminal-lock-design.md`

## Global Constraints

- Loopback (no `remoteauth.ROLE_KEY` in scope) is never gated and never sees a prompt.
- Password file: `$XDG_CONFIG_HOME/eyeball/terminal_password` (default `~/.config/eyeball/`), mode 0600 from creation, salted `hashlib.scrypt`, one per user, shared by all repo servers. No HTTP route sets, changes, clears or reads it.
- Minimum password length 8.
- Unlock token: random, server memory only, per client (a device may hold several), idle expiry **10 minutes** of terminal activity from that token.
- Revoked by: Forget/Rotate/lockout of its device (all that device's tokens), password change or clear (all tokens), `serve` restart, `POST /api/terminal/lock` (only the token sent).
- Per device: **5** wrong passwords → locked out; cleared only from loopback or from a *different* currently unlocked device.
- Host-wide: more than **20** wrong passwords in a rolling hour → all remote unlocks refused until the hour rolls.
- Ledger (counter + lockouts) is a 0600 file next to the password file, shared across servers, survives restarts; lockouts keyed `<server_id>:<device_id>`.
- No password set → gated remote routes refuse with exactly: "Set a terminal password on the host with `eyeball terminal-password` to use the terminal remotely."
- Gated for remote owners: create/close session, ticket, voice, `GET /api/phone-link`, `POST /api/devices/{id}/allow`, `POST /api/tokens/{kind}/rotate`. Not gated: session list, reading replies, Forget, Deny, Claude's own in-session routes.
- Browser: token in JS memory only; dropped after the page has been hidden 30 s (spec allows ≤ 1 min; 30 s is this plan's call).
- Phone: lock on `AppState` → `background` only, ignored while the biometric prompt is up; no screen lock → cannot unlock; remembered password in `expo-secure-store` with `requireAuthentication: true`, keyed by host; one unlock covers every server on that host.

## Review Focus

- A ticket minted under an unlock token that is later revoked while its socket is open: the socket must close with 4002, not keep typing. (Task 5 test `test_revoke_closes_open_socket`.)
- The password file replaced while servers run (`eyeball terminal-password` again): existing tokens die on the next check without a restart. (Task 3 test `test_password_change_revokes_tokens`.)
- Two servers writing the ledger at once: no lost failures, no corrupt JSON. (Task 2 test `test_concurrent_record_failure_counts_all`.)
- A locked-out device calling clear-lockout on itself, or a remote device forging another's id: refused. (Task 6 test `test_locked_out_device_cannot_clear_itself`.)
- Phone returning from the Face ID prompt (`inactive`/`background` during the system dialog): must not relock. (Task 9 test `ignores background while prompting`.)

---

### Task 1: Password file

**Files:**
- Create: `src/eyeball/termlock.py`
- Test: `tests/test_termlock.py`

**Interfaces:**
- Produces:
  - `config_dir(env: Mapping[str, str] = os.environ, home: Path | None = None) -> Path`
  - `class PasswordFile(path: Path)` with `is_set() -> bool`, `set(password: str) -> None` (raises `ValueError` if `len < 8`), `clear() -> bool` (True if removed), `verify(password: str) -> bool` (constant time, False when unset), `stamp() -> str | None` (the stored hash line; changes whenever the password does; None when unset).
  - `MIN_LENGTH = 8`

- [ ] **Step 1: Write failing tests**

```python
def test_set_then_verify(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "terminal_password")
    pw.set("correct horse")
    assert pw.verify("correct horse") and not pw.verify("wrong horse!")

def test_file_is_0600_and_holds_no_plaintext(tmp_path):
    p = tmp_path / "terminal_password"
    termlock.PasswordFile(p).set("correct horse")
    assert p.stat().st_mode & 0o777 == 0o600
    assert "correct horse" not in p.read_text()

def test_short_password_refused(tmp_path):
    with pytest.raises(ValueError):
        termlock.PasswordFile(tmp_path / "f").set("seven77")

def test_unset_never_verifies(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "f")
    assert not pw.is_set() and not pw.verify("") and pw.stamp() is None

def test_reset_changes_stamp_and_clear_removes(tmp_path):
    pw = termlock.PasswordFile(tmp_path / "f")
    pw.set("first password"); s1 = pw.stamp()
    pw.set("first password"); assert pw.stamp() != s1   # new salt
    assert pw.clear() and not pw.is_set()

def test_config_dir_honours_xdg(tmp_path):
    assert termlock.config_dir({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "eyeball"
    assert termlock.config_dir({}, home=tmp_path) == tmp_path / ".config" / "eyeball"
```

- [ ] **Step 2: Run `uv run pytest tests/test_termlock.py -v`** — expected FAIL (module missing).
- [ ] **Step 3: Implement.** One line `scrypt$<n>$<r>$<p>$<salt-hex>$<hash-hex>` (n=2**15, r=8, p=1, 16-byte salt, `maxmem=64 MiB`). Write with `os.open(..., O_CREAT|O_WRONLY|O_TRUNC, 0o600)` to a temp name in the same dir, then `os.replace`. `verify` re-reads the file each call and compares with `hmac.compare_digest`.
- [ ] **Step 4: Run tests** — expected PASS.
- [ ] **Step 5: Commit** `feat(termlock): terminal password file`.

### Task 2: Host-wide failure ledger

**Files:**
- Modify: `src/eyeball/termlock.py`
- Test: `tests/test_termlock.py`

**Interfaces:**
- Produces: `class FailureLedger(path: Path, clock=time.time)` with
  - `record_failure(key: str) -> int` → that key's count after this failure
  - `record_success(key: str) -> None` (resets that key's count)
  - `is_locked_out(key: str) -> bool` (count ≥ `PER_DEVICE_LIMIT`)
  - `clear(key: str) -> None`
  - `globally_blocked() -> bool` (> `GLOBAL_LIMIT` failures within `GLOBAL_WINDOW_SECONDS`)
  - `remaining(key: str) -> int`
  - constants `PER_DEVICE_LIMIT = 5`, `GLOBAL_LIMIT = 20`, `GLOBAL_WINDOW_SECONDS = 3600`
- Key format (built by callers): `f"{server_id}:{device_id}"`.

- [ ] **Step 1: Write failing tests**

```python
def test_five_failures_lock_out(tmp_path):
    led = termlock.FailureLedger(tmp_path / "terminal_failures.json")
    for i in range(4): led.record_failure("s:d")
    assert not led.is_locked_out("s:d") and led.remaining("s:d") == 1
    led.record_failure("s:d")
    assert led.is_locked_out("s:d")

def test_success_resets_and_clear_unlocks(tmp_path):
    led = termlock.FailureLedger(tmp_path / "f.json")
    for _ in range(3): led.record_failure("s:d")
    led.record_success("s:d"); assert led.remaining("s:d") == 5
    for _ in range(5): led.record_failure("s:d")
    led.clear("s:d"); assert not led.is_locked_out("s:d")

def test_global_block_rolls_off_after_an_hour(tmp_path):
    now = [1000.0]
    led = termlock.FailureLedger(tmp_path / "f.json", clock=lambda: now[0])
    for i in range(21): led.record_failure(f"s:d{i}")
    assert led.globally_blocked()
    now[0] += 3601
    assert not led.globally_blocked()

def test_survives_a_new_instance(tmp_path):
    p = tmp_path / "f.json"
    for _ in range(5): termlock.FailureLedger(p).record_failure("s:d")
    assert termlock.FailureLedger(p).is_locked_out("s:d")
    assert p.stat().st_mode & 0o777 == 0o600

def test_concurrent_record_failure_counts_all(tmp_path):
    # 8 processes x 3 failures each on distinct keys -> 24 timestamps kept
    ...  # multiprocessing.Pool over a helper that opens its own FailureLedger
    assert len(json.loads(p.read_text())["failures"]) == 24

def test_corrupt_file_is_treated_as_blocked_not_empty(tmp_path):
    p = tmp_path / "f.json"; p.write_text("{nope")
    assert termlock.FailureLedger(p).globally_blocked()
```

- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** JSON `{"failures": [epoch, ...], "counts": {key: int}}`; every operation takes `fcntl.flock(LOCK_EX)` on a sibling `.lock` file, reads, mutates, writes temp + `os.replace` (0600). Prune failures older than the window on each write. A file that does not parse fails closed (`globally_blocked()` True) and is logged, never overwritten silently by a read.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(termlock): shared failure ledger`.

### Task 3: Unlock book

**Files:**
- Modify: `src/eyeball/termlock.py`
- Test: `tests/test_termlock.py`

**Interfaces:**
- Consumes: `PasswordFile.stamp()`.
- Produces: `class UnlockBook(password: PasswordFile, idle_seconds: float = 600, clock=time.monotonic)` with
  - `issue(device_key: str) -> str` (token; records the current password stamp)
  - `valid(token: str | None, device_key: str) -> bool` (unknown, wrong device, idle-expired, or stamp changed → False and the token is dropped and its closers fired)
  - `touch(token: str) -> None` (resets idle)
  - `revoke(token: str) -> None`, `revoke_device(device_key: str) -> None`, `revoke_all() -> None`
  - `watch(token: str, closer: Callable[[], None]) -> Callable[[], None]` (returns unwatch; closers fire once when the token ends for any reason)
  - `sweep() -> None` (expires idle/stale tokens, fires closers)
  - `IDLE_SECONDS = 600`

- [ ] **Step 1: Write failing tests**: `test_issue_then_valid_for_same_device_only`, `test_idle_expiry_after_600s_but_touch_extends` (fake clock: valid at 599, touch, valid at 1100, invalid at 1201), `test_revoke_only_that_token` (two tokens same device, revoke one, other valid), `test_revoke_device_ends_all_its_tokens`, `test_password_change_revokes_tokens` (`pw.set` again → `valid` False, closer called once), `test_sweep_fires_closers_for_expired`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** with a `threading.Lock`; closers called outside the lock.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(termlock): in-memory unlock book`.

### Task 4: `eyeball terminal-password` and serve wiring

**Files:**
- Modify: `src/eyeball/cli.py` (new subparser beside `init`; `cmd_terminal_password`; startup warning near line 1049; pass lock into `create_app`)
- Modify: `src/eyeball/termlock.py` (`class TerminalLock` bundling the three)
- Modify: `src/eyeball/api.py` (`create_app(..., terminal_lock: termlock.TerminalLock | None = None)`; stored as `app.state.terminal_lock`)
- Test: `tests/test_cli_terminal_password.py`

**Interfaces:**
- Produces: `class TerminalLock(dir: Path, server_id: str)` with attributes `password: PasswordFile`, `ledger: FailureLedger`, `book: UnlockBook`, and `key(device_id: str) -> str`. `TerminalLock.default(server_id) -> TerminalLock` uses `config_dir()`.
- `create_app` builds `TerminalLock.default(config.server_id(eyeball_dir))` when `terminal=True` and none is passed. Tests pass one rooted in `tmp_path`.

- [ ] **Step 1: Write failing tests**
  - `test_sets_password_with_two_matching_prompts` (monkeypatch `getpass.getpass` → `["longenough", "longenough"]`; exit 0; `PasswordFile.verify("longenough")`)
  - `test_mismatch_exits_1_and_writes_nothing`
  - `test_short_password_exits_1_with_message` (stderr contains "at least 8 characters")
  - `test_clear_removes_file` and `test_clear_when_unset_says_so_exits_0`
  - `test_serve_warning_says_whether_password_is_set` — non-loopback bind with `--terminal`: output contains `"terminal password:   not set — remote devices cannot use the terminal"` when unset, `"terminal password:   set"` when set. Use the existing `_serve_args` helper.
- [ ] **Step 2: Run** `uv run pytest tests/test_cli_terminal_password.py -v` — FAIL.
- [ ] **Step 3: Implement.** Help: `"set the password remote devices need to use the terminal"`; `--clear` flag. Honour `XDG_CONFIG_HOME` via `config_dir()`. Existing `test_cli.py` help-reference tests must keep passing.
- [ ] **Step 4: Run** `uv run pytest tests/test_cli_terminal_password.py tests/test_cli.py -v` — PASS.
- [ ] **Step 5: Commit** `feat(cli): eyeball terminal-password`.

### Task 5: Unlock routes and the terminal gate

**Files:**
- Modify: `src/eyeball/errors.py` (`class TerminalLocked(PermissionDenied)` with `reason: str` in `{"locked", "no_password", "locked_out"}`)
- Modify: `src/eyeball/api.py` (handler for `TerminalLocked`; `_unlock_required` dependency; new routes; gate existing routes; config field; websocket binding; sweep task in `lifespan`)
- Modify: `src/eyeball/terminal.py` (`TicketBook.issue(session_id, holder: str | None = None)`; `redeem_full(ticket) -> tuple[str, str | None] | None`; `redeem` keeps its signature)
- Test: `tests/test_terminal_lock_api.py`

**Interfaces:**
- Consumes: `TerminalLock`, `remoteauth.device_of`, `remoteauth.ROLE_KEY`.
- Produces (HTTP):
  - `POST /api/terminal/unlock` body `{"password": str}` → 200 `{"token": str, "expires_in": 600}`; loopback → 200 `{"token": null, "expires_in": null}`. Wrong → 403 `{"detail": "wrong password", "remaining": n}`; locked out → 423 `{"detail": "this device is locked out of the terminal; clear it from another unlocked device or on the host", "locked_out": true}`; global → 429 `{"detail": "too many wrong passwords; try again later"}`; unset → 403 with the Global Constraints message and `"no_password": true`.
  - `POST /api/terminal/lock` → 204 (revokes the header's token).
  - Gated routes, when the unlock is missing/invalid → 403 `{"detail": "the terminal is locked", "locked": true}`.
  - `GET /api/config` adds `"terminal_lock": "none" | "required" | "no_password"` (`none` for loopback).
  - Header constant `api.UNLOCK_HEADER = "X-Eyeball-Terminal-Unlock"`.
  - WebSocket close code `TERMINAL_LOCKED_CODE = 4002` when the ticket's holder token ends; every client input frame calls `book.touch(holder)`.
  - Successful ticket and accepted voice clip call `book.touch(token)`.
  - `_unlock_required` is a no-op for loopback and for apps with `terminal=False`.

- [ ] **Step 1: Write failing tests** (TestClient is non-loopback; reuse `_admit` from `tests/test_devices_api.py` by moving it to `tests/conftest.py` as a fixture helper):
  - `test_loopback_needs_no_unlock` (app with no remote token: create/ticket succeed with no header)
  - `test_remote_ticket_without_unlock_is_locked` (403, `locked: true`)
  - `test_unlock_then_ticket_and_attach_work`
  - `test_voice_requires_unlock` (fake transcriber from `tests/voice_fakes.py`; without header 403 and nothing written to the PTY)
  - `test_create_and_close_session_require_unlock`
  - `test_list_sessions_and_replies_stay_open`
  - `test_wrong_password_counts_down_then_423`
  - `test_global_block_429_even_with_correct_password`
  - `test_no_password_message_is_exact`
  - `test_lock_revokes_only_that_token`
  - `test_token_from_device_a_rejected_for_device_b`
  - `test_revoke_closes_open_socket` (attach, `book.revoke(token)`, socket closes with 4002)
  - `test_config_reports_terminal_lock`
  - `test_tester_still_refused_entirely` (existing `tests/test_tester_access.py` route classification updated for the two new routes)
- [ ] **Step 2: Run** `uv run pytest tests/test_terminal_lock_api.py -v` — FAIL.
- [ ] **Step 3: Implement.** Remote = `remoteauth.ROLE_KEY in request.scope`. Device key = `lock.key(device["id"])` when a device is present, else `lock.key("_remote")`. Lockout check before password check. On verify success: `ledger.record_success`, `book.issue`. On failure: `ledger.record_failure` and a `logger.warning` naming the device; when it reaches the limit, `book.revoke_device` and `pusher.notify("lockout")`. In the socket handler, `book.watch(holder, closer)` where closer schedules `socket.close(code=4002)` on the loop (same pattern as `devices.track`). `lifespan` runs `book.sweep()` every 30 s.
- [ ] **Step 4: Run** `uv run pytest -q` — whole suite PASS.
- [ ] **Step 5: Commit** `feat(api): terminal unlock gate`.

### Task 6: Device-creating actions, lockout clearing, revoke on forget

**Files:**
- Modify: `src/eyeball/api.py` (gate `phone-link`, `allow`, `rotate`; new route; `/api/devices` rows gain `locked_out`)
- Modify: `src/eyeball/devices.py` (`set_on_forget(callback: Callable[[str], None] | None)`, called for every id `_forget` removes)
- Modify: `src/eyeball/push.py` (`_TITLES["lockout"] = "Device locked out at {project}"`)
- Test: `tests/test_terminal_lock_api.py`, `tests/test_devices.py`, `tests/test_push.py`

**Interfaces:**
- Produces: `POST /api/devices/{device_id}/clear-lockout` → 204. Allowed from loopback, or from a remote device holding a valid unlock whose device id ≠ `device_id`. Otherwise 403.

- [ ] **Step 1: Write failing tests:** `test_phone_link_allow_rotate_require_unlock_remotely`, `test_phone_link_works_on_loopback_without_unlock`, `test_forget_and_deny_stay_ungated`, `test_locked_out_device_cannot_use_device_creating_actions` (even with an old valid token, since lockout revoked it), `test_locked_out_device_cannot_clear_itself`, `test_other_unlocked_device_clears_lockout`, `test_forget_revokes_that_devices_unlocks`, `test_rotate_revokes_forgotten_devices_unlocks`, `test_device_list_shows_locked_out`, `test_lockout_push_title`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** In `create_app`, `devices.set_on_forget(lambda id: lock.book.revoke_device(lock.key(id)))` when both exist.
- [ ] **Step 4: Run** `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(api): gate device-creating actions on the terminal unlock`.

### Task 7: Web — lock state, Terminal window prompt, voice

**Files:**
- Create: `web/src/lib/terminalLock.ts`, `web/src/components/UnlockPrompt.tsx`
- Modify: `web/src/lib/terminal.ts`, `web/src/lib/voice.ts`, `web/src/components/TerminalPanel.tsx`
- Test: `web/src/lib/terminalLock.test.ts`, `web/src/components/TerminalPanel.test.tsx`, `web/src/components/UnlockPrompt.test.tsx`

**Interfaces:**
- Consumes: `/api/config.terminal_lock`, unlock/lock routes, `UNLOCK_HEADER`, close code 4002, 403 `locked: true`.
- Produces (`terminalLock.ts`):
  - `unlockHeaders(): Record<string, string>` (empty when no token)
  - `unlock(password: string): Promise<void>` (throws `UnlockError` with `kind: 'wrong' | 'locked_out' | 'blocked' | 'no_password'` and `remaining?: number`)
  - `lock(): void` (drops token, best-effort POST `/api/terminal/lock`)
  - `isLockedResponse(body: unknown): boolean`
  - `subscribe(fn: () => void): () => void`, `hasToken(): boolean`
  - `installHiddenLock(doc: Document = document, graceMs = 30_000): () => void`
- `UnlockPrompt` props: `{ onUnlocked: () => void }`; renders password field, Unlock button, the error copy, and for `no_password` the exact Global Constraints message.

- [ ] **Step 1: Write failing tests:** token never in `localStorage`/`sessionStorage`/`document.cookie`; `installHiddenLock` drops after 30 s hidden but not if visible again at 29 s; `unlock` maps 403/423/429 to kinds; TerminalPanel with `terminal_lock: "required"` and no token shows the prompt instead of opening a socket; close 4002 shows "Locked" with the prompt (not Reattach, not ended); `terminal_lock: "none"` behaves as today (existing tests unchanged); VoiceButton on a `locked` 403 shows the prompt and keeps the transcript.
- [ ] **Step 2: Run** `cd web && npm test` — FAIL.
- [ ] **Step 3: Implement**; spread `unlockHeaders()` into `openSession`, `closeSession`, `ticketFor` and `sendVoice`.
- [ ] **Step 4: Run** `cd web && npm test` — PASS.
- [ ] **Step 5: Commit** `feat(web): terminal unlock prompt`.

### Task 8: Web — Devices panel and Connect phone

**Files:**
- Modify: `web/src/lib/api.ts` (phone-link, allow, rotate send `unlockHeaders()`; `clearLockout(id)`), `web/src/components/DevicesPanel.tsx`, `web/src/components/ConnectPhone.tsx`
- Test: `web/src/components/DevicesPanel.test.tsx`, `web/src/components/ConnectPhone.test.tsx`

- [ ] **Step 1: Write failing tests:** a `locked` 403 on Allow/Rotate/Connect shows `UnlockPrompt` and retries the action once after `onUnlocked`; a `locked_out` device row shows "Locked out" and a **Clear lockout** button that calls `clearLockout`; loopback shows no prompt.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** `cd web && npm test` — PASS.
- [ ] **Step 5: Commit** `feat(web): unlock before device-creating actions`.

### Task 9: Mobile — lock logic, biometrics, remember

**Files:**
- Modify: `mobile/package.json`, `mobile/app.json` (add `expo-local-authentication` plugin with `faceIDPermission: "Allow $(PRODUCT_NAME) to use Face ID to unlock the terminal."`)
- Create: `mobile/src/terminalLock.ts`, `mobile/src/TerminalLockContext.tsx`
- Modify: `mobile/src/api.ts` (`sendVoiceClip`, allow, `rotateToken` accept `unlock?: string` and send it as `X-Eyeball-Terminal-Unlock`; add `unlockTerminal(conn, password)`, `lockTerminal(conn, token)`; map 403 `locked: true` to `ApiError('locked', ...)`)
- Modify: `mobile/app/_layout.tsx` (mount provider)
- Test: `mobile/src/terminalLock.test.ts`, `mobile/src/api.test.ts`

**Interfaces:**
- Produces (`terminalLock.ts`, pure, deps injected for tests):
  - `type LockDeps = { authenticate(): Promise<boolean>; hasScreenLock(): Promise<boolean>; secure: { get(k): Promise<string|null>; set(k, v): Promise<void>; del(k): Promise<void> }; unlockServer(conn, password): Promise<string>; lockServer(conn, token): Promise<void> }`
  - `class TerminalLockState(deps: LockDeps)` with `tokenFor(conn): string | undefined`, `unlockHost(host: string, conns: Connection[], password: string | null, remember: boolean): Promise<UnlockResult>` (biometric first; `password` null → read remembered; sends to every conn on that host; on 'wrong' with a remembered password, deletes it), `onAppState(state: AppStateStatus): void` (on `background`, not while prompting: drop tokens and typed password, `lockServer` each best effort), `forgetRemembered(host): Promise<void>`, `isPrompting(): boolean`
  - `rememberKey(host: string): string` (SecureStore-safe: `terminalpw_` + host with non `[A-Za-z0-9._-]` replaced by `_`)
- `TerminalLockContext` exposes `useTerminalLock()` → `{ state, unlockHost, needsUnlock(conn) }`.

- [ ] **Step 1: Write failing tests:**
  - `drops every token and typed password on background`
  - `ignores background while prompting` (state `background` arrives while `authenticate` is pending → tokens kept)
  - `ignores inactive`
  - `refuses without a screen lock` (`hasScreenLock` false → result `'no_screen_lock'`, `unlockServer` never called)
  - `biometric failure never sends the password`
  - `remember stores under rememberKey with requireAuthentication` and `unticking deletes`
  - `one unlock covers all conns on the host` (two conns same host, one other host → two `unlockServer` calls)
  - `rejected remembered password is deleted`
  - api: `sendVoiceClip sends the unlock header`; `locked 403 becomes ApiError locked`.
- [ ] **Step 2: Run** `cd mobile && npm test` — FAIL.
- [ ] **Step 3: Implement**; real deps: `LocalAuthentication.authenticateAsync({ promptMessage: 'Unlock the terminal' })`, `LocalAuthentication.getEnrolledLevelAsync() !== SecurityLevel.NONE` for `hasScreenLock`, `SecureStore.setItemAsync(key, v, { requireAuthentication: true })`.
- [ ] **Step 4: Run** `cd mobile && npm test` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): terminal lock state with biometrics`.

### Task 10: Mobile — unlock UI on the voice card and Devices screen

**Files:**
- Create: `mobile/src/UnlockSheet.tsx`
- Modify: `mobile/src/ClaudeVoiceCard.tsx`, `mobile/app/devices.tsx`, `mobile/src/useVoiceMessage.ts` (pass unlock token; on `locked` keep the recording and open the sheet)

- [ ] **Step 1: Write failing tests** (pure helpers only, per the app's existing test style): `voiceCardLabel(locked: boolean)` → `"🔒 Unlock to talk"` when locked; `unlockErrorText(result)` maps `wrong` → `"Wrong password. n tries left."`, `locked_out`, `blocked`, `no_password` (exact Global Constraints text), `no_screen_lock` → `"Set a screen lock on this phone to unlock the terminal."`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** `UnlockSheet` per the spec sketch: "Unlock with fingerprint" button first; password field enabled only after biometric success; "Remember on this phone" checkbox; Unlock button. A remembered password skips the field (biometric → auto-send). Allow/Rotate on the Devices screen open the sheet on `locked` and retry once.
- [ ] **Step 4: Run** `cd mobile && npm test && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): unlock sheet for voice and devices`.

### Task 11: Docs, FILETREE, eyeball checks

**Files:**
- Modify: `docs/terminal.md`, `docs/remote-access.md` ("With the terminal on", "Approving devices"), `docs/security.md`, `docs/mobile-app.md`, `README.md`, `FILETREE.md` (via `/filetree:update`)

- [ ] **Step 1:** Document `eyeball terminal-password`, what is gated and not, limits, the phone flow, and that a new EAS build is required. No private-app examples.
- [ ] **Step 2:** Run `uv run pytest -q && (cd web && npm test) && (cd mobile && npm test)` — all PASS.
- [ ] **Step 3:** File eyeball tasks (via the eyeball skill) for: browser lock prompt and Locked state after idle; Connect phone / Allow / Rotate prompting remotely; phone biometric unlock + remember; phone relock on background and *not* after the Face ID prompt; voice blocked while locked; lockout + clear from another device.
- [ ] **Step 4: Commit** `docs: terminal lock`.
