import { useEffect, useRef, useState } from 'react'

/** Whether the form has been saved, and whether `shown`, what the list says
 * about it, is still from before that. Every answer is a new object. */
export function useSaved(shown: unknown) {
  const latest = useRef(shown)
  useEffect(() => { latest.current = shown })
  const [saved, setSaved] = useState<{ shown: unknown } | null>(null)
  return {
    done: saved !== null,
    stale: saved !== null && saved.shown === shown,
    mark: () => setSaved({ shown: latest.current }),
    clear: () => setSaved(null),
  }
}
