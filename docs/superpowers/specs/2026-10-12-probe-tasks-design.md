# Probe tasks and the probe token — design

Date: 2026-10-12
Status: implemented and merged; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The probe token sees only shared tasks (2026-10-17 devices, sharing, room).
> - The role picker and tier filter are gone (2026-10-18 repo-shaped queue).

## Intent

A frontend often hides data or actions that the backend must also refuse. A guest never sees the admin link, but the admin API still has to answer a guest with 403. A visual check cannot verify that. Someone has to step around the UI, for example by running a request from the browser's developer console, and confirm that the backend says no.

This change adds:

- **Probe tasks.** An agent files a task of kind `probe`: exact steps for going around the UI, and the refusal the backend must give.
- **A probe token.** A third remote token, for the person who runs probes. It has every right the tester token has, and can also see probe tasks.

Probe instructions describe the app's attack surface. They are therefore visible only to the owner and to the probe token. The tester token never sees them, and this is enforced on the server.

## Decisions

| Question | Decision |
|---|---|
| Who sees probe tasks | The owner and the probe token. The tester token never does, and the server enforces this. |
| What the probe token can do besides probes | Everything the tester token can do, and nothing more. |
| The screener | Probes are for humans only. They cannot be selected for screening, and the server refuses a batch that contains one. |
| How a task is marked | `kind`: `"check"` (the default) or `"probe"`. |

## 1. The probe token

- **Opting in.** `eyeball serve --probe` creates `.eyeball/probe_token`, using the same `load_or_create_token` path as the tester token. The file is 0600 from the first byte; to rotate the token, delete the file and restart.
- **Startup checks.**
  - `--probe` with a loopback host is refused before any side effect, exactly like `--tester`.
  - If the probe token equals the owner token or the tester token, serve exits with a clean error.
  - Without `--probe`, the file is never read, so a leftover file grants nothing.
- **Login line.** Serve prints `probe login: http://{shown_host}:{port}/login?token={probe_token}` beside the existing lines.
- **Middleware.**
  - `RemoteAuthMiddleware` resolves a third role, `"probe"`. It uses the same byte-wise `secrets.compare_digest` checks, and the owner match still wins.
  - `/login` accepts the probe token and sets the same cookie.
  - The probe role is held to **exactly the tester allowlist**, through the same check and the same refusal: 403 for HTTP, close code 1008 for websockets.
- **Role-shaped handlers.** Everywhere the server now shapes a response for the tester, it does the same for the probe role: config, services, the event stream, the screener view, and the "invalid services file" message. The API's `is_tester(request)` becomes `is_restricted(request)` (tester or probe). A separate `can_see_probes(request)` (owner or probe) governs probe visibility.
- **`/api/config`** reports `role: "probe"`.
- **Verdicts** from the probe role are stored with `verdict_by = "probe"`. `store.PROBE = "probe"` joins the allowed actors.

## 2. Probe tasks

### Store

- Schema `user_version` goes to **7**. The migration adds `tasks.kind TEXT NOT NULL DEFAULT 'check'`, guarded by a column check, plus an index `idx_tasks_kind`.
- `store.KINDS = ("check", "probe")`.
  - `create_task(kind="check")` accepts only a value in `KINDS`.
  - `kind` joins `_EDITABLE`.
  - `list_tasks(..., kind=None)` filters on it, and `counts(conn, kind=None)` can do the same.
- The store has a new keyword on `list_tasks` and `counts`: `include_probes: bool = True`. The API passes `False` for the tester role, so the exclusion happens in SQL rather than in a later filter.

### Hiding probes from the tester token

These all apply to the tester role only. The owner and the probe role are unaffected.

- **`GET /api/tasks`.** Probe tasks are left out of `tasks`, and `counts` are computed without them.
- **`POST /api/tasks/{id}/verdict`** on a probe returns **404**, with the same body a missing task gets, so the response gives nothing away.
- **`GET /api/tasks/{id}/preview/{version}`** on a probe returns 404 in the same way.
- **The preview origin (`/p/{id}/…`)** gets the same check, because the preview app is built with the same tokens and resolves roles too.
- **`GET /api/events`.** The task fingerprint used for the tester leaves probes out, so a new probe never even fires a tasks event for a tester.
- **Screenings** (`/api/screenings/{id}/shot/…`). Probes are never screened (below), so a probe can have no screenshots. No extra rule is needed.

A route-walk test checks every task-bearing route for the tester role.

### MCP tools

- `create_eyeball(..., kind="check")` and `update_eyeball(..., kind=None)` accept `"check"` or `"probe"`. Anything else is refused with `kind must be "check" or "probe"`. The parameter is typed as `Literal["check", "probe"]`, so the MCP boundary validates it strictly.
- `list_eyeballs(kind=None)` filters on it.
- Docstring: `kind="probe"` marks a task that steps around the UI to confirm the backend refuses something. A human runs it from a desktop browser. The screener never does.

### Screener

- `POST /api/screenings` refuses a batch that contains a probe, with **400** `probe tasks are run by a person, not the screener`, before any session starts.
- `Screener.start` checks the same thing again, as a second line of defence.
- The dashboard hides the screener checkbox on probe rows.

### Agent skill

A new section, "Probe tasks", says:

- **When to file one.** The UI hides or disables something that the backend must also refuse, such as another user's record, an admin route, or a paid feature. File one probe per rule, with `kind="probe"`, and with `role` (and `paid`) set to who the probe runs as.
- **How to write it.** Use the markdown format:
  - numbered steps;
  - the exact request in a fenced code block (for example a `fetch(...)` to paste into the console);
  - the **expected refusal** in bold, such as a status code, an error body, or "no data in the response".
- **Limits.** Probes run against the human's local dev server only. They never use real customer data or third-party systems, and they never try anything destructive. Use read requests, or writes against throwaway records the steps create.
- **Probes are not tests.** If the rule can be covered by an automated backend test, write the test as well. The probe exists so a human confirms it end to end in a real browser session.

## 3. Dashboard and mobile

- **Web**
  - A "probe" tag on queue rows.
  - The verdict panel line "Probe — run it in a desktop browser's developer console".
  - The instructions are rendered with the existing markdown renderer, so the code block shows in monospace.
  - No screener checkbox on probe rows.
- **Mobile**
  - The same tag, and the pane line "Probe — run it on a computer".
  - A verdict is still accepted, because the human may have run the probe on their computer and is recording it from the phone.
- **The role picker and tier filter** apply unchanged.
- **The tester** never receives probes, so nothing in the client needs to hide them. The client never decides visibility.

## Compatibility

- **Old tasks** become `kind = 'check'` after the migration.
- **Old clients** ignore `kind`. A probe then shows as an ordinary task, but only the owner and the probe token ever receive one, so a tester on an old client still never sees a probe.
- **Older servers** send no `kind`. New clients treat that as `check`.

## Testing

- **pytest**
  - **Probe token:** creation and permissions; refusal with a loopback host; a clean error when it equals another token; the login line.
  - **Role resolution:** the probe role is resolved, and the owner match still wins.
  - **Allowlist route-walk:** the probe role's allowed routes equal the tester's exactly.
  - **Hiding from the tester:** a tester never receives a probe from any of these:
    - the list;
    - the counts;
    - the events fingerprint;
    - verdict (404, with the same body as a missing task);
    - preview source (404);
    - the preview origin.
  - **Probe visibility:** the probe role and the owner do see probes.
  - **Store:** the v6 to v7 migration, `kind` validation, `include_probes`.
  - **MCP:** strict `kind` through the real MCP path.
  - **Screener:** a batch with a probe is refused at the API and in `Screener.start`.
  - **Verdicts:** `verdict_by = "probe"`.
- **vitest:** the probe tag, the verdict-panel line, and no screener checkbox on probe rows.
- **jest:** the probe tag and pane line, and `kind` missing counts as `check`.
- **Manual (eyeball checks):** a probe filed by an agent shows for the owner and for the probe token, and does not show for the tester token.

## Out of scope

- Running probes automatically, by the screener or by eyeball itself.
- Several probe tokens, or revoking a single holder.
- Recording the raw request and response as evidence. The human's verdict note carries what they saw.
