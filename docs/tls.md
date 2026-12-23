# TLS

TLS mode serves the dashboard and the previews over https. The browser of a
phone or another computer needs https before it allows the microphone (see
[Voice input](voice-input.md#https-is-required)). It is built for a
Tailscale certificate, but any certificate that matches the name you reach
the machine by works. Back to the [README](../README.md).

With [the repo manager](manager.md#for-the-machine) you set this up once, in
its Settings, for itself and every repo.

## Contents

- [Setting it up](#setting-it-up)
  - [Get a certificate](#get-a-certificate)
  - [With the repo manager](#with-the-repo-manager)
  - [Start serve](#start-serve)
  - [Config keys](#config-keys)
- [What it binds](#what-it-binds)
  - [Listeners](#listeners)
  - [Ports don't move](#ports-dont-move)
  - [At startup](#at-startup)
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

### With the repo manager

In **Settings** on the manager's page, turn on **Reach from other devices**
and leave **Tailscale only** chosen. Put the certificate's name first under
**Allowed host names**, and give the full paths of the certificate and the
key. Save, then restart the manager and your repos with the buttons on the
page.

The page refuses settings that can't work: a file it can't read, a key that
doesn't belong to the certificate, a certificate for another name or out of
date.

### Start serve

```bash
eyeball serve --host tailscale --terminal --voice \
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
request can change them. A repo that the manager runs also uses them when the
manager's Settings give no certificate and other devices can reach the repo.

## What it binds

### Listeners

- https on the machine's Tailscale address. With `--host tailscale` it is
  added when Tailscale connects, and follows a changed address. With
  `--host 0.0.0.0` it is looked up once, at the start. Pass `--host <ip>` to
  name an address yourself.
- plain http on `127.0.0.1` only.

Both apply to the dashboard and the previews. Nothing binds `0.0.0.0`, so
nothing is reachable on the LAN without Tailscale. The loopback listener is
why the screener, `ensure_service` and the owned window keep working here,
where a specific address as `--host` without https would break them (see
[Why not a specific address](remote-access.md#why-not-a-specific-address)).

### Ports don't move

In this mode ports never move to a spare pair. A phone and your tailnet ACL
name exact ports, so if the pair is taken, `serve` fails. Allow the same
port numbers over https in the ACL that you allowed over http.

### At startup

With `--host tailscale`, or **Tailscale only** in the manager, nothing waits:
Eyeball answers on this computer at once, and https starts when Tailscale is
connected.

With `0.0.0.0` or a Tailscale address as the host, https needs the machine's
Tailscale address at the start. `eyeball serve` by hand fails at once if there
is none. The manager and its repos wait for it, for up to three minutes, and
answer nobody meanwhile, this computer included. See
[Waiting for Tailscale](manager.md#waiting-for-tailscale). With another address
of the machine, nothing waits for Tailscale.

## Living with it

### Renewing the certificate

Tailscale certificates last 90 days. Run `tailscale cert` again before the
old one expires, then restart everything that uses it: a server reads the
files once, at startup.

- `eyeball serve` by hand: stop it and start it again.
- A service of your own: restart it, for example
  `systemctl --user restart eyeball@my-app.service`.
- The manager: `systemctl --user restart eyeball-manager`, or
  [without systemd](manager.md#without-systemd-and-macos) uninstall and
  install it again.
- A repo that the manager runs: **Stop** and **Start** on the manager's page.
  There is no Restart button for this, because no setting has changed.
  Terminal sessions in the repo end.

### Known limits

- A phone that went to sleep can leave an idle https connection open, and
  on Ctrl+C `serve` waits for it to close. That wait can run to about 30
  seconds.
- A task with no hosted preview shows its `base_url` in the preview frame.
  An https dashboard blocks that frame as mixed content when the URL is
  plain http. Use **Open ↗** to open it in its own tab.
  [Hosted previews](hosted-previews.md) and the [docs strip](docs-strip.md)
  are served over https too and load normally.
- The [mobile app](mobile-app.md#addresses-and-encryption) finds out by itself
  that you switched TLS on. When you switch it off, connect the phone again.
