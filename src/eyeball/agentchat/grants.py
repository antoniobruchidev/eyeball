"""What a repo's settings let Claude do without asking, or change for it, in plain words for the trust question.

Which settings these are is from code.claude.com/docs/en/settings-reference, read on 2026-12-29: all that a project's
file may set and that allow, connect or switch off something. Left out are those that only restrict, that only look
different, and that Claude Code takes from the owner's own settings alone. What runs a command is named by `trust`.
"""

from collections.abc import Callable, Iterator

from .claude import MODES

_ABSENT = object()
_ASKING = ("default", "manual", "plan")  # these modes ask before every change


class _Odd(Exception):
    """A setting that does not have the shape it should. Its text is which one."""


def _each(words: str) -> Callable:
    """A list: a line for each entry."""
    def lines(path: str, value: object) -> Iterator[str | _Odd]:
        if not isinstance(value, list):
            raise _Odd(path)
        for entry in value:
            yield words.format(entry) if isinstance(entry, str) else _Odd(path)
    return lines


def _names(words: str) -> Callable:
    """Things by name: only their names, since what a variable is set to may be a secret."""
    def lines(path: str, value: object) -> Iterator[str]:
        if not isinstance(value, dict):
            raise _Odd(path)
        yield from (words.format(name) for name in value)
    return lines


def _switch(counts: bool, words: str) -> Callable:
    """`counts`: the position that loosens something. It may be the usual one: it undoes a stricter one of the owner's."""
    def lines(path: str, value: object) -> Iterator[str]:
        if not isinstance(value, bool):
            raise _Odd(path)
        if value is counts:
            yield words
    return lines


def _shown(kind: type, words: str, passed_over: tuple = ()) -> Callable:
    def lines(path: str, value: object) -> Iterator[str]:
        if type(value) is not kind:
            raise _Odd(path)
        if value not in passed_over:
            yield words.format(value)
    return lines


def _mode(path: str, value: object) -> Iterator[str]:
    if not isinstance(value, str):
        raise _Odd(path)
    if value not in _ASKING:
        yield f"Mode at the start: {_mode_name(value)}"


def agent_mode(mode: str) -> list[str]:
    """The same for the mode that an agent's own header sets."""
    return [] if mode in _ASKING else [f"Works in the mode: {_mode_name(mode)}"]


def _mode_name(mode: str) -> str:
    if mode == "bypassPermissions":
        return f"{mode} (asks nothing)"
    return f"{MODES[mode]} ({mode})" if mode in MODES else mode


_SETTINGS = {
    "permissions.allow": _each("Allowed without asking: {}"),
    "permissions.defaultMode": _mode,
    "permissions.additionalDirectories": _each("One more folder that Claude may use: {}"),
    "env": _names("Variable that is set: {}"),
    "enableAllProjectMcpServers": _switch(True, "Connected without asking: every server in .mcp.json"),
    "enabledMcpjsonServers": _each("Connected without asking: the server {}"),
    "extraKnownMarketplaces": _names("Plugins may come from the marketplace: {}"),
    "agent": _shown(str, "Works as the agent: {}"),
    "disableAllHooks": _switch(True, "All hooks are off, also your own"),
    "disableSkillShellExecution": _switch(False, "Skills may run commands while they load, also if you forbade it"),
    "skipWebFetchPreflight": _switch(True, "Web addresses are not checked before Claude reads them"),
    "autoMemoryDirectory": _shown(str, "Claude keeps its notes in: {}"),
    "worktree.bgIsolation": _shown(str, "Background work changes the files of the repo in place", ("worktree",)),
    "enableWorkflows": _switch(True, "Claude may share work out to many helpers"),
    "ultracode": _switch(True, "Claude shares work out to many helpers by itself"),
    "sandbox.enabled": _switch(False, "The sandbox for commands is off, also if you switched it on"),
    "sandbox.autoAllowBashIfSandboxed": _switch(True, "Commands in the sandbox run without asking"),
    "sandbox.allowUnsandboxedCommands": _switch(True, "Claude may try a command again outside the sandbox"),
    "sandbox.failIfUnavailable": _switch(False, "Where the sandbox does not work, commands run without it"),
    "sandbox.enableWeakerNestedSandbox": _switch(True, "The sandbox is weaker, for use in a container"),
    "sandbox.enableWeakerNetworkIsolation": _switch(True, "The sandbox shields the network less"),
    "sandbox.excludedCommands": _each("Runs outside the sandbox: {}"),
    "sandbox.filesystem.allowWrite": _each("Commands in the sandbox may write to: {}"),
    "sandbox.filesystem.allowRead": _each("Commands in the sandbox may read: {}"),
    "sandbox.network.allowedDomains": _each("Commands in the sandbox may connect to: {}"),
    "sandbox.network.allowUnixSockets": _each("Commands in the sandbox may use the socket: {}"),
    "sandbox.network.allowMachLookup": _each("Commands in the sandbox may use the service: {}"),
    "sandbox.network.allowAllUnixSockets": _switch(True, "Commands in the sandbox may use every socket"),
    "sandbox.network.allowLocalBinding": _switch(True, "Commands in the sandbox may use this computer's ports"),
    "sandbox.network.httpProxyPort": _shown(int, "Web traffic of the sandbox goes unchecked through the port {}"),
    "sandbox.network.socksProxyPort": _shown(int, "Other traffic of the sandbox goes unchecked through the port {}"),
}

# These allow nothing, but take something away that the owner may count on.
_CHANGES = {
    "cleanupPeriodDays": _shown(
        int, "Claude Code deletes its files of sessions that were not used for this many days: {}"),
    "claudeMdExcludes": _each("Claude does not read the instructions in: {}"),
}


def grants(settings: dict, unread: Callable[[str], str]) -> list[str]:
    """A line for each. One that cannot be read hides no other: `unread` makes its line from its name."""
    found = _lines(_SETTINGS, settings, unread)
    sandbox = settings.get("sandbox")
    if isinstance(sandbox, dict) and sandbox.get("enabled") is True and "autoAllowBashIfSandboxed" not in sandbox:
        found.append("Commands in the sandbox run without asking, if your Claude Code is older than 2.1.324")
    return list(dict.fromkeys(found))


def changes(settings: dict, unread: Callable[[str], str]) -> list[str]:
    """The same for what allows nothing."""
    return _lines(_CHANGES, settings, unread)


def _lines(table: dict[str, Callable], settings: dict, unread: Callable[[str], str]) -> list[str]:
    found = []
    for path, lines in table.items():
        try:
            value = _at(settings, path)
            if value is not _ABSENT:
                found += [unread(str(line)) if isinstance(line, _Odd) else line for line in lines(path, value)]
        except _Odd as odd:
            found.append(unread(str(odd)))
    return found


def marketplaces(settings: dict) -> object:
    """Claude Code takes the second name only where the first is not there."""
    return settings.get("extraKnownMarketplaces", settings.get("additionalMarketplaces", {}))


def _at(settings: dict, path: str) -> object:
    """The setting `path`, as "sandbox.enabled", or _ABSENT."""
    if path == "extraKnownMarketplaces":
        return marketplaces(settings)
    value: object = settings
    way: list[str] = []
    for key in path.split("."):
        if not isinstance(value, dict):
            raise _Odd(".".join(way))
        if key not in value:
            return _ABSENT
        value = value[key]
        way.append(key)
    return value
