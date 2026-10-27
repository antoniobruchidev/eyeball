# The screener

The screener is a Claude session that pre-checks the tasks you select: it
opens each task's URL, checks what `what_to_check` says, and reports back.
Back to the [README](../README.md).

## Contents

- [Running a batch](#running-a-batch)
  - [Selecting tasks](#selecting-tasks)
  - [Order](#order)
- [The screened status](#the-screened-status)
  - [A pre-check, not a pass](#a-pre-check-not-a-pass)
  - [When it resets](#when-it-resets)
- [What the session can do](#what-the-session-can-do)
  - [Its tools](#its-tools)
  - [Talking to other Claude sessions](#talking-to-other-claude-sessions)
  - [The browser it uses](#the-browser-it-uses)
- [Cost and usage](#cost-and-usage)
  - [The batch summary](#the-batch-summary)
  - [Per-task estimate](#per-task-estimate)

## Running a batch

### Selecting tasks

Every pending task has a checkbox, and the queue header has a select-all.
Selecting at least one task turns on an **Eyeball with Claude (n)** button.
Click it, and eyeball starts one Claude session with one browser for the
whole batch, however many tasks you selected.

[Probe tasks](sharing.md#the-probe-token) are human-only, and the screener
refuses them.

### Order

Tasks are screened strictly one at a time, in the order you selected them.

## The screened status

### A pre-check, not a pass

`screened` is the only status the screener's report can produce. It sits
between `pending` and the verdicts and is not a verdict itself. Treat a
screened task exactly like a pending one until you have looked yourself.
Only you set `passed`. See [Security model](security.md#the-screener-tops-out-at-screened).

### When it resets

Editing the task, or an agent republishing a preview onto it, sends it
straight back to `pending`, because what the screener saw is no longer
what is there.

## What the session can do

### Its tools

The session can look, report, and start what it needs, nothing more. Its
`claude -p` process runs with `--strict-mcp-config` and exactly two MCP
servers:

- a Playwright browser
- `eyeball mcp --screener <batch>`, scoped to that batch's task ids, with
  two tools:
  - `report_screening`, which can't move a task past `screened`
  - `ensure_service`, which starts a declared [service](services.md)
    through the same route as your Start button (it never stops one), so a
    task whose app is down gets brought up instead of written off

Bash and every other built-in tool are explicitly denied, not just left
out.

### Talking to other Claude sessions

The session also has two harness tools, `ListAgents` and `SendMessage`. It
can find other live Claude sessions on the machine and ask one to bring an
app up or to answer a question it can't judge alone.

Everything the screener sends is logged by the runner straight from the
session stream, not taken on the screener's word. It appears as a
collapsible bridge log under the last-run line.

The log is one-sided, on purpose and openly. A reply isn't part of that
stream, so what the screener heard only shows up where it quotes the reply
in a task's report. On the other side, the session it messaged shows the
exchange to whoever is watching it, as it happens.

### The browser it uses

The browser is not walled off from the dashboard. Screening happens in the
[owned browser window](serving.md#the-owned-browser-window) you are
watching, tasks open as tabs beside your queue, and a task about eyeball's
own UI can be screened like any other.

What stops the screener from passing its own assignment is the store.
While a batch holds a task, the verdict and archive routes refuse
everyone, you included, until the batch finishes.

## Cost and usage

### The batch summary

A finished batch shows a one-line summary: total tokens and cost, read from
the session's own `stream-json` output, and context fill (how full the
model's context window got) as a percentage.

### Per-task estimate

Behind that line is a rough per-task split, marked with `~`. Each run of
turns is attributed to the task whose report call closed it. It is an
estimate, because the session reads the whole prompt once and interleaves
work across tasks, and it is labelled as one.
