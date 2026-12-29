import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import App from './App'
import { refusalOf } from './lib/access'
import * as api from './lib/api'

vi.mock('./lib/api')
vi.mock('./components/TerminalPanel', () => ({ TerminalPanel: () => null }))  // xterm needs a canvas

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

  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))  // the list of chats
  vi.mocked(api.getConfig).mockResolvedValue({ ...CONFIG, chat_agents: ['claude'] })
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Claude' }))
  expect(await screen.findByRole('tablist', { name: 'Chats' })).toBeTruthy()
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
