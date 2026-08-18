import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ServicesStrip } from './ServicesStrip'
import type { Service } from '../types'

// Rendered with `renderToStaticMarkup` and no DOM environment at all, the
// same harness TaskPane.test.tsx uses. That deliberately buys markup only —
// no clicking, no effects — but it is enough for the one thing this
// component must never get wrong: which label the button carries. The pure
// helpers in lib/services.ts were already tested; nothing checked that the
// component asks them. Hardcoding `Stop` into the JSX left all of those
// green while the dashboard offered to kill processes eyeball never
// started.
function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web', start: 'npm run dev', stop: '', cwd: '.', cwd_abs: '/repo',
    url: 'http://localhost:3000', instructions: '',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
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
})
