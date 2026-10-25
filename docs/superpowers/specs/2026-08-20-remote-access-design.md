# Remote access: token auth for non-loopback binds

Date: 2026-08-20
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - Tokens can be rotated with `POST /api/tokens/{kind}/rotate`, and new devices wait for approval behind an expiring device cookie (2026-10-17 devices, sharing, room).
> - TLS is supported with `--tls-cert`/`--tls-key` (2026-10-14 voice input).

## Problem

The dashboard is loopback-only in practice: the guard header is CSRF
protection, not authentication, so `--host 0.0.0.0` hands verdicts, service
buttons, env secrets and the screener to anyone who can reach the port. The
human wants to clear the queue from their phone. The transport is theirs
(Tailscale/WireGuard encrypts the path); eyeball's job is the lock.

## What we are building

Token authentication that activates exactly at the new door:

- **Loopback stays trusted.** A request arriving over 127.0.0.1/::1 never
  sees a token prompt. Every existing flow — desktop browser, screener
  browser, `ensure_service`, the owned window, all tests — is untouched.
- **Everything else authenticates.** With a non-loopback bind, every route
  on BOTH apps (dashboard and preview/doc origin) requires a valid session
  cookie, except the login flow itself. SSE, screenshots, docs, the env
  editor — everything: the env editor serves secrets, so "everything" is
  the only defensible scope.

## Token and login

- First non-loopback `serve` generates `secrets.token_urlsafe(32)`, stores
  it at `.eyeball/remote_token` (created 0600), reuses it thereafter.
  Rotation = delete the file. Serve prints the login URL once at startup:
  `http://<host>:<port>/login?token=<token>`.
- `GET /login?token=…` with the right token sets the cookie and redirects
  to `/`. `GET /login` without one serves a minimal page with a single
  input that POSTs the token (`POST /login`, form-encoded) — the typing
  path for when the printed URL isn't at hand. Wrong token → the login
  page again, 403, no oracle beyond wrong/right.
- The cookie: `HttpOnly`, `SameSite=Lax`, `Path=/`, the token itself as
  value, compared constant-time (`secrets.compare_digest`). Cookies are
  host-scoped, not port-scoped, so one login covers the preview origin
  too — the dashboard's iframes authenticate for free. No expiry in v1;
  the cookie lives until the browser drops it or the token rotates.
- The preview app serves the same login handling (shared middleware), so
  a deep link to a doc or preview from a fresh remote browser lands on
  the login page rather than a bare 401.

## Mechanism

- A new module owns it: token load/create, and one raw-ASGI middleware
  class (the `_NosniffMiddleware` pattern — `BaseHTTPMiddleware` would
  strangle the SSE stream) installed on both apps **only when a token is
  configured**. `create_app`/`create_preview_app` gain
  `remote_token: str | None = None`; None means the middleware is absent
  and behavior is byte-identical to today. `cmd_serve` passes the token
  exactly when the bind is non-loopback.
- Loopback detection reads the ASGI `scope["client"]` address. The test
  client's synthetic address is non-loopback, which is a feature: auth
  tests construct apps with a token and exercise the remote path with no
  contortions, while every existing test constructs apps without one.

## Honesty notes (for the README)

- The token file sits in the repo, readable by any local agent — which
  grants it nothing new: a local agent can already `curl` loopback with
  the header. The token's threat model is the network, not the machine.
- Eyeball still speaks plain HTTP. The token is a lock, not a cloak: on an
  untrusted network it travels visibly. The supported posture is a
  Tailscale/WireGuard path (or any TLS tunnel); binding to a hostile
  network without one is the same class of choice the README already
  documents for `--host`.
- The guard header keeps its CSRF role unchanged; the cookie is
  authentication layered on top, not a replacement.

## Deliberately not in v1

- TLS in eyeball, user accounts, token rotation UI, cookie expiry.
- Mobile-tuned layout (it renders; the grid is desktop-shaped — follow-up
  if remote use sticks).
- Rate limiting on login attempts (tailnet exposure; revisit if the
  posture changes).

## Testing

- Token: created 0600, reused across loads, rotated by deletion.
- Middleware (both apps): loopback client passes with no cookie;
  non-loopback without cookie → login redirect/403 for API paths;
  `/login?token=` sets cookie + redirects; POST form path; wrong token
  refused; cookie'd requests pass everywhere incl. SSE headers and the
  preview/doc routes; constant-time compare used.
- None-token apps: middleware absent, existing suites untouched and
  green (the regression proof is the whole existing suite).
- cli: non-loopback bind generates/prints; loopback bind does not.
