# Remote access

`eyeball serve` binds `127.0.0.1` by default. Loopback is trusted and none
of this page applies. Any other `--host` turns on a login token, because a
dashboard that can clear your queue is now reachable from more than the
machine it runs on. Back to the [README](../README.md).

One token and one approval per device cover every repo on the machine. With
[the repo manager](manager.md#from-other-devices) you turn this on once, in
its Settings, for all of them; everything below holds there too. `eyeball setup`
[asks about it](installing.md#your-phone-and-other-computers) and does the rest.

## Contents

- [Binding](#binding)
  - [The supported setup](#the-supported-setup)
  - [Why not a specific address](#why-not-a-specific-address)
- [The login token](#the-login-token)
  - [The printed URLs](#the-printed-urls)
  - [Logging in](#logging-in)
  - [Rotating the token](#rotating-the-token)
  - [The old token of each repo](#the-old-token-of-each-repo)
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

Use [Tailscale](https://tailscale.com/), a private and encrypted network
between your own devices:

```bash
eyeball serve --host tailscale
```

Eyeball then listens on this machine and on its Tailscale address, and nowhere
else: not on the Wi-Fi, and not on the internet. It answers on this machine at
once. The Tailscale side is added when Tailscale connects, however late, and
follows if the address changes. In the repo manager's Settings this is
**Tailscale only**.

With another private, encrypted path, such as WireGuard or a TLS tunnel, or on a
Mac, use `--host 0.0.0.0`. **That listens on every network this machine is on**,
so anyone on the same Wi-Fi sees the login page. Eyeball itself encrypts nothing
there, so let your firewall limit who can reach it. With a [certificate](tls.md)
it is different: `--host 0.0.0.0` then listens on Tailscale only.

Either way the token guards every client that isn't loopback. It is the lock on
the door; the encryption comes from the network.

`--host tailscale` works on Linux only for now, and needs Tailscale's network
interface to have its usual name, `tailscale0`.

### Why not a specific address

Binding one non-loopback IP, such as `--host 100.64.0.7`, is not supported in
plain HTTP mode. **Use `--host tailscale` instead**: it listens on that same
address and keeps `127.0.0.1` too, and it still works when the address changes.

A specific address unbinds `127.0.0.1` entirely, and these need something
listening there:

- the [phone app's chat with a Claude in a
  terminal](phone-and-claude.md#a-claude-in-a-terminal), Claude's replies and its
  permission questions: Claude reports them to `127.0.0.1`. Without it the phone
  shows none of them. The same goes for `--host ::`, all IPv6 addresses.
- the [screener's](screener.md) browser, which loads preview URLs over
  loopback
- `ensure_service`, which probes loopback to find services eyeball already
  started
- the [owned window](serving.md#the-owned-browser-window), which connects
  to `--host` directly and would otherwise land on the login page after
  every restart

`--host 0.0.0.0` keeps the loopback listener too. With [TLS](tls.md) a specific
address is fine, because that mode has its own plain HTTP listener on loopback.

## The login token

### The printed URLs

There is one owner token per machine, in `~/.config/eyeball/remote_token` (or
under `$XDG_CONFIG_HOME`), shared by every repo and the repo manager. On a
non-loopback bind, `serve` loads or creates it (written `0600` from the first
byte, reused across restarts). In a terminal it also prints a login URL next to
the dashboard and preview URLs:

```
Eyeball dashboard on http://100.64.0.7:7317
Previews served on   http://100.64.0.7:7318
remote login:        http://100.64.0.7:7317/login?token=…
```

This is the machine's Tailscale address, or the name you gave with
[`--allowed-host`](#adding-a-name). While Tailscale is off, `--host tailscale`
prints `127.0.0.1` and says that other devices can't reach it yet.

With `--host 0.0.0.0` on a machine without Tailscale you see `0.0.0.0`. That
means "every interface on this machine", not an address anything can dial. Use
the machine's own address instead.

When the output goes anywhere else, such as the journal of a service, your
login link is left out: a log would keep the token of all your repos for
months. Use **Connect phone** on the dashboard on this computer, or paste the
token from the file above into the form at `/login`. The links for
[testers and probers](sharing.md) are still printed there, except for a repo
that the manager runs. On the manager's page, use
[Open on another computer](manager.md#open-it-on-another-computer).

Mind the scheme: eyeball speaks plain **http** unless [TLS](tls.md) is on.
A browser that quietly upgrades to `https` reaches nothing, and the serve
log shows `Invalid HTTP request received`, not a refusal from eyeball.

### Logging in

Opening the login URL, or pasting the token into the form at `/login`, sets
one cookie. Cookies aren't port-scoped, so on that host name it covers the
dashboard, the preview port, every other repo on the machine and the manager.
Under another host name for the same machine you sign in again, and the
device has to be approved again.

The owner's cookies are named after the machine (`eyeball_remote_m<id>`, and
`eyeball_device_m<id>` for the [device approval](#approving-devices), with `_s`
at the end over https).
[Tester and probe](sharing.md) cookies are named after the repo's own server
id, because those tokens stay per repo.

A request with neither the cookie nor a `token=` is sent to `/login` on GET
and refused on anything else. Loopback clients skip all of this.

### Rotating the token

Open **Devices**, on the manager's page or in any repo's dashboard, and click
**Rotate owner token**. This works for the whole machine:

- The old token stops working everywhere, at once.
- Every other browser and phone of yours is signed out of every repo and has
  to sign in and be approved again. If you rotate from another device, that
  device stays signed in.
- The phone app has to be connected again: one scan of
  [Connect phone](mobile-app.md#after-rotating-the-token) for each computer, or
  for each repo that you connected on its own.
- Tester and probe tokens, and their devices, are not touched.

While the manager answers only on this computer, **Devices** on its page has
no list and no buttons. Use the dashboard of a repo that other devices can
reach.

After an upgrade from 0.1.0, restart every repo's server first. One that still
runs the old version follows neither **Rotate** nor **Forget**.

Don't delete the token file instead: the approved devices would stay
approved, and the old tokens below would still work.

### The old token of each repo

Up to version 0.1.0 each repo had an owner token of its own, in
`.eyeball/remote_token`. Eyeball no longer creates that file. If a repo still
has one, it is accepted for that repo only, so that connected phones keep
working, **until you rotate the owner token for the first time**. That turns
off the old tokens of all repos for good, and you can then delete the files.

The devices you had approved move over when a repo first starts with the new
version. If you have removed or denied a device of yours, or rotated the
token, before a repo's first start, the devices of that repo have to be
approved again.

**If you [go back to 0.1.0](installing.md#go-back-to-010)**, that version
accepts a repo's old token and the devices approved for it again, also those you
have since shut out with **Forget** or by rotating. Before you go back, delete
`.eyeball/remote_token` in every repo; each repo then makes a new one, and you
connect your devices again.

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
accepted. So reach a remote dashboard by IP (`http://100.64.0.7:7317`), not
by a MagicDNS, tunnel or other DNS name, unless you add it. A name not on
the list gets `421 Misdirected Request`.

### Adding a name

`--allowed-host` (repeatable) adds exact names to the list:

```bash
eyeball serve --host tailscale --allowed-host my-box.example.ts.net
```

This is no weaker than the IP-only default: rebinding needs a domain the
attacker controls, and that is never the name you typed on your own
command line. Matching is exact only, with no wildcards and no `*.ts.net`.
An empty or wildcard-looking value makes `serve` refuse to start.

The first name is also the one in the printed URLs, which saves rewriting them
by hand on a phone:

```
Eyeball dashboard on http://my-box.example.ts.net:7317
Previews served on   http://my-box.example.ts.net:7318
remote login:        http://my-box.example.ts.net:7317/login?token=…
```

A specific IP address as `--host` is one you chose and can dial, so without
https it is printed as you typed it.

## Approving devices

### A new device

A valid token isn't enough from another machine: each browser or phone
must also be approved. The first time a device shows a good token, it waits
on a "Waiting for the owner" page, and the Devices panel on the dashboard
lists it as pending (with a push to your phone if
[Buzz](phone-and-claude.md#turning-buzzes-off) is on). Name it and choose
**Allow**, or **Deny** to keep it out. From a remote device, Allow needs the
[terminal password](terminal.md#what-is-gated). Deny does not.

You approve a device of yours once, on the manager's page or in any repo, and
it may then open every repo on the machine. A browser that opens some of them
over https and others over http is approved once for each of the two, and is
two entries in the list. A tester's or prober's device is approved for one
repo.

A device that asks again without the cookie it was given, for example a browser
that blocks cookies, takes the place of its earlier entry. If **Allow** says
the device is not there, look at the list again.

A device that returns after ten minutes of silence is mentioned in the
panel.

### Forget and rotate

- **Forget** removes a device and cuts any stream it has open. It must be
  approved again to return. It also ends that device's terminal unlock.
- **Forget** and **Deny** of a device of yours count for every repo on the
  machine and for the manager. For a tester's or prober's device they count
  for that repo.
- **Rotate** makes a new token of one kind (owner, tester or probe), shows
  it once, and forgets that kind's other devices. Everyone else on the old
  token is signed out. The device you rotated from stays signed in. See
  [Rotating the token](#rotating-the-token).

A phone that scanned the code of the whole computer is one device. One that was
connected repo by repo has a record in each. The panel shows those of one phone
as one entry with the number of repos, and Forget removes them all.

### Who never needs approval

- Scanning a [Connect phone](mobile-app.md#scan-the-qr-code) QR code, on the
  repo manager's page or in a repo's dashboard, approves that phone
  automatically. The code in the link works
  once and expires after ten minutes. Nothing else is approved without you.
- Requests from this machine, or through a tunnel that forwards from
  localhost, count as loopback. They are the owner and are never asked.
  Use a tunnel that connects from its own address (Tailscale, WireGuard),
  not a reverse proxy on this host, or every visitor becomes the owner.

## Pairing every repo on this host

With version 1.1.0 of the phone app you don't need this: one scan of **Connect
phone** on [the repo manager's page](manager.md#connect-a-phone) connects the
whole computer, with the repos you add later. For an older app, or without the
manager, this makes one link for every repo that is running now. Run it on the
machine:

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

A repo's dashboard refuses this link to any remote caller. A tunnel that
forwards to `127.0.0.1` counts as this machine, so anyone coming through
one can produce the link, and it carries the owner token. See
[Security](security.md#pairing-all-repos-at-once).

## Before you expose it

### The token file

The token file is in your home folder, readable by any local agent. That grants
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

On every server that other devices can reach, with or without `--terminal`, a
remote device also needs the [terminal password](terminal.md#the-remote-lock)
for the shell and voice, Connect phone, Allow and Rotate, and to start or stop
a [service](services.md) or read or change its env file. On the manager's page
it needs it for [nearly
everything](manager.md#what-needs-the-terminal-password). Without a password
set, those are refused to every remote device. Set it with `eyeball
terminal-password`. Loopback is never asked.
