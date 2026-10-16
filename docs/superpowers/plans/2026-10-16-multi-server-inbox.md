# Multi-server tabs, inbox and buzz — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The phone app holds several eyeball servers as tabs, and buzzes "Reply from <repo>" / "Permission asked from <repo>" while in the background, with a catch-up screen grouped by repo.

**Architecture:** Each server gains a stable `server_id`, a `project` name and a phone-link route; the dashboard shows a QR deep link the phone camera opens. The app keeps a list of servers, each tab driving today's screens. Part B adds a sqlite inbox fed by the Stop hook and a new Notification hook, Expo push sent by the server, and a catch-up screen reusing the reply player.

**Tech Stack:** Python/FastAPI + sqlite (server), React + Vite (dashboard), Expo SDK 57 / expo-router (app), `expo-updates`, `expo-notifications`, Expo push service.

**Spec:** `docs/superpowers/specs/2026-10-16-multi-server-inbox-design.md`

## Global Constraints

- Push text is exactly `Reply from <project>` or `Permission asked from <project>`, no body; push data is `{server: <server_id>, kind}`. No reply text, tool name or command ever goes in a push.
- Nothing plays aloud from a notification tap, in the background, or without a tap.
- A deep link never adds a server without a tap on a confirmation.
- New routes are owner-only (`remoteauth.OWNER`); tester/probe are already denied by the deny-by-default `tester_may` — do not add the new routes to it.
- Notification hook: `{"matcher": "permission_prompt", "hooks": [{"type": "command", "command": "eyeball notify", "async": true}]}`. `idle_prompt` is not notified.
- Inbox keeps at most 20 undismissed replies per server.
- `eyeball reply` / `eyeball notify` never fail (always exit 0) and never route through a proxy or follow redirects (reuse `_REPLY_OPENER`).
- Pushing must never delay or fail the reply/notice route.
- Part A and Part B each end in their own EAS build. Part A's build adds `expo-updates`.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. A server bound to loopback only has no reachable address for a phone: the phone-link route must answer 409 with a message saying to serve on a non-loopback host, not hand out a `127.0.0.1` QR. (Task 2.)
2. The same repo scanned under a second address (LAN IP vs tailnet name) must update the existing tab, not add one — and a re-scan after a token change replaces the token. (Task 4.)
3. Expo unreachable (no internet, DNS failure, timeout) must not slow or fail `POST …/replies` or `…/notices`. (Task 10.)
4. Removing a server while its poll is in flight must not bring back its tab or badge. (Task 6.)
5. A reply arriving while the buzz switch is off must still reach the Terminal screen's chip, while adding no inbox item and sending no push. (Task 8.)

---

## Part A — several repos, one tab each

### Task 1: `server_id` and `project` in `/api/config`

**Files:**
- Modify: `src/eyeball/config.py`
- Modify: `src/eyeball/api.py` (`get_config`, ~line 718)
- Test: `tests/test_config.py`, `tests/test_api.py`

**Interfaces:**
- Produces: `config.server_id(eyeball_dir: Path) -> str` — reads `.eyeball/server_id`, creating it (mode 0600, `secrets.token_hex(8)`) on first call; stable afterwards. `config.project_name(eyeball_dir: Path) -> str` — the `"project"` string from raw `config.json` (`config._stored`) if non-blank, else `eyeball_dir.parent.name`. `GET /api/config` gains `server_id` and `project` (response-only, not in `DEFAULTS`, not accepted by PUT).

- [ ] **Step 1: Write the failing tests**

```python
def test_server_id_is_created_once_and_stable(tmp_path):
    first = config.server_id(tmp_path)
    assert len(first) == 16 and config.server_id(tmp_path) == first
    assert (tmp_path / "server_id").stat().st_mode & 0o777 == 0o600

def test_project_name_is_the_repo_folder_unless_configured(tmp_path):
    d = tmp_path / "myrepo" / ".eyeball"; d.mkdir(parents=True)
    assert config.project_name(d) == "myrepo"
    (d / "config.json").write_text('{"project": "Demo API"}')
    assert config.project_name(d) == "Demo API"
    (d / "config.json").write_text('{"project": "  "}')
    assert config.project_name(d) == "myrepo"

# tests/test_api.py
def test_config_reports_server_id_and_project(client, eyeball_dir):
    body = client.get("/api/config", headers=DASHBOARD).json()
    assert body["server_id"] == config.server_id(eyeball_dir)
    assert body["project"] == eyeball_dir.parent.name
```

- [ ] **Step 2: Run** `uv run pytest tests/test_config.py tests/test_api.py -k "server_id or project" -v` — Expected: FAIL (`AttributeError: server_id`).
- [ ] **Step 3: Implement** both functions in `config.py` and add the two keys in `get_config` next to `values["role"]`.
- [ ] **Step 4: Run** the same command — Expected: PASS. Then `uv run pytest tests/test_config.py tests/test_api.py -q` — all pass.
- [ ] **Step 5: Commit** `feat(config): a stable server id and a project name for the phone`

### Task 2: Phone-link route

**Files:**
- Modify: `src/eyeball/api.py` (new route near `get_config`)
- Test: `tests/test_api_phone_link.py`

**Interfaces:**
- Consumes: `create_app(remote_token=..., live_ports=...)` (existing), `config.load_server(eyeball_dir)["tls_cert"]` (existing).
- Produces: `GET /api/phone-link` (dashboard header, owner only) → `{"hosts": [str, ...], "port": int, "secure": bool, "token": str}`; 409 `{"detail": "..."}` when `remote_token is None`.
  - `hosts`, deduplicated, in order: the request's `Host` header name if it is not loopback; the `tls_cert` file's name with `.crt` stripped (tailscale names certs `<host>.crt`) if a cert is configured; `socket.gethostname()`.
  - `port`: `live_ports[0]` if set, else `config.load(...)["port"]`. `secure`: `request.url.scheme == "https"` (TLS covers every bind, loopback included, and a `--tls-cert` flag never reaches the config file).

- [ ] **Step 1: Write the failing tests**

```python
def test_loopback_only_server_refuses_with_a_reason(eyeball_dir):   # Review Focus 1
    with TestClient(api.create_app(eyeball_dir), base_url=LOOPBACK_URL) as c:
        r = c.get("/api/phone-link", headers=DASHBOARD)
        assert r.status_code == 409 and "0.0.0.0" in r.json()["detail"]

def test_link_carries_owner_token_and_hosts_in_order(eyeball_dir):
    (eyeball_dir / "config.json").write_text('{"tls_cert": "/x/devbox.tail1.ts.net.crt", "tls_key": "/x/k"}')
    app = api.create_app(eyeball_dir, remote_token="T" * 43, live_ports=(7400, 7401))
    with TestClient(app, base_url="https://192.168.1.5:7400") as c:
        body = c.get("/api/phone-link", headers={**DASHBOARD, "cookie": "eyeball_remote=" + "T" * 43}).json()
    assert body["token"] == "T" * 43 and body["port"] == 7400 and body["secure"] is True
    assert body["hosts"][:2] == ["192.168.1.5", "devbox.tail1.ts.net"]

def test_tester_cannot_read_the_phone_link(eyeball_dir):
    # build with remote_token and tester_token; GET with the tester cookie → 403
```

- [ ] **Step 2: Run** `uv run pytest tests/test_api_phone_link.py -v` — FAIL (404).
- [ ] **Step 3: Implement** the route. Check `remoteauth.role_of(request.scope) == remoteauth.OWNER` or raise `PermissionDenied`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(api): the phone link the dashboard turns into a QR code`

### Task 3: Dashboard "Connect phone" dialog

**Files:**
- Create: `web/src/components/ConnectPhone.tsx`, `web/src/components/ConnectPhone.test.tsx`, `web/src/lib/phoneLink.ts`
- Modify: `web/src/App.tsx` (header, ~line 503; owner only — hide when `isTester`), `web/package.json` (add `qrcode-generator` pinned exact)
- Rebuild: `src/eyeball/static/` via the repo's existing build step

**Interfaces:**
- Consumes: `GET /api/phone-link`.
- Produces: `phoneLinkUrl(l: {host: string; port: number; secure: boolean; token: string}): string` → `eyeball://connect?host=<enc>&port=<n>&secure=<0|1>&token=<enc>`.

- [ ] **Step 1: Write failing tests**: `phoneLinkUrl` encodes `host`/`token` with `encodeURIComponent` and maps `secure` to `1`/`0`; the dialog prefills the host field with `hosts[0]`, a host `<select>`/editable field changes the QR's encoded URL, the text form shows host, port and token; on 409 it shows the server's `detail` instead of a QR.
- [ ] **Step 2: Run** `cd web && npx vitest run src/components/ConnectPhone.test.tsx src/lib` — FAIL.
- [ ] **Step 3: Implement** the dialog (render the QR as an inline SVG from `qrcode-generator`) and the header button labelled `Connect phone`.
- [ ] **Step 4: Run** `cd web && npm test && npm run lint && npm run build` — all pass; the built bundle lands in `src/eyeball/static/`.
- [ ] **Step 5: Commit** `feat(web): Connect phone shows a QR the phone's camera opens`
- [ ] **Step 6: File eyeball check** (page `/`): click `Connect phone`; **a QR code and the host, port and token in text appear; editing the host changes the QR.**

### Task 4: App — a list of servers in SecureStore

**Files:**
- Create: `mobile/src/servers.ts`, `mobile/src/servers.test.ts`
- Modify: `mobile/src/types.ts`, `mobile/src/rolePick.ts`, `mobile/src/speakerPref.ts`, `mobile/src/roles.ts` (`pickKey` stays only for the migration)

**Interfaces:**
- Produces:
  ```ts
  interface Server { id: string | null; project: string | null; conn: Connection }  // id/project null until the first /api/config of a migrated entry
  loadServers(): Promise<Server[]>          // reads 'eyeball.connections'; if absent and legacy 'eyeball.connection' exists → [{id:null, project:null, conn}], saves the list, deletes the legacy key
  saveServers(list: Server[]): Promise<void>
  upsertServer(list: Server[], s: Server & { id: string }): Server[]   // same id → replace conn/project in place; else append
  removeServer(list: Server[], id: string): Server[]
  adoptIdentity(list: Server[], conn: Connection, id: string, project: string): Server[]  // fills a migrated entry; if another entry already has that id, merges into it
  prefKey(serverId: string): string        // `eyeball.server.${serverId}`
  migratePrefs(conn: Connection, serverId: string): Promise<void>  // copies pickKey(conn), `.tier`, `.speaker` values to prefKey(serverId) + '.rolePick' / '.tier' / '.speaker', then deletes the old ones
  forgetPrefs(serverId: string): Promise<void>
  ```
  `rolePick.ts` and `speakerPref.ts` switch from `conn` to `serverId: string` parameters and the `prefKey` scheme.

- [ ] **Step 1: Write failing tests** (mock `expo-secure-store` as the existing tests do):
  - legacy single connection becomes a one-entry list with `id: null` and the legacy key is deleted;
  - `upsertServer` with an existing id and a new host + token replaces that entry and keeps the list length (Review Focus 2);
  - `adoptIdentity` on a migrated entry whose id already exists merges the two into one;
  - `migratePrefs` moves the three values and deletes the old keys; `forgetPrefs` deletes the three new ones.
- [ ] **Step 2: Run** `cd mobile && npx jest src/servers.test.ts` — FAIL.
- [ ] **Step 3: Implement**; update callers of `rolePick`/`speakerPref` to pass the selected server id (Task 6 provides it; until then thread it through `QueueContext`).
- [ ] **Step 4: Run** `cd mobile && npx jest && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): the app keeps a list of servers, migrating the old one`

### Task 5: App — the connect deep link and its confirmation

**Files:**
- Create: `mobile/src/connectLink.ts`, `mobile/src/connectLink.test.ts`
- Modify: `mobile/app/connect.tsx`, `mobile/src/api.ts`

**Interfaces:**
- Consumes: `upsertServer`, `saveServers` (Task 4); `getConfig(conn)` (existing).
- Produces: `parseConnectLink(params: Record<string, string | string[] | undefined>): Connection | null` (all of host, token required; port defaults to `DEFAULT_PORT`; `secure` from `'1'|'0'`; runs the result through `parseConnection`'s checks). `identityOf(config: unknown): { id: string; project: string } | null` in `api.ts`.
- expo-router already routes `eyeball://connect?...` to `app/connect.tsx` with those search params; no `Linking` code is needed.

- [ ] **Step 1: Write failing tests** for `parseConnectLink` (valid link; missing token → null; bad port → null; array params → null) and `identityOf` (missing `server_id` → null).
- [ ] **Step 2: Run** `cd mobile && npx jest src/connectLink.test.ts` — FAIL.
- [ ] **Step 3: Implement.** In `connect.tsx`: when `parseConnectLink(useLocalSearchParams())` returns a connection, fetch `/api/config` with it, then show `Add <project> at <host>:<port>?` with `Add` and `Cancel`; errors (rejected token, unreachable) show in place of the question. `Add` upserts by `server_id` (also on the manual form's success path), saves, selects that server and goes to `/queue`. Nothing is saved before `Add`.
- [ ] **Step 4: Run** `cd mobile && npx jest && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): scanning the dashboard's QR adds a server after a confirmation`

### Task 6: App — tabs, background polling, offline and remove

**Files:**
- Create: `mobile/src/ServersContext.tsx`, `mobile/src/serverStatus.ts`, `mobile/src/serverStatus.test.ts`, `mobile/src/ServerTabs.tsx`
- Modify: `mobile/app/_layout.tsx` (wrap `QueueProvider` in `ServersProvider`), `mobile/src/QueueContext.tsx` (takes the selected server instead of loading its own connection), `mobile/app/queue.tsx` (tab row above the list), `mobile/app/index.tsx` (redirect on an empty list)

**Interfaces:**
- Consumes: Task 4's storage functions, `listTasks`, `getConfig`, `identityOf`, `startPolling` (existing, 5 s, foreground only).
- Produces:
  ```ts
  type ServerStatus = 'ok' | 'offline' | 'rejected';
  interface ServerSummary { status: ServerStatus; pending: number; inbox: number }  // inbox stays 0 until Task 13
  useServers(): { servers: Server[]; selected: Server | null; summaries: Record<string, ServerSummary>;
                  select(id: string): void; add(s: Server & {id: string}): Promise<void>; remove(id: string): Promise<void> }
  summarize(prev: ServerSummary | undefined, result: { ok: true; pending: number } | { ok: false; kind: 'unauthorized' | 'unreachable' | 'other' }): ServerSummary
  isCurrent(generation: number, servers: Server[], id: string): boolean   // guard for in-flight polls
  ```
  The selected server's summary comes from `QueueProvider`'s own poll; other tabs poll `listTasks` every 5 s while foregrounded. A migrated entry (`id: null`) calls `adoptIdentity` + `migratePrefs` on its first successful `getConfig`.

- [ ] **Step 1: Write failing tests** for `summarize` (401 → `rejected`, network error → `offline` with badge 0, success → `ok` with count) and `isCurrent` (a poll started before `remove(id)` is discarded — Review Focus 4).
- [ ] **Step 2: Run** `cd mobile && npx jest src/serverStatus.test.ts` — FAIL.
- [ ] **Step 3: Implement.** Tab row: one tab per server labelled `project` (host while unknown), badge = `pending` (+ `inbox` after Task 13), offline dimmed without badge, `rejected` shows `token rejected` on that tab only. Long-press → `Remove <project>` confirmation → `remove(id)`: drops it from the list, `forgetPrefs`, and (after Task 12) unregisters the push token best effort; removing the last server goes to `/connect`. The Terminal button and terminal screen use the selected server.
- [ ] **Step 4: Run** `cd mobile && npx jest && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): one tab per repo, polled in the background, removable`

### Task 7: OTA updates and the Part A build

**Files:**
- Modify: `mobile/package.json` (`npx expo install expo-updates`), `mobile/app.json` (`runtimeVersion: {"policy": "appVersion"}`, `updates.url` from `eas update:configure`), `mobile/eas.json` (`"channel": "preview"` on the `preview` profile), `mobile/app.json` `version` → `0.2.0`
- Modify: `README.md` (phone section: Connect phone, tabs, `eas update --channel preview`)

- [ ] **Step 1:** `cd mobile && npx expo install expo-updates && npx eas update:configure` — config files updated.
- [ ] **Step 2:** `npx expo-doctor` and `npx jest && npx tsc --noEmit` — pass.
- [ ] **Step 3: Commit** `build(mobile): over-the-air updates on the preview channel`
- [ ] **Step 4:** Ask the owner before starting the EAS build (it spends their build quota): `eas build --profile preview --platform android` (and iOS if they use it).
- [ ] **Step 5: File eyeball checks** (one claim each): QR scan adds a tab after the confirmation; a second repo shows as a second tab whose badge updates while another tab is selected; a stopped server's tab shows offline; long-press remove drops the tab; the existing connection survived the upgrade as the first tab; the keep-awake fix (#79) is now testable.

---

## Part B — the inbox and the buzz

### Task 8: Inbox store, buzz switch, replies into the inbox

**Files:**
- Modify: `src/eyeball/store.py` (`_SCHEMA_VERSION = 8`, migration `if version < 8`), `src/eyeball/config.py` (`DEFAULTS["buzz"] = True`), `src/eyeball/api.py` (`ConfigBody.buzz: bool | None = None`; `post_reply`)
- Test: `tests/test_store_inbox.py`, `tests/test_replies_api.py`, `tests/test_migration.py`

**Interfaces:**
- Produces (store):
  ```python
  # table inbox(id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('reply','permission')),
  #   session_id TEXT NOT NULL, created_at TEXT NOT NULL, markdown TEXT, segments TEXT, message TEXT, dismissed_at TEXT)
  # table push_tokens(token TEXT PRIMARY KEY, created_at TEXT NOT NULL)
  add_reply_item(conn, item_id: str, session_id: str, markdown: str, segments: list) -> dict
      # also dismisses that session's open permission items; then deletes undismissed replies beyond the newest 20
  add_permission_item(conn, session_id: str, message: str) -> dict   # id "p_<hex8>"; dismisses that session's earlier open permission item
  list_inbox(conn) -> list[dict]       # undismissed; {id, kind, session_id, created_at, first_line, message}
  get_inbox_item(conn, item_id: str) -> dict   # adds markdown + segments; NotFound if absent
  dismiss_item(conn, item_id: str) -> None     # idempotent; NotFound if absent
  ```
  `first_line`: the first non-blank line of the markdown, stripped of leading `#`, `-`, `*`, `>` and spaces, cut to 120 chars.
- `post_reply`: after `session.add_reply(text)`, if `config.load(eyeball_dir)["buzz"]` → `store.add_reply_item(conn, reply["id"], session_id, reply["markdown"], reply["segments"])`. The live socket frame is sent regardless.

- [ ] **Step 1: Write failing tests**
  - store: 21 replies → `list_inbox` has 20, the oldest gone; a reply dismisses the same session's open permission but not another session's; a second permission dismisses the first; `dismiss_item` twice is fine; `first_line("## Done\n\nmore")` → `"Done"`.
  - migration: a v7 database migrates to 8 with both tables present (follow `test_migration.py`'s pattern).
  - api: with `buzz` on, a posted reply is in `store.list_inbox`; with `PUT /api/config {"buzz": false}`, a posted reply is not in the inbox but `session.replies` has it and the passive viewer gets the `{"reply": {...}}` frame (Review Focus 5).
- [ ] **Step 2: Run** `uv run pytest tests/test_store_inbox.py tests/test_replies_api.py tests/test_migration.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same, then `uv run pytest -q` — all pass.
- [ ] **Step 5: Commit** `feat(inbox): replies are kept on disk for the phone, unless buzzing is off`

### Task 9: `eyeball notify` and the notices route

**Files:**
- Modify: `src/eyeball/cli.py` (`cmd_notify`, `_send_notice`, subparser `notify`), `src/eyeball/api.py` (`POST /api/terminal/sessions/{session_id}/notices`), `src/eyeball/install/setup.py` (`NOTIFY_HOOK_COMMAND = "eyeball notify"`, `_install_notify_hook`, `_install_hook_entry(..., matcher: str | None = None)` puts `"matcher"` on the new entry; call it from `run_init`)
- Test: `tests/test_cli_reply.py` (or a new `tests/test_cli_notify.py`), `tests/test_replies_api.py`, `tests/test_install.py`

**Interfaces:**
- Consumes: env `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN`, `EYEBALL_REPLY_URL` (existing). The notices URL is the reply URL with its trailing `/replies` replaced by `/notices`.
- Produces: `POST …/notices` body `{"message": str}` with `x-eyeball-reply-token`; 403 wrong token, 404 unknown/exited session, 400 malformed, 413 over 16 KiB, 204 blank message or `notification_type != "permission_prompt"` is never sent (the CLI filters); 200 `{"id"}` otherwise. Adds `store.add_permission_item` when `buzz` is on. `_send_notice(stdin_text, env)` posts only when the hook JSON has `notification_type == "permission_prompt"` and a non-blank `message`.

- [ ] **Step 1: Write failing tests**: CLI posts `{"message": ...}` to `/notices` for a permission prompt and posts nothing for `idle_prompt` or without the env vars (follow `test_cli_reply.py`'s fake-server pattern); route token/404/413/400 cases mirror the reply tests; `run_init` adds the Notification entry with `matcher == "permission_prompt"` and `async: True` once (second run reports "already present").
- [ ] **Step 2: Run** `uv run pytest tests/test_cli_reply.py tests/test_cli_notify.py tests/test_replies_api.py tests/test_install.py -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same, then `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(notify): Claude's permission prompts reach the inbox`

### Task 10: Inbox routes, push tokens and the Expo sender

**Files:**
- Create: `src/eyeball/push.py`, `tests/test_push.py`, `tests/test_inbox_api.py`
- Modify: `src/eyeball/store.py` (`add_push_token`, `remove_push_token`, `push_tokens`), `src/eyeball/api.py` (routes; `create_app(..., push_sender=None)`; call the sender after each inbox insert in `post_reply` and `post_notice`)

**Interfaces:**
- Produces:
  ```python
  # push.py
  EXPO_URL = "https://exp.host/--/api/v2/push/send"
  def messages(tokens: list[str], kind: str, project: str, server_id: str) -> list[dict]
      # [{"to": t, "title": "Reply from <project>" | "Permission asked from <project>", "data": {"server": server_id, "kind": kind}, "sound": "default"}]
  def send(msgs: list[dict], post=_post_json) -> list[str]   # returns tokens Expo answered with details.error == "DeviceNotRegistered"
  class Pusher: def notify(self, kind: str) -> None   # schedules send on a worker thread (asyncio.to_thread from a background task); logs and swallows every failure; removes dead tokens
  ```
  Routes (dashboard header, owner only): `GET /api/inbox` → `{"items": list_inbox}`; `GET /api/inbox/{id}` → `get_inbox_item`; `POST /api/inbox/{id}/dismiss` → 204; `POST /api/push/tokens {"token"}` → 204 (idempotent); `DELETE /api/push/tokens {"token"}` → 204. Tokens must match `^ExponentPushToken\[[A-Za-z0-9_-]+\]$` else 400.
  `push_sender=None` builds a real `Pusher`; tests pass a fake recording `notify` calls.

- [ ] **Step 1: Write failing tests**
  - `messages(["ExponentPushToken[a]"], "permission", "backend", "s1")` has title `Permission asked from backend`, no `body` key, data `{"server": "s1", "kind": "permission"}`.
  - `send` with a fake `post` returning one `DeviceNotRegistered` ticket returns that token.
  - `post_reply` with a `push_sender` whose `notify` sleeps 2 s or raises still returns 200 in under 1 s (Review Focus 3); with buzz off, `notify` is not called.
  - inbox routes: list/get/dismiss round-trip; tester cookie → 403 on each; bad push token → 400; registering twice stores one row.
- [ ] **Step 2: Run** `uv run pytest tests/test_push.py tests/test_inbox_api.py -v` — FAIL.
- [ ] **Step 3: Implement.** `_post_json` uses `urllib` with a 10 s timeout, no proxy override needed (outbound internet).
- [ ] **Step 4: Run**, then `uv run pytest -q` — PASS.
- [ ] **Step 5: Commit** `feat(push): the server buzzes the owner's phone through Expo`

### Task 11: Dashboard buzz switch

**Files:**
- Create: `web/src/components/BuzzSwitch.tsx`, `web/src/components/BuzzSwitch.test.tsx`
- Modify: `web/src/App.tsx` (header, owner only), `web/src/types.ts` (`buzz?: boolean` on the config type)

- [ ] **Step 1: Write failing tests**: renders `Buzz my phone` checked when `config.buzz !== false`; toggling PUTs `{"buzz": false}` to `/api/config` and reflects the saved value.
- [ ] **Step 2: Run** `cd web && npx vitest run src/components/BuzzSwitch.test.tsx` — FAIL.
- [ ] **Step 3: Implement**, following `RolesField`'s save pattern.
- [ ] **Step 4: Run** `cd web && npm test && npm run lint && npm run build` — PASS.
- [ ] **Step 5: Commit** `feat(web): a switch to stop buzzing the phone while at the desk`
- [ ] **Step 6: File eyeball check** (page `/`): the switch survives a dashboard reload and a server restart.

### Task 12: App — register for push, route notification taps

**Files:**
- Create: `mobile/src/push.ts`, `mobile/src/push.test.ts`
- Modify: `mobile/package.json` (`npx expo install expo-notifications`), `mobile/app.json` (`expo-notifications` plugin), `mobile/src/ServersContext.tsx` (register per owner server after the first ok `getConfig`; unregister in `remove`), `mobile/app/_layout.tsx` (tap listener), `mobile/src/api.ts` (`registerPush`, `unregisterPush`)

**Interfaces:**
- Produces: `getPushToken(): Promise<string | null>` (asks permission once; `projectId` from `Constants.expoConfig.extra.eas.projectId`; null when denied or on a simulator); `shouldRegister(role: Role): boolean` (owner only); `routeForNotification(data: unknown, servers: Server[]): string | null` → `/inbox?server=<id>` when `data.server` is a known id, else `/inbox`, null for malformed data. Foreground handler: `shouldShowBanner: false, shouldShowList: false, shouldPlaySound: false`.
- Taps: `addNotificationResponseReceivedListener` and, on cold start, `getLastNotificationResponseAsync`; both `router.push(routeForNotification(...))`. Never starts playback.

- [ ] **Step 1: Write failing tests** for `shouldRegister` (tester/probe false) and `routeForNotification` (known id, unknown id, garbage).
- [ ] **Step 2: Run** `cd mobile && npx jest src/push.test.ts` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `cd mobile && npx jest && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): register for buzzes and open the catch-up screen from one`

### Task 13: App — catch-up screen and a shared reply player

**Files:**
- Create: `mobile/src/useReplyPlayer.ts`, `mobile/app/inbox.tsx`, `mobile/src/inbox.ts`, `mobile/src/inbox.test.ts`
- Modify: `mobile/src/ReplySheet.tsx` (uses `useReplyPlayer`; dismisses the inbox item when a reply is played to the end), `mobile/src/api.ts` (`listInbox`, `getInboxItem`, `dismissInboxItem`), `mobile/src/ServersContext.tsx` (poll `listInbox` alongside tasks; `inbox` count in summaries), `mobile/src/ServerTabs.tsx` (catch-up icon with the total count)

**Interfaces:**
- Consumes: `playerReducer`, `chunkUtterance`, `utteranceFor`, `isBlock` (existing `replyPlayer.ts`); `subscribeRecording` (existing).
- Produces:
  ```ts
  useReplyPlayer(speakerOn: boolean, onFinished: (replyId: string) => void): { state: PlayerState; dispatch: Dispatch<PlayerEvent> }
      // owns the speech effects now inside ReplySheet: mic opening stops speech, mute, background stop, chunked speaking
  groupInbox(byServer: { server: Server; items: InboxItem[] }[]): { server: Server; items: InboxItem[] }[]
      // groups with no items dropped; inside a group permission items first, then replies newest first; groups ordered by their newest item
  ```
  `onFinished` fires when the player passes the last segment of a reply (phase returns to `idle`/next queued reply).
- Screen: groups by repo (`project` heading, the `server` search param's group scrolled into view), each reply shows age + `first_line` and plays on tap via `getInboxItem` → `dispatch({type: 'arrived', reply, autoplay: true})`; each item has Dismiss; a permission item opens `/terminal` with that server selected and that session tab selected. Autoplay only from an explicit tap while foregrounded.

- [ ] **Step 1: Write failing tests** for `groupInbox` (ordering rules, empty groups dropped) and for `useReplyPlayer` calling `onFinished` with the reply id after the last segment (drive the reducer through `utteranceDone` events with `expo-speech` mocked).
- [ ] **Step 2: Run** `cd mobile && npx jest src/inbox.test.ts` — FAIL.
- [ ] **Step 3: Implement**; `ReplySheet` keeps its current behaviour and existing tests.
- [ ] **Step 4: Run** `cd mobile && npx jest && npx tsc --noEmit` — PASS.
- [ ] **Step 5: Commit** `feat(mobile): a catch-up screen grouped by repo, play now or later`

### Task 14: Part B build, docs, eyeball checks

**Files:**
- Modify: `README.md` (buzz switch, `eyeball init` adds the Notification hook, EAS push credentials setup), `mobile/app.json` `version` → `0.3.0`

- [ ] **Step 1:** `uv run pytest -q`, `cd web && npm test`, `cd mobile && npx jest && npx tsc --noEmit` — all pass.
- [ ] **Step 2: Commit** `docs: phone buzzes and the catch-up screen`
- [ ] **Step 3:** Ask the owner to set up push credentials (`eas credentials`: APNs key for iOS, FCM V1 key for Android) and approve the EAS build; then build.
- [ ] **Step 4: File eyeball checks** (one claim each): pocketed phone buzzes `Reply from <repo>` when Claude finishes; `Permission asked from <repo>` when a permission prompt waits >6 s; nothing plays until a tap; tapping opens the catch-up screen on that repo; a reply played to the end leaves the list; with `Buzz my phone` off nothing buzzes and nothing is listed; removing a repo stops its buzzes.
