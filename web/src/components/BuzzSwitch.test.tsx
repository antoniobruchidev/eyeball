import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BuzzSwitch } from './BuzzSwitch'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function Host({ initial }: { initial?: boolean }) {
  const [buzz, setBuzz] = useState(initial)
  return <BuzzSwitch buzz={buzz} onSaved={setBuzz} onError={() => {}} />
}
const box = () => screen.getByLabelText('Buzz my phone') as HTMLInputElement

describe('BuzzSwitch', () => {
  it('is on unless the server says buzz is false', () => {
    const { unmount } = render(<Host />)
    expect(box().checked).toBe(true)
    unmount()
    render(<Host initial={false} />)
    expect(box().checked).toBe(false)
  })

  it('PUTs the new value to /api/config and reflects the saved one', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ buzz: false }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    render(<Host initial={true} />)
    fireEvent.click(box())
    await waitFor(() => expect(box().checked).toBe(false))
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/config')
    expect(init.method).toBe('PUT')
    expect(JSON.parse(init.body)).toEqual({ buzz: false })
  })

  it('keeps the old value and reports when the save fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('nope', { status: 500 })))
    const onError = vi.fn()
    render(<BuzzSwitch buzz={true} onSaved={() => {}} onError={onError} />)
    fireEvent.click(box())
    await waitFor(() => expect(onError).toHaveBeenCalled())
    expect(box().checked).toBe(true)
  })
})
