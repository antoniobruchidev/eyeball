import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ConnectPhone } from './ConnectPhone'

const link = { hosts: ['192.168.1.5', '10.0.0.2'], port: 8123, secure: false, token: 'tok123' }
const noop = () => {}
const render = (props = {}) =>
  renderToStaticMarkup(<ConnectPhone link={link} error={null} onClose={noop} {...props} />)

describe('ConnectPhone', () => {
  it('prefills the host with the first address and shows text details and a QR', () => {
    const html = render()
    expect(html).toContain('value="192.168.1.5"')
    expect(html).toContain('8123')
    expect(html).toContain('tok123')
    expect(html).toContain('<svg')
    expect(html).toContain('192.168.1.5</option>')
    expect(html).toContain('10.0.0.2</option>')
  })

  it('a different host changes the QR', () => {
    const svg = (html: string) => html.slice(html.indexOf('<svg'), html.indexOf('</svg>'))
    expect(svg(render({ initialHost: '10.0.0.2' }))).not.toBe(svg(render()))
  })

  it('shows the server detail instead of a QR on failure', () => {
    const html = render({ link: null, error: 'server is not reachable' })
    expect(html).toContain('server is not reachable')
    expect(html).not.toContain('<svg')
  })
})
