import { useCallback, useEffect, useRef, type ReactNode } from 'react'

interface Props {
  title: string
  onClose: () => void
  /** Something is on its way whose answer must be seen: no closing now. */
  busy?: boolean
  /** Something typed is not saved: only the Close button drops it. */
  unsaved?: boolean
  /** The focus goes to the top of the dialog whenever this changes. */
  step?: unknown
  children: ReactNode
}

const FIELDS = ['button', 'input', 'select', 'textarea'].map(tag => `${tag}:not([disabled])`).join() + ', summary'

/** A dialog that keeps the focus and gives it back to what opened it. */
export function Dialog({ title, onClose, busy = false, unsaved = false, step, children }: Props) {
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    return () => opener?.focus?.()
  }, [])
  useEffect(() => { panel.current?.focus() }, [step])

  const close = useCallback(() => { if (!busy) onClose() }, [busy, onClose])
  const leave = useCallback(() => { if (!unsaved) close() }, [unsaved, close])

  // On the window: the focus is on nothing once a pressed button has gone.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') { leave(); return }
      if (event.key !== 'Tab' || !panel.current) return
      // Tab goes round inside the dialog instead of into the page behind it.
      const items = [...panel.current.querySelectorAll<HTMLElement>(FIELDS)]
        .filter(item => item.tagName === 'SUMMARY' || !item.closest('details:not([open])'))
      const at = items.indexOf(document.activeElement as HTMLElement)
      const inside = panel.current !== document.activeElement && panel.current.contains(document.activeElement)
      if (inside && at !== (event.shiftKey ? 0 : items.length - 1)) return
      event.preventDefault()
      items.at(event.shiftKey ? -1 : 0)?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [leave])

  return (
    <div className="modal-backdrop" onClick={leave}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} tabIndex={-1}
        ref={panel} onClick={event => event.stopPropagation()}>
        <div className="modal-head dialog-head">
          <h2 className="modal-title">{title}</h2>
          <button type="button" className="button" disabled={busy} onClick={close}>Close</button>
        </div>
        {children}
      </div>
    </div>
  )
}
