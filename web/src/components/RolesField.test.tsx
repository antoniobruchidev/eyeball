import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RolesField } from './RolesField'

describe('RolesField', () => {
  it('saves the parsed list on blur when it changed', () => {
    const onSave = vi.fn(async () => true)
    render(<RolesField roles={['guest']} onSave={onSave} />)
    const input = screen.getByLabelText('roles')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'guest, admin ' } })
    fireEvent.blur(input)
    expect(onSave).toHaveBeenCalledWith(['guest', 'admin'])
  })

  it('writes nothing when a blur changed nothing', () => {
    const onSave = vi.fn(async () => true)
    render(<RolesField roles={['guest', 'admin']} onSave={onSave} />)
    const input = screen.getByLabelText('roles')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'guest,admin' } })
    fireEvent.blur(input)
    expect(onSave).not.toHaveBeenCalled()
  })
})

describe('RolesField failed save', () => {
  it('keeps the typed text when onSave resolves false', async () => {
    const onSave = vi.fn(async () => false)
    render(<RolesField roles={['guest']} onSave={onSave} />)
    const input = screen.getByLabelText('roles') as HTMLInputElement
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'guest, admin' } })
    fireEvent.blur(input)
    await waitFor(() => expect(onSave).toHaveBeenCalled())
    await Promise.resolve()
    expect(input.value).toBe('guest, admin')
  })
})
