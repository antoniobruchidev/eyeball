# Devices, Task Sharing and Room Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remote devices wait for the owner's approval and can be forgotten or have their token rotated from the dashboard and the owner's phone; testers see only shared tasks; owner and testers talk in a per-repo room with text and voice notes.

**Architecture:** Two shared objects, built once in `eyeball serve` and handed to both the dashboard and preview apps: a `Keyring` (the three tokens, replaceable while running) and a `DeviceGate` (sqlite-backed device records plus an in-memory registry of each device's open streams, so Forget and Rotate can close them). `RemoteAuthMiddleware` consults both on every remote request and puts the device on the ASGI scope. Sharing is a `shared_at` column honoured by one visibility predicate on every task path a restricted role can reach. The room is sqlite rows plus `.eyeball/room/*.m4a` files behind owner/tester/probe routes, announced on the existing SSE stream.

**Tech Stack:** Python 3 / FastAPI / raw ASGI / sqlite (server); React + Vite + vitest (web, `web/`); Expo SDK (read `mobile/package.json`) + expo-router + expo-audio + expo-secure-store + jest (app, `mobile/`).

**Spec:** `docs/superpowers/specs/2026-10-17-devices-sharing-room-design.md`

## Global Constraints

- Build order is Part 1 (Tasks 1–7), Part 2 (Tasks 8–9), Part 3 (Tasks 10–12).
- Loopback (`127.0.0.1`, `::1`) is the owner, is never asked for approval and never mints a device.
- No device is ever allowed automatically except through a valid one-time pairing code from the dashboard's QR link (valid 10 minutes, single use).
- The owner token is never filtered by sharing; tester **and** probe tokens are.
- Push titles are exactly `"Device waiting at {project}"` (kind `device`) and `"Message from {project}"` (kind `message`), with no body, `data = {server, kind}`, sent only while the Buzz switch is on. Secret messages never reach a push, a preview line or the inbox.
- Room limits: text 1–4,000 characters after trimming; voice notes at most 120,000 ms and at most 4 MiB, stored as AAC in MP4 (`.m4a`), served as `audio/mp4`.
- A returning known device is announced after **600 s** of silence.
- Every new route is classified in `tests/test_tester_access.py` (`TESTER_ALLOWED` or `TESTER_REFUSED`); the allowlist in `remoteauth._TESTER_API` is the only way a restricted role reaches a route.
- Credentials are compared as bytes with `secrets.compare_digest`; device secrets are stored only as SHA-256 hex hashes.
- Secret files are written 0600 from the first byte (`os.open(..., 0o600)`), as `load_or_create_token` does.
- Library default is no device gating (`devices=None`), so the existing test suite keeps working; `eyeball serve` always builds and passes a `DeviceGate` whenever a remote token exists, pinned by a CLI test.
- Never stage `.claude/settings.json`; never `git stash`; never call the dashboard's verdict, service, env or screening endpoints from a shell.
- Mobile: follow `mobile/AGENTS.md` (versioned Expo docs, `npx expo install`, run `npx tsc --noEmit` and `npx expo lint`). No new native modules: everything here must ship over the air with `eas update` on the 0.3.0 build.
- Copy is plain English, sentence case.

## Review Focus

1. A token holder hammering the server with fresh cookie-less requests must not create unbounded pending devices: at most **20 pending devices per token kind**; past that, no new mint, refuse with `device_pending` and no secret. (Task 2 test `test_pending_cap`.)
2. A forgotten or rotated device's already-open `/api/events` stream or terminal websocket must end within one poll tick, not keep streaming. (Task 3 tests `test_forget_ends_open_sse`, `test_forget_closes_websocket`.)
3. An unshared task asked for by id (preview, verdict, screening shot) by a tester answers 404 exactly like a missing task, and the SSE `tasks` fingerprint for a tester does not move when an unshared task changes. (Task 8 tests.)
4. A tester deleting someone else's room message gets 403; an owner can delete any; a deleted secret voice note's file is gone from disk. (Task 10 tests.)
5. A browser that can't record `audio/mp4` (Firefox) shows the record button disabled with a hint instead of sending audio the iPhone can't play. (Task 11 test.)

---

## Part 1 — Devices, rotate, kick

### Task 1: Keyring with live rotation

**Files:**
- Modify: `src/eyeball/remoteauth.py`
- Modify: `src/eyeball/api.py` (`create_app` params), `src/eyeball/preview_app.py` (`create_preview_app` params)
- Test: `tests/test_keyring.py`, keep `tests/test_remoteauth.py` green

**Interfaces:**
- Produces:
  - `remoteauth.Keyring(eyeball_dir: Path | None, owner: str, tester: str | None = None, probe: str | None = None)`
  - `Keyring.role_for(supplied: bytes) -> str | None` (owner wins; same rules as today's `_role_for`)
  - `Keyring.token(kind: str) -> str | None`
  - `Keyring.enabled(kind: str) -> bool`
  - `Keyring.rotate(kind: str) -> str` — mints `secrets.token_urlsafe(32)`, writes `remote_token` / `tester_token` / `probe_token` 0600 (O_TRUNC), swaps it in, returns it. `ValueError` if the kind is not enabled or `eyeball_dir` is None.
  - `TOKEN_FILES = {OWNER: "remote_token", TESTER: TESTER_TOKEN_FILE, PROBE: PROBE_TOKEN_FILE}`
  - `RemoteAuthMiddleware(app, token=None, tester_token=None, probe_token=None, keyring: Keyring | None = None, devices=None, may_mint: bool = True)` — builds a Keyring from the three strings when `keyring` is None (same validation errors as today). `devices`/`may_mint` are accepted and stored but unused until Task 3.
  - `create_app(..., keyring: Keyring | None = None, devices=None)` and `create_preview_app(..., keyring=None, devices=None)`; when `keyring` is None and `remote_token` is set, each builds `Keyring(eyeball_dir, remote_token, tester_token, probe_token)`. `app.state.keyring` holds it (None on loopback-only).

- [ ] **Step 1: Write failing tests** in `tests/test_keyring.py`:
  - `test_role_for_owner_wins` — Keyring with distinct tokens maps each token's bytes to its role, unknown → None, `b""` → None.
  - `test_rotate_writes_file_0600_and_swaps` — after `rotate("tester")` the file holds the new token, mode is `0o600`, `role_for(old)` is None, `role_for(new) == "tester"`.
  - `test_rotate_disabled_kind_raises` — no probe token → `rotate("probe")` raises `ValueError`.
  - `test_middleware_follows_rotation` — `TestClient` against `create_app(d, remote_token="a"*8, tester_token="b"*8)`: login with tester token gets a cookie that works; after `app.state.keyring.rotate("tester")` the same cookie gets 401 on `GET /api/tasks`.
- [ ] **Step 2:** `pytest tests/test_keyring.py -v` → FAIL (`Keyring` undefined).
- [ ] **Step 3:** Implement. The middleware reads tokens through the keyring on every request (no cached bytes outside it); `_login` sets the cookie to `keyring.token(role)`.
- [ ] **Step 4:** `pytest tests/test_keyring.py tests/test_remoteauth.py tests/test_tester_access.py tests/test_preview_app.py -q` → all pass.
- [ ] **Step 5:** Commit `feat(auth): tokens live in a keyring that can rotate while serving`.

### Task 2: Device records and the gate's decisions

**Files:**
- Create: `src/eyeball/devices.py`
- Modify: `src/eyeball/store.py` (schema v9: `devices` table; `push_tokens.device_id TEXT NULL`)
- Test: `tests/test_devices.py`, `tests/test_migration.py` (v8→v9 case)

**Interfaces:**
- Consumes: `store.connect`, `config.db_path`.
- Produces (all in `devices.py`):
  - States `PENDING = "pending"`, `ALLOWED = "allowed"`, `DENIED = "denied"`; `PENDING_CAP = 20`; `RETURN_AFTER_SECONDS = 600`; `PAIR_TTL_SECONDS = 600`; `SEEN_WRITE_SECONDS = 60`.
  - `@dataclass Decision: state: str; device: dict | None; new_secret: str | None` — `state` is one of the three or `"capped"`.
  - `class DeviceGate(db_path: Path, clock=time.time, on_waiting=None)` — `on_waiting(device)` is called once when a device is minted (Task 4 wires the buzz).
  - `gate.check(kind: str, secret: bytes, user_agent: str, ip: str, pair: bytes = b"", may_mint: bool = True) -> Decision`:
    - known secret (hash match) **and** same kind → its state; refreshes `last_seen`/`last_ip` at most every 60 s; if the previous `last_seen` is ≥ 600 s old and state is allowed, appends a return announcement.
    - otherwise (no secret, unknown secret, or a known secret for a different kind) and `may_mint` → mint: if `pair` matches a live code and `kind == "owner"`, state allowed, name from the hint, code consumed; else pending, unless that kind already has 20 pending → `Decision("capped", None, None)`.
    - not `may_mint` → `Decision("denied", None, None)` without writing.
  - `gate.list() -> list[dict]` — each `{id, name, kind, state, user_agent, first_ip, last_ip, created_at, last_seen}`, newest first; never the hash.
  - `gate.returns(since: float) -> list[dict]` — `{device_id, name, kind, at}`, in-memory, newest 20.
  - `gate.allow(device_id: str, name: str) -> dict`, `gate.deny(device_id: str) -> dict` — `KeyError` for unknown id; `ValueError` for a blank name (trimmed, ≤ 60 chars).
  - `gate.forget(device_id: str) -> None`, `gate.forget_kind(kind: str) -> int` — delete rows, delete `push_tokens` rows with that `device_id`, and call `close_streams` (Task 3) for each.
  - `gate.mint_pairing() -> str` — `secrets.token_urlsafe(16)`, held in memory with expiry.
  - `gate.fingerprint() -> str` — changes whenever the device list or the returns change (for SSE).
  - `default_name(user_agent: str, hint: str = "") -> str` — the hint if given, else browser + platform from the UA ("iPhone Safari", "Android Chrome", "Mac Firefox", …), else `"Unknown device"`.
- Device ids are `secrets.token_hex(8)`; secrets are `secrets.token_urlsafe(32)`, stored as `sha256(secret).hexdigest()`.

- [ ] **Step 1: Write failing tests** in `tests/test_devices.py` (fake `clock`):
  - `test_new_secretless_request_mints_pending` — returns state pending, a `new_secret`, a device whose `name == default_name(ua)`; `on_waiting` called once.
  - `test_known_secret_returns_its_state` — mint, `allow`, then `check` with the secret → allowed, `new_secret is None`.
  - `test_other_kind_is_a_new_device` — allowed tester secret presented with kind owner → new pending device.
  - `test_denied_stays_denied` and `test_forget_lets_it_ask_again`.
  - `test_pending_cap` — 20 mints for tester, 21st → `"capped"`, no row added; owner kind still mints.
  - `test_pairing_allows_owner_once` — code works once for owner; second use → pending; tester kind with a code → pending; code after 600 s → pending.
  - `test_no_mint_mode_never_writes` — `may_mint=False` with unknown secret → denied and `list()` empty.
  - `test_return_announced_after_600s` — allowed device seen at t=0, checked at t=599 → no return; at t=1200 → one return.
  - `test_forget_drops_push_tokens` — push token row with that `device_id` gone after `forget`.
  - `test_list_never_exposes_hash`.
  - `test_default_name` cases for an iPhone Safari UA, Android Chrome UA, empty UA.
  - In `tests/test_migration.py`: a v8 database migrates to v9 with `devices` present and `push_tokens.device_id` added, existing tokens kept.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement (migration `if version < 9`, `_SCHEMA_VERSION = 9`).
- [ ] **Step 4:** `pytest tests/test_devices.py tests/test_migration.py tests/test_store_schema.py -q` → pass.
- [ ] **Step 5:** Commit `feat(devices): device records, approval states and pairing codes`.

### Task 3: The middleware enforces devices and can kick

**Files:**
- Modify: `src/eyeball/remoteauth.py`, `src/eyeball/devices.py` (stream registry), `src/eyeball/cli.py` (build and pass Keyring + DeviceGate), `src/eyeball/api.py`, `src/eyeball/preview_app.py`
- Test: `tests/test_device_gate_http.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 `Keyring`, Task 2 `DeviceGate.check`.
- Produces:
  - Cookie `DEVICE_COOKIE = "eyeball_device"`; headers `PAIR_HEADER = b"x-eyeball-pair"`, `NAME_HEADER = b"x-eyeball-device-name"`, response header `DEVICE_HEADER = b"x-eyeball-device"` (carries a newly minted secret).
  - `DEVICE_KEY = "eyeball_device"` scope key: the device dict for remote requests; absent for loopback. `remoteauth.device_of(scope) -> dict | None`.
  - `DeviceGate.track(device_id: str, closer: Callable[[], None]) -> Callable[[], None]` (returns an untrack function) and `DeviceGate.close_streams(device_id: str) -> None`.
  - Refusal bodies (JSON, `content-type: application/json`): `{"detail": "device_pending"}` (403) and `{"detail": "device_denied"}` (403).
- Behaviour, after the role is known and before `tester_may`:
  - `devices is None` → today's behaviour exactly.
  - Gate called with role, `eyeball_device` cookie bytes, `user-agent`, client ip, `x-eyeball-pair`, `may_mint`; the name hint comes from `x-eyeball-device-name`.
  - `new_secret` → response carries `set-cookie: eyeball_device=<secret>; HttpOnly; SameSite=Lax; Path=/; Max-Age=31536000` (plus `; Secure` when `scope["scheme"] == "https"`) **and** `x-eyeball-device: <secret>`.
  - allowed → scope gets the device; the request proceeds.
  - pending/capped → `/api/*` and websockets: JSON `device_pending` (websocket: close 1008); any other GET: 200 HTML waiting page, `<meta http-equiv="refresh" content="5">`, text "Waiting for the owner to let this device in." and the device name.
  - denied → `/api/*`: JSON `device_denied`; pages: 403 plain "This device is not allowed."; websocket close 1008.
  - Streams: for an allowed device, wrap `receive` so that after `close_streams` it yields `{"type": "http.disconnect"}` (http) or `{"type": "websocket.disconnect", "code": 4001}` (websocket), and for websockets also send `{"type": "websocket.close", "code": 4001}`; register via `track` for the life of the call and untrack in `finally`.
  - Preview app: `may_mint=False`, same gate and keyring.
  - `cmd_serve`: when `remote_token` is set, build one `Keyring` and one `DeviceGate(config.db_path(eyeball_dir))`, pass both to both apps.

- [ ] **Step 1: Write failing tests** in `tests/test_device_gate_http.py` (`TestClient` with default non-loopback client, `create_app(d, remote_token=..., tester_token=..., devices=gate)`):
  - `test_first_request_waits_and_gets_secret` — with token cookie only, `GET /api/tasks` → 403 `device_pending`, response has `x-eyeball-device` and a `set-cookie` for `eyeball_device`.
  - `test_browser_page_shows_waiting` — `GET /` → 200, body contains "Waiting for the owner".
  - `test_allowed_device_gets_in` — allow via the gate, retry with both cookies → 200.
  - `test_denied_device_refused` — 403 `device_denied`.
  - `test_loopback_never_minted` — `TestClient(..., client=("127.0.0.1", 1))` → 200 and `gate.list() == []`.
  - `test_no_token_never_minted` — no cookie → 401/303 and `gate.list() == []`.
  - `test_pair_header_allows_owner_phone` — `x-eyeball-pair` with a fresh `gate.mint_pairing()` and owner token → 200 on first request; name equals the `x-eyeball-device-name` value.
  - `test_preview_app_never_mints` — preview app with same gate: unknown device → 403 and no row.
  - `test_forget_ends_open_sse` — open `/api/events` stream as an allowed device (poll interval patched small), `gate.forget(id)`, assert the stream iterator ends within 2 s.
  - `test_forget_closes_websocket` — terminal websocket as an allowed owner device (use the existing terminal test fakes) receives close code 4001 after `forget`.
  - `test_secure_flag_on_https` — `base_url="https://testserver"` → set-cookie contains `Secure`.
  - `tests/test_cli.py::test_serve_passes_device_gate` — patch `api.create_app`/`preview_app.create_preview_app` and assert both receive the same non-None `devices` and `keyring` when host is `0.0.0.0`, and `devices is None` on loopback.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` (full suite) → all pass.
- [ ] **Step 5:** Commit `feat(auth): remote devices wait for approval; forgotten ones are cut off`.

### Task 4: Device, rotate and pairing routes; buzz; SSE; README

**Files:**
- Modify: `src/eyeball/api.py`, `src/eyeball/push.py`, `src/eyeball/store.py` (`add_push_token(conn, token, device_id=None)`), `README.md`
- Test: `tests/test_devices_api.py`, `tests/test_tester_access.py`, `tests/test_push.py`, `tests/test_api_phone_link.py`, `tests/test_events.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces (owner only; all in `TESTER_REFUSED`):
  - `GET /api/devices` → `{"devices": [...gate.list()], "returns": [...gate.returns(now - 600)], "tokens": {"owner": true, "tester": bool, "probe": bool}}`; 404 `{"detail": "no remote access"}` when the server has no gate.
  - `POST /api/devices/{device_id}/allow` body `{"name": str}` → the device; 404 unknown; 400 blank name.
  - `POST /api/devices/{device_id}/deny` → the device.
  - `DELETE /api/devices/{device_id}` → 204.
  - `POST /api/tokens/{kind}/rotate` → `{"kind": kind, "token": new}`; 409 `{"detail": "that token is not on"}` when disabled; 400 for an unknown kind. Calls `keyring.rotate(kind)` then `gate.forget_kind(kind)`.
  - `GET /api/phone-link` link gains `&pair=<gate.mint_pairing()>` when a gate exists.
  - `POST /api/push/tokens` stores `device_id` from `device_of(scope)`.
  - `push._TITLES` gains `"device": "Device waiting at {project}"` and `"message": "Message from {project}"`.
  - `create_app` wires `gate.on_waiting` to `buzz("device")` (Buzz switch respected, best-effort).
  - SSE: `_event_stream` takes `devices_snapshot=None` and emits `event: devices` when it moves; the route passes `gate.fingerprint` only for the owner role.
- README: a "Who's at the door" section: approval, Devices panel, Forget, Rotate, the QR auto-approval, that a tunnel forwarding from localhost counts as loopback (the owner) and is never asked.

- [ ] **Step 1: Write failing tests**:
  - `test_devices_api.py`: list shows a pending device after a remote request; allow/deny/forget change the list; rotate returns a new token that logs in and the old cookie gets 401; rotate removes that kind's devices; rotate on a disabled kind → 409; tester device gets 403 on every one of these routes.
  - `test_phone_link_carries_pair_code` in `test_api_phone_link.py`, and the code from it approves an owner device on first use.
  - `test_push.py`: titles for `device` and `message`.
  - `test_events.py`: `devices` event emitted when the snapshot changes; not passed for a tester.
  - `test_tester_access.py`: every new route classified.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** Commit `feat(devices): manage devices and rotate tokens from the dashboard`.

### Task 5: Dashboard — prompts, Devices window, returns, rotate

**Files:**
- Create: `web/src/components/DevicePrompts.tsx`, `web/src/components/DevicesPanel.tsx`, `web/src/lib/devices.ts`
- Modify: `web/src/App.tsx`, `web/src/lib/api.ts`, `web/src/lib/windows.ts` (`PanelId` gains `'devices'`, title `"Devices"`, base size `{ w: 760, h: 420 }`), `web/src/types.ts`, `web/src/styles.css`
- Test: `web/src/components/DevicePrompts.test.tsx`, `web/src/components/DevicesPanel.test.tsx`, `web/src/lib/devices.test.ts`

**Interfaces:**
- Consumes: Task 4 routes and the `devices` SSE event.
- Produces: `api.listDevices()`, `api.allowDevice(id, name)`, `api.denyDevice(id)`, `api.forgetDevice(id)`, `api.rotateToken(kind)`; `devices.waiting(list)`, `devices.newReturns(prev, next)`.
- Behaviour (owner only; hidden for testers; hidden entirely when `GET /api/devices` is 404):
  - Each pending device gets a prompt pinned top-right until answered: `A new device wants in with the **{kind}** token: {name}, from {last_ip}, {relative time}.` with a name field prefilled with the device name, **Allow** and **Deny**.
  - A return shows a passing notice through the existing `FlashToast`: `{name} connected ({kind})`.
  - Devices window, opened from the dock: table of name, token kind, state, last seen, first IP, last IP; **Forget** on each; one **Rotate {kind} token** button per enabled kind. Rotate confirms with `Rotate the {kind} token? Everyone using it is signed out and its devices are forgotten.`; on success shows the new token and `{origin}/login?token={token}` with Copy. For `owner` the confirm adds `Your phone will need the Connect phone QR code again.` and the success view offers **Connect phone**.
  - Lists refetch on each `devices` SSE event.
- [ ] **Step 1: Write failing tests**: prompt renders the sentence and calls `allowDevice` with the edited name / `denyDevice`; panel lists rows, Forget calls the API, Rotate shows the confirm text above and then the new token; nothing renders for a tester or when listing 404s; `newReturns` reports only unseen returns.
- [ ] **Step 2:** `cd web && npx vitest run` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `cd web && npx vitest run && npx tsc -b && npm run build` → pass.
- [ ] **Step 5:** Commit `feat(web): approve, forget and rotate from the dashboard`.

### Task 6: App — device key, waiting state, QR pairing

**Files:**
- Modify: `mobile/src/servers.ts` (`Server.device: string | null`), `mobile/src/api.ts`, `mobile/src/serverStatus.ts`, `mobile/src/ServersContext.tsx`, `mobile/src/ServerTabs.tsx`, `mobile/src/connectLink.ts`, `mobile/app/connect.tsx`, `mobile/app/queue.tsx`
- Test: `mobile/src/api.test.ts`, `mobile/src/servers.test.ts`, `mobile/src/serverStatus.test.ts`, `mobile/src/connectLink.test.ts`

**Interfaces:**
- Consumes: Task 3 cookie/header/refusals, Task 4 `pair` in the link.
- Produces:
  - `Connection` gains optional `device?: string` (the secret), persisted with the server entry; `apiHeaders` sends `cookie: eyeball_remote=<token>; eyeball_device=<device>` when present.
  - Every `send` reads `x-eyeball-device` from the response and reports it through an `onDevice(secret)` callback set by `ServersContext`, which saves it into that server's entry (SecureStore).
  - `ApiErrorKind` gains `'pending'` and `'denied'` (from 403 JSON `device_pending` / `device_denied`).
  - `ServerStatus` gains `'waiting'` and `'denied'`; tabs show `Waiting for approval` / `Not allowed` and no badge.
  - `parseConnectLink` returns `pair?: string`; `connect.tsx` sends `x-eyeball-pair` and `x-eyeball-device-name: Constants.deviceName ?? (Platform.OS === 'ios' ? 'iPhone' : 'Android phone')` on its live `/api/config` fetch, and saves the minted device secret before adding the server.
  - The queue screen of a waiting server shows `Waiting for the owner to let this phone in.`; denied shows `This phone is not allowed on {project}.`
- [ ] **Step 1: Write failing tests**: cookie header carries the device; `x-eyeball-device` triggers `onDevice`; 403 `device_pending` → `ApiError('pending')`; `summarize` maps pending/denied failures to the new statuses; `parseConnectLink` keeps `pair`; a stored server without `device` loads as `null`.
- [ ] **Step 2:** `cd mobile && npx jest` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `cd mobile && npx jest && npx tsc --noEmit && npx expo lint` → pass.
- [ ] **Step 5:** Commit `feat(mobile): phones carry a device key and wait for approval`.

### Task 7: App — approve and manage devices from the owner's phone

**Files:**
- Create: `mobile/app/devices.tsx`, `mobile/src/devices.ts`
- Modify: `mobile/src/api.ts`, `mobile/src/push.ts` (`routeForNotification`), `mobile/app/_layout.tsx` (screen title `Devices`), `mobile/app/queue.tsx` (owner banner)
- Test: `mobile/src/devices.test.ts`, `mobile/src/push.test.ts`, `mobile/src/api.test.ts`

**Interfaces:**
- Consumes: Task 4 routes; Task 6 statuses.
- Produces: `api.listDevices`, `allowDevice`, `denyDevice`, `forgetDevice`, `rotateToken` (same shapes as web); `devices.waitingCount(list)`.
- Behaviour (owner role servers only):
  - Queue screen shows a banner `{n} device(s) waiting` when `GET /api/devices` (polled with the existing 5 s poll) lists pending ones; tapping opens `/devices?server=<id>`.
  - Devices screen: waiting devices first with the same prompt text, an editable name, **Allow** / **Deny**; then the list with **Forget**; then **Rotate {kind} token** per enabled kind with the same confirm copy as the web. Rotating the owner token forgets every owner device, this phone included, so the phone must not lock itself out. Sequence: fetch `GET /api/phone-link` and keep its `pair` code → `POST /api/tokens/owner/rotate` → save the returned token and clear this server's stored device secret → the next request carries the new token and `x-eyeball-pair`, which re-approves this phone as a new owner device.
  - `routeForNotification`: kind `device` → `/devices?server=<id>`; unknown server → `/inbox` as today; kind `message` → `/room?server=<id>` (screen arrives in Task 12; until then this route is unreachable because no message pushes exist).
- [ ] **Step 1: Write failing tests**: `routeForNotification` for `device` and `message`; `waitingCount`; the rotate-owner sequence calls phone-link, then rotate, then saves the new token (mock api).
- [ ] **Step 2:** `npx jest` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npx jest && npx tsc --noEmit && npx expo lint` → pass.
- [ ] **Step 5:** Commit `feat(mobile): approve, forget and rotate from the owner's phone`.

## Part 2 — Sharing tasks with testers

### Task 8: Server — shared tasks only for restricted roles

**Files:**
- Modify: `src/eyeball/store.py` (v10: `tasks.shared_at TEXT NULL`), `src/eyeball/api.py`, `README.md`
- Test: `tests/test_sharing.py`, `tests/test_migration.py`, `tests/test_tester_access.py`

**Interfaces:**
- Produces:
  - `store.set_shared(conn, ids: list[int], shared: bool) -> int` (rows changed; unknown ids ignored).
  - `list_tasks(..., shared_only: bool = False)`, `change_token(conn, include_probes=True, shared_only=False)`, `store.hidden_ids(conn, ids, *, include_probes: bool, shared_only: bool) -> set[int]` (replaces direct `probe_ids` use in `restricted_batch`).
  - Task dicts gain `"shared": bool`.
  - In `api.py`, one helper `visibility(request) -> dict(include_probes=..., shared_only=...)` with `shared_only = role in RESTRICTED`, used by `GET /api/tasks`, preview, verdict, `/api/events` tasks fingerprint, screener batch views, screening shots and `/api/screener`. A hidden id answers exactly as a missing one (404 with the same detail).
  - `POST /api/tasks/share` body `{"ids": [int], "shared": bool}` → `{"changed": n}`; owner only (`TESTER_REFUSED`); 400 on empty `ids` or more than 1,000.
  - Migration v10 adds the column with existing rows NULL (unshared).
  - `reopen_task`, `update_task` and new preview versions leave `shared_at` untouched.
- README: a short "Sharing with testers" paragraph.
- [ ] **Step 1: Write failing tests** in `tests/test_sharing.py`: tester sees only shared tasks in `GET /api/tasks`; owner sees all; probe token filtered too; tester preview/verdict on unshared id → 404 with the missing-task detail; tester SSE token unchanged when an unshared task is created (use `change_token` directly: equal before/after for `shared_only=True`); reopen keeps shared; share route by tester → 403; screener batch view hides unshared ids for tester. Migration test v9→v10.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** Commit `feat(sharing): testers see only the tasks the owner shared`.

### Task 9: Dashboard — Share buttons at three levels

**Files:**
- Create: `web/src/components/ShareButton.tsx`, `web/src/lib/sharing.ts`
- Modify: `web/src/App.tsx` (role level beside the role picker), `web/src/components/QueueRail.tsx` (page group header), `web/src/components/CheckPane.tsx` (single task), `web/src/lib/api.ts`, `web/src/types.ts`
- Test: `web/src/lib/sharing.test.ts`, `web/src/components/ShareButton.test.tsx`, `web/src/components/QueueRail.test.tsx`

**Interfaces:**
- Produces: `sharing.shareState(tasks: Task[]) -> 'all' | 'some' | 'none'`; `ShareButton({ tasks, onDone })` calls `api.shareTasks(ids, shared)`: label `Share` when none/some (shares all), `Unshare` when all; an `aria-label` naming the scope (`Share role admin with testers`, `Share page /cart with testers`, `Share task #12 with testers`); shows a small `some shared` marker for `'some'`.
- Placement (owner only, never for testers): role level only when a role is picked, covering exactly the tasks the queue shows for that pick (role-less included); each page group header in `QueueRail`; the task's `CheckPane` header. Mobile gets no Share buttons in this work.
- [ ] **Step 1: Write failing tests**: `shareState` cases; button label/aria per state and call payload; QueueRail renders a ShareButton per page group for the owner and none with `isTester`.
- [ ] **Step 2:** `npx vitest run` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npx vitest run && npx tsc -b && npm run build` → pass.
- [ ] **Step 5:** Commit `feat(web): share tasks with testers by role, page or task`.

## Part 3 — The room

### Task 10: Server — room storage, routes, buzz

**Files:**
- Create: `src/eyeball/room.py`
- Modify: `src/eyeball/store.py` (v11), `src/eyeball/api.py`, `src/eyeball/remoteauth.py` (`_TESTER_API` additions; rewrite the `may_use_voice` / `may_hear_replies` docstrings to drop the "room" wording), `README.md`
- Test: `tests/test_room.py`, `tests/test_room_api.py`, `tests/test_tester_access.py`, `tests/test_migration.py`

**Interfaces:**
- Storage v11: `room_messages(id INTEGER PRIMARY KEY, created_at TEXT, sender TEXT NOT NULL /* "owner" or a device id */, sender_name TEXT, sender_kind TEXT, body TEXT NULL, audio TEXT NULL /* file name */, duration_ms INTEGER NULL, secret INTEGER NOT NULL DEFAULT 0, deleted_at TEXT NULL)`; `room_reads(reader TEXT PRIMARY KEY, last_read_id INTEGER NOT NULL)`.
- `room.py` produces: `MAX_TEXT = 4000`, `MAX_VOICE_MS = 120_000`, `MAX_VOICE_BYTES = 4 * 1024 * 1024`, `AUDIO_TYPES = {"audio/mp4", "audio/m4a", "audio/x-m4a", "audio/aac"}`; `post_text(conn, sender: dict, body: str, secret: bool) -> dict`; `post_voice(conn, room_dir: Path, sender, data: bytes, content_type: str, duration_ms: int, secret: bool) -> dict`; `list_messages(conn, after: int = 0, limit: int = 200) -> list[dict]`; `delete(conn, room_dir, message_id: int, by: dict) -> dict` (`PermissionDenied` unless `by` is the sender or the owner); `clear(conn, room_dir) -> None`; `unread(conn, reader: str) -> int` (others' undeleted messages after the reader's mark); `mark_read(conn, reader, last_id)`; `fingerprint(conn) -> str`.
- `sender` dict: `{"id": "owner" | device_id, "name": ..., "kind": "owner" | "tester" | "probe"}`, built from `device_of(scope)`; loopback → `{"id": "owner", "name": "Owner", "kind": "owner"}`; an owner device → id `"owner"` too (the owner is one sender), reader key is the device id (loopback reader key `"local"`).
- Message JSON: `{id, created_at, sender: {id, name, kind}, mine: bool, body, audio: bool, duration_ms, secret, deleted}`; a deleted one has `body: null, audio: false`.
- Routes (`/api/room...`; owner, tester and probe unless noted):
  - `GET /api/room?after=<id>` → `{"messages": [...], "unread": n}`
  - `GET /api/room/unread` → `{"unread": n}`
  - `POST /api/room/messages` `{"body": str, "secret": bool}` → message; 400 blank or > 4,000.
  - `POST /api/room/voice?duration_ms=<int>&secret=<0|1>` raw body → message; 400 bad type, empty, > 4 MiB or duration > 120,000.
  - `GET /api/room/messages/{id}/audio` → `audio/mp4`, `cache-control: no-store`; 404 deleted/missing.
  - `DELETE /api/room/messages/{id}` → 204; 403 not yours.
  - `POST /api/room/read` `{"last_id": int}` → 204.
  - `DELETE /api/room` → 204, owner only (`TESTER_REFUSED`).
- Files live in `.eyeball/room/` (created 0700), named `<id>.m4a`, written 0600.
- A message whose sender kind is not owner calls `buzz("message")`.
- SSE: `room_snapshot` → `event: room`, passed for every role.
- [ ] **Step 1: Write failing tests**:
  - `test_room.py`: text limits (blank, 4,000 ok, 4,001 rejects); voice limits (type, bytes, duration); delete by sender ok, by another tester `PermissionDenied`, by owner ok; delete removes the file; `clear` removes all rows and files; `unread` excludes own messages and deleted ones and respects `mark_read`; owner device and loopback are the same sender.
  - `test_room_api.py`: tester device can post and list; tester `DELETE /api/room` → 403; secret message never triggers a push title other than "Message from …" and push data has no text (assert on the fake pusher's `notify("message")` and that `push.messages` output has only `title` and `data`); owner message doesn't buzz; audio route serves `audio/mp4`.
  - `test_tester_access.py`: all room routes classified.
  - Migration v10→v11.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** Commit `feat(room): messages and voice notes between owner and testers`.

### Task 11: Dashboard — Room window

**Files:**
- Create: `web/src/components/RoomPanel.tsx`, `web/src/lib/room.ts`, `web/src/lib/voiceNote.ts`
- Modify: `web/src/App.tsx` (dock item with unread badge, shown for owner and testers), `web/src/lib/windows.ts` (`'room'`, title `"Room"`, base size `{ w: 520, h: 600 }`), `web/src/lib/api.ts`, `web/src/types.ts`, `web/src/styles.css`
- Test: `web/src/components/RoomPanel.test.tsx`, `web/src/lib/room.test.ts`, `web/src/lib/voiceNote.test.ts`

**Interfaces:**
- Produces: `voiceNote.canRecord(env) -> boolean` (true only if `MediaRecorder.isTypeSupported('audio/mp4')`); `room.merge(prev, incoming)`; `RoomPanel`.
- Behaviour:
  - Messages oldest at top, newest at bottom, auto-scroll on new; sender name ("You" for mine, "Owner" for the owner seen by a tester), relative time, links clickable (`http(s)` only), voice notes as `<audio controls src="/api/room/messages/{id}/audio">` with duration.
  - Secret messages render blurred with `Secret, tap to show` until clicked; no secret text in the dock badge tooltip or anywhere outside the message.
  - Composer: textarea (Enter sends, Shift+Enter newline, counter past 3,500), **Secret** checkbox, **Record** button (hold to record or click to toggle — builder's pick), stops at 120 s; disabled with `This browser can't record voice notes the phone can play.` when `canRecord` is false.
  - Delete on each message the viewer may delete (`Delete for everyone`, confirm), **Clear room** for the owner (confirm `Clear every message and voice note?`).
  - Refetch on `room` SSE events; mark read when the window is open and visible.
- [ ] **Step 1: Write failing tests**: `canRecord` false without `audio/mp4`; secret blurred until click; delete button present only for own messages (tester) and all (owner); Clear room owner only; send calls the API with `secret`; badge shows unread.
- [ ] **Step 2:** `npx vitest run` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npx vitest run && npx tsc -b && npm run build` → pass.
- [ ] **Step 5:** Commit `feat(web): room window with messages and voice notes`.

### Task 12: App — Room screen, badge, buzz routing

**Files:**
- Create: `mobile/app/room.tsx`, `mobile/src/room.ts`, `mobile/src/useVoiceNote.ts`
- Modify: `mobile/src/api.ts`, `mobile/src/ServerTabs.tsx` or `mobile/app/queue.tsx` (Room button with unread badge), `mobile/src/serverStatus.ts` (`ServerSummary.room: number`), `mobile/src/ServersContext.tsx` (poll `GET /api/room/unread` with the 5 s poll for every role), `mobile/app/_layout.tsx` (title `Room`)
- Test: `mobile/src/room.test.ts`, `mobile/src/serverStatus.test.ts`, `mobile/src/api.test.ts`

**Interfaces:**
- Consumes: Task 10 routes; Task 7 `routeForNotification` (`message` → `/room?server=<id>`).
- Produces: `room.merge`, `room.canDelete(message, role)`; `useVoiceNote()` recording with `expo-audio` `RecordingPresets.HIGH_QUALITY`, auto-stop at 120 s, upload as `audio/mp4` with `duration_ms`.
- Behaviour: same rules as the web (secret blurred until tapped, delete rules, Clear room for owner, 4,000-character limit); voice playback with `expo-audio`'s player, fetched with the hand-set cookie header (download to cache with `fetch` then play the file URI); the Room button badge counts unread; opening the screen marks read; the existing keep-awake rules apply while a note plays.
- [ ] **Step 1: Write failing tests**: `merge` dedupes and orders; `canDelete`; `summarize`/`withRoom` keep the room count separate from `inbox`; api voice upload sends the right content type and query.
- [ ] **Step 2:** `npx jest` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `npx jest && npx tsc --noEmit && npx expo lint` → pass.
- [ ] **Step 5:** Commit `feat(mobile): room screen with messages and voice notes`.
