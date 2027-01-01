# Installing Eyeball

One command installs Eyeball on Linux, and later upgrades it. This page says
what the command does, what it asks, and how to go back or remove everything.
Back to the [README](../README.md).

## Contents

- [Install](#install)
  - [The command](#the-command)
  - [Read it first](#read-it-first)
  - [Supported systems](#supported-systems)
- [What it asks](#what-it-asks)
  - [How to answer](#how-to-answer)
  - [Before Eyeball is there](#before-eyeball-is-there)
  - [Claude Code](#claude-code)
  - [The repo manager](#the-repo-manager)
  - [Your first project](#your-first-project)
  - [Your phone and other computers](#your-phone-and-other-computers)
  - [Voice](#voice)
  - [The end](#the-end)
- [Afterwards](#afterwards)
  - [Run it again](#run-it-again)
  - [Upgrade](#upgrade)
  - [Go back to the version before](#go-back-to-the-version-before)
  - [Go back to 0.1.0](#go-back-to-010)
  - [If something goes wrong](#if-something-goes-wrong)
- [Uninstall](#uninstall)
  - [Before you start](#before-you-start)
  - [What it removes](#what-it-removes)
  - [What stays](#what-stays)
  - [Deleting your history too](#deleting-your-history-too)
- [What is written where](#what-is-written-where)
  - [On your computer](#on-your-computer)
  - [In each project](#in-each-project)
- [How safe it is](#how-safe-it-is)
  - [Your administrator password](#your-administrator-password)
  - [What the checksums protect against](#what-the-checksums-protect-against)
  - [The terminal and its password](#the-terminal-and-its-password)

## Install

### The command

Open a terminal, paste this, and press Enter:

```bash
curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
```

Run it as yourself, not as root and not with `sudo`. If it says that `curl` is
not found, run `sudo apt install curl` first.

It checks your computer, downloads Eyeball and installs it for your user. Then
it starts `eyeball setup`, which asks a few questions and ends with Eyeball
open in your browser. You don't need git, Node.js or a particular version of
Python.

Everything after Eyeball itself is optional, and you can add it later.

### Read it first

To read the script before you run it, download it, look at it, then start it:

```bash
curl -fsSL https://antoniobruchi.dev/install/eyeball.sh -o eyeball.sh
less eyeball.sh
bash eyeball.sh
```

In `less`, the arrow keys move and `q` closes. The script is also in the
repository, as
[`scripts/install.sh`](https://github.com/antoniobruchidev/eyeball/blob/main/scripts/install.sh).

### Supported systems

| System | What happens |
|---|---|
| Ubuntu 24.04 or newer, Debian 12 or newer | Supported. |
| Another Linux with glibc, the usual system library | It says that Eyeball isn't tested there, and goes on. |
| Linux without systemd | It installs, but [nothing starts with the computer](manager.md#without-systemd-and-macos), and voice needs a few steps by hand. |
| Alpine and other Linux systems without glibc, or 32-bit systems | It says why it can't go on, and changes nothing. |
| macOS | Not supported yet; it is next. Until then you can try it [from source](../README.md#from-source). |
| Windows | Not supported. |

The processor must be a 64-bit Intel, AMD or ARM one. **On ARM the installer
goes on, but nobody has tried it there yet.**

It also needs 1 GB of free disk space, the commands `curl` and `flock` (most
systems have both), and a terminal, because it asks questions. It can't run
unattended.

## What it asks

### How to answer

Type `y` or `n`, then Enter. **Enter alone is always the safe answer:** it
installs nothing, opens nothing to other devices and ends no work of yours. To
get something, you have to say yes.

What is already in place is not asked about again. Ctrl-C stops at any point,
and running the same command again goes on from there. Only while you sign in to
Claude Code or Tailscale does Ctrl-C mean "not now": setup then goes on without
that.

### Before Eyeball is there

- **"Download and run it?"**, about uv. [uv](https://docs.astral.sh/uv/) is the
  free program that installs Eyeball and the Python it needs. If you don't have
  it, the script offers uv's official installer. Eyeball can't be installed
  without uv, so a no stops here.
- **"Upgrade Eyeball …?"** or **"Replace it with the release …?"**, if you have
  Eyeball already. See [Upgrade](#upgrade).

The download can take a few minutes.

### Claude Code

Eyeball is made to work with [Claude Code](https://claude.com/claude-code). If
you don't have it, setup offers Anthropic's official installer and then the
sign-in, for which you need an account. If you say no, you still get the
dashboard.

### The repo manager

Setup starts [the repo manager](manager.md), the page where you add, start and
open your projects. It asks nothing about that.

On most computers, programs of yours start only once you log in. If that is so
here, setup shows this command, with your user name, and asks **"Run this
command as administrator?"**:

```bash
sudo loginctl enable-linger your-name
```

Say yes if Eyeball should start with the computer, before anybody logs in. That
is useful for a computer you reach from elsewhere. It applies to all services
of your user, not only to Eyeball.

### Your first project

**"Which project folder do you want to start with?"** A project folder holds
the files of one thing you are making, such as an app. Type its path, for
example `~/my-app`; the Tab key completes names. If you started the command
inside a git repository, that one is suggested, and Enter takes it. Otherwise
Enter skips this step.

Then **"Set up this project and start Eyeball for it?"** A yes adds the files
listed under [In each project](#in-each-project) and starts Eyeball for it, now
and with the computer. Nothing in the project changes before that yes.

### Your phone and other computers

**"Will you use Eyeball from your phone or another computer?"** If you say yes:

1. **Tailscale.** This is a private, encrypted network between your own
   devices. It needs a free account. Setup offers its official installer, then
   shows `sudo tailscale up` and asks before it runs it. A link appears where
   you sign in.
2. **A terminal password.** You choose it, with at least 8 characters. See
   [what it protects](#the-terminal-and-its-password). Without one, nothing is
   opened to other devices.
3. **"Turn on the terminal in your projects?"** You need it to talk to Claude
   from the phone. It can run any command on your computer.

Eyeball then answers on this computer and on your Tailscale network, and
nowhere else: not on the Wi-Fi, and not on the internet. So the other device
needs Tailscale too, signed in to the same account and switched on, at home as
well.

A phone also needs [the app](../README.md#install-the-phone-app). Another
computer only needs its browser.

### Voice

**"Do you want to talk to Claude by voice?"** This needs the terminal, so if
that is off, the question offers to turn on both. Speech becomes text on your
own computer, in a separate program called
[transcribe](https://github.com/antoniobruchidev/transcribe). If you don't have
it, setup asks before it installs it.

- It takes about 500 MB of disk for the small speech model, or about 3 GB for
  the large one.
- It works without a graphics card, only more slowly.
- transcribe has a few questions of its own. Enter takes what it suggests, but
  give the language you speak. With AMD graphics, the easy answer for the
  device is `cpu`.

In the browser of a phone or another computer, the microphone also needs
[https](tls.md). On this computer, and in the phone app, it doesn't.

### The end

New settings need a restart. Setup restarts the repo manager and what it has
just started by itself. For projects that ran before, it shows how many
terminals are open in them and asks **"Restart them now?"**, because those
terminals end.

If you let your phone in, setup then shows a QR code in the terminal. Scan it
with the phone's camera, then press Enter. It needs version 1.1.0 of the
[phone app](mobile-app.md), works once and for ten minutes, and holds your
sign-in token, so keep it to yourself. The window has to be at least 65
characters wide and 37 lines high; setup asks you to make it larger if it
isn't. When you run setup again, it asks before it shows a code. You can also
get one from **Connect phone** on the repo manager's page.

Then the repo manager opens in your browser, at <http://127.0.0.1:7307>. In the
terminal you see what works, what was left out and how to add it.

**On a computer without a screen**, setup prints a link to open on another
computer. When that browser asks to come in, setup shows its name and asks
**"Let it in?"** Say yes only if it is yours. A browser you refuse can't ask
again; setup then says how to put that right. If you didn't open Eyeball to
other devices, you get an `ssh` command to run on the other computer instead.

## Afterwards

### Run it again

```bash
eyeball setup
```

It asks about what you skipped and leaves the rest as it is. It also finishes a
setup that was interrupted. To change a setting you have, use
[Settings](manager.md#settings) on the manager's page.

You can run it in a terminal inside Eyeball. It then doesn't restart your
projects, because that would end the terminal it runs in. It says what is left
to do.

### Upgrade

Run the install command again:

```bash
curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash
```

- **An older release** is upgraded after a yes.
- **An Eyeball you installed from a folder or from git** is replaced by the
  release after a yes. The script names where yours came from. The folder
  itself stays.
- **The same release** is left alone, and `eyeball setup` starts.
- **A newer one** is left alone, and the script stops.

Your checks, their history and your settings stay. After an upgrade, setup asks
nothing about parts you never set up.

It restarts the repo manager, and asks before it restarts your projects,
because their open terminals and chats end. If you say no, use **Restart to update** on
the manager's page when it suits you.

What you started yourself, with `eyeball serve` or a service of your own, setup
never restarts. It lists each one at the end, for a service with the command to
run. **Do restart them:** until then the old version runs on without its files,
and parts of it can fail. A restart closes the terminals that are open in it.

If you use the phone app, two more things make its
[chat with a Claude in a terminal](phone-and-claude.md#after-updating-eyeball) work: click
**Update for the phone chat** on the manager's page for each repo that offers it,
then start Claude again there.

### Go back to the version before

If the upgrade fails, or the new repo manager doesn't answer, you are shown the
command that brings back what you had, if there is one. For a release it looks
like this, with the version you want in all three places:

```bash
uv tool install --force --no-binary-package claude-agent-sdk --python 3.13 --constraints https://github.com/antoniobruchidev/eyeball/releases/download/v0.2.0/constraints.txt https://github.com/antoniobruchidev/eyeball/releases/download/v0.2.0/eyeball-0.2.0-py3-none-any.whl
```

The first address holds the versions of the libraries that this release was
tested with. If one of the two can't be reached, uv says so and changes nothing.
`--no-binary-package claude-agent-sdk` keeps out a second copy of Claude Code
(about 312 MB): Eyeball uses the one you have.

This works for 0.2.0 and later. Then restart what runs, with
[these steps](manager.md#after-an-upgrade).

0.2.0 and 0.2.1 don't know the commands `eyeball chat` and `eyeball ask`. If you
clicked **Update for the phone chat** or ran `eyeball init` with a newer version,
Claude Code may show errors from them. They decide nothing. To get rid of them,
delete the entries with those two commands from `.claude/settings.json` in each
repo.

If your Eyeball came from a folder, the command installs what the folder holds
now. If that is 0.1.0, take the steps below instead.

### Go back to 0.1.0

0.1.0 has no repo manager, no `eyeball setup` and no `eyeball uninstall`. The
services of the newer version can't work with it, and would be started again and
again. So stop them first, while the newer version is still installed:

1. Read
   [what changes with the old tokens](remote-access.md#the-old-token-of-each-repo).
2. On the manager's page, untick **at boot** for each project and click
   **Stop**.
3. In a terminal outside Eyeball, remove the manager:
   ```bash
   eyeball manager uninstall
   ```

If the page or that command doesn't work, and the system has systemd, use these
instead of steps 2 and 3. They stop the manager and every project, now and at
boot:

```bash
systemctl --user disable --now eyeball-manager.service
systemctl --user disable eyeball-repo@.service
systemctl --user stop 'eyeball-repo@*.service'
```

If one says that a unit doesn't exist, there was nothing to stop.

Then install 0.1.0. You need git, uv, and Node.js with npm:

```bash
git clone https://github.com/antoniobruchidev/eyeball.git eyeball-0.1.0
cd eyeball-0.1.0
git checkout v0.1.0
(cd web && npm ci && npm run build)
uv tool install --force .
```

Start each project with `eyeball serve` in its folder, or with a service of your
own. If the manager took over a service of yours, turn that one on again:
`systemctl --user enable --now eyeball@my-app.service`, with its own name. 0.1.0
doesn't know `--host tailscale`: use `--host 0.0.0.0`, which listens on every
network the computer is on.

### If something goes wrong

- **It stopped halfway.** Run the same command again.
- **The terminal doesn't know `eyeball`.** Open a new terminal. If that doesn't
  help, use the full path: `~/.local/bin/eyeball`.
- **"There is another program named eyeball."** It was installed in another
  way, for example with pip. Remove it that way, or, if it belongs to a Python
  environment that is active, use a new terminal.
- **The repo manager can't start, because port 7307 is in use.** Stop the
  program that uses it, then run `eyeball setup`. The manager has no other port.
- **Eyeball "does not answer on this computer's Tailscale address."** Another
  program may use the same port there. Setup shows the command that opens the
  log, which has the reason. Stop the other program; Eyeball then answers by
  itself.
- **Anything else.** `~/.config/eyeball/setup.log` has what setup did and what
  failed. It never holds passwords, tokens or login links. It can hold names of
  folders, so read it before you send it to anybody.

## Uninstall

```bash
eyeball uninstall
```

It lists what it will do and asks. Until your yes, nothing changes.

### Before you start

- Run it in a terminal outside Eyeball. Inside one, it refuses.
- It cleans the projects in the repo manager's list. If you set one up with
  `eyeball init` and never added it, add it on the manager's page first.
- If a service you wrote yourself runs Eyeball, or an `eyeball serve` in a
  terminal, it stops and says how to end those first.

### What it removes

- the repo manager, and the services it made
- Eyeball's own entries in each project: the skill, its hooks and its entry in
  `.mcp.json`. The rest of those files stays. A file with nothing else in it
  goes.
- Eyeball's access to the transcribe on this computer
- the program itself

It moves a skill file that you changed, or that comes from another version,
into the project's `.eyeball/` folder. A file it can't read is left alone, and
named.

### What stays

- **Your checks and their history**, in the `.eyeball/` folder of each project,
  with the line in `.gitignore` that keeps them out of git. In a project without
  history, that line goes.
- **Your settings**, in `~/.config/eyeball/`, also the list of projects, the
  terminal password and the devices you let in
- Eyeball's access to a transcribe on **another computer**, in the same folder.
  To take that back, run `transcribe token revoke eyeball` on that computer.
- logs in `~/.local/state/eyeball/`, on a system without systemd
- Claude Code, Tailscale, transcribe and uv, which has
  [its own steps](https://docs.astral.sh/uv/getting-started/installation/#uninstallation)
  for removing it
- the line that uv added to your shell's settings
- starting before anybody logs in, if you turned that on. To turn it off, run
  `loginctl disable-linger`. Other services of yours may need it.
- programs you started from a project's **Services** and that still run

If you install Eyeball again, it finds the history and settings. Your projects
are still in the list, but each one has to be set up again. In its row on the
manager's page, click **Set up**, then **Start**, and tick **at boot** if you
want that.

To remove transcribe too:

```bash
systemctl --user disable --now transcribe
uv tool uninstall transcribe-service
```

### Deleting your history too

After your yes, uninstall offers to delete the history, settings and logs as
well, and lists the folders. It does that only if you type the word `delete`.
Enter keeps them. **What you delete can't be brought back.**

## What is written where

### On your computer

These are the usual places. If you have set variables such as
`XDG_CONFIG_HOME` or `UV_TOOL_DIR`, they count instead.

| Where | What |
|---|---|
| `~/.local/share/uv/tools/eyeball/` | Eyeball and the libraries it needs |
| `~/.local/bin/eyeball` | The command, a link to the above |
| `~/.local/bin/uv` and `uvx` | uv itself, if the script installed it. [How to remove it](https://docs.astral.sh/uv/getting-started/installation/#uninstallation) |
| `~/.config/eyeball/` | Your settings, the list of projects, the login token, the terminal password (only a hash of it), the devices you let in, and `setup.log`. Only your user can open this folder. |
| `~/.config/systemd/user/` | Two services: `eyeball-manager.service` and `eyeball-repo@.service` |
| `~/.local/state/eyeball/` | Logs, only on a system without systemd. With systemd they are in its journal. |
| Your shell's settings, such as `~/.profile`, `~/.bashrc` or `~/.zshenv` | A line that makes your terminal find `~/.local/bin`. **uv adds it**, and only if it is missing. |

uv also keeps downloads in `~/.cache/uv/`, and a Python in
`~/.local/share/uv/python/` if yours doesn't fit. Claude Code, Tailscale and
transcribe have places of their own, and are there only if you said yes to
them.

### In each project

| Where | What |
|---|---|
| `.eyeball/` | Your checks, their history and the project's settings |
| `.gitignore` | The line `.eyeball/`, which keeps that folder out of git |
| `.mcp.json` | An entry that lets Claude Code file checks |
| `.claude/settings.json` | The hooks that tell Claude about your results |
| `.claude/skills/eyeball/` | The instructions that Claude follows for checks |

Existing files are added to, not replaced. `git diff` shows what changed.

## How safe it is

### Your administrator password

The install script never uses `sudo`. Setup uses it for two commands at most,
`loginctl enable-linger` and `tailscale up`. It shows each one whole, with the
reason, and runs it only after your yes.

The official installers of uv, Claude Code and Tailscale are programs of
others. You are told the address before one runs. Tailscale's asks for your
administrator password by itself.

Eyeball sends no usage data.

### What the checksums protect against

A checksum is a short fingerprint of a file. The script compares what it
downloaded with the checksums published next to the release on GitHub, and uses
nothing that differs.

- **This catches** a download that was damaged or cut short.
- **This doesn't catch** somebody who got into the GitHub account or the
  website. They could change the checksums, or the script, as well.

Everything is downloaded over https, so nobody on the way can change it
unnoticed. The libraries come from PyPI, the public collection of Python
packages, in the versions that the release was tested with. uv downloads them,
and they aren't in Eyeball's own checksums.

### The terminal and its password

Eyeball's [terminal](terminal.md) is a real one: whoever uses it can run any
command on your computer, with the rights of your user. It is off until you
turn it on.

The terminal password is a second lock for **other devices**. Without it, a
device you let in can look at your projects and checks, and pass or fail them,
but it can't use the terminal, let in more devices, or start and stop projects
and services,
[with one exception](security.md#starting-a-service-is-your-click): it can have
Claude pre-check a task, which may start a service. That helps if you lose your
phone, for example.

It doesn't protect against somebody who sits at this computer, or a program
that runs on it: here the password is never asked. More about this is in
[Security model](security.md#the-terminal-lock).
