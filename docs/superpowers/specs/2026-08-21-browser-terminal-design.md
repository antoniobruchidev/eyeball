# Browser terminal — design

Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The cap is 10 sessions, not 4, and finished kept sessions are evicted to make room (2026-10-21 interactive commands).
> - Sessions can run other commands in other directories: handed-over commands (2026-10-21 interactive commands).
> - After replay the pty is shrunk by one row and restored 0.25 s later, because a bare `SIGWINCH` does not repaint Claude.
> - There are more routes: replies, notices, handoffs and voice (2026-10-14 spoken replies, voice input; 2026-10-21 interactive commands).
> - The drawer is now `TerminalPanel.tsx` in a floating window; the height grip and peek are gone (2026-10-01 floating windows).

## What this is

`eyeball serve --terminal` adds a shell drawer to the dashboard: a full
interactive PTY in the project root, from which the human launches
`claude` (or anything else) without leaving the page they are reviewing
in. Sessions live on the server, so a session started on a laptop can be
picked up from a phone over the existing remote path, with the running
process none the wiser.

The dashboard already supervises long-lived children (`supervisor.py`)
and already launches `claude` headlessly (`screener.py`). This is neither
of those: it is an interactive terminal, which needs a PTY, a
bidirectional transport, and a terminal emulator in the browser.

## Non-goals

Stated so they do not creep in during implementation:

- No file upload or download.
- No multi-user identity. One human, whoever holds the cookie.
- No session sharing links.
- No persistence across `serve` restarts.
- **No new authentication mechanism.** The terminal inherits the
  dashboard's trust model exactly as it stands.

## Decisions taken, and what was rejected

**Full shell, not a Claude launcher.** A fixed-argv `claude` button was
considered and rejected: the human wants to run git, tests, and
one-off commands from the same place.

**No auth beyond the dashboard cookie.** mTLS client certificates,
WebAuthn passkeys, and an `ssh-keygen -Y sign` challenge flow were all
considered and rejected as YAGNI for a single-user dev box already
reached over Tailscale or WireGuard. A browser cannot use an SSH key
directly — no API reaches `ssh-agent` — so "SSH key auth" would have
meant one of those three substitutes. The tunnel already performs
key-based authentication before an HTTP byte moves; layering a second
key system inside eyeball to guard a shell that SSH could guard better
is not a trade worth making.

What is *not* skipped is the set of protections that are load-bearing
regardless of how strong the tunnel is — see Transport and auth. The
WebSocket origin problem in particular is a local-machine risk that
has nothing to do with remote access.

**Sessions die with `serve`.** Hosting sessions in `tmux` would have
bought survival across restarts and `tmux attach` from a real terminal,
at the cost of a system dependency and of inheriting tmux's scrollback
and resize semantics instead of defining them. Rejected: a terminal that dies
with eyeball is the less surprising rule. (Services are different:
`serve` leaves the services it supervises running when it stops.)

**`--terminal` is a CLI flag, never a `config.json` key.** Config is
readable and writable over HTTP; a config key would mean the shell
capability could be switched on by an HTTP request. The flag means only
whoever started `serve` decides.

## 1. Where the shell opens

The project root — `eyeball_dir.parent`, the same definition
`supervisor.py` and `docsources.py` already use.

This is not an implementation detail to be decided later. `eyeball init`
writes `.eyeball/`, `.claude/skills/eyeball/`, `.claude/settings.json`
and `.mcp.json` all under that one root (`install/setup.py`), so it is
where Claude's memory, its skills, its MCP registration and the git
checkout all live. One project, one place Claude runs.

Services are explicitly irrelevant here. A project may have many, and
some may live in other repositories entirely; their per-service `cwd` is
`supervisor`'s business. The terminal opens in the project root and
leaves the human to `cd` if they want to be elsewhere.

The child inherits `serve`'s environment with `TERM=xterm-256color` set,
and runs `$SHELL` (falling back to `/bin/bash`, then `/bin/sh`).

## 2. Session registry

New module `src/eyeball/terminal.py`, sibling to `supervisor.py` and
borrowing its vocabulary: explicit ownership, stated grace periods, and
comments that say what is *not* handled rather than implying it is.

A `Session` owns a `pty.openpty()` pair and a child spawned with
`start_new_session=True` and `os.login_tty` on the slave. The child must
be a session leader with a controlling terminal, or job control and
Ctrl-C do not work — which is most of the reason to use a PTY at all.
The master fd is registered with `loop.add_reader`, so output fans out
with no thread per session.

Each session holds:

- a **bounded ring buffer** (256 KB) of recent output, for replay on
  reattach;
- a set of attached client queues, each individually bounded — a client
  that stops draining is disconnected rather than allowed to stall the
  PTY for every other viewer;
- its current window size;
- an open audit log handle.

Two behaviours that are easy to get wrong:

**Replay can begin mid-escape-sequence.** Trimming a raw byte ring
buffer can cut a CSI sequence in half. xterm discards the fragment, but
a full-screen application could render wrongly from it. After replaying
the buffer to a newly attached client, the registry sends `SIGWINCH` to
the child's process group: Claude, vim, and anything else TUI-shaped
repaint in full on that signal, so the first complete frame after a
reattach is authoritative rather than reconstructed.

**Shutdown must be explicit.** Because each child is a session leader in
its own process group, it does *not* die when `serve` exits. The
registry SIGHUPs every session on shutdown and SIGKILLs after the same
5-second grace `supervisor` uses (`KILL_GRACE_SECONDS`). Without this,
"sessions die with serve" quietly becomes "orphaned shells accumulate
forever".

Session ids are `uuid.uuid4().hex[:12]` — opaque, non-guessable, short
enough to name a log file and a tab.

Limits: at most 4 concurrent sessions; a session with no attached client
and no output for 8 hours is reaped. A session whose child exits is kept
briefly so the browser can show the final output and exit status, then
removed.

## 3. Transport and auth

Four ordinary HTTP routes, each carrying `Depends(_from_the_dashboard)`
and therefore already covered by `RemoteAuthMiddleware` with no new
code:

    POST   /api/terminal/sessions             -> {id}
    GET    /api/terminal/sessions             -> list
    DELETE /api/terminal/sessions/{id}        -> kill
    POST   /api/terminal/sessions/{id}/ticket -> {ticket, expires_in}

Plus `WS /api/terminal/ws?ticket=...`.

**Why a ticket.** WebSocket handshakes are exempt from the same-origin
policy, and browser JavaScript cannot set a custom header on one. That
means `X-Eyeball-Dashboard` — the guard that currently protects the
whole dashboard from drive-by pages — *cannot* protect a WebSocket
endpoint. Loopback is trusted with no token by design, so a plain
authenticated-WebSocket design would make
`new WebSocket("ws://localhost:7317/api/terminal")` from any page the
human happens to have open a shell on their machine. No tunnel, no
token, no remote attacker required.

The ticket closes that: it is issued only by an ordinary HTTP POST,
which already requires the dashboard header *and*, remotely, the cookie.
A drive-by page can open the socket and can never obtain a ticket, so
the socket is inert to it. Tickets are `secrets.token_urlsafe`,
single-use, 10-second TTL, bound to one session id, compared with
`compare_digest`, and held in memory only.

Two further guards:

- `RemoteAuthMiddleware` learns `"websocket"` scopes: the same cookie
  check, refused with `websocket.close` code 1008. Today it early-returns
  on any scope that is not `"http"`, which would have left this the one
  unauthenticated door in the house.
- Origin check on the handshake: refuse when `Origin` is present and its
  host does not match `Host`. Defence in depth behind the ticket.

**Frame protocol.** Binary frames carry raw PTY bytes in both
directions. Text frames carry JSON control messages: `{"resize":
{"cols": n, "rows": n}}` upward, `{"exit": {"status": n}}` downward.
Keeping bytes out of JSON keeps the hot path free of encoding overhead.

## 4. Frontend

`web/src/components/TerminalDrawer.tsx` holds the view;
`web/src/lib/terminal.ts` holds the protocol client. Split that way
because jsdom cannot render xterm, so everything worth testing lives
outside the component. New dependencies: `@xterm/xterm`,
`@xterm/addon-fit`.

Opening the drawer when no session exists creates one; opening it when
sessions exist attaches to the most recently used, and a `+` on the tab
strip creates another up to the cap.

**Height** is dragged from the drawer's top edge, persisted in
`localStorage`, clamped between the peek row and 80vh. The fit addon
recomputes cols/rows on a 100 ms debounce and sends a resize frame.

**Peek.** A collapse button shrinks the drawer to a single row. This is
purely visual: the wrapper is clipped to one row's height and the inner
terminal is translated by `-cursorY * rowHeight`, updated on xterm's
cursor-move event. **The PTY is never resized to 1 row** — telling a
running Claude session it is one row tall would destroy the layout being
peeked at. Because the real terminal stays mounted under the clip,
typing still works while collapsed.

Which row to show resolves to one rule: the row the cursor is on. In a
Claude session that is the input line; in a bare shell it is the live
prompt.

**Mirroring.** Two attached clients see the same bytes and both can
type. The PTY takes the *smallest* attached client's size, so attaching
a phone reflows the laptop's view rather than wrapping unreadably on the
phone.

**Phone.** Below ~700 px the drawer opens full-height instead of as a
drawer. A small key bar supplies Esc, Tab, Ctrl, arrow keys and Ctrl-C:
phone keyboards have none of these, and without them Claude's TUI cannot
be driven at all, which would make the remote half of this feature a
claim rather than a capability.

**Hotkeys.** `App`'s global `j/k/p/f/o` handler already skips `INPUT`
and `TEXTAREA`, and xterm's input surface is a textarea, so they are
inert while the terminal has focus. This is pinned by a test rather than
left to luck.

## 5. Enablement, audit, limits

`eyeball serve --terminal`, default off. When off, the routes are not
registered at all — 404, not a refusal — and `GET /api/config` reports
`terminal: false` as a response-only field so the drawer does not
render. `ConfigBody` continues to reject the key on PUT, so the
capability cannot be switched on over HTTP.

Every session writes `.eyeball/logs/terminal-<id>.log`, mode 0600,
capped at 16 MB (after which writing stops and a marker line is
appended). The log records **output, not keystrokes**: output is the
honest record of what happened on screen, and logging input as well
would capture what the human types into non-echoing prompts. The log
still contains any secret that was ever *displayed*, and the README says
so in those words.

## 6. Testing

Python, against a fake shell in the style of `tests/fake_claude.py`:

- echo round-trip through the PTY;
- `stty size` in the child reflecting a resize ioctl;
- SIGHUP-then-SIGKILL on close, and no live children after shutdown;
- ring buffer trimming at its bound;
- the 4-session cap;
- ticket single-use, expiry, and wrong-session refusal;
- `TestClient.websocket_connect` for attach, input, output and exit;
- `test_remoteauth.py` extended for websocket scopes;
- routes absent when the flag is off.

Frontend, vitest over `lib/terminal.ts`: frame encode/decode, resize
debounce, peek-row arithmetic. No test attempts to render xterm.

## 7. Documentation

README gains a terminal section and one more honesty note in the remote
access chapter: with `--terminal`, the remote token stops guarding a
review queue and starts guarding a shell on the machine. A tailnet ACL
limiting who can reach the port stops being optional, and
`tailscale funnel` becomes something to never point at this port.

## 8. Files

New:

- `src/eyeball/terminal.py`
- `tests/test_terminal.py`, `tests/test_terminal_api.py`
- `web/src/components/TerminalDrawer.tsx`
- `web/src/lib/terminal.ts`, `web/src/lib/terminal.test.ts`

Changed:

- `src/eyeball/api.py` — routes, response-only config field
- `src/eyeball/remoteauth.py` — websocket scopes
- `src/eyeball/cli.py` — `--terminal`, shutdown hook
- `web/src/App.tsx`, `web/src/styles.css`
- `pyproject.toml` — declare `websockets` explicitly
- `web/package.json` — xterm
- `README.md`

## 9. Known rough edges

- Replay is a bounded window, not a log. A very chatty session loses its
  oldest output from the ring buffer; the audit log on disk is the
  complete record.
- Mirrored clients are not isolated views. Both see the same output and
  both can type.
- Attaching a small screen visibly reflows a large one, by design.
- The audit log contains whatever appeared on screen, secrets included.
