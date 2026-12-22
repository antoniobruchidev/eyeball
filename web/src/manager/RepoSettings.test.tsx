import { act, createEvent, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RepoSettings } from './RepoSettings'
import { answer, aRepo, serve } from './testSupport'
import type { MachineSettings, Repo, RepoSettings as Settings } from './types'

afterEach(() => { vi.unstubAllGlobals() })

const CLOSED = { host: '127.0.0.1', allowed_hosts: [], tls_cert: null, tls_key: null }
const OPEN = { host: '0.0.0.0', allowed_hosts: ['my-box'], tls_cert: null, tls_key: null }
const SECRET = 's3cret-value'

interface Setup {
  over?: Partial<Settings>
  machine?: Partial<MachineSettings>
  repo?: Partial<Repo>
  refuse?: string
  page?: URL
  unreachable?: boolean
  locked?: boolean
  tailscale?: string | null
}

async function open({ over, machine, repo, refuse, page = new URL('http://127.0.0.1/'), unreachable, locked, tailscale }: Setup = {}) {
  let now: Settings = {
    tester: false, probe: false, terminal: null, voice: null, network: null, env_names: [], ...over,
  }
  const calls = serve({
    'GET /api/settings': () => answer(200, {
      network: CLOSED, open_by_themselves: [], terminal: true, voice: false, service_path: null, service_path_problem: null,
      voice_service: 'ready', terminal_password: true, tailscale: '100.64.0.7', ...machine,
    } satisfies MachineSettings),
    'GET /api/repos/my-app/settings': () => answer(200, now),
    'PUT /api/repos/my-app/settings': ({ body }) => {
      if (locked) return answer(403, { detail: 'x', locked: true })
      if (refuse) return answer(422, { detail: refuse })
      const { env_set = {}, env_remove = [], ...rest } = body as
        Partial<Settings> & { env_set?: object; env_remove?: string[] }
      const kept = now.env_names.filter(n => !env_remove.includes(n))
      now = { ...now, ...rest, env_names: [...new Set([...kept, ...Object.keys(env_set)])] }
      return answer(200, now)
    },
    'POST /api/terminal/unlock': () => { locked = false; return answer(200, { token: null }) },
  })
  let refresh!: () => void
  const onChanged = vi.fn(async () => { if (!unreachable) refresh() })
  function Page() {
    const [row, setRow] = useState(() => aRepo(repo))
    refresh = () => setRow(aRepo(repo))
    return <RepoSettings repo={row} tailscale={tailscale} onChanged={onChanged} onClose={() => {}} page={page} />
  }
  render(<Page />)
  await screen.findByLabelText('Terminal')
  return { calls, onChanged, sent: () => calls.filter(c => c.method === 'PUT').map(c => c.body) }
}
const field = (name: string) => screen.getByLabelText<HTMLInputElement>(name)
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } })
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const save = () => act(async () => { press('Save') })
const text = () => screen.getByRole('dialog').textContent

describe('terminal and voice', () => {
  it('can follow the machine, whose setting is shown, or not', async () => {
    const { sent } = await open()
    const options = [...(field('Terminal') as unknown as HTMLSelectElement).options].map(o => o.text)
    expect(options).toEqual(["Use this machine's setting (on)", 'On', 'Off'])
    expect(text()).toContain("Use this machine's setting (off)")
    type('Terminal', 'off')
    await save()
    type('Terminal', 'machine')
    type('Voice', 'on')
    await save()
    expect(sent()).toEqual([{ terminal: false }, { terminal: null, voice: true }])
  })

  it('voice without the terminal says so, whoever turned it off', async () => {
    await open({ over: { voice: true } })
    expect(text()).not.toContain('Voice needs the terminal.')
    type('Terminal', 'off')
    expect(text()).toContain('Voice needs the terminal.')
  })
})

describe('tester and probe', () => {
  it('have no effect on a repo for this machine only', async () => {
    const { sent } = await open()
    expect(text()).not.toContain('no effect')
    fireEvent.click(field('Testers'))
    expect(text()).toContain('no effect until the repo can be reached from other devices')
    fireEvent.click(field("Use this machine's address"))
    fireEvent.click(field('Reach from other devices'))
    expect(text()).not.toContain('no effect')
    await save()
    expect(sent()).toEqual([{ tester: true, network: { ...CLOSED, host: 'tailscale' } }])
  })

  it('have one where the machine can be reached', async () => {
    await open({ over: { probe: true }, machine: { network: OPEN } })
    expect(field('Probe').checked).toBe(true)
    expect(text()).not.toContain('no effect')
  })
})

describe('address', () => {
  it("Use this machine's address clears the repo's own", async () => {
    const { sent } = await open({ over: { network: { ...OPEN, host: '192.0.2.7' } } })
    expect(field("Use this machine's address").checked).toBe(false)
    expect(field('Address to listen on').value).toBe('192.0.2.7')
    fireEvent.click(field("Use this machine's address"))
    expect(screen.queryByLabelText('Address to listen on')).toBeNull()
    await save()
    expect(sent()).toEqual([{ network: null }])
  })

  it("one of its own starts from the machine's, and is saved even when equal to it", async () => {
    const { sent } = await open({ machine: { network: OPEN } })
    fireEvent.click(field("Use this machine's address"))
    expect(field('Allowed host names').value).toBe('my-box')
    await save()
    expect(sent()).toEqual([{ network: OPEN }])
  })

  it('of its own, turned on, starts from Tailscale only and says when that is not connected', async () => {
    const { sent } = await open({ machine: { tailscale: null } })
    fireEvent.click(field("Use this machine's address"))
    fireEvent.click(field('Reach from other devices'))
    expect(screen.getByRole<HTMLInputElement>('radio', { name: 'Tailscale only' }).checked).toBe(true)
    expect(text()).toContain('Tailscale is not connected, so other devices cannot reach this computer yet.')
    await save()
    expect(sent()).toEqual([{ network: { ...CLOSED, host: 'tailscale' } }])
  })

  it('cannot save one address without one', async () => {
    const { sent } = await open()
    fireEvent.click(field("Use this machine's address"))
    fireEvent.click(field('Reach from other devices'))
    fireEvent.click(screen.getByRole('radio', { name: 'One address' }))
    expect(text()).toContain('Type the address to listen on.')
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Save' }).disabled).toBe(true)
    fireEvent.click(field("Use this machine's address"))
    expect(text()).not.toContain('Type the address to listen on.')
    await save()
    expect(sent()).toEqual([])
  })

  it('takes what it knows about Tailscale from the page, which keeps asking', async () => {
    await open({ over: { network: { ...OPEN, host: 'tailscale' } }, tailscale: null })
    expect(text()).toContain('Tailscale is not connected, so other devices cannot reach this computer yet.')
  })

  it('from another device, warns that the repo may be lost to it', async () => {
    await open({ machine: { network: OPEN }, page: new URL('http://my-box:7307/') })
    fireEvent.click(field("Use this machine's address"))
    fireEvent.click(field('Reach from other devices'))
    expect(text()).toContain('After the restart, my-app may no longer be reachable from this device.')
  })
})

describe('environment', () => {
  it('shows names only', async () => {
    await open({ over: { env_names: ['API_KEY', 'PEM'] } })
    expect(screen.getAllByRole('listitem').map(li => li.firstChild!.textContent)).toEqual(['API_KEY', 'PEM'])
    const value = field('Value')
    expect([value.type, value.autocomplete, value.value]).toEqual(['password', 'off', ''])
  })

  it('adds a variable, sends its value once and forgets it', async () => {
    const said = (['log', 'info', 'warn', 'error', 'debug'] as const).map(m => vi.spyOn(console, m))
    const { calls, sent } = await open()
    type('Name', ' API_KEY ')
    type('Value', SECRET)
    await save()
    expect(sent()).toEqual([{ env_set: { API_KEY: SECRET } }])
    expect(calls.some(c => c.url.includes(SECRET))).toBe(false)
    expect([field('Name').value, field('Value').value]).toEqual(['', ''])
    expect(screen.getByText('API_KEY')).toBeTruthy()
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(said.flatMap(s => s.mock.calls)).toEqual([])
    type('Name', 'B')
    type('Value', '2')
    await save()
    expect(sent()[1]).toEqual({ env_set: { B: '2' } })
  })

  it('removes a variable only when saved, and can still keep it before', async () => {
    const { sent } = await open({ over: { env_names: ['API_KEY', 'PEM'] } })
    press('Remove API_KEY')
    press('Remove PEM')
    expect(text()).toContain('Removed when you save')
    press('Keep PEM')
    expect(sent()).toEqual([])
    await save()
    expect(sent()).toEqual([{ env_remove: ['API_KEY'] }])
    expect(screen.queryByText('API_KEY')).toBeNull()
  })

  it('changing one means typing a new value', async () => {
    const { sent } = await open({ over: { env_names: ['API_KEY'] } })
    press('Change API_KEY')
    expect(field('Name').value).toBe('API_KEY')
    expect(document.activeElement).toBe(field('Value'))
    await save()
    expect(screen.getByRole('alert').textContent).toBe('Type a value for API_KEY.')
    type('Value', SECRET)
    await save()
    expect(sent()).toEqual([{ env_set: { API_KEY: SECRET } }])
  })

  it('Change on another one keeps what is half typed', async () => {
    const { sent } = await open({ over: { env_names: ['API_KEY', 'PEM'] } })
    press('Change API_KEY')
    press('Change PEM') // nothing typed yet
    expect(field('Name').value).toBe('PEM')
    type('Value', SECRET)
    press('Change API_KEY')
    expect([field('Name').value, field('Value').value]).toEqual(['PEM', SECRET])
    expect(screen.getByRole('alert').textContent).toBe('Save or clear PEM first.')
    press('Change PEM')
    expect(field('Value').value).toBe(SECRET)
    type('Name', 'NEW_ONE')
    type('Value', '')
    press('Change API_KEY')
    expect(field('Name').value).toBe('NEW_ONE')
    expect(sent()).toEqual([])
  })

  it('a value without a name is not sent', async () => {
    const { sent } = await open()
    type('Value', SECRET)
    await save()
    expect(screen.getByRole('alert').textContent).toBe('Type the name of the variable.')
    expect(sent()).toEqual([])
  })

  it('a refused name shows what the server says and keeps the rest', async () => {
    await open({ refuse: 'HOME cannot be set for a repo' })
    type('Name', 'HOME')
    type('Value', '/x')
    await save()
    expect(screen.getByRole('alert').textContent).toBe('HOME cannot be set for a repo')
    expect([field('Name').value, field('Value').value]).toEqual(['HOME', '/x'])
  })

  it('does not take a value with line breaks, which the field would drop unseen', async () => {
    await open()
    const paste = createEvent.paste(field('Value'), { clipboardData: { getData: () => 'a\nb' } })
    fireEvent(field('Value'), paste)
    expect(paste.defaultPrevented).toBe(true)
    expect(screen.getByRole('alert').textContent).toContain('line breaks')
  })
})

describe('after saving', () => {
  it.each([
    [{ restart_needed: true }, 'Restart to apply'],
    [{ state: 'stopped' }, 'next start'],
    [{ state: 'running_elsewhere' }, 'started in a terminal'],
  ] as const)('%o: says when the settings count (%s)', async (repo, says) => {
    await open({ repo })
    expect(text()).not.toContain('Saved')
    fireEvent.click(field('Testers'))
    await save()
    expect(text()).toContain('Saved')
    expect(text()).toContain(says)
  })

  it('does not take an old row for an answer about the restart', async () => {
    await open({ unreachable: true })
    fireEvent.click(field('Testers'))
    await save()
    expect(text()).toContain('could not be checked')
  })

  it('one password prompt, outside the form, and one more try', async () => {
    const complaints = vi.spyOn(console, 'error').mockImplementation(() => {})
    const { sent } = await open({ locked: true })
    type('Name', 'API_KEY')
    type('Value', SECRET)
    await save()
    const password = screen.getByLabelText('terminal password')
    expect(password.closest('.settings')).toBeNull()
    fireEvent.change(password, { target: { value: 'pw' } })
    await act(async () => { fireEvent.submit(password.closest('form')!) })
    expect(sent()).toEqual([{ env_set: { API_KEY: SECRET } }, { env_set: { API_KEY: SECRET } }])
    expect(text()).toContain('Saved')
    expect(complaints.mock.calls).toEqual([])
    complaints.mockRestore()
  })
})
