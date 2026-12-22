import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MachineSettings } from './MachineSettings'
import { aMachine, answer, aRepo, later, serve } from './testSupport'
import type { Machine, MachineSettings as Settings, Repo } from './types'

afterEach(() => { vi.unstubAllGlobals() })

const HERE = new URL('http://127.0.0.1:7307/')
const ELSEWHERE = new URL('http://my-box:7307/')
const CLOSED = { host: '127.0.0.1', allowed_hosts: [], tls_cert: null, tls_key: null }
const OPEN = { host: '0.0.0.0', allowed_hosts: ['my-box'], tls_cert: null, tls_key: null }

const settings = (over: Partial<Settings> = {}): Settings => ({
  network: CLOSED, open_by_themselves: [], terminal: false, voice: false, service_path: '/usr/bin', service_path_problem: null,
  voice_service: 'ready', terminal_password: true, tailscale: '100.64.0.7', ...over,
})

interface Setup {
  over?: Partial<Settings>
  unlock?: () => Response
  save?: Parameters<typeof serve>[0][string]
  machine?: Partial<Machine>
  repos?: Repo[]
  page?: URL
  /** The list cannot be fetched again. */
  unreachable?: boolean
}

async function open({ over, save, unlock, machine, repos = [], page = HERE, unreachable }: Setup = {}) {
  const now = settings(over)
  // The list knows about Tailscale as the settings did, unless told otherwise.
  const state = { machine: { tailscale: now.tailscale, ...machine } }
  const calls = serve({
    'GET /api/settings': () => answer(200, now),
    'PUT /api/settings': save ?? (({ body }) => answer(200, { ...now, ...(body as object) })),
    'POST /api/restart': () => answer(202, { ok: true }),
    ...(unlock && { 'POST /api/terminal/unlock': unlock }),
  })
  const list = () => ({ machine: aMachine(state.machine), repos })
  let refresh!: () => void
  const props = {
    page, onChanged: vi.fn(async () => { if (!unreachable) refresh() }), onRestarting: vi.fn(), onClose: vi.fn(),
  }
  function Page() {
    const [now, setNow] = useState(list)
    refresh = () => setNow(list())
    return <MachineSettings {...props} list={now} />
  }
  render(<Page />)
  await screen.findByRole('switch')
  return { ...props, refresh, state, sent: () => calls.filter(c => c.method !== 'GET').map(c => c.body) }
}
const reach = () => screen.getByRole<HTMLInputElement>('switch', { name: 'Reach from other devices' })
const field = (name: string) => screen.getByLabelText<HTMLInputElement>(name)
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } })
const saveButton = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })
const save = () => act(async () => { fireEvent.click(saveButton()) })
const text = () => screen.getByRole('dialog').textContent
const choice = (name: string) => screen.getByRole<HTMLInputElement>('radio', { name })
const choices = () => [...screen.getByRole('group', { name: 'Reachable from' }).querySelectorAll('label')]
  .map(label => label.textContent)
const TAILSCALE = 'Tailscale only'
const EVERY = 'Every network this computer is on'
const ONE = 'One address'
const NOT_ENCRYPTED = 'Anyone on the same Wi-Fi, or on the internet if this computer has a public address, '
  + 'can see the login page, and the connection is not encrypted.'
const NOT_CONNECTED = 'Tailscale is not connected, so other devices cannot reach this computer yet.'

describe('reach from other devices', () => {
  it('on starts from Tailscale only, and only that is sent', async () => {
    const { sent } = await open()
    expect(reach().checked).toBe(false)
    expect(saveButton().disabled).toBe(true)
    expect(screen.queryByRole('group', { name: 'Reachable from' })).toBeNull()
    fireEvent.click(reach())
    expect(choice(TAILSCALE).checked).toBe(true)
    expect(choices()).toEqual([TAILSCALE, EVERY, ONE])
    expect(screen.queryByLabelText('Address to listen on')).toBeNull()
    expect(text()).not.toContain('not encrypted')
    await save()
    expect(sent()).toEqual([{ network: { ...CLOSED, host: 'tailscale' } }])
  })

  it('a saved Tailscale only is shown as such', async () => {
    await open({ over: { network: { ...OPEN, host: 'tailscale' } } })
    expect(reach().checked).toBe(true)
    expect(choice(TAILSCALE).checked).toBe(true)
    expect(saveButton().disabled).toBe(true)
    expect(text()).not.toContain('not encrypted')
  })

  it('a saved 0.0.0.0 stays every network, also when something else is saved', async () => {
    const { sent } = await open({ over: { network: OPEN } })
    expect(choice(EVERY).checked).toBe(true)
    expect(choices()).toEqual([TAILSCALE, EVERY, ONE])
    expect(saveButton().disabled).toBe(true)
    type('Allowed host names', 'other')
    await save()
    expect(sent()).toEqual([{ network: { ...OPEN, allowed_hosts: ['other'] } }])
  })

  it('a saved other address is One address, with its field', async () => {
    const own = { ...OPEN, host: '100.64.0.7' }
    const { sent } = await open({ over: { network: own } })
    expect(choices()).toEqual([TAILSCALE, EVERY, ONE])
    expect(choice(ONE).checked).toBe(true)
    expect(field('Address to listen on').value).toBe('100.64.0.7')
    fireEvent.click(choice(TAILSCALE))
    expect(screen.queryByLabelText('Address to listen on')).toBeNull()
    fireEvent.click(choice(ONE))
    expect(field('Address to listen on').value).toBe('100.64.0.7')
    expect(saveButton().disabled).toBe(true)
    fireEvent.click(choice(EVERY))
    await save()
    expect(sent()).toEqual([{ network: { ...own, host: '0.0.0.0' } }])
  })

  it('the field does not leave while an address that has a choice of its own is typed', async () => {
    await open({ over: { network: { ...OPEN, host: '100.64.0.7' } } })
    type('Address to listen on', '0.0.0.0')
    expect(field('Address to listen on').value).toBe('0.0.0.0')
    expect(choice(ONE).checked).toBe(true)
  })

  it('on every network without a certificate, says who can see the login page', async () => {
    await open({ over: { network: OPEN } })
    expect(text()).toContain(NOT_ENCRYPTED)
    type('Certificate file', '/c.crt')
    type('Key file', '/c.key')
    expect(text()).not.toContain('not encrypted')
    type('Key file', '')
    fireEvent.click(choice(TAILSCALE))
    expect(text()).not.toContain('not encrypted')
  })

  it('on Tailscale only, says when Tailscale is not connected', async () => {
    await open({ over: { tailscale: null } })
    expect(text()).not.toContain(NOT_CONNECTED)
    fireEvent.click(reach())
    expect(text()).toContain(NOT_CONNECTED)
    fireEvent.click(choice(EVERY))
    expect(text()).not.toContain(NOT_CONNECTED)
  })

  it('one address can be typed where none was saved, and not saved empty', async () => {
    const { sent } = await open()
    fireEvent.click(reach())
    fireEvent.click(choice(ONE))
    expect(field('Address to listen on').value).toBe('')
    expect(text()).toContain('Type the address to listen on.')
    expect(saveButton().disabled).toBe(true)
    await act(async () => { fireEvent.submit(saveButton().closest('form')!) })
    expect(sent()).toEqual([])
    type('Address to listen on', '  ')
    expect(saveButton().disabled).toBe(true)
    type('Address to listen on', '192.0.2.7')
    expect(text()).not.toContain('Type the address to listen on.')
    await save()
    expect(sent()).toEqual([{ network: { ...CLOSED, host: '192.0.2.7' } }])
  })

  it('an empty address does not outlive the choice that needed it', async () => {
    await open()
    fireEvent.click(reach())
    fireEvent.click(choice(ONE))
    fireEvent.click(reach())
    expect(text()).not.toContain('Type the address to listen on.')
    expect(saveButton().disabled).toBe(true)
  })

  it('with a certificate, every network means Tailscale only, and says so', async () => {
    const WITH_CERT = 'With a certificate, other devices reach this computer over Tailscale only.'
    await open({ over: { network: OPEN } })
    expect(text()).not.toContain(WITH_CERT)
    type('Certificate file', '/c.crt')
    expect(text()).not.toContain(WITH_CERT)
    type('Key file', '/c.key')
    expect(text()).toContain(WITH_CERT)
    fireEvent.click(choice(TAILSCALE))
    expect(text()).not.toContain(WITH_CERT)
  })

  it('a saved :: is every network, keeps its value and warns as much', async () => {
    const wild = { ...OPEN, host: '::' }
    const { sent } = await open({ over: { network: wild } })
    expect(choice(EVERY).checked).toBe(true)
    expect(screen.queryByLabelText('Address to listen on')).toBeNull()
    expect(text()).toContain(NOT_ENCRYPTED)
    fireEvent.click(choice(TAILSCALE))
    fireEvent.click(choice(EVERY))
    expect(saveButton().disabled).toBe(true)
    type('Allowed host names', 'other')
    await save()
    expect(sent()).toEqual([{ network: { ...wild, allowed_hosts: ['other'] } }])
  })

  it.each(['0.0.0.0', '::'])('%s typed as one address is warned about as every network', async host => {
    await open({ over: { network: { ...OPEN, host: '192.0.2.7' } } })
    type('Address to listen on', host)
    expect(text()).toContain(NOT_ENCRYPTED)
  })

  it('follows Tailscale while the dialog is open', async () => {
    const { refresh, state } = await open({ over: { network: { ...OPEN, host: 'tailscale' }, tailscale: null } })
    expect(text()).toContain(NOT_CONNECTED)
    state.machine.tailscale = '100.64.0.7'
    act(refresh)
    expect(text()).not.toContain(NOT_CONNECTED)
    state.machine.tailscale = null
    act(refresh)
    expect(text()).toContain(NOT_CONNECTED)
  })

  it('with Tailscale connected, says nothing of the kind', async () => {
    await open({ over: { network: { ...OPEN, host: 'tailscale' } } })
    expect(text()).not.toContain(NOT_CONNECTED)
  })

  it('off listens on this computer only, and says that https goes with it', async () => {
    const tls = { ...OPEN, tls_cert: '/c.crt', tls_key: '/c.key' }
    const { sent } = await open({ over: { network: tls } })
    expect(reach().checked).toBe(true)
    expect(text()).not.toContain('removes the certificate')
    fireEvent.click(reach())
    expect(text()).toContain('removes the certificate')
    await save()
    expect(sent()).toEqual([{ network: { ...CLOSED, allowed_hosts: ['my-box'] } }])
  })

  it('off names the repos that stay open, before saving and afterwards', async () => {
    await open({ over: { network: OPEN, open_by_themselves: ['my-app', 'website'] } })
    expect(text()).not.toContain('my-app')
    fireEvent.click(reach())
    expect(text()).toMatch(/still reach these repos.*my-app, website/)
    expect(text()).toContain('Only this computer can open this page and the repos without an address of their own')
    expect(text()).toContain('Use this machine\'s address')
    await save()
    expect(text()).toContain('Saved')
    expect(text()).toContain('my-app, website')
  })

  it('that is off already names one, and none where there is none', async () => {
    await open({ over: { open_by_themselves: ['my-app'] } })
    expect(text()).toMatch(/still reach this repo.*my-app/)
    fireEvent.click(reach())
    expect(text()).not.toContain('my-app')
  })

  it('without a terminal password, says what other devices cannot do and how to set one', async () => {
    await open({ over: { terminal_password: false } })
    expect(text()).not.toContain('eyeball terminal-password')
    fireEvent.click(reach())
    expect(text()).toContain('cannot approve devices, or start or stop anything')
    expect(text()).toContain('eyeball terminal-password')
  })

  it('with one, says nothing about it', async () => {
    await open({ over: { network: OPEN } })
    expect(text()).not.toContain('eyeball terminal-password')
  })

  it('on one address without a certificate, says that the connection is not encrypted', async () => {
    await open({ over: { network: { ...OPEN, host: '192.0.2.7' } } })
    expect(text()).toContain('not encrypted by Eyeball itself')
    expect(text()).toContain('Tailscale')
    type('Certificate file', '/c.crt')
    type('Key file', '/c.key')
    expect(text()).not.toContain('not encrypted')
  })

  it('an address of its own is shown and survives other changes, off and on again', async () => {
    const own = { ...OPEN, host: '192.0.2.7' }
    const { sent } = await open({ over: { network: own } })
    expect(field('Address to listen on').value).toBe('192.0.2.7')
    fireEvent.click(reach())
    fireEvent.click(reach())
    expect(field('Address to listen on').value).toBe('192.0.2.7')
    expect(saveButton().disabled).toBe(true)
    type('Allowed host names', 'other')
    await save()
    expect(sent()).toEqual([{ network: { ...own, allowed_hosts: ['other'] } }])
  })

  it('takes host names by line or comma, without the blanks', async () => {
    const { sent } = await open()
    type('Allowed host names', ' my-box , \n\n my-box.example.ts.net\n')
    await save()
    expect(sent()).toEqual([
      { network: { ...CLOSED, allowed_hosts: ['my-box', 'my-box.example.ts.net'] } }])
  })

  it.each(['127.0.0.2', '::1', '127.0.0.1'])('the field stays while %s is typed, and says what that means', async host => {
    await open({ over: { network: { ...OPEN, host: '192.0.2.7' } } })
    type('Address to listen on', host)
    expect(field('Address to listen on').value).toBe(host)
    expect(reach().checked).toBe(true)
    expect(text()).toContain('an address of this computer only')
    type('Address to listen on', '::1234')
    expect(text()).not.toContain('an address of this computer only')
  })

  it('from another device, warns before saving that this page may be lost', async () => {
    await open({ over: { network: OPEN }, page: ELSEWHERE })
    expect(text()).not.toContain('no longer be reachable')
    fireEvent.click(screen.getByLabelText('Terminal'))
    expect(text()).not.toContain('no longer be reachable')
    fireEvent.click(reach())
    expect(text()).toContain('After the restart, this page may no longer be reachable from this device.')
  })

  it('on the machine itself there is nothing to lose', async () => {
    await open({ over: { network: OPEN } })
    fireEvent.click(reach())
    expect(text()).not.toContain('no longer be reachable')
  })
})

describe('terminal, voice and PATH', () => {
  it('sends only what was changed', async () => {
    const { sent } = await open()
    fireEvent.click(screen.getByLabelText('Terminal'))
    await save()
    type('PATH', '/my/bin:/usr/bin\n')
    await save()
    expect(sent()).toEqual([{ terminal: true }, { service_path: '/my/bin:/usr/bin' }])
  })

  it('without a saved PATH, says so instead of showing an empty one', async () => {
    await open({ over: { service_path: null } })
    expect(text()).toContain('None is saved')
    expect(field('PATH').value).toBe('')
  })

  it('a PATH that cannot be read is not offered as an empty one', async () => {
    await open({ over: { service_path: null, service_path_problem: 'cannot read service.env' } })
    expect(text()).toContain('cannot read service.env')
    expect(text()).not.toContain('None is saved')
    expect(screen.queryByLabelText('PATH')).toBeNull()
  })

  it('says what voice still needs', async () => {
    await open({ over: { voice_service: 'not_set_up' } })
    expect(text()).toContain(
      'Voice needs the transcribe service. Run `eyeball voice-setup` on this machine.'.replaceAll('`', ''))
    expect(text()).not.toContain('Voice needs the terminal.')
    fireEvent.click(screen.getByLabelText('Voice'))
    expect(text()).toContain('Voice needs the terminal.')
    fireEvent.click(screen.getByLabelText('Terminal'))
    expect(text()).not.toContain('Voice needs the terminal.')
  })

  it('says when the voice settings cannot be used', async () => {
    await open({ over: { voice_service: 'invalid' } })
    expect(text()).toContain('eyeball voice-setup')
  })
})

describe('saving', () => {
  it('a refusal shows the reason and keeps what was typed', async () => {
    await open({ save: () => answer(422, { detail: "'my box' is not a host name" }) })
    type('Allowed host names', 'my box')
    await save()
    expect(screen.getByRole('alert').textContent).toBe("'my box' is not a host name")
    expect(field('Allowed host names').value).toBe('my box')
    expect(text()).not.toContain('Saved')
    expect(saveButton().disabled).toBe(false)
  })

  it('then says what needs a restart, and restarts nothing by itself', async () => {
    const { sent, onRestarting, onChanged } = await open({
      machine: { restart_needed: true },
      repos: [aRepo({ restart_needed: true }), aRepo({ slug: 'website', name: 'website' })],
    })
    expect(text()).not.toContain('Restart to apply')
    fireEvent.click(reach())
    await save()
    expect(onChanged).toHaveBeenCalled()
    expect(text()).toContain('Restart to apply')
    expect(text()).toContain('my-app')
    expect(text()).not.toContain('website')
    expect(sent()).toHaveLength(1)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Restart the manager' })) })
    expect(sent()).toHaveLength(2)
    expect(onRestarting).toHaveBeenCalledOnce()
  })

  it('offers no restart where none is needed', async () => {
    await open()
    fireEvent.click(screen.getByLabelText('Terminal'))
    await save()
    expect(text()).toContain('Saved')
    expect(text()).not.toContain('Restart to apply')
  })

  it('does not take an old list for an answer about restarts', async () => {
    const { refresh } = await open({ unreachable: true })
    fireEvent.click(screen.getByLabelText('Terminal'))
    await save()
    expect(text()).toContain('Saved')
    expect(text()).toContain('could not be checked')
    act(refresh)
    expect(text()).not.toContain('could not be checked')
  })

  it('that meets the lock asks for the password once and is sent again once', async () => {
    const complaints = vi.spyOn(console, 'error').mockImplementation(() => {})
    let unlocked = false
    const saves = vi.fn(() => unlocked
      ? answer(200, settings({ terminal: true })) : answer(403, { detail: 'x', locked: true }))
    await open({ save: saves, unlock: () => { unlocked = true; return answer(200, { token: null }) } })
    fireEvent.click(screen.getByLabelText('Terminal'))
    await save()
    const password = screen.getAllByLabelText('terminal password')
    expect(password).toHaveLength(1)
    expect(password[0].closest('.settings')).toBeNull()
    fireEvent.change(password[0], { target: { value: 'pw' } })
    await act(async () => { fireEvent.submit(password[0].closest('form')!) })
    expect(saves).toHaveBeenCalledTimes(2)
    expect(text()).toContain('Saved')
    expect(complaints.mock.calls).toEqual([])
    complaints.mockRestore()
  })

  it('cannot be closed under way, and neither Escape nor a click beside it drops what was typed', async () => {
    const slow = later<Response>()
    const { onClose } = await open({ save: () => slow.promise })
    const beside = () => fireEvent.click(screen.getByRole('dialog').parentElement!)
    const escape = () => fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.click(screen.getByLabelText('Terminal'))
    beside()
    escape()
    expect(onClose).not.toHaveBeenCalled()
    await save()
    escape()
    expect(onClose).not.toHaveBeenCalled()
    await act(async () => slow.resolve(answer(200, settings({ terminal: true }))))
    beside()
    expect(onClose).toHaveBeenCalledOnce()
  })
})

it('asks for the terminal password first where it is needed', async () => {
  let unlocked = false
  serve({
    'GET /api/settings': () => unlocked ? answer(200, settings()) : answer(403, { detail: 'x', locked: true }),
    'POST /api/terminal/unlock': () => { unlocked = true; return answer(200, { token: null }) },
  })
  render(<MachineSettings list={{ machine: aMachine(), repos: [] }} onChanged={async () => {}}
    onRestarting={() => {}} onClose={() => {}} />)
  fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
  fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
  expect(await screen.findByRole('switch')).toBeTruthy()
})
