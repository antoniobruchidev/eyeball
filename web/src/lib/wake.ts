/** Telling that the computer slept. A browser says nothing about it, but the
 * clocks do: the time of day went on, and the page's timers did not. */

const TICK_MS = 1000
/** The time of day ahead of the page's own clock, which stands still in a sleep in most browsers. */
const APART_MS = 5_000
/** Where that clock goes on too: a page on screen that did not get its turn for so long. */
const SILENT_MS = 10_000
/** A hidden page gets its turn once a minute in some browsers. */
const SILENT_HIDDEN_MS = 90_000

/** `act` once after each sleep, before the page takes a key or a click. Returns the uninstall function. */
export function onWake(act: () => void): () => void {
  let day = Date.now()
  let own = performance.now()
  let hidden = document.hidden
  const look = (event?: Event) => {
    const gone = Date.now() - day
    const apart = gone - (performance.now() - own)
    const slept = apart > APART_MS || gone > (hidden || document.hidden ? SILENT_HIDDEN_MS : SILENT_MS)
    day = Date.now()
    own = performance.now()
    hidden = document.hidden
    if (!slept) return
    if (event?.type === 'keydown' || event?.type === 'pointerdown') {
      event.preventDefault()
      event.stopImmediatePropagation()
    }
    act()
  }
  const timer = setInterval(() => look(), TICK_MS)
  const events = ['keydown', 'pointerdown', 'focus', 'pageshow'] as const
  for (const name of events) window.addEventListener(name, look, true)
  document.addEventListener('visibilitychange', look)
  return () => {
    clearInterval(timer)
    for (const name of events) window.removeEventListener(name, look, true)
    document.removeEventListener('visibilitychange', look)
  }
}
