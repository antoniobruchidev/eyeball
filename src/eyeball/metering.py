"""Token accounting for a screener session, from claude's stream-json stdout.

Nothing here estimates what the stream states exactly (totals, cost); the
one rough number — per-task share — is attributed by turns, split at each
report_screening call, and callers label it rough. A crashed session that
never emitted its result message still yields a best-effort result summed
from the assistant messages seen, with cost_usd None: partial truth beats
none after a timeout.
"""

from __future__ import annotations

import json

REPORT_TOOL = "mcp__eyeball_report__report_screening"
DEFAULT_CONTEXT_WINDOW = 200_000


class Meter:
    def __init__(self) -> None:
        self.reported: list[int] = []
        self.output_tokens_so_far = 0
        self._bucket = 0                 # output tokens since the last report
        self._per_task: dict[str, int] = {}
        self._seen_output = 0
        self._last_context = 0
        self._window = DEFAULT_CONTEXT_WINDOW
        self._result_msg: dict | None = None
        self.rate_limit: dict | None = None
        # Everything the session SAYS across the bridge, captured from the
        # stream the runner owns rather than trusted from the screener.
        # Incoming replies never appear in the stream (probed empirically),
        # so this log is deliberately one-directional — the spec's audit
        # asymmetry, not an oversight.
        self.bridge: list[dict] = []

    def feed(self, line: str) -> None:
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            return
        if not isinstance(event, dict):
            return
        if event.get("type") == "rate_limit_event":
            info = event.get("rate_limit_info")
            if isinstance(info, dict):
                # Keep the latest: status flips allowed -> warning -> rejected
                # as the subscription window fills, and resetsAt says when it
                # empties. There is no numeric percent in the stream; this is
                # the whole of what a headless session is told.
                self.rate_limit = info
        elif event.get("type") == "assistant":
            self._feed_assistant(event.get("message") or {})
        elif event.get("type") == "result":
            self._result_msg = event
            for usage in (event.get("modelUsage") or {}).values():
                window = usage.get("contextWindow")
                if isinstance(window, int) and window > 0:
                    self._window = max(self._window, window)

    def _feed_assistant(self, message: dict) -> None:
        usage = message.get("usage") or {}
        output = usage.get("output_tokens") or 0
        self._seen_output += output
        self.output_tokens_so_far = self._seen_output
        self._bucket += output
        self._last_context = (
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
        )
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name")
                if name == "ListAgents":
                    self.bridge.append({"kind": "listed"})
                elif name == "SendMessage":
                    tool_input = block.get("input") or {}
                    self.bridge.append({
                        "kind": "sent",
                        "to": str(tool_input.get("to") or ""),
                        "text": str(tool_input.get("message") or ""),
                        "summary": str(tool_input.get("summary") or ""),
                    })
                elif name == REPORT_TOOL:
                    task_id = (block.get("input") or {}).get("task_id")
                    if task_id is not None:
                        try:
                            task_id_int = int(task_id)
                        except (TypeError, ValueError):
                            # Model-controlled tool input; feed() never raises —
                            # a malformed task_id here must not kill an
                            # otherwise-fine batch. Drop this one block.
                            continue
                        self.reported.append(task_id_int)
                        key = str(task_id)
                        self._per_task[key] = (
                            self._per_task.get(key, 0) + self._bucket
                        )
                        self._bucket = 0

    def result(self) -> dict:
        final = self._result_msg or {}
        usage = final.get("usage") or {}
        output = usage.get("output_tokens") or self._seen_output
        input_ = usage.get("input_tokens") or 0
        cache_read = usage.get("cache_read_input_tokens") or 0
        cache_new = usage.get("cache_creation_input_tokens") or 0
        attributed = sum(self._per_task.values()) + self._bucket

        def pct(part: int, whole: int) -> float:
            return round(100.0 * part / whole, 1) if whole else 0.0

        out = {
            "input_tokens": input_,
            "output_tokens": output,
            "cache_read_tokens": cache_read,
            "cache_creation_tokens": cache_new,
            "total_tokens": input_ + output + cache_read + cache_new,
            # What actually draws down a subscription window: cache reads
            # are weighted to nearly nothing there, so they stay out of this
            # figure and report separately.
            "spend_tokens": input_ + output + cache_new,
            "rate_limit": self.rate_limit,
            "cost_usd": final.get("total_cost_usd"),
            "turns": final.get("num_turns"),
            "duration_ms": final.get("duration_ms"),
            "context_fill_pct": pct(self._last_context, self._window),
            "per_task_pct": {
                key: pct(tokens, attributed)
                for key, tokens in self._per_task.items()
            },
            "overhead_pct": pct(self._bucket, attributed),
        }
        if self.bridge:
            out["bridge"] = list(self.bridge)
        return out
