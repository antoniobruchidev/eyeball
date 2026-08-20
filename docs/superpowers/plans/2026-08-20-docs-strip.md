# Docs Strip Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A dashboard docs strip listing each authorized root's CLAUDE.md and project memory files, rendered as native-styled markdown on the preview origin.

**Architecture:** `docsources.py` discovers docs from the repo root plus declared service/step cwds promoted to their git toplevels, with deterministic path-hash ids recomputed fresh on every request. `mdrender.py` turns markdown into a standalone styled page with raw HTML disabled and group-scoped link rewriting. The preview app serves `/doc/{id}` under its existing CSP/sandbox story; the dashboard gains a guarded `/api/docs` listing and a strip + modal that frames the preview-origin URL.

**Tech Stack:** Python (FastAPI, markdown-it-py), React + TypeScript + Vitest.

**Spec:** `docs/superpowers/specs/2026-08-20-docs-banner-design.md`

## Global Constraints

- Viewer only: no route writes, edits, or deletes anything.
- Agent-authored markdown renders ONLY on the preview origin; the dashboard origin never renders it. markdown-it-py runs with raw HTML disabled — a `<script>` in a source file must arrive escaped.
- The browser never names a path: `/api/docs` returns opaque ids (`sha256(resolved path)[:16]`); `/doc/{id}` resolves ids against a fresh discovery pass. A doc deleted between list and click 404s.
- Roots: repo root + each declared service `cwd` + step `cwd`s, deduplicated, each promoted to `git -C <dir> rev-parse --show-toplevel` (non-git dir stands as itself). Nothing above a toplevel is read; per root only `<root>/CLAUDE.md` and `~/.claude/projects/<slug>/memory/*.md` (no recursion, no other extensions).
- `slug` = root's absolute path with every character outside `[A-Za-z0-9]` mapped to `-`.
- `/api/docs` is dashboard-guarded (`Depends(_from_the_dashboard)`); `/doc/{id}` is header-free like `/p/…` (iframes cannot send custom headers).
- Fresh reads per request; no caching, no SSE, no file watching.
- Backend `uv run pytest`; frontend `cd web && npm test`. Commit per task. Comments explain why, matching existing style.

---

### Task 1: Doc discovery — `docsources.py`

**Files:**
- Create: `src/eyeball/docsources.py`
- Test: `tests/test_docsources.py`

**Interfaces:**
- Produces (all in `docsources`):
  - `slug(root: Path) -> str`
  - `memory_dir(root: Path, home: Path | None = None) -> Path` (`home` defaults to `Path.home()`, injectable for tests)
  - `repo_toplevel(directory: Path) -> Path`
  - `doc_id(path: Path) -> str` — `sha256(str(path.resolve()))[:16]` hex
  - `discover(eyeball_dir: Path, home: Path | None = None) -> list[dict]` — groups `{scope, root, docs}`; docs `{id, kind: "claude_md"|"memory_index"|"memory", title, description, mtime, path}` (`path` is internal; the API strips it)
  - `find_doc(eyeball_dir: Path, doc_id: str, home: Path | None = None) -> dict | None` — the doc dict plus `"group"` (its group dict), from a fresh `discover`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_docsources.py
import subprocess
from pathlib import Path

import pytest

from eyeball import docsources


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "myrepo"
    (root / ".eyeball").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _write_memory(home, root, files):
    mem = docsources.memory_dir(root, home=home)
    mem.mkdir(parents=True)
    for name, text in files.items():
        (mem / name).write_text(text)
    return mem


def test_slug_maps_every_non_alphanumeric_to_dash():
    assert docsources.slug(Path("/media/dev/eyeball_tracker")) == \
        "-media-dev-eyeball-tracker"


def test_repo_toplevel_promotes_a_subdir(repo):
    sub = repo / "apps" / "api"
    sub.mkdir(parents=True)
    assert docsources.repo_toplevel(sub) == repo.resolve()


def test_a_non_git_dir_stands_as_itself(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert docsources.repo_toplevel(plain) == plain.resolve()


def test_discover_finds_claude_md_and_memory(repo, tmp_path):
    home = tmp_path / "home"
    (repo / "CLAUDE.md").write_text("# rules")
    _write_memory(home, repo, {
        "MEMORY.md": "# index\n- [One](one.md)",
        "one.md": "---\nname: one-fact\ndescription: a fact\n---\nbody",
    })
    groups = docsources.discover(repo / ".eyeball", home=home)
    assert [g["scope"] for g in groups] == ["repo"]
    kinds = [(d["kind"], d["title"]) for d in groups[0]["docs"]]
    assert kinds == [
        ("claude_md", "CLAUDE.md"),
        ("memory_index", "MEMORY.md"),
        ("memory", "one-fact"),
    ]
    assert groups[0]["docs"][2]["description"] == "a fact"


def test_a_root_with_nothing_yields_no_group(repo, tmp_path):
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert groups == []


def test_service_cwds_bring_their_own_repo(repo, tmp_path):
    other = tmp_path / "backend"
    (other / "apps" / "api").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    (other / "CLAUDE.md").write_text("# backend rules")
    (repo / ".eyeball" / "services.json").write_text(
        '{"services": [{"name": "api", '
        '"start": [{"cmd": "true"}], '
        f'"cwd": "{other}/apps/api"}}]}}'
    )
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert [g["scope"] for g in groups] == ["api"]
    assert groups[0]["docs"][0]["kind"] == "claude_md"
    assert groups[0]["root"] == str(other.resolve())


def test_broken_services_json_still_yields_the_repo_group(repo, tmp_path):
    (repo / "CLAUDE.md").write_text("# rules")
    (repo / ".eyeball" / "services.json").write_text("{not json")
    groups = docsources.discover(repo / ".eyeball", home=tmp_path / "home")
    assert [g["scope"] for g in groups] == ["repo"]


def test_find_doc_roundtrips_and_stales_honestly(repo, tmp_path):
    home = tmp_path / "home"
    (repo / "CLAUDE.md").write_text("# rules")
    groups = docsources.discover(repo / ".eyeball", home=home)
    doc_id = groups[0]["docs"][0]["id"]
    found = docsources.find_doc(repo / ".eyeball", doc_id, home=home)
    assert found["title"] == "CLAUDE.md"
    assert found["group"]["scope"] == "repo"
    (repo / "CLAUDE.md").unlink()
    assert docsources.find_doc(repo / ".eyeball", doc_id, home=home) is None


def test_memory_dir_only_takes_top_level_md(repo, tmp_path):
    home = tmp_path / "home"
    mem = _write_memory(home, repo, {"MEMORY.md": "x", "note.txt": "no"})
    (mem / "sub").mkdir()
    (mem / "sub" / "deep.md").write_text("no")
    groups = docsources.discover(repo / ".eyeball", home=home)
    titles = [d["title"] for d in groups[0]["docs"]]
    assert titles == ["MEMORY.md"]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_docsources.py -v`
Expected: FAIL — no module `eyeball.docsources`.

- [ ] **Step 3: Implement `src/eyeball/docsources.py`**

```python
"""Discovers the docs the strip lists: CLAUDE.md and project memories.

Roots come from what the human already authorized — the repo itself and
each declared service/step cwd from services.json — promoted to their git
toplevels, because a declared `apps/api` means the agent works in that
repo and CLAUDE.md lives at repo roots. Promotion is the one step that
leaves the literally-authorized directory; nothing above a toplevel is
ever read, and per root only CLAUDE.md and the memory dir's own *.md
files are.

Ids are hashes of resolved paths, recomputed from a fresh discovery pass
on every request: derived state, never stored, so a deleted doc 404s
honestly instead of serving a registry ghost.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

from . import services as services_mod

CLAUDE_MD = "CLAUDE.md"
MEMORY_INDEX = "MEMORY.md"


def slug(root: Path) -> str:
    """Claude Code's project-directory scheme: everything outside
    [A-Za-z0-9] becomes a dash (verified against a real layout —
    /media/dev/eyeball_tracker keeps its memories under
    ~/.claude/projects/-media-dev-eyeball-tracker)."""
    return "".join(
        c if c.isascii() and c.isalnum() else "-" for c in str(root)
    )


def memory_dir(root: Path, home: Path | None = None) -> Path:
    base = Path(home) if home is not None else Path.home()
    return base / ".claude" / "projects" / slug(Path(root).resolve()) / "memory"


def repo_toplevel(directory: Path) -> Path:
    """The git toplevel of a directory, or the directory itself.

    subprocess rather than walking for `.git` ourselves: worktrees and
    submodules make `.git` a file, and git already knows the answer.
    """
    directory = Path(directory).resolve()
    try:
        out = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return directory
    if out.returncode != 0:
        return directory
    return Path(out.stdout.strip()).resolve()


def doc_id(path: Path) -> str:
    return hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()[:16]


def _front_matter(text: str) -> dict:
    """name: and description: from a ----fenced frontmatter block.

    A few lines of splitting, not a YAML dependency: memory files write
    these two keys on their own lines, and anything fancier can fall back
    to the filename without harm.
    """
    meta: dict[str, str] = {}
    if not text.startswith("---"):
        return meta
    body = text.split("---", 2)
    if len(body) < 3:
        return meta
    for line in body[1].splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("name", "description"):
            meta[key.strip()] = value.strip()
    return meta


def _doc(path: Path, kind: str) -> dict:
    title, description = path.name, ""
    if kind == "memory":
        try:
            meta = _front_matter(path.read_text(encoding="utf-8"))
        except OSError:
            meta = {}
        title = meta.get("name") or path.stem
        description = meta.get("description", "")
    return {
        "id": doc_id(path),
        "kind": kind,
        "title": title,
        "description": description,
        "mtime": path.stat().st_mtime,
        "path": str(path.resolve()),
    }


def _roots(eyeball_dir: Path) -> list[tuple[str, Path]]:
    eyeball_dir = Path(eyeball_dir)
    repo_root = eyeball_dir.parent.resolve()
    ordered: list[tuple[str, Path]] = [("repo", repo_toplevel(repo_root))]
    try:
        declared = services_mod.load(eyeball_dir)
    except services_mod.Invalid:
        # A broken services file is the strip's problem to report; the
        # repo's own docs must not vanish with it.
        declared = []
    for service in declared:
        dirs = [services_mod.resolved_cwd(service, repo_root)]
        for step in (*service.start, *service.stop):
            dirs.append(services_mod.step_cwd(step, service, repo_root))
        for directory in dirs:
            ordered.append((service.name, repo_toplevel(directory)))
    seen: set[Path] = set()
    unique = []
    for scope, root in ordered:
        if root not in seen:
            seen.add(root)
            unique.append((scope, root))
    return unique


def discover(eyeball_dir: Path, home: Path | None = None) -> list[dict]:
    groups = []
    for scope, root in _roots(eyeball_dir):
        docs: list[dict] = []
        claude = root / CLAUDE_MD
        if claude.is_file():
            docs.append(_doc(claude, "claude_md"))
        mem = memory_dir(root, home=home)
        if mem.is_dir():
            index = mem / MEMORY_INDEX
            if index.is_file():
                docs.append(_doc(index, "memory_index"))
            for path in sorted(mem.glob("*.md")):
                if path.name != MEMORY_INDEX and path.is_file():
                    docs.append(_doc(path, "memory"))
        if docs:
            groups.append({"scope": scope, "root": str(root), "docs": docs})
    return groups


def find_doc(
    eyeball_dir: Path, wanted: str, home: Path | None = None
) -> dict | None:
    for group in discover(eyeball_dir, home=home):
        for doc in group["docs"]:
            if doc["id"] == wanted:
                return {**doc, "group": group}
    return None
```

- [ ] **Step 4: Run the tests, then the full suite**

Run: `uv run pytest tests/test_docsources.py -v && uv run pytest -q`
Expected: PASS. (git-less environments: `repo` fixture requires `git`, which the suite already assumes via gitctx tests.)

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/docsources.py tests/test_docsources.py
git commit -m "feat: discover CLAUDE.md and project memories per authorized root"
```

### Task 2: Markdown rendering — `mdrender.py`

**Files:**
- Create: `src/eyeball/mdrender.py`
- Modify: `pyproject.toml:6-10` (add `"markdown-it-py>=3.0"`)
- Test: `tests/test_mdrender.py`

**Interfaces:**
- Consumes: nothing from Task 1 (pure function; link resolution arrives as a callback).
- Produces: `mdrender.render_page(title: str, text: str, resolve: Callable[[str], str | None]) -> str` — a complete HTML document. `resolve` receives a link target (a relative `*.md` href, or a wikilink name) and returns a URL or None. Also `mdrender.MARKDOWN_CSS: str`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_mdrender.py
from eyeball import mdrender


def _render(text, resolve=lambda target: None):
    return mdrender.render_page("Title", text, resolve)


def test_raw_html_arrives_escaped_never_live():
    # The load-bearing security test: a hostile memory file cannot inject
    # markup, even before the sandbox and CSP weigh in.
    page = _render("hello <script>alert(1)</script> world")
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_markdown_renders_with_structure():
    page = _render("# Head\n\n- item\n\n`code`\n\n"
                   "| a | b |\n|---|---|\n| 1 | 2 |")
    assert "<h1>Head</h1>" in page
    assert "<li>item</li>" in page
    assert "<code>code</code>" in page
    assert "<table>" in page


def test_relative_md_links_rewrite_through_the_resolver():
    page = _render("[One](one.md)",
                   resolve=lambda t: "/doc/abc123" if t == "one.md" else None)
    assert '<a href="/doc/abc123">One</a>' in page


def test_unresolved_md_links_degrade_to_plain_text():
    page = _render("[Gone](gone.md)")
    assert "Gone" in page
    assert 'href="gone.md"' not in page


def test_wikilinks_link_when_the_memory_exists():
    page = _render("see [[one-fact]] here",
                   resolve=lambda t: "/doc/abc" if t == "one-fact" else None)
    assert '<a href="/doc/abc">one-fact</a>' in page


def test_unmatched_wikilinks_render_as_inline_code():
    page = _render("see [[not-yet-written]] here")
    assert "<code>not-yet-written</code>" in page


def test_absolute_urls_pass_through():
    page = _render("[site](https://example.com/x.md)")
    assert 'href="https://example.com/x.md"' in page


def test_page_is_standalone_with_inlined_style():
    page = _render("# x")
    assert page.lstrip().lower().startswith("<!doctype html>")
    assert "<style>" in page
    assert "<title>Title</title>" in page
    assert "prefers-color-scheme: dark" in page
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_mdrender.py -v`
Expected: FAIL — no module.

- [ ] **Step 3: Implement `src/eyeball/mdrender.py`**

```python
"""Markdown -> a standalone, styled, script-free HTML document.

Raw HTML is disabled at the parser (`html=False` is commonmark's default,
asserted by test rather than assumed), so a hostile fragment in a memory
file arrives as escaped text. The preview origin's sandbox and CSP sit
above this as belt-and-braces — this module is the first wall, not the
only one.

Wikilinks are resolved by textual pre-processing before the parse; the
known limit is that a literal [[name]] inside a code fence is also
rewritten. Relative-link rewriting happens on the parsed token stream,
which cannot be fooled by code spans.
"""

from __future__ import annotations

import html
import re
from typing import Callable

from markdown_it import MarkdownIt

_WIKILINK = re.compile(r"\[\[([A-Za-z0-9][A-Za-z0-9-]*)\]\]")

MARKDOWN_CSS = """
:root { color-scheme: light dark;
  --fg: #1f2328; --bg: #ffffff; --muted: #59636e;
  --line: #d1d9e0; --code-bg: #f6f8fa; --link: #0969da; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #e6edf3; --bg: #14191f; --muted: #9198a1;
    --line: #30363d; --code-bg: #1c2128; --link: #4493f8; }
}
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.6 system-ui, -apple-system, sans-serif; }
main { max-width: 760px; margin: 0 auto; padding: 24px 20px 48px; }
h1, h2, h3 { line-height: 1.25; margin: 1.4em 0 .5em; }
h1 { font-size: 1.6em; border-bottom: 1px solid var(--line);
  padding-bottom: .3em; }
h2 { font-size: 1.3em; }
a { color: var(--link); text-decoration: none; }
a:hover { text-decoration: underline; }
code { background: var(--code-bg); padding: .15em .35em;
  border-radius: 4px; font-size: .92em; }
pre { background: var(--code-bg); padding: 12px 14px; border-radius: 6px;
  overflow-x: auto; }
pre code { background: none; padding: 0; }
blockquote { margin: 0; padding: 0 1em; color: var(--muted);
  border-left: 3px solid var(--line); }
table { border-collapse: collapse; }
th, td { border: 1px solid var(--line); padding: 5px 10px; }
hr { border: none; border-top: 1px solid var(--line); }
"""


def _rewrite_links(tokens, resolve: Callable[[str], str | None]) -> None:
    """Point relative *.md hrefs through the resolver; hide dead ones.

    Hiding link_open/link_close leaves the inner text rendering as plain
    prose — the spec's "degrades to plain text" — without surgery on the
    token list's shape.
    """
    for token in tokens:
        if token.children:
            _rewrite_links(token.children, resolve)
        if token.type != "link_open":
            continue
        href = token.attrGet("href") or ""
        if "://" in href or href.startswith(("/", "#", "mailto:")):
            continue
        if not href.endswith(".md"):
            continue
        target = resolve(href)
        if target is not None:
            token.attrSet("href", target)
        else:
            token.hidden = True
            # The matching close tag is the next link_close among siblings.
            token.meta["_dead"] = True


def _hide_dead_closers(tokens) -> None:
    for token in tokens:
        if token.children:
            _hide_dead_closers(token.children)
    # Walk siblings pairing dead openers with their closers.
    depth_dead: list[bool] = []
    for token in tokens:
        if token.type == "link_open":
            depth_dead.append(bool(token.meta.get("_dead")))
        elif token.type == "link_close" and depth_dead:
            if depth_dead.pop():
                token.hidden = True


def _substitute_wikilinks(text: str, resolve: Callable[[str], str | None]) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        target = resolve(name)
        if target is not None:
            return f"[{name}]({target})"
        return f"`{name}`"

    return _WIKILINK.sub(replace, text)


def render_page(
    title: str, text: str, resolve: Callable[[str], str | None]
) -> str:
    md = MarkdownIt("commonmark").enable("table")
    tokens = md.parse(_substitute_wikilinks(text, resolve))
    for token in tokens:
        if token.children:
            _rewrite_links(token.children, resolve)
            _hide_dead_closers(token.children)
    body = md.renderer.render(tokens, md.options, {})
    return (
        "<!doctype html>\n<html>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{html.escape(title)}</title>\n"
        f"<style>{MARKDOWN_CSS}</style>\n</head>\n"
        f"<body><main class=\"markdown\">\n{body}\n</main></body>\n</html>\n"
    )
```

Note for the implementer: `_rewrite_links` recursing then `_hide_dead_closers` recursing separately is deliberate — rewrite marks, hide pairs — but if the installed markdown-it-py pairs differently, adjust the pairing walk, keeping the tests as the contract. Wikilink resolution passes the *name*; relative-link resolution passes the *href* — one resolver serves both because names never end in `.md`.

- [ ] **Step 4: Add the dependency and run**

In `pyproject.toml` dependencies: add `"markdown-it-py>=3.0",` after `"fastmcp>=2.0",`. Run `uv sync -q`, then:
Run: `uv run pytest tests/test_mdrender.py -v && uv run pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/mdrender.py tests/test_mdrender.py pyproject.toml uv.lock
git commit -m "feat: render markdown to standalone styled pages, raw HTML off"
```

### Task 3: Serving — `/doc/{id}` on the preview origin, `/api/docs` on the dashboard

**Files:**
- Modify: `src/eyeball/preview_app.py` (new route in `create_preview_app`)
- Modify: `src/eyeball/api.py` (new route in `create_app`)
- Test: `tests/test_preview_docs.py`, additions to `tests/test_api.py`

**Interfaces:**
- Consumes: `docsources.discover`, `docsources.find_doc`, `docsources.doc_id` (Task 1); `mdrender.render_page` (Task 2).
- Produces: `GET /doc/{doc_id}` on the preview app (HTML, 404 via existing NotFound plain-text shape); `GET /api/docs` on the dashboard app returning `{"groups": [...]}` with internal `path` stripped. `create_preview_app` and `create_app` each gain an optional `home: Path | None = None` passed through to docsources (tests inject it; production leaves it None).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_preview_docs.py
import subprocess

import pytest
from fastapi.testclient import TestClient

from eyeball import docsources, preview_app, store, config


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "myrepo"
    (root / ".eyeball").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    store.init_db(config.db_path(root / ".eyeball"))
    return root


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


@pytest.fixture
def client(repo, home):
    app = preview_app.create_preview_app(
        repo / ".eyeball", dashboard_port=7317, home=home
    )
    return TestClient(app)


def test_doc_renders_with_preview_hardening(repo, home, client):
    (repo / "CLAUDE.md").write_text("# Rules\n\n<script>x</script>")
    doc = docsources.discover(repo / ".eyeball", home=home)[0]["docs"][0]
    r = client.get(f"/doc/{doc['id']}")
    assert r.status_code == 200
    assert "<h1>Rules</h1>" in r.text
    assert "&lt;script&gt;" in r.text
    assert "connect-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_memory_index_links_rewrite_to_sibling_docs(repo, home, client):
    mem = docsources.memory_dir(repo, home=home)
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("- [One](one.md)\n- [Gone](gone.md)")
    (mem / "one.md").write_text("---\nname: one-fact\n---\nsee [[one-fact]]")
    groups = docsources.discover(repo / ".eyeball", home=home)
    index = next(d for d in groups[0]["docs"] if d["kind"] == "memory_index")
    one = next(d for d in groups[0]["docs"] if d["kind"] == "memory")
    r = client.get(f"/doc/{index['id']}")
    assert f'href="/doc/{one["id"]}"' in r.text
    assert 'href="gone.md"' not in r.text
    assert "Gone" in r.text


def test_unknown_or_deleted_doc_404s(repo, home, client):
    assert client.get("/doc/deadbeefdeadbeef").status_code == 404
    (repo / "CLAUDE.md").write_text("# x")
    doc = docsources.discover(repo / ".eyeball", home=home)[0]["docs"][0]
    (repo / "CLAUDE.md").unlink()
    assert client.get(f"/doc/{doc['id']}").status_code == 404
```

Additions to `tests/test_api.py` (reuse its `eyeball_dir`/`client`/`drive_by` fixtures; note `create_app` gains `home=` which the fixtures need not pass):

```python
def test_docs_listing_is_guarded(eyeball_dir, drive_by):
    assert drive_by.get("/api/docs").status_code == 403


def test_docs_listing_never_leaks_paths(eyeball_dir, tmp_path, client):
    (eyeball_dir.parent / "CLAUDE.md").write_text("# rules")
    body = client.get("/api/docs").json()
    assert body["groups"], "expected the repo group"
    for group in body["groups"]:
        for doc in group["docs"]:
            assert "path" not in doc
            assert set(doc) == {"id", "kind", "title", "description", "mtime"}
```

(`test_docs_listing_never_leaks_paths` runs against the real repo root of the tmp fixture; a CLAUDE.md is created inside `eyeball_dir.parent`, which IS the tmp repo. The real user home may contribute a memory group when the tmp path slug collides with nothing — asserting on the repo group only keeps it hermetic. If flakiness appears, pass `home=tmp_path / "nohome"` into a locally-constructed app instead of the shared fixture.)

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/test_preview_docs.py tests/test_api.py -v`
Expected: FAIL — unexpected `home` kwarg / 404 on `/api/docs`.

- [ ] **Step 3: Implement**

`preview_app.py` — signature becomes `create_preview_app(eyeball_dir: Path, dashboard_port: int, home: Path | None = None)`; after the `/p/...` routes:

```python
    @app.get("/doc/{doc_id}", response_class=HTMLResponse)
    def doc(doc_id: str):
        """One authorized markdown doc, rendered. Same origin, same jail,
        same reasoning as /p/: agent-authored content renders here and
        only here. Resolution is a fresh discovery pass — ids are derived
        state, so a deleted file 404s instead of serving a ghost."""
        found = docsources.find_doc(eyeball_dir, doc_id, home=home)
        if found is None:
            raise NotFound(f"no doc {doc_id!r}; it may have been removed")
        try:
            text = Path(found["path"]).read_text(encoding="utf-8")
        except OSError as exc:
            raise NotFound(f"could not read the doc: {exc}") from exc

        siblings = {}
        for entry in found["group"]["docs"]:
            name = Path(entry["path"]).name
            siblings[name] = f"/doc/{entry['id']}"          # one.md
            siblings[Path(name).stem] = f"/doc/{entry['id']}"  # wikilink stem
            if entry["kind"] == "memory" and entry["title"]:
                siblings[entry["title"]] = f"/doc/{entry['id']}"

        return HTMLResponse(
            mdrender.render_page(found["title"], text, siblings.get)
        )
```

with `from . import config, docsources, mdrender, store` in the imports. `cli.py`'s `create_preview_app(...)` call keeps two args — the new kwarg defaults.

`api.py` — in `create_app`, after the screener routes:

```python
    @app.get("/api/docs", dependencies=[Depends(_from_the_dashboard)])
    def list_docs():
        """The strip's listing. Guarded like the env routes: titles and
        descriptions are repo content. Paths never leave the server —
        the ids are the whole address a browser gets."""
        groups = docsources.discover(eyeball_dir, home=doc_home)
        for group in groups:
            group.pop("root", None)
            for doc in group["docs"]:
                doc.pop("path", None)
        return {"groups": groups}
```

with `create_app(..., home: Path | None = None)` storing `doc_home = home`, and `from . import docsources`. Note the spec keeps `root` server-side too — it is a path.

- [ ] **Step 4: Run the tests, then both suites**

Run: `uv run pytest tests/test_preview_docs.py tests/test_api.py -q && uv run pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/preview_app.py src/eyeball/api.py tests/test_preview_docs.py tests/test_api.py
git commit -m "feat: serve rendered docs on the preview origin, guarded listing"
```

### Task 4: The strip and the modal

**Files:**
- Create: `web/src/components/DocsStrip.tsx`
- Modify: `web/src/types.ts`, `web/src/lib/api.ts`, `web/src/lib/queue.ts`, `web/src/App.tsx`, `web/src/styles.css`
- Test: `web/src/components/DocsStrip.test.tsx`, addition to `web/src/lib/queue.test.ts`

**Interfaces:**
- Consumes: `GET /api/docs` shape from Task 3.
- Produces:
  - `types.ts`: `DocInfo { id: string; kind: 'claude_md' | 'memory_index' | 'memory'; title: string; description: string; mtime: number }`, `DocGroup { scope: string; docs: DocInfo[] }`
  - `api.ts`: `fetchDocs(): Promise<{ groups: DocGroup[] }>` (DASHBOARD_HEADERS — the route is guarded)
  - `queue.ts`: `docSrc(config: Config, hostname: string, id: string): string` → `http://${hostname}:${config.preview_port}/doc/${id}`
  - `DocsStrip({ config }: { config: Config })` — fetches on mount, renders nothing when no groups, opens the modal itself

- [ ] **Step 1: Write the failing tests**

Addition to `web/src/lib/queue.test.ts`:

```typescript
it('docSrc points at the preview origin by explicit hostname', () => {
  const config = { base_url: 'http://x', port: 7317, preview_port: 7318 }
  expect(docSrc(config, '127.0.0.1', 'abc123'))
    .toBe('http://127.0.0.1:7318/doc/abc123')
})
```

```tsx
// web/src/components/DocsStrip.test.tsx
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { Config } from '../types'

const groups = [
  {
    scope: 'repo',
    docs: [
      { id: 'aaa', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
      { id: 'bbb', kind: 'memory', title: 'one-fact', description: 'a fact', mtime: 1 },
    ],
  },
  { scope: 'api', docs: [
    { id: 'ccc', kind: 'claude_md', title: 'CLAUDE.md', description: '', mtime: 1 },
  ] },
]

vi.mock('../lib/api', () => ({ fetchDocs: vi.fn() }))
import { fetchDocs } from '../lib/api'
import { DocsStrip } from './DocsStrip'

const CONFIG: Config = { base_url: 'http://x', port: 7317, preview_port: 7318 }

describe('DocsStrip', () => {
  it('renders one chip group per scope', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    expect(screen.getByText('repo')).toBeTruthy()
    expect(screen.getByText('api')).toBeTruthy()
    expect(screen.getByText('one-fact').title).toBe('a fact')
  })

  it('renders nothing when there are no docs', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups: [] } as never)
    const { container } = render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(vi.mocked(fetchDocs)).toHaveBeenCalled())
    expect(container.firstChild).toBeNull()
  })

  it('clicking a chip opens a sandboxed iframe to the preview origin', async () => {
    vi.mocked(fetchDocs).mockResolvedValue({ groups } as never)
    render(<DocsStrip config={CONFIG} />)
    await waitFor(() => expect(screen.getByText('one-fact')).toBeTruthy())
    fireEvent.click(screen.getByText('one-fact'))
    const frame = document.querySelector('iframe') as HTMLIFrameElement
    expect(frame.src).toContain(':7318/doc/bbb')
    expect(frame.getAttribute('sandbox')).not.toBeNull()
    expect(frame.getAttribute('sandbox')).not.toContain('allow-same-origin')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('iframe')).toBeNull()
  })
})
```

- [ ] **Step 2: Run to verify failure**

Run: `cd web && npm test`
Expected: FAIL — `docSrc` and `DocsStrip` unresolved.

- [ ] **Step 3: Implement**

`queue.ts`:

```typescript
/** The preview-origin URL for a rendered doc. `hostname` is explicit for
 * the same ::1-vs-127.0.0.1 reason frameSrc documents above. */
export function docSrc(config: Config, hostname: string, id: string): string {
  return `http://${hostname}:${config.preview_port}/doc/${id}`
}
```

`api.ts`:

```typescript
export function fetchDocs() {
  return json<{ groups: DocGroup[] }>(
    fetch('/api/docs', { headers: DASHBOARD_HEADERS }),
  )
}
```

`DocsStrip.tsx` — the component owns its fetch and its modal; read `EnvModal.tsx` first and copy its overlay/Escape pattern and class conventions, and `PreviewPane.tsx` for the exact `sandbox` attribute value previews use (reuse it verbatim):

```tsx
import { useEffect, useState } from 'react'
import { fetchDocs } from '../lib/api'
import { docSrc } from '../lib/queue'
import type { Config, DocGroup, DocInfo } from '../types'

const GLYPHS: Record<DocInfo['kind'], string> = {
  claude_md: '📋', memory_index: '🗂', memory: '·',
}

/** The agent's contract and notebook, readable beside the queue they
 * produced. Viewer only, and the content renders on the preview origin —
 * never here — so a hostile memory file lands in the same jail a hostile
 * preview does. */
export function DocsStrip({ config }: { config: Config }) {
  const [groups, setGroups] = useState<DocGroup[]>([])
  const [open, setOpen] = useState<DocInfo | null>(null)

  useEffect(() => {
    fetchDocs().then(body => setGroups(body.groups)).catch(() => {})
  }, [])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  if (!groups.length) return null
  return (
    <div className="docs-strip">
      {groups.map(group => (
        <span className="docs-group" key={group.scope}>
          <span className="docs-scope">{group.scope}</span>
          {group.docs.map(doc => (
            <button key={doc.id} className="docs-chip"
                    title={doc.description || undefined}
                    onClick={() => setOpen(doc)}>
              <span aria-hidden="true">{GLYPHS[doc.kind]}</span> {doc.title}
            </button>
          ))}
        </span>
      ))}
      {open && (
        <div className="modal-overlay" onClick={() => setOpen(null)}>
          <div className="modal doc-modal" onClick={e => e.stopPropagation()}>
            <header className="doc-modal-head">
              <span>{open.title}</span>
              <button className="button" onClick={() => setOpen(null)}>close</button>
            </header>
            <iframe
              className="doc-frame"
              title={open.title}
              src={docSrc(config, window.location.hostname, open.id)}
              sandbox="allow-scripts allow-popups-to-escape-sandbox"
            />
          </div>
        </div>
      )}
    </div>
  )
}
```

The `sandbox` value above is a placeholder for whatever `PreviewPane.tsx` actually uses — copy that verbatim (the test only asserts presence and the absence of `allow-same-origin`). If `EnvModal`'s overlay classes differ from `modal-overlay`/`modal`, use its exact classes.

`App.tsx`: render `{config && <DocsStrip config={config} />}` directly below the `ServicesStrip` row. `types.ts`: the two interfaces from the Interfaces block. `styles.css`: `.docs-strip { grid-column: 1 / -1; display: flex; gap: 10px; align-items: center; padding: 4px 16px; border-bottom: 1px solid var(--line); font-size: .85em; overflow-x: auto; }`, `.docs-scope { opacity: .6 }`, `.docs-chip { /* match .button small variant */ }`, `.doc-modal { width: min(820px, 92vw); height: min(80vh, 900px); display: flex; flex-direction: column; }`, `.doc-frame { flex: 1; border: none; }` — adapt to the modal classes actually found.

- [ ] **Step 4: Run tests and build**

Run: `cd web && npm test && npm run build`
Expected: PASS, clean build.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/DocsStrip.tsx web/src/components/DocsStrip.test.tsx web/src/types.ts web/src/lib/api.ts web/src/lib/queue.ts web/src/lib/queue.test.ts web/src/App.tsx web/src/styles.css
git commit -m "feat(web): docs strip and sandboxed doc modal"
```

### Task 5: README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Write the section**

Add `## The docs strip` after `## Services`, in the README's register, covering: what the strip lists (this repo's CLAUDE.md and project memories, plus each declared service's — derived from the cwds the human already confirmed, promoted to their git toplevels); viewer-only; and one security paragraph: agent-authored markdown renders on the preview origin with raw HTML disabled — the same jail hosted previews use — because rendered unsanitized on the dashboard it would be an XSS that can click Pass. Verify every claim against the shipped code before writing.

- [ ] **Step 2: Verify and run everything**

Run: `uv run pytest -q && cd web && npm test && npm run build`
Expected: all green.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: the docs strip"
```

---

## Self-review notes (already applied)

- Spec coverage: discovery/slug/toplevel/confinement (T1), ids + fresh resolution + honest 404 (T1/T3), raw-HTML-off + native styling + link rewriting (T2), preview-origin serving under existing CSP + guarded listing with paths stripped (T3), strip + sandboxed modal + hostname rule (T4), README (T5). Not-in-v1 items have no tasks, deliberately.
- Type consistency: `discover`/`find_doc(eyeball_dir, ..., home=)` signatures match across T1/T3; `DocInfo`/`DocGroup` match the stripped API shape (no `root`, no `path`); `docSrc` consumes `Config.preview_port` as typed.
- Known limits stated where they live: wikilink substitution inside code fences (T2 docstring), the shared-fixture home in one API test (T3 note).
