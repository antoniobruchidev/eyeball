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


def test_exposes_exactly_the_seven_tools(project):
    mcp_server.build_server(project)
    assert set(mcp_server.TOOL_IMPLS) == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
        "declare_eyeball_dimensions", "show_eyeball_file",
        "open_interactive_command", "get_interactive_command",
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


def test_exposed_tool_names_are_exactly_the_seven():
    import asyncio

    server = mcp_server.build_server(Path("."))
    tool_names = {t.name for t in asyncio.run(server.list_tools())}
    assert tool_names == {
        "create_eyeball", "list_eyeballs", "get_eyeball",
        "reopen_eyeball", "update_eyeball", "archive_eyeball",
        "declare_eyeball_dimensions", "show_eyeball_file",
        "open_interactive_command", "get_interactive_command",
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
    assert [t["id"] for t in impls["list_eyeballs"](project, tier="paid")] == [paid["id"]]
    assert impls["update_eyeball"](project, free["id"], paid=True)["paid"] is True


def test_role_and_paid_are_parameters_of_the_exposed_tools():
    import asyncio

    server = mcp_server.build_server(Path("."))
    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    for name in ("create_eyeball", "update_eyeball", "list_eyeballs"):
        for param in ("role", "tier"):
            assert param in tools[name].parameters["properties"], (name, param)
    for name in ("create_eyeball", "update_eyeball"):
        for param in ("paid", "duties"):
            assert param in tools[name].parameters["properties"], (name, param)
    assert "declare_eyeball_dimensions" in tools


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


# --- tiers and duties -------------------------------------------------------

TIERS = ["free", "extra", "pro", "max"]
DUTIES = {"browse": "free", "coaching": "pro", "audit": "max"}


def _tiered(project, duties=DUTIES):
    config.save(project / ".eyeball", {"tiers": TIERS, "duties": duties})


def _make(impls, project, **kw):
    return impls["create_eyeball"](project, "t", "/x", "look", **kw)


def test_unknown_tier_is_refused_listing_the_declared_ones(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(
        ValidationError, match="unknown tier 'gold' — declared tiers: free, extra, pro, max"
    ):
        _make(impls, project, tier="gold")


def test_tier_and_duty_spelling_is_normalised(tools):
    impls, project = tools
    _tiered(project)
    task = _make(impls, project, tier=" PRO ", duties=["COACHING", "Browse"])
    assert task["tier"] == "pro"
    assert task["duties"] == ["browse", "coaching"]


def test_unknown_duty_is_refused_listing_the_declared_ones(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(ValidationError, match="unknown duty 'fly'.*browse, coaching, audit"):
        _make(impls, project, tier="max", duties=["fly"])


def test_a_duty_below_its_tier_is_refused(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(
        ValidationError, match="coaching does not exist on extra; it starts at pro"
    ):
        _make(impls, project, tier="extra", duties=["coaching"])
    assert _make(impls, project, tier="pro", duties=["coaching"])["tier"] == "pro"


def test_no_tier_with_a_duty_above_the_lowest_tier_is_refused(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(ValidationError, match="name a tier"):
        _make(impls, project, duties=["coaching"])
    assert _make(impls, project, duties=["browse"])["tier"] is None


def test_update_checks_the_new_tier_against_the_stored_duties(tools):
    impls, project = tools
    _tiered(project)
    tid = _make(impls, project, tier="pro", duties=["coaching"])["id"]
    with pytest.raises(ValidationError, match="coaching does not exist on extra"):
        impls["update_eyeball"](project, tid, tier="extra")
    with pytest.raises(ValidationError, match="name a tier"):
        impls["update_eyeball"](project, tid, tier="")
    out = impls["update_eyeball"](project, tid, tier="max", duties=["audit"])
    assert (out["tier"], out["duties"]) == ("max", ["audit"])
    assert impls["update_eyeball"](project, tid, duties=[])["duties"] is None


def test_role_and_duties_together_are_refused(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(ValidationError, match="role.*duties|duties.*role"):
        _make(impls, project, role="admin", duties=["browse"])


def test_duties_in_a_roles_repo_and_roles_in_a_duties_repo_are_refused(tools):
    impls, project = tools
    _declare(project, ["admin"])
    with pytest.raises(ValidationError, match="declares roles"):
        _make(impls, project, duties=["browse"])
    config.save(project / ".eyeball", {"roles": [], "duties": {"browse": None}})
    with pytest.raises(ValidationError, match="declares no roles"):
        _make(impls, project, role="admin")
    assert _make(impls, project, duties=["BROWSE"])["duties"] == ["browse"]


def test_paid_alias_is_implicit_tier_paid_without_a_declaration(tools):
    impls, project = tools
    task = _make(impls, project, paid=True)
    assert task["tier"] == "paid" and task["paid"] is True
    assert impls["update_eyeball"](project, task["id"], paid=False)["tier"] is None
    assert impls["update_eyeball"](project, task["id"], paid=True)["tier"] == "paid"


def test_explicit_tier_without_declared_tiers_says_to_declare_first(tools):
    impls, project = tools
    with pytest.raises(ValidationError, match="declare_eyeball_dimensions"):
        _make(impls, project, tier="pro")
    with pytest.raises(ValidationError, match="no tiers"):
        _make(impls, project, tier="paid", paid=True)


def test_paid_alias_is_refused_when_tiers_are_declared(tools):
    impls, project = tools
    _tiered(project)
    with pytest.raises(ValidationError, match="use tier"):
        _make(impls, project, paid=True)
    tid = _make(impls, project)["id"]
    with pytest.raises(ValidationError, match="use tier"):
        impls["update_eyeball"](project, tid, paid=True)


def test_list_filters_by_tier_using_the_declared_spelling(tools):
    impls, project = tools
    _tiered(project)
    pro = _make(impls, project, tier="pro")["id"]
    _make(impls, project, tier="max")
    assert [t["id"] for t in impls["list_eyeballs"](project, tier="PRO")] == [pro]


def _declare_dims(project, **kw):
    return mcp_server.TOOL_IMPLS["declare_eyeball_dimensions"](project, **kw)


def test_declare_writes_the_config(tools):
    _, project = tools
    out = _declare_dims(project, tiers=TIERS, duties=DUTIES)
    assert out["tiers"] == TIERS and out["duties"] == DUTIES
    assert config.load(project / ".eyeball")["tiers"] == TIERS


def test_declare_refuses_to_drop_what_open_tasks_use_naming_them(tools):
    impls, project = tools
    _tiered(project)
    pending = _make(impls, project, tier="max", duties=["audit"])["id"]
    with pytest.raises(ValidationError, match=rf"tier 'max'.*#{pending}"):
        _declare_dims(project, tiers=["free", "pro"], duties={"browse": "free"})
    with pytest.raises(ValidationError, match=rf"duty 'audit'.*#{pending}"):
        _declare_dims(project, tiers=TIERS, duties={"browse": "free", "coaching": "pro"})
    assert config.load(project / ".eyeball")["tiers"] == TIERS


@pytest.mark.parametrize("status", ["screened", "failed"])
def test_declare_counts_screened_and_failed_as_in_use(tools, status):
    impls, project = tools
    _tiered(project)
    tid = _make(impls, project, tier="max")["id"]
    with mcp_server._open(project) as conn:
        conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, tid))
        conn.commit()
    with pytest.raises(ValidationError, match=rf"#{tid}"):
        _declare_dims(project, tiers=["free", "pro"], duties={"browse": "free"})


@pytest.mark.parametrize("status", ["passed", "archived"])
def test_declare_ignores_passed_and_archived_tasks(tools, status):
    impls, project = tools
    _tiered(project)
    tid = _make(impls, project, tier="max", duties=["audit"])["id"]
    with mcp_server._open(project) as conn:
        conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, tid))
        conn.commit()
    out = _declare_dims(project, tiers=["free", "pro"], duties={"browse": "free"})
    assert out["tiers"] == ["free", "pro"]


def test_declare_refuses_removing_a_role_in_use(tools):
    impls, project = tools
    _declare(project, ["admin", "guest"])
    tid = _make(impls, project, role="guest")["id"]
    with pytest.raises(ValidationError, match=rf"role 'guest'.*#{tid}"):
        _declare_dims(project, tiers=[], roles=["admin"])
    assert _declare_dims(project, tiers=[], roles=["admin", "guest"])["roles"] == [
        "admin", "guest",
    ]


def test_switching_roles_to_duties_is_refused_while_open_tasks_have_a_role(tools):
    impls, project = tools
    _declare(project, ["admin"])
    tid = _make(impls, project, role="admin")["id"]
    with pytest.raises(
        ValidationError, match=rf"role 'admin'.*#{tid}.*update_eyeball"
    ) as err:
        _declare_dims(project, tiers=[], duties={"browse": None})
    assert "archive" not in str(err.value)
    impls["update_eyeball"](project, tid, role="")
    out = _declare_dims(project, tiers=[], duties={"browse": None})
    assert out["roles"] == [] and out["duties"] == {"browse": None}


def test_switching_duties_to_roles_is_refused_while_open_tasks_have_duties(tools):
    impls, project = tools
    config.save(project / ".eyeball", {"duties": {"browse": None}})
    tid = _make(impls, project, duties=["browse"])["id"]
    with pytest.raises(ValidationError, match=rf"duty 'browse'.*#{tid}"):
        _declare_dims(project, tiers=[], roles=["admin"])


def test_declaring_only_duties_keeps_the_tiers(tools):
    _, project = tools
    _declare_dims(project, tiers=TIERS, duties=DUTIES)
    more = {**DUTIES, "audit": "pro"}
    out = _declare_dims(project, duties=more)
    assert out["tiers"] == TIERS and out["duties"] == more


def test_omitting_tiers_keeps_them_for_roles_too(tools):
    _, project = tools
    _declare_dims(project, tiers=TIERS)
    out = _declare_dims(project, roles=["admin"])
    assert out["tiers"] == TIERS and out["roles"] == ["admin"]


def test_omitting_duties_keeps_them(tools):
    _, project = tools
    _declare_dims(project, tiers=TIERS, duties=DUTIES)
    out = _declare_dims(project, tiers=TIERS + ["ultra"])
    assert out["duties"] == DUTIES and out["tiers"] == TIERS + ["ultra"]


def test_declare_validates_through_config(tools):
    _, project = tools
    with pytest.raises(ValidationError, match="not a declared tier"):
        _declare_dims(project, tiers=["free"], duties={"coaching": "pro"})
    with pytest.raises(ValidationError, match="not both"):
        _declare_dims(project, tiers=[], roles=["a"], duties={"d": None})


def test_declaring_tiers_leaves_open_implicit_paid_tasks_alone(tools):
    impls, project = tools
    task = _make(impls, project, paid=True)
    out = _declare_dims(project, tiers=TIERS)
    assert out["tiers"] == TIERS
    with mcp_server._open(project) as conn:
        assert store.get_task(conn, task["id"])["tier"] == "paid"


def test_refiling_an_undeclared_paid_task_works(tools):
    impls, project = tools
    task = _make(impls, project, paid=True)
    _declare_dims(project, tiers=TIERS, duties=DUTIES)
    tid = task["id"]
    assert impls["update_eyeball"](project, tid, title="new")["tier"] == "paid"
    assert impls["update_eyeball"](project, tid, duties=["browse"])["tier"] == "paid"
    out = impls["update_eyeball"](project, tid, tier="pro")
    assert out["tier"] == "pro"


def test_a_stored_removed_duty_does_not_crash_updates(tools):
    impls, project = tools
    _tiered(project)
    tid = _make(impls, project, tier="pro", duties=["coaching"])["id"]
    config.save(project / ".eyeball", {"duties": {"browse": "free"}})
    assert impls["update_eyeball"](project, tid, tier="max")["tier"] == "max"
    assert impls["update_eyeball"](project, tid, tier="")["tier"] is None


@pytest.fixture
def filed(git_repo):
    store.init_db(config.db_path(_mk_eyeball(git_repo)))
    return git_repo


def _mk_eyeball(root):
    d = root / ".eyeball"
    d.mkdir()
    return d


def _inbox(root):
    conn = store.connect(config.db_path(root / ".eyeball"))
    try:
        return store.list_inbox(conn)
    finally:
        conn.close()


def test_show_file_writes_inbox_row(filed):
    out = mcp_server.show_eyeball_file(filed, filed, "a.py", "look")
    assert out["path"] == "a.py" and out["is_dir"] is False
    assert out["checkout"] == str(filed.resolve())
    rows = _inbox(filed)
    assert [r["kind"] for r in rows] == ["file"]
    assert rows[0]["id"] == out["id"]


def test_show_dir(filed):
    out = mcp_server.show_eyeball_file(filed, filed, "docs/")
    assert out["is_dir"] is True and out["path"] == "docs"


def test_show_refuses_untracked_and_secret(filed):
    from eyeball.errors import ValidationError

    for bad in ("untracked.py", "config/.env.local", "", "/etc/passwd", "../x", "nope/"):
        with pytest.raises(ValidationError):
            mcp_server.show_eyeball_file(filed, filed, bad)
    assert _inbox(filed) == []


def test_show_from_worktree_uses_worktree(filed, run_git):
    wt = filed / ".claude" / "worktrees" / "x"
    run_git(filed, "worktree", "add", "-b", "feat-x", str(wt))
    out = mcp_server.show_eyeball_file(filed, wt / "docs", "a.py")
    assert out["checkout"] == str(wt.resolve())


def test_session_from_env(filed, monkeypatch):
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "s1")
    out = mcp_server.show_eyeball_file(filed, filed, "a.py")
    conn = store.connect(config.db_path(filed / ".eyeball"))
    try:
        assert store.get_inbox_item(conn, out["id"])["session_id"] == "s1"
    finally:
        conn.close()


def _side_worktree(filed, run_git, tmp_path):
    """A worktree outside the repo, on branch `side`, with a file only it tracks."""
    wt = tmp_path / "side-wt"
    run_git(filed, "worktree", "add", "-b", "side", str(wt))
    (wt / "only_here.py").write_text("z = 1\n")
    run_git(wt, "add", "only_here.py")
    run_git(wt, "commit", "-m", "side")
    return wt


def test_show_with_checkout_reads_that_worktree(filed, run_git, tmp_path):
    wt = _side_worktree(filed, run_git, tmp_path)
    out = mcp_server.show_eyeball_file(filed, filed, "only_here.py", checkout=str(wt))
    assert out["checkout"] == str(wt.resolve()) and out["is_dir"] is False
    assert _inbox(filed)[0]["checkout"] == str(wt.resolve())


def test_show_refuses_a_checkout_that_is_not_a_worktree(filed, tmp_path):
    from eyeball.errors import ValidationError

    stray = tmp_path / "stray"
    stray.mkdir()
    for bad in (str(stray), "relative/dir"):
        with pytest.raises(ValidationError):
            mcp_server.show_eyeball_file(filed, filed, "a.py", checkout=bad)
    assert _inbox(filed) == []


def test_create_with_checkout_anchors_on_that_worktree(filed, run_git, tmp_path):
    wt = _side_worktree(filed, run_git, tmp_path)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wt, check=True,
                          capture_output=True, text=True).stdout.strip()
    task = mcp_server.create_eyeball(filed, "t", "/p", "w", checkout=str(wt))
    assert task["branch"] == "side" and task["commit_sha"] == head
    plain = mcp_server.create_eyeball(filed, "t", "/p", "w")
    assert plain["branch"] == "main"


def test_create_refuses_a_checkout_that_is_not_a_worktree(filed, tmp_path):
    from eyeball.errors import ValidationError

    with pytest.raises(ValidationError):
        mcp_server.create_eyeball(filed, "t", "/p", "w", checkout=str(tmp_path))


# --- interactive command handoffs ---------------------------------------

import asyncio
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from eyeball.errors import EyeballError


@pytest.fixture
def fake_eyeball(monkeypatch):
    seen = []
    token_header = ["x-eyeball-reply-token"]
    reply = {"status": 201, "body": {"id": "h1", "session_id": "s2"}, "token_header": token_header}

    class Handler(BaseHTTPRequestHandler):
        def _go(self):
            n = int(self.headers.get("content-length") or 0)
            seen.append((self.command, self.path, self.headers.get(token_header[0]),
                         json.loads(self.rfile.read(n)) if n else None))
            raw = json.dumps(reply["body"]).encode()
            self.send_response(reply["status"])
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_POST = do_GET = _go

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "s1")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv(
        "EYEBALL_REPLY_URL", f"http://127.0.0.1:{httpd.server_port}/api/terminal/sessions/s1/replies"
    )
    yield seen, reply
    httpd.shutdown()
    httpd.server_close()


def _hcall(project, name, **args):
    server = mcp_server.build_server(project)
    return asyncio.run(server.call_tool(name, args))


def _hdata(result):
    return result.structured_content


def test_handoff_refuses_outside_a_terminal_tab(project, monkeypatch):
    for v in ("EYEBALL_TERMINAL_SESSION", "EYEBALL_REPLY_TOKEN", "EYEBALL_REPLY_URL"):
        monkeypatch.delenv(v, raising=False)
    with pytest.raises(Exception, match="Claude is not running inside a dashboard terminal tab or chat, "
                       "so eyeball cannot hand this over. Print the command for the owner instead."):
        _hcall(project, "open_interactive_command", command="gh auth login")


def test_open_posts_command_reason_absolute_cwd_and_token(project, fake_eyeball):
    seen, _ = fake_eyeball
    out = _hdata(_hcall(project, "open_interactive_command",
                      command="gh auth login", reason="log in", cwd="sub"))
    assert out["id"] == "h1" and out["session_id"] == "s2"
    assert out["message"].startswith("Opened in the dashboard terminal.")
    method, path, token, body = seen[0]
    assert (method, path, token) == ("POST", "/api/terminal/sessions/s1/handoffs", "tok")
    assert body == {"command": "gh auth login", "reason": "log in",
                    "cwd": str((project / "sub").resolve())}


def test_open_defaults_cwd_to_the_server_cwd(project, fake_eyeball):
    seen, _ = fake_eyeball
    _hcall(project, "open_interactive_command", command="x")
    assert seen[0][3]["cwd"] == str(project.resolve()) and seen[0][3]["reason"] is None


def test_open_relays_the_servers_detail(project, fake_eyeball):
    _, reply = fake_eyeball
    reply.update(status=409, body={"detail": "too many terminals"})
    with pytest.raises(Exception, match="too many terminals"):
        _hcall(project, "open_interactive_command", command="x")


def test_missing_routes_say_serve_has_no_terminal(project, fake_eyeball):
    _, reply = fake_eyeball
    reply.update(status=404, body={"detail": "Not Found"})
    with pytest.raises(Exception, match="not running with --terminal"):
        _hcall(project, "get_interactive_command", handoff_id="h1")


def test_get_returns_the_handoff(project, fake_eyeball):
    seen, reply = fake_eyeball
    reply.update(status=200, body={"id": "h1", "outcome": "exit", "exit_status": 0})
    out = _hdata(_hcall(project, "get_interactive_command", handoff_id="h1"))
    assert out["outcome"] == "exit"
    assert seen[0][:3] == ("GET", "/api/terminal/sessions/s1/handoffs/h1", "tok")


def test_a_chat_uses_its_own_routes_and_token_whatever_else_is_set(project, fake_eyeball, monkeypatch):
    seen, reply = fake_eyeball
    reply["token_header"][0] = "x-eyeball-chat-token"
    server = os.environ["EYEBALL_REPLY_URL"].split("/api/")[0]
    monkeypatch.setenv("EYEBALL_CHAT_ID", "c_1")
    monkeypatch.setenv("EYEBALL_CHAT_TOKEN", "chat-tok")
    monkeypatch.setenv("EYEBALL_CHAT_URL", f"{server}/api/chats/c_1")
    _hcall(project, "open_interactive_command", command="x")
    _hcall(project, "get_interactive_command", handoff_id="h1")
    assert [call[:3] for call in seen] == [("POST", "/api/chats/c_1/handoffs", "chat-tok"),
                                           ("GET", "/api/chats/c_1/handoffs/h1", "chat-tok")]


def test_a_chat_without_its_token_does_not_pass_for_a_terminal(project, fake_eyeball, monkeypatch):
    seen, _ = fake_eyeball
    monkeypatch.setenv("EYEBALL_CHAT_ID", "c_1")
    for name in ("EYEBALL_CHAT_TOKEN", "EYEBALL_CHAT_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(Exception, match="terminal tab or chat"):
        _hcall(project, "open_interactive_command", command="x")
    assert seen == []


def test_unreachable_server_is_a_clear_refusal(project, monkeypatch):
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "s1")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    monkeypatch.setenv("EYEBALL_REPLY_URL", "http://127.0.0.1:9/api/terminal/sessions/s1/replies")
    with pytest.raises(Exception, match="eyeball serve is not reachable"):
        _hcall(project, "open_interactive_command", command="x")
