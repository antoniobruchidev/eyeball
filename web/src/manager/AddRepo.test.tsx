import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AddRepo } from './AddRepo'
import { answer, aRepo, later, serve } from './testSupport'
import type { Folders } from './types'

afterEach(() => { vi.unstubAllGlobals() })

const DISK: Record<string, Folders> = {
  '/home/me': {
    path: '/home/me', parent: '/home', truncated: false,
    folders: [
      { name: 'code', path: '/home/me/code', git: false, set_up: false },
      { name: 'notes', path: '/home/me/notes', git: true, set_up: true },
    ],
  },
  '/home/me/code': {
    path: '/home/me/code', parent: '/home/me', truncated: true,
    folders: [{ name: 'my-app', path: '/home/me/code/my-app', git: true, set_up: false }],
  },
}

function folders({ url }: { url: string }) {
  const path = new URLSearchParams(url.split('?')[1]).get('path') ?? '/home/me'
  const found = DISK[path]
  return found ? answer(200, found) : answer(422, { detail: `cannot open ${path}: No such file or directory` })
}

function show(routes: Parameters<typeof serve>[0] = {}, repos = [aRepo({ state: 'not_set_up' })]) {
  const calls = serve({ 'GET /api/folders': folders, ...routes })
  const onChanged = vi.fn(async () => {})
  const onClose = vi.fn()
  render(<AddRepo repos={repos} onChanged={onChanged} onClose={onClose} />)
  return { calls, onChanged, onClose }
}
const path = () => screen.getByLabelText<HTMLInputElement>('Folder')
const type = (value: string) => fireEvent.change(path(), { target: { value } })
const add = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Add' })

describe('AddRepo', () => {
  it('browses into a folder and up again, and the path follows', async () => {
    show()
    const code = await screen.findByRole('button', { name: 'code' })
    expect(path().value).toBe('/home/me')
    expect(screen.getByRole('button', { name: 'notes git already set up' })).toBeTruthy()
    fireEvent.click(code)
    expect(path().value).toBe('/home/me/code')
    expect(await screen.findByRole('button', { name: 'my-app git' })).toBeTruthy()
    expect(screen.getByText(/Only the first folder is shown/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Up to /home/me' }))
    expect(await screen.findByRole('button', { name: 'code' })).toBeTruthy()
    expect(path().value).toBe('/home/me')
  })

  it('a typed path moves the browser, and a wrong one says so and keeps the list', async () => {
    const { calls } = show()
    await screen.findByRole('button', { name: 'code' })
    type('/home/me/co')
    type('/home/me/code')
    expect(await screen.findByRole('button', { name: 'my-app git' })).toBeTruthy()
    expect(path().value).toBe('/home/me/code')
    expect(calls).toHaveLength(2) // home, and what was typed when the typing stopped
    type('/nope')
    expect(await screen.findByText('cannot open /nope: No such file or directory')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'my-app git' })).toBeTruthy()
  })

  it('a late answer about another folder is left out', async () => {
    const slow = later<Response>()
    show({
      'GET /api/folders': call =>
        call.url.includes('notes') ? slow.promise : folders(call),
    })
    fireEvent.click(await screen.findByRole('button', { name: /^notes/ }))
    fireEvent.click(screen.getByRole('button', { name: 'code' }))
    await screen.findByRole('button', { name: 'my-app git' })
    await act(async () => slow.resolve(answer(200, { path: '/home/me/notes', parent: null, folders: [], truncated: false })))
    expect(screen.getByRole('button', { name: 'my-app git' })).toBeTruthy()
  })

  it('shows the refusal of the server and keeps the path', async () => {
    show({ 'POST /api/repos': () => answer(422, { detail: 'your home folder cannot be added' }) })
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    expect((await screen.findByRole('alert')).textContent).toBe('your home folder cannot be added')
    expect(path().value).toBe('/home/me')
  })

  it('adds once, shows the warnings and offers Set up straight away', async () => {
    const { calls, onChanged } = show({
      'POST /api/repos': () => answer(201, { slug: 'my-app', warnings: ['There is no git repository in this folder.'] }),
      'POST /api/repos/my-app/setup': () => answer(200, { actions: ['SKIPPED .mcp.json: x'], port: 1, preview_port: 2 }),
    })
    await screen.findByRole('button', { name: 'code' })
    type(' /home/me/code/my-app ')
    const button = add()
    fireEvent.click(button)
    fireEvent.click(button)
    expect(await screen.findByText('There is no git repository in this folder.')).toBeTruthy()
    expect(onChanged).toHaveBeenCalledTimes(1)
    const posts = calls.filter(c => c.method === 'POST')
    expect(posts.map(c => c.body)).toEqual([{ path: '/home/me/code/my-app' }])
    fireEvent.click(screen.getByRole('button', { name: 'Set up my-app' }))
    const done = await screen.findByRole('list', { name: 'What Set up did' })
    expect(within(done).getByText('SKIPPED .mcp.json: x')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Set up my-app' })).toBeNull()
  })

  it('offers no Set up for a repo that has it', async () => {
    show({ 'POST /api/repos': () => answer(201, { slug: 'my-app', warnings: [] }) }, [aRepo({ state: 'stopped' })])
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    expect(await screen.findByText(/is in the list/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Set up/ })).toBeNull()
  })

  it('a locked device types the password, then the folders appear', async () => {
    let open = false
    show({
      'GET /api/folders': call =>
        open ? folders(call) : answer(403, { detail: 'the terminal is locked', locked: true }),
      'POST /api/terminal/unlock': () => { open = true; return answer(200, { token: 't' }) },
    })
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    expect(await screen.findByRole('button', { name: 'code' })).toBeTruthy()
  })

  it('Escape closes, and Tab stays inside', async () => {
    const { onClose } = show()
    await screen.findByRole('button', { name: 'code' })
    const dialog = screen.getByRole('dialog', { name: 'Add repo' })
    expect(dialog.contains(document.activeElement)).toBe(true)
    const all = within(dialog).getAllByRole('button')
    all.at(-1)!.focus()
    fireEvent.keyDown(document.activeElement!, { key: 'Tab' })
    expect(document.activeElement).toBe(all[0])
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })
})
