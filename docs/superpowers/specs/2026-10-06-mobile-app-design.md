# Mobile app: review the queue from a phone on the LAN

Date: 2026-10-06
Status: shipped (app 0.4.0); see below.

> **Since then** (checked against the code on 2026-10-25):
> - `supportsTablet` is `true` (2026-10-12 tester token, tablet).
> - iOS uses `NSAllowsArbitraryLoads`, because iOS refused plain http to the Tailscale address.
> - Connections are kept in SecureStore under `eyeball.connections`; AsyncStorage is not used.
> - The check text renders markdown, on the app and the dashboard.
> - More routes: inbox, devices, room, files and file (later specs).

## Problem

Clearing the queue means sitting at the desktop dashboard. The browser
login on a phone works, but the dashboard is built for a desktop (floating
windows, services, terminal) and is awkward on a small screen. The human
wants a tiny native app that does one job: show what's awaiting review,
open a check's instructions, pass or fail it.

## Scope

In:

- A native iOS + Android app, used only on the LAN.
- A connect screen with three text fields: host IP, port, token.
- A queue of checks awaiting review; tapping one opens its instructions.
- Pass / fail with a note from the check screen.

Out (deliberately): detaching/floating windows, the terminal, services,
previews and screener screenshots, archive, filters, push notifications,
discovery (mDNS/QR pairing), HTTPS, any server change.

## Stack and location

- Lives in `mobile/` in this repo, next to `web/`, with its own
  `package.json`. Python packaging ignores it.
- Expo SDK 57, React Native 0.86
  (new architecture), Expo Router, TypeScript, npm. Continuous Native
  Generation: no `ios/` or `android/` folders; native config lives in
  `app.json` plus config plugins. Add packages with `npx expo install` and
  check with `npx expo-doctor`.
- Bundle ID and Android package: `com.timesxave.eyeball`. Apple team
  `3GU4WFPCT2` (`ios.appleTeamId`), `supportsTablet: false`,
  `ITSAppUsesNonExemptEncryption: false`.
- Builds run on EAS cloud only (this box has no Xcode or Android SDK).
  `eas.json` has a `preview` profile with internal distribution and an
  Android `apk` build type. iOS installs ad hoc on the already-registered
  iPhone; Android installs by sideloading the APK. A new EAS project is
  created with `eas init`.
- Starting an EAS build or `eas init` is outward-facing, so each one waits
  for the human's OK. The first iOS build needs an interactive Apple
  sign-in, which the human runs with `! npx eas-cli@latest build …`.

## Server contract (no server changes)

The server is started with `eyeball serve --host 0.0.0.0`, which turns on
token auth (`.eyeball/remote_token`). The app uses existing routes only:

| Use | Route | Notes |
|---|---|---|
| Validate token | `POST /login`, form `token=<t>` | 403 = wrong token; anything else after redirects = accepted |
| Queue | `GET /api/tasks?status=pending,screened` | `{tasks, counts}`, server order; `counts` covers all statuses, so the failed count needs no extra fetch |
| Verdict | `POST /api/tasks/{id}/verdict` | `{verdict, note, preview_version: null}` → updated Task |

Every request carries `Cookie: eyeball_remote=<token>` (the cookie value
is the raw token) and `X-Eyeball-Dashboard: 1`. JSON bodies send
`content-type: application/json`. Errors come back as `{"detail": str}`.

An unauthenticated GET is redirected (303) to `/login`; fetch follows the
redirect, so the API client treats a final URL ending in `/login`, or a
non-JSON body, as "not authenticated". It treats a 401 the same way.

CORS doesn't apply to a native client, and the host guard is only active
with `--terminal`, where IP literals are allowed anyway.

## Plain HTTP on the LAN

- iOS: `NSAppTransportSecurity.NSAllowsLocalNetworking = true` and an
  `NSLocalNetworkUsageDescription`. The first LAN request triggers iOS's
  Local Network prompt; denying it shows up as "can't reach host".
- Android: cleartext allowed through `expo-build-properties`
  (`android.usesCleartextTraffic: true`).
- The token travels unencrypted on the LAN, the same as the browser login
  over plain HTTP today. This is accepted for LAN-only use.

## Screens

### Connect

- Fields: host (IP or name, required), port (numeric, defaults to 7317),
  token (secure entry, required). A Connect button.
- Connect calls `POST /login` with the token. Outcomes:
  - 403 → "Wrong token".
  - network failure or timeout (5s) → "Can't reach host:port".
  - otherwise → save and go to the queue.
- Host and port are saved in AsyncStorage, the token in `expo-secure-store`.
  On launch, if a saved connection exists, the app opens directly on the
  queue.
- Reached again from the gear icon on the queue screen, with the fields
  pre-filled.

### Queue

- Lists `pending` and `screened` tasks in the order the server returns
  them. Each row shows `#id`, title, and priority when it isn't `normal`.
- A header line shows how many are awaiting review, plus "N failed" when
  `counts.failed > 0` (failed tasks aren't listed).
- Refreshes with pull-to-refresh and with a re-fetch every 5s while the
  app is in the foreground (`AppState`). React Native has no built-in
  EventSource, and polling is cheap on a LAN.
- Empty state: "Nothing awaiting review."
- Not authenticated → back to Connect with "Token rejected — re-enter it".
  Network failure → an inline banner on the list, which keeps the last
  data and keeps retrying.

### Check

- Shows title, `path`, `feature` (when set) and the `what_to_check` text
  as selectable plain text. It doesn't render markdown, matching the
  dashboard.
- Below that: a multiline note field and two buttons.
  - **Pass** sends the note if one was written, otherwise `null`.
  - **Fail** stays disabled until the note has non-whitespace text,
    mirroring the server rule.
- After a successful verdict the app goes back to the queue and
  refreshes it. A server `detail` is shown inline, and the note is kept.
- The check is read from the cached queue (there is no
  `GET /api/tasks/{id}`). If a refresh removes it (someone else gave a
  verdict), the screen says so and offers "Back to queue".

## Code layout

- `mobile/src/api.ts`: one small client. `connect(conn)`,
  `listTasks(conn)` and `setVerdict(conn, id, verdict, note)`, with typed
  errors `Unreachable | Unauthorized | ServerError(detail)`. It's the only
  place that knows headers, cookies and the redirect rule.
- `mobile/src/connection.ts`: load, save and clear the saved connection.
- `mobile/src/types.ts`: `Task` subset (id, title, path, what_to_check,
  status, feature, priority).
- `mobile/app/`: Expo Router screens `index` (redirects to connect or
  queue), `connect`, `queue`, `check/[id]`, plus a small queue context so
  the check screen can read the cached list.

## Testing

- Jest unit tests for `api.ts` with a mocked `fetch`: headers and cookie
  on every call, the 403/401/redirect-to-login/non-JSON → `Unauthorized`
  mapping, network error → `Unreachable`, `{detail}` → `ServerError`,
  and the verdict body shape.
- Fail-button enablement covered as a pure function test.
- On-device behaviour (Local Network prompt, cleartext, polling, both
  platforms) is filed as eyeball checks once the first builds are
  installed.

## Risks

- **iOS cookie store vs a hand-set `Cookie` header.** NSURLSession can
  override a manual `Cookie` header with its own cookie jar, which
  `POST /login` also fills. Both carry the same token, so this should be
  harmless. If it misbehaves, the fallback is to drop the manual header
  and rely on the cookie set by `/login`, with `connect` re-run on
  `Unauthorized`. Verified on the first iOS build.
- **EAS free-tier queue** can take an hour or more in the evening. Builds
  are started with `--no-wait` and polled.
- **Port fallback:** if 7317 was busy the server listens on 57317. The
  port field covers this; the default stays 7317.
