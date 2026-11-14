import { renderToStaticMarkup } from 'react-dom/server'
import { cleanup, fireEvent, render as rtl, screen } from '@testing-library/react'
import qrcode from 'qrcode-generator'
import { afterEach } from 'vitest'
import { phoneLinkUrl } from '../lib/phoneLink'
import { describe, expect, it } from 'vitest'
import { ConnectPhone } from './ConnectPhone'

const link = { hosts: ['192.168.1.5', '10.0.0.2'], port: 8123, secure: false, token: 'tok123' }
const noop = () => {}
afterEach(cleanup)
const pathOf = (svg: Element | null) => svg?.querySelector('path')?.getAttribute('d')
const qrOf = (el: HTMLElement) => pathOf(el.querySelector('svg'))
const expectedQr = (host: string) => {
  const qr = qrcode(0, 'M')
  qr.addData(phoneLinkUrl({ ...link, host }))
  qr.make()
  const holder = document.createElement('div')
  holder.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
  return pathOf(holder.querySelector('svg'))
}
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

  it('prefills the host once the link arrives after mounting', () => {
    const { rerender } = rtl(<ConnectPhone link={null} error={null} onClose={noop} />)
    expect(screen.queryByLabelText('QR code')).toBeNull()
    rerender(<ConnectPhone link={link} error={null} onClose={noop} />)
    expect((screen.getByLabelText('Host') as HTMLInputElement).value).toBe('192.168.1.5')
    expect(qrOf(screen.getByLabelText('QR code'))).toBe(expectedQr('192.168.1.5'))
  })

  it('an edited host changes the QR', () => {
    rtl(<ConnectPhone link={link} error={null} onClose={noop} />)
    fireEvent.change(screen.getByLabelText('Host'), { target: { value: '10.0.0.2' } })
    expect(qrOf(screen.getByLabelText('QR code'))).toBe(expectedQr('10.0.0.2'))
    expect(qrOf(screen.getByLabelText('QR code'))).not.toBe(expectedQr('192.168.1.5'))
  })

  it('shows the server detail instead of a QR on failure', () => {
    const html = render({ link: null, error: 'server is not reachable' })
    expect(html).toContain('server is not reachable')
    expect(html).not.toContain('<svg')
  })

  it('shows the prompt instead of Loading while the link is gated', () => {
    const html = render({ link: null, prompt: <p>unlock please</p> })
    expect(html).toContain('unlock please')
    expect(html).not.toContain('Loading')
  })
})
