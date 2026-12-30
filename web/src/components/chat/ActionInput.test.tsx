import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ActionInput } from './ActionInput'

const show = (changes: unknown, more: Record<string, unknown> = {}) =>
  render(<ActionInput tool="Patch" input={{ changes, ...more }} />).container
const abouts = (container: HTMLElement) => [...container.querySelectorAll('p')].map(line => line.textContent)
const lines = (container: HTMLElement, kind = '') => [...container.querySelectorAll(`.chat-line${kind}`)].map(line => line.textContent)

describe('a Patch', () => {
  it('shows each file, what becomes of it, and the lines', () => {
    const container = show([
      { path: '/repo/a.py', kind: 'update', diff: '@@ -1,2 +1,2 @@\n import os\n-print("hi")\n+print("hello")\n' },
      { path: '/repo/b.py', kind: 'add', diff: '+x\ny' },
      { path: '/repo/c.py', kind: 'delete', diff: 'old' },
      { path: '/repo/d.py', kind: 'update', moved_to: '/repo/e\u202e.py', diff: '' },
    ])
    expect(abouts(container)).toEqual([
      '/repo/a.py', '/repo/b.py', 'new file', '/repo/c.py', 'deleted',
      '/repo/d.py', 'moved to /repo/e\\u202e.py', 'No line is changed.',
    ])
    expect(lines(container)).toEqual([
      '@@ -1,2 +1,2 @@', '  import os', '- print("hi")', '+ print("hello")', '+ +x', '+ y', '- old',
    ])
    expect(lines(container, '.is-removed')).toEqual(['- print("hi")', '- old'])
    expect(lines(container, '.is-added')).toEqual(['+ print("hello")', '+ +x', '+ y'])
  })

  it('shows every line of a long change, whole, and says how many there are', () => {
    const long = 'x'.repeat(5000)
    const container = show([{ path: '/a', kind: 'update', diff: `@@ -0,0 +1,2000 @@\n${`+${long}\n`.repeat(2000)}` }])
    expect(lines(container)).toHaveLength(2001)
    expect(lines(container).at(-1)).toBe(`+ ${long}`)
    expect(abouts(container)).toContain('2001 lines')
  })

  it('takes a removed line that begins with dashes, and a note of the diff, for what they are', () => {
    const container = show([{ path: '/a', kind: 'update', diff: '@@ -1 +1 @@\n--- a\n+++ b\n\\ No newline at end of file\n' }])
    expect(lines(container)).toEqual(['@@ -1 +1 @@', '- -- a', '+ ++ b', '\\ No newline at end of file'])
  })

  it('names an empty file and a kind it does not know', () => {
    expect(abouts(show([{ path: '/a', kind: 'add', diff: '' }]))).toEqual(['/a', 'new file', 'An empty file.'])
    expect(abouts(show([{ path: '/a', kind: 'link', diff: 'x' }]))).toEqual(['/a', 'link'])
  })

  it('shows all else that came with it', () => {
    const change = { path: '/a', kind: 'update', diff: '+x' }
    const text = show([{ ...change, odd: 1 }], { more: 2 }).textContent
    expect(text).toContain('"odd": 1')
    expect(text).toContain('"more": 2')
  })

  it('of another shape is shown as text', () => {
    for (const changes of [[], 'x', [{ path: '/a', kind: 'update' }], [{ path: '/a', kind: 'update', diff: 'x', moved_to: 7 }], [null]]) {
      expect(show(changes).querySelector('pre')!.textContent).toBe(JSON.stringify({ changes }, null, 2))
    }
  })
})
