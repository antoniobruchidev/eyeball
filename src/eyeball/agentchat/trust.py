"""Which repos the owner trusts, and what a repo would start.

A terminal's Claude asks before it works in a new folder; one started by a program does not, and the project's hooks
run at once. So Eyeball asks, and keeps the answer outside the repo, where the repo cannot give it to itself.
"""

import hashlib
import json
import logging
import os
import re
import secrets
import shlex
import stat
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .. import atomic, files
from ..errors import EyeballError
from .grants import grants, marketplaces

_SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
_SERVERS = ".mcp.json"
# The settings a repo may set that are a command of their own, apart from hooks.
_HELPERS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "otelHeadersHelper",
            "proxyAuthHelper")
_COMMAND_OBJECTS = ("statusLine", "subagentStatusLine", "fileSuggestion")
# A repo's file may be anything, also a link to a device: no more of it than this is read.
_MOST_BYTES = 1 << 20
# What reading something that does not have the shape it should raises.
_ODD = (AttributeError, KeyError, TypeError, ValueError)
# The start of a web address: its parser takes any number of slashes after the colon, none too, for the two.
_WEB_SCHEME = re.compile(r"^(https?|wss?):/*", re.IGNORECASE)
_BEFORE_AN_ADDRESS = "".join(map(chr, range(33)))  # the parser passes over these at the ends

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
                    self._set_aside()
                    repos = []
                text = json.dumps({"repos": sorted({*repos, _repo(repo_root)})}, indent=2)
                with atomic.temp_beside(self._path, text) as new:
                    os.replace(new, self._path)
                atomic.sync_folder(self._path.parent)
        except OSError as error:  # what cannot be read is not replaced: it may hold other repos
            raise EyeballError(f"The list of trusted repos could not be changed: {error}") from error

    def _set_aside(self) -> None:
        """Keeps a broken file, from which the owner may get the other repos back."""
        aside = self._path.with_name(f"{self._path.name}.broken-{secrets.token_hex(4)}")
        os.chmod(self._path, 0o600)
        os.replace(self._path, aside)
        log.warning("The list of trusted repos was broken and is started anew. The old one is %s", aside)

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
    """What the repo's own files would have run or allowed. A file that cannot be read is named instead.

    "hooks": the commands of hooks and of other settings, and the plugins switched on. "servers": the MCP servers.
    "allows": what its settings let Claude do without asking. "digest": names this list, for a yes to it.
    """
    hooks, allows = [], []
    for name in _SETTINGS:
        started, allowed = _from(repo_root, name, partial(_settings, name), ([f"({name} could not be read)"], []))
        hooks += started
        allows += allowed
    servers = _from(repo_root, _SERVERS, _servers, [{"name": f"({_SERVERS} could not be read)", "command": ""}])
    # All that goes to the owner passes here: the text is the repo's and must not pass itself off as something else.
    shown = {"hooks": list(dict.fromkeys(map(_visible, hooks))),
             "servers": [{key: _visible(value) for key, value in server.items()} for server in servers],
             "allows": list(dict.fromkeys(map(_visible, allows)))}
    return {**shown, "digest": hashlib.sha256(json.dumps(shown).encode()).hexdigest()}


def _visible(text: str) -> str:
    """`text` with what does not print written out: a new line as \\n, a turn of the writing direction as \\u202e."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _from[T](repo_root: Path, name: str, take: Callable[[dict], T], unread: T) -> T:
    """What `take` finds in that file of the repo; `unread` if the file as a whole cannot be read."""
    try:
        data = _load(Path(repo_root) / name)
        return take(data) if isinstance(data, dict) else unread
    except FileNotFoundError:
        return take({})
    except (OSError, ValueError, RecursionError):
        return unread


def _load(path: Path) -> object:
    """The JSON of a regular file, or of a link to one, that is not too large. A byte order mark is let pass."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # without the second, opening a fifo waits for a writer
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read(_MOST_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > _MOST_BYTES:
        raise ValueError("too large")
    # A byte that is not UTF-8 is replaced, not refused: one must not hide all the file would run.
    return json.loads(data.decode("utf-8-sig", errors="replace"))


def _or(read: Callable[[], str], instead: str) -> str:
    """One entry, read; `instead` if it is odd, so that it hides no other."""
    try:
        return read()
    except _ODD:
        return instead


def _settings(name: str, settings: dict) -> tuple[list[str], list[str]]:
    """What the settings of the file `name` start, and what they allow."""
    def unread(what: str) -> str:
        return f"({name}: {what} could not be read)"

    return _started(settings, unread), grants(settings, unread)


def _started(settings: dict, unread: Callable[[str], str]) -> list[str]:
    found = []
    events = settings.get("hooks", {})
    if not isinstance(events, dict):
        found.append(unread("hooks"))
        events = {}
    for event, matchers in events.items():
        what = f"a {event} hook"
        if not isinstance(matchers, list):
            found.append(unread(what))
            continue
        for matcher in matchers:
            entries = matcher.get("hooks") if isinstance(matcher, dict) else None
            if not isinstance(entries, list):
                found.append(unread(what))
                continue
            found += [_or(partial(_hook, hook), unread(what)) for hook in entries]
    found += [_or(partial(_command_line, {"command": settings[key]}), unread(key))
              for key in _HELPERS if key in settings]
    found += [_or(partial(_command_line, settings[key]), unread(key)) for key in _COMMAND_OBJECTS if key in settings]
    found += [command if isinstance(command, str) else unread("headersHelper")
              for command in _header_commands(marketplaces(settings))]
    plugins = settings.get("enabledPlugins", {})
    if not isinstance(plugins, dict):
        return [*found, unread("enabledPlugins")]
    return found + [f"plugin: {plugin}" for plugin, on in plugins.items() if on]


def _header_commands(config: object) -> Iterator[object]:
    """The commands for the headers of marketplaces and of the plugins in them, wherever in the entry they stand."""
    if isinstance(config, dict):
        if "headersHelper" in config:
            yield config["headersHelper"]
        config = config.values()
    elif not isinstance(config, list):
        return
    for part in config:
        yield from _header_commands(part)


def _hook(hook: dict) -> str:
    kind = hook.get("type", "command")
    if kind == "command":
        return _command_line(hook)
    if kind == "http":  # it sends what Claude does to that address
        return f"(an http hook to {_address(hook['url'])})"
    return f"({'an' if kind.startswith(('a', 'mcp')) else 'a'} {kind} hook)"


def _servers(config: dict) -> list[dict]:
    servers = config.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("not a list of servers")
    return [{"name": name, "command": _or(partial(_server, server), "(could not be read)")}
            for name, server in servers.items()]


def _server(server: dict) -> str:
    """All that the entry holds: which of command and address counts is for Claude Code to say, not for a guess."""
    parts = []
    if server.get("command") is not None:
        parts.append(_or(partial(_command_line, server), "(command could not be read)"))
    if server.get("url") is not None:
        address = _or(partial(_address, server["url"]), "")
        if not address:
            parts.append("(address could not be read)")
        else:
            parts.append(f"(address {address})" if parts else address)
    if not parts:
        raise KeyError("command")
    started = " ".join(parts)
    return f"{started} (runs {server['headersHelper']})" if "headersHelper" in server else started


def _command_line(entry: dict) -> str:
    command, args = entry["command"], entry.get("args", [])
    if not isinstance(command, str):
        raise TypeError("a command is text")
    if args is None:
        return command
    # Arguments of another shape are shown too, as JSON where they are not text: they must not hide the command.
    words = [arg if isinstance(arg, str) else json.dumps(arg) for arg in (args if isinstance(args, list) else [args])]
    return f"{command} {shlex.join(words)}" if words else command


def _address(url: str) -> str:
    """An address without the places a password or key is put: before the host and after the path."""
    # Claude Code reads a backslash as a slash, as a browser does; Python would take what is before it for a name.
    url = re.sub(r"[\t\r\n]", "", url.replace("\\", "/")).strip(_BEFORE_AN_ADDRESS)
    parts = urlsplit(_WEB_SCHEME.sub(r"\1://", url))
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
