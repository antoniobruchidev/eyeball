# Repo manager: one place to add, run and open every repo on a machine

Date: 2026-12-22. Status: approved by the owner 2026-12-22;
group Allow removed while planning (see "One phone, several records").

"Owner decision" marks what the owner said. "Call" marks a choice made
while writing, open to correction.

## Intent

Today each repo is set up by hand: `eyeball init`, a port pair, a systemd
unit, its own owner token and its own approval of every device. The owner
wants one manager per machine. You add a local repo to it, set it up, run
it, have it start at boot, and open it. It is also the catalogue a remote
device connects to in order to find every repo.

This is the first of three projects. The second is the release and the
`curl` installer, which will install the manager and open it. The third is
the mobile app, which will connect to the manager. Each has its own design.

## Goals

- Add a local repo, initialise it, start and stop it, switch "at boot" on
  or off, and open it in a new tab, all from one page.
- One owner token and one approval per device for the whole machine. Tester
  and probe tokens stay per repo. (Owner decision.)
- The same powers remotely as locally, behind the owner token, an approved
  device and the terminal password. (Owner decision: the terminal already
  grants more than this.)
- Existing hand-written services can be adopted with their ports and flags.
- The current mobile app keeps working without pairing again.

## Non-goals

- Proxying repo traffic, or a combined queue across repos.
- A terminal in the manager itself.
- Installing or upgrading eyeball (project 2); any `mobile/` change
  (project 3).
- Managing several machines from one manager. Windows.
- Removing eyeball's files and hooks from a repo.

## Anti-goals (failure even if it "works")

- A tester or probe token gets any answer from the manager.
- The manager stopping, crashing or upgrading takes a repo down.
- `eyeball serve` by hand in a repo stops working without a manager.
- Any action deletes a repo's `.eyeball/` or its verification history.
- Adopting a service leaves that repo down with no way back.
- A remote change goes through when no terminal password is set.

## Approaches

- **A. Manager beside the repo servers.** Its own small server and service;
  repos keep their own processes and ports. Faults stay in one repo and
  ports, services and the current app survive. Each repo still needs ports.
- **B. Manager as the front door.** One port, all traffic forwarded. Repo
  servers treat loopback as the owner, so that trust would need redesigning,
  and a manager restart would cut every terminal.
- **C. One server for all repos.** Least to run, largest rewrite, and one
  crash takes everything down.

**Picked: A**, by the owner.

## Constraints from the code

- `config.find_dir` walks up looking for any `.eyeball/` directory. A
  `~/.eyeball` therefore captures every folder under home, so machine state
  cannot live there. `termlock.config_dir()` (`~/.config/eyeball`, honouring
  `$XDG_CONFIG_HOME`) already holds the terminal password, the failure
  ledger and the running-server registry.
- Owner token: `.eyeball/remote_token`, held by `remoteauth.Keyring`.
  Devices: the `devices` table in each repo's `db.sqlite`, through
  `devices.DeviceGate`. Pair codes, open streams and terminal unlocks are in
  one process's memory.
- Browsers share cookies across ports on one host name. Cookies are
  currently suffixed with the repo's `server_id` for that reason.
- `serve` only learns capabilities (`--terminal`, `--tester`, TLS paths)
  from flags, because a repo dashboard can write that repo's config.json.
- Stopping a repo's server ends its terminal sessions, including any Claude
  session running in one.

## Design

### Machine state

All under `termlock.config_dir()`, directory 0700, files 0600:

| File | Holds |
|---|---|
| `remote_token` | the machine's owner token |
| `machine_id` | random id, used in cookie names and the catalogue |
| `host.sqlite` | owner devices, live pair codes (hashed, with expiry), import records, a change counter |
| `manager.json` | machine settings and the list of repos |

Writes to `manager.json` are atomic and hold a file lock. This is a library
that every eyeball process uses directly, not a service the manager
provides. That is what lets `serve` work with no manager running.

`find_dir` changes to accept a `.eyeball/` only if it contains
`config.json` or `db.sqlite`, so a stray folder in home captures nothing.

### Machine settings and repo settings

- **Machine:** bind host (default `127.0.0.1`), allowed host names, TLS
  certificate and key paths, defaults for terminal and voice.
- **Repo:** slug, absolute path, at boot, tester, probe, extra environment
  variables, and optional overrides of any machine setting. The page shows
  a repo that overrides network settings as "custom address".

The slug comes from the folder name, with a number added if it is taken,
and never changes. Repo ports stay in the repo's `.eyeball/config.json`.

These settings are written only by the manager, never by a repo's
dashboard, so the rule that a repo dashboard cannot grant capabilities
still holds. Changing a setting marks the affected servers, the manager
included, "restart to apply", with a Restart button on each. Nothing
restarts by itself.

Network settings are checked before saving: the certificate and key load
and match the first allowed name, and the address exists. If the manager
still cannot start with new network settings, it falls back to the last
ones that worked and says so on the page. `eyeball manager reset-network`,
run on the machine, returns it to loopback only.

### Shared owner sign-in

- Every non-loopback server accepts the machine token as owner. The owner
  login and device cookies are named after `machine_id`, so signing in once
  on a host name covers the manager and every repo there. Tester and probe
  cookies keep the per-repo names. If a browser holds both, owner wins.
- The bare cookie names stay readable, because the mobile app sends them.
- Owner devices live in `host.sqlite`. Tester and probe devices, and all
  push tokens, stay in the repo's database.
- Allow, Deny, Forget and Rotate work from the manager or any repo and take
  effect everywhere. New requests see the change at once; open streams in
  other processes are cut within 2 seconds, by watching the change counter.
  Each repo drops its push tokens for a device that is gone.
- Every non-loopback server now has the terminal lock, even with its
  terminal off. Today a repo without `--terminal` has no lock, so any
  approved device can Allow, Rotate or fetch the phone link there without
  the password. With shared state that would bypass the password for the
  whole machine. The unlock route and prompt therefore exist without the
  terminal, and the lock covers everything it covers today, including
  service start/stop and env files. (Call: on a repo without the terminal,
  remote users now need a terminal password for those.)
- Wrong terminal passwords are counted per device for the whole machine,
  not per repo. Unlocks stay per server, so the manager and a repo each ask
  once. (Call: sharing unlocks between processes means storing them.)

**Moving existing devices over.** On a repo's first start with this
version, its owner devices are copied into `host.sqlite` with their secret
hashes, states and any lockout. This happens once per repo; the old rows
are left and ignored. An existing `.eyeball/remote_token` is still accepted
as an owner token for that repo only, and is no longer created. The first
owner Rotate turns off all those old tokens for good, through one flag in
`host.sqlite`. Phones therefore keep working until the owner rotates, and
then need pairing again, as they do after a rotation today.

A repo first started later must not bring back a device the owner has since
removed. After any owner Forget, Deny or Rotate, later imports arrive as
pending instead of allowed.

**One phone, several records.** The current app keeps a separate secret per
repo, so one phone has a record for each until project 3. The Devices panel
groups *allowed* owner records with the same name and user agent into one
entry with a count, and Deny and Forget act on the whole group. Two
identical phones with the same name would be removed together, which errs on
the safe side. Waiting records are never grouped and Allow acts on one
record only: name and user agent are chosen by the device, so a group Allow
could let a stranger in alongside the owner's phone. (Call.)

**Phone alerts for a new device.** The manager has no push tokens of its
own. When a device asks for access there, it reads the registered tokens
from the listed repos' databases and sends one alert per distinct token,
skipping repos with Buzz off. The alert carries the id of the repo its
token came from, so the current app can open it. A request made at a repo
alerts that repo's phones, as today.

### The manager server

`eyeball manager` serves one page and its API on port 7307 (Call), and
fails if the port is taken. It uses the machine settings, so it has the
same listeners, Host check, guard header, TLS and device gate as a repo
server. It knows no tester or probe token, so both are refused at login.

Reading the repo list needs an approved owner device. From a remote device,
everything else needs the terminal unlock: browsing folders, adding,
setting up, starting, stopping, settings, Connect phone, Allow and Rotate.
Deny and Forget do not, as today. With no password set, those are refused
and the page says to run `eyeball terminal-password` on the machine.
Loopback is never asked.

`eyeball manager install` writes and starts its user service, captures
`PATH` (below) and prints the address. `eyeball manager uninstall` stops
and removes that service and leaves repos and all state alone. Without user
systemd, `install` starts a detached manager and says it must be started
again after a reboot; `uninstall` stops it. No launchd support in this
version. (Call.)

### The page

```
Eyeball on my-box                     Devices  Settings  [+ Add repo]
my-app      running      3 to check  1 failed   Open  Stop   [x] at boot
website     stopped      0 to check             Start        [ ] at boot
new-thing   not set up                          Set up
old-one     folder missing                      Remove
```

- **Counts** come from each repo's database opened read-only, so stopped
  repos have them too. An unreadable one shows a dash.
- **Open** goes to the host name you used for the manager, on the repo's
  port, in a new tab. A repo that listens on loopback only says so and
  offers no Open to a remote device.
- **Failed starts** show the last log lines on the row.
- **Restart to update** appears when a repo runs an older version than the
  manager.
- **Stop and Restart** ask first when the repo has open terminal sessions,
  and say how many will end.
- **Settings** holds the machine settings. Turning on access from other
  devices explains the terminal password if none is set.
- **Voice** depends on the separate transcribe service. When it is not set
  up, the voice setting says so and names `eyeball voice-setup`. The manager
  does not install it.
- **Devices** is the existing panel, for owner devices.
- **Connect phone** shows today's pair-all link until project 3.
- Repo dashboards gain an "All repos" link for the owner while a manager is
  running.

The page is a second Vite entry in `web/`, reusing its styles, Devices
panel and unlock prompt.

### Adding and setting up a repo

**+ Add repo** takes a typed path or a folder browser that starts at home
and marks git repositories. It lists directories only, never file contents.
The path is resolved first. It must be a directory the user can write to,
and not `/` or home. A folder inside a repo that is already set up, or one
without git, gets a warning and can still be added.

**Set up** runs the same `run_init` as `eyeball init` and shows its list of
actions, including files it skipped. It also assigns ports. A pair already
in config.json is kept unless another listed repo has it; otherwise the
manager picks the first free pair from 7317/7318 upwards in steps of ten
and writes it. A repo already set up when added is listed without running
init again.

**Remove** stops the repo, turns off its service and drops it from the
list. The folder, including `.eyeball/`, is untouched.

### Starting and stopping

One command starts a managed repo in every case: `eyeball serve --managed
<slug>`. It reads the path and settings, changes to the repo and serves
with no owned window. When the machine settings need a Tailscale address,
it waits up to three minutes for one, replacing the wait in the current
unit template.

- **With user systemd:** one static template, `eyeball-repo@.service`, with
  the slug as instance. Start and Stop map to `systemctl --user start` and
  `stop`, "at boot" to `enable` and `disable`. It keeps `KillMode=process`
  and `Restart=on-failure`. "At boot" also needs lingering; the manager
  tries `loginctl enable-linger` and shows the command if that is refused.
- **Without it (macOS, some containers):** a detached process with a log
  file under `~/.local/state/eyeball/`. "At boot" is shown as unavailable.
- **Environment:** services need the user's `PATH` to find node, docker and
  `claude`. `manager install` saves the caller's `PATH` to
  `service.env` in the config directory; both templates read it and
  Settings can edit it.

The running-server registry entries gain the repo path, slug and version.
A repo started by hand shows as "running in a terminal". Start is hidden so
the two never fight over a port, and Stop works after a confirmation.

### Adopting existing services

When the manager finds other user units that run `eyeball serve`, it offers
to adopt them, one or all. It reads each unit's directory, flags and
environment from systemd and shows what it will do before doing it.

Flags become that repo's settings. Network values that differ from the
machine's become repo overrides, so adopting a unit never changes how the
manager or another repo listens. When all the units found agree, the screen
offers a separate, unticked "Use these for the whole machine" option, which
sets the machine values and drops the matching overrides.

Environment variables, from the unit and its environment file, become the
repo's extra environment, including `PATH` and `SHELL` when they differ from
the manager's own. `EYEBALL_EXTRA` is expanded into flags first. The screen
shows variable names, not values. Anything else the new unit would not
carry over, such as an `ExecStartPre`, is listed, and adoption waits until
the owner ticks to drop it. An unknown `eyeball serve` flag blocks adoption.

For each repo: record it, stop and disable the old unit, start the new one
on the same ports, and wait until it answers. If it does not, stop it,
re-enable and start the old unit, remove the new entry, and report why. The old unit file is
never deleted. The confirmation warns that terminal sessions in that repo
end. Adoption is only ever started by the owner.

### The catalogue

`GET /api/repos` returns the machine id and name, and per repo: slug,
`server_id`, name, state, port, preview port, whether it is https, whether
it is reachable remotely, and the counts. It carries no tokens. It is the
contract project 3 builds on, so later changes only add fields.

## Security notes

- Until now a loopback server without `--terminal` could not be used to run
  commands. The manager can enable the terminal for a repo, so anything
  that reaches it over loopback effectively can. The guard header and Host
  check protect it from web pages. The existing warning about reverse
  proxies on the same host now applies to every manager.
- One leaked owner token now covers every repo. A new device still needs
  approval, and `pair-all` already put every token in one link.
- `docs/security.md`, `docs/remote-access.md`, `docs/serving.md` and the
  README are updated with this change.

## Testing

- Tests use a temporary `$XDG_CONFIG_HOME` and a fake `systemctl`. Nothing
  automated touches the real units or config directory.
- Two real server processes sharing one machine state cover sign-in,
  Forget, Rotate and stream cutting.
- Import is tested from a database and token made by 0.1.0, using the
  mobile app's cookie format.
- Adoption covers a clean move, an unknown flag and a failed start that
  rolls back.
- A repo without the terminal refuses Allow, Rotate and the phone link to
  a locked remote device.
- Late import after a Forget, group Forget, and alert de-duplication.
- Every manager route is tested as tester, probe, unapproved device,
  approved but locked, and loopback.
- Visual checks are filed as eyeball tasks. `CHANGELOG.md` gets a line per
  user-visible change.

## Noted for the installer project

Owner decision, 2026-12-22: transcribe is a separate product, so the `curl`
installer asks whether the user wants voice and offers to install it, as
the TeamAI installer does. To settle in that design:

- Look for a running transcribe first. TeamAI may already have installed it,
  and the two share one service with a token each.
- Install from a fixed release tag, then run `transcribe setup` and
  `eyeball voice-setup`. Transcribe has no release tag yet; the TeamAI
  installer is waiting for the same one.
- Say the disk use first. Declining or failing never blocks the install.
- Voice also needs the terminal turned on, and https on a phone's browser.

## Left to the builder

Module layout, API route names other than `/api/repos`, exact wording, and
the order of work. The shared sign-in should land before the manager page,
because it is useful and testable alone.
