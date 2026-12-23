# Serving the dashboard

`eyeball serve` runs two servers for the repository that contains the
current directory: the dashboard and the preview host. Back to the
[README](../README.md).

To run several repos, or to have them start at boot, use
[the repo manager](manager.md). It runs `serve` for you, and its Settings
take the place of the flags on this page.

## Contents

- [Ports](#ports)
  - [The dashboard and preview ports](#the-dashboard-and-preview-ports)
  - [When a port is busy](#when-a-port-is-busy)
- [The owned browser window](#the-owned-browser-window)
  - [What opens](#what-opens)
  - [Turning it off](#turning-it-off)
  - [How long it lives](#how-long-it-lives)
- [Flags](#flags)
  - [Local flags](#local-flags)
  - [Remote flags](#remote-flags)
  - [Why some settings are flags only](#why-some-settings-are-flags-only)
- [Running at startup](#running-at-startup)
  - [With the repo manager](#with-the-repo-manager)
  - [A systemd user unit](#a-systemd-user-unit)
  - [Managing the units](#managing-the-units)

## Ports

### The dashboard and preview ports

The dashboard listens on `port` and the preview host on `preview_port`,
both read from `.eyeball/config.json`. The defaults are 7317 and 7318. The
preview host serves [hosted previews](hosted-previews.md) and the
[docs strip](docs-strip.md) on an origin separate from the dashboard's.

Give each repository its own pair (say 7327/7328), so two dashboards never
collide. The repo manager [does this for you](manager.md#ports). `--port` and
`--preview-port` override the config for one run.

### When a port is busy

If the configured pair is busy, `serve` moves to a spare pair (57317/57318,
57327/57328, …) and says so. This is only for `eyeball serve` run by hand or
from your own service.

It fails instead of moving when any of these is true, because then someone
depends on that exact port (a tester's firewall, a phone, a tailnet rule):

- the ports came from `--port` or `--preview-port`
- `--tester` or `--probe` is on
- [TLS](tls.md) is on
- the [repo manager](manager.md#ports) runs the repo

## The owned browser window

### What opens

By default `eyeball serve` opens its own Chromium window: app mode, no tab
strip, on a profile dedicated to eyeball and never your daily browser. The
[screener](screener.md) works inside this window, in front of you, instead
of in a headless browser you can't see.

### Turning it off

Pass `--no-window` to skip the window. When there is no display, or no
Chromium-family browser on `PATH`, `serve` skips it on its own. Either way
it prints the dashboard URL with a one-line reason.

### How long it lives

The window and `serve` stop together, in both directions:

- Closing the window is the same as Ctrl+C in the terminal. Services keep
  running. A screening batch in progress is killed, and whatever it had not
  reported yet is recorded as `could_not_check`.
- Stopping `serve` closes the window.

## Flags

### Local flags

| Flag | Effect |
|---|---|
| `--port PORT` | Dashboard port. Fails rather than moving if busy. |
| `--preview-port PORT` | Preview server port. Fails rather than moving if busy. |
| `--no-window` | Don't open the owned browser window. |
| `--terminal` | Add a shell window to the dashboard. See [The terminal](terminal.md). |
| `--voice` | Add a microphone button to the terminal window. Needs `--terminal`. See [Voice input](voice-input.md). |

### Remote flags

| Flag | Effect |
|---|---|
| `--host HOST` | Address to bind. The default `127.0.0.1` is this machine only. `tailscale` is this machine and your Tailscale devices. `0.0.0.0` is every network the machine is on. Both turn on the login token. See [Remote access](remote-access.md#binding). |
| `--allowed-host NAME` | An extra Host name the dashboard accepts. Repeatable. See [Allowed host names](remote-access.md#allowed-host-names). |
| `--tester` | Also accept the tester token. See [Sharing with testers](sharing.md#the-tester-token). |
| `--probe` | Also accept the probe token. See [Probe tasks](sharing.md#the-probe-token). |
| `--tls-cert PATH`, `--tls-key PATH` | Serve https. See [TLS](tls.md). |

### Why some settings are flags only

The dashboard can write `.eyeball/config.json` over HTTP. So anything that
grants a capability, such as spawning shells with `--terminal`, is a flag
and not a config key: only whoever starts `serve` decides. For a repo that
the manager runs, that is its owner, on the manager's page. A repo's own
dashboard can't change those settings.

The `voice`, `tls_cert` and `tls_key` keys can live in the config file, but
they are server-only. A settings save from the dashboard neither returns
nor erases them, and no HTTP request can change them.

## Running at startup

### With the repo manager

```bash
eyeball manager install
```

[`eyeball setup`](installing.md) does this for you. Then add the repo on the
manager's page and tick **at boot**. This is the simplest way, and it writes the
systemd unit for you. See [The repo manager](manager.md).

### A systemd user unit

You can also write the service yourself. One template unit can run a
dashboard per repo at boot, without anyone logging in. If you have such
services already, the manager can
[take them over](manager.md#moving-services-you-set-up-yourself), or you can
keep them. Don't use the names `eyeball-manager.service` and
`eyeball-repo@.service`: the manager writes those itself.

Save it as `~/.config/systemd/user/eyeball@.service`,
with `%i` standing for a repo directory under `~/code`:

```ini
[Unit]
Description=Eyeball dashboard for ~/code/%i
After=network-online.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=%h/code/%i
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Environment=SHELL=/bin/bash PYTHONUNBUFFERED=1
Environment=EYEBALL_EXTRA=
EnvironmentFile=-%h/.config/eyeball/%i.env
ExecStart=%h/.local/bin/eyeball serve --no-window --host tailscale \
  --terminal --voice --allowed-host <machine>.<tailnet>.ts.net \
  --tls-cert <path>.crt --tls-key <path>.key $EYEBALL_EXTRA
# services eyeball started are detached and outlive a restart of serve
KillMode=process
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
```

- `--no-window`: there is no display at boot.
- `--host tailscale` needs no wait for Tailscale: the address is added when it
  is there. A unit from before 0.2.0 with `--host 0.0.0.0` and a certificate
  does need its `ExecStartPre` line that waits.
- `--tls-cert` and `--tls-key` are for [https](tls.md). Leave them out if you
  don't have a certificate.
- `PATH` must reach `eyeball` and whatever the terminal and services run
  (node, docker, `claude`). The terminal's shell still loads your own
  shell startup files.
- `PYTHONUNBUFFERED=1` puts what `serve` prints in the journal at once. Your
  own login link is never written there, only the
  [tester and probe links](sharing.md). See
  [Managing the units](#managing-the-units) for how to connect a device.
- Per-repo flags such as `--tester --probe` go in
  `~/.config/eyeball/<repo>.env` as `EYEBALL_EXTRA=...`.
- Each repo needs its own port pair (see
  [The dashboard and preview ports](#the-dashboard-and-preview-ports)).
  With TLS on, a busy port fails the unit instead of moving.
- Services marked [`autostart`](services.md#starting-with-serve) start
  with it.

### Managing the units

```bash
loginctl enable-linger "$USER"                 # start user units at boot
systemctl --user daemon-reload
systemctl --user enable --now eyeball@my-app   # one per repo
systemctl --user restart eyeball@my-app
journalctl --user -u eyeball@my-app            # its log
```

To connect a device to a repo that runs this way, open its dashboard on the
machine itself and use **Connect phone**. For a computer, open
`http://<address>:<port>/login` there and paste the token from
`~/.config/eyeball/remote_token`.

Don't also start `eyeball serve` by hand in a repo that has a unit: the
two fight over the port. Restart the unit after renewing a TLS certificate
or upgrading eyeball.
