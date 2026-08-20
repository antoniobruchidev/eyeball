import asyncio
import inspect
from pathlib import Path

import fastmcp
import pytest

from eyeball import config, screener_mcp, store
from eyeball.errors import ValidationError


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    return tmp_path


def _setup(repo):
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        task = store.create_task(conn, title="t", path="/p", what_to_check="w")
        batch = store.create_batch(conn, [task["id"]])
    finally:
        conn.close()
    return task, batch


def test_the_verdict_path_is_never_named_here():
    src = inspect.getsource(screener_mcp)
    assert "set_verdict" not in src, (
        "the screener report layer must never call the verdict path"
    )


def test_report_tool_records_and_applies(repo):
    task, batch = _setup(repo)
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_right", summary="renders fine",
    )
    assert result["applied"] is True
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_task(conn, task["id"])["status"] == store.SCREENED
    finally:
        conn.close()


def test_report_confined_to_the_batch(repo):
    task, batch = _setup(repo)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        other = store.create_task(conn, title="o", path="/o", what_to_check="w")
    finally:
        conn.close()
    with pytest.raises(ValidationError):
        screener_mcp.report_screening(
            repo, batch["id"], task_id=other["id"],
            verdict="looks_right", summary="s",
        )


def test_screenshots_move_from_batch_dir_to_evidence_dir(repo):
    task, batch = _setup(repo)
    out = screener_mcp.batch_dir(repo / ".eyeball", batch["id"])
    out.mkdir(parents=True)
    (out / "shot-1.png").write_bytes(b"\x89PNG fake")
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="overlap",
        findings=[{"text": "overlap at 375px", "screenshot": "shot-1.png"}],
    )
    dest = (repo / ".eyeball" / "screenings"
            / str(task["id"]) / str(result["id"]) / "shot-1.png")
    assert dest.exists()
    assert result["findings"][0]["screenshot"] == "shot-1.png"


def test_screenshot_names_cannot_traverse(repo):
    task, batch = _setup(repo)
    result = screener_mcp.report_screening(
        repo, batch["id"], task_id=task["id"],
        verdict="looks_wrong", summary="s",
        findings=[{"text": "f", "screenshot": "../../db.sqlite"}],
    )
    # A path that is not a plain existing file in the batch dir is dropped,
    # never followed.
    assert result["findings"][0]["screenshot"] is None


def test_build_server_exposes_only_the_screening_tools(repo):
    # The confinement claim: report + ensure_service, and nothing that
    # could ever touch a verdict.
    server = screener_mcp.build_server(repo, batch_id=1)
    import asyncio
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == {"report_screening", "ensure_service"}


def test_report_screening_over_a_real_fastmcp_tool_call(repo):
    """I1a: everything up to here calls `report_screening` as a plain
    Python function. A real batch instead drives it through FastMCP's own
    tool-call path (schema validation, JSON-RPC-shaped dispatch,
    serialization of the `findings: list[dict]` argument) — the exact
    path the Task 3 ledger left "unverified: check during manual smoke".
    `fastmcp.Client` talks to the server in-process, no stdio/subprocess,
    so this stays inside the suite's never-launch-a-real-process rule."""
    task, batch = _setup(repo)
    out = screener_mcp.batch_dir(repo / ".eyeball", batch["id"])
    out.mkdir(parents=True)
    (out / "shot-1.png").write_bytes(b"\x89PNG fake")

    server = screener_mcp.build_server(repo, batch["id"])

    async def go():
        client = fastmcp.Client(server)
        async with client:
            return await client.call_tool(
                "report_screening",
                {
                    "task_id": task["id"],
                    "verdict": "looks_wrong",
                    "summary": "overlap at narrow widths",
                    "findings": [
                        {"text": "overlap at 375px", "screenshot": "shot-1.png"},
                        {"text": "fine above 768px", "screenshot": None},
                    ],
                },
            )

    result = asyncio.run(go())
    assert result.is_error is False
    data = result.data
    assert data["verdict"] == "looks_wrong"
    assert data["findings"][0]["screenshot"] == "shot-1.png"
    assert data["findings"][1]["screenshot"] is None

    # It really landed in the store, and the screenshot really moved off
    # the batch's scratch dir into the screening's evidence dir — the
    # same two things the plain-function test already checks, now proven
    # reachable through the tool-call surface a real batch actually uses.
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        stored = store.get_screening(conn, data["id"])
        assert stored["verdict"] == "looks_wrong"
        assert stored["findings"][0]["screenshot"] == "shot-1.png"
    finally:
        conn.close()
    dest = (repo / ".eyeball" / "screenings"
            / str(task["id"]) / str(data["id"]) / "shot-1.png")
    assert dest.exists()
    assert not (out / "shot-1.png").exists()


def _services_transport(states):
    """A fake dashboard: 202 on start, then /api/services states in order."""
    import httpx
    seen = {"start_headers": None, "polls": 0}

    def handler(request):
        if request.url.path.endswith("/start"):
            seen["start_headers"] = dict(request.headers)
            return httpx.Response(202, json={"name": "web", "state": "down"})
        state = states[min(seen["polls"], len(states) - 1)]
        seen["polls"] += 1
        return httpx.Response(200, json={
            "services": [{"name": "web", "state": state, "failure": None}],
            "error": None,
        })

    return httpx.MockTransport(handler), seen


def test_ensure_service_starts_and_waits_for_up(repo):
    import httpx
    transport, seen = _services_transport(["starting", "up"])
    client = httpx.Client(transport=transport)
    out = screener_mcp.ensure_service(
        "web", 7317, client=client, poll_seconds=0, timeout=5,
    )
    assert out["state"] == "up"
    # The start went through the dashboard's own guarded route, honestly:
    # a human's dispatch click is what authorized it.
    assert seen["start_headers"]["x-eyeball-dashboard"] == "1"


def test_ensure_service_reports_a_service_that_dies(repo):
    import httpx
    transport, _ = _services_transport(["starting", "exited"])
    client = httpx.Client(transport=transport)
    out = screener_mcp.ensure_service(
        "web", 7317, client=client, poll_seconds=0, timeout=5,
    )
    assert out["state"] == "exited"


def test_ensure_service_times_out_rather_than_hanging(repo):
    import httpx
    transport, _ = _services_transport(["starting"])
    client = httpx.Client(transport=transport)
    out = screener_mcp.ensure_service(
        "web", 7317, client=client, poll_seconds=0, timeout=0,
    )
    assert out["state"] == "starting"
    assert out["timed_out"] is True


def test_build_server_with_a_dashboard_port_exposes_both_tools(repo):
    server = screener_mcp.build_server(repo, batch_id=1, dashboard_port=7317)
    import asyncio
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == {"report_screening", "ensure_service"}
