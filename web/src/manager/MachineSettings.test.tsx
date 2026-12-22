import { act, fireEvent, render, screen } from '@testing-library/react'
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
  network: CLOSED, terminal: false, voice: false, service_path: '/usr/bin',
  voice_service: 'ready', terminal_password: true, ...over,
})

interface Setup {
  over?: Partial<Settings>
  save?: Parameters<typeof serve>[0][string]
  machine?: Partial<Machine>
  repos?: Repo[]
  page?: URL
}

async function open({ over, save, machine, repos = [], page = HERE }: Setup = {}) {
  const now = settings(over)
  const calls = serve({
    'GET /api/settings': () => answer(200, now),
    'PUT /api/settings': save ?? (({ body }) => answer(200, { ...now, ...(body as object) })),
    'POST /api/restart': () => answer(202, { ok: true }),
  })
  const props = {
    list: { machine: aMachine(machine), repos }, page,
    onChanged: vi.fn(async () => {}), onRestarting: vi.fn(), onClose: vi.fn(),
  }
  render(<MachineSettings {...props} />)
  await screen.findByRole('switch')
  return { ...props, sent: () => calls.filter(c => c.method !== 'GET').map(c => c.body) }
}
const reach = () => screen.getByRole<HTMLInputElement>('switch', { name: 'Reach from other devices' })
const field = (name: string) => screen.getByLabelText<HTMLInputElement>(name)
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } })
const saveButton = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })
const save = () => act(async () => { fireEvent.click(saveButton()) })
const text = () => screen.getByRole('dialog').textContent

describe('reach from other devices', () => {
  it('on listens on every address, and only that is sent', async () => {
    const { sent } = await open()
    expect(reach().checked).toBe(false)
    expect(saveButton().disabled).toBe(true)
    fireEvent.click(reach())
    await save()
    expect(sent()).toEqual([{ network: { ...CLOSED, host: '0.0.0.0' } }])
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

  it('without a certificate, says that the connection is not encrypted', async () => {
    await open({ over: { network: OPEN } })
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

  it('cannot be closed under way, and a click beside it does not drop what was typed', async () => {
    const slow = later<Response>()
    const { onClose } = await open({ save: () => slow.promise })
    const beside = () => fireEvent.click(screen.getByRole('dialog').parentElement!)
    fireEvent.click(screen.getByLabelText('Terminal'))
    beside()
    expect(onClose).not.toHaveBeenCalled()
    await save()
    fireEvent.keyDown(window, { key: 'Escape' })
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
