import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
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
    url: 'http://localhost:3000', instructions: '',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    phase: null, step: null, failure: null,
    ...over,
  }
}

function markup(s: Service): string {
  return renderToStaticMarkup(
    <ServicesStrip services={[s]} error={null} onChanged={() => {}} />,
  )
}

describe('ServicesStrip', () => {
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

  it('lists every step of the sequence, not just the first', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        start: [step('docker compose up -d', 'infra', '/repo/infra'),
                step('npm run dev', '', '/repo/web')],
      })]} error={null} onChanged={() => {}} />,
    )

    expect(markup).toContain('docker compose up -d')
    expect(markup).toContain('npm run dev')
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
})
