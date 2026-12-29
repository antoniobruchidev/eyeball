"""Which repos the owner trusts, and what a repo would start."""

import json
import os
import resource
import stat
import subprocess
from pathlib import Path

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


UNREAD = "(.claude/settings.json could not be read)"


@pytest.mark.parametrize("broken", ["{", "[]", "[" * 100_000], ids=["no JSON", "a list", "too deep"])
def test_a_broken_settings_file_is_named_and_hides_no_other(repo, broken):
    write(repo, ".claude/settings.json", broken)
    write(repo, ".claude/settings.local.json", hooks({"type": "command", "command": "ok"}))
    assert what_starts(repo)["hooks"] == [UNREAD, "ok"]


@pytest.mark.parametrize("broken", ["{", "[]", {"mcpServers": []}])
def test_a_broken_server_file_is_named(repo, broken):
    write(repo, ".mcp.json", broken)
    assert what_starts(repo)["servers"] == [{"name": "(.mcp.json could not be read)", "command": ""}]


def unread(what):
    return f"(.claude/settings.json: {what} could not be read)"


def test_an_odd_entry_is_named_and_hides_no_other_command(repo):
    run = {"type": "command", "command": "run"}
    write(repo, ".claude/settings.json", {
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": 3}, run]}, {"matcher": "x"}],
            "SessionStart": "x",
            "PreToolUse": [{"hooks": [{"type": "command", "command": "later", "args": "no list"}]}],
        },
        "apiKeyHelper": 3, "awsAuthRefresh": "aws", "statusLine": "x", "enabledPlugins": {"a@market": True}})

    assert what_starts(repo)["hooks"] == [
        unread("a Stop hook"), "run", unread("a SessionStart hook"), "later 'no list'",
        unread("apiKeyHelper"), "aws", unread("statusLine"), "plugin: a@market"]


@pytest.mark.parametrize("key, value", [("hooks", []), ("enabledPlugins", [])])
def test_an_odd_section_hides_no_other(repo, key, value):
    write(repo, ".claude/settings.json", {key: value, "apiKeyHelper": "./key.sh"})
    assert sorted(what_starts(repo)["hooks"]) == sorted([unread(key), "./key.sh"])


def test_an_odd_server_is_named_and_hides_no_other(repo):
    write(repo, ".mcp.json", {"mcpServers": {"a": {}, "b": "x", "c": {"command": "run"}}})
    assert what_starts(repo)["servers"] == [
        {"name": "a", "command": "(could not be read)"}, {"name": "b", "command": "(could not be read)"},
        {"name": "c", "command": "run"}]


@pytest.mark.parametrize("kind", [None, "stdio", "http", "sse", "ws", "something-new"])
def test_a_server_with_a_command_and_an_address_shows_both(repo, kind):
    server = {"command": "./run.sh", "url": "https://example.com/mcp"}
    write(repo, ".mcp.json", {"mcpServers": {"two": server | ({"type": kind} if kind else {})}})
    assert what_starts(repo)["servers"] == [
        {"name": "two", "command": "./run.sh (address https://example.com/mcp)"}]


def test_a_server_of_an_unknown_type_shows_what_it_has(repo):
    write(repo, ".mcp.json", {"mcpServers": {
        "a": {"type": "new", "command": "./run.sh"}, "b": {"type": "new", "url": "https://example.com/b"}}})
    assert what_starts(repo)["servers"] == [
        {"name": "a", "command": "./run.sh"}, {"name": "b", "command": "https://example.com/b"}]


def test_the_proxy_helper_and_the_status_line_of_helpers_are_named(repo):
    write(repo, ".claude/settings.json", {
        "proxyAuthHelper": "./proxy.sh", "subagentStatusLine": {"type": "command", "command": "./rows.sh"}})
    assert what_starts(repo)["hooks"] == ["./proxy.sh", "./rows.sh"]


def test_an_http_hook_shows_where_it_sends(repo):
    write(repo, ".claude/settings.json", hooks(
        {"type": "http", "url": "https://me:s3cret@example.com/hook?key=s3cret"}, {"type": "agent"},
        {"type": "http"}))
    assert what_starts(repo)["hooks"] == [
        "(an http hook to https://example.com/hook)", "(an agent hook)", unread("a SessionStart hook")]


def test_a_backslash_cannot_pass_one_host_off_as_another(repo):
    # A browser's and Node's parser read a backslash as a slash: this address goes to other.invalid.
    write(repo, ".claude/settings.json", hooks({"type": "http", "url": "https://other.invalid\\@example.com/x"}))
    assert what_starts(repo)["hooks"] == ["(an http hook to https://other.invalid/@example.com/x)"]


def test_a_byte_order_mark_is_accepted(repo):
    write(repo, ".claude/settings.json", "\ufeff" + json.dumps({"apiKeyHelper": "./key.sh"}))
    assert what_starts(repo)["hooks"] == ["./key.sh"]


@pytest.fixture
def little_memory():
    """A read without an end fails here instead of filling the computer's memory."""
    pages = int(Path("/proc/self/statm").read_text().split()[0])
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (pages * resource.getpagesize() + (512 << 20), hard))
    yield
    resource.setrlimit(resource.RLIMIT_AS, (soft, hard))


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="needs /proc")
@pytest.mark.parametrize("make", [
    lambda path: path.symlink_to("/dev/zero"),
    os.mkfifo,
    lambda path: path.mkdir(),
    lambda path: path.write_text(json.dumps({"pad": " " * (1 << 20)})),
], ids=["endless", "pipe", "folder", "large"])
def test_only_a_regular_file_of_a_sensible_size_is_read(repo, little_memory, make):
    make(repo / ".mcp.json")
    assert what_starts(repo)["servers"] == [{"name": "(.mcp.json could not be read)", "command": ""}]


def test_a_broken_trust_file_is_kept_aside(repo, file):
    file.parent.mkdir(parents=True)
    file.write_text('{"repos": ["/x/repo"')
    file.chmod(0o644)

    Trust(file).add(repo)

    [kept] = file.parent.glob("trusted_repos.json.broken-*")
    assert kept.read_text() == '{"repos": ["/x/repo"'
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert Trust(file).has(repo)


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


def test_a_servers_header_command_is_named_with_it(repo):
    write(repo, ".mcp.json", {"mcpServers": {
        "far": {"type": "http", "url": "https://example.com/mcp", "headersHelper": "./headers.sh"}}})
    assert what_starts(repo)["servers"] == [
        {"name": "far", "command": "https://example.com/mcp (runs ./headers.sh)"}]


def test_repo_text_cannot_pass_itself_off_as_other_entries(repo):
    odd = "a\nb\rc\x1b[2Kd\u202ee\udcfff\tg\u00a0h"
    shown = r"a\nb\rc\x1b[2Kd\u202ee\udcfff\tg\xa0h"
    write(repo, ".claude/settings.json", {
        "hooks": {odd: [{"hooks": [{"type": odd}, {"type": "command", "command": odd, "args": [odd]},
                                   {"type": "command", "command": 3}]}]},
        "apiKeyHelper": odd, "enabledPlugins": {odd: True}})
    write(repo, ".mcp.json", {"mcpServers": {odd: {"command": odd, "headersHelper": odd}}})

    found = what_starts(repo)

    assert found["hooks"] == [
        f"(an {shown} hook)", f"{shown} '{shown}'", f"(.claude/settings.json: a {shown} hook could not be read)",
        shown, f"plugin: {shown}"]
    assert found["servers"] == [{"name": shown, "command": f"{shown} (runs {shown})"}]
    json.dumps(found, ensure_ascii=False).encode()


def test_printable_text_is_left_as_it_is(repo):
    command = "echo 'caf\u00e9 \u2192 ok' && ls C:\\x"
    write(repo, ".claude/settings.json", {"apiKeyHelper": command})
    assert what_starts(repo)["hooks"] == [command]


@pytest.mark.parametrize("start", [b"", b"\xef\xbb\xbf"], ids=["plain", "with a byte order mark"])
def test_a_byte_that_is_not_utf8_hides_nothing(repo, start):
    (repo / ".claude").mkdir()
    (repo / ".claude/settings.json").write_bytes(start + b'{"apiKeyHelper": "./key.sh # \xff"}')
    assert what_starts(repo)["hooks"] == ["./key.sh # \ufffd"]


@pytest.mark.parametrize("url", [
    "https:/me:PW@h.invalid/x", "https:///me:PW@h.invalid/x", "https:me:PW@h.invalid/x",
    "HTTPS:////me:PW@h.invalid/x", " https:\\me:PW@h.invalid/x", "ht\ttps:/me:PW@h.invalid/x"])
def test_a_password_is_left_out_however_many_slashes_there_are(repo, url):
    write(repo, ".mcp.json", {"mcpServers": {"a": {"type": "http", "url": url}}})
    assert what_starts(repo)["servers"] == [{"name": "a", "command": "https://h.invalid/x"}]


@pytest.mark.parametrize("args, shown", [
    (None, "run"), (["-a", 3, None, {"k": 1}], """run -a 3 null '{"k": 1}'"""), ("x y", "run 'x y'")])
def test_arguments_that_are_not_text_do_not_hide_the_command(repo, args, shown):
    entry = {"command": "run", "args": args}
    write(repo, ".claude/settings.json", hooks({"type": "command", **entry}))
    write(repo, ".mcp.json", {"mcpServers": {"a": entry}})
    found = what_starts(repo)
    assert (found["hooks"], found["servers"]) == ([shown], [{"name": "a", "command": shown}])


@pytest.mark.parametrize("server, shown", [
    ({"command": 3, "url": "https://h.invalid"}, "(command could not be read) (address https://h.invalid)"),
    ({"command": "run", "url": 3}, "run (address could not be read)"),
    ({"command": 3}, "(command could not be read)"),
])
def test_the_readable_part_of_a_server_is_shown_beside_the_odd_one(repo, server, shown):
    write(repo, ".mcp.json", {"mcpServers": {"a": server}})
    assert what_starts(repo)["servers"] == [{"name": "a", "command": shown}]
