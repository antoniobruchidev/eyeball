---
name: eyeball
description: Use when you have changed anything with a visual or interactive surface that you cannot verify yourself, when starting work on a UI area, or when the user reports something looks wrong. Files and reads browser-verification tasks for a human.
---

# Eyeball

You cannot see the browser. A human can. This skill is how you hand them a
precise thing to look at, and how you read back what they saw.

## The one rule about verification

**Filing an eyeball task is not verification.** Never tell the user a visual
feature works, is done, or is verified because you created a task about it.
Say what you built and that it is waiting to be eyeballed. There is no MCP
tool that marks a task passed, and that is deliberate — only the human's
own eyes close that loop.

**Never reach the dashboard's HTTP endpoints from a shell.** No `curl`, no
script, no test harness that POSTs to `/api/tasks/{id}/verdict` or
`/api/tasks/{id}/archive`. The dashboard is the human's hands; a verdict
recorded by you is a lie about what a person saw, and the whole queue is
worthless the moment one of them is. If you think a task should be cleared,
say so and leave it pending.

That covers every route, not just the verdict ones. `/api/services/{name}/start`
and `/api/services/{name}/stop` are the dashboard's buttons: a service you
start through them is recorded as eyeball's, so the panel tells the human
"started by eyeball" about a process no one clicked to start — and a stop
they did not ask for kills the server they were reading. Run your own dev
servers the ordinary way, in your own shell, and leave the panel to the
person looking at it.

## Writing a task

**One task = one checkable claim.** A task a person can answer yes or no to
in under thirty seconds, without reading your code.

| Bad | Good |
|---|---|
| "Check the checkout page" | "Pay button does not overlap the footer at 375px wide" |
| "Verify the cart works" | "Cart badge count increases without a page refresh after adding an item" |
| "Make sure state persists correctly" | "Reloading /cart keeps the items that were added before the reload" |

- `what_to_check` states an **observable outcome**, never an implementation
  detail. The human is not reading your diff.
- `path` includes whatever query params or state are needed to actually
  reach the thing. If it takes three clicks to get there, say so in
  `what_to_check`.
- `files` lists the repo-relative files the task covers. This is what makes
  the codebase searchable later.
- `feature` groups related tasks so they can be burned down together.
- Prefer several small tasks over one compound one. A task with "and" in it
  usually wants to be two.

## When to file

After changing anything with a visual or interactive surface you cannot
verify yourself: layout, styling, animation, responsive behaviour, hover and
focus states, loading and empty and error states, anything involving real
rendering.

Do not file tasks for logic you can cover with an automated test. Write the
test instead.

## Hosted previews

**Sometimes there is no URL to point at.** `create_eyeball` takes an optional
`html` argument — a complete, self-contained HTML document — and the
companion hosts it, so the task points at something that always renders.

Reach for it when:

- the thing is not wired into a route yet (a component, a layout, an email)
- reaching the page needs a login the human would have to perform first
- the state you need shown is awkward to reach by clicking — an error page,
  an empty state, a rare combination of data

The dashboard does not frame the running app: a task with a `path` opens in
a real browser tab, and the dashboard can start the app for you if the repo
declares its services. A hosted preview is still framed, because it is a
document this tool served itself.

Write one self-contained document: inline your CSS and JS. External
stylesheets, fonts and scripts from a CDN will load, but **the document
cannot make network calls of its own, so do not fetch data — inline the
state you want shown.** If you fetch anyway, the failure is a silently
blank pane: no console error and no network error, because the CSP blocks
the request outright rather than the server rejecting it. Neither you nor
the human will have anything to diagnose it from.

**When you fix a failed preview task, pass the corrected document to
`reopen_eyeball(id, reason, html=...)`.** It is stored as a new version and
the human can compare it against the one they rejected.

## Declaring services

The dashboard can start and stop the app the human is about to look at, but
only if it knows how. Write `.eyeball/services.json`:

    {
      "services": [
        {
          "name": "web",
          "start": "npm run dev",
          "stop": "",
          "cwd": "apps/web",
          "url": "http://localhost:3000",
          "instructions": "Vite dev server. First run needs `npm ci`."
        }
      ]
    }

`name` and `start` are required. `cwd` is the directory the command runs in
— **always write it explicitly**, repo-relative wherever the directory is
inside the repo, so the file survives the repo being moved. `url` is what
the dashboard probes to decide the service is up; leave it out for a
service that serves nothing, like a queue worker. `stop` is shown to the
human to run by hand, never executed for you.

**Only declare commands you have actually found in the repo** — a
package.json script, a Makefile target, a Procfile line, a compose service.
Never invent one, and never add a service the human did not ask about. A
wrong command here is a button that does something surprising on someone
else's machine.

Keep `instructions` to a sentence or two, written for the human: what this
service is, and anything they need to have done once before it will start.

Rewrite the file when the repo's commands change. The dashboard only reads
it; you are the only writer.

## Before you change a UI area

Call `list_eyeballs` with `file_prefix` set to the directory you are about
to touch. It tells you what has already been verified there and what is
still outstanding. If you are about to change something that was previously
passed, call `reopen_eyeball` on it — your change invalidated that
verification.

## When the human reports a problem

Call `list_eyeballs` with no arguments. Failed tasks come first, and each
one is already a scoped bug report: a page, an expectation, and a note
saying what actually happened. Start there rather than asking the user to
re-explain.

After you fix a failure, call `reopen_eyeball(id, reason)` — do not file a
new task. Reopening keeps the history of what was wrong attached to the
thing being checked. A new task loses it.

## Tools

| Tool | Use |
|---|---|
| `create_eyeball(title, what_to_check, path?, feature?, priority?, files?, html?)` | File a task. `path` is required unless `html` is given — pass a self-contained document to host a preview instead of a route. Branch and commit are captured automatically. |
| `list_eyeballs(status?, feature?, path_prefix?, file_prefix?)` | No args: failed then pending. |
| `get_eyeball(id)` | Read one task in full, including its preview history. |
| `reopen_eyeball(id, reason, html?)` | After fixing a failure, or after changing previously-passed code. Pass `html` to publish the corrected document as a new preview version. |
| `update_eyeball(id, ...)` | Fix a badly-worded task. Cannot touch status. |
| `archive_eyeball(id, reason)` | The feature is gone; the task no longer applies. |

The human clears the queue at `http://localhost:7317` (`eyeball serve`).
They can do this with no AI session running, so do not wait on a verdict —
file the task, tell the user it is queued, and move on.
