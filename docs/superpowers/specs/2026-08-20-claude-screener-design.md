# Letting Claude eyeball the queue: the screener

Date: 2026-08-20
Status: implemented; see below.

> **Since then** (checked against the code on 2026-10-25):
> - `--blocked-origins` is no longer passed, and the owned window is a normal tabbed window, not `--app` mode: the screener works on the human's screen. Verdicts are protected in the store instead, which refuses a verdict on a task while it is being screened.
> - The report server also has an `ensure_service` tool.
> - Screening shows in the Queue window (2026-10-01 floating windows, queue by page).

## Problem

Every eyeball task waits for the same scarce resource: a human with a
browser. Much of the queue is routine — does the page render, is the button
where the agent said it is — and a capable model with a browser can walk
those checks and come back with evidence. What it must not be able to do is
close the loop: `passed` means a human looked, and the entire verdict
history rests on that meaning.

So the screener gets a browser, a queue, and a ceiling. It can look, it can
report, and the best it can ever say is "this looked right to me" — a new
state below `passed`, from which only the human's click can go further.

## What we are building

A **screener**: a headless Claude session that eyeball spawns on the
human's click, drives a sandboxed browser through selected pending tasks,
and reports per task. The dashboard grows a checkbox on each pending task,
a select-all in the queue header, and an **"Eyeball with Claude (n)"**
button that dispatches the selection as one batch — one Claude session, one
browser, n tasks.

Decisions already settled:

- **A new status, `screened`**, non-terminal, reachable only from
  `pending`, and only by the screener's *looks-right*. Its other outcomes
  (*looks-wrong*, *could-not-check*) leave the task `pending` with the
  report attached.
- **The runner is a subsystem of `eyeball serve`** — a sibling of the
  supervisor, injectable into `create_app` the same way — not a separate
  CLI and not the authoring agent checking its own work.
- **Human clicks, per batch.** Nothing screens without a click on the
  dashboard. No auto-dispatch on `create_eyeball` in v1.
- **The screener never writes `note`.** The human's Fail flow can adopt a
  screener finding into the note with one click; the note remains a human
  act, because it is the bug report the next agent session trusts.
- **Token usage is metered per batch**, stored with the batch, and shown
  in the dashboard — see [Metering](#metering).
- **`eyeball serve` owns a real browser window by default** — an app-mode
  Chromium on a dedicated profile, whose lifetime is coupled to the
  server's in both directions, and whose CDP endpoint is what the screener
  drives when it is present — see [The owned browser window](#the-owned-browser-window).

## The guarantee, extended

The one guarantee — nothing an agent is given can mark its own work
verified — is untouched and gains a sibling:

- `store.set_verdict` still refuses any actor that is not a human.
- The new `store.record_screening` **cannot produce `passed`**. Its only
  status effect is `pending → screened`. This is enforced in the store, not
  in the caller, for the same reason the verdict check is.
- The screener's report tool lives in a screener-only MCP module, never in
  the agent-facing `mcp_server.py`, so the existing test — the verdict
  function's name must not appear in that file — keeps holding without
  amendment.

What this does *not* claim, stated as honestly as the README states the
`curl` case: the screener reads agent-authored pages, so a page can in
principle talk it into a rosy report. That is exactly why its ceiling is
`screened`, not `passed`, and why the badge means "pre-checked", never
"verified".

Two further honesty notes, same footing:

- The screener's ceiling is enforced twice: `record_screening` in the
  store, and `--blocked-origins` keeping its browser off the dashboard's
  own origin — without the latter, it could click Pass in the UI like any
  page-driving automation could.
- The owned window's CDP endpoint is a local escalation surface: any
  process on the machine could attach and drive the dashboard as the
  human. This grants nothing new — an agent with a shell can already
  `curl` with the header — but it is a second door of the same kind, so it
  stays loopback-only, on a random unpublished port, and named here.

## State model

`screened` joins `STATUSES` between `pending` and the verdicts:

- `pending → screened`: screener records *looks-right* for the current
  version of the work.
- `screened → passed | failed`: the human, exactly as from `pending`.
- `screened → pending`: the agent republishes or updates the task
  (`update_eyeball`, a new preview version). The evidence no longer
  describes the current work, the same reasoning that pins verdicts to
  preview versions.
- `screened` tasks still count as outstanding in `eyeball digest` — the
  human has not looked yet.

A screening is pinned to what it saw: the preview version it was shown, or
the commit under review. A `screened` badge always means *this* version was
screened. That pin is checked at write time: if the task changed while the
batch was running, `record_screening` keeps the report as evidence but does
not set `screened` — a *looks-right* for a version that is no longer the
current one moves nothing.

## Evidence

Schema migration to v3 adds one table:

```
screenings(
  id, task_id → tasks, batch_id,
  verdict,            -- looks_right | looks_wrong | could_not_check
  summary,            -- one paragraph, the screener's own words
  findings,           -- JSON: [{text, screenshot?}]
  preview_version,    -- NULL for routed tasks
  url,                -- what it actually loaded
  commit_sha,
  created_at
)

screening_batches(
  id, created_at, finished_at,
  task_ids,           -- JSON
  status,             -- running | finished | failed | timed_out
  usage,              -- JSON, see Metering
  cost_usd,
  log_path
)
```

Screenshots are files, not blobs: `.eyeball/screenings/<task_id>/<screening_id>/*.png`,
referenced by relative path from `findings`, served by a dashboard-guarded,
nosniff'd GET route. History is kept, like preview versions.

The TaskPane shows a task's latest screening: verdict, summary, findings
each with its screenshot, and per-finding **adopt into fail note** — which
copies the finding's text into the note field for the human to edit and
own before failing.

## The owned browser window

`eyeball serve` launches its own Chromium when it can: a **dedicated
profile** under `.eyeball/browser-profile/` (never the user's daily
browser), in `--app` mode pointing at the dashboard — an app window, no tab
strip — with CDP bound to loopback on an unpublished random port. When no
display or no Chromium is found, and under `--no-window`, serve behaves
exactly as today: print the URL, run headless, with a one-line note saying
why the window did not open.

Lifetime couples both ways:

- **The browser closing shuts eyeball down**, exactly as Ctrl+C does
  today. Services stay running — that promise is about services and does
  not change — and a screening batch in flight is killed, its unreported
  tasks backfilled `could_not_check` by the interrupted-batch rule below.
  The trigger is browser *process exit*, which is truthful only because
  the profile is dedicated: a shared profile would hand the window to an
  existing Chrome and lie about lifetime.
- **Serve shutting down closes the window**, because eyeball owns the
  process.

The window is also what makes screening watchable: when it is up, the
screener attaches to this browser over CDP and its pages open in front of
the human, live. Headless is the fallback, not a second mode to maintain —
the same runner, pointed at a browser it launched itself.

## The runner

`screener.py`, a sibling of `supervisor.py`. One batch at a time; a second
dispatch while one runs is a 409. A batch run:

1. **Mint a `batch_id`** and write a temp MCP config containing exactly two
   servers:
   - **Playwright MCP** (`npx @playwright/mcp`), attached to the owned
     browser via `--cdp-endpoint` when the window is up — screening
     happens in front of the human — and otherwise launching its own
     headless Chromium with `--isolated`: a fresh profile with none of the
     user's cookies. In both modes the dashboard's own origin is in
     `--blocked-origins` (the preview host stays reachable): a
     browser-driving screener could otherwise navigate to the dashboard
     and click Pass itself, and the header guard is no defence there,
     because the real dashboard JS sends the header.
   - **eyeball's report server** (`eyeball mcp --screener <batch_id>`),
     exposing a single tool,
     `report_screening(task_id, verdict, summary, findings)`, valid only
     for that batch's task ids. Reporting a task outside the batch is an
     error, not a write.
2. **Spawn `claude -p`** with `--strict-mcp-config`, an allowlist of only
   those two servers' tools — no Bash, no file tools; the confinement is
   structural, not prompted — and `--output-format stream-json` so usage
   and progress can be read from stdout as they happen.
   The prompt is assembled per task: title, `what_to_check`, the resolved
   URL (service `base_url` + `path`, or the hosted preview URL), note
   history, and the instruction to report every task even when a check is
   impossible — *could-not-check with the reason* beats silence.
3. **Watch with a hard timeout** (default 10 minutes per batch). On timeout
   or crash: kill the process group, record `could_not_check` ("session
   ended before reporting") for every unreported task, mark the batch
   `timed_out`/`failed`. The session log goes to
   `.eyeball/logs/screener-<batch_id>.log`.

Unlike services, the screener is eyeball's own ephemeral job: `eyeball
serve` shutting down kills it. No adoption, no survival across restarts —
an interrupted batch just records `could_not_check` on re-start when the
batch is found `running` with no live process.

Progress — which tasks are done, which remain, tokens so far — streams over
the existing SSE channel.

Prerequisites are probed, not assumed: no `claude` on PATH, or no `npx`,
disables the button with the reason shown in the panel, services-strip
style.

## Metering

The first question a first run should answer is *what did that cost* — so
the runner meters every batch from day one, from data it is already
holding: `claude -p --output-format stream-json` emits a `usage` block on
each assistant turn (input, output, cache-read and cache-creation tokens)
and a final result message with cumulative usage and `total_cost_usd`.

Stored per batch in `screening_batches.usage`:

- **Exact, from the stream**: cumulative input/output/cache tokens,
  `total_cost_usd`, turn count, wall-clock duration.
- **Context fill, in %**: last-turn context size (input + cache tokens)
  against the model's context window. This is the number that says whether
  a 10-task batch fits in one session or should be split.
- **Per-task share, roughly, in %**: turns are attributed to the task most
  recently being worked on, split at each `report_screening` call; each
  task's token share of the batch is derived from that. Approximate by
  design — the session reads the whole prompt once and interleaves — and
  labelled as such in the UI.

Shown in the dashboard: live token count on the running batch (SSE), and on
completion a one-line summary per batch — total tokens, cost, context fill
% — with the per-task rough split in the batch detail. Nothing is estimated
that the stream states exactly; nothing rough is displayed without saying
it is rough.

## API and dashboard

- `POST /api/screenings` `{task_ids: [...]}` — dashboard-header guarded,
  409 while a batch runs, 400 unless every id is `pending`. The browser
  names task ids only; URLs, prompts and file paths all come from the
  server's own store and config — the "browser never names a path" rule,
  unchanged.
- `GET /api/screenings/{id}/shot/{name}` — evidence images,
  dashboard-guarded, nosniff, correct image content type.
- QueueRail: a checkbox per pending task row; a select-all checkbox in the
  queue header that selects the *visible* (filtered) pending tasks;
  **"Eyeball with Claude (n)"** appears when n ≥ 1. While a batch runs the
  button is disabled and in-flight rows show a spinner.
- `screened` gets its own filter chip, count, and badge colour.

## Deliberately not in v1

- Auto-dispatch on `create_eyeball` (the click is the consent, like the
  services strip's Start button).
- Config knobs for model or browser command — hardcoded defaults until a
  real machine needs otherwise.
- Screener findings in `eyeball digest` — agents keep reading only human
  notes.
- Screener support for tasks needing login, and batches spanning multiple
  sessions.
- Window-mode configurability beyond `--no-window` — no config key, no
  choice of browser. Default when possible, flag to refuse.

## Testing

- **Store**: the `screened` transition matrix; migration to v3;
  `record_screening` cannot set `passed` (mirror of the verdict test);
  republish knocks `screened` back to `pending`.
- **Runner**: prompt assembly from tasks; stream-json parsing including the
  usage arithmetic (exact totals, context-fill %, per-task split);
  timeout → `could_not_check` backfill; report-tool batch confinement; the
  MCP config carries `--blocked-origins` with the dashboard origin in both
  browser modes. All against recorded stdout fixtures — no live Claude in
  the test suite.
- **Window mode**: lifetime coupling both ways against a fake browser
  process (exit → serve shuts down; serve shutdown → process killed);
  fallback to headless with the reason when launch fails; browser close
  mid-batch backfills `could_not_check`.
- **API**: guard, 409, id validation, with a fake runner injected into
  `create_app` exactly as the fake supervisor is.
- **Web**: selection logic in `lib/queue.ts` (select-all against filters,
  selection surviving SSE refreshes); QueueRail checkbox behaviour; api.ts
  sends the dashboard header on the new routes.
