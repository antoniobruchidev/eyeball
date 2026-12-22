import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { NO_PASSWORD_MESSAGE } from '../components/UnlockPrompt'
import { ManagerApp } from './ManagerApp'
import { aMachine, answer, aRepo, later, serve } from './testSupport'
import type { Machine, Repo } from './types'

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); setHidden(false) })

const list = (repos: Repo[] = [aRepo()], machine: Partial<Machine> = {}) =>
  answer(200, { machine: aMachine(machine), repos })
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const fetches = () => vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/repos').length

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
}

async function open(routes: Parameters<typeof serve>[0] = {}) {
  const calls = serve({ 'GET /api/repos': () => list(), ...routes })
  render(<ManagerApp />)
  await pass(0)
  return calls
}

describe('ManagerApp', () => {
  it('names the machine and lists its repos', async () => {
    await open()
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Eyeball on my-box')
    expect(screen.getByRole('listitem', { name: 'my-app' })).toBeTruthy()
    expect(screen.getByRole('link', { name: /Built on Eyeball/ })).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  const NOT_CONNECTED = 'Tailscale is not connected, so other devices cannot reach this computer yet.'

  it('says at the top that Tailscale is not connected, where the manager waits for it', async () => {
    await open({ 'GET /api/repos': () => list([aRepo()], { network_host: 'tailscale', tailscale: null }) })
    expect(screen.getByText(NOT_CONNECTED).getAttribute('role')).toBe('status')
  })

  it.each([
    { network_host: 'tailscale', tailscale: '100.64.0.7' },
    { network_host: '127.0.0.1', tailscale: null },
    { network_host: '0.0.0.0', tailscale: null },
  ])('says nothing about Tailscale with %o', async machine => {
    await open({ 'GET /api/repos': () => list([aRepo()], machine) })
    expect(screen.queryByText(NOT_CONNECTED)).toBeNull()
  })

  it('an empty list says so and offers Add repo', async () => {
    await open({ 'GET /api/repos': () => list([]), 'GET /api/folders': () => answer(422, { detail: 'x' }) })
    expect(screen.getByText('No repos yet')).toBeTruthy()
    fireEvent.click(button('Add repo'))
    expect(screen.getByRole('dialog', { name: 'Add repo' })).toBeTruthy()
    await pass(0)
  })

  it('a locked action shows the password prompt, then runs', async () => {
    let open_ = false
    const calls = await open({
      'GET /api/repos': () => list([aRepo({ state: open_ ? 'starting' : 'stopped' })]),
      'POST /api/repos/my-app/start': ({ headers }) => {
        if (headers['x-eyeball-terminal-unlock'] !== 't') return answer(403, { detail: 'x', locked: true })
        open_ = true
        return answer(202, { ok: true })
      },
      'POST /api/terminal/unlock': () => answer(200, { token: 't' }),
    })
    fireEvent.click(button('Start my-app'))
    await pass(0)
    fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(button('Unlock'))
    await pass(0)
    expect(screen.getByText('starting')).toBeTruthy()
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect(calls.filter(c => c.url.endsWith('/start'))).toHaveLength(2)
  })

  it('without a password on the host, says how to set one', async () => {
    await open({ 'POST /api/repos/my-app/stop': () => answer(403, { detail: 'x', no_password: true }) })
    fireEvent.click(button('Stop my-app'))
    await pass(0)
    expect(screen.getByRole('alert').textContent).toBe(NO_PASSWORD_MESSAGE)
  })

  it('a failed refresh keeps the last list and says "not connected", until it works', async () => {
    let up = true
    await open({ 'GET /api/repos': () => { if (!up) throw new TypeError('Failed to fetch'); return list() } })
    up = false
    await pass(3000)
    expect(screen.getByRole('status').textContent).toContain('not connected')
    expect(screen.getByRole('listitem', { name: 'my-app' })).toBeTruthy()
    up = true
    await pass(3000)
    expect(screen.queryByText(/not connected/)).toBeNull()
  })

  it('a device that lost its access is told so, with a way to the page that helps', async () => {
    await open({ 'GET /api/repos': () => answer(403, { detail: 'device_pending' }) })
    expect(screen.getByRole('status').textContent).toContain('Waiting for the owner to let this device in.')
    expect(button('Reload')).toBeTruthy()
  })

  it('refreshes every 3 s while visible, one request at a time', async () => {
    const slow = later<Response>()
    let answers: () => Response | Promise<Response> = () => list()
    await open({ 'GET /api/repos': () => answers() })
    await pass(3000)
    expect(fetches()).toBe(2)
    answers = () => slow.promise
    await pass(9000)
    expect(fetches()).toBe(3)
    await act(async () => slow.resolve(list()))
    setHidden(true)
    await pass(9000)
    expect(fetches()).toBe(3)
    answers = () => list()
    setHidden(false)
    document.dispatchEvent(new Event('visibilitychange'))
    await pass(0)
    expect(fetches()).toBe(4)
  })

  it('an answer from before an action never covers its result', async () => {
    const old = later<Response>()
    let answers: () => Response | Promise<Response> = () => list()
    await open({
      'GET /api/repos': () => answers(),
      'POST /api/repos/my-app/stop': () => answer(202, { ok: true }),
    })
    answers = () => old.promise
    await pass(3000)
    answers = () => list([aRepo({ state: 'stopped' })])
    fireEvent.click(button('Stop my-app'))
    await pass(0)
    expect(screen.getByText('stopped')).toBeTruthy()
    await act(async () => old.resolve(list()))
    expect(screen.getByText('stopped')).toBeTruthy()
  })

  it('one row waiting leaves the others usable', async () => {
    const slow = later<Response>()
    await open({
      'GET /api/repos': () => list([aRepo(), aRepo({ slug: 'website', name: 'website' })]),
      'POST /api/repos/my-app/stop': () => slow.promise,
    })
    fireEvent.click(button('Stop my-app'))
    await pass(0)
    expect(button('Stop my-app').disabled).toBe(true)
    expect(button('Stop website').disabled).toBe(false)
  })

  it('warns at the top when the address settings do not work', async () => {
    await open({ 'GET /api/repos': () => list([], { network_error: 'The saved address settings cannot be used.' }) })
    expect(screen.getByRole('alert').textContent).toBe('The saved address settings cannot be used.')
  })

  it('restarts the manager and waits until a new one answers', async () => {
    let now: Partial<Machine> | null = { restart_needed: true }
    const sent = later<Response>()
    const calls = await open({
      'GET /api/repos': () => {
        if (!now) throw new TypeError('Failed to fetch')
        return list([aRepo()], now)
      },
      'POST /api/restart': () => sent.promise,
    })
    fireEvent.click(button('Restart the manager'))
    expect(button('restarting…').disabled).toBe(true)
    await act(async () => sent.resolve(answer(202, { ok: true })))
    expect(screen.getByText(/Restarting the manager/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Restart the manager' })).toBeNull()
    now = { restart_needed: false } // still the old one, on its way out
    await pass(3000)
    expect(screen.getByText(/Restarting the manager/)).toBeTruthy()
    now = null
    await pass(3000)
    expect(screen.getByText(/Restarting the manager/)).toBeTruthy()
    expect(screen.queryByText(/not connected/)).toBeNull()
    now = { instance: 'second' }
    await pass(3000)
    expect(screen.queryByText(/Restarting the manager/)).toBeNull()
    expect(calls).toHaveLength(1)
  })

  it.each([
    ['refuses', () => { throw new TypeError('Failed to fetch') }],
    ['never answers', () => new Promise<Response>(() => {})],
  ])('says so when the manager does not come back and %s, and recovers by itself', async (_, down) => {
    let answers: () => Response | Promise<Response> = () => list([aRepo()], { restart_needed: true })
    await open({ 'GET /api/repos': () => answers(), 'POST /api/restart': () => answer(202, { ok: true }) })
    fireEvent.click(button('Restart the manager'))
    answers = down
    await pass(0)
    await pass(29_000)
    expect(screen.getByText(/Restarting the manager/)).toBeTruthy()
    await pass(4000)
    const said = screen.getByRole('status').textContent
    expect(said).toContain('not connected')
    expect(said).toContain('did not come back')
    expect(said).toContain('address may have changed')
    expect(said).toContain('eyeball manager')
    expect(screen.queryByText(/Restarting the manager/)).toBeNull()
    answers = () => list([aRepo()], { instance: 'second' })
    document.dispatchEvent(new Event('visibilitychange'))
    await pass(0)
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('a manager that goes on as before can be restarted again', async () => {
    await open({
      'GET /api/repos': () => list([aRepo()], { restart_needed: true }),
      'POST /api/restart': () => answer(202, { ok: true }),
    })
    fireEvent.click(button('Restart the manager'))
    await pass(3000)
    expect(screen.queryByRole('button', { name: 'Restart the manager' })).toBeNull()
    await pass(33_000)
    expect(button('Restart the manager')).toBeTruthy()
    expect(screen.queryByText(/not connected/)).toBeNull()
  })

  it.each([
    [401, { detail: 'x' }, 'not signed in'],
    [500, { detail: 'something broke' }, 'something broke'],
  ])('a manager that answers %i after the restart has come back', async (status, body, says) => {
    let answers = () => list([aRepo()], { restart_needed: true })
    await open({ 'GET /api/repos': () => answers(), 'POST /api/restart': () => answer(202, { ok: true }) })
    fireEvent.click(button('Restart the manager'))
    answers = () => answer(status, body)
    await pass(0)
    await pass(40_000)
    expect(screen.queryByText(/did not come back/)).toBeNull()
    expect(screen.queryByText(/Restarting the manager/)).toBeNull()
    expect(screen.getByRole('status').textContent).toContain(says)
  })

  it('a restart that waits for the password is dropped with its prompt', async () => {
    let needed = true
    const calls = await open({
      'GET /api/repos': () => list([aRepo()], { restart_needed: needed }),
      'POST /api/restart': () => answer(403, { detail: 'x', locked: true }),
    })
    fireEvent.click(button('Restart the manager'))
    await pass(0)
    expect(screen.getByLabelText('terminal password')).toBeTruthy()
    needed = false
    await pass(3000)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    needed = true
    await pass(3000)
    expect(button('Restart the manager').disabled).toBe(false)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect(calls.filter(c => c.url === '/api/restart')).toHaveLength(1)
  })

  it('the warning about the address leads to Settings, and can be followed by a restart', async () => {
    await open({
      'GET /api/repos': () => list([], { network_error: 'The certificate has expired.' }),
      'GET /api/settings': () => later<Response>().promise,
    })
    expect(button('Restart the manager')).toBeTruthy()
    fireEvent.click(button('Open Settings'))
    expect(screen.getByRole('dialog', { name: 'Settings' })).toBeTruthy()
    await pass(0)
  })

  it('one button restarts the manager, whatever the reasons', async () => {
    await open({ 'GET /api/repos': () => list([], { network_error: 'x', restart_needed: true }) })
    expect(screen.getAllByRole('button', { name: 'Restart the manager' })).toHaveLength(1)
  })

  it('a restart from Settings closes it and the page waits', async () => {
    let instance = 'first'
    const settings = {
      network: { host: '127.0.0.1', allowed_hosts: [], tls_cert: null, tls_key: null },
      open_by_themselves: [], terminal: false, voice: false, service_path: null, service_path_problem: null, voice_service: 'ready', terminal_password: true,
    }
    await open({
      'GET /api/repos': () => list([aRepo()], { instance, restart_needed: instance === 'first' }),
      'GET /api/settings': () => answer(200, settings),
      'PUT /api/settings': () => answer(200, { ...settings, terminal: true }),
      'POST /api/restart': () => answer(202, { ok: true }),
    })
    fireEvent.click(button('Settings'))
    await pass(0)
    const dialog = screen.getByRole('dialog', { name: 'Settings' })
    fireEvent.click(screen.getByLabelText('Terminal'))
    fireEvent.click(button('Save'))
    await pass(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restart the manager' }))
    await pass(0)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByText(/Restarting the manager/)).toBeTruthy()
    instance = 'second'
    await pass(3000)
    expect(screen.queryByText(/Restarting the manager/)).toBeNull()
  })
})
