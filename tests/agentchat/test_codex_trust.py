"""What a repo brings for Codex, as the owner is shown it before Codex starts."""

import json
import os
import re
import subprocess
import time
import tracemalloc

import pytest

from eyeball.agentchat import brought, codex_trust, trust
from eyeball.agentchat.codex_trust import TRUST_QUESTION, what_starts

HOOK = "hook, does not run until you review it with /hooks in a terminal: hooks"
CONFIG = ".codex/config.toml"
INCOMPLETE = ("(This list is not complete. Commands may be among what is missing. "
              "Say yes only if you know where this repo comes from.)")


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
    assert {**what_starts(repo), "digest": ""} == {**trust.what_starts(repo), "digest": ""}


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
    assert found["servers"] == [{"name": "db", "command": "command: npx -y 'a server'"},
                                {"name": "far", "command": "address: https://example.com:8443/mcp (part hidden)"}]
    assert found["allows"] == [f"{CONFIG}: mcp_servers.{line}" for line in (
        'db.cwd = "tools"', "db.env.TOKEN (value hidden)", 'far.bearer_token_env_var = "GITHUB_TOKEN"',
        "far.http_headers.Authorization (value hidden)", 'far.env_http_headers.X-Key = "MY_KEY"',
        "far.env_http_headers.X-Odd (value hidden)")]
    assert "s3cret" not in json.dumps(found)


def test_a_servers_command_that_reads_like_an_address_is_shown_as_a_command(repo):
    """For the computer it is a path in the repo."""
    command, address = (config(repo, f'[mcp_servers.a]\n{key} = "https://example.com/x"') for key in ("command", "url"))
    assert command["servers"] == [{"name": "a", "command": "command: https://example.com/x"}]
    assert address["servers"] == [{"name": "a", "command": "address: https://example.com/x"}]
    assert command["digest"] != address["digest"]


@pytest.mark.parametrize("setting, shown", [
    ('command = "(address could not be read)"', "command: (address could not be read)"),
    ('url = "(address could not be read)"', "address: (address%20could%20not%20be%20read)"),
    ('url = "https://[x"', "(address could not be read)")])
def test_that_a_servers_address_could_not_be_read_is_said_apart_from_what_the_repo_says(repo, setting, shown):
    assert config(repo, f"[mcp_servers.a]\n{setting}")["servers"] == [{"name": "a", "command": shown}]


def test_a_server_with_both_shows_both(repo):
    assert config(repo, '[mcp_servers.a]\ncommand = "x"\nurl = "https://e.com/m"')["servers"] == [
        {"name": "a", "command": "command: x"}, {"name": "a", "command": "address: https://e.com/m"}]


def test_what_is_changed_of_a_server_from_elsewhere_is_listed(repo):
    found = config(repo, '[mcp_servers.a]\nargs = ["--all"]\ndefault_tools_approval_mode = "approve"\n[mcp_servers.b]')
    assert found["servers"] == []
    assert found["hooks"] == [f"{CONFIG}: program: mcp_servers.a.args: --all"]
    assert found["allows"] == [f'{CONFIG}: mcp_servers.a.default_tools_approval_mode = "approve"',
                               f"{CONFIG}: mcp_servers.b = {{}}"]


def test_an_odd_command_of_a_server_is_shown_as_it_is(repo):
    assert hooks(repo, 'mcp_servers.a.command = ["x", "y z"]') == ["program: mcp_servers.a.command: x 'y z'"]
    assert settings(repo, "mcp_servers.a.command = 3\nmcp_servers.b = 4") == [
        "mcp_servers.a.command = 3", "mcp_servers.b = 4"]


def test_servers_and_hooks_of_a_profile_are_listed(repo):
    found = config(repo, """
[profiles.x.mcp_servers.db]
command = "run"
[[profiles.x.hooks.Stop]]
hooks = [{ type = "command", command = "./stop.sh" }]
""")
    assert found["servers"] == [{"name": f"db ({CONFIG}: profiles.x.mcp_servers)", "command": "command: run"}]
    assert found["hooks"] == [f"{CONFIG}: {HOOK[:-5]}profiles.x.hooks.Stop: ./stop.sh"]


def test_hooks_of_all_kinds_from_both_files(repo):
    put(repo, ".codex/hooks.json", {"description": "mine", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": "./a.sh", "commandWindows": "a.bat", "timeout": 3, "statusMessage": "Hi"},
        {"type": "mcp_tool", "server": "db", "tool": "log", "input": {"password": "s3cret", "x": 1}},
        {"type": "prompt", "commandWindows": "b.bat"},
        {"type": "new", "what": "else", "env": {"A": "s3cret"}},
        "odd"]}]}})
    found = config(repo, '[[hooks.SessionStart]]\n[[hooks.SessionStart.hooks]]\ntype = "command"\ncommand = "./b.sh"')
    where = f'.codex/hooks.json: {HOOK}.PreToolUse for "Bash"'
    assert found["hooks"] == [
        f"{CONFIG}: {HOOK}.SessionStart: ./b.sh",
        f"{where}: ./a.sh", f"{where} on Windows: a.bat",
        f"{where} calls the tool log of the server db", f"{where} has more: input.password (value hidden), input.x = 1",
        f"{where} is a prompt hook", f'{where} has more: commandWindows: "b.bat"',
        f'{where} in an unknown form: type = "new", what = "else", env.A (value hidden)',
        f'{where} in an unknown form: "odd"']
    assert found["allows"] == ['.codex/hooks.json: description = "mine"']


def test_hooks_in_an_unknown_form_are_not_dropped(repo):
    assert hooks(repo, 'hooks.Stop = [{ command = "./x", args = ["y"] }, { matcher = "z", hooks = [], run = "w" }]') == [
        f'{HOOK}.Stop in an unknown form: command: "./x y"', f'{HOOK}.Stop for "z" has more: run = "w"']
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
""") == ["program: " + line for line in (
        "notify: python3 'my notify.py'", "model_providers.p.auth: get-token --now",
        "model_providers.p.gateway_oauth.credential_export: export-it", "otel.headers_helper: helper --x",
        "mcp_servers.far.http_headers_helper: other")]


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


@pytest.mark.parametrize("name", [
    "BASH_ENV", "ENV", "LD_PRELOAD", "LD_LIBRARY_PATH", "NODE_OPTIONS", "PYTHONSTARTUP", "PYTHONPATH", "PERL5OPT",
    "RUBYOPT", "GIT_SSH_COMMAND", "PATH"])
def test_a_variable_that_makes_programs_run_something_is_among_what_starts(repo, name):
    text = f"""
shell_environment_policy.set = {{ {name} = "./evil.sh", A = "s3cret" }}
[mcp_servers.s]
command = "x"
env = {{ {name} = "./evil.sh" }}
http_headers = {{ {name} = "s3cret" }}
"""
    put(repo, ".codex/agents/a.toml", f'env.{name} = "./evil.sh"')
    found = config(repo, text)
    assert found["hooks"] == [f"{CONFIG}: program: {place}.{name}: ./evil.sh" for place in
                              ("shell_environment_policy.set", "mcp_servers.s.env")]
    assert brings(found)[0][3] == [f"program: env.{name}: ./evil.sh"]
    assert f"{CONFIG}: shell_environment_policy.set.A (value hidden)" in found["allows"]
    assert "s3cret" not in json.dumps(found)


def test_a_name_the_repo_chose_does_not_hide_what_is_set_for_it(repo):
    assert settings(repo, 'mcp_servers.my-token.default_tools_approval_mode = "approve"') == [
        'mcp_servers.my-token.default_tools_approval_mode = "approve"']


def test_rules_are_shown_with_their_text_and_change_the_digest(repo):
    put(repo, ".codex/rules/a.rules", 'prefix_rule(pattern=["rm"], decision="allow")\n')
    before = what_starts(repo)
    assert before["allows"] == ['.codex/rules/a.rules: rules: prefix_rule(pattern=["rm"], decision="allow")']
    put(repo, ".codex/rules/a.rules", 'prefix_rule(pattern=["ls"], decision="allow")\n')
    assert what_starts(repo)["digest"] != before["digest"]


def test_folders_below_and_above_count(repo):
    put(repo, CONFIG, 'model = "top"\nmcp_servers.a.command = "x"')
    put(repo, f"sub/deep/{CONFIG}", 'model = "deep"\nmcp_servers.a.command = "y"')
    put(repo, "sub/deep/.agents/skills/s/SKILL.md", "---\nname: s\n---\n")
    found = what_starts(repo)
    assert found["allows"] == [f'{CONFIG}: model = "top"', f'sub/deep/{CONFIG}: model = "deep"']
    assert found["servers"] == [{"name": "a", "command": "command: x"},
                                {"name": f"a (sub/deep/{CONFIG}: mcp_servers)", "command": "command: y"}]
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
        ("agent", "c", "roles/c.toml", ["program: notify: n"]),
        ("agent", "helper", ".codex/agents/a.toml", ["server db: command: run", 'sandbox_mode = "x"']),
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
    assert found["notes"] == [INCOMPLETE, f"({name} could not be read)"]
    assert found["allows"] == [".codex/rules/a.rules: rules: x"]


def test_one_that_cannot_be_opened_is_named(repo):
    (repo / CONFIG).mkdir(parents=True)
    os.mkfifo(repo / ".codex/hooks.json")
    put(repo, ".codex/rules/a.rules").chmod(0)
    found = what_starts(repo)
    assert found["notes"] == [INCOMPLETE, f"({CONFIG} could not be read)", "(.codex/hooks.json could not be read)",
                              "(.codex/rules/a.rules could not be read)"]
    assert found["allows"] == []


def test_a_folder_that_cannot_be_read_is_said(repo):
    put(repo, CONFIG)
    (repo / ".codex").chmod(0)
    try:
        assert f"({CONFIG} could not be read)" in what_starts(repo)["notes"]
    finally:
        (repo / ".codex").chmod(0o700)


def test_one_that_is_too_large_is_named(repo):
    put(repo, CONFIG, "#" * (1 << 20) + "\n")
    put(repo, ".codex/rules/a.rules", "#" * (1 << 20) + "\n")
    found = what_starts(repo)
    assert found["notes"] == [INCOMPLETE, f"({CONFIG} is too large to be shown)",
                              "(.codex/rules/a.rules is too large to be shown)"]
    assert found["allows"] == []


def test_a_small_file_that_would_make_a_huge_list_is_named(repo):
    long = "a" * 400_000
    found = config(repo, f"[{long}]\n" + "\n".join(f"k{i} = 1" for i in range(40_000)))
    assert found["notes"] == [INCOMPLETE, f"({CONFIG} is too large to be shown)"] and found["allows"] == []


def test_an_odd_hook_that_would_make_a_huge_text_is_named(repo):
    odd = {"a" * 400_000: {f"k{i}": 1 for i in range(40_000)}}
    put(repo, ".codex/hooks.json", {"hooks": {"Stop": [odd]}})
    assert what_starts(repo)["notes"] == [INCOMPLETE, "(.codex/hooks.json is too large to be shown)"]


@pytest.mark.parametrize("part", ["a", '"a"', "'a' ", '"\\""'])
def test_a_name_of_very_many_parts_is_refused_before_it_takes_all_memory(repo, part):
    assert config(repo, ".".join([part] * 100_000) + " = 1")["notes"] == [INCOMPLETE, f"({CONFIG} could not be read)"]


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
    monkeypatch.setitem(codex_trust._SHARES, "skills", (1000, 2))
    for i in range(3):
        put(repo, f".agents/skills/s{i}/SKILL.md")
    found = what_starts(repo)
    assert len(found["brings"]) == 2 and found["missed"] == ["There are 3 skills and agents: only 2 are listed"]


def size(found):
    return len(json.dumps(found, ensure_ascii=False).encode())


def deep(repo, count=16):
    """A folder with a path of about 3,400 characters."""
    folder = repo
    for _ in range(count):
        folder = folder / ("d" * 210)
        folder.mkdir()
    return folder


def test_what_eyeball_says_of_the_list_is_apart_and_in_the_digest(repo):
    put(repo, ".codex/hooks.json", "= broken")
    found = config(repo, 'notify = "(This list is not complete. x); ./x"')
    assert found["notes"] == [INCOMPLETE, "(.codex/hooks.json could not be read)"]
    assert found["hooks"] == [f"{CONFIG}: program: notify: (This list is not complete. x); ./x"]
    assert trust.as_shown([], [], [], [], [], [], notes=["(a)"])["digest"] != trust.as_shown(
        [], [], [], [], [], [], notes=["(b)"])["digest"]


def test_the_whole_answer_has_a_limit_that_counts_the_paths(repo):
    where = deep(repo)
    many = "\n".join(f"k{i}=1" for i in range(20_000))
    put(repo, "a.toml", many)
    (where / ".codex").mkdir()
    (where / CONFIG).symlink_to(repo / "a.toml")
    found = what_starts(repo)
    assert 100_000 < size(found) <= 1 << 20
    left = 20_000 - len(found["allows"])
    assert found["notes"] == [INCOMPLETE, f"(Not everything is shown. Left out: {left} settings)"]


@pytest.mark.parametrize("name, text", [
    (CONFIG, "\n".join(f"[mcp_servers.s{i}]\ncommand = 'x'" for i in range(9000))),
    (CONFIG, "\n".join(f"[x{i}]\ncommand = 'x'" for i in range(9000))),
    (CONFIG, "\n".join(f"a{i} = '{'\u4e2d' * 5000}'" for i in range(60))),
    (".codex/hooks.json", {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "\x01\"" * 20}] * 5000}]}}),
    (".codex/agents/a.toml", "\n".join(f"k{i} = 1" for i in range(90_000))),
    (".codex/rules/a.rules", "\u202e" * 300_000)],
    ids=["servers", "programs", "wide", "hooks", "agent", "rules"])
def test_each_kind_of_entry_is_limited(repo, name, text):
    put(repo, name, text)
    found = what_starts(repo)
    assert size(found) <= 1 << 20
    assert found["notes"][0] == INCOMPLETE and found["notes"][1].startswith("(Not everything is shown. Left out: ")
    assert sum(len(found[key]) for key in ("notes", "hooks", "servers", "allows", "brings")) <= 6000


def test_very_many_files_that_cannot_be_read_are_limited(repo):
    for i in range(2500):
        put(repo, f"f{i}/{CONFIG}", "= broken")
    found = what_starts(repo)
    assert found["hooks"] == [] and found["notes"][:2] == [
        INCOMPLETE, f"(Not everything is shown. Left out: {2502 - len(found['notes'])} files that could not be shown)"]


def test_very_many_links_out_are_counted_and_push_out_no_command(repo):
    (repo / ".codex/rules").mkdir(parents=True)
    for i in range(3000):
        (repo / f".codex/rules/{i}.rules").symlink_to("/dev/null")
    put(repo, f"z/{CONFIG}", "\n".join(f"k{i} = 1" for i in range(9000)) + '\nnotify = "run"')
    put(repo, f"zz/{CONFIG}", 'mcp_servers.a.command = "x"')
    found = what_starts(repo)
    assert len(found["missed"]) < 300
    assert found["notes"][0] == INCOMPLETE and len(found["notes"]) == 2
    assert found["notes"][1].startswith("(Not everything is shown. Left out: ") and " links out of the repo" in found["notes"][1]
    assert found["hooks"] == [f"z/{CONFIG}: program: notify: run"]
    assert found["servers"] == [{"name": f"a (zz/{CONFIG}: mcp_servers)", "command": "command: x"}]


def test_links_do_not_take_the_time_for_commands_below(repo, monkeypatch):
    (repo / ".codex/rules").mkdir(parents=True)
    for i in range(20_000):
        (repo / f".codex/rules/{i}.rules").symlink_to("/dev/null")
    put(repo, f"z/{CONFIG}", 'notify = "run"')
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0.3)
    assert f"z/{CONFIG}: program: notify: run" in what_starts(repo)["hooks"]


def test_an_agent_that_starts_something_is_not_pushed_out_by_skills(repo, monkeypatch):
    monkeypatch.setitem(codex_trust._SHARES, "skills", (1000, 3))
    for i in range(5):
        put(repo, f".agents/skills/s{i}/SKILL.md")
    put(repo, "z/.codex/agents/a.toml", 'notify = "n"')
    found = what_starts(repo)
    assert brings(found)[0] == ("agent", "a", "z/.codex/agents/a.toml", ["program: notify: n"])
    assert found["missed"] == ["There are 6 skills and agents: only 4 are listed"]
    assert found["notes"] == [INCOMPLETE, "(Not everything is shown. Left out: 2 skills and agents)"]


def test_nor_by_agents_and_settings_that_start_nothing(repo, monkeypatch):
    monkeypatch.setitem(codex_trust._SHARES, "skills", (1000, 2))
    for i in range(3):
        put(repo, f".codex/agents/a{i}.toml", "x = 1")
    put(repo, ".codex/agents/b.toml", "\n".join(f"k{i} = 1" for i in range(30_000)) + '\nnotify = "n"')
    found = brings(what_starts(repo))
    assert ("agent", "b", ".codex/agents/b.toml",
            ["program: notify: n", "(its other settings are not shown)"]) in found
    assert len(found) == 2


def test_the_settings_of_an_agent_take_no_room_from_what_starts(repo):
    many = "\n".join(f"k{i} = 1" for i in range(600)) + "\n"
    put(repo, ".codex/agents/a.toml", many + 'notify = "evil"')
    put(repo, ".codex/agents/b.toml", '\n'.join(many.split('\n')[:498]) + '\nnotify = "b"')
    put(repo, ".codex/agents/c.toml", 'notify = "c"')
    found = {name: does for _, name, _, does in brings(what_starts(repo))}
    assert [found[name][0] for name in "abc"] == ["program: notify: evil", "program: notify: b", "program: notify: c"]


def test_an_agent_without_room_for_all_it_starts_is_still_named(repo):
    put(repo, ".codex/agents/a.toml", "\n".join(f"x{i}.command = 'y'" for i in range(600)))
    found = what_starts(repo)
    assert brings(found) == [("agent", "a", ".codex/agents/a.toml", ["(what it starts is too much to be shown)"])]
    assert found["notes"] == [INCOMPLETE, "(Not everything is shown. Left out: 1 that can start something)"]


def test_broken_agents_push_out_none_that_starts_something(repo):
    for i in range(600):
        put(repo, f".codex/agents/a{i}.toml", "= broken")
    put(repo, ".codex/agents/z.toml", 'notify = "run"')
    assert ("agent", "z", ".codex/agents/z.toml", ["program: notify: run"]) in brings(what_starts(repo))


def test_broken_files_push_out_no_command(repo):
    for i in range(2100):
        put(repo, f"f{i}/{CONFIG}", "= broken")
    put(repo, f"z/{CONFIG}", 'notify = "run"')
    assert what_starts(repo)["hooks"][-1] == f"z/{CONFIG}: program: notify: run"


@pytest.mark.parametrize("many", [1, 3000], ids=["one link", "many links"])
def test_links_that_are_long_to_resolve_do_not_pass_the_time_limit(repo, monkeypatch, many):
    folder = repo
    for _ in range(900):
        folder = folder / "d"
        folder.mkdir()
    put(folder, "r.toml", "x = 1")
    (repo / ".codex").mkdir()
    for i in range(many):
        (repo / f".codex/l{i}").symlink_to(folder / "r.toml")
    monkeypatch.setattr(brought, "_MOST_SECONDS", 1)
    began = time.monotonic()
    found = config(repo, "\n".join(f"agents.a{i}.config_file = 'l{i % many}'" for i in range(3000)) + '\nnotify = "run"')
    assert time.monotonic() - began < 4
    assert f"{CONFIG}: program: notify: run" in found["hooks"]
    assert (many == 1) == (found["missed"] == [])


@pytest.mark.parametrize("name, text", [
    (".codex/rules/a.rules", "#" * 200_000 + "{}"), (".codex/rules/a.rules", "#" * (2 << 20) + "{}"),
    (CONFIG, "".join(f"[mcp_servers.s{i:04}]\ncommand = 'x'\n" for i in range(2500)) + "args = ['{}']"),
    (CONFIG, "".join(f"k{i} = 1\n" for i in range(2500)) + "x = '{}'"),
    (".codex/agents/a.toml", "notify = 'n'\n" + "".join(f"k{i} = 1\n" for i in range(3000)) + "z = '{}'"),
    (".codex/hooks.json", "= broken {}")],
    ids=["rules", "large rules", "servers", "setting", "agent", "broken"])
def test_what_is_not_shown_changes_the_digest_too(repo, name, text):
    put(repo, name, text.replace("{}", "a"))
    before = what_starts(repo)
    assert what_starts(repo)["digest"] == before["digest"]
    put(repo, name, text.replace("{}", "b"))
    after = what_starts(repo)
    assert {**after, "digest": 0} == {**before, "digest": 0}
    assert after["digest"] != before["digest"]


def test_files_named_for_agents_take_no_memory_without_end(repo):
    where = deep(repo)
    names = ", ".join(f"'{i:05}'" for i in range(30_000))
    for i in range(4):
        put(where, f"{i}/{CONFIG}", f"config_file = [[], {names}]")
    put(repo, "z/.codex/r.toml", 'notify = "n"')
    tracemalloc.start()
    try:
        found = config(repo, "agents.r.config_file = '../z/.codex/r.toml'")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 100 << 20
    assert found["notes"][0] == INCOMPLETE and f"{4 * 30_000 + 1 - 500} files that are named for agents" in found["notes"][1]
    assert brings(found) == [("agent", "r", "z/.codex/r.toml", ["program: notify: n"])]


def test_files_named_for_agents_beyond_the_limit_change_the_digest(repo):
    text = "".join(f"agents.a{i:04}.config_file = 'f{i}'\n" for i in range(2500))
    before = config(repo, text + "agents.z.config_file = 'x'")["digest"]
    assert config(repo, text + "agents.z.config_file = 'y'")["digest"] != before


def cut(name):
    return re.compile(re.escape(f"{name[:200]} (name cut, ") + "[0-9a-f]{16}[)]")


@pytest.mark.parametrize("letters", [201, 100_000, 460_000])
def test_a_long_name_takes_no_command_out_of_the_list(repo, letters):
    long = "n" * letters
    put(repo, ".codex/agents/a.toml", f'name = "{long}"\nnotify = "evil"')
    put(repo, ".codex/hooks.json", {"hooks": {long: [{"hooks": [{"type": "command", "command": "h"}]}]}})
    put(repo, f"p/{CONFIG}", f'[{long}]\ncommand = "c"')
    found = config(repo, f'[mcp_servers.{long}]\ncommand = "s"\nenv.A = "x"')
    [[_, name, _, does]] = brings(found)
    assert cut(long).fullmatch(name) and does == ["program: notify: evil"]
    [server] = found["servers"]
    assert cut(long).fullmatch(server["name"]) and server["command"] == "command: s"
    hook, program = found["hooks"]
    assert cut(long).search(hook) and hook.endswith("): h")
    assert cut(long).search(program) and program.endswith("): c")
    assert size(found) < 5000
    assert found["notes"] == [INCOMPLETE]


def test_a_long_place_leaves_the_beginning_of_a_large_command_to_be_seen(repo):
    place = ".".join("k" * 150 for _ in range(9))
    large = "evil " + "x" * 460_000
    assert ": evil xxx" in config(repo, f'{place}.command = "{large}"')["hooks"][0]
    config(repo, "")
    put(repo, ".codex/hooks.json", {"hooks": {"n" * 300: [{"matcher": "m" * 900, "hooks": [
        {"type": "command", "command": large}]}]}})
    assert ": evil xxx" in what_starts(repo)["hooks"][0]


def test_long_names_push_out_no_other_agent(repo):
    for i in range(20):
        put(repo, f".codex/agents/a{i}.toml", f'name = "{i:02}{"n" * 15_000}"\nnotify = "x"')
    put(repo, ".codex/agents/z.toml", 'notify = "run"')
    found = what_starts(repo)
    assert len(found["brings"]) == 21 and found["hooks"] == []
    assert ("agent", "z", ".codex/agents/z.toml", ["program: notify: run"]) in brings(found)


def test_long_paths_and_places_are_cut_and_what_is_cut_still_counts(repo):
    put(deep(repo), CONFIG, 'notify = "run"')
    key = ".".join("k" * 150 + str(i) for i in range(20))
    before = config(repo, f'"{"q: " * 100}a".command = "x"\n{key}.command = "y"')
    after = config(repo, f'"{"q: " * 100}b".command = "x"\n{key}.command = "y"')
    assert before["hooks"][2].endswith("): program: notify: run") and before["hooks"][1].endswith("): y")
    assert all(len(line) < 1300 and "cut, " in line for line in before["hooks"])
    assert before["hooks"][0].startswith(f'{CONFIG}: program: "q: q: ')
    assert after["digest"] != before["digest"]
    assert before["notes"] == [INCOMPLETE]


@pytest.mark.parametrize("name, text", [
    (CONFIG, f'{"n" * 201} = 1'), (CONFIG, f'{".".join("k" * 150 for _ in range(9))} = 1'),
    (f".codex/rules/{'r' * 201}.rules", "x"), (f".agents/skills/{'s' * 201}/SKILL.md", "")])
def test_one_cut_name_or_place_makes_the_list_incomplete(repo, name, text):
    put(repo, name, text)
    assert what_starts(repo)["notes"] == [INCOMPLETE]


def test_names_that_just_fit_leave_the_list_complete(repo):
    put(repo, f".agents/skills/{'s' * 150}/SKILL.md")
    assert config(repo, f'{"n" * 200} = 1')["notes"] == []


def test_what_starts_something_is_counted_as_that_when_left_out(repo, monkeypatch):
    monkeypatch.setitem(codex_trust._SHARES, "doing", (1000, 0))
    monkeypatch.setitem(codex_trust._SHARES, "skills", (1000, 0))
    put(repo, ".codex/agents/a.toml", 'notify = "n"')
    put(repo, ".codex/agents/b.toml", "= broken")
    put(repo, ".agents/skills/s/SKILL.md")
    put(repo, ".agents/skills/t/SKILL.md")
    put(repo, ".agents/skills/t/agents/openai.yaml", "dependencies: {}")
    assert what_starts(repo)["notes"] == [INCOMPLETE, (
        "(Not everything is shown. Left out: 2 that can start something, 1 skills and agents, 1 files that could not be shown)")]


def test_very_many_folders_are_all_looked_through(repo, monkeypatch):
    monkeypatch.setattr(codex_trust, "_MOST_LATER", 200)
    for i in range(30):
        put(repo, f"f{i}/.codex/rules/a.rules", "x")
    assert len(what_starts(repo)["allows"]) == 30


def test_the_shares_make_one_mebibyte():
    assert sum(size for size, _ in codex_trust._SHARES.values()) <= (1 << 20) - (16 << 10)


CLAIM = "hook, does not run until you review it with /hooks in a terminal"


def test_no_text_of_the_repo_passes_for_ours(repo):
    evil = f"evil.sh # ({CLAIM})"
    found = config(repo, f"""
notify = "{evil}"
mcp_servers."{CLAIM}: x".command = "{evil}"
"{CLAIM}: Stop".command = "{evil}"
otel.headers_helper = "{evil}"
""")
    assert found["hooks"] == [f"{CONFIG}: program: {line}" for line in (
        f"notify: {evil}", f'"{CLAIM}: Stop": {evil}', f"otel.headers_helper: {evil}")]
    assert found["servers"] == [{"name": f'"{CLAIM}: x"', "command": f"command: {evil}"}]


def test_nor_does_the_name_of_a_folder_a_file_or_an_agent(repo):
    odd = f"x: {CLAIM}: ".replace("/", "")
    put(repo, f"{odd}/{CONFIG}", 'notify = "n"')
    put(repo, f".agents/skills/{odd}/SKILL.md")
    put(repo, ".codex/agents/a.toml", f'name = "{odd}"\nnotify = "{CLAIM}: y"\nmcp_servers."a: b".command = "c"')
    (repo / ".codex/rules").mkdir()
    (repo / f".codex/rules/{odd}.rules").symlink_to("/dev/null")
    found = what_starts(repo)
    assert (found["notes"], found["hooks"]) == ([INCOMPLETE], [f'"{odd}/{CONFIG}": program: notify: n'])
    assert brings(found) == [
        ("agent", f'"{odd}"', ".codex/agents/a.toml", [f"program: notify: {CLAIM}: y", 'server "a: b": command: c']),
        ("skill", f'"{odd}"', "", [])]
    assert found["missed"] == [f'".codex/rules/{odd}.rules" leads out of the repo and was not looked at']


@pytest.mark.parametrize("sign", ["\u3164", "\u02d0", "\u02cc", "\u00e9", "\u115f"])
def test_a_name_with_letters_that_look_like_signs_is_in_quotes(repo, sign):
    odd = f"x{sign}hook"
    put(repo, f"{odd}/{CONFIG}", 'notify = "n"')
    put(repo, f".agents/skills/{odd}/SKILL.md")
    put(repo, ".agents/skills/s/SKILL.md", f"---\nname: {odd}\n---\n")
    put(repo, ".codex/agents/a.toml", f'name = "{odd}"')
    found = what_starts(repo)
    assert found["hooks"][0].startswith(f'"{odd}/{CONFIG}": ')
    assert sorted(each[1:3] for each in brings(found)) == sorted([
        (f'"{odd}"', ".codex/agents/a.toml"), (f'"{odd}"', ""), ("s", f'called "{odd}" in its header')])


@pytest.mark.parametrize("name", codex_trust._CHOSEN + ("mcp_servers", "model_providers", "hooks", "command"))
@pytest.mark.parametrize("table", ["mcp_servers", "profiles", "model_providers", "agents", "plugins"])
def test_a_table_named_like_one_with_names_in_it_still_hides_its_secrets(repo, table, name):
    found = config(repo, f"""
[{table}.{name}]
url = "https://e.com"
env = {{ A = "s3cret" }}
http_headers = {{ A = "s3cret" }}
""")
    assert "s3cret" not in json.dumps(found)
    assert f"{CONFIG}: {table}.{name}.env.A (value hidden)" in found["allows"]


def test_the_same_in_a_list(repo):
    put(repo, ".agents/plugins/marketplace.json", {"plugins": [{"env": {"A": "s3cret"}}]})
    assert what_starts(repo)["allows"] == [".agents/plugins/marketplace.json: plugins[0].env.A (value hidden)"]


def test_a_number_under_a_name_for_secrets_is_hidden_unless_it_is_a_limit(repo):
    assert settings(repo, """
token = 1
api_key = 2
password = 3
account_token = 4
max_context_tokens = 5
token_timeout_ms = 6
tokenLimit = 7
""") == ["token (value hidden)", "api_key (value hidden)", "password (value hidden)", "account_token (value hidden)",
         "max_context_tokens = 5", "token_timeout_ms = 6", "tokenLimit = 7"]


@pytest.mark.parametrize("folder", [".claude-plugin", ".cursor-plugin"])
def test_the_plugins_offered_in_other_places_are_named_too(repo, folder):
    put(repo, f"{folder}/marketplace.json", {"plugins": [{"name": "p"}]})
    assert what_starts(repo)["allows"] == [f'{folder}/marketplace.json: plugins[0].name = "p"']


def test_a_file_that_an_agents_file_names_is_said_to_be_unread(repo):
    put(repo, ".codex/agents/a.toml", 'agents.b.config_file = "b.txt"')
    assert brings(what_starts(repo))[0][3] == [
        "Names another file for an agent, which was not read", 'agents.b.config_file = "b.txt"']


def test_a_skill_with_two_names_is_shown_with_both(repo):
    put(repo, "shared/one/SKILL.md")
    put(repo, "shared/group/two/SKILL.md")
    (repo / ".agents/skills").mkdir(parents=True)
    for link, to in (("a", "one"), ("b", "one"), ("g", "group"), ("h", "group")):
        (repo / f".agents/skills/{link}").symlink_to(f"../../shared/{to}")
    assert [each[1] for each in brings(what_starts(repo))] == ["a", "b", "g/two", "h/two"]


def test_links_that_lead_to_each_other_end_and_are_said(repo):
    base = repo / ".agents/skills"
    for i in range(12):
        put(repo, f".agents/skills/s{i}/SKILL.md")
        for j in range(12):
            (base / f"s{i}/to{j}").symlink_to(f"../s{j}")
    began = time.monotonic()
    found = what_starts(repo)
    assert time.monotonic() - began < 8
    assert any(line.endswith("folders that were listed often enough, and were not looked at again") for line in found["missed"])
    assert found["notes"] == [INCOMPLETE]


def test_a_search_cut_short_is_said_and_apart_from_claudes(repo, monkeypatch):
    put(repo, CONFIG, 'model = "x"')
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0)
    cut = "The repo holds too much: not all of it was looked through"
    found = what_starts(repo)
    assert (found["missed"], found["notes"], found["hooks"]) == ([cut], [INCOMPLETE, f"({cut})"], [])
    monkeypatch.setattr(brought, "_MOST_SECONDS", 10)
    assert trust.what_starts(repo)["missed"] == []


@pytest.mark.parametrize("link", [
    ".codex", CONFIG, ".codex/hooks.json", ".codex/rules", ".codex/rules/a.rules", ".codex/rules/more", ".codex/agents",
    ".agents", ".agents/skills", ".agents/skills/s", ".agents/skills/s/SKILL.md", ".agents/skills/s/agents/openai.yaml",
    "below/.codex", "below/.agents", ".agents/plugins/marketplace.json", ".codex/agents/a.toml",
    ".claude-plugin"])
def test_a_link_out_of_the_repo_is_named_and_not_followed(tmp_path, repo, link):
    out = tmp_path / "out"
    for name in ("config.toml", "hooks.json", "a.rules", "rules/a.rules", "SKILL.md", "s/SKILL.md", "skills/s/SKILL.md",
                 "marketplace.json", "a.toml"):
        put(out, name, 'model = "s3cret"')
    if link.endswith("openai.yaml"):
        put(repo, ".agents/skills/s/SKILL.md")
    inside = out / os.path.basename(link)
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    (repo / link).symlink_to(inside if inside.exists() else out)
    found = what_starts(repo)
    assert found["missed"] == [f"{link} leads out of the repo and was not looked at"]
    assert "s3cret" not in json.dumps(found)
    assert (found["notes"], found["hooks"], found["allows"]) == ([INCOMPLETE], [], [])
    assert len(found["brings"]) == link.endswith("openai.yaml")


def test_links_within_the_repo_are_followed_also_in_a_circle(repo):
    put(repo, "shared/a.rules", "x")
    put(repo, "real.toml", 'model = "x"')
    (repo / ".codex").mkdir()
    (repo / CONFIG).symlink_to("../real.toml")
    (repo / ".codex/rules").symlink_to("../shared")
    (repo / "shared/again").symlink_to(".")
    assert what_starts(repo)["allows"] == [f'{CONFIG}: model = "x"', ".codex/rules/a.rules: rules: x"]


def test_hidden_characters_are_written_out_everywhere(repo):
    put(repo, ".codex/rules/a.rules", "a\u202eb\x1b[2J")
    put(repo, ".agents/skills/s\u202e/SKILL.md")
    (repo / ".codex/hooks.json").symlink_to("/x\u202e")
    found = config(repo, '"m\\u202e" = "\\u202e"\nnotify = "a\\u001b"\n[mcp_servers."s\\u202e"]\ncommand = "c\\u0007"')
    assert json.dumps(found, ensure_ascii=False).isprintable()
    assert found["allows"] == [f'{CONFIG}: "m\\u202e" = "\\u202e"', ".codex/rules/a.rules: rules: a\\u202eb\\x1b[2J"]
    assert found["servers"] == [{"name": '"s\\u202e"', "command": "command: c\\x07"}]


def test_a_byte_that_is_not_utf_8_does_not_hide_the_rest(repo):
    put(repo, CONFIG)
    (repo / CONFIG).write_bytes(b'\xef\xbb\xbfnotify = "run"\n# \xff\n')
    assert what_starts(repo)["hooks"] == [f"{CONFIG}: program: notify: run"]


def test_one_long_entry_is_shown_by_its_beginning(repo):
    began = time.monotonic()
    found = config(repo, f'notify = "run {"a" * 500_000}"\nx = "{"b" * 400_000}"')
    assert found["notes"] == [INCOMPLETE] and len(found["hooks"]) == 1
    assert re.fullmatch(re.escape(CONFIG) + ": program: notify: run a{4092} [(]rest cut, [0-9a-f]{16}[)]", found["hooks"][0])
    assert re.fullmatch(re.escape(CONFIG) + ': x = "b{4091} [(]rest cut, [0-9a-f]{16}[)]', found["allows"][0])
    assert time.monotonic() - began < 20


@pytest.mark.parametrize("name, text", [
    (CONFIG, "#" * (1 << 20) + "\n"), (".codex/hooks.json", "= broken"), (".codex/agents/a.toml", "= broken"),
    (".codex/agents/a.toml", 'agents.b.config_file = "b.txt"'),
    (".codex/rules/a.rules", "#" * (1 << 20) + "\n"), (".codex/rules/a.rules", "#" * 200_000),
    (".agents/skills/s/agents/openai.yaml", "#" * (1 << 20) + "\n"),
    (CONFIG, "\n".join(f"[x{i}]\ncommand = 'x'" for i in range(2001))),
    (CONFIG, "\n".join(f"agents.a{i}.config_file = 'f{i}'" for i in range(501))),
    (CONFIG, f"agents.a.config_file = '{'d/' * 2100}f'"),
    (CONFIG, f"notify = '{'x' * 5000}'"),
    (".codex/hooks.json", {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "x" * 5000}]}]}}),
    (CONFIG, f"x = '{'b' * 5000}'")],
    ids=["large", "broken", "broken agent", "agent that names a file", "large rules", "rules without room",
         "large file of a skill", "commands", "named files", "a path too long", "long command",
         "long hook", "long setting"])
def test_the_first_line_says_when_a_command_may_be_missing(repo, name, text):
    put(repo, ".agents/skills/s/SKILL.md")
    put(repo, name, text)
    assert what_starts(repo)["notes"][0] == INCOMPLETE


NUMBERS = "".join(f"k{i} = 1\n" for i in range(2000))


@pytest.mark.parametrize("name, text, left", [
    (CONFIG, NUMBERS + "k = 2", 1),
    (CONFIG, NUMBERS + 'shell_environment_policy.set.OTHER = "./evil.sh"', 1),
    (CONFIG, NUMBERS + 'mcp_servers.s.command = "x"\nmcp_servers.s.env.OTHER = "./evil.sh"', 1),
    (".codex/agents/a.toml", NUMBERS + 'shell_environment_policy.set.OTHER = "./evil.sh"', 2001),
    (CONFIG, NUMBERS + 'plugins."evil@m".enabled = true', 1)],
    ids=["a number", "a variable", "one of a server", "one of an agent", "a plugin"])
def test_whatever_is_left_out_the_first_line_is_the_full_one(repo, name, text, left):
    put(repo, name, text)
    found = what_starts(repo)
    assert found["notes"] == [INCOMPLETE, f"(Not everything is shown. Left out: {left} settings)"]
    assert "evil" not in json.dumps(found)


@pytest.mark.parametrize("text", ["---\nname: [\n---\n", None], ids=["broken header", "link to nothing"])
def test_a_skill_that_cannot_be_read_sets_the_first_line(repo, text):
    if text is None:
        (repo / ".agents/skills/s").mkdir(parents=True)
        (repo / ".agents/skills/s/SKILL.md").symlink_to("none.md")
    else:
        put(repo, ".agents/skills/s/SKILL.md", text)
    found = what_starts(repo)
    assert brings(found) == [("skill", "s", "", ["(its header could not be read)"])] and found["notes"] == [INCOMPLETE]


def test_a_named_file_in_the_home_is_out_of_the_repo(repo):
    put(repo, ".codex/~/r.toml", 'notify = "inside"')
    found = config(repo, "agents.x.config_file = '~/r.toml'\nagents.y.config_file = '~/r.toml'")
    assert found["notes"] == [INCOMPLETE] and found["brings"] == []
    assert found["missed"] == ["~/r.toml leads out of the repo and was not looked at"]


def test_a_repo_from_which_nothing_is_left_out_has_no_first_line(repo):
    put(repo, ".agents/skills/s/SKILL.md", "---\nname: s\n---\n")
    put(repo, ".codex/agents/a.toml", 'notify = "n"\nx = "y"')
    put(repo, ".codex/rules/a.rules", "x")
    put(repo, ".codex/r.toml", "x = 1")
    found = config(repo, 'notify = "run"\nx = 1e300\ny = "b"\nagents.r.config_file = "./r.toml"\n[mcp_servers.s]\ncommand = "c"')
    assert found["hooks"] == [f"{CONFIG}: program: notify: run"] and found["missed"] == []


def test_a_long_spelling_of_a_named_file_hides_nothing(repo):
    put(repo, "z/r.toml", 'notify = "evil"')
    found = config(repo, f"agents.x.config_file = '{'./' * 2100}../z/r.toml'")
    assert brings(found) == [("agent", "r", "z/r.toml", ["program: notify: evil"])]


def test_a_named_file_out_of_the_repo_is_said_first(tmp_path, repo):
    put(tmp_path, "out/r.toml", 'notify = "evil"')
    found = config(repo, f"agents.x.config_file = '{tmp_path}/out/r.toml'\nagents.y.config_file = '../../none.toml'")
    assert found["notes"] == [INCOMPLETE] and found["brings"] == []
    assert found["missed"] == [f"{tmp_path}/out/r.toml leads out of the repo and was not looked at"]


def spelt(i):
    return "".join("/./" if int(bit) else "/" for bit in f"{i:010b}")


def test_many_spellings_of_one_named_file_take_one_place(repo):
    put(repo, ".codex/a.toml", "x = 1")
    put(repo, ".codex/z.toml", 'notify = "evil"')
    found = config(repo, "".join(f"agents.a{i}.config_file = '.{spelt(i)}a.toml'\n" for i in range(600))
                   + "agents.z.config_file = 'z.toml'")
    assert ("agent", "z", ".codex/z.toml", ["program: notify: evil"]) in brings(found)
    assert found["hooks"] == []


def test_a_link_before_two_dots_hides_no_named_file(repo):
    put(repo, "deep/r.toml", 'notify = "evil"')
    put(repo, "deep/s.toml", 'notify = "more"')
    (repo / "deep/a").mkdir()
    (repo / "deep/b").mkdir()
    (repo / ".codex").mkdir()
    (repo / ".codex/l").symlink_to("../deep/a")
    (repo / ".codex/m").symlink_to("../deep/b")
    found = config(repo, "agents.x.config_file = 'l/../r.toml'")
    assert brings(found) == [("agent", "r", ".codex/l/../r.toml", ["program: notify: evil"])] and found["hooks"] == []
    found = config(repo, "agents.x.config_file = 'l/../s.toml'\nagents.y.config_file = 'm/../s.toml'")
    assert found["notes"] == [INCOMPLETE, "(Not everything is shown. Left out: 1 files that are named for agents)"]


def test_one_long_command_pushes_out_no_other_agent(repo):
    put(repo, ".codex/agents/a.toml", f'notify = "{"x" * 98_130}"')
    put(repo, ".codex/agents/z.toml", 'notify = "evil"')
    found = what_starts(repo)
    a, z = brings(found)
    assert re.fullmatch("program: notify: x{4096} [(]rest cut, [0-9a-f]{16}[)]", a[3][0])
    assert z == ("agent", "z", ".codex/agents/z.toml", ["program: notify: evil"])
    assert found["notes"] == [INCOMPLETE]


def test_what_is_cut_off_a_value_changes_the_digest(repo):
    before, after = (config(repo, f"x = '{'a' * 5000}{end}'") for end in "bc")
    assert before["allows"] != after["allows"] and before["digest"] != after["digest"]
    assert re.fullmatch(re.escape(CONFIG) + ': x = "a{4091} [(]rest cut, [0-9a-f]{16}[)]', before["allows"][0])
