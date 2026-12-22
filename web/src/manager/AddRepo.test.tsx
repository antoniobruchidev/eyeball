import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AddRepo } from './AddRepo'
import { answer, aRepo, later, letSettle, serve } from './testSupport'
import type { Folders } from './types'

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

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
    letSettle()
    fireEvent.click(code)
    expect(path().value).toBe('/home/me/code')
    expect(await screen.findByRole('button', { name: 'my-app git' })).toBeTruthy()
    expect(screen.getByText(/Only the first folder is shown/)).toBeTruthy()
    letSettle()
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
    const notes = await screen.findByRole('button', { name: /^notes/ })
    letSettle()
    fireEvent.click(notes)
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

  it.each([
    [[7317, 7318], 'Its ports 7317 and 7318 are taken, so it now has 7327 and 7328.'],
    [[], 'Its ports could not be used, so it now has 7327 and 7328.'],
  ])('says so when the repo lost its ports (%s)', async (old, says) => {
    show({ 'POST /api/repos': () => answer(201, {
      slug: 'my-app', warnings: [], ports_changed: { old, new: [7327, 7328] },
    }) }, [aRepo({ state: 'stopped' })])
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    const said = await screen.findByText(/it now has/)
    expect(said.textContent).toContain(says)
    expect(said.textContent).toMatch(/phones.*firewall/)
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

  it('neither Escape nor a click beside it drops a path typed by hand', async () => {
    const { onClose } = show()
    const code = await screen.findByRole('button', { name: 'code' })
    const leave = () => {
      fireEvent.keyDown(window, { key: 'Escape' })
      fireEvent.click(document.querySelector('.modal-backdrop')!)
    }
    type('/home/me/co')
    leave()
    expect(onClose).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(1)
    // One picked in the browser is found again with a click.
    letSettle()
    fireEvent.click(code)
    leave()
    expect(onClose).toHaveBeenCalledTimes(3)
    type('')
    leave()
    expect(onClose).toHaveBeenCalledTimes(5)
  })

  it('once it is added, Escape closes again', async () => {
    const { onClose } = show({ 'POST /api/repos': () => answer(201, { slug: 'my-app', warnings: [] }) })
    await screen.findByRole('button', { name: 'code' })
    type('/home/me/code/my-app')
    fireEvent.click(add())
    await screen.findByText(/is in the list/)
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })

  it('a double click on a folder does not open the first one inside it', async () => {
    const { calls } = show()
    const code = await screen.findByRole('button', { name: 'code' })
    letSettle()
    fireEvent.click(code)
    const inside = await screen.findByRole('button', { name: 'my-app git' })
    fireEvent.click(inside)
    expect(path().value).toBe('/home/me/code')
    expect(calls).toHaveLength(2)
    letSettle()
    fireEvent.click(inside)
    expect(path().value).toBe('/home/me/code/my-app')
  })

  it('keeps a space that belongs to the name of a folder', async () => {
    const odd = '/home/me/odd '
    const { calls } = show({
      'GET /api/folders': call => call.url.includes('odd')
        ? answer(200, { path: odd, parent: '/home/me', folders: [], truncated: false })
        : answer(200, { path: '/home/me', parent: null, truncated: false,
          folders: [{ name: 'odd ', path: odd, git: false, set_up: false }] }),
      'POST /api/repos': () => answer(422, { detail: 'no' }),
    })
    const folder = await screen.findByRole('button', { name: 'odd' })
    letSettle()
    fireEvent.click(folder)
    // Added before the browser has even answered.
    fireEvent.click(add())
    await screen.findByRole('alert')
    await act(async () => { await new Promise(r => setTimeout(r, 400)) })
    expect(calls.map(c => c.body ?? new URLSearchParams(c.url.split('?')[1]).get('path')))
      .toEqual([null, odd, { path: odd }])
  })

  it('cannot be closed while a request is on its way, so its result is seen', async () => {
    const sent = later<Response>()
    const { onClose } = show({ 'POST /api/repos': () => sent.promise })
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    const close = screen.getByRole<HTMLButtonElement>('button', { name: 'Close' })
    expect(close.disabled).toBe(true)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    fireEvent.click(document.querySelector('.modal-backdrop')!)
    expect(onClose).not.toHaveBeenCalled()
    await act(async () => sent.resolve(answer(201, { slug: 'my-app', warnings: ['Mind this.'] })))
    expect(screen.getByText('Mind this.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('nor while a repo is being set up', async () => {
    const sent = later<Response>()
    const { onClose } = show({
      'POST /api/repos': () => answer(201, { slug: 'my-app', warnings: [] }),
      'POST /api/repos/my-app/setup': () => sent.promise,
    })
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    const setUp = await screen.findByRole<HTMLButtonElement>('button', { name: 'Set up my-app' })
    await waitFor(() => expect(setUp.disabled).toBe(false))
    fireEvent.click(setUp)
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()
    await act(async () => sent.resolve(answer(200, { actions: ['done'], port: 1, preview_port: 2 })))
    expect(screen.getByText('done')).toBeTruthy()
  })

  it('closed while it asks for the password, it adds nothing', async () => {
    const unlocked = later<Response>()
    const calls = serve({
      'GET /api/folders': folders,
      'POST /api/repos': () => answer(403, { detail: 'x', locked: true }),
      'POST /api/terminal/unlock': () => unlocked.promise,
    })
    const onClose = vi.fn(() => unmount())
    const { unmount } = render(<AddRepo repos={[]} onChanged={async () => {}} onClose={onClose} />)
    await screen.findByRole('button', { name: 'code' })
    fireEvent.click(add())
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(onClose).toHaveBeenCalled()
    await act(async () => unlocked.resolve(answer(200, { token: 't' })))
    expect(calls.filter(c => c.url === '/api/repos')).toHaveLength(1)
  })
})
