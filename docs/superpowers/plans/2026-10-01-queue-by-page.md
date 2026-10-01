# Queue by Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the Queue window into a page-grouped list with an attached pane that shows one check's screening report and verdict. A pass now keeps its note.

**Architecture:**
- **Server.** One server change: `set_verdict` keeps a pass note.
- **Grouping helpers.** A new pure module `web/src/lib/pages.ts` owns page grouping, `j`/`k` display order and the status-aware note label.
- **QueueRail.** It renders page rows from `groupByPage` instead of feature groups.
- **CheckPane.** A new `CheckPane` composes the existing `ScreeningReport`, `VerdictPanel` and `TaskPane` for the selected check.
- **App.** It puts QueueRail and CheckPane side by side in the Queue window, and drops the Verdict and Screening panels from the window model.

**Tech Stack:**
- Python 3 with SQLite and pytest (server).
- React 19, TypeScript, Vitest with jsdom and @testing-library/react (web).

**Spec:** `docs/superpowers/specs/2026-10-01-queue-by-page-design.md`

## Global Constraints

- `tasks.note` holds the latest event's note. There is no schema change and no migration.
- A pass with a non-empty note stores it trimmed. A pass with a missing, empty or whitespace-only note stores NULL. A fail still requires a note.
- Pages are grouped by the exact `path` string. Every task with previews is its own group, keyed by task id.
- Note labels are exact:
  - failed → `Failed:`
  - passed → `Passed — note:`
  - pending or screened → `Earlier notes:`
  - no note, or archived → nothing
- Note placeholder, exact: `Note for the agent (required to fail, optional to pass).`
- Empty pane text, exact: `Pick a check to verdict it.` When there are no pending tasks, show the existing "Nothing to eyeball." line instead.
- Queue base size: 840×600. The Verdict and Screening panels are removed from `PanelId`.
- The dock holds Queue (badge = pending), Preview (badge = pending with previews), Services, and Terminal when enabled.
- No new dependencies.
- Run frontend commands from `web/`: `npx vitest run <path>`, `npm test`, `npm run lint`, `npm run build`.
- Run Python commands from the repo root with `.venv/bin/python -m pytest`.
- Lint has one warning that predates this work, `ServicesStrip.tsx:131` (exhaustive-deps). Add no new ones.

## Review Focus

1. **Collapsing the selected check's page:** clicking the expanded page row of the selected check collapses it. It must never be a no-op. Pinned in Task 4: "lets the selected check's page be collapsed".
2. **A verdict moves the task to another zone:** after Pass, the selection advances (existing `nextSelection`), and the new selection's page expands in its own zone. Pinned in Task 4: "expands the page of a newly selected check".
3. **A whitespace-only pass note:** stores NULL, never `""`. Pinned in Task 1 (parametrized test).
4. **Long paths with query strings:** a page row shows them on one line with an ellipsis, and the count badge stays visible. This is CSS only, so it's covered by an eyeball task in Task 7.
5. **`f` while the Queue is docked:** the Queue opens and the pane's note gets focus. Covered by the existing `noteIntent` effect, rewired in Task 6, and a CDP check in Task 7.

---

### Task 1: Server keeps a pass note; agent instructions

**Files:**
- Modify: `src/eyeball/store.py` (`set_verdict`, the `else:` branch at ~line 385)
- Modify: `src/eyeball/install/SKILL.md` ("Writing a task", ~lines 100–113; "When the human reports a problem", ~line 269)
- Modify: `.claude/skills/eyeball/SKILL.md` (copied from the install copy; the two are identical today)
- Test: `tests/test_store_verdict.py`, `tests/test_api.py`

**Interfaces:**
- Produces: `store.set_verdict(conn, id, "pass", note="…", actor="human")` returns the task with `note == "…"` (trimmed).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_store_verdict.py`)

```python
def test_pass_keeps_the_humans_note(conn, task):
    out = store.set_verdict(
        conn, task["id"], "pass", note="  fine, spacing a bit tight  ", actor="human"
    )
    assert out["status"] == store.PASSED
    assert out["note"] == "fine, spacing a bit tight"


def test_a_pass_note_replaces_the_failure_note(conn, task):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", note="fixed now", actor="human")
    assert out["note"] == "fixed now"


@pytest.mark.parametrize("note", [None, "", "   "])
def test_a_pass_without_a_real_note_stores_none(conn, task, note):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")
    out = store.set_verdict(conn, task["id"], "pass", note=note, actor="human")
    assert out["note"] is None
```

Append to `tests/test_api.py`, directly after `test_pass_verdict`. It uses that test's `client` and `task` fixtures.

```python
def test_pass_verdict_keeps_its_note(client, task):
    r = client.post(
        f"/api/tasks/{task['id']}/verdict",
        json={"verdict": "pass", "note": "looks right, spacing a bit tight"},
    )
    assert r.status_code == 200
    assert r.json()["note"] == "looks right, spacing a bit tight"
```

Check that `test_pass_verdict` asserts on `r.json()` the same way. If the endpoint returns the task under another key, mirror what `test_fail_verdict_records_note` does.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_store_verdict.py tests/test_api.py -q`
Expected:
- FAIL: `test_pass_keeps_the_humans_note`, `test_a_pass_note_replaces_the_failure_note` and `test_pass_verdict_keeps_its_note`, because `note` is None.
- PASS already: the parametrized `None`/empty cases, which pin today's behaviour.

- [ ] **Step 3: Implement.** In `store.py` `set_verdict`, replace

```python
    else:
        new_status, new_note = PASSED, None
```

with

```python
    else:
        # The latest verdict's note, whichever verdict it was: a pass may
        # carry a remark for the agent. Empty means none, so a pass with
        # nothing to say still clears a stale failure reason.
        remark = note.strip() if isinstance(note, str) else ""
        new_status, new_note = PASSED, (remark or None)
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_store_verdict.py tests/test_api.py -q`
Expected: all PASS. `test_pass_clears_a_previous_failure_note` still passes, because it sends no note.

- [ ] **Step 5: SKILL.md.** Edit `src/eyeball/install/SKILL.md`.

In "Writing a task", replace the bullet

```
- `feature` groups related tasks so they can be burned down together.
```

with

```
- **One page per task.** A change that affects three pages is three tasks,
  even when the claim is the same. The dashboard groups the queue by page,
  so the human works through each page's checks together, with one Open
  link per check.
- `feature` ties related tasks together, across pages too. Never fold
  several pages into one task to keep them together; that is what
  `feature` is for.
- Write `what_to_check` for someone reading it cold, who has not seen this
  conversation: no shorthand, and spell out the steps to reach the state.
```

In "When the human reports a problem", add this paragraph directly after the one that ends "Start there rather than asking the user to re-explain.":

```
A passed task can carry a note too: a remark the human left while passing
it. It is worth reading, but it is not a bug report.
```

Then run `cp src/eyeball/install/SKILL.md .claude/skills/eyeball/SKILL.md`.

- [ ] **Step 6: Verify and commit**

Run: `.venv/bin/python -m pytest -q`
Expected: all pass.

```bash
git add src/eyeball/store.py tests/test_store_verdict.py tests/test_api.py src/eyeball/install/SKILL.md .claude/skills/eyeball/SKILL.md
git commit -m "feat: a pass keeps the human's note; agents file one page per task"
```

---

### Task 2: Page grouping, display order and note labels

**Files:**
- Create: `web/src/lib/pages.ts`
- Test: `web/src/lib/pages.test.ts`
- Modify: `web/src/lib/queue.ts`: delete `groupByFeature` and its `FeatureGroup` interface. Delete the `groupByFeature` tests and import in `queue.test.ts`. Task 4 removes its only other caller.

**Interfaces:**
- Consumes: `hasPreview`, `partition` from `./queue`
- Produces:
  - `interface PageGroup { key: string; label: string; preview: boolean; tasks: Task[] }`
  - `pageKey(task: Task): string`
  - `groupByPage(tasks: Task[]): PageGroup[]`
  - `displayOrder(tasks: Task[]): number[]`
  - `interface NoteLabel { label: string; text: string }`
  - `noteLabel(task: Task): NoteLabel | null`

- [ ] **Step 1: Write the failing tests**

```ts
// web/src/lib/pages.test.ts
import { describe, expect, it } from 'vitest'
import { displayOrder, groupByPage, noteLabel, pageKey } from './pages'
import type { Task } from '../types'

const mk = (id: number, over: Partial<Task> = {}): Task => ({
  id, title: `t${id}`, path: '/p', what_to_check: 'w', status: 'pending',
  note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

const preview = (id: number, over: Partial<Task> = {}) => mk(id, {
  path: '(hosted preview)',
  previews: [{ id: id * 10, task_id: id, version: 1, created_at: '' }],
  ...over,
})

describe('groupByPage', () => {
  it('groups by exact path, in first-seen order, keeping task order', () => {
    const groups = groupByPage([
      mk(1, { path: '/cart', feature: 'a' }),
      mk(2, { path: '/checkout' }),
      mk(3, { path: '/cart', feature: 'b' }),
      mk(4, { path: '/cart?step=2' }),
    ])
    expect(groups.map(g => g.label)).toEqual(['/cart', '/checkout', '/cart?step=2'])
    expect(groups[0].tasks.map(t => t.id)).toEqual([1, 3])
    expect(groups.every(g => !g.preview)).toBe(true)
  })

  it('gives every preview its own group, labelled by title', () => {
    const groups = groupByPage([
      preview(1, { title: 'Banner' }),
      preview(2, { title: 'Footer' }),
    ])
    expect(groups.map(g => g.label)).toEqual(['Banner', 'Footer'])
    expect(groups.map(g => g.preview)).toEqual([true, true])
    expect(pageKey(groups[0].tasks[0])).not.toBe(pageKey(groups[1].tasks[0]))
  })
})

describe('displayOrder', () => {
  it('walks zones in queue order, page by page', () => {
    const order = displayOrder([
      mk(1, { path: '/a' }),
      mk(2, { path: '/b', status: 'failed', note: 'x' }),
      mk(3, { path: '/b' }),
      mk(4, { path: '/a' }),
      mk(5, { path: '/c', status: 'screened' }),
    ])
    expect(order).toEqual([1, 4, 3, 5, 2])
  })
})

describe('noteLabel', () => {
  it('labels a note by what the status means', () => {
    expect(noteLabel(mk(1, { status: 'failed', note: 'broken' })))
      .toEqual({ label: 'Failed:', text: 'broken' })
    expect(noteLabel(mk(1, { status: 'passed', note: 'tight spacing' })))
      .toEqual({ label: 'Passed — note:', text: 'tight spacing' })
    expect(noteLabel(mk(1, { status: 'pending', note: 'broken\nreopened: fixed' })))
      .toEqual({ label: 'Earlier notes:', text: 'broken\nreopened: fixed' })
    expect(noteLabel(mk(1, { status: 'screened', note: 'x' }))?.label).toBe('Earlier notes:')
  })

  it('shows nothing without a note, or for an archived task', () => {
    expect(noteLabel(mk(1, { status: 'failed', note: null }))).toBeNull()
    expect(noteLabel(mk(1, { status: 'archived', note: 'archived: gone' }))).toBeNull()
  })
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/lib/pages.test.ts`
Expected: FAIL with "Failed to resolve import './pages'".

- [ ] **Step 3: Implement**

```ts
// web/src/lib/pages.ts
/**
 * The queue's page grouping. One row per page the human opens, holding
 * every check filed against it. That replaces grouping by feature, which
 * put one condensed task per row, often covering several pages behind a
 * single Open button.
 */
import { hasPreview, partition } from './queue'
import type { Task } from '../types'

export interface PageGroup {
  key: string
  /** The path for a page; the task's title for a preview. */
  label: string
  preview: boolean
  tasks: Task[]
}

/** Previews share a placeholder path but are unrelated documents, so each
 * is its own page. */
export function pageKey(task: Task): string {
  return hasPreview(task) ? `preview:${task.id}` : `path:${task.path}`
}

export function groupByPage(tasks: Task[]): PageGroup[] {
  const groups = new Map<string, PageGroup>()
  for (const task of tasks) {
    const key = pageKey(task)
    let group = groups.get(key)
    if (!group) {
      const preview = hasPreview(task)
      group = { key, label: preview ? task.title : task.path, preview, tasks: [] }
      groups.set(key, group)
    }
    group.tasks.push(task)
  }
  return [...groups.values()]
}

/** The order j/k walk: zones as the queue shows them, then page by page. */
export function displayOrder(tasks: Task[]): number[] {
  const zones = partition(tasks)
  return [zones.pending, zones.screened, zones.failed, zones.passed]
    .flatMap(zone => groupByPage(zone).flatMap(group => group.tasks.map(t => t.id)))
}

export interface NoteLabel { label: string; text: string }

/** `tasks.note` holds the latest event's note, so what it means depends on
 * the status it sits under. */
export function noteLabel(task: Task): NoteLabel | null {
  if (!task.note) return null
  switch (task.status) {
    case 'failed': return { label: 'Failed:', text: task.note }
    case 'passed': return { label: 'Passed — note:', text: task.note }
    case 'pending':
    case 'screened': return { label: 'Earlier notes:', text: task.note }
    default: return null
  }
}
```

Before writing `displayOrder`, check that `partition` in `queue.ts` returns `pending`, `screened`, `failed` and `passed` keys; `QueueRail` already reads all four. If a key is named differently, use the real name and record a ruling.

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/lib/pages.test.ts`
Expected: PASS.

- [ ] **Step 5: Remove `groupByFeature`** from `queue.ts`, together with its interface, its tests and its import in `queue.test.ts`. Leave QueueRail's import for Task 4, which replaces that use; to keep this commit compiling, Task 4 is committed together with this one (see Task 4, Step 6). Run `npx vitest run src/lib` and expect PASS.

---

### Task 3: VerdictPanel shows status-aware notes and takes a body slot

**Files:**
- Modify: `web/src/components/VerdictPanel.tsx`
- Test: `web/src/components/VerdictPanel.test.tsx` (new)

**Interfaces:**
- Consumes: `noteLabel` (Task 2)
- Produces: `VerdictPanel` props gain `children?: ReactNode`, rendered between "what to check" and the note label.

- [ ] **Step 1: Write the failing tests**

```tsx
// web/src/components/VerdictPanel.test.tsx
import { createRef } from 'react'
import type { ReactNode } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { VerdictPanel } from './VerdictPanel'
import type { Task } from '../types'

const mk = (over: Partial<Task> = {}): Task => ({
  id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'The badge shows the count.',
  status: 'pending', note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

function renderPanel(task: Task, onVerdict = vi.fn(async () => {}), children?: ReactNode) {
  render(
    <VerdictPanel task={task} onVerdict={onVerdict} onArchive={async () => {}}
      noteRef={createRef<HTMLTextAreaElement>()}>
      {children}
    </VerdictPanel>,
  )
  return onVerdict
}

describe('VerdictPanel', () => {
  it('labels a pass note as a pass note', () => {
    renderPanel(mk({ status: 'passed', note: 'tight spacing' }))
    expect(screen.getByText(/Passed — note:/)).toBeTruthy()
    expect(screen.queryByText(/Failed:/)).toBeNull()
  })

  it('labels a failure note as a failure', () => {
    renderPanel(mk({ status: 'failed', note: 'badge overlaps' }))
    expect(screen.getByText(/Failed:/).textContent).toContain('badge overlaps')
  })

  it('shows why a reopened task came back', () => {
    renderPanel(mk({ status: 'pending', note: 'broken\nreopened: fixed the overlap' }))
    expect(screen.getByText(/Earlier notes:/).textContent).toContain('reopened: fixed the overlap')
  })

  it('does not assume the note is a failure', () => {
    renderPanel(mk())
    expect(screen.getByPlaceholderText('Note for the agent (required to fail, optional to pass).'))
      .toBeTruthy()
  })

  it('renders what the caller puts in its body', () => {
    renderPanel(mk(), undefined, <a href="/x">Open /cart ↗</a>)
    expect(screen.getByText('Open /cart ↗')).toBeTruthy()
  })

  // Passes before and after this task: it pins that the panel already sends
  // the note with a pass, which the server change in Task 1 now keeps.
  it('sends the note with a pass', () => {
    const onVerdict = renderPanel(mk())
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'tight spacing' } })
    fireEvent.click(screen.getByText('Pass'))
    expect(onVerdict).toHaveBeenCalledWith('pass', 'tight spacing')
  })
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/components/VerdictPanel.test.tsx`
Expected:
- FAIL: the label tests (old text "Previously failed:", and nothing shown for passed or pending), the placeholder test and the body test.
- PASS already: "sends the note with a pass".

- [ ] **Step 3: Implement.** In `VerdictPanel.tsx`:

  1. Change the imports:

```tsx
import { forwardRef, useEffect, useImperativeHandle, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { noteLabel } from '../lib/pages'
import type { Task } from '../types'
```

  2. Add `children?: ReactNode` to `Props`, with this doc comment: `/** Rendered under "what to check": the Open link and file list for a dev-server task. */`.

  3. Destructure it: `{ task, onVerdict, onArchive, noteRef, children },`.

  4. Replace

```tsx
      {task.note && task.status === 'failed' && (
        <p className="verdict-prior">Previously failed: {task.note}</p>
      )}
```

with

```tsx
      {children}

      {label && (
        <p className={`verdict-prior verdict-prior--${task.status}`}>
          {label.label} {label.text}
        </p>
      )}
```

  5. Add `const label = noteLabel(task)` just before `return (`.

  6. Change the textarea placeholder to `"Note for the agent (required to fail, optional to pass)."`.

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/components/VerdictPanel.test.tsx`
Expected: PASS, 6/6.

- [ ] **Step 5: CSS.** In `styles.css`, after `.verdict-prior { … }`, add:

```css
.verdict-prior { white-space: pre-wrap; }
.verdict-prior--passed { color: var(--pass); }
.verdict-prior--pending, .verdict-prior--screened { color: var(--muted); }
```

- [ ] **Step 6: Commit**

```bash
git add web/src/components/VerdictPanel.tsx web/src/components/VerdictPanel.test.tsx web/src/styles.css
git commit -m "feat(web): verdict notes are labelled by status; the panel takes a body slot"
```

---

### Task 4: QueueRail renders page rows

**Files:**
- Modify: `web/src/components/QueueRail.tsx` (replace `Groups` with `Pages`; add the expansion state)
- Modify: `web/src/styles.css` (page-row styles; remove `.group-head`)
- Test: `web/src/components/QueueRail.test.tsx`

**Interfaces:**
- Consumes: `groupByPage`, `pageKey` (Task 2); `allSelected`, `withAll` (existing `lib/selection`)
- Produces: the same `QueueRail` props as today. Page-row checkboxes are labelled `select page <label>`, and check checkboxes keep `select task <id>`.

- [ ] **Step 1: Update existing tests and add new ones.** In `QueueRail.test.tsx`:

  1. In `renderRail`, after `rtlRender(...)`, add the lines below. Each `screenerTask` has its own path, so each is its own collapsed page.

```tsx
  fireEvent.click(screen.getByText('/p1'))
  fireEvent.click(screen.getByText('/p2'))
```

  2. In `'ticking a checkbox does not select the task row'`, after its `rtlRender(...)`, add `fireEvent.click(screen.getByText('/p1'))`.

  3. Append:

```tsx
describe('page rows', () => {
  const page = (id: number, path: string, feature: string | null = null) =>
    task({ id, title: `check ${id}`, path, feature })

  function renderPages(tasks: Task[], selectedId: number | null = null) {
    const onSelect = vi.fn()
    const utils = rtlRender(
      <QueueRail tasks={tasks} counts={{ ...SCREENER_COUNTS, pending: tasks.length }}
        selectedId={selectedId} onSelect={onSelect} screener={IDLE} onScreen={() => {}} />,
    )
    return { onSelect, ...utils }
  }

  it('shows one row per page with its count, and expands into its checks', () => {
    renderPages([page(1, '/cart', 'badge'), page(2, '/cart', 'totals'), page(3, '/checkout')])
    const cart = screen.getByText('/cart').closest('button')!
    expect(cart.textContent).toContain('2')
    expect(screen.queryByText('check 1')).toBeNull()
    fireEvent.click(cart)
    expect(screen.getByText('check 1')).toBeTruthy()
    expect(screen.getByText('check 2')).toBeTruthy()
    expect(screen.getByText('badge')).toBeTruthy()
    expect(screen.getByText('totals')).toBeTruthy()
    expect(screen.queryByText('check 3')).toBeNull()
  })

  it('clicking a check selects it', () => {
    const { onSelect } = renderPages([page(1, '/cart')])
    fireEvent.click(screen.getByText('/cart'))
    fireEvent.click(screen.getByText('check 1'))
    expect(onSelect).toHaveBeenCalledWith(1)
  })

  it('expands the page of a newly selected check', () => {
    const tasks = [page(1, '/cart'), page(2, '/checkout')]
    const { rerender } = renderPages(tasks, 1)
    expect(screen.getByText('check 1')).toBeTruthy()
    expect(screen.queryByText('check 2')).toBeNull()
    rerender(
      <QueueRail tasks={tasks} counts={{ ...SCREENER_COUNTS, pending: 2 }}
        selectedId={2} onSelect={() => {}} screener={IDLE} onScreen={() => {}} />,
    )
    expect(screen.getByText('check 2')).toBeTruthy()
  })

  it("lets the selected check's page be collapsed", () => {
    renderPages([page(1, '/cart')], 1)
    expect(screen.getByText('check 1')).toBeTruthy()
    fireEvent.click(screen.getByText('/cart'))
    expect(screen.queryByText('check 1')).toBeNull()
  })

  it("a page checkbox ticks every pending check on that page", () => {
    renderPages([page(1, '/cart'), page(2, '/cart'), page(3, '/checkout')])
    fireEvent.click(screen.getByLabelText('select page /cart'))
    expect(screen.getByText('Eyeball with Claude (2)')).toBeTruthy()
    expect((screen.getByLabelText('select page /cart') as HTMLInputElement).checked).toBe(true)
    fireEvent.click(screen.getByLabelText('select page /cart'))
    expect(screen.queryByText(/Eyeball with Claude/)).toBeNull()
  })
})
```

- [ ] **Step 2: Run to verify the new tests fail**

Run: `npx vitest run src/components/QueueRail.test.tsx`
Expected: the `page rows` tests FAIL, because there are no page rows or page checkboxes yet. The updated screening-selection tests may also fail at `getByText('/p1')`; that is expected.

- [ ] **Step 3: Implement.** In `QueueRail.tsx`:

  1. Imports: replace `groupByFeature` with nothing from `../lib/queue` (keep `hasPreview`, `partition` and `search`), and add `import { groupByPage, pageKey } from '../lib/pages'`. Change the first import to `import { useEffect, useState } from 'react'`.

  2. After `const selection = prune(picked, pendingIds)`, add:

```tsx
  // Page rows the human opened, keyed `zone:pageKey`. In memory only. The
  // selected check's page is added whenever the selection lands on it —
  // on load, after a verdict, on j/k — but stays an ordinary entry, so
  // clicking that row still collapses it.
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const selectedTask = tasks.find(t => t.id === selectedId) ?? null
  const selectedZoneKey = selectedTask
    ? `${zoneOf(selectedTask)}:${pageKey(selectedTask)}`
    : null
  useEffect(() => {
    if (!selectedZoneKey) return
    setExpanded(current => current.has(selectedZoneKey)
      ? current
      : new Set(current).add(selectedZoneKey))
  }, [selectedZoneKey])
  const toggleExpanded = (key: string) => setExpanded(current => {
    const next = new Set(current)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  })
```

  3. Add at module level, above `QueueRail`:

```tsx
type ZoneName = 'pending' | 'screened' | 'failed' | 'passed'

/** The zone a task is listed under: the same split `partition` makes. */
function zoneOf(task: Task): ZoneName {
  if (task.status === 'screened') return 'screened'
  if (task.status === 'failed') return 'failed'
  if (task.status === 'passed') return 'passed'
  return 'pending'
}
```

  Check this against `partition` in `queue.ts`. If `partition` maps statuses differently, mirror it exactly and record a ruling.

  4. Replace each `<Groups … />` usage:

  Pending zone:

```tsx
        <Pages
          zone="pending"
          tasks={zones.pending}
          selectedId={selectedId}
          onSelect={onSelect}
          expanded={expanded}
          onToggleExpanded={toggleExpanded}
          selection={selection}
          onToggle={id => setPicked(toggle(selection, id))}
          onTogglePage={(ids, on) => setPicked(withAll(selection, ids, on))}
          running={running}
        />
```

  Screened, failed and verified zones, with `zone` set to `"screened"`, `"failed"` and `"passed"`, and `tasks` set to `zones.screened`, `zones.failed` and `found` respectively:

```tsx
        <Pages zone="screened" tasks={zones.screened} selectedId={selectedId}
          onSelect={onSelect} expanded={expanded} onToggleExpanded={toggleExpanded} />
```

  5. Replace the whole `GroupsProps` interface and `Groups` function with:

```tsx
interface PagesProps {
  zone: ZoneName
  tasks: Task[]
  selectedId: number | null
  onSelect: (id: number) => void
  expanded: Set<string>
  onToggleExpanded: (key: string) => void
  /** Present only for the pending zone: the other zones show no checkboxes. */
  selection?: Set<number>
  onToggle?: (id: number) => void
  onTogglePage?: (ids: number[], on: boolean) => void
  running?: Set<number>
}

function Pages({
  zone, tasks, selectedId, onSelect, expanded, onToggleExpanded,
  selection, onToggle, onTogglePage, running,
}: PagesProps) {
  if (!tasks.length) return <p className="zone-empty">Nothing here.</p>
  return (
    <ul className="pages">
      {groupByPage(tasks).map(group => {
        const key = `${zone}:${group.key}`
        const open = expanded.has(key)
        const ids = group.tasks.map(t => t.id)
        return (
          <li key={group.key} className="page">
            <div className="page-row">
              {selection && onTogglePage && (
                <input
                  type="checkbox"
                  aria-label={`select page ${group.label}`}
                  checked={allSelected(selection, ids)}
                  onChange={e => onTogglePage(ids, e.target.checked)}
                  onClick={e => e.stopPropagation()}
                />
              )}
              <button className="page-head" aria-expanded={open}
                onClick={() => onToggleExpanded(key)}>
                <span className="page-caret" aria-hidden="true">{open ? '▾' : '▸'}</span>
                {group.preview ? (
                  /* A preview has no route, and the placeholder its `path`
                     carries would read as a broken path. Its title and the
                     chip say what it is instead. */
                  <>
                    <span className="page-label">{group.label}</span>
                    <span className="task-badge">preview</span>
                  </>
                ) : (
                  <code className="page-label page-path" title={group.label}>{group.label}</code>
                )}
                <span className="dock-badge page-count">{group.tasks.length}</span>
              </button>
            </div>
            {open && (
              <ul className="checks">
                {group.tasks.map(task => {
                  const inFlight = running?.has(task.id) ?? false
                  return (
                    <li key={task.id} className="task-row">
                      {selection && onToggle && (
                        <input
                          type="checkbox"
                          aria-label={`select task ${task.id}`}
                          checked={selection.has(task.id)}
                          onChange={() => onToggle(task.id)}
                          onClick={e => e.stopPropagation()}
                        />
                      )}
                      <button
                        className={
                          'task' +
                          (task.id === selectedId ? ' task--selected' : '') +
                          (task.status === 'failed' ? ' task--failed' : '') +
                          (inFlight ? ' task--screening' : '')
                        }
                        onClick={() => onSelect(task.id)}
                      >
                        <span className="task-titleline">
                          <span className="task-title">{task.title}</span>
                          {task.feature && <span className="feature-chip">{task.feature}</span>}
                          {inFlight && <span className="task-badge">⏳</span>}
                        </span>
                      </button>
                    </li>
                  )
                })}
              </ul>
            )}
          </li>
        )
      })}
    </ul>
  )
}
```

  6. Make sure `allSelected` and `withAll` are still imported from `../lib/selection`; they already are.

- [ ] **Step 4: CSS.** In `styles.css`:
  - Delete the `.group-head { … }` rule, and `.group` if present.
  - Append:

```css
/* Page rows: one per page, expanding into the checks filed against it. */
.pages { list-style: none; margin: 0; padding: 0; }
.page-row { display: flex; align-items: center; gap: 8px; padding-right: 16px; }
.page-row > input[type="checkbox"] { flex: none; margin-left: 16px; }
.page-head { flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px;
  background: none; border: 0; color: var(--text); font: inherit; font-size: 14px;
  padding: 8px 0 8px 16px; cursor: pointer; text-align: left; }
.page-row > input + .page-head { padding-left: 0; }
.page-head:hover { background: #21212880; }
.page-caret { flex: none; color: var(--muted); width: 1em; }
.page-label { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; }
.page-path { font-family: var(--mono); font-size: 13px; }
.page-count { flex: none; }
.checks { list-style: none; margin: 0; padding: 0 0 6px 18px; }
.feature-chip { flex: none; border: 1px solid var(--line); border-radius: 999px;
  color: var(--muted); font-size: 10px; letter-spacing: .04em; padding: 0 7px; }
```

- [ ] **Step 5: Run to verify**

Run: `npx vitest run src/components/QueueRail.test.tsx src/lib`
Expected: PASS, including every pre-existing QueueRail test.

- [ ] **Step 6: Commit** (includes Task 2's files)

```bash
git add web/src/lib/pages.ts web/src/lib/pages.test.ts web/src/lib/queue.ts web/src/lib/queue.test.ts web/src/components/QueueRail.tsx web/src/components/QueueRail.test.tsx web/src/styles.css
git commit -m "feat(web): queue groups checks by page instead of by feature"
```

---

### Task 5: CheckPane

**Files:**
- Create: `web/src/components/CheckPane.tsx`
- Test: `web/src/components/CheckPane.test.tsx`

**Interfaces:**
- Consumes: `ScreeningReport` (existing, renders nothing without a screening); `VerdictPanel` with `children` (Task 3); `TaskPane` (existing, `{ src, task }`); `hasPreview`
- Produces: `CheckPane(props: { task: Task | null; empty: ReactNode; src: string | null; onVerdict: (v: 'pass' | 'fail', note?: string) => Promise<void>; onArchive: (reason: string) => Promise<void>; noteRef: RefObject<HTMLTextAreaElement | null>; verdictRef: RefObject<VerdictPanelHandle | null> })`

- [ ] **Step 1: Write the failing tests**

```tsx
// web/src/components/CheckPane.test.tsx
import { createRef } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { CheckPane } from './CheckPane'
import type { VerdictPanelHandle } from './VerdictPanel'
import type { Task } from '../types'

vi.mock('../lib/api', () => ({
  fetchScreeningShot: vi.fn(() => new Promise<string>(() => {})),
}))

const mk = (over: Partial<Task> = {}): Task => ({
  id: 1, title: 'Cart badge', path: '/cart', what_to_check: 'The badge shows the count.',
  status: 'pending', note: null, feature: null, priority: 'normal', branch: null,
  commit_sha: null, files: [], created_at: '', updated_at: '',
  resolved_at: null, previews: [], verdict_preview_id: null, screenings: [], ...over,
})

const screening = {
  id: 1, task_id: 1, batch_id: 1, verdict: 'looks_wrong' as const,
  summary: 'Contrast too low.', findings: [{ text: 'Banner text is unreadable', screenshot: null }],
  preview_version: null, url: null, commit_sha: null, created_at: '',
}

function renderPane(task: Task | null, empty = 'Pick a check to verdict it.') {
  render(
    <CheckPane task={task} empty={empty} src="http://localhost:3000/cart"
      onVerdict={async () => {}} onArchive={async () => {}}
      noteRef={createRef<HTMLTextAreaElement>()} verdictRef={createRef<VerdictPanelHandle>()} />,
  )
}

describe('CheckPane', () => {
  it('asks for a pick when nothing is selected', () => {
    renderPane(null)
    expect(screen.getByText('Pick a check to verdict it.')).toBeTruthy()
  })

  it('shows the verdict and the Open link for a page check', () => {
    renderPane(mk())
    expect(screen.getByText('The badge shows the count.')).toBeTruthy()
    expect(screen.getByText(/Open \/cart/)).toBeTruthy()
    expect(screen.getByText('Pass')).toBeTruthy()
  })

  it('puts the screening report above the verdict, and adopt fills the note', () => {
    renderPane(mk({ screenings: [screening] as Task['screenings'] }))
    const report = screen.getByText('Contrast too low.')
    const check = screen.getByText('The badge shows the count.')
    expect(report.compareDocumentPosition(check) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(screen.getByText('adopt into fail note'))
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value)
      .toBe('Banner text is unreadable')
  })

  it('has no Open link for a preview', () => {
    renderPane(mk({
      path: '(hosted preview)',
      previews: [{ id: 9, task_id: 1, version: 1, created_at: '' }],
    }))
    expect(screen.queryByText(/Open /)).toBeNull()
    expect(screen.getByText('Pass')).toBeTruthy()
  })
})
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/components/CheckPane.test.tsx`
Expected: FAIL with "Failed to resolve import './CheckPane'".

- [ ] **Step 3: Implement**

```tsx
// web/src/components/CheckPane.tsx
import type { ReactNode, RefObject } from 'react'
import { hasPreview } from '../lib/queue'
import type { Task } from '../types'
import { ScreeningReport } from './ScreeningReport'
import { TaskPane } from './TaskPane'
import { VerdictPanel } from './VerdictPanel'
import type { VerdictPanelHandle } from './VerdictPanel'

interface Props {
  task: Task | null
  /** Shown when no check is selected. */
  empty: ReactNode
  /** Where the check's page opens; null when there is no config yet. */
  src: string | null
  onVerdict: (verdict: 'pass' | 'fail', note?: string) => Promise<void>
  onArchive: (reason: string) => Promise<void>
  noteRef: RefObject<HTMLTextAreaElement | null>
  verdictRef: RefObject<VerdictPanelHandle | null>
}

/** The Queue window's right-hand column: one check, its screening report
 * on top when there is one, and its verdict. Adopting a finding fills the
 * note directly below it, in the same pane. */
export function CheckPane({ task, empty, src, onVerdict, onArchive, noteRef, verdictRef }: Props) {
  if (!task) return <section className="check-pane"><div className="window-empty">{empty}</div></section>
  return (
    <section className="check-pane">
      <ScreeningReport task={task} onAdopt={text => verdictRef.current?.adoptNote(text)} />
      <VerdictPanel ref={verdictRef} task={task} onVerdict={onVerdict}
        onArchive={onArchive} noteRef={noteRef}>
        {!hasPreview(task) && src && <TaskPane src={src} task={task} />}
      </VerdictPanel>
    </section>
  )
}
```

`TaskPane` renders the button text as `Open {task.path} ↗`; the test's `/Open \/cart/` matches it.

- [ ] **Step 4: Run to verify it passes**

Run: `npx vitest run src/components/CheckPane.test.tsx`
Expected: PASS, 4/4.

- [ ] **Step 5: Commit**

```bash
git add web/src/components/CheckPane.tsx web/src/components/CheckPane.test.tsx
git commit -m "feat(web): CheckPane — one check's screening and verdict"
```

---

### Task 6: Queue window with the attached pane; Verdict and Screening leave the dock

**Files:**
- Modify: `web/src/lib/windows.ts` (`PanelId`, `PANELS`, `PANEL_TITLES`, `BASE_SIZE`, `defaultRect`)
- Modify: `web/src/lib/windows.test.ts`, `web/src/components/Dock.test.tsx`, `web/src/lib/useWindowLayout.test.ts` (replace the removed ids)
- Modify: `web/src/App.tsx`
- Modify: `web/src/styles.css`

**Interfaces:**
- Consumes: `CheckPane` (Task 5), `displayOrder` (Task 2), `QueueRail` (Task 4)
- Produces: `PanelId = 'queue' | 'preview' | 'services' | 'terminal'`

- [ ] **Step 1: Write the failing test** (append to the `persistence` describe in `windows.test.ts`)

```ts
  it('forgets the Verdict and Screening panels, which now live in the Queue', () => {
    window.localStorage.setItem('eyeball.layout', JSON.stringify({
      open: ['verdict', 'queue', 'screening'],
      order: [],
      rects: { verdict: { x: 0, y: 0, w: 640, h: 320 } },
    }))
    const l = readLayout()
    expect(l.open).toEqual(['queue'])
    expect(l.rects).toEqual({})
    expect(PANELS).toEqual(['queue', 'preview', 'services', 'terminal'])
  })

  it('sizes the Queue for its list and its pane', () => {
    expect(BASE_SIZE.queue).toEqual({ w: 840, h: 600 })
  })
```

- [ ] **Step 2: Run to verify it fails**

Run: `npx vitest run src/lib/windows.test.ts`
Expected: FAIL. `open` still includes `verdict`, and the base size is 360×600.

- [ ] **Step 3: Update `windows.ts`**

```ts
export type PanelId = 'queue' | 'preview' | 'services' | 'terminal'

export const PANELS: PanelId[] = ['queue', 'preview', 'services', 'terminal']

export const PANEL_TITLES: Record<PanelId, string> = {
  queue: 'Queue',
  preview: 'Preview',
  services: 'Services',
  terminal: 'Terminal',
}

export const BASE_SIZE: Record<PanelId, { w: number; h: number }> = {
  // The list and the attached verdict pane side by side.
  queue: { w: 840, h: 600 },
  preview: { w: 900, h: 600 },
  services: { w: 900, h: 360 },
  terminal: { w: 900, h: 320 },
}
```

In `defaultRect`, delete the `verdict` and `screening` cases, and change the preview case to `case 'preview': return at(b.w - w - 16, 16)`. It sits at the right, clear of the wider Queue on a wide screen.

- [ ] **Step 4: Replace removed ids in other tests.**
  - `windows.test.ts`:
    - `'opens at the default rect and on top'`: `'verdict'` → `'services'`, every occurrence in that test.
    - `contentScale` `'grows with the window area'`: `BASE_SIZE.verdict` and `'verdict'` → `services`.
    - `'round-trips a layout'`: `'screening'` → `'terminal'`.
  - `Dock.test.tsx`: `'verdict'` / `'Verdict'` → `'services'` / `'Services'`.
  - `useWindowLayout.test.ts`: `'verdict'` → `'services'`.

Run: `npx vitest run src/lib src/components/Dock.test.tsx`
Expected: PASS.

- [ ] **Step 5: Rewire `App.tsx`**

  1. Imports:
     - Remove `ScreeningReport`, `TaskPane` and the `VerdictPanel` value import. Keep `import type { VerdictPanelHandle } from './components/VerdictPanel'`.
     - Add `import { CheckPane } from './components/CheckPane'` and `import { displayOrder } from './lib/pages'`.

  2. Replace `const verdictOpen = windows.layout.open.includes('verdict')` with `const queueOpen = windows.layout.open.includes('queue')`, and use `queueOpen` in the `noteIntent` effect: the guard and the deps. Change that effect's comment to say "the Queue window is docked".

  3. Delete the `adoptNote` callback. Adopt now happens inside `CheckPane`.

  4. After `handleScreen`, add:

```tsx
  // A preview is judged in the Preview window, so picking one brings it out
  // of the dock. A page check opens in a real tab from the pane instead.
  const selectTask = useCallback((id: number) => {
    setSelectedId(id)
    const task = tasks.find(t => t.id === id)
    if (task && hasPreview(task)) openWindow('preview')
  }, [tasks, openWindow])
```

  5. In the keydown handler:
     - Change `const order = tasks.map(t => t.id)` to `const order = displayOrder(tasks)`.
     - In the `j`/`k` branches, replace `setSelectedId(order[index ± 1])` with `selectTask(order[index ± 1])`.
     - In the `f` branch, replace `openWindow('verdict')` with `openWindow('queue')`.
     - Add `selectTask` to the deps.

  6. `dockItems`: delete the `{ id: 'verdict' as const }` and `{ id: 'screening' as const }` entries.

  7. `panelContent`: delete the `'verdict'` and `'screening'` cases, and replace the `'queue'` case with:

```tsx
      case 'queue':
        return (
          <div className="queue-window">
            <QueueRail
              tasks={tasks} counts={counts} selectedId={selectedId}
              onSelect={selectTask} screener={screener} onScreen={handleScreen}
            />
            <CheckPane
              task={selected}
              empty={pending.length > 0 ? 'Pick a check to verdict it.' : nothingToEyeball}
              src={selected && config
                ? frameSrc(selected, config, window.location.hostname, selectedVersion)
                : null}
              onVerdict={handleVerdict}
              onArchive={handleArchive}
              noteRef={noteRef}
              verdictRef={verdictPanelRef}
            />
          </div>
        )
```

  8. `nothingToEyeball` is a `<p className="window-empty">…</p>`. `CheckPane` wraps `empty` in a `div.window-empty`, so change `nothingToEyeball`'s outer element to a `<span>` to avoid a double padding wrapper.

- [ ] **Step 6: CSS.** Append to `styles.css`:

```css
/* The Queue window: the page list and the selected check side by side,
   each scrolling on its own. */
.queue-window { flex: 1; min-height: 0; display: grid;
  grid-template-columns: minmax(240px, 40%) 1fr; }
.queue-window > .rail { min-height: 0; overflow-y: auto;
  border-right: 1px solid var(--line); }
.check-pane { min-width: 0; min-height: 0; overflow-y: auto; }
.check-pane .verdict { border-top: 0; }
.check-pane .task-pane { padding: 0 0 12px; }
```

Before adding the last rule, read the existing `.task-pane` rule (styles.css ~line 283). If its padding or `flex: 1` would stretch the pane, override only what stretches it and record a ruling.

- [ ] **Step 7: Verify everything**

Run: `npm test && npm run lint && npm run build`
Expected: all suites PASS, lint shows only the pre-existing `ServicesStrip.tsx:131` warning, and the build succeeds.

Then run: `grep -rn "'verdict'\|'screening'" src --include=*.ts --include=*.tsx`
Expected: matches only for verdict *values* (`'pass' | 'fail'` handlers, `api.setVerdict`) and the screener's `'screening'` wording. No match may use them as a `PanelId`.

- [ ] **Step 8: Commit**

```bash
git add -A web/src
git commit -m "feat(web): verdict and screening live in the Queue window's attached pane"
```

---

### Task 7: Drive it, file eyeball tasks, update memory

- [ ] **Step 1: Drive the real app.** Start `.venv/bin/eyeball serve --no-window --port 7480 --preview-port 7481` in a scratch repo under the session scratchpad, after running `eyeball init` there. Seed it with `create_eyeball`:
  - two checks on `/cart` with different features;
  - one on `/checkout`;
  - one preview.

  Drive it in headless Chrome over CDP and confirm each of these:
  - the Queue window shows page rows with counts;
  - the selected check's page is expanded, and the pane shows its verdict;
  - clicking the preview's check opens the Preview window;
  - `f` with the Queue docked opens it and focuses the note;
  - a Pass with a note leaves the note on the task (check through `get_eyeball` or the task list).

  Stop the server afterwards.

- [ ] **Step 2: Reopen invalidated tasks** with `reopen_eyeball`, rewording each with `update_eyeball` to match the new layout:
  - **#6 (adopt):** the pane's "adopt into fail note" fills the note below it.
  - **#8 (scroll):** the list and the pane each scroll on their own in a small Queue window.
  - **#24 (preview chip):** selecting a preview in the queue opens the Preview window.

- [ ] **Step 3: File new tasks** (feature `queue-by-page`):
  1. "Queue rows are pages": checks for one page sit under one row with a count, and a row expands into its checks with feature chips.
  2. "Pane sits beside the list": selecting a check shows its verdict to the right of the list, and the text in both columns scales with the window.
  3. "Long paths stay on one line": a page with a long path and query string is truncated with an ellipsis, and its count badge stays visible.
  4. "A pass keeps its note": passing with a note, then opening the task in Verified, shows "Passed — note: …".

- [ ] **Step 4: Memory.** Update `/home/carpez/.claude/projects/-media-dev-eyeball-tracker/memory/floating-windows-followup.md`:
  - Verdict and Screening moved into the Queue's attached pane (queue-by-page, 2026-10-01).
  - Panels are now queue, preview, services and terminal.

  Update `pass-note-discarded-followup.md` to SHIPPED.
