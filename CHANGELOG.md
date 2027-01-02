# Changelog

All notable changes to Eyeball are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The server and the web dashboard share one version. The phone app keeps its
own store version numbers; each release says which app versions it pairs with.

## [Unreleased]

## [0.4.0] - 2027-01-02

Works with the phone app 1.0.0 and 1.1.0. The chats on the phone, and the longer
unlock there, need 1.1.0.

### Added

- The phone app for Android can be downloaded, in version 1.1.0: the README says how.
- The phone app shows your running chats with Claude and Codex, live, and you can
  write to them and answer their questions. It needs version 1.1.0 of the app.
- Your phone buzzes when a chat replies or asks something. This comes with the
  server, whatever version the app is.
- "Stay unlocked longer", in the Devices panel: the terminal password then holds for 8
  hours without activity, a hidden page stays unlocked until the computer sleeps, and
  the phone app locks only after 30 minutes in the background. It is off by default,
  and changing it needs the password.
- A "Lock now" button at the top of the dashboard, while it is unlocked.
- On the phone, a terminal whose connection was lost in the background connects again
  by itself.

### Changed

- The phone app's Claude page is now called Chats.
- On another device, the dashboard locks when that device wakes from sleep: it asks for
  the terminal password again.
- A locked terminal window no longer shows what the shell said last.
- Before it stops or restarts a repo, the phone app names the running chats that
  end, as well as the open terminals.

### Fixed

- In a chat with Claude, "Always allow" is no longer offered where Claude would ask
  again anyway, as for files outside the repo. The card says why.
- A terminal tab whose connection dropped, as after your computer slept, connects
  again by itself. Before, it stayed on screen and took no key, not even Enter.
- The dashboard says how long a permission for Codex lasts when that is longer than
  once: "Allow until this turn ends" or "Allow until this session ends".
- When a phone stays silent because the notification service refuses it, Eyeball's log
  now says so and why.

## [0.3.0] - 2027-01-01

Works with the phone app 1.0.0. What needs version 1.1.0 of the app, below, works
once that version is out.

### Added

- Talk to Claude in a window of the dashboard, without a terminal: start, continue
  or resume a session from the dock, copy any code block with one click, and
  answer Claude's questions with buttons.
- Chat with Codex from the dock, as with Claude: start or resume a session, answer its
  questions with buttons, copy any code block and give it files.
- Give Claude files in its chat, also from another device: pick them with the paper clip, paste
  them into the field or drop them on the chat.
- When Claude asks to run a command in another folder than the chat's, the question says in which.
- `eyeball setup` ends with the code for your phone, right in the terminal, also
  before you have added a project. It needs version 1.1.0 of the phone app.
- The repo manager's page offers **Update for the phone chat** for a repo that
  was set up before, which adds the hooks Claude Code needs for it to the repo's
  `.claude/settings.json`. Start Claude there again afterwards.
- A phone paired with the whole computer buzzes for every repo, also one you add
  later, and for a new device at the repo manager even before there is a repo.
  It needs version 1.1.0 of the phone app.
- One scan in the phone app pairs the whole computer. Its repos appear by
  themselves, also stopped ones and those you add later, and one entry of the
  terminal password unlocks them all. Repos the app already had move under their
  computer and keep their settings.
- The phone app starts, stops and restarts the repos of a paired computer. It
  first says what ends, and shows the end of the log when a repo could not start.
  It also says when a repo still runs the Eyeball from before an update.
- The phone app keeps a half-written note or message while its repo stops or
  restarts, and asks before it throws away a recording you have not sent.
- In the phone app you talk to Claude as in a chat: its replies and your messages
  in one place, typed or spoken, with Start Claude where it is not running. A repo
  set up before needs **Update for the phone chat** once, and until then shows the
  finished replies as before.
- When Claude asks for permission, the phone app shows the whole command, change,
  plan or choice, and you answer it there, in the chat or on **For you**, once the
  terminal is unlocked. A plan shows as plain text, or formatted if you like. What
  is too long to show can only be denied there.

### Changed

- Claude opens a terminal tab for every command it wants you to run, not only for
  passwords and logins, instead of giving you text to copy. Run `eyeball init`
  again in each repo you set up before.
- To get what is new in the phone app, install version 1.1.0 over the old one; your
  connected repos stay. If you stay on 1.0.0, it goes on working as before.
- The phone app opens on **For you**: what waits for you in all repos, with
  Claude's questions first. **Repos**, the second tab, lists every repo by
  computer, and each repo has one plain page. On a tablet the list stays beside
  the page. This takes the place of Home, Catch up and the tabs of a repo.
- Letting a new device in, forgetting one and changing a token are now done in
  the browser. The phone app says who asks and opens the right page.
- A voice message that the locked terminal refused stays on the phone after you
  unlock. It is sent when you tap Send again.
- **Buzz my phone** off now stops only the buzz. Claude's replies and permission
  questions are still kept, and wait in the app.
- A terminal in which Claude waits for you is closed after three days without use,
  no longer after eight hours. Other terminals still close after eight hours.
- **Connect phone** on the repo manager's page now shows one code for the whole
  computer, also before you have added a repo. It needs version 1.1.0 of the
  phone app; for an older one, use Connect phone in a repo's dashboard or
  `eyeball pair-all`.

### Fixed

- Copying from the dashboard terminal works on a Mac: hold Option and drag to
  select while Claude is running, then press Cmd+C.
- When the browser refuses a copy that Claude makes in the terminal, a Copy
  button appears instead of nothing happening.
- On Android the keyboard no longer covers what you write in the phone app: messages
  to Claude, your own answers, notes on checks, the room, the terminal and its
  password.
- On a slow connection the phone app no longer says so easily that it can't reach a
  repo: it asks fewer repos at a time, and one late answer no longer counts.
  Unlocking the terminal also has more time, and no longer leaves some repos locked.
- The phone app asks for your fingerprint once when you unlock the terminal, no longer
  twice. Only saving the password with **Remember on this phone** may ask once more.
- A phone you denied no longer gets a repo's buzzes.
- A voice message no longer answers "Yes" to a permission question Claude has
  been waiting on. From the moment the question appears, voice messages are not
  sent until it is answered, and you can speak again as soon as Claude goes on.
  For this, voice in the dashboard and in version 1.1.0 of the phone app now needs
  **Update for the phone chat** on the repo manager's page, or `eyeball init` again
  in each repo you set up before, and Claude started again there. Until then your
  words are not sent, and you are told so. Version 1.0.0 of the app sends them as
  before.
- Your phone buzzes as soon as Claude asks for permission, no longer about six
  seconds later. This too needs `eyeball init` run again in each repo.
- A permission question leaves **For you** as soon as it is answered, also at the
  computer, no longer only at Claude's next reply. It also goes when its terminal
  has ended or the repo was restarted.
- The repo manager page, opened from another device, now tells you that existing
  Eyeball services may be there and lets you unlock to see them.
- **Start Claude** in the phone app no longer runs what stands right of the cursor in a
  half-typed line. From the chat it opens a new terminal, unless you pick one.

## [0.2.1] - 2026-12-23

Paired with the phone app 1.0.0 (iOS and Android).

### Fixed

- `eyeball setup` no longer sends you to a download of the Android app that isn't
  there yet, and says that a phone's browser works without the app.

## [0.2.0] - 2026-12-23

Paired with the phone app 1.0.0 (iOS and Android).

### Added

- Eyeball is open source: the server and dashboard under the AGPL 3.0, the
  phone app source-available under PolyForm Noncommercial.
- The dashboard header shows a "Built on Eyeball by Antonio Bruchi" link.
- Install or upgrade Eyeball with one command from antoniobruchi.dev. You no
  longer need Node or a copy of the source. Linux only for now:
  `curl -fsSL https://antoniobruchi.dev/install/eyeball.sh | bash`
- `eyeball setup`, which that command starts, walks you through Claude Code, the
  repo manager, your first project, your phone over Tailscale, and talking to
  Claude by voice. Run it again to add what you skipped or to finish what was
  interrupted.
- `eyeball uninstall` removes Eyeball from the computer and from the projects in
  the manager. Your checks and history stay unless you type `delete`.
- `eyeball manager`: one page to add your repos, set them up, start and stop
  them, run them at boot and open each in a new tab. Repo dashboards link back
  to it with "All repos", and `eyeball manager install` keeps it running.
- From that page you can also choose what other devices can reach, change each
  repo's options and environment variables, approve devices, and connect a phone
  or another computer to every repo at once.
- The manager can take over Eyeball services you set up by hand, keeping their
  ports and settings, and puts the old one back if the new one doesn't start.
- You can open Eyeball to your other devices over Tailscale only, not to the
  Wi-Fi or the internet: with `eyeball serve --host tailscale`, or in the
  manager's Settings, where it is the first choice. The computer itself can
  always open it, also while Tailscale is off.

### Changed

- **Connect phone** on a server that only the computer itself reaches now
  suggests `--host tailscale`, which doesn't open it to other networks.
- One owner token and one device approval now cover every repo on the machine.
  Phones that are already connected keep working until you rotate the token.
- Forgetting one of your own devices asks first, as it is signed out of every
  repo. The device list marks the one you are using.
- Remote devices need the terminal password to approve devices, rotate tokens,
  connect a phone or control services, even when the terminal is off.
- `eyeball serve` says when no terminal password is set on any dashboard other
  devices can reach, not only with `--terminal`.
- `eyeball voice-setup` ends by pointing to the manager page, which marks the
  repos that have to restart for it.
- Claude now opens `sudo`, logins and other commands that need your keyboard in
  a dashboard terminal tab every time, instead of telling you to type them with
  `!`. Run `eyeball init` again in a repo to get this.

### Fixed

- Stopping Eyeball in its first moments is no longer ignored.
- Changing a setting in the dashboard no longer deletes a project name you wrote
  in `.eyeball/config.json` by hand.
- Switching back to a Claude tab no longer replaces what you just copied in
  another shell with an old selection from Claude.
- A stray `.eyeball` folder in your home directory no longer makes every folder
  under it look like an Eyeball repo.
- Saving the base URL no longer hides the terminal until you reload the page.
- A device that waits to be let in no longer fills the list by reloading.
- A browser you have shut out shows that it waits for your approval, instead of
  an empty dashboard with the words `device_pending`.
- `eyeball voice-setup` keeps the address you gave for a speech service on
  another computer and no longer makes a token for it on this one. It asks before
  it replaces a token you have, and sends your token only to a program that
  answers as the speech service.

### Security

- `eyeball serve` no longer writes your own login link when its output goes to a
  log, such as a service's journal. Use Connect phone on the dashboard instead.

## [0.1.0] - 2026-12-06

First release, paired with the phone app 1.0.0 (iOS and Android). What
Eyeball does today:

### Added

- A per-repo queue of things a person checks in a browser. Coding agents file
  checks through an MCP server: a page to open or a hosted HTML preview, one
  thing to look at, and why.
- A browser dashboard where you pass or fail each check and leave a note.
  Failed checks become a bug report the agent reads at the start of its next
  session.
- Checks grouped by page, by plan tier and by role or duties, plus probe
  checks that confirm the backend refuses what the UI hides.
- Start and stop buttons for the app under review, with its live log and an
  `.env` editor.
- A files viewer that highlights the files each check covers.
- Remote access over a tunnel with a token, separate tester and probe tokens,
  device approval, and a shared room chat.
- A terminal in the dashboard, behind its own terminal password, and
  interactive commands that Claude hands to a dashboard tab.
- Text you select in a program that copies to the clipboard itself, such as
  Claude Code in fullscreen mode, lands on your computer's clipboard.
- Voice input to Claude, through the separate transcribe service so several
  apps share one loaded speech model, and spoken replies.
- A phone and tablet app (iOS and Android, version 1.0.0): a card per server,
  pairing every repo on a computer from one QR code, the queue, room, devices,
  files and services, full-screen shells with a key bar, and a Claude button
  that starts Claude or records a voice message to it. The terminal unlocks
  with Face ID or fingerprint plus the terminal password.
- `eyeball voice-setup` connects eyeball to the transcribe service and, the
  first time, asks your preferred language (English is the fallback).
- When voice is off, the dashboard's microphone says why and links to the
  transcribe install guide.
- On the phone, the Claude button says why voice is off: transcribe missing,
  not running, still loading, or reporting a problem such as a refused token.
- An error inside one window shows a message in that window with a Try
  again button; the rest of the dashboard keeps working.
