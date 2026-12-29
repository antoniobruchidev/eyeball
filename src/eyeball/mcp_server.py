"""MCP tools for coding agents.

Deliberately absent: any way to mark a task passed. Verification is the
human's exclusive act, recorded through the dashboard. The store layer
enforces this independently, so this module simply never reaches for it.

(Do not name that store function anywhere in this file — a test asserts the
string does not appear here, which is what keeps the omission deliberate
rather than accidental.)
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Strict

from . import config, files, gitctx, store
from .errors import NotFound, PermissionDenied, ValidationError


@contextmanager
def _open(start: Path):
    eyeball_dir = config.require_dir(start)
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        yield conn
    finally:
        conn.close()


PREVIEW_PATH_LABEL = "(hosted preview)"


def _declared_role(start: Path, role: object) -> str | None:
    """The declared spelling of `role`, or None for "any role".

    Matched ignoring case and surrounding space, so an agent's `Admin `
    files under the `admin` the human declared instead of splitting one
    role into two picker chips.
    """
    if role is None:
        return None
    if not isinstance(role, str):
        raise ValidationError("role must be text")
    if not role.strip():
        return None
    declared = config.load(config.require_dir(start))["roles"]
    if not declared:
        raise ValidationError(
            "this project declares no roles — propose the list to the "
            'human, then add "roles" to .eyeball/config.json'
        )
    wanted = role.strip().casefold()
    for name in declared:
        if name.casefold() == wanted:
            return name
    raise ValidationError(
        f"unknown role {role!r} — declared roles: {', '.join(declared)}"
    )


def _declared_tier(start: Path, tier: object) -> str | None:
    """The declared spelling of `tier`, or None for "every tier"."""
    if tier is None:
        return None
    if not isinstance(tier, str):
        raise ValidationError("tier must be text")
    if not tier.strip():
        return None
    declared = config.load(config.require_dir(start))["tiers"]
    if not declared:
        raise ValidationError(
            "this project declares no tiers — propose the list to the human "
            "(lowest first), then call declare_eyeball_dimensions"
        )
    wanted = tier.strip().casefold()
    for name in declared:
        if name.casefold() == wanted:
            return name
    raise ValidationError(
        f"unknown tier {tier!r} — declared tiers: {', '.join(declared)}"
    )


def _declared_duties(start: Path, duties: object) -> list[str] | None:
    """The declared spelling of each duty, or None for "anyone"."""
    if duties is None:
        return None
    if not isinstance(duties, (list, tuple)) or not all(
        isinstance(d, str) for d in duties
    ):
        raise ValidationError("duties must be a list of text")
    wanted = [d for d in duties if d.strip()]
    if not wanted:
        return None
    cfg = config.load(config.require_dir(start))
    if cfg["roles"]:
        raise ValidationError(
            "this project declares roles, so tasks are filed by role — "
            "duties cannot be used"
        )
    declared = list(cfg["duties"])
    if not declared:
        raise ValidationError(
            "this project declares no duties — propose the list to the "
            "human, then call declare_eyeball_dimensions"
        )
    out = []
    for raw in wanted:
        for name in declared:
            if name.casefold() == raw.strip().casefold():
                out.append(name)
                break
        else:
            raise ValidationError(
                f"unknown duty {raw!r} — declared duties: {', '.join(declared)}"
            )
    return out


def _resolve_paid(start: Path, tier: str | None, paid: bool | None) -> str | None:
    """Fold the `paid` alias into a tier; only for repos without tiers."""
    if not paid:
        return tier
    declared = config.load(config.require_dir(start))["tiers"]
    if declared:
        raise ValidationError(
            f"paid is only for projects without tiers — use tier "
            f"(declared: {', '.join(declared)})"
        )
    if tier is not None:
        raise ValidationError("pass paid or tier, not both — this project has no tiers")
    return "paid"


def _refuse_role_with_duties(role: object, duties: object) -> None:
    if isinstance(role, str) and role.strip() and duties:
        raise ValidationError("file a task under a role or under duties, not both")


def _check_shape(
    start: Path, role: str | None, tier: str | None, duties: list[str] | None
) -> None:
    """Refuse a role with duties, or duties that do not exist on the tier."""
    _refuse_role_with_duties(role, duties)
    if not duties:
        return
    cfg = config.load(config.require_dir(start))
    tiers = cfg["tiers"]
    if not tiers:
        return
    if tier is None:
        for duty in duties:
            starts = cfg["duties"].get(duty)
            # A stored duty that is no longer declared is not judged here.
            if starts is not None and starts != tiers[0]:
                raise ValidationError(
                    f"name a tier — {duty} starts at {starts}, "
                    "so a task without a tier cannot carry it"
                )
        return
    if tier not in tiers:
        # A stored undeclared tier (e.g. the implicit "paid") is awaiting
        # re-filing; values being set were already checked as declared.
        return
    for duty in duties:
        starts = cfg["duties"].get(duty)
        if starts is None:
            continue
        if tiers.index(starts) > tiers.index(tier):
            raise ValidationError(
                f"{duty} does not exist on {tier}; it starts at {starts}"
            )


def _checkout(start: Path, checkout: object) -> Path | None:
    """A checkout Claude named: absolute, and one of this repo's worktrees."""
    if checkout is None:
        return None
    if not isinstance(checkout, str) or not Path(checkout.strip()).is_absolute():
        raise ValidationError("checkout must be an absolute path")
    try:
        return files.checkout_for(start, checkout.strip())
    except NotFound as e:
        raise ValidationError(str(e)) from e


def create_eyeball(
    start: Path,
    title: str,
    path: str | None,
    what_to_check: str,
    feature: str | None = None,
    priority: str = "normal",
    files: list[str] | None = None,
    html: str | None = None,
    role: str | None = None,
    paid: bool = False,
    kind: str = "check",
    tier: str | None = None,
    duties: list[str] | None = None,
    checkout: str | None = None,
) -> dict:
    _refuse_role_with_duties(role, duties)
    role = _declared_role(start, role)
    tier = _declared_tier(start, tier)
    duties = _declared_duties(start, duties)
    tier = _resolve_paid(start, tier, paid)
    _check_shape(start, role, tier, duties)
    # A session in a worktree names it: this process runs in the main checkout.
    anchor = _checkout(start, checkout) or start
    branch, commit_sha = gitctx.capture(anchor)
    if path is None and html is not None:
        # A hosted preview is not reached by a route, so path becomes a label.
        path = PREVIEW_PATH_LABEL
    with _open(start) as conn:
        return store.create_task(
            conn,
            title=title,
            path=path,
            what_to_check=what_to_check,
            feature=feature,
            priority=priority,
            files=files,
            branch=branch,
            commit_sha=commit_sha,
            html=html,
            role=role,
            tier=tier,
            duties=duties,
            kind=kind,
        )


def list_eyeballs(
    start: Path,
    status: str | None = None,
    feature: str | None = None,
    path_prefix: str | None = None,
    file_prefix: str | None = None,
    role: str | None = None,
    tier: str | None = None,
    kind: str | None = None,
) -> list[dict]:
    if isinstance(tier, str):
        tier = tier.strip()
        for name in config.load(config.require_dir(start))["tiers"]:
            if name.casefold() == tier.casefold():
                tier = name
                break
    if isinstance(role, str):
        role = role.strip()
        wanted = role.casefold()
        # List by the declared spelling when there is one; an undeclared
        # (since removed) role still lists as typed. Never raises here.
        for name in config.load(config.require_dir(start))["roles"]:
            if name.casefold() == wanted:
                role = name
                break
    with _open(start) as conn:
        tasks = store.list_tasks(
            conn,
            status=status,
            feature=feature,
            path_prefix=path_prefix,
            file_prefix=file_prefix,
            role=role,
            tier=tier,
            kind=kind,
        )
    return tasks


def get_eyeball(start: Path, task_id: int) -> dict:
    with _open(start) as conn:
        task = store.get_task(conn, task_id)
        task["previews"] = store.list_previews(conn, task_id)
        return task


def reopen_eyeball(
    start: Path, task_id: int, reason: str, html: str | None = None
) -> dict:
    with _open(start) as conn:
        return store.reopen_task(conn, task_id, reason, html=html)


def update_eyeball(start: Path, task_id: int, **fields) -> dict:
    paid = fields.pop("paid", None)
    _refuse_role_with_duties(fields.get("role"), fields.get("duties"))
    if "role" in fields:
        fields["role"] = _declared_role(start, fields["role"])
    if "tier" in fields:
        fields["tier"] = _declared_tier(start, fields["tier"])
    if "duties" in fields:
        fields["duties"] = _declared_duties(start, fields["duties"])
    with _open(start) as conn:
        current = store.get_task(conn, task_id)
        if paid is not None:
            if config.load(config.require_dir(start))["tiers"]:
                _resolve_paid(start, None, True)  # refuses, naming the tiers
            if "tier" in fields:
                raise ValidationError(
                    "pass paid or tier, not both — this project has no tiers"
                )
            if paid:
                fields["tier"] = "paid"
            elif current["tier"] == "paid":
                fields["tier"] = None
        if {"role", "tier", "duties"} & fields.keys():
            _check_shape(
                start,
                fields["role"] if "role" in fields else current["role"],
                fields["tier"] if "tier" in fields else current["tier"],
                fields["duties"] if "duties" in fields else current["duties"],
            )
        return store.update_task(conn, task_id, **fields)


def declare_eyeball_dimensions(
    start: Path,
    tiers: list[str] | None = None,
    roles: list[str] | None = None,
    duties: dict[str, str | None] | None = None,
) -> dict:
    eyeball_dir = config.require_dir(start)
    current = config.load(eyeball_dir)
    new_tiers = (
        config.normalize_tiers(tiers) if tiers is not None else current["tiers"]
    )
    new_roles = (
        config.normalize_roles(roles) if roles is not None else current["roles"]
    )
    new_duties = (
        config.normalize_duties(duties, new_tiers)
        if duties is not None
        else current["duties"]
    )
    values: dict = {}
    if tiers is not None:
        values["tiers"] = new_tiers
    # Declaring one of roles/duties replaces the other: a switch.
    if roles is not None:
        values["roles"] = new_roles
        if new_roles and duties is None:
            new_duties = {}
            values["duties"] = {}
    if duties is not None:
        values["duties"] = new_duties
        if new_duties and roles is None:
            new_roles = []
            values["roles"] = []
    # Duties that survive must still name a declared tier.
    config.normalize_duties(new_duties, new_tiers)

    with _open(start) as conn:
        open_tasks = store.list_tasks(conn)  # pending, screened and failed
    # Only values the human previously declared can be dropped from under a
    # task; the implicit "paid" of a tierless repo was never declared.
    was = {
        "tier": set(current["tiers"]),
        "role": set(current["roles"]),
        "duty": set(current["duties"]),
    }
    users: dict[tuple[str, str], list[int]] = {}
    for t in open_tasks:
        keys = [("tier", t["tier"]), ("role", t["role"])]
        keys += [("duty", d) for d in t["duties"] or []]
        for kind, name in keys:
            if name is not None and name in was[kind]:
                users.setdefault((kind, name), []).append(t["id"])
    kept = {
        "tier": set(new_tiers),
        "role": set(new_roles),
        "duty": set(new_duties),
    }
    for (kind, name), ids in users.items():
        if name not in kept[kind]:
            refs = ", ".join(f"#{i}" for i in sorted(ids))
            raise ValidationError(
                f"{kind} {name!r} is still used by open tasks {refs} — "
                "re-file them first with update_eyeball: clear a role with "
                'role="", or set another tier, role or duties. To switch '
                "roles to duties, clear each open task's role, declare the "
                "duties, then set duties on each. Archive only tasks that "
                "no longer apply"
            )
    saved = config.save(eyeball_dir, values)
    return {k: saved[k] for k in ("tiers", "roles", "duties")}


def archive_eyeball(start: Path, task_id: int, reason: str) -> dict:
    with _open(start) as conn:
        return store.archive_task(conn, task_id, reason)


def _has_tracked_under(checkout: Path, rel: str) -> bool:
    prefix = rel + "/"
    return any(t.startswith(prefix) and not files.is_secret(t) for t in files.tracked(checkout))


def show_eyeball_file(
    start: Path, cwd: Path, path: str, reason: str | None = None, checkout: str | None = None
) -> dict:
    checkout = _checkout(start, checkout) or files.checkout_containing(start, cwd)
    rel = path.strip() if isinstance(path, str) else ""
    is_dir = rel.endswith("/")
    rel = rel.rstrip("/")
    try:
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            raise NotFound("not a file git tracks here")
        if is_dir or not _is_file(checkout, rel):
            if not _has_tracked_under(checkout, rel):
                raise NotFound("not a file or directory git tracks here")
            is_dir = True
    except (NotFound, PermissionDenied) as e:
        raise ValidationError(str(e)) from e
    with _open(start) as conn:
        item = store.add_file_item(
            conn,
            path=rel,
            checkout=str(checkout),
            reason=reason,
            is_dir=is_dir,
            session_id=os.environ.get("EYEBALL_TERMINAL_SESSION"),
        )
    return {
        "id": item["id"],
        "path": rel,
        "checkout": str(checkout),
        "is_dir": is_dir,
        "note": "Sent. It opens in any open dashboard, and buzzes the owner's phone when Buzz my phone is on.",
    }


def _is_file(checkout: Path, rel: str) -> bool:
    """True for a servable tracked file; False when `rel` is not a file at all
    (it may still be a directory); a secret file raises PermissionDenied."""
    try:
        files.resolve(checkout, rel)
    except NotFound:
        return False
    return True


_NOT_IN_TERMINAL = (
    "Claude is not running inside a dashboard terminal tab or chat, so eyeball "
    "cannot hand this over. Print the command for the owner instead."
)
_UNREACHABLE = "eyeball serve is not reachable; print the command for the owner instead."
_NO_TERMINAL = (
    "eyeball serve is not running with --terminal, or this terminal tab or chat has closed. "
    "Print the command for the owner instead."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx becomes an HTTPError; the token never leaves the server's URL


# Loopback only: never route through an environment proxy, never follow a
# redirect. Local copy of cli.py's opener: cli imports this module.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _handoff_call(method: str, suffix: str, body: dict | None = None) -> dict:
    """Call the requester's handoff routes with its token. Env is read at call
    time: the MCP server is a child of the Claude that runs in the tab or chat."""
    if requester := os.environ.get("EYEBALL_CHAT_ID"):
        header, token = "x-eyeball-chat-token", os.environ.get("EYEBALL_CHAT_TOKEN")
        base = os.environ.get("EYEBALL_CHAT_URL")
    else:
        requester = os.environ.get("EYEBALL_TERMINAL_SESSION")
        header, token = "x-eyeball-reply-token", os.environ.get("EYEBALL_REPLY_TOKEN")
        base = os.environ.get("EYEBALL_REPLY_URL", "").removesuffix("/replies")
    if not (requester and token and base):
        raise ValidationError(_NOT_IN_TERMINAL)
    headers = {header: token}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["content-type"] = "application/json"
    request = urllib.request.Request(base + suffix, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=5) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("detail")
        except (ValueError, AttributeError):
            detail = None
        finally:
            exc.close()
        if exc.code == 404 and detail in (None, "Not Found"):
            detail = _NO_TERMINAL  # the routes only exist under serve --terminal
        raise ValidationError(
            detail if isinstance(detail, str) else f"eyeball refused the request ({exc.code})"
        ) from None
    except (urllib.error.URLError, OSError):
        raise ValidationError(_UNREACHABLE) from None


def open_interactive_command(
    default_cwd: Path, command: str, reason: str | None = None, cwd: str | None = None
) -> dict:
    # A relative cwd is read against the MCP server's own directory; the
    # server always gets an absolute, resolved path.
    resolved = (Path(default_cwd) / cwd).resolve() if cwd else Path(default_cwd).resolve()
    made = _handoff_call(
        "POST", "/handoffs", {"command": command, "reason": reason, "cwd": str(resolved)}
    )
    return {
        "id": made["id"],
        "session_id": made["session_id"],
        "message": (
            "Opened in the dashboard terminal. The owner presses Enter to run it; "
            "the result arrives by itself, or read it with get_interactive_command."
        ),
    }


def get_interactive_command(handoff_id: str) -> dict:
    return _handoff_call("GET", f"/handoffs/{urllib.parse.quote(str(handoff_id), safe='')}")


TOOL_IMPLS = {
    "create_eyeball": create_eyeball,
    "list_eyeballs": list_eyeballs,
    "get_eyeball": get_eyeball,
    "reopen_eyeball": reopen_eyeball,
    "update_eyeball": update_eyeball,
    "declare_eyeball_dimensions": declare_eyeball_dimensions,
    "archive_eyeball": archive_eyeball,
    "show_eyeball_file": show_eyeball_file,
    "open_interactive_command": open_interactive_command,
    "get_interactive_command": get_interactive_command,
}


def build_server(start: Path, cwd: Path | None = None) -> FastMCP:
    start = Path(start)
    cwd = Path(cwd) if cwd is not None else start
    cwd_default = cwd
    mcp = FastMCP("eyeball")

    # Registered functions carry a `_tool` suffix so they don't shadow the
    # module-level implementations above. FastMCP derives the exposed tool
    # name from the Python function name unless told otherwise, so each
    # decorator below passes an explicit `name=` to expose the clean names
    # agents are meant to see.

    @mcp.tool(name="create_eyeball")
    def create_eyeball_tool(
        title: str,
        what_to_check: str,
        path: str | None = None,
        feature: str | None = None,
        priority: str = "normal",
        files: list[str] | None = None,
        html: str | None = None,
        role: str | None = None,
        paid: Annotated[bool, Strict()] = False,
        kind: Literal["check", "probe"] = "check",
        tier: str | None = None,
        duties: list[str] | None = None,
        checkout: str | None = None,
    ) -> dict:
        """File a visual-verification task for the human to eyeball in a browser.

        title: short name for the thing being checked
        what_to_check: one observable outcome, stated so a non-author can judge it.
              Markdown, rendered in the dashboard: numbered steps, the
              expected outcome in bold, values and labels in `code`.
        path: URL path on the running dev server, including any query needed
              to reach it. Omit only when supplying html.
        html: a complete, self-contained HTML document to host instead of
              pointing at the dev server. Use this when the thing is not
              routable yet, when the app refuses to be framed, or when
              reaching the page needs a login the human would have to do
              first. External CSS/fonts/scripts load; the document cannot
              make network calls of its own.
        feature: optional grouping label shared by related tasks
        priority: high | normal | low
        files: repo-relative paths this task covers
        role: the app role the human must be signed in as to judge this,
              from the project's declared roles. One role per task: when
              behaviour differs by role, file one task per role. Omit it
              when the check is the same for every role.
        tier: one of the project's declared tiers; one task per tier the
              check applies to; omit only when the check is the same on
              every tier.
        duties: the exact duties of the employee the human signs in as;
              never a role name the workplace invented. Not for projects
              that declare roles.
        paid: legacy alias for tier="paid", only for projects that declare
              no tiers; otherwise use tier.
        kind: "probe" for a task that steps around the UI — e.g. a request
              run from the browser's developer console — to confirm the
              backend refuses what the frontend never shows. A person runs
              it in a desktop browser; the screener never does. Default
              "check".
        checkout: when you work in a git worktree, its absolute path (your
              working directory), so branch and commit come from it.
        """
        return create_eyeball(
            start, title, path, what_to_check, feature, priority, files, html,
            role, paid, kind, tier, duties, checkout,
        )

    @mcp.tool(name="list_eyeballs")
    def list_eyeballs_tool(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
        role: str | None = None,
        tier: str | None = None,
        kind: Literal["check", "probe"] | None = None,
    ) -> list[dict]:
        """List eyeball tasks. With no arguments: failed, then pending, then screened.

        Use file_prefix before modifying a UI area to see what is already
        verified and what is still outstanding there.

        role filters to tasks filed for exactly that role (role-less tasks
        are not included).
        tier filters to tasks filed for exactly that tier.
        kind filters to "check" or "probe" tasks.
        """
        return list_eyeballs(
            start, status, feature, path_prefix, file_prefix, role, tier, kind
        )

    @mcp.tool(name="get_eyeball")
    def get_eyeball_tool(task_id: int) -> dict:
        """Fetch one eyeball task by id."""
        return get_eyeball(start, task_id)

    @mcp.tool(name="reopen_eyeball")
    def reopen_eyeball_tool(
        task_id: int, reason: str, html: str | None = None
    ) -> dict:
        """Return a failed or passed task to pending after changing the code.

        Use this after fixing a failure rather than filing a new task, so the
        history of what was wrong stays attached to the thing being checked.

        html: for a hosted-preview task, the corrected document. It is stored
              as a new version; the version the human already verdicted is
              kept, so they can compare the fix against what they rejected.
        """
        return reopen_eyeball(start, task_id, reason, html)

    @mcp.tool(name="update_eyeball")
    def update_eyeball_tool(
        task_id: int,
        title: str | None = None,
        path: str | None = None,
        what_to_check: str | None = None,
        feature: str | None = None,
        priority: str | None = None,
        files: list[str] | None = None,
        role: str | None = None,
        paid: Annotated[bool, Strict()] | None = None,
        kind: Literal["check", "probe"] | None = None,
        tier: str | None = None,
        duties: list[str] | None = None,
    ) -> dict:
        """Edit a task's descriptive fields. Cannot change status or notes.

        role="" clears the role; tier="" clears the tier; duties=[] clears
        the duties. kind switches a task between check and probe.
        tier: one of the project's declared tiers; one task per tier the
              check applies to; omit only when the check is the same on
              every tier.
        duties: the exact duties of the employee the human signs in as;
              never a role name the workplace invented.
        paid: legacy alias for tier="paid", only for projects without tiers.
        """
        fields = {
            k: v
            for k, v in {
                "title": title,
                "path": path,
                "what_to_check": what_to_check,
                "feature": feature,
                "priority": priority,
                "files": files,
                "role": role,
                "paid": paid,
                "kind": kind,
                "tier": tier,
                "duties": duties,
            }.items()
            if v is not None
        }
        return update_eyeball(start, task_id, **fields)

    @mcp.tool(name="declare_eyeball_dimensions")
    def declare_eyeball_dimensions_tool(
        tiers: list[str] | None = None,
        roles: list[str] | None = None,
        duties: dict[str, str | None] | None = None,
    ) -> dict:
        """Declare the project's tiers and who signs in, once the human agrees.

        Every argument you pass replaces that WHOLE list or map; one you
        leave out is kept as declared. Read .eyeball/config.json first and
        pass complete lists, or you drop values that verified tasks use.

        tiers: the subscription levels, lowest first (empty for none).
        roles: the app roles to file tasks under. Passing roles replaces
              the declared duties (and vice versa): a switch, refused while
              open tasks still use what would go.
        duties: duty name -> the lowest tier that has it (null only when
              the project has no tiers).
        Refused while a pending, screened or failed task uses a tier, role
        or duty that the new declaration drops; the error names the tasks.
        """
        return declare_eyeball_dimensions(start, tiers, roles, duties)

    @mcp.tool(name="archive_eyeball")
    def archive_eyeball_tool(task_id: int, reason: str) -> dict:
        """Permanently retire a task that no longer applies."""
        return archive_eyeball(start, task_id, reason)

    @mcp.tool(name="show_eyeball_file")
    def show_eyeball_file_tool(
        path: str, reason: str | None = None, checkout: str | None = None
    ) -> dict:
        """Show the owner a file or directory from this repo, read-only, in the eyeball dashboard and phone app. Use it when the owner asks to see a file, especially when they are away from this machine. path: repo-relative, git-tracked. reason: one short line saying why, shown above the file. checkout: when you work in a git worktree, its absolute path (your working directory); the file is read from there."""
        return show_eyeball_file(start, cwd, path, reason, checkout)

    @mcp.tool(name="open_interactive_command")
    def open_interactive_command_tool(
        command: str, reason: str | None = None, cwd: str | None = None
    ) -> dict:
        """Open a command for the owner to run, in a new eyeball dashboard terminal tab. Call it whenever you would otherwise print a command for them to copy and run on this machine: it needs their keyboard (sudo, passwords, logins, wizards, `git rebase -i`), you may not run it, it would end your own session, or they want to run it themselves. Do not use it for commands you can run yourself. Nothing runs until the owner presses Enter in the new tab. The result (exit status and output tail) arrives by itself; you can also read it with get_interactive_command. command: the exact shell command. reason: one short line saying why, shown to the owner. cwd: directory to run in, inside this repo or its worktrees (default: your working directory; relative paths resolve against it); for any other directory start the command with `cd /that/folder &&`. Works only when you run inside a dashboard terminal tab or chat."""
        return open_interactive_command(cwd_default, command, reason, cwd)

    @mcp.tool(name="get_interactive_command")
    def get_interactive_command_tool(handoff_id: str) -> dict:
        """Read the state and result of a command handed over with open_interactive_command: outcome (exit with status, cancelled, or closed), exit_status and the output tail once finished. Normally the result reaches you by itself; call this only to check or re-read it."""
        return get_interactive_command(handoff_id)

    return mcp
