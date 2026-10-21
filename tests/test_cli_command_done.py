import json

from eyeball import cli
from test_cli_reply import _Recorder, server  # noqa: F401  (fixture)


def test_command_done_is_a_silent_no_op(server, monkeypatch, capsys):
    # Old settings.json files still run `eyeball command-done` on every Bash
    # call, so the command stays: it must read stdin, say nothing, and never
    # reach the server.
    import io
    monkeypatch.setenv("EYEBALL_TERMINAL_SESSION", "abc")
    monkeypatch.setenv("EYEBALL_REPLY_URL", f"{server}/api/terminal/sessions/abc/replies")
    monkeypatch.setenv("EYEBALL_REPLY_TOKEN", "tok")
    stdin = io.StringIO(json.dumps({
        "session_id": "s", "hook_event_name": "PostToolUse", "tool_name": "Bash",
        "tool_input": {"command": "echo hi"},
        "tool_response": {"stdout": "hi", "stderr": "", "interrupted": False},
    }))
    monkeypatch.setattr("sys.stdin", stdin)
    assert cli.main(["command-done"]) == 0
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""
    assert _Recorder.received == []
