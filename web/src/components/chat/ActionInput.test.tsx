import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { CLAUDE, CODEX } from '../../lib/chatApi'
import { ActionInput } from './ActionInput'

const show = (changes: unknown, more: Record<string, unknown> = {}) =>
  render(<ActionInput agent={CODEX} tool="Patch" input={{ changes, ...more }} />).container
const abouts = (container: HTMLElement) => [...container.querySelectorAll('p')].map(line => line.textContent)
const lines = (container: HTMLElement, kind = '') => [...container.querySelectorAll(`.chat-line${kind}`)].map(line => line.textContent)

describe('what Eyeball adds to an input of Codex', () => {
  const said = (tool: string, input: Record<string, unknown>) =>
    [...render(<ActionInput agent={CODEX} tool={tool} input={input} />).container.querySelectorAll('p, li, pre')].map(each => each.textContent)

  it('is in plain lines: a host, more rights, another folder', () => {
    expect(said('Bash', { command: 'curl x', host: 'example.test\u202e', protocol: 'https' }))
      .toEqual(['curl x', 'host: example.test\\u202e', 'protocol: https'])
    expect(said('Bash', { command: 'ls', 'also asks for': { 'may write in': ['/a', '/b\n'], 'may use the network': true } }))
      .toEqual(['ls', 'also asks for:', 'may write in:', '/a', '/b\\n', 'may use the network: yes'])
    expect(said('Bash', { command: 'ls', folder: '/repo/sub' })).toEqual(['Runs in another folder than the chat: /repo/sub', 'ls'])
    expect(said('Permissions', { 'may read in': ['/ (everything on this computer)'], 'may use the network': false, 'depth of the search for patterns': 3 }))
      .toEqual(['may read in:', '/ (everything on this computer)', 'may use the network: no', '{\n  "depth of the search for patterns": 3\n}'])
    expect(said('Patch', { changes: [{ path: '/a', kind: 'add', diff: '' }], environment: 'far' }))
      .toEqual(['/a', 'new file', 'An empty file.', 'environment: far'])
  })

  it('is not taken from what a server\'s tool was given, nor from what Claude gives', () => {
    expect(said('mcp__x__y', { host: 'a' })).toEqual(['{\n  "host": "a"\n}'])
    const { container } = render(<ActionInput agent={CLAUDE} tool="Bash" input={{ command: 'ls', folder: '/repo/sub' }} />)
    expect(container.textContent).toBe('ls{\n  "folder": "/repo/sub"\n}')
  })
})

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
