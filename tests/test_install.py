import json
import shutil
import subprocess
from pathlib import Path

import pytest

from eyeball import catalogue, config
from eyeball.install import setup


def test_init_creates_db_and_config(tmp_path):
    setup.run_init(tmp_path)
    assert config.db_path(tmp_path / ".eyeball").exists()
    assert (tmp_path / ".eyeball" / "config.json").exists()


def test_init_installs_the_skill(tmp_path):
    setup.run_init(tmp_path)
    skill = tmp_path / ".claude" / "skills" / "eyeball" / "SKILL.md"
    assert skill.exists()
    assert "one checkable claim" in skill.read_text()


def test_init_registers_the_mcp_server(tmp_path):
    setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert mcp["mcpServers"]["eyeball"] == {"command": "eyeball", "args": ["mcp"]}


def test_init_preserves_existing_mcp_servers(tmp_path):
    (tmp_path / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}})
    )
    setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert set(mcp["mcpServers"]) == {"other", "eyeball"}


def test_init_installs_the_session_start_hook(tmp_path):
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert any("eyeball digest" in c for c in commands)


def test_init_does_not_duplicate_the_hook_on_rerun(tmp_path):
    setup.run_init(tmp_path)
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert len([c for c in commands if "eyeball digest" in c]) == 1


def test_init_preserves_other_hooks(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": "echo hi"}]}
        ]}})
    )
    setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    commands = [
        h["command"]
        for entry in settings["hooks"]["SessionStart"]
        for h in entry["hooks"]
    ]
    assert "echo hi" in commands


def test_init_gitignores_the_state_dir(tmp_path):
    setup.run_init(tmp_path)
    assert ".eyeball/" in (tmp_path / ".gitignore").read_text()


def test_init_does_not_clobber_an_existing_config(tmp_path):
    setup.run_init(tmp_path)
    config.save(tmp_path / ".eyeball", {"base_url": "http://localhost:5173"})
    setup.run_init(tmp_path)
    assert config.load(tmp_path / ".eyeball")["base_url"] == "http://localhost:5173"


def test_init_survives_malformed_hooks_value(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": "oops"})
    )
    actions = setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert any("eyeball digest" in c for c in commands)
    assert any("malformed" in a and "hooks" in a for a in actions)


def test_init_survives_malformed_session_start_value(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"SessionStart": {"nope": True}}})
    )
    actions = setup.run_init(tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]["SessionStart"]
    commands = [h["command"] for entry in hooks for h in entry["hooks"]]
    assert any("eyeball digest" in c for c in commands)
    assert any("malformed" in a and "SessionStart" in a for a in actions)


def test_init_survives_malformed_mcp_servers_value(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps({"mcpServers": ["nope"]}))
    actions = setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert mcp["mcpServers"]["eyeball"] == {"command": "eyeball", "args": ["mcp"]}
    assert any("malformed" in a and "mcpServers" in a for a in actions)


def test_init_survives_non_object_mcp_json(tmp_path):
    (tmp_path / ".mcp.json").write_text(json.dumps([1, 2, 3]))
    setup.run_init(tmp_path)
    mcp = json.loads((tmp_path / ".mcp.json").read_text())
    assert mcp["mcpServers"]["eyeball"] == {"command": "eyeball", "args": ["mcp"]}


def test_init_reports_mcp_server_already_registered_on_rerun(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_init(tmp_path)
    assert any("already registered" in a for a in actions)


UNPARSEABLE_SETTINGS = """{
  // a comment, which JSON does not allow
  "permissions": { "allow": ["Bash(ls:*)"] },
}
"""


def test_init_leaves_an_unparseable_settings_file_byte_for_byte(tmp_path):
    (tmp_path / ".claude").mkdir()
    settings = tmp_path / ".claude" / "settings.json"
    settings.write_text(UNPARSEABLE_SETTINGS)

    actions = setup.run_init(tmp_path)

    assert settings.read_text() == UNPARSEABLE_SETTINGS
    assert any("SKIPPED .claude/settings.json" in a for a in actions)
    assert any("re-run `eyeball init`" in a for a in actions)


def test_init_leaves_an_unparseable_mcp_file_byte_for_byte(tmp_path):
    mcp = tmp_path / ".mcp.json"
    original = '{"mcpServers": {"other": {"command": "x"},}}\n'
    mcp.write_text(original)

    actions = setup.run_init(tmp_path)

    assert mcp.read_text() == original
    assert any("SKIPPED .mcp.json" in a for a in actions)


def test_init_completes_its_other_steps_when_one_file_is_unreadable(tmp_path):
    """One bad file must not cost the user the independent steps."""
    (tmp_path / ".mcp.json").write_text("{oops")

    setup.run_init(tmp_path)

    assert (tmp_path / ".claude" / "skills" / "eyeball" / "SKILL.md").exists()
    assert config.db_path(tmp_path / ".eyeball").exists()
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert settings["hooks"]["SessionStart"]


def test_init_gitignore_does_not_false_positive_on_substring(tmp_path):
    (tmp_path / ".gitignore").write_text("build/.eyeball/cache\n")
    setup.run_init(tmp_path)
    text = (tmp_path / ".gitignore").read_text()
    assert "build/.eyeball/cache" in text
    assert any(line.strip() == ".eyeball/" for line in text.splitlines())


def test_init_writes_an_empty_services_file(tmp_path):
    setup.run_init(tmp_path)

    written = json.loads((tmp_path / ".eyeball" / "services.json").read_text())

    assert written == {"services": []}


def test_init_leaves_an_existing_services_file_alone(tmp_path):
    setup.run_init(tmp_path)
    path = tmp_path / ".eyeball" / "services.json"
    path.write_text('{"services": [{"name": "web", "start": "npm run dev"}]}')

    setup.run_init(tmp_path)

    assert "npm run dev" in path.read_text()


def _stop_hooks(tmp_path):
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    return [h for entry in data["hooks"].get("Stop", []) for h in entry.get("hooks", [])]


def test_init_installs_the_async_stop_reply_hook(tmp_path):
    setup.run_init(tmp_path)
    assert {"type": "command", "command": "eyeball reply", "async": True} in _stop_hooks(tmp_path)


def test_init_does_not_duplicate_the_stop_hook(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_init(tmp_path)
    assert len([h for h in _stop_hooks(tmp_path) if h.get("command") == "eyeball reply"]) == 1
    assert any("Stop" in a and "already present" in a for a in actions)


def test_init_keeps_existing_stop_hooks(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}]}}))
    setup.run_init(tmp_path)
    commands = [h["command"] for h in _stop_hooks(tmp_path)]
    assert "notify-send done" in commands and "eyeball reply" in commands


def test_init_survives_malformed_stop_entries_and_still_installs(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"hooks": {"Stop": [
        {"hooks": [{"type": "command", "command": None}]},
        {"hooks": "not a list"},
        {"hooks": None},
    ]}}))
    setup.run_init(tmp_path)
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    installed = [h for e in data["hooks"]["Stop"] if isinstance(e.get("hooks"), list) for h in e["hooks"]]
    assert {"type": "command", "command": "eyeball reply", "async": True} in installed


def _notification_entries(tmp_path):
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    return data["hooks"].get("Notification", [])


def test_init_installs_the_async_permission_prompt_notification_hook(tmp_path):
    setup.run_init(tmp_path)
    assert _notification_entries(tmp_path) == [{
        "matcher": "permission_prompt",
        "hooks": [{"type": "command", "command": "eyeball notify", "async": True}],
    }]


def test_init_does_not_duplicate_the_notification_hook(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_init(tmp_path)
    assert len(_notification_entries(tmp_path)) == 1
    assert any("Notification" in a and "already present" in a for a in actions)


def _command_done_entries(tmp_path):
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    return [
        (event, h)
        for event, entries in data.get("hooks", {}).items()
        for e in entries
        for h in e.get("hooks", [])
        if "eyeball command-done" in h.get("command", "")
    ]


def test_init_no_longer_registers_command_done(tmp_path):
    setup.run_init(tmp_path)
    assert _command_done_entries(tmp_path) == []


def test_init_leaves_an_existing_command_done_entry_alone(tmp_path):
    # Merge, never delete: a repo initialised by an older eyeball keeps its
    # entry (the command is a silent no-op now) and init does not touch it.
    entry = {"matcher": "Bash",
             "hooks": [{"type": "command", "command": "eyeball command-done", "async": True}]}
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"PostToolUse": [entry], "PostToolUseFailure": [entry]}}))
    setup.run_init(tmp_path)
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    # the handoffs hook is added beside it, the old entry is untouched
    assert data["hooks"]["PostToolUse"][0] == entry
    assert data["hooks"]["PostToolUseFailure"][0] == entry
    assert len(data["hooks"]["PostToolUse"]) == 2


def test_filetree_offer_when_missing(tmp_path):
    offer = setup.filetree_offer(tmp_path)
    assert offer is not None
    assert "nekocode/filetree-skill" in offer
    assert "/filetree:init" in offer


def test_no_offer_when_present(tmp_path):
    (tmp_path / "FILETREE.md").write_text("# tree\n")
    assert setup.filetree_offer(tmp_path) is None


_HANDOFF_EVENTS = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop")


def _handoff_entries(tmp_path):
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    return {
        event: [h for e in data["hooks"].get(event, []) for h in e["hooks"] if h["command"] == "eyeball handoffs"]
        for event in _HANDOFF_EVENTS
    }


def test_init_installs_the_handoffs_hook_on_four_events(tmp_path):
    setup.run_init(tmp_path)
    found = _handoff_entries(tmp_path)
    sync = {"type": "command", "command": "eyeball handoffs", "timeout": 5}
    assert found["UserPromptSubmit"] == found["PostToolUse"] == found["PostToolUseFailure"] == [sync]
    assert found["Stop"] == [{"type": "command", "command": "eyeball handoffs", "async": True}]
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text())
    assert all("matcher" not in e for ev in _HANDOFF_EVENTS[:3] for e in data["hooks"][ev])
    # the reply hook stays beside it on Stop
    assert "eyeball reply" in [h["command"] for h in _stop_hooks(tmp_path)]


def test_init_handoffs_hook_is_idempotent(tmp_path):
    setup.run_init(tmp_path)
    setup.run_init(tmp_path)
    assert all(len(v) == 1 for v in _handoff_entries(tmp_path).values())


_CHAT_EVENTS = ("SessionStart", "UserPromptSubmit", "MessageDisplay", "Stop", "StopFailure", "SessionEnd")


def _chat_hooks(tmp_path):
    hooks = json.loads((tmp_path / ".claude" / "settings.json").read_text())["hooks"]
    return [(event, h) for event in hooks for e in hooks[event] for h in e["hooks"]
            if h["command"] == "eyeball chat"]


def test_init_adds_the_chat_hooks_to_a_repo_that_has_the_older_ones(tmp_path, monkeypatch):
    mine = {"hooks": [{"type": "command", "command": "echo hi"}]}
    path = tmp_path / ".claude" / "settings.json"
    _write(path, {"hooks": {"Stop": [mine], "MessageDisplay": [mine]}})
    with monkeypatch.context() as older:
        older.setattr(setup, "CHAT_HOOK_EVENTS", ())
        setup.run_init(tmp_path)
    before = json.loads(path.read_text())["hooks"]
    assert _chat_hooks(tmp_path) == []

    setup.run_init(tmp_path)
    hook = {"type": "command", "command": "eyeball chat", "async": True}
    assert dict(_chat_hooks(tmp_path)) == {event: hook for event in _CHAT_EVENTS}
    assert len(_chat_hooks(tmp_path)) == len(_CHAT_EVENTS)
    after = json.loads(path.read_text())["hooks"]
    assert all(after[event][:len(entries)] == entries for event, entries in before.items())

    text = path.read_text()
    setup.run_init(tmp_path)
    assert path.read_text() == text

    setup.run_remove(tmp_path)
    assert json.loads(path.read_text()) == {"hooks": {"Stop": [mine], "MessageDisplay": [mine]}}


def test_init_installs_the_question_hook_and_remove_takes_it_out(tmp_path):
    setup.run_init(tmp_path)
    path = tmp_path / ".claude" / "settings.json"
    before = path.read_text()
    hooks = json.loads(before)["hooks"]
    found = {event: h for event in hooks for e in hooks[event] for h in e["hooks"] if h["command"] == "eyeball ask"}
    background = {"type": "command", "command": "eyeball ask", "async": True}
    assert found == {"PermissionRequest": {"type": "command", "command": "eyeball ask", "timeout": 600},
                     "SessionStart": background, "SubagentStop": background}
    assert all("matcher" not in e for e in hooks["PermissionRequest"])  # every tool, also Monitor
    setup.run_init(tmp_path)
    assert path.read_text() == before
    setup.run_remove(tmp_path)
    assert not path.exists() or "eyeball" not in path.read_text()


def test_a_failed_init_does_not_count_as_set_up(tmp_path):
    (tmp_path / ".claude").write_text("a file in the way")
    with pytest.raises(OSError):
        setup.run_init(tmp_path)
    assert not (tmp_path / ".eyeball").exists()
    (tmp_path / ".claude").unlink()
    actions = setup.run_init(tmp_path)
    assert actions[0] == "created .eyeball/db.sqlite"  # it tells them in the old order
    assert actions[-1] == "gitignored .eyeball/"


# -- taking it out again -----------------------------------------------------


def _tree(root):
    """Every path there with what it holds, without .eyeball/ itself."""
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*") if ".eyeball" not in p.parts}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def test_remove_leaves_nothing_in_a_repo_that_had_nothing(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_remove(tmp_path)
    assert _tree(tmp_path) == {".gitignore": b".eyeball/\n"}
    assert (tmp_path / ".eyeball" / "db.sqlite").exists()
    assert len(actions) == 4 and any("kept .eyeball/ in .gitignore" in a for a in actions)
    again = setup.run_remove(tmp_path)
    assert len(again) == 1 and _tree(tmp_path) == {".gitignore": b".eyeball/\n"}


def test_remove_gives_back_what_was_there_before_init(tmp_path):
    mcp = {"mcpServers": {"other": {"command": "x", "env": {"A": "é"}}}, "more": [1, {}]}
    mine = {"type": "command", "command": "echo hi"}
    settings = {
        "permissions": {"allow": ["Bash(ls)"]}, "env": {"B": "2"},
        "hooks": {"SessionStart": [{"hooks": [mine]}], "PreToolUse": [], "Stop": [
            {"matcher": "x", "hooks": [mine]}]},
    }
    _write(tmp_path / ".mcp.json", mcp)
    _write(tmp_path / ".claude" / "settings.json", settings)
    _write(tmp_path / ".gitignore", "node_modules/\n")
    (tmp_path / ".mcp.json").chmod(0o640)
    setup.run_init(tmp_path)
    setup.run_remove(tmp_path, keep_data=False)
    assert json.loads((tmp_path / ".mcp.json").read_text()) == mcp
    assert json.loads((tmp_path / ".claude" / "settings.json").read_text()) == settings
    assert (tmp_path / ".gitignore").read_text() == "node_modules/\n"
    assert (tmp_path / ".mcp.json").stat().st_mode & 0o777 == 0o640
    assert set(_tree(tmp_path)) == {".mcp.json", ".gitignore", ".claude", ".claude/settings.json"}
    assert not (tmp_path / ".eyeball").exists()


def test_remove_keeps_and_names_hooks_of_the_persons_own(tmp_path):
    setup.run_init(tmp_path)
    path = tmp_path / ".claude" / "settings.json"
    data = json.loads(path.read_text())
    longer = {"type": "command", "command": "eyeball digest | tee log"}
    data["hooks"]["SessionStart"][0]["hooks"].append(longer)
    elsewhere = {"hooks": [{"type": "command", "command": "eyeball digest"}]}
    data["hooks"]["PreCompact"] = [elsewhere, "odd", {"hooks": 3}]
    path.write_text(json.dumps(data))
    actions = setup.run_remove(tmp_path)
    assert json.loads(path.read_text()) == {"hooks": {
        "SessionStart": [{"hooks": [longer]}], "PreCompact": [elsewhere, "odd", {"hooks": 3}]}}
    assert any("eyeball digest | tee log" in a and "kept" in a for a in actions)
    assert any("PreCompact" in a and "kept" in a for a in actions)


def test_remove_does_not_say_that_a_path_needs_eyeball(tmp_path):
    hook = {"type": "command", "command": "/srv/eyeball/lint.sh"}
    _write(tmp_path / ".claude" / "settings.json", {"hooks": {"Stop": [{"hooks": [hook]}]}})
    [told] = setup.run_remove(tmp_path)
    assert "mentions eyeball" in told and "/srv/eyeball/lint.sh" in told
    assert "will not find" not in told


def test_remove_takes_the_hooks_that_older_versions_wrote(tmp_path):
    """Those of 85ef534 to ba8ab3b. Without the program each Bash call would fail."""
    old = {"matcher": "Bash", "hooks": [
        {"type": "command", "command": "eyeball command-done", "async": True}]}
    events = {"PostToolUse": [old], "PostToolUseFailure": [old]}
    path = tmp_path / ".claude" / "settings.json"
    _write(path, {"hooks": events, "env": {}})
    setup.run_init(tmp_path)
    assert all(old in json.loads(path.read_text())["hooks"][event] for event in events)
    actions = setup.run_remove(tmp_path)
    assert json.loads(path.read_text()) == {"env": {}}
    assert not [a for a in actions if "command-done" in a]


@pytest.mark.parametrize("entry,goes", [
    ({"command": "uv", "args": ["run", "eyeball", "mcp"]}, True),  # what the first version wrote
    ({"command": "eyeball", "args": ["mcp"], "env": {"A": "1"}}, False),
])
def test_remove_takes_only_the_server_that_init_wrote(tmp_path, entry, goes):
    _write(tmp_path / ".mcp.json", {"mcpServers": {"eyeball": entry}})
    actions = setup.run_remove(tmp_path)
    assert (tmp_path / ".mcp.json").exists() is not goes
    assert len(actions) == 1 and actions[0].startswith("removed" if goes else "kept")


@pytest.mark.parametrize("content", [b"{,}", b"\xe9"])
def test_remove_skips_what_it_cannot_read(tmp_path, content):
    setup.run_init(tmp_path)
    for name in (".mcp.json", ".claude/settings.json"):
        (tmp_path / name).write_bytes(content)
    assert [name for name, _ in setup.unreadable(tmp_path)] == [
        ".mcp.json", ".claude/settings.json"]
    actions = setup.run_remove(tmp_path)
    assert sum(a.startswith("SKIPPED") for a in actions) == 2
    for name in (".mcp.json", ".claude/settings.json"):
        assert (tmp_path / name).read_bytes() == content


def test_remove_keeps_a_skill_that_differs(tmp_path):
    setup.run_init(tmp_path)
    skill = tmp_path / ".claude" / "skills" / "eyeball" / "SKILL.md"
    kept = tmp_path / ".eyeball" / "SKILL.md.kept"
    kept.write_text("from before")
    skill.write_text("mine")
    (skill.parent / "notes.md").write_text("mine too")
    actions = setup.run_remove(tmp_path)
    assert kept.read_text() == "from before"
    assert (tmp_path / ".eyeball" / "SKILL.md.kept-2").read_text() == "mine"
    assert not skill.exists() and (skill.parent / "notes.md").read_text() == "mine too"
    assert any("SKILL.md.kept-2" in a for a in actions)
    skill.write_text("mine")  # as when it ended before the file was deleted
    setup.run_remove(tmp_path)
    assert not (tmp_path / ".eyeball" / "SKILL.md.kept-3").exists() and not skill.exists()


def test_remove_follows_no_link(tmp_path):
    root, other = tmp_path / "repo", tmp_path / "other"
    setup.run_init(root)
    for name in (".eyeball", ".claude/skills/eyeball"):
        there = other / Path(name).name
        there.parent.mkdir(exist_ok=True)
        (root / name).rename(there)
        (root / name).symlink_to(there)
    before = _tree(other)
    data = sorted((other / ".eyeball").iterdir())
    setup.run_remove(root, keep_data=False)
    assert _tree(root) == {} and not (root / ".eyeball").is_symlink()
    assert _tree(other) == before and sorted((other / ".eyeball").iterdir()) == data


def test_remove_leaves_a_skill_behind_a_linked_folder(tmp_path):
    root, other = tmp_path / "repo", tmp_path / "other"
    root.mkdir()
    other.mkdir()
    (root / ".claude").symlink_to(other)
    setup.run_init(root)
    actions = setup.run_remove(root)
    assert (other / "skills" / "eyeball" / "SKILL.md").exists()
    assert json.loads((other / "settings.json").read_text()) == {}
    assert any("link" in a and "kept" in a for a in actions)


def test_a_link_in_eyeballs_folder_is_not_followed(tmp_path):
    root, other = tmp_path / "repo", tmp_path / "other"
    setup.run_init(root)
    _write(other / "file", "precious")
    (root / ".eyeball" / "out").symlink_to(other)
    setup.run_remove(root, keep_data=False)
    assert (other / "file").read_text() == "precious" and not (root / ".eyeball").exists()


@pytest.mark.parametrize("path", ["", ".", "~", "/", "/home", "HOME", "HOME/..", "LINK"])
def test_no_home_nor_what_it_is_in_is_ever_touched(tmp_path, monkeypatch, path):
    home = tmp_path / "home" / "me"
    monkeypatch.setenv("HOME", str(home))
    setup.run_init(home)
    before = sorted(home.rglob("*"))
    (tmp_path / "link").symlink_to(home)
    monkeypatch.chdir(home)
    named = path.replace("HOME", str(home)).replace("LINK", str(tmp_path / "link"))
    with pytest.raises(setup.NotAProject):
        setup.run_remove(named, keep_data=False)
    assert sorted(home.rglob("*")) == before


def test_init_after_remove_is_whole_again_with_the_history(tmp_path):
    setup.run_init(tmp_path)
    (tmp_path / ".eyeball" / "history").write_text("x")
    before = _tree(tmp_path)
    assert catalogue.is_set_up(str(tmp_path))
    setup.run_remove(tmp_path)
    assert not catalogue.is_set_up(str(tmp_path))  # so the manager offers to set it up
    setup.run_init(tmp_path)
    assert _tree(tmp_path) == before and catalogue.is_set_up(str(tmp_path))
    assert (tmp_path / ".eyeball" / "history").read_text() == "x"


@pytest.mark.parametrize("before", [
    '{\n    "name": "caffè 日本",\n    "more": []\n}',
    '{\n\t"name": "caffè"\n}\n',
    '{"name": "caffè", "more": [1, 2]}\n',
    '{\n  "name": "\\ud800"\n}\n',  # half a character: it can only be written like this
])
def test_remove_writes_json_the_way_it_was(tmp_path, before):
    data = {**json.loads(before), "mcpServers": {"eyeball": setup.MCP_SERVER}}
    indent = 4 if "    " in before else "\t" if "\t" in before else 2 if "\n " in before else None
    text = json.dumps(data, indent=indent, ensure_ascii="ud800" in before)
    (tmp_path / ".mcp.json").write_text(text + "\n" * before.endswith("\n"))
    setup.run_remove(tmp_path)
    assert (tmp_path / ".mcp.json").read_text() == before


def test_remove_says_which_files_went(tmp_path):
    setup.run_init(tmp_path)
    actions = setup.run_remove(tmp_path, keep_data=False)
    for name in (".mcp.json", ".claude/settings.json", ".gitignore"):
        assert [a for a in actions if name in a and "and the file" in a], name
    _write(tmp_path / ".gitignore", "node_modules/\n.eyeball/\n")
    _write(tmp_path / ".mcp.json", {"mcpServers": {"eyeball": setup.MCP_SERVER, "other": {}}})
    actions = setup.run_remove(tmp_path)
    assert len(actions) == 2 and not [a for a in actions if "and the file" in a]


def test_remove_warns_where_eyeballs_folder_is_in_git(tmp_path):
    setup.run_init(tmp_path)
    git = ["git", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True)
    assert not [a for a in setup.run_remove(tmp_path) if "commit" in a]
    subprocess.run([*git, "add", "-f", ".eyeball/config.json"], check=True)
    [told] = [a for a in setup.run_remove(tmp_path) if "commit" in a]
    assert ".eyeball/uninstalled" in told
    assert not [a for a in setup.run_remove(tmp_path, keep_data=False) if "commit" in a]


def test_what_cannot_be_looked_at_is_not_taken_for_absent(tmp_path):
    setup.run_init(tmp_path)
    folder = tmp_path / ".claude"
    folder.chmod(0)
    try:
        assert [name for name, why in setup.unreadable(tmp_path)] == [".claude/settings.json"]
        with pytest.raises(PermissionError):  # for the skill: it is not known what is there
            setup.run_remove(tmp_path)
    finally:
        folder.chmod(0o700)
    assert (tmp_path / ".claude" / "settings.json").exists()


# -- only what was shown is deleted --------------------------------------------


def _mounts(*points):
    return "".join(f"40 33 8:1 /some/where {point} rw,relatime shared:9 - ext4 /dev/sda1 rw\n"
                   for point in points)


def test_mounts_are_found_by_what_the_system_lists(tmp_path):
    folder = tmp_path / "a b" / ".eyeball"
    here = str(folder).replace(" ", "\\040")
    text = _mounts("/", tmp_path, f"{here}-other", f"{here}/logs/x\\134y", here)
    assert setup.mounts_in(folder, text) == [str(folder), f"{folder}/logs/x\\y"]
    assert setup.mounts_in(folder, _mounts("/", f"{here}2")) == []
    assert setup.mounts_in(tmp_path) == []  # what the system really says


def test_a_folder_with_a_disk_in_it_is_not_emptied(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    setup.run_init(root)
    inner = root / ".eyeball" / "uploads"
    inner.mkdir()
    (inner / "precious").write_text("x")
    listed = tmp_path / "mountinfo"
    listed.write_text(_mounts("/"))
    monkeypatch.setattr(setup, "_MOUNTINFO", listed)
    shown = setup.deletable(root)
    assert shown.stays == ""
    listed.write_text(_mounts("/", inner))  # connected while the question was open
    assert str(inner) in setup.deletable(root).stays
    actions = setup.run_remove(root, keep_data=False, shown=shown)
    assert (inner / "precious").exists() and (root / ".eyeball" / "db.sqlite").exists()
    assert [a for a in actions if "kept .eyeball/" in a and str(inner) in a]
    assert (root / ".gitignore").read_text() == ".eyeball/\n"


def test_a_skill_that_was_not_shown_is_kept(tmp_path):
    setup.run_init(tmp_path)
    skill, folder = tmp_path / setup.SKILL, tmp_path / ".eyeball"
    (folder / "SKILL.md.kept").write_text("shown")
    (folder / "SKILL.md.kept-2").write_text("shown, then changed")
    shown = setup.deletable(tmp_path)
    assert sorted(shown.kept) == ["SKILL.md.kept", "SKILL.md.kept-2"]
    skill.write_text("mine")
    (folder / "SKILL.md.kept-2").write_text("newer")
    (folder / "SKILL.md.kept-3").write_text("new")
    actions = setup.run_remove(tmp_path, keep_data=False, shown=shown)
    assert {p.name: p.read_text() for p in folder.iterdir()} == {
        "SKILL.md.kept-2": "newer", "SKILL.md.kept-3": "new", "SKILL.md.kept-4": "mine"}
    assert not skill.exists() and (tmp_path / ".gitignore").exists()
    for name in ("SKILL.md.kept-2", "SKILL.md.kept-3", "SKILL.md.kept-4"):
        assert [a for a in actions if name in a], name


@pytest.mark.parametrize("before", ["nothing", "a link", "another folder"])
def test_another_folder_than_the_one_shown_is_kept(tmp_path, before):
    root, folder = tmp_path / "repo", tmp_path / "repo" / ".eyeball"
    setup.run_init(root)
    folder.rename(tmp_path / "real")
    if before == "a link":
        folder.symlink_to(tmp_path / "real")
    elif before == "another folder":
        folder.mkdir()
    shown = setup.deletable(root)
    if before == "a link":
        folder.unlink()
    elif before == "another folder":
        folder.rename(tmp_path / "old")
    (tmp_path / "real").rename(folder)
    actions = setup.run_remove(root, keep_data=False, shown=shown)
    assert (folder / "db.sqlite").exists()
    assert [a for a in actions if a.startswith("kept .eyeball/,")]


@pytest.mark.parametrize("indent", [2, "\t"])
def test_remove_keeps_the_line_endings_of_windows(tmp_path, indent):
    for name, data in {
        ".mcp.json": {"mcpServers": {"eyeball": setup.MCP_SERVER, "other": {"command": "x"}}},
        ".claude/settings.json": {"a": 1, "hooks": {"SessionStart": [
            {"hooks": [{"type": "command", "command": setup.HOOK_COMMAND}]}]}},
    }.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        text = json.dumps(data, indent=indent) + "\n"
        (tmp_path / name).write_bytes(text.replace("\n", "\r\n").encode())
    setup.run_remove(tmp_path)
    for name, left in ((".mcp.json", {"mcpServers": {"other": {"command": "x"}}}),
                       (".claude/settings.json", {"a": 1})):
        text = json.dumps(left, indent=indent) + "\n"
        assert (tmp_path / name).read_bytes() == text.replace("\n", "\r\n").encode()


@pytest.mark.parametrize("keep_data", [True, False])
@pytest.mark.parametrize("changed", [True, False])
def test_remove_where_eyeball_is_a_file(tmp_path, keep_data, changed):
    """Nothing of ours can be in it, and there is no place for a changed skill."""
    setup.run_init(tmp_path)
    shutil.rmtree(tmp_path / ".eyeball")
    (tmp_path / ".eyeball").write_text("mine")
    skill = tmp_path / setup.SKILL
    if changed:
        skill.write_text("mine too")
    asked = setup.deletable(tmp_path)
    assert "not a folder" in asked.stays
    actions = setup.run_remove(tmp_path, keep_data, asked)
    assert (tmp_path / ".eyeball").read_text() == "mine"
    assert not (tmp_path / ".mcp.json").exists() and not (tmp_path / ".gitignore").exists()
    # Deleted only where the person was asked about it.
    assert skill.exists() == (changed and keep_data)
    assert any(a.startswith("kept .claude/skills") for a in actions) == (changed and keep_data)
