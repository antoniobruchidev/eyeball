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

`uv run eyeball …` runs the code in your clone instead of the installed
tool. To update the installed tool, see [Upgrade](../README.md#upgrade).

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

## Repository layout

### Top-level directories

| Path | Contents |
|---|---|
| `src/eyeball/` | The Python package: CLI, servers, MCP tools, store |
| `src/eyeball/install/` | The agent skill `eyeball init` installs |
| `web/` | Dashboard source |
| `mobile/` | Expo app |
| `tests/` | Backend tests |
| `docs/` | These guides |
| `docs/superpowers/` | Design specs and implementation plans |

`FILETREE.md` has a one-line summary of every file.

### Design history

Each feature's design spec and implementation plan live in
`docs/superpowers/specs/` and `docs/superpowers/plans/`, dated by when the
work started. The guides in `docs/` describe how things work now; the specs
record why.
