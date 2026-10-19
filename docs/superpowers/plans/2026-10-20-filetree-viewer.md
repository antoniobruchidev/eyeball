# Files: Tree, Viewer and Sent Files Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner reads any git-tracked file read-only from the dashboard or the app — from a task, from a file Claude sends (with a buzz), or from a colour-coded tree with `FILETREE.md` summaries.

**Architecture:** Two new pure-ish server modules: `files.py` (checkouts, path rules, categories, reading) and `manifest.py` (`FILETREE.md` parsing and staleness). Owner-only `/api/files/*` routes and a task files route sit on top of them. A new MCP tool writes a `file` row into the inbox. A lifespan watcher in `serve` buzzes for new rows, and a `sends` SSE frame tells dashboards to open them. Web gets a Files panel and multi-instance viewer windows. The app gets a file screen, a tree screen and inbox rows, and opens sends on a foreground push.

**Tech Stack:** Python 3.14 / FastAPI / sqlite / FastMCP / pytest (`uv run pytest`). React + Vite + vitest (`cd web && npm test`). Expo SDK 57 + jest (`cd mobile && npm test && npm run typecheck`). Syntax highlighting: `highlight.js@11.11.1` (web and mobile). Video: `expo-video`, installed with `npx expo install expo-video`.

**Spec:** `docs/superpowers/specs/2026-10-19-filetree-viewer-design.md`. Mockups: eyeball #123 (desktop), #124 (phone).

## Global Constraints

- Everything here is **owner token and owner's devices only**. Tester and probe tokens never see the tree, the viewer, a task's files or commit, or sent files — not even as a count or a disabled button.
- Only paths in `git ls-files` of the checkout are served. `.eyeball/` and secret-shaped files are never served, nor is any path that resolves (through `..` or a symlink) outside the checkout.
- The content served is the working-tree version on disk, not `HEAD`.
- Agent-authored content renders inert. Markdown becomes React elements (never an HTML string), and `.html` / `.svg` show as source text.
- A buzz carries only `{"server", "kind": "file"}` with the title `File from {project}`. The path and content are fetched after the tap.
- A send is **always** kept in the inbox. The `buzz` config switch gates only the push.
- A file is read from the checkout it came from (a `git worktree list` member of this repo, never an arbitrary directory). The tree shows the main checkout.
- Text over `TEXT_LIMIT = 1_000_000` bytes is truncated to that many bytes and flagged.
- The app and dashboard ship their highlighter. Nothing is loaded from a CDN.
- The filetree plugin is only ever offered (marketplace `nekocode/filetree-skill`, then `/filetree:init`). It is never installed by eyeball.
- Migrations live only in `store.py`. Every sqlite connection is closed (pytest turns `ResourceWarning` into an error).

## Review Focus

- **Hostile paths** — `../x`, `/etc/passwd`, `src/../../x`, a tracked symlink pointing outside, `.eyeball/db.sqlite`, `config/.env.local`, `id_ed25519`: each is refused with 403 or 404, never served. Pinned in Task 1.
- **Odd file names** — spaces, quotes, unicode, a leading `-`: listed and served correctly (`git ls-files -z`, argv never built by string). Pinned in Task 1.
- **A file that looks like text but isn't** — a `.py` with NUL bytes, or a 3 MB log: binary metadata, and truncated text with `truncated: true`. Pinned in Task 1.
- **A sent file that disappears** — the file is deleted, renamed or untracked, or its worktree is removed, before the owner taps: the viewer says "no longer in the repo" or "that checkout is gone" instead of failing. Pinned in Task 4 (API) and Tasks 9 and 11 (UI).
- **A broken or missing manifest** — no `FILETREE.md`, a malformed line, a path not in git, a duplicate entry: the tree still renders, with no summary where unknown. Pinned in Task 2.

---

### Task 1: `files.py` — checkouts, path rules, categories, reading

**Files:**
- Create: `src/eyeball/files.py`
- Test: `tests/test_files.py`

**Interfaces:**
- Produces (all in `eyeball.files`):
  - `TEXT_LIMIT = 1_000_000`
  - `checkouts(repo_root: Path) -> list[Path]` — resolved paths from `git worktree list --porcelain`; `[repo_root]` when git fails.
  - `checkout_for(repo_root: Path, wanted: str | None) -> Path` — `None` gives `repo_root`. Otherwise it must equal (resolved) a member of `checkouts`, else `NotFound("that checkout is gone")`.
  - `checkout_containing(repo_root: Path, cwd: Path) -> Path` — the deepest checkout that contains `cwd`, else `repo_root`.
  - `checkout_for_branch(repo_root: Path, branch: str | None) -> Path` — the worktree with that branch checked out, else `repo_root`.
  - `tracked(checkout: Path) -> list[str]` — `git ls-files -z`, sorted.
  - `is_secret(rel: str) -> bool`
  - `category(rel: str) -> str` — one of `python ts js css html markdown config image audio video lock other`.
  - `is_test(rel: str) -> bool`
  - `media_type(rel: str) -> str`
  - `resolve(checkout: Path, rel: str) -> Path` — the absolute file path, or a raise.
  - `read(checkout: Path, rel: str) -> dict` — keys `path, category, test, kind, size, text, lines, truncated`. `kind` is one of `text image audio video binary`.
  - `head(checkout: Path) -> tuple[str | None, str | None]` — delegates to `gitctx.capture`.

- [ ] **Step 1: Write the failing tests** in `tests/test_files.py`. A fixture `repo(tmp_path)` runs `git init`, sets `user.email`/`user.name`, writes and commits these files:
  - `a.py`, `web/App.tsx`, `docs/x.md`
  - `odd name 'q'.py`, `-dash.py`, `ünï.md`
  - `config/.env.local`, `keys/id_ed25519`, `big.log` (3_000_000 bytes of `a`), `nul.py` (`b"x\x00y"`), `pic.png`
  - `link_out` (a symlink to `/etc/hosts`)

  It also leaves `untracked.py` uncommitted.

  Tests:
  - `test_tracked_lists_odd_names` — the result contains `"odd name 'q'.py"`, `"-dash.py"` and `"ünï.md"`, and not `"untracked.py"`.
  - `test_resolve_refuses_untracked` — `resolve(repo, "untracked.py")` raises `NotFound`.
  - `test_resolve_refuses_escapes` — for each of `"../x"`, `"/etc/passwd"`, `"web/../../x"`, `"link_out"`: raises `NotFound` or `PermissionDenied`.
  - `test_resolve_refuses_secrets` — `config/.env.local`, `keys/id_ed25519` and `.eyeball/db.sqlite` each raise `PermissionDenied`.
  - `test_is_secret_table`:
    - True for `.env`, `a/.env.production`, `x.pem`, `x.key`, `x.p12`, `x.pfx`, `x.jks`, `x.keystore`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`, `.eyeball/config.json`, `.npmrc`, `.pypirc`, `.netrc`.
    - False for `env.py`, `docs/.env.md`, `keyboard.ts`.
  - `test_category_table`:
    - `python`: `a.py`
    - `ts`: `a.ts`, `a.tsx`
    - `js`: `a.js`, `a.mjs`, `a.cjs`, `a.jsx`
    - `css`: `a.css`
    - `html`: `a.html`
    - `markdown`: `a.md`
    - `config`: `a.json`, `a.toml`, `a.yaml`, `a.yml`, `a.ini`, `.gitignore`, `.python-version`
    - `image`: `a.png`, `a.jpg`, `a.jpeg`, `a.gif`, `a.webp`; and `a.svg` is `image` but read as text (see the `read` tests)
    - `audio`: `a.mp3`, `a.m4a`, `a.wav`, `a.ogg`
    - `video`: `a.mp4`, `a.webm`, `a.mov`
    - `lock`: `uv.lock`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`
    - `other`: `Makefile`
  - `test_is_test_table` — True for `tests/test_x.py`, `x_test.py`, `a.test.ts`, `a.spec.tsx`, `tests/conftest.py`; False for `testing.md`, `contest.py`.
  - `test_read_text` — `read(repo, "a.py")` has `kind == "text"`, the text equal to the file, `lines` equal to its line count, and `truncated is False`.
  - `test_read_truncates_big_text` — `read(repo, "big.log")` has `truncated is True`, `len(text) == TEXT_LIMIT` and `size == 3_000_000`.
  - `test_read_nul_is_binary` — `read(repo, "nul.py")` has `kind == "binary"` and `text is None`.
  - `test_read_svg_and_html_are_text` — a committed `i.svg` and `p.html` both read with `kind == "text"`.
  - `test_read_png_is_image_without_text` — `kind == "image"` and `text is None`.
  - `test_checkouts_and_worktree` — `git worktree add ../wt -b feat` gives `checkouts(repo)` with both paths. Then:
    - `checkout_for(repo, str(wt)) == wt.resolve()`
    - `checkout_for(repo, "/tmp")` raises `NotFound`
    - `checkout_containing(repo, wt / "sub")` returns `wt`
    - `checkout_for_branch(repo, "feat")` returns `wt`
    - `checkout_for_branch(repo, "nope")` returns `repo`
  - `test_no_git_degrades` — in a plain directory, `checkouts(d) == [d]` and `tracked(d) == []`.

- [ ] **Step 2: Run** `uv run pytest tests/test_files.py -v` — expect an ImportError or FAIL.

- [ ] **Step 3: Implement `src/eyeball/files.py`.**
  - Run git with `subprocess.run([...], cwd=..., capture_output=True, timeout=gitctx.TIMEOUT)` and an argv list. Never use a shell string, and never let a path from the request reach git's argv.
  - `resolve`:
    1. Reject an absolute `rel`, an empty `rel`, or one with a `..` part, with `NotFound`.
    2. Reject `is_secret`, or any part equal to `.eyeball`, with `PermissionDenied("that file is not served")`.
    3. Require membership in `tracked(checkout)`, else `NotFound("not a file git tracks here")`.
    4. Check that `(checkout / rel).resolve()` is inside `checkout.resolve()` and is a regular file, else `NotFound`.
  - `read`: decide `kind` from `category` for image, audio and video (svg is the exception and reads as text). Otherwise read up to `TEXT_LIMIT + 1` bytes; a NUL in the first 8192 bytes makes it `binary`; otherwise decode UTF-8 with `errors="replace"`.

- [ ] **Step 4: Run** `uv run pytest tests/test_files.py -v` — expect PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/files.py tests/test_files.py
git commit -m "feat(files): tracked-only path rules, categories and reading"
```

### Task 2: `manifest.py` — `FILETREE.md` summaries and staleness

**Files:**
- Create: `src/eyeball/manifest.py`
- Test: `tests/test_manifest.py`

**Interfaces:**
- Consumes: `files.tracked`
- Produces:
  - `parse(text: str) -> dict[str, tuple[str, str]]` — path to `(summary, hash8)`. Heading `## (root)/` means no prefix, and `## web/src/` means prefix `web/src/`.
  - `current_hashes(checkout: Path) -> dict[str, str]` — the full blob sha per tracked path. Take it from `git ls-files -s -z`, then override the paths in `git diff --name-only -z` (modified in the working tree) with `git hash-object --stdin-paths`.
  - `summaries(checkout: Path) -> dict[str, dict] | None` — `None` when `FILETREE.md` is absent or unreadable. Otherwise path to `{"summary": str, "stale": bool}`, where `stale = current[:8] != hash8`.

- [ ] **Step 1: Write the failing tests.**
  - `test_parse_root_and_dirs`:
    - Parsing ``"## (root)/\n\n- `a.py` — Does A. <!--hash:1234abcd-->\n\n## web/src/\n\n- `App.tsx` — Root. <!--hash:deadbeef-->\n"`` gives `{"a.py": ("Does A.", "1234abcd"), "web/src/App.tsx": ("Root.", "deadbeef")}`.
  - `test_parse_skips_malformed_lines` — a line without a hash, a line without backticks, and prose are skipped. A duplicate path keeps the last entry.
  - `test_summary_with_dashes_and_backticks` — a summary containing ` — ` and `` `code` `` is kept whole.
  - `test_staleness`, in a git repo:
    1. Commit `a.py`, then write a manifest line for it with `git hash-object a.py`'s first 8 characters, giving `stale False`.
    2. Modify `a.py` without committing, giving `stale True`.
  - `test_missing_manifest_is_none` — `summaries(repo) is None`.
  - `test_unknown_paths_ignored` — a manifest path not in git does not appear in the result.

- [ ] **Step 2: Run** `uv run pytest tests/test_manifest.py -v` — expect FAIL.

- [ ] **Step 3: Implement `src/eyeball/manifest.py`.** Line regex: ``^- `(?P<name>[^`]+)` — (?P<summary>.*) <!--hash:(?P<hash>[0-9a-f]{8})-->$``.

- [ ] **Step 4: Run** the tests — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(files): read FILETREE.md summaries and flag stale ones"`

### Task 3: Store — migration v14, file sends in the inbox, anchored tasks

**Files:**
- Modify: `src/eyeball/store.py` (`_SCHEMA_VERSION`, `_INBOX_TABLES`, `_migrate`, `create_task`, `_inbox_summary`, the new functions)
- Test: `tests/test_store_inbox.py`, `tests/test_migration.py`

**Interfaces:**
- Produces:
  - Inbox `kind` accepts `'file'`, and `session_id` is nullable. New columns: `path TEXT`, `checkout TEXT`, `reason TEXT`, `is_dir INTEGER NOT NULL DEFAULT 0`.
  - `INBOX_FILES_KEPT = 20`
  - `add_file_item(conn, *, path: str, checkout: str, reason: str | None, is_dir: bool, session_id: str | None) -> dict` — id `f"f_{secrets.token_hex(4)}"`. Trims undismissed `file` rows to 20.
  - `_inbox_summary` adds `path`, `checkout`, `reason` and `is_dir` (None/False for other kinds). For a file row, `first_line` is `reason or path`.
  - `latest_file_rowid(conn) -> int` (0 when none) and `file_items_after(conn, rowid: int) -> list[dict]` (summaries, oldest first).
  - `tasks.commit_anchored INTEGER NOT NULL DEFAULT 0`. `create_task` writes `1`, and `_row_to_task` exposes `commit_anchored: bool`.

- [ ] **Step 1: Write the failing tests.**
  - `test_add_file_item_roundtrip`: `add_file_item(conn, path="docs/x.md", checkout="/r", reason="the spec", is_dir=False, session_id=None)` gives `kind == "file"`, `first_line == "the spec"`, `session_id is None`, and `path`, `checkout` and `reason` echoed. The row appears in `list_inbox`.
  - `test_file_items_trimmed_to_20`: after 25 adds, `list_inbox` holds 20 file rows. Existing reply rows are untouched.
  - `test_file_items_after`: `rowid = latest_file_rowid(conn)`; after adding two, `file_items_after(conn, rowid)` returns both, oldest first.
  - `test_new_task_is_anchored` — `create_task(...)["commit_anchored"] is True`.
  - In `test_migration.py`, `test_v13_to_v14_keeps_inbox_and_marks_old_tasks_unanchored`:
    1. Build a v13 database with one reply row, one permission row and one task.
    2. Migrate.
    3. Both inbox rows survive with the same ids, the task has `commit_anchored False`, and `user_version == 14`.

- [ ] **Step 2: Run** `uv run pytest tests/test_store_inbox.py tests/test_migration.py -v` — expect FAIL.

- [ ] **Step 3: Implement.** Bump `_SCHEMA_VERSION = 14` and update `_INBOX_TABLES` for fresh databases. Under `if version < 14:`, rebuild the inbox table: create `inbox_new` with the new schema, `INSERT INTO inbox_new (...) SELECT ... FROM inbox`, `DROP TABLE inbox`, then `ALTER TABLE inbox_new RENAME TO inbox`. Run each statement individually, never with `executescript`. Then add `tasks.commit_anchored` behind a `PRAGMA table_info` guard.

- [ ] **Step 4: Run** the store and migration tests, then the full suite: `uv run pytest -q`. Expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(store): file sends in the inbox, anchored task commits (schema v14)"`

### Task 4: API — tree, content and raw routes

**Files:**
- Modify: `src/eyeball/api.py`
- Test: `tests/test_files_api.py`, `tests/test_tester_access.py`

**Interfaces:**
- Consumes: Tasks 1 and 2. `_owner_only` and `_from_the_dashboard` (`api.py:1021`, `:165`).
- Produces (each route sits behind `Depends(_from_the_dashboard)`, calls `_owner_only(request, "files")`, and uses `repo_root = eyeball_dir.parent`):
  - `GET /api/files/tree` returns `{"branch", "commit", "manifest": bool, "files": [{"path", "size", "category", "test", "summary": str|None, "stale": bool}]}`. It covers the main checkout and excludes secrets.
  - `GET /api/files/content?path=&checkout=` returns `{"path", "checkout": str, "branch", "commit", "category", "test", "kind", "size", "text", "lines", "truncated"}`.
  - `GET /api/files/raw?path=&checkout=` returns a `FileResponse` with `media_type=files.media_type(path)` and `cache-control: no-store`, and answers Range requests.
  - Errors: `NotFound` gives 404 `{"detail": "not a file git tracks here" | "that checkout is gone"}`, and a secret gives 403.

- [ ] **Step 1: Write the failing tests** in `tests/test_files_api.py`. Make `eyeball_dir` inside a git repo fixture shared with Task 1 (move the fixture into `tests/conftest.py` as `git_repo`). Tests:
  - `test_tree_lists_tracked_with_categories` — `a.py` has `category "python"`, `untracked.py` is absent, and `config/.env.local` is absent.
  - `test_tree_summaries_when_manifest` — commit a `FILETREE.md` covering `a.py`; `summary` is set and `manifest` is True. Without the manifest: `manifest` is False and every `summary` is None.
  - `test_content_text_and_head` — `GET /api/files/content?path=a.py` returns 200 with `text` matching and `commit` equal to `HEAD`.
  - `test_content_refusals` — `../x` and `untracked.py` give 404; `config/.env.local` gives 403; `checkout=/tmp` gives 404 with detail `"that checkout is gone"`.
  - `test_content_from_worktree` — a file committed only on the worktree's branch is served with `checkout=<wt>` and gives 404 without it.
  - `test_deleted_after_send` — delete and commit the removal of `a.py`; content gives 404 with `"not a file git tracks here"`.
  - `test_raw_png_range` — `Range: bytes=0-3` gives 206 and 4 bytes.
  - `test_tester_and_probe_refused` — with `_dashboard(eyeball_dir, "tester-tok")` (copy `_client`/`_dashboard` from `tests/test_sharing.py`), all three routes give 403. The same holds for `"probe-tok"`.

  In `tests/test_tester_access.py`, add the three routes to `TESTER_REFUSED` (and to `SAMPLE` for query params if needed) so `test_every_route_is_classified` passes.

- [ ] **Step 2: Run** `uv run pytest tests/test_files_api.py tests/test_tester_access.py -v` — expect FAIL.

- [ ] **Step 3: Implement the three routes in `create_app`.** Follow the `/api/inbox` route shape (`api.py:1025`) and the `FileResponse` precedent (`:2400`). Do not add them to `remoteauth._TESTER_API`.

- [ ] **Step 4: Run** the tests — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(api): owner-only file tree, content and raw routes"`

### Task 5: API — a task's files, and testers stop seeing file names

**Files:**
- Modify: `src/eyeball/api.py` (the `list_tasks` route at `:810`, the verdict route's response, and the new route)
- Test: `tests/test_files_api.py`, `tests/test_sharing.py`, `tests/test_tester_access.py`

**Interfaces:**
- Produces:
  - `GET /api/tasks/{task_id}/files` (owner only) returns `{"checkout": str, "anchored": bool, "files": [{"path", "declared": bool, "openable": bool, "reason": str|None, "category", "test"}]}`.
    - The checkout is `files.checkout_for_branch(repo_root, task["branch"])`.
    - Declared files come first, in the task's order. A declared path that `files.resolve` refuses gets `openable False` and the error's message as `reason`.
    - Undeclared files are listed only when `task["commit_anchored"]` is True and the commit exists (`git cat-file -e <sha>^{commit}`). They are the paths from `git diff-tree --no-commit-id --name-only -r -z --root <sha>`, minus the declared ones.
  - `_for_viewer(task: dict, request) -> dict` — for a restricted role it returns a copy without `files`, `commit_sha`, `branch` and `commit_anchored`. It is applied to every task dict a tester can receive (`list_tasks`, the verdict response).
  - `file_prefix` from a restricted role raises `PermissionDenied("filtering by file is for the owner only")`.

- [ ] **Step 1: Write the failing tests.**
  - `test_task_files_declared_and_undeclared`:
    1. In the git repo, commit `a.py` and `b.py`, then file a task through `store.create_task` with `files=["a.py", "gone.py"]`, the HEAD branch and sha.
    2. The route returns `a.py` (declared, openable), `gone.py` (declared, `openable False`, with a reason) and `b.py` (`declared False`). `anchored` is True.
  - `test_unanchored_task_lists_only_declared` — set `commit_anchored = 0` directly in SQL; only declared files are returned.
  - `test_task_files_refused_for_tester` gives 403.
  - In `tests/test_sharing.py`, `test_tester_task_has_no_files_or_commit`: a shared task fetched with the tester token lacks the keys `files`, `commit_sha` and `branch`; the owner's response still has them. `test_tester_file_prefix_refused` gives 403.
  - Classify the new route in `tests/test_tester_access.py`.

- [ ] **Step 2: Run** these tests — expect FAIL.

- [ ] **Step 3: Implement** the route and the helper as specified above.

- [ ] **Step 4: Run** `uv run pytest -q` — expect PASS. Then search the web and mobile sources for `commit_sha`, `files` and `branch` reads in tester views. Web: `TaskPane.tsx` guards `task.files.length`; make it tolerate an absent field with `task.files ?? []`. Mobile: its `Task` type has none of these fields.

- [ ] **Step 5: Commit** — `git commit -m "feat(api): task files route; testers no longer receive file names or commits"`

### Task 6: MCP — `show_eyeball_file`, session checkout, anchored filing

**Files:**
- Modify: `src/eyeball/mcp_server.py`, `src/eyeball/cli.py` (`cmd_mcp`, `:1271`)
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `files.checkout_containing`, `files.resolve`, `files.tracked`, `store.add_file_item`
- Produces:
  - `build_server(start: Path, cwd: Path | None = None) -> FastMCP`. `cmd_mcp` passes `cwd=Path.cwd()`.
  - `show_eyeball_file(start: Path, cwd: Path, path: str, reason: str | None = None) -> dict`:
    - Validation:
      - The checkout is `files.checkout_containing(start, cwd)`.
      - A file must pass `files.resolve`.
      - A directory is valid when some tracked, non-secret path starts with `path.rstrip("/") + "/"`.
      - Otherwise it raises `ValidationError` with the refusal reason.
    - `session_id` is `os.environ.get("EYEBALL_TERMINAL_SESSION")`.
    - Returns `{"id", "path", "checkout", "is_dir", "note": "Sent. It opens in any open dashboard, and buzzes the owner's phone when Buzz my phone is on."}`.
  - Tool docstring (exact): `"Show the owner a file or directory from this repo, read-only, in the eyeball dashboard and phone app. Use it when the owner asks to see a file, especially when they are away from this machine. path: repo-relative, git-tracked. reason: one short line saying why, shown above the file."`
  - `TOOL_IMPLS["show_eyeball_file"]` is registered.

- [ ] **Step 1: Write the failing tests.**
  - `test_show_file_writes_inbox_row` — in a git repo with `.eyeball`, the row is in `store.list_inbox` with `kind "file"`.
  - `test_show_dir` — `path="docs"` gives `is_dir True`.
  - `test_show_refuses_untracked_and_secret` — both raise `ValidationError`.
  - `test_show_from_worktree_uses_worktree` — `cwd` inside a worktree gives `checkout ==` that worktree's path.
  - `test_session_from_env` — with `monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "s1")`, `session_id == "s1"`.
  - Extend the existing tool-list test with `"show_eyeball_file"`.

- [ ] **Step 2: Run** `uv run pytest tests/test_mcp_server.py -v` — expect FAIL.

- [ ] **Step 3: Implement.** Follow the `archive_eyeball` / `TOOL_IMPLS` / `@mcp.tool` pattern (`mcp_server.py:381-397`).

- [ ] **Step 4: Run** `uv run pytest -q` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(mcp): show_eyeball_file sends a file to the owner"`

### Task 7: Serve — buzz on a send, and the `sends` event frame

**Files:**
- Modify: `src/eyeball/api.py` (the lifespan at `:629-662`, `_event_stream` at `:201`, the `/api/events` route at `:1166`), `src/eyeball/push.py` (`_TITLES`)
- Test: `tests/test_inbox_api.py`, `tests/test_events.py`, `tests/test_push.py`

**Interfaces:**
- Produces:
  - `push._TITLES["file"] = "File from {project}"`
  - A lifespan background task `_watch_sends(poll_seconds=POLL_SECONDS)`:
    - It starts from `store.latest_file_rowid` at startup, so old rows never buzz.
    - Each tick it reads `file_items_after`, and for each new row calls `buzz("file")` only when `config.load(eyeball_dir)["buzz"]`.
    - It never raises out of the loop (log and continue).
  - `_event_stream(..., sends_snapshot=None)` emits `event: sends` when the fingerprint changes.
    - The fingerprint is `str(store.latest_file_rowid(conn))`.
    - It is passed only for owner streams, like `devices_snapshot if owner_stream`.

- [ ] **Step 1: Write the failing tests.**
  - `test_send_buzzes_when_on` — with `RecordingPusher`, insert a file row via `store.add_file_item` after the app starts, then run one watcher tick. The test needs a deterministic handle: expose `app.state.watch_sends_once()` for tests. The result is `pusher.kinds == ["file"]`.
  - `test_send_kept_but_silent_when_buzz_off` — after `config.save(eyeball_dir, {"buzz": False})`, a tick leaves the row in `/api/inbox` and `kinds == []`.
  - `test_existing_rows_do_not_buzz_on_start`.
  - `test_events_sends_frame_owner_only` — drive `_event_stream` directly, as `test_events.py` does: an owner stream with `sends_snapshot` yields a `sends` frame after a row is added, and a tester stream has none.
  - `test_push_file_title` — `messages([...], "file", "eyeball_tracker", "sid")[0]["title"] == "File from eyeball_tracker"`, and `data == {"server": "sid", "kind": "file"}`.

- [ ] **Step 2: Run** these tests — expect FAIL.

- [ ] **Step 3: Implement** as specified above.

- [ ] **Step 4: Run** `uv run pytest -q` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(serve): buzz and notify dashboards when Claude sends a file"`

### Task 8: Web — files library, highlighter, document markdown

**Files:**
- Create: `web/src/lib/files.ts`, `web/src/lib/files.test.ts`, `web/src/lib/highlight.ts`, `web/src/lib/highlight.test.ts`
- Modify: `web/src/lib/markdown.ts` (+ test), `web/src/lib/api.ts`, `web/src/types.ts`, `web/package.json`
- Test: the files above

**Interfaces:**
- Produces:
  - `types.ts`:
    - `FileCategory = 'python'|'ts'|'js'|'css'|'html'|'markdown'|'config'|'image'|'audio'|'video'|'lock'|'other'`
    - `TreeFile {path, size, category: FileCategory, test, summary: string|null, stale}`
    - `FileTree {branch, commit, manifest, files: TreeFile[]}`
    - `FileContent {path, checkout, branch, commit, category, test, kind: 'text'|'image'|'audio'|'video'|'binary', size, text: string|null, lines: number|null, truncated}`
    - `TaskFile {path, declared, openable, reason: string|null, category, test}`
    - `TaskFiles {checkout, anchored, files: TaskFile[]}`
  - `api.ts`: `fetchFileTree(): Promise<FileTree>`, `fetchFile(path: string, checkout?: string): Promise<FileContent>`, `rawFileUrl(path: string, checkout?: string): string`, `fetchTaskFiles(id: number): Promise<TaskFiles>`, `fetchInbox(): Promise<{items: InboxItem[]}>`. `subscribe` gains `sends?: () => void`.
  - `files.ts`:
    - `CATEGORY_LABEL: Record<FileCategory, string>`
    - `type TreeNode = {name, path, dir: true, children: TreeNode[]} | {name, path, dir: false, file: TreeFile}`
    - `buildTree(files: TreeFile[]): TreeNode[]` (directories first, then alphabetical)
    - `filterTree(nodes: TreeNode[], query: string): TreeNode[]` (matches name or summary, case-insensitive, all terms; keeps ancestors)
    - `languageOf(path: string): string | null`
  - `highlight.ts`: `type Token = {text: string; cls: string | null}`; `highlightLines(text: string, language: string | null): Token[][]`. It uses `highlight.js/lib/core` with only `python typescript javascript css xml json yaml ini bash`, turns the HTML output into tokens with a small tag parser, and never inserts HTML.
  - `markdown.ts`: `parseDocument(text: string): Block[]` — `parseInstructions` plus GFM tables (`.enable('table')`), headings kept, and a new `{t: 'table', ...}` block. `parseInstructions` is unchanged.

- [ ] **Step 1: Write the failing tests.**
  - `buildTree` nests `web/src/a.ts` under `web` then `src`, and puts directories before files.
  - `filterTree` with `"whisper voice"` keeps `src/eyeball/voice.py` (its summary mentions Whisper) and its ancestors only.
  - `languageOf("a.tsx") === 'typescript'`, `("a.md") === null`, `("a.svg") === 'xml'`.
  - `highlightLines('x = "<b>"', 'python')`: the joined token text equals the source line, one token has a `cls` containing `string`, and no token text contains `<span`.
  - `highlightLines('a\nb', null)` gives two lines of plain tokens.
  - `parseDocument('| a | b |\n|---|---|\n| 1 | 2 |')` gives a table block. `parseDocument('<script>x</script>')` keeps the text literally, and `parseInstructions` output is unchanged (existing tests stay green).

- [ ] **Step 2: Run** `cd web && npm test` — expect FAIL.

- [ ] **Step 3: Implement.** Add `"highlight.js": "11.11.1"` to dependencies and run `npm install`.

- [ ] **Step 4: Run** `cd web && npm test && npm run build` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): file tree model, bundled highlighter, document markdown"`

### Task 9: Web — Files window, viewer windows, sends open on their own

**Files:**
- Create: `web/src/components/FilesPanel.tsx` (+ `.test.tsx`), `web/src/components/FileViewer.tsx` (+ `.test.tsx`), `web/src/components/FileDot.tsx`
- Modify: `web/src/lib/windows.ts` (+ test), `web/src/lib/workspace.ts`, `web/src/App.tsx`, `web/src/styles.css`
- Test: the component and lib tests above

**Interfaces:**
- Consumes: Task 8.
- Produces:
  - `windows.ts`:
    - `PanelId` gains `'files'`, with `PANEL_TITLES.files = 'Files'` and a `BASE_SIZE`/`defaultRect` entry.
    - `ViewId = \`view:${string}\``, with `viewId(checkout: string | null, path: string): ViewId`, `isViewId`, and `viewTarget(id): {checkout: string | null, path: string}` (JSON-encoded after the prefix).
    - Viewer windows behave like `log:` windows (they leave `order` when closed). `VIEW_SIZE = {w: 640, h: 520}`.
  - `workspace.ts`: `filesAllowed(config) => config?.role === 'owner'`. The `files` panel and viewer windows are filtered out unless it is true.
  - `FileDot({category, test})` — the dot, or a ring for tests. Colours come from CSS tokens `--ft-python`, `--ft-ts`, `--ft-js`, `--ft-css`, `--ft-html`, `--ft-markdown`, `--ft-config`, `--ft-media` (image, audio and video), `--ft-other` (lock and other). Values come from mockup #123: `#6fa8dc #4fc1c9 #e3c565 #d987b5 #e08a4f #9cc58a #b48ead #e06c9f #6b6b76`.
  - `FilesPanel({onOpen, prefix})`:
    - The tree, with a filter box, collapsible directories, a muted one-line summary, and a `summary may be stale` mark.
    - A legend.
    - When `manifest` is false, the hint: `Add one-line summaries for every file: install the filetree plugin and run /filetree:init.`
    - `prefix` pre-filters the view to a sent directory.
  - `FileViewer({path, checkout})`:
    - Header line: `path`, `branch @ commit[0:7]`, `N lines · size` or size, the type label, and `read-only`.
    - Body by kind:
      - text: highlighted lines with numbers, or a `parseDocument` render for markdown (`.html` and `.svg` stay highlighted source);
      - image: `<img src={rawFileUrl}>`;
      - audio and video: native `<audio controls>` / `<video controls>`;
      - binary: name and size only.
    - Truncated text ends with `File too large: showing the first 1 MB.`
    - A 404 shows the server's `detail` in place, e.g. `not a file git tracks here`.
  - `App.tsx`:
    - When `filesAllowed`, add a `files` dock item.
    - Viewer windows open with `openWindow(viewId(...))` and allow several at once (cap 6, closing the oldest).
    - `subscribe({sends})`:
      1. On load, record the newest file inbox id as seen, without opening it.
      2. On each `sends` event, `fetchInbox()` and open every unseen `kind === 'file'` item, newest on top. A directory send opens the Files panel with `prefix`.

- [ ] **Step 1: Write the failing tests.**
  - `windows.test.ts`: `viewTarget(viewId('/wt', 'a b.py'))` deep-equals `{checkout: '/wt', path: 'a b.py'}`; closing a view removes it from `order`.
  - `FilesPanel.test.tsx` (mock `api`):
    - Renders `voice.py` with its summary.
    - Shows `summary may be stale` for a stale file.
    - Shows the hint when `manifest: false`.
    - Clicking a file calls `onOpen('src/eyeball/voice.py')`.
  - `FileViewer.test.tsx`:
    - Text renders line numbers and the `read-only` marker.
    - Markdown renders a heading element.
    - `p.html` text appears as literal `<p>` text (`container.querySelector('p.injected')` is null).
    - Truncated shows the 1 MB note.
    - A rejected fetch shows `not a file git tracks here`.
  - An App-level test, or a `workspace.test.ts` case: `filesAllowed({role: 'tester'})` is false, and no `Files` dock chip renders for a tester config.

- [ ] **Step 2: Run** `cd web && npm test` — expect FAIL.

- [ ] **Step 3: Implement** the components and wiring as specified.

- [ ] **Step 4: Run** `cd web && npm test && npm run lint && npm run build` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): Files window and read-only viewer; sent files open on their own"`

- [ ] **Step 6: File eyeball tasks** (feature `filetree-viewer`), one claim each:
  - the Files window colours, summaries and stale mark;
  - the viewer highlighting and header line;
  - a markdown spec renders;
  - an image, an audio and a video file play in place;
  - a file sent by `show_eyeball_file` opens on top in an open dashboard.

### Task 10: Web — the files behind a check

**Files:**
- Create: `web/src/components/TaskFiles.tsx` (+ `.test.tsx`)
- Modify: `web/src/components/CheckPane.tsx` (add `canSeeFiles: boolean`, `onOpenFile(path, checkout)`), `web/src/components/TaskPane.tsx` (remove its `files` list; keep the origin line, guarded for an absent field), `web/src/App.tsx`

**Interfaces:**
- Consumes: `fetchTaskFiles`, `FileDot`, `viewId`.
- Produces: `TaskFiles({taskId, onOpen})` lists each file with its dot.
  - An undeclared file carries `in the commit, not declared`.
  - A file with `openable: false` is shown greyed with its `reason`, and is not clickable.
  - It renders in `CheckPane` for every task kind (preview tasks too), only when `canSeeFiles` (`!isTester`).

- [ ] **Step 1: Write the failing tests.**
  - The three row kinds render correctly.
  - Clicking an openable file calls `onOpen('a.py', '/repo')`.
  - With `canSeeFiles={false}`, CheckPane renders no Files section and makes no fetch.

- [ ] **Step 2: Run** `cd web && npm test` — expect FAIL.

- [ ] **Step 3: Implement** as specified.

- [ ] **Step 4: Run** `cd web && npm test && npm run build` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(web): a check lists its files, including undeclared ones from its commit"`

- [ ] **Step 6: File the eyeball task** "A check's Files section opens a file in the viewer" (feature `filetree-viewer`).

### Task 11: Mobile — file screen (text, markdown, image, audio, video)

**Files:**
- Create: `mobile/app/file.tsx`, `mobile/src/files.ts` (+ `.test.ts`), `mobile/src/highlight.ts` (+ `.test.ts`), `mobile/src/CodeView.tsx`
- Modify: `mobile/src/api.ts`, `mobile/src/markdown.ts` (+ test), `mobile/src/Markdown.tsx` (accept `document?: boolean`), `mobile/app/_layout.tsx` (`Stack.Screen name="file"`, title from the file name), `mobile/package.json`

**Interfaces:**
- Consumes: the server routes from Tasks 4 and 5.
- Produces:
  - `api.ts`:
    - `fetchFileTree(conn)`, `fetchFile(conn, path, checkout?)`, `fetchTaskFiles(conn, id)`
    - `rawFileSource(conn, path, checkout?): {uri, headers}` (same shape as `roomAudioSource`, `api.ts:569`)
    - `InboxItem.kind` adds `'file'`, plus fields `path: string|null`, `checkout: string|null`, `reason: string|null`, `is_dir: boolean`
  - `files.ts` mirrors web `files.ts` (comment: "Mirrors web/src/lib/files.ts — keep the two in step").
  - `highlight.ts` mirrors web `highlight.ts`. `CodeView({text, language})` renders `Token[][]` as nested `<Text>` with line numbers in a horizontal `ScrollView`.
  - `markdown.ts` gains `parseDocument`, mirroring web.
  - `app/file.tsx` takes params `server`, plus `item` or `latest=1` or (`path` and optional `checkout`).
    - With `item` or `latest`, it resolves the inbox item via `getInboxItem` or `listInbox`.
    - It shows the reason card (`Claude, <age>` and the reason), the header line, and the body:
      - text: `CodeView`; markdown: `Markdown document`;
      - image: `<Image source={rawFileSource(...)} resizeMode="contain">` inside a zoomable `ScrollView` (`maximumZoomScale={4}`);
      - audio: `expo-audio` player;
      - video: `expo-video` `VideoView`;
      - binary: name and size.
    - It has a `Tree` button to `/files?server=..&focus=<path>`.
    - Errors show the server's detail.

- [ ] **Step 1: Write the failing tests.** Copy the web cases for `buildTree`, `filterTree`, `languageOf`, `highlightLines` and `parseDocument` into the mobile tests.

- [ ] **Step 2: Run** `cd mobile && npm test` — expect FAIL.

- [ ] **Step 3: Implement.** First `cd mobile && npx expo install expo-video`, and add `"highlight.js": "11.11.1"`.

- [ ] **Step 4: Run** `cd mobile && npm test && npm run typecheck` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(mobile): read-only file screen with highlighting, markdown and media"`

### Task 12: Mobile — tree screen, a check's files, inbox rows, push and foreground open

**Files:**
- Create: `mobile/app/files.tsx`, `mobile/src/TaskFiles.tsx`
- Modify: `mobile/src/push.ts` (+ test), `mobile/app/_layout.tsx`, `mobile/app/inbox.tsx`, `mobile/src/inbox.ts` (+ test), `mobile/src/CheckPane.tsx`, `mobile/app/queue.tsx` (a `Files` header button, owner only)

**Interfaces:**
- Produces:
  - `routeForNotification`: `kind === 'file'` with a known server gives `/file?server=<id>&latest=1`.
  - `opensOnArrival(data: unknown, servers: Server[]): string | null` — the same route for `kind === 'file'`, else `null`.
    - `_layout.tsx` adds `Notifications.addNotificationReceivedListener` and calls `router.push` when it returns a route. `quietForeground` still suppresses the banner.
  - `app/files.tsx` takes params `server`, plus `prefix?` or `focus?`. It shows the tree with dots, rings, summaries, the stale mark and the filter. Tapping a file goes to `/file?server&path`. It is reached from the queue header `Files` button (owner only, `roleOf(config) === 'owner'`) and from the file screen's `Tree`.
  - `inbox.tsx`: a `file` row has the label `file · <age>` and text `first_line`. Tapping opens `/file?server&item=<id>` (a directory send opens `/files?server&prefix=<path>`). Dismiss works as for other rows. `groupInbox` ordering is unchanged (permissions first).
  - `TaskFiles` in `CheckPane` (owner only) mirrors web Task 10's rows and opens `/file?server&path&checkout`.

- [ ] **Step 1: Write the failing tests.**
  - `push.test.ts`: `routeForNotification({server: 'a', kind: 'file'}, [server a])` gives `'/file?server=a&latest=1'`. `opensOnArrival` gives the same, `null` for `kind: 'reply'`, and `null` for an unknown server.
  - `inbox.test.ts`: a file item sorts among replies by time, after permission prompts.

- [ ] **Step 2: Run** `cd mobile && npm test` — expect FAIL.

- [ ] **Step 3: Implement** as specified.

- [ ] **Step 4: Run** `cd mobile && npm test && npm run typecheck` — expect PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat(mobile): files tree, check files, sent files in catch-up and on arrival"`

- [ ] **Step 6: File eyeball tasks** (feature `filetree-viewer`):
  - a pocketed phone buzzes `File from <repo>` and the tap opens the file;
  - with the app open, a sent file opens on its own;
  - an image zooms and a video plays;
  - the Files screen shows colours and summaries;
  - a tester connection shows no Files button and no check files.

### Task 13: Install offer and the eyeball skill

**Files:**
- Modify: `src/eyeball/install/setup.py`, `src/eyeball/cli.py` (`cmd_init`, `:1288`), `src/eyeball/install/SKILL.md`, `README.md`
- Test: `tests/test_install.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `setup.filetree_offer(root: Path) -> str | None` — `None` when `root / "FILETREE.md"` exists. Otherwise exactly:

```
Optional: one-line summaries for every file in the Files window.
The filetree plugin writes FILETREE.md; the bigger the repo, the more it helps.
  In Claude Code:  /plugin marketplace add nekocode/filetree-skill
                   /plugin install filetree@filetree
  Then:            /filetree:init
```

  `cmd_init` prints it after the actions, before `Next:`.

- [ ] **Step 1: Write the failing tests.**
  - `test_filetree_offer_when_missing` (the text contains `nekocode/filetree-skill` and `/filetree:init`).
  - `test_no_offer_when_present`.
  - `test_init_prints_offer` (captures stdout).

- [ ] **Step 2: Run** `uv run pytest tests/test_install.py tests/test_cli.py -v` — expect FAIL.

- [ ] **Step 3: Implement** the function and the print.

- [ ] **Step 4: Edit `SKILL.md`.**
  - In `## Writing a task`, after the `files` bullet (line ~105), add a bullet: **Commit the work before filing its tasks.** The branch and commit captured at filing are how the dashboard shows which files the change touched; filed before the commit, they point at the wrong one.
  - Add a section `## Showing the owner a file`, after `## When the human reports a problem`:
    - when the owner asks to see a file or directory, call `show_eyeball_file(path, reason)`;
    - it must be git-tracked (`git add` it first if needed);
    - at the desk you may also just open it;
    - never instead of answering in chat;
    - when installing eyeball in a repo without `FILETREE.md`, offer the filetree plugin once, in the words of the `init` offer, and do nothing without a yes.
  - Add `show_eyeball_file` to the `## Tools` table, and change line 425's note to "Branch and commit are captured automatically — commit first."
  - README: a short "Files" section covering the tree, viewer and sending, the owner-only rule, and the filetree offer.

- [ ] **Step 5: Run** `uv run pytest -q` — expect PASS. Then commit:

```bash
git commit -m "feat(install): offer the filetree plugin; skill: commit before filing, show_eyeball_file"
```
