# Remote access

`eyeball serve` binds `127.0.0.1` by default. Loopback is trusted and none
of this page applies. Binding `--host 0.0.0.0` turns on a login token,
because a dashboard that can clear your queue is now reachable from more
than the machine it runs on. Back to the [README](../README.md).

## Contents

- [Binding](#binding)
  - [The supported setup](#the-supported-setup)
  - [Why not a specific address](#why-not-a-specific-address)
- [The login token](#the-login-token)
  - [The printed URLs](#the-printed-urls)
  - [Logging in](#logging-in)
  - [Rotating the token](#rotating-the-token)
- [Allowed host names](#allowed-host-names)
  - [The Host check](#the-host-check)
  - [Adding a name](#adding-a-name)
- [Approving devices](#approving-devices)
  - [A new device](#a-new-device)
  - [Forget and rotate](#forget-and-rotate)
  - [Who never needs approval](#who-never-needs-approval)
- [Pairing every repo on this host](#pairing-every-repo-on-this-host)
- [Before you expose it](#before-you-expose-it)
  - [The token file](#the-token-file)
  - [Plain HTTP](#plain-http)
  - [The guard header](#the-guard-header)
  - [With the terminal on](#with-the-terminal-on)
  - [The terminal password](#the-terminal-password)

## Binding

### The supported setup

Bind `--host 0.0.0.0` behind a private, encrypted path: Tailscale,
WireGuard or any TLS tunnel. The tunnel provides the encryption, and
eyeball's token is the lock on the door at the end of it. Reach the
dashboard over the tunnel at whatever address it gives you (a Tailscale
box's `100.x.x.x` address, say). The token guards every client that isn't
loopback, tunnel or not.

Let your firewall or tailnet ACLs limit who can reach it, not a narrower
bind address.

### Why not a specific address

Binding one non-loopback IP, such as `--host 100.x.x.x`, is not supported
in plain HTTP mode. It unbinds `127.0.0.1` entirely, and three local
features need something listening there:

- the [screener's](screener.md) browser, which loads preview URLs over
  loopback
- `ensure_service`, which probes loopback to find services eyeball already
  started
- the [owned window](serving.md#the-owned-browser-window), which connects
  to `--host` directly and would otherwise land on the login page after
  every restart

`--host 0.0.0.0` keeps the loopback listener next to the public one, so all
three keep working. The supported way to get a specific bind is
[TLS mode](tls.md), which keeps its own plain HTTP listener on loopback.

## The login token

### The printed URLs

On a non-loopback bind, `serve` loads or creates `.eyeball/remote_token`
(written `0600` from the first byte, reused across restarts) and prints a
login URL next to the dashboard and preview URLs:

```
Eyeball dashboard on http://0.0.0.0:7317
Previews served on   http://0.0.0.0:7318
remote login:        http://0.0.0.0:7317/login?token=…
```

`0.0.0.0` means "every interface on this machine", not an address anything
can dial. Use the tailnet or tunnel address instead. When the machine is on
Tailscale, `serve` prints its `100.x.y.z` address in place of `0.0.0.0` for
you, and with [`--allowed-host`](#adding-a-name) it prints that name.

Mind the scheme: eyeball speaks plain **http** unless [TLS](tls.md) is on.
A browser that quietly upgrades to `https` reaches nothing, and the serve
log shows `Invalid HTTP request received`, not a refusal from eyeball.

### Logging in

Opening the login URL, or pasting the token into the form at `/login`, sets
one cookie that covers both the dashboard and the preview port. Cookies
aren't port-scoped, and the two ports already share a browser tab.

Each server names its cookies after its own server id
(`eyeball_remote_<id>`, and `eyeball_device_<id>` for the
[device approval](#approving-devices)). Several dashboards on one host
name share the browser's cookies, so with shared names, logging in or
pairing on one would sign you out of the others.

A request with neither the cookie nor a `token=` is sent to `/login` on GET
and refused on anything else. Loopback clients skip all of this.

### Rotating the token

Delete `.eyeball/remote_token` and restart `serve`. The next non-loopback
bind writes a fresh token, and every cookie issued against the old one
stops working. To rotate from the dashboard instead, see
[Forget and rotate](#forget-and-rotate).

## Allowed host names

### The Host check

Eyeball checks the `Host` header on every request, terminal or not, and
refuses names it doesn't serve under. This is the only defence against DNS
rebinding: a page you visit points its own domain at this machine, and the
browser then treats it as same-origin with eyeball. Loopback needs no
login, so without the check that page could read and pass your queue, read
your tracked source through the [Files](files.md) routes, and, with
`--terminal`, run commands.

By default only loopback names, the host you bound to and IP literals are
accepted. So reach a remote dashboard by IP (`http://100.x.y.z:7317`), not
by a MagicDNS, tunnel or other DNS name, unless you add it. A name not on
the list gets `421 Misdirected Request`.

### Adding a name

`--allowed-host` (repeatable) adds exact names to the list:

```bash
eyeball serve --host 0.0.0.0 --allowed-host yourbox.tailnet.ts.net
```

This is no weaker than the IP-only default: rebinding needs a domain the
attacker controls, and that is never the name you typed on your own
command line. Matching is exact only, with no wildcards and no `*.ts.net`.
An empty or wildcard-looking value makes `serve` refuse to start.

The first name also replaces a wildcard bind in the printed URLs, which
saves rewriting them by hand on a phone:

```
Eyeball dashboard on http://yourbox.tailnet.ts.net:7317
Previews served on   http://yourbox.tailnet.ts.net:7318
remote login:        http://yourbox.tailnet.ts.net:7317/login?token=…
```

A specific `--host` is an address you chose and can dial, so it is printed
as you typed it.

## Approving devices

### A new device

A valid token isn't enough from another machine: each browser or phone
must also be approved. The first time a device shows a good token, it waits
on a "Waiting for the owner" page, and the Devices panel on the dashboard
lists it as pending (with a push to your phone if
[Buzz](phone-and-claude.md#turning-buzzes-off) is on). Name it and choose
**Allow**, or **Deny** to keep it out. On a server started with
`--terminal`, Allow from a remote device needs the
[terminal unlock](terminal.md#what-is-gated). Deny does not.

A device that returns after ten minutes of silence is mentioned in the
panel.

### Forget and rotate

- **Forget** removes a device and cuts any stream it has open. It must be
  approved again to return. It also ends that device's terminal unlock.
- **Rotate** makes a new token of one kind (owner, tester or probe), shows
  it once, and forgets that kind's other devices. Everyone else on the old
  token is signed out. The device you rotated from stays signed in.

### Who never needs approval

- Scanning the dashboard's [Connect phone](mobile-app.md#scan-the-qr-code)
  QR code approves that phone automatically. The code in the link works
  once and expires after ten minutes. Nothing else is approved without you.
- Requests from this machine, or through a tunnel that forwards from
  localhost, count as loopback. They are the owner and are never asked.
  Use a tunnel that connects from its own address (Tailscale, WireGuard),
  not a reverse proxy on this host, or every visitor becomes the owner.

## Pairing every repo on this host

Each repo runs its own server on its own port, so each would need its own
QR code. On this machine, one link can pair them all:

```bash
eyeball pair-all                  # every eyeball server running on this host
eyeball pair-all --host my-box    # name the host the phone should dial
```

It prints the repos it included, the ones it skipped and why, and the
link. There is no terminal QR; the dashboard's **Connect phone** shows one
when you tick **All repos on this host**. That box appears only on this
machine, and it lists skipped repos too. When too many repos would
overflow a QR, it says "Too many repos for one code" and you use the CLI
link instead.

Each `serve` writes `{repo, port, pid}` to
`~/.config/eyeball/servers/<port>.json` (`$XDG_CONFIG_HOME` is honoured) and
removes it on exit. A file whose process is gone is ignored. That is how
the command finds the others.

A repo is skipped, with a reason, when it:

- listens on this machine only
- has device approval off
- is not answering

Pair codes are one-time and last ten minutes, as for a single repo.

The route behind this is refused to any remote caller. A tunnel that
forwards to `127.0.0.1` counts as this machine, so anyone coming through
one can produce this link, and it carries every repo's owner token. See
[Security](security.md#pair-all-repos-is-a-loopback-action).

## Before you expose it

### The token file

The token file sits in the repo, readable by any local agent. That grants
nothing new: a local agent can already `curl` loopback with the same guard
header the dashboard's mutating endpoints require. The token protects
against the network, not the machine.

### Plain HTTP

Without [TLS](tls.md), eyeball speaks plain HTTP. The token is a lock, not
encryption: on an untrusted network it travels in the clear. Pair it with
Tailscale, WireGuard or a TLS tunnel.

### The guard header

The guard header keeps its CSRF role. The login cookie is authentication
on top of it, not a replacement.

### With the terminal on

With [`--terminal`](terminal.md), the token guards a shell on this machine,
not just a review queue. Two things follow:

- A tailnet ACL restricting who can reach the dashboard's port is no
  longer optional. A tailnet is a device perimeter, not a person
  perimeter, and by default every node you own can reach every port on
  every other one.
- Never point `tailscale funnel` at this port. `tailscale serve` keeps
  traffic inside the tailnet; `funnel` puts it on the public internet with
  the token as the only lock left.

### The terminal password

With `--terminal` on, a remote device also needs the
[terminal password](terminal.md#the-remote-lock) before it can use the
shell, voice, Connect phone, Allow or Rotate, and before it can start or
stop a [service](services.md) or read or change its env file. Without one
set, those are refused to every remote device. Set it with
`eyeball terminal-password`.
Loopback is never asked.
