import type { PanelId } from '../lib/windows'

export interface DockItem {
  id: PanelId
  title: string
  badge?: number
  /** Something in it waits for an answer. */
  waiting?: boolean
  disabled?: boolean
  /** Shown as the tooltip, and the only explanation a disabled chip gets. */
  hint?: string
}

interface Props {
  items: DockItem[]
  open: PanelId[]
  /** Opens a docked panel, or brings an open one to the front. Collapsing
   * is the window's own button, so a chip click never hides anything. */
  onActivate: (id: PanelId) => void
}

export function Dock({ items, open, onActivate }: Props) {
  return (
    <nav className="dock" aria-label="Panels">
      {items.map(item => {
        const isOpen = open.includes(item.id)
        return (
          <button
            key={item.id}
            className={'dock-chip' + (isOpen ? ' dock-chip--open' : '')}
            aria-pressed={isOpen}
            disabled={item.disabled}
            title={item.hint}
            onClick={() => onActivate(item.id)}
          >
            {item.title}
            {item.badge ? <span className="dock-badge">{item.badge}</span> : null}
            {item.waiting && <span className="chat-dot" role="img" aria-label="waits for your answer" />}
          </button>
        )
      })}
    </nav>
  )
}
