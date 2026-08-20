import type { Task } from '../types'

interface Props {
  src: string
  task: Task
}

/**
 * A dev-server task, with nothing framed.
 *
 * The iframe that used to live here rendered blank, and no version of it
 * could report why: browsers fire `load` on an iframe for error documents
 * too, so an X-Frame-Options refusal, a 404 and a dead dev server were
 * indistinguishable from a successful load. Everything that grew around
 * that — a 3.5-second timer, a "still blank?" hint, an unconditional
 * escape hatch — was scaffolding for a rectangle that mostly showed
 * nothing. Opening the real page in a real tab is what the human did
 * anyway.
 *
 * Title and "what to check" are deliberately absent: VerdictPanel renders
 * them immediately below this, and saying them twice on one screen reads
 * as two different instructions.
 */
export function TaskPane({ src, task }: Props) {
  const commit = task.commit_sha ? task.commit_sha.slice(0, 8) : null

  return (
    <div className="task-pane">
      <a className="button task-open" href={src} target="_blank" rel="noreferrer">
        Open {task.path} ↗
      </a>
      <code className="task-url">{src}</code>

      {task.files.length > 0 && (
        <div className="task-meta">
          <p className="task-meta-label">files</p>
          <ul>
            {task.files.map(file => (
              <li key={file}><code>{file}</code></li>
            ))}
          </ul>
        </div>
      )}

      {task.screener_instructions && (
        /* The agent's briefing for the screener — secondary for the human,
           so it starts collapsed, but visible enough to audit what the
           screener will be told. */
        <details className="task-briefing">
          <summary>screener briefing</summary>
          <pre>{task.screener_instructions}</pre>
        </details>
      )}

      {(task.branch || commit) && (
        <p className="task-origin">
          filed on {task.branch ?? 'an unknown branch'}
          {commit ? ` @ ${commit}` : ''}
        </p>
      )}
    </div>
  )
}
