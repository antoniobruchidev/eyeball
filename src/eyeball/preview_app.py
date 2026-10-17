"""Serves agent-authored HTML documents, and nothing else.

This app deliberately exposes no API routes. Everything it returns was
written by a coding agent, so it runs on its own origin with a CSP that
forbids outbound calls — an agent must not be able to reach the dashboard
API from inside a document a human opened in order to look at it.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import config, docsources, mdrender, remoteauth, store
from .errors import NotFound

# A hostname we are willing to echo back inside a response header: a DNS name
# or IPv4 literal, or a bracketed IPv6 literal. Anything else — whitespace,
# a slash, a stray control character — would either build a directive the
# browser silently drops or smuggle something into the header, so it is
# refused and the literal loopback pair is used instead.
_SAFE_HOST = re.compile(r"^(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:.]+\])$")


def hostname_of(host_header: str | None) -> str | None:
    """The hostname part of a `Host` header, or None if it is unusable.

    The preview server's own port is stripped: the caller pairs the
    hostname with the *dashboard* port, which is the origin doing the
    framing.
    """
    if not host_header:
        return None
    host = host_header.strip()
    if host.startswith("["):  # [::1]:7318
        end = host.find("]")
        if end == -1:
            return None
        hostname, rest = host[: end + 1], host[end + 1:]
        if rest and not rest.startswith(":"):
            return None
    else:
        hostname, _, port = host.partition(":")
        if ":" in port:  # more colons than a host:port can have
            return None
    return hostname if _SAFE_HOST.match(hostname) else None


def build_csp(dashboard_port: int, host_header: str | None = None) -> str:
    """Content-Security-Policy for a preview response.

    connect-src blocks fetch/XHR/WebSocket/EventSource/sendBeacon.
    form-action blocks the submission path connect-src does NOT cover.

    frame-ancestors is built from the configured dashboard port and from the
    hostname this very request was made to, because `eyeball serve --host`
    can bind both servers to something that is neither `localhost` nor
    `127.0.0.1`. Browsing the dashboard at http://192.168.1.5:7317 then
    frames http://192.168.1.5:7318/p/…, and a hardcoded loopback pair makes
    the browser refuse to render it: blank pane, healthy server, nothing in
    any log.

    Deriving it from `Host` is safe because a browser sets that header from
    the URL it fetched, not from the framing page: an attacker page framing
    http://127.0.0.1:7318/p/1 still produces
    `frame-ancestors http://127.0.0.1:7317`, which excludes them. A missing
    or malformed header falls back to the loopback pair rather than emitting
    a broken directive.

    An https dashboard (TLS mode) frames over https, so the request's hostname
    is listed under both schemes.
    """
    ancestors = [f"http://localhost:{dashboard_port}",
                 f"http://127.0.0.1:{dashboard_port}"]
    hostname = hostname_of(host_header)
    if hostname is not None:
        # Both schemes: in TLS mode the dashboard is https on the tailnet
        # name, while loopback stays http (see cli._listeners).
        own = [f"http://{hostname}:{dashboard_port}", f"https://{hostname}:{dashboard_port}"]
        ancestors = [o for o in own if o not in ancestors] + ancestors
    return "; ".join(
        (
            "default-src 'self' https: data:",
            "script-src 'unsafe-inline' 'unsafe-eval' https: data:",
            "style-src 'unsafe-inline' https: data:",
            "img-src https: data: blob:",
            "font-src https: data:",
            "connect-src 'none'",
            "form-action 'none'",
            "frame-ancestors " + " ".join(ancestors),
        )
    )


def create_preview_app(
    eyeball_dir: Path,
    dashboard_port: int,
    home: Path | None = None,
    remote_token: str | None = None,
    tester_token: str | None = None,
    probe_token: str | None = None,
    keyring: remoteauth.Keyring | None = None,
    devices=None,
) -> FastAPI:
    eyeball_dir = Path(eyeball_dir)
    db = config.db_path(eyeball_dir)
    # openapi_url=None (alongside docs_url/redoc_url=None) keeps the raw
    # schema route from existing at all — not just hidden behind a UI. A
    # machine-readable listing of everything on this origin is precisely
    # what an app with nothing worth reaching must not have.
    app = FastAPI(
        title="Eyeball Previews", docs_url=None, redoc_url=None, openapi_url=None
    )

    if keyring is None and remote_token is not None:
        keyring = remoteauth.Keyring(
            eyeball_dir, remote_token, tester_token, probe_token
        )
    app.state.keyring = keyring
    if keyring is not None:
        # Innermost lock: added *before* _security_headers is registered
        # below, so it ends up wrapped BY that middleware, not wrapping
        # it. RemoteAuthMiddleware's refusal responses (303/401/login
        # page) are sent directly — they never call the inner app — so if
        # this were outermost those refusals would bypass
        # _security_headers entirely and ship without CSP/nosniff/
        # no-store. Innermost means every response this layer emits,
        # including refusals, still exits through the hardening stamp
        # below. None means the layer does not exist — loopback-only
        # deployments are byte-identical to before.
        app.add_middleware(
            remoteauth.RemoteAuthMiddleware,
            keyring=keyring,
            devices=devices,
            # The preview origin only ever admits devices the dashboard
            # already knows: it serves agent-written pages, so it is the
            # last place a stranger should be able to add itself to the
            # owner's waiting list.
            may_mint=False,
        )

    # Headers are stamped here, once, for every response this app returns —
    # success, 404, or anything added later — rather than being something
    # each handler has to remember to opt into. That is what let
    # /openapi.json ship unhardened before this fix: hardening was
    # per-instance, not per-class. Registered after the remote-auth lock
    # above so it is outermost and still stamps that layer's own refusal
    # responses.
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        # Per request, not per app: frame-ancestors depends on the hostname
        # this request was made to, which --host makes variable.
        response.headers["Content-Security-Policy"] = build_csp(
            dashboard_port, request.headers.get("host")
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound):
        return PlainTextResponse(str(exc), status_code=404)

    def _render(request: Request, task_id: int, version: int | None) -> HTMLResponse:
        conn = store.connect(db)
        try:
            store.require_visible(
                conn, task_id,
                remoteauth.may_see_probes(remoteauth.role_of(request.scope)),
            )
            preview = store.get_preview(conn, task_id, version)
        finally:
            conn.close()
        return HTMLResponse(preview["html"])

    @app.get("/p/{task_id}", response_class=HTMLResponse)
    def latest(task_id: int, request: Request):
        return _render(request, task_id, None)

    @app.get("/p/{task_id}/{version}", response_class=HTMLResponse)
    def at_version(task_id: int, version: int, request: Request):
        return _render(request, task_id, version)

    @app.get("/doc/{doc_id}", response_class=HTMLResponse)
    def doc(doc_id: str):
        """One authorized markdown doc, rendered. Same origin, same jail,
        same reasoning as /p/: agent-authored content renders here and
        only here. Resolution is a fresh discovery pass — ids are derived
        state, so a deleted file 404s instead of serving a ghost."""
        found = docsources.find_doc(eyeball_dir, doc_id, home=home)
        if found is None:
            raise NotFound(f"no doc {doc_id!r}; it may have been removed")
        try:
            text = Path(found["path"]).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            # UnicodeDecodeError is a ValueError, not an OSError: without
            # this, one bad byte in a memory file 500s the route instead of
            # 404ing like any other unreadable doc — same path-free message.
            raise NotFound(f"could not read the doc {doc_id!r}") from exc

        siblings = {}
        for entry in found["group"]["docs"]:
            name = Path(entry["path"]).name
            siblings[name] = f"/doc/{entry['id']}"          # one.md
            siblings[Path(name).stem] = f"/doc/{entry['id']}"  # wikilink stem
            if entry["kind"] == "memory" and entry["title"]:
                siblings[entry["title"]] = f"/doc/{entry['id']}"

        return HTMLResponse(
            mdrender.render_page(found["title"], text, siblings.get)
        )

    return app
