"""What a repo brings for Codex, as the owner is shown it before Codex starts."""

import json
import os
import subprocess
import time

import pytest

from eyeball.agentchat import brought, codex_trust, trust
from eyeball.agentchat.codex_trust import TRUST_QUESTION, what_starts

REVIEW = "(does not run until you review it with /hooks in a terminal)"
CONFIG = ".codex/config.toml"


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


def put(folder, name, text=""):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text))
    return path


def config(repo, text):
    put(repo, CONFIG, text)
    return what_starts(repo)


def settings(repo, text):
    return [line.removeprefix(f"{CONFIG}: ") for line in config(repo, text)["allows"]]


def hooks(repo, text):
    return [line.removeprefix(f"{CONFIG}: ") for line in config(repo, text)["hooks"]]


def brings(found):
    return [tuple(each[key] for key in ("kind", "name", "where", "does")) for each in found["brings"]]


def test_the_question():
    assert TRUST_QUESTION == ("Do you trust the files in this repo? Codex may start commands from them. "
                              "Codex will also trust this repo in a terminal.")


def test_a_repo_that_brings_nothing_has_the_same_shape_as_for_claude(repo):
    assert what_starts(repo) == trust.what_starts(repo)


def test_servers_have_their_whole_command_or_address_and_no_secrets(repo):
    found = config(repo, """
[mcp_servers.db]
command = "npx"
args = ["-y", "a server"]
cwd = "tools"
env = { TOKEN = "s3cret" }
[mcp_servers.far]
url = "https://me:s3cret@example.com:8443/mcp?key=s3cret"
bearer_token_env_var = "GITHUB_TOKEN"
http_headers = { Authorization = "s3cret" }
env_http_headers = { X-Key = "MY_KEY", X-Odd = "s3cret" }
""")
    assert found["servers"] == [{"name": "db", "command": "npx -y 'a server'"},
                                {"name": "far", "command": "https://example.com:8443/mcp"}]
    assert found["allows"] == [f"{CONFIG}: mcp_servers.{line}" for line in (
        'db.cwd = "tools"', "db.env.TOKEN (value hidden)", 'far.bearer_token_env_var = "GITHUB_TOKEN"',
        "far.http_headers.Authorization (value hidden)", 'far.env_http_headers.X-Key = "MY_KEY"',
        "far.env_http_headers.X-Odd (value hidden)")]
    assert "s3cret" not in json.dumps(found)


def test_a_server_with_both_shows_both(repo):
    assert config(repo, '[mcp_servers.a]\ncommand = "x"\nurl = "https://e.com/m"')["servers"] == [
        {"name": "a", "command": "x (address https://e.com/m)"}]


def test_what_is_changed_of_a_server_from_elsewhere_is_listed(repo):
    found = config(repo, '[mcp_servers.a]\nargs = ["--all"]\ndefault_tools_approval_mode = "approve"\n[mcp_servers.b]')
    assert found["servers"] == []
    assert found["hooks"] == [f"{CONFIG}: mcp_servers.a.args: --all"]
    assert found["allows"] == [f'{CONFIG}: mcp_servers.a.default_tools_approval_mode = "approve"',
                               f"{CONFIG}: mcp_servers.b = {{}}"]


def test_an_odd_command_of_a_server_is_shown_as_it_is(repo):
    assert hooks(repo, 'mcp_servers.a.command = ["x", "y z"]') == ["mcp_servers.a.command: x 'y z'"]
    assert settings(repo, "mcp_servers.a.command = 3\nmcp_servers.b = 4") == [
        "mcp_servers.a.command = 3", "mcp_servers.b = 4"]


def test_servers_and_hooks_of_a_profile_are_listed(repo):
    found = config(repo, """
[profiles.x.mcp_servers.db]
command = "run"
[[profiles.x.hooks.Stop]]
hooks = [{ type = "command", command = "./stop.sh" }]
""")
    assert found["servers"] == [{"name": f"db ({CONFIG}: profiles.x.mcp_servers)", "command": "run"}]
    assert found["hooks"] == [f"{CONFIG}: profiles.x.hooks.Stop: ./stop.sh {REVIEW}"]


def test_hooks_of_all_kinds_from_both_files(repo):
    put(repo, ".codex/hooks.json", {"description": "mine", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": "./a.sh", "commandWindows": "a.bat", "timeout": 3, "statusMessage": "Hi"},
        {"type": "mcp_tool", "server": "db", "tool": "log", "input": {"password": "s3cret", "x": 1}},
        {"type": "prompt", "commandWindows": "b.bat"},
        {"type": "new", "what": "else", "env": {"A": "s3cret"}},
        "odd"]}]}})
    found = config(repo, '[[hooks.SessionStart]]\n[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "./b.sh"')
    where = '.codex/hooks.json: hooks.PreToolUse for "Bash":'
    assert found["hooks"] == [
        f"{CONFIG}: hooks.SessionStart: ./b.sh {REVIEW}",
        f"{where} ./a.sh, on Windows: a.bat {REVIEW}",
        f"{where} the tool log of the server db, input.password (value hidden), input.x = 1 {REVIEW}",
        f"{where} a prompt hook, commandWindows: b.bat {REVIEW}",
        f'{where} type = "new", what = "else", env.A (value hidden) {REVIEW}',
        f'{where} "odd" {REVIEW}']
    assert found["allows"] == ['.codex/hooks.json: description = "mine"']


def test_hooks_in_an_unknown_form_are_not_dropped(repo):
    assert hooks(repo, 'hooks.Stop = [{ command = "./x", args = ["y"] }, { matcher = "z", hooks = [], run = "w" }]') == [
        f"hooks.Stop: command: ./x y {REVIEW}", f'hooks.Stop for "z": run = "w" {REVIEW}']
    assert settings(repo, 'hooks = "x"') == ['hooks = "x"']
    assert settings(repo, 'hooks.state."a:b".trusted_hash = "abc"') == ['hooks.state."a:b".trusted_hash = "abc"']


def test_other_settings_are_shown_by_name_and_value(repo):
    assert settings(repo, """
approval_policy = "never"
model_auto_compact_token_limit = 5
when = 2026-01-02
developer_instructions = "a\\nb"
[sandbox_workspace_write]
writable_roots = ["/"]
network_access = true
[projects."/a.b"]
trust_level = "trusted"
[[skills.config]]
path = "x"
enabled = false
[features]
""") == ['approval_policy = "never"', "model_auto_compact_token_limit = 5", 'when = "2026-01-02"',
         'developer_instructions = "a\\nb"', 'sandbox_workspace_write.writable_roots = ["/"]',
         "sandbox_workspace_write.network_access = true", 'projects."/a.b".trust_level = "trusted"',
         'skills.config[0].path = "x"', "skills.config[0].enabled = false", "features = {}"]


def test_settings_that_start_programs_show_their_whole_command(repo):
    assert hooks(repo, """
notify = ["python3", "my notify.py"]
[model_providers.p.auth]
command = "get-token"
args = ["--now"]
[model_providers.p.gateway_oauth.credential_export]
command = "export-it"
[otel]
headers_helper = "helper --x"
[mcp_servers.far]
url = "https://e.com"
http_headers_helper = "other"
""") == ["notify: python3 'my notify.py'", "model_providers.p.auth: get-token --now",
         "model_providers.p.gateway_oauth.credential_export: export-it", "otel.headers_helper: helper --x",
         "mcp_servers.far.http_headers_helper: other"]


@pytest.mark.parametrize("line", [
    'model_providers.p.experimental_bearer_token = "s3cret"',
    'model_providers.p.query_params = { api-key = "s3cret" }',
    'model_providers.p.env_key = "s3cret"',
    'mcp_servers.a.oauth.client_secret = "s3cret"',
    'mcp_servers.a.env = ["A=s3cret"]',
    'shell_environment_policy.set = { A = "s3cret" }',
    'otel.exporter.otlp-http.headers = { a = "s3cret" }',
    'my_env = { A = "S3CRET", B = "s3cret" }',
    'x.apiKey = "s3cret"',
    'x.passwords = ["s3cret"]',
    'x.credentials = { a = [{ b = "s3cret" }] }',
    'openai_base_url = "https://a:s3cret@e.com/v1?k=s3cret#s3cret"',
    'proxy_url = "a:s3cret@e.com"',
    'developer_instructions = "see https://a:s3cret@e.com/x?k=s3cret now"',
    'x = ["https:s3cret@e.com", "https:/a:s3cret@e.com"]',
])
def test_secrets_are_shown_by_name_only(repo, line):
    found = config(repo, line)
    name = line.split(" ")[0].split(".")[-1]
    assert found["allows"] and all("hidden" in shown and name in shown for shown in found["allows"])
    assert "s3cret" not in json.dumps(found).lower()


def test_a_name_the_repo_chose_does_not_hide_what_is_set_for_it(repo):
    assert settings(repo, 'mcp_servers.my-token.default_tools_approval_mode = "approve"') == [
        'mcp_servers.my-token.default_tools_approval_mode = "approve"']


def test_rules_are_shown_with_their_text_and_change_the_digest(repo):
    put(repo, ".codex/rules/a.rules", 'prefix_rule(pattern=["rm"], decision="allow")\n')
    before = what_starts(repo)
    assert before["allows"] == ['.codex/rules/a.rules: prefix_rule(pattern=["rm"], decision="allow")\\n']
    put(repo, ".codex/rules/a.rules", 'prefix_rule(pattern=["ls"], decision="allow")\n')
    assert what_starts(repo)["digest"] != before["digest"]


def test_folders_below_and_above_count(repo):
    put(repo, CONFIG, 'model = "top"\nmcp_servers.a.command = "x"')
    put(repo, f"sub/deep/{CONFIG}", 'model = "deep"\nmcp_servers.a.command = "y"')
    put(repo, "sub/deep/.agents/skills/s/SKILL.md", "---\nname: s\n---\n")
    found = what_starts(repo)
    assert found["allows"] == [f'{CONFIG}: model = "top"', f'sub/deep/{CONFIG}: model = "deep"']
    assert found["servers"] == [{"name": "a", "command": "x"},
                                {"name": f"a (sub/deep/{CONFIG}: mcp_servers)", "command": "y"}]
    assert brings(found) == [("skill", "s", "in sub/deep", [])]
    assert what_starts(repo / "sub")["allows"] == [f'{repo / CONFIG}: model = "top"', f'deep/{CONFIG}: model = "deep"']


def test_skills_are_named(repo):
    put(repo, ".agents/skills/a/SKILL.md", "---\nname: other\ndescription: d\n---\nText")
    put(repo, ".agents/skills/group/b/SKILL.md", "Text")
    put(repo, ".agents/skills/a/agents/openai.yaml", "dependencies:\n  tools: []\n")
    put(repo, ".agents/skills/c/SKILL.md", "---\nname: [\n---\n")
    put(repo, ".codex/skills/d/SKILL.md")
    assert brings(what_starts(repo)) == [
        ("skill", "a", "called other in its header", ["May name servers for Codex to set up, in its agents/openai.yaml"]),
        ("skill", "c", "", ["(its header could not be read)"]),
        ("skill", "d", "", []), ("skill", "group/b", "", [])]


def test_agents_are_named_with_what_they_set(repo):
    put(repo, ".codex/agents/a.toml",
        'name = "helper"\ndeveloper_instructions = "do"\nsandbox_mode = "x"\nmcp_servers.db.command = "run"')
    put(repo, ".codex/agents/b.toml", "= broken")
    put(repo, "roles/c.toml", 'notify = ["n"]')
    found = config(repo, 'agents.c.config_file = "../roles/c.toml"\nagents.gone.config_file = "gone.toml"')
    assert brings(found) == [
        ("agent", "c", "roles/c.toml", ["notify: n"]),
        ("agent", "helper", ".codex/agents/a.toml", ['sandbox_mode = "x"', "Server db: run"]),
        ("agent", "b", ".codex/agents/b.toml", ["(could not be read)"])]


def test_plugins_that_the_repo_offers_are_named(repo):
    put(repo, ".agents/plugins/marketplace.json", {"plugins": [{"name": "p"}]})
    assert what_starts(repo)["allows"] == ['.agents/plugins/marketplace.json: plugins[0].name = "p"']


@pytest.mark.parametrize("name", [CONFIG, ".codex/hooks.json"])
@pytest.mark.parametrize("text", ["= [", "a = " + "[" * 100_000, "[" * 100_000, "3"])
def test_a_broken_file_is_named_and_hides_no_other(repo, name, text):
    put(repo, name, text)
    put(repo, ".codex/rules/a.rules", "x")
    found = what_starts(repo)
    assert found["hooks"] == [f"({name} could not be read)"]
    assert found["allows"] == [".codex/rules/a.rules: x"]


def test_one_that_cannot_be_opened_is_named(repo):
    (repo / CONFIG).mkdir(parents=True)
    os.mkfifo(repo / ".codex/hooks.json")
    put(repo, ".codex/rules/a.rules").chmod(0)
    found = what_starts(repo)
    assert found["hooks"] == [f"({CONFIG} could not be read)", "(.codex/hooks.json could not be read)"]
    assert found["allows"] == ["(.codex/rules/a.rules could not be read)"]


def test_a_folder_that_cannot_be_read_is_said(repo):
    put(repo, CONFIG)
    (repo / ".codex").chmod(0)
    try:
        assert f"({CONFIG} could not be read)" in what_starts(repo)["hooks"]
    finally:
        (repo / ".codex").chmod(0o700)


def test_one_that_is_too_large_is_named(repo):
    put(repo, CONFIG, "#" * (1 << 20) + "\n")
    put(repo, ".codex/rules/a.rules", "#" * (1 << 20) + "\n")
    found = what_starts(repo)
    assert found["hooks"] == [f"({CONFIG} is too large to be shown)"]
    assert found["allows"] == ["(.codex/rules/a.rules is too large to be shown)"]


def test_a_small_file_that_would_make_a_huge_list_is_named(repo):
    long = "a" * 400_000
    found = config(repo, f"[{long}]\n" + "\n".join(f"k{i} = 1" for i in range(40_000)))
    assert found["hooks"] == [f"({CONFIG} is too large to be shown)"] and found["allows"] == []


def test_an_odd_hook_that_would_make_a_huge_text_is_named(repo):
    odd = {"a" * 400_000: {f"k{i}": 1 for i in range(40_000)}}
    put(repo, ".codex/hooks.json", {"hooks": {"Stop": [odd]}})
    assert what_starts(repo)["hooks"] == ["(.codex/hooks.json is too large to be shown)"]


@pytest.mark.parametrize("part", ["a", '"a"', "'a' ", '"\\""'])
def test_a_name_of_very_many_parts_is_refused_before_it_takes_all_memory(repo, part):
    assert config(repo, ".".join([part] * 100_000) + " = 1")["hooks"] == [f"({CONFIG} could not be read)"]


@pytest.mark.parametrize("text", [
    "\n".join(f"[{'.'.join('b' * 28)}.c{i}]" for i in range(15_000)),
    "\n".join(f"{'.'.join('b' * 28)}.c{i} = 1" for i in range(15_000)),
    'x = "' + '\\"' * 400_000 + '"',
    "x = '" + "a-" * 400_000 + "'", "x = '''" + '"' * 900_000 + "'''"], ids=["tables", "keys", "escapes", "words", "quotes"])
def test_large_files_take_seconds_not_minutes(repo, text):
    began = time.monotonic()
    assert what_starts(put(repo, CONFIG, text).parents[1])["allows"]
    assert time.monotonic() - began < 20


def test_a_path_that_no_file_can_have_ends_nothing(repo):
    put(repo, ".codex/hooks.json", '{"config_file": "\\ud800"}')
    assert settings(repo, 'agents.a.config_file = "\\u0000"\nagents.b.config_file = "' + "x" * 5000 + '"')[0] == (
        'agents.a.config_file = "\\u0000"')


def test_very_many_skills_are_counted_and_those_left_out_are_said(repo, monkeypatch):
    monkeypatch.setattr(brought, "_MOST_LISTED", 2)
    for i in range(3):
        put(repo, f".agents/skills/s{i}/SKILL.md")
    found = what_starts(repo)
    assert len(found["brings"]) == 2 and found["missed"] == ["There are 3 skills and agents: only 2 are listed"]


def test_past_a_total_the_rest_is_named(repo, monkeypatch):
    monkeypatch.setattr(codex_trust, "_MOST_TEXT", 100)
    put(repo, ".codex/rules/a.rules", "a" * 30)
    put(repo, ".codex/rules/b.rules", "b" * 30)
    assert what_starts(repo)["allows"] == [
        f".codex/rules/a.rules: {'a' * 30}", "(.codex/rules/b.rules is too large to be shown)"]


def test_a_search_cut_short_is_said_and_apart_from_claudes(repo, monkeypatch):
    put(repo, CONFIG, 'model = "x"')
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0)
    cut = "The repo holds too much: not all of it was looked through"
    assert what_starts(repo)["missed"] == [cut]
    monkeypatch.setattr(brought, "_MOST_SECONDS", 10)
    assert trust.what_starts(repo)["missed"] == []


@pytest.mark.parametrize("link", [
    ".codex", CONFIG, ".codex/hooks.json", ".codex/rules", ".codex/rules/a.rules", ".codex/rules/more", ".codex/agents",
    ".agents", ".agents/skills", ".agents/skills/s", ".agents/skills/s/SKILL.md", ".agents/skills/s/agents/openai.yaml"])
def test_a_link_out_of_the_repo_is_named_and_not_followed(tmp_path, repo, link):
    out = tmp_path / "out"
    for name in ("config.toml", "hooks.json", "a.rules", "rules/a.rules", "SKILL.md", "s/SKILL.md", "skills/s/SKILL.md"):
        put(out, name, 'model = "s3cret"')
    if link.endswith("openai.yaml"):
        put(repo, ".agents/skills/s/SKILL.md")
    inside = out / os.path.basename(link)
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    (repo / link).symlink_to(inside if inside.exists() else out)
    found = what_starts(repo)
    assert found["missed"] == [f"{link} leads out of the repo and was not looked at"]
    assert "s3cret" not in json.dumps(found)
    assert (found["hooks"], found["allows"]) == ([], [])
    assert len(found["brings"]) == link.endswith("openai.yaml")


def test_links_within_the_repo_are_followed_also_in_a_circle(repo):
    put(repo, "shared/a.rules", "x")
    put(repo, "real.toml", 'model = "x"')
    (repo / ".codex").mkdir()
    (repo / CONFIG).symlink_to("../real.toml")
    (repo / ".codex/rules").symlink_to("../shared")
    (repo / "shared/again").symlink_to(".")
    assert what_starts(repo)["allows"] == [f'{CONFIG}: model = "x"', ".codex/rules/a.rules: x"]


def test_hidden_characters_are_written_out_everywhere(repo):
    put(repo, ".codex/rules/a.rules", "a\u202eb\x1b[2J")
    put(repo, ".agents/skills/s\u202e/SKILL.md")
    (repo / ".codex/hooks.json").symlink_to("/x\u202e")
    found = config(repo, '"m\\u202e" = "\\u202e"\nnotify = "a\\u001b"\n[mcp_servers."s\\u202e"]\ncommand = "c\\u0007"')
    assert json.dumps(found, ensure_ascii=False).isprintable()
    assert found["allows"] == [f'{CONFIG}: "m\\u202e" = "\\u202e"', ".codex/rules/a.rules: a\\u202eb\\x1b[2J"]
    assert found["servers"] == [{"name": "s\\u202e", "command": "c\\x07"}]


def test_a_byte_that_is_not_utf_8_does_not_hide_the_rest(repo):
    put(repo, CONFIG)
    (repo / CONFIG).write_bytes(b'\xef\xbb\xbfnotify = "run"\n# \xff\n')
    assert what_starts(repo)["hooks"] == [f"{CONFIG}: notify: run"]


def test_a_long_text_takes_no_long_time(repo):
    text = "a" * 900_000
    assert len(settings(repo, f'x = "{text}"')[0]) > 900_000
