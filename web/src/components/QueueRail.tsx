import { useState } from 'react'
import type { ReactNode } from 'react'
import { groupByFeature, hasPreview, partition, search } from '../lib/queue'
import type { Counts, Task } from '../types'

interface Props {
  tasks: Task[]
  counts: Counts
  selectedId: number | null
  onSelect: (id: number) => void
}

export function QueueRail({ tasks, counts, selectedId, onSelect }: Props) {
  const zones = partition(tasks)
  const [showFailed, setShowFailed] = useState(false)
  const [showPassed, setShowPassed] = useState(false)
  const [query, setQuery] = useState('')
  const found = search(zones.passed, query)

  return (
    <nav className="rail">
      <Zone title="Needs your eyes" count={counts.pending} open>
        <Groups tasks={zones.pending} selectedId={selectedId} onSelect={onSelect} />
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
  children: ReactNode
}) {
  return (
    <section className="zone">
      <button className="zone-head" onClick={props.onToggle} disabled={!props.onToggle}>
        <span>{props.title}</span>
        <span className="zone-count">{props.count}</span>
      </button>
      {props.open && props.children}
    </section>
  )
}

function Groups({ tasks, selectedId, onSelect }: Omit<Props, 'counts'>) {
  if (!tasks.length) return <p className="zone-empty">Nothing here.</p>
  return (
    <>
      {groupByFeature(tasks).map(group => (
        <div key={group.feature ?? '__none__'} className="group">
          {group.feature && <h3 className="group-head">{group.feature}</h3>}
          <ul>
            {group.tasks.map(task => (
              <li key={task.id}>
                <button
                  className={
                    'task' +
                    (task.id === selectedId ? ' task--selected' : '') +
                    (task.status === 'failed' ? ' task--failed' : '')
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
                </button>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </>
  )
}
