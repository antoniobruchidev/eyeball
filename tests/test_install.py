import json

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
    assert mcp["mcpServers"]["eyeball"]["args"] == ["run", "eyeball", "mcp"]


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
