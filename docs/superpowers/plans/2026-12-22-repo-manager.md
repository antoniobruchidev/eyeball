# Repo Manager Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One manager per machine that adds, sets up, runs and opens repos, with one owner token and one device list for all of them.

**Architecture:** Machine state (owner token, owner devices, repo list) lives in `~/.config/eyeball` and is used directly by every eyeball process, so repo servers work with no manager running. The manager is a separate small FastAPI server with its own page; repos keep their own servers and ports, started through systemd or as detached processes.

**Tech Stack:** Python 3.12, FastAPI, uvicorn, sqlite3, pytest; React 19, Vite, vitest.

**Spec:** `docs/superpowers/specs/2026-12-22-repo-manager-design.md`

The plan has three parts. Each ends in something that works and can merge alone: **1** shared sign-in (Tasks 1–4), **2** the manager (Tasks 5–11), **3** adoption and docs (Tasks 12–15).

## Global Constraints

- No new Python or web dependencies.
- Machine state is under `termlock.config_dir()`; directory 0700, files 0600 from the first byte, replaced atomically.
- Manager port is `7307`; it fails if taken, never moves.
- `eyeball serve` by hand must keep working with no manager and no `manager.json`.
- No action deletes a repo's `.eyeball/`.
- The manager accepts the owner token only. Tester and probe tokens are refused at its login.
- Remote callers need a current terminal unlock for every manager action except reading the repo list, Deny and Forget. Loopback is never asked.
- Locked responses keep today's shapes: 403 `{locked:true}`, 403 `{no_password:true}`, 423 `{locked_out:true}` (via `TerminalLocked`).
- `mobile/` is not modified. Its cookies are the bare names `eyeball_remote` and `eyeball_device`.
- Tests never call the real `systemctl`, `loginctl` or `busctl` and never touch the real config directory (`tests/conftest.py` already redirects `$XDG_CONFIG_HOME`). Never start, stop or restart an `eyeball@*` unit while building: that ends the session doing the work.
- Every user-visible change adds its `CHANGELOG.md` line under `[Unreleased]` in the same commit. Lines are given in the tasks.
- No private project names, real host names or IPs in code, tests or docs. Use `my-app`, `my-box.example.ts.net`.

Run backend tests with `uv run pytest`, web tests with `cd web && npm test`, and before the first web task `cd web && npm ci`.

## Review Focus

1. The manager dies halfway through adopting a service: on its next start the old service comes back, not neither. → Task 13 `test_interrupted_adoption_is_rolled_back_at_startup`.
2. A repo folder is moved, deleted or on an unmounted disk: its row says "folder missing", the rest of the page works. → Task 8 `test_missing_folder_does_not_break_the_list`.
3. `manager.json` is hand-edited into invalid JSON: the manager says so and refuses to write, never replacing the list with an empty one. → Task 5 `test_corrupt_file_is_never_overwritten`.
4. Two repos have the same configured ports, or the same folder name: distinct slugs, and a free pair for the second. → Task 5 `test_same_folder_name_gets_a_number`, `test_clashing_ports_are_replaced`.
5. Folder paths with spaces, `%`, quotes or non-ASCII letters: they can be added and started. → Task 5 `test_slug_is_safe_for_systemd`, Task 6 `test_managed_serve_runs_in_an_awkward_path`.

## File Structure

| File | Responsibility |
|---|---|
| `src/eyeball/machine.py` | Owner token, machine id, `host.sqlite`, import of a repo's owner devices |
| `src/eyeball/machinegate.py` | Owner devices machine-wide, tester/probe per repo, behind the `DeviceGate` interface |
| `src/eyeball/access.py` | Unlock dependencies and the device, token and unlock routes, shared by both apps |
| `src/eyeball/repobook.py` | `manager.json`: machine settings, repo list, slugs, ports |
| `src/eyeball/network.py` | Checking network settings |
| `src/eyeball/runner.py` | Start and stop through systemd or detached processes |
| `src/eyeball/catalogue.py` | State and counts of each listed repo |
| `src/eyeball/manager_app.py` | The manager's HTTP API |
| `src/eyeball/manager.py` | The manager process and its CLI commands |
| `src/eyeball/adoption.py` | Reading, moving and rolling back existing units |
| `web/manager.html`, `web/src/manager/` | The manager page |

---

# Part 1: shared sign-in

### Task 1: Machine state

**Files:**
- Create: `src/eyeball/machine.py`
- Modify: `src/eyeball/config.py` (`find_dir`)
- Test: `tests/test_machine.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `termlock.config_dir()`, `termlock.FailureLedger`, `store.connect`, `config.server_id`.
- Produces:
  - `class Machine(dir: Path | None = None)` (default `config_dir()`), with `dir: Path`, `db: Path` (`host.sqlite`), `id: str`
  - `Machine.token() -> str`: creates on first use; re-reads when the file's `(st_ino, st_mtime_ns, st_size)` changes
  - `Machine.rotate_token() -> str`: also sets `legacy_off` and `owner_changed`
  - `Machine.legacy_allowed() -> bool`
  - `Machine.changes() -> int`, `Machine.bump(owner_changed: bool = False) -> None`
  - `Machine.import_repo(eyeball_dir: Path) -> int` (rows copied)

`host.sqlite` tables: `devices` (reuse `store._DEVICES_TABLE`), `pair_codes(code_hash TEXT PRIMARY KEY, expires REAL)`, `imported(server_id TEXT PRIMARY KEY, at TEXT)`, `meta(key TEXT PRIMARY KEY, value TEXT)` holding `changes`, `owner_changed`, `legacy_off`.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_instances_share_one_token_and_id():
    a, b = Machine(), Machine()
    assert a.token() == b.token() and a.id == b.id
    assert stat.S_IMODE((a.dir / "remote_token").stat().st_mode) == 0o600
    assert stat.S_IMODE(a.db.stat().st_mode) == 0o600

def test_parallel_first_use_agrees_on_one_token():
    with ThreadPoolExecutor(16) as pool:
        assert len(set(pool.map(lambda _: Machine().token(), range(16)))) == 1

def test_rotation_is_seen_by_the_other_instance():
    a, b = Machine(), Machine()
    b.token(); before = b.changes()
    new = a.rotate_token()
    assert b.token() == new
    assert b.changes() > before and not b.legacy_allowed()

def test_import_copies_owner_rows_once(repo_with_devices):   # allowed + denied owner, one tester
    m = Machine()
    assert m.import_repo(repo_with_devices) == 2
    assert m.import_repo(repo_with_devices) == 0
    assert states(m) == {"Phone": "allowed", "Old laptop": "denied"}   # secret hashes equal the originals

def test_import_after_an_owner_change_arrives_pending(repo_with_devices):
    m = Machine(); m.bump(owner_changed=True)
    m.import_repo(repo_with_devices)
    assert states(m) == {"Phone": "pending", "Old laptop": "denied"}

def test_import_carries_a_lockout(repo_with_devices):
    # five failures under "<server_id>:<device id>" -> is_locked_out("<machine id>:<device id>")

# test_config.py
def test_find_dir_ignores_a_folder_that_is_not_a_repo(tmp_path):
    (tmp_path / ".eyeball" / "commands").mkdir(parents=True)
    (tmp_path / "proj").mkdir()
    assert config.find_dir(tmp_path / "proj") is None

@pytest.mark.parametrize("marker", ["config.json", "db.sqlite"])
def test_find_dir_accepts_either_marker(tmp_path, marker): ...   # == tmp_path / ".eyeball"
```

- [ ] **Step 2:** Run `uv run pytest tests/test_machine.py tests/test_config.py -q`. Expected: import error for `eyeball.machine`, and the `find_dir` test fails.
- [ ] **Step 3:** Implement. Create the token and id files by writing a temporary file and `os.link`-ing it into place, so the loser of a race reads the winner's value. Do the import in one `BEGIN IMMEDIATE` transaction with `INSERT OR IGNORE` on `secret_hash`.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: all pass. Existing tests that make a bare `.eyeball/` and rely on `find_dir` get `store.init_db` or a `config.json`; do not loosen `find_dir`.
- [ ] **Step 5:** Commit: `feat: machine-wide owner token and device store`. Changelog, Fixed: "A stray `.eyeball` folder in your home directory no longer makes every folder under it look like an Eyeball repo."

### Task 2: One owner token across servers

**Files:**
- Modify: `src/eyeball/remoteauth.py` (`Keyring`, `RemoteAuthMiddleware`)
- Test: `tests/test_keyring.py`, `tests/test_cookie_scope.py`, `tests/test_shared_signin.py` (create)

**Interfaces:**
- Consumes: `Machine` (Task 1).
- Produces:
  - `Keyring(eyeball_dir: Path | None, owner: str | None = None, tester=None, probe=None, machine: Machine | None = None)`. With `machine`, owner comes from it; without, behaviour is exactly today's.
  - `Keyring.cookie_for(kind: str) -> str`, `Keyring.device_cookie_for(kind: str) -> str`: `eyeball_remote_m<machine id>` / `eyeball_device_m<machine id>` for owner with a machine, today's names otherwise
  - `Keyring.identify(scope) -> str | None`: tries machine, repo, then bare cookie; first one that carries a role wins
  - `Keyring.login_cookie(supplied: bytes) -> tuple[str, str] | None`: name and value to set

A legacy token is the content of `<eyeball_dir>/remote_token` when that file exists and `machine.legacy_allowed()`. It is never created any more.

- [ ] **Step 1: Write the failing tests** in `test_shared_signin.py`, with a helper that builds repo apps `a` and `b` sharing one `Machine`:

```python
def test_one_login_covers_both_servers():          # /login?token=<machine token> on a -> that cookie is owner on b
def test_legacy_token_is_owner_on_its_own_repo_only():   # a: owner, b: 303 to /login
def test_legacy_login_does_not_hand_out_the_machine_token():
    # /login?token=<legacy> on a sets eyeball_remote_<server_id>=<legacy>, and the machine token is nowhere in the response
def test_rotate_ends_legacy_and_old_tokens_everywhere():
def test_bare_cookie_still_works_for_the_app():    # machine token and legacy token, both as eyeball_remote
def test_owner_wins_over_a_tester_cookie_in_the_same_jar():
def test_tester_token_equal_to_the_machine_token_is_refused():   # ValueError
def test_rotating_from_the_browser_refreshes_the_machine_cookie():
```

- [ ] **Step 2:** Run `uv run pytest tests/test_shared_signin.py -q`. Expected: FAIL, `Keyring` has no `machine`.
- [ ] **Step 3:** Implement. For an owner's device secret, read the machine cookie, then the repo's, then the bare one, so browsers approved before this version stay approved. The rotate route in `api.py` uses `cookie_for(kind)`. All comparisons stay in bytes.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: all pass, with `test_cookie_scope.py` and `test_keyring.py` unchanged.
- [ ] **Step 5:** Commit: `feat: servers accept one machine-wide owner token`.

### Task 3: One approval per device

**Files:**
- Create: `src/eyeball/machinegate.py`
- Modify: `src/eyeball/devices.py` (make push-token deletion and pair-code storage overridable methods `_drop_push(conn, ids)`, `_consume_pair(...)`, `mint_pairing()`)
- Test: `tests/test_machinegate.py`

**Interfaces:**
- Consumes: `DeviceGate`, `Machine`.
- Produces: `class MachineGate(machine: Machine, repo_db: Path | None, clock=time.time)` with every public method of `DeviceGate` (`check`, `list`, `returns`, `allow`, `deny`, `forget`, `forget_kind`, `mint_pairing`, `track`, `close_streams`, `fingerprint`, `set_on_waiting`, `set_on_forget`), plus `poll() -> None` and `async watch(seconds: float = 1.0) -> None`. `repo_db=None` is the manager: owner only.
- `list()` rows gain `count: int`. Allowed owner rows with equal `(name, user_agent)` are one row carrying the newest id and latest `last_seen`; all other rows have `count` 1.

- [ ] **Step 1: Write the failing tests**

```python
def test_owner_approval_on_one_repo_holds_on_another():
def test_tester_approval_stays_in_its_repo():
def test_pair_code_minted_by_one_process_works_once_in_another():
def test_pair_code_expires():
def test_forget_from_another_process_cuts_streams_after_poll():
    # gate_b.track(id, closer); gate_a.forget(id); gate_b.poll() -> closer called once, on_forget called with id
def test_deny_from_another_process_cuts_streams_after_poll():
def test_forget_removes_push_tokens_in_every_repo_after_poll():
    # tokens of tester devices and tokens with NULL device_id survive
def test_push_tokens_of_a_device_forgotten_while_stopped_go_at_startup():
def test_allowed_rows_of_one_phone_are_one_entry_and_forget_removes_all():
def test_waiting_rows_are_never_grouped_and_allow_admits_only_one():
    # two pending rows with equal name and user agent: allow(first) leaves the second pending
def test_allow_deny_forget_bump_owner_changed_only_for_removals():  # allow does not set owner_changed
```

- [ ] **Step 2:** Run `uv run pytest tests/test_machinegate.py -q`. Expected: import error.
- [ ] **Step 3:** Implement by routing on kind to two `DeviceGate`s: owner on `machine.db`, tester/probe on `repo_db`. Ids route by looking up `machine.db` first. Consume a code with `DELETE FROM pair_codes WHERE code_hash = ? AND expires > ?` and check `rowcount == 1`. `poll` acts only when `machine.changes()` moved.
- [ ] **Step 4:** Run `uv run pytest tests/test_machinegate.py tests/test_devices.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: owner devices are approved once per machine`.

### Task 4: Wire it into serve, with the lock on every remote server

**Files:**
- Create: `src/eyeball/access.py`
- Modify: `src/eyeball/api.py`, `src/eyeball/cli.py` (`cmd_serve`, token helpers and help text), `web/src/types.ts`, `web/src/components/DevicesPanel.tsx`
- Test: `tests/test_access_lock.py` (create), `tests/test_shared_signin.py`, `tests/test_services_lock_api.py`, `tests/test_cli_tls.py`, `web/src/components/DevicesPanel.test.tsx`

**Interfaces:**
- Produces in `access.py`:
  - moved from `api.py` and re-exported there under the same names: `DASHBOARD_HEADER`, `TerminalLocked`, `_from_the_dashboard`, `_unlock_key`, `_unlock_required`, `_device_action_unlock_required`, `_services_unlock_required`, `_touch_unlock`, `_sweep_unlocks`
  - `install_access_routes(app: FastAPI, *, keyring, devices, lock, on_lockout: Callable[[], None]) -> None`: the `/api/devices*`, `/api/tokens/{kind}/rotate`, `/api/terminal/unlock` and `/api/terminal/lock` routes with unchanged paths and bodies, and the `TerminalLocked` handler
- `create_app(..., machine: Machine | None = None)`: with a machine, the lock is `TerminalLock.default(machine.id)`, so wrong passwords count per device for the whole machine.

- [ ] **Step 1: Write the failing tests**

```python
# test_access_lock.py: app with keyring and gate, terminal=False, remote device admitted
@pytest.mark.parametrize("call", ["allow", "rotate", "phone_link", "service_start", "env_read"])
def test_remote_action_without_a_terminal_needs_the_password(call):
    # no password set -> 403 no_password; set -> 403 locked; after unlock -> not 403
def test_unlock_route_exists_without_the_terminal():
def test_config_reports_the_lock_without_the_terminal():   # terminal False, terminal_lock "required"
def test_loopback_is_never_asked():
def test_deny_and_forget_need_no_password():
def test_wrong_passwords_count_across_repos():   # 3 on a, 2 on b -> locked out on both
```

In `test_shared_signin.py` add `test_two_real_servers_share_signin_and_forget`: two `eyeball serve --host <non-loopback>` subprocesses with one `$XDG_CONFIG_HOME` (copy the harness in `test_cli_tls.py`), approve on the first, 200 on the second, open `/api/events` on the second, forget on the first, stream ends within 3 s.

Add `test_a_repo_from_0_1_0_keeps_its_phone`: a `db.sqlite` with an allowed owner device plus `.eyeball/remote_token`, started once; bare cookies with the old token and secret get 200.

`DevicesPanel.test.tsx`: a row with `count: 10` shows "10 repos" after the name; `count: 1` shows nothing extra.

- [ ] **Step 2:** Run both suites on these files. Expected: FAIL (no unlock route without a terminal).
- [ ] **Step 3:** Implement. `app.state.terminal_lock` exists when `terminal or keyring is not None`. In `cmd_serve`, a non-loopback host builds `Machine()`, calls `import_repo`, then `Keyring(..., machine=...)` and `MachineGate`; the lifespan runs `gate.watch()`. `test_services_ungated_without_terminal` becomes gated: the spec changes this on purpose. `test_cli_tls.py` reads the token from the machine directory.
- [ ] **Step 4:** Run `uv run pytest -q` and `cd web && npm test`. Expected: all pass.
- [ ] **Step 5:** Commit: `feat: one owner sign-in for every repo on a machine`. Changelog, Changed:
  - "One owner token and one device approval now cover every repo on the machine. Phones that are already connected keep working until you rotate the token."
  - "Remote devices need the terminal password to approve devices, rotate tokens, connect a phone or control services, even when the terminal is off."

---

# Part 2: the manager

### Task 5: The repo list and settings

**Files:**
- Create: `src/eyeball/repobook.py`
- Test: `tests/test_repobook.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class Network:
    host: str = "127.0.0.1"
    allowed_hosts: tuple[str, ...] = ()
    tls_cert: str | None = None
    tls_key: str | None = None

@dataclass(frozen=True)
class MachineSettings:
    network: Network = Network()
    terminal: bool = False
    voice: bool = False
    last_good: Network | None = None

@dataclass(frozen=True)
class Repo:
    slug: str
    path: str
    at_boot: bool = False
    tester: bool = False
    probe: bool = False
    env: dict[str, str] = field(default_factory=dict)
    network: Network | None = None      # None: the machine's
    terminal: bool | None = None
    voice: bool | None = None

@dataclass(frozen=True)
class Book:
    settings: MachineSettings
    repos: tuple[Repo, ...]

class Corrupt(Exception): ...

class RepoBook:
    def __init__(self, dir: Path | None = None): ...
    def read(self) -> Book: ...                              # missing file -> defaults
    def update(self, fn: Callable[[Book], Book]) -> Book: ...   # flock + atomic replace
    def add(self, path: Path) -> tuple[Repo, list[str]]: ...    # repo, warnings
    def remove(self, slug: str) -> None: ...
    def assign_ports(self, slug: str) -> tuple[int, int]: ...
    def fingerprint(self, slug: str | None) -> str: ...      # effective settings; None = the manager's
```

- [ ] **Step 1: Write the failing tests**

```python
def test_round_trip_keeps_every_field(): ...
def test_corrupt_file_is_never_overwritten():     # read() and update() raise Corrupt; bytes unchanged
def test_unknown_keys_survive_an_update():        # a newer version's key is still in the file
def test_parallel_updates_lose_nothing():         # 20 threads adding 20 folders -> 20 repos
def test_same_folder_name_gets_a_number():        # x/app, y/app -> "app", "app-2"
@pytest.mark.parametrize("name,slug", [("My App", "my-app"), ("50% off", "50-off"), ("caffè", "caffe"), ("日本", "repo")])
def test_slug_is_safe_for_systemd(name, slug): ...   # always matches [a-z0-9][a-z0-9_-]*
def test_add_resolves_symlinks_and_refuses_a_repeat(): ...   # ValidationError "already in the list"
def test_add_refuses_root_home_a_file_and_a_read_only_folder(): ...
def test_add_warns_without_git_and_inside_another_repo(): ...
def test_existing_ports_are_kept(): ...
def test_clashing_ports_are_replaced(): ...       # both on 7317 -> second gets 7327/7328 in its config.json
def test_ports_in_use_are_skipped(): ...
def test_fingerprint_changes_with_an_inherited_machine_setting(): ...
```

- [ ] **Step 2:** Run `uv run pytest tests/test_repobook.py -q`. Expected: import error.
- [ ] **Step 3:** Implement. Ports are read from and written to the repo's config through `config.load` / `config.save`; candidates are 7317, 7327, …; a pair is free when no other listed repo has either port and both bind on `127.0.0.1`.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: the machine's list of repos and settings`.

### Task 6: `eyeball serve --managed <slug>`

**Files:**
- Modify: `src/eyeball/hostservers.py`, `src/eyeball/cli.py`, `src/eyeball/api.py` (`/api/config`), `web/src/App.tsx`, `web/src/types.ts`
- Test: `tests/test_hostservers.py`, `tests/test_cli_managed.py` (create), `tests/test_api.py`, `web/src/components/AllReposLink.test.tsx` (create, with the component)

**Interfaces:**
- `hostservers.Entry(repo, port, pid, path="", slug="", version="", settings="", remote=False, secure=False)`; `register(repo, port, pid=None, **extra)`. Files without the new keys still read.
- `hostservers.register_manager(port, version, settings)`, `unregister_manager()`, `manager() -> Entry | None`: file `<config dir>/manager-running.json`, outside `servers/` so pair-all never lists it.
- `cli.managed_args(book: RepoBook, slug: str) -> argparse.Namespace`: the namespace `cmd_serve` takes, `no_window=True`.
- `cli.wait_for_tailnet(timeout=180.0, interval=2.0, sleep=time.sleep) -> bool`
- `cli.eyeball_version() -> str`: `importlib.metadata.version("eyeball")`
- `/api/config` gains `manager_port: int | None`, only for the owner.

- [ ] **Step 1: Write the failing tests**

```python
def test_old_registry_files_still_read(): ...
def test_managed_args_merge_machine_and_repo(): ...   # repo override wins, None inherits, whole Network overrides
def test_managed_applies_env_before_starting(): ...   # SHELL and PATH from Repo.env in os.environ
def test_unknown_slug_exits_1_with_a_message(): ...
def test_waits_for_the_tailnet_only_with_tls_or_a_tailnet_host(): ...
def test_managed_cannot_be_mixed_with_other_serve_flags(): ...   # exit 1
def test_managed_serve_runs_in_an_awkward_path():     # subprocess, folder "my app 50% 'x' è"; registry entry has slug, path, version, settings
def test_config_names_the_manager_port_for_the_owner_only(): ...
```

`AllReposLink`: with `manager_port: 7307` on `https://my-box.example.ts.net:7317` renders a link "All repos" to `https://my-box.example.ts.net:7307/`; with `null` renders nothing.

- [ ] **Step 2:** Run the named files. Expected: FAIL.
- [ ] **Step 3:** Implement; hide `--managed` from `--help` with `argparse.SUPPRESS`.
- [ ] **Step 4:** Run `uv run pytest -q` and `cd web && npm test`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: serve a listed repo with its saved settings`.

### Task 7: Starting and stopping

**Files:**
- Create: `src/eyeball/runner.py`
- Test: `tests/test_runner.py`

**Interfaces:**

```python
class Runner(Protocol):
    boot_supported: bool
    def start(self, slug: str) -> None: ...
    def stop(self, slug: str) -> None: ...
    def restart(self, slug: str) -> None: ...
    def set_boot(self, slug: str, on: bool) -> str | None: ...  # a command for the user to run, or None
    def state(self, slug: str) -> str: ...      # "active" | "starting" | "failed" | "inactive"
    def log_tail(self, slug: str, lines: int = 20) -> list[str]: ...

class RunnerError(Exception): ...
class SystemdRunner(Runner): def __init__(self, run=subprocess.run, unit_dir: Path | None = None, exe: str | None = None)
class DetachedRunner(Runner): def __init__(self, exe: str | None = None, log_dir: Path | None = None)
def detect(run=subprocess.run) -> Runner     # systemd when `systemctl --user show-environment` exits 0
def write_service_env(path_value: str) -> Path   # sets PATH= in <config dir>/service.env, keeps other lines
```

Unit `eyeball-repo@.service`, written by `SystemdRunner.install_template()` when missing or different, followed by `daemon-reload`:

```ini
[Unit]
Description=Eyeball dashboard for %i
After=network-online.target
StartLimitIntervalSec=0

[Service]
WorkingDirectory=%h
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-<config dir>/service.env
ExecStart=<exe> serve --managed %i
KillMode=process
TimeoutStopSec=45
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
```

- [ ] **Step 1: Write the failing tests** with a fake `run` recording argv:

```python
def test_start_stop_and_boot_map_to_systemctl(): ...   # ["systemctl","--user","start","eyeball-repo@my-app.service"], ...
def test_template_escapes_percent_in_paths(): ...      # "%" -> "%%"
def test_template_is_rewritten_only_when_it_changes(): ...
def test_boot_without_linger_returns_the_command(): ... # loginctl fails -> 'loginctl enable-linger "$USER"'; the unit is still enabled
def test_systemctl_failure_raises_with_its_message(): ...
def test_service_env_quotes_the_path_and_is_0600(): ...
def test_detached_start_outlives_the_caller_and_stops(): ...  # real process with a stub exe
def test_detached_stop_never_signals_a_reused_pid(): ...
def test_detached_start_twice_is_one_process(): ...
```

- [ ] **Step 2:** Run `uv run pytest tests/test_runner.py -q`. Expected: import error.
- [ ] **Step 3:** Implement. The detached runner uses `start_new_session=True`, logs to `~/.local/state/eyeball/<slug>.log` (honouring `$XDG_STATE_HOME`), and verifies a pid with `supervisor.process_signature` before signalling.
- [ ] **Step 4:** Run the same command. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: run listed repos through systemd or as detached processes`.

### Task 8: The manager API

**Files:**
- Create: `src/eyeball/catalogue.py`, `src/eyeball/manager_app.py`
- Modify: `src/eyeball/pairall.py` (`loopback_fetch(port, timeout=5.0, path="/api/phone-link")`)
- Test: `tests/test_catalogue.py`, `tests/test_manager_api.py`

**Interfaces:**
- `catalogue.view(book: Book, runner, entries: list[Entry], version: str) -> list[dict]`, each: `slug, server_id, name, path, state, port, preview_port, secure, remote, to_check, failed, at_boot, outdated, restart_needed, custom_address, log`. `state` is one of `missing`, `not_set_up`, `running`, `running_elsewhere`, `starting`, `failed`, `stopped`. Counts are `None` when unreadable. `to_check` is pending plus screened. `log` is filled only for `failed`.
- `create_manager_app(machine, book: RepoBook, runner, *, keyring, gate, lock, bind_host, allowed_hosts, on_restart: Callable[[], None], network_error: str | None = None, home: Path | None = None) -> FastAPI`

| Route | Unlock | Result |
|---|---|---|
| `GET /api/repos` | no | `{machine: {id, name, boot_supported, terminal_lock, network_error, restart_needed}, repos: [...]}` |
| `GET /api/folders?path=` | yes | `{path, parent, folders: [{name, path, git, set_up}]}`; hidden folders left out; at most 500 |
| `POST /api/repos` `{path}` | yes | 201 `{slug, warnings}` |
| `POST /api/repos/{slug}/setup` | yes | `{actions, port, preview_port}` |
| `POST /api/repos/{slug}/start` | yes | 202 |
| `POST /api/repos/{slug}/stop`, `/restart` `{confirm: bool}` | yes | 202, or 409 `{sessions: n \| null}` when unconfirmed and n is not 0 |
| `PUT /api/repos/{slug}/boot` `{on}` | yes | `{command: str \| null}` |
| `DELETE /api/repos/{slug}?confirm=` | yes | 204, same 409 |
| `GET /api/phone-link/all?host=` | yes | today's pair-all body |

plus `install_access_routes`. Every route has `_from_the_dashboard`.

- [ ] **Step 1: Write the failing tests**

```python
# test_catalogue.py
def test_each_state(): ...                      # parametrized over the seven states
def test_missing_folder_does_not_break_the_list(): ...
def test_counts_open_the_database_read_only(): ...   # file bytes and mtime unchanged
def test_unreadable_database_gives_none(): ...
def test_an_old_server_without_slug_is_matched_by_port_and_name_and_outdated(): ...
def test_hand_started_repo_is_running_elsewhere(): ...
# test_manager_api.py
@pytest.mark.parametrize("route", ALL_ROUTES)
def test_access_matrix(route): ...
    # tester, probe token -> 303/401; unapproved device -> 403; approved but locked -> 403 locked
    # (GET /api/repos -> 200); no password set -> 403 no_password; loopback -> not 401/403
def test_the_catalogue_carries_no_tokens(): ...
def test_setup_runs_init_and_assigns_ports(): ...
def test_adding_a_set_up_repo_skips_init_but_fixes_clashing_ports(): ...
def test_start_refuses_when_running_elsewhere(): ...          # 409
def test_stop_asks_when_terminals_are_open(): ...
def test_stop_asks_when_the_session_count_is_unknown(): ...
def test_remove_leaves_the_folder_untouched(): ...            # .eyeball/db.sqlite still there
def test_a_new_device_alert_goes_once_per_push_token(): ...   # same token in two repos -> one message; a repo with buzz off is skipped
```

- [ ] **Step 2:** Run both files. Expected: import errors.
- [ ] **Step 3:** Implement. Count sessions through `loopback_fetch(port, path="/api/terminal/sessions")`. Open databases with `file:...?mode=ro`. Stopping a repo that is `running_elsewhere` sends SIGTERM to its registry pid. Put the alert in `push.notify_machine(repo_dirs: list[Path], kind: str, post=_post_json) -> None`, using each token's own repo for `messages(...)`; the manager's gate and lockout both call it off the request thread. Reuse `_HostGuardMiddleware`, `_NosniffMiddleware` and `_mount_static` from `api`, adding a parameter for the start page so `/` serves `manager.html`.
- [ ] **Step 4:** Run both files. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: the manager API`.

### Task 9: The manager process, settings and commands

**Files:**
- Create: `src/eyeball/network.py`, `src/eyeball/manager.py`
- Modify: `src/eyeball/voice_setup.py` (its last message names `eyeball@*` units, which the manager's repos are not: say "Restart your repos from the manager page, or restart `eyeball serve`."; update `tests/test_voice_setup.py`), `src/eyeball/cli.py` (subcommand; move `_CascadeServer` to module level so both use it), `src/eyeball/manager_app.py` (settings routes)
- Test: `tests/test_network.py`, `tests/test_manager.py`

**Interfaces:**
- `network.check(n: Network) -> None`, raising `ValidationError`
- `manager.choose_network(settings: MachineSettings) -> tuple[Network, str | None]`: the settings, else `last_good`, else loopback, with the reason
- `manager.run() -> int`, `install(run=subprocess.run) -> int`, `uninstall(...) -> int`, `reset_network() -> int`
- CLI: `eyeball manager`, `eyeball manager install | uninstall | reset-network`
- Routes, all unlocked: `GET/PUT /api/settings` (`network`, `terminal`, `voice`, `service_path`, and read-only `voice_service`: `"ready"`, `"not_set_up"` or `"invalid"`, from the per-user `transcribe.json`); `GET/PUT /api/repos/{slug}/settings` (`tester`, `probe`, `terminal`, `voice`, `network`, and `env_names` on read, `env_set` / `env_remove` on write); `POST /api/restart` 202

- [ ] **Step 1: Write the failing tests**

```python
# test_network.py, certificates made with openssl as in test_cli_tls.py
def test_good_certificate_passes(): ...
@pytest.mark.parametrize("bad", ["key of another certificate", "name not covered", "missing file", "one of the pair",
                                 "tls on loopback", "tls without a name", "wildcard name", "address not on this machine"])
def test_bad_settings_are_refused_with_a_reason(bad): ...
# test_manager.py
def test_bad_saved_network_falls_back_to_the_last_good_one(): ...
def test_without_a_last_good_network_it_falls_back_to_loopback(): ...
def test_a_successful_start_records_last_good(): ...
def test_a_taken_port_fails_and_does_not_fall_back(): ...     # exit 1, message names 7307
def test_install_writes_the_unit_env_and_prints_the_address(): ...
def test_install_without_systemd_starts_detached_and_says_so(): ...
def test_uninstall_leaves_repos_and_state(): ...
def test_reset_network_returns_to_loopback(): ...
def test_env_values_are_never_returned(): ...
def test_saving_a_setting_marks_restart_needed_and_restarts_nothing(): ...
def test_voice_service_status_never_carries_the_token(): ...
def test_voice_can_be_turned_on_before_transcribe_is_set_up(): ...
def test_real_manager_answers_on_loopback_and_stops_on_sigterm(): ...  # subprocess
```

- [ ] **Step 2:** Run both files. Expected: import errors.
- [ ] **Step 3:** Implement.
  - Certificate name check, standard library only: load the pair into a server `SSLContext`, then complete a handshake in memory with `ssl.MemoryBIO` against a client context that trusts that same certificate file (`VERIFY_X509_PARTIAL_CHAIN`), with `server_hostname` set to the first allowed name. Expiry is refused by the same handshake.
  - Unit `eyeball-manager.service`: Task 7's template with `ExecStart=<exe> manager`, description "Eyeball manager" and no `KillMode` line. `install` also enables lingering, as `set_boot` does.
  - Listeners come from `cli._listeners`, keeping `app == "dashboard"`. Wait for the tailnet as in Task 6.
  - Restart: `systemctl --user restart --no-block eyeball-manager.service`, or `os.execv` after a clean shutdown when detached.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: eyeball manager command`.

### Task 10: The page: list, add, set up, run

**Files:**
- Create: `web/manager.html`, `web/src/manager/main.tsx`, `ManagerApp.tsx`, `RepoRow.tsx`, `AddRepo.tsx`, `api.ts`, `types.ts`
- Modify: `web/vite.config.ts` (second input), `web/src/lib/api.ts` (export `gatedJson` and `DASHBOARD_HEADERS`), `web/src/styles.css`
- Test: `web/src/manager/RepoRow.test.tsx`, `AddRepo.test.tsx`, `ManagerApp.test.tsx`, `tests/test_packaging.py`

**Interfaces:**
- Consumes: the Task 8 routes; `useGatedAction`.
- Produces: `openUrl(repo, location: Location) -> string | null` in `api.ts`: scheme from `repo.secure` for a remote page and `http` on loopback, the page's own hostname, the repo's port; null for a remote page when `repo.remote` is false.

The page refetches `/api/repos` every 3 s while visible and at once after an action.

- [ ] **Step 1: Write the failing tests**

```
RepoRow: running -> "3 to check", "1 failed", Open (target _blank, rel noopener), Stop, "at boot"
RepoRow: stopped -> Start; not_set_up -> Set up; missing -> "folder missing" and Remove only
RepoRow: running_elsewhere -> "running in a terminal", no Start, Stop asks first
RepoRow: failed -> log lines; counts null -> "–"; outdated -> "Restart to update"; restart_needed -> "Restart to apply"
RepoRow: loopback-only repo on a remote page -> "this machine only", no Open
RepoRow: boot unsupported -> switch disabled with "not available on this system"
Stop with a 409 {sessions: 2} -> "2 open terminal sessions will end, including any Claude session"; confirming resends confirm: true
AddRepo: browse into a folder, up again, type a path, server error shown, warnings shown after adding
Set up -> lists the returned actions, SKIPPED ones first
ManagerApp: a locked action shows the password prompt, then runs; no password -> NO_PASSWORD_MESSAGE
ManagerApp: a failed refresh keeps the last list and says "not connected"
ManagerApp: empty list -> "No repos yet" and Add repo
openUrl: loopback, remote https, remote http, IPv6 host
```

`test_packaging.py`: when `static/index.html` exists, `static/manager.html` does too.

- [ ] **Step 2:** Run `cd web && npm test`. Expected: the new files fail.
- [ ] **Step 3:** Implement, wrapping the page in `CrashBoundary`. Layout follows the sketch in the spec's "The page".
- [ ] **Step 4:** Run `cd web && npm test && npm run lint && npm run build`. Expected: all pass and `src/eyeball/static/manager.html` exists.
- [ ] **Step 5:** Commit: `feat(web): the manager page`. Changelog, Added: "`eyeball manager`: one page to add your repos, set them up, start and stop them, run them at boot and open each in a new tab. Repo dashboards link back to it."

### Task 11: The page: settings, devices, phone

**Files:**
- Create: `web/src/manager/MachineSettings.tsx`, `RepoSettings.tsx`, `NetworkFields.tsx`
- Modify: `web/src/manager/ManagerApp.tsx`, `web/src/components/ConnectPhone.tsx` (work with `all` and no single `link`)
- Test: a test file beside each, plus `ConnectPhone.test.tsx`

- [ ] **Step 1: Write the failing tests**

```
MachineSettings: "Reach from other devices" sets host 0.0.0.0, off sets 127.0.0.1; shows the terminal-password note when none is set
MachineSettings: a refused save shows the server's reason and keeps what was typed
MachineSettings: after saving -> "Restart to apply" and a Restart button; while restarting the page waits and reconnects
MachineSettings: voice with voice_service "not_set_up" -> "Voice needs the transcribe service. Run `eyeball voice-setup` on this machine."; voice without terminal -> "Voice needs the terminal."
ManagerApp: network_error shows as a banner
RepoSettings: environment shows names only; add and remove a variable; "Use this machine's address" clears the override
Devices: DevicesPanel with owner devices; waiting devices prompt with Allow and Deny
Rotate owner -> warns "Every phone and browser will need to connect again, for every repo."
ConnectPhone: all-only mode renders the QR and the skipped repos without a single link
```

- [ ] **Step 2:** Run `cd web && npm test`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `cd web && npm test && npm run lint && npm run build`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(web): manager settings, devices and phone pairing`.

---

# Part 3: adoption and finish

### Task 12: Reading existing services

**Files:**
- Create: `src/eyeball/adoption.py`
- Test: `tests/test_adoption_plan.py`

**Interfaces:**

```python
@dataclass(frozen=True)
class Plan:
    unit: str
    fragment: str               # unit file path, shown
    repo: Repo                  # what will be recorded; network is None when equal to the machine's
    ports: tuple[int, int]
    env_names: tuple[str, ...]
    drops: tuple[str, ...]      # lines the owner must tick to drop
    blocked: str | None         # why it cannot be adopted
    was_enabled: bool
    was_active: bool

def find_units(run) -> list[str]
def plan(unit: str, run, book: Book) -> Plan
def common_network(plans: list[Plan]) -> Network | None   # when all agree and differ from the machine's
```

- [ ] **Step 1: Write the failing tests** with recorded JSON fixtures:

```python
def test_finds_units_running_eyeball_serve_and_not_our_own(): ...
def test_documented_unit_reads_completely(): ...     # the unit in docs/serving.md: network, terminal, voice, tester, probe from EYEBALL_EXTRA
def test_exec_start_pre_is_a_drop(): ...
def test_unknown_flag_blocks(): ...
def test_path_and_shell_are_kept_only_when_different_from_the_managers(): ...
def test_environment_file_values_win_over_environment_lines(): ...
def test_port_flags_become_the_repos_ports(): ...
def test_folder_missing_or_not_set_up_blocks(): ...
def test_repo_already_listed_blocks(): ...
def test_plan_as_json_has_no_env_values(): ...
def test_common_network_needs_all_units_to_agree(): ...
```

- [ ] **Step 2:** Run the file. Expected: import error.
- [ ] **Step 3:** Implement. Read units over D-Bus, because `systemctl show` loses argument quoting: `busctl --user --json=short call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager LoadUnit s <unit>` for the object path, then `get-property` on it for `ExecStart`, `ExecStartPre`, `ExecStartPost`, `ExecStop`, `ExecStopPost`, `WorkingDirectory`, `Environment`, `EnvironmentFiles`, `FragmentPath`, `UnitFileState`, `ActiveState`. Expand `$VAR` as whole words split on spaces and `${VAR}` in place, as systemd does. Parse flags with `cli._build_parser().parse_known_args`, turning `SystemExit` into `blocked`. `PYTHONUNBUFFERED` and `EYEBALL_EXTRA` are not carried over. `--no-window` needs no setting.
- [ ] **Step 4:** Run the file. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: read existing eyeball services`.

### Task 13: Moving a service, and moving it back

**Files:**
- Modify: `src/eyeball/adoption.py`, `src/eyeball/manager_app.py`, `src/eyeball/manager.py`
- Test: `tests/test_adoption_move.py`

**Interfaces:**
- `adopt(plan, accepted_drops: set[str], *, book, runner, run, healthy: Callable[[str], bool], timeout=60.0) -> str | None`: None on success, else the reason after rolling back
- `recover(book, runner, run) -> str | None`: called at manager start; undoes an unfinished move
- `GET /api/adoption` → `{units: [...plan, sessions], common_network, running: unit | null, results: {unit: str | null}}`; `POST /api/adoption` `{units, accepted_drops: {unit: [...]}, use_for_machine: bool}` → 202. Both unlocked. Units move one at a time in the background.

Order: write `<config dir>/adoption.json` (`unit`, `slug`, `was_enabled`, `was_active`, previous ports) → record the repo → stop and disable the old unit → write ports, start the new one (enable if `was_enabled`) → wait for `healthy` → delete `adoption.json`. Rollback: stop and disable the new unit, restore ports, remove the repo, restore the old unit's enabled and active state, delete `adoption.json`.

- [ ] **Step 1: Write the failing tests**

```python
def test_clean_move_keeps_ports_and_boot(): ...
def test_failed_start_rolls_back_and_says_why(): ...
@pytest.mark.parametrize("step", range(6))
def test_error_at_any_step_leaves_the_old_service_running(step): ...
def test_interrupted_adoption_is_rolled_back_at_startup(): ...
def test_unaccepted_drop_refuses_before_touching_anything(): ...
def test_the_old_unit_file_is_never_deleted(): ...
def test_adopting_never_changes_machine_settings_by_itself(): ...
def test_use_for_machine_sets_it_and_clears_matching_overrides(): ...
def test_a_unit_that_was_stopped_stays_stopped(): ...          # recorded, not started, no health wait
def test_a_second_request_while_one_runs_is_409(): ...
```

- [ ] **Step 2:** Run the file. Expected: FAIL.
- [ ] **Step 3:** Implement. `healthy(slug)` is true when a live registry entry has that slug and `loopback_fetch(port, path="/api/config")` returns 200. Allow 120 s for `systemctl stop`.
- [ ] **Step 4:** Run the file. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: adopt existing services with rollback`.

### Task 14: The adoption screen

**Files:**
- Create: `web/src/manager/Adoption.tsx`
- Modify: `web/src/manager/ManagerApp.tsx`, `api.ts`, `types.ts`
- Test: `web/src/manager/Adoption.test.tsx`

- [ ] **Step 1: Write the failing tests**

```
Banner "10 existing Eyeball services found" with Review; absent when there are none
Each unit: folder, ports, flags, variable names, unit file path; blocked ones show why and have no Adopt
A unit with drops: Adopt disabled until each line is ticked
"Use these for the whole machine" appears only with common_network and starts unticked
Adopt asks first: "Terminal sessions in this repo will end, including any Claude session."
Progress and result per unit; a rollback reads "Kept the old service:" and the reason
```

- [ ] **Step 2:** Run `cd web && npm test`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `cd web && npm test && npm run lint && npm run build`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(web): adopt existing services`. Changelog, Added: "The manager can take over Eyeball services you set up by hand, keeping their ports and settings, and puts the old one back if the new one doesn't start."

### Task 15: Documentation and hand-over checks

**Files:**
- Create: `docs/manager.md`
- Modify: `README.md`, `docs/remote-access.md`, `docs/serving.md`, `docs/security.md`, `docs/services.md`, `docs/tls.md`, `docs/mobile-app.md`, `docs/sharing.md`, `docs/terminal.md`

- [ ] **Step 1:** Write `docs/manager.md`: install, add a repo, settings, remote use, adopting services, going back to an old unit by hand, `reset-network`, what works on macOS. Match the other docs' layout (intro, link to README, contents).
- [ ] **Step 2:** Update the others for: the machine token in `~/.config/eyeball/remote_token`; approval once per machine; the password on every remote server; the manager as the first choice for running at startup, with the manual unit kept as the alternative. `docs/security.md` gains the spec's "Security notes".
- [ ] **Step 3:** Run `git grep -n "eyeball/remote_token" -- README.md docs/*.md src/eyeball/cli.py`. Expected: only mentions of the old per-repo token as legacy.
- [ ] **Step 4:** Run `uv run pytest -q`, `cd web && npm test && npm run build`, and `uv build --wheel`, then `unzip -l dist/*.whl | grep manager.html`. Expected: all pass and one match.
- [ ] **Step 5:** Try it end to end without the real machine state: with `XDG_CONFIG_HOME` and `XDG_STATE_HOME` in a temporary directory and `systemctl` hidden from `PATH`, run `uv run eyeball manager`, add two scratch repos, set up, start, open and stop them. Stop only what this step started.
- [ ] **Step 6:** File eyeball tasks for the owner: the repo list on desktop and phone width; adding a repo; the password prompt from a remote browser; the existing phone app still working after the upgrade; one sign-in opening two repos; adoption, marked as ending that repo's terminals.
- [ ] **Step 7:** Commit: `docs: the repo manager`.
