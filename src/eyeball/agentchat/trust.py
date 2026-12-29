"""Which repos the owner trusts, and what a repo would start.

A terminal's Claude asks before it works in a new folder; one started by a program does not, and the project's hooks
run at once. So Eyeball asks, and keeps the answer outside the repo, where the repo cannot give it to itself.
"""

import json
import logging
import os
import shlex
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .. import atomic, files
from ..errors import EyeballError

_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
_SERVERS = ".mcp.json"
# The settings a repo may set that are a command of their own, apart from hooks.
_HELPERS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "otelHeadersHelper")
_COMMAND_OBJECTS = ("statusLine", "fileSuggestion")

log = logging.getLogger(__name__)


class Trust:
    def __init__(self, path: Path) -> None:
        self._path = path

    def has(self, repo_root: Path) -> bool:
        try:
            return _repo(repo_root) in self._read()
        except (OSError, ValueError):
            return False

    def add(self, repo_root: Path) -> None:
        try:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with atomic.file_lock(self._path):
                try:
                    repos = self._read()
                except ValueError:
                    log.warning("The list of trusted repos was broken and is started anew: %s", self._path)
                    repos = []
                text = json.dumps({"repos": sorted({*repos, _repo(repo_root)})}, indent=2)
                with atomic.temp_beside(self._path, text) as new:
                    os.replace(new, self._path)
                atomic.sync_folder(self._path.parent)
        except OSError as error:  # what cannot be read is not replaced: it may hold other repos
            raise EyeballError(f"The list of trusted repos could not be changed: {error}") from error

    def _read(self) -> list[str]:
        """Raises OSError if the file cannot be read, ValueError if it does not hold the list."""
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        repos = data.get("repos") if isinstance(data, dict) else None
        if not isinstance(repos, list) or not all(isinstance(repo, str) for repo in repos):
            raise ValueError("not a list of repos")
        return repos


def _repo(repo_root: Path) -> str:
    """The path trust is kept under. For a linked worktree it is the main checkout's: git lists that one first."""
    root = Path(repo_root).resolve()
    checkouts = files.checkouts(root)
    return str(checkouts[0] if root in checkouts[1:] else root)


def what_starts(repo_root: Path) -> dict:
    """What the repo's own files would have run. A file that cannot be read is named instead.

    "hooks": the commands of hooks and of other settings, and the plugins switched on. "servers": the MCP servers.
    """
    hooks, servers = [], []
    for name in _SETTINGS:
        hooks += _from(repo_root, name, _settings, f"({name} could not be read)")
    servers += _from(repo_root, _SERVERS, _servers, {"name": f"({_SERVERS} could not be read)", "command": ""})
    return {"hooks": list(dict.fromkeys(hooks)), "servers": servers}


def _from(repo_root: Path, name: str, take: Callable[[dict], list], unread: str | dict) -> list:
    try:
        return take(json.loads((Path(repo_root) / name).read_text(encoding="utf-8")))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError, TypeError, KeyError):  # the last three: not the shape it should be
        return [unread]


def _settings(settings: dict) -> list[str]:
    hooks = [_hook(hook)
             for matchers in settings.get("hooks", {}).values()
             for matcher in matchers
             for hook in matcher["hooks"]]
    helpers = [_command_line({"command": settings[key]}) for key in _HELPERS if key in settings]
    helpers += [_command_line(settings[key]) for key in _COMMAND_OBJECTS if key in settings]
    plugins = [f"plugin: {name}" for name, on in settings.get("enabledPlugins", {}).items() if on]
    return hooks + helpers + plugins


def _hook(hook: dict) -> str:
    if hook.get("type", "command") != "command":
        return f"(a {hook['type']} hook)"
    return _command_line(hook)


def _servers(config: dict) -> list[dict]:
    return [{"name": name, "command": _server(server)} for name, server in config.get("mcpServers", {}).items()]


def _server(server: dict) -> str:
    started = _address(server["url"]) if "url" in server else _command_line(server)
    return f"{started} (runs {server['headersHelper']})" if "headersHelper" in server else started


def _command_line(entry: dict) -> str:
    command, args = entry["command"], entry.get("args")
    if not isinstance(command, str):
        raise TypeError("a command is text")
    return f"{command} {shlex.join(args)}" if args else command


def _address(url: str) -> str:
    """A server's address without the places a password or key is put: before the host and after the path."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
