import { flashContent } from '../lib/flash'
import type { Flash } from '../lib/flash'

/** Pinned to the header rather than to the verdict panel, for the case that
    needs it most: passing the last pending task unmounts the panel, so a
    confirmation living inside it would vanish in the same frame it was
    earned. `pointer-events: none` in the stylesheet keeps it from ever
    swallowing a click meant for what sits underneath. */
export function FlashToast({ flash }: { flash: Flash }) {
  const { mark, text, zone } = flashContent(flash)
  return (
    <div className={`flash flash--${flash.kind}`} role="status" aria-live="polite">
      <span className="flash-mark" aria-hidden="true">{mark}</span>
      <span className="flash-text">{text}</span>
      {zone && <span className="flash-zone">{zone}</span>}
    </div>
  )
}
