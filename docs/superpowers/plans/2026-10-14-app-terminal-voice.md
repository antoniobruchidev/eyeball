# Terminal View and Voice in the Mobile App — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The owner sees a live, read-only view of an eyeball terminal session running Claude in the Expo app, and talks to it through a mic button there.

**Architecture:**
- **Server.**
  - Each terminal session reports which known agent runs inside it, detected by exact process name.
  - The terminal websocket gains a passive mode: no size vote, input ignored, and a `size` frame telling the viewer the PTY's real size.
  - Who may use voice becomes one check, `remoteauth.may_use_voice`.
- **App.**
  - It polls the session list and shows a Terminal entry when a Claude session exists.
  - It opens the websocket natively (React Native's WebSocket can send the token cookie) and buffers output.
  - An Expo DOM component running xterm.js pulls that buffer every 50 ms.
  - A mic button records with `expo-audio` and posts to the existing voice endpoint.

**Tech Stack:** Python/FastAPI (`src/eyeball`), Expo SDK 57 / React Native 0.86 / expo-router (`mobile/`), `expo-audio`, `react-native-webview` (which Expo DOM components run on), `@xterm/xterm`, jest (jest-expo), pytest.

**Spec:** `docs/superpowers/specs/2026-10-14-app-terminal-voice-design.md` (builds on `2026-10-14-voice-input-design.md`).

## Global Constraints

- Owner token only. Tester and probe never get the Terminal entry, the sessions list, the websocket or the mic. The server already refuses them on every terminal route; nothing here may loosen that.
- `KNOWN_AGENTS = {"claude": "Claude"}`, matched on the exact `/proc/<pid>/comm`, never on the command line.
- Detection covers eyeball's own terminal sessions only: the members of each registry session's Linux session.
- The phone is a passive viewer: it never votes on the PTY size, and its input and resize frames are ignored by the server. The query parameter is `passive=1`.
- The size frame is the text frame `{"size": {"cols": C, "rows": R}}`, sent to passive viewers only, on attach (after the replay) and whenever the PTY size changes.
- Voice in the app uses the existing endpoint `POST /api/terminal/sessions/{id}/voice` (raw body; the 10 MB / 5-minute limits; a 409 carries `text`). The upload timeout is 200 000 ms: the server's worst case is a 120 s model load plus a 60 s transcription.
- The browser dashboard is unchanged: its mic, its terminal, and its stream (interactive viewers never get `size` frames).
- Native modules are installed with `npx expo install`, from `mobile/`. Never run `npx expo lint` (it bootstraps an ESLint setup and edits `package.json`).
- Commands:
  - Python: `uv run pytest`
  - mobile: `cd mobile && npx jest && npx tsc --noEmit`
- Shipping needs one EAS build (native modules). That is the owner's step, not an agent's.

## Review Focus

1. **Output arrives faster than the web view pulls** (a Claude repaint burst, or a large replay). The native buffer must stay bounded: past 1 MiB, drop it and resync by reattaching, so the view shows the replay rather than a gap or a crash. Test in Task 5.
2. **The session ends while it's being viewed.** The view says "session ended" and does not reconnect in a loop. Test in Task 5 (`afterClose`).
3. **A 1008 close** (a ticket refused, or not allowed) must stop with an error, not retry forever. A 1013 (evicted slow viewer) or 1006 (network drop) must reconnect with a new ticket. Test in Task 5.
4. **Mixed viewers.** A passive viewer attached alone, then an interactive one attaches: the PTY takes the interactive size, and the passive viewer receives a `size` frame for it. Test in Task 2.
5. **The app goes to the background, or the screen unmounts, while recording.** The recording is stopped and discarded, never uploaded, and the mic released. Test in Task 7 (reducer `background` / `unmount`).

---

## File Structure

| File | Responsibility |
|---|---|
| `src/eyeball/terminal.py` (modify) | `KNOWN_AGENTS`, `process_name`, `session_agent`, `agent` in `Registry.list`; passive `Client`, size tracking, size frames |
| `src/eyeball/api.py` (modify) | `passive` on the websocket route; `str` frames in the pump; `may_use_voice` in the voice route and `/api/config` |
| `src/eyeball/remoteauth.py` (modify) | `may_use_voice(role)` |
| `mobile/src/api.ts` (modify) | `listTerminalSessions`, `terminalTicket`, `terminalSocketUrl`, `sendVoiceClip`, `terminalFlagsOf`, a per-call timeout on `send` |
| `mobile/src/terminalSessions.ts` (create) | Pure helpers: `agentSessions`, `showTerminalEntry`, `tabLabel` |
| `mobile/src/QueueContext.tsx` (modify) | Config flags, agent-session polling |
| `mobile/app/queue.tsx`, `mobile/app/_layout.tsx` (modify) | Terminal header button, route |
| `mobile/src/base64.ts` (create) | Bytes ↔ base64 (the bridge to the web view is strings only) |
| `mobile/src/terminalStream.ts` (create) | Bounded output buffer, size and exit tracking, `take()`, `afterClose()` |
| `mobile/src/useTerminalSocket.ts` (create) | Native websocket with the cookie header, reconnect policy |
| `mobile/src/TerminalView.tsx` (create, `'use dom'`) | xterm.js in the web view, pull loop, fit-to-width, pinch zoom |
| `mobile/src/pinch.ts` (create) | Pure pinch → font size math |
| `mobile/app/terminal.tsx` (create) | Terminal screen: tabs, view, status, mic |
| `mobile/src/voiceState.ts` (create) | Pure mic state reducer |
| `mobile/src/VoiceMic.tsx` (create) | `expo-audio` recorder plus upload |
| `mobile/app.json`, `mobile/package.json` (modify) | `expo-audio` plugin and deps |
| `README.md`, spec status | Docs |

---

### Task 1: Agent detection

**Files:**
- Modify: `src/eyeball/terminal.py` (module level, near `session_members`; `Registry.list`)
- Test: `tests/test_terminal.py`, `tests/test_terminal_api.py`

**Interfaces:**
- Produces:
  - `terminal.KNOWN_AGENTS: dict[str, str]`
  - `terminal.process_name(pid: int) -> str | None`
  - `terminal.session_agent(session: Session) -> str | None`
  - `Registry.list()` entries gain `"agent": str | None`, so `GET /api/terminal/sessions` carries it.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_terminal.py`; it already has `run`, `_registry`, `pytest`, `asyncio`, `terminal`; add `import shutil` at the top)

```python
async def _agent_after(registry, session, until, timeout: float = 5.0):
    """Poll `session_agent` until `until(agent)` holds; return the agent."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        agent = terminal.session_agent(session)
        if until(agent) or loop.time() > deadline:
            return agent
        await asyncio.sleep(0.05)


def _named_sleep(tmp_path, name: str) -> str:
    """A `sleep` reachable under another name, so the child's comm is `name`.

    A symlink, not a copy: comm is taken from the name passed to execve,
    and a symlink keeps working on a noexec tmp mount.
    """
    link = tmp_path / name
    link.symlink_to(shutil.which("sleep"))
    return str(link)


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_session_running_claude_reports_it(tmp_path):
    async def go():
        claude = _named_sleep(tmp_path, "claude")
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", f"{claude} 30"])
        try:
            session = registry.create()
            agent = await _agent_after(registry, session, lambda a: a == "claude")
            assert agent == "claude"
            assert registry.list()[0]["agent"] == "claude"
        finally:
            await registry.close_all()

    run(go())


@pytest.mark.skipif(not terminal._HAS_PROC, reason="needs /proc")
def test_a_command_line_that_only_mentions_claude_is_not_an_agent(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "sleep 30 # claude"])
        try:
            session = registry.create()
            # Wait until sleep is really running, then the answer is settled.
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5
            while "sleep" not in {terminal.process_name(p) for p in terminal.session_members(session.pid)}:
                assert loop.time() < deadline, "sleep never started"
                await asyncio.sleep(0.05)
            assert terminal.session_agent(session) is None
            assert registry.list()[0]["agent"] is None
        finally:
            await registry.close_all()

    run(go())


def test_an_exited_session_has_no_agent(tmp_path):
    async def go():
        registry = _registry(tmp_path, argv=["/bin/sh", "-c", "exit 0"])
        try:
            session = registry.create()
            await asyncio.wait_for(session.exited.wait(), 5)
            assert terminal.session_agent(session) is None
        finally:
            await registry.close_all()

    run(go())


def test_process_name_of_a_missing_pid_is_none():
    assert terminal.process_name(2**22 + 12345) is None


def test_claude_is_the_only_known_agent_today():
    assert terminal.KNOWN_AGENTS == {"claude": "Claude"}
```

Append to `tests/test_terminal_api.py`:

```python
def test_sessions_list_reports_the_agent_field(client):
    client.post("/api/terminal/sessions")
    sessions = client.get("/api/terminal/sessions").json()["sessions"]
    assert sessions[0]["agent"] is None  # the fixture runs /bin/sh
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_terminal.py tests/test_terminal_api.py -k "agent or process_name or claude" -v`
Expected: FAIL with `AttributeError: module 'eyeball.terminal' has no attribute 'session_agent'` (and a `KeyError: 'agent'` on the API test).

- [ ] **Step 3: Implement** (in `src/eyeball/terminal.py`, right after `session_members`)

```python
# Agents the app offers voice and a terminal view for, by the exact process
# name the kernel reports (/proc/<pid>/comm). The name, never the command
# line: a shell script that merely mentions "claude" is not Claude. Codex
# and others are one row each, later.
KNOWN_AGENTS = {"claude": "Claude"}


def process_name(pid: int) -> str | None:
    """The kernel's name for `pid` (its comm), or None if it is gone."""
    try:
        return Path("/proc", str(pid), "comm").read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def session_agent(session: "Session") -> str | None:
    """The known agent running inside this terminal session, or None.

    Only the session's own members are looked at (see `session_members`),
    which is what keeps this to eyeball's terminals: a `claude` started in
    some other terminal on the machine is in a different session and never
    counts. A tmux started inside the session moves its server to a new
    session, so an agent under it is not seen; that is a known limit.
    """
    if session.exit_status is not None or session.master_fd < 0:
        return None
    for pid in session_members(session.pid):
        name = process_name(pid)
        if name in KNOWN_AGENTS:
            return name
    return None
```

In `Registry.list`, add the key to each dict:

```python
                "clients": s.client_count,
                "agent": session_agent(s),
```

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_terminal.py tests/test_terminal_api.py -v`
Expected: all PASS, including the existing tests.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/terminal.py tests/test_terminal.py tests/test_terminal_api.py
git commit -m "feat(terminal): sessions report the known agent running inside them"
```

---

### Task 2: Passive viewers and size frames

**Files:**
- Modify: `src/eyeball/terminal.py` (`Client`, `Session.__init__`, `_fan_out`, `attach`, `apply_client_size`, `set_winsize`; `start_session`'s `Session(...)` call)
- Modify: `src/eyeball/api.py` (`terminal_socket`)
- Test: `tests/test_terminal.py`, `tests/test_terminal_api.py`

**Interfaces:**
- Produces:
  - `Client(cols, rows, passive: bool = False)`; `client.queue` items are `bytes | str | None`, where `str` is a control frame to send as text.
  - `Session.attach(cols, rows, passive: bool = False) -> Client`
  - `Session.size: tuple[int, int]`, the current PTY size.
  - The websocket route accepts `?ticket=…&passive=1`.

- [ ] **Step 1: Write the failing unit tests** (append to `tests/test_terminal.py`; add `import json` at the top)

```python
def _drain_text(client) -> list[str]:
    """Every text (control) frame queued so far, leaving bytes behind."""
    texts, keep = [], []
    while not client.queue.empty():
        item = client.queue.get_nowait()
        client.queue.task_done()
        (texts if isinstance(item, str) else keep).append(item)
    return texts


def test_a_passive_viewer_never_changes_the_size(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=120, rows=40,
        )
        try:
            viewer = session.attach(20, 10, passive=True)
            session.apply_client_size()
            assert session.size == (120, 40)
            session.detach(viewer)
            assert session.size == (120, 40)
        finally:
            await session.close()

    run(go())


def test_a_passive_viewer_gets_the_size_after_the_replay(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "echo hello; sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=100, rows=30,
        )
        try:
            await read_until(session, b"hello")
            viewer = session.attach(80, 24, passive=True)
            first = await asyncio.wait_for(viewer.queue.get(), 5)
            second = await asyncio.wait_for(viewer.queue.get(), 5)
            assert isinstance(first, bytes) and b"hello" in first
            assert json.loads(second) == {"size": {"cols": 100, "rows": 30}}
            session.detach(viewer)
        finally:
            await session.close()

    run(go())


def test_an_interactive_viewer_takes_the_size_and_passive_ones_hear_of_it(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=120, rows=40,
        )
        try:
            viewer = session.attach(80, 24, passive=True)
            _drain_text(viewer)  # the attach-time size frame
            desk = session.attach(100, 30)
            session.apply_client_size()
            assert session.size == (100, 30)
            assert [json.loads(t) for t in _drain_text(viewer)] == [{"size": {"cols": 100, "rows": 30}}]
            assert _drain_text(desk) == []  # interactive viewers never get size frames
            session.detach(desk)
            session.detach(viewer)
        finally:
            await session.close()

    run(go())


def test_an_unchanged_size_sends_no_frame(tmp_path):
    async def go():
        session = terminal.start_session(
            "abc123", ["/bin/sh", "-c", "sleep 5"],
            cwd=tmp_path, log_path=tmp_path / "t.log", cols=80, rows=24,
        )
        try:
            viewer = session.attach(80, 24, passive=True)
            _drain_text(viewer)
            session.set_winsize(80, 24)
            assert _drain_text(viewer) == []
            session.detach(viewer)
        finally:
            await session.close()

    run(go())
```

In the existing `read_until` helper (top of `tests/test_terminal.py`), skip control frames: right after the `if frame is None:` block, add

```python
            if isinstance(frame, str):
                continue
```

- [ ] **Step 2: Write the failing API tests** (append to `tests/test_terminal_api.py`; `json` is already imported)

```python
def _ticket(client, session_id):
    return client.post(f"/api/terminal/sessions/{session_id}/ticket").json()["ticket"]


def test_a_passive_socket_gets_a_size_frame_and_cannot_type(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    session = client.app.state.terminals.get(session_id)
    written = []
    real_write = session.write
    session.write = lambda data: written.append(data)
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}&passive=1") as socket:
        size = None
        for _ in range(50):
            message = socket.receive()
            if message.get("text"):
                size = json.loads(message["text"])["size"]
                break
        assert size is not None and set(size) == {"cols", "rows"}
        before = session.size
        socket.send_bytes(b"echo typed\n")
        socket.send_text(json.dumps({"resize": {"cols": 33, "rows": 11}}))
        # A round trip on an interactive socket proves the passive frames were
        # processed (and dropped) before we look.
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}") as desk:
        desk.send_bytes(b"echo done-marker\n")
    session.write = real_write
    assert b"echo typed\n" not in written
    assert session.size != (33, 11) and before != (33, 11)


def test_an_interactive_socket_gets_no_size_frame(client):
    session_id = client.post("/api/terminal/sessions").json()["id"]
    with client.websocket_connect(f"/api/terminal/ws?ticket={_ticket(client, session_id)}") as socket:
        socket.send_bytes(b"echo plain\n")
        seen_text = []
        seen = bytearray()
        for _ in range(200):
            message = socket.receive()
            if message.get("text"):
                seen_text.append(message["text"])
            if message.get("bytes"):
                seen += message["bytes"]
                # Once in the echoed command, once in its output.
                if seen.count(b"plain") >= 2:
                    break
        assert seen_text == []
```

- [ ] **Step 3: Run them and verify that they fail**

Run: `uv run pytest tests/test_terminal.py tests/test_terminal_api.py -k "passive or size or interactive" -v`
Expected: FAIL with `TypeError: Session.attach() got an unexpected keyword argument 'passive'` (and `AttributeError: 'Session' object has no attribute 'size'`).

- [ ] **Step 4: Implement in `terminal.py`**

1. `Client.__init__(self, cols: int, rows: int, passive: bool = False)`:
   - store `self.passive = passive`;
   - widen the queue annotation to `asyncio.Queue[bytes | str | None]`;
   - extend the class docstring with one line: "A `str` item is a control frame (sent as websocket text); a passive client never votes on the size."
2. `Session.__init__` gains a keyword parameter `size: tuple[int, int] = (80, 24)`; store `self.size = size`. In `start_session`, construct with `Session(session_id, proc, master, log_fd=log_fd, clock=clock, size=(max(cols, 2), max(rows, 2)))`.
3. Factor the per-client delivery out of `_fan_out` into a method. Keep every existing comment, moved into the new method:

```python
    def _deliver(self, client: Client, item: bytes | str) -> None:
        """Queue one frame for one viewer, evicting it if it has fallen behind."""
        try:
            client.queue.put_nowait(item)
        except asyncio.QueueFull:
            ...  # the exact body that is in _fan_out's except block today
```

   `_fan_out`'s loop then becomes `for client in list(self._clients): self._deliver(client, chunk)`.
4. Add the frame builder and the broadcast:

```python
    def _size_frame(self) -> str:
        cols, rows = self.size
        return json.dumps({"size": {"cols": cols, "rows": rows}})

    def _tell_passive_viewers(self) -> None:
        frame = self._size_frame()
        for client in list(self._clients):
            if client.passive:
                self._deliver(client, frame)
```

   Add `import json` at the top of `terminal.py` if absent.
5. `attach(self, cols, rows, passive: bool = False)`:
   - construct `Client(cols, rows, passive)`;
   - after the replay `put_nowait`, add `if passive: client.queue.put_nowait(self._size_frame())`. The queue is fresh, so it cannot be full.
6. `apply_client_size`: use only interactive clients.

```python
        voters = [c for c in self._clients if not c.passive]
        if not voters:
            return
        self.set_winsize(min(c.cols for c in voters), min(c.rows for c in voters))
```

   Update its docstring: "Passive viewers (the phone app) never vote: the size is the interactive viewers' business, and only theirs."
7. `set_winsize`: record the size and tell passive viewers when it changes.

```python
        size = (max(cols, 2), max(rows, 2))
        _set_winsize(self.master_fd, *size)
        if size != self.size:
            self.size = size
            self._tell_passive_viewers()
```

- [ ] **Step 5: Implement in `api.py`** (`terminal_socket`)

1. Signature: `async def terminal_socket(socket: WebSocket, ticket: str = "", passive: str = ""):`, and right after the session lookup, add `read_only = passive == "1"`.
2. Attach: `client = session.attach(80, 24, passive=read_only)`, then `if not read_only: session.apply_client_size()`.
3. In `pump_out`, replace `await socket.send_bytes(chunk)` with:

```python
                    if isinstance(chunk, str):
                        await socket.send_text(chunk)
                    else:
                        await socket.send_bytes(chunk)
```

4. In the receive loop, right after the disconnect `break`, add:

```python
                    if read_only:
                        # A passive viewer (the phone app) only watches: its
                        # keystrokes and resizes are dropped here, so
                        # "read-only" never depends on the client behaving.
                        if watcher.done():
                            break
                        continue
```

- [ ] **Step 6: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_terminal.py tests/test_terminal_api.py tests/test_tester_access.py -v`
Expected: all PASS, including every pre-existing test (the browser stream is unchanged).

- [ ] **Step 7: Commit**

```bash
git add src/eyeball/terminal.py src/eyeball/api.py tests/test_terminal.py tests/test_terminal_api.py
git commit -m "feat(terminal): passive viewers watch without a size vote and learn the size"
```

---

### Task 3: Voice access as one check

**Files:**
- Modify: `src/eyeball/remoteauth.py` (next to `may_see_probes`), `src/eyeball/api.py` (`get_config`, `voice_input`)
- Test: `tests/test_remoteauth.py`, `tests/test_voice_api.py`

**Interfaces:**
- Produces: `remoteauth.may_use_voice(role: str) -> bool`, owner only.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_remoteauth.py`:

```python
@pytest.mark.parametrize("role,allowed", [
    (remoteauth.OWNER, True), (remoteauth.TESTER, False), (remoteauth.PROBE, False),
])
def test_only_the_owner_may_use_voice_today(role, allowed):
    assert remoteauth.may_use_voice(role) is allowed
```

(`pytest` and `remoteauth` are already imported there; add them if not.)

Append to `tests/test_voice_api.py`:

```python
def test_config_and_endpoint_agree_with_may_use_voice(eyeball_dir, monkeypatch):
    """The room feature will widen may_use_voice; both gates must follow it."""
    monkeypatch.setattr(remoteauth, "may_use_voice", lambda role: False)
    fake = FakeTranscriber()
    with TestClient(_app(eyeball_dir, fake), base_url=LOOPBACK_URL, headers=DASHBOARD) as client:
        assert client.get("/api/config").json()["voice"] is False
        session_id, _ = _open_session(client)
        assert _voice(client, session_id).status_code == 403
    assert fake.clips == []
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `uv run pytest tests/test_remoteauth.py tests/test_voice_api.py -k "voice" -v`
Expected: FAIL with `AttributeError: module 'eyeball.remoteauth' has no attribute 'may_use_voice'`.

- [ ] **Step 3: Implement**

In `remoteauth.py`, below `may_see_probes`:

```python
def may_use_voice(role: str) -> bool:
    """Owner only today. The dashboard "room" will widen this, here and
    nowhere else: the voice endpoint and /api/config both ask this."""
    return role == OWNER
```

In `api.py`:
- in `voice_input`, change the role check to `if not remoteauth.may_use_voice(remoteauth.role_of(request.scope)):`;
- in `get_config`, change `values["voice"] = app.state.transcriber is not None` to:

```python
        values["voice"] = app.state.transcriber is not None and remoteauth.may_use_voice(
            remoteauth.role_of(request.scope)
        )
```

  Keep the existing `values["voice"] = False` line in the `is_restricted` block.

- [ ] **Step 4: Run the tests and verify that they pass**

Run: `uv run pytest tests/test_remoteauth.py tests/test_voice_api.py tests/test_tester_access.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/eyeball/remoteauth.py src/eyeball/api.py tests/test_remoteauth.py tests/test_voice_api.py
git commit -m "refactor(auth): voice access goes through may_use_voice"
```

---

### Task 4: The app learns about agent sessions

**Files:**
- Modify: `mobile/src/api.ts`, `mobile/src/QueueContext.tsx`, `mobile/app/queue.tsx`, `mobile/app/_layout.tsx`
- Create: `mobile/src/terminalSessions.ts`, `mobile/app/terminal.tsx` (a placeholder screen this task; Task 6 fills it)
- Test: `mobile/src/api.test.ts`, `mobile/src/terminalSessions.test.ts`

**Interfaces:**
- Produces:
  - `api.ts`:
    - `interface AgentSession { id: string; agent: string | null; exited: boolean }`
    - `listTerminalSessions(conn): Promise<AgentSession[]>`
    - `terminalTicket(conn, id): Promise<string>`
    - `terminalSocketUrl(conn, ticket): string` (always `passive=1`)
    - `terminalFlagsOf(config): { terminal: boolean; voice: boolean }`
    - `send(conn, path, init, timeoutMs = TIMEOUT_MS)`
  - `terminalSessions.ts`:
    - `agentSessions(list: AgentSession[]): AgentSession[]` (agent non-null, not exited)
    - `showTerminalEntry(role, flags, sessions): boolean`
    - `tabLabel(s: AgentSession): string` (e.g. `Claude · 3f2a`)
  - `useQueue()` gains `terminalFlags: { terminal: boolean; voice: boolean }` and `agentSessions: AgentSession[]`.
  - Route `/terminal`.

- [ ] **Step 1: Write the failing tests**

`mobile/src/terminalSessions.test.ts`:

```ts
import { agentSessions, showTerminalEntry, tabLabel } from './terminalSessions';

const claude = { id: '3f2a9c11aa00', agent: 'claude', exited: false };
const shell = { id: 'bb00cc11dd22', agent: null, exited: false };
const gone = { id: 'dd00ee11ff22', agent: 'claude', exited: true };
const on = { terminal: true, voice: true };

describe('agentSessions', () => {
  it('keeps live sessions running a known agent', () => {
    expect(agentSessions([claude, shell, gone])).toEqual([claude]);
  });
});

describe('showTerminalEntry', () => {
  it('needs the owner, both flags and at least one agent session', () => {
    expect(showTerminalEntry('owner', on, [claude])).toBe(true);
    expect(showTerminalEntry('tester', on, [claude])).toBe(false);
    expect(showTerminalEntry('probe', on, [claude])).toBe(false);
    expect(showTerminalEntry('owner', { terminal: true, voice: false }, [claude])).toBe(false);
    expect(showTerminalEntry('owner', { terminal: false, voice: true }, [claude])).toBe(false);
    expect(showTerminalEntry('owner', on, [])).toBe(false);
  });
});

describe('tabLabel', () => {
  it('names the agent and a short id', () => {
    expect(tabLabel(claude)).toBe('Claude · 3f2a');
  });
  it('falls back to the raw name for an agent it has no label for', () => {
    expect(tabLabel({ ...claude, agent: 'codex' })).toBe('codex · 3f2a');
  });
});
```

Append to `mobile/src/api.test.ts` (adding `listTerminalSessions`, `terminalTicket`, `terminalSocketUrl` and `terminalFlagsOf` to the import from `./api`):

```ts
describe('terminal helpers', () => {
  it('lists sessions with the cookie and dashboard header', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ sessions: [{ id: 'a', agent: 'claude', exited: false }] })));
    await expect(listTerminalSessions(conn)).resolves.toEqual([{ id: 'a', agent: 'claude', exited: false }]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions');
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });

  it('asks for a ticket with POST', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ ticket: 'T1', expires_in: 10 })));
    await expect(terminalTicket(conn, 'abc')).resolves.toBe('T1');
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/terminal/sessions/abc/ticket');
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
  });

  it('builds a passive ws URL, wss over https', () => {
    expect(terminalSocketUrl(conn, 'T 1')).toBe('ws://10.0.0.2:7317/api/terminal/ws?ticket=T%201&passive=1');
    expect(terminalSocketUrl({ ...conn, host: 'box.ts.net', secure: true }, 'T'))
      .toBe('wss://box.ts.net:7317/api/terminal/ws?ticket=T&passive=1');
  });

  it('reads the terminal and voice flags, false when absent', () => {
    expect(terminalFlagsOf({ terminal: true, voice: true })).toEqual({ terminal: true, voice: true });
    expect(terminalFlagsOf({})).toEqual({ terminal: false, voice: false });
    expect(terminalFlagsOf(null)).toEqual({ terminal: false, voice: false });
  });
});
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `cd mobile && npx jest src/terminalSessions.test.ts src/api.test.ts`
Expected: FAIL. The module `./terminalSessions` cannot be found, and the new exports are missing from `./api`.

- [ ] **Step 3: Implement `api.ts` additions**

1. `send` gains a last parameter `timeoutMs: number = TIMEOUT_MS`, used in place of `TIMEOUT_MS` inside it.
2. Add:

```ts
export interface AgentSession {
  id: string;
  agent: string | null;
  exited: boolean;
}

export async function listTerminalSessions(conn: Connection): Promise<AgentSession[]> {
  const res = await send(conn, '/api/terminal/sessions', { headers: apiHeaders(conn, false) });
  return (await parse<{ sessions: AgentSession[] }>(res)).sessions;
}

/** Single-use and short-lived: fetch one right before opening each socket. */
export async function terminalTicket(conn: Connection, id: string): Promise<string> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(id)}/ticket`, {
    method: 'POST',
    headers: apiHeaders(conn, false),
  });
  return (await parse<{ ticket: string }>(res)).ticket;
}

/** Always passive: the app watches, it never types or resizes. */
export function terminalSocketUrl(conn: Connection, ticket: string): string {
  return `${baseUrl(conn).replace(/^http/, 'ws')}/api/terminal/ws?ticket=${encodeURIComponent(ticket)}&passive=1`;
}

export function terminalFlagsOf(config: unknown): { terminal: boolean; voice: boolean } {
  const c = config as { terminal?: unknown; voice?: unknown } | null;
  return { terminal: c?.terminal === true, voice: c?.voice === true };
}
```

- [ ] **Step 4: Implement `terminalSessions.ts`**

```ts
import type { AgentSession } from './api';
import type { Role } from './types';

/** Display names for the agents the server knows (its KNOWN_AGENTS). */
const AGENT_LABELS: Record<string, string> = { claude: 'Claude' };

export function agentSessions(list: AgentSession[]): AgentSession[] {
  return list.filter((s) => s.agent !== null && !s.exited);
}

export function showTerminalEntry(
  role: Role,
  flags: { terminal: boolean; voice: boolean },
  sessions: AgentSession[],
): boolean {
  return role === 'owner' && flags.terminal && flags.voice && sessions.length > 0;
}

export function tabLabel(s: AgentSession): string {
  const name = s.agent ? AGENT_LABELS[s.agent] ?? s.agent : 'Terminal';
  return `${name} · ${s.id.slice(0, 4)}`;
}
```

- [ ] **Step 5: Wire the context, the button and the route**

`QueueContext.tsx`:
- import `listTerminalSessions` and `terminalFlagsOf` from `./api`, `agentSessions` from `./terminalSessions`, and `type AgentSession`;
- add `terminalFlags` and `agentSessions` to `QueueState`, the provider's state and `value`;
- in the existing config effect, reset `setTerminalFlags({ terminal: false, voice: false })` at the top and set `setTerminalFlags(terminalFlagsOf(c))` beside `setRole`;
- add this effect after the config effect:

```tsx
  // Only the owner, and only with the terminal and voice on, has anything
  // to poll: the server refuses the sessions list to every other token.
  useEffect(() => {
    setAgentSessionsState([]);
    if (!conn || role !== 'owner' || !terminalFlags.terminal || !terminalFlags.voice) return;
    let live = true;
    const tick = () => {
      listTerminalSessions(conn)
        .then((all) => { if (live && current.current === conn) setAgentSessionsState(agentSessions(all)); })
        .catch(() => {});
    };
    const stop = startPolling(tick, POLL_MS, AppState);
    return () => { live = false; stop(); };
  }, [conn, role, terminalFlags.terminal, terminalFlags.voice]);
```

  (state: `const [terminalFlags, setTerminalFlags] = useState({ terminal: false, voice: false });` and `const [agentSessionsList, setAgentSessionsState] = useState<AgentSession[]>([]);`, exposed as `agentSessions: agentSessionsList`.)

`app/queue.tsx`:
- read `terminalFlags` and `agentSessions` from `useQueue()`;
- import `showTerminalEntry`;
- in `headerRight`, before the ⚙ `Pressable`, add:

```tsx
              {showTerminalEntry(role, terminalFlags, agentSessions) && (
                <Pressable
                  onPress={() => router.push('/terminal')}
                  accessibilityRole="button"
                  accessibilityLabel="Open the Claude terminal"
                  hitSlop={12}
                >
                  <Text style={{ color: colors.text, fontSize: 20 }}>⌨</Text>
                </Pressable>
              )}
```

`app/_layout.tsx`: add `<Stack.Screen name="terminal" options={{ title: 'Terminal' }} />`.

`app/terminal.tsx` (placeholder until Task 6):

```tsx
import { Text, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import { tabLabel } from '@/terminalSessions';
import { useColors } from '@/theme';

export default function TerminalScreen() {
  const colors = useColors();
  const { agentSessions } = useQueue();
  return (
    <View style={{ flex: 1, padding: 16 }}>
      {agentSessions.map((s) => <Text key={s.id} style={{ color: colors.text }}>{tabLabel(s)}</Text>)}
    </View>
  );
}
```

- [ ] **Step 6: Run the tests, types**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: all PASS, no type errors.

- [ ] **Step 7: Commit**

```bash
git add mobile/src/api.ts mobile/src/api.test.ts mobile/src/terminalSessions.ts mobile/src/terminalSessions.test.ts mobile/src/QueueContext.tsx mobile/app/queue.tsx mobile/app/_layout.tsx mobile/app/terminal.tsx
git commit -m "feat(mobile): a Terminal entry appears while Claude runs in an eyeball terminal"
```

---

### Task 5: Native stream buffer and socket

**Files:**
- Create: `mobile/src/base64.ts`, `mobile/src/terminalStream.ts`, `mobile/src/useTerminalSocket.ts`
- Test: `mobile/src/base64.test.ts`, `mobile/src/terminalStream.test.ts`

**Interfaces:**
- Consumes: `terminalTicket`, `terminalSocketUrl` (Task 4).
- Produces:
  - `encodeBase64(bytes: Uint8Array): string`, `decodeBase64(s: string): Uint8Array`
  - `MAX_PENDING_BYTES = 1 << 20`
  - `interface PullResult { data: string; size: { cols: number; rows: number } | null; reset: boolean; ended: boolean }`
  - `class TerminalStream { pushBytes(buf: ArrayBuffer): void; pushText(text: string): void; take(): PullResult; restart(): void; readonly overflowed: boolean; readonly ended: boolean }`
  - `afterClose(code: number, ended: boolean): 'reconnect' | 'stop' | 'refused'`
  - `useTerminalSocket(conn: Connection, sessionId: string, stream: TerminalStream): { status: 'connecting' | 'live' | 'ended' | 'error'; error: string | null }`

- [ ] **Step 1: Write the failing tests**

`mobile/src/base64.test.ts`:

```ts
import { decodeBase64, encodeBase64 } from './base64';

describe('base64', () => {
  it('round-trips every byte value', () => {
    const all = new Uint8Array(256).map((_, i) => i);
    expect(Array.from(decodeBase64(encodeBase64(all)))).toEqual(Array.from(all));
  });
  it('matches the standard alphabet and padding', () => {
    expect(encodeBase64(new TextEncoder().encode('Man'))).toBe('TWFu');
    expect(encodeBase64(new TextEncoder().encode('Ma'))).toBe('TWE=');
    expect(encodeBase64(new TextEncoder().encode('M'))).toBe('TQ==');
    expect(encodeBase64(new Uint8Array(0))).toBe('');
  });
});
```

`mobile/src/terminalStream.test.ts`:

```ts
import { decodeBase64 } from './base64';
import { afterClose, MAX_PENDING_BYTES, TerminalStream } from './terminalStream';

const bytes = (s: string) => new TextEncoder().encode(s).buffer as ArrayBuffer;
const text = (b64: string) => new TextDecoder().decode(decodeBase64(b64));

describe('TerminalStream', () => {
  it('delivers every chunk pushed between pulls, in order, then clears', () => {
    const s = new TerminalStream();
    s.pushBytes(bytes('one '));
    s.pushBytes(bytes('two '));
    s.pushBytes(bytes('three'));
    expect(text(s.take().data)).toBe('one two three');
    expect(s.take().data).toBe('');
  });

  it('reports a size frame once', () => {
    const s = new TerminalStream();
    s.pushText(JSON.stringify({ size: { cols: 120, rows: 40 } }));
    expect(s.take().size).toEqual({ cols: 120, rows: 40 });
    expect(s.take().size).toBeNull();
  });

  it('marks the end on an exit frame', () => {
    const s = new TerminalStream();
    s.pushText(JSON.stringify({ exit: { status: 0 } }));
    expect(s.ended).toBe(true);
    expect(s.take().ended).toBe(true);
  });

  it('ignores control frames it cannot read', () => {
    const s = new TerminalStream();
    s.pushText('not json');
    s.pushText(JSON.stringify({ something: 1 }));
    expect(s.take()).toEqual({ data: '', size: null, reset: false, ended: false });
  });

  it('drops the backlog past the cap and flags an overflow for resync', () => {
    const s = new TerminalStream();
    s.pushBytes(new Uint8Array(MAX_PENDING_BYTES).buffer as ArrayBuffer);
    expect(s.overflowed).toBe(false);
    s.pushBytes(bytes('x'));
    expect(s.overflowed).toBe(true);
    expect(s.take().data).toBe('');
  });

  it('asks the view to reset after a restart (a reattach replays the screen)', () => {
    const s = new TerminalStream();
    s.pushBytes(bytes('old'));
    s.restart();
    s.pushBytes(bytes('replay'));
    const first = s.take();
    expect(first.reset).toBe(true);
    expect(text(first.data)).toBe('replay');
    expect(s.take().reset).toBe(false);
    expect(s.overflowed).toBe(false);
  });
});

describe('afterClose', () => {
  it('stops for good after the session ended', () => {
    expect(afterClose(1000, true)).toBe('stop');
  });
  it('reconnects after an eviction or a network drop', () => {
    expect(afterClose(1013, false)).toBe('reconnect');
    expect(afterClose(1006, false)).toBe('reconnect');
    expect(afterClose(1000, false)).toBe('reconnect');
  });
  it('gives up when the server refused the socket', () => {
    expect(afterClose(1008, false)).toBe('refused');
  });
});
```

- [ ] **Step 2: Run them and verify that they fail**

Run: `cd mobile && npx jest src/base64.test.ts src/terminalStream.test.ts`
Expected: FAIL, because the modules cannot be found.

- [ ] **Step 3: Implement `base64.ts`**

```ts
/** Bytes ↔ base64. The bridge to the DOM view carries strings only, and
 * Hermes' atob/btoa are text-oriented, so this stays explicit. */
const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const LOOKUP = new Uint8Array(128);
for (let i = 0; i < ALPHABET.length; i++) LOOKUP[ALPHABET.charCodeAt(i)] = i;

export function encodeBase64(bytes: Uint8Array): string {
  let out = '';
  let i = 0;
  for (; i + 2 < bytes.length; i += 3) {
    const n = (bytes[i] << 16) | (bytes[i + 1] << 8) | bytes[i + 2];
    out += ALPHABET[n >> 18] + ALPHABET[(n >> 12) & 63] + ALPHABET[(n >> 6) & 63] + ALPHABET[n & 63];
  }
  if (i < bytes.length) {
    const n = (bytes[i] << 16) | ((i + 1 < bytes.length ? bytes[i + 1] : 0) << 8);
    out += ALPHABET[n >> 18] + ALPHABET[(n >> 12) & 63];
    out += i + 1 < bytes.length ? ALPHABET[(n >> 6) & 63] + '=' : '==';
  }
  return out;
}

export function decodeBase64(s: string): Uint8Array {
  const clean = s.replace(/=+$/, '');
  const out = new Uint8Array(Math.floor((clean.length * 3) / 4));
  let o = 0;
  for (let i = 0; i < clean.length; i += 4) {
    const n = (LOOKUP[clean.charCodeAt(i)] << 18) | (LOOKUP[clean.charCodeAt(i + 1)] << 12)
      | ((LOOKUP[clean.charCodeAt(i + 2)] ?? 0) << 6) | (LOOKUP[clean.charCodeAt(i + 3)] ?? 0);
    out[o++] = n >> 16;
    if (i + 2 < clean.length) out[o++] = (n >> 8) & 255;
    if (i + 3 < clean.length) out[o++] = n & 255;
  }
  return out;
}
```

- [ ] **Step 4: Implement `terminalStream.ts`**

```ts
import { encodeBase64 } from './base64';

/** A Claude repaint can be large, but an unread backlog past this means the
 * view has fallen behind; resyncing from the server's replay beats growing. */
export const MAX_PENDING_BYTES = 1 << 20;

export interface PullResult {
  /** New output since the last pull, base64. */
  data: string;
  /** The PTY size, only when it changed since the last pull. */
  size: { cols: number; rows: number } | null;
  /** Clear the screen before writing: this is a fresh replay. */
  reset: boolean;
  ended: boolean;
}

/** What the native socket hands the DOM view. The view pulls instead of
 * receiving props, because props are serialized per render and chunks that
 * arrive between two renders would be lost. */
export class TerminalStream {
  private chunks: Uint8Array[] = [];
  private pending = 0;
  private size: { cols: number; rows: number } | null = null;
  private sizeChanged = false;
  private resetPending = false;
  overflowed = false;
  ended = false;

  pushBytes(buf: ArrayBuffer): void {
    if (this.overflowed) return;
    const chunk = new Uint8Array(buf);
    if (this.pending + chunk.length > MAX_PENDING_BYTES) {
      this.chunks = [];
      this.pending = 0;
      this.overflowed = true;
      return;
    }
    this.chunks.push(chunk);
    this.pending += chunk.length;
  }

  pushText(text: string): void {
    let frame: unknown;
    try {
      frame = JSON.parse(text);
    } catch {
      return;
    }
    const f = frame as { size?: { cols?: unknown; rows?: unknown }; exit?: unknown };
    if (f?.size && typeof f.size.cols === 'number' && typeof f.size.rows === 'number') {
      this.size = { cols: f.size.cols, rows: f.size.rows };
      this.sizeChanged = true;
    } else if (f?.exit) {
      this.ended = true;
    }
  }

  take(): PullResult {
    const all = new Uint8Array(this.pending);
    let at = 0;
    for (const c of this.chunks) {
      all.set(c, at);
      at += c.length;
    }
    this.chunks = [];
    this.pending = 0;
    const result: PullResult = {
      data: encodeBase64(all),
      size: this.sizeChanged ? this.size : null,
      reset: this.resetPending,
      ended: this.ended,
    };
    this.sizeChanged = false;
    this.resetPending = false;
    return result;
  }

  /** A new socket is attaching: drop the old backlog; the replay that
   * follows repaints the screen from scratch. */
  restart(): void {
    this.chunks = [];
    this.pending = 0;
    this.overflowed = false;
    this.resetPending = true;
  }
}

/** What to do when the socket closes. 1008 is the server refusing (a spent
 * ticket, no permission): retrying would only loop. */
export function afterClose(code: number, ended: boolean): 'reconnect' | 'stop' | 'refused' {
  if (ended) return 'stop';
  if (code === 1008) return 'refused';
  return 'reconnect';
}
```

- [ ] **Step 5: Implement `useTerminalSocket.ts`** (no jest test: it is a thin shell over the pure pieces above; it is verified on device through the eyeball tasks)

```ts
import { useEffect, useState } from 'react';
import { terminalSocketUrl, terminalTicket } from './api';
import { afterClose, type TerminalStream } from './terminalStream';
import type { Connection } from './types';

const RECONNECT_MS = 1000;
const OVERFLOW_CHECK_MS = 250;

type Status = 'connecting' | 'live' | 'ended' | 'error';

/** The socket lives on the native side because only React Native's
 * WebSocket can send the Cookie header the server's remote check needs
 * before it even looks at the ticket; a web view's socket cannot. */
export function useTerminalSocket(conn: Connection, sessionId: string, stream: TerminalStream) {
  const [status, setStatus] = useState<Status>('connecting');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;

    const open = async () => {
      if (stopped) return;
      setStatus('connecting');
      let ticket: string;
      try {
        ticket = await terminalTicket(conn, sessionId);
      } catch (e) {
        if (stopped) return;
        setStatus('error');
        setError(e instanceof Error ? e.message : 'could not reach the terminal');
        retry = setTimeout(open, RECONNECT_MS * 3);
        return;
      }
      if (stopped) return;
      stream.restart();
      const ws = new WebSocket(terminalSocketUrl(conn, ticket), undefined, {
        headers: { Cookie: `eyeball_remote=${conn.token}` },
      });
      ws.binaryType = 'arraybuffer';
      socket = ws;
      ws.onopen = () => { if (!stopped) { setStatus('live'); setError(null); } };
      ws.onmessage = (event) => {
        if (typeof event.data === 'string') stream.pushText(event.data);
        else stream.pushBytes(event.data as ArrayBuffer);
      };
      ws.onclose = (event) => {
        if (stopped || socket !== ws) return;
        const next = afterClose(event.code, stream.ended);
        if (next === 'stop') setStatus('ended');
        else if (next === 'refused') { setStatus('error'); setError('the server refused the terminal connection'); }
        else retry = setTimeout(open, RECONNECT_MS);
      };
    };

    // A view that fell more than MAX_PENDING_BYTES behind resyncs from the
    // server's replay instead of growing without bound.
    const overflowWatch = setInterval(() => {
      if (stream.overflowed && socket) {
        const old = socket;
        socket = null;
        old.close();
        void open();
      }
    }, OVERFLOW_CHECK_MS);

    void open();
    return () => {
      stopped = true;
      clearInterval(overflowWatch);
      if (retry) clearTimeout(retry);
      socket?.close();
    };
  }, [conn, sessionId, stream]);

  return { status, error };
}
```

If `tsc` rejects the third `WebSocket` argument, check the installed React Native typings first. They declare `constructor(uri, protocols?, options?: { headers: {...} })`. Use whatever shape the installed typings declare, not a cast.

- [ ] **Step 6: Run the tests, types**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add mobile/src/base64.ts mobile/src/base64.test.ts mobile/src/terminalStream.ts mobile/src/terminalStream.test.ts mobile/src/useTerminalSocket.ts
git commit -m "feat(mobile): a bounded native stream and a cookie-carrying passive socket"
```

---

### Task 6: The live terminal view

**Files:**
- Modify: `mobile/package.json` (via `npx expo install`)
- Create: `mobile/src/pinch.ts`, `mobile/src/pinch.test.ts`, `mobile/src/TerminalView.tsx`
- Modify: `mobile/app/terminal.tsx` (replace the placeholder)

**Interfaces:**
- Consumes: `TerminalStream`, `PullResult`, `useTerminalSocket` (Task 5); `agentSessions`, `tabLabel` (Task 4); `decodeBase64`.
- Produces:
  - `fitFontSize(viewportWidth: number, cols: number): number`
  - `pinchFontSize(start: number, startDistance: number, distance: number): number`
  - the default export `TerminalView({ pull, viewportWidth, dom })` (DOM component)
  - `app/terminal.tsx` with a `voice` slot that Task 7 fills.

- [ ] **Step 1: Install the dependencies**

Run: `cd mobile && npx expo install react-native-webview @xterm/xterm`
Expected: both added to `package.json` at SDK-compatible versions. Confirm in the Expo SDK 57 docs (https://docs.expo.dev/versions/v57.0.0/) that DOM components (`'use dom'`) need `react-native-webview` installed, and note the docs page you checked in your report.

- [ ] **Step 2: Write the failing test** `mobile/src/pinch.test.ts`

```ts
import { fitFontSize, MAX_FONT, MIN_FONT, pinchFontSize } from './pinch';

describe('fitFontSize', () => {
  it('fits the columns to the viewport width', () => {
    // xterm's monospace cell is ~0.6em wide: 390px / (120 cols * 0.6) ≈ 5.4
    expect(fitFontSize(390, 120)).toBe(Math.max(MIN_FONT, 5));
    expect(fitFontSize(390, 40)).toBe(16);
  });
  it('stays within the bounds', () => {
    expect(fitFontSize(100, 500)).toBe(MIN_FONT);
    expect(fitFontSize(5000, 10)).toBe(MAX_FONT);
  });
});

describe('pinchFontSize', () => {
  it('scales with the finger distance', () => {
    expect(pinchFontSize(8, 100, 200)).toBe(16);
    expect(pinchFontSize(8, 100, 50)).toBe(MIN_FONT);
  });
  it('ignores a degenerate start', () => {
    expect(pinchFontSize(8, 0, 120)).toBe(8);
  });
});
```

- [ ] **Step 3: Run it and verify that it fails**

Run: `cd mobile && npx jest src/pinch.test.ts`
Expected: FAIL, because `./pinch` cannot be found.

- [ ] **Step 4: Implement `pinch.ts`**

```ts
export const MIN_FONT = 4;
export const MAX_FONT = 24;
/** Width of one xterm monospace cell, as a fraction of the font size. */
const CELL_WIDTH_EM = 0.6;

const clamp = (n: number) => Math.min(MAX_FONT, Math.max(MIN_FONT, n));

/** The font size at which `cols` columns fill the viewport width. */
export function fitFontSize(viewportWidth: number, cols: number): number {
  return clamp(Math.floor(viewportWidth / (cols * CELL_WIDTH_EM)));
}

/** Two-finger zoom: the font follows the change in finger distance. */
export function pinchFontSize(start: number, startDistance: number, distance: number): number {
  if (startDistance <= 0) return start;
  return clamp(Math.round((start * distance) / startDistance));
}
```

- [ ] **Step 5: Implement `TerminalView.tsx`** (a DOM component; the CSS import must live in this file)

```tsx
'use dom';

import { useEffect, useRef } from 'react';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { decodeBase64 } from './base64';
import { fitFontSize, pinchFontSize } from './pinch';
import type { PullResult } from './terminalStream';

const PULL_MS = 50;

/** A read-only xterm at the session's real size, fitted to the screen
 * width, pinch-zoomable and pannable. It never sends input: the server
 * ignores a passive viewer's keystrokes anyway. */
export default function TerminalView({
  pull,
  viewportWidth,
}: {
  pull: () => Promise<PullResult>;
  viewportWidth: number;
  dom?: import('expo/dom').DOMProps;
}) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const term = new Terminal({ disableStdin: true, cursorBlink: false, scrollback: 2000, fontSize: 10 });
    term.open(host.current!);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const r = await pull();
        if (r.reset) term.reset();
        if (r.size && (r.size.cols !== term.cols || r.size.rows !== term.rows)) {
          term.resize(r.size.cols, r.size.rows);
          term.options.fontSize = fitFontSize(viewportWidth, r.size.cols);
        }
        if (r.data) term.write(decodeBase64(r.data));
      } catch {
        // The native side is gone (screen closing); the cleanup below stops us.
      }
      if (!stopped) timer = setTimeout(tick, PULL_MS);
    };
    void tick();

    // Two-finger pinch changes the font size; one finger pans (overflow scroll).
    let start: { font: number; distance: number } | null = null;
    const distance = (e: TouchEvent) =>
      Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    const onStart = (e: TouchEvent) => {
      if (e.touches.length === 2) start = { font: term.options.fontSize ?? 10, distance: distance(e) };
    };
    const onMove = (e: TouchEvent) => {
      if (start && e.touches.length === 2) {
        e.preventDefault();
        term.options.fontSize = pinchFontSize(start.font, start.distance, distance(e));
      }
    };
    const onEnd = () => { start = null; };
    const el = host.current!;
    el.addEventListener('touchstart', onStart, { passive: true });
    el.addEventListener('touchmove', onMove, { passive: false });
    el.addEventListener('touchend', onEnd);

    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      el.removeEventListener('touchstart', onStart);
      el.removeEventListener('touchmove', onMove);
      el.removeEventListener('touchend', onEnd);
      term.dispose();
    };
  }, [pull, viewportWidth]);

  return <div ref={host} style={{ width: '100%', height: '100%', overflow: 'auto', background: '#000' }} />;
}
```

- [ ] **Step 6: Replace `app/terminal.tsx`**

```tsx
import { Stack } from 'expo-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import TerminalView from '@/TerminalView';
import { tabLabel } from '@/terminalSessions';
import { TerminalStream } from '@/terminalStream';
import { useColors } from '@/theme';
import { useTerminalSocket } from '@/useTerminalSocket';
import type { Connection } from '@/types';

function SessionView({ conn, sessionId }: { conn: Connection; sessionId: string }) {
  const colors = useColors();
  const { width } = useWindowDimensions();
  const stream = useMemo(() => new TerminalStream(), [sessionId]);
  const { status, error } = useTerminalSocket(conn, sessionId, stream);
  const pull = useCallback(async () => stream.take(), [stream]);
  return (
    <View style={{ flex: 1 }}>
      <TerminalView pull={pull} viewportWidth={width} dom={{ style: { flex: 1 }, scrollEnabled: false }} />
      {status !== 'live' && (
        <Text style={[styles.status, { color: status === 'error' ? colors.fail : colors.muted }]}>
          {status === 'ended' ? 'session ended' : status === 'error' ? error : 'connecting…'}
        </Text>
      )}
    </View>
  );
}

export default function TerminalScreen() {
  const colors = useColors();
  const { conn, agentSessions } = useQueue();
  const [selected, setSelected] = useState<string | null>(null);
  useEffect(() => {
    if (!agentSessions.some((s) => s.id === selected)) setSelected(agentSessions[0]?.id ?? null);
  }, [agentSessions, selected]);
  if (!conn) return null;
  return (
    <View style={{ flex: 1 }}>
      <Stack.Screen options={{ title: 'Terminal' }} />
      {agentSessions.length > 1 && (
        <View style={styles.tabs}>
          {agentSessions.map((s) => (
            <Pressable key={s.id} onPress={() => setSelected(s.id)} accessibilityRole="tab"
              style={[styles.tab, { borderColor: s.id === selected ? colors.text : colors.border }]}>
              <Text style={{ color: s.id === selected ? colors.text : colors.muted }}>{tabLabel(s)}</Text>
            </Pressable>
          ))}
        </View>
      )}
      {selected ? <SessionView key={selected} conn={conn} sessionId={selected} />
        : <Text style={[styles.status, { color: colors.muted }]}>No Claude session is running.</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', gap: 8, padding: 8 },
  tab: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 6 },
  status: { padding: 12, fontSize: 13 },
});
```

Check that `useColors()` exposes `fail`, `muted`, `text` and `border` (see `src/theme.ts`). If a name differs, use the theme's own names.

- [ ] **Step 7: Run the tests, types**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: all PASS. If jest cannot transform `TerminalView.tsx` because some test imports it, keep the tests importing only the pure modules. None of the planned tests import the DOM component or the screen.

- [ ] **Step 8: Commit**

```bash
git add mobile/package.json mobile/package-lock.json mobile/src/pinch.ts mobile/src/pinch.test.ts mobile/src/TerminalView.tsx mobile/app/terminal.tsx
git commit -m "feat(mobile): live read-only terminal view of a Claude session"
```

---

### Task 7: The mic in the app

**Files:**
- Modify: `mobile/package.json` (via `npx expo install expo-audio`), `mobile/app.json` (plugin), `mobile/src/api.ts` (`sendVoiceClip`), `mobile/app/terminal.tsx` (mount the mic)
- Create: `mobile/src/voiceState.ts`, `mobile/src/voiceState.test.ts`, `mobile/src/VoiceMic.tsx`
- Test: `mobile/src/api.test.ts`

**Interfaces:**
- Consumes: the server voice endpoint; `send`, `apiHeaders`, `baseUrl` in `api.ts`.
- Produces:
  - `VOICE_TIMEOUT_MS = 200_000`
  - `sendVoiceClip(conn, sessionId, clip: Blob): Promise<{ text: string; injected: boolean }>`, which throws `VoiceUploadError` (`message`, `transcript: string | null`)
  - `voiceReducer(state: VoiceState, event: VoiceEvent): VoiceState`
  - `<VoiceMic conn sessionId />`

- [ ] **Step 1: Install and configure**

Run: `cd mobile && npx expo install expo-audio`

In `app.json`, add to `plugins`:

```json
      ["expo-audio", { "microphonePermission": "Allow $(PRODUCT_NAME) to use the microphone so you can talk to Claude." }]
```

The SDK 57 API (checked in https://docs.expo.dev/versions/v57.0.0/sdk/audio/):
- `useAudioRecorder(RecordingPresets.HIGH_QUALITY)`; output is `.m4a` (AAC);
- `AudioModule.requestRecordingPermissionsAsync()` → `{ granted }`;
- `setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true })`;
- `await recorder.prepareToRecordAsync(); recorder.record(); await recorder.stop();` and then `recorder.uri`.

Re-check these names against the docs before coding, and report any difference.

- [ ] **Step 2: Write the failing tests**

`mobile/src/voiceState.test.ts`:

```ts
import { initialVoice, voiceReducer, type VoiceState } from './voiceState';

const at = (s: VoiceState, ...events: Parameters<typeof voiceReducer>[1][]) => events.reduce(voiceReducer, s);

describe('voiceReducer', () => {
  it('runs idle → asking → recording → sending → done', () => {
    let s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'abc' });
    expect(s.kind).toBe('asking');
    s = at(s, { type: 'granted', now: 2 });
    expect(s).toMatchObject({ kind: 'recording', target: 'abc', startedAt: 2 });
    s = at(s, { type: 'tap', now: 9, sessionId: 'def' });
    expect(s).toMatchObject({ kind: 'sending', target: 'abc' });  // the target is where recording started
    s = at(s, { type: 'sent', text: 'hello', injected: true });
    expect(s).toEqual({ kind: 'done', message: 'sent: hello' });
  });

  it('says nothing was heard for an empty transcript', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 },
      { type: 'tap', now: 2, sessionId: 'a' }, { type: 'sent', text: '', injected: false });
    expect(s).toEqual({ kind: 'done', message: 'nothing heard' });
  });

  it('turns a refused permission into an error, not a stuck state', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'denied' });
    expect(s).toEqual({ kind: 'error', message: 'microphone permission was refused' });
  });

  it('keeps the transcript in a failed send', () => {
    const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 },
      { type: 'tap', now: 2, sessionId: 'a' }, { type: 'failed', message: 'session ended', transcript: 'my words' });
    expect(s).toEqual({ kind: 'error', message: 'session ended — you said: my words' });
  });

  it('discards a recording when the app goes to the background or the screen closes', () => {
    for (const type of ['background', 'unmount'] as const) {
      const s = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' }, { type: 'granted', now: 1 }, { type });
      expect(s).toEqual({ kind: 'idle' });
    }
  });

  it('auto-stops at five minutes', () => {
    const s = at(initialVoice, { type: 'tap', now: 0, sessionId: 'a' }, { type: 'granted', now: 0 },
      { type: 'tick', now: 5 * 60 * 1000 });
    expect(s).toMatchObject({ kind: 'sending', target: 'a' });
  });

  it('ignores taps while asking or sending', () => {
    const asking = at(initialVoice, { type: 'tap', now: 1, sessionId: 'a' });
    expect(voiceReducer(asking, { type: 'tap', now: 2, sessionId: 'a' })).toBe(asking);
  });
});
```

Append to `mobile/src/api.test.ts` (adding `sendVoiceClip` and `VoiceUploadError` to the import):

```ts
describe('sendVoiceClip', () => {
  it('POSTs the raw clip to the session voice route with the cookie', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ text: 'hi', injected: true })));
    const clip = { size: 3 } as unknown as Blob;
    await expect(sendVoiceClip(conn, 'abc', clip)).resolves.toEqual({ text: 'hi', injected: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions/abc/voice');
    expect(init.method).toBe('POST');
    expect(init.body).toBe(clip);
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });

  it('carries the detail and the transcript of a 409', async () => {
    fetchMock.mockResolvedValueOnce(respond(409, JSON.stringify({ detail: 'session ended', text: 'my words' })));
    const error = await sendVoiceClip(conn, 'abc', {} as Blob).catch((e) => e);
    expect(error).toBeInstanceOf(VoiceUploadError);
    expect(error.message).toBe('session ended');
    expect(error.transcript).toBe('my words');
  });
});
```

- [ ] **Step 3: Run them and verify that they fail**

Run: `cd mobile && npx jest src/voiceState.test.ts src/api.test.ts`
Expected: FAIL. The module `./voiceState` cannot be found, and `sendVoiceClip` is missing.

- [ ] **Step 4: Implement `sendVoiceClip`** (in `api.ts`)

```ts
/** A first clip waits for the server to load Whisper (up to 120 s) and
 * transcribe (up to 60 s). */
export const VOICE_TIMEOUT_MS = 200_000;

export class VoiceUploadError extends Error {
  readonly transcript: string | null;
  constructor(message: string, transcript: string | null) {
    super(message);
    this.name = 'VoiceUploadError';
    this.transcript = transcript;
  }
}

export async function sendVoiceClip(
  conn: Connection,
  sessionId: string,
  clip: Blob,
): Promise<{ text: string; injected: boolean }> {
  const res = await send(conn, `/api/terminal/sessions/${encodeURIComponent(sessionId)}/voice`, {
    method: 'POST',
    headers: { ...apiHeaders(conn, false), 'content-type': 'application/octet-stream' },
    body: clip,
  }, VOICE_TIMEOUT_MS);
  if (res.status === 401 || landedOnLogin(res.url)) throw new ApiError('unauthorized', 'Token rejected');
  let body: { detail?: unknown; text?: unknown; injected?: unknown } = {};
  try {
    body = await res.json();
  } catch {
    // Fall through to the generic message below.
  }
  if (!res.ok) {
    throw new VoiceUploadError(
      typeof body.detail === 'string' ? body.detail : `Server error (HTTP ${res.status})`,
      typeof body.text === 'string' ? body.text : null,
    );
  }
  return { text: typeof body.text === 'string' ? body.text : '', injected: body.injected === true };
}
```

Note: the test's `headers` assertion uses `toMatchObject`, so the extra `content-type` is fine.

- [ ] **Step 5: Implement `voiceState.ts`**

```ts
export const MAX_RECORDING_MS = 5 * 60 * 1000;

export type VoiceState =
  | { kind: 'idle' }
  | { kind: 'asking'; target: string }
  | { kind: 'recording'; target: string; startedAt: number; now: number }
  | { kind: 'sending'; target: string }
  | { kind: 'done'; message: string }
  | { kind: 'error'; message: string };

export type VoiceEvent =
  | { type: 'tap'; now: number; sessionId: string }
  | { type: 'granted'; now: number }
  | { type: 'denied' }
  | { type: 'tick'; now: number }
  | { type: 'sent'; text: string; injected: boolean }
  | { type: 'failed'; message: string; transcript: string | null }
  | { type: 'background' }
  | { type: 'unmount' }
  | { type: 'clear' };

export const initialVoice: VoiceState = { kind: 'idle' };

/** The mic's whole life as data, so the component only performs effects. */
export function voiceReducer(state: VoiceState, event: VoiceEvent): VoiceState {
  switch (event.type) {
    case 'tap':
      if (state.kind === 'recording') return { kind: 'sending', target: state.target };
      if (state.kind === 'asking' || state.kind === 'sending') return state;
      return { kind: 'asking', target: event.sessionId };
    case 'granted':
      return state.kind === 'asking'
        ? { kind: 'recording', target: state.target, startedAt: event.now, now: event.now }
        : state;
    case 'denied':
      return { kind: 'error', message: 'microphone permission was refused' };
    case 'tick':
      if (state.kind !== 'recording') return state;
      return event.now - state.startedAt >= MAX_RECORDING_MS
        ? { kind: 'sending', target: state.target }
        : { ...state, now: event.now };
    case 'sent':
      return { kind: 'done', message: event.injected ? `sent: ${event.text}` : 'nothing heard' };
    case 'failed':
      return { kind: 'error', message: event.transcript ? `${event.message} — you said: ${event.transcript}` : event.message };
    case 'background':
    case 'unmount':
      return state.kind === 'recording' || state.kind === 'asking' ? { kind: 'idle' } : state;
    case 'clear':
      return { kind: 'idle' };
  }
}
```

- [ ] **Step 6: Implement `VoiceMic.tsx`**

```tsx
import { AudioModule, RecordingPresets, setAudioModeAsync, useAudioRecorder } from 'expo-audio';
import { useEffect, useReducer, useRef } from 'react';
import { AppState, Pressable, StyleSheet, Text, View } from 'react-native';
import { sendVoiceClip, VoiceUploadError } from './api';
import { useColors } from './theme';
import type { Connection } from './types';
import { initialVoice, voiceReducer } from './voiceState';

/** Tap to record, tap to send to the session on screen. Background or
 * leaving the screen discards the recording: nothing is ever sent that
 * the owner did not tap to send. */
export function VoiceMic({ conn, sessionId }: { conn: Connection; sessionId: string }) {
  const colors = useColors();
  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const [state, dispatch] = useReducer(voiceReducer, initialVoice);
  const prev = useRef(state.kind);

  // Effects follow state transitions.
  useEffect(() => {
    const was = prev.current;
    prev.current = state.kind;
    if (state.kind === 'asking') {
      AudioModule.requestRecordingPermissionsAsync().then(async ({ granted }) => {
        if (!granted) return dispatch({ type: 'denied' });
        await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true });
        await recorder.prepareToRecordAsync();
        recorder.record();
        dispatch({ type: 'granted', now: Date.now() });
      }).catch(() => dispatch({ type: 'failed', message: 'could not start recording', transcript: null }));
    }
    if (state.kind === 'sending' && was === 'recording') {
      const target = state.target;
      (async () => {
        await recorder.stop();
        const uri = recorder.uri;
        if (!uri) throw new VoiceUploadError('nothing was recorded', null);
        const clip = await (await fetch(uri)).blob();
        const result = await sendVoiceClip(conn, target, clip);
        dispatch({ type: 'sent', text: result.text, injected: result.injected });
      })().catch((e) => dispatch({
        type: 'failed',
        message: e instanceof Error ? e.message : 'voice input failed',
        transcript: e instanceof VoiceUploadError ? e.transcript : null,
      }));
    }
    if (state.kind === 'idle' && was === 'recording') {
      // Discarded (background or unmount): stop without sending.
      recorder.stop().catch(() => {});
    }
  }, [state, recorder, conn]);

  useEffect(() => {
    if (state.kind !== 'recording') return;
    const timer = setInterval(() => dispatch({ type: 'tick', now: Date.now() }), 250);
    return () => clearInterval(timer);
  }, [state.kind]);

  useEffect(() => {
    if (state.kind !== 'done') return;
    const timer = setTimeout(() => dispatch({ type: 'clear' }), 4000);
    return () => clearTimeout(timer);
  }, [state.kind]);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => { if (s !== 'active') dispatch({ type: 'background' }); });
    return () => {
      sub.remove();
      dispatch({ type: 'unmount' });
      recorder.stop().catch(() => {});
    };
  }, [recorder]);

  const recording = state.kind === 'recording';
  const seconds = recording ? Math.floor((state.now - state.startedAt) / 1000) : 0;
  return (
    <View style={styles.row}>
      <Pressable
        onPress={() => dispatch({ type: 'tap', now: Date.now(), sessionId })}
        disabled={state.kind === 'asking' || state.kind === 'sending'}
        accessibilityRole="button"
        accessibilityLabel={recording ? 'stop recording and send' : 'record a voice message'}
        style={[styles.mic, { backgroundColor: recording ? colors.fail : colors.card, borderColor: colors.border }]}
      >
        <Text style={{ color: recording ? '#fff' : colors.text, fontSize: 18 }}>
          {recording ? `■ ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
            : state.kind === 'sending' || state.kind === 'asking' ? '…' : '🎤'}
        </Text>
      </Pressable>
      {(state.kind === 'done' || state.kind === 'error') && (
        <Text accessibilityLiveRegion="polite" numberOfLines={3}
          style={[styles.status, { color: state.kind === 'error' ? colors.fail : colors.muted }]}>
          {state.message}
        </Text>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, padding: 12 },
  mic: { minWidth: 64, minHeight: 48, borderRadius: 24, borderWidth: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 16 },
  status: { flex: 1, fontSize: 13 },
});
```

The mic is at least 48 pt tall, the phone touch-target size. Check that the theme has `card`. If not, use the queue screen's background colour name.

- [ ] **Step 7: Mount the mic** in `app/terminal.tsx`'s `SessionView`, below the view and the status text: `<VoiceMic conn={conn} sessionId={sessionId} />` (import from `@/VoiceMic`).

- [ ] **Step 8: Run the tests, types**

Run: `cd mobile && npx jest && npx tsc --noEmit`
Expected: all PASS.

- [ ] **Step 9: Commit**

```bash
git add mobile/package.json mobile/package-lock.json mobile/app.json mobile/src/api.ts mobile/src/api.test.ts mobile/src/voiceState.ts mobile/src/voiceState.test.ts mobile/src/VoiceMic.tsx mobile/app/terminal.tsx
git commit -m "feat(mobile): talk to the Claude session on screen with the mic"
```

---

### Task 8: Docs and full verification

**Files:**
- Modify: `README.md` ("## Mobile app" section), `docs/superpowers/specs/2026-10-14-app-terminal-voice-design.md` (status line)

- [ ] **Step 1: README.** Under "## Mobile app", add a "Terminal and voice" subsection covering:
  - **When the button shows:** the owner token only, with serve run with `--terminal --voice`, and only while Claude runs directly in an eyeball terminal.
  - **What the view is:** read-only and passive, so the desktop never resizes. Pinch to zoom, drag to pan.
  - **Voice:** tap to record, tap to send, to the session on screen. It works over plain http on the tailnet (no secure-origin rule in a native app). Backgrounding the app discards an unsent recording.
  - **Limits:** Claude inside tmux or screen isn't detected. Shipping needs a new EAS build (native modules: `expo-audio`, `react-native-webview`).

  Match the README's prose style.
- [ ] **Step 2:** Change the spec's `Status:` line to `implemented`.
- [ ] **Step 3: Full verification**

Run: `uv run pytest -q && (cd web && npm test && npx tsc -b && npm run lint) && (cd mobile && npx jest && npx tsc --noEmit)`
Expected: all PASS.

- [ ] **Step 4: Commit**

```bash
git add README.md docs/superpowers/specs/2026-10-14-app-terminal-voice-design.md
git commit -m "docs: terminal view and voice in the mobile app"
```

(The controller files the eyeball tasks after the final review. EAS build: owner.)
