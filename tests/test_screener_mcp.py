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


def test_build_server_exposes_exactly_one_tool(repo):
    server = screener_mcp.build_screener_server(repo, batch_id=1)
    tool_names = {t.name for t in asyncio.run(server.list_tools())}
    assert tool_names == {"report_screening"}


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
