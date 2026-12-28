/** OSC 52 clipboard writes from programs in the terminal.
 *
 * Claude Code's fullscreen mode takes the mouse, does its own selection and
 * copies it with OSC 52 (`ESC ] 52 ; <target> ; <base64> BEL`). xterm.js
 * ignores that sequence unless someone handles it, so copying did nothing.
 *
 * Write only: a read request (`?`) is never answered, so nothing running in
 * the terminal can read the viewer's clipboard. */
import type { Terminal } from '@xterm/xterm'
import { writeClipboard } from './clipboard'

const MAX_BASE64 = 1024 * 1024

/** The text an OSC 52 payload asks to copy, or null when there is nothing to copy. */
export function osc52Text(data: string): string | null {
  const sep = data.indexOf(';')
  if (sep < 0) return null
  const payload = data.slice(sep + 1)
  if (payload === '' || payload === '?' || payload.length > MAX_BASE64) return null
  try {
    const bin = atob(payload)
    const bytes = Uint8Array.from(bin, c => c.charCodeAt(0))
    const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    return text === '' ? null : text
  } catch {
    return null
  }
}

/** Copy what a program sends with OSC 52 to the browser clipboard. That needs
 * https and, in some browsers, a click at that very moment, so a refusal is
 * normal: `onRefused` gets the text, to offer it behind a button. */
export function attachOsc52Copy(
  term: Terminal,
  writeText: (text: string) => Promise<void> = writeClipboard,
  onRefused: (text: string) => void = () => {},
): void {
  term.parser.registerOscHandler(52, data => {
    const text = osc52Text(data)
    if (text !== null) writeText(text).catch(() => onRefused(text))
    return true
  })
}
