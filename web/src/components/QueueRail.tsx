import { useState } from 'react'
import type { ReactNode } from 'react'
import { groupByFeature, hasPreview, partition, search } from '../lib/queue'
import { allSelected, prune, toggle, withAll } from '../lib/selection'
import type { BridgeEntry, Counts, RateLimitInfo, ScreenerInfo, Task } from '../types'

interface Props {
  tasks: Task[]
  counts: Counts
  selectedId: number | null
  onSelect: (id: number) => void
  screener: ScreenerInfo | null
  onScreen: (ids: number[]) => Promise<void> | void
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

export function QueueRail({
  tasks, counts, selectedId, onSelect, screener, onScreen,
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
  const pendingIds = zones.pending.map(t => t.id)
  const selection = prune(picked, pendingIds)

  const batch = screener?.batch ?? null
  const done = new Set(batch?.done_ids ?? [])
  const running = batch && batch.status === 'running'
    ? new Set(batch.task_ids.filter(id => !done.has(id)))
    : new Set<number>()

  return (
    <nav className="rail">
      <Zone
        title="Needs your eyes"
        count={counts.pending}
        open
        headerExtra={
          <input
            type="checkbox"
            aria-label="select all pending tasks"
            checked={allSelected(selection, pendingIds)}
            onChange={e => setPicked(withAll(selection, pendingIds, e.target.checked))}
            onClick={e => e.stopPropagation()}
          />
        }
      >
        <Groups
          tasks={zones.pending}
          selectedId={selectedId}
          onSelect={onSelect}
          selection={selection}
          onToggle={id => setPicked(toggle(selection, id))}
          running={running}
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
        <Groups tasks={zones.screened} selectedId={selectedId} onSelect={onSelect} />
      </Zone>

      <Zone
        title="Awaiting fix"
        count={counts.failed}
        open={showFailed}
        onToggle={() => setShowFailed(v => !v)}
      >
        <Groups tasks={zones.failed} selectedId={selectedId} onSelect={onSelect} />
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
          <Groups tasks={found} selectedId={selectedId} onSelect={onSelect} />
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

interface GroupsProps {
  tasks: Task[]
  selectedId: number | null
  onSelect: (id: number) => void
  /** Present only for the pending zone: the other zones show no checkboxes. */
  selection?: Set<number>
  onToggle?: (id: number) => void
  running?: Set<number>
}

function Groups({ tasks, selectedId, onSelect, selection, onToggle, running }: GroupsProps) {
  if (!tasks.length) return <p className="zone-empty">Nothing here.</p>
  return (
    <>
      {groupByFeature(tasks).map(group => (
        <div key={group.feature ?? '__none__'} className="group">
          {group.feature && <h3 className="group-head">{group.feature}</h3>}
          <ul>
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
                    {hasPreview(task) ? (
                      /* A preview has no route, and the placeholder its `path`
                         carries used to render in the slot meant for one — so it
                         read as a broken path rather than as a different kind of
                         item. The chip says what it is instead. */
                      <span className="task-titleline">
                        <span className="task-title">{task.title}</span>
                        <span className="task-badge">preview</span>
                      </span>
                    ) : (
                      <>
                        <span className="task-title">{task.title}</span>
                        <code className="task-path">{task.path}</code>
                      </>
                    )}
                    {inFlight && <span className="task-badge">⏳</span>}
                  </button>
                </li>
              )
            })}
          </ul>
        </div>
      ))}
    </>
  )
}
