import type { ActionItem, ChatItem } from './chatApi'

/** The items, with actions in a row as one entry. */
export function together(items: ChatItem[]): (Exclude<ChatItem, ActionItem> | ActionItem[])[] {
  const entries: (Exclude<ChatItem, ActionItem> | ActionItem[])[] = []
  for (const item of items) {
    const last = entries.at(-1)
    if (item.t !== 'action') entries.push(item)
    else if (Array.isArray(last)) last.push(item)
    else entries.push([item])
  }
  return entries
}

type Kind = { said: (n: number) => string; files?: true }
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`
const READ: Kind = { said: n => `read ${plural(n, 'file')}`, files: true }
const CHANGED: Kind = { said: n => `changed ${plural(n, 'file')}`, files: true }
const SEARCHED: Kind = { said: n => `searched ${plural(n, 'time')}` }
const KINDS = new Map<string, Kind>([
  ['Read', READ],
  ['Edit', CHANGED], ['MultiEdit', CHANGED], ['Write', CHANGED], ['NotebookEdit', CHANGED],
  ['Bash', { said: n => `ran ${plural(n, 'command')}` }],
  ['Grep', SEARCHED], ['Glob', SEARCHED],
])

/** "Read 3 files, ran 1 command, 1 failed". An action that is not done may still wait for the owner to allow it: it is
 * not said to have been carried out, nor is one that was denied. */
export function summary(actions: ActionItem[]): string {
  const counts = new Map<Kind | string, Set<unknown>>()
  for (const action of actions.filter(each => each.done && !each.denied)) {
    const kind = KINDS.get(action.tool) ?? action.tool
    const file = action.input.file_path ?? action.input.notebook_path
    const one = typeof kind === 'object' && kind.files && file !== undefined ? file : action
    counts.set(kind, (counts.get(kind) ?? new Set()).add(one))
  }
  const parts = [...counts].map(([kind, { size }]) => typeof kind === 'object'
    ? kind.said(size)
    : `used ${kind}${size === 1 ? '' : ` ${size} times`}`)
  const failed = actions.filter(action => action.failed && !action.denied).length
  const denied = actions.filter(action => action.denied).length
  const open = actions.filter(action => !action.done).length
  if (failed) parts.push(`${failed} failed`)
  if (denied) parts.push(`${plural(denied, 'action')} denied`)
  if (open) parts.push(`${plural(open, 'action')} not done yet`)
  const text = parts.join(', ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export interface ChangedLine { sign: ' ' | '-' | '+'; text: string }

/** A change as lines: those both have at the start and the end stay, all
 * between them is removed and added. */
export function changedLines(before: string, after: string): ChangedLine[] {
  const old = before === '' ? [] : before.split('\n')
  const now = after === '' ? [] : after.split('\n')
  const least = Math.min(old.length, now.length)
  let start = 0
  while (start < least && old[start] === now[start]) start += 1
  let end = 0
  while (end < least - start && old[old.length - 1 - end] === now[now.length - 1 - end]) end += 1
  const lines = (sign: ChangedLine['sign'], texts: string[]) => texts.map(text => ({ sign, text }))
  return [
    ...lines(' ', old.slice(0, start)),
    ...lines('-', old.slice(start, old.length - end)),
    ...lines('+', now.slice(start, now.length - end)),
    ...lines(' ', old.slice(old.length - end)),
  ]
}
