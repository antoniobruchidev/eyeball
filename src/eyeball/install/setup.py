from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .. import config, gitctx, services as services_mod, store
from ..atomic import replace_text

HOOK_COMMAND = "eyeball digest"
HOOK_TIMEOUT = 5
REPLY_HOOK_COMMAND = "eyeball reply"
NOTIFY_HOOK_COMMAND = "eyeball notify"
HANDOFF_HOOK_COMMAND = "eyeball handoffs"
# Busy events run it synchronously so a finished result lands in Claude's context
# before its next step; Stop only reports idle, so it is async.
HANDOFF_BUSY_EVENTS = ("UserPromptSubmit", "PostToolUse", "PostToolUseFailure")
ASK_HOOK_COMMAND = "eyeball ask"
ASK_HOOK_TIMEOUT = 600  # it waits for the owner; `ask_hook.LIMIT` ends it before that
CHAT_HOOK_COMMAND = "eyeball chat"
# Not `Interrupt`: Claude Code before 2.1.335 opens each session with a warning
# about a hook event that it does not know.
CHAT_HOOK_EVENTS = (
    "SessionStart", "UserPromptSubmit", "MessageDisplay", "Stop", "StopFailure", "SessionEnd",
)
# What says that this Claude asks here, and that a helper with its questions ended.
ASK_REPORT_EVENTS = ("SessionStart", "SubagentStop")
# Installed for a while, for these events. `eyeball init` leaves it where it is.
_OLD_HOOK_COMMAND = "eyeball command-done"
_OLD_HOOK_EVENTS = ("PostToolUse", "PostToolUseFailure")


# What `eyeball init` writes in .mcp.json, and what it wrote at first.
MCP_SERVER = {"command": "eyeball", "args": ["mcp"]}
_MCP_SERVERS = (MCP_SERVER, {"command": "uv", "args": ["run", "eyeball", "mcp"]})
_IGNORED = f"{config.DIRNAME}/"
SKILL = Path(".claude", "skills", "eyeball", "SKILL.md")
SETTINGS = Path(".claude", "settings.json")
_SETTINGS_MAX = 1_000_000  # bytes; a person's settings are a few thousand
_PRESENT = " hook already present"
_KEPT_SKILL = "SKILL.md.kept"
NOT_A_FOLDER = "it is not a folder, so Eyeball did not make it"
_MOUNTINFO = Path("/proc/self/mountinfo")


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
    return _parsed(path.read_text)


def _read_settings(path: Path) -> dict:
    """`_read_json` for the manager, which looks every few seconds at files it
    does not control: only an ordinary file of a sensible size is read, so a
    pipe cannot hold it up and a huge one is not taken in."""
    return _parsed(lambda: _ordinary_text(path))


def _ordinary_text(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # a pipe: no wait for a writer
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Unreadable("it is not an ordinary file")
        with open(fd, "rb", closefd=False) as file:
            raw = file.read(_SETTINGS_MAX + 1)
    finally:
        os.close(fd)
    if len(raw) > _SETTINGS_MAX:
        raise Unreadable("it is larger than 1 MB")
    return raw.decode()


def _parsed(read: Callable[[], str]) -> dict:
    try:
        data = json.loads(read())
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except json.JSONDecodeError as exc:
        raise Unreadable(f"it is not valid JSON ({exc.msg}, line {exc.lineno})") from exc
    except UnicodeDecodeError as exc:
        raise Unreadable("it is not UTF-8 text") from exc
    except ValueError as exc:  # such as a number thousands of digits long
        raise Unreadable("it holds a value that cannot be read") from exc
    except RecursionError as exc:
        raise Unreadable("it is nested too deeply to be read") from exc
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
    config.uninstalled_path(eyeball_dir).unlink(missing_ok=True)


def _skill_source() -> Path:
    return Path(__file__).parent / "SKILL.md"


def _install_skill(root: Path, actions: list[str]) -> None:
    target = root / SKILL
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_skill_source().read_text())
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
    desired = MCP_SERVER
    if servers.get("eyeball") == desired:
        actions.append("eyeball MCP server already registered in .mcp.json")
        return

    servers["eyeball"] = desired
    _write_json(path, data)
    actions.append("registered the eyeball MCP server in .mcp.json")


@dataclass(frozen=True)
class _Hook:
    """One hook `eyeball init` puts in .claude/settings.json, and what to say
    about it."""

    event: str
    command: str
    hook: dict
    label: str
    missing_note: str
    matcher: str | None = None


def _wanted_hooks() -> list[_Hook]:
    """Every hook of today, in the order they are added: what is installed and
    what a repo is checked against."""
    wanted = [
        _Hook(
            "SessionStart",
            HOOK_COMMAND,
            {"type": "command", "command": HOOK_COMMAND, "timeout": HOOK_TIMEOUT},
            "SessionStart digest hook",
            "the SessionStart digest hook is NOT installed, so new agent "
            "sessions will not be told what is outstanding.",
        ),
        _Hook(
            "Stop",
            REPLY_HOOK_COMMAND,
            # async: Claude never waits for it; `eyeball reply` always exits 0.
            {"type": "command", "command": REPLY_HOOK_COMMAND, "async": True},
            "Stop reply hook (the phone app reads Claude's replies aloud)",
            "the Stop reply hook is NOT installed, so the phone app cannot read "
            "Claude's replies aloud.",
        ),
        _Hook(
            "Notification",
            NOTIFY_HOOK_COMMAND,
            # async: Claude never waits for it; `eyeball notify` always exits 0.
            {"type": "command", "command": NOTIFY_HOOK_COMMAND, "async": True},
            "Notification hook (permission prompts reach the phone inbox)",
            "the Notification hook is NOT installed, so Claude's permission "
            "prompts will not reach the phone inbox.",
            matcher="permission_prompt",
        ),
    ]
    for event in (*HANDOFF_BUSY_EVENTS, "Stop"):
        hook: dict = {"type": "command", "command": HANDOFF_HOOK_COMMAND}
        if event == "Stop":
            hook["async"] = True  # Claude never waits; `eyeball handoffs` always exits 0
        else:
            hook["timeout"] = HOOK_TIMEOUT
        wanted.append(_Hook(
            event,
            HANDOFF_HOOK_COMMAND,
            hook,
            f"{event} handoffs hook (finished interactive commands reach Claude)",
            "the handoffs hook is NOT installed, so finished interactive "
            "commands will not be delivered to Claude as context.",
        ))
    for event in CHAT_HOOK_EVENTS:
        wanted.append(_Hook(
            event,
            CHAT_HOOK_COMMAND,
            # async: Claude never waits for it; `eyeball chat` always exits 0.
            {"type": "command", "command": CHAT_HOOK_COMMAND, "async": True},
            f"{event} chat hook (the phone app shows the chat with Claude)",
            "the chat hooks are NOT installed, so the phone app cannot show "
            "the chat with Claude.",
        ))
    for event in ("PermissionRequest", *ASK_REPORT_EVENTS):
        hook = {"type": "command", "command": ASK_HOOK_COMMAND}
        if event == "PermissionRequest":
            # Claude's question stays usable in the terminal while it waits.
            hook["timeout"] = ASK_HOOK_TIMEOUT
        else:
            hook["async"] = True
        wanted.append(_Hook(
            event,
            ASK_HOOK_COMMAND,
            hook,
            f"{event} question hook (Claude's permission questions reach the phone)",
            "the question hooks are NOT installed, so you cannot answer Claude's "
            "permission questions or type to Claude from the phone.",
        ))
    return wanted


def _has_hook(entries: object, command: str) -> bool:
    """Whether one of an event's `entries` runs `command`."""
    return isinstance(entries, list) and any(
        isinstance(h.get("command"), str) and command in h["command"]
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("hooks"), list)
        for h in entry["hooks"]
        if isinstance(h, dict)
    )


def _install_hook_entry(root: Path, actions: list[str], wanted: _Hook) -> None:
    event = wanted.event
    path = root / SETTINGS
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(
            _skipped(
                ".claude/settings.json",
                exc,
                wanted.missing_note,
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

    if _has_hook(entries, wanted.command):
        actions.append(f"{event}{_PRESENT}")
        return

    entry: dict = {"hooks": [wanted.hook]}
    if wanted.matcher is not None:
        entry = {"matcher": wanted.matcher, **entry}
    entries.append(entry)
    _write_json(path, data)
    actions.append(f"added the {wanted.label}")


def _install_hooks(root: Path, actions: list[str]) -> None:
    for wanted in _wanted_hooks():
        _install_hook_entry(root, actions, wanted)


def run_hooks(root: Path) -> list[str]:
    """Only the hooks of `run_init`, for a repo set up earlier; what was added.
    Unreadable, and nothing written, if the settings cannot be taken."""
    root = Path(root)
    _read_settings(root / SETTINGS)
    actions: list[str] = []
    _install_hooks(root, actions)
    return [action for action in actions if not action.endswith(_PRESENT)]


def has_every_hook(root: Path) -> bool:
    """Whether the repo's settings have all the hooks of today."""
    try:
        hooks = _read_settings(Path(root) / SETTINGS)["hooks"]
        return all(_has_hook(hooks[w.event], w.command) for w in _wanted_hooks())
    except (Unreadable, LookupError, TypeError):
        return False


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


def run_init(root: Path) -> list[str]:
    """Set up the repo at `root`, or complete it; what was done, to be shown."""
    root = Path(root)
    actions: list[str] = []
    _install_skill(root, actions)
    _install_mcp(root, actions)
    _install_hooks(root, actions)
    _install_gitignore(root, actions)
    # Last, because .eyeball/ is what makes a repo count as set up: one where
    # a step above failed must not.
    state: list[str] = []
    _install_state(root, state)
    return state + actions


# -- taking it out again -----------------------------------------------------


class NotAProject(Exception):
    """Why nothing in a folder may be touched."""


def project_root(path: str | Path) -> Path:
    """The folder `path` leads to. FileNotFoundError if there is none, and
    NotAProject for one that no project is: a list can be damaged, and what is
    removed from a project must never be removed from somebody's home."""
    path = Path(path)
    if not path.is_absolute():
        raise NotAProject("it is not a full path")
    try:
        root = path.resolve(strict=True)
    except (ValueError, RuntimeError) as exc:
        raise NotAProject("it is not a usable path") from exc
    if not root.is_dir():
        raise NotAProject("it is not a folder")
    homes = [Path.home()]
    try:
        homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir))
    except KeyError:
        pass
    if any(home.resolve().is_relative_to(root) for home in homes):
        raise NotAProject("it is your home folder, or a folder that your home folder is in")
    return root


def identity(path: Path) -> tuple[int, int, int] | None:
    """Which file, folder or link is at `path`, to notice another one in its
    place; None if there is none."""
    try:
        found = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    return stat.S_IFMT(found.st_mode), found.st_dev, found.st_ino


@dataclass(frozen=True)
class Deletable:
    """What goes with the data of a project, as it was when the person was asked.
    Nothing else is deleted: they can't have agreed to it."""

    folder: tuple[int, int, int] | None = None  # the identity of .eyeball
    stays: str = ""  # why .eyeball is not deleted, whatever the answer
    kept: dict[str, str] = field(default_factory=dict)  # copies of skills -> their hash
    skill: str = ""  # hash of the installed one, if it is not as this version has it

    @property
    def is_link(self) -> bool:
        return self.folder is not None and stat.S_ISLNK(self.folder[0])


def deletable(root: Path) -> Deletable:
    folder, which, stays, kept = root / config.DIRNAME, None, "", {}
    try:
        which = identity(folder)
        if which is not None and stat.S_ISDIR(which[0]):
            kept, stays = _kept_skills(folder), _why_not_emptied(folder)
        elif which is not None and not stat.S_ISLNK(which[0]):
            stays = NOT_A_FOLDER
    except OSError as exc:
        stays = f"it cannot be looked at: {exc.strerror or exc}"
    try:
        skill = _changed_skill(root / SKILL)
    except OSError:
        skill = ""  # what nobody could look at is not deleted
    return Deletable(which, stays, kept, skill)


def _hash(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _changed_skill(file: Path) -> str:
    """Its hash, or "" if it is as this version installs it, or no file."""
    if not file.is_file():
        return ""
    found = _hash(file)
    return "" if found == _hash(_skill_source()) else found


def _kept_skills(folder: Path) -> dict[str, str]:
    return {entry.name: _hash(folder / entry.name) for entry in sorted(
                os.scandir(folder), key=lambda entry: entry.name)
            if entry.name.startswith(_KEPT_SKILL) and entry.is_file(follow_symlinks=False)}


def mounts_in(folder: Path, mountinfo: str | None = None) -> list[str]:
    """Where disks and other folders are mounted at or below `folder`, a path
    without links. Only the system's own list has them all: a folder that is
    mounted from the same disk looks like any other."""
    if mountinfo is None:
        mountinfo = _MOUNTINFO.read_text(errors="surrogateescape")
    points = [re.sub(r"\\([0-7]{3})", lambda found: chr(int(found[1], 8)), line.split(" ")[4])
              for line in mountinfo.splitlines() if line.count(" ") > 4]
    return sorted({point for point in points if Path(point).is_relative_to(folder)})


def _why_not_emptied(folder: Path) -> str:
    """Deleting would go on inside what is mounted there, on another disk."""
    mounts = mounts_in(folder.resolve())
    return f"another disk or folder is mounted there: {', '.join(mounts)}" if mounts else ""


def run_remove(
    root: Path, keep_data: bool = True, shown: Deletable | None = None
) -> list[str]:
    """Undo `run_init`: take out what it wrote and nothing else. What was done,
    to be shown. Safe to repeat, also after one that was cut short.

    With `keep_data`, .eyeball/ stays, and with it the line that keeps it out of
    git. `run_init` then finds the history again. Without it, what is not as
    `shown` stays; None stands for all that is there now."""
    root = project_root(root)
    actions: list[str] = []
    if keep_data:
        shown = None
    elif shown is None:
        shown = deletable(root)
    eyeball_dir = root / config.DIRNAME
    if eyeball_dir.is_dir() and not eyeball_dir.is_symlink():  # that may be shared
        # First: one that is half taken out must not count as set up.
        config.uninstalled_path(eyeball_dir).touch()
    _remove_mcp(root, actions)
    _remove_hooks(root, actions)
    _remove_skill(root, actions, shown)
    if shown is not None:
        _remove_state(root, actions, shown)
    _remove_gitignore(root, actions)
    marker = config.uninstalled_path(eyeball_dir)
    if (not eyeball_dir.is_symlink() and marker.exists()
            and gitctx.tracks(root, config.DIRNAME)):
        actions.append(f"{config.DIRNAME}/ is in git here. Do not commit the new file "
                       f"{config.DIRNAME}/{marker.name}: with it, Eyeball counts as not set up "
                       "for others too")
    return actions


def unreadable(root: Path) -> list[tuple[str, str]]:
    """The files that `run_remove` would have to leave as they are, and why."""
    found = []
    for label in (".mcp.json", ".claude/settings.json"):
        try:
            _read_json(root / label)
        except Unreadable as exc:
            found.append((label, str(exc)))
    return found


def _left_alone(label: str, exc: Unreadable, still_there: str) -> str:
    return (f"SKIPPED {label}: {exc}. Left it untouched, so {still_there} may still be in it. "
            "Remove that by hand.")


def _without_links(path: Path) -> bool:
    """Whether `path` is really in its project: what a link on the way leads to
    belongs to others too."""
    return path.parent.resolve() == path.parent


_AND_THE_FILE = ", and the file, as nothing else was in it"


def _put_back(path: Path, data: dict) -> str:
    """Write what is left, the way the file was written, or delete one that held
    nothing else. What to add when telling of it."""
    if not data and not path.is_symlink() and _without_links(path):
        path.unlink()
        return _AND_THE_FILE
    before = path.read_bytes().decode()  # read_text() would hide the line endings
    indented = re.match(r"\s*\{\s*\n([ \t]+)", before)
    indent = indented[1] if indented else 2 if "\n" in before.strip() else None
    text = json.dumps(data, indent=indent, ensure_ascii=False)
    try:
        text.encode()
    except UnicodeEncodeError:  # half a character can only be written as an escape
        text = json.dumps(data, indent=indent)
    text += "\n" * before.endswith("\n")
    replace_text(path, text.replace("\n", "\r\n") if "\r\n" in before else text)
    return ""


def _remove_mcp(root: Path, actions: list[str]) -> None:
    path = root / ".mcp.json"
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(_left_alone(".mcp.json", exc, "the eyeball MCP server"))
        return
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or "eyeball" not in servers:
        return
    if servers["eyeball"] not in _MCP_SERVERS:
        actions.append("kept 'eyeball' in .mcp.json, which is not as `eyeball init` wrote it; "
                       "if it needs Eyeball, remove it by hand")
        return
    del servers["eyeball"]
    if not servers:
        del data["mcpServers"]
    file = _put_back(path, data)
    actions.append(f"removed the eyeball MCP server from .mcp.json{file}")


def _is_our_hook(event: str, hook: object) -> bool:
    commands = {
        "SessionStart": (HOOK_COMMAND,), "Notification": (NOTIFY_HOOK_COMMAND,),
        "Stop": (REPLY_HOOK_COMMAND, HANDOFF_HOOK_COMMAND),
        **{busy: (HANDOFF_HOOK_COMMAND,) for busy in HANDOFF_BUSY_EVENTS},
    }.get(event, ())
    if event in CHAT_HOOK_EVENTS:
        commands += (CHAT_HOOK_COMMAND,)
    if event in ("PermissionRequest", *ASK_REPORT_EVENTS):
        commands += (ASK_HOOK_COMMAND,)
    if event in _OLD_HOOK_EVENTS:
        commands += (_OLD_HOOK_COMMAND,)
    return isinstance(hook, dict) and hook.get("command") in commands


def _remove_hooks(root: Path, actions: list[str]) -> None:
    label = ".claude/settings.json"
    path = root / label
    try:
        data = _read_json(path)
    except Unreadable as exc:
        actions.append(_left_alone(label, exc, "Eyeball's hooks"))
        return
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return
    removed, kept = 0, []
    for event, entries in list(hooks.items()):
        if not isinstance(entries, list):
            continue
        left = []
        for entry in entries:
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if not isinstance(inner, list):
                left.append(entry)
                continue
            theirs = [hook for hook in inner if not _is_our_hook(event, hook)]
            kept += [(event, hook["command"]) for hook in theirs if _mentions_eyeball(hook)]
            if len(theirs) == len(inner):
                left.append(entry)
                continue
            removed += len(inner) - len(theirs)
            if theirs:
                left.append({**entry, "hooks": theirs})
        if left != entries:
            hooks[event] = left
            if not left:
                del hooks[event]
    if removed:
        if not hooks:
            del data["hooks"]
        file = _put_back(path, data)
        actions.append(f"removed Eyeball's hooks from {label}{file}")
    for event, command in kept:
        actions.append(f"kept a {event} hook in {label} that mentions eyeball. If it needs "
                       f"Eyeball, remove it by hand: {command}")


def _mentions_eyeball(hook: object) -> bool:
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and re.search(r"\beyeball\b", command) is not None


def _remove_skill(root: Path, actions: list[str], shown: Deletable | None) -> None:
    target = root / SKILL
    label, folder = str(SKILL), target.parent
    identity(target)  # raises where it cannot be known whether there is one
    if not _without_links(folder):
        if target.is_file():
            actions.append(f"kept {label}, because a folder on the way to it is a link to "
                           f"another place: {folder.parent.resolve()}")
        return
    if folder.is_symlink():
        leads_to = os.readlink(folder)
        folder.unlink()
        actions.append(f"removed the link {SKILL.parent}; what is in {leads_to} stays")
    elif target.is_symlink():
        target.unlink()
        actions.append(f"removed the link {label}")
    elif target.is_file():
        changed = _changed_skill(target)
        if changed and shown is not None and changed != shown.skill and shown.is_link:
            # That folder is somebody else's too, and its link goes.
            actions.append(f"kept {label}, which was changed after you were asked")
            return
        keep = changed and (shown is None or changed != shown.skill)
        state = root / config.DIRNAME
        if keep and os.path.lexists(state) and not state.is_dir():
            actions.append(f"kept {label}, which differs from this version's, because "
                           f"{config.DIRNAME} is not a folder that it could be moved to")
            return
        if keep:
            kept = _keep_a_copy(target, root / config.DIRNAME)
            target.unlink()
            actions.append(f"moved {label}, which differs from this version's, to "
                           f"{config.DIRNAME}/{kept}")
        else:
            target.unlink()
            actions.append(f"removed {label}")
    for empty in (folder, folder.parent, folder.parent.parent):
        try:
            empty.rmdir()  # never one that holds something, nor a link
        except FileNotFoundError:
            continue
        except OSError:
            break


def _keep_a_copy(file: Path, folder: Path) -> str:
    """Copy it under a name that is free; the name. One that was made before a
    run was cut short counts."""
    data = file.read_bytes()
    folder.mkdir(exist_ok=True)
    number = 1
    while True:
        name = _KEPT_SKILL if number == 1 else f"{_KEPT_SKILL}-{number}"
        number += 1
        copy = folder / name
        try:
            with copy.open("xb") as out:
                try:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                except BaseException:
                    copy.unlink()
                    raise
            return name
        except FileExistsError:
            if copy.is_file() and copy.read_bytes() == data:
                return name


def _remove_state(root: Path, actions: list[str], shown: Deletable) -> None:
    folder = root / config.DIRNAME
    now = identity(folder)
    if now is None:
        return
    stays = shown.stays
    if not stays and now != shown.folder:
        stays = "what is in it was not there when you were asked"
    if not stays and not shown.is_link:
        stays = _why_not_emptied(folder)
    if stays:
        actions.append(f"kept {config.DIRNAME}/, because {stays}")
        return
    if shown.is_link:
        leads_to = os.readlink(folder)
        folder.unlink()
        actions.append(f"removed the link {config.DIRNAME}; what is in {leads_to} stays")
        return
    new = [name for name, found in _kept_skills(folder).items() if shown.kept.get(name) != found]
    if not new:
        shutil.rmtree(folder)  # it follows no link inside either
        actions.append(f"deleted {config.DIRNAME}/ with its checks and history")
        return
    for entry in list(os.scandir(folder)):
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        elif entry.name not in new:
            os.unlink(entry.path)
    actions.append(f"deleted the checks and history in {config.DIRNAME}/")
    actions += [f"kept {config.DIRNAME}/{name}, a skill that was not there, or not the same, "
                "when you were asked" for name in new]


def _has_history(root: Path) -> bool:
    folder = root / config.DIRNAME
    return folder.is_symlink() or folder.is_dir()


def _skill_moves(root: Path) -> bool:
    """Whether `_remove_skill` keeps a copy in .eyeball/. It takes only the link
    of a linked skill, or leaves that alone."""
    target = root / SKILL
    linked = (target.is_symlink() or target.parent.is_symlink()
              or not _without_links(target.parent))
    return not linked and bool(_changed_skill(target))


def ignored_goes(root: Path) -> bool:
    """Whether `run_remove` takes the line out of .gitignore also where the data
    is kept: there is none, and no changed skill that would be moved there."""
    try:
        lines = (root / ".gitignore").read_bytes().decode("utf-8").split("\n")
        return (_IGNORED in map(str.strip, lines) and not _has_history(root)
                and (os.path.lexists(root / config.DIRNAME) or not _skill_moves(root)))
    except (OSError, UnicodeDecodeError):
        return False


def _remove_gitignore(root: Path, actions: list[str]) -> None:
    path = root / ".gitignore"
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return
    except UnicodeDecodeError:
        actions.append(_left_alone(
            ".gitignore", Unreadable("it is not UTF-8 text"), f"the line {_IGNORED}"))
        return
    lines = re.findall(r"[^\n]*\n|[^\n]+", text)
    left = [line for line in lines if line.strip() != _IGNORED]
    if left == lines:
        return
    if _has_history(root):
        actions.append(f"kept {_IGNORED} in .gitignore, so that the history stays out of git")
        return
    file = ""
    if left or path.is_symlink():
        replace_text(path, "".join(left))
    else:
        path.unlink()
        file = _AND_THE_FILE
    actions.append(f"removed {_IGNORED} from .gitignore{file}")
