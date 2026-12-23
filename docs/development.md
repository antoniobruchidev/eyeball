# Development

How to work on eyeball itself. Back to the [README](../README.md).

## Contents

- [Setup](#setup)
  - [The dev environment](#the-dev-environment)
  - [Running the working tree](#running-the-working-tree)
- [Tests and builds](#tests-and-builds)
  - [Backend](#backend)
  - [Dashboard](#dashboard)
  - [Mobile app](#mobile-app)
  - [The installer on clean machines](#the-installer-on-clean-machines)
- [Making a release](#making-a-release)
  - [Before the build](#before-the-build)
  - [Build and publish](#build-and-publish)
- [Repository layout](#repository-layout)
  - [Top-level directories](#top-level-directories)
  - [Design history](#design-history)

## Setup

### The dev environment

From a clone of this repo:

```bash
uv sync
```

### Running the working tree

`uv run eyeball …` runs the code in your clone instead of the installed tool. To
install your clone as the tool, see [From source](../README.md#from-source).

## Tests and builds

### Backend

```bash
uv run pytest
```

### Dashboard

The dashboard is React and Vite, in `web/`. It is built into
`src/eyeball/static/`, which is what `eyeball serve` serves, and the build
is not checked in.

```bash
cd web && npm test         # frontend logic
cd web && npm run build    # rebuild into src/eyeball/static/
```

### Mobile app

```bash
cd mobile && npm test
cd mobile && npm run typecheck
```

Builds and over-the-air updates are covered in
[Building and updating](mobile-app.md#building-and-updating).

### The installer on clean machines

```bash
scripts/vm-test.sh ubuntu-24.04 install reboot
```

This installs the commit that is checked out in a throwaway virtual machine,
with the command that people use, and then checks that machine. Nothing is
published for it, and the machine can't reach your computer or your network.
Commit first: changes that are not committed are not tried.

The top of the script lists the images and what it needs. The scenarios are in
`scripts/vm_test_driver.py`. It keeps images, downloads and results in
`VM_TEST_DIR`, `~/.cache/eyeball-vm` unless you set it. That takes several GB.

## Making a release

### Before the build

1. Put the new version in `pyproject.toml` and in the `VERSION=` line of
   `scripts/install.sh`. Run `uv lock`, and in `web/`
   `npm version --no-git-tag-version X.Y.Z`. That brings both lock files and
   `web/package.json` along.
2. In `CHANGELOG.md`, move what is new from `[Unreleased]` to a section for the
   version, with the date. This becomes the release notes.
3. Commit. The build refuses a checkout with changes or with files that git
   doesn't know.

### Build and publish

```bash
scripts/build-release.sh X.Y.Z
```

It builds the commit that is checked out and leaves four files in
`dist-release/`: the wheel with the web page in it, the versions of the
libraries, the checksums of both, and the release notes. It publishes nothing.
At the end it prints one command that tags the commit, pushes the tag and makes
the GitHub release. Run that when you have tried the files.

People get the new version once antoniobruchi.dev serves the
`scripts/install.sh` of that tag, because the script carries the version it
installs. So publish the release first.

## Repository layout

### Top-level directories

| Path | Contents |
|---|---|
| `src/eyeball/` | The Python package: CLI, servers, MCP tools, store |
| `src/eyeball/install/` | The agent skill `eyeball init` installs |
| `web/` | Dashboard source |
| `mobile/` | Expo app |
| `tests/` | Backend tests |
| `scripts/` | The install script, the one that builds a release, and the test on virtual machines |
| `docs/` | These guides |
| `docs/superpowers/` | Design specs and implementation plans |

`FILETREE.md` has a one-line summary of every file.

### Design history

Each feature's design spec and implementation plan live in
`docs/superpowers/specs/` and `docs/superpowers/plans/`, dated by when the
work started. The guides in `docs/` describe how things work now; the specs
record why.
