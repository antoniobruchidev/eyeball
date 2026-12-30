import os
import subprocess

import pytest
from startup import sitecustomize

from eyeball import store

# `cli.tailscale_address` finds nothing unless a test gives it a stand-in: in
# this process since the import above, and in a Python that a test starts, but
# not one started with -I or -E, or with an environment not made from os.environ.
os.environ["PYTHONPATH"] = os.pathsep.join(
    filter(None, [os.path.dirname(sitecustomize.__file__), os.environ.get("PYTHONPATH")]))


@pytest.fixture
def _sandbox():
    """A MonkeyPatch for the fixtures here: a test that undoes the shared one stays in its sandbox."""
    with pytest.MonkeyPatch.context() as patch:
        yield patch


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, _sandbox):
    """No test reads or writes the real home folder. Here and not beside the
    tests that need it most: pytest skips the fixtures of a conftest.py in a
    subfolder when that folder's files are given in between others."""
    _sandbox.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    for name in ("XDG_STATE_HOME", "XDG_DATA_HOME"):  # these would lead back to it
        _sandbox.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolated_config_home(tmp_path_factory, _sandbox):
    """No test reads or writes the real ~/.config/eyeball."""
    _sandbox.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))


@pytest.fixture(autouse=True)
def _outside_of_a_chat(_sandbox):
    """No test talks to the server whose chat or terminal the tests were started in, with that one's token."""
    for name in ("EYEBALL_CHAT_ID", "EYEBALL_CHAT_TOKEN", "EYEBALL_CHAT_URL",
                 "EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_TOKEN", "EYEBALL_REPLY_URL"):
        _sandbox.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_screen(_sandbox):
    """No test opens a real browser, nor does a program that it starts. One that
    is about a screen gives itself one, and a stand-in for xdg-open."""
    for name in ("DISPLAY", "WAYLAND_DISPLAY"):
        _sandbox.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _every_port_binds(_sandbox):
    """Live servers own ports on a developer's machine; which pair a repo gets
    must not depend on them. A test that is about busy ports says which are."""
    from eyeball import repobook

    _sandbox.setattr(repobook, "_bindable", lambda *ports: True)


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "db.sqlite"


@pytest.fixture
def conn(db_path):
    store.init_db(db_path)
    c = store.connect(db_path)
    yield c
    c.close()


def _run_git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t",
         "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True,
    )


@pytest.fixture
def run_git():
    """Run git with a local identity and no signing, so it works on any machine."""
    return _run_git


@pytest.fixture
def git_repo(tmp_path):
    """A committed git repo (tmp_path/repo, branch main) with a spread of file shapes."""
    root = tmp_path / "repo"
    root.mkdir()
    _run_git(root, "init", "-b", "main")
    contents = {
        "a.py": b"print(1)\nprint(2)\n",
        "web/App.tsx": b"export {}\n",
        "docs/x.md": b"# x\n",
        "odd name 'q'.py": b"x = 1\n",
        "-dash.py": b"x = 2\n",
        "ünï.md": b"# u\n",
        "config/.env.local": b"SECRET=1\n",
        "keys/id_ed25519": b"key\n",
        "big.log": b"a" * 3_000_000,
        "nul.py": b"x\x00y",
        "pic.png": b"\x89PNG\r\n\x1a\n\x00\x00",
    }
    for rel, data in contents.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (root / "link_out").symlink_to("/etc/hosts")
    _run_git(root, "add", "-A")
    _run_git(root, "commit", "-m", "init")
    (root / "untracked.py").write_text("y = 1\n")
    return root


def _remote_cookies(token, device=None):
    from eyeball import remoteauth

    parts = [f"{remoteauth.COOKIE}={token}"]
    if device:
        parts.append(f"{remoteauth.DEVICE_COOKIE}={device}")
    return {"cookie": "; ".join(parts)}


def _admit(client, gate, token):
    """Knock, then let the newest device in; returns its cookie headers and id."""
    r = client.get("/api/tasks", headers=_remote_cookies(token))
    secret = r.headers["x-eyeball-device"]
    device = gate.list()[0]
    gate.allow(device["id"], "Admitted")
    return _remote_cookies(token, secret), device["id"]


@pytest.fixture
def admit():
    """`admit(client, gate, token)`: a remote device let in through the
    device gate, as `(cookie headers, device id)`."""
    return _admit


def _unlock_header(app, device_id="_remote"):
    from eyeball import api

    lock = app.state.terminal_lock
    if not lock.password.is_set():
        lock.password.set("correct horse")
    return {api.UNLOCK_HEADER: lock.book.issue(lock.key(device_id))}


@pytest.fixture
def unlock_header():
    """`unlock_header(app, device_id)`: the header of a device that has typed
    the terminal password; without an id, of a remote on an ungated app."""
    return _unlock_header
