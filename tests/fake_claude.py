"""A claude -p stand-in for runner tests. Emits stream-json; optionally reports."""
import json
import os
import sys
import time
from pathlib import Path


def arg_after(flag):
    argv = sys.argv
    return argv[argv.index(flag) + 1] if flag in argv else None


def main():
    mode = os.environ.get("FAKE_CLAUDE_MODE", "reports_all")
    if mode == "hang":
        time.sleep(600)
        return
    config_path = arg_after("--mcp-config")
    mcp = json.loads(Path(config_path).read_text())
    report_args = mcp["mcpServers"]["eyeball_report"]["args"]
    batch_id = int(report_args[report_args.index("--screener") + 1])

    sys.path.insert(0, os.environ["EYEBALL_SRC"])
    from eyeball import config as cfg, store
    eyeball_dir = cfg.require_dir(Path.cwd())
    conn = store.connect(cfg.db_path(eyeball_dir))
    total_input = 0
    total_output = 0
    try:
        batch = store.get_batch(conn, batch_id)
        for i, task_id in enumerate(batch["task_ids"]):
            if mode == "reports_first_only" and i > 0:
                break
            store.record_screening(
                conn, batch_id=batch_id, task_id=task_id,
                verdict="looks_right", summary="stub looked, stub liked it",
            )
            total_input += 100
            total_output += 50
            print(json.dumps({
                "type": "assistant",
                "message": {
                    "usage": {"input_tokens": 100, "output_tokens": 50,
                              "cache_read_input_tokens": 0,
                              "cache_creation_input_tokens": 0},
                    "content": [{
                        "type": "tool_use",
                        "name": "mcp__eyeball_report__report_screening",
                        "input": {"task_id": task_id},
                    }],
                },
            }), flush=True)
    finally:
        conn.close()
    # The real claude CLI's final "result" message carries the whole
    # session's cumulative usage, not one turn's — so this totals what the
    # loop above emitted rather than repeating a single turn's numbers.
    print(json.dumps({
        "type": "result", "subtype": "success", "total_cost_usd": 0.05,
        "num_turns": 2, "duration_ms": 1200,
        "usage": {"input_tokens": total_input, "output_tokens": total_output,
                  "cache_read_input_tokens": 0,
                  "cache_creation_input_tokens": 0},
        "modelUsage": {},
    }), flush=True)


if __name__ == "__main__":
    main()
