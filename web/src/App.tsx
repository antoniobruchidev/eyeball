import { useCallback, useEffect, useRef, useState } from 'react'
import { PreviewPane } from './components/PreviewPane'
import { QueueRail } from './components/QueueRail'
import { ServicesStrip } from './components/ServicesStrip'
import { TaskPane } from './components/TaskPane'
import { VerdictPanel } from './components/VerdictPanel'
import * as api from './lib/api'
import { frameSrc, hasPreview, latestVersion, nextSelection } from './lib/queue'
import type { Config, Counts, Service, Task } from './types'
import './styles.css'

const ALL_ACTIVE = 'pending,failed,passed'

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([])
  const [counts, setCounts] = useState<Counts>({
    pending: 0, passed: 0, failed: 0, archived: 0,
  })
  const [config, setConfig] = useState<Config | null>(null)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [services, setServices] = useState<Service[]>([])
  const [servicesError, setServicesError] = useState<string | null>(null)

  const refreshServices = useCallback(async () => {
    try {
      const body = await api.fetchServices()
      setServices(body.services)
      setServicesError(body.error)
    } catch {
      // A dashboard that cannot reach its own API has a louder problem,
      // already shown by the task refresh. Do not stack a second banner.
      setServicesError(null)
    }
  }, [])

  // A version choice belongs to the task it was made on.
  useEffect(() => { setSelectedVersion(null) }, [selectedId])

  // Set just before the refresh that follows a verdict or an archive: that
  // task is done with, so the queue should move on to the next pending one.
  // Any other refresh (the SSE tick, an agent filing a task) must leave the
  // selection exactly where it is — including on a passed task the human
  // deliberately opened from the Verified zone. Deciding by status alone
  // cannot tell those two apart, because a passed task is still in the list.
  const advancing = useRef(false)

  const refresh = useCallback(async () => {
    try {
      const body = await api.fetchTasks(ALL_ACTIVE)
      setTasks(body.tasks)
      setCounts(body.counts)
      setError(null)
      // Read and clear the flag out here, never inside the updater. React
      // may invoke a state updater more than once for a single update —
      // StrictMode does it deliberately — so an updater that cleared the ref
      // itself would clear it on the first pass and fall straight through on
      // the second, silently restoring the bug with every test still green.
      const advance = advancing.current
      advancing.current = false
      setSelectedId(current => nextSelection(body.tasks, current, advance))
    } catch (e) {
      // The refresh never reached the updater, so the pending advance would
      // otherwise sit armed and fire on the next unrelated SSE tick, moving
      // the selection off whatever the human is reading.
      advancing.current = false
      setError(e instanceof Error ? e.message : 'failed to load tasks')
    }
  }, [])

  useEffect(() => {
    refresh()
    refreshServices()
    api.getConfig()
      .then(setConfig)
      .catch(e => setError(e instanceof Error ? e.message : 'failed to load config'))
    return api.subscribe({ tasks: refresh, services: refreshServices })
  }, [refresh, refreshServices])

  const selected = tasks.find(t => t.id === selectedId) ?? null

  const saveBaseUrl = useCallback(async () => {
    if (!config) return
    try {
      await api.putConfig({ base_url: config.base_url })
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to save base URL')
    }
  }, [config])

  const noteRef = useRef<HTMLTextAreaElement>(null)

  const pending = tasks.filter(t => t.status === 'pending')

  // The version on screen — the same value the frame is showing — so a
  // verdict pins what the human actually looked at rather than whatever
  // happens to be newest by the time the request lands.
  const displayedVersion = selected
    ? selectedVersion ?? latestVersion(selected)
    : null

  const handleVerdict = useCallback(
    async (verdict: 'pass' | 'fail', note?: string) => {
      if (selectedId === null) return
      await api.setVerdict(selectedId, verdict, note, displayedVersion)
      advancing.current = true
      await refresh()
    },
    [selectedId, displayedVersion, refresh],
  )

  const handleArchive = useCallback(
    async (reason: string) => {
      if (selectedId === null) return
      await api.archive(selectedId, reason)
      advancing.current = true
      await refresh()
    },
    [selectedId, refresh],
  )

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement
      if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') return

      const order = tasks.map(t => t.id)
      const index = selectedId === null ? -1 : order.indexOf(selectedId)

      if (event.key === 'j' && index < order.length - 1) {
        setSelectedId(order[index + 1])
      } else if (event.key === 'k' && index > 0) {
        setSelectedId(order[index - 1])
      } else if (event.key === 'p') {
        handleVerdict('pass').catch(e => {
          setError(e instanceof Error ? e.message : 'could not record verdict')
        })
      } else if (event.key === 'f') {
        event.preventDefault()
        noteRef.current?.focus()
      } else if (event.key === 'o' && selected && config) {
        // Same URL the frame and Open ↗ use, including the selected
        // version. Rebuilding base_url + path here opened
        // "/(hosted preview)" — the literal label a hosted-preview task
        // carries as its path — which is a 404 on the dev server.
        window.open(
          frameSrc(selected, config, window.location.hostname, selectedVersion),
          '_blank',
        )
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tasks, selectedId, selected, selectedVersion, config, handleVerdict])

  return (
    <div className="app">
      <header className="header">
        <h1>Eyeball</h1>
        {config && (
          <input
            className="base-url"
            value={config.base_url}
            onChange={e => setConfig({ ...config, base_url: e.target.value })}
            onBlur={saveBaseUrl}
            aria-label="dev server base URL"
          />
        )}
        {error && <span className="error">{error}</span>}
      </header>

      <ServicesStrip
        services={services}
        error={servicesError}
        onChanged={refreshServices}
      />

      <QueueRail
        tasks={tasks}
        counts={counts}
        selectedId={selectedId}
        onSelect={setSelectedId}
      />

      <main className="stage">
        {selected && config ? (
          <>
            {hasPreview(selected) ? (
              <PreviewPane
                src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
                task={selected}
                selectedVersion={displayedVersion}
                onSelectVersion={setSelectedVersion}
              />
            ) : (
              <TaskPane
                src={frameSrc(selected, config, window.location.hostname, selectedVersion)}
                task={selected}
              />
            )}
            <VerdictPanel
              task={selected}
              onVerdict={handleVerdict}
              onArchive={handleArchive}
              noteRef={noteRef}
            />
          </>
        ) : (
          <div className="stage-empty">
            <p>
              Nothing to eyeball.{' '}
              {pending.length === 0 && counts.failed > 0
                ? `${counts.failed} awaiting a fix from the agent.`
                : 'Queue is clear.'}
            </p>
          </div>
        )}
      </main>
    </div>
  )
}
