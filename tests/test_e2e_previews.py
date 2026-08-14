import asyncio

from fastapi.testclient import TestClient

from eyeball import api, config, mcp_server, preview_app, store
from eyeball.install import setup


def test_calling_the_registered_tool_files_the_task_you_asked_for(tmp_path):
    """Goes through FastMCP's own dispatch, not TOOL_IMPLS.

    `create_eyeball_tool` reorders its parameters for the agent-facing
    signature (title, what_to_check, path=None, …) and forwards them
    *positionally* to `create_eyeball(start, title, path, what_to_check, …)`.
    Nothing else in the suite invokes a registered tool, so a future
    reordering would swap two arguments with every test still green — the
    gap between "the registry has the right names" and "calling those names
    does the right thing".
    """
    setup.run_init(tmp_path)
    server = mcp_server.build_server(tmp_path)

    result = asyncio.run(
        server.call_tool(
            "create_eyeball",
            {
                "title": "Isolated badge",
                "what_to_check": "Badge renders at 24px with the count centred",
                "html": "<!doctype html><h1>badge</h1>",
                "feature": "checkout",
                "priority": "high",
                "files": ["web/src/Badge.tsx"],
            },
        )
    )
    task = result.structured_content

    # Each field asserted against the value it was given: a positional swap
    # between title, what_to_check and path is exactly what this catches.
    assert task["title"] == "Isolated badge"
    assert task["what_to_check"] == "Badge renders at 24px with the count centred"
    assert task["path"] == mcp_server.PREVIEW_PATH_LABEL
    assert task["feature"] == "checkout"
    assert task["priority"] == "high"
    assert task["files"] == ["web/src/Badge.tsx"]
    assert task["status"] == store.PENDING

    conn = store.connect(config.db_path(tmp_path / ".eyeball"))
    try:
        assert [p["version"] for p in store.list_previews(conn, task["id"])] == [1]
        assert "badge" in store.get_preview(conn, task["id"])["html"]
    finally:
        conn.close()


def test_publish_verdict_republish_keeps_the_verified_version(tmp_path):
    setup.run_init(tmp_path)
    eyeball_dir = tmp_path / ".eyeball"
    mcp_server.build_server(tmp_path)

    # 1. The agent files a task with a hosted document.
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path,
        title="Isolated badge",
        path=None,
        what_to_check="Badge renders at 24px with the count centred",
        html="<!doctype html><h1 id=v>one</h1>",
    )

    # 2. The preview server serves it, isolated.
    previews = TestClient(
        preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    )
    first = previews.get(f"/p/{task['id']}")
    assert "one" in first.text
    assert "connect-src 'none'" in first.headers["content-security-policy"]

    # 3. The human passes it from the dashboard.
    dashboard = TestClient(api.create_app(eyeball_dir))
    r = dashboard.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "pass"},
        headers={api.DASHBOARD_HEADER: "1"},
    )
    assert r.status_code == 200
    verdicted_preview_id = r.json()["verdict_preview_id"]
    assert verdicted_preview_id is not None

    # 4. The agent changes it and republishes.
    mcp_server.TOOL_IMPLS["reopen_eyeball"](
        tmp_path, task["id"], reason="restyled it", html="<!doctype html><h1 id=v>two</h1>"
    )

    # 5. The record of what was verified must not have moved.
    conn = store.connect(config.db_path(eyeball_dir))
    try:
        stored = store.get_task(conn, task["id"])
        assert stored["verdict_preview_id"] == verdicted_preview_id
        judged = store.get_preview(conn, task["id"], 1)
        assert judged["id"] == verdicted_preview_id
        assert "one" in judged["html"]
        assert store.get_preview(conn, task["id"])["html"].count("two") == 1
    finally:
        conn.close()

    # And the newest version is what a fresh viewer sees.
    assert "two" in previews.get(f"/p/{task['id']}").text
    assert "one" in previews.get(f"/p/{task['id']}/1").text


def test_passing_while_viewing_an_older_version_records_that_version(tmp_path):
    """The fix loop, with the human comparing against what they rejected.

    Two versions exist, the human is looking at v1 in the version bar, and
    they pass. The dashboard sends the version it is showing, so the
    archive records v1 — the document that was actually on screen — not the
    newest one the agent happened to publish.
    """
    setup.run_init(tmp_path)
    eyeball_dir = tmp_path / ".eyeball"

    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path=None, what_to_check="w", html="<h1>one</h1>"
    )
    mcp_server.TOOL_IMPLS["reopen_eyeball"](
        tmp_path, task["id"], reason="tried something else", html="<h1>two</h1>"
    )

    # What the human is looking at, served by the preview app.
    previews = TestClient(
        preview_app.create_preview_app(eyeball_dir, dashboard_port=7317)
    )
    assert "one" in previews.get(f"/p/{task['id']}/1").text

    dashboard = TestClient(api.create_app(eyeball_dir))
    r = dashboard.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "pass", "preview_version": 1},
        headers={api.DASHBOARD_HEADER: "1"},
    )
    assert r.status_code == 200

    conn = store.connect(config.db_path(eyeball_dir))
    try:
        pinned = store.get_preview(conn, task["id"], 1)
        assert r.json()["verdict_preview_id"] == pinned["id"]
        assert "one" in pinned["html"]
    finally:
        conn.close()


def test_no_mcp_tool_can_pass_a_hosted_preview_task(tmp_path):
    setup.run_init(tmp_path)
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path=None, what_to_check="w", html="<h1>x</h1>"
    )
    for name, fn in mcp_server.TOOL_IMPLS.items():
        if name in ("create_eyeball", "list_eyeballs", "get_eyeball"):
            continue
        try:
            fn(tmp_path, task["id"], reason="trying to sneak a pass through")
        except Exception:
            pass
    conn = store.connect(config.db_path(tmp_path / ".eyeball"))
    try:
        assert store.get_task(conn, task["id"])["status"] != store.PASSED
    finally:
        conn.close()
