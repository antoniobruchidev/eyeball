import { describe, expect, it } from 'vitest'
import { pairAllUrl, phoneLinkUrl } from './phoneLink'

describe('phoneLinkUrl', () => {
  it('encodes host and token and maps secure to 1/0', () => {
    expect(phoneLinkUrl({ host: 'fe80::1 x', port: 8080, secure: true, token: 'a/b+c' }))
      .toBe('eyeball://connect?host=fe80%3A%3A1%20x&port=8080&secure=1&token=a%2Fb%2Bc')
    expect(phoneLinkUrl({ host: '10.0.0.5', port: 80, secure: false, token: 't' }))
      .toBe('eyeball://connect?host=10.0.0.5&port=80&secure=0&token=t')
  })

  it('appends the one-time pairing code when there is one', () => {
    expect(phoneLinkUrl({ host: 'h', port: 1, secure: false, token: 't', pair: 'a b/c' }))
      .toBe('eyeball://connect?host=h&port=1&secure=0&token=t&pair=a%20b%2Fc')
  })
})

describe('pairAllUrl', () => {
  it('matches Python json.dumps byte for byte, non-ASCII escaped as \\uXXXX', () => {
    // Expected value produced by the server: uv run python -c 'from eyeball
    // import pairall; print(pairall.link({...}))' with these servers.
    const servers = [
      { repo: 'café-日本', port: 8001, secure: false, token: 't1', pair: 'p1' },
      { repo: 'x😀\x7f', port: 8002, secure: true, token: 't2', pair: 'p2' },
    ]
    expect(pairAllUrl('192.168.1.5', servers)).toBe(
      'eyeball://connect?host=192.168.1.5&all=' +
        'W3sicmVwbyI6ImNhZlx1MDBlOS1cdTY1ZTVcdTY3MmMiLCJwb3J0Ijo4MDAxLCJzZWN1cmUiOmZhbHNlLCJ0b2tlbiI6' +
        'InQxIiwicGFpciI6InAxIn0seyJyZXBvIjoieFx1ZDgzZFx1ZGUwMFx1MDA3ZiIsInBvcnQiOjgwMDIsInNlY3VyZSI6' +
        'dHJ1ZSwidG9rZW4iOiJ0MiIsInBhaXIiOiJwMiJ9XQ',
    )
  })
})
