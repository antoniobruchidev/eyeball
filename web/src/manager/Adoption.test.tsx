import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { lock } from '../lib/terminalLock'
import { ManagerApp } from './ManagerApp'
import { aMachine, anAdoption, answer, aRepo, aService, later, serve } from './testSupport'
import type { Adoption, Network, OldService } from './types'

beforeEach(() => { vi.useFakeTimers(); localStorage.clear() })
afterEach(() => { lock(); vi.useRealTimers(); vi.unstubAllGlobals() })

const WAIT = 'ExecStartPre: runs /usr/bin/tailscale before it starts with arguments, see the unit file'
const NOTE = 'The repo manager waits for Tailscale by itself.'
const OPEN: Network = {
  host: '0.0.0.0', allowed_hosts: ['my-box.example.ts.net'], tls_cert: '/home/me/box.crt', tls_key: '/home/me/box.key',
}
const CLOSED: Network = { host: '127.0.0.1', allowed_hosts: [], tls_cert: null, tls_key: null }

const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
/** Long enough for a question to have been read. */
const settle = () => pass(500)
const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>('button', { name })
const noButton = (name: string | RegExp) => expect(screen.queryByRole('button', { name })).toBeNull()
const tick = (name: string | RegExp) => screen.getByRole<HTMLInputElement>('checkbox', { name })
const dialog = () => screen.getByRole('dialog')
const text = () => dialog().textContent
const question = () => screen.queryByRole('group', { name: /^Adopt .*\?$/ })
const service = (name: string) => screen.getByRole('listitem', { name })
/** As a browser does, which gives the focus to what is pressed. */
const click = async (name: string | RegExp) => { button(name).focus(); fireEvent.click(button(name)); await pass(0) }
const ticks = () => within(dialog()).queryAllByRole('checkbox')
const asked = (url = '/api/adoption') => vi.mocked(fetch).mock.calls
  .filter(([to, init]) => to === url && (init?.method ?? 'GET') === 'GET').length

const SEVERAL = ['my-app', 'website', 'blog']
const several = (over: Partial<OldService> = {}) => SEVERAL.map(slug => aService(slug, { drops: [WAIT], ...over }))

/** The page, with a manager whose answer the test changes through `now`. */
async function open(first: Partial<Adoption>, routes: Parameters<typeof serve>[0] = {}) {
  const server = { now: anAdoption(first) }
  const calls = serve({
    'GET /api/repos': () => answer(200, { machine: aMachine(), repos: [aRepo({ slug: 'old', name: 'old' })] }),
    'GET /api/adoption': () => answer(200, server.now),
    'GET /api/settings': () => answer(200, { network: CLOSED }),
    'POST /api/adoption': ({ body }) => {
      const [running, ...waiting] = (body as { units: string[] }).units
      server.now = { ...server.now, busy: true, running, waiting, results: {} }
      return answer(202, { ok: true })
    },
    ...routes,
  })
  const page = render(<ManagerApp />)
  await pass(0)
  return {
    ...page, server,
    change: (over: Partial<Adoption>) => { server.now = { ...server.now, ...over } },
    sent: () => calls.filter(c => c.method === 'POST' && c.url === '/api/adoption').map(c => c.body),
  }
}

async function review(first: Partial<Adoption>, routes?: Parameters<typeof serve>[0]) {
  const page = await open(first, routes)
  await click('Review')
  return page
}

describe('the banner', () => {
  it('says how many there are, and opens the screen', async () => {
    await open({ units: Array.from({ length: 10 }, (_, i) => aService(`app-${i}`)) })
    expect(screen.getByText('10 existing Eyeball services found')).toBeTruthy()
    await click('Review')
    expect(screen.getByRole('dialog', { name: 'Existing services' })).toBeTruthy()
  })

  it('is not there without any', async () => {
    await open({ manager_service: { ready: false, message: 'moving a service needs systemd', command: null } })
    expect(screen.queryByText(/existing Eyeball service/i)).toBeNull()
    noButton('Review')
  })

  it('a list that cannot be read is a problem, not an empty list', async () => {
    await open({ units_error: 'systemd does not answer' })
    expect(screen.getByText(/could not be read.*systemd does not answer/)).toBeTruthy()
    await click('Review')
    expect(text()).toContain('systemd does not answer')
    expect(text()).not.toContain('No existing')
  })

  it('stays away once dismissed, until there are others', async () => {
    const { unmount } = await open({ units: [aService()] })
    expect(screen.getByText('1 existing Eyeball service found')).toBeTruthy()
    await click('Not now')
    noButton('Review')
    expect(document.activeElement).toBe(screen.getByRole('heading', { level: 1 }))
    unmount()
    const again = await open({ units: [aService('my-app', { sessions: 4 })] })
    noButton('Review')
    again.change({ units: [aService(), aService('website')] })
    await pass(30_000)
    expect(button('Review')).toBeTruthy()
  })

  it('the settings lead back to the screen', async () => {
    await open({ units: [aService()] }, { 'GET /api/settings': () => answer(200, {
      network: CLOSED, terminal: false, voice: false, service_path: null, service_path_problem: null,
      voice_service: 'ready', terminal_password: true,
    }) })
    await click('Not now')
    await click('Settings')
    await click('Review existing services')
    expect(screen.getByRole('dialog', { name: 'Existing services' })).toBeTruthy()
  })
})

describe('each service', () => {
  it('shows its folder, ports, options, variable names and unit file', async () => {
    await review({ units: [aService('my-app', {
      env_names: ['API_TOKEN', 'NODE_ENV'],
      repo: { ...aService().repo, voice: true, tester: true, probe: true },
    })] })
    const shown = service('my-app').textContent
    for (const part of [
      '/home/me/code/my-app', '7327 and 7328', 'starts with the machine', 'terminal', 'voice', 'testers', 'probe',
      'API_TOKEN, NODE_ENV', '/home/me/.config/systemd/user/eyeball@.service',
    ]) expect(shown).toContain(part)
  })

  it('a blocked one says why and cannot be adopted', async () => {
    await review({ units: [
      aService('my-app', { blocked: 'it runs as another user (User)', drops: ['Nice=5: gone'], ports: [0, 0] }),
      aService('website'),
    ] })
    expect(service('my-app').textContent).toContain('it runs as another user (User)')
    expect(service('my-app').textContent).not.toContain('0 and 0')
    noButton('Adopt my-app')
    expect(button('Adopt website')).toBeTruthy()
    // Nothing to accept for one that cannot move.
    expect(ticks()).toHaveLength(0)
  })

  it('two folders of the same name are told apart by their unit', async () => {
    const twin = { ...aService('api'), unit: 'other.service' }
    await review({ units: [aService('api'), twin] })
    expect(button('Adopt eyeball@api.service')).toBeTruthy()
    expect(button('Adopt other.service')).toBeTruthy()
  })
})

describe('what is lost', () => {
  it('one tick accepts a line for every service that has it; nothing is ticked before', async () => {
    const own = 'Nice=5: the manager\'s service does not have this setting'
    const units = several({ notes: [NOTE] })
    units[2] = { ...units[2], drops: [WAIT, own] }
    const { sent } = await review({ units })
    expect(ticks()).toHaveLength(2)
    expect(screen.getAllByText(NOTE)).toHaveLength(1)
    expect(tick(/ExecStartPre/).checked).toBe(false)
    expect(tick(/ExecStartPre/).closest('label')!.textContent).toContain('all 3 services')
    expect(tick(/Nice=5/).closest('label')!.textContent).toContain('blog')
    expect(button('Adopt all 3').disabled).toBe(true)
    expect(button('Adopt my-app').disabled).toBe(true)

    fireEvent.click(tick(/ExecStartPre/))
    expect(button('Adopt my-app').disabled).toBe(false)
    expect(button('Adopt blog').disabled).toBe(true)
    expect(button('Adopt all 3').disabled).toBe(true)

    fireEvent.click(tick(/Nice=5/))
    await click('Adopt all 3')
    await settle()
    await click('Adopt')
    expect(sent()).toEqual([{
      units: units.map(u => u.unit), confirm: false,
      accepted_drops: Object.fromEntries(units.map(u => [u.unit, u.drops])),
    }])
  })

  it('ticks belong to the text, and outlast the dialog', async () => {
    const { change } = await review({ units: [aService('my-app', { drops: [WAIT] })] })
    fireEvent.click(tick(/ExecStartPre/))
    await click('Close')
    await click('Review')
    expect(tick(/ExecStartPre/).checked).toBe(true)
    change({ units: [aService('my-app', { drops: [WAIT, 'Nice=5: gone'] })] })
    await pass(3000)
    expect(tick(/ExecStartPre/).checked).toBe(true)
    expect(tick(/Nice=5/).checked).toBe(false)
    expect(button('Adopt my-app').disabled).toBe(true)
  })
})

describe('the question', () => {
  it('for one repo: its sessions, what ends, and that its dashboard comes back', async () => {
    const { sent } = await review({ units: [aService('my-app', { sessions: 2 })] })
    await click('Adopt my-app')
    expect(sent()).toEqual([])
    const asks = question()!
    expect(document.activeElement).toBe(asks)
    expect(asks.textContent).toContain('Terminal sessions in this repo will end, including any Claude session.')
    expect(asks.textContent).toContain('my-app: 2 open terminal sessions')
    expect(asks.textContent).toContain('dashboard is gone for a moment and comes back on the same address')
    expect(asks.textContent).not.toContain('one repo first')
    fireEvent.click(within(asks).getByRole('button', { name: 'Adopt' }))
    await pass(0)
    expect(sent()).toEqual([]) // the second half of a double click
    await settle()
    await click('Adopt')
    expect(sent()).toMatchObject([{ units: ['eyeball@my-app.service'], confirm: true }])
  })

  it('for several: each with its sessions, and to try one first until one was moved', async () => {
    const units = [aService('my-app', { sessions: 1 }), aService('website', { sessions: null }), aService('blog')]
    const { change } = await review({ units })
    await click('Adopt all 3')
    const said = question()!.textContent
    expect(said).toContain('my-app: 1 open terminal session')
    expect(said).toContain('website: open terminal sessions cannot be told')
    expect(said).toContain('blog: no open terminal sessions')
    expect(said).toContain('one repo first')
    await click('Cancel')
    expect(question()).toBeNull()
    expect(document.activeElement).toBe(button('Adopt all 3'))
    change({ units: units.slice(1), results: { 'eyeball@my-app.service': { moved: true, message: null } } })
    await pass(3000)
    await click('Adopt all 2')
    expect(question()!.textContent).not.toContain('one repo first')
  })

  it('sessions the page did not know of are asked about, then confirmed', async () => {
    const { sent } = await review({ units: [aService()] }, {
      'POST /api/adoption': ({ body }) => (body as { confirm: boolean }).confirm
        ? answer(202, { ok: true }) : answer(409, { detail: 'x', sessions: 3 }),
    })
    await click('Adopt my-app')
    await settle()
    await click('Adopt')
    expect(question()!.textContent).toContain('3 open terminal sessions will end, including any Claude session.')
    await settle()
    await click('Adopt anyway')
    expect(sent()).toMatchObject([{ confirm: false }, { confirm: true }])
    expect(question()).toBeNull()
  })

  it('closes when what it asks about changes, and says so; not when only a session was opened', async () => {
    const { change } = await review({ units: [aService()] })
    await click('Adopt my-app')
    change({ units: [aService('my-app', { sessions: 1 })] })
    await pass(3000)
    expect(question()!.textContent).toContain('1 open terminal session')
    // Another text is another question.
    expect(document.activeElement).toBe(question())
    change({ units: [aService('my-app', { ports: [7337, 7338] })] })
    await pass(3000)
    expect(question()).toBeNull()
    expect(text()).toContain('has changed')
  })

  it('Escape does not close the dialog under it', async () => {
    await review({ units: [aService()] })
    await click('Adopt my-app')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(question()).toBeTruthy()
  })
})

describe('the settings they have in common', () => {
  const units = [aService(), aService('website')]
  const choice = () => tick(/Use these for the whole machine/)

  it('are not offered when there are none', async () => {
    await review({ units })
    expect(ticks()).toHaveLength(0)
  })

  it('are shown, start unticked, and are sent back as they came', async () => {
    const { sent } = await review({ units, common_network: OPEN })
    expect(choice().checked).toBe(false)
    for (const value of ['0.0.0.0', 'my-box.example.ts.net', '/home/me/box.crt', '/home/me/box.key']) {
      expect(text()).toContain(value)
    }
    expect(text()).not.toContain('will be replaced')
    fireEvent.click(choice())
    await click('Adopt my-app')
    expect(question()!.textContent).toContain('whole machine')
    await settle()
    await click('Adopt')
    expect(sent()).toMatchObject([{ use_for_machine: true, common_network: OPEN }])
  })

  it('unticked, are left out', async () => {
    const { sent } = await review({ units, common_network: OPEN })
    await click('Adopt my-app')
    await settle()
    await click('Adopt')
    expect(sent()[0]).not.toHaveProperty('use_for_machine')
    expect(sent()[0]).not.toHaveProperty('common_network')
  })

  it('say so when they replace others, or may', async () => {
    const now = { ...OPEN, host: '192.0.2.7' }
    const { unmount } = await review({ units, common_network: OPEN }, {
      'GET /api/settings': () => answer(200, { network: now }),
    })
    expect(text()).toContain('192.0.2.7')
    expect(text()).toContain('will be replaced')
    unmount()
    await review({ units, common_network: OPEN }, { 'GET /api/settings': () => answer(500, { detail: 'x' }) })
    expect(text()).toContain('will be replaced')
  })

  it('the tick goes when they change', async () => {
    const { change } = await review({ units, common_network: OPEN })
    fireEvent.click(choice())
    change({ common_network: { ...OPEN, host: '192.0.2.7' } })
    await pass(3000)
    expect(choice().checked).toBe(false)
  })
})

describe('a manager that cannot move them', () => {
  it('says what to run first, with a copy button, and offers no move', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    await review({ units: [aService(), aService('website')], manager_service: {
      ready: false, message: 'only a manager that starts with the machine; run this:', command: 'eyeball manager install',
    } })
    expect(text()).toContain('only a manager that starts with the machine')
    expect(button('Adopt all 2').disabled).toBe(true)
    expect(button('Adopt my-app').disabled).toBe(true)
    await click('Copy')
    expect(writeText).toHaveBeenCalledWith('eyeball manager install')
  })

  it('ready with a message is only a note', async () => {
    await review({ units: [aService()], manager_service: {
      ready: true, message: 'your repos wait until somebody logs in', command: 'loginctl enable-linger',
    } })
    expect(text()).toContain('your repos wait until somebody logs in')
    expect(text()).toContain('loginctl enable-linger')
    expect(button('Adopt my-app').disabled).toBe(false)
  })
})

describe('a move', () => {
  const [A, B, C] = SEVERAL.map(slug => `eyeball@${slug}.service`)
  const units = SEVERAL.map(slug => aService(slug))
  const results = () => screen.getByRole('list', { name: 'Results' })

  it('shows each result as it comes, refreshes the list, and is asked about every second', async () => {
    const { change } = await review({ units })
    await click('Adopt all 3')
    await settle()
    await click('Adopt')
    const live = screen.getByText(/1 of 3/).closest('[aria-live="polite"]')!
    expect(live.textContent).toContain(A)
    expect(dialog().contains(document.activeElement)).toBe(true)
    expect(document.activeElement).toBe(live)
    expect(service('my-app').textContent).toContain('being moved')
    expect(service('website').textContent).toContain('waiting')
    noButton(/^Adopt/)

    const before = asked()
    const lists = asked('/api/repos')
    change({
      units: units.slice(1), running: B, waiting: [C],
      results: { [A]: { moved: true, message: 'One thing is left:\nloginctl enable-linger' } },
    })
    await pass(1000)
    expect(asked()).toBe(before + 1)
    expect(asked('/api/repos')).toBeGreaterThan(lists)
    expect(live.textContent).toContain('2 of 3')
    expect(within(results()).getByRole('listitem').textContent).toContain('Moved')
    expect(within(results()).getByText(/One thing is left:\nloginctl enable-linger/, { normalizer: s => s })).toBeTruthy()

    change({
      units: [units[1]], busy: false, running: null, waiting: [],
      results: {
        ...results_({ [A]: null, [C]: null }),
        [B]: { moved: false, message: 'port 7327 is in use\nThe old service is as before.' },
      },
    })
    await pass(1000)
    const kept = within(results()).getAllByRole('listitem').find(li => li.textContent!.includes(B))!
    expect(kept.textContent).toContain('Kept the old service:')
    expect(kept.textContent).toContain('port 7327 is in use')
    expect(button('Adopt website').disabled).toBe(false)
    const idle = asked()
    await pass(2000)
    expect(asked()).toBe(idle)
  })

  const results_ = (all: Record<string, string | null>) =>
    Object.fromEntries(Object.entries(all).map(([unit, message]) => [unit, { moved: true, message }]))

  it('goes on with the dialog closed, and a page opened in the middle shows the same', async () => {
    await open({ units: units.slice(1), busy: true, running: B, waiting: [C], results: results_({ [A]: null }) })
    expect(screen.getByText(/Moving Eyeball services: 1 of 3 done/)).toBeTruthy()
    await click('Show')
    expect(text()).toContain('2 of 3')
    expect(service('blog').textContent).toContain('waiting')
    await click('Close')
    await click('Show')
    expect(within(results()).getByText(A)).toBeTruthy()
  })

  it('a manager that does not answer is not a move that failed', async () => {
    let up = true
    const busy = anAdoption({ units, busy: true, running: A, waiting: [B, C] })
    await open({}, { 'GET /api/adoption': () => { if (!up) throw new TypeError('x'); return answer(200, busy) } })
    await click('Show')
    up = false
    await pass(1000)
    expect(text()).toContain('Not connected')
    expect(text()).toContain('does not mean that a move failed')
    expect(text()).toContain('1 of 3')
    up = true
    await pass(1000)
    expect(text()).not.toContain('Not connected')
  })

  it('one that could not be undone stays on the page until it is gone', async () => {
    const problem = 'eyeball@my-app.service could not be put back.\nRun this in a terminal:\nsystemctl --user start x'
    const { change } = await open({
      units: units.slice(1), problem, results: { [A]: { moved: false, message: problem } },
    })
    const alert = screen.getByRole('alert')
    expect(alert.textContent).toBe(problem)
    await click('Review')
    expect(text()).toContain('could not be put back')
    expect(text()).not.toContain('Kept the old service')
    expect(button('Adopt website').disabled).toBe(true)
    await click('Close')
    change({ problem: null })
    await pass(3000)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a refusal is shown as the server words it', async () => {
    await review({ units }, { 'POST /api/adoption': () => answer(409, { detail: 'moved already;\nwait' }) })
    await click('Adopt my-app')
    await settle()
    await click('Adopt')
    expect(within(dialog()).getByRole('alert').textContent).toBe('moved already;\nwait')
  })

  it('all moved, with something left to do: the page still leads to it', async () => {
    const message = 'run this once:\nloginctl enable-linger'
    await open({ results: { [A]: { moved: true, message } } })
    expect(screen.getByText(/something left to do/)).toBeTruthy()
    await click('Review')
    expect(text()).toContain('loginctl enable-linger')
    await click('Close')
    await click('Not now')
    noButton('Review')
  })

  it('after the last one, closing leaves the focus on the page', async () => {
    const { change } = await review({ units: [units[0]] })
    change({ units: [], results: results_({ [A]: null }) })
    await pass(3000)
    noButton('Review')
    await click('Close')
    expect(document.activeElement).toBe(screen.getByRole('heading', { level: 1 }))
  })
})

describe('behind the terminal lock', () => {
  const HEADER = 'x-eyeball-terminal-unlock'
  const refusal = () => answer(403, { detail: 'the terminal is locked', locked: true })
  const typePassword = async () => {
    fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
    await click('Unlock')
  }

  /** A manager that ends every unlock when the test says so. */
  function gated(units: OldService[]) {
    const door = { token: 0 }
    const routes: Parameters<typeof serve>[0] = {
      'GET /api/adoption': ({ headers }) =>
        headers[HEADER] === `t${door.token}` ? answer(200, anAdoption({ units })) : refusal(),
      'POST /api/adoption': ({ headers }) =>
        headers[HEADER] === `t${door.token}` ? answer(202, { ok: true }) : refusal(),
      'POST /api/terminal/unlock': () => answer(200, { token: `t${door.token}` }),
      'POST /api/terminal/lock': () => answer(200, {}),
      'GET /api/settings': refusal,
    }
    return { door, routes }
  }

  it('asks once, not in a loop, and shows no banner it cannot know of', async () => {
    const { routes } = gated([aService()])
    await open({}, routes)
    await pass(120_000)
    expect(asked()).toBe(1)
    noButton('Review')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
  })

  it('the dialog asks for the password, then shows the services', async () => {
    const { door, routes } = gated([aService()])
    await open({}, routes)
    await click('Settings')
    await click('Review existing services')
    await typePassword()
    expect(service('my-app')).toBeTruthy()
    await click('Close')
    expect(screen.getByText('1 existing Eyeball service found')).toBeTruthy()
    // Locked again: what it knew, without the details.
    door.token = 1
    await pass(30_000)
    expect(screen.getByText('Existing Eyeball services were found')).toBeTruthy()
    await click('Review')
    expect(screen.getByLabelText('terminal password')).toBeTruthy()
    expect(screen.queryByRole('listitem', { name: 'my-app' })).toBeNull()
  })

  it('an unlock that ended between the question and the answer is asked for, and the move goes on', async () => {
    const { door, routes } = gated([aService()])
    const { sent } = await open({}, routes)
    await click('Settings')
    await click('Review existing services')
    await typePassword()
    await click('Adopt my-app')
    await settle()
    door.token = 1
    await click('Adopt')
    await pass(10_000) // the list is not asked for behind the prompt
    expect(document.querySelector('form form')).toBeNull()
    await typePassword()
    expect(sent()).toHaveLength(2)
    expect(service('my-app')).toBeTruthy()
  })
})

it('a move started from the page keeps one request under way at a time', async () => {
  const slow = later<Response>()
  let answers: () => Response | Promise<Response> = () => answer(200, anAdoption({ units: [aService()], busy: true }))
  await open({}, { 'GET /api/adoption': () => answers() })
  answers = () => slow.promise
  await pass(1000)
  const before = asked()
  await pass(5000)
  expect(asked()).toBe(before)
})
