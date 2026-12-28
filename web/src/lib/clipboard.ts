/** Clipboard writes that also cover a page opened over plain http, where the
 * browser gives no `navigator.clipboard` at all. */

/** Rejects, never throws, when the browser has no clipboard or refuses. */
export async function writeClipboard(text: string): Promise<void> {
  await navigator.clipboard.writeText(text)
}

/** Copy from inside a click handler; false when the browser allows no way. */
export async function copyOnClick(text: string): Promise<boolean> {
  // First and without waiting: the old way only works during the click.
  if (!navigator.clipboard) return copyFromField(text)
  try {
    await writeClipboard(text)
    return true
  } catch {
    return copyFromField(text)
  }
}

function copyFromField(text: string): boolean {
  const before = document.activeElement
  const area = document.createElement('textarea')
  area.value = text
  area.style.position = 'fixed'
  area.style.opacity = '0'
  document.body.appendChild(area)
  try {
    area.focus()
    area.select()
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    area.remove()
    if (before instanceof HTMLElement) before.focus()
  }
}
