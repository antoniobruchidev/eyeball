# TLS

TLS mode serves the dashboard and the previews over https. A phone browser
needs https before it allows the microphone (see
[Voice input](voice-input.md#https-is-required)). It is built for a
Tailscale certificate, but any certificate that matches the name you reach
the machine by works. Back to the [README](../README.md).

## Contents

- [Setting it up](#setting-it-up)
  - [Get a certificate](#get-a-certificate)
  - [Start serve](#start-serve)
  - [Config keys](#config-keys)
- [What it binds](#what-it-binds)
  - [Listeners](#listeners)
  - [Ports don't move](#ports-dont-move)
- [Living with it](#living-with-it)
  - [Renewing the certificate](#renewing-the-certificate)
  - [Known limits](#known-limits)

## Setting it up

### Get a certificate

```bash
sudo tailscale cert <machine>.<tailnet>.ts.net
sudo chown "$USER" <machine>.<tailnet>.ts.net.crt <machine>.<tailnet>.ts.net.key
```

Run under `sudo`, `tailscale cert` leaves the key root-owned with mode
0600, which `serve` (running as you) can't read. That is why the `chown`
is needed. Alternatively, run `sudo tailscale set --operator=$USER` once;
from then on `tailscale cert <machine>.<tailnet>.ts.net` works without
`sudo` and writes files you own.

### Start serve

```bash
eyeball serve --host 0.0.0.0 --terminal --voice \
  --allowed-host <machine>.<tailnet>.ts.net \
  --tls-cert <machine>.<tailnet>.ts.net.crt \
  --tls-key <machine>.<tailnet>.ts.net.key
```

The first `--allowed-host` must be the certificate's name. It is also the
host in the URLs `serve` prints.

`serve` refuses to start, before it binds anything, when:

- only one of `--tls-cert` and `--tls-key` is given
- either file is unreadable
- `--host` is loopback
- there is no `--allowed-host`

### Config keys

`--tls-cert` and `--tls-key` can instead be `tls_cert` and `tls_key` in
`.eyeball/config.json`. The flags win when both are set. These are
[server-only keys](serving.md#why-some-settings-are-flags-only): no HTTP
request can change them.

## What it binds

### Listeners

- https on the machine's Tailscale address. With `--host 0.0.0.0` the
  address is looked up for you; pass `--host <ip>` to name one yourself.
- plain http on `127.0.0.1` only.

Both apply to the dashboard and the previews. Nothing binds `0.0.0.0`, so
nothing is reachable on the LAN without Tailscale. The loopback listener is
why the screener, `ensure_service` and the owned window keep working here,
where a bare specific `--host` would break them (see
[Why not a specific address](remote-access.md#why-not-a-specific-address)).

### Ports don't move

In this mode ports never move to a spare pair. A phone and your tailnet ACL
name exact ports, so if the pair is taken, `serve` fails. Allow the same
port numbers over https in the ACL that you allowed over http.

## Living with it

### Renewing the certificate

Tailscale certificates last 90 days. Run `tailscale cert` again before the
old one expires, then restart `serve`: it reads the files once at startup.

### Known limits

- A phone that went to sleep can leave an idle https connection open, and
  on Ctrl+C `serve` waits for it to close. That wait can run to about 30
  seconds.
- A task with no hosted preview shows its `base_url` in the preview frame.
  An https dashboard blocks that frame as mixed content when the URL is
  plain http. Use **Open ↗** to open it in its own tab.
  [Hosted previews](hosted-previews.md) and the [docs strip](docs-strip.md)
  are served over https too and load normally.
- The [mobile app](mobile-app.md#https-servers) needs its update before you
  switch TLS on.
