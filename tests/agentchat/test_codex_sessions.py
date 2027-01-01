"""A repo's Codex sessions against a stand-in program: the list, what was said in one, and the program that reads them.
The answers are as from a real Codex 0.180.0."""

import asyncio
import json
import logging
import os
import signal
import subprocess
import uuid
from pathlib import Path

import pytest

from eyeball.agentchat import codex_sessions
from eyeball.agentchat.attachments import Attachment, for_claude
from eyeball.agentchat.codex_sessions import CodexReader
from eyeball.agentchat.model import cleared
from eyeball.errors import Conflict, EyeballError, NotFound

from .fake_codex import USER_AGENT, FakeCodex

SECRET = "the owner's own words"
KEY = b"k" * 32
A, B = str(uuid.UUID(int=1)), str(uuid.UUID(int=2))


@pytest.fixture
def codex(tmp_path):
    folder = tmp_path / "program"
    folder.mkdir()
    return FakeCodex(folder)


def run(test):
    return asyncio.run(asyncio.wait_for(test, 20))


def reading(codex, test, **changes):
    """Runs `test(reader)`; afterwards nothing of the reader is left."""
    async def all_of_it():
        reader = CodexReader(**{"cli": lambda: codex.cli, "files_key": KEY, **changes})
        try:
            return await test(reader)
        finally:
            await reader.close()
            assert not any(alive(start["pid"]) or Path(start["cwd"]).exists() for start in codex.starts)
    return run(all_of_it())


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def until(true):
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0.01)


def methods(codex):
    return [line["method"] for line in codex.received]


def sent(codex, method):
    return [line["params"] for line in codex.received if line["method"] == method]


# The list


def session(cwd, number=1, **over):
    id = str(uuid.UUID(int=number))
    return {"id": id, "sessionId": id, "parentThreadId": None, "preview": f"question {number}", "ephemeral": False,
            "historyMode": "paginated", "modelProvider": "openai", "createdAt": 1000 + number, "updatedAt": 2000 + number,
            "recencyAt": 2000 + number, "status": {"type": "notLoaded"}, "cwd": str(cwd), "cliVersion": "0.180.0",
            "source": "vscode", "gitInfo": {"sha": "60bcb3b", "branch": "main", "originUrl": None}, "name": None,
            "turns": [], **over}


def page(*data, then=None):
    return {"data": list(data), "nextCursor": then, "backwardsCursor": None}


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "x" / "repo"
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "start")
    return path


def test_the_list_holds_the_repo_its_subfolders_and_present_worktrees(codex, repo):
    x = repo.parent
    git(repo, "worktree", "add", "-q", str(x / "tree"))
    folders = [repo, repo / "sub", x / "tree", x / "repo-2", x, repo / ".eyeball" / "screenings" / "3"]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
    codex.on("thread/list", {"pages": {"": page(*(
        session(folder, number) for number, folder in enumerate([*folders, repo / "gone"], 1)))}})

    rows = reading(codex, lambda reader: reader.list(repo))

    assert [row["cwd"] for row in rows] == [str(x / "tree"), str(repo / "sub"), str(repo)]
    assert rows[2] == {"session_id": A, "title": "question 1", "branch": "main", "cwd": str(repo), "changed": 2001}
    [asked] = sent(codex, "thread/list")
    # Of every provider; no word of the folder, whose filter knows only that very one, nor of the sources.
    assert asked["modelProviders"] == [] and not asked.keys() & {"cwd", "sourceKinds", "archived"}


def test_two_pages_are_joined_newest_first(codex, repo):
    codex.on("thread/list", {"pages": {"": page(session(repo, 1), session(repo, 3), then="c2"),
                                       "c2": page(session(repo, 3, preview="again"), session(repo, 2))}})
    rows = reading(codex, lambda reader: reader.list(repo))
    assert [row["title"] for row in rows] == ["question 3", "question 2", "question 1"]


@pytest.mark.parametrize("broken", [
    "odd", {}, {"id": None}, {"id": "../x"}, {"cwd": None}, {"cwd": "\0"}, {"cwd": ""}, {"cwd": "sub"}, {"updatedAt": None}, {"updatedAt": "1"},
    {"preview": None}])
def test_a_broken_row_is_left_out(codex, repo, broken, caplog, monkeypatch):
    (repo / "sub").mkdir()
    monkeypatch.chdir(repo)  # as the server's own folder may be
    row = {**session(repo, 2, name=None), "note": SECRET, **broken} if broken and broken != "odd" else broken
    codex.on("thread/list", {"pages": {"": page(row, session(repo, 1))}})
    assert [row["session_id"] for row in reading(codex, lambda reader: reader.list(repo))] == [A]
    assert SECRET not in caplog.text


def test_titles(codex, repo):
    told = for_claude("Look at it", [Attachment("f1", "a.png", 1, "/x/a.png")], KEY)
    only_files = for_claude("", [Attachment("f1", "a.png", 1, "/x/a.png")], KEY)
    rows = [session(repo, 1, name="Release notes"), session(repo, 2, preview=told), session(repo, 3, preview=only_files),
            session(repo, 4, preview="one\n two " + "x" * 500), session(repo, 5, preview=""),
            session(repo, 6, name=" ", gitInfo=None)]
    codex.on("thread/list", {"pages": {"": page(*rows)}})
    listed = reading(codex, lambda reader: reader.list(repo))[::-1]
    assert [row["title"] for row in listed] == [
        "Release notes", "Look at it", "Attached files", "one two " + "x" * 192 + "…", "", "question 6"]
    assert listed[5]["branch"] is None


def test_it_works_signed_out_and_opens_no_session(codex, repo):
    """Nobody is asked about, so nobody has to be signed in. What the reader is asked by Codex is refused."""
    codex.on("account/read", {"result": {"account": None, "requiresOpenaiAuth": True}})
    codex.on("thread/list", {"send": {"id": 7, "method": "account/chatgptAuthTokens/refresh", "params": {}}},
             {"pages": {"": page(session(repo))}})
    codex.on("thread/items/list", {"pages": {A: page()}})

    async def test(reader):
        assert len(await reader.list(repo)) == 1
        assert await reader.history([A], str(repo), None) == ([], False)
        assert "error" in await codex.gets(id=7)
    reading(codex, test)
    assert [line["method"] for line in codex.received if "method" in line] == [
        "initialize", "initialized", "thread/list", "thread/items/list"]


# What was said


def entry(item):
    return {"turnId": "tu-1", "item": item, "startedAtMs": 1, "completedAtMs": 2, "outputDeferred": False}


def asks(number, text=None):
    return entry({"type": "userMessage", "id": f"u{number}", "clientId": None,
                  "content": [{"type": "text", "text": text or f"q{number}", "text_elements": []}]})


def says(number):
    return entry({"type": "agentMessage", "id": f"m{number}", "text": f"a{number}", "phase": "final_answer",
                  "questions": None})


def thinks(number):
    return entry({"type": "reasoning", "id": f"r{number}", "summary": [], "content": []})


def runs(number, cwd):
    return entry({"type": "commandExecution", "id": f"exec-{number}", "command": "/bin/bash -lc 'cat a.py'",
                  "cwd": str(cwd), "processId": "8392", "status": "completed", "aggregatedOutput": "x = 1\n",
                  "exitCode": 0})


def stored(entries, size=100, id=A):
    """The pages of a session, given from the oldest item on, as `sortDirection: "desc"` gives them."""
    newest = entries[::-1]
    pages = [newest[start:start + size] for start in range(0, len(newest), size)] or [[]]
    return {f"{id} c{number}" if number else id: page(*each, then=f"c{number + 1}" if number + 1 < len(pages) else None)
            for number, each in enumerate(pages)}


def texts(items):
    return [item.get("text") for item in items]


def test_history_is_the_items_of_the_chat_from_the_oldest_on(codex, repo):
    codex.on("thread/items/list", {"pages": stored([asks(1), thinks(1), runs(1, repo), "odd", {"item": None}, says(1)], 2)})
    items, earlier = reading(codex, lambda reader: reader.history([A], str(repo), None))
    assert ([(item["id"], item["t"]) for item in items], earlier) == (
        [("u1", "user"), ("exec-1", "action"), ("m1", "reply")], False)
    assert items[1]["input"] == {"command": "cat a.py"} and items[1]["result"] == "x = 1\n"  # in the session's folder
    assert all(params["sortDirection"] == "desc" and params["threadId"] == A
               for params in sent(codex, "thread/items/list"))


def test_output_that_was_not_loaded_is_said_to_be_missing(codex, repo):
    left_out, whole = runs(1, repo), runs(2, repo)
    left_out["outputDeferred"], left_out["item"]["aggregatedOutput"] = True, None
    codex.on("thread/items/list", {"pages": stored([left_out, whole])})
    items, _ = reading(codex, lambda reader: reader.history([A], str(repo), None))
    assert [item["result"] for item in items] == ["(The output was not loaded.)", "x = 1\n"]


def test_earlier_items_neither_repeat_nor_skip(codex, repo):
    entries = [each for number in range(230) for each in (asks(number), thinks(number), says(number))]
    codex.on("thread/items/list", {"pages": stored(entries)})

    async def test(reader):
        pages, before = [], None
        while True:
            items, earlier = await reader.history([A], str(repo), before)
            pages.append(items)
            if not earlier:
                return pages
            assert len(items) <= 200 and items[0]["t"] == "reply"
            before = items[0]["id"]
    pages = reading(codex, test)
    assert [len(each) for each in pages] == [199, 200, 61]
    assert texts([item for each in pages[::-1] for item in each]) == [
        text for number in range(230) for text in (f"q{number}", f"a{number}")]


def test_no_more_is_read_than_is_shown(codex, repo):
    codex.on("thread/items/list", {"pages": stored([says(number) for number in range(1000)])})
    items, earlier = reading(codex, lambda reader: reader.history([A], str(repo), None))
    assert (len(items), items[0]["text"], earlier) == (200, "a800", True)
    assert len(sent(codex, "thread/items/list")) == 3


@pytest.mark.parametrize("count, pages", [(200, [200]), (201, [200, 1])])
def test_there_is_more_only_if_something_is_left(codex, repo, count, pages):
    codex.on("thread/items/list", {"pages": stored([thinks(0), *(says(number) for number in range(count))])})

    async def test(reader):
        items, earlier = await reader.history([A], str(repo), None)
        found = [len(items)]
        while earlier:
            items, earlier = await reader.history([A], str(repo), items[0]["id"])
            found.append(len(items))
        return found
    assert reading(codex, test) == pages


def test_a_page_goes_up_to_a_reply_or_an_action_however_far(codex, repo):
    codex.on("thread/items/list", {"pages": stored([says(0), says(1), *(asks(number) for number in range(2, 302))])})
    items, earlier = reading(codex, lambda reader: reader.history([A], str(repo), None))
    assert (len(items), items[0]["text"], earlier) == (301, "a1", True)


def test_it_gives_one_reply_however_far_back(codex, repo):
    codex.on("thread/items/list", {"pages": {**stored([says(number) for number in range(300)]),
                                             **stored([says(900), runs(1, repo), asks(1)], id=B)}})

    async def test(reader):
        assert await reader.reply([B, A], str(repo), "m900") == "a900"
        assert len(sent(codex, "thread/items/list")) == 1  # it stops where it is found
        assert await reader.reply([B, A], str(repo), "m0") == "a0"
        for id in ("u1", "exec-1", "m999"):
            with pytest.raises(NotFound):
                await reader.reply([B, A], str(repo), id)
    reading(codex, test)


@pytest.mark.parametrize("before", ["m9", "", "u1"])
def test_a_before_that_is_not_there_is_refused(codex, repo, before):
    codex.on("thread/items/list", {"pages": stored([asks(1), says(1)])})
    with pytest.raises(NotFound):
        reading(codex, lambda reader: reader.history([A], str(repo), before))


def test_a_chat_goes_up_into_its_session_from_before_clear(codex, repo):
    codex.on("thread/items/list", {"pages": {**stored([asks(1), says(1)]), **stored([asks(2), says(2)], id=B)}})

    async def test(reader):
        return [await reader.history([B, A], str(repo), before) for before in ("m2", "m1")]
    (whole, more), (rest, none) = reading(codex, test)
    assert (texts(whole), more) == (["q1", "a1", cleared("Codex"), "q2"], False)
    assert (texts(rest), none) == (["q1"], False)


def test_files_are_shown_by_name(codex, repo):
    told = for_claude("Read it", [Attachment("f1", "plan.pdf", 1, "/x/plan.pdf")], KEY)
    codex.on("thread/items/list", {"pages": stored([asks(1, told)])})
    [item], _ = reading(codex, lambda reader: reader.history([A], str(repo), None))
    assert (item["text"], item["files"]) == ("Read it", [{"name": "plan.pdf"}])


def test_what_codex_says_against_it_is_for_the_owner_only(codex, repo, caplog):
    codex.on("thread/items/list", {"error": {"code": -32600, "message": f"no rollout found: {SECRET}"}})

    async def test(reader):
        with caplog.at_level(logging.DEBUG), pytest.raises(EyeballError, match=SECRET):
            await reader.history([A], str(repo), None)
        with pytest.raises(EyeballError):  # the same program goes on
            await reader.history([A], str(repo), None)
    reading(codex, test)
    assert SECRET not in caplog.text and len(codex.starts) == 1


# The program


@pytest.fixture
def listing(codex, repo):
    codex.on("thread/list", {"pages": {"": page(session(repo))}})
    return codex


def test_it_starts_in_an_empty_folder_of_its_own(listing, repo, monkeypatch):
    monkeypatch.setenv("EYEBALL_CHAT_TOKEN", SECRET)
    monkeypatch.chdir(repo)

    async def test(reader):
        await reader.list(repo)
        [start] = listing.starts
        folder = Path(start["cwd"])
        assert os.listdir(folder) == [] and folder.stat().st_mode & 0o077 == 0
        assert not folder.is_relative_to(repo) and SECRET not in json.dumps(start)
    reading(listing, test)


def test_calls_at_the_same_time_share_one_program(listing, repo):
    async def test(reader):
        assert [len(rows) for rows in await asyncio.gather(*(reader.list(repo) for _ in range(4)))] == [1] * 4
        await reader.list(repo)
    reading(listing, test)
    assert len(listing.starts) == 1


def test_it_ends_when_unused_and_starts_again(listing, repo, monkeypatch):
    assert codex_sessions.IDLE_SECONDS == 60
    monkeypatch.setattr(codex_sessions, "IDLE_SECONDS", 0.6)

    async def test(reader):
        for _ in range(4):  # each use counts anew
            await reader.list(repo)
            await asyncio.sleep(0.25)
        [start] = listing.starts
        await until(lambda: not alive(start["pid"]) and not Path(start["cwd"]).exists())
        assert len(await reader.list(repo)) == 1
    reading(listing, test)
    assert len(listing.starts) == 2


def test_it_does_not_end_while_it_is_used(codex, repo, monkeypatch):
    monkeypatch.setattr(codex_sessions, "IDLE_SECONDS", 0.05)
    codex.on("thread/list")

    async def test(reader):
        listed = asyncio.create_task(reader.list(repo))
        await codex.gets("thread/list")
        await asyncio.sleep(0.4)
        codex.play({"result": page(session(repo)), "to": "thread/list"})
        assert len(await listed) == 1
    reading(codex, test)


def test_it_survives_that_codex_ends_by_itself(listing, repo):
    listing.on("thread/items/list", {"exit": 3})

    async def test(reader):
        await reader.list(repo)
        with pytest.raises(EyeballError, match="Codex has ended"):  # while it is used
            await reader.history([A], str(repo), None)
        assert len(await reader.list(repo)) == 1
        os.kill(listing.starts[1]["pid"], signal.SIGKILL)  # between two uses
        await until(lambda: not alive(listing.starts[1]["pid"]))
        await asyncio.sleep(0.1)
        assert len(await reader.list(repo)) == 1
    reading(listing, test)
    assert len(listing.starts) == 3


def test_one_that_does_not_answer_is_not_asked_again(listing, repo, monkeypatch):
    monkeypatch.setattr(codex_sessions, "_CALL_SECONDS", 0.3)
    listing.on("thread/items/list")

    async def test(reader):
        with pytest.raises(EyeballError, match="did not answer in time"):
            await reader.history([A], str(repo), None)
        assert len(await reader.list(repo)) == 1
    reading(listing, test)
    assert len(listing.starts) == 2


def test_an_old_codex_is_refused_with_the_version_that_is_needed(tmp_path, repo):
    (tmp_path / "old").mkdir()
    old = FakeCodex(tmp_path / "old", version="0.179.9")

    async def test(reader):
        for _ in range(2):
            with pytest.raises(EyeballError, match=r"0\.179\.9 is too old.* needs 0\.180\.0 or newer"):
                await reader.list(repo)
    reading(old, test)
    assert set(methods(old)) == {"initialize"} and len(old.starts) == 2  # it may be a newer one the next time


def test_without_codex_it_says_so(codex, repo):
    def missing():
        raise Conflict("Codex was not found on this computer.")

    with pytest.raises(Conflict, match="not found"):
        reading(codex, lambda reader: reader.list(repo), cli=missing)
    assert codex.starts == []


def test_one_who_leaves_ends_nothing_for_the_others(listing, repo):
    listing.on("initialize")

    async def test(reader):
        first, second = (asyncio.create_task(reader.list(repo)) for _ in range(2))
        await listing.gets("initialize")
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        listing.play({"result": {"userAgent": USER_AGENT.format("0.180.0")}, "to": "initialize"})
        assert len(await second) == 1
    reading(listing, test)
    assert len(listing.starts) == 1


def test_it_ends_with_the_server(codex, repo):
    codex.on("thread/list")

    async def test(reader):
        nonlocal stopping
        listed = asyncio.create_task(reader.list(repo))
        await codex.gets("thread/list")
        stopping = True
        with pytest.raises(EyeballError, match="ending"):
            await listed
    stopping = False
    reading(codex, test, stopping=lambda: stopping)


def test_closing_ends_what_is_being_read(codex, repo):
    codex.on("thread/list")

    async def test(reader):
        listed = asyncio.create_task(reader.list(repo))
        await codex.gets("thread/list")
        await reader.close()
        with pytest.raises(EyeballError, match="Codex has ended"):
            await listed
    reading(codex, test)


def test_it_has_a_time_limit(codex, repo, monkeypatch):
    monkeypatch.setattr(codex_sessions, "LIMIT_SECONDS", 0.5)
    codex.on("thread/list")
    with pytest.raises(EyeballError, match="took too long"):
        reading(codex, lambda reader: reader.list(repo))


def test_a_list_that_gives_the_same_cursor_again_ends(codex, repo):
    codex.on("thread/list", {"result": page(session(repo), then="c1")})
    assert len(reading(codex, lambda reader: reader.list(repo))) == 1
    assert len(sent(codex, "thread/list")) == 2
