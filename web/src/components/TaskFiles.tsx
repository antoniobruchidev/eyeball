import { useEffect, useState } from 'react'
import { fetchTaskFiles } from '../lib/api'
import type { TaskFiles as TaskFilesData } from '../types'
import { FileDot } from './FileDot'

interface Props {
  taskId: number
  onOpen: (path: string, checkout: string) => void
}

/** The files behind a check: the ones its task declared, and the ones its
 * commit changed without declaring. Owner only; the server refuses testers. */
export function TaskFiles({ taskId, onOpen }: Props) {
  const [data, setData] = useState<TaskFilesData | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let cancelled = false
    setData(null)
    setFailed(false)
    fetchTaskFiles(taskId).then(
      d => { if (!cancelled) setData(d) },
      () => { if (!cancelled) setFailed(true) },
    )
    return () => { cancelled = true }
  }, [taskId])

  if (failed) return <p className="tf-note">Could not load this check's files.</p>
  if (!data || data.files.length === 0) return null

  return (
    <div className="task-files">
      <p className="task-meta-label">files</p>
      <ul>
        {data.files.map(f => {
          const inner = (
            <>
              <FileDot category={f.category} test={f.test} />
              <span className="tf-path">{f.path}</span>
              {!f.declared && <span className="tf-chip">in the commit, not declared</span>}
              {!f.openable && f.reason && <span className="tf-reason">{f.reason}</span>}
            </>
          )
          return (
            <li key={f.path}>
              {f.openable
                ? <button className="tf-row" onClick={() => onOpen(f.path, data.checkout)}>{inner}</button>
                : <div className="tf-row tf-row--off">{inner}</div>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
