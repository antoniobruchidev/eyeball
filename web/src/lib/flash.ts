/** The confirmation the dashboard shows after a task leaves the queue.
 *
 * A verdict is silent by design elsewhere: the task disappears from "Needs
 * your eyes" and the selection jumps to the next one, which from the human's
 * side is indistinguishable from a misclick that selected something else.
 * So say what happened, and say where the task went — the zone name is the
 * part that turns "something moved" into "I know where to find it again".
 */
export type FlashKind = 'pass' | 'fail' | 'archive' | 'info'

export interface Flash {
  /** Distinguishes two identical messages in a row, so passing three tasks
      called the same thing replays the animation instead of sitting still. */
  id: number
  kind: FlashKind
  title: string
}

export interface FlashContent {
  /** Never colour alone: the mark carries the verdict for anyone who cannot
      separate the green from the red. */
  mark: string
  text: string
  zone: string | null
}

export function flashContent({ kind, title }: Pick<Flash, 'kind' | 'title'>): FlashContent {
  if (kind === 'pass') return { mark: '✓', text: `Passed · ${title}`, zone: 'Verified' }
  if (kind === 'fail') return { mark: '✕', text: `Failed · ${title}`, zone: 'Awaiting fix' }
  if (kind === 'info') return { mark: '•', text: title, zone: null }
  return { mark: '⊘', text: `Archived · ${title}`, zone: null }
}
