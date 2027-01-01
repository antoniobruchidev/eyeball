"""Reading a long session in a program of its own: one at a time, and gone when nobody waits for it any more."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from eyeball.agentchat import reading
from eyeball.agentchat.reading import HistoryReader
from eyeball.errors import EyeballError, NotFound

from .test_sessions import OTHER, SESSION, prompt, says, store

SECRET = "the owner's own words"


@pytest.fixture(autouse=True)
def claude_home(tmp_path, monkeypatch):
    home = tmp_path / "claude-home"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return home


def run(test):
    return asyncio.run(asyncio.wait_for(test, 20))


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """Runs this Python text in place of the program."""
    def use(text):
        program = tmp_path / "stand_in.py"
        program.write_text(text)
        monkeypatch.setattr(reading, "_COMMAND", (sys.executable, str(program)))
    return use


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def appears(path):
    while not path.exists() or not path.read_text():
        await asyncio.sleep(0.01)
    return path.read_text()


def test_it_gives_one_reply_of_one_of_the_sessions(tmp_path, claude_home):
    store(claude_home, tmp_path, [prompt("one"), says(1), prompt("two"), says(3)], SESSION)
    store(claude_home, tmp_path, [prompt("three"), says(5)], OTHER)

    async def test():
        reader = HistoryReader()
        assert await reader.reply([OTHER, SESSION], str(tmp_path), "m1:0") == "ok"
        for sessions, id in (([OTHER], "m1:0"), ([SESSION], "m9:0"), ([], "m1:0")):
            with pytest.raises(NotFound):
                await reader.reply(sessions, str(tmp_path), id)
    run(test())


def test_it_gives_what_the_session_holds(tmp_path, claude_home, monkeypatch):
    (tmp_path / "eyeball.py").write_text("raise SystemExit('not this one')")  # the folder it is started from is no source
    monkeypatch.chdir(tmp_path)
    store(claude_home, tmp_path, [prompt("one \ud83d"), says(1), prompt("two"), says(3)], SESSION)
    store(claude_home, tmp_path, [prompt("three"), says(5)], OTHER)

    async def test():
        reader = HistoryReader()
        items, earlier = await reader.read([SESSION], str(tmp_path))
        assert ([item["text"] for item in items], earlier) == (["one \ud83d", "ok", "two", "ok"], False)
        items, _ = await reader.read([SESSION], str(tmp_path), before="m3:0")
        assert [item["text"] for item in items] == ["one \ud83d", "ok", "two"]
        items, _ = await reader.read([OTHER, SESSION], str(tmp_path), before="m5:0")
        assert [item["text"] for item in items][-1] == "three" and len(items) == 6
        with pytest.raises(NotFound):
            await reader.read([SESSION], str(tmp_path), before="m9:0")
    run(test())


def test_one_is_read_at_a_time(tmp_path, stand_in):
    stand_in(f"""
import os, time
os.mkdir({str(tmp_path / 'busy')!r})  # fails if another one is at it
time.sleep(0.1)
os.rmdir({str(tmp_path / 'busy')!r})
print('{{"items": [], "earlier": false}}')
""")

    async def test():
        reader = HistoryReader()
        assert await asyncio.gather(*(reader.read([SESSION], "/") for _ in range(3))) == [([], False)] * 3
    run(test())


def test_it_ends_with_the_one_who_asked(tmp_path, stand_in):
    pid = tmp_path / "pid"
    stand_in(f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)")

    async def test():
        reader = HistoryReader()
        asked = asyncio.create_task(reader.read([SESSION], "/"))
        number = int(await appears(pid))
        asked.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asked
        assert not alive(number)
    run(test())


def test_it_ends_with_the_server(tmp_path, stand_in):
    pid = tmp_path / "pid"
    stand_in(f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)")

    async def test():
        stopping = False
        reader = HistoryReader(lambda: stopping)
        both = [asyncio.create_task(reader.read([SESSION], "/")) for _ in range(2)]
        number = int(await appears(pid))
        stopping = True
        for asked in both:
            with pytest.raises(EyeballError, match="ending"):
                await asked
        assert not alive(number)
    run(test())


def test_it_has_a_time_limit(tmp_path, stand_in, monkeypatch):
    monkeypatch.setattr(reading, "LIMIT_SECONDS", 0.3)
    stand_in("import time; time.sleep(60)")

    async def test():
        with pytest.raises(EyeballError, match="took too long"):
            await HistoryReader().read([SESSION], "/")
    run(test())


@pytest.mark.parametrize("text", [
    f"import sys; print({SECRET!r}, file=sys.stderr); print({SECRET!r}); sys.exit(3)", f"print({SECRET!r})", "",
    "print('[]')", "import os; os.kill(os.getpid(), 9)"])
def test_a_failure_is_said_plainly_and_logged_without_text(stand_in, caplog, capfd, text):
    stand_in(text)

    async def test():
        with pytest.raises(EyeballError) as raised:
            await HistoryReader().read([SESSION], "/")
        assert str(raised.value) == "What was said in this session could not be read. Try again."
    run(test())
    out = capfd.readouterr()
    assert SECRET not in caplog.text + out.out + out.err and "could not be read" in caplog.text


def test_it_gets_no_more_of_the_environment_than_it_needs(tmp_path, stand_in, monkeypatch):
    seen = tmp_path / "seen"
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    stand_in(f"""
import json, os, sys
asked = json.load(sys.stdin)
open({str(seen)!r}, 'w').write(json.dumps([dict(os.environ), sys.argv[1:], asked, os.getcwd()]))
print('{{"items": [], "earlier": false}}')
""")
    run(HistoryReader(files_key=b"key").read([SESSION], "/x"))
    env, arguments, asked, cwd = json.loads(seen.read_text())
    assert env.keys() - {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"} <= {"PATH", "HOME", "CLAUDE_CONFIG_DIR", "PYTHONPATH"}
    assert "CLAUDE_CONFIG_DIR" in env and arguments == [] and cwd == "/"
    assert asked == {"session_ids": [SESSION], "cwd": "/x", "before": None, "files_key": b"key".hex()}


def test_the_loop_goes_on_meanwhile(stand_in):
    stand_in("import time; time.sleep(0.3); print('{\"items\": [], \"earlier\": false}')")

    async def test():
        asked = asyncio.create_task(HistoryReader().read([SESSION], "/"))
        longest, before = 0, time.monotonic()
        while not asked.done():
            await asyncio.sleep(0.01)
            longest, before = max(longest, time.monotonic() - before), time.monotonic()
        assert longest < 0.2
    run(test())


def test_a_child_whose_server_was_killed_ends_by_itself():
    """Nobody is there to end it then, and it may hold a gigabyte."""
    began = time.monotonic()
    slow = "import time\nfrom eyeball.agentchat import reading, sessions\nreading._CHILD_SECONDS = 1\n" \
           "sessions.earlier_history = lambda *asked: time.sleep(15)\nreading._main()\n"
    ended = subprocess.run([sys.executable, "-c", slow], capture_output=True, timeout=30,
                           input=b'{"session_ids": [], "cwd": "/", "before": null, "files_key": ""}')
    assert ended.returncode == -signal.SIGALRM and time.monotonic() - began < 10
    assert reading._CHILD_SECONDS > reading.LIMIT_SECONDS  # so that a server that lives says it took too long
