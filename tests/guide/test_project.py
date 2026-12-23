"""The step that starts a first project, against the repo manager's own app."""

import json
import os
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from eyeball import config, hostservers, repobook
from eyeball.guide import project
from eyeball.guide.managerapi import ManagerApi
from eyeball.guide.person import GaveUp
from eyeball.install.setup import run_init, run_remove
from eyeball.repobook import RepoBook
from manager_fakes import FakeRunner, Server, set_up

from .fakes import FakeManager, Running, Talk, nothing_real, setup_with  # noqa: F401

pytestmark = pytest.mark.usefixtures("nothing_real")

CHANGES = "This adds Eyeball to the project's .mcp.json, .claude folder and .gitignore."


@pytest.fixture
def m(monkeypatch):
    monkeypatch.setattr(project, "_START_SECONDS", 5.0)
    running = Running()
    yield running
    running.close()


@pytest.fixture
def folder():
    made = Path.home() / "my-app"
    (made / ".git").mkdir(parents=True)
    return made


@pytest.fixture(autouse=True)
def elsewhere(tmp_path, monkeypatch):
    """Setup is run from a folder that is no project."""
    monkeypatch.chdir(tmp_path)


def go(m, talk, **settings):
    s = setup_with(talk, m.runner, **settings)
    s.api = ManagerApi(m.port)
    project.run(s)
    return s


def gives_up(m, talk, **settings):
    s = setup_with(talk, m.runner, **settings)
    s.api = ManagerApi(m.port)
    with pytest.raises(GaveUp) as why:
        project.run(s)
    return s, str(why.value)


# -- a new project -------------------------------------------------------------


def test_a_folder_is_set_up_started_and_marked_for_boot(tmp_path, m, folder):
    talk = Talk(tmp_path, str(folder), "y")
    s = go(m, talk)
    assert (folder / ".mcp.json").exists() and (folder / ".claude/settings.json").exists()
    assert ".eyeball/" in (folder / ".gitignore").read_text()
    assert m.runner.calls == [("start", "my-app"), ("set_boot", "my-app", True, "no linger")]
    [repo] = m.book.read().repos
    assert (repo.slug, repo.path, repo.at_boot) == ("my-app", str(folder), True)
    assert s.started_here == {"my-app"} and s.skipped == []
    assert any("my-app" in line and "running" in line for line in s.works)
    assert talk.unused == "" and m.page in talk.shown


def test_it_says_what_a_project_folder_is(tmp_path, m):
    talk = Talk(tmp_path, "")
    gives_up(m, talk)
    before = talk.shown.split("Which project folder")[0]
    assert "folder" in before and "Tab" in before and "Enter" in before


@pytest.mark.parametrize("answer", ["", "n"])
def test_nothing_changes_before_a_yes(tmp_path, m, folder, answer):
    talk = Talk(tmp_path, str(folder), answer)
    s, why = gives_up(m, talk)
    assert CHANGES in talk.shown and ".eyeball" in talk.shown
    assert sorted(p.name for p in folder.iterdir()) == [".git"]
    assert m.book.read().repos == () and m.runner.calls == []
    assert "Nothing was changed" in why
    [(what, how)] = s.skipped
    assert "project" in what and "eyeball setup" in how
    assert s.started_here == set() and s.works == []


def test_enter_without_a_suggestion_skips(tmp_path, m):
    s, why = gives_up(m, Talk(tmp_path, ""))
    assert "later" in why
    [(what, how)] = s.skipped
    assert "project" in what and "eyeball setup" in how


def test_a_folder_without_git_is_said_before_the_yes(tmp_path, m, folder):
    (folder / ".git").rmdir()
    talk = Talk(tmp_path, str(folder), "")
    gives_up(m, talk)
    assert "no git repository" in talk.shown and "Eyeball works without one" in talk.shown


def test_warnings_are_said_once(tmp_path, m, folder):
    (folder / ".git").rmdir()
    talk = Talk(tmp_path, str(folder), "y")
    go(m, talk)
    assert talk.shown.count("no git repository") == 1


# -- how a folder can be typed ---------------------------------------------------


@pytest.mark.parametrize("typed", ["~/my app", "my app", "my app/", "~/my app/", "link"])
def test_ways_to_type_it(tmp_path, m, monkeypatch, typed):
    made = Path.home() / "my app"
    made.mkdir()
    (Path.home() / "link").symlink_to(made)
    monkeypatch.chdir(Path.home())
    go(m, Talk(tmp_path, typed, "y"))
    [repo] = m.book.read().repos
    assert (repo.slug, repo.path) == ("my-app", str(made))


def test_what_cannot_be_used_is_explained_and_asked_again(tmp_path, m, folder):
    (Path.home() / "notes.txt").write_text("")
    talk = Talk(tmp_path, "~/nowhere", "~/notes.txt", "~", str(folder), "y")
    go(m, talk)
    assert f"{Path.home()}/nowhere does not exist" in talk.shown
    assert "notes.txt is not a folder" in talk.shown
    assert "home folder cannot be added" in talk.shown
    assert talk.shown.count("Which project folder") == 4 and talk.unused == ""
    assert len(m.book.read().repos) == 1


def test_a_password_typed_at_the_question_stays_out_of_the_log(tmp_path, m):
    talk = Talk(tmp_path, "correct horse", "")
    gives_up(m, talk)
    assert "correct horse does not exist" in talk.shown  # what was typed helps to see the mistake
    assert "correct" not in talk.logged
    assert "This folder cannot be used." in talk.logged


# -- the suggestion --------------------------------------------------------------


@pytest.fixture
def not_temporary(monkeypatch):
    """These tests' own folders are temporary ones."""
    monkeypatch.setattr(project, "_temporary_folders", lambda: [])


def test_the_git_repository_around_it_is_suggested(
        tmp_path, m, folder, not_temporary, run_git, monkeypatch):
    (folder / ".git").rmdir()
    run_git(folder, "init")
    (folder / "src").mkdir()
    monkeypatch.chdir(folder / "src")
    talk = Talk(tmp_path, "", "y")
    go(m, talk)
    assert f"[{folder}]" in talk.shown
    assert m.book.read().repos[0].path == str(folder)


def test_after_a_refused_suggestion_enter_skips(
        tmp_path, m, folder, not_temporary, run_git, monkeypatch):
    (folder / ".git").rmdir()
    run_git(folder, "init")
    monkeypatch.chdir(folder)
    talk = Talk(tmp_path, "~/nowhere", "")
    s, _ = gives_up(m, talk)
    assert talk.shown.count(f"[{folder}]") == 1 and len(s.skipped) == 1


def _suggested(tmp_path, m, monkeypatch, where):
    monkeypatch.chdir(where)
    talk = Talk(tmp_path, "")
    gives_up(m, talk)  # Enter skips, with no second question
    return "[" in talk.shown


def test_the_home_folder_is_not_suggested(tmp_path, m, not_temporary, run_git, monkeypatch):
    run_git(Path.home(), "init")
    (Path.home() / "notes").mkdir()
    assert not _suggested(tmp_path, m, monkeypatch, Path.home())
    assert not _suggested(tmp_path, m, monkeypatch, Path.home() / "notes")


def test_a_temporary_folder_is_not_suggested(tmp_path, m, folder, run_git, monkeypatch):
    (folder / ".git").rmdir()
    run_git(folder, "init")
    assert not _suggested(tmp_path, m, monkeypatch, folder)


def test_eyeballs_own_folders_are_not_suggested(
        tmp_path, m, folder, not_temporary, run_git, monkeypatch):
    assert not _suggested(tmp_path, m, monkeypatch, Path(project.__file__).parent)
    (folder / ".git").rmdir()
    run_git(folder, "init")
    monkeypatch.setattr(project.sys, "prefix", str(folder.parent))
    assert not _suggested(tmp_path, m, monkeypatch, folder)


def test_a_folder_that_is_gone_is_no_problem(tmp_path, m, monkeypatch):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    talk = Talk(tmp_path, "my-app", "")
    gives_up(m, talk)
    assert "my-app does not exist" in talk.shown


# -- nothing to ask --------------------------------------------------------------


def test_with_a_repo_in_the_list_nothing_is_asked(tmp_path, m, folder):
    set_up(folder)
    run_init(folder)
    _add_finished(m, folder)
    m.runner.start("my-app")
    m.runner.calls.clear()
    talk = Talk(tmp_path)
    s = go(m, talk)
    assert "?" not in talk.shown and m.runner.calls == []
    assert s.started_here == set() and s.skipped == []
    assert any("my-app" in line for line in s.works)


def _add_finished(m, folder):
    """Listed, and set to start with the computer: the last thing setup does."""
    m.book.add(folder)
    m.book.update(lambda book: replace(
        book, repos=tuple(replace(repo, at_boot=True) for repo in book.repos)))


def test_a_project_left_half_done_is_offered_on_the_next_run(tmp_path, m, folder):
    m.book.add(folder)
    talk = Talk(tmp_path, "")
    s = go(m, talk)
    assert CHANGES in talk.shown and s.works == []
    [(what, how)] = s.skipped
    assert what == "Setting up my-app" and m.page in how and "to set it up and start it" in how
    assert sorted(p.name for p in folder.iterdir()) == [".git"]

    s = go(m, Talk(tmp_path, "y"))
    assert (folder / ".mcp.json").exists() and s.started_here == {"my-app"}
    assert m.runner.calls == [("start", "my-app"), ("set_boot", "my-app", True, "no linger")]
    assert s.skipped == [] and len(m.book.read().repos) == 1


def test_one_that_was_not_started_yet_is_offered_too(tmp_path, m, folder):
    set_up(folder)
    run_init(folder)
    m.book.add(folder)
    s = go(m, Talk(tmp_path, ""))
    assert m.runner.calls == [] and "none of them is running" in s.skipped[0][0]
    s = go(m, Talk(tmp_path, "y"))
    assert m.runner.calls == [("start", "my-app"), ("set_boot", "my-app", True, "no linger")]
    assert s.skipped == [] and s.started_here == {"my-app"}


@pytest.mark.parametrize("answer", ["", "y"])
def test_one_that_runs_but_does_not_start_with_the_computer(tmp_path, m, folder, answer):
    set_up(folder)
    run_init(folder)
    m.book.add(folder)
    m.runner.start("my-app")
    talk = Talk(tmp_path, answer)
    s = go(m, talk)
    assert "Should Eyeball for my-app start by itself with the computer? [y/N]" in talk.shown
    assert m.book.read().repos[0].at_boot is bool(answer)
    assert [what for what, _ in s.skipped] == (
        [] if answer else ["Starting my-app with the computer"])
    assert s.started_here == set() and s.works == ["Running projects: my-app"]


@pytest.mark.parametrize("case", ["upgraded", "one of two", "stopped on purpose"])
def test_no_other_project_is_offered(tmp_path, m, folder, case):
    set_up(folder)
    run_init(folder)
    if case == "stopped on purpose":
        _add_finished(m, folder)
    else:
        m.book.add(folder)
    if case == "one of two":
        other = Path.home() / "other"
        other.mkdir()
        m.book.add(other)
    talk = Talk(tmp_path)
    go(m, talk, upgraded=case == "upgraded")
    assert "?" not in talk.shown and m.runner.calls == []


def test_those_that_run_and_those_that_failed_are_both_named(tmp_path, m, folder):
    for name in ("my-app", "broken", "new", "resting"):
        other = Path.home() / name
        other.mkdir(exist_ok=True)
        if name != "new":
            set_up(other)
            run_init(other)
        m.book.add(other)
    m.runner.start("my-app")
    m.runner.states["broken"] = "failed"
    s = go(m, Talk(tmp_path))
    assert s.works == ["Running projects: my-app"]
    assert [what for what, _ in s.skipped] == ["Starting broken, which failed", "Setting up new"]
    assert all(m.page in how for _, how in s.skipped)


def test_a_listed_project_that_claude_code_cannot_use_is_told(tmp_path, m, folder):
    set_up(folder)
    _add_finished(m, folder)
    m.runner.start("my-app")
    for content in (None, "{}", '{"mcpServers": []}', "[]"):
        if content is not None:
            (folder / ".mcp.json").write_text(content)
        [(what, how)] = go(m, Talk(tmp_path)).skipped
        assert ".mcp.json of my-app" in what and how == f"run eyeball init in {folder}"
    (folder / ".mcp.json").write_bytes(b"\xe9")
    assert "repair" in go(m, Talk(tmp_path)).skipped[0][1]
    (folder / ".mcp.json").unlink()
    run_init(folder)
    assert go(m, Talk(tmp_path)).skipped == []


def test_one_that_was_uninstalled_is_set_up_again_with_its_history(tmp_path, m, folder):
    set_up(folder)
    run_init(folder)
    m.book.add(folder)
    server_id = config.server_id(folder / ".eyeball")
    run_remove(folder)
    s = go(m, Talk(tmp_path, "y"))
    assert (folder / ".mcp.json").exists() and s.started_here == {"my-app"}
    assert config.server_id(folder / ".eyeball") == server_id
    assert not any("eyeball init" in how for _, how in s.skipped)


def test_an_upgrade_asks_nothing(tmp_path, m):
    talk = Talk(tmp_path)
    s = go(m, talk, upgraded=True)
    assert "?" not in talk.shown and len(s.skipped) == 1


# -- a project that has Eyeball already --------------------------------------------


def test_one_that_is_set_up_is_only_started(tmp_path, m, folder):
    set_up(folder)
    talk = Talk(tmp_path, str(folder), "y")
    s = go(m, talk)
    assert not (folder / ".mcp.json").exists() and CHANGES not in talk.shown
    assert "already set up" in talk.shown and s.started_here == {"my-app"}


@pytest.mark.parametrize("content,how", [
    (None, "run eyeball init"), ("{,}", "repair that file")])
def test_one_that_is_set_up_but_claude_code_cannot_use_is_told(tmp_path, m, folder, content, how):
    set_up(folder)
    if content is not None:
        (folder / ".mcp.json").write_text(content)
    s = go(m, Talk(tmp_path, str(folder), "y"))
    [(what, said)] = s.skipped
    assert ".mcp.json of my-app" in what and how in said
    assert any("running" in line for line in s.works)


def test_one_that_is_set_up_completely_has_nothing_left_out(tmp_path, m, folder):
    set_up(folder)
    run_init(folder)
    assert go(m, Talk(tmp_path, str(folder), "y")).skipped == []


def test_changed_ports_are_told(tmp_path, m, folder, monkeypatch):
    set_up(folder, 7407)
    monkeypatch.setattr(repobook, "_bindable", lambda port, preview: port != 7407)
    talk = Talk(tmp_path, str(folder), "y")
    go(m, talk)
    now = config.load(folder / ".eyeball")["port"]
    assert now != 7407 and f"{now} and {now + 1}" in talk.shown
    assert "7407 and 7408" in talk.shown


def test_one_that_runs_outside_the_manager_is_not_added(tmp_path, m, folder):
    set_up(folder)
    server = Server(folder)
    try:
        talk = Talk(tmp_path, str(folder), "")
        gives_up(m, talk)
    finally:
        server.close()
    assert "already runs" in talk.shown and m.page in talk.shown
    assert m.book.read().repos == ()  # listed, its own service could not be moved here


def test_one_that_the_manager_itself_started_is_not_refused(tmp_path, m, folder):
    """It can run and not be in the list, such as after the list was lost."""
    set_up(folder)
    server = Server(folder, slug="my-app")
    m.runner.all.append(server)
    m.runner.runs("my-app", server)
    s = go(m, Talk(tmp_path, str(folder), "y"))
    assert any("my-app" in line for line in s.works) and m.book.read().repos[0].at_boot
    assert s.started_here == set()  # it may have open terminals from before


# -- what can go wrong -------------------------------------------------------------


def test_a_file_that_setup_had_to_leave_alone_is_told(tmp_path, m, folder):
    (folder / ".mcp.json").write_text("{,}")
    (folder / ".claude").mkdir()
    (folder / ".claude" / "settings.json").write_text("{,}")
    talk = Talk(tmp_path, str(folder), "y")
    s = go(m, talk)
    assert (folder / ".mcp.json").read_text() == "{,}"
    assert s.started_here == {"my-app"}
    assert [".mcp.json" in what for what, _ in s.skipped] == [True, False]
    assert all("eyeball init" in how for _, how in s.skipped)
    assert talk.shown.count("settings.json was left") == 1 and "not valid JSON" in talk.shown

    again = go(m, Talk(tmp_path))
    assert any("my-app" in line for line in again.works)
    [(what, how)] = again.skipped
    assert ".mcp.json of my-app" in what and "repair" in how and f"eyeball init in {folder}" in how


def _boot_is_left(m, s, why):
    """They agreed to it, so they are told that it is still to be done."""
    assert not any(call[0] == "set_boot" for call in m.runner.calls)
    assert "start with the computer" in why
    [how] = [how for what, how in s.skipped if what == "Starting my-app with the computer"]
    assert m.page in how and "at boot" in how


def test_setup_that_fails_leaves_the_project_in_the_list(tmp_path, m, folder):
    (folder / ".claude").write_text("a file in the way")
    s, why = gives_up(m, Talk(tmp_path, str(folder), "y"))
    assert "could not be set up" in why and "cannot set up" in why
    assert len(m.book.read().repos) == 1 and m.runner.calls == []
    what, how = s.skipped[0]
    assert what == "Setting up my-app" and "to set it up and start it" in how and m.page in how
    assert s.started_here == set() and s.works == []
    _boot_is_left(m, s, why)

    again = go(m, Talk(tmp_path, ""))
    assert again.works == [] and again.skipped == [(what, how)]
    (folder / ".claude").unlink()  # the page offers Set up, which finishes it
    [row] = s.api.call("GET", "/api/repos")["repos"]
    assert row["state"] == "not_set_up"
    s.api.call("POST", "/api/repos/my-app/setup")
    assert (folder / ".mcp.json").exists()


def test_ports_that_fail_after_the_setup_are_not_called_a_missing_setup(
        tmp_path, m, folder, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(RepoBook, "assign_ports", full)
    s, why = gives_up(m, Talk(tmp_path, str(folder), "y"))
    assert "No space left on device" in why and "to set it up" not in why
    what, how = s.skipped[0]
    assert what == "Starting Eyeball for my-app"
    assert m.page in how and "start it" in how and "set it up" not in how
    [row] = s.api.call("GET", "/api/repos")["repos"]
    assert row["state"] == "stopped"  # the page offers Start for it
    _boot_is_left(m, s, why)


def test_a_refused_start_is_passed_on(tmp_path, m, folder):
    m.runner.broken["start"] = "Failed to connect to bus"
    s, why = gives_up(m, Talk(tmp_path, str(folder), "y"))
    assert "Failed to connect to bus" in why and "manager's list" in why
    assert len(m.book.read().repos) == 1
    what, how = s.skipped[0]
    assert "my-app" in what and m.page in how
    _boot_is_left(m, s, why)


def test_one_that_does_not_come_up_shows_its_log(tmp_path, m, folder, monkeypatch):
    monkeypatch.setattr(project, "_START_SECONDS", 0.1)
    m.runner.does_not_serve = True
    m.runner.logs["my-app"] = ["first", "http://x/login?token=abcd", "the port is taken"]
    start = m.runner.start

    def failing(slug):
        start(slug)
        m.runner.states[slug] = "failed"

    m.runner.start = failing
    talk = Talk(tmp_path, str(folder), "y")
    s, why = gives_up(m, talk)
    assert "did not start" in why and "the port is taken" in why and "abcd" not in why
    assert len(m.book.read().repos) == 1 and s.started_here == set() and s.works == []
    assert len(s.skipped) == 2 and m.page in s.skipped[0][1]
    _boot_is_left(m, s, why)


def test_without_a_service_manager_a_failed_start_is_final(tmp_path, m, folder, monkeypatch):
    monkeypatch.setattr(project, "_START_SECONDS", 60.0)
    m.runner.boot_supported = False
    m.runner.start = lambda slug: m.runner.states.update({slug: "failed"})
    started = time.monotonic()
    s, why = gives_up(m, Talk(tmp_path, str(folder), "y"))
    assert time.monotonic() - started < 30
    assert "did not start" in why and "computer" not in why and len(s.skipped) == 1


def test_with_one_a_failed_start_may_still_come_up(tmp_path, m, folder):
    start = m.runner.start

    def second_try(slug):
        m.runner.states[slug] = "failed"
        threading.Timer(1.0, start, [slug]).start()

    m.runner.start = second_try
    assert go(m, Talk(tmp_path, str(folder), "y")).started_here == {"my-app"}


def test_one_that_is_slow_is_not_called_failed(tmp_path, m, folder, monkeypatch):
    monkeypatch.setattr(project, "_START_SECONDS", 0.1)
    m.runner.does_not_serve = True
    s, why = gives_up(m, Talk(tmp_path, str(folder), "y"))
    assert "did not start" not in why and "still" in why and s.works == []
    assert m.runner.calls[-1] == ("set_boot", "my-app", True, "no linger") and m.book.read().repos[0].at_boot
    assert "computer" not in why and len(s.skipped) == 1


def test_a_manager_that_refuses_the_folder(tmp_path, folder):
    with FakeManager({
        "GET /api/repos": (200, {"machine": {"boot_supported": True}, "repos": []}),
        "POST /api/repos": (409, {"detail": "the list is damaged"}),
    }) as fake:
        fake.runner = FakeRunner()
        s, why = gives_up(fake, Talk(tmp_path, str(folder), "y"))
    assert "could not be added" in why and "the list is damaged" in why
    assert len(s.skipped) == 1


# -- starting with the computer ------------------------------------------------------


def test_without_start_at_boot_it_is_not_asked_for(tmp_path, m, folder):
    m.runner.boot_supported = False
    talk = Talk(tmp_path, str(folder), "y")
    s = go(m, talk)
    assert m.runner.calls == [("start", "my-app")]
    assert "by itself with the computer" not in talk.shown and s.started_here == {"my-app"}


def test_a_failure_to_mark_it_for_boot_is_not_the_end(tmp_path, m, folder):
    m.runner.broken["set_boot"] = "no such unit"
    talk = Talk(tmp_path, str(folder), "y")
    s = go(m, talk)
    assert s.started_here == {"my-app"} and any("my-app" in line for line in s.works)
    assert "no such unit" in talk.shown and len(s.skipped) == 1


def test_the_log_has_the_folder_but_no_answers(tmp_path, m, folder):
    talk = Talk(tmp_path, str(folder), "y")
    go(m, talk)
    assert CHANGES in talk.logged and str(folder) in talk.logged
    assert json.loads((folder / ".mcp.json").read_text())["mcpServers"]["eyeball"]


def test_a_server_of_an_older_eyeball_elsewhere_is_not_taken_for_this_one(tmp_path, m, folder):
    other = Path.home() / "other"
    other.mkdir()
    set_up(other)
    server = Server(other)
    try:  # it recorded only its port and the name of its folder
        record = hostservers.servers_dir() / f"{server.port}.json"
        entry = json.loads(record.read_text())
        record.write_text(json.dumps({key: entry[key] for key in ("repo", "port", "pid")}))
        assert [e.path for e in hostservers.live()] == [""]
        go(m, Talk(tmp_path, str(folder), "y"))
    finally:
        server.close()


def test_a_repository_whose_name_is_not_text_is_no_problem(
        tmp_path, m, not_temporary, run_git, monkeypatch):
    odd = Path(os.fsdecode(os.fsencode(Path.home()) + b"/caf\xe9"))
    odd.mkdir()
    run_git(odd, "init")
    assert not _suggested(tmp_path, m, monkeypatch, odd)
