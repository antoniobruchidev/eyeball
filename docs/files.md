# Files

The dashboard has a **Files** window for browsing the repo, and Claude can
send you a single file to look at. Both are owner only. Back to the
[README](../README.md).

## Contents

- [Browsing the repo](#browsing-the-repo)
  - [The Files window](#the-files-window)
  - [The viewer](#the-viewer)
  - [Files on a check](#files-on-a-check)
  - [FILETREE.md summaries](#filetreemd-summaries)
- [Files Claude sends you](#files-claude-sends-you)
  - [The tool](#the-tool)
  - [Where it shows up](#where-it-shows-up)
- [Access](#access)
  - [Owner only](#owner-only)
  - [On the phone](#on-the-phone)

## Browsing the repo

### The Files window

The window shows the repo's tree with a colour dot per file type, one-line
summaries from `FILETREE.md`, a mark on files whose summary is stale, and a
filter.

### The viewer

Clicking a file opens a read-only viewer window: highlighted code, rendered
markdown, images, audio and video. `.html` and `.svg` files are shown as
source, never run.

### Files on a check

A check's pane lists the files it declares, plus any that the check's
commit changed but didn't declare.

### FILETREE.md summaries

The summaries come from `FILETREE.md`. When the repo has none, `eyeball
init` offers the [filetree plugin](https://github.com/nekocode/filetree-skill),
which writes it.

## Files Claude sends you

### The tool

Claude calls `show_eyeball_file(path, reason?)` with a repo-relative file
or directory. It must be tracked by git and not secret-shaped (`.env`,
keys, `.eyeball/`); anything else is refused with the reason. The file is
read from the sending session's checkout, worktrees included.

### Where it shows up

- In the phone app it waits under **New** on
  [For you](mobile-app.md#for-you).
- The phone buzzes "File from <repo>" when **Buzz my phone** is on, and the
  notification opens the file.
- An open dashboard opens a viewer.

## Access

### Owner only

Tester and probe tokens never see any of this, and don't receive a task's
files, commit or branch. The [Host check](remote-access.md#the-host-check)
keeps a rebinding page from reading your source through these routes.

### On the phone

In the [mobile app](mobile-app.md), a repo's page has **Files**. A check lists the
files that belong to it, and a file that Claude sent you opens from
[For you](mobile-app.md#for-you) or the repo's **Claude** page.
