"""Token auth for non-loopback binds. Loopback is trusted, as ever.

The guard header stays what it always was — CSRF protection — and this
layer is authentication on top, active only when serve binds beyond
loopback and constructs the apps with a token. It covers both http and
websocket scopes — a websocket handshake gets the same loopback/cookie
check, refused with a policy-violation close rather than a redirect when
it fails. Raw ASGI, not BaseHTTPMiddleware: /api/events is an infinite
stream and the nosniff middleware already documents that lesson.

The token file lives in the repo, readable by any local agent — which
grants it nothing new; a local agent can already curl loopback with the
header. The token's threat model is the network, not the machine.

A second, optional tester token resolves to a restricted role; see
`tester_may`. A third, optional probe token is a second restricted role
held to the very same allowlist.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path
from urllib.parse import parse_qs

COOKIE = "eyeball_remote"
LOGIN_PATH = "/login"
MAX_LOGIN_BODY = 4096
TESTER_TOKEN_FILE = "tester_token"
PROBE_TOKEN_FILE = "probe_token"

OWNER = "owner"
TESTER = "tester"
PROBE = "probe"
# Roles held to `tester_may`; one predicate, one refusal.
RESTRICTED = frozenset({TESTER, PROBE})
# A dedicated scope key, not scope["state"]: that dict is seeded from
# lifespan state and is not this layer's to write into.
ROLE_KEY = "eyeball_role"
TESTER_REFUSAL = b"not available with the tester token"

_LOGIN_PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><title>Eyeball login</title>
<style>body{font:16px system-ui;display:grid;place-items:center;
min-height:100vh;margin:0}form{display:flex;gap:8px}
input{font:inherit;padding:6px 10px}</style></head>
<body><form method="post" action="/login">
<input type="password" name="token" placeholder="remote token" autofocus>
<button>open</button></form></body></html>
"""


def load_or_create_token(eyeball_dir: Path, filename: str = "remote_token") -> str:
    path = Path(eyeball_dir) / filename
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    # 0600 from the first byte — mkstemp-style discipline, same reasoning
    # as the env writer: never a window where the secret is wider than it
    # ends up.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token + "\n")
    return token


_COOKIE_NAME_BYTES = COOKIE.encode()


def _cookie_value(scope) -> bytes:
    """The raw cookie bytes, never decoded.

    Cookie values are compared byte-for-byte against the token, so this
    stays in bytes end-to-end — no `latin-1`/`utf-8` decode of the value
    half, which is exactly the step that used to turn a non-ASCII cookie
    into a `compare_digest` TypeError (500) instead of an ordinary
    refusal.
    """
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            for part in value.split(b";"):
                key, _, val = part.strip().partition(b"=")
                if key == _COOKIE_NAME_BYTES:
                    return val
    return b""


async def _respond(send, status, headers, body=b""):
    await send({"type": "http.response.start", "status": status,
                "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _set_cookie_headers(token: str) -> list:
    cookie = (f"{COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/"
              .encode("latin-1"))
    return [(b"location", b"/"), (b"set-cookie", cookie)]


def role_of(scope) -> str:
    """Who this request is. Absent means no lock is installed (a loopback
    bind) or the client is loopback — both of which are the owner."""
    return scope.get(ROLE_KEY, OWNER)


# Everything a tester may reach under /api, as (method, fullmatch). Deny by
# default: a route added later is closed to testers until it is listed
# here, and tests/test_tester_access.py fails until it is classified.
_TESTER_API = tuple((method, re.compile(pattern)) for method, pattern in (
    ("GET", r"/api/tasks"),
    ("GET", r"/api/tasks/\d+/preview/\d+"),
    ("POST", r"/api/tasks/\d+/verdict"),
    ("GET", r"/api/config"),
    ("GET", r"/api/events"),
    ("GET", r"/api/screener"),
    ("GET", r"/api/docs"),
    ("GET", r"/api/screenings/\d+/shot/[^/]+"),
    ("GET", r"/api/services"),
    ("GET", r"/api/services/[^/]+/logs"),
))
# Outside /api a tester may GET pages and assets — except FastAPI's own
# schema and docs, which list every owner route by name.
# DOTALL because `.` skips "\n" and Starlette's route regexes end in `$`,
# which matches before a trailing newline: "/api/x\n" must not slip past
# this fullmatch yet still reach the owner route.
_NEVER_FOR_TESTER = re.compile(
    r"/api(/.*)?|/docs(/.*)?|/redoc(/.*)?|/openapi\.json", re.DOTALL
)
# Control characters never belong in a path a tester may use; refusing them
# up front also covers the `[^/]+` segments in _TESTER_API.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def may_see_probes(role: str) -> bool:
    """Deny by default: only the owner and the probe token see probe tasks."""
    return role in (OWNER, PROBE)


def may_use_voice(role: str) -> bool:
    """Owner only today. The dashboard "room" will widen this, here and
    nowhere else: the voice endpoint and /api/config both ask this."""
    return role == OWNER


def may_hear_replies(role: str) -> bool:
    """Owner only today; widened for the dashboard "room", here and nowhere else."""
    return role == OWNER


def tester_may(method: str | None, path: str) -> bool:
    """Whether the tester token opens this request. A websocket has no
    method, so it never matches: the terminal is the one websocket there
    is, and a tester never gets it."""
    if _CONTROL_CHARS.search(path):
        return False
    if method == "HEAD":
        method = "GET"
    for allowed, pattern in _TESTER_API:
        if method == allowed and pattern.fullmatch(path):
            return True
    return method == "GET" and not _NEVER_FOR_TESTER.fullmatch(path)


class RemoteAuthMiddleware:
    def __init__(
        self,
        app,
        token: str,
        tester_token: str | None = None,
        probe_token: str | None = None,
    ):
        if not token:
            raise ValueError("RemoteAuthMiddleware requires a non-empty token")
        if tester_token is not None and (not tester_token or tester_token == token):
            # Equal tokens would make every owner a tester or the reverse,
            # depending on which comparison ran first.
            raise ValueError("the tester token must be non-empty and differ from the owner token")
        if probe_token is not None and (
            not probe_token or probe_token == token or probe_token == tester_token
        ):
            raise ValueError(
                "the probe token must be non-empty and differ from the owner and tester tokens"
            )
        self.app = app
        self.token = token
        self.tester_token = tester_token
        self.probe_token = probe_token
        # Precomputed once: every comparison against supplied credentials
        # (cookie, login query, login form) happens in bytes, never str —
        # `secrets.compare_digest` raises TypeError on a str argument that
        # is not pure ASCII, and a remote client controls all three of
        # those inputs.
        self._token_bytes = token.encode()
        self._tester_bytes = tester_token.encode() if tester_token else None
        self._probe_bytes = probe_token.encode() if probe_token else None

    def _role_for(self, supplied: bytes) -> str | None:
        """The role these credential bytes carry, or None. The owner wins."""
        if not supplied:
            return None
        if secrets.compare_digest(supplied, self._token_bytes):
            return OWNER
        if self._tester_bytes is not None and secrets.compare_digest(
            supplied, self._tester_bytes
        ):
            return TESTER
        if self._probe_bytes is not None and secrets.compare_digest(
            supplied, self._probe_bytes
        ):
            return PROBE
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if client and client[0] in ("127.0.0.1", "::1"):
            scope[ROLE_KEY] = OWNER
            await self.app(scope, receive, send)
            return
        # http-only, and ahead of the cookie check, exactly where the
        # baseline had it: a client that already holds a valid cookie
        # must still be able to revisit /login (the README tells people
        # to open http://host:port/login?token=... and a re-visit while
        # still logged in is ordinary, not an edge case) and get the
        # login page / query-token handling, not a 404 from whatever the
        # inner app mounts at that path. The `scope["type"] == "http"`
        # guard is what keeps a websocket handshake to /login out of
        # _login — a websocket scope has no "method" key, and _login's
        # fallback branch assumes one.
        if scope["type"] == "http" and scope.get("path") == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        role = self._role_for(_cookie_value(scope))
        if role in RESTRICTED and not tester_may(scope.get("method"), scope.get("path", "")):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await _respond(send, 403,
                               [(b"content-type", b"text/plain; charset=utf-8")],
                               TESTER_REFUSAL)
            return
        if role is not None:
            scope[ROLE_KEY] = role
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            # A websocket handshake has no 303 to be bounced with and no
            # login form to render: browsers surface neither. Refuse it as
            # a policy violation and let the page ask the human to log in.
            #
            # This branch is why the terminal is not the one unauthenticated
            # door in the house: without it every non-http scope sailed
            # past this layer untouched.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope.get("method") == "GET":
            await _respond(send, 303, [(b"location", LOGIN_PATH.encode())])
        else:
            await _respond(send, 401,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"remote access requires login")

    async def _login(self, scope, receive, send):
        # Bytes end-to-end here too: `parse_qs` accepts (and, given bytes
        # input, returns) bytes natively, so neither the query string nor
        # the POST body is ever decoded as text. That is what keeps a raw
        # high byte or a truncated multibyte sequence from raising
        # UnicodeDecodeError before the ordinary wrong-token refusal path
        # ever gets a chance to run.
        supplied = b""
        if scope.get("method") == "GET":
            query = parse_qs(scope.get("query_string") or b"")
            values = query.get(b"token")
            if not values:
                await _respond(send, 200,
                               [(b"content-type", b"text/html; charset=utf-8")],
                               _LOGIN_PAGE)
                return
            supplied = values[0]
        elif scope.get("method") == "POST":
            body = b""
            while True:
                message = await receive()
                body += message.get("body", b"")
                if len(body) > MAX_LOGIN_BODY:
                    # Stop reading immediately — don't buffer an attacker's
                    # arbitrarily large stream just to reject it. Same
                    # refusal as a wrong token: no new oracle.
                    await _respond(send, 403,
                                   [(b"content-type",
                                     b"text/plain; charset=utf-8")],
                                   b"wrong token")
                    return
                if not message.get("more_body"):
                    break
            form = parse_qs(body)
            supplied = (form.get(b"token") or [b""])[0]
        role = self._role_for(supplied)
        if role is not None:
            token = {OWNER: self.token, TESTER: self.tester_token,
                     PROBE: self.probe_token}[role]
            await _respond(send, 303, _set_cookie_headers(token))
        else:
            await _respond(send, 403,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"wrong token")
