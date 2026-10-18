"""MCP tools for coding agents.

Deliberately absent: any way to mark a task passed. Verification is the
human's exclusive act, recorded through the dashboard. The store layer
enforces this independently, so this module simply never reaches for it.

(Do not name that store function anywhere in this file — a test asserts the
string does not appear here, which is what keeps the omission deliberate
rather than accidental.)
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastmcp import FastMCP
from pydantic import Strict

from . import config, gitctx, store
from .errors import ValidationError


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
) -> dict:
    role = _declared_role(start, role)
    branch, commit_sha = gitctx.capture(start)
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
            tier="paid" if paid else None,
            kind=kind,
        )


def list_eyeballs(
    start: Path,
    status: str | None = None,
    feature: str | None = None,
    path_prefix: str | None = None,
    file_prefix: str | None = None,
    role: str | None = None,
    paid: bool | None = None,
    kind: str | None = None,
) -> list[dict]:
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
            tier="paid" if paid else None,
            kind=kind,
        )
    if paid is False:
        tasks = [t for t in tasks if not t["paid"]]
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
    if "role" in fields:
        fields["role"] = _declared_role(start, fields["role"])
    with _open(start) as conn:
        if "paid" in fields:
            # Alias for tier="paid"; Task 3 replaces this with real tiers.
            paid = fields.pop("paid")
            if paid:
                fields["tier"] = "paid"
            elif store.get_task(conn, task_id)["tier"] == "paid":
                fields["tier"] = None
        return store.update_task(conn, task_id, **fields)


def archive_eyeball(start: Path, task_id: int, reason: str) -> dict:
    with _open(start) as conn:
        return store.archive_task(conn, task_id, reason)


TOOL_IMPLS = {
    "create_eyeball": create_eyeball,
    "list_eyeballs": list_eyeballs,
    "get_eyeball": get_eyeball,
    "reopen_eyeball": reopen_eyeball,
    "update_eyeball": update_eyeball,
    "archive_eyeball": archive_eyeball,
}


def build_server(start: Path) -> FastMCP:
    start = Path(start)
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
        paid: true when the check concerns a feature only a paid tier of
              the app has, so it must be judged on a paid account. When
              behaviour differs between free and paid, file one task per
              tier. Leave false when the check is the same on every tier.
        kind: "probe" for a task that steps around the UI — e.g. a request
              run from the browser's developer console — to confirm the
              backend refuses what the frontend never shows. A person runs
              it in a desktop browser; the screener never does. Default
              "check".
        """
        return create_eyeball(
            start, title, path, what_to_check, feature, priority, files, html,
            role, paid, kind,
        )

    @mcp.tool(name="list_eyeballs")
    def list_eyeballs_tool(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
        role: str | None = None,
        paid: Annotated[bool, Strict()] | None = None,
        kind: Literal["check", "probe"] | None = None,
    ) -> list[dict]:
        """List eyeball tasks. With no arguments: failed first, then pending.

        Use file_prefix before modifying a UI area to see what is already
        verified and what is still outstanding there.

        role filters to tasks filed for exactly that role (role-less tasks
        are not included).
        paid filters to paid-tier (true) or other (false) tasks.
        kind filters to "check" or "probe" tasks.
        """
        return list_eyeballs(
            start, status, feature, path_prefix, file_prefix, role, paid, kind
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
    ) -> dict:
        """Edit a task's descriptive fields. Cannot change status or notes.

        role="" clears the role. kind switches a task between check and probe.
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
            }.items()
            if v is not None
        }
        return update_eyeball(start, task_id, **fields)

    @mcp.tool(name="archive_eyeball")
    def archive_eyeball_tool(task_id: int, reason: str) -> dict:
        """Permanently retire a task that no longer applies."""
        return archive_eyeball(start, task_id, reason)

    return mcp
