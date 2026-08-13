# Eyeball Tracker

A per-repo queue of things a human needs to look at in a browser, shared
between coding agents and the person reviewing their work.

An agent finishes a feature it cannot see. It files an eyeball task: a page
to open, one thing to check, and why. You clear the queue whenever you like
— no AI session required. When you fail something, your note becomes a
scoped bug report the agent reads at the start of its next session.

## Install

```bash
uv sync
uv run eyeball init      # in the repo you want to track
uv run eyeball serve     # dashboard on http://localhost:7317
```

`init` creates `.eyeball/`, installs the agent skill into
`.claude/skills/eyeball/`, registers the MCP server in `.mcp.json`, and adds
a SessionStart hook that tells every new agent session what is outstanding.

## Commands

| Command | What it does |
|---|---|
| `eyeball serve` | Dashboard. Reads `port` from `.eyeball/config.json`. |
| `eyeball mcp` | MCP stdio server. Started by your agent, not by you. |
| `eyeball digest` | Prints outstanding eyeballs. Always exits 0. |
| `eyeball init` | Sets up a repo. Safe to re-run. |

## The one guarantee

**No agent can mark its own work verified.** There is no MCP tool for it and
`store.set_verdict` refuses any actor that is not a human. Agents can file
tasks, read verdicts, and reopen tasks after fixing them. Closing the loop
is yours alone.

## Development

```bash
uv run pytest              # backend
cd web && npm test         # frontend logic
cd web && npm run build    # rebuild the dashboard into src/eyeball/static/
```
