"""A repo's Claude sessions: the list, their history, and where one is open already."""

import json
import os
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from eyeball.agentchat.claude_items import CLEARED
from eyeball.agentchat.sessions import check_id, claude_history, earlier_history, list_claude, whereabouts
from eyeball.errors import NotFound, ValidationError

SESSION = "11111111-2222-4333-8444-555555555555"
OTHER = "66666666-7777-4888-9999-000000000000"


def where_open(session_id, terminals):
    return whereabouts(terminals)(session_id)


@pytest.fixture(autouse=True)
def claude_home(tmp_path, monkeypatch):
    home = tmp_path / "claude-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return home


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


def make_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "start")
    return path


def store(home, cwd, entries, session_id=None, changed=None):
    """A session's file, where and how Claude Code writes it."""
    session_id = session_id or str(uuid.uuid4())
    folder = home / "projects" / "".join(c if c.isalnum() else "-" for c in str(cwd))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session_id}.jsonl"
    parent, lines = None, []
    for number, (type, message) in enumerate(entries):
        entry = {"type": type, "uuid": str(uuid.UUID(int=number + 1)), "parentUuid": parent, "sessionId": session_id,
                 "cwd": str(cwd), "gitBranch": "main", "message": {"role": type, **message}}
        parent = entry["uuid"]
        lines.append(json.dumps(entry, separators=(",", ":")))
    path.write_text("\n".join(lines) + "\n")
    if changed:
        os.utime(path, (changed, changed))
    return session_id


def prompt(text):
    return "user", {"content": text}


def says(number, text="ok"):
    return "assistant", {"id": f"m{number}", "content": [{"type": "text", "text": text}]}


# The list

def test_the_list_holds_the_repo_its_subfolders_and_present_worktrees(tmp_path, claude_home):
    repo = make_repo(tmp_path / "x" / "repo")
    git(repo, "worktree", "add", "-q", str(tmp_path / "x" / "tree"))
    git(repo, "worktree", "add", "-q", str(tmp_path / "x" / "gone"))
    folders = [repo, repo / "sub", tmp_path / "x" / "tree", tmp_path / "x" / "repo2", tmp_path / "x" / "gone",
               repo / ".eyeball" / "screenings" / "3"]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
    ids = [store(claude_home, folder, [prompt(folder.name)], changed=1000 + place)
           for place, folder in enumerate(folders)]
    subprocess.run(["rm", "-rf", str(tmp_path / "x" / "gone")], check=True)  # not pruned: git still names it

    rows = list_claude(repo)

    assert [row["session_id"] for row in rows] == [ids[2], ids[1], ids[0]]
    assert rows[0] == {"session_id": ids[2], "title": "tree", "branch": "main",
                       "cwd": str(tmp_path / "x" / "tree"), "changed": 1002}


# History

def test_history_comes_in_pages_from_the_end(tmp_path, claude_home):
    entries = [says(place) if place % 2 == 0 else prompt(f"q{place}") for place in range(450)]
    store(claude_home, tmp_path, entries, SESSION)

    last, earlier = claude_history(SESSION, str(tmp_path))
    middle, earlier_still = claude_history(SESSION, str(tmp_path), before=last[0]["id"])
    first, none_left = claude_history(SESSION, str(tmp_path), before=middle[0]["id"])

    assert [len(last), len(middle), len(first)] == [200, 200, 50]
    assert [earlier, earlier_still, none_left] == [True, True, False]
    assert (first[0]["id"], middle[0]["id"], last[0]["id"]) == ("m0:0", "m50:0", "m250:0")
    assert last[-1]["text"] == "q449"


def test_a_page_begins_with_a_reply_or_an_action_so_the_next_can_be_asked_for(tmp_path, claude_home):
    entries = [prompt(f"q{place}") if place % 2 == 0 else says(place) for place in range(202)]
    store(claude_home, tmp_path, entries, SESSION)

    page, earlier = claude_history(SESSION, str(tmp_path))
    rest, more = claude_history(SESSION, str(tmp_path), before=page[0]["id"])

    assert (len(page), page[0]["t"], earlier) == (199, "reply", True)
    assert ([item["text"] for item in rest], more) == (["q0", "ok", "q2"], False)


def test_a_before_that_is_not_there_is_refused(tmp_path, claude_home):
    store(claude_home, tmp_path, [prompt("hi"), says(1)], SESSION)
    with pytest.raises(NotFound):
        claude_history(SESSION, str(tmp_path), before="m9:0")


def test_history_knows_which_action_was_denied(tmp_path, claude_home):
    def use(id):
        return {"type": "tool_use", "id": id, "name": "Bash", "input": {}}

    def came_back(id):
        return "user", {"content": [{"type": "tool_result", "tool_use_id": id, "content": "no", "is_error": True}]}
    store(claude_home, tmp_path, [("assistant", {"id": "m1", "content": [use("t1"), use("t2")]}),
                                  came_back("t1"), came_back("t2")], SESSION)
    [path] = claude_home.glob("projects/*/*.jsonl")
    lines = path.read_text().splitlines()
    lines[1] = json.dumps({**json.loads(lines[1]), "toolDenialKind": "permission-rule"}, separators=(",", ":"))
    path.write_text("\n".join([*lines, '{"toolDenialKind": broken']) + "\n")

    items, _ = claude_history(SESSION, str(tmp_path))
    assert [item.get("denied") for item in items] == [True, None]


@pytest.mark.parametrize("bad", ["../x", "", SESSION + "/..", SESSION.replace("-", ""), "{" + SESSION + "}",
                                 SESSION + "\n"])
def test_a_session_id_is_a_uuid(bad):
    with pytest.raises(ValidationError):
        check_id(bad)


def test_check_id_gives_the_id_back_in_lower_case():
    id = "abcdefab-cdef-4abc-8def-abcdefabcdef"
    assert check_id(id) == check_id(id.upper()) == id


# Where it is open

class Terminals:
    def __init__(self, *sessions):
        self.sessions = [SimpleNamespace(id=id, pid=pid) for id, pid in sessions]

    def live_sessions(self):
        return self.sessions


@pytest.fixture
def start(tmp_path):
    """Starts a process of its own session, known to the kernel by `name`, as a terminal's child is."""
    started = []

    def start(name="claude"):
        program = tmp_path / name
        if not program.exists():
            program.symlink_to(os.path.realpath(sys.executable))
        process = subprocess.Popen([str(program), "-c", "print(flush=True); import time; time.sleep(60)"],
                                   stdout=subprocess.PIPE, start_new_session=True)
        process.stdout.readline()
        started.append(process)
        return process.pid

    yield start
    for process in started:
        process.kill()
        process.wait()
        process.stdout.close()


def started_at(pid):
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


def record(home, pid, session_id=SESSION, **more):
    (home / "sessions").mkdir(parents=True, exist_ok=True)
    data = {"pid": pid, "sessionId": session_id, "cwd": "/x/repo", "entrypoint": "cli", **more}
    (home / "sessions" / f"{pid}.json").write_text(json.dumps(data))


needs_proc = pytest.mark.skipif(not Path("/proc").is_dir(), reason="needs /proc")


def test_a_session_nobody_has_is_not_open(claude_home):
    assert where_open(SESSION, Terminals()) is None


@needs_proc
def test_open_in_a_dashboard_terminal(claude_home, start):
    pid = start()
    record(claude_home, pid, procStart=started_at(pid))
    assert where_open(SESSION, Terminals(("t1", pid))) == {"where": "terminal", "terminal_id": "t1"}


@needs_proc
def test_open_outside_the_dashboard(claude_home, start):
    record(claude_home, start())
    assert where_open(SESSION, Terminals()) == {"where": "elsewhere"}
    assert where_open(OTHER, Terminals()) is None


@needs_proc
def test_a_record_of_a_chat_of_this_server_does_not_count(claude_home, start):
    pid = start()  # this server's child, as its chats' programs are
    record(claude_home, pid, entrypoint="sdk-py")
    assert where_open(SESSION, Terminals()) is None
    # A terminal's program is this server's child too, and may have inherited the entry point.
    assert where_open(SESSION, Terminals(("t1", pid))) == {"where": "terminal", "terminal_id": "t1"}


@needs_proc
def test_a_chat_of_another_eyeball_counts_as_open_elsewhere(claude_home):
    """Of a worktree's dashboard, or of a server that crashed and left its Claude behind."""
    other_server = subprocess.Popen(
        ["/bin/sh", "-c", "sleep 60 & echo $!; wait"], stdout=subprocess.PIPE, start_new_session=True, text=True)
    try:
        pid = int(other_server.stdout.readline())
        record(claude_home, pid, entrypoint="sdk-py")
        assert where_open(SESSION, Terminals()) == {"where": "elsewhere"}
        assert where_open(SESSION, Terminals(("t1", other_server.pid))) == {"where": "terminal", "terminal_id": "t1"}
    finally:
        os.killpg(other_server.pid, signal.SIGKILL)
        other_server.wait()
        other_server.stdout.close()


def test_a_chat_whose_server_cannot_be_told_counts_as_open_elsewhere(claude_home, monkeypatch):
    record(claude_home, os.getpid(), entrypoint="sdk-py")
    monkeypatch.setattr("eyeball.supervisor._HAS_PROC", False)
    monkeypatch.setenv("PATH", "")  # nor is there a `ps`
    monkeypatch.setattr("eyeball.supervisor.process_signature", lambda pid: "x")
    assert where_open(SESSION, Terminals()) == {"where": "elsewhere"}


def test_a_record_of_a_dead_process_does_not_count(claude_home):
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    record(claude_home, process.pid)
    assert where_open(SESSION, Terminals()) is None


@needs_proc
def test_a_pid_taken_by_another_process_does_not_count(claude_home, start):
    record(claude_home, start("other"), procStart="1")
    assert where_open(SESSION, Terminals()) is None


@needs_proc
@pytest.mark.parametrize("content", ["not json", "[]", '{"pid": "x"}', None])
def test_claude_in_a_terminal_without_a_readable_record_is_unknown(claude_home, start, content):
    pid = start()
    if content is not None:
        (claude_home / "sessions").mkdir(parents=True)
        (claude_home / "sessions" / f"{pid}.json").write_text(content)
    assert where_open(SESSION, Terminals(("t1", pid))) == {"where": "unknown"}


@needs_proc
def test_an_unreadable_record_outside_the_dashboard_says_nothing(claude_home, start):
    (claude_home / "sessions").mkdir(parents=True)
    (claude_home / "sessions" / "1.json").write_text("not json")
    assert where_open(SESSION, Terminals(("t1", start("bash")))) is None


@needs_proc
def test_a_terminal_whose_claude_has_another_session_is_not_in_the_way(claude_home, start):
    pid = start()
    record(claude_home, pid, OTHER)
    assert where_open(SESSION, Terminals(("t1", pid))) is None


def test_the_records_are_in_dot_claude_without_the_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setenv("HOME", str(tmp_path))
    record(tmp_path / ".claude", os.getpid())
    assert where_open(SESSION, Terminals()) == {"where": "elsewhere"}


def test_without_proc_a_live_terminal_cannot_be_looked_into(claude_home, monkeypatch):
    monkeypatch.setattr("eyeball.terminal._HAS_PROC", False)
    assert where_open(SESSION, Terminals(("t1", os.getpid()))) == {"where": "unknown"}
    assert where_open(SESSION, Terminals()) is None


# After /clear

CLEAR = prompt("<command-name>/clear</command-name>\n            <command-message>clear</command-message>")
AFTER_CLEAR = "This follows a /clear. What was said before it is a session of its own in the list."


def test_a_session_that_began_with_clear_says_so_at_its_top(tmp_path, claude_home):
    store(claude_home, tmp_path, [CLEAR, prompt("hi"), says(1)], SESSION)
    items, earlier = claude_history(SESSION, str(tmp_path))
    assert (items[0]["t"], items[0]["text"], earlier) == ("note", AFTER_CLEAR, False)
    assert [item["text"] for item in items[1:]] == ["hi", "ok"]


def test_a_clear_further_down_is_no_beginning(tmp_path, claude_home):
    store(claude_home, tmp_path, [prompt("hi"), says(1), CLEAR, says(2)], SESSION)
    items, _ = claude_history(SESSION, str(tmp_path))
    assert "note" not in [item["t"] for item in items]


def test_only_the_last_page_going_up_has_that_note(tmp_path, claude_home):
    store(claude_home, tmp_path, [CLEAR, *(says(place) for place in range(250))], SESSION)
    items, earlier = claude_history(SESSION, str(tmp_path))
    assert (items[0]["t"], earlier) == ("reply", True)
    above, earlier = claude_history(SESSION, str(tmp_path), before=items[0]["id"])
    assert (above[0]["text"], earlier) == (AFTER_CLEAR, False)


def test_a_chat_goes_up_through_all_its_sessions_with_one_note_at_each_seam(tmp_path, claude_home):
    ids = [str(uuid.UUID(int=number)) for number in range(1, 5)]
    store(claude_home, tmp_path, [CLEAR, prompt("a"), says(1)], ids[3])
    store(claude_home, tmp_path, [CLEAR, prompt("b"), says(2)], ids[2])
    store(claude_home, tmp_path, [CLEAR, prompt("only words")], ids[1])
    store(claude_home, tmp_path, [CLEAR, prompt("d"), says(4)], ids[0])

    def page(before):
        items, earlier = earlier_history(ids, str(tmp_path), before)
        return [item["text"] for item in items], earlier

    assert page("m4:0") == (["b", "ok", CLEARED, "only words", CLEARED, "d"], True)
    assert page("m2:0") == ([AFTER_CLEAR, "a", "ok", CLEARED, "b"], False)
