import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatState } from '../../lib/chatApi'
import { ChatBar } from './ChatBar'

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), changeSettings: vi.fn(), stopTask: vi.fn(),
}))
const change = vi.mocked(api.changeSettings)
const stopTask = vi.mocked(api.stopTask)

const MODES = [
  { value: 'default', name: 'Asks first', about: null }, { value: 'acceptEdits', name: 'Accepts edits', about: null },
  { value: 'plan', name: 'Plans', about: null },
  { value: 'auto', name: 'Automatic', about: 'Claude decides by itself what needs asking.' },
]
const state = (over: Partial<ChatState> = {}): ChatState => ({
  id: 'c_1', agent: 'claude', session_id: 's_1', title: '', branch: 'main', status: 'idle', mode: 'default', modes: MODES, model: null,
  models: [{ value: 'opus', name: 'Opus' }, { value: 'haiku', name: 'Haiku' }],
  commands: [], queue: [], background: [], handoffs: [], reason: null, ...over,
})
const onToTerminal = vi.fn()
const bar = (over: Partial<ChatState> = {}, { moving = false, speaking = false, connected = true } = {}) => (
  <div tabIndex={-1} data-testid="view">
    <ChatBar agent={api.CLAUDE} id="c_1" state={state(over)} moving={moving} speaking={speaking} connected={connected} onToTerminal={onToTerminal} />
  </div>
)
const select = (name: string) => screen.getByRole<HTMLSelectElement>('combobox', { name })
const shown = (name: string) => select(name).selectedOptions[0].textContent
const pick = (name: string, value: string) => act(async () => { fireEvent.change(select(name), { target: { value } }) })
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })

beforeEach(() => {
  change.mockReset().mockResolvedValue(undefined)
  stopTask.mockReset().mockResolvedValue(undefined)
  onToTerminal.mockReset()
})

describe('the bar', () => {
  it('shows the branch, the mode and the model, as the server has them', () => {
    const { rerender } = render(bar())
    expect(screen.getByText('main')).toBeTruthy()
    expect([...select('Mode').options].map(option => option.textContent))
      .toEqual(['Asks first', 'Accepts edits', 'Plans', 'Automatic'])
    expect([shown('Mode'), shown('Model')]).toEqual(['Asks first', 'Default model'])
    rerender(bar({ mode: 'plan', model: 'haiku', branch: 'other' }))
    expect([shown('Mode'), shown('Model')]).toEqual(['Plans', 'Haiku'])
    expect([...select('Model').options].map(option => option.textContent)).toEqual(['Opus', 'Haiku'])
    expect(screen.getByText('other')).toBeTruthy()
  })

  it('writes out what hides in a branch or a model', () => {
    render(bar({ branch: 'ma\u202ein', models: [{ value: 'x', name: 'O\u200bpus' }], model: 'x' }))
    expect(screen.getByText('\\u202e')).toBeTruthy()
    expect(shown('Model')).toBe('O\\u200bpus')
  })

  it('changes the mode and the model, one request at a time each', async () => {
    let answer = () => {}
    change.mockReturnValueOnce(new Promise(resolve => { answer = () => resolve(undefined) }))
    render(bar())
    select('Mode').focus()
    await pick('Mode', 'acceptEdits')
    expect(change.mock.calls).toEqual([['c_1', { mode: 'acceptEdits' }]])
    expect(select('Mode').disabled).toBe(true)
    // Or the next letter typed would be one of the dashboard's shortcuts.
    expect(document.activeElement).toBe(screen.getByTestId('view'))
    await act(async () => answer())
    expect(select('Mode').disabled).toBe(false)
    expect(document.activeElement).toBe(select('Mode'))
    await pick('Model', 'opus')
    expect(change).toHaveBeenLastCalledWith('c_1', { model: 'opus' })
  })

  it('says why a change was refused, and keeps the old value', async () => {
    change.mockRejectedValueOnce(new Error('Claude did not change its mode.'))
    render(bar())
    await pick('Mode', 'auto')
    expect(screen.getByRole('alert').textContent).toBe('Claude did not change its mode.')
    expect(shown('Mode')).toBe('Asks first')
    await pick('Mode', 'plan')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('says what Automatic means while it is on', () => {
    const { rerender } = render(bar())
    const line = () => screen.queryByText('Claude decides by itself what needs asking.')
    expect(line()).toBeNull()
    rerender(bar({ mode: 'auto' }))
    expect(line()).toBeTruthy()
  })

  it('has the modes of its own agent, with what the one in effect means', async () => {
    const modes = [{ value: 'workspace', name: 'Works in this repo', about: 'Changes files here.' }, { value: 'plan', name: 'Plans', about: null }]
    const { container, rerender } = render(bar({ modes, mode: 'workspace' }))
    expect([...select('Mode').options].map(option => option.textContent)).toEqual(['Works in this repo', 'Plans'])
    expect(screen.getByText('Changes files here.')).toBeTruthy()
    rerender(bar({ modes, mode: 'plan' }))
    expect(container.querySelector('.chat-about')).toBeNull()
    // One that the list lacks is shown, and not another in its place.
    rerender(bar({ modes, mode: 'odd' }))
    expect(shown('Mode')).toBe('odd')
  })

  it('has no settings while Claude is starting', () => {
    render(bar({ status: 'starting', mode: null, models: [] }))
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('has its settings off while the connection is lost, as a change would not show', () => {
    const { rerender } = render(bar({}, { connected: false }))
    expect([select('Mode').disabled, select('Model').disabled]).toEqual([true, true])
    rerender(bar())
    expect([select('Mode').disabled, select('Model').disabled]).toEqual([false, false])
  })

  it('keeps its keys from the dashboard', () => {
    const heard = vi.fn()
    window.addEventListener('keydown', heard)
    render(bar())
    fireEvent.keyDown(select('Mode'), { key: 'p' })
    fireEvent.keyDown(button('Open in terminal'), { key: 'p' })
    window.removeEventListener('keydown', heard)
    expect(heard).not.toHaveBeenCalled()
  })
})

describe('Open in terminal', () => {
  it.each([
    [{ status: 'working' }, 'Stop Claude or answer it first.'], [{ status: 'asking' }, 'Stop Claude or answer it first.'],
    [{ status: 'starting' }, 'Write to Claude first.'], [{ session_id: null }, 'Write to Claude first.'],
  ] as [Partial<ChatState>, string][])('is off and says why: %j', (over, why) => {
    render(bar(over))
    expect(button('Open in terminal').disabled).toBe(true)
    expect(button('Open in terminal').title).toBe(why)
  })

  it('is off while spoken words are on their way', () => {
    render(bar({}, { speaking: true }))
    expect(button('Open in terminal').disabled).toBe(true)
    expect(button('Open in terminal').title).toBe('Your recording is not in the field yet.')
  })

  it('is on between turns, and off while the chat moves', () => {
    const { rerender } = render(bar())
    fireEvent.click(button('Open in terminal'))
    expect(onToTerminal).toHaveBeenCalledTimes(1)
    rerender(bar({}, { moving: true }))
    expect(button('Open in terminal').disabled).toBe(true)
  })
})

describe('background work', () => {
  const background = [{ id: 't_1', text: 'npm run dev' }, { id: 't_2', text: '<b>x</b>\u202e' }]

  it('is listed as text, with a Stop each', async () => {
    render(bar({ background }))
    const list = within(screen.getByRole('list', { name: 'Running in the background' }))
    expect(list.getAllByRole('listitem').map(item => item.textContent)).toEqual(['npm run devStop', '<b>x</b>\\u202eStop'])
    let answer = () => {}
    stopTask.mockReturnValueOnce(new Promise(resolve => { answer = () => resolve(undefined) }))
    await act(async () => { fireEvent.click(button('Stop npm run dev')) })
    expect(stopTask.mock.calls).toEqual([['c_1', 't_1']])
    expect(button('Stop npm run dev').disabled).toBe(true)
    expect(button('Stop <b>x</b>\\u202e').disabled).toBe(false)
    await act(async () => answer())
    expect(button('Stop npm run dev').disabled).toBe(false)
  })

  it('says why one could not be stopped', async () => {
    stopTask.mockRejectedValueOnce(new api.GoneError('That is not running any more.'))
    render(bar({ background }))
    await act(async () => { fireEvent.click(button('Stop npm run dev')) })
    expect(screen.getByRole('alert').textContent).toBe('That is not running any more.')
  })
})
