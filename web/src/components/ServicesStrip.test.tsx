import { renderToStaticMarkup } from 'react-dom/server'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ServicesStrip } from './ServicesStrip'
import { HAND_OFF_NOTE } from '../lib/services'
import type { Service, Step } from '../types'

// Rendered with `renderToStaticMarkup` and no DOM environment at all, the
// same harness TaskPane.test.tsx uses. That deliberately buys markup only —
// no clicking, no effects — but it is enough for the things this component
// must never get wrong: whether the row offers a button at all, and which
// label it carries. The pure helpers in lib/services.ts were already
// tested; nothing checked that the component asks them. Hardcoding `Stop`
// into the JSX left all of those
// green while the dashboard offered to kill processes eyeball never
// started.
function step(cmd: string, cwd = '', cwd_abs = '/repo', timeout: number | null = null): Step {
  return { cmd, cwd, cwd_abs, timeout }
}

function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web', start: [step('npm run dev')], stop: [], cwd: '.', cwd_abs: '/repo',
    url: 'http://localhost:3000',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    phase: null, step: null, failure: null, has_logs: true,
    ...over,
  }
}

function markup(s: Service): string {
  return renderToStaticMarkup(
    <ServicesStrip services={[s]} error={null} onChanged={() => {}} />,
  )
}

describe('ServicesStrip', () => {
  it('says there is no log, and renders no log pane, when has_logs is false', () => {
    const html = markup(service({ has_logs: false }))
    expect(html).toContain('No log for this service.')
    expect(html).not.toContain('<pre')
  })

  it('hands a service it did not start back to the human, with no button at all', () => {
    // There is nothing eyeball can do here and nothing to copy — `stop` is
    // empty. The row used to carry a button labelled `Copy stop command`
    // that appeared under exactly that condition, so every click on it fell
    // into the branch that only apologised. Asserting what the row does
    // for the human (says where to go) rather than what the button was
    // called, which is what let the dead label sit there certified.
    const html = markup(service({ state: 'up', ours: false, stop: [] }))

    expect(html).toContain(HAND_OFF_NOTE)
    expect(html).not.toContain('>Stop<')
    expect(html).not.toContain('>Start<')
    expect(html).not.toContain('service-toggle')
  })

  it('offers Stop only for a service eyeball is holding', () => {
    const html = markup(service({ state: 'up', ours: true }))

    expect(html).toContain('>Stop<')
    expect(html).not.toContain(HAND_OFF_NOTE)
  })

  it('offers Start for a service that is down', () => {
    const html = markup(service({ state: 'down', ours: false }))

    expect(html).toContain('>Start<')
  })

  it('shows which step a running sequence is on', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        state: 'starting', phase: 'start',
        step: { index: 2, total: 3, cmd: 'python manage.py migrate' },
      })]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('step 2/3')
    expect(markup).toContain('python manage.py migrate')
  })

  it('offers Stop, not Start, while a sequence is running', () => {
    // Mid-sequence nothing is ours yet and the state is `starting`, which
    // used to render `Start`: clicking it POSTed /start, which the
    // supervisor deduped into a 202 that did nothing, so a human watching
    // step 1 of 3 pull an image had no way to abort it from the dashboard
    // at all — and every cancellation path this branch built was
    // unreachable until the final step spawned.
    const html = markup(service({
      state: 'starting', ours: false, phase: 'start',
      step: { index: 1, total: 3, cmd: 'docker compose up -d db' },
    }))

    expect(html).toContain('>Stop<')
    expect(html).not.toContain('>Start<')
  })

  it('shows the exception when the sequence itself failed', () => {
    // `index: 0, exit_code: null` used to render as `step 0 of 1 timed
    // out` — a step that does not exist, a cause that is wrong — while the
    // exception text was displayed nowhere in the strip.
    const html = markup(service({
      state: 'exited',
      failure: {
        phase: 'start', index: 0, cmd: '', exit_code: null,
        error: 'PermissionError: [Errno 13] Permission denied',
      },
    }))

    expect(html).toContain('PermissionError: [Errno 13] Permission denied')
    expect(html).not.toContain('timed out')
  })

  it('names the step that failed', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        state: 'exited',
        start: [step('a'), step('b')],
        failure: { phase: 'start', index: 2, cmd: 'b', exit_code: 4, error: null },
      })]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('step 2 of 2 failed (exit 4)')
  })

  it('gives the detail pane to the log, not to launch instructions', () => {
    // Eyeball runs these sequences itself, so a column of commands to copy
    // was answering a question nobody had. What the human actually wants
    // from the service they just clicked is what it is printing.
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        start: [step('docker compose up -d', 'infra', '/repo/infra'),
                step('npm run dev', '', '/repo/web')],
        stop: [step('docker compose down')],
      })]} error={null} onChanged={() => {}} />,
    )

    // No effects run in this harness, so the log is still on its first read.
    expect(markup).toContain('service-log')
    expect(markup).toContain('loading')
    expect(markup).not.toContain('docker compose up -d')
    expect(markup).not.toContain('docker compose down')
    expect(markup).not.toContain('Copy')
  })

  it('shows the log without asking, so a dead service explains itself', () => {
    // It used to sit behind a `Log` disclosure that an effect flicked open
    // on failure. There is no disclosure now and nothing to flick.
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service()]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('service-log')
    expect(markup).not.toContain('>Log<')
    expect(markup).not.toContain('Hide log')
  })

  it('offers a real Stop for a service it did not start when steps are declared', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        state: 'up', ours: false, stop: [step('docker compose down')],
      })]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('>Stop<')
    expect(markup).not.toContain(HAND_OFF_NOTE)
  })

  it('offers an env editor on every service row', () => {
    // Every service, not only those declaring env_file: the server computes
    // <cwd>/.env as the default and creates it on the first save.
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service()]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('Edit .env')
  })

  it('offers the env editor even for a service it cannot start or stop', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip
        services={[service({ state: 'up', ours: false, stop: [] })]}
        error={null}
        onChanged={() => {}}
      />,
    )

    expect(markup).toContain('Edit .env')
  })

  it('has no hide toggle of its own — the dock collapses it now', () => {
    window.localStorage.setItem('eyeball.services.open', 'closed')
    const html = markup(service({ name: 'web' }))
    expect(html).not.toContain('Hide services')
    expect(html).toContain('service-row')
    window.localStorage.clear()
  })
})

describe('ServicesStrip env modal', () => {
  it('opens on the page itself, outside the zoomed window it was clicked in', () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('offline'))
    const { container } = render(
      <div className="window-content" style={{ zoom: 1.5 }}>
        <ServicesStrip services={[service()]} error={null} onChanged={() => {}} />
      </div>,
    )
    fireEvent.click(screen.getByRole('button', { name: /Edit \.env/ }))
    const backdrop = document.querySelector('.modal-backdrop')
    expect(backdrop).not.toBeNull()
    expect(container.contains(backdrop)).toBe(false)
    expect(backdrop?.parentElement).toBe(document.body)
    vi.restoreAllMocks()
  })

  it('offers to detach the log, and stops showing it while it is out', () => {
    const attached = renderToStaticMarkup(
      <ServicesStrip services={[service()]} error={null} onChanged={() => {}}
        onDetach={() => {}} onAttach={() => {}} />,
    )
    expect(attached).toContain('Detach')
    expect(attached).toContain('loading')

    const away = renderToStaticMarkup(
      <ServicesStrip services={[service()]} error={null} onChanged={() => {}}
        detached={['web']} onDetach={() => {}} onAttach={() => {}} />,
    )
    expect(away).toContain('in its own window')
    expect(away).toContain('Bring it back')
    expect(away).not.toContain('Detach')
    expect(away).not.toContain('loading')
  })

  it('offers no start/stop, no env editor and no process facts when read-only', () => {
    const html = renderToStaticMarkup(
      <ServicesStrip services={[service({ ours: true, pid: 9, state: 'up' })]}
        error={null} onChanged={() => {}} readOnly />,
    )
    expect(html).not.toContain('service-toggle')
    expect(html).not.toContain('Edit .env')
    expect(html).not.toContain(HAND_OFF_NOTE)
    expect(html).not.toContain('started by')
    expect(html).not.toContain('>pid<')
    expect(html).toContain('service-log')
  })
})

describe('ServicesStrip behind the terminal lock', () => {
  const LOCKED_BODY = { detail: 'the terminal is locked', locked: true }
  const reply = (status: number, body: unknown) =>
    Promise.resolve(new Response(JSON.stringify(body), { status }))

  /** A fake server: `/start` and `/env` refuse until the password is typed. */
  function lockedServer() {
    let unlocked = false
    const calls: string[] = []
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input)
      const headers = (init?.headers ?? {}) as Record<string, string>
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (url === '/api/terminal/unlock') { unlocked = true; return reply(200, { token: 'tok', expires_in: 60 }) }
      if (url === '/api/terminal/lock') return Promise.resolve(new Response(null, { status: 204 }))
      if (url.endsWith('/logs?lines=200')) return Promise.resolve(new Response('log'))
      const holds = unlocked && headers['x-eyeball-terminal-unlock'] === 'tok'
      if (url.endsWith('/start')) return holds ? reply(202, service()) : reply(403, LOCKED_BODY)
      if (url.endsWith('/env')) {
        return holds
          ? reply(200, { path: '/repo/.env', exists: true, revision: 'r', entries: [] })
          : reply(403, LOCKED_BODY)
      }
      return reply(404, { detail: 'not here' })
    })
    return { calls, fetchMock }
  }

  it('Start shows the unlock prompt when locked and retries after unlocking', async () => {
    const { calls } = lockedServer()
    const onChanged = vi.fn()
    render(<ServicesStrip services={[service()]} error={null} onChanged={onChanged} />)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    fireEvent.change(await screen.findByLabelText('terminal password'), { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    expect(calls.filter(c => c === 'POST /api/services/web/start')).toHaveLength(2)
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    expect(screen.getByRole('button', { name: 'Start' })).not.toHaveProperty('disabled', true)
    cleanup()
    vi.restoreAllMocks()
  })

  it('opening env when locked shows the unlock prompt in the modal, then the file', async () => {
    lockedServer()
    render(<ServicesStrip services={[service()]} error={null} onChanged={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: /Edit \.env/ }))
    const dialog = await screen.findByRole('dialog')
    const input = await screen.findByLabelText('terminal password')
    expect(dialog.contains(input)).toBe(true)
    expect(dialog.textContent).not.toContain('Loading')
    fireEvent.change(input, { target: { value: 'pw' } })
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await waitFor(() => expect(dialog.textContent).toContain('/repo/.env'))
    expect(screen.queryByLabelText('terminal password')).toBeNull()
    cleanup()
    vi.restoreAllMocks()
  })
})
