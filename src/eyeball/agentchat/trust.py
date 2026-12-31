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
from .brought import Brought, brought
from .grants import agent_mode, changes, grants, marketplaces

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

# A hook's event that a note may name: anything else could pass for words of Eyeball's.
_EVENT = re.compile(r"[A-Za-z]{1,40}")
_BARE_NAME = re.compile(r"[A-Za-z0-9_-]+")

log = logging.getLogger(__name__)


class TooLarge(ValueError):
    pass


class _Unread(str):
    """Eyeball's own line, not the repo's: that something could not be read. A repo's line may read just the same."""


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
    """The path trust is kept under."""
    return str(files.main_checkout(repo_root))


def what_starts(repo_root: Path) -> dict:
    """What the repo's own files would have run or allowed. A file that cannot be read is named instead.

    "hooks": the commands of hooks and of other settings, and the plugins switched on. "servers": the MCP servers,
    an entry for each command and address of one.
    "allows": what its settings let Claude do without asking. "changes": what they change otherwise. "brings": its
    skills, commands, agents and workflows, first those whose header allows or starts something, which "does" says. "missed": what
    was not looked at for them. "notes": what Eyeball itself says of the list: here, what could not be read.
    "digest": names this list, for a yes to it.
    """
    hooks, allows, changed = [], [], []
    for name in _SETTINGS:
        started, allowed, others = _from(
            repo_root, name, partial(_settings, name), ([_Unread(f"({name} could not be read)")], [], []))
        hooks += started
        allows += allowed
        changed += others
    servers = _from(repo_root, _SERVERS, _servers, None)
    notes = [line for line in (*hooks, *allows, *changed) if isinstance(line, _Unread)]
    if servers is None:
        notes.append(_Unread(f"({_SERVERS} could not be read)"))
    hooks, allows, changed = ([line for line in lines if not isinstance(line, _Unread)]
                              for lines in (hooks, allows, changed))
    brings, missed = _brings(repo_root)
    return as_shown(hooks, servers or [], allows, changed, brings, missed, notes=notes)


def as_shown(hooks: list[str], servers: list[dict], allows: list[str], changed: list[str], brings: list[dict],
             missed: list[str], rest: str = "", notes: list[str] | None = None) -> dict:
    """The list as the owner gets it, with its digest. `rest` stands in the digest for what is not shown."""
    # All that goes to the owner passes here: the text is the repo's and must not pass itself off as something else.
    shown = {"notes": list(dict.fromkeys(map(visible, notes or []))),
             "hooks": list(dict.fromkeys(map(visible, hooks))),
             "servers": [{key: visible(value) for key, value in server.items()} for server in servers],
             "allows": list(dict.fromkeys(map(visible, allows))),
             "changes": list(dict.fromkeys(map(visible, changed))),
             "brings": [{key: visible(value) if isinstance(value, str) else [*map(visible, value)]
                         for key, value in each.items()} for each in brings],
             "missed": list(map(visible, missed))}
    return {**shown, "digest": hashlib.sha256((json.dumps(shown) + rest).encode()).hexdigest()}


def visible(text: str) -> str:
    """`text` with what does not print written out: a new line as \\n, a turn of the writing direction as \\u202e."""
    if text.isprintable():
        return text
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _from[T](repo_root: Path, name: str, take: Callable[[dict], T], unread: T) -> T:
    """What `take` finds in that file of the repo; `unread` if the file as a whole cannot be read."""
    try:
        data = json.loads(read_text(Path(repo_root) / name))
        return take(data) if isinstance(data, dict) else unread
    except FileNotFoundError:
        return take({})
    except (OSError, ValueError, RecursionError):
        return unread


def read_text(path: Path) -> str:
    """The text of a regular file, or of a link to one, that is not too large. A byte order mark is let pass."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # without the second, opening a fifo waits for a writer
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as file:
            data = file.read(_MOST_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > _MOST_BYTES:
        raise TooLarge("too large")
    # A byte that is not UTF-8 is replaced, not refused: one must not hide all the file would run.
    return data.decode("utf-8-sig", errors="replace")


def _or[T, U](read: Callable[[], T], instead: U) -> T | U:
    """One entry, read; `instead` if it is odd, so that it hides no other."""
    try:
        return read()
    except _ODD:
        return instead


def _settings(name: str, settings: dict) -> tuple[list[str], list[str], list[str]]:
    """What the settings of the file `name` start, what they allow and what else they change."""
    def unread(what: str) -> str:
        return _Unread(f"({name}: {what} could not be read)")

    return _started(settings, unread), grants(settings, unread), changes(settings, unread)


def _brings(repo_root: Path) -> tuple[list[dict], list[str]]:
    found, missed = brought(repo_root)
    entries = [{"kind": each.kind, "name": each.name, "where": each.where, "does": _does(each)} for each in found]
    return sorted(entries, key=lambda each: not each["does"]), missed


def _does(each: Brought) -> list[str]:
    """What the header allows or starts once the thing is used. Only that: a header that restricts does nothing here."""
    def unread(what: str) -> str:
        return f"({what} in its header could not be read)"

    if each.kind == "workflow":
        return ["Starts helpers of Claude once it is used"]
    if each.header is None:
        return ["(its header could not be read)"]
    header = each.header
    lines = ["Is a plugin: it can bring hooks and servers of its own"] if each.plugin else []
    if each.kind == "agent":
        if mode := header.get("permissionMode"):
            lines += agent_mode(mode) if isinstance(mode, str) else [unread("permissionMode")]
        if header.get("initialPrompt"):
            lines.append("Sends a first message by itself where the settings start Claude as this agent")
        lines += _agent_servers(header.get("mcpServers") or [], unread)
    elif tools := header.get("allowed-tools"):
        listed = tools if isinstance(tools, list) else [tools]
        named = [tool for tool in listed if isinstance(tool, str)]
        lines += [unread("allowed-tools")] if len(named) < len(listed) else []
        lines += [f"Allowed without asking: {', '.join(named)}"] if named else []
    if hooks := header.get("hooks"):
        lines += [f"Hook: {line}" for line in _started({"hooks": hooks}, unread)]
    return lines


def _agent_servers(servers: object, unread: Callable[[str], str]) -> Iterator[str]:
    """Those the agent brings. One that is only named is started by the settings, which are listed themselves."""
    for entry in servers if isinstance(servers, list) else [servers]:
        if isinstance(entry, dict):
            for name, server in entry.items():
                for kind, text in _or(partial(_server_parts, server), [("", None)]):
                    what, named = f"Server {kind}".strip(), _quoted(name)
                    yield f"{what} that could not be read: {named}" if text is None else f"{what}: {named}: {text}"
        elif not isinstance(servers, list) or not isinstance(entry, str):
            yield unread("mcpServers")


def _started(settings: dict, unread: Callable[[str], str]) -> list[str]:
    """Each line begins with its kind, before any text of the repo's, so that none can pass for another kind."""
    found = []
    events = settings.get("hooks", {})
    if not isinstance(events, dict):
        found.append(unread("hooks"))
        events = {}
    for event, matchers in events.items():
        what = f"a {event} hook" if _EVENT.fullmatch(event) else "a hook"
        if not isinstance(matchers, list):
            found.append(unread(what))
            continue
        for matcher in matchers:
            entries = matcher.get("hooks") if isinstance(matcher, dict) else None
            if not isinstance(entries, list):
                found.append(unread(what))
                continue
            found += [_or(partial(_hook, hook), unread(what)) for hook in entries]
    found += [_or(partial(_command, {"command": settings[key]}), unread(key))
              for key in _HELPERS if key in settings]
    found += [_or(partial(_command, settings[key]), unread(key)) for key in _COMMAND_OBJECTS if key in settings]
    found += [_or(partial(_command, {"command": command}), unread("headersHelper"))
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
        return _command(hook)
    if kind == "http":  # it sends what Claude does to that address
        return f"http hook: {bare_address(hook['url'])}"
    if not isinstance(kind, str):
        raise TypeError("a kind is text")
    return f"{kind} hook" if kind in ("agent", "mcp_tool", "prompt") else f"hook of an unknown kind: {kind}"


def _command(entry: dict) -> str:
    return f"command: {command_line(entry)}"


def _servers(config: dict) -> list[dict]:
    """An entry for each part of a server. What stands before the first colon, and in brackets alone, is Eyeball's."""
    servers = config.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("not a list of servers")
    return [{"name": f"server {_quoted(name)}",
             "command": f"({f'{kind} could'.strip()} not be read)" if text is None else f"{kind}: {text}"}
            for name, server in servers.items()
            for kind, text in _or(partial(_server_parts, server), [("", None)])]


def _quoted(name: str) -> str:
    """A name of the repo's, in quotes if it could pass for more than that."""
    return name if _BARE_NAME.fullmatch(name) else json.dumps(name, ensure_ascii=False)


def _server_parts(server: dict) -> list[tuple[str, str | None]]:
    """Each with its kind, both the command and the address: which counts is for Claude Code to say, not for a guess.
    None: it could not be read. Raises if there is neither."""
    parts: list[tuple[str, str | None]] = []
    if server.get("command") is not None:
        parts.append(("command", _or(partial(command_line, server), None)))
    if server.get("url") is not None:
        parts.append(("address", _or(partial(bare_address, server["url"]), None) or None))
    if not parts:
        raise KeyError("command")
    if "headersHelper" in server:
        parts.append(("headers command", str(server["headersHelper"])))
    return parts


def command_line(entry: dict) -> str:
    command, args = entry["command"], entry.get("args", [])
    if not isinstance(command, str):
        raise TypeError("a command is text")
    if args is None:
        return command
    # Arguments of another shape are shown too, as JSON where they are not text: they must not hide the command.
    words = [arg if isinstance(arg, str) else json.dumps(arg) for arg in (args if isinstance(args, list) else [args])]
    return f"{command} {shlex.join(words)}" if words else command


def bare_address(url: str) -> str:
    """An address without the places a password or key is put: before the host and after the path."""
    # Claude Code reads a backslash as a slash, as a browser does; Python would take what is before it for a name.
    url = re.sub(r"[\t\r\n]", "", url.replace("\\", "/")).strip(_BEFORE_AN_ADDRESS)
    parts = urlsplit(_WEB_SCHEME.sub(r"\1://", url))
    return urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))
