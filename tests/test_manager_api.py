"""The repo manager's API: who may call it, and what each call does."""

import base64
import json
import os
import signal
import socket
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from eyeball import access, api, cli, config, hostservers, push, repobook, runner, store, termlock
from eyeball import manager_app as manager_mod
from eyeball.machine import Machine
from eyeball.machinegate import MachineGate
from eyeball.manager_app import create_manager_app
from eyeball.remoteauth import Keyring
from eyeball.repobook import Network, RepoBook
from manager_fakes import FakeRunner, Server, free_port, set_up

HOST = "localhost:7307"
DASHBOARD = {access.DASHBOARD_HEADER: "1"}
PASSWORD = "correct horse"
PHONE_A, PHONE_B = "ExponentPushToken[aaa]", "ExponentPushToken[bbb]"


def _no_systemd(argv, **options):
    raise FileNotFoundError(2, "No such file or directory", argv[0])


class Manager:
    def __init__(self, home: Path, remote: bool = True, on_restart=lambda: None,
                 host: str = "0.0.0.0", **kw):
        self.home = home
        self.machine = Machine()
        self.book = RepoBook(home=home)
        self.runner = FakeRunner()
        self.gate = self.lock = keyring = None
        if remote:
            self.gate = MachineGate(self.machine, None)
            self.lock = termlock.TerminalLock.default(self.machine.id)
            keyring = Keyring(None, machine=self.machine)
        self.app = create_manager_app(
            self.machine, self.book, self.runner, keyring=keyring, gate=self.gate,
            lock=self.lock, bind_host=host if remote else "127.0.0.1",
            allowed_hosts=[], on_restart=on_restart, home=home, run=_no_systemd,
            **{"address": lambda: "https://my-box:7307", **kw})
        self.local = self.client(("127.0.0.1", 1))
        self.remote = self.client(("10.0.0.9", 1))

    def client(self, address):
        return TestClient(self.app, base_url=f"http://{HOST}", headers=DASHBOARD,
                          follow_redirects=False, client=address)

    def repo(self, name="my-app", port=None, **settings) -> tuple[Path, str]:
        """A set-up folder on the list."""
        folder = self.home / name
        folder.mkdir()
        set_up(folder, port, **settings)
        return folder, self.book.add(folder)[0].slug

    def state(self, slug):
        return next(r for r in self.local.get("/api/repos").json()["repos"]
                    if r["slug"] == slug)["state"]


@pytest.fixture(autouse=True)
def tailscale(monkeypatch):
    """This computer's Tailscale address, as a list to change; None at first."""
    found = [None]
    monkeypatch.setattr(cli, "tailscale_address", lambda: found[0])
    return found


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


@pytest.fixture(autouse=True)
def _no_real_push(monkeypatch):
    """An alert thread may outlive the fake a test gave it."""
    def refuse(*args, **kwargs):
        raise ConnectionError("tests send nothing")

    monkeypatch.setattr(push.urllib.request, "urlopen", refuse)


@pytest.fixture
def m(home):
    return Manager(home)


@pytest.fixture
def server():
    """`server(folder, ...)`: a running server, ended with the test."""
    started = []

    def start(folder, **kw):
        started.append(Server(folder, **kw))
        return started[-1]

    yield start
    for one in started:
        one.close()


# -- who may call it -------------------------------------------------------

GATED = [
    ("GET", "/api/folders", None),
    ("GET", "/api/phone-link", None),
    ("GET", "/api/phone-link/all", None),
    ("GET", "/api/login-link", None),
    ("POST", "/api/repos", {"path": "nope"}),
    ("POST", "/api/repos/x/setup", None),
    ("POST", "/api/repos/x/hooks", None),
    ("POST", "/api/repos/x/start", None),
    ("POST", "/api/repos/x/stop", {"confirm": True}),
    ("POST", "/api/repos/x/restart", {"confirm": True}),
    ("PUT", "/api/repos/x/boot", {"on": True}),
    ("DELETE", "/api/repos/x?confirm=true", None),
    ("GET", "/api/settings", None),
    ("PUT", "/api/settings", {"terminal": True}),
    ("GET", "/api/repos/x/settings", None),
    ("PUT", "/api/repos/x/settings", {"tester": True}),
    ("GET", "/api/adoption", None),
    ("POST", "/api/adoption", {"units": ["my-app.service"]}),
    ("POST", "/api/restart", None),
    ("POST", "/api/devices/x/allow", {"name": "New"}),
    ("POST", "/api/devices/x/clear-lockout", None),
    ("POST", "/api/tokens/owner/rotate", None),
    ("PUT", "/api/terminal/lock-times", {"long": True}),
]
UNGATED = [
    ("GET", "/api/repos", None),
    ("GET", "/api/terminal/lock-times", None),
    ("GET", "/api/devices", None),
    ("POST", "/api/devices/x/deny", None),
    ("DELETE", "/api/devices/x", None),
    ("POST", "/api/devices/replace", {"secrets": ["x"]}),
    ("POST", "/api/push/tokens", {"token": PHONE_A}),
    ("DELETE", "/api/push/tokens", {"token": PHONE_A}),
]
# For a device that was let in, which a caller on this machine is not.
DEVICE_ONLY = [("POST", "/api/devices/replace"), ("POST", "/api/push/tokens")]
ALL_ROUTES = GATED + UNGATED


def _call(client, route, headers=None):
    method, path, body = route
    return client.request(method, path, json=body, headers=headers or {})


def _phone(m):
    """A remote device the owner has let in; its headers."""
    r = m.remote.get("/api/repos", headers={"cookie": f"eyeball_remote={m.machine.token()}"})
    secret = r.headers["x-eyeball-device"]
    m.gate.allow(m.gate.list()[0]["id"], "Phone")
    return {"cookie": f"eyeball_remote={m.machine.token()}; eyeball_device={secret}"}


def _unlocked(m, phone):
    r = m.remote.post("/api/terminal/unlock", json={"password": PASSWORD}, headers=phone)
    assert r.status_code == 200, r.text
    return {**phone, access.UNLOCK_HEADER: r.json()["token"]}


@pytest.mark.parametrize("route", ALL_ROUTES, ids=lambda r: f"{r[0]} {r[1]}")
def test_access_matrix(m, route):
    refused = 303 if route[0] == "GET" else 401
    # A repo's tester and probe tokens mean nothing here.
    m.repo()
    for name in ("tester_token", "probe_token", "remote_token"):
        (m.home / "my-app/.eyeball" / name).write_text(f"{name}-value\n")
        r = _call(m.remote, route, {"cookie": f"eyeball_remote={name}-value"})
        assert r.status_code == refused
    assert _call(m.remote, route).status_code == refused

    owner = {"cookie": f"eyeball_remote={m.machine.token()}"}
    r = _call(m.remote, route, owner)
    assert (r.status_code, r.json()) == (403, {"detail": "device_pending"})

    phone = _phone(m)
    r = _call(m.remote, route, phone)
    if route in GATED:
        assert (r.status_code, r.json()["no_password"]) == (403, True)
    else:
        assert r.status_code not in (401, 403)

    m.lock.password.set(PASSWORD)
    r = _call(m.remote, route, phone)
    if route in GATED:
        assert (r.status_code, r.json()["locked"]) == (403, True)
        r = _call(m.remote, route, _unlocked(m, phone))
        assert r.status_code not in (401, 403), r.text
        if "-link" in route[1]:
            assert r.status_code == 200
        [row] = m.gate.list()  # no gated call removes the phone that makes it
        device = m.lock.key(row["id"])
        unlock = m.lock.book.issue(device)
        for _ in range(termlock.PER_DEVICE_LIMIT):
            m.lock.ledger.record_failure(device)
        # (rotating the owner token signs this phone's old cookie out)
        again = {"cookie": phone["cookie"].replace(
            owner["cookie"], f"eyeball_remote={m.machine.token()}")}
        r = _call(m.remote, route, {**again, access.UNLOCK_HEADER: unlock})
        assert (r.status_code, r.json()["locked_out"]) == (423, True)
    else:
        assert r.status_code not in (401, 403)

    refused = _call(m.local, route).status_code in (401, 403)
    assert refused is (route[:2] in DEVICE_ONLY)


@pytest.mark.parametrize("route", ALL_ROUTES, ids=lambda r: f"{r[0]} {r[1]}")
def test_the_dashboard_header_is_needed_even_on_this_machine(m, route):
    bare = TestClient(m.app, base_url=f"http://{HOST}", client=("127.0.0.1", 1))
    assert _call(bare, route).status_code == 403


def test_the_host_guard_covers_everything(m):
    for path in ("/api/repos", "/", "/api/folders"):
        assert m.local.get(path, headers={"host": "evil.example"}).status_code == 421


def _asks(dependant, wanted) -> bool:
    return any(d.call is wanted or _asks(d, wanted) for d in dependant.dependencies)


def test_no_route_can_forget_the_gates(m):
    """Every API route but these goes through the one unlock gate."""
    free = {
        ("GET", "/api/repos"), ("GET", "/api/devices"),
        ("POST", "/api/devices/{device_id}/deny"), ("DELETE", "/api/devices/{device_id}"),
        ("POST", "/api/devices/replace"),
        ("POST", "/api/push/tokens"), ("DELETE", "/api/push/tokens"),
        ("POST", "/api/terminal/unlock"), ("POST", "/api/terminal/lock"),
        ("GET", "/api/terminal/lock-times"),
    }
    seen = set()
    for route in m.app.routes:
        if not route.path.startswith("/api"):
            continue
        assert _asks(route.dependant, access._from_the_dashboard), route.path
        for method in route.methods:
            seen.add((method, route.path))
            gated = _asks(route.dependant, access._action_unlock_required)
            assert gated is ((method, route.path) not in free), (method, route.path)
    assert free <= seen
    assert ("POST", "/api/repos/{slug}/start") in seen and len(seen) == len(free) + len(GATED)


def test_an_open_manager_cannot_be_built(home):
    """No sign-in on an address others reach, or a sign-in without the lock."""
    machine, book = Machine(), RepoBook()
    keyring, gate = Keyring(None, machine=machine), MachineGate(machine, None)
    lock = termlock.TerminalLock.default(machine.id)
    for host, parts in [
        ("0.0.0.0", (None, None, None)), ("", (None, None, None)),
        ("0.0.0.0", (keyring, None, lock)), ("127.0.0.1", (keyring, gate, None)),
    ]:
        with pytest.raises(ValueError):
            create_manager_app(
                machine, book, FakeRunner(), keyring=parts[0], gate=parts[1], lock=parts[2],
                bind_host=host, allowed_hosts=[], on_restart=lambda: None,
                address=lambda: None)


def test_a_loopback_manager_needs_no_sign_in(home):
    m = Manager(home, remote=False)
    body = m.local.get("/api/repos").json()
    assert body["machine"]["terminal_lock"] == "none"
    assert m.local.get("/api/folders").status_code == 200


def test_a_gated_call_keeps_the_unlock_alive(m):
    m.lock.password.set(PASSWORD)
    phone = _unlocked(m, _phone(m))
    now = [time.monotonic()]
    m.lock.book._clock = lambda: now[0]
    for _ in range(3):
        now[0] += termlock.IDLE_SECONDS * 0.7
        assert m.remote.get("/api/folders", headers=phone).status_code == 200


def test_a_forget_made_elsewhere_ends_the_unlock_here(m):
    m.lock.password.set(PASSWORD)
    with m.remote:
        phone = _unlocked(m, _phone(m))
        MachineGate(m.machine, None).forget(m.gate.list()[0]["id"])
        deadline = time.monotonic() + 5
        while m.lock.book.touch(phone[access.UNLOCK_HEADER]) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not m.lock.book.touch(phone[access.UNLOCK_HEADER])


# -- the catalogue ---------------------------------------------------------


def test_the_catalogue(home):
    m = Manager(home, network_error="the certificate has expired")
    _, slug = m.repo(port=9400)
    body = m.remote.get("/api/repos", headers=_phone(m)).json()
    assert body["machine"].pop("instance")
    assert body["machine"] == {
        "id": m.machine.id, "name": socket.gethostname(), "boot_supported": True,
        "terminal_lock": "no_password", "network_error": "the certificate has expired",
        "restart_needed": False, "remote": True, "network_host": "0.0.0.0", "tailscale": None,
    }
    [row] = body["repos"]
    assert (row["slug"], row["state"], row["port"]) == (slug, "stopped", 9400)
    assert m.local.get("/api/repos").json()["machine"]["terminal_lock"] == "none"


def test_the_page_can_tell_whether_tailscale_is_connected(home, tailscale):
    """Now, not when the manager started; and what it was started with stays."""
    m = Manager(home, host="tailscale")

    def told():
        machine = m.local.get("/api/repos").json()["machine"]
        assert m.local.get("/api/settings").json()["tailscale"] == machine["tailscale"]
        return machine["network_host"], machine["tailscale"]

    assert told() == ("tailscale", None)
    tailscale[0] = "100.64.0.7"
    assert told() == ("tailscale", "100.64.0.7")
    assert m.local.put("/api/settings", json={"network": CLOSED}).status_code == 200
    assert told() == ("tailscale", "100.64.0.7")


def test_a_manager_on_tailscale_answers_to_its_name_and_needs_a_sign_in(home):
    m = Manager(home, host="tailscale")
    assert m.remote.get("/api/repos").status_code in (303, 401, 403)
    assert m.local.get("/api/repos", headers={"host": "tailscale:7307"}).status_code == 421


def test_the_login_link_says_when_tailscale_is_what_is_missing(home):
    m = Manager(home, host="tailscale", address=lambda: None)
    r = m.local.get("/api/login-link")
    assert r.status_code == 409 and "Tailscale is not connected" in r.json()["detail"]
    assert "restart" not in r.json()["detail"]


def test_the_machine_says_whether_other_devices_can_reach_it(home):
    """Without that there is no device list to ask for."""
    m = Manager(home, remote=False)
    assert m.local.get("/api/repos").json()["machine"]["remote"] is False
    assert m.local.get("/api/devices").status_code == 404


def test_the_device_list_marks_the_callers_own_entry(m):
    phone = _phone(m)
    m.remote.get("/api/repos", headers={
        "cookie": f"eyeball_remote={m.machine.token()}", "user-agent": "Another"})

    def marks(client, headers=None):
        rows = client.get("/api/devices", headers=headers or {}).json()["devices"]
        return {row["name"]: row["this_device"] for row in rows}

    seen = marks(m.remote, phone)
    assert seen.pop("Phone") is True and list(seen.values()) == [False]
    assert set(marks(m.local).values()) == {False}


def test_an_entry_of_several_records_is_marked_by_any_of_them(m):
    phones = [_phone(m), _phone(m)]  # the same name and user agent
    for phone in phones:
        [row] = m.remote.get("/api/devices", headers=phone).json()["devices"]
        assert row["count"] == 2 and row["this_device"] is True


def test_every_start_of_the_manager_is_another_instance(home):
    def instance(manager):
        return manager.local.get("/api/repos").json()["machine"]["instance"]

    first, second = Manager(home), Manager(home)
    assert instance(first) == instance(first) != instance(second)
    assert first.machine.id == second.machine.id


def test_the_manager_says_when_its_own_settings_changed(m):
    hostservers.register_manager(7307, "1.0", m.book.fingerprint(None), True)
    assert m.local.get("/api/repos").json()["machine"]["restart_needed"] is False
    hostservers.register_manager(7307, "1.0", "something else", True)
    assert m.local.get("/api/repos").json()["machine"]["restart_needed"] is True


def test_the_catalogue_carries_no_tokens(m):
    folder, slug = m.repo()
    secrets = {m.machine.token(), "tester-secret", "probe-secret", "legacy-secret", "env-secret"}
    for name, value in (("tester_token", "tester-secret"), ("probe_token", "probe-secret"),
                        ("remote_token", "legacy-secret")):
        (folder / ".eyeball" / name).write_text(value)
    m.book.update(lambda b: replace(
        b, repos=(replace(b.repos[0], env={"KEY": "env-secret"}),)))
    m.runner.states[slug] = "failed"
    m.runner.logs[slug] = [f"http://my-box/login?token={s}" for s in secrets] + ["env-secret"]
    text = m.local.get("/api/repos").text
    assert "[hidden]" in text
    assert not [s for s in secrets if s in text]


def test_the_list_never_waits_for_a_repos_server(m, monkeypatch):
    folder, slug = m.repo()
    hostservers.register("my-app", 9400, path=str(folder), slug=slug)

    def never(*a, **kw):
        raise AssertionError("the list asked a server")

    monkeypatch.setattr(manager_mod.pairall, "loopback_fetch", never)
    assert m.state(slug) == "running"


def test_a_damaged_list_is_said_everywhere(m):
    m.book.path.write_text("{")
    for route in ALL_ROUTES:
        if "/api/repos" in route[1]:
            body = {"path": str(m.home)} if route[2] == {"path": "nope"} else route[2]
            if route[1] == "/api/repos" and route[0] == "POST":
                (m.home / "app").mkdir(exist_ok=True)
                body = {"path": str(m.home / "app")}
            r = _call(m.local, (route[0], route[1], body))
            assert r.status_code == 409, route
            assert "manager.json is not usable" in r.json()["detail"]
    assert m.book.path.read_text() == "{"


def test_an_unknown_repo_is_a_404(m):
    for route in GATED:
        if "/api/repos/" in route[1]:
            assert _call(m.local, route).status_code == 404, route


# -- folders ---------------------------------------------------------------


def test_folders_start_at_home_and_show_folders_only(m, tmp_path):
    for name in ("beta", "Alpha", ".hidden", "locked"):
        (m.home / name).mkdir()
    (m.home / "file.txt").write_text("x")
    (m.home / "Alpha/.git").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (m.home / "link").symlink_to(outside)
    (m.home / "dead").symlink_to(tmp_path / "nowhere")
    (m.home / "loop").symlink_to(m.home / "loop")
    set_up(m.home / "beta")
    os.mkdir(os.fsencode(m.home) + b"/bad\xff")
    (m.home / "locked").chmod(0)
    try:
        body = m.local.get("/api/folders").json()
    finally:
        (m.home / "locked").chmod(0o755)
    assert (body["path"], body["parent"]) == (str(m.home), str(m.home.parent))
    assert body["folders"] == [
        {"name": "Alpha", "path": str(m.home / "Alpha"), "git": True, "set_up": False},
        {"name": "beta", "path": str(m.home / "beta"), "git": False, "set_up": True},
        {"name": "link", "path": str(outside), "git": False, "set_up": False},
        {"name": "locked", "path": str(m.home / "locked"), "git": False, "set_up": False},
    ]


def test_folders_elsewhere(m):
    (m.home / "a/b").mkdir(parents=True)
    get = lambda p: m.local.get("/api/folders", params={"path": p})  # noqa: E731
    assert get("~/a").json()["folders"][0]["path"] == str(m.home / "a/b")
    assert get(str(m.home / "a/../a")).json()["path"] == str(m.home / "a")
    assert get("/").json()["parent"] is None
    (m.home / "file").write_text("secret")
    for bad in ("relative", str(m.home / "none"), str(m.home / "file"), "/\0", "~nobody-here/x"):
        r = get(bad)
        assert r.status_code == 422, bad
        assert "secret" not in r.text


def test_folders_stop_at_500(m):
    for i in range(505):
        (m.home / f"d{i:03}").mkdir()
    body = m.local.get("/api/folders").json()
    assert (len(body["folders"]), body["folders"][-1]["name"]) == (500, "d499")
    assert body["truncated"] is True
    for i in range(500, 505):
        (m.home / f"d{i:03}").rmdir()
    body = m.local.get("/api/folders").json()
    assert (len(body["folders"]), body["truncated"]) == (500, False)


# -- adding and setting up -------------------------------------------------


def test_adding_a_folder(m):
    (m.home / "New Thing").mkdir()
    r = m.local.post("/api/repos", json={"path": "~/New Thing"})
    assert r.status_code == 201
    assert r.json() == {
        "slug": "new-thing", "warnings": ["There is no git repository in this folder. "
            "Eyeball works without one."],
        "ports_changed": None}
    assert not (m.home / "New Thing/.eyeball").exists()
    assert m.state("new-thing") == "not_set_up"


@pytest.mark.parametrize("path", ["", "relative", "~", "~/none", "/", "~nobody-here"])
def test_a_folder_that_cannot_be_added(m, path):
    r = m.local.post("/api/repos", json={"path": path})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    assert m.book.read().repos == ()


def test_setup_runs_init_and_assigns_ports(m):
    m.repo("first", 7317)
    folder = m.home / "second"
    folder.mkdir()
    (folder / ".mcp.json").write_text("{ broken")
    slug = m.local.post("/api/repos", json={"path": str(folder)}).json()["slug"]
    r = m.local.post(f"/api/repos/{slug}/setup")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "wrote .eyeball/config.json" in body["actions"]
    assert [a for a in body["actions"] if a.startswith("SKIPPED")]
    assert body["port"] not in (7317, 7307) and body["preview_port"] == body["port"] + 1
    assert body["ports_changed"] is None  # it had none before
    saved = json.loads((folder / ".eyeball/config.json").read_text())
    assert (saved["port"], saved["preview_port"]) == (body["port"], body["preview_port"])
    assert m.state(slug) == "stopped"


def test_setup_of_a_missing_folder_is_refused(m):
    folder = m.home / "app"
    folder.mkdir()
    slug = m.book.add(folder)[0].slug
    folder.rmdir()
    assert m.local.post(f"/api/repos/{slug}/setup").status_code == 409
    assert not folder.exists()


def _row(m, slug):
    return next(r for r in m.local.get("/api/repos").json()["repos"] if r["slug"] == slug)


def test_updating_the_hooks_installs_only_the_hooks(m):
    folder, slug = m.repo()
    settings = folder / ".claude" / "settings.json"
    settings.parent.mkdir()
    own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
    settings.write_text(json.dumps({"env": {"A": "1"}, "hooks": {"PostToolUse": [own]}}))
    before = sorted(str(p) for p in folder.rglob("*"))
    assert _row(m, slug)["hooks"] == "old"
    r = m.local.post(f"/api/repos/{slug}/hooks")
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"actions"}
    assert any("chat hook" in action for action in r.json()["actions"])
    assert _row(m, slug)["hooks"] == "ok"
    saved = json.loads(settings.read_text())
    assert saved["env"] == {"A": "1"} and saved["hooks"]["PostToolUse"][0] == own
    # No skill, no MCP entry, no .gitignore line.
    assert sorted(str(p) for p in folder.rglob("*")) == before


def test_settings_that_cannot_be_parsed_are_left_alone(m):
    folder, slug = m.repo()
    settings = folder / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{"env": {},}')
    r = m.local.post(f"/api/repos/{slug}/hooks")
    assert r.status_code == 409
    assert ".claude/settings.json" in r.json()["detail"]
    assert "not valid JSON" in r.json()["detail"]
    assert settings.read_text() == '{"env": {},}'


def _as_0_2_1_left_it(settings):
    """The hooks an earlier eyeball installed."""
    def one(command, **more):
        return [{"hooks": [{"type": "command", "command": command, **more}]}]

    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": {
        "SessionStart": one("eyeball digest", timeout=5),
        "Stop": one("eyeball reply", **{"async": True}) + one("eyeball handoffs"),
        "Notification": one("eyeball notify", **{"async": True}),
        "UserPromptSubmit": one("eyeball handoffs", timeout=5),
        "PostToolUse": one("eyeball handoffs", timeout=5),
        "PostToolUseFailure": one("eyeball handoffs", timeout=5),
    }}))


def test_the_update_tells_only_what_it_added(m):
    folder, slug = m.repo()
    _as_0_2_1_left_it(folder / ".claude" / "settings.json")
    actions = m.local.post(f"/api/repos/{slug}/hooks").json()["actions"]
    assert len(actions) == len(set(actions)) == 9
    assert all(action.startswith("added the ") for action in actions)
    assert _row(m, slug)["hooks"] == "ok"


@pytest.mark.parametrize("make,why", [
    (os.mkfifo, "not an ordinary file"),
    (os.mkdir, "not an ordinary file"),
    (lambda path: path.write_text('{"n": ' + "1" * 10_000 + "}"), "cannot be read"),
    (lambda path: path.write_text("{}" + " " * 2_000_000), "larger than 1 MB"),
    (lambda path: path.write_bytes(b"[" * 100_000), "nested too deeply"),
], ids=["pipe", "folder", "long number", "too large", "too deep"])
def test_settings_the_update_cannot_take_are_refused_in_plain_words(m, make, why):
    folder, slug = m.repo()
    settings = folder / ".claude" / "settings.json"
    settings.parent.mkdir()
    make(settings)
    before = settings.stat()

    def stuck(*_):
        raise AssertionError("the update waits for a writer of the pipe")

    old = signal.signal(signal.SIGALRM, stuck)
    signal.alarm(10)
    try:
        r = m.local.post(f"/api/repos/{slug}/hooks")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert r.status_code == 409 and why in r.json()["detail"], r.text
    assert (settings.stat().st_size, settings.stat().st_mtime_ns) == (
        before.st_size, before.st_mtime_ns)


@pytest.mark.parametrize("gone", [False, True])
def test_hooks_are_only_updated_in_a_repo_that_is_set_up(m, gone):
    folder = m.home / "app"
    folder.mkdir()
    slug = m.book.add(folder)[0].slug
    if gone:
        folder.rmdir()
    r = m.local.post(f"/api/repos/{slug}/hooks")
    assert r.status_code == 409
    assert ("missing" if gone else "not set up") in r.json()["detail"]
    assert not (folder / ".claude").exists()


def test_adding_a_set_up_repo_skips_init_but_fixes_clashing_ports(m):
    port = free_port()
    m.repo("first", port)
    for name, wanted, kept in (("clash", port, False), ("fine", free_port(), True)):
        folder = m.home / name
        folder.mkdir()
        set_up(folder, wanted)
        before = sorted(p.name for p in folder.iterdir())
        assert m.local.post("/api/repos", json={"path": str(folder)}).status_code == 201
        assert sorted(p.name for p in folder.iterdir()) == before  # no init
        saved = config.load(folder / ".eyeball")["port"]
        assert (saved == wanted) is kept


@pytest.mark.parametrize("by", ["add", "setup"])
def test_the_owner_is_told_when_a_repo_loses_its_ports(m, monkeypatch, by):
    folder = m.home / "app"
    folder.mkdir()
    set_up(folder, 7317)
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: by == "setup" or 7317 not in ports)
    r = m.local.post("/api/repos", json={"path": str(folder)})
    if by == "setup":
        assert r.json()["ports_changed"] is None
        monkeypatch.setattr(repobook, "_bindable", lambda *ports: 7317 not in ports)
        r = m.local.post("/api/repos/app/setup")
    assert r.json()["ports_changed"] == {"old": [7317, 7318], "new": [7327, 7328]}
    assert config.load(folder / ".eyeball")["port"] == 7327


def test_adding_a_repo_that_runs_keeps_its_ports(m, server, monkeypatch):
    """The owner adds it instead of adopting its service."""
    folder = m.home / "app"
    folder.mkdir()
    set_up(folder)
    running = server(folder)
    config.save(folder / ".eyeball", {"port": running.port})
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: False)
    r = m.local.post("/api/repos", json={"path": str(folder)})
    assert (r.status_code, r.json()["ports_changed"]) == (201, None)
    assert config.load(folder / ".eyeball")["port"] == running.port


def test_a_start_never_changes_ports(m, monkeypatch):
    folder, slug = m.repo("app", 7317)
    monkeypatch.setattr(repobook, "_bindable", lambda *ports: False)
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 202
    assert config.load(folder / ".eyeball")["port"] == 7317


def test_adding_a_repo_with_a_broken_config_lists_it_and_says_so(m):
    folder = m.home / "app"
    folder.mkdir()
    (set_up(folder) / "config.json").write_text("[]")
    r = m.local.post("/api/repos", json={"path": str(folder)})
    assert r.status_code == 201
    assert any("config.json cannot be read" in w for w in r.json()["warnings"])


def test_adding_a_repo_whose_ports_cannot_be_saved_lists_it_and_says_so(m, monkeypatch):
    port = free_port()
    m.repo("first", port)
    folder = m.home / "app"
    folder.mkdir()
    set_up(folder, port)

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(config, "save", full)
    r = m.local.post("/api/repos", json={"path": str(folder)})
    assert r.status_code == 201
    assert any("No space left on device" in w for w in r.json()["warnings"])
    r = m.local.post("/api/repos/app/setup")
    assert r.status_code == 409 and "No space left on device" in r.json()["detail"]


# -- starting and stopping -------------------------------------------------


def test_start(m):
    _, slug = m.repo()
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 202
    assert m.runner.calls == [("start", slug)]


def test_start_refuses_when_running_elsewhere(m, server):
    folder, slug = m.repo()
    server(folder)
    for action in ("start", "restart"):
        r = m.local.post(f"/api/repos/{slug}/{action}", json={"confirm": True})
        assert r.status_code == 409 and "sessions" not in r.json()
    assert m.runner.calls == []


def test_start_refuses_a_listed_repo_served_by_hand(m, server):
    """`eyeball serve --managed` in a terminal: the runner does not have it."""
    folder, slug = m.repo()
    running = server(folder, slug=slug)
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 409
    assert m.runner.calls == []
    assert m.local.post(f"/api/repos/{slug}/stop", json={"confirm": True}).status_code == 202
    assert not running.alive


def test_start_ignores_the_record_of_a_server_that_crashed(m):
    """Its pid is some other program's by now, and nothing answers."""
    folder, slug = m.repo()
    hostservers.register("my-app", free_port(), path=str(folder), slug=slug)
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 202


def test_start_refuses_what_cannot_be_served(m):
    folder, slug = m.repo()
    (folder / ".eyeball").rename(folder / "x")
    actions = [("POST", f"/api/repos/{slug}/start", None),
               ("POST", f"/api/repos/{slug}/restart", {"confirm": True}),
               ("PUT", f"/api/repos/{slug}/boot", {"on": True})]
    for route in actions:
        r = _call(m.local, route)
        assert r.status_code == 409 and "not set up" in r.json()["detail"]
    folder.rename(m.home / "moved")
    for route in actions:
        r = _call(m.local, route)
        assert r.status_code == 409 and "missing" in r.json()["detail"]
    assert m.runner.calls == []


def test_a_runner_error_is_a_502_with_its_message(m):
    _, slug = m.repo()
    m.runner.broken["start"] = "Unit not found"
    r = m.local.post(f"/api/repos/{slug}/start")
    assert (r.status_code, r.json()) == (502, {"detail": "Unit not found"})


SLUG_ACTIONS = [("POST", "stop", "stop"), ("POST", "restart", "restart"), ("DELETE", "", "stop")]


class _Closing:
    """A process that says nothing, as a `Server`."""

    def __init__(self, process):
        self.process = process

    def close(self):
        self.process.kill()
        self.process.wait()
        self.process.stdout.close()


def _act(m, slug, method, action, confirm=False):
    if method == "DELETE":
        return m.local.delete(f"/api/repos/{slug}?confirm={str(confirm).lower()}")
    return m.local.post(f"/api/repos/{slug}/{action}", json={"confirm": confirm})


@pytest.mark.parametrize("method,action,ran", SLUG_ACTIONS)
def test_stop_asks_when_terminals_are_open(m, server, method, action, ran):
    folder, slug = m.repo()
    m.runner.runs(slug, server(folder, slug=slug, sessions=2))
    r = _act(m, slug, method, action)
    assert (r.status_code, r.json()["sessions"]) == (409, 2)
    assert m.runner.calls == [] and m.book.read().repos
    assert _act(m, slug, method, action, confirm=True).status_code in (202, 204)
    assert m.runner.calls[0] == (ran, slug)


@pytest.mark.parametrize("terminal", [True, False])
def test_stop_does_not_ask_without_sessions(m, server, terminal):
    folder, slug = m.repo()
    m.runner.runs(slug, server(folder, slug=slug, terminal=terminal))
    assert _act(m, slug, "POST", "stop").status_code == 202


@pytest.mark.parametrize("method,action,ran", SLUG_ACTIONS)
def test_stop_asks_when_the_session_count_is_unknown(m, request, method, action, ran):
    folder, slug = m.repo()
    hung = subprocess.Popen(["sleep", "60"], stdout=subprocess.PIPE)
    hung.port = free_port()
    m.runner.runs(slug, _Closing(hung))
    hostservers.register("my-app", hung.port, pid=hung.pid, path=str(folder), slug=slug)
    request.addfinalizer(_Closing(hung).close)
    r = _act(m, slug, method, action)
    assert r.status_code == 409 and r.json()["sessions"] is None
    assert m.runner.calls == []
    assert _act(m, slug, method, action, confirm=True).status_code in (202, 204)


@pytest.mark.parametrize("terminal", [True, False])
def test_the_count_reads_a_real_repo_server(m, monkeypatch, terminal):
    """What the fake server answers is what `create_app` answers."""
    from eyeball import api

    folder, slug = m.repo()
    m.runner.states[slug] = "active"
    m.runner.pids[slug] = os.getpid()
    hostservers.register("my-app", 9400, path=str(folder), slug=slug)
    monkeypatch.setattr(m.runner, "stop", lambda slug: hostservers.unregister(9400))
    app = api.create_app(folder / ".eyeball", terminal=terminal)
    if terminal:
        app.state.terminals.argv = ["/bin/sh"]
    with TestClient(app, base_url="http://127.0.0.1:9400", headers=DASHBOARD,
                    client=("127.0.0.1", 1)) as repo:

        def fetch(port, timeout=5.0, path=""):
            r = repo.get(path)
            return r.status_code, r.json()

        monkeypatch.setattr(manager_mod.pairall, "loopback_fetch", fetch)
        if terminal:
            assert repo.post("/api/terminal/sessions").status_code == 201
            r = _act(m, slug, "POST", "stop")
            assert (r.status_code, r.json()["sessions"]) == (409, 1)
        else:
            assert _act(m, slug, "POST", "stop").status_code == 202


def test_a_repo_that_is_not_running_needs_no_confirmation(m):
    _, slug = m.repo()
    assert _act(m, slug, "POST", "stop").status_code == 202
    assert m.runner.calls == []
    m.runner.states[slug] = "starting"
    assert _act(m, slug, "POST", "stop").status_code == 202
    assert m.runner.calls == [("stop", slug)]
    assert _act(m, slug, "POST", "restart").status_code == 202


def test_stopping_a_hand_started_repo_ends_it(m, server):
    folder, slug = m.repo()
    running = server(folder, sessions=1)
    r = _act(m, slug, "POST", "stop")
    assert (r.status_code, r.json()["sessions"]) == (409, 1)
    assert running.alive
    assert _act(m, slug, "POST", "stop", confirm=True).status_code == 202
    assert not running.alive
    assert m.runner.calls == []


STOPS = pytest.mark.parametrize("method,action", [("POST", "stop"), ("DELETE", "")])


@STOPS
@pytest.mark.parametrize("state", ["failed", "failing", "active"])
def test_a_hand_started_server_beside_a_failing_unit_is_stopped_with_it(
        m, server, state, method, action):
    folder, slug = m.repo()
    running = server(folder, slug=slug)
    m.runner.states[slug] = state
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 409
    assert _act(m, slug, method, action, confirm=True).status_code in (202, 204)
    assert not running.alive
    assert m.runner.calls[0] == ("stop", slug)  # else the unit comes back


@STOPS
def test_every_server_of_the_repo_is_counted_and_stopped(m, server, method, action):
    folder, slug = m.repo()
    own, by_hand = server(folder, slug=slug, sessions=1), server(folder, sessions=2)
    m.runner.runs(slug, own)
    assert _act(m, slug, method, action).json()["sessions"] == 3
    assert _act(m, slug, method, action, confirm=True).status_code in (202, 204)
    assert not own.alive and not by_hand.alive


@STOPS
def test_a_server_still_there_after_a_stop_is_not_called_stopped(
        m, server, monkeypatch, method, action):
    folder, slug = m.repo()
    running = server(folder, slug=slug)
    m.runner.runs(slug, running)
    monkeypatch.setattr(manager_mod, "_GONE_GRACE", 0.2)
    monkeypatch.setattr(m.runner, "stop", lambda slug: None)
    r = _act(m, slug, method, action, confirm=True)
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    assert "sessions" not in r.json()
    assert running.alive and m.book.read().repos


@pytest.mark.parametrize("method,action,ran", SLUG_ACTIONS)
@pytest.mark.parametrize("state", ["active", "failing"])
def test_a_server_that_could_not_register_is_asked_about_too(
        m, server, state, method, action, ran):
    folder, slug = m.repo()
    m.runner.states[slug] = state
    r = _act(m, slug, method, action)  # nothing answers on its port
    assert r.status_code == 409 and r.json()["sessions"] is None
    unlisted = server(folder, sessions=2)
    hostservers.unregister(unlisted.port, pid=unlisted.process.pid)
    config.save(folder / ".eyeball", {"port": unlisted.port})
    assert _act(m, slug, method, action).json()["sessions"] == 2
    assert m.runner.calls == []
    assert _act(m, slug, method, action, confirm=True).status_code in (202, 204)
    assert m.runner.calls[0] == (ran, slug)


def test_a_second_action_on_a_busy_repo_is_refused(m, monkeypatch):
    _, slug = m.repo()
    _, other = m.repo("other")
    monkeypatch.setattr(manager_mod, "_BUSY_WAIT", 0.1)
    begun, finish = threading.Event(), threading.Event()
    plain = m.runner.start

    def slow(slug_):
        if slug_ == slug:
            begun.set()
            finish.wait(5)
        plain(slug_)

    monkeypatch.setattr(m.runner, "start", slow)
    first = threading.Thread(target=lambda: m.local.post(f"/api/repos/{slug}/start"))
    first.start()
    try:
        assert begun.wait(5)
        r = m.client(("127.0.0.1", 2)).post(f"/api/repos/{slug}/start")
        assert r.status_code == 409 and "busy" in r.json()["detail"]
        assert m.client(("127.0.0.1", 3)).post(f"/api/repos/{other}/start").status_code == 202
    finally:
        finish.set()
        first.join(5)
    assert m.local.post(f"/api/repos/{slug}/start").status_code == 202


def _signals(monkeypatch):
    """What `os.kill` is asked to send, recorded and not delivered."""
    sent = []
    real = os.kill

    def kill(pid, number):
        if number:
            sent.append((pid, number))
        if number in (0, signal.SIGKILL):  # SIGKILL: how the tests clean up
            real(pid, number)

    monkeypatch.setattr(os, "kill", kill)
    return sent


def test_a_server_that_does_not_answer_is_never_signalled(m, monkeypatch):
    folder, slug = m.repo()
    bystander = subprocess.Popen(["sleep", "60"])
    try:
        hostservers.register("my-app", free_port(), pid=bystander.pid, path=str(folder))
        sent = _signals(monkeypatch)
        r = _act(m, slug, "POST", "stop", confirm=True)
        assert r.status_code == 409 and "terminal" in r.json()["detail"]
        assert "sessions" not in r.json()
        r = _act(m, slug, "DELETE", "", confirm=True)
        assert r.status_code == 409 and m.book.read().repos
        assert sent == [] and bystander.poll() is None
    finally:
        monkeypatch.undo()
        bystander.kill()
        bystander.wait()


def test_another_repos_server_on_that_port_is_never_signalled(m, server, monkeypatch):
    folder, slug = m.repo()
    config.server_id(folder / ".eyeball")
    server(folder, server_id="another")
    sent = _signals(monkeypatch)
    assert _act(m, slug, "POST", "stop", confirm=True).status_code == 409
    assert sent == []


@pytest.mark.parametrize("pid", ["reused", "own", "changed"])
def test_a_pid_that_is_not_the_servers_is_never_signalled(m, server, monkeypatch, pid):
    """The port answers as this repo, but the record names another process."""
    folder, slug = m.repo()
    running = server(folder)
    bystander = subprocess.Popen(["sleep", "60"])
    try:
        hostservers.unregister(running.port, pid=running.process.pid)
        other = os.getpid() if pid == "own" else bystander.pid
        if pid == "changed":  # between the question and the signal
            first = hostservers.Entry(
                "my-app", running.port, running.process.pid, path=str(folder))
            monkeypatch.setattr(manager_mod, "_holds_port", lambda pid, port: None)  # as on macOS
            answers = iter([[first]])
            monkeypatch.setattr(hostservers, "live", lambda: next(
                answers, [hostservers.Entry("my-app", running.port, other, path=str(folder))]))
        else:
            hostservers.register("my-app", running.port, pid=other, path=str(folder))
        sent = _signals(monkeypatch)
        assert _act(m, slug, "POST", "stop", confirm=True).status_code == 409
        assert sent == []
    finally:
        monkeypatch.undo()
        bystander.kill()
        bystander.wait()


def test_a_hand_started_server_that_will_not_stop_is_said(m, server, monkeypatch):
    folder, slug = m.repo()
    running = server(folder)
    monkeypatch.setattr(manager_mod, "_STOP_GRACE", 0.2)
    sent = _signals(monkeypatch)
    r = _act(m, slug, "DELETE", "", confirm=True)
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    assert sent == [(running.process.pid, signal.SIGTERM)] and m.book.read().repos
    assert running.alive


# -- at boot and removing --------------------------------------------------


def test_at_boot(m):
    _, slug = m.repo()
    m.runner.boot_command = 'loginctl enable-linger "$USER"'
    r = m.local.put(f"/api/repos/{slug}/boot", json={"on": True})
    assert (r.status_code, r.json()) == (200, {"command": 'loginctl enable-linger "$USER"'})
    assert m.book.read().repos[0].at_boot is True
    m.runner.boot_command = None
    r = m.local.put(f"/api/repos/{slug}/boot", json={"on": False})
    assert r.json() == {"command": None} and m.book.read().repos[0].at_boot is False


def test_at_boot_is_refused_or_failing(m):
    _, slug = m.repo()
    m.runner.broken["set_boot"] = "systemd said no"
    assert m.local.put(f"/api/repos/{slug}/boot", json={"on": True}).status_code == 502
    assert m.book.read().repos[0].at_boot is False
    m.runner.boot_supported = False
    r = m.local.put(f"/api/repos/{slug}/boot", json={"on": True})
    assert r.status_code == 409 and r.json()["detail"]


def test_remove_leaves_the_folder_untouched(m, server):
    folder, slug = m.repo()
    m.runner.runs(slug, server(folder, slug=slug))

    def files():
        return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    before = files()
    assert folder / ".eyeball/db.sqlite" in before
    assert m.local.delete(f"/api/repos/{slug}").status_code == 204
    assert m.runner.calls == [("stop", slug), ("set_boot", slug, False)]
    assert m.book.read().repos == () and files() == before


def test_a_missing_repo_can_be_removed(m):
    folder, slug = m.repo()
    m.runner.boot_supported = False
    folder.rename(m.home / "moved")
    assert m.local.delete(f"/api/repos/{slug}").status_code == 204
    assert m.runner.calls == [] and m.book.read().repos == ()


@pytest.mark.parametrize("step", ["state", "stop", "set_boot"])
def test_a_repo_that_cannot_be_stopped_stays_listed(m, step):
    _, slug = m.repo()
    m.runner.states[slug] = "active"
    m.runner.broken[step] = "no answer from systemd"
    r = m.local.delete(f"/api/repos/{slug}?confirm=true")
    assert (r.status_code, r.json()["detail"]) == (502, "no answer from systemd")
    assert m.book.read().repos


# -- phones ----------------------------------------------------------------


def test_the_phone_link_on_this_machine(m, monkeypatch):
    folder, _ = m.repo()
    hostservers.register("my-app", 9400)
    monkeypatch.setattr(access.pairall, "loopback_fetch", lambda port: (200, {
        "hosts": ["my-box"], "secure": True, "token": "T", "pair": "P"}))
    body = m.local.get("/api/phone-link/all").json()
    assert body["host"] == "my-box" and body["link"].startswith("eyeball://connect?")
    assert body["servers"][0]["token"] == "T"
    assert m.local.get("/api/phone-link/all?host=other").json()["host"] == "other"


def test_the_phone_link_for_an_unlocked_remote_owner(m, monkeypatch, caplog):
    """The same body as on this machine, asked of the repos over loopback."""
    from eyeball import api

    folder, _ = m.repo()
    eyeball_dir = folder / ".eyeball"
    (eyeball_dir / "remote_token").write_text("the-repos-old-token\n")
    repo = TestClient(
        api.create_app(
            eyeball_dir, keyring=Keyring(eyeball_dir, machine=m.machine),
            devices=MachineGate(m.machine, config.db_path(eyeball_dir)), machine=m.machine,
            allowed_hosts=["my-box"], live_ports=(9400, 9401)),
        base_url="http://127.0.0.1:9400", headers=DASHBOARD, client=("127.0.0.1", 1))
    hostservers.register("my-app", 9400)

    def fetch(port):
        r = repo.get("/api/phone-link")
        return r.status_code, r.json()

    monkeypatch.setattr(access.pairall, "loopback_fetch", fetch)
    m.lock.password.set(PASSWORD)
    caplog.set_level("DEBUG")
    r = m.remote.get("/api/phone-link/all?host=my-box", headers=_unlocked(m, _phone(m)))
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body, here = r.json(), m.local.get("/api/phone-link/all?host=my-box").json()
    [server] = body["servers"]
    assert set(body) == set(here) and set(server) == {"repo", "port", "secure", "token", "pair"}
    assert server["token"] == m.machine.token()  # the one this caller signed in with
    assert "the-repos-old-token" not in r.text
    assert server["token"] not in caplog.text and server["pair"] not in caplog.text


def test_the_login_link(m, caplog):
    caplog.set_level("DEBUG")
    r = m.local.get("/api/login-link")
    assert r.json() == {"url": f"https://my-box:7307/login?token={m.machine.token()}"}
    assert r.headers["cache-control"] == "no-store"
    m.lock.password.set(PASSWORD)
    phone = _unlocked(m, _phone(m))
    there = m.remote.get("/api/login-link", headers=phone)
    assert there.json() == r.json() and there.headers["cache-control"] == "no-store"
    assert m.machine.token() not in caplog.text


LINKS = ["/api/login-link", "/api/phone-link"]


@pytest.mark.parametrize("path", LINKS)
def test_no_link_trades_an_old_token_for_the_new_one(m, monkeypatch, path):
    """A caller whose token is rotated away while it asks gets nothing."""
    monkeypatch.setattr(Keyring, "owner_token_for", lambda self, scope: None)
    r = m.local.get(path)
    assert r.status_code == 403 and "sign in again" in r.json()["detail"]


@pytest.mark.parametrize("path", LINKS)
@pytest.mark.parametrize("remote,address,says", [
    (False, "http://127.0.0.1:7307", "Reach from other devices"),
    (True, None, "allowed host names"),
])
def test_without_an_address_for_others_there_is_no_link(home, remote, address, says, path):
    m = Manager(home, remote=remote, address=lambda: address)
    r = m.local.get(path)
    assert r.status_code == 409 and says in r.json()["detail"]
    assert r.headers["cache-control"] == "no-store"


def _packed(link):
    query = parse_qs(urlsplit(link).query)
    [raw] = query["manager"]
    return query["host"], json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))


@pytest.mark.parametrize("address,host,port,secure", [
    ("https://my-box.example.ts.net:7307", "my-box.example.ts.net", 7307, True),
    ("http://100.64.0.7:7400", "100.64.0.7", 7400, False),
    ("http://[fd7a::1]:7307", "fd7a::1", 7307, False),
])
def test_the_computers_phone_link_needs_no_repo(home, address, host, port, secure):
    m = Manager(home, address=lambda: address)
    assert m.book.read().repos == ()
    r = m.local.get("/api/phone-link")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert set(body) == {"link", "host", "app"}
    assert (body["host"], body["app"]) == (host, "1.1.0")
    hosts, manager = _packed(body["link"])
    assert hosts == [host]
    assert manager.pop("pair")
    assert manager == {"port": port, "secure": secure, "token": m.machine.token()}


def test_the_computers_phone_link_lets_in_one_phone(m, caplog):
    caplog.set_level("DEBUG")
    _, manager = _packed(m.local.get("/api/phone-link").json()["link"])
    scan = {"cookie": f"eyeball_remote={manager['token']}", "x-eyeball-pair": manager["pair"]}
    first = m.remote.get("/api/repos", headers=scan)
    assert first.status_code == 200 and first.headers["x-eyeball-device"]
    second = m.client(("10.0.0.10", 1)).get("/api/repos", headers=scan)
    assert (second.status_code, second.json()) == (403, {"detail": "device_pending"})
    assert manager["token"] not in caplog.text and manager["pair"] not in caplog.text


def _scanned(m, address="10.0.0.20"):
    """A phone that scanned the code: its id, its secret and its headers."""
    token = m.machine.token()
    r = m.client((address, 1)).get("/api/repos", headers={
        "cookie": f"eyeball_remote={token}", "x-eyeball-pair": m.gate.mint_pairing()})
    secret = r.headers["x-eyeball-device"]
    return m.gate.list()[0]["id"], secret, {
        "cookie": f"eyeball_remote={token}; eyeball_device={secret}"}


def _replace(client, secrets, headers=None):
    return client.post("/api/devices/replace", json={"secrets": secrets}, headers=headers or {})


def test_a_phone_replaces_its_old_records(m, caplog):
    caplog.set_level("DEBUG")
    (_, one, _), (_, two, _) = _scanned(m), _scanned(m)
    new, own, headers = _scanned(m)
    r = _replace(m.remote, [one, two, own, "unknown"], headers)
    assert (r.status_code, r.json()) == (200, {"replaced": 2})
    assert m.gate.owner_ids() == {new}
    assert _replace(m.remote, ["unknown"], headers).json() == {"replaced": 0}
    assert not any(secret in caplog.text for secret in (one, two, own))


def test_a_phone_locked_out_stays_locked_out_after_scanning_again(m):
    m.lock.password.set(PASSWORD)
    _, old, before = _scanned(m)
    for _ in range(termlock.PER_DEVICE_LIMIT):
        m.remote.post("/api/terminal/unlock", json={"password": "wrong"}, headers=before)
    _, _, after = _scanned(m)
    assert _replace(m.remote, [old], after).json() == {"replaced": 1}
    r = m.remote.post("/api/terminal/unlock", json={"password": PASSWORD}, headers=after)
    assert (r.status_code, r.json()["locked_out"]) == (423, True)


def test_only_a_device_the_owner_let_in_replaces_records(m):
    old, secret, headers = _scanned(m)
    token = {"cookie": f"eyeball_remote={m.machine.token()}"}
    assert _replace(m.local, [secret]).status_code == 403
    assert _replace(m.remote, [secret]).status_code == 401
    r = _replace(m.remote, [secret], token)
    assert (r.status_code, r.json()) == (403, {"detail": "device_pending"})
    bare = TestClient(m.app, base_url=f"http://{HOST}", client=("10.0.0.9", 1))
    assert _replace(bare, [secret], headers).status_code == 403
    assert old in m.gate.owner_ids()


def test_a_manager_without_devices_replaces_none(home):
    assert _replace(Manager(home, remote=False).local, ["x"]).status_code == 403


def test_a_secret_that_is_no_text_is_refused_not_a_crash(m):
    """JSON can hold half a character, which cannot be encoded to be looked up."""
    old, _, headers = _scanned(m)
    r = m.remote.post("/api/devices/replace", content='{"secrets": ["s3cret\\ud800"]}',
                      headers={**headers, "content-type": "application/json"})
    assert r.status_code == 422 and "s3cret" not in r.text
    assert m.gate.owner_ids() == {old}


@pytest.mark.parametrize("secrets", [["s3cret"] * 101, ["s3cret" * 100], "s3cret", ["s3cret", 1]])
def test_a_malformed_replacement_is_refused_without_repeating_it(m, secrets):
    _, _, headers = _scanned(m)
    r = _replace(m.remote, secrets, headers)
    assert r.status_code == 422 and "s3cret" not in r.text


def _register_phone(folder, *tokens, device_id=None):
    config.server_id(folder / ".eyeball")
    conn = store.connect(config.db_path(folder / ".eyeball"))
    try:
        for token in tokens:
            store.add_push_token(conn, token, device_id)
    finally:
        conn.close()


def _buzz(client, method, headers=None, token=PHONE_A):
    return client.request(method, "/api/push/tokens", json={"token": token}, headers=headers or {})


def test_a_phone_registers_once_with_the_computer(m, caplog):
    caplog.set_level("DEBUG")
    phone, _, headers = _scanned(m)
    for _ in range(2):
        assert _buzz(m.remote, "POST", headers).status_code == 204
    assert m.machine.push_tokens({phone}) == [PHONE_A]
    assert _buzz(m.remote, "POST", headers, "abc").status_code == 422
    assert _buzz(m.local, "POST").status_code == 403
    for _ in range(2):
        assert _buzz(m.remote, "DELETE", headers).status_code == 204
    assert m.machine.push_tokens({phone}) == []
    assert PHONE_A not in caplog.text


def test_a_phone_turned_away_while_it_registers_is_refused(m, monkeypatch):
    phone, _, headers = _scanned(m)
    real = m.machine.add_push_token

    def turned_away_first(token, device_id):
        MachineGate(Machine(), None).deny(device_id)
        real(token, device_id)

    monkeypatch.setattr(m.machine, "add_push_token", turned_away_first)
    assert _buzz(m.remote, "POST", headers).status_code == 403
    assert m.machine.push_tokens({phone}) == []


def test_a_phone_that_scanned_buzzes_from_every_repo_before_it_registers(m):
    """The repos' servers drop the tokens of its old records."""
    known, _ = m.repo("known")
    unknown, _ = m.repo("unknown")
    gone, _ = m.repo("gone")
    old, secret, _ = _scanned(m)
    _register_phone(known, PHONE_A, device_id=old)
    gone.rename(m.home / "moved")
    new, _, headers = _scanned(m)
    assert _replace(m.remote, [secret], headers).json() == {"replaced": 1}
    assert m.machine.push_tokens({new}) == [PHONE_A]
    for folder in (known, unknown):
        db = config.db_path(folder / ".eyeball")
        MachineGate(Machine(), db)  # the repo's server, catching up
        sent = []
        push.Pusher(folder / ".eyeball", machine=Machine(),
                    post=lambda url, msgs: sent.extend(msgs) or {})._send("reply")
        assert [msg["to"] for msg in sent] == [PHONE_A]


def _alerted(m, *folders, dead=False):
    posted = []

    def post(url, payload):
        posted.extend(payload)
        said = {"status": "error", "details": {"error": "DeviceNotRegistered"}}
        return {"data": [said if dead else {"status": "ok"}] * len(payload)}

    push.notify_machine(m.machine, list(folders), "device", m.machine.allowed_owners(), post=post)
    return [(p["to"], p["title"], p["data"]["server"]) for p in posted]


def test_a_new_device_buzzes_the_computers_phone_with_no_repo_at_all(m, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "my-box")
    posted, done = [], threading.Event()

    def send(msgs, post):
        posted.extend(msgs)
        done.set()
        return []

    _, _, headers = _scanned(m)
    assert _buzz(m.remote, "POST", headers).status_code == 204
    monkeypatch.setattr(push, "send", send)
    m.remote.get("/api/repos", headers={"cookie": f"eyeball_remote={m.machine.token()}"})
    assert done.wait(5)
    listed = m.local.get("/api/repos").json()["machine"]
    assert posted == [{
        "to": PHONE_A, "title": "Device waiting at my-box", "sound": "default",
        "data": {"server": listed["id"], "kind": "device"},
    }]


def test_a_phone_known_in_both_places_gets_the_computers_message(m):
    folder, _ = m.repo()
    phone, _, _ = _scanned(m)
    m.machine.add_push_token(PHONE_A, phone)
    _register_phone(folder, PHONE_A, PHONE_B)
    assert sorted(_alerted(m, folder)) == [
        (PHONE_A, f"Device waiting at {socket.gethostname()}", m.machine.id),
        (PHONE_B, "Device waiting at my-app", config.server_id(folder / ".eyeball")),
    ]


def test_the_computers_buzz_follows_the_repos_switches(m):
    quiet, _ = m.repo("quiet", buzz=False)
    loud, _ = m.repo("loud")
    phone, _, _ = _scanned(m)
    m.machine.add_push_token(PHONE_A, phone)
    assert len(_alerted(m, quiet, loud)) == 1
    assert _alerted(m, quiet) == []
    # A folder that is gone or not set up has no switch.
    assert _alerted(m, quiet, m.home / "nowhere") == []
    assert len(_alerted(m, m.home / "nowhere")) == 1


def test_an_alert_drops_the_computers_dead_token(m):
    phone, _, _ = _scanned(m)
    m.machine.add_push_token(PHONE_A, phone)
    assert len(_alerted(m, dead=True)) == 1
    assert m.machine.push_tokens({phone}) == []


def test_a_new_device_alert_goes_once_per_push_token(m):
    first, _ = m.repo("first")
    second, _ = m.repo("second")
    quiet, _ = m.repo("quiet", buzz=False)
    gone, _ = m.repo("gone")
    empty, _ = m.repo("empty")
    _register_phone(first, PHONE_A)
    _register_phone(second, PHONE_A, PHONE_B)
    _register_phone(quiet, "ExponentPushToken[quiet]")
    gone.rename(m.home / "moved")
    config.db_path(empty / ".eyeball").unlink()
    posted = []
    dead = {"status": "error", "details": {"error": "DeviceNotRegistered"}}

    def post(url, payload):
        posted.append(payload)
        return {"data": [dead] * len(payload)}

    folders = [Path(r.path) for r in m.book.read().repos]
    push.notify_machine(m.machine, folders, "device", set(), post=post)
    [messages] = posted
    ids = {f.name: config.server_id(f / ".eyeball") for f in (first, second)}
    assert [(p["to"], p["title"], p["data"]["server"]) for p in messages] == [
        (PHONE_A, "Device waiting at first", ids["first"]),
        (PHONE_B, "Device waiting at second", ids["second"]),
    ]
    push.notify_machine(m.machine, folders, "device", set(), post=post)
    assert len(posted[1]) == 2  # the repos' databases are theirs to change


def test_a_forgotten_phone_is_not_alerted(m, monkeypatch):
    """A repo that is not running still holds its push token."""
    folder, _ = m.repo()
    posted, done = [], threading.Event()
    real = push.notify_machine

    def notify(machine, folders, kind, owners):
        real(machine, folders, kind, owners, post=lambda url, msgs: posted.extend(msgs) or {})
        done.set()

    _phone(m)
    kept = m.gate.list()[0]["id"]
    _register_phone(folder, "ExponentPushToken[forgotten]", device_id="no-longer-there")
    _register_phone(folder, PHONE_A, device_id=kept)
    _register_phone(folder, PHONE_B)  # from before devices existed
    denied, _, _ = _scanned(m)
    _register_phone(folder, "ExponentPushToken[denied]", device_id=denied)
    conn = store.connect(m.machine.db)  # as 0.2.1 does it, which leaves the token
    conn.execute("INSERT INTO push_tokens VALUES ('ExponentPushToken[left]', ?, 'x')", (denied,))
    conn.execute("UPDATE devices SET state = 'denied' WHERE id = ?", (denied,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(push, "notify_machine", notify)
    m.remote.get("/api/repos", headers={"cookie": f"eyeball_remote={m.machine.token()}"})
    assert done.wait(5)
    assert sorted(msg["to"] for msg in posted) == [PHONE_A, PHONE_B]


def test_an_alert_leaves_a_crashed_repo_as_it_is(m):
    folder, _ = m.repo()
    eyeball_dir = folder / ".eyeball"
    held = store.connect(config.db_path(eyeball_dir))
    try:
        _register_phone(folder, PHONE_A)
        left = {p: p.read_bytes() for p in eyeball_dir.glob("db.sqlite*")}
    finally:
        held.close()
    for path, data in left.items():
        path.write_bytes(data)
    (eyeball_dir / "db.sqlite-shm").unlink()

    def snapshot():
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in eyeball_dir.iterdir()}

    before, posted = snapshot(), []
    push.notify_machine(m.machine, [folder], "device", set(), post=lambda url, msgs: posted.extend(msgs) or {})
    assert [msg["to"] for msg in posted] == [PHONE_A]
    assert snapshot() == before


def test_an_alert_that_cannot_be_sent_is_one_warning(m, caplog):
    folder, _ = m.repo()
    _register_phone(folder, PHONE_A)

    def post(url, payload):
        raise ConnectionError("no route")

    push.notify_machine(m.machine, [folder], "device", set(), post=post)
    [record] = [r for r in caplog.records if "push" in r.message]
    assert record.exc_info is None and PHONE_A not in caplog.text


def test_a_waiting_device_and_a_lockout_alert_off_the_request(m, monkeypatch):
    folder, _ = m.repo()
    release, seen = threading.Event(), []

    def slow(machine, folders, kind, owners):
        release.wait(5)
        seen.append((folders, kind, threading.current_thread()))

    monkeypatch.setattr(push, "notify_machine", slow)
    m.lock.password.set(PASSWORD)
    phone = _phone(m)  # answered while the alert still waits
    for _ in range(termlock.PER_DEVICE_LIMIT):
        r = m.remote.post("/api/terminal/unlock", json={"password": "wrong!!!"}, headers=phone)
        assert r.status_code == 403
    assert seen == []
    release.set()
    deadline = time.monotonic() + 5
    while len(seen) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert sorted(k for _, k, _ in seen) == ["device", "lockout"]
    assert all(f == [folder] for f, _, _ in seen)


# -- the page --------------------------------------------------------------


def test_without_a_built_page_the_api_still_works(home, monkeypatch, caplog, tmp_path):
    from eyeball import api

    monkeypatch.setattr(api, "__file__", str(tmp_path / "api.py"))
    m = Manager(home)
    assert "no built dashboard" in caplog.text
    assert m.local.get("/").status_code == 404
    assert m.local.get("/api/repos").status_code == 200


def test_the_start_page_is_the_managers(home, monkeypatch, tmp_path):
    from eyeball import api

    static = tmp_path / "static"
    static.mkdir()
    (static / "manager.html").write_text("the manager")
    (static / "index.html").write_text("a repo")
    monkeypatch.setattr(api, "__file__", str(tmp_path / "api.py"))
    m = Manager(home)
    assert m.local.get("/").text == "the manager"
    assert m.remote.get("/").status_code == 303


@pytest.mark.parametrize("page", ["index.html", "manager.html"])
def test_a_browser_asks_each_time_it_shows_the_page(monkeypatch, tmp_path, page):
    """One that shows what it has kept does not see that it was signed out."""
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / page).write_text("a page")
    (static / "assets/main-1a2b.js").write_text("1")
    monkeypatch.setattr(api, "__file__", str(tmp_path / "api.py"))
    app = FastAPI()
    api._mount_static(app, page)
    client = TestClient(app)
    for path in ("/", f"/{page}"):
        first = client.get(path)
        assert (first.text, first.headers["cache-control"]) == ("a page", "no-cache")
    again = client.get(f"/{page}", headers={"if-none-match": first.headers["etag"]})
    assert (again.status_code, again.headers["cache-control"]) == (304, "no-cache")
    assert "cache-control" not in client.get("/assets/main-1a2b.js").headers


# -- settings --------------------------------------------------------------

SECRET = "s3cret-value"
OPEN = {"host": "0.0.0.0", "allowed_hosts": ["my-box.example.ts.net"],
        "tls_cert": None, "tls_key": None}
CLOSED = {"host": "127.0.0.1", "allowed_hosts": [], "tls_cert": None, "tls_key": None}


def test_machine_settings_are_saved_one_by_one(m):
    assert m.local.get("/api/settings").json() == {
        "network": CLOSED, "open_by_themselves": [],
        "terminal": False, "voice": False, "service_path": None, "service_path_problem": None,
        "voice_service": "not_set_up", "terminal_password": False, "tailscale": None}
    r = m.local.put("/api/settings", json={"network": OPEN, "service_path": "/my/bin:/usr/bin"})
    assert r.status_code == 200, r.text
    assert (r.json()["network"], r.json()["service_path"]) == (OPEN, "/my/bin:/usr/bin")
    assert runner.read_service_env() == {"PATH": "/my/bin:/usr/bin"}
    m.local.put("/api/settings", json={"terminal": True})
    assert m.local.get("/api/settings").json() == {**r.json(), "terminal": True}
    assert m.book.read().settings.network == Network("0.0.0.0", ("my-box.example.ts.net",))


def test_tailscale_can_be_saved_for_the_machine_and_for_a_repo(m):
    wanted = {**OPEN, "host": "tailscale"}
    _, slug = m.repo()
    for path in ("/api/settings", f"/api/repos/{slug}/settings"):
        r = m.local.put(path, json={"network": wanted})
        assert (r.status_code, r.json()["network"]) == (200, wanted), r.text
        assert m.local.put(path, json={"network": {"host": "tail"}}).status_code == 422
    saved = m.book.read()
    assert saved.settings.network.host == saved.repos[0].network.host == "tailscale"


@pytest.mark.parametrize("remote", [True, False])
def test_the_settings_say_whether_there_is_a_terminal_password(home, remote):
    """Also a manager for this computer only, which has no lock itself."""
    m = Manager(home, remote=remote)
    assert m.local.get("/api/settings").json()["terminal_password"] is False
    termlock.TerminalLock.default("any").password.set(PASSWORD)
    r = m.local.get("/api/settings")
    assert r.json()["terminal_password"] is True and PASSWORD not in r.text


def test_the_settings_name_the_repos_that_stay_open(m):
    """Turning the machine off does not reach a repo with its own address."""
    m.repo("follows")
    for name, own in (("my-app", OPEN), ("website", CLOSED)):
        _, slug = m.repo(name)
        assert m.local.put(f"/api/repos/{slug}/settings", json={"network": own}).status_code == 200
    assert m.local.get("/api/settings").json()["open_by_themselves"] == ["my-app"]
    r = m.local.put("/api/settings", json={"network": CLOSED})
    assert r.json()["open_by_themselves"] == ["my-app"]


@pytest.mark.parametrize("body,says", [
    ({"network": {"host": "192.0.2.7"}}, "192.0.2.7"),
    ({"network": {"host": "0.0.0.0", "tls_cert": "/nowhere.crt"}}, "both"),
    ({"network": {"host": "0.0.0.0", "tls_certificate": "/x.crt"}}, "tls_certificate"),
    ({"network": {}}, "host"),
    ({"network": None}, "network"),
    ({"terminal": "yes"}, "terminal"),
    ({"terminal": None}, "terminal"),
    ({"voice_service": "ready"}, "voice_service"),
    ({"terminal_password": True}, "terminal_password"),
    ({"service_path": "/a\n/b"}, "line break"),
    ({"service_path": " "}, "empty"),
])
def test_a_refused_setting_changes_nothing(m, body, says):
    r = m.local.put("/api/settings", json={"voice": True, "service_path": "/x", **body})
    assert r.status_code == 422 and says in r.json()["detail"], r.text
    assert not m.book.path.exists() and runner.read_service_env() == {}


@pytest.mark.parametrize("before", [None, "# mine\nPATH=/old\nX=1\n"])
def test_settings_that_cannot_be_saved_leave_nothing_behind(m, monkeypatch, before):
    m.local.put("/api/settings", json={"voice": True})
    env, book = m.book.dir / "service.env", m.book.path.read_bytes()
    if before is not None:
        env.write_text(before)
    real = os.replace

    def replace_(source, target):
        if Path(target) == m.book.path:
            raise OSError(28, "No space left on device")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace_)
    r = m.local.put("/api/settings", json={"terminal": True, "service_path": "/new"})
    assert r.status_code == 409 and "No space left" in r.json()["detail"]
    assert m.book.path.read_bytes() == book
    assert (env.read_text() if env.exists() else None) == before


def test_a_service_env_that_cannot_be_written_saves_nothing_else(m):
    m.book.dir.joinpath("service.env").write_bytes(b"\xff\0")
    r = m.local.put("/api/settings", json={"terminal": True, "service_path": "/new"})
    assert r.status_code == 502 and not m.book.path.exists()


def test_a_damaged_service_env_does_not_lock_the_settings(m):
    m.book.dir.joinpath("service.env").write_bytes(b"\xff\0")
    shown = m.local.get("/api/settings").json()
    assert shown["service_path"] is None and "service.env" in shown["service_path_problem"]
    assert m.local.put("/api/settings", json={"terminal": True}).status_code == 200
    r = m.local.put("/api/settings", json={"service_path": "/x"})
    assert r.status_code == 502 and "service.env" in r.json()["detail"]


def test_repo_settings_are_saved_and_can_follow_the_machine_again(m):
    _, slug = m.repo()
    url = f"/api/repos/{slug}/settings"
    assert m.local.get(url).json() == {
        "tester": False, "probe": False, "terminal": None, "voice": None,
        "network": None, "env_names": []}
    changes = {"tester": True, "probe": True, "terminal": False, "voice": True, "network": OPEN}
    r = m.local.put(url, json=changes)
    assert r.status_code == 200 and r.json() == {**changes, "env_names": []}
    r = m.local.put(url, json={"network": None, "terminal": None})
    assert r.json() == {**changes, "network": None, "terminal": None, "env_names": []}
    assert m.book.read().repos[0].network is None
    r = m.local.put(url, json={"tester": False, "network": {"host": "192.0.2.7"}})
    assert r.status_code == 422 and "192.0.2.7" in r.json()["detail"]
    assert m.book.read().repos[0].tester is True
    assert m.local.put("/api/repos/none/settings", json={"tester": True}).status_code == 404


def test_env_values_are_never_returned(m, caplog):
    _, slug = m.repo()
    url = f"/api/repos/{slug}/settings"
    said = [m.local.put(url, json={"env_set": {"API_KEY": SECRET, "PEM": f"{SECRET}\nb\n"}})]
    assert said[0].json()["env_names"] == ["API_KEY", "PEM"]
    said += [m.local.get(url), m.local.get("/api/repos")]
    for bad in (
        {"env_set": {"HOME": SECRET}}, {"env_set": {"XDG_CONFIG_HOME": SECRET}},
        {"env_set": {"1X": SECRET}}, {"env_set": {"A=B": SECRET}}, {"env_set": {"": SECRET}},
        {"env_set": {"A": f"{SECRET}\0"}}, {"env_set": {"A": [SECRET]}},
        {"env_set": SECRET}, {"env_set": [SECRET]}, {"env_set": {"A": SECRET}, "tester": SECRET},
        {"env_set": {"A": SECRET}, "network": {"host": "192.0.2.7"}},
    ):
        said.append(m.local.put(url, json=bad))
        assert said[-1].status_code == 422, bad
    broken = '{"env_set": {"A": "%s", "B": }}' % SECRET
    said.append(m.local.put(url, content=broken, headers={"content-type": "application/json"}))
    surrogate = '{"env_set": {"A": "%s\\ud800"}}' % SECRET
    said.append(m.local.put(url, content=surrogate, headers={"content-type": "application/json"}))
    assert [r.status_code for r in said[-2:]] == [422, 422]
    assert all(SECRET not in r.text for r in said) and SECRET not in caplog.text
    assert "XDG_CONFIG_HOME" in said[4].json()["detail"]
    assert m.book.read().repos[0].env == {"API_KEY": SECRET, "PEM": f"{SECRET}\nb\n"}
    m.local.put(url, json={"env_set": {"B": "2"}, "env_remove": ["PEM", "NONE"]})
    assert m.book.read().repos[0].env == {"API_KEY": SECRET, "B": "2"}


def test_a_wrong_unlock_body_does_not_repeat_the_password(m):
    m.lock.password.set(PASSWORD)
    r = m.remote.post("/api/terminal/unlock", json={"password": [PASSWORD]}, headers=_phone(m))
    assert r.status_code == 422 and PASSWORD not in r.text


@pytest.mark.parametrize("body,manager_too", [
    ({"network": OPEN}, True), ({"terminal": True}, False), ({"service_path": "/new"}, False)])
def test_saving_a_setting_marks_restart_needed_and_restarts_nothing(home, body, manager_too):
    restarts = []
    m = Manager(home, on_restart=lambda: restarts.append(1))
    folder, slug = m.repo()
    hostservers.register("my-app", 9400, path=str(folder), slug=slug,
                         settings=m.book.fingerprint(slug))
    hostservers.register_manager(7307, "1", m.book.fingerprint(None), remote=True)

    def needed():
        shown = m.local.get("/api/repos").json()
        return shown["machine"]["restart_needed"], shown["repos"][0]["restart_needed"]

    assert needed() == (False, False)
    assert m.local.put("/api/settings", json=body).status_code == 200
    assert needed() == (manager_too, True)
    assert restarts == [] and m.runner.calls == []


def test_a_repo_with_its_own_path_does_not_follow_the_machines(m):
    _, slug = m.repo()
    m.local.put(f"/api/repos/{slug}/settings", json={"env_set": {"PATH": "/own"}})
    before = m.book.fingerprint(slug)
    m.local.put("/api/settings", json={"service_path": "/new"})
    assert m.book.fingerprint(slug) == before


def test_restart_answers_before_it_happens(home):
    order = []
    m = Manager(home, on_restart=lambda: order.append("restart"))
    async def watched(scope, receive, send):
        async def sent(message):
            order.append(message["type"])
            await send(message)
        await m.app(scope, receive, sent)

    client = TestClient(watched, base_url=f"http://{HOST}", headers=DASHBOARD,
                        client=("127.0.0.1", 1))
    r = client.post("/api/restart")
    assert (r.status_code, r.json()) == (202, {"ok": True})
    assert order[-1] == "restart" and "http.response.body" in order


@pytest.mark.parametrize("content,status", [
    (None, "not_set_up"),
    ('{"token": "tok-secret"}', "ready"),
    ('{"token": "tok-secret", "url": "ftp://tok-secret"}', "invalid"),
    ('{"token": ["tok-secret"]}', "invalid"),
    ('{"token": "tok-secret"', "invalid"),
    ('{"token_file": "/nowhere/tok-secret"}', "invalid"),
])
def test_voice_service_status_never_carries_the_token(m, content, status):
    if content is not None:
        (termlock.config_dir() / "transcribe.json").write_text(content)
    r = m.local.get("/api/settings")
    assert r.json()["voice_service"] == status and "tok-secret" not in r.text


def test_voice_can_be_turned_on_before_transcribe_is_set_up(m):
    r = m.local.put("/api/settings", json={"voice": True})
    assert (r.status_code, r.json()["voice"], r.json()["voice_service"]) == (
        200, True, "not_set_up")


@pytest.mark.parametrize("act", [
    lambda m, slug: m.local.post(f"/api/repos/{slug}/stop"),
    lambda m, slug: m.local.delete(f"/api/repos/{slug}"),
])
def test_a_repo_on_its_way_down_is_waited_for(m, act):
    """Its server may have left the registry already."""
    _, slug = m.repo()
    m.runner.states[slug] = "stopping"
    assert act(m, slug).status_code in (202, 204)
    assert m.runner.calls[0] == ("stop", slug)
