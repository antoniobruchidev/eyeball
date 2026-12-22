import { useState } from 'react'

/** A Copy button's click, label, and what to say where copying is refused. */
export function useCopy(text: string, what: 'command' | 'link') {
  const [copied, setCopied] = useState<'yes' | 'refused' | null>(null)

  async function write() {
    try {
      // Missing on a page opened over plain http from another device.
      await navigator.clipboard.writeText(text)
      setCopied('yes')
    } catch {
      setCopied('refused')
    }
  }

  return {
    copy: () => void write(),
    label: copied === 'yes' ? 'Copied' : 'Copy',
    refused: copied === 'refused' ? `This browser does not allow it here. Select the ${what} and copy it.` : null,
  }
}
