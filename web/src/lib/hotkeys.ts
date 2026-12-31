/** Whether a keystroke belongs to whatever the human is typing into.
 *
 * The dashboard's j/k/p/f/o shortcuts are single letters, so anywhere text
 * is being entered has to opt out of them. The terminal panel is checked
 * by container rather than by tag: xterm's input surface happens to be a
 * textarea today, and a shortcut stealing a keystroke from a live shell is
 * not a bug worth inheriting from an implementation detail. The panel's
 * session tabs count too: a `p` typed after clicking one must reach nobody
 * rather than pass the selected task. */
export const TERMINAL_CLASS = 'terminal-panel'
/** The window of an agent's chats, whose tabs and buttons count for the same reason. */
export const CHAT_CLASS = 'chat-panel'

export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') return true
  return target.closest(`.${TERMINAL_CLASS}, .${CHAT_CLASS}`) !== null
}
