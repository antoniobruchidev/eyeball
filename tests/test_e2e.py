import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from eyeball import api, cli, config, mcp_server, store
from eyeball.install import setup


def test_init_to_verdict_to_digest(tmp_path, monkeypatch, capsys):
    # 1. A human sets the repo up.
    setup.run_init(tmp_path)

    # 2. An agent files a task through the MCP implementation.
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path,
        title="Cart badge live-updates",
        path="/cart",
        what_to_check="Badge count increases without a page refresh",
        files=["src/cart/Badge.tsx"],
    )

    # 3. The human sees it in the dashboard and fails it.
    client = TestClient(
        api.create_app(tmp_path / ".eyeball"), headers={api.DASHBOARD_HEADER: "1"}
    )
    listed = client.get("/api/tasks").json()
    assert [t["id"] for t in listed["tasks"]] == [task["id"]]

    response = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "fail", "note": "badge only updates after refresh"},
    )
    assert response.status_code == 200

    # 4. A fresh session's digest surfaces the failure.
    monkeypatch.chdir(tmp_path)
    assert cli.main(["digest"]) == 0
    out = capsys.readouterr().out
    assert "1 FAILED" in out
    assert "badge only updates after refresh" in out

    # 5. The agent fixes it and reopens; the digest flips back to pending.
    mcp_server.TOOL_IMPLS["reopen_eyeball"](
        tmp_path, task["id"], reason="badge now subscribes to the cart store"
    )
    capsys.readouterr()
    assert cli.main(["digest"]) == 0
    out = capsys.readouterr().out
    assert "0 FAILED awaiting fix, 1 pending review." in out

    # 6. The human passes it; the digest goes silent.
    client.post(f"/api/tasks/{task['id']}/verdict", json={"verdict": "pass"})
    capsys.readouterr()
    assert cli.main(["digest"]) == 0
    assert capsys.readouterr().out == ""


def test_agent_cannot_reach_a_passing_verdict_by_any_mcp_tool(tmp_path):
    setup.run_init(tmp_path)
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path="/p", what_to_check="w"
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


def test_mcp_subprocess_starts(tmp_path):
    """The stdio server must at least import and boot inside a real repo."""
    setup.run_init(tmp_path)
    proc = subprocess.Popen(
        [sys.executable, "-m", "eyeball.cli", "mcp"],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        try:
            _, stderr = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            pass  # still running after 3s means it booted successfully
        else:
            assert proc.returncode in (0, None), stderr
    finally:
        proc.kill()
        proc.communicate()
