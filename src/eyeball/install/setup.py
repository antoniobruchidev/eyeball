from __future__ import annotations

import json
from pathlib import Path

from .. import config, services as services_mod, store

HOOK_COMMAND = "eyeball digest"
HOOK_TIMEOUT = 5


class Unreadable(Exception):
    """The file is there but we could not read it, so we must not rewrite it."""


def _read_json(path: Path) -> dict:
    """Existing JSON object, or `{}` if the file is absent.

    "Absent" and "unreadable" are different answers and must not collapse
    into the same one. Every caller merges into what it gets back and
    writes the whole file, so returning `{}` for a file we failed to parse
    would replace the user's settings — every permission, env var and hook
    — with ours, exactly when they can least afford it. A trailing comma is
    enough to trigger it. Unreadable raises; the caller skips its step.
    """
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise Unreadable(f"it is not valid JSON ({exc.msg}, line {exc.lineno})") from exc
    except OSError as exc:
        raise Unreadable(f"it could not be read ({exc.strerror or exc})") from exc
    return data if isinstance(data, dict) else {}


def _skipped(path_label: str, exc: Unreadable, consequence: str) -> str:
    return (
        f"SKIPPED {path_label}: {exc}. Left it untouched — {consequence} "
        f"Fix or move the file, then re-run `eyeball init`."
    )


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
    services_file = services_mod.path(eyeball_dir)
    if not services_file.exists():
        services_file.write_text(json.dumps({"services": []}, indent=2) + "\n")
        actions.append("wrote .eyeball/services.json")


def _install_skill(root: Path, actions: list[str]) -> None:
    source = Path(__file__).parent / "SKILL.md"
    target = root / ".claude" / "skills" / "eyeball" / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text())
    actions.append("installed .claude/skills/eyeball/SKILL.md")


def _install_mcp(root: Path, actions: list[str]) -> None:
    path = root / ".mcp.json"
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(
            _skipped(".mcp.json", exc, "the eyeball MCP server is NOT registered.")
        )
        return

    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        if "mcpServers" in data:
            actions.append(
                "replaced a malformed 'mcpServers' value in .mcp.json"
            )
        servers = {}
    data["mcpServers"] = servers

    # `uv run eyeball mcp` would only resolve if the *tracked* repo depended on
    # eyeball, which it does not and should not — most of them are not even
    # Python projects. eyeball is installed once per machine with
    # `uv tool install`, so the command agents run is the bare executable.
    desired = {"command": "eyeball", "args": ["mcp"]}
    if servers.get("eyeball") == desired:
        actions.append("eyeball MCP server already registered in .mcp.json")
        return

    servers["eyeball"] = desired
    _write_json(path, data)
    actions.append("registered the eyeball MCP server in .mcp.json")


def _install_hook(root: Path, actions: list[str]) -> None:
    path = root / ".claude" / "settings.json"
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(
            _skipped(
                ".claude/settings.json",
                exc,
                "the SessionStart digest hook is NOT installed, so new agent "
                "sessions will not be told what is outstanding.",
            )
        )
        return

    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        if "hooks" in data:
            actions.append(
                "replaced a malformed 'hooks' value in .claude/settings.json"
            )
        hooks = {}
    data["hooks"] = hooks

    session_start = hooks.get("SessionStart")
    if not isinstance(session_start, list):
        if "SessionStart" in hooks:
            actions.append(
                "replaced a malformed 'SessionStart' value in .claude/settings.json"
            )
        session_start = []
    hooks["SessionStart"] = session_start

    already = any(
        HOOK_COMMAND in h.get("command", "")
        for entry in session_start
        if isinstance(entry, dict)
        for h in entry.get("hooks", [])
        if isinstance(h, dict)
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
    if any(line.strip() == ".eyeball/" for line in existing.splitlines()):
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
