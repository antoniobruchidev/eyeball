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

from fastmcp import FastMCP

from . import config, gitctx, store


@contextmanager
def _open(start: Path):
    eyeball_dir = config.require_dir(start)
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        yield conn
    finally:
        conn.close()


def create_eyeball(
    start: Path,
    title: str,
    path: str,
    what_to_check: str,
    feature: str | None = None,
    priority: str = "normal",
    files: list[str] | None = None,
) -> dict:
    branch, commit_sha = gitctx.capture(start)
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
        )


def list_eyeballs(
    start: Path,
    status: str | None = None,
    feature: str | None = None,
    path_prefix: str | None = None,
    file_prefix: str | None = None,
) -> list[dict]:
    with _open(start) as conn:
        return store.list_tasks(
            conn,
            status=status,
            feature=feature,
            path_prefix=path_prefix,
            file_prefix=file_prefix,
        )


def get_eyeball(start: Path, task_id: int) -> dict:
    with _open(start) as conn:
        return store.get_task(conn, task_id)


def reopen_eyeball(start: Path, task_id: int, reason: str) -> dict:
    with _open(start) as conn:
        return store.reopen_task(conn, task_id, reason)


def update_eyeball(start: Path, task_id: int, **fields) -> dict:
    with _open(start) as conn:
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
        path: str,
        what_to_check: str,
        feature: str | None = None,
        priority: str = "normal",
        files: list[str] | None = None,
    ) -> dict:
        """File a visual-verification task for the human to eyeball in a browser.

        title: short name for the thing being checked
        path: URL path to navigate to, including any query needed to reach it
        what_to_check: one observable outcome, stated so a non-author can judge it
        feature: optional grouping label shared by related tasks
        priority: high | normal | low
        files: repo-relative paths this task covers
        """
        return create_eyeball(
            start, title, path, what_to_check, feature, priority, files
        )

    @mcp.tool(name="list_eyeballs")
    def list_eyeballs_tool(
        status: str | None = None,
        feature: str | None = None,
        path_prefix: str | None = None,
        file_prefix: str | None = None,
    ) -> list[dict]:
        """List eyeball tasks. With no arguments: failed first, then pending.

        Use file_prefix before modifying a UI area to see what is already
        verified and what is still outstanding there.
        """
        return list_eyeballs(start, status, feature, path_prefix, file_prefix)

    @mcp.tool(name="get_eyeball")
    def get_eyeball_tool(task_id: int) -> dict:
        """Fetch one eyeball task by id."""
        return get_eyeball(start, task_id)

    @mcp.tool(name="reopen_eyeball")
    def reopen_eyeball_tool(task_id: int, reason: str) -> dict:
        """Return a failed or passed task to pending after changing the code.

        Use this after fixing a failure rather than filing a new task, so the
        history of what was wrong stays attached to the thing being checked.
        """
        return reopen_eyeball(start, task_id, reason)

    @mcp.tool(name="update_eyeball")
    def update_eyeball_tool(
        task_id: int,
        title: str | None = None,
        path: str | None = None,
        what_to_check: str | None = None,
        feature: str | None = None,
        priority: str | None = None,
        files: list[str] | None = None,
    ) -> dict:
        """Edit a task's descriptive fields. Cannot change status or notes."""
        fields = {
            k: v
            for k, v in {
                "title": title,
                "path": path,
                "what_to_check": what_to_check,
                "feature": feature,
                "priority": priority,
                "files": files,
            }.items()
            if v is not None
        }
        return update_eyeball(start, task_id, **fields)

    @mcp.tool(name="archive_eyeball")
    def archive_eyeball_tool(task_id: int, reason: str) -> dict:
        """Permanently retire a task that no longer applies."""
        return archive_eyeball(start, task_id, reason)

    return mcp
