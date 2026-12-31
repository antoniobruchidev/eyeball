import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { refusalOf } from './lib/access'
import * as api from './lib/api'

vi.mock('./lib/api')
vi.mock('./components/TerminalPanel', () => ({  // xterm needs a canvas
  TerminalPanel: ({ show }: { show?: string | null }) => <p>terminal tab {show}</p>,
}))

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const CONFIG = {
  base_url: 'http://localhost:3000', port: 7317, preview_port: 7318, terminal: true, role: 'owner' as const,
}

it('keeps the All repos link and the terminal after the base URL is saved', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, manager_port: 7307 })
  // The PUT answers with what the file holds, and nothing only a GET knows.
  vi.mocked(api.putConfig).mockResolvedValue(
    { base_url: 'http://localhost:5173', port: 7317, preview_port: 7318 } as Awaited<ReturnType<typeof api.putConfig>>)
  render(<App />)
  await screen.findByRole('link', { name: 'All repos' })

  const field = screen.getByDisplayValue('http://localhost:3000')
  fireEvent.change(field, { target: { value: 'http://localhost:5173/' } })
  fireEvent.blur(field)

  await waitFor(() => expect((field as HTMLInputElement).value).toBe('http://localhost:5173'))
  expect(screen.getByRole('link', { name: 'All repos' })).toBeTruthy()
  expect(screen.getAllByText('Terminal').length).toBeGreaterThan(0)
})

it('opens the Claude window from the dock, only where the server has chats', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: [] })
  const without = render(<App />)
  await screen.findByRole('button', { name: 'Terminal' })
  expect(screen.queryByRole('button', { name: 'Claude' })).toBeNull()
  without.unmount()

  const chat = { id: 'c', agent: 'claude', status: 'idle', title: 'Started here', background: [], handoffs: [], models: [], queue: [] }
  vi.stubGlobal('fetch', vi.fn(async (url: string, how?: RequestInit) => {
    if (url === '/api/chats' && how?.method === 'POST') return new Response(JSON.stringify(chat), { status: 201 })
    return new Promise<Response>(() => {})
  }))
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  localStorage.clear()  // no window is open
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Claude' }))
  expect(screen.queryByRole('tablist', { name: 'Chats' })).toBeNull()
  fireEvent.click(screen.getByRole('menuitem', { name: 'New chat' }))
  expect(await screen.findByRole('tab', { name: 'Started here' })).toBeTruthy()
})

it('opens the Terminal window on the tab that has the session picked in the Claude menu', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  localStorage.clear()
  const answer = (body: object, status = 200) => new Response(JSON.stringify(body), { status })
  vi.stubGlobal('fetch', vi.fn(async (url: string, how?: RequestInit) => {
    if (how?.method === 'POST' && url === '/api/chats') {
      return answer({ detail: 'open there', needs: 'terminal', terminal_id: 't7' }, 409)
    }
    if (url === '/api/chats/sessions?agent=claude') {
      return answer({ sessions: [{ session_id: 's', title: 'Last one', changed: 1, branch: null, open: null }] })
    }
    return answer(url === '/api/chats' ? { chats: [] } : [])
  }))
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Claude' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: /Last one/ }))
  expect(await screen.findByText('terminal tab t7')).toBeTruthy()
})

it('opens the Terminal window on the tab that a chat was moved to', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  localStorage.clear()
  const chat = {
    id: 'c', agent: 'claude', status: 'idle', title: 'Moves on', session_id: 's', mode: 'default', modes: [], model: null, branch: null, reason: null,
    background: [], handoffs: [], models: [], commands: [], queue: [],
  }
  const answer = (body: object) => new Response(JSON.stringify(body))
  vi.stubGlobal('fetch', vi.fn(async (url: string, how?: RequestInit) => {
    if (url === '/api/chats/c/terminal') return answer({ terminal_id: 't8' })
    if (url === '/api/chats/c/ticket') return answer({ ticket: 't' })
    if (url === '/api/chats' && how?.method === 'POST') return answer(chat)
    return answer(url === '/api/chats' ? { chats: [chat] } : [])
  }))
  vi.stubGlobal('WebSocket', class {
    onmessage?: (event: object) => void
    constructor() {
      setTimeout(() => this.onmessage?.({ data: JSON.stringify({ f: 'snapshot', state: chat, items: [], earlier: false }) }))
    }
    close() {}
  })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Claude' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'New chat' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Open in terminal' }))
  expect(await screen.findByText('terminal tab t8')).toBeTruthy()
  expect(screen.queryByRole('tab', { name: 'Moves on' })).toBeNull()
})

it('keeps an open Claude window and its draft while Claude Code is not found for a moment, as in an update', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  localStorage.clear()
  const chat = {
    id: 'c', agent: 'claude', status: 'idle', title: 'Stays', session_id: 's', mode: 'default', modes: [], model: null, branch: null, reason: null,
    background: [], handoffs: [], models: [], commands: [], queue: [],
  }
  vi.stubGlobal('fetch', vi.fn(async (url: string, how?: RequestInit) => new Response(JSON.stringify(
    url === '/api/chats/c/ticket' ? { ticket: 't' } : how?.method === 'POST' ? chat : { chats: [chat] }))))
  vi.stubGlobal('WebSocket', class {
    onmessage?: (event: object) => void
    constructor() {
      setTimeout(() => this.onmessage?.({ data: JSON.stringify({ f: 'snapshot', state: chat, items: [], earlier: false }) }))
    }
    close() {}
  })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Claude' }))
  fireEvent.click(await screen.findByRole('menuitem', { name: 'New chat' }))
  fireEvent.change(await screen.findByLabelText('Write to Claude'), { target: { value: 'half a thought' } })
  const reload = async (config: object) => {
    const reads = vi.mocked(api.getConfig).mock.calls.length
    vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, ...config })
    fireEvent.focus(window)
    await waitFor(() => expect(vi.mocked(api.getConfig).mock.calls.length).toBeGreaterThan(reads))
    await new Promise(resolve => setTimeout(resolve))
  }
  await reload({ chat_agents: [] })
  expect(screen.getByDisplayValue('half a thought')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Claude' })).toBeTruthy()
  // Nothing of it for one who is not the owner any more.
  await reload({ chat_agents: [], role: 'tester', terminal: false })
  await waitFor(() => expect(screen.queryByDisplayValue('half a thought')).toBeNull())
  expect(screen.queryByRole('button', { name: 'Claude' })).toBeNull()
})

it('shows on the dock that a chat asks something, with one list request at a time', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  localStorage.clear()  // no window is open
  const fetched = vi.fn(async (_url: string) => new Response(JSON.stringify({ chats: [{
    id: 'c', agent: 'claude', status: 'asking', title: 'T', background: [], handoffs: [], models: [],
  }] })))
  vi.stubGlobal('fetch', fetched)
  render(<App />)
  const chip = await screen.findByRole('button', { name: /^Claude ?waits for your answer$/ })
  const reads = () => fetched.mock.calls.filter(([url]) => url === '/api/chats').length
  expect(reads()).toBe(1)
  // The menu looks for running chats, and the window then reads the list itself.
  fireEvent.click(chip)
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Open window' }))
  await screen.findByRole('tablist', { name: 'Chats' })
  await waitFor(() => expect(reads()).toBe(3))
  expect(screen.getByRole('button', { name: /^Claude ?waits for your answer$/ })).toBeTruthy()
})

it('a device that has to wait for the owner again is told so, with a button to reload', async () => {
  for (const fn of Object.values(api)) {
    if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
  }
  vi.mocked(api.subscribe).mockReturnValue(() => {})
  vi.mocked(api.fetchTasks).mockRejectedValue(refusalOf('device_pending'))
  render(<App />)
  expect(await screen.findByText('Waiting for the owner to let this device in.')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
})

describe('with two agents', () => {
  const chat = (agent: string, over: object = {}) => ({
    id: agent, agent, status: 'idle', title: `Of ${agent}`, session_id: agent, mode: null, modes: [], model: null, branch: null,
    reason: null, background: [], handoffs: [], models: [], ...over,
  })
  const asked = vi.fn()
  const show = async (agents: string[], chats: object[] = []) => {
    for (const fn of Object.values(api)) {
      if (vi.isMockFunction(fn)) fn.mockReturnValue(new Promise(() => {}))
    }
    vi.mocked(api.subscribe).mockReturnValue(() => {})
    vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: agents })
    asked.mockReset()
    vi.stubGlobal('fetch', vi.fn(async (url: string, how?: RequestInit) => {
      asked(url, how?.method, how?.body && JSON.parse(String(how.body)))
      const answer = (body: object) => new Response(JSON.stringify(body))
      if (url === '/api/chats' && how?.method === 'POST') {
        const { agent } = JSON.parse(String(how.body))
        return answer(chat(agent, { id: `new_${agent}`, title: `New of ${agent}`, queue: [], commands: [] }))
      }
      if (url === '/api/chats') return answer({ chats })
      const agent = /^\/api\/chats\/sessions\?agent=(.*)$/.exec(url)?.[1]
      if (agent) return answer({ sessions: [{ session_id: agent, title: `Last of ${agent}`, changed: 1, branch: null, open: null }] })
      return new Promise<Response>(() => {})
    }))
    localStorage.clear()
    const view = render(<App />)
    await screen.findByRole('button', { name: 'Terminal' })
    return view
  }
  const chip = (name: string) => screen.queryByRole('button', { name: new RegExp(`^${name}`) })
  const tabs = () => screen.queryAllByRole('tab').map(tab => tab.textContent)

  it('has a button for each that the server names, Claude first', async () => {
    for (const [agents, buttons] of [
      [['claude'], ['Claude']], [['codex'], ['Codex']], [['codex', 'claude'], ['Claude', 'Codex']], [[], []],
    ]) {
      const { unmount, container } = await show(agents)
      const row = [...container.querySelectorAll('.dock-chip')].map(each => each.textContent)
      expect(row.slice(row.indexOf('Terminal') + 1).filter(name => name === 'Claude' || name === 'Codex')).toEqual(buttons)
      unmount()
    }
  })

  it('keeps the chats of one out of the dot, the menu and the window of the other', async () => {
    await show(['claude', 'codex'], [chat('claude', { status: 'asking' })])
    await waitFor(() => expect(chip('Claude')!.querySelector('.chat-dot')).toBeTruthy())
    expect(chip('Codex')!.querySelector('.chat-dot')).toBeNull()

    fireEvent.click(chip('Codex')!)
    expect((await screen.findByRole('menuitem', { name: /^Continue last/ })).textContent).toBe('Continue lastLast of codex')
    expect(screen.queryByRole('menuitem', { name: 'Open window' })).toBeNull()
    fireEvent.click(screen.getByRole('menuitem', { name: 'New chat' }))
    await screen.findByRole('tab', { name: 'New of codex' })
    expect(asked).toHaveBeenCalledWith('/api/chats', 'POST', { agent: 'codex' })
    expect(tabs()).toEqual(['New of codex'])
    expect(chip('Claude')!.querySelector('.chat-dot')).toBeTruthy()

    // Both windows at once: each has its own.
    fireEvent.click(chip('Claude')!)
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Open window' }))
    await waitFor(() => expect(tabs()).toHaveLength(2))
    const lists = screen.getAllByRole('tablist', { name: 'Chats' }).map(list => list.textContent)
    expect(lists.filter(text => text!.includes('Of claude'))).toHaveLength(1)
    expect(lists.filter(text => text!.includes('codex') && text!.includes('claude'))).toEqual([])
    expect(chip('Codex')!.querySelector('.chat-dot')).toBeNull()
  })

  it('has one menu open at a time', async () => {
    await show(['claude', 'codex'])
    for (const name of ['Claude', 'Codex', 'Claude']) {
      fireEvent.pointerDown(chip(name)!)
      fireEvent.click(chip(name)!)
      expect(screen.getAllByRole('menu').map(menu => menu.getAttribute('aria-label'))).toEqual([name])
    }
  })
})
