import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { RepoRow } from './RepoRow'
import { answer, aRepo, later, letSettle, serve } from './testSupport'
import type { Repo } from './types'

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

const HERE = new URL('http://127.0.0.1:7307/')
const ELSEWHERE = new URL('http://192.0.2.7:7307/')

function show(over: Partial<Repo> = {}, { boot = true, page = HERE } = {}) {
  const onChanged = vi.fn(async () => {})
  render(<ul><RepoRow repo={aRepo(over)} bootSupported={boot} onChanged={onChanged} page={page} /></ul>)
  return onChanged
}
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })
const names = () => screen.queryAllByRole('button').map(b => b.getAttribute('aria-label') ?? b.textContent)
const boot = () => screen.getByRole<HTMLInputElement>('checkbox')

describe('what a row shows', () => {
  it('running: counts, Open in a new tab, Stop and the boot switch', () => {
    show()
    expect(screen.getByText('running')).toBeTruthy()
    expect(screen.getByText('3 to check')).toBeTruthy()
    expect(screen.getByText('1 failed')).toBeTruthy()
    const open = screen.getByRole('link', { name: 'Open my-app' })
    expect(open.getAttribute('href')).toBe('http://127.0.0.1:7317/')
    expect(open.getAttribute('target')).toBe('_blank')
    expect(open.getAttribute('rel')).toBe('noopener')
    expect(names()).toEqual(['Stop my-app', 'Settings my-app', 'Remove my-app'])
    expect(boot().checked).toBe(true)
    expect(screen.getByText('at boot')).toBeTruthy()
  })

  it('stopped: Start, and nothing to open', () => {
    show({ state: 'stopped', failed: 0 })
    expect(names()).toEqual(['Start my-app', 'Settings my-app', 'Remove my-app'])
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByText('0 failed')).toBeNull()
  })

  it('starting: can still be stopped', () => {
    show({ state: 'starting' })
    expect(names()).toEqual(['Stop my-app', 'Settings my-app', 'Remove my-app'])
  })

  it('not set up: Set up, and no counts to miss', () => {
    show({ state: 'not_set_up', to_check: null, failed: null })
    expect(screen.getByText('not set up')).toBeTruthy()
    expect(names()).toEqual(['Set up my-app', 'Settings my-app', 'Remove my-app'])
    expect(screen.queryByText('–')).toBeNull()
    expect(screen.queryByRole('checkbox')).toBeNull()
  })

  it('folder missing: Remove only', () => {
    show({ state: 'missing', to_check: null, failed: null })
    expect(screen.getByText('folder missing')).toBeTruthy()
    expect(names()).toEqual(['Remove my-app'])
    expect(screen.queryByRole('checkbox')).toBeNull()
  })

  it('running in a terminal: no Start and no restart, whatever is out of date', () => {
    show({ state: 'running_elsewhere', outdated: true, restart_needed: true })
    expect(screen.getByText('running in a terminal')).toBeTruthy()
    expect(names()).toEqual(['Stop my-app', 'Settings my-app', 'Remove my-app'])
  })

  it('failed: the last log lines; it may be tried again, or kept from trying', () => {
    show({ state: 'failed', log: ['one', 'port 7317 is in use'] })
    expect(screen.getByLabelText('Last log lines of my-app').textContent).toBe('one\nport 7317 is in use')
    expect(names()).toEqual(['Start my-app', 'Stop my-app', 'Settings my-app', 'Remove my-app'])
  })

  it('counts nobody could read show a dash', () => {
    show({ to_check: null, failed: null })
    expect(screen.getByText('–')).toBeTruthy()
  })

  it.each([
    [{ outdated: true }, 'Restart to update'],
    [{ restart_needed: true }, 'Restart to apply'],
    [{ outdated: true, restart_needed: true }, 'Restart to update and apply'],
  ])('%o: %s', (over, label) => {
    show(over)
    expect(button(`${label}: my-app`).textContent).toBe(label)
    expect(screen.getAllByRole('button', { name: /^Restart/ })).toHaveLength(1)
  })

  it('a repo for this machine only cannot be opened from another device', () => {
    show({ remote: false }, { page: ELSEWHERE })
    expect(screen.getByText('this machine only')).toBeTruthy()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('no boot switch to use where the system has none', () => {
    show({ at_boot: false }, { boot: false })
    expect(boot().disabled).toBe(true)
    expect(screen.getByText('not available on this system')).toBeTruthy()
  })

  it('says when the repo has an address of its own', () => {
    show({ custom_address: true })
    expect(screen.getByText('custom address')).toBeTruthy()
  })
})

describe('what a row does', () => {
  it('starts, and has the list fetched again at once', async () => {
    const calls = serve({ 'POST /api/repos/my-app/start': () => answer(202, { ok: true }) })
    const onChanged = show({ state: 'stopped' })
    fireEvent.click(button('Start my-app'))
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(calls).toHaveLength(1)
  })

  it('a double click sends once, and the row waits until it shows the result', async () => {
    const sent = later<Response>()
    const calls = serve({ 'POST /api/repos/my-app/start': () => sent.promise })
    const shown = later<void>()
    const onChanged = show({ state: 'stopped' })
    onChanged.mockReturnValue(shown.promise)
    fireEvent.click(button('Start my-app'))
    fireEvent.click(button('Start my-app'))
    expect(calls).toHaveLength(1)
    expect(screen.getByText('starting…')).toBeTruthy()
    expect(button('Remove my-app').disabled).toBe(true)
    expect(boot().disabled).toBe(true)
    await act(async () => sent.resolve(answer(202, { ok: true })))
    expect(onChanged).toHaveBeenCalled()
    expect(button('Start my-app').disabled).toBe(true)
    await act(async () => shown.resolve())
    expect(button('Start my-app').disabled).toBe(false)
  })

  it.each([
    [409, 'my-app is busy with another action; try again in a moment'],
    [422, 'cannot use that'],
    [502, 'systemd said no'],
  ])('shows what the server says with a %i, in the row', async (status, detail) => {
    serve({ 'POST /api/repos/my-app/start': () => answer(status, { detail }) })
    const onChanged = show({ state: 'stopped' })
    fireEvent.click(button('Start my-app'))
    const row = screen.getByRole('listitem')
    expect((await within(row).findByRole('alert')).textContent).toBe(detail)
    expect(onChanged).toHaveBeenCalledTimes(1)
    expect(button('Start my-app').disabled).toBe(false)
  })

  it.each([
    [2, '2 open terminal sessions or chats will end, including any Claude session'],
    [1, '1 open terminal session or chat will end, including any Claude session'],
    [null, 'Open terminal sessions and chats could not be counted. Any that are open will end, including any Claude session'],
  ])('Stop with sessions %s asks, and confirming resends with confirm', async (sessions, text) => {
    const calls = serve({
      'POST /api/repos/my-app/stop': ({ body }) =>
        (body as { confirm: boolean }).confirm ? answer(202, { ok: true }) : answer(409, { detail: 'x', sessions }),
    })
    const onChanged = show()
    fireEvent.click(button('Stop my-app'))
    const question = await screen.findByRole('group', { name: 'Stop my-app?' })
    expect(question.textContent).toContain(text)
    expect(screen.queryByRole('alert')).toBeNull()
    onChanged.mockClear()
    letSettle()
    fireEvent.click(within(question).getByRole('button', { name: 'Stop my-app anyway' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(calls.map(c => c.body)).toEqual([{ confirm: false }, { confirm: true }])
    expect(screen.queryByRole('group')).toBeNull()
  })

  it('Cancel leaves it running', async () => {
    const calls = serve({ 'POST /api/repos/my-app/stop': () => answer(409, { detail: 'x', sessions: 2 }) })
    show()
    fireEvent.click(button('Stop my-app'))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group')).toBeNull()
    expect(calls).toHaveLength(1)
  })

  it('a restart asks the same way', async () => {
    const calls = serve({ 'POST /api/repos/my-app/restart': () => answer(409, { detail: 'x', sessions: 2 }) })
    show({ outdated: true })
    fireEvent.click(button('Restart to update: my-app'))
    const question = await screen.findByRole('group', { name: 'Restart my-app?' })
    letSettle()
    fireEvent.click(within(question).getByRole('button', { name: 'Restart my-app anyway' }))
    await waitFor(() => expect(calls.map(c => c.body)).toEqual([{ confirm: false }, { confirm: true }]))
  })

  it('Stop asks first for one that runs in a terminal, then about its sessions', async () => {
    const calls = serve({ 'POST /api/repos/my-app/stop': () => answer(409, { detail: 'x', sessions: 1 }) })
    show({ state: 'running_elsewhere' })
    fireEvent.click(button('Stop my-app'))
    expect(calls).toHaveLength(0)
    const first = screen.getByRole('group', { name: 'Stop my-app?' })
    expect(first.textContent).toContain('was started in a terminal')
    letSettle()
    fireEvent.click(within(first).getByRole('button', { name: 'Stop my-app' }))
    expect(await screen.findByText(/1 open terminal session or chat will end/)).toBeTruthy()
    expect(calls.map(c => c.body)).toEqual([{ confirm: false }])
  })

  it('Remove asks first, says what stays, and warns about sessions', async () => {
    const calls = serve({
      'DELETE /api/repos/my-app': ({ url }) =>
        url.endsWith('?confirm=true') ? answer(204) : answer(409, { detail: 'x', sessions: 2 }),
    })
    const onChanged = show()
    fireEvent.click(button('Remove my-app'))
    expect(calls).toHaveLength(0)
    const first = screen.getByRole('group', { name: 'Remove my-app?' })
    expect(first.textContent).toContain('The folder and its Eyeball history stay')
    letSettle()
    fireEvent.click(within(first).getByRole('button', { name: 'Remove my-app' }))
    const sure = await screen.findByRole('button', { name: 'Remove my-app anyway' })
    onChanged.mockClear()
    letSettle()
    fireEvent.click(sure)
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(calls).toHaveLength(2)
  })

  it('Set up lists what was done, what was skipped first', async () => {
    serve({
      'POST /api/repos/my-app/setup': () => answer(200, {
        actions: ['created .eyeball/db.sqlite', 'SKIPPED .mcp.json: not valid JSON', 'gitignored .eyeball/'],
        port: 7327, preview_port: 7328, ports_changed: { old: [7317, 7318], new: [7327, 7328] },
      }),
    })
    show({ state: 'not_set_up' })
    fireEvent.click(button('Set up my-app'))
    const done = await screen.findByRole('list', { name: 'What Set up did' })
    expect(screen.getByText(/ports 7317 and 7318 are taken, so it now has 7327 and 7328/)).toBeTruthy()
    expect(within(done).getAllByRole('listitem').map(li => li.textContent)).toEqual([
      'SKIPPED .mcp.json: not valid JSON', 'created .eyeball/db.sqlite', 'gitignored .eyeball/',
    ])
  })

  it('the boot switch shows the command the machine still needs', async () => {
    const calls = serve({
      'PUT /api/repos/my-app/boot': () => answer(200, { command: 'loginctl enable-linger' }),
    })
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    show({ at_boot: false })
    fireEvent.click(boot())
    expect(await screen.findByText('loginctl enable-linger')).toBeTruthy()
    expect(calls[0].body).toEqual({ on: true })
    fireEvent.click(button('Copy'))
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeTruthy()
    expect(writeText).toHaveBeenCalledWith('loginctl enable-linger')
  })

  it('Copy says so where the browser has no clipboard to write to', async () => {
    serve({ 'PUT /api/repos/my-app/boot': () => answer(200, { command: 'loginctl enable-linger' }) })
    vi.stubGlobal('navigator', {})
    show({ at_boot: false })
    fireEvent.click(boot())
    fireEvent.click(await screen.findByRole('button', { name: 'Copy' }))
    expect(await screen.findByText(/Select the command and copy it/)).toBeTruthy()
  })
})

describe('a repo set up before the phone chat', () => {
  const UPDATE = 'Update my-app for the phone chat'

  it.each([['ok', 'running'], ['old', 'not_set_up'], ['old', 'missing']] as const)(
    'hooks %s, %s: offers nothing', (hooks, state) => {
      show({ hooks, state })
      expect(screen.queryByRole('button', { name: UPDATE })).toBeNull()
    })

  it.each(['running', 'stopped', 'failed', 'running_elsewhere', 'starting'] as const)(
    '%s with old hooks offers it', state => {
      show({ hooks: 'old', state })
      expect(button(UPDATE).textContent).toBe('Update for the phone chat')
    })

  it('asks first, says which file changes and that git will show it', () => {
    const calls = serve({})
    show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    const question = screen.getByRole('group', { name: 'Update my-app?' })
    expect(question.textContent).toContain('The file .claude/settings.json in /home/me/code/my-app changes')
    expect(question.textContent).toContain('often in git, so the change will show up there')
    letSettle()
    fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group')).toBeNull()
    expect(calls).toHaveLength(0)
  })

  it('updates after a yes and says to start Claude again', async () => {
    const calls = serve({
      'POST /api/repos/my-app/hooks': () => answer(200, { actions: ['added the Stop chat hook'] }),
    })
    const onChanged = show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    letSettle()
    fireEvent.click(within(screen.getByRole('group')).getByRole('button', { name: UPDATE }))
    const done = await screen.findByRole('list', { name: 'What the update did' })
    expect(done.textContent).toBe('added the Stop chat hook')
    expect(screen.getByText(/Start Claude again in each terminal of my-app/)).toBeTruthy()
    expect(calls).toHaveLength(1)
    expect(onChanged).toHaveBeenCalled()
    fireEvent.click(button('Close'))
    expect(screen.queryByRole('list', { name: 'What the update did' })).toBeNull()
  })

  it('its Update is not dressed as something that destroys', () => {
    show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    const yes = within(screen.getByRole('group')).getByRole('button', { name: UPDATE })
    expect(yes.className).toBe('button')
  })

  it('lists what was added for a repo set up by an older version, each line once', async () => {
    const added = [
      'added the SessionStart chat hook (the phone app shows the chat with Claude)',
      'added the SessionStart question hook (Claude\'s permission questions reach the phone)',
    ]
    // Were a line there twice, React would warn about its key.
    const actions = [...added, added[0]]
    const warned = vi.spyOn(console, 'error')
    serve({ 'POST /api/repos/my-app/hooks': () => answer(200, { actions }) })
    show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    letSettle()
    fireEvent.click(within(screen.getByRole('group')).getByRole('button', { name: UPDATE }))
    const done = await screen.findByRole('list', { name: 'What the update did' })
    expect(within(done).getAllByRole('listitem').map(li => li.textContent)).toEqual(actions)
    expect(warned).not.toHaveBeenCalled()
  })

  it('the question goes when something else is done with the row', () => {
    serve({ 'POST /api/repos/my-app/stop': () => answer(202, { ok: true }) })
    show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    fireEvent.click(button('Stop my-app'))
    expect(screen.queryByRole('group')).toBeNull()
  })

  it('shows why the server refused, in the row', async () => {
    const detail = '.claude/settings.json was left as it is: it is not valid JSON'
    serve({ 'POST /api/repos/my-app/hooks': () => answer(409, { detail }) })
    show({ hooks: 'old' })
    fireEvent.click(button(UPDATE))
    letSettle()
    fireEvent.click(within(screen.getByRole('group')).getByRole('button', { name: UPDATE }))
    expect((await screen.findByRole('alert')).textContent).toBe(detail)
    expect(screen.queryByText(/Start Claude again/)).toBeNull()
  })
})

describe('a question', () => {
  const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })

  it.each([
    ['Remove', 'running', 'DELETE /api/repos/my-app'],
    ['Stop', 'running_elsewhere', 'POST /api/repos/my-app/stop'],
  ] as const)('%s: a double click never answers the one that follows', async (verb, state, route) => {
    vi.useFakeTimers()
    const calls = serve({
      [route]: async () => {
        await new Promise(r => setTimeout(r, 60))
        return answer(409, { detail: 'x', sessions: 2 })
      },
    })
    show({ state })
    fireEvent.click(button(`${verb} my-app`))
    const first = () => within(screen.getByRole('group')).getByRole('button', { name: `${verb} my-app` })
    await pass(150)
    fireEvent.click(first())
    expect(calls).toHaveLength(0)
    await pass(450)
    fireEvent.click(first())
    await pass(60)
    const sure = button(`${verb} my-app anyway`)
    expect(document.activeElement).toBe(screen.getByRole('group'))
    await pass(150)
    fireEvent.click(sure)
    await pass(100)
    expect(calls).toHaveLength(1)
    await pass(350)
    fireEvent.click(sure)
    await pass(0)
    expect(calls).toHaveLength(2)
  })

  it('is not answered by a key held down', () => {
    show()
    fireEvent.click(button('Remove my-app'))
    const yes = within(screen.getByRole('group')).getByRole('button', { name: 'Remove my-app' })
    // `false`: the browser is kept from turning the key into a click.
    expect(fireEvent.keyDown(yes, { key: 'Enter', repeat: true })).toBe(false)
    expect(fireEvent.keyDown(yes, { key: 'Enter' })).toBe(true)
  })

  it('goes away when the state it was about changes, not with every refresh', () => {
    const row = (over: Partial<Repo>) => (
      <ul><RepoRow repo={aRepo(over)} bootSupported onChanged={async () => {}} page={HERE} /></ul>
    )
    const { rerender } = render(row({ state: 'running_elsewhere' }))
    fireEvent.click(button('Stop my-app'))
    rerender(row({ state: 'running_elsewhere', to_check: 9 }))
    expect(screen.getByRole('group')).toBeTruthy()
    rerender(row({ state: 'stopped' }))
    expect(screen.queryByRole('group')).toBeNull()
  })
})

describe('what a screen reader hears', () => {
  const live = (text: string) => screen.getByText(text).closest('[aria-live="polite"]')

  it('the state and the result of an action, politely, but not the counts or the log', async () => {
    serve({ 'PUT /api/repos/my-app/boot': () => answer(200, { command: 'loginctl enable-linger' }) })
    show({ state: 'failed', log: ['a line'] })
    expect(live('server failed')).toBeTruthy()
    expect(live('3 to check')).toBeNull()
    expect(live('a line')).toBeNull()
    // There before its content is: one that arrives with it is not read out.
    const regions = document.querySelectorAll('[aria-live="polite"]').length
    fireEvent.click(boot())
    await screen.findByText('loginctl enable-linger')
    expect(live('loginctl enable-linger')).toBeTruthy()
    expect(document.querySelectorAll('[aria-live="polite"]')).toHaveLength(regions)
  })
})

describe('a locked row', () => {
  const locked = () => answer(403, { detail: 'the terminal is locked', locked: true })

  it('a cancelled action never runs, even if the password is still being checked', async () => {
    const unlocked = later<Response>()
    const calls = serve({
      'POST /api/repos/my-app/stop': locked,
      'POST /api/terminal/unlock': () => unlocked.promise,
    })
    show()
    fireEvent.click(button('Stop my-app'))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    expect(button('Stop my-app').disabled).toBe(true)
    fireEvent.click(button('Unlock'))
    fireEvent.click(button('Cancel'))
    await act(async () => unlocked.resolve(answer(200, { token: 't' })))
    expect(calls.map(c => c.url)).toEqual(['/api/repos/my-app/stop', '/api/terminal/unlock'])
    expect(screen.queryByRole('alert')).toBeNull()
    expect(button('Stop my-app').disabled).toBe(false)
  })

  it('a row that has gone takes its waiting action along', async () => {
    const unlocked = later<Response>()
    const calls = serve({
      'POST /api/repos/my-app/stop': locked,
      'POST /api/terminal/unlock': () => unlocked.promise,
    })
    const { unmount } = render(
      <ul><RepoRow repo={aRepo()} bootSupported onChanged={async () => {}} page={HERE} /></ul>)
    fireEvent.click(button('Stop my-app'))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(button('Unlock'))
    unmount()
    await act(async () => unlocked.resolve(answer(200, { token: 't' })))
    expect(calls.filter(c => c.url.endsWith('/stop'))).toHaveLength(1)
  })

  it('a locked-out device is told so', async () => {
    serve({ 'POST /api/repos/my-app/stop': () => answer(423, { detail: 'x', locked_out: true }) })
    show()
    fireEvent.click(button('Stop my-app'))
    expect((await screen.findByRole('alert')).textContent).toContain('locked out')
  })
})

it('Settings opens the settings of this repo', async () => {
  serve({
    'GET /api/settings': () => later<Response>().promise,
    'GET /api/repos/my-app/settings': () => later<Response>().promise,
  })
  show()
  fireEvent.click(button('Settings my-app'))
  expect(screen.getByRole('dialog', { name: 'Settings of my-app' })).toBeTruthy()
  fireEvent.click(button('Close'))
  expect(screen.queryByRole('dialog')).toBeNull()
})
