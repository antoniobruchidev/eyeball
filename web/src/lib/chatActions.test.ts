import { describe, expect, it } from 'vitest'
import { changedLines, patchLines, summary, together } from './chatActions'
import type { ActionItem, ChatItem } from './chatApi'

let count = 0
const action = (tool: string, input: Record<string, unknown> = {}, over: Partial<ActionItem> = {}): ActionItem =>
  ({ id: `a${count++}`, t: 'action', tool, input, result: '', failed: false, done: true, ...over })

describe('summary', () => {
  it('counts what was done, in the order it began', () => {
    expect(summary([
      action('Read', { file_path: 'a' }), action('Read', { file_path: 'b' }), action('Bash'),
      action('Read', { file_path: 'c' }),
    ])).toBe('Read 3 files, ran 1 command')
  })

  it('counts a file once however often it was read or changed', () => {
    expect(summary([
      action('Read', { file_path: 'a' }), action('Read', { file_path: 'a' }),
      action('Edit', { file_path: 'a' }), action('Write', { file_path: 'a' }),
    ])).toBe('Read 1 file, changed 1 file')
  })

  it('counts each file of a patch, once with those changed in another way', () => {
    const patch = action('Patch', { changes: [{ path: 'a', kind: 'update', diff: '' }, { path: 'b', kind: 'add', diff: '' }] })
    expect(summary([patch])).toBe('Changed 2 files')
    expect(summary([patch, patch, action('Edit', { file_path: 'b' })])).toBe('Changed 2 files')
    expect(summary([action('Patch', { changes: 'odd' })])).toBe('Changed 1 file')
  })

  it('does not say of a command that it read a file', () => {
    expect(summary([action('Bash', { command: 'cat a.py' })])).toBe('Ran 1 command')
  })

  it('names a tool it does not know, also one called like a built-in property', () => {
    expect(summary([action('mcp__x__y'), action('mcp__x__y'), action('constructor')]))
      .toBe('Used mcp__x__y 2 times, used constructor')
  })

  it('says in words what failed', () => {
    expect(summary([action('Bash', {}, { failed: true }), action('Bash')])).toBe('Ran 2 commands, 1 failed')
  })

  it('does not say of what was denied that it ran or failed', () => {
    const denied = action('Bash', {}, { failed: true, denied: true })
    expect(summary([denied])).toBe('1 action denied')
    expect(summary([action('Bash', {}, { failed: true }), denied, denied])).toBe('Ran 1 command, 1 failed, 2 actions denied')
  })

  it('does not say that a command ran which may still wait for the owner to allow it', () => {
    const open = action('Bash', {}, { done: false, result: null })
    expect(summary([open])).toBe('1 action not done yet')
    expect(summary([action('Read', { file_path: 'a' }), open, open])).toBe('Read 1 file, 2 actions not done yet')
  })
})

describe('together', () => {
  it('puts actions in a row into one entry', () => {
    const items: ChatItem[] = [
      action('Read'), action('Bash'), { id: 'r', t: 'reply', text: 'x', done: true }, action('Bash'),
    ]
    expect(together(items).map(entry => Array.isArray(entry) ? entry.length : entry.id)).toEqual([2, 'r', 1])
  })
})

describe('changedLines', () => {
  it('sets removed and added lines apart from those that stay', () => {
    expect(changedLines('a\nb\nc', 'a\nB\nB2\nc')).toEqual([
      { sign: ' ', text: 'a' }, { sign: '-', text: 'b' }, { sign: '+', text: 'B' }, { sign: '+', text: 'B2' },
      { sign: ' ', text: 'c' },
    ])
  })

  it('knows an empty side as no line, and a repeated line as one more', () => {
    expect(changedLines('', 'a\n')).toEqual([{ sign: '+', text: 'a' }, { sign: '+', text: '' }])
    expect(changedLines('a', 'a\na')).toEqual([{ sign: ' ', text: 'a' }, { sign: '+', text: 'a' }])
  })
})

describe('the lines of a new or deleted file', () => {
  it('have none for the line end at its end', () => {
    expect(patchLines({ path: 'a', kind: 'add', diff: 'fresh\n' })).toEqual([{ sign: '+', text: 'fresh' }])
    expect(patchLines({ path: 'a', kind: 'delete', diff: 'a\n\n' })).toEqual([{ sign: '-', text: 'a' }, { sign: '-', text: '' }])
    expect(patchLines({ path: 'a', kind: 'add', diff: '\n' })).toEqual([{ sign: '+', text: '' }])
    expect(patchLines({ path: 'a', kind: 'add', diff: '' })).toEqual([])
  })
})
