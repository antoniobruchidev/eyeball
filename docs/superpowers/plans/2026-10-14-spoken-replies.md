# Spoken Replies Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When Claude finishes a reply in an eyeball terminal, the owner's phone app reads it aloud segment by segment, stopping at each code block or table with **Continue**.

**Architecture:**
- An async Claude Code Stop hook (`eyeball reply`) posts `last_assistant_message` to the session's loopback reply endpoint, authenticated by a per-session token held in the terminal's environment.
- The server segments the markdown (`replies.py`), keeps the last 20 replies per session, and sends passive viewers a `{"reply": {"id"}}` notice.
- The app fetches the reply and plays it through a pure player state machine driving `expo-speech`, in a bottom sheet.

**Tech Stack:** Python / FastAPI / markdown-it-py (`src/eyeball`), Claude Code hooks, Expo SDK 57 (`mobile/`): `expo-speech`, `expo-clipboard`, `expo-audio` (already installed), jest, pytest.

**Spec:** `docs/superpowers/specs/2026-10-14-spoken-replies-design.md` (builds on `2026-10-14-app-terminal-voice-design.md`).

## Global Constraints

- The hook entry is exactly `{"type": "command", "command": "eyeball reply", "async": true}` under `hooks.Stop`. `eyeball reply` **always exits 0**: exit 2 on a Stop hook sends Claude back to work.
- Environment variables per terminal session:
  - `EYEBALL_TERMINAL_SESSION` (the session id);
  - `EYEBALL_REPLY_URL` (`http://127.0.0.1:<live dashboard port>/api/terminal/sessions/<id>/replies`, set only when the live port is known);
  - `EYEBALL_REPLY_TOKEN` (`secrets.token_urlsafe(32)`, unique per session).
- `POST /api/terminal/sessions/{id}/replies`:
  - header `x-eyeball-reply-token`, compared constant-time in bytes;
  - body `{"text": str}`, at most 256 KB (`256 * 1024`);
  - 403 for a wrong or missing token, 404 for an unknown or exited session, 413 when too large, 204 for empty text, otherwise `{"id"}`.
- `GET /api/terminal/sessions/{id}/replies/{reply_id}`: dashboard header required, `remoteauth.may_hear_replies(role)` (owner only, deny by default), returns `{"id", "created_at", "segments", "markdown"}`.
- Last 20 replies per session (`REPLY_KEEP = 20`), in memory only. Reply ids look like `r_` + 8 hex characters.
- The notice frame is `{"reply": {"id": "<id>"}}`, sent to **passive** viewers only, through `Session._deliver`.
- Segment shapes:
  - `{"kind": "speak", "text"}`;
  - `{"kind": "code", "n", "lang", "text"}`;
  - `{"kind": "table", "n", "text"}`.
- Spoken cue: "See code block N" / "See table N", with 600 ms pauses before and after.
- The app speaks only on the Terminal screen in the foreground. The speaker toggle is remembered per connection.
- No `jq` or `curl` in the hook; the standard library only.
- Commands:
  - Python: `uv run pytest` (never `-p no:warnings`);
  - mobile: `cd mobile && npx jest && npx tsc --noEmit`;
  - before an EAS build, also `npx expo export --platform android` and `--platform ios`, and `npx -y expo-doctor`.
  - Never run `npx expo lint`.

## Review Focus

1. **A Claude reply that is nothing but a code block, or that ends with one.** The player must still stop at the block and finish cleanly after Continue, never hang or speak an empty utterance. Test in Task 4 (player) and Task 1 (segments).
2. **The server is down or the session has ended when the hook fires.** `eyeball reply` exits 0, silently, within a few seconds, so Claude is never affected. Test in Task 3.
3. **A second reply arrives while one is playing.** It is queued and plays after the first finishes or is closed, never interleaved. Test in Task 4.
4. **Markdown that markdown-it renders oddly:** a fence inside a list item, a tilde fence, a table with no leading pipe. Each must still become a code or table segment. Test in Task 1.
5. **A wrong session's token, or a token sent to another session's URL,** must be refused. One terminal must not be able to make another terminal's phone view speak. Test in Task 2.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/eyeball/replies.py` (create) | `segments(markdown) -> list[dict]`, pure |
| `src/eyeball/terminal.py` (modify) | Per-session reply token, environment, reply store, passive notice; `Registry(reply_base_url=)` |
| `src/eyeball/remoteauth.py` (modify) | `may_hear_replies(role)` |
| `src/eyeball/api.py` (modify) | POST/GET reply routes; Registry gets the reply base URL |
| `src/eyeball/cli.py` (modify) | `eyeball reply` subcommand |
| `src/eyeball/install/setup.py` (modify) | Stop hook installation |
| `mobile/src/api.ts` (modify) | `Reply`, `ReplySegment`, `fetchReply` |
| `mobile/src/terminalStream.ts` (modify) | Reply notice → listener |
| `mobile/src/replyPlayer.ts` (create) | Pure player reducer plus `utteranceFor`, `pausesFor` |
| `mobile/src/speakerPref.ts` (create) | Remembered speaker toggle |
| `mobile/src/ReplySheet.tsx` (create) | Bottom sheet UI driving `expo-speech` |
| `mobile/app/terminal.tsx` (modify) | Toggle in the header, wiring |
| `README.md`, spec status | Docs |

---

### Task 1: The segmenter

**Files:**
- Create: `src/eyeball/replies.py`
- Test: `tests/test_replies.py`

**Interfaces:**
- Produces: `replies.segments(markdown: str) -> list[dict]` with the segment shapes in Global Constraints.

- [ ] **Step 1: Write the failing tests** `tests/test_replies.py`

```python
import pytest

from eyeball import replies


def test_prose_code_prose():
    md = "I renamed it.\n\n```python\ndef f():\n    return 1\n```\n\nTests pass."
    assert replies.segments(md) == [
        {"kind": "speak", "text": "I renamed it."},
        {"kind": "code", "n": 1, "lang": "python", "text": "def f():\n    return 1"},
        {"kind": "speak", "text": "Tests pass."},
    ]


def test_two_code_blocks_in_a_row_are_two_stops():
    md = "Run:\n\n```bash\na\n```\n\n```bash\nb\n```"
    kinds = [(s["kind"], s.get("n")) for s in replies.segments(md)]
    assert kinds == [("speak", None), ("code", 1), ("code", 2)]


def test_a_table_is_its_own_stop_with_its_source():
    md = "Results:\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nDone."
    segs = replies.segments(md)
    assert segs[1] == {"kind": "table", "n": 1, "text": "| a | b |\n|---|---|\n| 1 | 2 |"}
    assert segs[2] == {"kind": "speak", "text": "Done."}


def test_a_table_without_leading_pipes_is_still_a_table():
    md = "a | b\n--|--\n1 | 2"
    assert replies.segments(md)[0]["kind"] == "table"


def test_inline_code_is_read_with_separators_as_spaces():
    assert replies.segments("Call `load_server` and `run-all` now.") == [
        {"kind": "speak", "text": "Call load server and run all now."}
    ]


def test_a_path_is_read_as_its_file_name():
    assert replies.segments("I edited `src/eyeball/config.py` and tests/test_config.py.") == [
        {"kind": "speak", "text": "I edited config dot py and test_config dot py."}
    ]


def test_links_keep_their_text_and_formatting_is_dropped():
    assert replies.segments("See **the [docs](https://x.y/z)** _now_.") == [
        {"kind": "speak", "text": "See the docs now."}
    ]


def test_headings_and_list_items_become_sentences_in_order():
    md = "## Summary\n\n- renamed the function\n- updated callers\n\nAll good."
    assert replies.segments(md) == [
        {"kind": "speak", "text": "Summary."},
        {"kind": "speak", "text": "renamed the function. updated callers."},
        {"kind": "speak", "text": "All good."},
    ]


def test_a_fence_inside_a_list_item_is_still_a_code_stop():
    md = "1. Run this:\n\n   ```bash\n   uv run pytest\n   ```\n\n2. Then commit."
    kinds = [s["kind"] for s in replies.segments(md)]
    assert kinds == ["speak", "code", "speak"]


def test_a_tilde_fence_and_an_indented_block_are_code():
    md = "~~~\nx = 1\n~~~\n\nThen:\n\n    y = 2\n"
    segs = replies.segments(md)
    assert segs[0] == {"kind": "code", "n": 1, "lang": "", "text": "x = 1"}
    assert segs[2] == {"kind": "code", "n": 2, "lang": "", "text": "y = 2"}


def test_only_a_code_block():
    assert replies.segments("```\nls\n```") == [{"kind": "code", "n": 1, "lang": "", "text": "ls"}]


@pytest.mark.parametrize("md", ["", "   \n\n  "])
def test_empty_input_has_no_segments(md):
    assert replies.segments(md) == []


def test_html_tags_are_dropped_and_comparisons_kept():
    assert replies.segments("Hello <b>world</b>.") == [{"kind": "speak", "text": "Hello world."}]
    assert replies.segments("Use a < b when x > 2.") == [{"kind": "speak", "text": "Use a < b when x > 2."}]
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_replies.py -v`
Expected: FAIL with `ImportError: cannot import name 'replies'`.

- [ ] **Step 3: Implement** `src/eyeball/replies.py`

```python
"""Claude's finished reply → ordered segments the phone app can speak.

Prose becomes `speak` segments; every code block and table becomes its own
stop, numbered in reply order, so the app can say "See code block 1",
show it, and wait for Continue. Pure and deterministic: the same markdown
always yields the same list.
"""
from __future__ import annotations

import re

from markdown_it import MarkdownIt

# Raw HTML stays literal text (see mdrender.py for why it is turned off
# explicitly rather than trusted to a preset); tables are a GFM extension.
_MD = MarkdownIt("commonmark", {"html": False}).enable("table")

# A path in prose: one or more directories, then a file name with an extension.
_PATH = re.compile(r"(?:[\w.-]+/)+([\w-]+(?:\.[\w-]+)*\.\w+)")
_SEPARATORS = re.compile(r"[_-]+")
_SPACES = re.compile(r"\s+")
_ENDS_SENTENCE = re.compile(r"[.!?:;]$")
# Raw HTML arrives as literal text (html is off); tags are dropped before
# speaking, while a bare "a < b" comparison is kept.
_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")


def _speak_path(match: re.Match) -> str:
    return match.group(1).replace(".", " dot ")


def _speakable(text: str) -> str:
    return _PATH.sub(_speak_path, text)


def _inline(token) -> str:
    parts: list[str] = []
    for child in token.children or []:
        if child.type == "text":
            parts.append(_speakable(_TAG.sub("", child.content)))
        elif child.type == "code_inline":
            code = child.content
            parts.append(_speakable(code) if _PATH.search(code) else _SEPARATORS.sub(" ", code))
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
        # Link, emphasis and strong open/close tokens carry no text of their
        # own; their text children are kept above, the URL is never read.
    return _SPACES.sub(" ", "".join(parts)).strip()


def segments(markdown: str) -> list[dict]:
    tokens = _MD.parse(markdown)
    lines = markdown.splitlines()
    out: list[dict] = []
    prose: list[str] = []
    counts = {"code": 0, "table": 0}
    list_depth = 0
    heading = False

    def flush() -> None:
        text = " ".join(p for p in prose if p).strip()
        if text:
            out.append({"kind": "speak", "text": text})
        prose.clear()

    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.type in ("fence", "code_block"):
            flush()
            counts["code"] += 1
            lang = t.info.strip().split(" ")[0] if t.type == "fence" and t.info else ""
            out.append({"kind": "code", "n": counts["code"], "lang": lang,
                        "text": t.content.rstrip("\n")})
        elif t.type == "table_open":
            flush()
            counts["table"] += 1
            start, end = t.map
            out.append({"kind": "table", "n": counts["table"],
                        "text": "\n".join(lines[start:end]).rstrip()})
            while tokens[i].type != "table_close":
                i += 1
        elif t.type in ("bullet_list_open", "ordered_list_open"):
            list_depth += 1
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            list_depth -= 1
            if list_depth == 0:
                flush()
        elif t.type == "heading_open":
            heading = True
        elif t.type == "inline":
            text = _inline(t)
            if text and (heading or list_depth) and not _ENDS_SENTENCE.search(text):
                text += "."
            prose.append(text)
        elif t.type == "heading_close":
            heading = False
            flush()
        elif t.type == "paragraph_close" and list_depth == 0:
            flush()
        i += 1
    flush()
    return out
```

If a test disagrees on a detail markdown-it decides (for example the exact `map` range of a table, or how `_` in a path is preserved), fix the implementation to meet the test, never the test to meet an accident. If a test's expected value itself contradicts the spec's rules table, report it as a concern instead of changing it.

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_replies.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/replies.py tests/test_replies.py
git commit -m "feat(replies): split Claude's reply into speakable segments and code stops"
```

---

### Task 2: Server side: token, environment, store, routes

**Files:**
- Modify: `src/eyeball/terminal.py`, `src/eyeball/remoteauth.py`, `src/eyeball/api.py`
- Test: `tests/test_terminal.py`, `tests/test_replies_api.py` (create), `tests/test_tester_access.py`, `tests/test_remoteauth.py`

**Interfaces:**
- Consumes: `replies.segments` (Task 1).
- Produces:
  - `terminal.REPLY_KEEP = 20`;
  - `Session.reply_token: str`, `Session.reply_token_matches(supplied: bytes) -> bool`, `Session.add_reply(markdown: str) -> dict`, `Session.get_reply(reply_id: str) -> dict | None`;
  - `Registry(eyeball_dir, argv=None, clock=..., reply_base_url: str | None = None)`;
  - `start_session(..., reply_token: str | None = None)`;
  - `remoteauth.may_hear_replies(role) -> bool`;
  - the two routes.

- [ ] **Step 1: Write the failing terminal tests** (append to `tests/test_terminal.py`; it has `run`, `_registry`, `read_until`; add `import json` if absent)

```python
def test_each_session_child_sees_its_reply_variables(tmp_path):
    async def go():
        eyeball_dir = tmp_path / ".eyeball"
        eyeball_dir.mkdir(exist_ok=True)
        registry = terminal.Registry(
            eyeball_dir,
            argv=["/bin/sh", "-c", 'echo "S=$EYEBALL_TERMINAL_SESSION U=$EYEBALL_REPLY_URL T=$EYEBALL_REPLY_TOKEN"; sleep 5'],
            reply_base_url="http://127.0.0.1:7317",
        )
        try:
            a = registry.create()
            out = (await read_until(a, b"T=")).decode()
            await asyncio.sleep(0.2)
            out = (await read_until(a, a.reply_token.encode())).decode()
            assert f"S={a.id}" in out
            assert f"U=http://127.0.0.1:7317/api/terminal/sessions/{a.id}/replies" in out
            b = registry.create()
            assert a.reply_token != b.reply_token and len(a.reply_token) >= 40
        finally:
            await registry.close_all()

    run(go())


def test_without_a_base_url_there_is_no_reply_url(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", 'echo "U=[$EYEBALL_REPLY_URL]"; sleep 5'])
        try:
            s = registry.create()
            assert "U=[]" in (await read_until(s, b"U=[")).decode() + (await read_until(s, b"]")).decode()
        finally:
            await registry.close_all()

    run(go())


def test_add_reply_stores_segments_and_tells_only_passive_viewers(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            phone = session.attach(80, 24, passive=True)
            desk = session.attach(80, 24)
            while not phone.queue.empty():
                phone.queue.get_nowait(); phone.queue.task_done()
            while not desk.queue.empty():
                desk.queue.get_nowait(); desk.queue.task_done()
            reply = session.add_reply("Hello.\n\n```\nls\n```")
            assert reply["id"].startswith("r_") and len(reply["id"]) == 10
            assert [s["kind"] for s in reply["segments"]] == ["speak", "code"]
            assert session.get_reply(reply["id"]) == reply
            assert json.loads(phone.queue.get_nowait()) == {"reply": {"id": reply["id"]}}
            assert desk.queue.empty()
            session.detach(phone); session.detach(desk)
        finally:
            await session.close()

    run(go())


def test_only_the_last_twenty_replies_are_kept(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            ids = [session.add_reply(f"reply {i}")["id"] for i in range(21)]
            assert session.get_reply(ids[0]) is None
            assert session.get_reply(ids[-1]) is not None
            assert terminal.REPLY_KEEP == 20
        finally:
            await session.close()

    run(go())


def test_reply_token_matches_only_its_own_bytes(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            assert session.reply_token_matches(session.reply_token.encode())
            assert not session.reply_token_matches(b"")
            assert not session.reply_token_matches(b"nope")
            assert not session.reply_token_matches("é".encode())
        finally:
            await session.close()

    run(go())
```

(The first test's two `read_until` calls are clumsy. Simplify to one read until the token's bytes appear if you prefer, keeping the same assertions.)

- [ ] **Step 2: Write the failing API tests** `tests/test_replies_api.py`

```python
import pytest
from fastapi.testclient import TestClient

from eyeball import api, config, remoteauth, store

DASHBOARD = {api.DASHBOARD_HEADER: "1"}
LOOPBACK_URL = "http://localhost:7317"


@pytest.fixture
def eyeball_dir(tmp_path):
    d = tmp_path / ".eyeball"
    d.mkdir()
    store.init_db(config.db_path(d))
    return d


def _app(eyeball_dir, **kw):
    built = api.create_app(eyeball_dir, terminal=True, **kw)
    built.state.terminals.argv = ["/bin/sh"]
    return built


def _session(client):
    sid = client.post("/api/terminal/sessions", headers=DASHBOARD).json()["id"]
    return sid, client.app.state.terminals.get(sid)


def _post(client, sid, token, text="Hello.\n\n```\nls\n```"):
    return client.post(f"/api/terminal/sessions/{sid}/replies",
                       headers={"x-eyeball-reply-token": token}, json={"text": text})


def test_a_reply_with_the_right_token_is_stored_and_fetchable(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        r = _post(client, sid, session.reply_token)
        assert r.status_code == 200
        rid = r.json()["id"]
        got = client.get(f"/api/terminal/sessions/{sid}/replies/{rid}", headers=DASHBOARD).json()
        assert got["id"] == rid and got["markdown"].startswith("Hello.")
        assert [s["kind"] for s in got["segments"]] == ["speak", "code"]


def test_a_wrong_or_missing_token_is_refused(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert _post(client, sid, "wrong").status_code == 403
        assert client.post(f"/api/terminal/sessions/{sid}/replies", json={"text": "x"}).status_code == 403


def test_one_sessions_token_cannot_post_to_another(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        a, sa = _session(client)
        b, _ = _session(client)
        assert _post(client, b, sa.reply_token).status_code == 403


def test_unknown_session_is_404(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        assert _post(client, "nope", "x").status_code == 404


def test_too_large_and_empty(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        assert _post(client, sid, session.reply_token, "x" * (256 * 1024 + 1)).status_code == 413
        r = _post(client, sid, session.reply_token, "   ")
        assert r.status_code == 204
        assert list(session.replies) == []


def test_a_malformed_body_is_400(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        r = client.post(f"/api/terminal/sessions/{sid}/replies",
                        headers={"x-eyeball-reply-token": session.reply_token}, json={"nope": 1})
        assert r.status_code == 400


def test_get_unknown_reply_is_404(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert client.get(f"/api/terminal/sessions/{sid}/replies/r_00000000", headers=DASHBOARD).status_code == 404


def test_get_needs_the_dashboard_header(eyeball_dir):
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, _ = _session(client)
        assert client.get(f"/api/terminal/sessions/{sid}/replies/r_00000000").status_code == 403


def test_the_handler_checks_may_hear_replies(eyeball_dir, monkeypatch):
    monkeypatch.setattr(remoteauth, "may_hear_replies", lambda role: False)
    with TestClient(_app(eyeball_dir), base_url=LOOPBACK_URL) as client:
        sid, session = _session(client)
        rid = _post(client, sid, session.reply_token).json()["id"]
        assert client.get(f"/api/terminal/sessions/{sid}/replies/{rid}", headers=DASHBOARD).status_code == 403


def test_the_registry_gets_the_live_reply_base_url(eyeball_dir):
    app = _app(eyeball_dir, live_ports=(7317, 7318))
    assert app.state.terminals.reply_base_url == "http://127.0.0.1:7317"
    assert _app(eyeball_dir).state.terminals.reply_base_url is None
```

In `tests/test_tester_access.py`, add to `TESTER_REFUSED`:

```python
    ("POST", "/api/terminal/sessions/{session_id}/replies"),
    ("GET", "/api/terminal/sessions/{session_id}/replies/{reply_id}"),
```

and add `"reply_id": "r_00000000"` to `SAMPLE`.

In `tests/test_remoteauth.py`:

```python
@pytest.mark.parametrize("role,allowed", [
    (remoteauth.OWNER, True), (remoteauth.TESTER, False), (remoteauth.PROBE, False), ("bogus", False), ("", False),
])
def test_only_the_owner_may_hear_replies(role, allowed):
    assert remoteauth.may_hear_replies(role) is allowed
```

- [ ] **Step 3: Run them and verify that they fail**

Run: `uv run pytest tests/test_terminal.py tests/test_replies_api.py tests/test_tester_access.py tests/test_remoteauth.py -v`
Expected: FAIL. `reply_base_url` is an unexpected keyword, `Session` has no attribute `reply_token`, and `may_hear_replies` is missing.

- [ ] **Step 4: Implement in `terminal.py`**

1. Add the imports `import secrets` and `from collections import deque`, plus `from . import replies as replies_mod`. Add the constant `REPLY_KEEP = 20` with a comment: "the phone app replays recent replies; older ones fall away".
2. `Session.__init__` gains a keyword `reply_token: str | None = None`. Store `self.reply_token = reply_token or secrets.token_urlsafe(32)` and `self.replies: deque[dict] = deque(maxlen=REPLY_KEEP)`.
3. `start_session(...)` gains a keyword `reply_token: str | None = None` and passes it to `Session(...)`.
4. Add the methods:

```python
    def reply_token_matches(self, supplied: bytes) -> bool:
        # Bytes on both sides: compare_digest raises on non-ASCII str, and the
        # header is attacker-controlled.
        return bool(supplied) and secrets.compare_digest(supplied, self.reply_token.encode())

    def add_reply(self, markdown: str) -> dict:
        reply = {
            "id": f"r_{secrets.token_hex(4)}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "segments": replies_mod.segments(markdown),
            "markdown": markdown,
        }
        self.replies.append(reply)
        frame = json.dumps({"reply": {"id": reply["id"]}})
        # Passive viewers only: the browser dashboard's stream stays exactly
        # what it was (same rule as the size frame).
        for client in list(self._clients):
            if client.passive:
                self._deliver(client, frame)
        return reply

    def get_reply(self, reply_id: str) -> dict | None:
        return next((r for r in self.replies if r["id"] == reply_id), None)
```

5. `Registry.__init__` gains a keyword `reply_base_url: str | None = None`, stored as `self.reply_base_url`. In `create()`, build the environment per session:

```python
        session_id = uuid.uuid4().hex[:12]
        reply_token = secrets.token_urlsafe(32)
        env = child_env()
        # What the Claude Code Stop hook (`eyeball reply`) needs to post this
        # session's finished replies back; hooks inherit Claude's environment.
        env["EYEBALL_TERMINAL_SESSION"] = session_id
        env["EYEBALL_REPLY_TOKEN"] = reply_token
        if self.reply_base_url:
            env["EYEBALL_REPLY_URL"] = f"{self.reply_base_url}/api/terminal/sessions/{session_id}/replies"
```

   Then pass `env=env, reply_token=reply_token` to `start_session`. Make sure `child_env()` itself never copies stale `EYEBALL_*` reply variables from eyeball's own environment: pop `EYEBALL_TERMINAL_SESSION`, `EYEBALL_REPLY_TOKEN` and `EYEBALL_REPLY_URL` there. A serve started from inside an eyeball terminal must not leak its parent's.

- [ ] **Step 5: Implement in `remoteauth.py`**, below `may_use_voice`:

```python
def may_hear_replies(role: str) -> bool:
    """Owner only today; widened for the dashboard "room", here and nowhere else."""
    return role == OWNER
```

- [ ] **Step 6: Implement in `api.py`**

1. Construct the registry with the URL: `terminal_mod.Registry(eyeball_dir, reply_base_url=f"http://127.0.0.1:{live_ports[0]}" if live_ports else None)`. Loopback http is served in TLS mode too.
2. Inside the `if terminal:` block, before the voice block, add:

```python
        MAX_REPLY_BYTES = 256 * 1024

        @app.post("/api/terminal/sessions/{session_id}/replies")
        async def post_reply(session_id: str, request: Request):
            # Called by the Stop hook on loopback, so no dashboard header and
            # no cookie: the per-session token is the lock. It is what keeps
            # other local programs from making the owner's phone speak.
            session = terminals.get(session_id)
            if session is None or session.exit_status is not None:
                raise NotFound(f"no terminal session {session_id!r}")
            supplied = request.headers.get("x-eyeball-reply-token", "").encode("latin-1", "replace")
            if not session.reply_token_matches(supplied):
                raise PermissionDenied("wrong reply token")
            declared = request.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_REPLY_BYTES:
                return JSONResponse(status_code=413, content={"detail": "reply too large"})
            body = bytearray()
            async for chunk in request.stream():
                body += chunk
                if len(body) > MAX_REPLY_BYTES:
                    return JSONResponse(status_code=413, content={"detail": "reply too large"})
            try:
                text = json.loads(body)["text"]
            except (ValueError, KeyError, TypeError):
                raise ValidationError('the body is {"text": "..."}') from None
            if not isinstance(text, str):
                raise ValidationError('the body is {"text": "..."}')
            if not text.strip():
                return Response(status_code=204)
            return {"id": session.add_reply(text)["id"]}

        @app.get(
            "/api/terminal/sessions/{session_id}/replies/{reply_id}",
            dependencies=[Depends(_from_the_dashboard)],
        )
        async def get_reply(session_id: str, reply_id: str, request: Request):
            if not remoteauth.may_hear_replies(remoteauth.role_of(request.scope)):
                raise PermissionDenied("replies are for the owner only")
            session = _require_session(session_id)
            reply = session.get_reply(reply_id)
            if reply is None:
                raise NotFound(f"no reply {reply_id!r}")
            return reply
```

   Import `Response` from `fastapi` (or `starlette.responses`) if it isn't already. Check whether a 256 KB+1 JSON body in the test trips the declared-length branch; either branch must return 413.

- [ ] **Step 7: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_terminal.py tests/test_replies_api.py tests/test_tester_access.py tests/test_remoteauth.py tests/test_terminal_api.py -v`, then `uv run pytest -q`.
Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add src/eyeball/terminal.py src/eyeball/remoteauth.py src/eyeball/api.py tests/test_terminal.py tests/test_replies_api.py tests/test_tester_access.py tests/test_remoteauth.py
git commit -m "feat(terminal): sessions accept Claude's replies with a per-session token and tell the phone"
```

---

### Task 3: The hook: `eyeball reply` and its installation

**Files:**
- Modify: `src/eyeball/cli.py`, `src/eyeball/install/setup.py`
- Test: `tests/test_cli_reply.py` (create), `tests/test_install.py`

**Interfaces:**
- Consumes: the POST route (Task 2) and the environment variable names.
- Produces:
  - `cli.cmd_reply(args) -> int` (always 0);
  - `cli._send_reply(stdin_text: str, env: Mapping[str, str]) -> None`;
  - `setup.REPLY_HOOK_COMMAND = "eyeball reply"`;
  - `run_init` installs the Stop hook.

- [ ] **Step 1: Write the failing tests** `tests/test_cli_reply.py`

```python
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from eyeball import cli


class _Recorder(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        _Recorder.received.append((self.path, dict(self.headers), self.rfile.read(length)))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"id": "r_1"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Recorder.received = []
    httpd = HTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()
    thread.join()


HOOK_INPUT = json.dumps({"hook_event_name": "Stop", "last_assistant_message": "All done.\n\n```\nls\n```"})


def _env(url):
    return {"EYEBALL_TERMINAL_SESSION": "abc", "EYEBALL_REPLY_URL": f"{url}/api/terminal/sessions/abc/replies",
            "EYEBALL_REPLY_TOKEN": "tok"}


def test_posts_the_reply_with_the_token(server):
    cli._send_reply(HOOK_INPUT, _env(server))
    (path, headers, body), = _Recorder.received
    assert path == "/api/terminal/sessions/abc/replies"
    assert headers["x-eyeball-reply-token"] == "tok"
    assert json.loads(body) == {"text": "All done.\n\n```\nls\n```"}


@pytest.mark.parametrize("drop", ["EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_URL", "EYEBALL_REPLY_TOKEN"])
def test_does_nothing_outside_an_eyeball_terminal(server, drop):
    env = _env(server)
    del env[drop]
    cli._send_reply(HOOK_INPUT, env)
    assert _Recorder.received == []


@pytest.mark.parametrize("stdin", ["", "not json", "[]", json.dumps({"last_assistant_message": ""}),
                                   json.dumps({"last_assistant_message": 5})])
def test_nothing_to_send_is_quiet(server, stdin):
    cli._send_reply(stdin, _env(server))  # must not raise for empty/absent text
    assert _Recorder.received == []


def test_the_command_always_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(HOOK_INPUT))
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv("EYEBALL_REPLY_URL", "http://127.0.0.1:9/nothing-listens-here")
    assert cli.main(["reply"]) == 0


def test_bad_stdin_still_exits_zero(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{{{"))
    assert cli.main(["reply"]) == 0
```

Note: for invalid JSON `_send_reply` may raise; `cmd_reply` swallows everything. The parametrized "nothing to send" test passes the strings that are valid JSON but empty or of the wrong type, plus `""` and `"not json"`. If `_send_reply` raises on `"not json"`, wrap it the same way in the test (`with contextlib.suppress(Exception)`) or make `_send_reply` return quietly on a `ValueError`. Prefer the latter: `_send_reply` is quiet on anything that isn't a sendable reply.

Append to `tests/test_install.py` (reuse that file's existing helpers for reading `.claude/settings.json`; follow the style of `test_init_installs_the_session_start_hook`):

```python
def _stop_hooks(tmp_path):
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    return [h for entry in data["hooks"].get("Stop", []) for h in entry.get("hooks", [])]


def test_init_installs_the_async_stop_reply_hook(tmp_path):
    setup.run_init(tmp_path)
    assert {"type": "command", "command": "eyeball reply", "async": True} in _stop_hooks(tmp_path)


def test_init_does_not_duplicate_the_stop_hook(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_init(tmp_path)
    assert len([h for h in _stop_hooks(tmp_path) if h.get("command") == "eyeball reply"]) == 1
    assert any("Stop" in a and "already present" in a for a in actions)


def test_init_keeps_existing_stop_hooks(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}]}}))
    setup.run_init(tmp_path)
    commands = [h["command"] for h in _stop_hooks(tmp_path)]
    assert "notify-send done" in commands and "eyeball reply" in commands
```

(Use the imports `json` and `setup` that `tests/test_install.py` already has; add them if they're missing. If `run_init` needs more scaffolding in `tmp_path`, as the existing hook tests do, copy that setup.)

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_cli_reply.py tests/test_install.py -v`
Expected: FAIL with `AttributeError: module 'eyeball.cli' has no attribute '_send_reply'`, and a missing Stop hook.

- [ ] **Step 3: Implement `eyeball reply`** in `cli.py`

1. Add the imports `json` and `urllib.request` at the top (`os` is already imported).
2. Add the parser after `digest`:

```python
    sub.add_parser(
        "reply",
        help="send Claude's finished reply to eyeball (run by the Claude Code Stop hook)",
        description=(
            "Reads a Claude Code Stop hook's JSON on stdin and posts its "
            "last_assistant_message to the eyeball terminal session it ran in, "
            "so the phone app can read it aloud. Does nothing outside an "
            "eyeball terminal. Always exits 0."
        ),
        formatter_class=_RAW,
    )
```

3. Add the functions:

```python
def _send_reply(stdin_text: str, env) -> None:
    """Post a Stop hook's reply to its eyeball session; quiet when there is nothing to do."""
    url = env.get("EYEBALL_REPLY_URL")
    token = env.get("EYEBALL_REPLY_TOKEN")
    if not (env.get("EYEBALL_TERMINAL_SESSION") and url and token):
        return  # Claude is not running inside an eyeball terminal
    try:
        payload = json.loads(stdin_text)
    except ValueError:
        return
    text = payload.get("last_assistant_message") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        return
    request = urllib.request.Request(
        url,
        data=json.dumps({"text": text}).encode(),
        method="POST",
        headers={"content-type": "application/json", "x-eyeball-reply-token": token},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        response.read()


def cmd_reply(_: argparse.Namespace) -> int:
    """Run by the Stop hook. Never fails: on a Stop hook, exit 2 would send
    Claude back to work, and any other failure would only print a notice
    into the transcript. A reply that cannot be delivered is simply not
    spoken."""
    try:
        _send_reply(sys.stdin.read(), os.environ)
    except Exception:
        pass
    return 0
```

4. Register it in `main`'s handlers: `"reply": cmd_reply,`.

- [ ] **Step 4: Implement the hook installation** in `install/setup.py`

1. Add the constant `REPLY_HOOK_COMMAND = "eyeball reply"`.
2. Factor the body of `_install_hook` into a generic helper and call it twice, keeping every existing message string byte-identical for SessionStart (the existing tests assert them):

```python
def _install_hook_entry(
    root: Path, actions: list[str], event: str, command: str, hook: dict, label: str, missing_note: str,
) -> None:
    ...  # the current _install_hook body, with "SessionStart" → event,
         # HOOK_COMMAND → command, the appended dict → {"hooks": [hook]},
         # "added the SessionStart digest hook" → f"added the {label}",
         # "SessionStart hook already present" → f"{event} hook already present",
         # and the Unreadable note → missing_note


def _install_hook(root: Path, actions: list[str]) -> None:
    _install_hook_entry(
        root, actions, "SessionStart", HOOK_COMMAND,
        {"type": "command", "command": HOOK_COMMAND, "timeout": HOOK_TIMEOUT},
        "SessionStart digest hook",
        "the SessionStart digest hook is NOT installed, so new agent sessions will not be told what is outstanding.",
    )


def _install_reply_hook(root: Path, actions: list[str]) -> None:
    _install_hook_entry(
        root, actions, "Stop", REPLY_HOOK_COMMAND,
        # async: Claude never waits for it; `eyeball reply` always exits 0.
        {"type": "command", "command": REPLY_HOOK_COMMAND, "async": True},
        "Stop reply hook (the phone app reads Claude's replies aloud)",
        "the Stop reply hook is NOT installed, so the phone app cannot read Claude's replies aloud.",
    )
```

3. In `run_init`, call `_install_reply_hook(root, actions)` right after `_install_hook(root, actions)`.

- [ ] **Step 5: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_cli_reply.py tests/test_install.py tests/test_cli.py -v`, then `uv run pytest -q`.
Expected: all PASS, including every existing install test (the SessionStart messages are unchanged).

- [ ] **Step 6: Commit**

```bash
git add src/eyeball/cli.py src/eyeball/install/setup.py tests/test_cli_reply.py tests/test_install.py
git commit -m "feat(cli): eyeball reply posts Claude's finished reply; init installs it as an async Stop hook"
```

---

### Task 4: App logic: reply notice, fetch, player

**Files:**
- Modify: `mobile/src/api.ts`, `mobile/src/terminalStream.ts`
- Create: `mobile/src/replyPlayer.ts`, `mobile/src/replyPlayer.test.ts`
- Test: `mobile/src/api.test.ts`, `mobile/src/terminalStream.test.ts`

**Interfaces:**
- Produces:
  - `api.ts`: `type ReplySegment`, `interface Reply { id; created_at; segments: ReplySegment[]; markdown }`, `fetchReply(conn, sessionId, replyId): Promise<Reply>`.
  - `TerminalStream.setReplyListener(fn: ((id: string) => void) | null): void`.
  - `replyPlayer.ts`:
    - `PlayerState`, `PlayerEvent`, `initialPlayer`, `playerReducer(state, event)`;
    - `utteranceFor(segment): string`;
    - `CUE_PAUSE_MS = 600`;
    - `isBlock(segment): boolean`.

- [ ] **Step 1: Write the failing tests**

`mobile/src/replyPlayer.test.ts`:

```ts
import { CUE_PAUSE_MS, initialPlayer, playerReducer, utteranceFor, type PlayerState } from './replyPlayer';
import type { Reply } from './api';

const reply = (id: string, kinds: ('speak' | 'code' | 'table')[]): Reply => ({
  id, created_at: '', markdown: '',
  segments: kinds.map((k, i) => (k === 'speak' ? { kind: 'speak', text: `s${i}` }
    : k === 'code' ? { kind: 'code', n: i, lang: '', text: `c${i}` } : { kind: 'table', n: i, text: `t${i}` })),
});
const run = (s: PlayerState, ...events: Parameters<typeof playerReducer>[1][]) => events.reduce(playerReducer, s);
const IDLE = expect.objectContaining({ phase: 'idle', reply: null, index: 0, queue: [] });

describe('playerReducer', () => {
  it('autoplays a reply: speak, cue, wait, continue, speak, done', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'code', 'speak']), autoplay: true });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'speaking', index: 1 });   // the cue for code block
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'waiting', index: 1 });
    s = run(s, { type: 'continue' });
    expect(s).toMatchObject({ phase: 'speaking', index: 2 });
    s = run(s, { type: 'utteranceDone' });
    expect(s).toEqual(IDLE);
  });

  it('holds a reply as ready when the speaker is off, then plays on tap', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: false });
    expect(s).toMatchObject({ phase: 'ready', index: 0 });
    s = run(s, { type: 'play' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
  });

  it('a reply that is only a code block stops at it and finishes after continue', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    s = run(s, { type: 'utteranceDone' }, { type: 'continue' });
    expect(s).toEqual(IDLE);
  });

  it('an empty reply finishes at once', () => {
    expect(run(initialPlayer, { type: 'arrived', reply: reply('a', []), autoplay: true })).toEqual(IDLE);
  });

  it('queues a second reply and plays it after the first', () => {
    let s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true });
    expect(s.reply?.id).toBe('a');
    expect(s.queue.map((q) => q.reply.id)).toEqual(['b']);
    s = run(s, { type: 'utteranceDone' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    expect(s.reply?.id).toBe('b');
  });

  it('skip moves on, replay restarts, close and background end the reply', () => {
    let s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak', 'speak', 'speak']), autoplay: true });
    s = run(s, { type: 'skip' });
    expect(s.index).toBe(1);
    s = run(s, { type: 'replay' });
    expect(s).toMatchObject({ phase: 'speaking', index: 0 });
    expect(run(s, { type: 'close' })).toEqual(IDLE);
    expect(run(s, { type: 'background' })).toEqual(IDLE);
  });

  it('close plays the next queued reply', () => {
    const s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: false },
      { type: 'close' });
    expect(s).toMatchObject({ phase: 'ready' });
    expect(s.reply?.id).toBe('b');
  });

  it('background drops the queue too: nothing speaks when the app comes back', () => {
    const s = run(initialPlayer,
      { type: 'arrived', reply: reply('a', ['speak']), autoplay: true },
      { type: 'arrived', reply: reply('b', ['speak']), autoplay: true },
      { type: 'background' });
    expect(s).toEqual(IDLE);
  });

  it('replay at the first segment bumps the turn so speech restarts; a queued arrival does not', () => {
    const s = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: true });
    expect(run(s, { type: 'replay' }).turn).toBe(s.turn + 1);
    expect(run(s, { type: 'arrived', reply: reply('b', ['speak']), autoplay: true }).turn).toBe(s.turn);
  });

  it('ignores continue while speaking and utteranceDone while waiting', () => {
    const speaking = run(initialPlayer, { type: 'arrived', reply: reply('a', ['speak']), autoplay: true });
    expect(playerReducer(speaking, { type: 'continue' })).toBe(speaking);
    const waiting = run(initialPlayer, { type: 'arrived', reply: reply('a', ['code']), autoplay: true }, { type: 'utteranceDone' });
    expect(playerReducer(waiting, { type: 'utteranceDone' })).toBe(waiting);
  });
});

describe('utteranceFor', () => {
  it('speaks prose, and a cue for blocks', () => {
    expect(utteranceFor({ kind: 'speak', text: 'Hi.' })).toBe('Hi.');
    expect(utteranceFor({ kind: 'code', n: 2, lang: 'py', text: 'x' })).toBe('See code block 2');
    expect(utteranceFor({ kind: 'table', n: 1, text: 'x' })).toBe('See table 1');
    expect(CUE_PAUSE_MS).toBe(600);
  });
});
```

Append to `mobile/src/terminalStream.test.ts`:

```ts
describe('reply notices', () => {
  it('hands reply ids to the listener and keeps them out of the view data', () => {
    const s = new TerminalStream();
    const seen: string[] = [];
    s.setReplyListener((id) => seen.push(id));
    s.pushText(JSON.stringify({ reply: { id: 'r_12345678' } }));
    s.pushText(JSON.stringify({ reply: { id: 5 } }));
    expect(seen).toEqual(['r_12345678']);
    expect(s.take().data).toBe('');
  });
  it('drops notices when no one listens', () => {
    const s = new TerminalStream();
    expect(() => s.pushText(JSON.stringify({ reply: { id: 'r_1' } }))).not.toThrow();
  });
});
```

Append to `mobile/src/api.test.ts` (add `fetchReply` to the import):

```ts
describe('fetchReply', () => {
  it('GETs the reply with the cookie and dashboard header', async () => {
    const body = { id: 'r_1', created_at: '', markdown: 'x', segments: [{ kind: 'speak', text: 'x' }] };
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(body)));
    await expect(fetchReply(conn, 'abc', 'r_1')).resolves.toEqual(body);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions/abc/replies/r_1');
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });
});
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `cd mobile && npx jest src/replyPlayer.test.ts src/terminalStream.test.ts src/api.test.ts`
Expected: FAIL. The module `./replyPlayer` is missing, `setReplyListener` is not a function, and `fetchReply` is not exported.

- [ ] **Step 3: Implement**

`api.ts`:

```ts
export type ReplySegment =
  | { kind: 'speak'; text: string }
  | { kind: 'code'; n: number; lang: string; text: string }
  | { kind: 'table'; n: number; text: string };

export interface Reply {
  id: string;
  created_at: string;
  segments: ReplySegment[];
  markdown: string;
}

export async function fetchReply(conn: Connection, sessionId: string, replyId: string): Promise<Reply> {
  const res = await send(
    conn,
    `/api/terminal/sessions/${encodeURIComponent(sessionId)}/replies/${encodeURIComponent(replyId)}`,
    { headers: apiHeaders(conn, false) },
  );
  return parse<Reply>(res);
}
```

`terminalStream.ts`:
- add the private field `private onReply: ((id: string) => void) | null = null;`;
- add the method `setReplyListener(fn: ((id: string) => void) | null): void { this.onReply = fn; }`;
- in `pushText`, after parsing, before the size/exit checks, add:

```ts
    const notice = (frame as { reply?: { id?: unknown } })?.reply;
    if (notice && typeof notice.id === 'string') {
      this.onReply?.(notice.id);
      return;
    }
```

`replyPlayer.ts`:

```ts
import type { Reply, ReplySegment } from './api';

export const CUE_PAUSE_MS = 600;

export type Phase = 'idle' | 'ready' | 'speaking' | 'waiting';

export interface PlayerState {
  phase: Phase;
  reply: Reply | null;
  index: number;
  queue: { reply: Reply; autoplay: boolean }[];
  /** Bumped every time an utterance should (re)start — the sheet's speech
   * effect keys on it, so Replay at index 0 restarts and a queued arrival
   * mid-sentence does not. Never reset: it only grows. */
  turn: number;
}

export type PlayerEvent =
  | { type: 'arrived'; reply: Reply; autoplay: boolean }
  | { type: 'play' }
  | { type: 'utteranceDone' }
  | { type: 'continue' }
  | { type: 'skip' }
  | { type: 'replay' }
  | { type: 'close' }
  | { type: 'background' };

export const initialPlayer: PlayerState = { phase: 'idle', reply: null, index: 0, queue: [], turn: 0 };

export const isBlock = (s: ReplySegment) => s.kind !== 'speak';

export function utteranceFor(s: ReplySegment): string {
  if (s.kind === 'speak') return s.text;
  return s.kind === 'code' ? `See code block ${s.n}` : `See table ${s.n}`;
}

function begin(reply: Reply, autoplay: boolean, queue: PlayerState['queue'], turn: number): PlayerState {
  if (reply.segments.length === 0) return next({ ...initialPlayer, queue, turn });
  return { phase: autoplay ? 'speaking' : 'ready', reply, index: 0, queue, turn: turn + 1 };
}

/** The current reply is over: play the next queued one, or go idle. */
function next(state: PlayerState): PlayerState {
  const [head, ...rest] = state.queue;
  return head ? begin(head.reply, head.autoplay, rest, state.turn) : { ...initialPlayer, turn: state.turn };
}

function advance(state: PlayerState): PlayerState {
  const index = state.index + 1;
  if (!state.reply || index >= state.reply.segments.length) return next(state);
  return { ...state, phase: 'speaking', index, turn: state.turn + 1 };
}

/** A reply's whole playback as data; the sheet only performs speech and timers. */
export function playerReducer(state: PlayerState, event: PlayerEvent): PlayerState {
  switch (event.type) {
    case 'arrived':
      if (state.phase === 'idle') return begin(event.reply, event.autoplay, state.queue, state.turn);
      return { ...state, queue: [...state.queue, { reply: event.reply, autoplay: event.autoplay }] };
    case 'play':
      return state.phase === 'ready' ? { ...state, phase: 'speaking', index: 0, turn: state.turn + 1 } : state;
    case 'utteranceDone': {
      if (state.phase !== 'speaking' || !state.reply) return state;
      const seg = state.reply.segments[state.index];
      return isBlock(seg) ? { ...state, phase: 'waiting' } : advance(state);
    }
    case 'continue':
      return state.phase === 'waiting' ? advance(state) : state;
    case 'skip':
      return state.phase === 'speaking' || state.phase === 'waiting' ? advance(state) : state;
    case 'replay':
      return state.reply ? { ...state, phase: 'speaking', index: 0, turn: state.turn + 1 } : state;
    case 'close':
      return state.reply ? next(state) : state;
    case 'background':
      // Leaving the app drops everything queued: nothing should start
      // talking the moment the owner comes back.
      return { ...initialPlayer, turn: state.turn };
  }
}
```

- [ ] **Step 4: Run the tests, types**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add mobile/src/api.ts mobile/src/api.test.ts mobile/src/terminalStream.ts mobile/src/terminalStream.test.ts mobile/src/replyPlayer.ts mobile/src/replyPlayer.test.ts
git commit -m "feat(mobile): reply notices, fetch and a pure segment player"
```

---

### Task 5: App UI: speaker toggle, reply sheet, speech

**Files:**
- Modify: `mobile/package.json` (via `npx expo install expo-speech expo-clipboard`), `mobile/app/terminal.tsx`
- Create: `mobile/src/speakerPref.ts`, `mobile/src/speakerPref.test.ts`, `mobile/src/ReplySheet.tsx`

**Interfaces:**
- Consumes:
  - `fetchReply`, `Reply`, `ReplySegment` (Task 4);
  - `TerminalStream.setReplyListener` (Task 4);
  - `playerReducer`, `initialPlayer`, `utteranceFor`, `isBlock`, `CUE_PAUSE_MS` (Task 4);
  - `pickKey(conn)` from `src/roles.ts`, which already keys per-connection preferences.
- Produces:
  - `loadSpeaker(conn): Promise<boolean>` (default `true`), `saveSpeaker(conn, on): Promise<void>`;
  - `<ReplySheet conn sessionId stream speakerOn />`.

- [ ] **Step 1: Install**

Run: `cd mobile && npx expo install expo-speech expo-clipboard`. Then `npx -y expo-doctor` must report no missing peer dependency. Check the SDK 57 APIs against the docs (https://docs.expo.dev/versions/v57.0.0/sdk/speech/ and …/clipboard/):
- `Speech.speak(text, { onDone, onStopped, onError })`;
- `Speech.stop()`;
- `Clipboard.setStringAsync(text)`;
- on a physical iOS device, `expo-speech` is silent in silent mode, so before speaking call `setAudioModeAsync({ playsInSilentMode: true, allowsRecording: false })` from `expo-audio`, guarded with `.catch`.

- [ ] **Step 2: Write the failing test** `mobile/src/speakerPref.test.ts`

```ts
import * as SecureStore from 'expo-secure-store';
import { loadSpeaker, saveSpeaker } from './speakerPref';

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    getItemAsync: jest.fn(async (k: string) => store[k] ?? null),
    setItemAsync: jest.fn(async (k: string, v: string) => { store[k] = v; }),
  };
});

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };

describe('speaker preference', () => {
  it('defaults to on and remembers off', async () => {
    expect(await loadSpeaker(conn)).toBe(true);
    await saveSpeaker(conn, false);
    expect(await loadSpeaker(conn)).toBe(false);
  });
  it('treats unreadable storage as on', async () => {
    (SecureStore.getItemAsync as jest.Mock).mockRejectedValueOnce(new Error('locked'));
    expect(await loadSpeaker({ ...conn, port: 1 })).toBe(true);
  });
});
```

(If the existing tests mock `expo-secure-store` globally, as in jest setup, follow that pattern instead of `jest.mock` here.)

- [ ] **Step 3: Run it and verify that it fails**

Run: `cd mobile && npx jest src/speakerPref.test.ts`
Expected: FAIL, because `./speakerPref` cannot be found.

- [ ] **Step 4: Implement `speakerPref.ts`**

```ts
import * as SecureStore from 'expo-secure-store';
import { pickKey } from './roles';
import type { Connection } from './types';

const key = (conn: Connection) => `${pickKey(conn)}.speaker`;

/** Whether replies play by themselves; on unless the owner turned it off. */
export async function loadSpeaker(conn: Connection): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(key(conn))) !== 'off';
  } catch {
    return true;
  }
}

export async function saveSpeaker(conn: Connection, on: boolean): Promise<void> {
  try {
    await SecureStore.setItemAsync(key(conn), on ? 'on' : 'off');
  } catch {
    // Not remembered; the toggle still works for this visit.
  }
}
```

Check that `pickKey` keys per connection, as the role pick does. If its keys contain characters SecureStore rejects, reuse whatever transformation `rolePick.ts` relies on.

- [ ] **Step 5: Implement `ReplySheet.tsx`**

```tsx
import * as Clipboard from 'expo-clipboard';
import { setAudioModeAsync } from 'expo-audio';
import * as Speech from 'expo-speech';
import { useEffect, useReducer, useRef } from 'react';
import { AppState, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { fetchReply } from './api';
import { CUE_PAUSE_MS, initialPlayer, isBlock, playerReducer, utteranceFor } from './replyPlayer';
import type { TerminalStream } from './terminalStream';
import { useColors } from './theme';
import type { Connection } from './types';

/** Reads Claude's finished replies aloud for the session on screen, stopping
 * at each code block or table until Continue. Speech never outlives the
 * screen or the foreground. */
export function ReplySheet({ conn, sessionId, stream, speakerOn }: {
  conn: Connection; sessionId: string; stream: TerminalStream; speakerOn: boolean;
}) {
  const colors = useColors();
  const [state, dispatch] = useReducer(playerReducer, initialPlayer);
  const speaker = useRef(speakerOn);
  speaker.current = speakerOn;

  useEffect(() => {
    stream.setReplyListener((id) => {
      fetchReply(conn, sessionId, id)
        .then((reply) => dispatch({ type: 'arrived', reply, autoplay: speaker.current }))
        .catch(() => {});
    });
    return () => stream.setReplyListener(null);
  }, [conn, sessionId, stream]);

  // Speak whatever segment the state machine says is current.
  const seg = state.reply && state.phase === 'speaking' ? state.reply.segments[state.index] : null;
  useEffect(() => {
    if (!seg) return;
    let cancelled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const block = isBlock(seg);
    const say = () => {
      setAudioModeAsync({ playsInSilentMode: true, allowsRecording: false }).catch(() => {});
      Speech.speak(utteranceFor(seg), {
        onDone: () => {
          if (cancelled) return;
          if (block) timers.push(setTimeout(() => !cancelled && dispatch({ type: 'utteranceDone' }), CUE_PAUSE_MS));
          else dispatch({ type: 'utteranceDone' });
        },
        onError: () => !cancelled && dispatch({ type: 'utteranceDone' }),
      });
    };
    if (block) timers.push(setTimeout(say, CUE_PAUSE_MS));
    else say();
    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
      Speech.stop().catch(() => {});
    };
  }, [state.turn]); // eslint-disable-line react-hooks/exhaustive-deps -- `turn` is the restart signal

  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background') {
        Speech.stop().catch(() => {});
        dispatch({ type: 'background' });
      }
    });
    return () => {
      sub.remove();
      Speech.stop().catch(() => {});
    };
  }, []);

  if (state.phase === 'idle' || !state.reply) return null;
  if (state.phase === 'ready') {
    return (
      <Pressable onPress={() => dispatch({ type: 'play' })} accessibilityRole="button"
        style={[styles.chip, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.text }}>reply ready ▶</Text>
      </Pressable>
    );
  }
  const current = state.reply.segments[state.index];
  return (
    <View style={[styles.sheet, { backgroundColor: colors.page, borderColor: colors.border }]}>
      {isBlock(current) ? (
        <>
          <Text style={[styles.label, { color: colors.muted }]}>{utteranceFor(current)}</Text>
          <ScrollView style={[styles.block, { backgroundColor: colors.card }]} horizontal={false}>
            <Text selectable style={[styles.code, { color: colors.text }]}>{current.text}</Text>
          </ScrollView>
          <View style={styles.row}>
            <Pressable onPress={() => Clipboard.setStringAsync(current.text).catch(() => {})} style={styles.button}>
              <Text style={{ color: colors.text }}>Copy</Text>
            </Pressable>
            <Pressable onPress={() => dispatch({ type: 'continue' })} disabled={state.phase !== 'waiting'} style={styles.button}>
              <Text style={{ color: state.phase === 'waiting' ? colors.text : colors.muted }}>Continue</Text>
            </Pressable>
          </View>
        </>
      ) : (
        <Text style={[styles.prose, { color: colors.text }]} numberOfLines={6}>{current.text}</Text>
      )}
      <View style={styles.row}>
        <Pressable onPress={() => dispatch({ type: 'replay' })} style={styles.button}><Text style={{ color: colors.muted }}>Replay</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'skip' })} style={styles.button}><Text style={{ color: colors.muted }}>Skip</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}><Text style={{ color: colors.muted }}>Close</Text></Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '55%', borderTopWidth: 1, padding: 12, gap: 8 },
  chip: { position: 'absolute', right: 12, bottom: 84, borderWidth: 1, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 8 },
  label: { fontSize: 13 },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: 'Menlo', fontSize: 12 },
  prose: { fontSize: 15, lineHeight: 21 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
```

Two conditions must hold, and are worth a second look:
- the speech effect re-runs exactly when `state.turn` changes (and only speaks while `phase === 'speaking'`);
- its cleanup stops speech, so Skip, Replay, Close and background all silence the current utterance.

`Menlo` exists on iOS. On Android use `Platform.select({ ios: 'Menlo', default: 'monospace' })`.

- [ ] **Step 6: Wire it into `app/terminal.tsx`**
- In `TerminalScreen`:
  - keep `const [speakerOn, setSpeakerOn] = useState(true);`, loaded with `loadSpeaker(conn)` in an effect;
  - show a header toggle through `<Stack.Screen options={{ title: 'Terminal', headerRight: () => (<Pressable onPress={...} accessibilityLabel={speakerOn ? 'Mute replies' : 'Read replies aloud'} hitSlop={12}><Text style={{ fontSize: 20, color: colors.text }}>{speakerOn ? '🔈' : '🔇'}</Text></Pressable>) }} />`;
  - toggling calls `saveSpeaker(conn, next)`;
  - pass `speakerOn` to `SessionView`.
- In `SessionView`, render `<ReplySheet conn={conn} sessionId={sessionId} stream={stream} speakerOn={speakerOn} />` after `VoiceMic`, inside the same container, so the sheet overlays the bottom of the view.

- [ ] **Step 7: Run the tests, types, bundle, doctor**

Run, from `mobile/`:

```bash
npx jest && npx tsc --noEmit
npx expo export --platform android --output-dir /tmp/eyeball-export && npx expo export --platform ios --output-dir /tmp/eyeball-export
npx -y expo-doctor
```

Expected: all PASS; both exports print "Bundled" with no error; doctor reports no issues.

- [ ] **Step 8: Commit**

```bash
git add mobile/package.json mobile/package-lock.json mobile/app.json mobile/src/speakerPref.ts mobile/src/speakerPref.test.ts mobile/src/ReplySheet.tsx mobile/app/terminal.tsx
git commit -m "feat(mobile): read Claude's replies aloud with code-block stops and a speaker toggle"
```

(Include `app.json` only if `npx expo install` changed it.)

---

### Task 6: Docs and full verification

**Files:**
- Modify: `README.md` ("## Mobile app" → "Terminal and voice"), `docs/superpowers/specs/2026-10-14-spoken-replies-design.md` (status line)

- [ ] **Step 1: README.** Add a "Spoken replies" paragraph covering:
  - `eyeball init` adds an async Stop hook (`eyeball reply`), so existing repos rerun `eyeball init`. It does nothing for Claude outside an eyeball terminal.
  - On the app's Terminal screen, the 🔈 toggle reads Claude's replies aloud. Code blocks and tables stop with "See code block N" and Continue, and Copy copies the block. With 🔇 a "reply ready ▶" chip appears instead.
  - It is owner only. Replies stay in memory, the last 20 per session.
  - It needs a new app build (`expo-speech`, `expo-clipboard`). On iPhone, replies play even in silent mode.
- [ ] **Step 2:** Change the spec `Status:` line to `implemented`.
- [ ] **Step 3: Full verification**

Run: `uv run pytest -q && (cd web && npm test && npx tsc -b && npm run lint) && (cd mobile && npx jest && npx tsc --noEmit && npx -y expo-doctor)`
Expected: all PASS.

- [ ] **Step 4: Commit**

```bash
git add README.md docs/superpowers/specs/2026-10-14-spoken-replies-design.md
git commit -m "docs: spoken replies"
```

(The controller files the eyeball tasks after the final review. EAS build: on the owner's go.)
