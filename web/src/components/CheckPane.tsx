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
  /** False for the tester token, which may not archive. */
  canArchive?: boolean
  showRole?: boolean
}

/** The Queue window's right-hand column: one check, its screening report
 * on top when there is one, and its verdict. Adopting a finding fills the
 * note directly below it, in the same pane. */
export function CheckPane({ task, empty, src, onVerdict, onArchive, noteRef, verdictRef, canArchive, showRole }: Props) {
  if (!task) return <section className="check-pane"><div className="window-empty">{empty}</div></section>
  return (
    <section className="check-pane">
      <ScreeningReport task={task} onAdopt={text => verdictRef.current?.adoptNote(text)} />
      <VerdictPanel ref={verdictRef} task={task} onVerdict={onVerdict}
        onArchive={onArchive} noteRef={noteRef} canArchive={canArchive} showRole={showRole}>
        {!hasPreview(task) && src && <TaskPane src={src} task={task} />}
      </VerdictPanel>
    </section>
  )
}
