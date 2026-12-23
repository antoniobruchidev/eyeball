from __future__ import annotations

import json
from pathlib import Path

from .. import config, services as services_mod, store

HOOK_COMMAND = "eyeball digest"
HOOK_TIMEOUT = 5
REPLY_HOOK_COMMAND = "eyeball reply"
NOTIFY_HOOK_COMMAND = "eyeball notify"
HANDOFF_HOOK_COMMAND = "eyeball handoffs"
# Busy events run it synchronously so a finished result lands in Claude's context
# before its next step; Stop only reports idle, so it is async.
HANDOFF_BUSY_EVENTS = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure")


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


def _install_hook_entry(
    root: Path,
    actions: list[str],
    event: str,
    command: str,
    hook: dict,
    label: str,
    missing_note: str,
    matcher: str | None = None,
) -> None:
    path = root / ".claude" / "settings.json"
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(
            _skipped(
                ".claude/settings.json",
                exc,
                missing_note,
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

    entries = hooks.get(event)
    if not isinstance(entries, list):
        if event in hooks:
            actions.append(
                f"replaced a malformed '{event}' value in .claude/settings.json"
            )
        entries = []
    hooks[event] = entries

    already = any(
        isinstance(h.get("command"), str) and command in h["command"]
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("hooks"), list)
        for h in entry["hooks"]
        if isinstance(h, dict)
    )
    if already:
        actions.append(f"{event} hook already present")
        return

    entry: dict = {"hooks": [hook]}
    if matcher is not None:
        entry = {"matcher": matcher, **entry}
    entries.append(entry)
    _write_json(path, data)
    actions.append(f"added the {label}")


def _install_hook(root: Path, actions: list[str]) -> None:
    _install_hook_entry(
        root,
        actions,
        "SessionStart",
        HOOK_COMMAND,
        {"type": "command", "command": HOOK_COMMAND, "timeout": HOOK_TIMEOUT},
        "SessionStart digest hook",
        "the SessionStart digest hook is NOT installed, so new agent "
        "sessions will not be told what is outstanding.",
    )


def _install_reply_hook(root: Path, actions: list[str]) -> None:
    _install_hook_entry(
        root,
        actions,
        "Stop",
        REPLY_HOOK_COMMAND,
        # async: Claude never waits for it; `eyeball reply` always exits 0.
        {"type": "command", "command": REPLY_HOOK_COMMAND, "async": True},
        "Stop reply hook (the phone app reads Claude's replies aloud)",
        "the Stop reply hook is NOT installed, so the phone app cannot read "
        "Claude's replies aloud.",
    )


def _install_notify_hook(root: Path, actions: list[str]) -> None:
    _install_hook_entry(
        root,
        actions,
        "Notification",
        NOTIFY_HOOK_COMMAND,
        # async: Claude never waits for it; `eyeball notify` always exits 0.
        {"type": "command", "command": NOTIFY_HOOK_COMMAND, "async": True},
        "Notification hook (permission prompts reach the phone inbox)",
        "the Notification hook is NOT installed, so Claude's permission "
        "prompts will not reach the phone inbox.",
        matcher="permission_prompt",
    )


def _install_gitignore(root: Path, actions: list[str]) -> None:
    path = root / ".gitignore"
    existing = path.read_text() if path.exists() else ""
    if any(line.strip() == ".eyeball/" for line in existing.splitlines()):
        return
    prefix = "" if existing.endswith("\n") or not existing else "\n"
    path.write_text(f"{existing}{prefix}.eyeball/\n")
    actions.append("gitignored .eyeball/")


_FILETREE_OFFER = """\
Optional: one-line summaries for every file in the Files window.
The filetree plugin writes FILETREE.md; the bigger the repo, the more it helps.
  In Claude Code:  /plugin marketplace add nekocode/filetree-skill
                   /plugin install filetree@filetree
  Then:            /filetree:init"""


def filetree_offer(root: Path) -> str | None:
    if (Path(root) / "FILETREE.md").exists():
        return None
    return _FILETREE_OFFER


def _install_handoff_hooks(root: Path, actions: list[str]) -> None:
    for event in (*HANDOFF_BUSY_EVENTS, "Stop"):
        hook: dict = {"type": "command", "command": HANDOFF_HOOK_COMMAND}
        if event == "Stop":
            hook["async"] = True  # Claude never waits; `eyeball handoffs` always exits 0
        else:
            hook["timeout"] = HOOK_TIMEOUT
        _install_hook_entry(
            root,
            actions,
            event,
            HANDOFF_HOOK_COMMAND,
            hook,
            f"{event} handoffs hook (finished interactive commands reach Claude)",
            "the handoffs hook is NOT installed, so finished interactive "
            "commands will not be delivered to Claude as context.",
        )


def run_init(root: Path) -> list[str]:
    """Set up the repo at `root`, or complete it; what was done, to be shown."""
    root = Path(root)
    actions: list[str] = []
    _install_skill(root, actions)
    _install_mcp(root, actions)
    _install_hook(root, actions)
    _install_reply_hook(root, actions)
    _install_notify_hook(root, actions)
    _install_handoff_hooks(root, actions)
    _install_gitignore(root, actions)
    # Last, because .eyeball/ is what makes a repo count as set up: one where
    # a step above failed must not.
    state: list[str] = []
    _install_state(root, state)
    return state + actions
