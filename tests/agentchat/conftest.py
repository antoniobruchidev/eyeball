"""What the tests of several files here start from."""

import os
import subprocess
from pathlib import Path

import pytest

from eyeball import api, config, store, termlock
from eyeball.agentchat.trust import Trust
from eyeball.devices import DeviceGate
from voice_fakes import FakeTranscribeClient

from .chat_server import PASSWORD, Pusher, open_client, stand_in
from .fake_agent import FakeAgents
from .fake_codex import FakeCodex, with_a_session


def without_codex(tmp_path):
    """The folders of PATH. One that has a `codex` is given as links to all else in it."""
    folders = []
    for folder in map(Path, os.environ["PATH"].split(os.pathsep)):
        if (folder / "codex").exists():
            others, folder = folder, tmp_path / f"path-{len(folders)}"
            folder.mkdir()
            for program in others.iterdir():
                if program.name != "codex":
                    (folder / program.name).symlink_to(program)
        folders.append(str(folder))
    return folders


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    (root / ".eyeball").mkdir()
    store.init_db(config.db_path(root / ".eyeball"))
    return root


@pytest.fixture
def claude(tmp_path, monkeypatch):
    """A stand-in for the program, and a home of its own for its files. A `codex` of this computer is out of reach."""
    program = tmp_path / "bin" / "claude"
    program.parent.mkdir()
    program.write_text('#!/bin/sh\necho "started with $*"\nexec sleep 60\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(program.parent), *without_codex(tmp_path)]))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    return program


@pytest.fixture
def home(tmp_path):
    return tmp_path / "claude-home"


@pytest.fixture
def lock(tmp_path):
    built = termlock.TerminalLock(tmp_path / "cfg", "srv")
    built.password.set(PASSWORD)
    return built


@pytest.fixture
def agents():
    return FakeAgents()


@pytest.fixture
def voice():
    return FakeTranscribeClient(text="run the tests")


@pytest.fixture
def app(repo, lock, agents, voice):
    built = api.create_app(
        repo / ".eyeball", terminal=True, terminal_lock=lock, voice=True, voice_client=voice, push_sender=Pusher(),
        remote_token="owner-tok", tester_token="tester-tok", probe_token="probe-tok",
        devices=DeviceGate(config.db_path(repo / ".eyeball")))
    built.state.terminals.argv = ["/bin/sh"]
    stand_in(built, agents)
    return built


@pytest.fixture
def remote(app):
    """A browser on another device; it has to bring its cookies."""
    with open_client(app) as client:
        yield client


@pytest.fixture
def here(remote, app):
    """A browser on the server's own computer, on the same event loop."""
    client = open_client(app, client=("127.0.0.1", 50000))
    client.portal = remote.portal
    return client


@pytest.fixture
def trusted(repo):
    Trust(termlock.config_dir() / "trusted_repos.json").add(repo)


@pytest.fixture
def device(app, remote, admit):
    """The owner's phone, let in but locked."""
    return admit(remote, app.state.devices, "owner-tok")[0]


@pytest.fixture
def codex(tmp_path):
    """A stand-in for the program `codex`, with what a chat needs of it."""
    return with_a_session(FakeCodex(tmp_path), tmp_path)
