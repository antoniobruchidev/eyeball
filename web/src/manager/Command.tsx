import type { ReactNode } from 'react'
import { useCopy } from './useCopy'

/** A command to run in a terminal on the machine. `children`: more buttons. */
export function Command({ command, children }: { command: string; children?: ReactNode }) {
  const { copy, label, refused } = useCopy(command, 'command')
  return (
    <>
      <code className="repo-command">{command}</code>
      <div className="repo-panel-row">
        <button type="button" className="button" onClick={copy}>{label}</button>
        {children}
      </div>
      {refused && <p>{refused}</p>}
    </>
  )
}
