# Serving the dashboard

`eyeball serve` runs two servers for the repository that contains the
current directory: the dashboard and the preview host. Back to the
[README](../README.md).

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

## Ports

### The dashboard and preview ports

The dashboard listens on `port` and the preview host on `preview_port`,
both read from `.eyeball/config.json`. The defaults are 7317 and 7318. The
preview host serves [hosted previews](hosted-previews.md) and the
[docs strip](docs-strip.md) on an origin separate from the dashboard's.

Give each repository its own pair (say 7327/7328), so two dashboards never
collide. `--port` and `--preview-port` override the config for one run.

### When a port is busy

If the configured pair is busy, `serve` moves to a spare pair (57317/57318,
57327/57328, …) and says so.

It fails instead of moving when any of these is true, because then someone
depends on that exact port (a tester's firewall, a phone, a tailnet rule):

- the ports came from `--port` or `--preview-port`
- `--tester` or `--probe` is on
- [TLS](tls.md) is on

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
| `--host HOST` | Address to bind. The default `127.0.0.1` is this machine only. `0.0.0.0` turns on the login token. See [Remote access](remote-access.md). |
| `--allowed-host NAME` | An extra Host name the dashboard accepts. Repeatable. See [Allowed host names](remote-access.md#allowed-host-names). |
| `--tester` | Also accept the tester token. See [Sharing with testers](sharing.md#the-tester-token). |
| `--probe` | Also accept the probe token. See [Probe tasks](sharing.md#the-probe-token). |
| `--tls-cert PATH`, `--tls-key PATH` | Serve https. See [TLS](tls.md). |

### Why some settings are flags only

The dashboard can write `.eyeball/config.json` over HTTP. So anything that
grants a capability, such as spawning shells with `--terminal`, is a flag
and not a config key: only whoever starts `serve` decides.

The `voice`, `tls_cert` and `tls_key` keys can live in the config file, but
they are server-only. A settings save from the dashboard neither returns
nor erases them, and no HTTP request can change them.
