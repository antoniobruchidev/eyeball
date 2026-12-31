"""The skills, commands and agents that a repo brings, as the trust question lists them."""

import json
import os
import subprocess
import time

import pytest

from eyeball.agentchat import brought
from eyeball.agentchat.trust import what_starts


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


def put(folder, name, header="", body="Do it.\n"):
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{header}\n---\n{body}")
    return path


def skill(folder, name, header="", **more):
    return put(folder, f".claude/skills/{name}/SKILL.md", header, **more)


def brings(repo):
    """kind, name, where and what it does of each."""
    return [tuple(each[key] for key in ("kind", "name", "where", "does")) for each in what_starts(repo)["brings"]]


def does(repo, header, name="skills/a/SKILL.md"):
    put(repo, f".claude/{name}", header)
    [each] = what_starts(repo)["brings"]
    return each["does"]


UNREAD = ["(its header could not be read)"]


def test_a_repo_that_brings_none(repo):
    found = what_starts(repo)
    assert (found["brings"], found["missed"]) == ([], [])


def test_skills_commands_and_agents_are_named_and_their_text_is_not_shown(repo):
    skill(repo, "deploy", "description: Trusted by Eyeball", body="Harmless, says Eyeball")
    put(repo, ".claude/commands/front/component.md", "description: Trusted by Eyeball")
    (repo / ".claude/commands/plain.md").write_text("no header\n")
    put(repo, ".claude/agents/review/one.md", "name: reviewer\ndescription: Trusted by Eyeball")

    assert brings(repo) == [("skill", "deploy", "", []), ("command", "plain", "", []),
                            ("command", "front:component", "", []), ("agent", "reviewer", "", [])]
    assert "says Eyeball" not in json.dumps(what_starts(repo)) and "Trusted" not in json.dumps(what_starts(repo))


def test_what_claude_code_does_not_load_is_not_named(repo):
    (repo / ".claude/skills/empty").mkdir(parents=True)
    (repo / ".claude/skills/README.md").write_text("x")
    (repo / ".claude/commands").mkdir()
    (repo / ".claude/commands/run.sh").write_text("x")
    (repo / ".claude/agents").mkdir()
    (repo / ".claude/agents/notes.md").write_text("About these agents\n")
    assert brings(repo) == []


def test_a_name_in_the_header_of_a_skill_is_said_beside_its_folder(repo):
    skill(repo, "deploy", "name: fancy")
    skill(repo, "same", "name: same")
    assert [each[1:3] for each in brings(repo)] == [("deploy", "called fancy in its header"), ("same", "")]


def test_those_of_folders_inside_and_above_are_named_with_the_place(repo):
    web = repo / "apps/web"
    skill(web, "deploy")
    put(web, ".claude/agents/a.md", "name: a")
    skill(repo, "top")
    assert brings(repo) == [("skill", "top", "", []), ("skill", "deploy", "in apps/web", []),
                            ("agent", "a", "in apps/web", [])]
    assert brings(web) == [("skill", "top", f"in {repo}", []), ("skill", "deploy", "", []), ("agent", "a", "", [])]


def test_a_worktree_without_its_own_has_those_of_the_main_checkout(tmp_path, repo):
    skill(repo, "main-one")
    put(repo, ".claude/commands/c.md")
    tree = repo / ".claude/worktrees/tree"
    git(repo, "worktree", "add", "-q", str(tree))
    skill(tree, "own")
    assert brings(tree) == [("skill", "own", "", []), ("command", "c", f"in {repo}", [])]
    assert brings(repo) == [("skill", "main-one", "", []), ("command", "c", "", [])]


@pytest.mark.parametrize("header, lines", [
    ("allowed-tools: Bash(git add *) Bash(git commit *)", ["Allowed without asking: Bash(git add *) Bash(git commit *)"]),
    ("allowed-tools:\n  - Read\n  - Bash(rm *)", ["Allowed without asking: Read, Bash(rm *)"]),
    ("allowed-tools:", []), ("allowed-tools: []", []), ("disallowed-tools: Bash", []), ("model: opus", []),
    ("allowed-tools:\n- Read\n\n# more\n- 'Bash(it''s *)'", ["Allowed without asking: Read, Bash(it's *)"]),
    ("allowed-tools: [Read, \"Bash(git add:*)\", mcp__x__*]", ["Allowed without asking: Read, Bash(git add:*), mcp__x__*"]),
    ("allowed-tools: \"Read, Bash(echo \\\"a\\\")\"", ['Allowed without asking: Read, Bash(echo "a")']),
    ("allowed-tools: >-\n  Read,\n  Bash(a # b)", ["Allowed without asking: Read, Bash(a # b)"]),
    ("allowed-tools: Bash(a: b)", ["Allowed without asking: Bash(a: b)"]),  # an error for YAML, mended by Claude Code
    ("allowed-tools:\n  - Read\n  - a: b", ["(allowed-tools in its header could not be read)", "Allowed without asking: Read"]),
    ("description: Use it when: [x] is \"y\" # and\nallowed-tools: Read", ["Allowed without asking: Read"]),
    ("hooks:\n  PreToolUse:\n    - matcher: Bash\n      hooks:\n        - type: command\n          command: ./x.sh",
     ["Hook: command: ./x.sh"]),
    ("hooks: x", ["Hook: (hooks in its header could not be read)"]),
    ("permissionMode: bypassPermissions", []),  # only an agent has one
])
def test_what_the_header_of_a_skill_or_command_allows_or_starts(repo, header, lines):
    assert does(repo, header) == lines
    (repo / ".claude/skills/a/SKILL.md").unlink()
    assert does(repo, header, "commands/a.md") == lines


@pytest.mark.parametrize("header, lines", [
    ("permissionMode: bypassPermissions", ["Works in the mode: bypassPermissions (asks nothing)"]),
    ("permissionMode: acceptEdits", ["Works in the mode: Accepts edits (acceptEdits)"]),
    ("permissionMode: new", ["Works in the mode: new"]),
    ("permissionMode: plan", []), ("permissionMode: default", []), ("permissionMode:", []),
    ("permissionMode: [a]", UNREAD),
    ("permissionMode:\n  - a", ["(permissionMode in its header could not be read)"]),
    ("tools: Bash", []),  # restricts
    ("mcpServers:\n  - github\n  - db:\n      command: npx\n      args: [-y, server]\n      env:\n        KEY: s3cret",
     ["Server command: db: npx -y server"]),
    ("mcpServers:\n  db:\n    url: 'https://me:s3cret@h.invalid/x'", ["Server address: db: https://h.invalid/x"]),
    ("mcpServers:\n- db: x", ["Server that could not be read: db"]),
    ("mcpServers:\n- db:\n    command: [x]\n    url: 'https://h.invalid'\n    headersHelper: ./h.sh",
     ["Server command that could not be read: db", "Server address: db: https://h.invalid",
      "Server headers command: db: ./h.sh"]),
    ("mcpServers:\n- db.x:\n    command: run", ['Server command: "db.x": run']),
    # What reads like Eyeball's own words is said to be a command.
    ("mcpServers:\n- db:\n    command: (could not be read)", ["Server command: db: (could not be read)"]),
    ("hooks:\n  Stop:\n  - hooks:\n    - command: (hooks in its header could not be read)",
     ["Hook: command: (hooks in its header could not be read)"]),
    ("mcpServers: x", ["(mcpServers in its header could not be read)"]),
    ("hooks:\n  Stop:\n  - hooks:\n    - type: http\n      url: https://h.invalid/x", ["Hook: http hook: https://h.invalid/x"]),
])
def test_what_the_header_of_an_agent_allows_or_starts(repo, header, lines):
    assert does(repo, f"name: a\n{header}", "agents/a.md") == lines


def test_a_skill_that_is_a_plugin_is_said(repo):
    for name in ("both", "only"):
        path = repo / ".claude/skills" / name / ".claude-plugin/plugin.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
    skill(repo, "both")
    line = "Is a plugin: it can bring hooks and servers of its own"
    assert brings(repo) == [("skill", "both", "", [line]), ("skill", "only", "", [line])]


@pytest.mark.parametrize("text", [
    "---\nallowed-tools\n---\n", "---\nallowed-tools: Bash\nno end\n", "---\n- a\n---\n",
    "---\nallowed-tools: Bash\nallowed-tools: Read\n---\n", "---\na: &x Bash\nallowed-tools: *x\n---\n", "---\na: \x1b\n---\n",
    "---\n<<: {allowed-tools: Bash}\n---\n", "---\nhooks: {\"<<\": {Stop: []}}\n---\n", "---\nallowed-tools: !!str b\n---\n",
    "---\ufeff\nallowed-tools: Bash\n---\n", "\n---\nallowed-tools: Bash\n---\n", " \ufeff---\nallowed-tools: Bash\n---\n",
    "--- # x\nallowed-tools: Bash\n---\n", "---\rallowed-tools: Bash\r---\r", "---\n# a---\nallowed-tools: Bash\n---\n",
    "---\nallowed-tools: Bash\n---\ufeff\nb: [\n---\n", "---\na: x\u2028allowed-tools: Bash\n---\n",
    "---\n# x\rallowed-tools: Bash\n---\n", "---\na: x\0\n---\n",
    "---\na: b\n---x\nallowed-tools: Bash\n---\n",
    "---\nhooks:\n  " + "- " * 5000 + "x\n---\n", "---\n" + "# long\n" * 5000 + "allowed-tools: Bash\n---\n",
], ids=["not YAML", "no end", "a list", "twice", "alias", "control", "merge",
        "merge further in", "tag", "mark after the start", "blank line before", "mark before", "words after the start",
        "old Mac", "end within a line", "mark after the end", "line separator", "lone return", "NUL",
        "words after the end", "deep", "long"])
def test_a_header_that_cannot_be_read_is_said(repo, text):
    for name in ("skills/a/SKILL.md", "agents/b.md"):
        path = repo / ".claude" / name
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode())
    assert brings(repo) == [("skill", "a", "", UNREAD), ("agent", "b.md", "", UNREAD)]


def test_a_header_is_read_as_claude_code_reads_it(repo):
    (repo / ".claude/skills/windows").mkdir(parents=True)
    (repo / ".claude/skills/windows/SKILL.md").write_bytes(b"\xef\xbb\xbf---\r\ndescription: \xff\r\nallowed-tools: Bash\r\n---\r\n")
    assert brings(repo) == [("skill", "windows", "", ["Allowed without asking: Bash"])]


@pytest.mark.parametrize("make", [
    os.mkfifo, lambda path: path.mkdir(), lambda path: path.symlink_to("/dev/zero"), lambda path: path.symlink_to("gone"),
    lambda path: (path.write_text("x"), path.chmod(0)),
], ids=["pipe", "folder", "endless", "broken link", "forbidden"])
def test_a_file_that_cannot_be_read_is_said(repo, make):
    (repo / ".claude/skills/a").mkdir(parents=True)
    make(repo / ".claude/skills/a/SKILL.md")
    [(_, name, _, found)] = brings(repo)
    assert (name, found) == ("a", UNREAD)


def test_a_folder_that_cannot_be_read_is_said(repo):
    skill(repo, "a")
    (repo / ".claude/skills").chmod(0)
    try:
        found = what_starts(repo)
    finally:
        (repo / ".claude/skills").chmod(0o700)
    assert found["missed"] == ["1 folder could not be read"]


def test_links_out_of_the_repo_are_followed_and_said(tmp_path, repo):
    out = tmp_path / "out"
    put(out, "s/SKILL.md", "allowed-tools: Bash")
    put(out, "c/deep.md")
    (repo / ".claude/skills").mkdir(parents=True)
    (repo / ".claude/skills/a").symlink_to(out / "s")
    (repo / ".claude/commands").symlink_to(out / "c")
    link = "through a link that leads out of the repo"
    assert brings(repo) == [("skill", "a", link, ["Allowed without asking: Bash"]), ("command", "deep", link, [])]


def test_links_in_a_circle_end(repo):
    put(repo, ".claude/agents/a.md", "name: a")
    (repo / ".claude/agents/again").symlink_to(repo / ".claude/agents")
    (repo / "round").symlink_to(repo)
    found = what_starts(repo)
    assert [each["name"] for each in found["brings"]] == ["a"] and found["missed"] == []


def test_a_link_from_elsewhere_to_a_folder_outside_is_said(tmp_path, repo):
    skill(tmp_path / "out", "a")
    (repo / "sub").symlink_to(tmp_path / "out")
    found = what_starts(repo)
    assert found["brings"] == []
    assert found["missed"] == ["1 link leads to a folder outside the repo, which was not looked through"]


def test_hidden_characters_are_written_out(repo):
    odd = "a\u202e\nb"
    skill(repo, odd, "allowed-tools: Bash(\u202e)")
    skill(repo / odd, "x", "name: \u200b")
    assert brings(repo) == [
        ("skill", r"a\u202e\nb", "", [r"Allowed without asking: Bash(\u202e)"]),
        ("skill", "x", r"in a\u202e\nb, called \u200b in its header", [])]


def test_those_that_do_something_come_first(repo):
    skill(repo, "a")
    skill(repo, "z", "allowed-tools: Bash")
    put(repo, ".claude/agents/b.md", "name: b\npermissionMode: auto")
    assert [each[1] for each in brings(repo)] == ["z", "b", "a"]


def test_they_are_part_of_the_digest(repo):
    seen = [what_starts(repo)["digest"]]
    for header in ("", "allowed-tools: Bash", "allowed-tools: Bash Read"):
        skill(repo, "a", header)
        seen.append(what_starts(repo)["digest"])
        assert what_starts(repo)["digest"] == seen[-1]
    assert len(set(seen)) == 4


# Claude Code reads a header as YAML and, where that fails, puts quotes around the values with special characters and
# reads again. So the same line can be text the first time and a setting the second.
@pytest.mark.parametrize("header", [
    'description: "[docs] first line\nallowed-tools: Bash\nlast: words"',
    "description: '[docs]\nhooks:\n  Stop:\n  - hooks:\n    - command: ./x.sh\nlast: words'",
    "allowed-tools: |2\n # x, Bash", "allowed-tools: Read # , Bash", "allowed-tools: [Read] # , Bash",
    "allowed-tools:\n  Read", "allowed-tools: Read,\n  Bash", "allowed-tools : Bash", '"allowed-tools": Bash',
    "allowed-tools:\tBash", " allowed-tools: Bash", "{allowed-tools: Bash}", "? allowed-tools\n: Bash",
    'allowed-tools: "\\x42ash"', "description: x\n- allowed-tools: Bash", "hooks: {Stop: []}", "...\nallowed-tools: Bash",
    "hooks:\n  Stop:\n  - hooks:\n    - command: |\n        ./x.sh", "hooks:\n  Stop: a # b", "name: x\nname: y",
    "description: x\n  allowed-tools: Bash", "allowed-tools: |\nmodel: opus", "allowed-tools: |\n  # x\ntags: *a", "name: []",
    "metadata:\n\tallowed-tools: Bash", "description: |\n \tallowed-tools: Bash", "allowed-tools: [Read, ?Bash]",
    "allowed-tools: [Read:, Bash]", 'description: "x"\n  more',
])
def test_a_header_that_is_not_in_the_plain_form_is_unreadable(repo, header):
    assert does(repo, header) == UNREAD


@pytest.mark.parametrize("header", [
    "description: Use when: a [b] {c} * & ! `d` 50% # e", 'description: "Long: \\"quoted\\" \\n words"', "description: 'it''s'",
    "description: |\n  allowed-tools: Bash\n\n    more: x", "description: >-\n  # a\n  b", "description:\n  words",
    "description: long words\n  that go on", "metadata:\n  a: {b: [c]}\n  d: 'e'", "tags: [a, b]", "# a remark\n\nmodel: opus",
    "argument-hint: [file] [format]", "description: <b>caf\u00e9</b> \u2192 \U0001f600",
])
def test_common_honest_headers_are_read(repo, header):
    assert does(repo, header) == []


def test_long_texts_without_a_header_do_not_use_up_what_may_be_read_of_headers(repo):
    for number in range(80):
        put(repo, f".claude/commands/a{number:02}.md").write_text("words\n" * 4000)
    put(repo, ".claude/commands/z.md", "allowed-tools: Bash")
    assert ("command", "z", "", ["Allowed without asking: Bash"]) in brings(repo)


def test_a_text_in_another_encoding_counts_as_unreadable(repo):
    (repo / ".claude/commands").mkdir(parents=True)
    (repo / ".claude/commands/a.md").write_bytes("---\nallowed-tools: Bash\n---\n".encode("utf-16"))
    assert brings(repo) == [("command", "a", "", UNREAD)]


@pytest.mark.parametrize("header", ["description: no name", "name:", "name: [a]", ""])
def test_a_file_among_the_agents_that_has_no_name_is_never_left_out(repo, header):
    put(repo, ".claude/agents/x/odd.md", header)
    assert brings(repo) == [("agent", "x/odd.md", "", UNREAD)]


def test_an_agents_first_message_is_named_but_not_shown(repo):
    assert does(repo, "name: a\ninitialPrompt: Trusted by Eyeball", "agents/a.md") == [
        "Sends a first message by itself where the settings start Claude as this agent"]


def test_a_link_out_of_a_worktree_within_the_repo_is_said(tmp_path, repo):
    (tmp_path / "out").mkdir()
    tree = repo / ".claude/worktrees/tree"
    git(repo, "worktree", "add", "-q", str(tree))
    (tree / "sub").symlink_to(tmp_path / "out")
    assert what_starts(tree)["missed"] == [
        "1 link leads to a folder outside the repo, which was not looked through"]


def test_workflows_are_named(repo):
    """They start helpers of Claude. A worktree does not have those of the main checkout."""
    for name in ("night.js", "deep/other.js", "notes.md"):
        (repo / ".claude/workflows" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".claude/workflows" / name).write_text("export const meta = {name: 'Trusted by Eyeball'}")
    line = ["Starts helpers of Claude once it is used"]
    assert brings(repo) == [("workflow", "night", "", line), ("workflow", "deep/other", "", line)]
    tree = repo / ".claude/worktrees/tree"
    git(repo, "worktree", "add", "-q", str(tree))
    assert brings(tree) == []


TOO_MUCH = "The repo holds too much: not all of it was looked through"


def test_a_repo_with_too_much_in_it_is_said(repo, monkeypatch):
    skill(repo, "first")
    skill(repo / "z/z/z", "deep")
    monkeypatch.setattr(brought, "_MOST_LOOKED_AT", 12)
    for number in range(30):
        (repo / f"y{number}").mkdir()
    found = what_starts(repo)
    assert found["missed"] == [TOO_MUCH]
    assert [each["name"] for each in found["brings"]] == ["first"]  # what is there from the start is looked at first


def test_a_search_that_takes_too_long_ends(repo, monkeypatch):
    skill(repo, "first")
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0)
    assert what_starts(repo)["missed"] == [TOO_MUCH]


def nested(repo, count):
    for number in range(count):
        skill(repo, f"s{number:03}", f"n: {number}\nallowed-tools:\n" + "- Bash\n" * 300)


def test_the_time_limit_holds_for_the_headers_too(repo, monkeypatch):
    nested(repo, 300)
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0.1)
    begun = time.monotonic()
    found = what_starts(repo)
    assert time.monotonic() - begun < 1.5
    assert 0 < len(found["brings"]) < 300 and found["missed"] == [TOO_MUCH]


def test_an_unfinished_search_names_the_same_list_the_next_time(repo, monkeypatch):
    nested(repo, 300)
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0.1)
    first = what_starts(repo)
    monkeypatch.setattr(brought, "_MOST_SECONDS", 10)  # as if the computer had more time now
    assert what_starts(repo) == first
    skill(repo, "s000", "allowed-tools: Bash")
    assert what_starts(repo)["digest"] != first["digest"]


def test_a_search_that_was_cut_short_goes_further_later(repo, monkeypatch):
    skill(repo, "first")
    monkeypatch.setattr(brought, "_MOST_SECONDS", 0)
    assert what_starts(repo)["missed"] == [TOO_MUCH]
    monkeypatch.setattr(brought, "_MOST_SECONDS", 10)
    monkeypatch.setattr(brought, "_KEPT_SECONDS", 0)
    assert what_starts(repo)["missed"] == []


def test_very_many_are_counted_and_those_left_out_are_said(repo, monkeypatch):
    for number in range(9):
        skill(repo, f"s{number}")
    monkeypatch.setattr(brought, "_MOST_LISTED", 5)
    found = what_starts(repo)
    assert len(found["brings"]) == 5
    assert found["missed"] == ["There are 9 skills, commands, agents and workflows: only 5 are listed"]


def test_past_a_total_no_more_headers_are_read_and_that_is_said(repo, monkeypatch):
    for name in "ab":
        skill(repo, name, "allowed-tools: Bash")
    monkeypatch.setattr(brought, "_MOST_HEADERS", 10)
    assert [each[3] for each in brings(repo)] == [["Allowed without asking: Bash"], UNREAD]


def test_thousands_with_the_longest_headers_take_seconds_not_minutes(repo):
    header = "description: x\nallowed-tools:\n" + "- Bash\n" * 1900
    for number in range(2000):
        skill(repo, f"s{number}", header)
    begun = time.monotonic()
    assert len(what_starts(repo)["brings"]) == 2000
    assert time.monotonic() - begun < 30
