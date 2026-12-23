import { act, fireEvent, render, screen, within } from '@testing-library/react'
import qrcode from 'qrcode-generator'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Device, DeviceList } from '../types'
import { ManagerApp } from './ManagerApp'
import { aMachine, answer, aRepo, later, serve } from './testSupport'
import type { Machine } from './types'

/** Devices, phones and the login link, as opened from the page's header. */

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); setHidden(false) })

const TOKEN = 'owner-t0ken'
const LINK = `http://my-box:7307/login?token=${TOKEN}`
const PHONE_LINK = `eyeball://connect?host=my-box&manager=${btoa(TOKEN)}`
const PHONE = { link: PHONE_LINK, host: 'my-box', app: '1.1.0' }

const aDevice = (over: Partial<Device> = {}): Device => ({
  id: 'd1', name: 'Pixel 9', kind: 'owner', state: 'allowed', user_agent: '',
  first_ip: '192.0.2.9', last_ip: '192.0.2.9', created_at: '2026-12-22T10:00:00Z',
  last_seen: '2026-12-22T10:00:00Z', ...over,
})
const devices = (...rows: Device[]): DeviceList => (
  { devices: rows, returns: [], tokens: { owner: true, tester: false, probe: false } })

function setHidden(hidden: boolean) {
  Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
}
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
async function press(name: string) { fireEvent.click(button(name)); await pass(0) }
const dialog = (name: string) => screen.getByRole('dialog', { name })

async function open(routes: Parameters<typeof serve>[0] = {}, machine: Partial<Machine> = {}) {
  const calls = serve({
    'GET /api/repos': () => answer(200, { machine: aMachine({ remote: true, ...machine }), repos: [aRepo()] }),
    'GET /api/devices': () => answer(200, devices(aDevice())),
    ...routes,
  })
  render(<ManagerApp />)
  await pass(0)
  return calls
}
const alone = { remote: false }

describe('devices', () => {
  it('lists them, and offers the owner token only', async () => {
    await open()
    await press('Devices')
    expect(within(dialog('Devices')).getByText('Pixel 9')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: /^Rotate/ })).toHaveLength(1)
  })

  it('a waiting device prompts on the page, wherever it comes up', async () => {
    let rows = devices(aDevice())
    const calls = await open({
      'GET /api/devices': () => answer(200, rows),
      'POST /api/devices/d2/allow': () => { rows = devices(aDevice()); return answer(200, {}) },
    })
    expect(screen.queryByRole('alertdialog')).toBeNull()
    rows = devices(aDevice(), aDevice({ id: 'd2', name: 'Laptop', state: 'pending' }))
    await pass(3000)
    expect(screen.getByRole('alertdialog').textContent).toContain('Laptop')
    // It has just come up under whatever was about to be pressed.
    await press('Allow')
    expect(calls.some(c => c.method === 'POST')).toBe(false)
    await pass(500)
    await press('Allow')
    expect(calls.find(c => c.method === 'POST')).toMatchObject({
      url: '/api/devices/d2/allow', body: { name: 'Laptop' } })
    expect(screen.queryByRole('alertdialog')).toBeNull()
  })

  it('denies one', async () => {
    const calls = await open({
      'GET /api/devices': () => answer(200, devices(aDevice({ state: 'pending' }))),
      'POST /api/devices/d1/deny': () => answer(200, {}),
    })
    await pass(500)
    await press('Deny')
    expect(calls.some(c => c.url === '/api/devices/d1/deny')).toBe(true)
  })

  it('asks again only while the page is visible', async () => {
    const asked = vi.fn(() => answer(200, devices()))
    await open({ 'GET /api/devices': asked })
    await pass(3000)
    expect(asked).toHaveBeenCalledTimes(2)
    setHidden(true)
    await pass(9000)
    expect(asked).toHaveBeenCalledTimes(2)
  })

  it('says so, on the page and in the dialog, when they cannot be fetched', async () => {
    let broken = true
    await open({
      'GET /api/devices': () => broken
        ? answer(500, { detail: 'the database is damaged' })
        : answer(200, devices(aDevice())),
    })
    expect(screen.getByText(/New devices that ask to be let in cannot be shown/).textContent)
      .toContain('the database is damaged')
    await press('Devices')
    expect(dialog('Devices').textContent).toContain('the database is damaged')
    expect(dialog('Devices').textContent).not.toContain('Loading')
    broken = false
    await pass(3000)
    expect(screen.queryByText(/the database is damaged/)).toBeNull()
    broken = true
    await pass(3000)
    const said = dialog('Devices').textContent
    expect(said).toContain('Pixel 9')
    expect(said).toContain('may be out of date')
    expect(said).toContain('the database is damaged')
  })

  describe('with a list that fails from the start', () => {
    const damaged = () => answer(409, { detail: 'manager.json is damaged' })

    it('a waiting device is still let in', async () => {
      const calls = await open({
        'GET /api/repos': damaged,
        'GET /api/devices': () => answer(200, devices(aDevice({ name: 'Laptop', state: 'pending' }))),
        'POST /api/devices/d1/allow': () => answer(200, {}),
      })
      expect(screen.getByRole('alertdialog').textContent).toContain('Laptop')
      await pass(500)
      await press('Allow')
      expect(calls.some(c => c.url === '/api/devices/d1/allow')).toBe(true)
      await press('Devices')
      expect(within(dialog('Devices')).getByText('Laptop')).toBeTruthy()
    })

    it('a manager without devices is no fault', async () => {
      const asked = vi.fn(() => answer(404, { detail: 'no remote access' }))
      let list = damaged
      await open({ 'GET /api/repos': () => list(), 'GET /api/devices': asked })
      expect(asked).toHaveBeenCalled()
      expect(screen.getAllByRole('status')).toHaveLength(1)
      await press('Devices')
      expect(dialog('Devices').textContent).toContain('answers only on this machine')
      expect(dialog('Devices').textContent).not.toMatch(/Loading|cannot be shown/)
      // Once the list says so itself, they are no longer asked for.
      list = () => answer(200, { machine: aMachine(alone), repos: [] })
      await pass(3000)
      const before = asked.mock.calls.length
      await pass(9000)
      expect(asked).toHaveBeenCalledTimes(before)
      expect(dialog('Devices').textContent).toContain('answers only on this machine')
    })

    it('another fault of the devices is said', async () => {
      await open({ 'GET /api/repos': damaged, 'GET /api/devices': () => answer(500, { detail: 'broken' }) })
      expect(screen.getByText(/New devices that ask to be let in cannot be shown/)).toBeTruthy()
    })
  })

  it('a 404 from a manager that has devices is a fault', async () => {
    await open({ 'GET /api/devices': () => answer(404) })
    expect(screen.getByText(/New devices that ask to be let in cannot be shown/).textContent)
      .toContain('has no list of devices')
  })

  it('says so beside another fault of the list, too', async () => {
    const broken = () => answer(500, { detail: 'the database is damaged' })
    let list = () => answer(200, { machine: aMachine({ remote: true }), repos: [] })
    await open({ 'GET /api/repos': () => list(), 'GET /api/devices': broken })
    list = broken
    await pass(3000)
    expect(screen.getByText(/The list could not be refreshed/)).toBeTruthy()
    expect(screen.getByText(/New devices that ask to be let in cannot be shown/)).toBeTruthy()
  })

  it('a manager nobody hears from is said once', async () => {
    let up = true
    await open({
      'GET /api/repos': () => {
        if (!up) throw new TypeError('Failed to fetch')
        return answer(200, { machine: aMachine({ remote: true }), repos: [] })
      },
      'GET /api/devices': () => { if (!up) throw new TypeError('Failed to fetch'); return answer(200, devices()) },
    })
    up = false
    await pass(3000)
    expect(screen.getAllByRole('status')).toHaveLength(1)
  })

  it('a question in the dialog waits again when a new device moves it', async () => {
    let rows = devices(aDevice())
    const calls = await open({ 'GET /api/devices': () => answer(200, rows) })
    await press('Devices')
    await press('Rotate owner token')
    rows = devices(aDevice({ id: 'd2', name: 'Laptop', state: 'pending' }), aDevice())
    await pass(3000)
    await press('Rotate')
    expect(calls.some(c => c.method === 'POST')).toBe(false)
  })

  it.each([
    ['Rotate owner token', 'Rotate'], ['Forget', 'Forget Pixel 9'],
  ])('%s waits again when the note about an old list comes or goes', async (ask, confirm) => {
    let broken = false
    const calls = await open({
      'GET /api/devices': () => broken ? answer(500, { detail: 'broken' }) : answer(200, devices(aDevice())),
      'POST /api/tokens/owner/rotate': () => answer(200, { kind: 'owner', token: TOKEN }),
      'DELETE /api/devices/d1': () => answer(204),
    })
    const sent = () => calls.filter(c => c.method !== 'GET').length
    await press('Devices')
    await press(ask)
    for (broken of [true, false]) {
      await pass(3000)
      expect(/may be out of date/.test(dialog('Devices').textContent!)).toBe(broken)
      await press(confirm)
      expect(sent()).toBe(0)
    }
    await pass(500)
    await press(confirm)
    expect(sent()).toBe(1)
  })

  it('a manager for this machine only says why there are none, and leads to Settings', async () => {
    const asked = vi.fn(() => answer(404))
    await open({ 'GET /api/devices': asked, 'GET /api/settings': () => later<Response>().promise }, alone)
    await press('Devices')
    expect(dialog('Devices').textContent).toContain('answers only on this machine')
    await pass(9000)
    expect(asked).not.toHaveBeenCalled()
    await press('Open Settings')
    expect(dialog('Settings')).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: 'Devices' })).toBeNull()
  })

  it('Rotate warns, takes no hurried click, and shows no token afterwards', async () => {
    const calls = await open({
      'POST /api/tokens/owner/rotate': () => answer(200, { kind: 'owner', token: TOKEN }),
      'GET /api/phone-link': () => answer(200, PHONE),
    })
    await press('Devices')
    await press('Rotate owner token')
    expect(dialog('Devices').textContent).toContain(
      'Every phone and browser will need to connect again, for every repo.')
    await press('Rotate')
    expect(calls.some(c => c.method === 'POST')).toBe(false)
    await pass(500)
    await press('Rotate')
    expect(calls.some(c => c.url === '/api/tokens/owner/rotate')).toBe(true)
    expect(dialog('Devices').textContent).toContain('This browser stays signed in')
    expect(document.body.innerHTML).not.toContain(TOKEN)
    fireEvent.click(within(dialog('Devices')).getByRole('button', { name: 'Connect phone' }))
    await pass(0)
    expect(dialog('Connect phone')).toBeTruthy()
  })
})

describe('Connect phone', () => {
  const qrFor = (text: string) => {
    const qr = qrcode(0, 'M')
    qr.addData(text)
    qr.make()
    const holder = document.createElement('div')
    holder.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
    return holder.querySelector('path')!.getAttribute('d')
  }
  const shownQr = () => screen.getByLabelText('QR code').querySelector('path')!.getAttribute('d')

  it('shows the code of the computer and the app it needs, until it is closed', async () => {
    await open({ 'GET /api/phone-link': () => answer(200, PHONE) })
    await press('Connect phone')
    expect(shownQr()).toBe(qrFor(PHONE_LINK))
    const said = dialog('Connect phone').textContent
    expect(said).toContain('Needs version 1.1.0 of the app')
    expect(said).toContain('my-box')
    expect(document.body.innerHTML).not.toContain(TOKEN)
    expect(document.body.innerHTML).not.toContain(btoa(TOKEN))
    await press('Close')
    expect(document.querySelector('.phone-qr')).toBeNull()
  })

  it('works before there is any repo', async () => {
    await open({
      'GET /api/repos': () => answer(200, { machine: aMachine({ remote: true }), repos: [] }),
      'GET /api/phone-link': () => answer(200, PHONE),
    })
    await press('Connect phone')
    expect(shownQr()).toBe(qrFor(PHONE_LINK))
  })

  it('an answer after closing shows nothing', async () => {
    const slow = later<Response>()
    await open({ 'GET /api/phone-link': () => slow.promise })
    await press('Connect phone')
    await press('Close')
    await act(async () => slow.resolve(answer(200, PHONE)))
    expect(document.querySelector('.phone-qr')).toBeNull()
  })

  it('on a manager for this machine only, says what to change and asks for no code', async () => {
    const asked = vi.fn(() => answer(409, { detail: 'x' }))
    await open({ 'GET /api/phone-link': asked }, alone)
    await press('Connect phone')
    expect(dialog('Connect phone').textContent).toContain('answers only on this machine')
    expect(screen.queryByLabelText('QR code')).toBeNull()
    expect(button('Open Settings')).toBeTruthy()
    expect(asked).not.toHaveBeenCalled()
  })

  it('with a code that cannot work yet, says that beside it', async () => {
    await open({
      'GET /api/repos': () => answer(200, {
        machine: aMachine({ remote: true, network_host: 'tailscale', tailscale: null }), repos: [aRepo()],
      }),
      'GET /api/phone-link': () => answer(200, PHONE),
    })
    await press('Connect phone')
    expect(screen.getByLabelText('QR code').querySelector('svg')).toBeTruthy()
    const said = dialog('Connect phone').textContent
    expect(said).toContain('Tailscale is not connected, so a phone cannot reach this computer yet.')
    expect(said).toContain('Scan with')
  })

  it.each([
    ['no address', answer(409, { detail: 'Tailscale is not connected on this computer' }), 'Tailscale is not connected'],
    ['no password', answer(403, { detail: 'x', no_password: true }), 'eyeball terminal-password'],
  ])('shows why there is no code: %s', async (_, refusal, says) => {
    await open({ 'GET /api/phone-link': () => refusal })
    await press('Connect phone')
    expect(screen.getByRole('alert').textContent).toContain(says)
    expect(screen.queryByLabelText('QR code')).toBeNull()
  })
})

describe('Open on another computer', () => {
  it('fetches and shows the link only when asked, and forgets it on closing', async () => {
    const written = vi.fn(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText: written } })
    const calls = await open({ 'GET /api/login-link': () => answer(200, { url: LINK }) })
    const asked = () => calls.filter(c => c.url === '/api/login-link').length
    await press('Open on another computer')
    const said = dialog('Open on another computer').textContent
    expect(said).toContain('Anyone with the link can ask to be let in')
    expect(said).toContain('new device still needs your approval')
    expect(asked()).toBe(0)
    await press('Show the link')
    expect(screen.getByText(LINK)).toBeTruthy()
    await press('Copy')
    expect(written).toHaveBeenCalledWith(LINK)
    expect(button('Copied')).toBeTruthy()
    await press('Close')
    expect(document.body.innerHTML).not.toContain(TOKEN)
    await press('Open on another computer')
    expect(document.body.innerHTML).not.toContain(TOKEN)
    expect(asked()).toBe(1)
    expect(window.location.href).not.toContain(TOKEN)
    expect(localStorage.length + sessionStorage.length).toBe(0)
  })

  it('shows what the server says instead of a link', async () => {
    await open({ 'GET /api/login-link': () => answer(409, { detail: 'add its name in Settings' }) })
    await press('Open on another computer')
    await press('Show the link')
    expect(screen.getByRole('alert').textContent).toBe('add its name in Settings')
  })

  it('on a manager for this machine only there is none to ask for', async () => {
    await open({}, { ...alone, network_error: 'The saved address settings cannot be used: no such file.' })
    await press('Open on another computer')
    const said = dialog('Open on another computer').textContent
    expect(said).toContain('answers only on this machine')
    expect(said).toContain('no such file')
    expect(screen.queryByRole('button', { name: 'Show the link' })).toBeNull()
    expect(within(dialog('Open on another computer')).getByRole('button', { name: 'Open Settings' })).toBeTruthy()
  })
})

describe('left hidden for a while', () => {
  it.each([
    ['Open on another computer', async () => press('Show the link')],
    ['Connect phone', async () => {}],
  ])('%s is closed with what it shows, as the page locks', async (name, show) => {
    await open({
      'GET /api/login-link': () => answer(200, { url: LINK }),
      'GET /api/phone-link': () => answer(200, PHONE),
    })
    await press(name)
    await show()
    setHidden(true)
    document.dispatchEvent(new Event('visibilitychange'))
    await pass(29_000)
    expect(screen.getByRole('dialog')).toBeTruthy()
    await pass(1000)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.querySelector('.phone-qr')).toBeNull()
    expect(document.body.innerHTML).not.toContain(TOKEN)
  })

  it('a dialog with something typed stays', async () => {
    await open({ 'GET /api/settings': () => later<Response>().promise })
    await press('Settings')
    setHidden(true)
    document.dispatchEvent(new Event('visibilitychange'))
    await pass(30_000)
    expect(dialog('Settings')).toBeTruthy()
  })
})
