# Service .env Editor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each service row an "Edit .env" button that opens a modal for editing that service's env file, without ever rewriting the parts of the file you did not touch.

**Architecture:** A pure text module (`envfile.py`) parses and rewrites single lines, so comments, blank lines, ordering and `export` prefixes survive by construction. `services.json` gains an optional `env_file`, constrained to directories the service legitimately touches. Three API routes read and write it behind the existing dashboard-header guard, with a SHA-256 revision that refuses a stale write. The dashboard gets its first modal.

**Tech Stack:** Python 3.12+, FastAPI, stdlib `hashlib`/`re`, pytest. React 19 + TypeScript + Vite, vitest (node environment, no jsdom).

**Spec:** `docs/superpowers/specs/2026-08-19-service-env-editor-design.md`

## Global Constraints

- Python `>=3.12`. **No new runtime dependencies** — fastapi, uvicorn, fastmcp only.
- **No new frontend dependencies.** Component tests use `renderToStaticMarkup` from `react-dom/server` in vitest's default node environment. Do not add jsdom or `@testing-library/react`.
- `pyproject.toml` escalates BOTH `ResourceWarning` and `pytest.PytestUnraisableExceptionWarning` to errors. An unclosed handle fails the suite; never add a suppression.
- **The browser never names a path.** These routes take a body — the value is browser-originated by definition — but the file comes from `services.json` on disk. `start`/`stop` still take no body at all; that rule is unchanged.
- A key must match `^[A-Za-z_][A-Za-z0-9_]*$`. A value containing a newline is **rejected**, never escaped.
- Writes go through a temp file in the same directory plus `os.replace`.
- `env_file` must resolve inside the repo root, the service's own `cwd`, or a step's `cwd`; symlinks resolved before the check; basename must be `.env`, `.env.*` or `*.env`.
- Docstrings explain *why*, not *what*.
- Backend: `uv run pytest -q` (371 pass now). Frontend: `cd web && npm test` (73), `npx tsc -b`, `npm run lint`, `npm run build`.

## File Structure

**Created:**

| File | Responsibility |
|---|---|
| `src/eyeball/envfile.py` | Parse env text into entries; rewrite or drop exactly one line. Pure: text in, text out. |
| `tests/test_envfile.py` | The fidelity guarantees — what survives a write. |
| `tests/test_api_env.py` | The three routes, the revision, the injection guards. |
| `web/src/lib/env.ts` | Masking and row-state helpers, pure. |
| `web/src/lib/env.test.ts` | Tests for the above. |
| `web/src/components/EnvModal.tsx` | The modal: rows, reveal, edit, delete, empty state. |
| `web/src/components/EnvModal.test.tsx` | Static rendering assertions. |

**Modified:**

| File | Change |
|---|---|
| `src/eyeball/services.py` | `env_file` field, its validation, `env_file_path()`. |
| `src/eyeball/api.py` | The three env routes and the atomic write. |
| `tests/test_services_config.py` | Validation cases for `env_file`. |
| `web/src/types.ts` | `EnvEntry`, `EnvFile`. |
| `web/src/lib/api.ts` | `fetchEnv`, `saveEnvValue`, `deleteEnvKey`. |
| `web/src/components/ServicesStrip.tsx` | The button, and the modal's data and open state. |
| `web/src/styles.css` | Modal and row styles. |
| `src/eyeball/install/SKILL.md` | Confirming a location; offering to start the dashboard for a preview. |

---

### Task 1: The env file parser and writer

**Files:**
- Create: `src/eyeball/envfile.py`
- Create: `tests/test_envfile.py`

**Interfaces:**
- Consumes: nothing. Standalone and pure.
- Produces:
  - `envfile.Entry` — frozen dataclass `key: str`, `value: str`, `line: int`, `quote: str` (`""`, `'"'` or `"'"`), `export: bool`, `editable: bool`, `reason: str`.
  - `envfile.KEY_RE` — compiled `^[A-Za-z_][A-Za-z0-9_]*$`.
  - `envfile.parse(text: str) -> list[Entry]`
  - `envfile.set_value(text: str, key: str, value: str) -> str` — raises `ValueError` for a bad key, a newline in the value, or a key whose entry is not editable.
  - `envfile.remove(text: str, key: str) -> str` — raises `KeyError` when absent, `ValueError` when not editable.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_envfile.py`:

```python
import pytest

from eyeball import envfile

SAMPLE = """\
# Database
DB_HOST=localhost
DB_PORT=5432

# Secrets — do not commit
export API_KEY="s3cr3t value"
EMPTY=
QUOTED='single'
"""


def test_parse_finds_every_assignment():
    keys = [e.key for e in envfile.parse(SAMPLE)]

    assert keys == ["DB_HOST", "DB_PORT", "API_KEY", "EMPTY", "QUOTED"]


def test_parse_unwraps_quotes_and_records_the_style():
    by_key = {e.key: e for e in envfile.parse(SAMPLE)}

    assert by_key["API_KEY"].value == "s3cr3t value"
    assert by_key["API_KEY"].quote == '"'
    assert by_key["API_KEY"].export is True
    assert by_key["QUOTED"].value == "single"
    assert by_key["QUOTED"].quote == "'"
    assert by_key["EMPTY"].value == ""
    assert by_key["DB_HOST"].export is False


def test_an_edit_leaves_every_other_line_byte_identical():
    """The whole point: your file is yours, we touch one line."""
    after = envfile.set_value(SAMPLE, "DB_PORT", "6543")

    before_lines = SAMPLE.splitlines()
    after_lines = after.splitlines()
    assert len(before_lines) == len(after_lines)
    for index, (was, now) in enumerate(zip(before_lines, after_lines)):
        if index == 2:
            assert now == "DB_PORT=6543"
        else:
            assert now == was, f"line {index} changed: {was!r} -> {now!r}"


def test_an_export_prefix_survives_an_edit():
    after = envfile.set_value(SAMPLE, "API_KEY", "new secret")

    assert 'export API_KEY="new secret"' in after


def test_a_single_quoted_value_keeps_its_style():
    after = envfile.set_value(SAMPLE, "QUOTED", "still single")

    assert "QUOTED='still single'" in after


def test_a_value_is_quoted_only_when_it_has_to_be():
    assert "DB_HOST=example.test" in envfile.set_value(SAMPLE, "DB_HOST", "example.test")
    assert 'DB_HOST="two words"' in envfile.set_value(SAMPLE, "DB_HOST", "two words")
    assert 'DB_HOST="has#hash"' in envfile.set_value(SAMPLE, "DB_HOST", "has#hash")


def test_a_double_quote_inside_a_value_is_escaped():
    after = envfile.set_value(SAMPLE, "DB_HOST", 'say "hi"')

    assert r'DB_HOST="say \"hi\""' in after
    assert envfile.parse(after)[0].value == 'say "hi"'


def test_setting_an_absent_key_appends_it():
    after = envfile.set_value(SAMPLE, "NEW_KEY", "value")

    assert after.startswith(SAMPLE)
    assert after.rstrip().endswith("NEW_KEY=value")


def test_appending_to_a_file_with_no_trailing_newline_does_not_join_lines():
    after = envfile.set_value("A=1", "B", "2")

    assert after.splitlines() == ["A=1", "B=2"]


def test_removing_a_key_drops_exactly_its_line():
    after = envfile.remove(SAMPLE, "DB_PORT")

    assert "DB_PORT" not in after
    assert "# Database" in after
    assert len(after.splitlines()) == len(SAMPLE.splitlines()) - 1


def test_removing_an_absent_key_is_an_error():
    with pytest.raises(KeyError):
        envfile.remove(SAMPLE, "NOPE")


MULTILINE = """\
BEFORE=1
PRIVATE_KEY="-----BEGIN KEY-----
abc
-----END KEY-----"
AFTER=2
"""


def test_a_multiline_value_is_reported_but_not_editable():
    """A line-based writer cannot touch this safely, so it says so."""
    by_key = {e.key: e for e in envfile.parse(MULTILINE)}

    assert by_key["PRIVATE_KEY"].editable is False
    assert "multiple lines" in by_key["PRIVATE_KEY"].reason
    assert by_key["BEFORE"].editable is True
    assert by_key["AFTER"].editable is True, "parsing resumed after the block"


def test_editing_around_a_multiline_value_leaves_it_byte_identical():
    after = envfile.set_value(MULTILINE, "AFTER", "3")

    assert '-----BEGIN KEY-----\nabc\n-----END KEY-----"' in after
    assert after.splitlines()[0] == "BEFORE=1"


def test_a_multiline_value_cannot_be_written_or_removed():
    with pytest.raises(ValueError):
        envfile.set_value(MULTILINE, "PRIVATE_KEY", "nope")
    with pytest.raises(ValueError):
        envfile.remove(MULTILINE, "PRIVATE_KEY")


@pytest.mark.parametrize("key", ["1BAD", "has space", "has=equals", "", "a\nb"])
def test_an_unusable_key_is_refused(key):
    with pytest.raises(ValueError):
        envfile.set_value(SAMPLE, key, "x")


def test_a_newline_in_a_value_is_refused_rather_than_escaped():
    with pytest.raises(ValueError):
        envfile.set_value(SAMPLE, "DB_HOST", "one\ntwo")


def test_the_last_occurrence_is_the_one_edited():
    """It is the value the process ends up with, so it is the one that matters."""
    text = "DUPE=first\nDUPE=second\n"

    after = envfile.set_value(text, "DUPE", "third")

    assert after.splitlines() == ["DUPE=first", "DUPE=third"]


def test_parse_ignores_lines_that_are_not_assignments():
    assert envfile.parse("# just a comment\n\n   \nnot an assignment\n") == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_envfile.py -v`
Expected: collection error — `ModuleNotFoundError: No module named 'eyeball.envfile'`.

- [ ] **Step 3: Write `src/eyeball/envfile.py`**

```python
from __future__ import annotations

import re
from dataclasses import dataclass

# The same shape a shell would accept, and the same one the API validates
# against: a key is written into a line of a file, so anything outside this
# could inject a line of its own.
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_ASSIGN = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")

_MULTILINE_REASON = "value spans multiple lines"


@dataclass(frozen=True)
class Entry:
    """One assignment, and whether we are willing to rewrite it.

    `editable` is False for a value we can read but cannot safely change —
    today only a quoted value that runs past the end of its line. Reporting
    it beats hiding it: the human sees the key exists, and sees why the
    controls are missing, instead of wondering where it went.
    """

    key: str
    value: str
    line: int
    quote: str
    export: bool
    editable: bool
    reason: str


def parse(text: str) -> list[Entry]:
    """Every assignment in the file, in the order it appears.

    Line-based on purpose. The writer rewrites a single line, so the parser
    must agree with it about what a line is — anything cleverer would let
    the two disagree about a file they both touch.
    """
    entries: list[Entry] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = _ASSIGN.match(lines[index])
        if match is None:
            index += 1
            continue
        key, raw = match.group(1), match.group(2)
        value, quote, closed = _read_value(raw)
        export = lines[index].lstrip().startswith("export ")
        if closed:
            entries.append(
                Entry(key, value, index, quote, export, editable=True, reason="")
            )
            index += 1
            continue
        entries.append(
            Entry(key, raw.strip(), index, quote, export, False, _MULTILINE_REASON)
        )
        # Skip the rest of the block so its contents are never mistaken for
        # assignments of their own — a PEM body can contain almost anything.
        index = _end_of_block(lines, index, quote)
    return entries


def _read_value(raw: str) -> tuple[str, str, bool]:
    """The value, its quote style, and whether the quote closed on this line."""
    stripped = raw.strip()
    if stripped[:1] in ('"', "'"):
        quote = stripped[0]
        body = stripped[1:]
        closing = _closing_index(body, quote)
        if closing is None:
            return stripped, quote, False
        return _unescape(body[:closing], quote), quote, True
    # Unquoted: an inline comment starts at a hash that follows whitespace,
    # so a value may still contain one (a colour, a fragment) unspaced.
    without_comment = re.split(r"\s#", stripped, maxsplit=1)[0]
    return without_comment.strip(), "", True


def _closing_index(body: str, quote: str) -> int | None:
    escaped = False
    for position, char in enumerate(body):
        if escaped:
            escaped = False
            continue
        if char == "\\" and quote == '"':
            escaped = True
            continue
        if char == quote:
            return position
    return None


def _unescape(body: str, quote: str) -> str:
    if quote != '"':
        return body
    return body.replace('\\"', '"').replace("\\\\", "\\")


def _end_of_block(lines: list[str], start: int, quote: str) -> int:
    for index in range(start + 1, len(lines)):
        if _closing_index(lines[index], quote) is not None:
            return index + 1
    return len(lines)


def _needs_quotes(value: str) -> bool:
    return any(char in value for char in ' \t#"\'')


def _render(value: str, quote: str) -> str:
    if quote == "'" and "'" not in value and "\\" not in value:
        return f"'{value}'"
    if quote or _needs_quotes(value):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _check(key: str, value: str | None = None) -> None:
    if not KEY_RE.match(key):
        raise ValueError(
            f"{key!r} is not a usable key: letters, digits and underscores, "
            f"not starting with a digit"
        )
    if value is not None and "\n" in value:
        raise ValueError(
            "a value cannot contain a newline: a multi-line value is exactly "
            "what this editor refuses to write"
        )


def _target(text: str, key: str) -> Entry | None:
    """The occurrence that matters.

    The last one, because that is the value a loader leaves in the
    environment — editing an earlier duplicate would change a line the
    process never reads.
    """
    found = [entry for entry in parse(text) if entry.key == key]
    return found[-1] if found else None


def set_value(text: str, key: str, value: str) -> str:
    """Rewrite one line, or append one. Everything else is returned as it was."""
    _check(key, value)
    entry = _target(text, key)
    if entry is not None and not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")

    lines = text.splitlines()
    if entry is None:
        lines.append(f"{key}={_render(value, '')}")
    else:
        prefix = "export " if entry.export else ""
        indent = lines[entry.line][: len(lines[entry.line]) - len(lines[entry.line].lstrip())]
        lines[entry.line] = f"{indent}{prefix}{key}={_render(value, entry.quote)}"
    return "\n".join(lines) + "\n"


def remove(text: str, key: str) -> str:
    """Drop one line. A key that is not there is the caller's mistake."""
    _check(key)
    entry = _target(text, key)
    if entry is None:
        raise KeyError(key)
    if not entry.editable:
        raise ValueError(f"{key} is not editable: {entry.reason}")
    lines = text.splitlines()
    del lines[entry.line]
    return "\n".join(lines) + "\n" if lines else ""
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_envfile.py -v`
Expected: all PASS.

- [ ] **Step 5: Run the full suite**

Run: `uv run pytest -q`
Expected: 371 plus the new tests, nothing broken.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/envfile.py tests/test_envfile.py
git commit -m "feat: parse and rewrite a .env file one line at a time

Text in, text out, so comments, blank lines, ordering and export
prefixes survive because nothing ever rewrites them. A quoted value that
runs past its line is reported and refused rather than mangled."
```

---
### Task 2: `env_file` in the schema, and where it may point

**Files:**
- Modify: `src/eyeball/services.py`
- Modify: `tests/test_services_config.py`

**Interfaces:**
- Consumes: `envfile` is not needed here; this task is schema only.
- Produces:
  - `services.Service` gains `env_file: str = ""`.
  - `services.env_file_path(service, repo_root) -> Path` — the declared file resolved, or `<service cwd>/.env` when nothing is declared. Always absolute.
  - `services.ENV_NAME_RE` — compiled `^(\.env(\..+)?|.+\.env)$`.

**Why the default is computed rather than stored:** a service with no `env_file` still gets the button, and the first save creates `<cwd>/.env`. Writing that default into `services.json` would put a field there the agent never declared, and the file has exactly one writer.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_services_config.py`:

```python
def test_env_file_defaults_to_dot_env_in_the_service_directory(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}]},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == ""
    assert services.env_file_path(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web" / ".env"
    ).resolve()


def test_a_declared_env_file_resolves_against_the_repo_root(eyeball_dir):
    (eyeball_dir.parent / "apps" / "web").mkdir(parents=True)
    write(eyeball_dir, {"services": [
        {"name": "web", "cwd": "apps/web", "start": [{"cmd": "npm run dev"}],
         "env_file": "apps/web/.env.local"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.env_file_path(service, eyeball_dir.parent) == (
        eyeball_dir.parent / "apps" / "web" / ".env.local"
    ).resolve()


def test_an_env_file_may_live_in_a_step_directory(eyeball_dir):
    """The cross-repo case: the service runs a step over there, so its
    configuration may live over there too."""
    (eyeball_dir.parent / "infra").mkdir()
    write(eyeball_dir, {"services": [
        {"name": "api", "start": [{"cmd": "docker compose up -d", "cwd": "infra"}],
         "env_file": "infra/.env"},
    ]})

    [service] = services.load(eyeball_dir)

    assert services.env_file_path(service, eyeball_dir.parent).name == ".env"


def test_an_env_file_outside_every_service_directory_is_rejected(eyeball_dir, tmp_path):
    """The rule that stops this becoming an editor for any file on disk."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}],
         "env_file": str(outside / ".env")},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert "web" in str(caught.value)
    assert str(outside) in str(caught.value)


def test_a_symlink_pointing_out_of_the_tree_is_rejected(eyeball_dir, tmp_path):
    """Resolved before the check, so the link is followed and then judged."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".env").write_text("SECRET=1\n")
    (eyeball_dir.parent / ".env").symlink_to(outside / ".env")
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


@pytest.mark.parametrize("name", ["config.json", "credentials", "envy", ".environment"])
def test_a_file_that_is_not_an_env_file_is_rejected(eyeball_dir, name):
    """The button says Edit .env; it must not become edit any file."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": name},
    ]})

    with pytest.raises(services.Invalid) as caught:
        services.load(eyeball_dir)

    assert name in str(caught.value)


@pytest.mark.parametrize("name", [".env", ".env.local", "production.env"])
def test_env_shaped_names_are_accepted(eyeball_dir, name):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": name},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == name


def test_an_env_file_that_is_a_directory_is_rejected(eyeball_dir):
    (eyeball_dir.parent / ".env").mkdir()
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)


def test_a_missing_env_file_is_not_an_error(eyeball_dir):
    """It is created on the first save; declaring it early is normal."""
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]})

    [service] = services.load(eyeball_dir)

    assert service.env_file == ".env"


def test_a_non_string_env_file_is_rejected(eyeball_dir):
    write(eyeball_dir, {"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": 3},
    ]})

    with pytest.raises(services.Invalid):
        services.load(eyeball_dir)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_services_config.py -q -k env_file`
Expected: FAIL — `AttributeError: module 'eyeball.services' has no attribute 'env_file_path'`.

- [ ] **Step 3: Add the field and the resolver**

In `src/eyeball/services.py`, extend `_OPTIONAL` and the dataclass:

```python
_OPTIONAL = ("cwd", "url", "instructions", "env_file")

# `.env`, `.env.local`, `production.env`. The dashboard's button says
# "Edit .env"; a name outside this shape means it is being pointed at
# something that is not configuration.
ENV_NAME_RE = re.compile(r"^(\.env(\..+)?|.+\.env)$")
```

Add `env_file: str = ""` to `Service`, after `instructions`.

Add the resolver beside `step_cwd`:

```python
def env_file_path(service: Service, repo_root: Path) -> Path:
    """The env file this service edits, always absolute.

    Undeclared means `<service cwd>/.env` — computed here rather than
    written into `services.json`, because that file has one writer and it
    is not us. Resolved the same way a step's `cwd` is, so the schema has
    one resolution rule rather than two.
    """
    if service.env_file:
        return (Path(repo_root) / service.env_file).resolve()
    return resolved_cwd(service, repo_root) / ".env"
```

- [ ] **Step 4: Validate where it may point**

In `_one`, after `start` and `stop` are parsed and before `Service(...)` is constructed, add:

```python
    if values["env_file"]:
        target = (Path(root) / values["env_file"]).resolve()
        if not ENV_NAME_RE.match(target.name):
            raise Invalid(
                f'.eyeball/{FILENAME}: service "{name}" has env_file '
                f'"{values["env_file"]}", which is not an env file — expected '
                f".env, .env.<something> or <something>.env"
            )
        # Everywhere this service legitimately runs, plus the repo itself.
        # Resolved paths, so a symlink out of the tree has already been
        # followed by the time it is judged.
        allowed = {Path(root).resolve(), (Path(root) / values["cwd"]).resolve()}
        for step in start + stop:
            allowed.add((Path(root) / (step.cwd or values["cwd"])).resolve())
        if not any(target == d or d in target.parents for d in allowed):
            raise Invalid(
                f'.eyeball/{FILENAME}: service "{name}" has env_file '
                f'"{target}", which is outside this repo and every directory '
                f"the service runs in. Declaring it would let the dashboard "
                f"edit a file that has nothing to do with this service."
            )
        if target.is_dir():
            raise Invalid(
                f'.eyeball/{FILENAME}: service "{name}" has env_file '
                f'"{target}", which is a directory'
            )
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_services_config.py -v` then `uv run pytest -q`
Expected: all PASS.

- [ ] **Step 6: Verify the location rule discriminates**

Delete the `allowed`/`any(...)` check, run `uv run pytest tests/test_services_config.py -q -k "outside or symlink"`, confirm both fail, restore.

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/services.py tests/test_services_config.py
git commit -m "feat: declare a service's env file, and constrain where it points

The location rule is what stops this becoming an editor for any file on
disk: the resolved path must sit in the repo, the service's directory, or
a step's — symlinks followed before the check, and the name required to
look like configuration."
```

---
### Task 3: The three routes

**Files:**
- Modify: `src/eyeball/api.py`
- Create: `tests/test_api_env.py`

**Interfaces:**
- Consumes: `envfile.parse/set_value/remove/KEY_RE`, `services.env_file_path`, the existing `_require_service` and `_from_the_dashboard`.
- Produces:
  - `api.ENV_ABSENT = "absent"` — the revision of a file that does not exist.
  - `GET /api/services/{name}/env` → `{path, exists, revision, entries: [{key, value, editable, reason}]}`
  - `PUT /api/services/{name}/env` — body `{revision, key, value}` → the same shape, with the new revision.
  - `DELETE /api/services/{name}/env/{key}?revision=…` → the same shape.

**Why these take a body when `start` and `stop` do not:** the value is browser-originated by definition, so there is nothing to take from disk. What survives is the rule underneath — the browser names a service and a key, never a path. Say so in the docstrings; a later reader must not read this as the body rule being relaxed.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_api_env.py`:

```python
import json

import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}

SAMPLE = """\
# Database
DB_HOST=localhost
DB_PORT=5432
"""


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    (d / "services.json").write_text(json.dumps({"services": [
        {"name": "web", "start": [{"cmd": "npm run dev"}], "env_file": ".env"},
    ]}))
    return d


@pytest.fixture
def env_path(eyeball_dir):
    return eyeball_dir.parent / ".env"


@pytest.fixture
def client(eyeball_dir):
    return TestClient(api.create_app(eyeball_dir), headers=DASHBOARD)


def read(client):
    return client.get("/api/services/web/env").json()


def test_a_missing_file_reports_absent_rather_than_failing(client, env_path):
    body = read(client)

    assert body["exists"] is False
    assert body["revision"] == api.ENV_ABSENT
    assert body["entries"] == []
    assert body["path"] == str(env_path.resolve())


def test_an_existing_file_is_listed(client, env_path):
    env_path.write_text(SAMPLE)

    body = read(client)

    assert body["exists"] is True
    assert [e["key"] for e in body["entries"]] == ["DB_HOST", "DB_PORT"]
    assert body["entries"][0]["value"] == "localhost"
    assert body["entries"][0]["editable"] is True


def test_a_write_touches_only_its_own_line(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_PORT", "value": "6543"})

    assert response.status_code == 200
    assert env_path.read_text() == SAMPLE.replace("5432", "6543")
    assert response.json()["revision"] != revision


def test_the_first_write_creates_the_file(client, env_path):
    assert not env_path.exists()

    response = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "NEW", "value": "1"})

    assert response.status_code == 200
    assert env_path.read_text() == "NEW=1\n"


def test_two_tabs_cannot_both_create_the_file(client, env_path):
    """Both opened an empty modal, so both hold the absent sentinel."""
    first = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "A", "value": "1"})
    second = client.put("/api/services/web/env", json={
        "revision": api.ENV_ABSENT, "key": "B", "value": "2"})

    assert first.status_code == 200
    assert second.status_code == 409
    assert env_path.read_text() == "A=1\n", "the second write clobbered the first"


def test_a_stale_write_is_refused_and_shows_what_is_there_now(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]
    env_path.write_text(SAMPLE + "ADDED_ELSEWHERE=1\n")

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "clobber"})

    assert response.status_code == 409
    assert "ADDED_ELSEWHERE" in [e["key"] for e in response.json()["detail"]["entries"]]
    assert "clobber" not in env_path.read_text()


def test_deleting_drops_one_key(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.delete(f"/api/services/web/env/DB_PORT?revision={revision}")

    assert response.status_code == 200
    assert "DB_PORT" not in env_path.read_text()
    assert "# Database" in env_path.read_text()


def test_deleting_an_absent_key_is_a_404(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.delete(f"/api/services/web/env/NOPE?revision={revision}")

    assert response.status_code == 404


def test_a_stale_delete_is_refused(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]
    env_path.write_text(SAMPLE + "LATER=1\n")

    response = client.delete(f"/api/services/web/env/DB_PORT?revision={revision}")

    assert response.status_code == 409
    assert "DB_PORT" in env_path.read_text()


@pytest.mark.parametrize("key", ["1BAD", "has space", "a=b", "a\nb"])
def test_a_key_that_could_inject_a_line_is_refused(client, env_path, key):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": key, "value": "x"})

    assert response.status_code == 400
    assert env_path.read_text() == SAMPLE


def test_a_newline_in_a_value_is_refused_rather_than_escaped(client, env_path):
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    response = client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "one\ntwo"})

    assert response.status_code == 400
    assert env_path.read_text() == SAMPLE


def test_the_body_cannot_name_a_file(client, env_path, tmp_path):
    """The invariant that survives these routes taking a body at all."""
    victim = tmp_path / "victim.env"
    victim.write_text("UNTOUCHED=1\n")
    env_path.write_text(SAMPLE)
    revision = read(client)["revision"]

    client.put("/api/services/web/env", json={
        "revision": revision, "key": "DB_HOST", "value": "x",
        "path": str(victim), "env_file": str(victim)})

    assert victim.read_text() == "UNTOUCHED=1\n"
    assert "x" in env_path.read_text(), "the declared file is the one written"


def test_an_unknown_service_is_a_404(client):
    assert client.get("/api/services/nope/env").status_code == 404


def test_every_env_route_requires_the_dashboard_header(eyeball_dir, env_path):
    env_path.write_text(SAMPLE)
    drive_by = TestClient(api.create_app(eyeball_dir))

    assert drive_by.get("/api/services/web/env").status_code == 403
    assert drive_by.put("/api/services/web/env", json={
        "revision": "x", "key": "A", "value": "1"}).status_code == 403
    assert drive_by.delete("/api/services/web/env/DB_HOST?revision=x").status_code == 403
    assert env_path.read_text() == SAMPLE
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_api_env.py -v`
Expected: FAIL — `AttributeError: module 'eyeball.api' has no attribute 'ENV_ABSENT'`, then 404s from routes that do not exist.

- [ ] **Step 3: Add the module-level pieces**

At the top of `src/eyeball/api.py`, extend the imports with `hashlib`, `os`, `uuid`, and `envfile`:

```python
import hashlib
import os
import uuid
```
```python
from . import config, envfile, services as services_mod, store, supervisor as supervisor_mod
```

and beside `DASHBOARD_HEADER`:

```python
# The revision of a file that is not there yet. A real hash can never equal
# it, which is what makes creation safe: two tabs that both opened an empty
# modal both hold this, so the second to save finds a hash where it expected
# the sentinel and is refused.
ENV_ABSENT = "absent"


class EnvWriteBody(BaseModel):
    revision: str
    key: str
    value: str


def _env_revision(text: str | None) -> str:
    if text is None:
        return ENV_ABSENT
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_env_atomically(path: Path, text: str) -> None:
    """Replace the file in one step.

    A half-written `.env` is worse than an unwritten one: it stops the
    service booting at all, and the human has no copy of what was there. The
    temp file is uuid-suffixed and sits in the same directory, so two writers
    cannot collide and `os.replace` stays on one filesystem.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(text)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
```

- [ ] **Step 4: Add the routes**

In `create_app`, before `_mount_static(app)`:

```python
    def _env_file(name: str) -> Path:
        return services_mod.env_file_path(_require_service(name), eyeball_dir.parent)

    def _read_env(path: Path) -> tuple[str | None, dict]:
        """The file's text and the body describing it, or None and an empty body."""
        try:
            text = path.read_text()
        except FileNotFoundError:
            return None, {"path": str(path), "exists": False,
                          "revision": ENV_ABSENT, "entries": []}
        except OSError as exc:
            raise ValidationError(f"could not read {path}: {exc.strerror or exc}")
        return text, {
            "path": str(path),
            "exists": True,
            "revision": _env_revision(text),
            "entries": [
                {"key": e.key, "value": e.value,
                 "editable": e.editable, "reason": e.reason}
                for e in envfile.parse(text)
            ],
        }

    @app.get(
        "/api/services/{name}/env", dependencies=[Depends(_from_the_dashboard)]
    )
    def read_env(name: str):
        """The service's env file, listed.

        Behind the dashboard header like every mutating route, even though it
        only reads: this is the one response that carries secrets, and the
        header is what makes a cross-origin page unable to read it.
        """
        return _read_env(_env_file(name))[1]

    def _guard(path: Path, revision: str) -> str:
        """The file's current text, or 409 if it moved since the caller looked."""
        text, body = _read_env(path)
        if body["revision"] != revision:
            raise Conflict({"message": f"{path} changed since you opened it",
                            "entries": body["entries"],
                            "revision": body["revision"]})
        return text or ""

    @app.put(
        "/api/services/{name}/env", dependencies=[Depends(_from_the_dashboard)]
    )
    def write_env(name: str, body: EnvWriteBody):
        """Set one key.

        This route takes a body where `start` and `stop` refuse one, and the
        difference is worth stating rather than discovering: a command must
        come from disk because the browser has no business supplying one,
        whereas a value is browser-originated by definition. The rule
        underneath is unchanged — the browser names a service and a key, and
        the *path* comes from `services.json`. Nothing in this body can
        redirect the write.
        """
        path = _env_file(name)
        text = _guard(path, body.revision)
        try:
            updated = envfile.set_value(text, body.key, body.value)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        _write_env_atomically(path, updated)
        return _read_env(path)[1]

    @app.delete(
        "/api/services/{name}/env/{key}", dependencies=[Depends(_from_the_dashboard)]
    )
    def delete_env(name: str, key: str, revision: str):
        """Remove one key. The path still comes from disk, not from the caller."""
        path = _env_file(name)
        text = _guard(path, revision)
        try:
            updated = envfile.remove(text, key)
        except KeyError:
            raise NotFound(f"{path} has no key {key!r}") from None
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        _write_env_atomically(path, updated)
        return _read_env(path)[1]
```

`Conflict` currently carries a string. Widen its handler so a dict body survives to the client — the modal needs the entries to show what changed:

```python
    @app.exception_handler(Conflict)
    async def _conflict(_: Request, exc: Conflict):
        detail = exc.args[0] if exc.args else str(exc)
        return JSONResponse(status_code=409, content={"detail": detail})
```

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_api_env.py -v` then `uv run pytest -q`
Expected: all PASS. If an existing 409 test asserted `detail` was a string, it still is — only the env routes pass a dict.

- [ ] **Step 6: Verify the revision guard discriminates**

Delete the `if body["revision"] != revision` check, run `uv run pytest tests/test_api_env.py -q -k "stale or two_tabs"`, confirm all three fail, restore.

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/api.py tests/test_api_env.py
git commit -m "feat: read and write a service's env file over the API

These routes take a body where start and stop refuse one, and the rule
underneath is unchanged: the browser names a service and a key, never a
path. A SHA-256 revision refuses a stale write, with the absent sentinel
making creation safe against two tabs."
```

---
### Task 4: Frontend types, client and helpers

**Files:**
- Modify: `web/src/types.ts`, `web/src/lib/api.ts`
- Create: `web/src/lib/env.ts`, `web/src/lib/env.test.ts`

**Interfaces:**
- Consumes: the API shapes from Task 3.
- Produces:
  - `types.EnvEntry` — `{key: string; value: string; editable: boolean; reason: string}`
  - `types.EnvFile` — `{path: string; exists: boolean; revision: string; entries: EnvEntry[]}`
  - `lib/env.ts`: `masked(value: string): string`, `ENV_KEY_RE`, `isUsableKey(key: string): boolean`
  - `lib/api.ts`: `fetchEnv(name)`, `saveEnvValue(name, revision, key, value)`, `deleteEnvKey(name, revision, key)`

- [ ] **Step 1: Write the failing tests**

Create `web/src/lib/env.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { ENV_KEY_RE, isUsableKey, masked } from './env'

describe('masked', () => {
  it('hides the value without hinting at its length', () => {
    // A mask that tracked length would leak how long the secret is, which
    // is exactly the kind of thing you cannot un-leak from a screenshot.
    expect(masked('short')).toBe(masked('a-very-long-secret-value'))
  })

  it('is not empty, so a masked row still looks like it holds something', () => {
    expect(masked('x').length).toBeGreaterThan(0)
  })

  it('masks an empty value too, rather than revealing that it is empty', () => {
    expect(masked('')).toBe(masked('anything'))
  })
})

describe('isUsableKey', () => {
  it('accepts the shape the server accepts', () => {
    expect(isUsableKey('DB_HOST')).toBe(true)
    expect(isUsableKey('_private')).toBe(true)
  })

  it('rejects what the server would reject, so the modal can say so first', () => {
    expect(isUsableKey('1BAD')).toBe(false)
    expect(isUsableKey('has space')).toBe(false)
    expect(isUsableKey('a=b')).toBe(false)
    expect(isUsableKey('')).toBe(false)
  })

  it('is the same rule the server uses', () => {
    expect(ENV_KEY_RE.source).toBe('^[A-Za-z_][A-Za-z0-9_]*$')
  })
})
```

- [ ] **Step 2: Run it to verify it fails**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `./env`.

- [ ] **Step 3: Add the types**

Append to `web/src/types.ts`:

```ts
export interface EnvEntry {
  key: string
  value: string
  /** False for a value the server will not rewrite — see `reason`. */
  editable: boolean
  reason: string
}

export interface EnvFile {
  /** Absolute, and always shown: nobody should have to guess which file they edited. */
  path: string
  exists: boolean
  /** SHA-256 of the bytes, or "absent". Sent back on every write. */
  revision: string
  entries: EnvEntry[]
}
```

- [ ] **Step 4: Write `web/src/lib/env.ts`**

```ts
/** The same rule the server enforces, so the modal can refuse first.
 *
 * Duplicated deliberately rather than fetched: a key is written into a line
 * of a file, and the server must reject a bad one whatever the client
 * believes. This copy only saves a round trip. */
export const ENV_KEY_RE = /^[A-Za-z_][A-Za-z0-9_]*$/

export function isUsableKey(key: string): boolean {
  return ENV_KEY_RE.test(key)
}

/** What a hidden value looks like.
 *
 * Fixed width on purpose: a mask that followed the value's length would
 * leak how long the secret is, and a screenshot cannot un-leak it. */
export function masked(_value: string): string {
  return '••••••••'
}
```

- [ ] **Step 5: Extend the API client**

Append to `web/src/lib/api.ts` (and add `EnvFile` to the type import at the top):

```ts
export function fetchEnv(name: string) {
  return json<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      headers: DASHBOARD_HEADERS,
    }),
  )
}

/** Set one key.
 *
 * `revision` is what the server checks before writing: it refuses rather
 * than clobbering a file that moved since the modal opened. */
export function saveEnvValue(
  name: string, revision: string, key: string, value: string,
) {
  return json<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      method: 'PUT',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ revision, key, value }),
    }),
  )
}

export function deleteEnvKey(name: string, revision: string, key: string) {
  const query = `?revision=${encodeURIComponent(revision)}`
  return json<EnvFile>(
    fetch(
      `/api/services/${encodeURIComponent(name)}/env/${encodeURIComponent(key)}${query}`,
      { method: 'DELETE', headers: DASHBOARD_HEADERS },
    ),
  )
}
```

- [ ] **Step 6: Verify**

Run: `cd web && npm test && npx tsc -b && npm run lint`
Expected: all clean.

- [ ] **Step 7: Commit**

```bash
git add web/src/types.ts web/src/lib/env.ts web/src/lib/env.test.ts web/src/lib/api.ts
git commit -m "feat(web): types and client for the env editor

The mask is fixed width: one that followed the value's length would leak
how long the secret is, and a screenshot cannot un-leak that."
```

---

### Task 5: The modal

**Files:**
- Create: `web/src/components/EnvModal.tsx`, `web/src/components/EnvModal.test.tsx`

**Interfaces:**
- Consumes: `types.EnvFile`, `lib/env.ts`.
- Produces: `<EnvModal file={EnvFile | null} error={string | null} busy={boolean} onSave={(key, value) => void} onDelete={(key) => void} onClose={() => void} />`

**Presentational on purpose.** The strip owns the fetching and passes `file` down, which is what makes the rows renderable in a test — a component that fetched on mount would render only a spinner under `renderToStaticMarkup`, and this project has no DOM environment to drive it further.

- [ ] **Step 1: Write the failing tests**

Create `web/src/components/EnvModal.test.tsx`:

```tsx
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { EnvModal } from './EnvModal'
import type { EnvFile } from '../types'

const noop = () => {}

function file(over: Partial<EnvFile> = {}): EnvFile {
  return {
    path: '/repo/apps/web/.env',
    exists: true,
    revision: 'abc123',
    entries: [
      { key: 'DB_HOST', value: 'localhost', editable: true, reason: '' },
      { key: 'API_KEY', value: 's3cr3t', editable: true, reason: '' },
    ],
    ...over,
  }
}

function render(over: Partial<EnvFile> | null = {}, props = {}) {
  return renderToStaticMarkup(
    <EnvModal
      file={over === null ? null : file(over)}
      error={null}
      busy={false}
      onSave={noop}
      onDelete={noop}
      onClose={noop}
      {...props}
    />,
  )
}

describe('EnvModal', () => {
  it('always shows which file it is editing', () => {
    expect(render()).toContain('/repo/apps/web/.env')
  })

  it('lists the keys', () => {
    const markup = render()
    expect(markup).toContain('DB_HOST')
    expect(markup).toContain('API_KEY')
  })

  it('does not put a secret on screen', () => {
    // The one new exposure this feature creates, and the whole reason
    // values are masked by default.
    const markup = render()
    expect(markup).not.toContain('s3cr3t')
    expect(markup).not.toContain('localhost')
  })

  it('says a change will not reach a running service until it restarts', () => {
    expect(render()).toContain('restart')
  })

  it('offers an empty row when the file does not exist yet', () => {
    const markup = render({ exists: false, entries: [], revision: 'absent' })
    expect(markup).toContain('<input')
    expect(markup).toContain('+')
  })

  it('explains a row it cannot edit instead of hiding it', () => {
    const markup = render({ entries: [
      { key: 'PRIVATE_KEY', value: '"-----BEGIN', editable: false,
        reason: 'value spans multiple lines' },
    ] })

    expect(markup).toContain('PRIVATE_KEY')
    expect(markup).toContain('value spans multiple lines')
  })

  it('shows a server error where the human is looking', () => {
    const markup = render({}, { error: 'changed since you opened it' })
    expect(markup).toContain('changed since you opened it')
  })
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npm test`
Expected: FAIL — cannot resolve `./EnvModal`.

- [ ] **Step 3: Write `web/src/components/EnvModal.tsx`**

```tsx
import { useEffect, useRef, useState } from 'react'
import { isUsableKey, masked } from '../lib/env'
import type { EnvEntry, EnvFile } from '../types'

interface Props {
  file: EnvFile | null
  error: string | null
  busy: boolean
  onSave: (key: string, value: string) => void
  onDelete: (key: string) => void
  onClose: () => void
}

const RESTART_NOTE =
  'A change here does not reach a running service until it restarts.'

/**
 * The dashboard's first modal, and its first screen that holds secrets.
 *
 * Values are masked by default and revealed a row at a time. The exposure
 * this feature adds is not the API — a cross-origin page cannot read that
 * response, and an agent with a shell could always read the file — it is
 * that the values end up on a screen, in a screenshot, in a scrollback.
 * One click to reveal is a small price for not putting them all there.
 *
 * Presentational: the strip fetches and owns `file`, which is what lets
 * these rows be rendered in a test. A component that fetched on mount
 * would show a spinner and nothing else to `renderToStaticMarkup`, and
 * there is no DOM environment here to drive it further.
 */
export function EnvModal({ file, error, busy, onSave, onDelete, onClose }: Props) {
  const [revealed, setRevealed] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [added, setAdded] = useState<{ key: string; value: string }[]>([])
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // Focus moves into the panel so the keyboard is where the eye is and Esc
  // is heard without hunting for something to click first — and goes back
  // where it came from on close, so a keyboard user is not dumped at the
  // top of the document.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [])

  const entries: EnvEntry[] = file?.entries ?? []
  // A file with nothing in it still offers one row to type into, so an
  // empty modal is usable rather than a dead end. Once anything has been
  // added, those rows are the ones shown.
  const newRows = added.length
    ? added
    : entries.length === 0
      ? [{ key: '', value: '' }]
      : []

  function startEdit(entry: EnvEntry) {
    setEditing(entry.key)
    setDraft(entry.value)
    setRevealed(entry.key)   // you cannot edit what you cannot see
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label="Edit environment file"
        tabIndex={-1}
        ref={panel}
        onClick={event => event.stopPropagation()}
      >
        <div className="modal-head">
          <h2 className="modal-title">Environment</h2>
          <code className="modal-path">{file?.path ?? ''}</code>
          <button className="link-button" onClick={onClose}>Close</button>
        </div>

        {error && <p className="modal-error">{error}</p>}
        <p className="modal-note">{RESTART_NOTE}</p>

        <ul className="env-rows">
          {entries.map(entry => (
            <li key={entry.key} className="env-row">
              <code className="env-key">{entry.key}</code>

              {!entry.editable ? (
                <span className="env-locked">{entry.reason}</span>
              ) : editing === entry.key ? (
                <>
                  <input
                    className="env-value-input"
                    value={draft}
                    onChange={event => setDraft(event.target.value)}
                    aria-label={`value of ${entry.key}`}
                  />
                  <button
                    className="link-button"
                    disabled={busy}
                    onClick={() => { onSave(entry.key, draft); setEditing(null) }}
                  >
                    Save
                  </button>
                </>
              ) : (
                <>
                  <code className="env-value">
                    {revealed === entry.key ? entry.value : masked(entry.value)}
                  </code>
                  <button
                    className="link-button"
                    onClick={() =>
                      setRevealed(revealed === entry.key ? null : entry.key)}
                  >
                    {revealed === entry.key ? 'Hide' : 'Reveal'}
                  </button>
                  <button className="link-button" onClick={() => startEdit(entry)}>
                    Edit
                  </button>
                  {confirming === entry.key ? (
                    <>
                      <button
                        className="link-button"
                        disabled={busy}
                        onClick={() => { onDelete(entry.key); setConfirming(null) }}
                      >
                        Delete {entry.key}?
                      </button>
                      <button className="link-button" onClick={() => setConfirming(null)}>
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      className="link-button"
                      onClick={() => setConfirming(entry.key)}
                    >
                      Delete
                    </button>
                  )}
                </>
              )}
            </li>
          ))}

          {newRows.map((row, index) => (
            <li key={`new-${index}`} className="env-row">
              <input
                className="env-key-input"
                placeholder="KEY"
                value={row.key}
                aria-label="new key"
                onChange={event => setAdded(() => {
                  const next = [...newRows]
                  next[index] = { ...next[index], key: event.target.value }
                  return next
                })}
              />
              <input
                className="env-value-input"
                placeholder="value"
                value={row.value}
                aria-label="new value"
                onChange={event => setAdded(() => {
                  const next = [...newRows]
                  next[index] = { ...next[index], value: event.target.value }
                  return next
                })}
              />
              <button
                className="link-button"
                disabled={busy || !isUsableKey(row.key)}
                onClick={() => {
                  onSave(row.key, row.value)
                  setAdded(current => current.filter((_, i) => i !== index))
                }}
              >
                Save
              </button>
            </li>
          ))}
        </ul>

        <button
          className="link-button"
          onClick={() => setAdded(current => [...current, { key: '', value: '' }])}
        >
          + Add a key
        </button>
      </div>
    </div>
  )
}
```

- [ ] **Step 4: Run the tests**

Run: `cd web && npm test && npx tsc -b`
Expected: all PASS, type check clean.

- [ ] **Step 5: Verify the mask discriminates**

Change `masked` to return the value, run `npm test`, confirm `does not put a secret on screen` fails, restore.

- [ ] **Step 6: Commit**

```bash
git add web/src/components/EnvModal.tsx web/src/components/EnvModal.test.tsx
git commit -m "feat(web): the env modal

Masked by default and revealed a row at a time: the exposure this feature
adds is not the API, it is the values ending up on a screen and in a
screenshot."
```

---
### Task 6: Wiring the button into the strip

**Files:**
- Modify: `web/src/components/ServicesStrip.tsx`, `web/src/components/ServicesStrip.test.tsx`, `web/src/styles.css`

**Interfaces:**
- Consumes: `<EnvModal>` from Task 5, `api.fetchEnv/saveEnvValue/deleteEnvKey` from Task 4.
- Produces: nothing later tasks depend on.

**The strip owns the data.** It fetches on open, holds the `EnvFile`, and passes it down — the modal stays presentational, which is what makes its rows testable. Every write returns the fresh file, so the revision advances without a reload.

- [ ] **Step 1: Write the failing tests**

Append to `web/src/components/ServicesStrip.test.tsx`:

```tsx
it('offers an env editor on every service row', () => {
  // Every service, not only those declaring env_file: the server computes
  // <cwd>/.env as the default and creates it on the first save.
  const markup = renderToStaticMarkup(
    <ServicesStrip services={[service()]} error={null} onChanged={() => {}} />,
  )

  expect(markup).toContain('Edit .env')
})

it('offers the env editor even for a service it cannot start or stop', () => {
  const markup = renderToStaticMarkup(
    <ServicesStrip
      services={[service({ state: 'up', ours: false, stop: [] })]}
      error={null}
      onChanged={() => {}}
    />,
  )

  expect(markup).toContain('Edit .env')
})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd web && npm test`
Expected: FAIL — the markup contains no `Edit .env`.

- [ ] **Step 3: Wire it up**

In `web/src/components/ServicesStrip.tsx`, add the imports:

```tsx
import { EnvModal } from './EnvModal'
```

and add `EnvFile` to the **existing** `import type { … } from '../types'`
line rather than adding a second one.

Add state beside the existing hooks:

```tsx
  // The strip owns the env file so the modal can stay presentational — a
  // modal that fetched for itself would render nothing but a spinner to a
  // static test, and there is no DOM environment here to drive it.
  const [envFor, setEnvFor] = useState<string | null>(null)
  const [envFile, setEnvFile] = useState<EnvFile | null>(null)
  const [envError, setEnvError] = useState<string | null>(null)
  const [envBusy, setEnvBusy] = useState(false)

  async function openEnv(name: string) {
    setEnvFor(name)
    setEnvFile(null)
    setEnvError(null)
    try {
      setEnvFile(await api.fetchEnv(name))
    } catch (e) {
      setEnvError(e instanceof Error ? e.message : 'could not read the env file')
    }
  }

  async function writeEnv(action: () => Promise<EnvFile>) {
    setEnvBusy(true)
    setEnvError(null)
    try {
      // Every write answers with the fresh file, so the revision advances
      // and a modal left open keeps working without a reload.
      setEnvFile(await action())
    } catch (e) {
      setEnvError(e instanceof Error ? e.message : 'could not write the env file')
      // Re-read so a refused write shows what is actually on disk now.
      if (envFor) {
        try { setEnvFile(await api.fetchEnv(envFor)) } catch { /* keep the error */ }
      }
    } finally {
      setEnvBusy(false)
    }
  }
```

Add the button to each service row, immediately after the toggle button's `)}`:

```tsx
                  <button
                    className="link-button service-env"
                    onClick={() => openEnv(service.name)}
                  >
                    Edit .env
                  </button>
```

And render the modal at the end of the component's returned tree, just before the closing `</section>`:

```tsx
      {envFor && (
        <EnvModal
          file={envFile}
          error={envError}
          busy={envBusy}
          onSave={(key, value) => writeEnv(
            () => api.saveEnvValue(envFor, envFile?.revision ?? 'absent', key, value),
          )}
          onDelete={key => writeEnv(
            () => api.deleteEnvKey(envFor, envFile?.revision ?? 'absent', key),
          )}
          onClose={() => { setEnvFor(null); setEnvFile(null); setEnvError(null) }}
        />
      )}
```

- [ ] **Step 4: Style it**

Append to `web/src/styles.css`:

```css
.service-env { margin-left: 0; font-size: 12px; white-space: nowrap; }

.modal-backdrop { position: fixed; inset: 0; background: #000000a8;
  display: flex; align-items: center; justify-content: center; z-index: 10; }
.modal { background: var(--bg-rail); border: 1px solid var(--line);
  border-radius: 6px; width: min(760px, 92vw); max-height: 80vh;
  overflow-y: auto; padding: 16px 20px 20px; }
.modal:focus { outline: none; }
.modal-head { display: flex; align-items: baseline; gap: 12px; }
.modal-title { font-size: 14px; font-weight: 600; margin: 0; }
.modal-path { flex: 1; color: var(--muted); font-family: var(--mono);
  font-size: 12px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; direction: rtl; text-align: left; }
.modal-error { color: var(--fail); font-size: 13px; margin: 8px 0 0; }
.modal-note { color: var(--muted); font-size: 12px; margin: 6px 0 14px; }

.env-rows { list-style: none; margin: 0 0 12px; padding: 0; }
.env-row { display: flex; align-items: center; gap: 10px; padding: 5px 0;
  border-top: 1px solid var(--line); }
.env-key { flex: 0 0 34%; font-family: var(--mono); font-size: 12px;
  overflow: hidden; text-overflow: ellipsis; }
.env-value { flex: 1; color: var(--muted); font-family: var(--mono);
  font-size: 12px; overflow: hidden; text-overflow: ellipsis; }
.env-locked { flex: 1; color: var(--muted); font-size: 12px; font-style: italic; }
.env-key-input, .env-value-input { background: var(--bg);
  border: 1px solid var(--line); border-radius: 4px; color: var(--text);
  font-family: var(--mono); font-size: 12px; padding: 4px 8px; }
.env-key-input { flex: 0 0 34%; }
.env-value-input { flex: 1; }
.env-row .link-button { margin-left: 0; }
```

`direction: rtl` on the path is deliberate: a long absolute path is more useful truncated at its *start*, since the filename is the part that identifies it.

- [ ] **Step 5: Verify**

Run: `cd web && npm test && npx tsc -b && npm run lint && npm run build`
Expected: all clean; the one pre-existing exhaustive-deps warning on `ServicesStrip` remains and nothing new appears.

Then `uv run pytest -q` from the repo root, to confirm the backend is untouched.

- [ ] **Step 6: Verify the button tests discriminate**

Delete the `Edit .env` button, run `npm test`, confirm both new tests fail, restore.

- [ ] **Step 7: Commit**

```bash
git add web/src/components/ServicesStrip.tsx web/src/components/ServicesStrip.test.tsx web/src/styles.css
git commit -m "feat(web): an Edit .env button on every service row

The strip owns the file and the modal renders it, so the rows stay
testable without a DOM environment. Every write answers with the fresh
file, so a modal left open keeps a current revision."
```

---

### Task 7: The skill

**Files:**
- Modify: `src/eyeball/install/SKILL.md`

Two additions, both about things the skill currently leaves an agent to guess.

- [ ] **Step 1: Add the location-confirmation rule**

In the `## Declaring services` section, immediately after the numbered
suggest-then-confirm list, insert:

```markdown
**A directory or a file is not a command, and needs its own question.** Two
declarations do more than run something:

- a step whose `cwd` is outside this repo
- an `env_file`

Both give the human a button that reaches outside the repository they are
looking at, and an `env_file` puts that file's contents on their screen and
lets them rewrite it from the dashboard. So ask about those separately from
the commands, quote the **absolute** path you intend to write, and say what
declaring it enables. A path is far easier to wave through than a command,
and the confirmation happens once while the button lives forever.

`env_file` is optional. Leave it out and the dashboard uses `<cwd>/.env`,
which is what you want unless the service genuinely keeps its configuration
somewhere else.
```

- [ ] **Step 2: Add the dashboard-launch suggestion**

Replace the closing paragraph of the `## Tools` section:

```markdown
The human clears the queue at `http://localhost:7317` (`eyeball serve`).
They can do this with no AI session running, so do not wait on a verdict —
file the task, tell the user it is queued, and move on.
```

with:

```markdown
**Tasks: file and move on.** The human clears the queue whenever they like,
with no AI session running, so do not wait on a verdict — file the task,
tell them it is queued, and carry on with your work.

**Previews: say it is there, and offer to start the dashboard.** A preview
is the live instrument, so it is worth nothing until they are looking at it.
Having published one, tell them, and suggest running `eyeball serve` if it
is not already up.

Do not name a port when you do. If the usual ones are busy — another repo's
dashboard, most often — eyeball moves to a spare pair and prints where it
landed. Tell them to run it and open the URL it prints.
```

- [ ] **Step 3: Verify the install tests still pass**

Run: `uv run pytest tests/test_install.py -q`
Expected: PASS. If an assertion quoted text you replaced, update it to
something the new text genuinely says.

- [ ] **Step 4: Full verification**

```bash
uv run pytest -q
cd web && npm test && npx tsc -b && npm run lint && npm run build
```

- [ ] **Step 5: Drive it for real**

```bash
uv tool install . --force
cd /tmp && rm -rf env-smoke && mkdir env-smoke && cd env-smoke && git init -q && eyeball init
mkdir -p apps/web infra
printf '# Database\nDB_HOST=localhost\nDB_PORT=5432\n\nexport API_KEY="s3cr3t value"\n' > apps/web/.env
cat > .eyeball/services.json <<'EOF'
{
  "services": [
    {"name": "web", "cwd": "apps/web", "start": [{"cmd": "python3 -m http.server 8099"}],
     "url": "http://localhost:8099/", "env_file": "apps/web/.env"},
    {"name": "worker", "start": [{"cmd": "while true; do sleep 5; done"}]}
  ]
}
EOF
eyeball serve
```

Open the dashboard at whatever URL it prints, then confirm:

1. Both rows carry **Edit .env**, including `worker`, which declares none.
2. Opening `web` shows the absolute path and three keys, values masked.
3. Reveal shows one value; the others stay masked.
4. Edit `DB_PORT` to `6543` and Save. Then `cat apps/web/.env` — the comment,
   the blank line and the `export` prefix are all still there, and only that
   one line changed.
5. Delete `DB_HOST`; the comment above it survives.
6. Add a key with `+`; it appends at the end.
7. Open `worker`'s modal: empty, one blank row, path ends `/env-smoke/.env`.
   Save a key and confirm the file is created.
8. With the modal open, edit `apps/web/.env` in a terminal, then Save in the
   modal — it refuses and shows what is on disk now.
9. Point a service's `env_file` at `/etc/hosts` and reload: the strip shows
   the parse error naming the service, and no service list.

Clean up: `pkill -f 'http.server 8099'`.

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/install/SKILL.md
git commit -m "docs: confirm locations separately, and offer to start the dashboard

A path is easier to wave through than a command, and an env_file puts a
file's contents on the human's screen. And a preview is worth nothing
until someone is looking at it, so say it is there — without naming a
port, since fallback may have moved it."
```

---

## Done when

- Editing a value rewrites exactly one line; comments, blanks, ordering and `export` prefixes survive.
- A multi-line value is shown, explained, and never written.
- Values are masked until revealed.
- A stale file is refused with what is on disk now, and two tabs cannot both create one.
- `env_file` cannot point outside the repo and the service's own directories.
- `uv run pytest -q` and `cd web && npm test` both pass.
