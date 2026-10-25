# Per-role eyeball tasks — design

Date: 2026-10-12
Status: implemented and merged; largely replaced, see below.

> **Since then** (checked against the code on 2026-10-25):
> - Roles and paid gave way to tiers plus roles or duties; the role picker, the Free/Paid filter and their localStorage keys are gone (2026-10-18 repo-shaped queue). `paid` is now stored as `tier`.
> - Agents declare roles with the `declare_eyeball_dimensions` MCP tool.
> - The refusal now reads "this project declares no roles — propose the list to the human, then add "roles" to .eyeball/config.json".
> - Mobile preferences are keyed by `server_id` (2026-10-16 multi-server inbox).

## Intent

Apps often behave differently for different roles: a guest, a customer, an admin. Today an agent writes one eyeball task that tells the human to switch roles partway through ("log in as customer, check X, then log in as admin, check Y"). That breaks two rules at once:

- one task should be one checkable claim;
- the human should be able to work through the queue without changing context on every task.

After this change:

- **Each task belongs to at most one role.** Agents file one task per role when behaviour differs by role.
- **The dashboard puts a role picker on top of the queue.** The human signs into the app under test as one role and works through that role's checks.
- **Eyeball mobile gets the same picker.**
- **Each task also says whether it concerns a paid tier** (section 4), and a Free/Paid filter sits next to the role picker.

"Role" here always means a role in the **app under test**. It has nothing to do with eyeball's own owner/tester tokens.

## Decisions

| Question | Decision |
|---|---|
| Where the role list comes from | Declared once per project in `.eyeball/config.json`. A role not on the list is refused. |
| Tasks whose check doesn't depend on role | `role` is optional. A role-less task is "any role" and appears under every role in the picker. |
| How the picker behaves | Chips `All · <role> · <role>…` with pending counts. The choice is remembered per browser or device. The picker is hidden when no roles are declared. |
| Mobile | The same picker, in this change. |

## 1. Declaring roles

### Config

`.eyeball/config.json` gains an optional key `roles`, a JSON array of strings:

```json
{ "base_url": "http://localhost:3000", "roles": ["guest", "customer", "admin"] }
```

`config.save` validates `roles` when present:

- it must be a list of strings;
- each entry is trimmed, must be non-empty after trimming, and may be at most 32 characters;
- no two entries may be equal ignoring case (`Admin` and `admin` conflict);
- the order is kept as given, and it is the order the picker shows;
- an empty list is the same as having no roles.

Anything invalid raises `ValidationError`, the same way the existing `base_url` check does.

When the key is absent or the list is empty, the feature is **off**:

- the API reports `roles: []`;
- the dashboard and mobile app show no picker;
- the MCP tools refuse any non-empty `role`, with the message:
  `this project declares no roles — add "roles" to .eyeball/config.json first`.

### Editing

- **Owner, from the dashboard.** The settings area that holds `BaseUrlField` gains a roles field: one comma-separated text input, saved through the existing `PUT /api/config`. Testers are already refused that route and never see the field.
- **By hand.** `config.json` can also be edited directly. `config.load` treats an invalid `roles` value as absent, as it does for other malformed config, so a bad edit cannot break the dashboard.
- **Agents.** Agents have no MCP tool for roles. The skill tells an agent working in an app with distinct roles, where none are declared, to **propose the list to the human** and write `config.json` only after the human agrees.

### Removing a role

Removing a role from config never changes tasks.

- Tasks that carry an **undeclared** role keep it.
- While any such task is not archived, the picker still shows that role after the declared ones, marked "undeclared", so no task becomes unreachable.
- The MCP tools refuse undeclared roles on new writes. A task can still be cleared with `role=""`.

## 2. Tasks

### Store (`store.py`)

- New column `tasks.role TEXT`, where NULL means "any role".
  - It is added by an additive `ALTER TABLE` migration to `user_version` **6**, guarded by a column-exists check, the same pattern as v5's `verdict_by`.
  - Index: `idx_tasks_role ON tasks(role)`.
- `create_task(..., role=None)` stores the role.
- `"role"` joins `_EDITABLE`. In `update_task`, `role=""` stores NULL.
- `list_tasks(..., role=None)` filters with `role = ?`, an exact match that does not include role-less tasks. Agents use it to ask "what is filed for admin".
- `get_task` and the list payloads include `role`.
- **The store does not validate against the declared list.** The store doesn't read config. The check lives one layer up, in `mcp_server.py` (below), so a later config edit can't make stored rows invalid.
- Archive and reopen keep `role` unchanged.

### MCP tools (`mcp_server.py`)

- **`create_eyeball(..., role=None)`.**
  - If `role` is given, it is trimmed and matched against the declared roles, ignoring case.
  - The stored value is the declared spelling.
  - No match raises an error that names the valid roles: `unknown role "Admin " — declared roles: guest, customer, admin`.
- **`update_eyeball(..., role=None)`.** The same check. `""` clears the role. `None` leaves it unchanged, as for the other fields.
- **`list_eyeballs(..., role=None)`.** Passes the exact filter through.
- **Docstrings.** The `role` docstring says: the app role the human must be signed in as to judge this; one role per task; omit it when the check is the same for every role.

### HTTP API (`api.py`)

- Task JSON carries `role`, so it reaches the web queue, the mobile queue and the SSE task frames.
  - The tester role sees it too. The role names come from the owner's config and are not sensitive.
- `GET /api/config` adds `roles`, the declared list. This applies to owner and tester alike.
- `PUT /api/config` accepts `roles`. It stays owner-only through the existing tester allowlist.
- No new routes, so the tester route-walk test needs no change.

### Agent skill (`install/SKILL.md`)

A new subsection under "Writing a task", next to "One page per task":

- **One role per task.** When the app behaves differently for different roles, file one task per role, each with `role` set. Never write a task that asks the human to switch roles partway through. The dashboard groups the queue by role so that the human signs in once and works through every check for that role.
- `what_to_check` assumes the human is **already signed in** as that role. Don't include login steps for the role itself.
- **Leave `role` unset** only when the check truly does not depend on who is signed in, for example a public page's layout or the 404 page. A role-less task shows under every role.
- **No roles declared, but the app has them?** Propose the role list to the human. Write `.eyeball/config.json` only after they agree, then file per-role tasks. Until then, file role-less tasks and name the role in `what_to_check`.

The quick-reference table row for `create_eyeball` gains `role?`.

### Screener

The screener prompt block for each task (`screener.py`, around the `what_to_check` line) adds `role: <role>` when the task has one. It also adds one instruction:

- if the page isn't showing that role's view, report that the task could not be judged as that role;
- never try to sign in or switch accounts.

The screener does not get credentials.

## 3. Role picker

### Web dashboard

- **Data.** `roles` comes from `/api/config`. `Task` gains `role: string | null`.
- **Pure helpers** in a new `web/src/lib/roles.ts`:
  - `pickerRoles(declared, tasks)`: the declared roles in order, then any undeclared roles that appear on non-archived tasks, each flagged `undeclared`.
  - `visible(tasks, pick)`: with `pick === 'all'` it returns every task; otherwise the tasks with `role === pick` or `role === null`.
  - `pendingCount(tasks, pick)`: the pending count under the same rule.
- **Picker component** (`RolePicker.tsx`). A chip row at the top of `QueueRail`, above "Needs your eyes":
  - **Chips.** `All` followed by one chip per picker role. Each chip shows its pending count, and undeclared chips are styled dim and titled "undeclared role".
  - **When it shows.** The row only renders when `pickerRoles` is non-empty.
  - **Remembering the pick.** It is kept in `localStorage` under `eyeball.rolePick`, with every read and write wrapped in try/catch.
  - **Stale pick.** A saved pick that is no longer offered falls back to `All`.
- **Filtering.** `QueueRail` receives the filtered task list. Every zone uses it: pending, screened, failed, and the verified search. Zone counts come from the filtered list whenever a role is picked.
- **Row tags.**
  - Under `All`, a row with a role shows a small role tag.
  - Under a specific role, role-less rows show a dim "any role" tag.
  - Under `All`, role-less rows show no tag.
- **Selection.**
  - When the pick changes and the selected task isn't visible any more, the selection moves to the first visible pending task. If there is none, it moves to the first visible task, or to none.
  - j/k navigation and the verdict auto-advance walk only the visible tasks.
- **Screener.** "Select all pending" and the per-page select act only on visible tasks.
- **Task pane.** The header shows `Role: admin`, or `Any role` when roles are declared and the task has none.

### Mobile

- `types.ts`: `Task.role: string | null`. `getConfig` parses `roles`, treating a missing or non-array value as `[]`.
- `src/roles.ts` is a pure module with the same `pickerRoles`, `visible` and `pendingCount` rules as the web helpers, with its own jest tests. Mobile doesn't import from web, so this duplication is intentional.
- **Picker.** `app/queue.tsx` shows a horizontally scrollable chip row above the list, on phone and in the tablet split view, only when there are picker roles.
- **Remembering the pick.** The pick is stored with `expo-secure-store` under a key derived from the connection's URL (`eyeball.rolePick.<hash of base URL>`), so two servers keep separate picks. A stale pick falls back to `All`.
- **Split view.** `nextAfter` is given the **filtered** list. On a pick change, a selected task that is no longer visible is replaced by the first visible one, or by "All caught up." when nothing is visible.
- **Check pane.** The header shows the role.
- **Delivery.** JS only, so an OTA update delivers it. No native changes.

## 4. Paid-tier flag

An app may have a free tier and one or more paid tiers. Each task records whether it concerns a paid tier, so that the human can work through the free-tier checks on a free account and then the paid ones on a paid account.

### Decisions

| Question | Decision |
|---|---|
| Shape | A boolean `paid`, default `false`. Tiers are not named and need no declaring in config. |
| Meaning of `false` | The check does not need a paid account. That covers both "free tier only" and "the same on every tier". |
| What the dashboard does with it | A badge, plus an `All · Free · Paid` filter that combines with the role pick. |

### Data and agents

- **Store.** New column `tasks.paid INTEGER NOT NULL DEFAULT 0`, added in the same v6 migration as `role`.
  - Task dicts expose it as a JSON boolean.
  - `create_task(paid=False)`; `paid` joins `_EDITABLE`; `list_tasks(paid=None | bool)` filters on it.
  - Anything other than a real `bool` is refused, including `0`, `1`, `"true"` and `None` on create.
- **MCP tools.**
  - `create_eyeball(paid: bool = False)`.
  - `update_eyeball(paid: bool | None)`, where None means unchanged.
  - `list_eyeballs(paid: bool | None)`.
  - The `paid` docstring: set it when the check concerns a feature only a paid tier has. When behaviour differs between free and paid, file one task per tier, the same way as with roles.
- **Skill.** A short "Paid tiers" subsection under "One role per task" says the above. It also says: the check is judged on a paid account; `what_to_check` assumes the human is already on one; never ask the human to upgrade as part of a task.
- **Screener.** The task block gets `tier: paid` for paid tasks and nothing for free ones. The header adds one rule:
  - a paid check needs a paid account; if the session is not on one, report could_not_check;
  - never buy, upgrade, start a trial, or enter payment details.

### Picker

- **Web and mobile** show the tier filter `All · Free · Paid` on the same bar as the role chips, after them.
- **Filtering.** The two filters combine.
  - Free shows `paid === false`. Paid shows `paid === true`.
  - A missing `paid`, from an older server, counts as free.
  - The role chips' counts are computed inside the current tier pick.
- **When the filter shows.**
  - It renders only when at least one listed task has `paid === true`.
  - Otherwise it is hidden and treated as All, so a project without paid features sees no change.
- **Remembering the pick.** Web stores it in `localStorage` under `eyeball.tierPick`. Mobile stores it per connection under `pickKey(conn)` with a `.tier` suffix.
- **Badges.**
  - A paid row shows a "paid" tag in every view.
  - The web verdict panel shows `Paid tier` under the role line.
  - The mobile check pane meta adds ` · paid`.

### Testing (in addition to the role tests)

- **pytest:**
  - the migration adds `paid` with existing rows `false`;
  - create, update and list with `paid`;
  - non-bool values refused;
  - the MCP tools pass `paid` through and list filters on it;
  - the screener `tier: paid` line and rule.
- **vitest and jest:**
  - the tier filter alone and combined with a role;
  - the filter is hidden when nothing is paid;
  - a missing `paid` counts as free;
  - the paid tag.

## Compatibility

- **Old clients.** An older dashboard or mobile build ignores `role` and `roles` and shows the full queue as it does today. A newer client talking to an older server gets no `roles` and shows no picker.
- **Existing tasks.** They are role-less after the migration. This change doesn't try to split existing multi-role tasks; agents follow the new skill rule from now on.

## Testing

- **pytest**
  - Config: `roles` validation (type, trim, empty, length, case-insensitive duplicates), and a malformed `roles` treated as absent on load.
  - Migration: v5 to v6 adds the column.
  - Store: create, update, clear and list with `role`, with the role kept across reopen and archive.
  - MCP: an unknown role refused with the listed valid roles; the role canonicalised to its declared spelling; any role refused when none are declared; `""` clears.
  - API: `/api/config` returns `roles` for owner and tester; `PUT` saves roles.
  - Screener: the prompt contains `role:` when the task has one.
- **vitest**
  - `roles.ts` helpers.
  - Picker rendering, and no picker without roles.
  - Filtering across zones; the undeclared chip; stale pick falls back to `All`.
  - Selection falls back on a pick change; select-all limited to visible tasks.
  - The role header in the task pane.
- **jest**
  - `roles.ts` helpers.
  - `getConfig` parsing of `roles`, including when it is missing.
  - `nextAfter` on a filtered list.
- **Manual, as eyeball checks:**
  - the web picker filters the queue and remembers the pick across reloads;
  - the mobile picker works on phone and in tablet split view;
  - the roles settings field saves and the picker updates.

## Out of scope

- Linking eyeball's tester token to an app role ("this tester only sees the customer queue").
- Signing in per role, or managing per-role credentials, for the screener.
- Automatically splitting or re-tagging existing multi-role tasks.
- An MCP tool for agents to declare roles.
