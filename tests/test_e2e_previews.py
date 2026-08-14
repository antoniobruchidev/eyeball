from fastapi.testclient import TestClient

from eyeball import api, config, mcp_server, preview_app, store
from eyeball.install import setup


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
