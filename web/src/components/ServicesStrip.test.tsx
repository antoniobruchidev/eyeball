import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ServicesStrip } from './ServicesStrip'
import type { Service, Step } from '../types'

// Rendered with `renderToStaticMarkup` and no DOM environment at all, the
// same harness TaskPane.test.tsx uses. That deliberately buys markup only —
// no clicking, no effects — but it is enough for the one thing this
// component must never get wrong: which label the button carries. The pure
// helpers in lib/services.ts were already tested; nothing checked that the
// component asks them. Hardcoding `Stop` into the JSX left all of those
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
  it('offers to hand over the stop command for a service it did not start', () => {
    const html = markup(service({ state: 'up', ours: false }))

    expect(html).toContain('Copy stop command')
    expect(html).not.toContain('>Stop<')
  })

  it('offers Stop only for a service eyeball is holding', () => {
    const html = markup(service({ state: 'up', ours: true }))

    expect(html).toContain('>Stop<')
    expect(html).not.toContain('Copy stop command')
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

  it('names the step that failed', () => {
    const markup = renderToStaticMarkup(
      <ServicesStrip services={[service({
        state: 'exited',
        start: [step('a'), step('b')],
        failure: { phase: 'start', index: 2, cmd: 'b', exit_code: 4 },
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
    expect(markup).not.toContain('Copy stop command')
  })
})
