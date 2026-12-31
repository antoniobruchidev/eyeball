"""What a repo brings for Codex, for the question that is asked before Codex is started.

Where Codex looks is from learn.chatgpt.com/docs (config-file, hooks, build-skills and agent-configuration), read on
2026-12-31, and from the trial in the spec: in .codex and .agents of the folder it starts in and of those above it up to
the repo's top. A chat may work in any folder inside too, so those are listed as well. Codex passes over some settings of
a repo; which ones changes with its version, so all are shown.
"""

import contextlib
import hashlib
import json
import os
import re
import shlex
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path

from .brought import CUT, Search, is_folder, is_there
from .trust import TooLarge, as_shown, bare_address, command_line, read_text, visible

TRUST_QUESTION = ("Do you trust the files in this repo? Codex may start commands from them. "
                  "Codex will also trust this repo in a terminal.")

_CONFIG = ".codex/config.toml"
_MARKETPLACES = (".agents/plugins/marketplace.json", ".agents/plugins/api_marketplace.json",
                 ".claude-plugin/marketplace.json", ".cursor-plugin/marketplace.json")
_MOST_TEXT = 8 << 20  # characters that are made from one file, before the limits below
# How much of each kind is shown: bytes as sent, and entries. Each has its own, so that none pushes out another, above all
# not what runs commands. Together they stay below 1 MiB.
_SHARES = {"runs": (448 << 10, 2000), "rules": (160 << 10, 500), "settings": (160 << 10, 2000),
           "doing": (96 << 10, 500), "skills": (80 << 10, 1000), "links": (24 << 10, 200),
           "unread": (32 << 10, 300)}
_LEFT_OUT = {"runs": "that can start something", "rules": "rule files", "settings": "settings",
             "doing": "that can start something", "skills": "skills and agents", "links": "links out of the repo",
             "unread": "files that could not be shown", "named": "files that are named for agents"}
_INCOMPLETE = ("(This list is not complete. Commands may be among what is missing. "
               "Say yes only if you know where this repo comes from.)")
_OTHERS = "(its other settings are not shown)"
_MOST_SHOWN = 4096  # letters of one command or setting
_MOST_NAME = 200  # letters of a name, and of a whole path of a file
_MOST_PLACE = 1000  # of all the names that lead to a setting
_MOST_NAMED = 500  # files that configurations name for agents
_LONGEST_PATH = 4096  # no file is opened by a longer one
_MOST_LATER = 16 << 20  # characters of the folders kept for a second look
_REVIEW = "hook, does not run until you review it with /hooks in a terminal"
_HIDDEN = "(value hidden)"

# These go by a key's name without its _ and -, in small letters.
_PROGRAMS = ("command", "commandwindows", "helper", "notify", "args", "program", "script")
_NAMES_ONLY = ("env", "environment", "headers", "queryparams")  # tables of which each value may be a secret
_VARIABLES = ("envvar", "envvars", "envkey", "envhttpheaders")  # hold names of variables
# By any of these a program runs or loads something each time it starts. They are named with what starts, with their value.
_STARTING = ("BASH_ENV", "ENV", "LD_PRELOAD", "LD_LIBRARY_PATH", "NODE_OPTIONS", "PYTHONSTARTUP", "PYTHONPATH",
             "PERL5OPT", "RUBYOPT", "GIT_SSH_COMMAND", "PATH")
_ADDRESSES = ("url", "uri", "endpoint", "address", "proxy")
# Tables whose keys are names that the repo chose: such a name says nothing of what is in it.
_CHOSEN = ("profiles", "mcpservers", "tools", "plugins", "agents", "modelproviders", "apps", "permissions",
           "marketplaces", "projects", "state")
_SECRET = re.compile("token|secret|passw|passphrase|passcode|credential|apikey|privatekey|accesskey|bearer|cookie|"
                     "authorization|signature")
_SECRET_WORDS = {"key", "keys", "auth", "pw", "pwd", "pin", "pass"}
_CUT_NAME = re.compile(r"[(]name cut, [0-9a-f]{16}[)]")  # as `_sign` has it
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
# A number under a name with one of these is no secret.
_COUNT = {"timeout", "interval", "limit", "limits", "max", "min", "budget", "window", "threshold", "count", "size"}
# What the settings of a sign-in may be, and those for a path or address, whose name may be anything.
_NO_SECRETS = ("oauth", "none", "auto", "file", "keyring", "ephemeral", "read", "write", "allow", "deny")
_VARIABLE = re.compile(r"[A-Z][A-Z0-9_]*")
# Short, so that a long text without an address takes no long time.
_ADDRESS = re.compile(r"(?:https?|wss?):[^\s\"'<>]*|[a-z][a-z0-9+.-]{1,20}:[/\\][^\s\"'<>]*", re.IGNORECASE)
# A name of so many parts takes older versions of `tomllib` memory without end.
_DEEP_KEY = re.compile(r"""(?<![\w\\-])(?:(?:[\w-]++|"(?:[^"\\\n]|\\.)*+"|'[^'\n]*+')[ \t]*+\.[ \t]*+){30}""")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_BARE_PATH = re.compile(r"[A-Za-z0-9_./@+~-]+")  # no other letters: some look like a blank or a colon

# What of a hook does not matter for what it runs.
_HOOK_ASIDE = {"type", "timeout", "timeoutSec", "timeout_sec", "statusMessage", "async", "additionalContextLimit",
               "includeWorkspaceRoots", "onFailure"}
# What of an agent's file is only text for it.
_AGENT_TEXT = ("name", "description", "developer_instructions", "nickname_candidates")

# The kind, and what there is to say. "program": its place and the command. "server": its table, its name and what is
# started. "hook": its place and the rest. "setting": a line. "agent": a file.
type _Found = tuple[str, str | tuple[str, ...]]


def what_starts(repo_root: Path) -> dict:
    """What the repo's own files would start, allow or change once Codex trusts it, in the form of `trust.what_starts`.

    "hooks": the hooks and the other settings that start a program. "allows": all other settings, and the rules. Which of
    them only change something is not told apart, so "changes" is empty. "brings": the skills and agents. "notes": whether
    the list is complete, how much is left out, and what could not be read.

    What Eyeball says of an entry stands before the repo's own text, and names that could pass for it are in quotes.
    """
    search = _Search(Path(repo_root).resolve())
    brings, missed = search.all()
    if search._again:
        missed.append(f"{search._again} links lead to folders that were listed often enough, "
                      "and were not looked at again")
    return as_shown(search.hooks, search.servers,
                    search.allows, [],
                    sorted(brings, key=lambda each: not each["does"]), [*missed, *search.outside],
                    search.rest.hexdigest(), notes=[*search.first(), *search.unread])


class _Search(Search):
    holds = (".codex", ".agents", ".claude-plugin", ".cursor-plugin")
    endings = (".md", ".toml", ".rules")
    things = "skills and agents"
    most_names = 20

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.unread: list[str] = []
        self.hooks: list[str] = []
        self.servers: list[dict] = []
        self.allows: list[str] = []
        self.outside: list[str] = []
        self._seen: set[int] = set()  # links out and files of agents, as hashes: the paths would take much memory
        self._later: list[str] = []
        self._later_left = _MOST_LATER
        self._named: dict[tuple[str, str], str] = {}  # files for agents: folder and name, and as written if with ..
        self._gaps = 0  # what was not read or leads out of the repo, and what was cut
        self.rest = hashlib.sha256()  # of what is left out or cut off, so that a yes is to that too
        self._room = {share: list(most) for share, most in _SHARES.items()}
        self._left_out: Counter[str] = Counter()

    def first(self) -> list[str]:
        """What has to be known before the list is read. Only here is it told whether the list is complete: it is not
        once anything was left out, cut or not looked at, of whatever kind, as what is harmless cannot be told."""
        lines = [_INCOMPLETE] if (
            self._cut or self._unread or self._gaps or self._again or any(self._left_out.values())) else []
        if self._cut:
            lines.append(f"({CUT})")
        counts: Counter[str] = Counter()
        for share, what in _LEFT_OUT.items():
            counts[what] += self._left_out[share]
        if left := ", ".join(f"{count} {what}" for what, count in counts.items() if count):
            lines.append(f"(Not everything is shown. Left out: {left})")
        return lines

    def _keep[T: (str, dict)](self, share: str, into: list[T], entry: T, counted: str = "") -> bool:
        """Every entry comes in here, finished, with its path. One without room is counted, as `counted` if given."""
        kept = self._fits(share, into, entry)
        if not kept:
            self._leave_out(counted or share, entry)
        return kept

    def _leave_out(self, share: str, *entries: str | dict) -> None:
        self._left_out[share] += len(entries)
        for entry in entries:
            self.rest.update(json.dumps(entry).encode())

    def _fits[T: (str, dict)](self, share: str, into: list[T], entry: T) -> bool:
        size, count = self._room[share]
        lines = 1 if isinstance(entry, str) else 1 + len(entry.get("does", ()))
        if lines > count or isinstance(entry, str) and len(entry) > size:  # it only gets longer
            return False
        entry = visible(entry) if isinstance(entry, str) else {
            key: visible(value) if isinstance(value, str) else [*map(visible, value)] for key, value in entry.items()}
        text = json.dumps(entry, ensure_ascii=False)
        taken = len(text.encode()) + 2
        if taken > size:
            return False
        self._room[share] = [size - taken, count - lines]
        # Seen by its sign, wherever it was cut. A repo that writes that itself has the warning too.
        self._gaps += bool(_CUT_NAME.search(text))
        into.append(entry)
        return True

    def _shown(self, path: Path) -> str:
        return _quoted(super()._shown(path), _BARE_PATH)

    def _look_in(self, folder: str) -> None:
        """First what can start something, so that nothing else takes the time for it."""
        if self._is_inside(os.path.join(folder, ".codex")):
            self._settings(os.path.join(folder, _CONFIG), _toml)
            self._settings(os.path.join(folder, ".codex/hooks.json"), json.loads)
        for name in _MARKETPLACES:
            if self._is_inside(os.path.join(folder, name.partition("/")[0])):
                self._settings(os.path.join(folder, name), json.loads)
        self._later_left -= len(folder)
        if self._later_left >= 0:
            self._later.append(folder)
        else:
            self._look_at_rest(folder)

    def _look_again(self) -> None:
        for place, written in self._named.items():
            for file in filter(None, (os.path.normpath(os.path.join(*place)), written)):
                self._step()  # telling where a link leads takes time too
                if self._is_inside(file):
                    self._agent(file)
        for folder in self._later:
            self._look_at_rest(folder)

    def _look_at_rest(self, folder: str) -> None:
        codex, agents = os.path.join(folder, ".codex"), os.path.join(folder, ".agents")
        if self._is_inside(codex):
            for file in self._files(os.path.join(codex, "agents"), ".toml"):
                self._agent(file)
            for file in self._files(os.path.join(codex, "rules"), ".rules"):
                self._rules(file)
            self._skills(folder, os.path.join(codex, "skills"))
        if self._is_inside(agents):
            self._skills(folder, os.path.join(agents, "skills"))

    def _is_inside(self, path: str) -> bool:
        """Whether it is there to be looked at. One that leads out of the repo is noted."""
        if not is_there(path):
            return False
        out = self._is_out(path)
        if out:
            self._leads_out(path, self._shown(Path(path)))
        return not out

    def _leads_out(self, path: str, shown: str) -> None:
        self._gaps += 1
        if hash(path) not in self._seen:
            self._seen.add(hash(path))
            self._keep("links", self.outside, f"{shown} leads out of the repo and was not looked at")

    _follows = _is_inside

    def _files(self, base: str, ending: str) -> Iterator[str]:
        if not self._is_inside(base):
            return
        for _, entries in self._walk(base, through_links=True):
            for entry in entries:
                if entry.name.casefold().endswith(ending) and not is_folder(entry, follow=True) \
                        and self._is_inside(entry.path):
                    yield entry.path
                self._step()  # telling where a link leads takes time too

    def _read(self, path: str, take: Callable[[str], Iterator[_Found]]) -> tuple[list[_Found], str]:
        """What `take` finds in the text of the file, or what is to be said instead."""
        self._step()
        found, left = [], _MOST_TEXT
        try:
            for kind, line in take(read_text(Path(path))):
                whole = line if kind == "setting" else "" if isinstance(line, str) else line[-1]
                if len(whole) > _MOST_SHOWN:  # a command or setting: it cannot take the room of others
                    whole = f"{whole[:_MOST_SHOWN]} {_sign(whole, 'rest')}"
                    line = whole if kind == "setting" else (*line[:-1], whole)
                    self._gaps += 1
                left -= len(line) if isinstance(line, str) else sum(map(len, line))
                if left < 0:
                    raise TooLarge
                found.append((kind, line))
            return found, ""
        except TooLarge:
            problem = "is too large to be shown"
        except (OSError, ValueError, TypeError, RecursionError):
            problem = "could not be read"
        self._gaps += 1
        with contextlib.suppress(OSError):
            now = os.stat(path)
            self.rest.update(f"{now.st_size} {now.st_mtime_ns} {now.st_ctime_ns}\n".encode())
        return [], problem

    def _settings(self, path: str, parse: Callable[[str], object]) -> None:
        if not self._is_inside(path):
            return
        name, folder = self._shown(Path(path)), os.path.dirname(path)
        found, problem = self._read(path, lambda text: _table("", _checked(parse(text))))
        if problem:
            self._keep("unread", self.unread, f"({name} {problem})")
        for kind, line in found:
            if kind == "server":
                table, server, started = line
                server = _quoted(server) if (name, table) == (_CONFIG, "mcp_servers") else \
                    f"{_quoted(server)} ({name}: {_at(table)})"
                self._keep("runs", self.servers, {"name": server, "command": started})
            elif kind == "agent":
                if parse is _toml:  # only the configuration can name one
                    self._name(folder, line)
            elif kind == "setting":
                self._keep("settings", self.allows, f"{name}: {line}")
            else:
                self._keep("runs", self.hooks, f"{name}: {_said(kind, line)}")

    def _name(self, folder: str, name: str) -> None:
        """Each file once, however it is written. Where a link stands before a .., the file as written is another."""
        if name.startswith("~"):  # the home, for Codex
            return self._leads_out(name, _quoted(name, _BARE_PATH))
        place, written = (folder, os.path.normpath(name)), ""
        if ".." in name or name.startswith("/"):  # the folder is long: put together only where it has to be
            place = os.path.normpath(os.path.join(folder, name)), ""
            written = "/" + "/".join(part for part in os.path.join(folder, name).split("/") if part not in ("", "."))
            if written == place[0] or len(written) > _LONGEST_PATH:
                written = ""
        kept = self._named.get(place)
        if kept is None and len(os.path.join(*place)) <= _LONGEST_PATH and len(self._named) < _MOST_NAMED or kept == "":
            self._named[place] = written
        elif kept is None or written not in ("", kept):
            self._leave_out("named", name)

    def _rules(self, path: str) -> None:
        name = self._shown(Path(path))
        found, problem = self._read(path, lambda text: iter([("rules", text.rstrip("\r\n"))]))
        if problem:
            self._keep("unread", self.unread, f"({name} {problem})")
        for _, text in found:
            self._keep("rules", self.allows, f"{name}: rules: {text}")

    def _agent(self, path: str) -> None:
        real = hash(("agent", os.path.realpath(path)))
        if real in self._seen:
            return
        self._seen.add(real)
        name = Path(path).stem

        def take(text: str) -> Iterator[_Found]:
            nonlocal name
            agent = _checked(_toml(text))
            if isinstance(agent.get("name"), str) and agent["name"]:
                name = agent["name"]
            yield from _table("", {key: value for key, value in agent.items() if key not in _AGENT_TEXT}, empty="")

        found, problem = self._read(path, take)
        self._gaps += any(kind == "agent" for kind, _ in found)  # it names a file that is not read
        starts = [f"({problem})"] if problem else [_said(*each) for each in found if each[0] != "setting"]
        self._list({"kind": "agent", "name": _quoted(name, _BARE_PATH), "where": self._shown(Path(path)), "does": starts},
                   "doing" if starts and not problem else "skills", "unread" if problem else "",
                   [line for kind, line in found if kind == "setting"])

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
                where.append(f"called {_quoted(called, _BARE_PATH)} in its header")
            does = ["(its header could not be read)"] if header is None else []
            self._gaps += header is None
            more = os.path.join(inside, "agents", "openai.yaml")
            servers = self._is_inside(more) and self._names_servers(more)
            if servers:
                does.append("May name servers for Codex to set up, in its agents/openai.yaml")
            self._list({"kind": "skill", "name": _quoted(name, _BARE_PATH), "where": ", ".join(filter(None, where)),
                        "does": does}, "skills", "doing" if servers else "")

    def _names_servers(self, path: str) -> bool:
        """Also where that cannot be told: a backslash can write the word in another way."""
        found, problem = self._read(path, lambda text: iter([("rules", text)]))
        return bool(problem) or any("dependencies" in text or "\\" in text for _, text in found)

    def _list(self, each: dict, share: str, counted: str, settings: Sequence[str] = ()) -> None:
        """`settings`: what an agent sets that starts nothing. It takes its room from the other settings."""
        self._count += 1
        if settings:
            each = {**each, "does": [*each["does"], _OTHERS]}
        kept = self._keep(share, self._found, each, counted) or share == "doing" and self._fits(
            share, self._found, {**each, "does": ["(what it starts is too much to be shown)"]})
        if not settings:
            return
        lines: list[dict] = []
        if kept and self._found[-1]["does"][-1] == _OTHERS and self._fits("settings", lines, {"does": settings}):
            self._found[-1]["does"][-1:] = lines[0]["does"]
        else:
            self._leave_out("settings", *settings)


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


def _table(path: str, table: dict, *, hidden: bool = False, chosen: bool = False, empty: str = "{}") -> Iterator[_Found]:
    """All that is in it, each with its path. `hidden`: it is in a place for secrets. `chosen`: its keys are names that the
    repo chose, which say nothing of what is below them."""
    if not table:
        if empty and path:
            yield "setting", f"{_at(path)} = {empty}"
        return
    if isinstance(table.get("command"), str):
        yield "program", (_at(path) or "command", command_line(table))
        table = {key: value for key, value in table.items() if key not in ("command", "args")}
    for key, value in table.items():
        at = _path(path, key)
        if key == "hooks" and isinstance(value, dict) and not chosen:
            yield from _hooks(at, value)
        elif key == "mcp_servers" and isinstance(value, dict) and not chosen:
            yield from _servers(at, value)
        else:
            yield from _setting(at, key, value, hidden, chosen)


def _setting(path: str, key: str, value: object, hidden: bool, chosen: bool = False) -> Iterator[_Found]:
    """`chosen`: the key is a name that the repo chose."""
    name = _name(key)
    variables = not chosen and name.endswith(("env", "environment")) or path.endswith("shell_environment_policy.set")
    names_only = variables or not chosen and name.endswith(_NAMES_ONLY)
    below = hidden or not chosen and _is_secret(key)
    if isinstance(value, dict):
        if names_only:
            for each, content in value.items():
                if variables and each in _STARTING:
                    yield "program", (_at(_path(path, each)), content if isinstance(content, str) else _text(content))
                    continue
                known = name.endswith(_VARIABLES) and _is_variable(content)
                yield "setting", f"{_at(_path(path, each))} {f'= {_text(content)}' if known else _HIDDEN}"
        else:
            yield from _table(path, value, hidden=below, chosen=not chosen and name in _CHOSEN)
    elif isinstance(value, list) and any(isinstance(each, (dict, list)) for each in value):
        for i, each in enumerate(value):
            if isinstance(each, dict) and not names_only:
                yield from _table(f"{path}[{i}]", each, hidden=below)
            else:
                yield from _setting(f"{path}[{i}]", key, each, hidden, chosen)
    elif name.endswith(_PROGRAMS) and _is_command(value):
        yield "program", (_at(path), value if isinstance(value, str) else shlex.join(value))
    else:
        yield "setting", f"{_at(path)} {_value(key, name, value, hidden)}"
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
            and not (isinstance(value, (int, float)) and _COUNT.intersection(_words(key))):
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
    """What starts or is connected to, each with its kind, then all else that is set. One without either changes a server
    from elsewhere."""
    for name, server in servers.items():
        at = _path(path, name)
        if not isinstance(server, dict):
            yield from _setting(at, name, server, False)
            continue
        started, shown = [], set()
        if isinstance(server.get("command"), str):
            started.append(f"command: {command_line(server)}")
            shown |= {"command", "args"}
        if isinstance(server.get("url"), str):
            started.append(_server_address(server["url"]))
            shown.add("url")
        for each in started:  # with both it is for Codex to say which counts
            yield "server", (path, name, each)
        yield from _table(at, {key: value for key, value in server.items() if key not in shown},
                          empty="" if started else "{}")


def _server_address(url: str) -> str:
    try:
        address = bare_address(url)
    except ValueError:
        return "(address could not be read)"
    if "://" not in address and "@" in address:
        return "(address could not be read)"
    return f"address: {address.replace(' ', '%20')}" + ("" if address == url else " (part hidden)")


def _hooks(path: str, events: dict) -> Iterator[_Found]:
    for event, groups in events.items():
        at = _path(path, event)
        if not isinstance(groups, list):  # as the state of hooks
            yield from _setting(at, event, groups, False)
            continue
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                yield "hook", (_at(at), f" in an unknown form: {_raw(group)}")
                continue
            about = f"{_at(at)} for {_at(_text(group['matcher']))}" if group.get("matcher") else _at(at)
            if more := {key: value for key, value in group.items() if key not in ("matcher", "hooks")}:
                yield "hook", (about, f" has more: {_raw(more)}")
            for handler in handlers:
                for line in _hook(handler):
                    yield "hook", (about, line)


def _hook(hook: object) -> Iterator[str]:
    """In words where its form is known, and all else that it holds."""
    kind = hook.get("type") if isinstance(hook, dict) else None
    if kind == "command" and isinstance(hook.get("command"), str):
        told = {"command"}
        yield f": {hook['command']}"
        for key in ("commandWindows", "command_windows"):
            if isinstance(hook.get(key), str):
                told.add(key)
                yield f" on Windows: {hook[key]}"
    elif kind == "mcp_tool" and isinstance(hook.get("server"), str) and isinstance(hook.get("tool"), str):
        told = {"server", "tool"}
        yield f" calls the tool {_quoted(hook['tool'])} of the server {_quoted(hook['server'])}"
    elif kind in ("prompt", "agent"):
        told = set()
        yield f" is {'an' if kind == 'agent' else 'a'} {kind} hook"
    else:
        yield f" in an unknown form: {_raw(hook)}"
        return
    if more := {key: value for key, value in hook.items() if key not in _HOOK_ASIDE | told and value is not None}:
        yield f" has more: {_raw(more)}"


def _raw_lines(table: dict) -> Iterator[str]:
    for kind, line in _table("", table):
        if kind in ("program", "server"):
            place = _quoted(line[1]) if kind == "server" else line[0]
            yield f"{place}: {json.dumps(line[-1], ensure_ascii=False)}"
        elif kind == "hook":
            yield "".join(line)
        elif kind == "setting":
            yield line


def _raw(value: object) -> str:
    if isinstance(value, dict) and value:
        return _joined(_raw_lines(value))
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


def _said(kind: str, line: str | tuple[str, ...]) -> str:
    """The line for people, with what it is first."""
    if kind == "hook":
        return f"{_REVIEW}: {line[0]}{line[1]}"
    if kind == "agent":
        return "Names another file for an agent, which was not read"
    return f"program: {line[0]}: {line[1]}" if kind == "program" else f"server {_quoted(line[1])}: {line[2]}"


def _path(path: str, key: str) -> str:
    return f"{path}.{_quoted(key)}" if path else _quoted(key)


def _at(place: str) -> str:
    return place if len(place) <= _MOST_PLACE else f"{place[:_MOST_PLACE]} {_sign(place)}"


def _quoted(name: str, bare: re.Pattern = _BARE_KEY) -> str:
    """A name of the repo's, in quotes if it could pass for more than that, and cut if it is long."""
    if len(name) > _MOST_NAME:
        return f"{_quoted(name[:_MOST_NAME], bare)} {_sign(name)}"
    return name if bare.fullmatch(name) else json.dumps(name, ensure_ascii=False)


def _sign(text: str, what: str = "name") -> str:
    """Says that it was cut, and tells apart those that begin the same, also in the digest of the list."""
    return f"({what} cut, {hashlib.sha256(text.encode(errors='surrogatepass')).hexdigest()[:16]})"


def _name(key: str) -> str:
    return key.replace("_", "").replace("-", "").lower()


def _is_secret(key: str) -> bool:
    return bool(_SECRET.search(_name(key)) or _SECRET_WORDS.intersection(_words(key)))


def _words(key: str) -> list[str]:
    return [word.lower() for word in _WORD.findall(key)]


def _is_variable(value: object) -> bool:
    names = value if isinstance(value, list) else [value]
    return all(isinstance(name, str) and _VARIABLE.fullmatch(name) for name in names)


def _is_command(value: object) -> bool:
    return isinstance(value, str) or isinstance(value, list) and all(isinstance(each, str) for each in value)
