import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { groupByPage, pageKey } from '../lib/pages'
import { partition, search } from '../lib/queue'
import { ShareButton } from './ShareButton'
import { allSelected, prune, toggle, withAll } from '../lib/selection'
import type { BridgeEntry, Counts, RateLimitInfo, ScreenerInfo, Task } from '../types'

interface Props {
  tasks: Task[]
  counts: Counts
  selectedId: number | null
  onSelect: (id: number) => void
  screener: ScreenerInfo | null
  onScreen: (ids: number[]) => Promise<void> | void
  /** Rendered first inside the rail: the role and tier pickers. */
  header?: ReactNode
  /** 'all' tags each row with its role; 'one' tags the role-less rows. */
  roleTags?: 'all' | 'one'
  /** Owner only: shows a Share button on every page group. */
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

/** The zone a task is listed under: the same split `partition` makes. */
function zoneOf(task: Task): ZoneName {
  if (task.status === 'screened') return 'screened'
  if (task.status === 'failed') return 'failed'
  if (task.status === 'passed') return 'passed'
  return 'pending'
}

export function QueueRail({
  tasks, counts, selectedId, onSelect, screener, onScreen, header, roleTags, canShare, onShared,
}: Props) {
  const zones = partition(tasks)
  const [showFailed, setShowFailed] = useState(false)
  const [showPassed, setShowPassed] = useState(false)
  const [showScreened, setShowScreened] = useState(true)
  const [query, setQuery] = useState('')
  const found = search(zones.passed, query)

  // A `Set<number>` rather than an id list: toggling one task must not
  // reorder or rebuild the rest. Pruned against the pending ids on every
  // render (not in an effect) so a queue refresh that moves a task off
  // pending — verdicted elsewhere, or picked up by an agent — drops it from
  // the selection before it can be dispatched in a batch the server no
  // longer recognises.
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const pendingIds = zones.pending.filter(t => t.kind !== 'probe').map(t => t.id)
  const selection = prune(picked, pendingIds)

  // Page rows the human opened, keyed `zone:pageKey`. In memory only. The
  // selected check's page is added whenever the selection lands on it —
  // on load, after a verdict, on j/k — but stays an ordinary entry, so
  // clicking that row still collapses it.
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const selectedTask = tasks.find(t => t.id === selectedId) ?? null
  const selectedZoneKey = selectedTask
    ? `${zoneOf(selectedTask)}:${pageKey(selectedTask)}`
    : null
  // Keyed on the id too: j onto another check on a page the human had
  // collapsed must open it again. A click on a page row changes neither, so
  // collapsing the selected check's page still sticks. The zone opens as
  // well, and a Verified filter that would hide the selection is cleared:
  // the pane must never show a check the list hides, or `p` passes it blind.
  const selectedZone = selectedTask ? zoneOf(selectedTask) : null
  const selectedText = selectedTask ? `${selectedTask.title} ${selectedTask.path}`.toLowerCase() : ''
  useEffect(() => {
    if (!selectedZoneKey || selectedId === null) return
    setExpanded(current => current.has(selectedZoneKey)
      ? current
      : new Set(current).add(selectedZoneKey))
    if (selectedZone === 'screened') setShowScreened(true)
    if (selectedZone === 'failed') setShowFailed(true)
    if (selectedZone === 'passed') {
      setShowPassed(true)
      setQuery(q => q.toLowerCase().split(/\s+/).filter(Boolean)
        .every(term => selectedText.includes(term)) ? q : '')
    }
  }, [selectedId, selectedZoneKey, selectedZone, selectedText])
  const toggleExpanded = (key: string) => setExpanded(current => {
    const next = new Set(current)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    return next
  })

  const batch = screener?.batch ?? null
  const done = new Set(batch?.done_ids ?? [])
  const running = batch && batch.status === 'running'
    ? new Set(batch.task_ids.filter(id => !done.has(id)))
    : new Set<number>()

  return (
    <nav className="rail">
      {header}
      <Zone
        title="Needs your eyes"
        count={counts.pending}
        open
        headerExtra={screener && pendingIds.length > 0 ? (
          <input
            type="checkbox"
            aria-label="select all pending tasks"
            checked={allSelected(selection, pendingIds)}
            onChange={e => setPicked(withAll(selection, pendingIds, e.target.checked))}
            onClick={e => e.stopPropagation()}
          />
        ) : undefined}
      >
        <Pages
          zone="pending"
          tasks={zones.pending}
          selectedId={selectedId}
          onSelect={onSelect}
          expanded={expanded}
          onToggleExpanded={toggleExpanded}
          selection={screener ? selection : undefined}
          onToggle={id => setPicked(toggle(selection, id))}
          onTogglePage={(ids, on) => setPicked(withAll(selection, ids, on))}
          running={running} roleTags={roleTags}
          canShare={canShare} onShared={onShared}
        />
      </Zone>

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

      <Zone
        title="Screened by Claude"
        count={counts.screened}
        open={showScreened}
        onToggle={() => setShowScreened(v => !v)}
      >
        <Pages zone="screened" tasks={zones.screened} selectedId={selectedId}
          onSelect={onSelect} expanded={expanded} onToggleExpanded={toggleExpanded} roleTags={roleTags}
          canShare={canShare} onShared={onShared} />
      </Zone>

      <Zone
        title="Awaiting fix"
        count={counts.failed}
        open={showFailed}
        onToggle={() => setShowFailed(v => !v)}
      >
        <Pages zone="failed" tasks={zones.failed} selectedId={selectedId}
          onSelect={onSelect} expanded={expanded} onToggleExpanded={toggleExpanded} roleTags={roleTags}
          canShare={canShare} onShared={onShared} />
      </Zone>

      {/* The one zone that grows without bound, so it is the one that has to
          be searchable — the design calls it a collapsed, searchable archive. */}
      <Zone
        title="Verified"
        count={counts.passed}
        open={showPassed}
        onToggle={() => setShowPassed(v => !v)}
      >
        <input
          className="zone-filter"
          value={query}
          placeholder="Filter by title or path"
          aria-label="filter verified tasks"
          onChange={e => setQuery(e.target.value)}
          onKeyDown={e => { if (e.key === 'Escape') setQuery('') }}
        />
        {query && !found.length ? (
          <p className="zone-empty">No verified task matches “{query}”.</p>
        ) : (
          <Pages zone="passed" tasks={found} selectedId={selectedId}
            onSelect={onSelect} expanded={expanded} onToggleExpanded={toggleExpanded} roleTags={roleTags}
          canShare={canShare} onShared={onShared} />
        )}
      </Zone>
    </nav>
  )
}

function Zone(props: {
  title: string
  count: number
  open: boolean
  onToggle?: () => void
  headerExtra?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="zone">
      <div className="zone-head-row">
        <button className="zone-head" onClick={props.onToggle} disabled={!props.onToggle}>
          <span>{props.title}</span>
          <span className="zone-count">{props.count}</span>
        </button>
        {props.headerExtra}
      </div>
      {props.open && props.children}
    </section>
  )
}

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
  roleTags?: 'all' | 'one'
  canShare?: boolean
  onShared?: () => void
}

function Pages({
  zone, tasks, selectedId, onSelect, expanded, onToggleExpanded,
  selection, onToggle, onTogglePage, running, roleTags, canShare, onShared,
}: PagesProps) {
  if (!tasks.length) return <p className="zone-empty">Nothing here.</p>
  return (
    <ul className="pages">
      {groupByPage(tasks).map(group => {
        const key = `${zone}:${group.key}`
        const open = expanded.has(key)
        const ids = group.tasks.filter(t => t.kind !== 'probe').map(t => t.id)
        return (
          <li key={group.key} className="page">
            <div className="page-row">
              {selection && onTogglePage && ids.length > 0 && (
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
              {canShare && (
                <ShareButton scope={`page ${group.label}`} tasks={group.tasks}
                  onDone={() => onShared?.()} />
              )}
            </div>
            {open && (
              <ul className="checks">
                {group.tasks.map(task => {
                  const inFlight = running?.has(task.id) ?? false
                  return (
                    <li key={task.id} className="task-row">
                      {selection && onToggle && task.kind !== 'probe' && (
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
                          {task.feature && <span className="feature-chip">{task.feature}</span>}
                          {roleTags === 'all' && task.role && (
                            <span className="role-tag">{task.role}</span>
                          )}
                          {roleTags === 'one' && !task.role && (
                            <span className="role-tag role-tag--any">any role</span>
                          )}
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
            )}
          </li>
        )
      })}
    </ul>
  )
}
