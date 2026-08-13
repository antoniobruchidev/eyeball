from __future__ import annotations

import json
from pathlib import Path

from .. import config, store

HOOK_COMMAND = "eyeball digest"
HOOK_TIMEOUT = 5


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def _install_state(root: Path, actions: list[str]) -> None:
    eyeball_dir = root / config.DIRNAME
    db = config.db_path(eyeball_dir)
    existed = db.exists()
    store.init_db(db)
    actions.append("kept existing database" if existed else "created .eyeball/db.sqlite")
    if not (eyeball_dir / "config.json").exists():
        config.save(eyeball_dir, {})
        actions.append("wrote .eyeball/config.json")


def _install_skill(root: Path, actions: list[str]) -> None:
    source = Path(__file__).parent / "SKILL.md"
    target = root / ".claude" / "skills" / "eyeball" / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text())
    actions.append("installed .claude/skills/eyeball/SKILL.md")


def _install_mcp(root: Path, actions: list[str]) -> None:
    path = root / ".mcp.json"
    data = _read_json(path)
    servers = data.setdefault("mcpServers", {})
    servers["eyeball"] = {"command": "uv", "args": ["run", "eyeball", "mcp"]}
    _write_json(path, data)
    actions.append("registered the eyeball MCP server in .mcp.json")


def _install_hook(root: Path, actions: list[str]) -> None:
    path = root / ".claude" / "settings.json"
    data = _read_json(path)
    hooks = data.setdefault("hooks", {})
    session_start = hooks.setdefault("SessionStart", [])

    already = any(
        HOOK_COMMAND in h.get("command", "")
        for entry in session_start
        for h in entry.get("hooks", [])
    )
    if already:
        actions.append("SessionStart hook already present")
        return

    session_start.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": HOOK_COMMAND,
                    "timeout": HOOK_TIMEOUT,
                }
            ]
        }
    )
    _write_json(path, data)
    actions.append("added the SessionStart digest hook")


def _install_gitignore(root: Path, actions: list[str]) -> None:
    path = root / ".gitignore"
    existing = path.read_text() if path.exists() else ""
    if ".eyeball/" in existing:
        return
    prefix = "" if existing.endswith("\n") or not existing else "\n"
    path.write_text(f"{existing}{prefix}.eyeball/\n")
    actions.append("gitignored .eyeball/")


def run_init(root: Path) -> list[str]:
    root = Path(root)
    actions: list[str] = []
    _install_state(root, actions)
    _install_skill(root, actions)
    _install_mcp(root, actions)
    _install_hook(root, actions)
    _install_gitignore(root, actions)
    return actions
