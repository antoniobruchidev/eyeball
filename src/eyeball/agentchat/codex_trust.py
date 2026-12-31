"""What a repo brings for Codex, for the question that is asked before Codex is started.

Where Codex looks is from learn.chatgpt.com/docs (config-file, hooks, build-skills and agent-configuration), read on
2026-12-31, and from the trial in the spec: in .codex and .agents of the folder it starts in and of those above it up to
the repo's top. A chat may work in any folder inside too, so those are listed as well. Codex passes over some settings of
a repo; which ones changes with its version, so all are shown.
"""

import json
import os
import re
import shlex
import tomllib
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from .brought import Search, is_folder, is_there
from .trust import TooLarge, as_shown, bare_address, command_line, read_text

TRUST_QUESTION = ("Do you trust the files in this repo? Codex may start commands from them. "
                  "Codex will also trust this repo in a terminal.")

_CONFIG = ".codex/config.toml"
_MARKETPLACES = ("marketplace.json", "api_marketplace.json")
_MOST_TEXT = 8 << 20  # characters, of all files read and all lines made from them
_REVIEW = "(does not run until you review it with /hooks in a terminal)"
_HIDDEN = "(value hidden)"

# These go by a key's name without its _ and -, in small letters.
_PROGRAMS = ("command", "commandwindows", "helper", "notify", "args", "program", "script")
_NAMES_ONLY = ("env", "environment", "headers", "queryparams")  # tables of which each value may be a secret
_VARIABLES = ("envvar", "envvars", "envkey", "envhttpheaders")  # hold names of variables
_ADDRESSES = ("url", "uri", "endpoint", "address", "proxy")
# Tables whose keys are names that the repo chose: such a name says nothing of what is in it.
_CHOSEN = ("profiles", "mcpservers", "tools", "plugins", "agents", "modelproviders", "apps", "permissions",
           "marketplaces", "projects", "state")
_SECRET = re.compile("token|secret|passw|passphrase|passcode|credential|apikey|privatekey|accesskey|bearer|cookie|"
                     "authorization|signature")
_SECRET_WORDS = {"key", "keys", "auth", "pw", "pwd", "pin", "pass"}
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_COUNT = re.compile("token|timeout|interval|limit|max")  # a number under such a name is no secret
# What the settings of a sign-in may be, and those for a path or address, whose name may be anything.
_NO_SECRETS = ("oauth", "none", "auto", "file", "keyring", "ephemeral", "read", "write", "allow", "deny")
_VARIABLE = re.compile(r"[A-Z][A-Z0-9_]*")
# Short, so that a long text without an address takes no long time.
_ADDRESS = re.compile(r"(?:https?|wss?):[^\s\"'<>]*|[a-z][a-z0-9+.-]{1,20}:[/\\][^\s\"'<>]*", re.IGNORECASE)
# A name of so many parts takes older versions of `tomllib` memory without end.
_DEEP_KEY = re.compile(r"""(?<![\w\\-])(?:(?:[\w-]++|"(?:[^"\\\n]|\\.)*+"|'[^'\n]*+')[ \t]*+\.[ \t]*+){30}""")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")

# What of a hook does not matter for what it runs.
_HOOK_ASIDE = {"type", "timeout", "timeoutSec", "timeout_sec", "statusMessage", "async", "additionalContextLimit",
               "includeWorkspaceRoots", "onFailure"}
# What of an agent's file is only text for it.
_AGENT_TEXT = ("name", "description", "developer_instructions", "nickname_candidates")

# Where it belongs in the list, and the line. For "servers": the table, the name and what is started. "agent": a file.
type _Found = tuple[str, str | tuple[str, str, str]]


def what_starts(repo_root: Path) -> dict:
    """What the repo's own files would start, allow or change once Codex trusts it, in the form of `trust.what_starts`.

    "hooks": the hooks and the other settings that start a program. "allows": all other settings, and the rules. Which of
    them only change something is not told apart, so "changes" is empty. "brings": the skills and agents.
    """
    search = _Search(Path(repo_root).resolve())
    brings, missed = search.all()
    missed += [f"{path} leads out of the repo and was not looked at" for path in dict.fromkeys(search.outside)]
    return as_shown(search.hooks, search.servers, search.allows, [],
                    sorted(brings, key=lambda each: not each["does"]), missed)


class _Search(Search):
    holds = (".codex", ".agents")
    endings = (".md", ".toml", ".rules")
    things = "skills and agents"

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.hooks: list[str] = []
        self.servers: list[dict] = []
        self.allows: list[str] = []
        self.outside: list[str] = []
        self._left = _MOST_TEXT
        self._agents_seen: set[str] = set()

    def _look_in(self, folder: str) -> None:
        codex, agents = os.path.join(folder, ".codex"), os.path.join(folder, ".agents")
        if self._is_inside(codex):
            self._settings(os.path.join(codex, "config.toml"), _toml)
            self._settings(os.path.join(codex, "hooks.json"), json.loads)
            for file in self._files(os.path.join(codex, "rules"), ".rules"):
                self._rules(file)
            for file in self._files(os.path.join(codex, "agents"), ".toml"):
                self._agent(file)
            self._skills(folder, os.path.join(codex, "skills"))
        if self._is_inside(agents):
            self._skills(folder, os.path.join(agents, "skills"))
            for name in _MARKETPLACES:
                self._settings(os.path.join(agents, "plugins", name), json.loads)

    def _is_inside(self, path: str) -> bool:
        """Whether it is there to be looked at. One that leads out of the repo is noted."""
        if not is_there(path):
            return False
        if self._is_out(path):
            self.outside.append(self._shown(Path(path)))
            return False
        return True

    def _follows(self, link: str) -> bool:
        return self._is_inside(link)

    def _files(self, base: str, ending: str) -> Iterator[str]:
        if not self._is_inside(base):
            return
        for _, entries in self._walk(base, through_links=True):
            for entry in entries:
                if entry.name.casefold().endswith(ending) and not is_folder(entry, follow=True) \
                        and self._is_inside(entry.path):
                    yield entry.path

    def _read(self, path: str, take: Callable[[str], Iterator[_Found]]) -> tuple[list[_Found], str]:
        """What `take` finds in the text of the file, or what is to be said instead."""
        self._step()
        found = []
        try:
            if self._left <= 0:
                raise TooLarge
            text = read_text(Path(path))
            self._left -= len(text)
            for kind, line in take(text):
                self._left -= len(line) if isinstance(line, str) else sum(map(len, line))
                if self._left < 0:
                    raise TooLarge
                found.append((kind, line))
        except TooLarge:
            return [], "is too large to be shown"
        except (OSError, ValueError, TypeError, RecursionError):
            return [], "could not be read"
        return found, ""

    def _settings(self, path: str, parse: Callable[[str], object]) -> None:
        if not self._is_inside(path):
            return
        name = self._shown(Path(path))
        found, problem = self._read(path, lambda text: _table("", _checked(parse(text))))
        if problem:
            self.hooks.append(f"({name} {problem})")
        for kind, line in found:
            if kind == "servers":
                table, server, started = line
                if (name, table) != (_CONFIG, "mcp_servers"):
                    server = f"{server} ({name}: {table})"
                self.servers.append({"name": server, "command": started})
            elif kind == "agent":
                if parse is not _toml:  # only the configuration can name one
                    continue
                file = os.path.normpath(os.path.join(os.path.dirname(path), line))
                if self._is_inside(file):
                    self._agent(file)
            else:
                (self.hooks if kind == "hooks" else self.allows).append(f"{name}: {line}")

    def _rules(self, path: str) -> None:
        name = self._shown(Path(path))
        found, problem = self._read(path, lambda text: iter([("allows", text)]))
        self.allows += [f"({name} {problem})"] if problem else [f"{name}: {text}" for _, text in found]

    def _agent(self, path: str) -> None:
        real = os.path.realpath(path)
        if real in self._agents_seen:
            return
        self._agents_seen.add(real)
        name = Path(path).stem

        def take(text: str) -> Iterator[_Found]:
            nonlocal name
            agent = _checked(_toml(text))
            if isinstance(agent.get("name"), str) and agent["name"]:
                name = agent["name"]
            yield from _table("", {key: value for key, value in agent.items() if key not in _AGENT_TEXT}, empty="")

        found, problem = self._read(path, take)
        self._list({"kind": "agent", "name": name, "where": self._shown(Path(path)),
                    "does": [f"({problem})"] if problem else [*_lines(found)]})

    def _skills(self, folder: str, base: str) -> None:
        for file in self._files(base, "skill.md"):
            if os.path.basename(file).casefold() != "skill.md":
                continue
            inside = os.path.dirname(file)
            name = os.path.relpath(inside, base) if inside != base else os.path.basename(base)
            header = self._header(file)
            called = (header or {}).get("name")
            where = [self._place(Path(folder))]
            if isinstance(called, str) and called not in ("", os.path.basename(name)):
                where.append(f"called {called} in its header")
            does = ["(its header could not be read)"] if header is None else []
            more = os.path.join(inside, "agents", "openai.yaml")
            if self._is_inside(more) and self._names_servers(more):
                does.append("May name servers for Codex to set up, in its agents/openai.yaml")
            self._list({"kind": "skill", "name": name, "where": ", ".join(filter(None, where)), "does": does})

    def _names_servers(self, path: str) -> bool:
        """Also where that cannot be told: a backslash can write the word in another way."""
        found, problem = self._read(path, lambda text: iter([("allows", text)]))
        return bool(problem) or any("dependencies" in text or "\\" in text for _, text in found)


def _toml(text: str) -> dict:
    if _DEEP_KEY.search(text):
        raise ValueError("too deep")
    return tomllib.loads(text)


def _checked(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("not a table")
    return _plain(data)


def _plain(value: object) -> object:
    """With dates and times as text, which JSON does not have."""
    if isinstance(value, dict):
        return {key: _plain(each) for key, each in value.items()}
    if isinstance(value, list):
        return [_plain(each) for each in value]
    return value if value is None or isinstance(value, (str, int, float)) else str(value)


def _table(path: str, table: dict, *, hidden: bool = False, empty: str = "{}") -> Iterator[_Found]:
    """All that is in it, each with its path. `hidden`: it is in a place for secrets."""
    if not table:
        if empty and path:
            yield "allows", f"{path} = {empty}"
        return
    if isinstance(table.get("command"), str):
        yield "hooks", f"{path or 'command'}: {command_line(table)}"
        table = {key: value for key, value in table.items() if key not in ("command", "args")}
    chosen = _name(path.rpartition(".")[2]) in _CHOSEN
    for key, value in table.items():
        at = _path(path, key)
        if key == "hooks" and isinstance(value, dict):
            yield from _hooks(at, value)
        elif key == "mcp_servers" and isinstance(value, dict):
            yield from _servers(at, value)
        else:
            yield from _setting(at, key, value, hidden, chosen)


def _setting(path: str, key: str, value: object, hidden: bool, chosen: bool = False) -> Iterator[_Found]:
    name = _name(key)
    if isinstance(value, dict):
        if not chosen and name.endswith(_NAMES_ONLY) or path.endswith("shell_environment_policy.set"):
            for each, content in value.items():
                known = name.endswith(_VARIABLES) and _is_variable(content)
                yield "allows", f"{_path(path, each)} {f'= {_text(content)}' if known else _HIDDEN}"
        else:
            yield from _table(path, value, hidden=hidden or not chosen and _is_secret(key))
    elif isinstance(value, list) and any(isinstance(each, (dict, list)) for each in value):
        for i, each in enumerate(value):
            yield from _setting(f"{path}[{i}]", key, each, hidden)
    elif name.endswith(_PROGRAMS) and _is_command(value):
        yield "hooks", f"{path}: {value if isinstance(value, str) else shlex.join(value)}"
    else:
        yield "allows", f"{path} {_value(key, name, value, hidden)}"
        if name == "configfile" and isinstance(value, str) and "\0" not in value:
            yield "agent", value


def _value(key: str, name: str, value: object, hidden: bool) -> str:
    if isinstance(value, bool) or value is None or name == "cwd":
        return f"= {_text(value)}"
    if name.endswith(_VARIABLES):
        return f"= {_text(value)}" if _is_variable(value) else _HIDDEN
    if name.endswith(_NAMES_ONLY):
        return _HIDDEN
    if (hidden or _is_secret(key)) and value not in _NO_SECRETS \
            and not (isinstance(value, (int, float)) and _COUNT.search(name)):
        return _HIDDEN
    if name.endswith(_ADDRESSES) and isinstance(value, str):
        shown = _without_secrets(value)
        if "://" not in shown and re.search("[@?#]", value):
            return _HIDDEN
        return f"= {json.dumps(shown, ensure_ascii=False)}{' (part hidden)' if shown != value else ''}"
    return f"= {_text(value)}"


def _text(value: object) -> str:
    """The value as JSON. An address in it is without the places for secrets, and that is said."""
    dropped = False

    def bare(match: re.Match) -> str:
        nonlocal dropped
        shown = _without_secrets(match[0])
        dropped = dropped or shown != match[0]
        return shown

    def cleaned(each: object) -> object:
        return _ADDRESS.sub(bare, each) if isinstance(each, str) else each

    value = [cleaned(each) for each in value] if isinstance(value, list) else cleaned(value)
    return json.dumps(value, ensure_ascii=False) + (" (part hidden)" if dropped else "")


def _without_secrets(address: str) -> str:
    try:
        return bare_address(address)
    except ValueError:
        return "(address could not be read)"


def _servers(path: str, servers: dict) -> Iterator[_Found]:
    """What starts or is connected to, then all else that is set. One without either changes a server from elsewhere."""
    for name, server in servers.items():
        at = _path(path, name)
        if not isinstance(server, dict):
            yield from _setting(at, name, server, False)
            continue
        parts, shown = [], set()
        if isinstance(server.get("command"), str):
            parts.append(command_line(server))
            shown |= {"command", "args"}
        if isinstance(server.get("url"), str):
            address = _without_secrets(server["url"])
            if "://" not in address and "@" in address:
                address = "(address could not be read)"
            parts.append(f"(address {address})" if parts else address)
            shown.add("url")
        if parts:
            yield "servers", (path, name, " ".join(parts))
        yield from _table(at, {key: value for key, value in server.items() if key not in shown},
                          empty="" if parts else "{}")


def _hooks(path: str, events: dict) -> Iterator[_Found]:
    for event, groups in events.items():
        at = _path(path, event)
        if not isinstance(groups, list):  # as the state of hooks
            yield from _setting(at, event, groups, False)
            continue
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                yield "hooks", f"{at}: {_raw(group)} {_REVIEW}"
                continue
            about = f"{at} for {_text(group['matcher'])}:" if group.get("matcher") else f"{at}:"
            if more := {key: value for key, value in group.items() if key not in ("matcher", "hooks")}:
                yield "hooks", f"{about} {_raw(more)} {_REVIEW}"
            for handler in handlers:
                yield "hooks", f"{about} {_hook(handler)} {_REVIEW}"


def _hook(hook: object) -> str:
    """In words where its form is known, else all that it holds."""
    if not isinstance(hook, dict):
        return _raw(hook)
    kind = hook.get("type")
    if kind == "command" and isinstance(hook.get("command"), str):
        parts, told = [hook["command"]], {"command"}
        for key in ("commandWindows", "command_windows"):
            if isinstance(hook.get(key), str):
                parts.append(f"on Windows: {hook[key]}")
                told.add(key)
    elif kind == "mcp_tool" and isinstance(hook.get("server"), str) and isinstance(hook.get("tool"), str):
        parts, told = [f"the tool {hook['tool']} of the server {hook['server']}"], {"server", "tool"}
    elif kind in ("prompt", "agent"):
        parts, told = [f"{'an' if kind == 'agent' else 'a'} {kind} hook"], set()
    else:
        return _raw(hook)
    more = {key: value for key, value in hook.items() if key not in _HOOK_ASIDE | told and value is not None}
    return ", ".join([*parts, *([_raw(more)] if more else [])])


def _raw(value: object) -> str:
    if isinstance(value, dict) and value:
        return _joined(_lines(_table("", value)))
    if isinstance(value, list):
        return f"[{_joined(map(_raw, value))}]"
    return _text(value)


def _joined(parts: Iterable[str]) -> str:
    """A long name with many values below it would make a text that does not fit in memory."""
    taken, left = [], _MOST_TEXT
    for part in parts:
        left -= len(part)
        if left < 0:
            raise TooLarge
        taken.append(part)
    return ", ".join(taken)


def _lines(found: Iterable[_Found]) -> Iterator[str]:
    for kind, line in found:
        if kind == "servers":
            yield f"Server {line[1]}: {line[2]}"
        elif kind != "agent":
            yield line


def _path(path: str, key: str) -> str:
    key = key if _BARE_KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)
    return f"{path}.{key}" if path else key


def _name(key: str) -> str:
    return key.replace("_", "").replace("-", "").lower()


def _is_secret(key: str) -> bool:
    return bool(_SECRET.search(_name(key)) or _SECRET_WORDS.intersection(map(str.lower, _WORD.findall(key))))


def _is_variable(value: object) -> bool:
    names = value if isinstance(value, list) else [value]
    return all(isinstance(name, str) and _VARIABLE.fullmatch(name) for name in names)


def _is_command(value: object) -> bool:
    return isinstance(value, str) or isinstance(value, list) and all(isinstance(each, str) for each in value)
