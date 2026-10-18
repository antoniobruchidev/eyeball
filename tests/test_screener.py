import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from eyeball import config, screener as screener_mod, store
from eyeball.errors import ValidationError

STUB = [sys.executable, str(Path(__file__).parent / "fake_claude.py")]
SRC = str(Path(__file__).parent.parent / "src")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".eyeball").mkdir()
    store.init_db(config.db_path(tmp_path / ".eyeball"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EYEBALL_SRC", SRC)
    return tmp_path


def _tasks(repo, n=2):
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        return [
            store.create_task(conn, title=f"t{i}", path=f"/p{i}",
                              what_to_check="w")
            for i in range(n)
        ]
    finally:
        conn.close()


def _run(coro):
    # This suite treats ResourceWarning as an error, and each test spins up
    # its own loop to run one async batch — leaving it unclosed leaks the
    # loop's self-pipe (and, once a subprocess has run on it, the child
    # watcher's sockets), which the GC flags at teardown.
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_a_batch_runs_reports_and_finishes(repo):
    tasks = _tasks(repo)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)

    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()          # test hook: await the running batch task
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        done = store.get_batch(conn, batch["id"])
        assert done["status"] == store.BATCH_FINISHED
        assert done["cost_usd"] == 0.05
        assert done["usage"]["output_tokens"] == 100
        for t in tasks:
            assert store.get_task(conn, t["id"])["status"] == store.SCREENED
    finally:
        conn.close()


def test_unreported_tasks_are_backfilled(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "reports_first_only")
    tasks = _tasks(repo)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)

    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        reports = store.screenings_for(conn, [tasks[1]["id"]])[tasks[1]["id"]]
        assert reports[0]["verdict"] == "could_not_check"
        assert "session ended before reporting" in reports[0]["summary"]
    finally:
        conn.close()


def test_timeout_kills_and_records_timed_out(repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    tasks = _tasks(repo, n=1)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB, timeout=0.5)

    async def go():
        batch = s.start_batch([tasks[0]["id"]])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_batch(conn, batch["id"])["status"] == store.BATCH_TIMED_OUT
        assert store.unreported_task_ids(conn, batch["id"]) == []
    finally:
        conn.close()


def test_setup_failure_still_settles_the_batch(repo, monkeypatch):
    """A raise in _run's setup phase (before claude ever spawns) must not
    leave the batch stuck 'running' forever — _settle has to run on every
    exit path, or every later start_batch raises Conflict permanently."""
    tasks = _tasks(repo, n=2)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    original_build_prompt = screener_mod.Screener._build_prompt

    def _raise(self, conn, task_ids):
        raise RuntimeError("boom")

    monkeypatch.setattr(screener_mod.Screener, "_build_prompt", _raise)

    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        done = store.get_batch(conn, batch["id"])
        assert done["status"] == store.BATCH_FAILED
        for t in tasks:
            reports = store.screenings_for(conn, [t["id"]])[t["id"]]
            assert reports[0]["verdict"] == "could_not_check"
    finally:
        conn.close()

    # Restore the real _build_prompt and confirm a second batch — same
    # instance, same (still-pending) tasks — is not blocked by the first
    # one's failure.
    monkeypatch.setattr(screener_mod.Screener, "_build_prompt", original_build_prompt)

    async def go2():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()
        return batch

    batch2 = _run(go2())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_batch(conn, batch2["id"])["status"] == store.BATCH_FINISHED
    finally:
        conn.close()


def test_mcp_config_does_not_wall_off_the_dashboard(repo):
    # The screener works on the human's own screen, dashboard included —
    # the thing that stops it passing its own tasks is the store's
    # batch-task lock, not a browser wall. See _refuse_if_being_screened.
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    cfg = s._mcp_config(batch_id=1)
    browser_args = cfg["mcpServers"]["browser"]["args"]
    assert "--isolated" in browser_args
    assert "--blocked-origins" not in browser_args


def test_mcp_config_attaches_to_cdp_when_window_is_up(repo):
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    s.cdp_endpoint = "http://127.0.0.1:9229"
    browser_args = s._mcp_config(batch_id=1)["mcpServers"]["browser"]["args"]
    assert "--cdp-endpoint" in browser_args
    assert "--isolated" not in browser_args
    assert "--blocked-origins" not in browser_args


def test_prompt_names_every_task_and_the_report_contract(repo):
    tasks = _tasks(repo)
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        prompt = s._build_prompt(conn, [t["id"] for t in tasks])
    finally:
        conn.close()
    for t in tasks:
        assert f"task {t['id']}" in prompt
        assert t["what_to_check"] in prompt
    assert "report_screening" in prompt
    assert "could_not_check" in prompt
    assert "one task at a time" in prompt
    assert "ensure_service" in prompt
    assert "Do not record verdicts" in prompt


def test_availability_reports_missing_binaries(repo, monkeypatch):
    monkeypatch.setattr(screener_mod.shutil, "which", lambda _: None)
    s = screener_mod.Screener(repo / ".eyeball")
    out = s.availability()
    assert out["available"] is False
    assert "claude" in out["reason"]


def test_recover_settles_a_batch_left_running_by_a_dead_process(repo):
    """C1: the screener never survives a restart by design, so any batch
    still `running` when a new Screener is constructed belongs to a
    process that is gone (crash, SIGKILL, power loss) — recover() must
    backfill and close it out, or every later start_batch 409s forever."""
    tasks = _tasks(repo, n=2)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        stale = store.create_batch(conn, [t["id"] for t in tasks])
    finally:
        conn.close()

    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    s.recover()

    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        done = store.get_batch(conn, stale["id"])
        assert done["status"] == store.BATCH_FAILED
        for t in tasks:
            reports = store.screenings_for(conn, [t["id"]])[t["id"]]
            assert len(reports) == 1
            assert reports[0]["verdict"] == "could_not_check"
            assert "restart" in reports[0]["summary"] or "ended" in reports[0]["summary"]
    finally:
        conn.close()

    # The wedge is gone: a fresh batch on the same (still-pending) tasks
    # starts and finishes normally.
    async def go():
        batch = s.start_batch([t["id"] for t in tasks])
        await s.wait()
        return batch

    batch = _run(go())
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert store.get_batch(conn, batch["id"])["status"] == store.BATCH_FINISHED
    finally:
        conn.close()


def test_recover_is_a_no_op_with_no_running_batch(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    s.recover()  # must not raise when there is nothing to settle


def test_command_denies_the_builtin_tools(repo):
    # Field evidence: --allowedTools alone let the user's own permission
    # allowlist leak Bash and file writes into a screening session (a real
    # batch ran `ss -tlnp` and wrote a png to the repo root). Denies beat
    # allows, so the spawn args must carry an explicit deny list.
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    cmd = s._command("the prompt", "/tmp/cfg.json")
    assert "--disallowedTools" in cmd
    denied = cmd[cmd.index("--disallowedTools") + 1]
    for tool in ("Bash", "Edit", "Write", "Read", "Glob", "Grep",
                 "WebFetch", "WebSearch", "Task"):
        assert tool in denied.split(",")
    # The existing confinement stays intact alongside the denies.
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--allowedTools") + 1] == screener_mod.TOOL_ALLOWLIST + "," + screener_mod.BRIDGE_TOOLS
    # Screening runs on opus at medium effort: enough judgment for "does
    # this look right", without deep-reasoning prices per task.
    assert cmd[cmd.index("--model") + 1] == "opus"
    assert cmd[cmd.index("--effort") + 1] == "medium"


def test_report_server_gets_the_dashboard_port(repo):
    s = screener_mod.Screener(
        repo / ".eyeball", claude_cmd=STUB, live_ports=(7317, 7318),
    )
    args = s._mcp_config(batch_id=1)["mcpServers"]["eyeball_report"]["args"]
    assert "--dashboard-port" in args
    assert args[args.index("--dashboard-port") + 1] == "7317"


def test_session_cwd_is_the_batch_evidence_dir(repo):
    # Playwright MCP saves explicitly-named screenshots relative to the
    # session's cwd, ignoring --output-dir — two real batches proved it by
    # littering pngs at the repo root that collect_screenshots then could
    # not find (and nulled). Running the session inside the batch dir
    # makes every save land where the collector looks.
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    from eyeball import screener_mcp
    assert s._spawn_cwd(batch_id=4) == str(
        screener_mcp.batch_dir(repo / ".eyeball", 4)
    )


def test_command_grants_exactly_the_bridge_tools(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    cmd = s._command("p", "/tmp/cfg.json")
    allowed = cmd[cmd.index("--allowedTools") + 1]
    assert allowed == "mcp__browser,mcp__eyeball_report,ListAgents,SendMessage"
    # The denies are untouched: built-ins stay shut.
    denied = cmd[cmd.index("--disallowedTools") + 1]
    for tool in ("Bash", "Edit", "Write", "Read"):
        assert tool in denied.split(",")


def test_prompt_carries_the_bridge_etiquette(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        task = store.create_task(conn, title="t", path="/p", what_to_check="w")
        prompt = s._build_prompt(conn, [task["id"]])
    finally:
        conn.close()
    assert "ListAgents" in prompt
    assert "eyeball's screener for" in prompt      # the introduction format
    assert "set it aside unreported" in prompt      # the carve-out for bridge replies
    assert "no reply before the batch ended" in prompt
    assert "quote" in prompt.lower()                # quote-what-you-heard


def test_prompt_includes_repo_and_batch_context_when_batch_id_given(repo):
    tasks = _tasks(repo, n=1)
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        # Without batch_id, context line should not appear
        prompt_no_batch = s._build_prompt(conn, [t["id"] for t in tasks])
        assert "repo:" not in prompt_no_batch or "batch" not in prompt_no_batch

        # With batch_id, repo name and batch number should appear
        prompt_with_batch = s._build_prompt(conn, [t["id"] for t in tasks], batch_id=42)
        assert repo.name in prompt_with_batch
        assert "batch 42" in prompt_with_batch
    finally:
        conn.close()


def test_prompt_names_the_role_only_on_tasks_that_have_one(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        a = store.create_task(conn, title="t", path="/p", what_to_check="w", role="admin")
        b = store.create_task(conn, title="u", path="/q", what_to_check="w")
        prompt = s._build_prompt(conn, [a["id"], b["id"]])
    finally:
        conn.close()
    assert "\nrole: admin\n" in prompt
    assert prompt.count("\nrole: ") == 1
    assert "Never sign in" in prompt


def test_prompt_marks_paid_tasks_and_forbids_purchases(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        a = store.create_task(conn, title="t", path="/p", what_to_check="w", tier="paid")
        b = store.create_task(conn, title="u", path="/q", what_to_check="w")
        prompt = s._build_prompt(conn, [a["id"], b["id"]])
    finally:
        conn.close()
    assert prompt.count("\ntier: paid\n") == 1
    assert "never buy, upgrade" in prompt.lower()


def test_prompt_carries_tier_and_duties(repo):
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        a = store.create_task(conn, title="t", path="/p", what_to_check="w",
                              tier="pro", duties=["classes", "bookings"])
        b = store.create_task(conn, title="u", path="/q", what_to_check="w")
        c = store.create_task(conn, title="v", path="/r", what_to_check="w", role="admin")
        prompt = s._build_prompt(conn, [a["id"], b["id"], c["id"]])
    finally:
        conn.close()
    assert "\ntier: pro\n" in prompt
    assert "\nduties: bookings, classes\n" in prompt
    assert prompt.count("\ntier: ") == 1
    assert prompt.count("\nduties: ") == 1
    assert "\nrole: admin\n" in prompt
    assert "signed in as an employee with exactly these duties, on a workplace of that tier" in prompt


def test_start_batch_refuses_a_probe(repo):
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        probe = store.create_task(conn, title="p", path="/p", what_to_check="w",
                                  kind="probe", html="<!doctype html>")["id"]
    finally:
        conn.close()
    s = screener_mod.Screener(repo / ".eyeball", claude_cmd=STUB)

    async def go():
        s.start_batch([probe])

    with pytest.raises(ValidationError) as exc:
        _run(go())
    assert str(exc.value) == screener_mod.PROBE_REFUSAL
    conn = store.connect(config.db_path(repo / ".eyeball"))
    try:
        assert conn.execute("SELECT COUNT(*) FROM screening_batches").fetchone()[0] == 0
    finally:
        conn.close()
