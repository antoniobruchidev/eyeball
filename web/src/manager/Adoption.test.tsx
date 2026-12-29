import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { lock } from '../lib/terminalLock'
import { ManagerApp } from './ManagerApp'
import { aMachine, anAdoption, answer, aRepo, aResult, aService, later, serve } from './testSupport'
import type { Adoption, Network, OldService } from './types'

beforeEach(() => { vi.useFakeTimers(); localStorage.clear() })
afterEach(() => { lock(); vi.useRealTimers(); vi.unstubAllGlobals() })

const WAIT = 'ExecStartPre: runs /usr/bin/tailscale before it starts with arguments, see the unit file'
const NOTE = 'The repo manager waits for Tailscale by itself.'
const OPEN: Network = {
  host: '0.0.0.0', allowed_hosts: ['my-box.example.ts.net'], tls_cert: '/home/me/box.crt', tls_key: '/home/me/box.key',
}
const CLOSED: Network = { host: '127.0.0.1', allowed_hosts: [], tls_cert: null, tls_key: null }

/** The names of `eyeball@<name>.service`, by unit. */
const batchOf = (units: string[]) => Object.fromEntries(units.map(unit => [unit, unit.slice(8, -8)]))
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
      const { units } = body as { units: string[] }
      const [running, ...waiting] = units
      server.now = { ...server.now, busy: true, running, waiting, batch: batchOf(units) }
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
      network: CLOSED, open_by_themselves: [], terminal: false, voice: false, service_path: null, service_path_problem: null,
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
      units: units.map(u => u.unit), sessions: Object.fromEntries(units.map(u => [u.unit, 0])),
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
    expect(asks.textContent).toContain('Terminal sessions and chats in this repo will end, including any Claude session.')
    expect(asks.textContent).toContain('my-app: 2 open terminal sessions or chats')
    expect(asks.textContent).toContain('dashboard is gone for a moment and comes back on the same address')
    expect(asks.textContent).not.toContain('one repo first')
    expect(asks.textContent).toContain('checked again')
    fireEvent.click(within(asks).getByRole('button', { name: 'Adopt' }))
    await pass(0)
    expect(sent()).toEqual([]) // the second half of a double click
    await settle()
    await click('Adopt')
    expect(sent()).toMatchObject([{ units: ['eyeball@my-app.service'], sessions: { 'eyeball@my-app.service': 2 } }])
  })

  it('for several: each with its sessions, and to try one first until one was moved', async () => {
    const units = [aService('my-app', { sessions: 1 }), aService('website', { sessions: null }), aService('blog')]
    const { change, sent } = await review({ units })
    await click('Adopt all 3')
    const said = question()!.textContent
    expect(said).toContain('my-app: 1 open terminal session or chat')
    expect(said).toContain('website: open terminal sessions and chats cannot be told')
    expect(said).toContain('blog: no open terminal sessions or chats')
    expect(said).toContain('one repo first')
    expect(said).toContain('Each repo is checked again when its turn comes')
    await click('Cancel')
    expect(question()).toBeNull()
    expect(document.activeElement).toBe(button('Adopt all 3'))
    // One that was moved, though the last one was not.
    change({ units: units.slice(1), results: {
      'eyeball@my-app.service': aResult(), 'eyeball@blog.service': aResult('blog', { moved: false, message: 'x' }),
    } })
    await pass(3000)
    await click('Adopt all 2')
    expect(question()!.textContent).not.toContain('one repo first')
    await settle()
    await click('Adopt')
    expect(sent()).toMatchObject([{ sessions: { 'eyeball@website.service': null, 'eyeball@blog.service': 0 } }])
  })

  it('sessions the page did not know of are asked about, then confirmed', async () => {
    const [A, B] = ['eyeball@my-app.service', 'eyeball@website.service']
    const { sent } = await review({ units: [aService('my-app', { sessions: 1 }), aService('website')] }, {
      'POST /api/adoption': ({ body }) => (body as { sessions: Record<string, number> }).sessions[B] === 2
        ? answer(202, { ok: true }) : answer(409, { detail: 'x', sessions: 3, units: { [A]: 1, [B]: 2 } }),
    })
    await click('Adopt all 2')
    await settle()
    await click('Adopt')
    expect(question()!.textContent).toContain('3 open terminal sessions or chats will end, including any Claude session.')
    expect(question()!.textContent).toContain('website: 2 open terminal sessions or chats')
    await settle()
    await click('Adopt anyway')
    expect(sent()).toMatchObject([{ sessions: { [A]: 1, [B]: 0 } }, { sessions: { [A]: 1, [B]: 2 } }])
    expect(question()).toBeNull()
  })

  it('about sessions the page did not know of outlasts a poll that saw the manager look', async () => {
    const { change } = await review({ units: [aService(), aService('website')] }, {
      'POST /api/adoption': () => answer(409, { detail: 'x', sessions: 2, units: { 'eyeball@my-app.service': 2 } }),
    })
    for (const [name, yes] of [['Adopt my-app', 'Adopt anyway'], ['Adopt all 2', 'Adopt anyway']]) {
      await click(name)
      await settle()
      await click('Adopt')
      change({ busy: true })
      await pass(3000)
      noButton(yes)
      expect(text()).toContain('Checking Eyeball services')
      expect(document.body.textContent).not.toContain('0 of 0')
      change({ busy: false })
      await pass(3000)
      expect(question()!.textContent).toContain('2 open terminal sessions or chats will end')
      expect(button(yes)).toBeTruthy()
      await click('Cancel')
    }
  })

  it('closes, and says so, when others were moved meanwhile', async () => {
    const { change } = await review({ units: [aService()] })
    await click('Adopt my-app')
    change({ busy: true, running: 'eyeball@my-app.service', batch: batchOf(['eyeball@my-app.service']) })
    await pass(3000)
    change({ busy: false, running: null, batch: {}, units: [] })
    await pass(3000)
    expect(question()).toBeNull()
    expect(text()).toContain('has changed')
  })

  it('closes when what it asks about changes, and says so; not when only a session was opened', async () => {
    const { change } = await review({ units: [aService()] })
    await click('Adopt my-app')
    change({ units: [aService('my-app', { sessions: 1 })] })
    await pass(3000)
    expect(question()!.textContent).toContain('1 open terminal session or chat')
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

  it('cannot be chosen before it is known what they replace', async () => {
    const slow = later<Response>()
    let answers = () => slow.promise
    await review({ units, common_network: OPEN }, { 'GET /api/settings': () => answers() })
    expect(choice().disabled).toBe(true)
    await act(async () => slow.resolve(answer(500, { detail: 'x' })))
    expect(choice().disabled).toBe(true)
    expect(text()).toContain('could not be read')
    answers = async () => answer(200, { network: CLOSED })
    await click('Try again')
    expect(choice().disabled).toBe(false)
    expect(text()).not.toContain('could not be read')
  })

  it('what they replace is looked at again for the question', async () => {
    let now: Network = CLOSED
    let gate: Promise<unknown> = Promise.resolve()
    const { sent } = await review({ units, common_network: OPEN }, {
      'GET /api/settings': async () => { await gate; return now && answer(200, { network: now }) },
    })
    fireEvent.click(choice())
    now = { ...OPEN, host: '192.0.2.7' }
    const slow = later<void>()
    gate = slow.promise
    await click('Adopt my-app')
    await settle()
    expect(button('Adopt').disabled).toBe(true)
    await act(async () => slow.resolve())
    expect(question()!.textContent).toContain('192.0.2.7')
    await click('Adopt') // not read yet
    expect(sent()).toEqual([])
    await settle()
    await click('Adopt')
    expect(sent()).toMatchObject([{ use_for_machine: true }])
  })

  it('a question about them closes when what they replace cannot be read', async () => {
    let up = true
    await review({ units, common_network: OPEN }, {
      'GET /api/settings': () => up ? answer(200, { network: CLOSED }) : answer(500, { detail: 'x' }),
    })
    fireEvent.click(choice())
    up = false
    await click('Adopt my-app')
    expect(question()).toBeNull()
    expect(text()).toContain('has changed')
    expect(choice().checked).toBe(false)
  })

  it('say so when they replace others', async () => {
    const now = { ...OPEN, host: '192.0.2.7' }
    await review({ units, common_network: OPEN }, { 'GET /api/settings': () => answer(200, { network: now }) })
    expect(text()).toContain('192.0.2.7')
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
    expect(live.textContent).toContain('Moving my-app')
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
      results: { [A]: aResult('my-app', { message: 'One thing is left:\nloginctl enable-linger' }) },
    })
    await pass(1000)
    expect(asked()).toBe(before + 1)
    expect(asked('/api/repos')).toBeGreaterThan(lists)
    expect(live.textContent).toContain('2 of 3')
    // The name first, as everywhere else.
    expect(within(results()).getByRole('listitem').textContent).toMatch(/^my-app Moved[^]*eyeball@my-app\.service$/)
    expect(within(results()).getByText(/One thing is left:\nloginctl enable-linger/, { normalizer: s => s })).toBeTruthy()

    change({
      units: [units[1]], busy: false, running: null, waiting: [], batch: {},
      results: {
        [A]: aResult(), [C]: aResult('blog'),
        [B]: aResult('website', { moved: false, message: 'port 7327 is in use\nThe old service is as before.' }),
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

  it('goes on with the dialog closed, and a page opened in the middle shows the same', async () => {
    await open({
      units: units.slice(1), busy: true, running: B, waiting: [C], batch: batchOf([A, B, C]),
      // One of an earlier batch does not count.
      results: { [A]: aResult(), 'other.service': aResult('other') },
    })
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
    const busy = anAdoption({ units, busy: true, running: A, waiting: [B, C], batch: batchOf([A, B, C]) })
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

  it('one that has not begun is not counted', async () => {
    await open({ units, busy: true })
    expect(screen.getByText('Checking Eyeball services…')).toBeTruthy()
    expect(document.body.textContent).not.toContain('0 of 0')
  })

  it('one that could not be undone stays on the page until it is gone', async () => {
    const problem = 'eyeball@my-app.service could not be put back.\nRun this in a terminal:\nsystemctl --user start x'
    const { change } = await open({
      units: units.slice(1), problem, results: { [A]: aResult('my-app', { moved: false, message: problem }) },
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
    await open({ results: { [A]: aResult('my-app', { message }) } })
    expect(screen.getByText(/something left to do/)).toBeTruthy()
    await click('Review')
    expect(text()).toContain('loginctl enable-linger')
    await click('Close')
    await click('Not now')
    noButton('Review')
  })

  it('a failed batch is reported on the page, also if the services were dismissed', async () => {
    const { change } = await open({ units })
    await click('Not now')
    const kept = aResult('blog', { moved: false, message: 'x' })
    change({ units: [units[2]], results: { [A]: aResult(), [B]: aResult('website'), [C]: kept } })
    await pass(30_000)
    expect(screen.getByText('2 moved, 1 kept its old service')).toBeTruthy()
    await click('Not now')
    noButton('Review')
    // The same service, dismissed, fails once more.
    change({ results: { [C]: { ...kept, at: 2 } } })
    await pass(30_000)
    expect(screen.getByText('1 not moved: the old service was kept')).toBeTruthy()
    expect(button('Review')).toBeTruthy()
  })

  it('a batch that went well says so once, and what is still there', async () => {
    const { change, unmount } = await open({ units, results: { [A]: aResult() } })
    change({ units: units.slice(1) })
    await pass(30_000)
    expect(screen.getByText('1 service moved. 2 more existing Eyeball services found')).toBeTruthy()
    await click('Not now')
    noButton('Review')
    unmount()
    await open({ units: units.slice(1), results: { [A]: aResult() } })
    noButton('Review')
  })

  it('on the page, the progress is read out when it changes and not with every poll', async () => {
    const { change } = await open({ units })
    const live = screen.getByText('3 existing Eyeball services found').closest('[aria-live="polite"]')!
    change({ busy: true, running: A, waiting: [B, C], batch: batchOf([A, B, C]) })
    await pass(30_000)
    expect(live.textContent).toContain('0 of 3 done')
    const changes = vi.fn()
    const watch = new MutationObserver(changes)
    watch.observe(live, { childList: true, characterData: true, subtree: true })
    await pass(5000)
    expect(changes).not.toHaveBeenCalled()
    change({ running: B, waiting: [C] })
    await pass(1000)
    expect(changes).toHaveBeenCalled()
    expect(live.textContent).toContain('1 of 3 done')
    watch.disconnect()
  })

  it('after the last one, closing leaves the focus on the page', async () => {
    const { change } = await review({ units: [units[0]] })
    change({ units: [] }) // taken away by hand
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

  const MAYBE = 'Existing Eyeball services may be here. Unlock to see them.'

  it('from another device, says that services may be here, and unlocks', async () => {
    vi.stubGlobal('location', new URL('https://my-box.example.ts.net:7307/'))
    const { routes } = gated([aService()])
    await open({}, routes)
    expect(screen.getByText(MAYBE)).toBeTruthy()
    noButton('Not now')
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    await click('Unlock')
    // Submitted as a form: the banner under the dialog has an Unlock too.
    fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.submit(screen.getByLabelText('terminal password'))
    await pass(0)
    expect(service('my-app')).toBeTruthy()
    await click('Close')
    expect(screen.getByText('1 existing Eyeball service found')).toBeTruthy()
    expect(screen.queryByText(MAYBE)).toBeNull()
  })

  it.each(['127.0.0.1', '[::1]'])('on this computer (%s), says nothing of what it has not read', async host => {
    vi.stubGlobal('location', new URL(`http://${host}:7307/`))
    const { routes } = gated([aService()])
    await open({}, routes)
    expect(screen.queryByText(MAYBE)).toBeNull()
    noButton('Unlock')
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

describe('an unlock that ends during a move', () => {
  const A = 'eyeball@my-app.service'
  const setHidden = (hidden: boolean) => {
    Object.defineProperty(document, 'hidden', { value: hidden, configurable: true })
    act(() => { document.dispatchEvent(new Event('visibilitychange')) })
  }
  afterEach(() => { Object.defineProperty(document, 'hidden', { value: false, configurable: true }) })

  it.each([['dismissed', [aService()]], ['none left', []]])(
    'is said, with a way back to the real outcome (%s)', async (_, units) => {
      let open_ = true
      let now = anAdoption({ units: [aService()] })
      await open({}, {
        'GET /api/adoption': () => open_ ? answer(200, now) : answer(403, { detail: 'x', locked: true }),
        'POST /api/terminal/unlock': () => { open_ = true; return answer(200, { token: 't' }) },
        'POST /api/terminal/lock': () => answer(200, {}),
      })
      await click('Not now')
      now = anAdoption({ units, busy: true, running: A, batch: batchOf([A]) })
      await pass(30_000)
      setHidden(true)
      await pass(31_000)
      open_ = false
      now = anAdoption({ units: [aService()], results: { [A]: aResult('my-app', { moved: false, message: 'port taken' }) } })
      setHidden(false)
      await pass(0)
      expect(screen.getByText('Eyeball services were being moved. Unlock to see how it went.')).toBeTruthy()
      expect(document.body.textContent).not.toContain('Moving Eyeball')
      noButton('Not now')
      await click('Unlock')
      fireEvent.change(screen.getByLabelText('terminal password'), { target: { value: 'pw' } })
      fireEvent.submit(screen.getByLabelText('terminal password'))
      await pass(0)
      expect(text()).toContain('Kept the old service:')
      await click('Close')
      expect(screen.getByText('1 not moved: the old service was kept')).toBeTruthy()
    })

  it('also when it ends right after the move was asked for', async () => {
    let open_ = true
    await review({ units: [aService()] }, {
      'GET /api/adoption': () => open_
        ? answer(200, anAdoption({ units: [aService()] })) : answer(403, { detail: 'x', locked: true }),
      'POST /api/adoption': () => { open_ = false; return answer(202, { ok: true }) },
    })
    await click('Adopt my-app')
    await settle()
    await click('Adopt')
    await click('Close')
    expect(screen.getByText(/were being moved. Unlock/)).toBeTruthy()
  })

  it('a move that needs a person stays on the page', async () => {
    let open_ = true
    const problem = 'it could not be put back.\nRun this:'
    await open({}, { 'GET /api/adoption': () => open_
      ? answer(200, anAdoption({ problem })) : answer(403, { detail: 'x', locked: true }) })
    open_ = false
    await pass(3000)
    expect(screen.getByRole('alert').textContent).toBe(problem)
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
