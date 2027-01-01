# The repo manager

The repo manager is one page for the whole machine. You add your repos to
it, set them up, start and stop them, have them start at boot, and open each
one in its own tab. Back to the [README](../README.md).

Each repo keeps its own server and its own ports. If the manager stops, the
repos keep running. `eyeball serve` by hand still works without it.

## Contents

- [Installing it](#installing-it)
  - [Install and open](#install-and-open)
  - [Trying it first](#trying-it-first)
  - [After an upgrade](#after-an-upgrade)
  - [Uninstall](#uninstall)
- [Your repos](#your-repos)
  - [Add and set up](#add-and-set-up)
  - [Start, stop and open](#start-stop-and-open)
  - [Ports](#ports)
  - [At boot](#at-boot)
  - [Remove](#remove)
- [Settings](#settings)
  - [For the machine](#for-the-machine)
  - [For one repo](#for-one-repo)
  - [When a change applies](#when-a-change-applies)
- [From other devices](#from-other-devices)
  - [Turn it on](#turn-it-on)
  - [Open it on another computer](#open-it-on-another-computer)
  - [Connect a phone](#connect-a-phone)
  - [What needs the terminal password](#what-needs-the-terminal-password)
  - [Waiting for Tailscale](#waiting-for-tailscale)
  - [Locked out by the address settings](#locked-out-by-the-address-settings)
- [Moving services you set up yourself](#moving-services-you-set-up-yourself)
  - [Before you start](#before-you-start)
  - [Move them](#move-them)
  - [If a move fails](#if-a-move-fails)
  - [Going back to the old unit](#going-back-to-the-old-unit)
- [Without systemd, and macOS](#without-systemd-and-macos)

## Installing it

### Install and open

If you used [the install command](installing.md) or `eyeball setup`, the manager
is there already. This installs only the manager:

```bash
eyeball manager install
```

Then open <http://127.0.0.1:7307> on the same computer. No login is needed
there.

On Linux with systemd, this writes a user service, `eyeball-manager`, and
starts it now and at every boot. If it prints a `loginctl enable-linger`
command, run that once: without it, the manager and your repos wait until
somebody logs in.

`install` also saves the `PATH` of the terminal you run it in, because a
service doesn't get yours. Your repos need it to find node, docker and
`claude`. Running `install` again saves the current one, and replaces a
`PATH` you changed in Settings. A repo with a `PATH` of its own under
[**Environment**](#for-one-repo) uses that one instead.

The manager always uses port 7307. If another program has that port, the
manager doesn't start and says so.

### Trying it first

`eyeball manager` runs it in the terminal until Ctrl+C. Repos you start from
its page keep running after that. Stop it before you run
`eyeball manager install`.

### After an upgrade

[The install command](installing.md#upgrade) restarts the manager by itself, and
asks before it restarts your repos.

After an upgrade [from source](../README.md#from-source), or after you went back
to an older release, 0.2.0 or later, restart the manager yourself. 0.1.0 has no
manager: to go back to that one, take
[other steps](installing.md#go-back-to-010).

```bash
systemctl --user restart eyeball-manager
```

Then restart each repo from the page. Its terminals end, and Claude in them. A
repo that runs an older version than the manager has a **Restart to update**
button. If you installed a newer
copy with the same version number, there is no such button: use **Stop** and
**Start**.

A repo you set up with an older version may also have a button **Update for the
phone chat**. Click it once, then start Claude again in that repo. It adds to
`.claude/settings.json` what the
[phone needs for a Claude in a terminal](phone-and-claude.md#after-updating-eyeball),
its chat and its questions. `eyeball init` in the repo does the same.

### Uninstall

```bash
eyeball manager uninstall
```

This stops the manager and removes its service, and nothing else. To remove all
of Eyeball, use [`eyeball uninstall`](installing.md#uninstall) instead. Running
repos keep running, and those set to start at boot still do. The list of
repos, all settings, the sign-in and every `.eyeball/` folder stay, so a
later `install` finds everything as it was. To stop the repos as well, do
that on the page before you uninstall.

## Your repos

### Add and set up

1. Click **Add repo**. Type the folder's path, or click through the folders,
   then click **Add**.
2. If the repo is new to Eyeball, click **Set up**. This does the same as
   [`eyeball init`](../README.md#set-up-a-repository) and shows what it did.
3. Click **Start** in the repo's row, then **Open**.

A folder without git, or inside a repo that is already set up, gets a
warning and is added all the same. Your home folder can't be added.

### Start, stop and open

- **Open** opens the repo's dashboard in a new tab, under the host name you
  used for the manager. The dashboard links back with **All repos**.
- **Stop** ends the repo's [terminal sessions](terminal.md#when-serve-stops) and
  [chats](chat.md#when-a-chat-ends), including any Claude session in them. If some are open, the page says how
  many and asks first. Restart and Remove ask the same.
- **server failed** comes with the last lines of the log. The whole log is in
  `journalctl --user -u eyeball-repo@my-app`, where `my-app` is the repo's
  name in the list (lower case, with a number added if two folders have the
  same name).
- **running in a terminal** means that something else started it: you, with
  `eyeball serve`, or a service of your own. You can stop it from here after
  a confirmation.

The row also counts the checks that wait for you and the ones that failed,
for stopped repos too.

### Ports

Each repo has a pair of ports, in its `.eyeball/config.json`. A new repo
gets 7317 and 7318, or the next free pair (7327 and 7328, and so on) if they
are taken. Ports are taken when another repo in the list has them, or when
another program, such as an Eyeball server that is not in the list, uses them
at that moment.

This also applies to a repo that is already set up: if its ports are taken when
you add it, it gets another pair, and the page shows the old and the new ports.
Connect your phones to that repo again, and update firewall rules and bookmarks
that name the old ones. A repo keeps its ports if its own server is running on
them, unless another repo in the list has the same ones. If you ran
`eyeball serve` by hand and it had moved to a
[spare pair](serving.md#when-a-port-is-busy), that pair doesn't count: only the
ports in `.eyeball/config.json` do. A service you
[move here](#moving-services-you-set-up-yourself) keeps its ports.

Starting a repo never changes its ports. If one is busy, the start fails and
the row says which. This can happen with a server you still run in another way.
[Move that one here](#moving-services-you-set-up-yourself) or stop it, or
change `port` and `preview_port` in `.eyeball/config.json`, then click
**Start** again.

### At boot

Tick **at boot** in a repo's row to have it start with the machine. If the
page then shows a `loginctl enable-linger` command, run it once.

### Remove

**Remove** stops the repo, no longer starts it at boot, and takes it off the
list. The folder and its `.eyeball/`, with your review history, stay.

## Settings

### For the machine

**Settings** at the top of the page applies to the manager and to every repo
without a setting of its own:

| Setting | What it does |
|---|---|
| **Reach from other devices** | Off: only this computer can open the manager and the repos that use the machine's address. A repo with a [custom address](#for-one-repo) can stay reachable; the page names those that do. |
| **Reachable from** | **Tailscale only**: this computer and your Tailscale devices. It is the first choice. **Every network this computer is on**: also the same Wi-Fi, and the internet if the computer has a public address. With a certificate it is Tailscale only too, because [https](tls.md#listeners) doesn't listen on every address. **One address**: only the address of this computer that you type. |
| **Allowed host names** | The [names](remote-access.md#allowed-host-names) other devices use for this machine, one per line. |
| **Certificate file**, **Key file** | For [https](tls.md). Give full paths. |
| **Terminal**, **Voice** | Turn on the [terminal](terminal.md) and [voice input](voice-input.md) in your repos. |
| **PATH**, under Advanced | Where your repos look for programs. A `PATH` in a repo's own **Environment** wins. |

Turning off **Reach from other devices** also clears the certificate and key
paths, because https is only for other devices. The files stay. To turn it
on again with https, type the paths again.

To close everything to other devices:

1. Turn off **Reach from other devices** here.
2. For each repo whose row says **custom address**, open its **Settings** and
   tick **Use this machine's address**. Repos you
   [moved here](#moving-services-you-set-up-yourself) have a custom address
   unless you ticked **Use these for the whole machine**.
3. Restart every repo marked **Restart to apply**, then the manager. Until
   then, each stays reachable as before. If you do this from another device,
   keep to that order: after its restart, the manager doesn't answer there any
   more, and what is left has to be restarted on the machine itself.

Servers you run outside the manager are not covered: stop those yourself.

### For one repo

**Settings** in a repo's row applies to that repo only:

- **Terminal** and **Voice**: on, off, or as the machine.
- **Testers** and **Probe**: accept those tokens. See
  [Sharing with testers](sharing.md).
- **Address**: untick **Use this machine's address** to give it its own. Its
  row then says **custom address**, and later changes to the machine's
  address don't reach it.
- **Environment**: variables the repo starts with, for its terminal and
  services. Their values are never shown again. A `PATH` here replaces the
  machine's for this repo. Repos you
  [moved here](#moving-services-you-set-up-yourself) often have one, from
  their old unit. Remove it to use the machine's.

These settings can't be changed from a repo's own dashboard.

### When a change applies

Nothing restarts by itself. The page marks what still runs with the old
settings, with **Restart to apply** in each repo's row and a restart button
for the manager. Restarting the manager doesn't touch the repos.

## From other devices

### Turn it on

`eyeball setup` does this for you, and
[sets up Tailscale](installing.md#your-phone-and-other-computers) if you don't
have it. To do it by hand:

1. On the machine, set the [terminal password](terminal.md#setting-the-password):
   ```bash
   eyeball terminal-password
   ```
2. In **Settings**, turn on **Reach from other devices** and leave
   **Tailscale only** chosen. If you use a DNS name for this machine, such as
   `my-box.example.ts.net`, add it to **Allowed host names**.
3. Save, then restart the manager and your repos with the buttons on the
   page.

Tailscale encrypts what goes through it. If you choose **Every network this
computer is on**, use it only on a network you trust: without a
[certificate](tls.md), Eyeball itself doesn't encrypt anything. While
Tailscale is off, **Tailscale only** works on this computer, and the page says
that other devices can't reach it. Read
[Before you expose it](remote-access.md#before-you-expose-it) first. If your
network has rules per port, allow 7307 and both ports of each repo.

### Open it on another computer

1. On the machine, click **Open on another computer**, then **Show the
   link**.
2. Open that link on the other computer. It waits for you.
3. On the machine, click **Allow**. You can also do that on another device of
   yours that is already in, with the terminal password.

That one sign-in covers the manager and every repo, as long as you keep using
the same host name. If some of them use https and others don't, the browser is
let in once for each of the two. See
[Approving devices](remote-access.md#approving-devices).

### Connect a phone

**Connect phone** shows one QR code for this computer: all its repos, also
those you add later. It works before you have added any. It needs version 1.1.0
of the [phone app](mobile-app.md#scan-the-qr-code). For an older app, use
**Connect phone** in a repo's dashboard or run `eyeball pair-all`.

From the app you can then also start, stop and restart these repos, with the
terminal password. One that says **running in a terminal** here can't be stopped
from the app. Adding, setting up and removing repos and changing settings are done
here only.

### What needs the terminal password

From another device you can look at the list, open repos, and refuse or
remove devices. Everything else on the page asks for the terminal password,
even if no repo has a terminal: adding, setting up, starting, stopping,
settings, moving services, letting a device in, connecting a phone and
rotating the token. With no password set, those are refused.

The manager and each repo ask separately. Five wrong passwords lock that
device out of all of them; see
[Wrong passwords](terminal.md#wrong-passwords). On the machine itself nothing
is ever asked.

### Waiting for Tailscale

With **Tailscale only**, nothing waits. The manager and the repos answer on this
computer at once, and on Tailscale as soon as it is connected, with or without
https.

With https and **Every network this computer is on**, or with a Tailscale
address typed under **One address**, they wait at startup until this machine has
its Tailscale address, for up to three minutes. **Until then they don't answer
on this computer either.**

If the address doesn't come:

- a repo fails, and systemd tries again 15 seconds later
- the manager starts all the same. It normally answers on this computer
  only, and its page says what is wrong

### Locked out by the address settings

The manager always answers on <http://127.0.0.1:7307> on the machine itself,
whatever address it is given, so open Settings there. If you can't, run this
on the machine:

```bash
eyeball manager reset-network
```

It sets the machine's address back to this computer only and forgets the
allowed names and the certificate paths. It restarts nothing: it prints the
command that restarts the manager. Repos that use the machine's address
follow after a restart. A repo with a custom address keeps it.

## Moving services you set up yourself

If you already run `eyeball serve` in systemd user services, the manager can
take them over. Each repo keeps its ports, flags and environment variables.
The page says how many it found, with a **Review** button.

### Before you start

- The manager must be installed as a service, with `eyeball manager install`.
  One you started in a terminal can't move anything.
- Moving a repo ends its terminal sessions and chats, including any Claude session.
  Finish your work there first, and don't open terminals or chats in those repos until
  the move is over.
- With several services, move one first and see that it works.

### Move them

1. Click **Review**. Each service is shown with its ports, options, the names
   of its variables and its unit file. One that can't be moved says why. If its
   repo is in the list already and the service still starts with the machine,
   the page shows the command that switches it off.
2. Tick each line under **What gets lost**: things the old service did that
   the manager's does not. A wait for Tailscale is a common one, and you can
   accept it: the manager waits by itself.
3. If all services have the same address settings, you can tick **Use these
   for the whole machine**. They then replace the machine's current address
   settings, for the manager's page and every repo without a custom address
   too. Otherwise each repo keeps them as its custom address.
4. Click **Adopt**, or **Adopt all**. The page counts the open terminal
   sessions and chats and asks once more.

They move one after the other. The manager stops and disables the old
service, starts the repo itself on the same ports, and waits up to a minute
for it to answer. A service that wasn't running is moved and not started.
You can close the window meanwhile.

If a terminal or chat is opened in a repo after you agreed, that repo is normally
left alone and the page says so. One opened in the last moment before the
stop still ends.

The old unit file stays where it was, switched off. Changing it, or its
environment file, has no effect any more: use the repo's **Settings**. The
repo's log no longer holds the login links for testers and probes; see
[Sharing with testers](sharing.md) for how to give one out.

### If a move fails

If the repo doesn't answer in time, the manager undoes the move: the repo is
taken off the list, its ports are put back, and the old service is enabled
and started again. The page shows the reason with the end of the log. The
terminal sessions and chats that ended don't come back by themselves. If you ticked **Use these for
the whole machine**, that setting stays.

If the machine loses power or the manager is killed in the middle, the
manager puts this right the next time it starts. If something can't be put
back, the page says what is wrong and which commands to run.

### Going back to the old unit

After a move that worked, you can still return to your own service. For a
repo `my-app` that ran as `eyeball@my-app.service`:

1. End the work in the repo's terminals: its sessions end here too.
2. On the manager's page, click **Remove** in its row and confirm. This stops
   the manager's service for it and takes it off the list.
3. In a terminal on the machine, start the old service, now and at boot:
   ```bash
   systemctl --user enable --now eyeball@my-app.service
   ```
   If it didn't start at boot before, use `start` instead of `enable --now`.
4. See that it runs:
   ```bash
   systemctl --user status eyeball@my-app.service
   ```

If the manager's page doesn't work, do this in place of step 2:

```bash
systemctl --user disable --now eyeball-repo@my-app.service
```

The repo is then still in the list. Don't use **Start** or **at boot** in its
row: the two services would want the same ports. When the page works again,
click **Remove** there. That also stops your own service, so start it again
afterwards.

Once the repo is off the list, the page offers to move the service again;
click **Not now**.

If you don't remember a service's name, `ls ~/.config/systemd/user` lists your
unit files. The one that ends in `@.service` is a template: put the repo's
name after the `@`.

## Without systemd, and macOS

On a Linux without systemd, `eyeball manager install` starts the manager in
the background, and the repos you start from its page run the same way.

- Nothing starts at boot, and a repo that crashes isn't started again. After
  a restart of the machine, run `eyeball manager install` again and start the
  repos from the page.
- There are no services to move.
- To restart the manager, run
  `eyeball manager uninstall && eyeball manager install`.
- Logs are in `~/.local/state/eyeball/` (or under `$XDG_STATE_HOME`):
  `_manager.log`, and one file per repo.

macOS takes the same path, but the manager has not been tried on a real Mac yet.
**Tailscale only** doesn't work there: Eyeball can't find a Mac's Tailscale
address yet, so other devices need another choice under **Reachable from**. The
[limits of the terminal](terminal.md#what-is-not-cleaned-up) apply there too.
