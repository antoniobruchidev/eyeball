import json

import pytest

from eyeball import config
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


def test_a_failed_init_does_not_count_as_set_up(tmp_path):
    (tmp_path / ".claude").write_text("a file in the way")
    with pytest.raises(OSError):
        setup.run_init(tmp_path)
    assert not (tmp_path / ".eyeball").exists()
    (tmp_path / ".claude").unlink()
    actions = setup.run_init(tmp_path)
    assert actions[0] == "created .eyeball/db.sqlite"  # it tells them in the old order
    assert actions[-1] == "gitignored .eyeball/"
