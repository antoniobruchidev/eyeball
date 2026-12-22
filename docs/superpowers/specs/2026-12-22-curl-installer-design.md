# Install Eyeball with one command: design

Date: 2026-12-22. Status: approved by the owner on 2026-12-22.

This is the second of three projects. The first, the
[repo manager](2026-12-22-repo-manager-design.md), is on `main`. The third
connects the phone app to the manager.

## Why

Installing Eyeball today takes git, Python, uv, Node, a clone, a dashboard
build, and then several commands from different guides. The owner wants one
command from antoniobruchi.dev that works for anybody, whatever their
experience: an expert presses Enter through it in about a minute (not counting
downloads), and a beginner is never left stuck.

## What the owner decided

- One `curl` command, served by antoniobruchi.dev, installs Eyeball and the
  repo manager and opens the manager.
- It is for users of any experience.
- It sets up the phone as well, not only the computer.
- It asks about voice and offers to install the separate
  [transcribe](https://github.com/antoniobruchidev/transcribe) service.
- It is a short script followed by a guided `eyeball setup` command.
- New installs listen only on Tailscale and on the computer itself, never on
  the Wi-Fi or the internet.
- Linux only in this version. macOS, started by launchd, is the next step.

Everything marked **(my call)** was not decided by the owner. The owner
approves it by approving this document.

## Goals

1. On a clean supported computer, one command leads to the manager page open
   in the browser, with the person's first project running.
2. Someone who wants the phone ends with a QR code to scan that works.
3. Eyeball comes back after a reboot, before anybody logs in.
4. The same command continues an unfinished install, or upgrades a finished
   one, without losing checks, history or settings.
5. Whatever was skipped can be added later with `eyeball setup`.

## Non-goals

- macOS and Windows. The script says "not supported yet" and stops.
- Changes in `mobile/`.
- https for the dashboard. The phone app works without it over Tailscale,
  which encrypts the traffic. Only the microphone in a *phone's browser*
  needs https; the summary links to the [TLS guide](../../tls.md).
- Moving systemd services the person wrote. The manager page already does it.
- Unattended installs, and automatic updates.
- Publishing to PyPI.

## Anti-goals (a failure even if it works)

- The login page being visible to the local network or the internet after an
  install.
- Running the installer as root, or a `sudo` command that wasn't shown.
- Undoing or blocking the install because the phone or voice step failed.
- Ending open terminals without asking.
- Replacing a developer's own install without asking.
- A token, password or login link in a log file.
- Saying that something works without having checked it.

## Approaches

1. **A short script, then `eyeball setup` (picked by the owner).** The script
   gets uv and the package; every question lives in Eyeball. Testable, reuses
   existing code, and can be run again later. Costs one more command.
2. **Everything in the shell script.** One file to read, but long, hard to
   test, and useless for adding the phone later.
3. **A short script, then a guided page in the browser.** Friendly, but
   Tailscale, `sudo` and transcribe ask their questions in a terminal, and it
   works badly without a screen.

## The command

`curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash`

- The script lives here at `scripts/install.sh`. The site serves an unchanged
  copy taken from a release tag.
- It carries the version it installs, so a release reaches people when the
  site takes the new copy.
- All work is in functions called on the last line: a download cut short runs
  nothing.
- Questions use `/dev/tty`, because the pipe takes standard input. With no
  terminal it explains and stops before changing anything.
- It refuses to run as root.
- Only one copy runs at a time.

## Supported systems

| System | What happens |
|---|---|
| Ubuntu 24.04+, Debian 12+, x86_64 and arm64 | Supported and tested before release |
| Other glibc Linux, same processors, with a systemd user session | Goes on; says once that it isn't tested there |
| Linux without a systemd user session | Installs; the manager runs without a service and doesn't start at boot, which the summary says |
| Other processors, musl Linux, macOS, Windows | Explains and stops |

## The walkthrough

Every question is one plain sentence and says what it is for. **Enter always
takes the safe answer.** Installing something, spending disk space or opening
access needs an explicit yes, so there the safe answer is no. A step whose
result is already in place is skipped with a short line. Real state decides
this, not a record of earlier runs.

### Script: 1. Checks

System, processor, home folder, free disk space (1 GB), `curl`. Then what
Eyeball is here already:

| Found | What happens |
|---|---|
| None | Install |
| Older release | Shows both versions, asks to upgrade |
| Same release | Skips to `eyeball setup` |
| Newer | Stops; nothing changes |
| Installed from a folder or from git (the only way until now) | Names the source, asks whether to replace it with the release, and says that checks, history and settings stay; default no |

Answering no to an upgrade or a replacement leaves everything as it is and
stops.

### Script: 2. Eyeball

- If `uv` is missing, says what it is and offers its official installer,
  naming the address. Without uv it can't go on, and says how to continue
  later.
- Downloads the release's wheel (about 600 KB, dashboard included, so no Node)
  and its constraints file from the GitHub release over https, and compares
  both with their published SHA-256 checksums. This catches a damaged
  download, not a break-in at GitHub.
- Installs with `uv tool install`, with the constraints, so that a stranger
  gets the library versions that were tested. uv gets Python itself when the
  computer has none that fits. That download can take a few minutes, so it
  says so and shows uv's progress.
- Checks that the installed `eyeball` runs, by its full path, and adds uv's
  folder to the shell's `PATH` with `uv tool update-shell`.
- Hands over to `eyeball setup`.

### `eyeball setup`: 3. Claude Code

If `claude` isn't found, says that Eyeball is made to work with it, and offers
Anthropic's official installer, then its sign-in. Declining is fine: the
dashboard works without it and the summary says what is missing.

This comes before the manager, because `manager install` saves the `PATH` the
repos start with, and `claude` has to be on it.

### 4. The manager

- Does what `eyeball manager install` does, then checks that the page answers.
- If lingering is off, shows the one `sudo loginctl enable-linger` command,
  says that it lets Eyeball start before login, and runs it after a yes.
- If port 7307 is taken by something else, says so and stops here with how to
  continue.
- If the person runs Eyeball services of their own, says how many and that the
  page offers to move them. It doesn't touch them.

### 5. The first project

- Skipped when the manager already has a repo.
- Asks "Which project folder do you want to start with?", with Tab completion.
  The current folder is suggested when it is a git repository. Enter without a
  suggestion skips.
- Adds, sets up (`init`), starts and marks it to start at boot, through the
  same code as the page. Says that this writes to `.mcp.json`,
  `.claude/` and `.gitignore` there before doing it.
- A folder that doesn't exist or can't be used is explained and asked again.
  It never creates a project.

### 6. The phone

Asks: "Will you use Eyeball from your phone or another computer?" On a
computer without a desktop it adds that this is the way to see the page.

1. **Tailscale.** If missing, says what it is and offers its official
   installer. Then `sudo tailscale up`, showing its sign-in link. Eyeball is
   never put on the internet: no Funnel, no `tailscale serve`.
2. **Terminal password.** Says what it protects; asks again when refused. An
   existing one is kept. Without one, remote access isn't turned on
   **(my call)**: most of the manager would refuse the person anyway.
3. **Remote access.** Turns on **Reach from other devices** for Tailscale only
   (see [Listening on Tailscale only](#listening-on-tailscale-only)) and adds
   the computer's Tailscale name to the allowed names. Says that the phone then
   needs Tailscale on, at home too. Network settings that already reach other
   devices are kept as they are.
4. **Terminal.** Asks whether to turn on the terminal in the repos, which is
   what talks to Claude from the phone. Off stays off.
5. Lists the phone's part: install Tailscale and sign in to the same account;
   get the app (Android from the Eyeball page on antoniobruchi.dev; on iPhone
   ask Antonio for a TestFlight invite).

If Tailscale is declined or fails, the phone step ends there and nothing is
opened to other devices.

### 7. Voice

- Asks: "Do you want to talk to Claude by voice?" It works on this computer
  and in the phone app.
- Voice needs the terminal. If that is off, says so and asks to turn on both.
- **transcribe already runs here** (another program may have installed it): uses it, and
  only gets Eyeball a token.
- **It doesn't:** says how much disk it takes (about 500 MB for the small model
  it suggests without a graphics card, about 3 GB for the large one) and that
  it works without a graphics card, more slowly. After a yes, installs it with
  uv from the fixed tag `v0.2.0` and runs `transcribe setup --service`, which
  asks its own questions. With AMD graphics it says that `cpu` is the easy
  answer.
- Then does what `eyeball voice-setup` does, and turns on **Voice** for the
  machine only when transcribe says it is ready or still loading.

### 8. Finish

- Settings changed in steps 6 and 7 apply after a restart. A fresh install
  restarts the manager and the first project by itself. If repos were running
  before, it lists them and asks first, saying that their open terminals end.
- Opens the manager page. With no desktop, prints the login link when remote
  access is on. The person opens it on another computer, where it waits for
  approval; `setup` shows the waiting device by name and asks whether to let it
  in, as nobody else can there. **Connect phone** then works on that computer,
  with the terminal password. With remote access off, it prints an `ssh -L`
  command that forwards the manager's port and those of the first project.
- With the phone set up and a project running, tells the person to click
  **Connect phone** and scan. With no project, says to add one first: the phone
  app connects to repos, not to the manager.
- Prints a summary: what works, what was skipped and that `eyeball setup` adds
  it, how to upgrade, how to uninstall.

## Listening on Tailscale only

Today a repo reached over plain http has to listen on every address
(`0.0.0.0`): listening on the Tailscale address alone would drop `127.0.0.1`,
which previews and services need. The manager already listens on both. This
project gives the repos the same, for the dashboard and the preview port.

- The machine's setting is the choice "Tailscale", not today's address, so a
  changed address needs no new setting **(my call)**. It is looked up at start.
- `127.0.0.1` answers at once, always. The Tailscale side is added when the
  address appears, however late, without a restart. With Tailscale off,
  Eyeball works on the computer itself and the page says why the phone can't
  reach it. Nothing falls back to listening more widely.
- If the address changes while running, the new one is added by itself.
- Everything that isn't from the computer itself still needs the token, an
  approved device and the terminal password, exactly as now.
- **Connect phone**, the login link and `eyeball pair-all` give the Tailscale
  name.
- On the manager page, **Reach from other devices** offers "Tailscale only" and
  "Every network this computer is on". The first is preselected when it is
  turned on; the second warns that the traffic isn't encrypted and the login
  page is visible there **(my call)**.
- Saved settings, including `0.0.0.0` and the https setup, keep working
  unchanged. `eyeball serve --host` keeps its meaning.

## Running it again

`eyeball setup` runs steps 3 to 8 at any time. It asks again about what was
skipped and leaves what is set up. Changing settings that exist is the manager
page's job.

**Upgrading** is the same `curl` command. The tool is replaced, then the
manager restarts. Repos keep running the old version until they restart, so it
asks about them as in step 8; otherwise the page offers **Restart to update**.
If the new version's manager doesn't answer, it says so, shows where the log
is, and gives the command that installs what was there before **(my call)**:
the earlier release, or the folder or git address it came from. If that folder
has moved on since, it installs what the folder holds now, and it says so. Data
formats must stay readable by the version before, or the release notes say so.

**Inside an Eyeball terminal**, a restart would end the setup itself. It
notices, does everything else, and gives the restart as the last thing to do
from a separate terminal.

## Uninstall

`eyeball uninstall` lists what it will do and asks once. **(my call)**

- **Stops and removes** the manager, the repo services it made, and the
  Eyeball tool itself.
- **Takes Eyeball out of each repo in the manager's list**: its hooks, its
  entry in `.mcp.json`, and the skill. Otherwise Claude Code would call a
  command that is gone. It removes only what `init` wrote, and skips loudly any
  file it can't read, as `init` does. A skill file that differs from this
  version's (edited, or from an older one) is moved into `.eyeball/`, so
  nothing the person wrote is lost and Claude Code no longer sees it. The `.gitignore` line goes only when `.eyeball/` is deleted too:
  otherwise the history could be committed by accident.
- **Keeps** every `.eyeball/` folder with its checks and history, and
  `~/.config/eyeball`. A later install finds them.
- **Deletes those** only after a second question where the person types
  `delete`, with the folders listed.
- **Leaves alone** uv, Claude Code, Tailscale, transcribe, and says
  so. It takes back Eyeball's transcribe token.
- **Stops before changing anything** when services the person wrote run
  Eyeball: they would fail at every start. It names them and gives the commands
  that stop and disable them.
- Says that repos set up with `eyeball init` but never added to the manager
  can't be found, and that adding them on the page first lets uninstall clean
  them too.
- Refuses while a service is being moved to the manager, and inside an Eyeball
  terminal.

## Safety

- Every `sudo` command is shown with its reason and waits for a yes. Official
  installers (uv, Claude Code, Tailscale) are named with their address before
  they run, and the person is told when one calls `sudo` itself.
- Downloads use https only.
- A private log (mode 600) of steps and errors, without tokens, passwords or
  links.
- No telemetry.

## Ready for macOS

launchd comes next, so systemd stays behind the manager's existing runner
interface. `setup` asks "does it start at boot, and what is missing for that?"
instead of calling `systemctl` or `loginctl` in its steps. The script's
supported-system check is one function. Nothing for macOS is built now.

## The release

The first release with the installer is **0.2.0** **(my call)**. A script in
this repo builds the dashboard, the wheel, the constraints file (from
`uv.lock`) and the checksums from a clean checkout of the tag, and refuses when
the version in `pyproject.toml`, the tag and `scripts/install.sh` differ.
Tagging, pushing and publishing are each the owner's decision.

Order:

1. The owner's own computer runs the repo manager for real, and its person
   checks pass.
2. The installer passes on clean virtual machines.
3. 0.2.0 is tagged and published on GitHub, with the changelog section.
4. The site session gets the script's path, the tag, the exact command, the
   supported systems and the Android build that goes with it: app 1.0.0, unless
   a newer one exists by then. The existing build must be checked against
   0.2.0 first.

The README leads with the command and keeps the manual steps for developers.
Its "no preview build for iOS" line becomes the TestFlight wording.

## Testing

- Automated tests with stand-ins for `uv`, `claude`, `tailscale`, `sudo`,
  `systemctl` and transcribe, in a temporary home. None changes the computer or
  needs the network. Both the script and `eyeball setup` are covered, including
  no at every question, Ctrl-C at every step, and a second run after each.
- Listening: loopback before Tailscale is up, Tailscale appearing late, going
  away and changing, a refused connection on every other address, and previews
  and services in each case.
- On clean virtual machines of Ubuntu 24.04, Ubuntu 26.04, Debian 12 and
  Debian 13: install, reboot, interrupted install, upgrade, uninstall,
  reinstall over kept data. Another project's virtual machine test is a model to follow.
  An upgrade needs an earlier release, so until there is one it is tested with
  a made-up version number.
- A person does the Claude and Tailscale sign-ins and a real phone, once, in a
  virtual machine. These become Eyeball checks.

## Left to the builder

- Module layout, and how much of another project's installer to follow. Copy ideas, not
  a dependency.
- How `setup` reuses the manager's code: in process or through its local API.
- How the choice "Tailscale" is stored, as long as the version before can still
  read the file and doesn't listen more widely because of it.
- How it notices that it runs inside an Eyeball terminal.
- Exact wording, within one plain sentence per question.
