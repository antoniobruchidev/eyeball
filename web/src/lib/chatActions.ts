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
  ['Patch', CHANGED],
  ['Bash', { said: n => `ran ${plural(n, 'command')}` }],
  ['Grep', SEARCHED], ['Glob', SEARCHED],
])

/** "Read 3 files, ran 1 command, 1 failed". An action that is not done may still wait for the owner to allow it: it is
 * not said to have been carried out, nor is one that was denied. `background`: what the chat runs there. */
export function summary(actions: ActionItem[], background: Background = []): string {
  const counts = new Map<Kind | string, Set<unknown>>()
  for (const action of actions.filter(each => each.done && !each.denied && !goesOn(each, background))) {
    const kind = KINDS.get(action.tool) ?? action.tool
    const files = typeof kind === 'object' && kind.files ? filesOf(action) : []
    const seen = counts.get(kind) ?? new Set()
    for (const one of files.length ? files : [action]) seen.add(one)
    counts.set(kind, seen)
  }
  const parts = [...counts].map(([kind, { size }]) => typeof kind === 'object'
    ? kind.said(size)
    : `used ${kind}${size === 1 ? '' : ` ${size} times`}`)
  const failed = actions.filter(action => action.failed && !action.denied).length
  const denied = actions.filter(action => action.denied).length
  const open = actions.filter(action => !action.done).length
  if (failed) parts.push(`${failed} failed`)
  if (denied) parts.push(`${plural(denied, 'action')} denied`)
  const going = actions.filter(action => goesOn(action, background)).length
  if (going) parts.push(`${plural(going, 'action')} ${going === 1 ? 'goes' : 'go'} on in the background`)
  if (open) parts.push(`${plural(open, 'action')} not done yet`)
  const text = parts.join(', ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export type Background = { id: string }[]

/** Whether it outlived its turn, as a command of Codex's does after Stop. Background work of Claude's has other ids. */
export function goesOn(action: ActionItem, background: Background): boolean {
  return action.done && action.result === null && background.some(each => each.id === action.id)
}

function filesOf({ tool, input }: ActionItem): unknown[] {
  if (tool === 'Patch') return patchOf(input)?.map(change => change.path) ?? []
  const file = input.file_path ?? input.notebook_path
  return file === undefined ? [] : [file]
}

/** What Codex does to one file. `diff` is the text of a file that is new or deleted, and a unified diff of any other. */
export interface FileChange { path: string; kind: string; moved_to?: string; diff: string }

/** The changes of a Patch; null for an input of another shape. */
export function patchOf(input: Record<string, unknown>): FileChange[] | null {
  const { changes } = input
  return Array.isArray(changes) && changes.length > 0 && changes.every(isChange) ? changes : null
}

function isChange(value: unknown): value is FileChange {
  const change = (value ?? {}) as Record<string, unknown>
  return ['path', 'kind', 'diff'].every(name => typeof change[name] === 'string')
    && (change.moved_to === undefined || typeof change.moved_to === 'string')
}

/** All lines of a file's change. */
export function patchLines({ kind, diff }: FileChange): ChangedLine[] {
  const lines = diff === '' ? [] : diff.replace(/\n$/, '').split('\n')
  if (kind === 'add' || kind === 'delete') return lines.map(text => ({ sign: kind === 'add' ? '+' : '-', text }))
  return lines.map(line => {
    const sign = line.charAt(0)
    return sign === ' ' || sign === '-' || sign === '+' ? { sign, text: line.slice(1) } : { sign: '', text: line }
  })
}

/** `sign` is empty for a line that is of the diff and not of the file. */
export interface ChangedLine { sign: ' ' | '-' | '+' | ''; text: string }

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
