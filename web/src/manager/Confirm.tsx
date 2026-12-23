import { useEffect, useRef, type ReactNode } from 'react'
import { useSettled } from '../lib/useSettled'

/** A question to answer before something ends or is changed. The focus goes to the
 * question, never to its answer. */
export function Confirm({ title, yes, yesLabel, disabled, harmless, onYes, onNo, children }: {
  title: string
  yes: string
  /** The name of the button, where `yes` alone does not say enough. */
  yesLabel?: string
  /** While the question is not complete. */
  disabled?: boolean
  /** Nothing ends or goes away with a yes, so it does not look like it. */
  harmless?: boolean
  onYes: () => void
  onNo: () => void
  children: ReactNode
}) {
  const panel = useRef<HTMLDivElement>(null)
  const settled = useSettled()
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [])
  return (
    <div className="repo-panel" role="group" aria-label={title} tabIndex={-1} ref={panel}>
      {children}
      <div className="repo-panel-row">
        <button type="button" className={harmless ? 'button' : 'button button--fail'} disabled={disabled}
          onClick={() => { if (settled()) onYes() }}
          // Enter held down is a click for every repeat.
          onKeyDown={event => { if (event.repeat) event.preventDefault() }}
          aria-label={yesLabel}>
          {yes}
        </button>
        <button type="button" className="button" onClick={onNo}>Cancel</button>
      </div>
    </div>
  )
}
