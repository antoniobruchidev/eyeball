import { useEffect, useRef, useState } from 'react'
import { copyOnClick } from '../lib/clipboard'

/** Copies `text` exactly, also over plain http (see lib/clipboard.ts). Not
 * there for an empty text: the way for plain http says it copied that. */
export function CopyButton({ text, what }: { text: string; what: 'code' | 'reply' }) {
  const [result, setResult] = useState<'copied' | 'refused' | null>(null)
  const timer = useRef<number | undefined>(undefined)
  const mounted = useRef(false)

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      window.clearTimeout(timer.current)
    }
  }, [])

  async function copy() {
    const done = await copyOnClick(text)
    if (!mounted.current) return
    window.clearTimeout(timer.current)
    setResult(done ? 'copied' : 'refused')
    if (done) timer.current = window.setTimeout(() => setResult(null), 2000)
  }

  if (text === '') return null
  const copied = result === 'copied'
  return (
    <>
      {/* Always there: a screen reader only announces a change to a region it already knows. */}
      <span role="status" className={result === 'refused' ? 'copy-note' : 'sr-only'}>
        {copied ? 'Copied' : result === 'refused' ? 'Select the text and copy it.' : ''}
      </span>
      <button type="button" className="copy-button" aria-label={copied ? 'Copied' : `Copy ${what}`} onClick={copy}>
        {copied ? 'Copied' : 'Copy'}
      </button>
    </>
  )
}
