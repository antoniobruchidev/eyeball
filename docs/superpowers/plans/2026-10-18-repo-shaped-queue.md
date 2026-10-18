# Repo-shaped Queue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A repo declares its ordered tiers and either roles or duties; tasks carry one tier and one "who"; the dashboard and the app group the queue tier → who, with route chips that filter every group.

**Architecture:** The declaration lives in `.eyeball/config.json` (`tiers`, `roles` | `duties`) and travels to clients in `GET /api/config`. The store gains `tier` and `duties` columns (schema v12; `paid=1` becomes `tier="paid"`). Validation against the declaration happens in the MCP layer, as `role` does today. Grouping is a pure function, written once for the web (`web/src/lib/groups.ts`) and mirrored for the app (`mobile/src/groups.ts`), as `markdown.ts` already is.

**Tech Stack:** Python 3 / FastAPI / SQLite / FastMCP (server), React + Vite + vitest (web), Expo SDK 57 + jest (mobile).

**Spec:** `docs/superpowers/specs/2026-10-18-repo-shaped-queue-design.md`

## Global Constraints

- The agent never alters eyeball's database schema; only the store's own migration does.
- A group is labelled by its duties — never an invented persona name. Exact copy: `employee with bookings + classes duties` (duties sorted, joined with ` + `); null duties: `Anyone in the workplace`; null role: `Anyone`; null tier: `Any tier`; undeclared value: `<value> (undeclared)`.
- Group order: `Any tier` first, then declared tiers lowest first, then undeclared tiers. Inside a tier: roles → `Anyone` first, then declared order, then undeclared; duties → `Anyone in the workplace` first, then by set size, then alphabetically by the joined label.
- Inside a who-group: zones pending, screened, failed, passed (today's order). Empty groups are hidden. No check appears in two groups.
- A repo declares `roles` or `duties`, never both.
- Old `paid` tasks are not remapped in repos that declare tiers; they show under `paid (undeclared)` until re-filed.
- Verdict history, notes, previews and token visibility are unchanged.
- A repo with nothing declared shows one headerless list.
- Mobile code never imports web code; mirrored modules say so in their header comment.
- Never stage `.claude/settings.json`. No `git stash`.

## Review Focus

1. Hand-edited config with a typo (`"duties": {"coaching": "prro"}`) → `load()` drops tiers/duties to empty with a warning, the dashboard keeps working (Task 1 test `test_bad_duty_tier_switches_dimensions_off`).
2. A task whose tier or duty was later removed from config by hand → shows under `X (undeclared)`, never vanishes (Task 5 test `undeclared values group after declared ones`).
3. `duties` passed in a different order or with duplicates → stored once, sorted; groups together (Task 2 test `test_duties_are_stored_sorted_and_unique`).
4. A preview task (hosted HTML, placeholder path) → one `Previews` chip, never a route chip with the placeholder path (Task 5 test `previews share one chip`).
5. Old mobile build on the field reading `paid` → task dict still carries `paid: true` for `tier == "paid"` (Task 2 test `test_task_dict_keeps_paid_for_old_clients`).

---

### Task 1: Declaration in config

**Files:**
- Modify: `src/eyeball/config.py` (DEFAULTS, new normalizers, `load`, `save`)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `config.normalize_tiers(value) -> list[str]`; `config.normalize_duties(value, tiers: list[str]) -> dict[str, str | None]`; `config.load()` returns keys `tiers` (list, default `[]`) and `duties` (dict, default `{}`) beside `roles`; `GET /api/config` therefore carries them (it serves `load()`).

- [ ] **Step 1: Write failing tests** in `tests/test_config.py`:
  - `test_tiers_and_duties_round_trip`: save `{"tiers": ["free","extra","pro","max"], "duties": {"classes": "free", "coaching": "pro", "analytics": "max"}}`; `load()` returns them unchanged.
  - `test_duty_tier_must_be_declared`: `save(duties={"coaching": "gold"}, tiers=["free","pro"])` raises `ValidationError` mentioning `gold`.
  - `test_duties_without_tiers_take_null`: `save(duties={"bookings": None})` with no tiers succeeds; `save(duties={"bookings": "pro"})` with no tiers raises.
  - `test_roles_and_duties_are_exclusive`: `save(roles=["admin"], duties={"bookings": None})` raises `ValidationError("declare roles or duties, not both")`.
  - `test_bad_duty_tier_switches_dimensions_off`: hand-write `{"tiers": ["free"], "duties": {"coaching": "prro"}}`; `load()` returns `tiers == ["free"]`, `duties == {}` and logs a warning.
  - Tier names and duty names follow the `normalize_roles` rules (trimmed, non-empty, ≤ 32 chars, distinct ignoring case): one parametrized test per rule.
- [ ] **Step 2:** `pytest tests/test_config.py -q` → the new tests fail.
- [ ] **Step 3:** Implement. `save()` keeps the "on-disk value survives when the key is not being written" behaviour `roles` has, for `tiers` and `duties` too.
- [ ] **Step 4:** `pytest tests/test_config.py tests/test_api.py -q` → pass.
- [ ] **Step 5:** Commit `feat(config): declare a repo's tiers and duties`.

### Task 2: Store — tier and duties columns

**Files:**
- Modify: `src/eyeball/store.py` (`_SCHEMA_VERSION = 12`, migration, `_row_to_task`, `create_task`, `update_task`, `list_tasks`, updatable fields list near line 700)
- Test: `tests/test_migration.py`, `tests/test_store_create.py`

**Interfaces:**
- Produces: `create_task(..., tier: str | None = None, duties: list[str] | None = None)`; `update_task(conn, id, tier=..., duties=...)`; `list_tasks(..., tier: str | None = None)`. Task dicts carry `tier: str | None`, `duties: list[str] | None`, and `paid: bool` derived as `tier == "paid"`. The `paid` parameter of `create_task`/`update_task`/`list_tasks` is removed (Task 3 maps the MCP alias).
- Storage: `tier TEXT`, `duties TEXT` (JSON array, sorted, unique; NULL when absent). Index on `tier`.

- [ ] **Step 1: Failing tests:**
  - `test_v11_paid_becomes_tier`: build a v11 DB with one `paid=1` and one `paid=0` task (use the existing helpers in `test_migration.py`); after migrate, tiers are `"paid"` and `None`; verdict, note, `resolved_at` unchanged.
  - `test_duties_are_stored_sorted_and_unique`: `create_task(duties=["coaching","bookings","coaching"])` → `["bookings","coaching"]`.
  - `test_empty_duties_mean_anyone`: `duties=[]` stores NULL.
  - `test_task_dict_keeps_paid_for_old_clients`: a `tier="paid"` task has `paid is True`; `tier="pro"` has `paid is False`.
  - `test_list_filters_by_tier`.
- [ ] **Step 2:** `pytest tests/test_migration.py tests/test_store_create.py -q` → fail.
- [ ] **Step 3:** Implement. Migration: add columns if missing, `UPDATE tasks SET tier='paid' WHERE paid=1 AND tier IS NULL`. Leave the `paid` column in place (SQLite drop is not worth it) but stop writing it.
- [ ] **Step 4:** Run the full Python suite: `pytest -q` → pass (fix callers of the removed `paid=` kwarg as they surface — `mcp_server.py` is rewritten in Task 3; until then pass through).
- [ ] **Step 5:** Commit `feat(store): tasks carry a tier and a duty set`.

### Task 3: MCP tools validate against the declaration

**Files:**
- Modify: `src/eyeball/mcp_server.py` (`create_eyeball`, `update_eyeball`, `list_eyeballs`, tool docstrings; new `_declared_tier`, `_declared_duties`, new tool `declare_eyeball_dimensions`)
- Test: `tests/test_mcp_server.py`

**Interfaces:**
- Consumes: Task 1 `config.load()["tiers"|"duties"|"roles"]`; Task 2 store kwargs.
- Produces: tool params `tier: str | None`, `duties: list[str] | None` on create/update; `tier` filter on list; `paid` kept on create/update as an alias. New tool `declare_eyeball_dimensions(tiers: list[str], roles: list[str] | None, duties: dict[str, str | None] | None) -> dict` that writes config via `config.save` after the in-use check.

- [ ] **Step 1: Failing tests** (exact error substrings in quotes):
  - unknown tier → `"unknown tier 'gold' — declared tiers: free, extra, pro, max"`.
  - unknown duty → `"unknown duty"` listing declared duties.
  - duty below its tier: `tier="extra", duties=["coaching"]` → `"coaching does not exist on extra; it starts at pro"`.
  - null tier with a duty that starts above the lowest tier → `"name a tier"`.
  - `role` and `duties` together → refused; `duties` in a repo declaring roles → refused, and vice versa.
  - `paid=True` in a repo with no tiers → stored `tier == "paid"`; in a repo with tiers → `"use tier"`.
  - tier/duty spelling is normalised to the declared casing, as `_declared_role` does.
  - `declare_eyeball_dimensions` removing a tier/duty/role used by a pending, screened or failed task → refused naming the task ids; used only by passed/archived tasks → allowed. Switching roles → duties with open role tasks → refused.
- [ ] **Step 2:** `pytest tests/test_mcp_server.py -q` → fail.
- [ ] **Step 3:** Implement. Docstrings: `tier` "one of the project's declared tiers; one task per tier the check applies to; omit only when the check is the same on every tier"; `duties` "the exact duties of the employee the human signs in as; never a role name the workplace invented".
- [ ] **Step 4:** `pytest -q` → pass.
- [ ] **Step 5:** Commit `feat(mcp): file tasks against the repo's tiers and duties`.

### Task 4: Screener speaks tiers and duties

**Files:**
- Modify: `src/eyeball/screener.py` (prompt text near line 89–100, task block near line 296)
- Test: `tests/test_screener.py`

- [ ] **Step 1: Failing tests:** a task with `tier="pro", duties=["bookings","classes"]` produces a block containing `tier: pro\n` and `duties: bookings, classes\n`; a role task still prints `role: admin`; an untiered task prints no `tier:` line. The prompt explains `duties:` as "signed in as an employee with exactly these duties, on a workplace of that tier".
- [ ] **Step 2–4:** fail → implement → `pytest tests/test_screener.py -q` pass.
- [ ] **Step 5:** Commit `feat(screener): pass the task's tier and duties`.

### Task 5: Web grouping and route chips (logic)

**Files:**
- Create: `web/src/lib/groups.ts`, `web/src/lib/groups.test.ts`
- Modify: `web/src/types.ts` (Task gains `tier?: string | null`, `duties?: string[] | null`; config type gains `tiers?: string[]`, `duties?: Record<string, string | null>`)

**Interfaces:**
- Produces:
  ```ts
  export interface Declaration { tiers: string[]; roles: string[]; duties: Record<string, string | null> }
  export interface WhoGroup { key: string; label: string; tasks: Task[] }   // tasks in zone order
  export interface TierGroup { key: string; label: string; groups: WhoGroup[] }
  export function groupQueue(tasks: Task[], decl: Declaration): TierGroup[]
  export function whoLabel(task: Task): string
  export interface RouteChip { key: string; label: string; pending: number }
  export function routeChips(tasks: Task[]): RouteChip[]
  export function byRoutes(tasks: Task[], on: Set<string>): Task[]   // empty set = no filter
  ```
  Keys: tier `tier:<name>` / `tier:*`; who `who:<tierKey>|<role|duties-joined|*>`; route `path:<path>` / `preview`.
  When `tiers` is empty and some task has `tier == "paid"`, the effective tiers are `["free","paid"]`. When nothing is declared and every task is untiered and who-less, `groupQueue` returns one TierGroup with one WhoGroup whose `label` is `''` (the UI renders it headerless).

- [ ] **Step 1: Failing vitest cases** (`groups.test.ts`), one `it` each:
  - `orders Any tier, then declared tiers lowest first`
  - `hides tiers and who-groups with no checks`
  - `labels duty groups by their duties` → `employee with bookings + classes duties`; null → `Anyone in the workplace`
  - `orders duty groups: anyone, then by size, then alphabetically`
  - `undeclared values group after declared ones` (tier `paid` in a repo declaring free/extra/pro/max → label `paid (undeclared)`, last)
  - `keeps zone order inside a group` (pending, screened, failed, passed)
  - `nothing declared gives one headerless group`
  - `previews share one chip`; `route chips count pending checks`; `byRoutes ORs the chips; empty set shows all`
- [ ] **Step 2:** `cd web && npx vitest run src/lib/groups.test.ts` → fail.
- [ ] **Step 3:** Implement, reusing `partition` from `lib/queue.ts` for zone order and `hasPreview` for previews.
- [ ] **Step 4:** pass.
- [ ] **Step 5:** Commit `feat(web): group the queue by tier and who, with route chips`.

### Task 6: Web queue UI

**Files:**
- Modify: `web/src/components/QueueRail.tsx`, `web/src/App.tsx`, `web/src/lib/pages.ts` (`displayOrder`, `nextAfterVerdict` follow groups), CSS file holding `.page*` / `.role-chip*` styles
- Create: `web/src/components/RouteChips.tsx`
- Delete: `web/src/components/RolePicker.tsx`, `web/src/components/TierPicker.tsx`, picker parts of `web/src/lib/roles.ts` (and their tests)
- Test: `web/src/components/QueueRail.test.tsx`, `web/src/lib/pages.test.ts`

**Interfaces:**
- Consumes: Task 5 API.
- `displayOrder(tasks, decl)` walks tier groups → who-groups → zones. `nextAfterVerdict(tasks, doneId, decl)` prefers the next pending check in the done task's who-group, then the first pending in display order.

- [ ] **Step 1: Failing tests:**
  - QueueRail renders tier headings and who sub-headings with the Global Constraints copy; a repo with nothing declared renders no group heading.
  - Clicking a who-heading collapses it; the state is read back from `localStorage` key `eyeball.collapsed` (JSON array of group keys).
  - Route chip bar: clicking `/billing` hides checks on other paths in every group; clicking again restores; `All` clears. Chip state in `localStorage` key `eyeball.routes`.
  - The pending zone's batch-select checkbox moves from page rows to who-group headings (selects that group's non-probe pending checks).
  - `nextAfterVerdict` stays in the same who-group across a page change.
- [ ] **Step 2:** `cd web && npx vitest run` → fail.
- [ ] **Step 3:** Implement; remove the role and tier pickers from `App.tsx`. Each check row shows its path (previews show the `preview` badge as today).
- [ ] **Step 4:** `npx vitest run && npx tsc -b && npm run build` → pass; the build writes `src/eyeball/static/`.
- [ ] **Step 5:** Commit (include rebuilt `src/eyeball/static`) `feat(web): tier → who queue with route chips; drop the pickers`. File eyeball tasks: one for the grouped queue on `/`, one for route chips on `/`.

### Task 7: App grouping and queue screen

**Files:**
- Create: `mobile/src/groups.ts` (mirror of Task 5, header comment says so), `mobile/src/groups.test.ts` (same cases as Task 5)
- Modify: `mobile/app/queue.tsx` (SectionList: one section per who-group, tier heading row above its who-groups; route chip row above the list), `mobile/src/api.ts` (`declarationOf(config)` beside `rolesOf`; Task type fields), `mobile/src/QueueContext.tsx` (expose `declaration` instead of `roles`), `mobile/src/rolePick.ts` → rename to `mobile/src/queuePrefs.ts` with `loadCollapsed/saveCollapsed/loadRoutes/saveRoutes(serverId)` using the same SecureStore `prefKey(serverId)` scheme (`.collapsed`, `.routes`)
- Delete: picker parts of `mobile/src/roles.ts` and `rolePick` tests that cover them

- [ ] **Step 1:** Copy Task 5's tests to `mobile/src/groups.test.ts`; add `declarationOf` tests in `api.test.ts` (missing fields → empty declaration).
- [ ] **Step 2:** `cd mobile && npx jest` → fail.
- [ ] **Step 3:** Implement. Collapsed groups and chips remembered per server tab.
- [ ] **Step 4:** `npx jest && npx tsc --noEmit` → pass.
- [ ] **Step 5:** Commit `feat(mobile): tier → who queue with route chips`. File eyeball tasks for the app queue grouping and chips.

### Task 8: The skill and the README

**Files:**
- Modify: `src/eyeball/install/SKILL.md` and `.claude/skills/eyeball/SKILL.md` (kept identical — `diff` must print nothing), `README.md`
- Test: `tests/test_install.py` (existing install test still passes)

- [ ] **Step 1:** Rewrite "One role per task" and "Paid tiers" as one section, "Describe the repo, then file against it", covering: look for plans/tiers and for fixed roles vs. assignable duties; propose `tiers` + `roles` or `duties` to the human, then call `declare_eyeball_dimensions`; one task per tier the check applies to; `what_to_check` assumes an employee with exactly the task's duties on a workplace of that tier, no login steps, **never a persona name**; credentials are the admin's business (the room chat), never in a task; after this skill update, re-file old `paid` tasks under the right tier with `update_eyeball`. Update the Tools table (`tier`, `duties`, new tool).
- [ ] **Step 2:** README: replace the roles/paid section with the declaration, an example for a duties repo (the gym tiers/duties from the spec), and the queue grouping and chips.
- [ ] **Step 3:** `diff .claude/skills/eyeball/SKILL.md src/eyeball/install/SKILL.md && pytest -q` → no diff, pass.
- [ ] **Step 4:** Commit `docs(skill): describe the repo's tiers and duties, file one task per tier`.
