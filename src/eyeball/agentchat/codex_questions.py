"""What Codex asks, as cards for the owner, and what goes back to it.

Only what is understood in full becomes a card. All else is `Unclear`, and that is a no. The requests' types: those of
`ServerRequest` in `codex app-server generate-ts`.
"""

import copy
import os
import re
import shlex
import unicodedata
import uuid
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .codex_items import CodexItems, without_shell

COMMAND = "item/commandExecution/requestApproval"
FILES = "item/fileChange/requestApproval"
RIGHTS = "item/permissions/requestApproval"
SERVER = "mcpServer/elicitation/request"
INPUT = "item/tool/requestUserInput"

NO = {
    COMMAND: {"decision": "decline"},
    FILES: {"decision": "decline"},
    RIGHTS: {"permissions": {}, "scope": "turn"},
    SERVER: {"action": "decline", "content": None},
    INPUT: {"answers": {}},
}
_ACCEPT = {"action": "accept", "content": {}}
# These run nothing: the owner presses Enter in a terminal first, or it is only read how that ended.
_UNASKED = ("open_interactive_command", "get_interactive_command")

_IN_A_TERMINAL = "If it is needed, do it in a terminal."
_NOT_WHOLE = "Codex asked for something that could not be shown here in full, so it was not allowed."
_CHANGE_UNKNOWN = "Codex wanted to change files, but it is not known how, so it was not allowed."
_CHANGE_CHANGED = "The change of files was not the one you were shown any more, so it was not allowed."
_OF_A_HELPER = "Something else than this chat's own session, such as a helper of Codex, asked for permission. It got a no."
_SECRET = "Codex asked for a secret. It got no answer, since a chat is no place for one."
_CHOICE_UNREADABLE = "Codex asked a question that could not be shown here, so it got no answer."
_NOT_OURS = "This server is not Eyeball's own."
_SAVED = "for all repos, in Codex's own rules. They then run outside its sandbox"  # the card ends the sentence

# All that a request may have. A field that is not here may widen what a yes allows.
_OF_ALL = {"threadId", "turnId", "itemId", "startedAtMs", "environmentId"}
_FIELDS = {
    COMMAND: {*_OF_ALL, "kind", "approvalId", "reason", "networkApprovalContext", "command", "cwd", "commandActions",
              "additionalPermissions", "proposedExecpolicyAmendment", "proposedNetworkPolicyAmendments",
              "availableDecisions"},
    FILES: {*_OF_ALL, "reason", "grantRoot"},
    RIGHTS: {*_OF_ALL, "cwd", "reason", "permissions"},
    SERVER: {*_OF_ALL, "serverName", "mode", "_meta", "message", "requestedSchema"},
    INPUT: {*_OF_ALL, "questions", "isBlocking", "autoResolutionMs"},
}
_TOOL_FIELDS = {"codex_approval_kind", "persist", "source", "tool_name", "tool_title", "tool_description", "tool_params",
                "tool_params_display", "connector_id", "connector_name", "connector_description"}


class Unclear(Exception):
    """Not to be put to the owner. Its text is for them."""

    def __init__(self, why: str = _NOT_WHOLE) -> None:
        super().__init__(f"{why} {_IN_A_TERMINAL}")


@dataclass(frozen=True)
class Card:
    """A question for the owner. `yes` and `always`: what goes back for these; None: that is no answer to it."""
    question: dict
    yes: dict | None = None
    always: dict | None = None
    ids: dict[str, str] = field(default_factory=dict)  # of a choice: the text of each question -> its id

    @property
    def texts(self) -> frozenset[str]:
        """What a choice asks, to tell whether another asks the same."""
        questions = self.question["input"].get("questions", []) if self.question["kind"] == "choice" else []
        return frozenset(" ".join(each["question"].split()).casefold() for each in questions)

    def answered(self, answer: dict) -> dict | None:
        """What goes back to a request. None: a no, or an answer that does not fit."""
        match self.question["kind"], answer["answer"]:
            case "permission", "allow":
                return self.yes
            case "permission", "always":
                return self.always
            case "choice", "allow" if self.fits(answer):
                return {"answers": {id: {"answers": [answer["answers"][text]]} for text, id in self.ids.items()}}
        return None

    def fits(self, answer: dict) -> bool:
        answers = answer.get("answers")
        return (isinstance(answers, dict) and answers.keys() == self.ids.keys()
                and all(isinstance(text, str) for text in answers.values()))

    def message(self, answer: dict) -> str:
        """The answers to a choice as one text."""
        answers = answer["answers"]
        return next(iter(answers.values())) if len(answers) == 1 else "\n\n".join(
            f"{text}\n{answers[text]}" for text in self.ids)


def is_eyeballs(method: str, params: dict, own_server: str | None) -> bool:
    """Whether it is one of the calls that need no question. `own_server`: the name that Codex was given for it."""
    meta = params.get("_meta")
    return (method == SERVER and own_server is not None and params.get("serverName") == own_server
            and isinstance(meta, dict) and meta.get("codex_approval_kind") == "mcp_tool_call"
            and meta.get("tool_name") in _UNASKED)


def yes_unasked() -> dict:
    return copy.deepcopy(_ACCEPT)


def card_for(method: str, params: dict, items: CodexItems, cwd: Path, thread: str, own_server: str | None) -> Card:
    """Raises `Unclear`. `cwd`, `thread`: the chat's. `own_server`: see `is_eyeballs`."""
    if params.get("threadId") != thread:
        raise Unclear(_OF_A_HELPER)
    _only(params, _FIELDS[method])
    match method:
        case "item/commandExecution/requestApproval":
            return _command(params, items, cwd)
        case "item/fileChange/requestApproval":
            return _files(params, items)
        case "item/permissions/requestApproval":
            return _rights_card(params, cwd)
        case "mcpServer/elicitation/request":
            return _tool(params, items, own_server)
        case "item/tool/requestUserInput":
            return _choice(params)
    raise Unclear


def still_holds(method: str, params: dict, card: Card, items: CodexItems) -> None:
    """Raises `Unclear` if a yes would now allow another change than the card shows."""
    if method == FILES and items.change_of(params["itemId"]) != card.question["input"]["changes"]:
        raise Unclear(_CHANGE_CHANGED)


def message_card(item: dict) -> Card | None:
    """For a message with questions. None if they cannot be read."""
    asked = item.get("questions")
    if not isinstance(asked, list) or not asked:
        return None
    questions = []
    for each in asked:
        match each:
            case {"title": str(title)} if title.strip():
                options = each.get("options")
            case _:
                return None
        if options is not None and not (isinstance(options, list) and all(isinstance(one, str) for one in options)
                                        and _differ(options)):
            return None
        questions.append({"question": title, "multiSelect": False,
                          **({"options": [{"label": option} for option in options]} if options else {})})
    texts = _apart(questions)
    return Card(_question("choice", "question", "Codex has a question", {"questions": questions}),
                ids={text: text for text in texts})


def says_more(item: dict) -> bool:
    """Whether the text of a message has more in it than its questions."""
    rest = item["text"]
    for each in item["questions"]:
        for text in sorted([each["title"], *(each.get("options") or [])], key=len, reverse=True):
            rest = rest.replace(text, "", 1)
    return re.search(r"[^\W\d_]", rest) is not None


def plan_card(text: str, mode_after: str) -> Card:
    return Card(_question("plan", "plan", "Codex has made a plan", {"plan": text}, mode_after=mode_after))


def _question(kind: str, tool: str, title: str, input: dict, why: str | None = None, always: dict | None = None,
              mode_after: str | None = None) -> dict:
    # The id is not the item's: one item can be asked about twice.
    return {"id": uuid.uuid4().hex, "kind": kind, "tool": tool, "title": title, "input": copy.deepcopy(input),
            "why": why, "always": always, "mode_after": mode_after, "state": "open", "answer": None}


# Reading what came: whatever is odd is unclear

def _only(value, fields: set[str]) -> dict:
    """The value, if it is a dict with no other fields, but for empty ones."""
    if not isinstance(value, dict) or any(value[name] is not None for name in value.keys() - fields):
        raise Unclear
    return value


def _text(value, why: str = _NOT_WHOLE) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Unclear(why)
    return value


def _text_or_none(value) -> str | None:
    if value is not None and not isinstance(value, str):
        raise Unclear
    return value or None


def _path(value) -> str:
    if not os.path.isabs(_text(value)):
        raise Unclear
    return value


def _is_here(folder: str, cwd: Path) -> bool:
    return os.path.isabs(folder) and os.path.realpath(folder) == os.path.realpath(cwd)


def _list(value) -> list:
    if value is not None and not isinstance(value, list):
        raise Unclear
    return value or []


def _environment(params: dict) -> dict:
    """Names one that is not the usual one, which is this computer."""
    name = _text_or_none(params.get("environmentId"))
    return {} if name in (None, "local") else {"environment": name}


# Commands

def _command(params: dict, items: CodexItems, cwd: Path) -> Card:
    known = items.command_of(_text(params.get("itemId")))
    if params.get("kind", "command") != "command":  # else something is typed into a command that runs
        raise Unclear
    if params.get("command") is not None:
        command, folder = without_shell(_text(params["command"])), params.get("cwd")
    elif known:
        command, folder = known["command"], params.get("cwd")
    else:
        raise Unclear
    if folder is None and known is None:
        raise Unclear
    folder = known.get("folder") if folder is None else _text(folder)
    decisions = params.get("availableDecisions")
    if decisions is not None and "accept" not in _list(decisions):
        raise Unclear
    input, title = {"command": command, **_environment(params)}, "Codex wants to run a command"
    network, more = params.get("networkApprovalContext"), params.get("additionalPermissions")
    if network is not None:
        _only(network, {"host", "protocol"})
        input |= {"host": _text(network.get("host")), "protocol": _text(network.get("protocol"))}
        title = f"Codex wants to reach {input['host']}"
    elsewhere = folder is not None and not _is_here(folder, cwd)
    if more is not None:
        if elsewhere:  # some may count from there
            raise Unclear
        input["also asks for"] = _rights(more)
    rule = _rule(params) if network is None and more is None else None
    always = {"rules": [f"Commands that begin with: {shlex.join(_words(rule))}"], "saved": _SAVED} if rule else None
    question = _question("permission", "Bash", title, input, _text_or_none(params.get("reason")), always)
    if elsewhere:
        question["folder"] = folder
    return Card(question, {"decision": "accept"}, {"decision": rule} if rule else None)


def _rule(params: dict) -> dict | None:
    """The one that Codex offers for "always", as it came. None if there is none, or if it is not exactly known."""
    rules = [each for each in params.get("availableDecisions") or []
             if isinstance(each, dict) and "acceptWithExecpolicyAmendment" in each]
    if len(rules) != 1:
        return None
    match rules[0]:
        case {"acceptWithExecpolicyAmendment": {"execpolicy_amendment": [_, *_] as words, **more}, **others} if (
                not more and not others and all(isinstance(word, str) for word in words)
                and params.get("proposedExecpolicyAmendment") in (None, words)):
            return copy.deepcopy(rules[0])
    return None


def _words(rule: dict) -> list[str]:
    return rule["acceptWithExecpolicyAmendment"]["execpolicy_amendment"]


# Files and rights

def _files(params: dict, items: CodexItems) -> Card:
    changes = items.change_of(_text(params.get("itemId"), _CHANGE_UNKNOWN))
    if not changes:
        raise Unclear(_CHANGE_UNKNOWN)
    # Not among the reasons, which are Codex's words: a yes gives this right too.
    root = params.get("grantRoot")
    also = {} if root is None else {"also asks for, until this session ends": {"may write in": [_text(root)]}}
    return Card(_question("permission", "Patch", "Codex wants to change files",
                          {"changes": changes, **also, **_environment(params)},
                          _text_or_none(params.get("reason"))), {"decision": "accept"})


def _rights_card(params: dict, cwd: Path) -> Card:
    asked = params.get("permissions")
    if not _is_here(_text(params.get("cwd")), cwd):  # some rights may count from there
        raise Unclear
    input = {**_rights(asked), **_environment(params)}
    # In what goes back a right that is not given is left out, where the request has null.
    given = {name: right for name, right in copy.deepcopy(asked).items() if right is not None}
    return Card(_question("permission", "Permissions", "Codex wants more rights until this turn ends", input,
                          _text_or_none(params.get("reason"))), {"permissions": given, "scope": "turn"})


def _rights(asked) -> dict:
    """Each folder and the network, by name."""
    _only(asked, {"network", "fileSystem"})
    places: dict[str, list[str]] = {"may read in": [], "may write in": [], "may not open": []}
    named = {"read": places["may read in"], "write": places["may write in"], "deny": places["may not open"]}
    files, network, more = asked.get("fileSystem"), asked.get("network"), {}
    if files is not None:
        _only(files, {"read", "write", "entries", "globScanMaxDepth"})
        for access in ("read", "write"):
            named[access] += map(_path, _list(files.get(access)))
        for entry in _list(files.get("entries")):
            access = _only(entry, {"path", "access"}).get("access")
            if access not in ("read", "write", "deny"):
                raise Unclear
            named[access].append(_place(entry.get("path")))
        if files.get("globScanMaxDepth") is not None:
            more["depth of the search for patterns"] = files["globScanMaxDepth"]
    if network is not None:
        enabled = _only(network, {"enabled"}).get("enabled")
        if enabled is not None and not isinstance(enabled, bool):
            raise Unclear
        if enabled is not None:
            more["may use the network"] = enabled
    rights = {name: list(dict.fromkeys(paths)) for name, paths in places.items() if paths} | more
    if not rights:
        raise Unclear
    return rights


def _place(path) -> str:
    match path:
        case {"type": "path", "path": folder, **more} if not more:
            return _path(folder)
        case {"type": "glob_pattern", "pattern": pattern, **more} if not more:
            return _path(pattern)
        case {"type": "special", "value": {"kind": kind, **where}, **more} if not more:
            match kind:
                case "root" if not where:
                    return "/ (everything on this computer)"
                case "tmpdir" if not where:
                    return "the folder for temporary files ($TMPDIR)"
                case "slash_tmp" if not where:
                    return "/tmp"
                case "project_roots" if not where.keys() - {"subpath"}:
                    subpath = _text_or_none(where.get("subpath"))
                    return f"{subpath}, in each folder of this chat" if subpath else "each folder of this chat"
    raise Unclear


# Tools of servers

def _tool(params: dict, items: CodexItems, own_server: str | None) -> Card:
    server, meta = _text(params.get("serverName")), params.get("_meta")
    refused = f'The server "{server}" asked for something that cannot be answered here. It got a no.'
    if not isinstance(meta, dict) or meta.get("codex_approval_kind") != "mcp_tool_call" or params.get("mode") != "form":
        raise Unclear(refused)
    _only(meta, _TOOL_FIELDS)
    schema = params.get("requestedSchema")
    if schema is not None and (not isinstance(schema, dict) or schema.get("properties") or schema.get("required")):
        raise Unclear(refused)
    tool, given = _text(meta.get("tool_name")), meta.get("tool_params")
    if given is None:
        given = items.input_of(server, tool)
    if given is None:
        raise Unclear
    input = given if isinstance(given, dict) else {"arguments": given}
    if server == own_server:
        shown, of, why = "eyeball", "Eyeball", None
    else:
        shown, of, why = server, server, _text_or_none(params.get("message"))
        if _looks_like_ours(server):
            why = f"{why} {_NOT_OURS}" if why else _NOT_OURS
    return Card(_question("permission", f"mcp__{shown}__{tool}", f"Codex wants to use {tool} of {of}", input, why),
                yes_unasked())


def _looks_like_ours(server: str) -> bool:
    """Rather once too often. A letter of another alphabet can look like any."""
    plain = unicodedata.normalize("NFKC", server).casefold().translate(str.maketrans("0134", "olea"))
    plain = re.sub(r"[\W_]", "", plain)
    return (not server.isascii() or "eyeball" in plain
            or any(SequenceMatcher(None, "eyeball", part).ratio() >= 0.8 for part in (plain, plain[:7])))


# Choices

def _choice(params: dict) -> Card:
    questions, ids = [], []
    asked = params.get("questions")
    if not isinstance(asked, list) or not asked:
        raise Unclear(_CHOICE_UNREADABLE)
    if any(isinstance(each, dict) and each.get("isSecret") for each in asked):
        raise Unclear(_SECRET)
    for each in asked:
        _only(each, {"id", "header", "question", "isOther", "isSecret", "options"})
        options = [_only(option, {"label", "description"}) for option in _list(each.get("options"))]
        for option in options:
            _text(option.get("label"), _CHOICE_UNREADABLE)
        if not _differ([option["label"] for option in options]):
            raise Unclear(_CHOICE_UNREADABLE)
        header = _text_or_none(each.get("header"))
        ids.append(_text(each.get("id"), _CHOICE_UNREADABLE))
        questions.append({"question": _text(each.get("question"), _CHOICE_UNREADABLE),
                          **({"header": header} if header else {}), "multiSelect": False,
                          **({"options": options} if options else {})})
    if len(set(ids)) < len(ids):
        raise Unclear(_CHOICE_UNREADABLE)
    texts = _apart(questions)
    return Card(_question("choice", "question", "Codex has a question", {"questions": questions}),
                ids=dict(zip(texts, ids, strict=True)))


def _differ(labels: list[str]) -> bool:
    """Whether the owner, and Codex by the answer, can tell these options apart."""
    return len({" ".join(label.split()) for label in labels}) == len(labels)


def _apart(questions: list[dict]) -> list[str]:
    """Their texts. The answers go by these, so all are numbered if two are the same."""
    if len({each["question"] for each in questions}) < len(questions):
        for number, each in enumerate(questions, 1):
            each["question"] = f"{number}. {each['question']}"
    return [each["question"] for each in questions]
