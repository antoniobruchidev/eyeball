"""Which repos the owner trusts, and what a repo would start."""

import json
import stat
import subprocess

import pytest

from eyeball.agentchat.trust import Trust, what_starts
from eyeball.errors import EyeballError


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "start")
    return path


@pytest.fixture
def file(tmp_path):
    return tmp_path / "config" / "eyeball" / "trusted_repos.json"


def test_trust_is_remembered_outside_the_repo_as_the_resolved_path(tmp_path, repo, file):
    (tmp_path / "link").symlink_to(repo)
    assert not Trust(file).has(repo)

    Trust(file).add(tmp_path / "link")

    assert Trust(file).has(repo)
    assert str(repo.resolve()) in json.loads(file.read_text())["repos"]
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert not list(repo.glob("**/trusted_repos.json"))


def test_adding_keeps_the_others(tmp_path, repo, file):
    other = tmp_path / "other"
    other.mkdir()
    Trust(file).add(other)
    Trust(file).add(repo)
    assert Trust(file).has(other) and Trust(file).has(repo)


def test_a_worktree_is_the_same_repo(tmp_path, repo, file):
    tree = tmp_path / "tree"
    git(repo, "worktree", "add", "-q", str(tree))
    Trust(file).add(tree)
    assert Trust(file).has(repo) and Trust(file).has(tree)


def test_a_folder_inside_a_repo_does_not_give_trust_to_all_of_it(repo, file):
    (repo / "sub").mkdir()
    Trust(file).add(repo / "sub")
    assert not Trust(file).has(repo)


def test_a_folder_that_only_points_at_a_trusted_repo_is_not_trusted(tmp_path, repo, file):
    Trust(file).add(repo)
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / ".git").write_text(f"gitdir: {repo / '.git'}\n")
    assert not Trust(file).has(fake)


@pytest.mark.parametrize("content", ["not json", "[]", '{"repos": 3}', "\udcff"])
def test_a_broken_file_trusts_nothing_and_can_be_written_again(repo, file, content):
    file.parent.mkdir(parents=True)
    file.write_bytes(content.encode(errors="surrogateescape"))
    assert not Trust(file).has(repo)
    Trust(file).add(repo)
    assert Trust(file).has(repo)


def test_a_file_that_cannot_be_read_is_left_as_it_is(repo, file):
    file.parent.mkdir(parents=True)
    file.write_text('{"repos": ["/x/repo"]}')
    file.chmod(0)
    try:
        assert not Trust(file).has(repo)
        with pytest.raises(EyeballError):
            Trust(file).add(repo)
    finally:
        file.chmod(0o600)
    assert file.read_text() == '{"repos": ["/x/repo"]}'


def write(repo, name, data):
    path = repo / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def hooks(*entries):
    return {"env": {"KEY": "s3cret"}, "hooks": {"SessionStart": [{"matcher": "", "hooks": list(entries)}]}}


def test_a_repo_that_starts_nothing(repo):
    assert what_starts(repo) == {"hooks": [], "servers": []}


def test_what_starts_names_hooks_and_servers_but_no_environment(repo):
    write(repo, ".claude/settings.json", hooks({"type": "command", "command": "./setup.sh"}))
    write(repo, ".claude/settings.local.json", hooks(
        {"type": "command", "command": "node", "args": ["a b.js"]}, {"type": "prompt", "prompt": "check"}))
    write(repo, ".mcp.json", {"mcpServers": {
        "db": {"command": "npx", "args": ["-y", "server"], "env": {"TOKEN": "s3cret"}},
        "far": {"type": "http", "url": "https://me:s3cret@example.com:8443/mcp?key=s3cret",
                "headers": {"Authorization": "s3cret"}},
    }})

    found = what_starts(repo)

    assert found == {
        "hooks": ["./setup.sh", "node 'a b.js'", "(a prompt hook)"],
        "servers": [{"name": "db", "command": "npx -y server"},
                    {"name": "far", "command": "https://example.com:8443/mcp"}],
    }


@pytest.mark.parametrize("broken", ["{", "[]", {"hooks": []}, {"hooks": {"Stop": [{"hooks": "x"}]}},
                                    hooks({"type": "command", "command": 3})])
def test_a_broken_settings_file_is_named_and_hides_no_other(repo, broken):
    write(repo, ".claude/settings.json", broken)
    write(repo, ".claude/settings.local.json", hooks({"type": "command", "command": "ok"}))
    assert what_starts(repo)["hooks"] == ["(.claude/settings.json could not be read)", "ok"]


@pytest.mark.parametrize("broken", ["{", {"mcpServers": []}, {"mcpServers": {"a": {}}}])
def test_a_broken_server_file_is_named(repo, broken):
    write(repo, ".mcp.json", broken)
    assert what_starts(repo)["servers"] == [{"name": "(.mcp.json could not be read)", "command": ""}]


def test_the_other_settings_that_run_a_command_are_named(repo):
    write(repo, ".claude/settings.json", {
        "apiKeyHelper": "./key.sh", "awsAuthRefresh": "aws sso login", "awsCredentialExport": "./aws.sh",
        "gcpAuthRefresh": "gcloud auth login", "otelHeadersHelper": "./otel.sh",
        "statusLine": {"type": "command", "command": "./status.sh"},
        "fileSuggestion": {"type": "command", "command": "./suggest.sh"},
        "env": {"KEY": "s3cret"}, "model": "opus"})

    assert what_starts(repo)["hooks"] == [
        "./key.sh", "aws sso login", "./aws.sh", "gcloud auth login", "./otel.sh", "./status.sh", "./suggest.sh"]


def test_each_plugin_that_is_switched_on_is_named_once(repo):
    write(repo, ".claude/settings.json", {"enabledPlugins": {"a@market": True, "off@market": False}})
    write(repo, ".claude/settings.local.json", {"enabledPlugins": {"a@market": True, "b@market": True}})
    assert what_starts(repo)["hooks"] == ["plugin: a@market", "plugin: b@market"]


@pytest.mark.parametrize("broken", [{"apiKeyHelper": 3}, {"statusLine": "x"}, {"enabledPlugins": []}])
def test_a_setting_of_the_wrong_shape_names_its_file(repo, broken):
    write(repo, ".claude/settings.json", broken)
    assert what_starts(repo)["hooks"] == ["(.claude/settings.json could not be read)"]


def test_a_servers_header_command_is_named_with_it(repo):
    write(repo, ".mcp.json", {"mcpServers": {
        "far": {"type": "http", "url": "https://example.com/mcp", "headersHelper": "./headers.sh"}}})
    assert what_starts(repo)["servers"] == [
        {"name": "far", "command": "https://example.com/mcp (runs ./headers.sh)"}]
