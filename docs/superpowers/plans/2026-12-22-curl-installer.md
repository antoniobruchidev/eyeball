# One-Command Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `curl … | bash` installs Eyeball on a clean Linux computer and walks the person through Claude Code, the repo manager, a first project, the phone and voice.

**Architecture:** A bash script checks the computer, gets `uv`, verifies and installs the released wheel, then hands over to `eyeball setup`. Setup is a set of small steps in Python that ask questions, look at the machine's real state, and change repos and settings through the running manager's loopback API, so its locks and checks apply. Repo servers and the manager learn to listen on Tailscale plus loopback only.

**Tech Stack:** Bash; Python 3.12+ standard library, FastAPI, uvicorn, pytest; React 19, vitest; QEMU for clean machines.

**Spec:** `docs/superpowers/specs/2026-12-22-curl-installer-design.md`

Three parts, each working alone: **1** listening on Tailscale only (Tasks 1–3), **2** `eyeball setup` and `eyeball uninstall` (Tasks 4–10), **3** the script, the release and the docs (Tasks 11–14).

## Global Constraints

- No new Python or web dependencies.
- Linux only. No step calls `systemctl` or `loginctl` itself: it goes through `runner.py`, so launchd can be added there.
- Never run as root. Every `sudo` command is shown whole, with its reason, and waits for a yes.
- Enter is always the safe answer: **no** for installing, using disk space, opening access, restarting repos with open terminals, or deleting.
- Every question is one plain sentence that says what it is for.
- A failed or declined phone or voice step never stops or undoes the install.
- No token, password, pairing code or login link in the log or in a command's arguments. The log is `<config dir>/setup.log`, mode 0600.
- Nothing falls back to listening more widely than the saved choice.
- Saved settings and `eyeball serve --host <address>` keep their meaning.
- Site address `https://antoniobruchi.dev/install/eyeball.sh`; source `https://github.com/antoniobruchidev/eyeball`; release `0.2.0`; transcribe `v0.2.0`.
- Official installers: `https://astral.sh/uv/install.sh`, `https://claude.ai/install.sh`, `https://tailscale.com/install.sh`. Each is named before it runs, downloaded over https to a private file, and run from there.
- `mobile/` is not modified.
- Tests never use the network, the real home, config folder, `systemctl`, `loginctl`, `sudo`, `tailscale`, `uv` or `claude`. Never start, stop or restart an `eyeball@*` or `eyeball-*` unit on this computer.
- Each user-visible change adds its `CHANGELOG.md` line under `[Unreleased]` in the same commit. Never rename that heading.
- No private project names, real host names or addresses in code, tests or docs. Use `my-app`, `my-box.example.ts.net`, `100.64.0.7`.

Backend tests: `uv run pytest`. Web: `cd web && npm ci`, `npm test`, `npm run build`.

## Review Focus

- **Tailscale off, late or gone while Eyeball runs:** the dashboard on this computer must keep answering; the phone works once Tailscale is back. (Task 1)
- **Setup run inside an Eyeball terminal:** it must not restart the repo that holds it. (Task 9)
- **`claude`, `uv` or `transcribe` installed a moment ago, not yet on this shell's `PATH`:** later steps and the repos must find them. (Tasks 5, 8)
- **A project folder with spaces, a `~`, a symlink, or that is already in the list:** it is used or explained, never a traceback. (Task 6)
- **A second run after Ctrl-C at any point:** it goes on from what is really there and repeats nothing. (Tasks 5–9, 11)

---

# Part 1: listening on Tailscale only

### Task 1: `serve --host tailscale`

**Files:**
- Modify: `src/eyeball/serving.py`, `src/eyeball/cli.py` (`_shown_host`, `_listeners`, `_tls_address`, `_choose_ports` call, `_window_url`, `cmd_serve`, `--host` help), `src/eyeball/api.py` (`_guard_names`, phone link hosts at ~1205)
- Test: `tests/test_serving.py` (new), `tests/test_cli.py`, `tests/test_api_phone_link.py`

**Interfaces:**
- Produces: `cli.TAILSCALE = "tailscale"`, a value of `host` everywhere a host is saved or passed.
- Produces: `cli._listeners(host, port, preview_port, tls_address)` returns only the two plain `127.0.0.1` listeners for `TAILSCALE`; `cli._tailnet_listeners(address: str, port: int, preview_port: int, tls: bool) -> list[Listener]` returns the two for the Tailscale address.
- Produces: `serving.LateServer(CascadeServer)`, whose `capture_signals` does nothing, and
  `async def serving.follow_tailnet(open_on: Callable[[str], list[tuple[LateServer, socket.socket]]], address: Callable[[], str | None], stopping: asyncio.Event, interval: float = 2.0) -> None`.

`follow_tailnet` looks for the address every `interval` seconds. For an address it does not serve yet it calls `open_on` and serves the result; an `OSError` from it is printed once per address and tried again. An old address stays open, so a changed or returning address needs no restart. When `stopping` is set it sets `should_exit` on all its servers and waits for them. A late server that ends by itself never ends the process. Late servers get `lifespan="off"`, and must not touch signal handlers: uvicorn restores them in nesting order, which servers started later would break.

- [ ] **Step 1: Write the failing tests** in `tests/test_serving.py`, with `127.0.0.2` standing in for the Tailscale address and free ports:

```python
async def test_loopback_answers_before_tailscale_is_there(served): ...      # address() -> None; GET 127.0.0.1 is 200, 127.0.0.2 refused
async def test_the_address_is_served_when_it_appears_late(served): ...      # None, None, "127.0.0.2"; then 200 on it
async def test_a_changed_address_is_added_without_a_restart(served): ...    # "127.0.0.2" then "127.0.0.3": both answer
async def test_a_port_taken_there_is_told_once_and_tried_again(served, capsys): ...
async def test_stopping_ends_the_late_servers_and_frees_their_ports(served): ...
async def test_a_late_server_that_ends_leaves_the_others_running(served): ...
def test_late_servers_leave_the_signal_handlers_alone(): ...                # signal.getsignal same before, during, after
```

  In `tests/test_cli.py`: `_listeners(TAILSCALE, 7317, 7318, None)` is exactly `[Listener("dashboard","127.0.0.1",7317,False), Listener("previews","127.0.0.1",7318,False)]`; `_window_url(TAILSCALE, 7317, False) == "http://127.0.0.1:7317"`; `needs_tailnet(TAILSCALE, tls)` is False for both values; `is_loopback(TAILSCALE)` is False, so sign-in is on. One subprocess test: `serve --host tailscale` with the address patched to `127.0.0.2` answers both ports on both addresses, asks a login on `127.0.0.2`, and exits 0 on one SIGINT with an open `/api/events` stream on `127.0.0.2`.
  In `tests/test_api_phone_link.py`: with `bind_host="tailscale"`, hosts are the allowed names, then the Tailscale address, and no other address of the machine; with no address, the answer holds the allowed names only. `_guard_names("tailscale", ["my-box.example.ts.net"])` holds the name and not `"tailscale"`.

- [ ] **Step 2: Run them, see them fail:** `uv run pytest tests/test_serving.py tests/test_cli.py tests/test_api_phone_link.py -q`
- [ ] **Step 3: Implement.** In `cmd_serve`, `run_all` starts `follow_tailnet` beside the servers for `TAILSCALE` and sets `stopping` before it waits for the pending servers. With a certificate, the late listeners are https and loopback stays plain. The start message for this host says `on this computer and over Tailscale` with the name or address, or `Tailscale is not connected; other devices can reach this once it is`.
- [ ] **Step 4: Run the same tests, then the whole suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: serve on Tailscale and this computer only`. Changelog, Added: "`eyeball serve --host tailscale` listens on Tailscale and on the computer itself, and on nothing else. It works on the computer while Tailscale is off."

### Task 2: the manager and its settings

**Files:**
- Modify: `src/eyeball/network.py` (`_check_host`, `check`, `_check_tls`), `src/eyeball/manager.py` (`_open`, `_listens_on`, `_url`, `_link_address`, `_serve`, `_serve_all`), `src/eyeball/manager_app.py` (`list_repos`, `_machine_settings`), `src/eyeball/adoption.py` (`_check_combination`, only if a unit with this host is refused)
- Test: `tests/test_network.py`, `tests/test_manager.py`, `tests/test_manager_api.py`, `tests/test_cli_managed.py`, `tests/test_pairall.py`

**Interfaces:**
- Consumes: `cli.TAILSCALE`, `cli._tailnet_listeners`, `serving.follow_tailnet`.
- Produces: `Network(host="tailscale")` is valid in `manager.json` and in `NetworkBody`; `GET /api/settings` and the `machine` object of `GET /api/repos` have `"tailscale": str | None`, this computer's Tailscale address now; `machine` also has `"network_host": str`, the host the running manager was started with.

- [ ] **Step 1: Write the failing tests**
  - `network.check(Network("tailscale"))` passes with and without an address; `"Tailscale"` and `"tail"` are refused as before.
  - `choose_network` with `tailscale` saved and no address returns it at once with no problem, without waiting.
  - A `last_good` of `0.0.0.0` never stands in for a saved `tailscale`.
  - The manager serves `127.0.0.1` at once and `127.0.0.2` (patched) later, and stops cleanly.
  - `_link_address` gives the first allowed name, else the Tailscale address, else None.
  - A managed repo with the machine's `tailscale` gets `args.host == "tailscale"`.
  - `pairall.collect` of two servers on `tailscale` gives the Tailscale name once.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the whole backend suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: the repo manager can listen on Tailscale only`

### Task 3: the choice on the manager page

**Files:**
- Modify: `web/src/manager/NetworkFields.tsx`, `network.ts`, `types.ts`, `MachineSettings.tsx`, `RepoSettings.tsx`, `ManagerApp.tsx`, `testSupport.ts`
- Test: `MachineSettings.test.tsx`, `RepoSettings.test.tsx`, `ManagerApp.test.tsx`

**Interfaces:**
- Consumes: `tailscale` and `network_host` from Task 2.
- Produces: under **Reach from other devices**, a radio group **Reachable from** with `Tailscale only` and `Every network this computer is on`, and `One address` only when the saved host is another address.

- [ ] **Step 1: Write the failing tests**
  - Turning the switch on from `127.0.0.1` selects `Tailscale only` and saves `host: 'tailscale'`.
  - A saved `0.0.0.0` shows `Every network…` selected; saving something else leaves the host unchanged.
  - A saved `100.64.0.7` shows `One address` with its field.
  - `Every network…` without a certificate shows: "Anyone on the same Wi-Fi, or on the internet if this computer has a public address, can see the login page, and the connection is not encrypted."
  - `Tailscale only` with `tailscale: null` shows: "Tailscale is not connected, so other devices cannot reach this computer yet."
  - The manager page shows that same sentence at the top when `network_host` is `tailscale` and `tailscale` is null, and not otherwise.
- [ ] **Step 2: Run them, see them fail:** `cd web && npm test`
- [ ] **Step 3: Implement**, with a `fieldset` and `legend` for the group.
- [ ] **Step 4: Run** `npm test`, `npm run build`, `npm run lint`. Expected: pass; the one known `UnlockPrompt.tsx` warning only.
- [ ] **Step 5: Commit** `feat(web): choose Tailscale only or every network`. Changelog, Added: "In the manager's Settings you can let other devices in over Tailscale only, which is now the first choice. Settings you saved stay as they are."

---

# Part 2: `eyeball setup` and `eyeball uninstall`

### Task 4: talking to the person and to the manager

**Files:**
- Create: `src/eyeball/guide/__init__.py`, `guide/person.py`, `guide/managerapi.py`, `tests/guide/__init__.py`, `tests/guide/fakes.py`
- Test: `tests/guide/test_person.py`, `tests/guide/test_managerapi.py`

(`eyeball/install/` already exists and is what `init` uses; this is a different thing.)

**Interfaces:**
- Produces in `person.py`:

```python
class Stop(Exception): ...        # str() is shown; setup ends with exit code 1
class GaveUp(Exception): ...      # str() is shown; this step ends, setup goes on
@dataclass(frozen=True)
class Result: code: int; out: str; err: str
class Person:
    def __init__(self, log: Path, stdin: TextIO, stdout: TextIO, run=subprocess.run): ...
    def say(self, text: str) -> None                      # terminal and log
    def show(self, text: str) -> None                     # terminal only: links, tokens
    def yes(self, question: str, default: bool = False) -> bool
    def ask(self, question: str, suggestion: str = "") -> str
    def ask_folder(self, question: str, suggestion: str = "") -> str   # Tab completion of folders
    def ask_secret(self, question: str) -> str            # not shown, never logged
    def run(self, argv: list[str], timeout: float = 60, private: bool = False) -> Result
    def attach(self, argv: list[str], env: dict[str, str] | None = None) -> int
    def sudo(self, why: str, argv: list[str]) -> int      # shows both, asks; GaveUp when declined
    def official_installer(self, what: str, url: str, shell: str, calls_sudo: bool) -> None
def find_program(name: str) -> str | None                 # ~/.local/bin first, then PATH
```

- Produces in `managerapi.py`: `class ManagerApi(port: int)` with `call(method: str, path: str, body: dict | None = None) -> dict`, raising `ApiError(status: int, detail: str, body: dict)`, and `wait_for(done: Callable[[dict], bool], seconds: float) -> dict | None`, which polls `GET /api/repos`. It uses `pairall._OPENER` and `DASHBOARD_HEADER`.

The model installer's `system.py` solves the same problems (Ctrl-C under sudo, echo off, masking). Read it; import nothing from it.

- [ ] **Step 1: Write the failing tests:** Enter gives the default; anything but y/yes/n/no asks again; the end of input raises `Stop`; a secret and `show` text are not in the log; a `private` command's output is not in the log; the log is 0600 from its first byte; a declined `sudo` runs nothing; `sudo` prints the whole command first; Ctrl-C in an attached command raises `KeyboardInterrupt`; `official_installer` refuses a non-https address and runs nothing after a failed download; `ManagerApi.call` turns `{"detail": …}` into `ApiError.detail` and ignores proxy variables.
- [ ] **Step 2: Run them, see them fail:** `uv run pytest tests/guide -q`
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: the parts the guided setup is made of`

### Task 5: Claude Code and the manager

**Files:**
- Create: `src/eyeball/guide/state.py`, `guide/claude.py`, `guide/service.py`, `guide/flow.py`
- Modify: `src/eyeball/cli.py` (the `setup` command), `src/eyeball/runner.py`
- Test: `tests/guide/test_claude.py`, `test_service.py`, `test_flow.py`, `tests/test_runner.py`

**Interfaces:**
- Produces in `state.py`:

```python
@dataclass
class Setup:
    person: Person; runner: Runner; book: RepoBook
    api: ManagerApi | None = None
    upgraded: bool = False; previous: str | None = None    # from the script
    restart_manager: bool = False
    restart_repos: set[str] = field(default_factory=set)
    works: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # what, how to add it
    in_eyeball_terminal: bool = False                      # EYEBALL_TERMINAL_SESSION is set
```

- Produces: every step module has `def run(s: Setup) -> None`; `flow.main(upgraded: bool, previous: str | None) -> int` runs `claude, service, project, phone, voice, finish` in that order.
- Produces on `Runner`: `boot_problem(self) -> tuple[str, list[str] | None] | None`: None when services start before a login; else why not, and the command that changes it (`["loginctl", "enable-linger", <account>]`), or None where nothing can.
- CLI: `eyeball setup [--upgraded] [--previous COMMAND]`; both are for the script and hidden from help.

- [ ] **Step 1: Write the failing tests**
  - Claude: found → one line, no question. Missing, Enter → skipped with how to add it. Yes → the official installer, then `claude` is found in `~/.local/bin` though this process's `PATH` lacks it, that folder is put first in `os.environ["PATH"]`, and `claude auth login` is attached. A failed sign-in is told and goes on.
  - `flow`: `PATH` holds `claude`'s folder before `manager.install()` is called.
  - Service: calls `manager.install()`, waits for an answer, sets `s.api`. A non-zero code raises `Stop` naming `eyeball setup` as how to go on. A running manager of another version, or `--upgraded`, sets `restart_manager`. `boot_problem` with a command → `sudo` with the reason "lets Eyeball start with the computer, before anybody logs in"; declined → in `skipped`. Without systemd → the summary says it does not start by itself.
  - Units of the person's own (`adoption.find_units`) → "You already run N Eyeball services of your own. The manager's page offers to move them." and nothing else.
  - `GaveUp` in a step goes on with the next; `KeyboardInterrupt` ends with 130 and "To go on, run: eyeball setup"; no terminal on stdin → exit 1 before any change; root → exit 1.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement.** With `--upgraded`, `flow` asks no question about parts that were never set up: they go to `skipped` directly.
- [ ] **Step 4: Run again, then the whole suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: eyeball setup sets up Claude Code and the manager`

### Task 6: the first project

**Files:**
- Create: `src/eyeball/guide/project.py`
- Test: `tests/guide/test_project.py`

**Interfaces:**
- Consumes: `POST /api/repos {path}` → `{slug, warnings, ports_changed}`; `POST /api/repos/{slug}/setup`; `POST …/start`; `PUT …/boot {on}`; `state` in the rows of `GET /api/repos`.
- Produces: the running project's slug is in `s.works` text; settings changed later put it in `s.restart_repos`.

- [ ] **Step 1: Write the failing tests** against a manager app on a loopback port with `manager_fakes`:
  - A repo already in the list → no question.
  - In a git repository, its root is suggested and Enter takes it; elsewhere, and in the home folder itself, nothing is suggested and Enter skips.
  - Before a change it says: "This adds Eyeball to the project's .mcp.json, .claude folder and .gitignore."
  - `~/my app`, a relative path, a trailing `/` and a symlink work; a missing folder or a file is explained and asked again.
  - Already set up for Eyeball → added and started without `setup`; changed ports are told.
  - Start fails → `GaveUp` with the last lines of its log; the project stays in the list.
  - No start at boot (`boot_supported` false) → `boot` is not called.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement.** Wait up to 30 seconds for `state == "running"`.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: eyeball setup starts a first project`

### Task 7: the phone

**Files:**
- Create: `src/eyeball/guide/phone.py`
- Modify: `src/eyeball/cli.py` (`cmd_terminal_password`: move the asking and saving to `termlock.PasswordFile` users can share)
- Test: `tests/guide/test_phone.py`, `tests/test_cli_terminal_password.py`

**Interfaces:**
- Consumes: `PUT /api/settings {"network": {...}}`, `{"terminal": true}`; `termlock.PasswordFile`, `termlock.MIN_LENGTH`; `tailscale status --json` → `BackendState`, `Self.DNSName`.
- Produces: `phone.done(s) -> bool`: other devices can reach the machine's settings, and a password is set.

- [ ] **Step 1: Write the failing tests**
  - The question is "Will you use Eyeball from your phone or another computer?"; without a display (`DISPLAY` and `WAYLAND_DISPLAY` unset) it adds "This computer has no screen, so that is how you would open the page."
  - Already open to other devices with a password → no question, settings untouched (`0.0.0.0`, a certificate, a `100.64.0.7`).
  - Tailscale missing: Enter → `GaveUp`, and no setting changed. Yes → official installer, told that it calls sudo itself.
  - `BackendState` other than `Running` → `sudo tailscale up` attached; still not running → `GaveUp`.
  - Password: too short or different → asked again with the reason; Enter → `GaveUp` "Without a terminal password other devices are not let in", and the network setting is unchanged.
  - Success saves exactly `{"host": "tailscale", "allowed_hosts": ["my-box.example.ts.net"], "tls_cert": null, "tls_key": null}`, keeping names already there after the Tailscale one, and sets `restart_manager` and every running repo in `restart_repos`.
  - No MagicDNS name → saved without a name; the address works.
  - The terminal question: "Turn on the terminal in your projects? It is how you talk to Claude from the phone, and it runs commands on this computer." Enter leaves it off.
  - It prints the phone's part, with the iPhone wording "ask Antonio for a TestFlight invite, at antoniobruchi.dev".
  - The password reaches neither the log nor any argument list.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement.** Order: Tailscale, password, network, terminal.
- [ ] **Step 4: Run again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: eyeball setup connects the phone over Tailscale`

### Task 8: voice

**Files:**
- Create: `src/eyeball/guide/voice.py`
- Modify: `src/eyeball/voice_setup.py` (split out `connect(...) -> str`, returning `"ready" | "loading" | "error" | "unreachable" | "failed"`; `run_voice_setup` keeps its texts and exit codes), `src/eyeball/cli.py`
- Test: `tests/guide/test_voice.py`, `tests/test_voice_setup.py`

**Interfaces:**
- Consumes: `voice_setup.connect`; `PUT /api/settings {"terminal": true, "voice": true}`; `find_program`.

- [ ] **Step 1: Write the failing tests**
  - "Do you want to talk to Claude by voice?" Enter → skipped, nothing changed.
  - Terminal off → one question that turns on both; no → `GaveUp`.
  - Something answers `/healthz` on transcribe's port → no install, only `connect`.
  - Not there: says about 500 MB for the small model and about 3 GB for the large one, then asks. With `/dev/kfd` it adds that typing `cpu` is the easy answer.
  - Install is `uv tool install git+https://github.com/antoniobruchidev/transcribe@v0.2.0` when `git` exists, else `uv tool install https://github.com/antoniobruchidev/transcribe/archive/refs/tags/v0.2.0.tar.gz`; then `transcribe setup --service`, both attached.
  - `transcribe` just installed and not on `PATH` is found and used.
  - `ready` and `loading` turn voice on and mark restarts; `error`, `unreachable` and `failed` leave it off and say why.
  - The token is in neither the log nor the output.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run again; `tests/test_voice_setup.py` passes with its existing assertions unchanged.**
- [ ] **Step 5: Commit** `feat: eyeball setup offers voice`

### Task 9: the end of setup, and upgrades

**Files:**
- Create: `src/eyeball/guide/finish.py`
- Test: `tests/guide/test_finish.py`, `tests/guide/test_flow.py`

**Interfaces:**
- Consumes: `POST /api/restart`, `machine.instance`; `POST /api/repos/{slug}/restart {confirm}` (409 with `sessions`); `GET /api/login-link`; `GET /api/devices`, `POST /api/devices/{id}/allow {name}`, `…/deny`; `SystemdManager.request_restart` for a manager too old to answer.

- [ ] **Step 1: Write the failing tests**
  - `restart_manager` → the manager restarts and a new `instance` answers within 30 seconds; a repo started in this run restarts without a question.
  - Repos that ran before are listed with their open terminals and asked about once: "Restart them now? Their open terminals end." Enter leaves them; the summary says the page has **Restart to apply** or **Restart to update**.
  - In an Eyeball terminal no repo restarts; the manager does; the summary gives "In a terminal outside Eyeball, run: eyeball setup".
  - After an upgrade whose manager does not answer: exit 1, where the log is, and the `--previous` command as given.
  - With a display: `xdg-open http://127.0.0.1:7307`, detached; if that fails, the address is printed.
  - No display, remote on: shows the login link with `show`, waits for a device, prints its name and address, asks "Let it in?"; yes → allow, no → deny and wait again; Enter-less Ctrl-C there still prints the summary. A device already waiting before the link was shown is also asked about.
  - No display, remote off: prints `ssh -L 7307:127.0.0.1:7307 -L 7317:127.0.0.1:7317 -L 7318:127.0.0.1:7318 <account>@<this computer>` with the first project's real ports.
  - Phone set up and a project running → "Click Connect phone and scan the code." No project → add one first, and why.
  - The summary lists what works, what was skipped with how to add it, how to upgrade (the `curl` command) and `eyeball uninstall`.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Add the interruption test** in `test_flow.py`: for each step, raise `KeyboardInterrupt` in it, run `flow.main` again with the same answers, and assert the same end state as one uninterrupted run and no repeated `POST /api/repos`.
- [ ] **Step 5: Run the whole suite.** Expected: PASS.
- [ ] **Step 6: Commit** `feat: eyeball setup ends with the page open`. Changelog, Added: "`eyeball setup` walks you through Claude Code, the repo manager, your first project, the phone and voice. Run it again to add what you skipped."

### Task 10: `eyeball uninstall`

**Files:**
- Create: `src/eyeball/guide/uninstall.py`
- Modify: `src/eyeball/install/setup.py` (add `run_remove(root: Path, keep_data: bool = True) -> list[str]`), `src/eyeball/runner.py` (`SystemdRunner.remove_template() -> bool`), `src/eyeball/cli.py`
- Test: `tests/guide/test_uninstall.py`, `tests/test_install.py`, `tests/test_runner.py`

**Interfaces:**
- Consumes: `adoption.find_units`, `adoption.record_path`, `hostservers.live`, `manager.uninstall`, the runner's `stop` and `set_boot`.
- Produces: `run_remove` undoes what `run_init` wrote and returns one sentence per action.

- [ ] **Step 1: Write the failing tests**
  - `run_init` then `run_remove` on a repo with other MCP servers, hooks, permissions and variables gives back the same JSON content; empty containers that `init` made are removed; a hook the person added with `eyeball` in a longer command stays and is named.
  - An unreadable `.mcp.json` is skipped loudly and unchanged.
  - A `SKILL.md` that differs from this version's is moved to `.eyeball/SKILL.md.kept`, never over an existing file; an identical one is deleted; other files in the skill folder stay.
  - The `.gitignore` line stays while `.eyeball/` does.
  - Uninstall stops before any change, with what to do, when: a unit of the person's own runs Eyeball (names it, `systemctl --user disable --now <unit>`); a server started by hand runs; an adoption record exists; it runs in an Eyeball terminal.
  - It lists every step and asks once; Enter changes nothing.
  - After yes: repos stopped and off at boot, template and manager units removed, each listed repo cleaned (a missing folder is told), `transcribe token revoke eyeball` and `transcribe.json` deleted, then `uv tool uninstall eyeball` last. A failure before that last step keeps the tool and exits 1.
  - Installed from a folder by a developer: the same, and it names the folder, which stays.
  - It says that repos set up with `eyeball init` but never added can't be found.
  - The second question lists every `.eyeball` folder and the config folder and deletes them only for the typed word `delete`; a symlinked `.eyeball` is unlinked, never followed.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run the whole suite.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: eyeball uninstall`. Changelog, Added: "`eyeball uninstall` removes Eyeball from the computer and from the projects in the manager. Your checks and history stay unless you type `delete`."

---

# Part 3: the script, the release, the docs

### Task 11: `scripts/install.sh`

**Files:**
- Create: `scripts/install.sh`
- Test: `tests/test_install_sh.py`

**Interfaces:**
- Consumes: release files `eyeball-<version>-py3-none-any.whl`, `constraints.txt`, `SHA256SUMS`; `eyeball setup --upgraded --previous …`.
- Produces: a line `VERSION="0.2.0"` that Task 12 checks.

The model installer's `scripts/install.sh` and its test are the model for the terminal, the lock, Ctrl-C and the made-up computer. `EYEBALL_TEST_ROOT` counts only when that folder holds `.eyeball-test-root`.

- [ ] **Step 1: Write the failing tests**, with the script on stdin, a pseudo-terminal, and a `PATH` of stand-ins:
  - Cut off at every tenth line, it runs no command.
  - Root, no terminal, a second copy, macOS, musl, `armv7l`, under 1 GB free, no `curl`: each explains itself, exits 1 and changes nothing. Another glibc Linux goes on after "isn't tested". No systemd user session goes on.
  - No `uv`: named with its address; Enter stops with how to continue; yes runs it, and `~/.local/bin/uv` is used though not on `PATH`.
  - Fresh: downloads three files, checks both sums, runs `uv tool install --force --python 3.13 --constraints constraints.txt <wheel>`, then `uv tool update-shell`, then `eyeball setup` with the terminal as stdin, by the full path from `uv tool dir --bin`.
  - A wrong or missing checksum installs nothing. An interrupted download is never used.
  - From `uv-receipt.toml`: an older release asks to upgrade and passes `--upgraded --previous "uv tool install --force https://github.com/antoniobruchidev/eyeball/releases/download/v<old>/eyeball-<old>-py3-none-any.whl"`; a folder or git source is named, says that checks, history and settings stay, Enter stops, and `--previous` installs that source again; the same release goes straight to `setup`; a newer one stops.
  - An `eyeball` on `PATH` that uv did not install is named, and the script stops.
  - Every failure after the first change ends with the command to run again.
- [ ] **Step 2: Run them, see them fail:** `uv run pytest tests/test_install_sh.py -q`
- [ ] **Step 3: Implement.** Before `uv tool install` it says that this can take a few minutes, and lets uv show its progress.
- [ ] **Step 4: Run again, and** `bash -n scripts/install.sh`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: install Eyeball with one command`

### Task 12: making a release

**Files:**
- Create: `scripts/build-release.sh`
- Modify: `pyproject.toml`, `uv.lock`, `web/package.json`, `web/package-lock.json` (version `0.2.0`), `.gitignore` (`/dist-release/`)
- Test: `tests/test_release.py`

**Interfaces:**
- Produces: `scripts/build-release.sh X.Y.Z` writes `dist-release/` with the wheel, `constraints.txt` (`uv export --frozen --no-dev --no-emit-project --no-hashes`) and `SHA256SUMS` naming both. It uploads and tags nothing.

- [ ] **Step 1: Write the failing tests:** the versions in `pyproject.toml`, `web/package.json` and `scripts/install.sh` are equal; the script refuses a different version, uncommitted changes, and a tag `vX.Y.Z` that is not `HEAD`; it builds from `git archive`, so an untracked file never gets in; with stand-ins for `npm` and `uv`, `SHA256SUMS` matches the files and a wheel without `eyeball/static/manager.html` is refused.
- [ ] **Step 2: Run them, see them fail**
- [ ] **Step 3: Implement**
- [ ] **Step 4: Run it for real** in a scratch clone; install the wheel with its constraints into a temporary `UV_TOOL_DIR` and run `eyeball --help`. Expected: usage text.
- [ ] **Step 5: Run the whole suite and commit** `build: make the files of a release`

### Task 13: docs

**Files:**
- Create: `docs/installing.md`
- Modify: `README.md`, `docs/manager.md`, `docs/remote-access.md`, `docs/serving.md`, `docs/tls.md`, `docs/security.md`, `docs/voice-input.md`, `docs/mobile-app.md`, `docs/development.md`, `FILETREE.md`, `CHANGELOG.md`

- [ ] **Step 1: Write.** The README's Installation section leads with the command, says what it does in three lines and that it can be read first, and moves the clone steps under "From source". `docs/installing.md` covers supported systems, each question, running it again, upgrading, going back, uninstalling, and what is written where. "Why not a specific address" in `remote-access.md` now recommends `--host tailscale`. "There is no preview build for iOS" becomes "On an iPhone, ask Antonio for a TestFlight invite". Fix the known inexact sentence on spare ports in `docs/manager.md` (~line 139).
- [ ] **Step 2: Check** that every relative link and heading anchor in the changed files resolves, and that every command shown exists in `eyeball --help`.
- [ ] **Step 3: Commit** `docs: install with one command`. Changelog, Added: "Install or upgrade Eyeball with one command from antoniobruchi.dev. You no longer need Node or a copy of the source."

### Task 14: clean machines

**Files:**
- Create: `scripts/vm-test.sh`, `scripts/vm_test_driver.py`
- Test: `tests/test_vm_test_driver.py` (the driver's own logic, without a machine)

Model: the same two files of the model installer. Machines are official cloud images, throwaway, without access to this computer or its network. Store in `VM_TEST_DIR`, default `~/.cache/eyeball-vm`. At most two at a time, 4 GB of memory each.

- [ ] **Step 1: Write the driver and its tests.** It serves scratch releases `0.2.0` and `0.2.1`, and a `0.2.2` whose manager does not start, to the machine alone.
- [ ] **Step 2: Scenarios,** each asserting on the machine itself:
  - `install`: every optional step declined; page answers on 7307, project on its port; nothing listens beyond `127.0.0.1`.
  - `reboot`: manager and project answer before any login.
  - `interrupt`: Ctrl-C during the download, during `uv tool install` and at each question; then a full run.
  - `upgrade`: to 0.2.1 with checks and settings kept; to 0.2.2, where the printed `--previous` command brings 0.2.1 back.
  - `uninstall` and `reinstall`: kept data is found again.
  - `tailscale-only`: with a dummy interface holding `100.64.0.7` and a route to `100.100.100.100`, the ports answer there and on loopback and are refused on the machine's other address; remove and add the interface while it runs.
- [ ] **Step 3: Run** all scenarios on `ubuntu-24.04`, `ubuntu-26.04`, `debian-12` and `debian-13`, two machines at a time. Expected: every scenario passes; keep the logs' path for the report.
- [ ] **Step 4: Fix what they find,** each with a test in the normal suite where one can catch it.
- [ ] **Step 5: Commit** `test: try the installer on clean machines`
- [ ] **Step 6: Write the person's checks** in the task report, to be filed as Eyeball tasks after the owner installs: Claude sign-in, Tailscale sign-in, phone pairing and a reply by voice on a virtual machine; the manager page's new choice; a real phone with Tailscale turned off and on.

---

## After the plan (each needs the owner's yes)

Merge; run the manager on the owner's computer and pass its checks; tag and publish `v0.2.0` with the three release files; check Android build 1.0.0 against it; hand the site session `scripts/install.sh`, the tag, the command, the supported systems and the APK. Arm64 is built the same way but has no virtual machine here: say so in the handover unless it was tried.
