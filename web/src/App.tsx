import { useCallback, useEffect, useState } from 'react'
import { QueueRail } from './components/QueueRail'
import * as api from './lib/api'
import type { Config, Counts, Task } from './types'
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

  const refresh = useCallback(async () => {
    try {
      const body = await api.fetchTasks(ALL_ACTIVE)
      setTasks(body.tasks)
      setCounts(body.counts)
      setError(null)
      setSelectedId(current => {
        if (current != null && body.tasks.some(t => t.id === current)) return current
        return body.tasks.find(t => t.status === 'pending')?.id ?? null
      })
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to load tasks')
    }
  }, [])

  useEffect(() => {
    refresh()
    api.getConfig()
      .then(setConfig)
      .catch(e => setError(e instanceof Error ? e.message : 'failed to load config'))
    return api.subscribe(refresh)
  }, [refresh])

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

      <QueueRail
        tasks={tasks}
        counts={counts}
        selectedId={selectedId}
        onSelect={setSelectedId}
      />

      <main className="stage">
        {/* PreviewPane and VerdictPanel arrive in Task 16 */}
        {selected && <pre>{selected.what_to_check}</pre>}
      </main>
    </div>
  )
}
