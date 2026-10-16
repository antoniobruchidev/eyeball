import { describe, expect, it } from 'vitest'
import { phoneLinkUrl } from './phoneLink'

describe('phoneLinkUrl', () => {
  it('encodes host and token and maps secure to 1/0', () => {
    expect(phoneLinkUrl({ host: 'fe80::1 x', port: 8080, secure: true, token: 'a/b+c' }))
      .toBe('eyeball://connect?host=fe80%3A%3A1%20x&port=8080&secure=1&token=a%2Fb%2Bc')
    expect(phoneLinkUrl({ host: '10.0.0.5', port: 80, secure: false, token: 't' }))
      .toBe('eyeball://connect?host=10.0.0.5&port=80&secure=0&token=t')
  })
})
