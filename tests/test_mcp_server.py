import subprocess
from pathlib import Path

import pytest

from eyeball import config, mcp_server, store


@pytest.fixture
def project(tmp_path):
    def run(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    run("init", "-b", "main")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("hello")
    run("add", "-A")
    run("commit", "-m", "first")
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    return tmp_path


@pytest.fixture
def tools(project):
    server = mcp_server.build_server(project)
    return {name: fn for name, fn in mcp_server.TOOL_IMPLS.items()}, project


def test_exposes_exactly_the_six_tools(project):
    mcp_server.build_server(project)
    assert set(mcp_server.TOOL_IMPLS) == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
    }


def test_no_tool_can_set_passed(project):
    src = Path(mcp_server.__file__).read_text()
    assert "set_verdict" not in src, "the MCP layer must never call store.set_verdict"


def test_create_captures_git_context(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project,
        title="Cart badge",
        path="/cart",
        what_to_check="Badge updates without a refresh",
    )
    assert task["branch"] == "main"
    assert len(task["commit_sha"]) == 40
    assert task["status"] == "pending"


def test_create_works_outside_a_git_repo(tmp_path):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    mcp_server.build_server(tmp_path)
    task = mcp_server.TOOL_IMPLS["create_eyeball"](
        tmp_path, title="t", path="/p", what_to_check="w"
    )
    assert task["branch"] is None


def test_list_defaults_to_failed_then_pending(tools):
    impls, project = tools
    impls["create_eyeball"](project, title="a", path="/a", what_to_check="w")
    assert [t["title"] for t in impls["list_eyeballs"](project)] == ["a"]


def test_reopen_returns_a_failed_task_to_pending(tools):
    impls, project = tools
    task = impls["create_eyeball"](project, title="a", path="/a", what_to_check="w")
    conn = store.connect(config.db_path(project / ".eyeball"))
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    conn.close()
    out = impls["reopen_eyeball"](project, task["id"], reason="fixed it")
    assert out["status"] == "pending"


def test_missing_eyeball_dir_names_the_fix(tmp_path):
    from eyeball.errors import NotFound

    mcp_server.build_server(tmp_path)
    with pytest.raises(NotFound, match="eyeball init"):
        mcp_server.TOOL_IMPLS["list_eyeballs"](tmp_path)


def test_only_store_imports_sqlite3():
    src_dir = Path(store.__file__).parent
    offenders = [
        p.name
        for p in src_dir.rglob("*.py")
        if p.name != "store.py" and "import sqlite3" in p.read_text()
    ]
    assert offenders == [], f"only store.py may import sqlite3, found: {offenders}"


def test_exposed_tool_names_are_exactly_the_six():
    import asyncio

    server = mcp_server.build_server(Path("."))
    tool_names = {t.name for t in asyncio.run(server.list_tools())}
    assert tool_names == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
    }


def test_create_with_html_publishes_version_one(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project,
        title="Isolated badge component",
        path=None,
        what_to_check="Badge renders at 24px with the count centred",
        html="<!doctype html><h1>badge</h1>",
    )
    assert task["path"] == "(hosted preview)"
    assert [p["version"] for p in impls["get_eyeball"](
        project, task["id"])["previews"]] == [1]


def test_create_without_html_still_requires_a_path(tools):
    impls, project = tools
    from eyeball.errors import ValidationError

    with pytest.raises(ValidationError):
        impls["create_eyeball"](
            project, title="t", path=None, what_to_check="w"
        )


def test_reopen_with_html_appends_a_version(tools):
    impls, project = tools
    task = impls["create_eyeball"](
        project, title="t", path=None, what_to_check="w", html="<h1>v1</h1>"
    )
    conn = store.connect(config.db_path(project / ".eyeball"))
    store.set_verdict(conn, task["id"], "fail", note="wrong", actor="human")
    conn.close()
    impls["reopen_eyeball"](project, task["id"], reason="fixed", html="<h1>v2</h1>")
    assert [p["version"] for p in impls["get_eyeball"](
        project, task["id"])["previews"]] == [1, 2]


from eyeball.errors import ValidationError


def _declare(project, roles):
    config.save(project / ".eyeball", {"roles": roles})


def test_create_files_under_the_declared_spelling(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    task = impls["create_eyeball"](project, "t", "/x", "look", role=" Admin ")
    assert task["role"] == "admin"


def test_an_unknown_role_is_refused_naming_the_valid_ones(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    with pytest.raises(ValidationError, match="declared roles: guest, admin"):
        impls["create_eyeball"](project, "t", "/x", "look", role="root")


def test_any_role_is_refused_when_none_are_declared(tools):
    impls, project = tools
    with pytest.raises(ValidationError, match="declares no roles"):
        impls["create_eyeball"](project, "t", "/x", "look", role="admin")


def test_a_role_less_task_needs_no_declaration(tools):
    impls, project = tools
    assert impls["create_eyeball"](project, "t", "/x", "look")["role"] is None


def test_update_sets_validates_and_clears_the_role(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    tid = impls["create_eyeball"](project, "t", "/x", "look")["id"]
    assert impls["update_eyeball"](project, tid, role="GUEST")["role"] == "guest"
    with pytest.raises(ValidationError, match="unknown role"):
        impls["update_eyeball"](project, tid, role="root")
    assert impls["update_eyeball"](project, tid, role="")["role"] is None


def test_a_removed_role_can_still_be_cleared(tools):
    impls, project = tools
    _declare(project, ["admin"])
    tid = impls["create_eyeball"](project, "t", "/x", "look", role="admin")["id"]
    _declare(project, [])
    assert impls["update_eyeball"](project, tid, role="")["role"] is None


def test_list_filters_by_exact_role(tools):
    impls, project = tools
    _declare(project, ["guest", "admin"])
    admin = impls["create_eyeball"](project, "a", "/x", "look", role="admin")["id"]
    impls["create_eyeball"](project, "b", "/x", "look")
    assert [t["id"] for t in impls["list_eyeballs"](project, role="admin")] == [admin]


def test_paid_flows_through_create_update_and_list(tools):
    impls, project = tools
    paid = impls["create_eyeball"](project, "p", "/x", "look", paid=True)
    free = impls["create_eyeball"](project, "f", "/x", "look")
    assert paid["paid"] is True and free["paid"] is False
    assert [t["id"] for t in impls["list_eyeballs"](project, paid=True)] == [paid["id"]]
    assert impls["update_eyeball"](project, free["id"], paid=True)["paid"] is True


def test_role_and_paid_are_parameters_of_the_exposed_tools():
    import asyncio

    server = mcp_server.build_server(Path("."))
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    for name in ("create_eyeball", "update_eyeball", "list_eyeballs"):
        for param in ("role", "paid"):
            assert param in tools[name].parameters["properties"], (name, param)


def test_list_canonicalises_the_role_filter_but_still_lists_undeclared(tools):
    impls, project = tools
    _declare(project, ["admin"])
    impls["create_eyeball"](project, "t", "/x", "look", role="admin")
    with mcp_server._open(project) as conn:
        store.create_task(conn, title="o", path="/o", what_to_check="w", role="old")
    assert len(impls["list_eyeballs"](project, role="Admin ")) == 1
    found = impls["list_eyeballs"](project, role="old")
    assert [t["title"] for t in found] == ["o"]


def _call(project, name, args):
    import asyncio

    from fastmcp import Client

    async def go():
        async with Client(mcp_server.build_server(project)) as c:
            return await c.call_tool(name, args)

    return asyncio.run(go())


def test_paid_is_strict_through_the_real_mcp_path(project):
    base = {"title": "t", "path": "/x", "what_to_check": "look"}
    for bad in ("true", 1):
        with pytest.raises(Exception):
            _call(project, "create_eyeball", {**base, "paid": bad})
    with mcp_server._open(project) as conn:
        assert not store.list_tasks(conn)
    _call(project, "create_eyeball", {**base, "paid": True})
    with mcp_server._open(project) as conn:
        tasks = store.list_tasks(conn)
    assert len(tasks) == 1 and tasks[0]["paid"] is True


def test_kind_flows_through_create_update_and_list(tools):
    impls, project = tools
    probe = impls["create_eyeball"](project, "p", "/x", "look", kind="probe")
    check = impls["create_eyeball"](project, "c", "/x", "look")
    assert probe["kind"] == "probe" and check["kind"] == "check"
    assert [t["id"] for t in impls["list_eyeballs"](project, kind="probe")] == [probe["id"]]
    assert impls["update_eyeball"](project, check["id"], kind="probe")["kind"] == "probe"


def test_kind_is_strict_through_the_real_mcp_path(project):
    base = {"title": "t", "path": "/x", "what_to_check": "look"}
    for bad in ("Probe", "hack"):
        with pytest.raises(Exception):
            _call(project, "create_eyeball", {**base, "kind": bad})
    with mcp_server._open(project) as conn:
        assert not store.list_tasks(conn)
    _call(project, "create_eyeball", {**base, "kind": "probe"})
    with mcp_server._open(project) as conn:
        tasks = store.list_tasks(conn)
    assert [t["kind"] for t in tasks] == ["probe"]
