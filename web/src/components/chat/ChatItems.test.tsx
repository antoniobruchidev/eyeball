import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { copyOnClick } from '../../lib/clipboard'
import { CLAUDE } from '../../lib/chatApi'
import type { ActionItem, ChatItem } from '../../lib/chatApi'
import { ChatItems } from './ChatItems'

vi.mock('../../lib/clipboard', () => ({ copyOnClick: vi.fn().mockResolvedValue(true) }))

const action = (id: string, tool: string, input: Record<string, unknown>, over: Partial<ActionItem> = {}): ActionItem =>
  ({ id, t: 'action', tool, input, result: 'out', failed: false, done: true, ...over })
const reply = (text: string, done = true): ChatItem => ({ id: 'r', t: 'reply', text, done })
const unfold = () => fireEvent.click(screen.getByRole('button', { expanded: false }))

describe('actions', () => {
  it('in a row fold to one line, and open to command, change and result', () => {
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      action('1', 'Read', { file_path: '/a' }), action('2', 'Read', { file_path: '/b' }),
      action('3', 'Read', { file_path: '/c' }),
      action('4', 'Bash', { command: 'npm run build\nnpm test' }, { result: 'built\nin 2 s' }),
    ]} />)
    const line = screen.getByRole('button', { name: 'Read 3 files, ran 1 command' })
    expect(container.textContent).not.toContain('npm run build')
    fireEvent.click(line)
    expect(line.getAttribute('aria-expanded')).toBe('true')
    const texts = [...container.querySelectorAll('pre')].map(pre => pre.textContent)
    expect(texts).toContain('npm run build\nnpm test')
    expect(texts).toContain('built\nin 2 s')
    fireEvent.click(line)
    expect(container.querySelector('pre')).toBeNull()
  })

  it('shows a change with a sign on each removed and added line', () => {
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      action('1', 'Edit', { file_path: '/src/a.ts', old_string: 'x\nold', new_string: 'x\nnew', replace_all: true }),
    ]} />)
    unfold()
    expect(container.textContent).toContain('/src/a.ts')
    expect(container.textContent).toContain('"replace_all": true')
    expect([...container.querySelectorAll('.chat-line')].map(line => line.textContent)).toEqual(['  x', '- old', '+ new'])
  })

  it('shows all else a command was given, and another tool\'s input as text', () => {
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      action('1', 'Bash', { command: 'ls', description: 'List it', run_in_background: true }),
      action('2', 'mcp__x', { deep: { a: 1 } }),
      action('3', 'Edit', { file_path: 7 }),
    ]} />)
    unfold()
    expect(container.textContent).toContain('List it')
    expect(container.textContent).toContain('"run_in_background": true')
    expect(container.textContent).toContain('"a": 1')
    expect(container.textContent).toContain('"file_path": 7')
  })

  it('says "Denied", not "Failed", of what was not allowed', () => {
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      action('1', 'Bash', { command: 'a' }, { failed: true, denied: true, result: 'The owner said no.' }),
      action('2', 'Bash', { command: 'b' }, { failed: true, denied: true, result: null }),
    ]} />)
    unfold()
    expect(screen.getAllByText('Denied')).toHaveLength(2)
    expect(container.textContent).not.toContain('Failed')
    expect(container.textContent).toContain('The owner said no.')
    expect(container.textContent).toContain('Was not run.')
  })

  it('says in words what failed, what runs and what never finished', () => {
    render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      action('1', 'Bash', { command: 'a' }, { failed: true, result: 'boom' }),
      action('2', 'Bash', { command: 'b' }, { done: false, result: null }),
      action('3', 'Bash', { command: 'c' }, { failed: true, result: null }),
      action('4', 'Bash', { command: 'd' }, { result: '' }),
    ]} />)
    expect(screen.getByRole('button', { name: 'Ran 3 commands, 2 failed, 1 action not done yet' })).toBeTruthy()
    unfold()
    expect(screen.getAllByText('Failed')).toHaveLength(2)
    expect(screen.getByText('Still running.')).toBeTruthy()
    expect(screen.getByText('Did not finish.')).toBeTruthy()
    expect(screen.getByText('No output.')).toBeTruthy()
  })

  it('says of a command that goes on after Stop that it does', () => {
    const stopped = action('1', 'Bash', { command: 'a' }, { result: null })
    const props = { agent: CLAUDE, showQuestion: () => null, items: [stopped, action('2', 'Bash', { command: 'b' })] }
    const { rerender } = render(<ChatItems {...props} background={[{ id: '1' }]} />)
    expect(screen.getByRole('button', { name: 'Ran 1 command, 1 action goes on in the background' })).toBeTruthy()
    unfold()
    expect(screen.getByText('Goes on in the background.')).toBeTruthy()
    rerender(<ChatItems {...props} background={[]} />)
    expect(screen.getByRole('button', { name: 'Ran 2 commands' })).toBeTruthy()
    expect(screen.getByText('Did not finish.')).toBeTruthy()
  })

  it('stay open when more join them, before or after', () => {
    const [a, b, c] = ['a', 'b', 'c'].map(id => action(id, 'Bash', { command: `run ${id}` }))
    const { rerender, container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[b]} />)
    unfold()
    rerender(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[a, b, c]} />)
    expect(screen.getByRole('button', { expanded: true }).textContent).toContain('Ran 3 commands')
    expect(container.textContent).toContain('run a')
  })
})

describe('replies', () => {
  it('are formatted, with a Copy for the whole that gives the text as written', () => {
    const text = '**Hi**\n\n| a |\n|---|\n| 1 |\n\n```ts\nx\n```'
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[reply(text)]} />)
    expect(container.querySelector('strong')?.textContent).toBe('Hi')
    expect(container.querySelector('table')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Copy code' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Copy reply' }))
    expect(copyOnClick).toHaveBeenLastCalledWith(text)
  })

  it('have no Copy for what is still being written', () => {
    render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[reply('```\nhalf', false)]} />)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('that will not go on, since the chat has ended, have their Copy', () => {
    render(<ChatItems agent={CLAUDE} over showQuestion={() => null} items={[reply('```\nhalf', false)]} />)
    expect(screen.getByRole('button', { name: 'Copy reply' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Copy code' })).toBeTruthy()
  })

  it('never become HTML, and load nothing', () => {
    const { container } = render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      reply('<img src="https://x/a.png"> ![p](https://x/b.png) <iframe src="https://x"></iframe>'),
      { id: 'u', t: 'user', text: '<img src=x>', from: 'eyeball' },
      { id: 'n', t: 'note', text: '<b>n</b>', offer: null },
      action('1', 'Bash', { command: '<img src=x>' }, { result: '<script>x</script>' }),
    ]} />)
    unfold()
    expect(container.querySelector('img, iframe, script, b, link')).toBeNull()
    expect(container.textContent).toContain('<script>x</script>')
  })
})

describe('other items', () => {
  it('tells the owner\'s words from Eyeball\'s', () => {
    render(<ChatItems agent={CLAUDE} showQuestion={() => null} items={[
      { id: '1', t: 'user', text: 'mine\n  kept', from: 'owner' },
      { id: '2', t: 'user', text: 'The command ended.', from: 'eyeball' },
    ]} />)
    expect(screen.getByText(/mine/).closest('.chat-item')?.textContent).toBe('Youmine\n  kept')
    expect(screen.getByText('The command ended.').closest('.chat-item')?.textContent)
      .toBe('From EyeballThe command ended.')
  })

  it('shows a note, and a question as the caller has it', () => {
    render(<ChatItems agent={CLAUDE} showQuestion={question => <p>{question.title}</p>} items={[
      { id: 'n', t: 'note', text: 'Claude ended.', offer: 'resume' },
      { id: 'q', t: 'question', question: {
        id: 'q', kind: 'permission', tool: 'Bash', title: 'Claude wants to run a command', input: {}, why: null,
        always: null, mode_after: null, state: 'open', answer: null,
      } },
    ]} />)
    expect(screen.getByText('Claude ended.')).toBeTruthy()
    expect(screen.getByText('Claude wants to run a command')).toBeTruthy()
  })
})
