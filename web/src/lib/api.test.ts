import { afterEach, describe, expect, it, vi } from 'vitest'
import { setVerdict } from './api'

/** Capture one fetch call. The module talks to the network and nothing else,
 * so a stubbed global is the whole harness it needs. */
function stubFetch() {
  const calls: { url: string; init: RequestInit }[] = []
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return Promise.resolve({ ok: true, json: () => Promise.resolve({}) } as Response)
  })
  return calls
}

const bodyOf = (call: { init: RequestInit }) => JSON.parse(call.init.body as string)

afterEach(() => vi.unstubAllGlobals())

describe('setVerdict', () => {
  it('sends the version the pane was showing, so the pin is what was seen', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'pass', undefined, 1)
    expect(calls[0].url).toBe('/api/tasks/7/verdict')
    expect(bodyOf(calls[0])).toEqual({
      verdict: 'pass', note: null, preview_version: 1,
    })
  })

  it('sends a null version for a task with no previews', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'fail', 'badge is cut off', null)
    expect(bodyOf(calls[0])).toEqual({
      verdict: 'fail', note: 'badge is cut off', preview_version: null,
    })
  })

  it('identifies itself as the dashboard', async () => {
    const calls = stubFetch()
    await setVerdict(7, 'pass', undefined, 2)
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['x-eyeball-dashboard']).toBe('1')
  })
})
