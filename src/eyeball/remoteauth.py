"""Token auth for non-loopback binds. Loopback is trusted, as ever.

The guard header stays what it always was — CSRF protection — and this
layer is authentication on top, active only when serve binds beyond
loopback and constructs the apps with a token. Raw ASGI, not
BaseHTTPMiddleware: /api/events is an infinite stream and the nosniff
middleware already documents that lesson.

The token file lives in the repo, readable by any local agent — which
grants it nothing new; a local agent can already curl loopback with the
header. The token's threat model is the network, not the machine.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from urllib.parse import parse_qs

COOKIE = "eyeball_remote"
LOGIN_PATH = "/login"
MAX_LOGIN_BODY = 4096

_LOGIN_PAGE = b"""<!doctype html>
<html><head><meta charset="utf-8"><title>Eyeball login</title>
<style>body{font:16px system-ui;display:grid;place-items:center;
min-height:100vh;margin:0}form{display:flex;gap:8px}
input{font:inherit;padding:6px 10px}</style></head>
<body><form method="post" action="/login">
<input type="password" name="token" placeholder="remote token" autofocus>
<button>open</button></form></body></html>
"""


def load_or_create_token(eyeball_dir: Path) -> str:
    path = Path(eyeball_dir) / "remote_token"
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


def _cookie_value(scope) -> str:
    for name, value in scope.get("headers") or []:
        if name == b"cookie":
            for part in value.decode("latin-1").split(";"):
                key, _, val = part.strip().partition("=")
                if key == COOKIE:
                    return val
    return ""


async def _respond(send, status, headers, body=b""):
    await send({"type": "http.response.start", "status": status,
                "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _set_cookie_headers(token: str) -> list:
    cookie = (f"{COOKIE}={token}; HttpOnly; SameSite=Lax; Path=/"
              .encode("latin-1"))
    return [(b"location", b"/"), (b"set-cookie", cookie)]


class RemoteAuthMiddleware:
    def __init__(self, app, token: str):
        if not token:
            raise ValueError("RemoteAuthMiddleware requires a non-empty token")
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if client and client[0] in ("127.0.0.1", "::1"):
            await self.app(scope, receive, send)
            return
        if scope.get("path") == LOGIN_PATH:
            await self._login(scope, receive, send)
            return
        if secrets.compare_digest(_cookie_value(scope), self.token):
            await self.app(scope, receive, send)
            return
        if scope.get("method") == "GET":
            await _respond(send, 303, [(b"location", LOGIN_PATH.encode())])
        else:
            await _respond(send, 401,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"remote access requires login")

    async def _login(self, scope, receive, send):
        supplied = ""
        if scope.get("method") == "GET":
            query = parse_qs((scope.get("query_string") or b"").decode())
            values = query.get("token")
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
            form = parse_qs(body.decode("utf-8", "replace"))
            supplied = (form.get("token") or [""])[0]
        if supplied and secrets.compare_digest(supplied, self.token):
            await _respond(send, 303, _set_cookie_headers(self.token))
        else:
            await _respond(send, 403,
                           [(b"content-type", b"text/plain; charset=utf-8")],
                           b"wrong token")
