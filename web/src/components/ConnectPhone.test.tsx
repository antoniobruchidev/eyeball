import { renderToStaticMarkup } from 'react-dom/server'
import { cleanup, fireEvent, render as rtl, screen } from '@testing-library/react'
import qrcode from 'qrcode-generator'
import { afterEach } from 'vitest'
import { pairAllUrl, phoneLinkUrl, type PairAllInfo } from '../lib/phoneLink'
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

  describe('with no address a phone could use (Tailscale not connected)', () => {
    const NOT_CONNECTED = 'Tailscale is not connected, so a phone cannot reach this computer yet.'
    const nowhere = { ...link, hosts: [] }

    it('says so instead of showing a code with no host', () => {
      rtl(<ConnectPhone link={nowhere} error={null} onClose={noop} />)
      expect(screen.getByText(NOT_CONNECTED)).toBeTruthy()
      expect(screen.queryByLabelText('QR code')).toBeNull()
      expect(document.body.textContent).not.toContain('Scan with')
    })

    it('takes a host typed by hand, and shows no code once it is cleared', () => {
      rtl(<ConnectPhone link={nowhere} error={null} onClose={noop} />)
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'my-box' } })
      expect(qrOf(screen.getByLabelText('QR code'))).toBe(expectedQr('my-box'))
      expect(screen.queryByText(NOT_CONNECTED)).toBeNull()
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: '' } })
      expect(screen.queryByLabelText('QR code')).toBeNull()
      expect(screen.getByText(NOT_CONNECTED)).toBeTruthy()
    })

    it('says it for all repos too, when they agree on no host', () => {
      const all = { host: null, servers: [{ repo: 'a', port: 8001, secure: false, token: 't1', pair: 'p1' }], skipped: [] }
      rtl(<ConnectPhone link={nowhere} all={all} error={null} onClose={noop} />)
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect(screen.getByText(NOT_CONNECTED)).toBeTruthy()
      expect(screen.queryByText(/Type a host every repo accepts/)).toBeNull()
      expect(screen.queryByLabelText('QR code')).toBeNull()
    })
  })

  describe('without a host to put in the code', () => {
    const ASK = 'Type a host to get a code.'

    it('asks for one instead of telling to scan', () => {
      rtl(<ConnectPhone link={link} error={null} onClose={noop} />)
      expect(screen.queryByText(ASK)).toBeNull()
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: '' } })
      expect(screen.getByText(ASK)).toBeTruthy()
      expect(document.body.textContent).not.toContain('Scan with')
    })

    it.each(['my-box', null])('and so for all repos (common host: %s)', host => {
      const all = { host, servers: [{ repo: 'a', port: 8001, secure: false, token: 't1', pair: 'p1' }], skipped: [] }
      rtl(<ConnectPhone link={null} all={all} error={null} onClose={noop} />)
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'x' } })
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: '' } })
      expect(screen.getByText(ASK)).toBeTruthy()
      expect(document.body.textContent).not.toContain('Scan with')
      expect(screen.queryByLabelText('QR code')).toBeNull()
    })
  })

  describe('all repos on this host', () => {
    const all: PairAllInfo = {
      host: '192.168.1.5',
      servers: [
        { repo: 'a', port: 8001, secure: false, token: 't1', pair: 'p1' },
        { repo: 'b', port: 8002, secure: true, token: 't2', pair: 'p2' },
      ],
      skipped: [{ repo: 'c', port: 8003, reason: 'not reachable' }],
    }
    const qrFor = (text: string) => {
      const qr = qrcode(0, 'M')
      qr.addData(text)
      qr.make()
      const holder = document.createElement('div')
      holder.innerHTML = qr.createSvgTag({ cellSize: 4, margin: 4, scalable: true })
      return pathOf(holder.querySelector('svg'))
    }

    it('hides the pair-all option when the route is refused', () => {
      rtl(<ConnectPhone link={link} all={null} error={null} onClose={noop} />)
      expect(screen.queryByRole('checkbox')).toBeNull()
    })

    it('pair-all QR encodes every server and lists skipped ones', () => {
      rtl(<ConnectPhone link={link} all={all} error={null} onClose={noop} />)
      expect(screen.queryByText(/not reachable/)).toBeNull()
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect(screen.getByText(/c: not reachable/)).toBeTruthy()
      const url = pairAllUrl('192.168.1.5', all.servers)
      expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(url))
      const b64 = new URL(url.replace('eyeball://', 'http://')).searchParams.get('all')!
      expect(b64).not.toMatch(/[+/=]/)
      const json = atob(b64.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (b64.length % 4)) % 4))
      expect(JSON.parse(json)).toEqual(all.servers)
      expect(json).toBe(JSON.stringify(all.servers))
    })

    it('editing the host applies to the pair-all link', () => {
      rtl(<ConnectPhone link={link} all={all} error={null} onClose={noop} />)
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: '10.0.0.2' } })
      expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(pairAllUrl('10.0.0.2', all.servers)))
    })
    it('defaults the pair-all host to the name every sibling accepts', () => {
      const shared = { ...all, host: 'box.local' }
      rtl(<ConnectPhone link={link} all={shared} error={null} onClose={noop} />)
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect((screen.getByLabelText('Host') as HTMLInputElement).value).toBe('box.local')
      expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(pairAllUrl('box.local', all.servers)))
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect((screen.getByLabelText('Host') as HTMLInputElement).value).toBe('192.168.1.5')
    })

    it('asks for a shared host when the repos agree on none', () => {
      const none = { ...all, host: null }
      rtl(<ConnectPhone link={link} all={none} error={null} onClose={noop} />)
      expect(screen.queryByText(/Type a host every repo accepts/)).toBeNull()
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect(screen.getByText(/Type a host every repo accepts/)).toBeTruthy()
      fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'box.lan' } })
      expect(screen.queryByText(/Type a host every repo accepts/)).toBeNull()
      expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(pairAllUrl('box.lan', all.servers)))
    })

    it('too many repos for one QR shows a note instead of crashing', () => {
      const many = { ...all, servers: Array.from({ length: 40 }, (_, i) => ({ repo: `repo${i}`, port: 9000 + i, secure: true, token: 'x'.repeat(40), pair: 'y'.repeat(20) })) }
      rtl(<ConnectPhone link={link} all={many} error={null} onClose={noop} />)
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect(screen.getByText(/Too many repos for one code/)).toBeTruthy()
      fireEvent.click(screen.getByLabelText(/All repos on this host/))
      expect(screen.queryByText(/Too many repos/)).toBeNull()
    })

    describe('without a link of its own (the repo manager)', () => {
      const alone = (over: Partial<PairAllInfo> = {}) =>
        rtl(<ConnectPhone link={null} all={{ ...all, ...over }} error={null} onClose={noop} />)

      it('renders the QR for every repo, the skipped ones and no choice', () => {
        alone()
        expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(pairAllUrl('192.168.1.5', all.servers)))
        expect(screen.getByText(/c: not reachable/)).toBeTruthy()
        expect(screen.queryByRole('checkbox')).toBeNull()
        expect(screen.queryByText('Loading…')).toBeNull()
        expect(document.body.textContent).not.toContain('t1')
      })

      it('without a common host name, says where to give one and takes one typed', () => {
        alone({ host: null })
        expect(screen.queryByLabelText('QR code')).toBeNull()
        expect(screen.getByText(/allowed host names in Settings/)).toBeTruthy()
        fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'box.lan' } })
        expect(qrOf(screen.getByLabelText('QR code'))).toBe(qrFor(pairAllUrl('box.lan', all.servers)))
      })

      it('without a repo to connect to, says what one needs', () => {
        alone({ host: null, servers: [] })
        expect(screen.queryByLabelText('QR code')).toBeNull()
        expect(screen.queryByLabelText('Host')).toBeNull()
        expect(screen.getByText(/Reach from other devices/)).toBeTruthy()
        expect(screen.getByText(/c: not reachable/)).toBeTruthy()
      })

      it('too many repos: does not name a switch that is not there', () => {
        alone({ servers: Array.from({ length: 40 }, (_, i) => ({ repo: `repo${i}`, port: 9000 + i, secure: true, token: 'x'.repeat(40), pair: 'y'.repeat(20) })) })
        expect(screen.getByText(/Too many repos for one code/).textContent).not.toContain('Turn off')
      })
    })
  })
})
