# Tester token, container logs, tablet layout — design

Date: 2026-10-12
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - Testers see only shared tasks, without `files` or `commit_sha` (2026-10-17 devices, sharing, room; 2026-10-19 filetree viewer).
> - The tester allowlist also has the room routes (2026-10-17 devices, sharing, room).

Three changes that ship together:

1. **Tester token**: a second remote token with restricted rights, for sharing eyeball with testers.
2. **Container logs**: show logs for services eyeball did not start, when those services run in Docker.
3. **Tablet layout**: a split-view layout for eyeball mobile.

## 1. Tester token

### Intent

The owner wants to share eyeball with a tester without handing over the machine. The tester must never get:

- the terminal, even when the server runs with `--terminal`;
- service start/stop;
- env file reads or writes;
- any other owner action.

What the tester *can* do: look at tasks and previews, read service logs, and give verdicts. Every tester verdict is recorded as a tester verdict.

### Decisions

| Question | Decision |
|---|---|
| Tester rights on verification data | View tasks, previews, screenshots and docs; give verdicts. **No** archive, screener runs or config changes. |
| Verdict attribution | Recorded as `tester`; the dashboard shows it. To agents a tester verdict is still a normal pass/fail. |
| Number of tester tokens | One shared token, `.eyeball/tester_token`. |
| Service info visible to the tester | Name, state, URL and logs. Commands, paths, env path and failure details are removed server-side. |
| Enforcement | A deny-by-default allowlist in the auth middleware. Two routes also shape their behaviour by role. |

### Enabling it

- `eyeball serve` gains a `--tester` flag. It is only valid with a non-loopback `--host`; with a loopback host, serve exits with an error, the same as other nonsensical flag combinations.
- The flag is opt-in so that an unused credential is never live.
- With the flag set, `remoteauth.load_or_create_token` is reused for `.eyeball/tester_token`: 0600 from the first byte, and you rotate it by deleting the file and restarting.
- Serve prints a second line next to the owner line:
  `tester login: http://{shown_host}:{port}/login?token={tester_token}`.
- Without `--tester`, the tester token file is never read, even if it exists. A leftover file grants nothing.

### Middleware (`remoteauth.py`)

`RemoteAuthMiddleware` takes an optional `tester_token`.

- **Role resolution.**
  - The cookie value is compared against the owner token and, if one is configured, the tester token.
  - Both comparisons are `secrets.compare_digest` on bytes.
  - The owner match wins. The resolved role goes into a dedicated scope key, `scope["eyeball_role"]` (`"owner"` or `"tester"`). It is not stored in `scope["state"]`, which is shared with lifespan state.
  - Loopback clients are `owner`, as today.
  - With no token configured at all (a loopback bind), the middleware is not installed. Handlers must therefore treat a missing role as `owner`; the helper `remoteauth.role_of(scope)` does this in one place.
- **`/login`** accepts either token and sets the same `eyeball_remote` cookie to whichever token was given. Logging in with the other token replaces the cookie.
- **Tester allowlist** (method and path), checked after role resolution and before the inner app:
  - `GET /` and static assets: everything not under `/api/`, `/docs`, `/redoc` or `/openapi.json`;
  - `GET /api/tasks`, `GET /api/tasks/{id}/preview/{version}`;
  - `POST /api/tasks/{id}/verdict`;
  - `GET /api/config`, `GET /api/events`, `GET /api/screener`, `GET /api/docs`;
  - `GET /api/screenings/{id}/shot/{name}`;
  - `GET /api/services`, `GET /api/services/{name}/logs`.

  Every other request from a tester is refused:
  - HTTP gets **403** `not available with the tester token`;
  - websockets get close 1008 (which covers `/api/terminal/ws`).

  Matching is on the exact path segments; it does not use prefixes, so for example `/api/services/x/env` does not match `/api/services/{name}/logs`.
- **Preview app.** It is read-only, so a tester gets all of it. It is constructed with the same pair of tokens.
- **Pinned in a test:** every route registered on the dashboard app is either on the allowlist or refused for a tester. The test walks `app.routes`, so a route added later that is missing from both lists fails the test. That is what "deny by default" means in practice.

### Role-shaped handlers (`api.py`)

- **`GET /api/config`** adds `role: "owner" | "tester"`. For a tester, `terminal` is `false`. Ports and `base_url` stay in the response, because the dashboard builds preview URLs from them.
- **`GET /api/services`** for a tester returns only `name`, `url`, `state` and a new boolean `has_logs` per service. These fields are left out: `start`, `stop`, `cwd`, `cwd_abs`, `pid`, `started_at`, `exit_code`, `phase`, `step`, `failure`, `ours`.
- **`POST /api/tasks/{id}/verdict`** passes `actor=store.TESTER` when the role is tester.

### Store (`store.py`)

- New constant `TESTER = "tester"`. `set_verdict` accepts `HUMAN` or `TESTER`; any other actor is still refused.
- New column `tasks.verdict_by TEXT` (`'human'`, `'tester'` or NULL). It is added by an additive `ALTER TABLE` migration to `user_version` **5**, guarded by a column-exists check. Some databases were stamped 4 by a short-lived, retracted schema, so 4 cannot be reused.
- `set_verdict` sets the column; `reopen_task` clears it.
- Existing verdicted rows keep NULL, which is shown as "human".
- This records **who gave the latest verdict**. There is no verdict history table today, and this change does not add one.
- `get_task` returns `verdict_by`, so the MCP `get_eyeball` output shows it. That is harmless and makes a tester verdict visible to the agent.

### Web dashboard

- Reads `role` from `/api/config`. When the role is `tester`:
  - the terminal dock item is hidden (already true, since `terminal: false`);
  - service start/stop and the env editor are hidden;
  - archive and the screener run button are hidden;
  - config editing is hidden.
- The services panel must work with the reduced service rows: no commands section, and the log pane is shown when `has_logs` is set.
- Verdicted tasks with `verdict_by === "tester"` show a small "tester" badge next to the verdict.
- UI hiding is for convenience only. The middleware is the real boundary.

### Mobile

- `api.ts` gains `getConfig(conn)`. It is called once per connection (the role cannot change while a token is held).
- When `role === "tester"`, the queue header shows a small "tester" pill. Verdict submission does not change.
- An older server returns no `role`; treat that as owner.

### Constraints and known edges

- **Same-host reverse proxies.** A reverse proxy running on the same host and connecting over loopback makes every client `owner`. That is how the existing loopback trust already works. It matters more now, because a tester behind such a proxy would get full rights. The README states this next to the tunnel guidance: use a network-level tunnel such as Tailscale or WireGuard, not a loopback-forwarding proxy.
- **Secrets in logs.** Logs can contain secrets a service prints. Anyone with the tester token can read them; the README says so.
- **The host guard.** The `--terminal` host guard (`_HostGuardMiddleware`) is unchanged and applies to tester requests too.

## 2. Container logs for services eyeball did not start

### Finding (spike, 2026-10-12)

- A project's API runs as a Docker Compose container with the `json-file` log driver and no TTY.
- The owner's user is in the `docker` group, so `docker logs` reads it without sudo.
- Reading the output of a process left in a plain terminal is **not** feasible:
  - with `ptrace_scope=1`, a process cannot be traced by one that didn't start it;
  - reading the pty slave takes the user's input instead of the program's output.
- So container logs are the supported path, and plain-terminal processes are out of scope.
- Side observation: eyeball's health probe shows up in the API container's log as `HEAD / 404`. The probe treats any HTTP answer as "up", so this is cosmetic.

### Design

- **New optional field.** `services.json` gains an optional string field `container`. It must match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$` (Docker's name grammar). The leading-character rule also stops option injection.
- **The logs route.** When `container` is set, `GET /api/services/{name}/logs?lines=N` serves:
  - `docker logs --tail N <container>`, run with argv only (no shell);
  - stdout and stderr merged;
  - a 5s timeout;
  - output decoded with `errors="replace"`;
  - the same 1..2000 line clamp.

  This replaces the eyeball log file for that service. `has_logs` is true.
- **Failure handling.** If the docker binary is missing, the container is not found or the command times out, the route returns 200 with a single line explaining which of these happened. The log pane shows it as text; nothing in the panel breaks.
- **Unchanged.** `container` only affects logs. Start/stop and status behave exactly as before. A container service eyeball did not start shows as `up` with `ours: false`, and in the owner view its stop button stays disabled when there are no stop steps.
- **Code location.** The logic lives in a new module, `containerlog.py`, with `tail(container, lines, run=subprocess.run)`. The `/logs` route dispatches to it when `service.container` is set and to `supervisor.tail` otherwise, so the supervisor and its test stub stay unchanged.
- **Documentation.** The README services section documents the field, with a Docker Compose API service as the example.

## 3. Tablet layout for eyeball mobile

### Decisions

Split view on wide screens. Phones keep the current stack unchanged.

### Design

- **Breakpoint.** `useWindowDimensions().width >= 768` gives the split layout. It follows the live width, so rotation and iPad Split View or Slide Over work. The decision lives in a pure `useSplit(width)` / `isSplit(width)` in `src/layout.ts`.
- **Component extraction.**
  - The body of `app/check/[id].tsx` becomes `src/CheckPane.tsx`, with props `{ id: number; onDone(): void }`.
  - The route becomes a thin wrapper whose `onDone` calls `router.back()`.
  - The `useFocusEffect` refresh stays in the route wrapper, because that is phone-only behaviour.
- **Split queue screen.** In split mode `app/queue.tsx` renders:
  - the list on the left, about 340pt wide, with the selected row highlighted;
  - `<CheckPane key={selectedId} id={selectedId} onDone={...} />` on the right.

  The selection lives in queue-screen state. On first load the first task is selected.
- **Advancing after a verdict.** A pure function `nextAfter(list, id)` in `src/review.ts` picks the next task. It finds the task after `id` in the current list order. It is called with the list as it was when the verdict was given. If `id` is the last task, it falls back to the one before. If `id` is already gone, it starts from the top. If the list is empty it returns `null`, and the pane shows "All caught up."
- **Narrowing past the breakpoint.** When the width drops below the breakpoint, the selection is dropped and you get the plain list.
- **Polling.** It continues while you review in split mode, because the queue screen stays focused. A task given a verdict elsewhere shows the existing "no longer awaiting review" state in the pane.
- **Native configuration.**
  - In `app.json`: `ios.supportsTablet: true` and `orientation: "default"`.
  - Phones are locked to portrait at startup through `expo-screen-orientation`, keyed on `Device.deviceType` or a `Platform.isPad` check.
  - Both are native changes and need a **new EAS build**; an OTA update won't deliver them.
- **Docs.** Fix the stale route location in `mobile/AGENTS.md`: it says routes live in `src/app/`, but they are in `app/`.

## Testing

- **Python (pytest):**
  - **Middleware and roles:** tester role resolution, the owner match winning, the tester allowlist, a 403 on each refused class (terminal websocket, start/stop, env, archive, screenings, `PUT` config, `/openapi.json`), and the route-walk completeness test.
  - **Shaped responses:** the reduced `/api/services` rows, and `/api/config` for a tester.
  - **Store:** tester verdicts recorded with `verdict_by`, the column cleared on reopen, and the migration from the previous schema version.
  - **CLI:** `--tester` refused with a loopback host; the tester login line printed.
  - **Container logs:** validation of the `container` field, with the docker call faked for success, not-found, missing binary and timeout.
- **Web (vitest):** role-gated controls hidden for a tester; the tester badge on verdicts.
- **Mobile (jest):** `isSplit`, `nextAfter` edge cases, `getConfig` parsing (including a missing `role`).
- **Manual, as eyeball checks:**
  - a tester on the web dashboard sees no terminal or controls;
  - a container's log appears in the services panel;
  - the iPad or Android tablet split view works, including rotation.

## Out of scope

- Several named tester tokens, and per-tester revocation.
- A verdict history table.
- Reading output from processes attached to a terminal.
- A log streaming endpoint (polling stays).
- Previews inside the mobile check pane.
