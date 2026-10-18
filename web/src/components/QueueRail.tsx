import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { byRoutes, groupQueue } from '../lib/groups'
import type { Declaration, WhoGroup } from '../lib/groups'
import { hasPreview, partition, search } from '../lib/queue'
import { loadCollapsed, saveCollapsed } from '../lib/queuePrefs'
import { RouteChips } from './RouteChips'
import { ShareButton } from './ShareButton'
import { allSelected, prune, toggle, withAll } from '../lib/selection'
import type { BridgeEntry, RateLimitInfo, ScreenerInfo, Task } from '../types'

interface Props {
  /** Every live check; the rail applies the route chips itself. */
  tasks: Task[]
  selectedId: number | null
  onSelect: (id: number) => void
  screener: ScreenerInfo | null
  onScreen: (ids: number[]) => Promise<void> | void
  /** What the repo declared; nothing declared gives one headerless list. */
  decl?: Declaration
  /** The route chips that are on (empty is All) and how to change them. */
  routes?: Set<string>
  onRoutes?: (next: Set<string>) => void
  /** Owner only: shows a Share button on every who-group. */
  canShare?: boolean
  onShared?: () => void
}

/** The per-task token split from a finished batch's usage — rough by
 * construction (see `Meter.result` in metering.py, which attributes output
 * tokens to whichever task's `report_screening` call closed them out), so
 * every share carries a `~` rather than reading as exact. Task ids sort
 * numerically ascending — the same order `Object.entries` already gives
 * integer-like string keys — so the overhead share reads last. */
function perTaskTitle(usage: Record<string, unknown>): string | null {
  const perTask = usage.per_task_pct
  if (!perTask || typeof perTask !== 'object') return null
  const parts = Object.entries(perTask as Record<string, unknown>)
    .map(([taskId, pct]) => `~${pct}% #${taskId}`)
  if (usage.overhead_pct != null) parts.push(`~${usage.overhead_pct}% overhead`)
  return parts.length ? parts.join(' · ') : null
}

/** The session-limit word from the stream: silence while "allowed", a
 * visible state once the window is filling or full — with the reset time,
 * the whole of what a headless session is told about the subscription. */
function LimitBadge({ info }: { info?: RateLimitInfo | null }) {
  if (!info || info.status === 'allowed') return null
  const resets = info.resetsAt
    ? ` · resets ${new Date(info.resetsAt * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
    : ''
  const label = info.status === 'rejected' ? 'limit reached' : 'limit warning'
  return (
    <span className={`screener-limit--${info.status}`}>
      {' · '}{label} ({info.rateLimitType ?? 'session'}){resets}
    </span>
  )
}

type ZoneName = 'pending' | 'screened' | 'failed' | 'passed'

const NOTHING: Declaration = { tiers: [], roles: [], duties: {} }
const NO_ROUTES = new Set<string>()

/** The zone a task is listed under: the same split `partition` makes. */
function zoneOf(task: Task): ZoneName {
  if (task.status === 'screened') return 'screened'
  if (task.status === 'failed') return 'failed'
  if (task.status === 'passed') return 'passed'
  return 'pending'
}

export function QueueRail({
  tasks, selectedId, onSelect, screener, onScreen, decl = NOTHING,
  routes = NO_ROUTES, onRoutes, canShare, onShared,
}: Props) {
  const [showFailed, setShowFailed] = useState(false)
  const [showPassed, setShowPassed] = useState(false)
  const [showScreened, setShowScreened] = useState(true)
  const [query, setQuery] = useState('')
  const [collapsed, setCollapsed] = useState(loadCollapsed)

  const routed = byRoutes(tasks, routes)
  const zones = partition(routed)
  const found = search(zones.passed, query)
  const foundIds = new Set(found.map(t => t.id))
  // The Verified filter narrows every group's Verified zone at once.
  const listed = query ? routed.filter(t => t.status !== 'passed' || foundIds.has(t.id)) : routed
  const tiers = groupQueue(listed, decl)

  // A `Set<number>` rather than an id list: toggling one task must not
  // reorder or rebuild the rest. Pruned against the pending ids on every
  // render (not in an effect) so a queue refresh that moves a task off
  // pending — verdicted elsewhere, or picked up by an agent — drops it from
  // the selection before it can be dispatched in a batch the server no
  // longer recognises.
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const pendingIds = zones.pending.filter(t => t.kind !== 'probe').map(t => t.id)
  const selection = prune(picked, pendingIds)

  const selectedTask = tasks.find(t => t.id === selectedId) ?? null
  const selectedGroup = selectedTask
    ? tiers.flatMap(t => t.groups).find(g => g.tasks.some(x => x.id === selectedTask.id))?.key ?? null
    : null
  // Keyed on the id too: j onto another check in a group the human had
  // folded must open it again. A click on the heading changes neither, so
  // collapsing the selected check's group still sticks. The zone opens as
  // well, and a Verified filter that would hide the selection is cleared:
  // the pane must never show a check the list hides, or `p` passes it blind.
  const selectedZone = selectedTask ? zoneOf(selectedTask) : null
  const selectedText = selectedTask ? `${selectedTask.title} ${selectedTask.path}`.toLowerCase() : ''
  useEffect(() => {
    if (selectedId === null) return
    if (selectedGroup) {
      setCollapsed(current => {
        if (!current.has(selectedGroup)) return current
        const next = new Set(current)
        next.delete(selectedGroup)
        saveCollapsed(next)
        return next
      })
    }
    if (selectedZone === 'screened') setShowScreened(true)
    if (selectedZone === 'failed') setShowFailed(true)
    if (selectedZone === 'passed') {
      setShowPassed(true)
      setQuery(q => q.toLowerCase().split(/\s+/).filter(Boolean)
        .every(term => selectedText.includes(term)) ? q : '')
    }
  }, [selectedId, selectedGroup, selectedZone, selectedText])
  const toggleCollapsed = (key: string) => setCollapsed(current => {
    const next = new Set(current)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    saveCollapsed(next)
    return next
  })

  const batch = screener?.batch ?? null
  const done = new Set(batch?.done_ids ?? [])
  const running = batch && batch.status === 'running'
    ? new Set(batch.task_ids.filter(id => !done.has(id)))
    : new Set<number>()

  return (
    <nav className="rail">
      {onRoutes && <RouteChips tasks={tasks} on={routes} onChange={onRoutes} />}

      {selection.size > 0 && screener && (
        <div className="screener-controls">
          <button
            className="button"
            disabled={!screener.available || screener.batch?.status === 'running'}
            title={screener.reason ?? undefined}
            onClick={() => {
              void onScreen([...selection].sort((a, b) => a - b))
              setPicked(new Set())
            }}
          >
            Eyeball with Claude ({selection.size})
          </button>
        </div>
      )}
      {screener?.batch?.status === 'running' && (
        <p className="screener-live">
          screening… {screener.batch.done_ids?.length ?? 0}/{screener.batch.task_ids.length}
          {' · '}{screener.batch.tokens_so_far ?? 0} tokens
          <LimitBadge info={screener.batch.rate_limit} />
        </p>
      )}
      {screener?.batch && screener.batch.status !== 'running' && screener.batch.usage && (
        <p className="screener-last" title={perTaskTitle(screener.batch.usage) ?? undefined}>
          {/* spend_tokens is what draws down a subscription window; cache
              reads are nearly free there and would only inflate the number,
              so they show dimmed and separate. */}
          last run: {String(screener.batch.usage.spend_tokens ?? screener.batch.usage.total_tokens)} tokens
          <span className="screener-cache"> (+{String(screener.batch.usage.cache_read_tokens ?? 0)} cached)</span>
          {screener.batch.cost_usd != null && <> · ${screener.batch.cost_usd.toFixed(2)}</>}
          {' · '}{String(screener.batch.usage.context_fill_pct)}% context
          <LimitBadge info={(screener.batch.usage.rate_limit ?? null) as RateLimitInfo | null} />
        </p>
      )}
      {screener?.batch && screener.batch.status !== 'running'
        && Array.isArray(screener.batch.usage?.bridge)
        && (screener.batch.usage.bridge as BridgeEntry[]).length > 0 && (
        <details className="bridge-log">
          <summary>
            bridge: {(screener.batch.usage.bridge as BridgeEntry[]).length} event(s)
          </summary>
          {(screener.batch.usage.bridge as BridgeEntry[])
            .filter(entry => entry.kind === 'sent')
            .map((entry, i) => (
              <p key={i} className="bridge-line" title={entry.summary || undefined}>→ {entry.to}: {entry.text}</p>
            ))}
        </details>
      )}
      {showPassed && zones.passed.length > 0 && (
        <input
          className="zone-filter"
          value={query}
          placeholder="Filter verified by title or path"
          aria-label="filter verified tasks"
          onChange={e => setQuery(e.target.value)}
          onKeyDown={e => { if (e.key === 'Escape') setQuery('') }}
        />
      )}
      {query && !found.length && (
        <p className="zone-empty">No verified task matches “{query}”.</p>
      )}
      {!tiers.length && !query && <p className="zone-empty">Nothing here.</p>}

      {tiers.map(tier => (
        <section key={tier.key} className="tier">
          {tier.label && <h3 className="tier-head">{tier.label}</h3>}
          {tier.groups.map(group => (
            <Who
              key={group.key}
              group={group}
              open={!group.label || !collapsed.has(group.key)}
              onToggle={() => toggleCollapsed(group.key)}
              selectedId={selectedId}
              onSelect={onSelect}
              selection={screener ? selection : undefined}
              onTogglePicked={id => setPicked(toggle(selection, id))}
              onTogglePickedAll={(ids, on) => setPicked(withAll(selection, ids, on))}
              running={running}
              canShare={canShare} onShared={onShared}
              showScreened={showScreened} onShowScreened={() => setShowScreened(v => !v)}
              showFailed={showFailed} onShowFailed={() => setShowFailed(v => !v)}
              showPassed={showPassed} onShowPassed={() => setShowPassed(v => !v)}
            />
          ))}
        </section>
      ))}
    </nav>
  )
}

function Zone(props: {
  title: string
  count: number
  open: boolean
  onToggle?: () => void
  children: ReactNode
}) {
  return (
    <section className="zone">
      <div className="zone-head-row">
        <button className="zone-head" onClick={props.onToggle} disabled={!props.onToggle}>
          <span>{props.title}</span>
          <span className="zone-count">{props.count}</span>
        </button>
      </div>
      {props.open && props.children}
    </section>
  )
}

interface WhoProps {
  group: WhoGroup
  open: boolean
  onToggle: () => void
  selectedId: number | null
  onSelect: (id: number) => void
  /** Present only with a screener: without one there is nothing to tick. */
  selection?: Set<number>
  onTogglePicked: (id: number) => void
  onTogglePickedAll: (ids: number[], on: boolean) => void
  running: Set<number>
  canShare?: boolean
  onShared?: () => void
  showScreened: boolean
  onShowScreened: () => void
  showFailed: boolean
  onShowFailed: () => void
  showPassed: boolean
  onShowPassed: () => void
}

/** One who-group: its heading (collapse, batch tick, share) and its zones.
 * A group with no label is the repo's only list, so it has no heading to
 * fold, just the controls. */
function Who(p: WhoProps) {
  const { group, selection } = p
  const zones = partition(group.tasks)
  const ids = zones.pending.filter(t => t.kind !== 'probe').map(t => t.id)
  const rows = (zone: ZoneName, list: Task[]) => (
    <Checks zone={zone} tasks={list} selectedId={p.selectedId} onSelect={p.onSelect}
      selection={zone === 'pending' ? selection : undefined}
      onToggle={p.onTogglePicked} running={p.running} />
  )
  return (
    <div className="who">
      <div className="who-row">
        {selection && ids.length > 0 && (
          <input
            type="checkbox"
            aria-label={group.label ? `select all pending in ${group.label}` : 'select all pending tasks'}
            checked={allSelected(selection, ids)}
            onChange={e => p.onTogglePickedAll(ids, e.target.checked)}
            onClick={e => e.stopPropagation()}
          />
        )}
        {group.label && (
          <button className="who-head" aria-expanded={p.open} onClick={p.onToggle}>
            <span className="who-caret" aria-hidden="true">{p.open ? '▾' : '▸'}</span>
            <span className="who-name" title={group.label}>{group.label}</span>
            <span className="dock-badge who-count">{zones.pending.length}</span>
          </button>
        )}
        {!group.label && <span className="who-spacer" />}
        {p.canShare && (
          <ShareButton scope={group.label || 'all checks'} tasks={group.tasks}
            onDone={() => p.onShared?.()} />
        )}
      </div>
      {p.open && (
        <>
          {zones.pending.length > 0 && (
            <Zone title="Needs your eyes" count={zones.pending.length} open>
              {rows('pending', zones.pending)}
            </Zone>
          )}
          {zones.screened.length > 0 && (
            <Zone title="Screened by Claude" count={zones.screened.length}
              open={p.showScreened} onToggle={p.onShowScreened}>
              {rows('screened', zones.screened)}
            </Zone>
          )}
          {zones.failed.length > 0 && (
            <Zone title="Awaiting fix" count={zones.failed.length}
              open={p.showFailed} onToggle={p.onShowFailed}>
              {rows('failed', zones.failed)}
            </Zone>
          )}
          {zones.passed.length > 0 && (
            <Zone title="Verified" count={zones.passed.length}
              open={p.showPassed} onToggle={p.onShowPassed}>
              {rows('passed', zones.passed)}
            </Zone>
          )}
        </>
      )}
    </div>
  )
}

interface ChecksProps {
  zone: ZoneName
  tasks: Task[]
  selectedId: number | null
  onSelect: (id: number) => void
  /** Present only for the pending zone: the other zones show no checkboxes. */
  selection?: Set<number>
  onToggle: (id: number) => void
  running: Set<number>
}

function Checks({ tasks, selectedId, onSelect, selection, onToggle, running }: ChecksProps) {
  return (
    <ul className="checks">
      {tasks.map(task => {
        const inFlight = running.has(task.id)
        return (
          <li key={task.id} className="task-row">
            {selection && task.kind !== 'probe' && (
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
                {/* The id agents and the human use to name a check,
                    e.g. "reopened #12". */}
                <span className="task-id">#{task.id}</span>
                {/* A preview has no route, and the placeholder its `path`
                    carries would read as a broken path; the badge says
                    what it is instead. */}
                {hasPreview(task)
                  ? <span className="task-badge">preview</span>
                  : <code className="task-path" title={task.path}>{task.path}</code>}
                {task.feature && <span className="feature-chip">{task.feature}</span>}
                {task.paid === true && (
                  <span className="role-tag role-tag--paid">paid</span>
                )}
                {task.kind === 'probe' && <span className="role-tag role-tag--probe">probe</span>}
                {inFlight && <span className="task-badge">⏳</span>}
              </span>
            </button>
          </li>
        )
      })}
    </ul>
  )
}
