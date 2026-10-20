import { describe, expect, it, vi } from 'vitest'
import { applyNoteIntent, commandsAllowed, filesAllowed, visiblePanels } from './workspace'

describe('visiblePanels', () => {
  it('hides an open preview while the task has none, and keeps it open', () => {
    const open = ['queue', 'preview'] as const
    expect(visiblePanels([...open], { hasPreview: false, terminal: true })).toEqual(['queue'])
    expect(visiblePanels([...open], { hasPreview: true, terminal: true })).toEqual(['queue', 'preview'])
  })

  it('never shows the terminal when the server has it off', () => {
    expect(visiblePanels(['terminal', 'services'], { hasPreview: false, terminal: false }))
      .toEqual(['services'])
  })
})

describe("Claude's commands", () => {
  it('renders the commands and hidden windows only when allowed', () => {
    const open = ['commands', 'hidden', 'queue'] as const
    expect(visiblePanels([...open], { hasPreview: false, terminal: true })).toEqual(['queue'])
    expect(visiblePanels([...open], { hasPreview: false, terminal: true, commands: true }))
      .toEqual(['commands', 'hidden', 'queue'])
  })

  it('allows them for the owner with the terminal on, never for a tester or probe', () => {
    expect(commandsAllowed({ terminal: true, role: 'owner' })).toBe(true)
    expect(commandsAllowed({ terminal: false, role: 'owner' })).toBe(false)
    expect(commandsAllowed({ terminal: true, role: 'tester' })).toBe(false)
    expect(commandsAllowed({ terminal: true, role: 'probe' })).toBe(false)
    expect(commandsAllowed({ terminal: true })).toBe(false)
    expect(commandsAllowed(null)).toBe(false)
  })
})

describe('applyNoteIntent', () => {
  it('focuses the note for f', () => {
    const target = { focus: vi.fn(), adopt: vi.fn() }
    applyNoteIntent({ kind: 'focus' }, target)
    expect(target.focus).toHaveBeenCalledOnce()
    expect(target.adopt).not.toHaveBeenCalled()
  })

  it('adopts a screening finding', () => {
    const target = { focus: vi.fn(), adopt: vi.fn() }
    applyNoteIntent({ kind: 'adopt', text: 'badge overlaps' }, target)
    expect(target.adopt).toHaveBeenCalledWith('badge overlaps')
  })
})

describe('Files', () => {
  it('is the owner\'s alone', () => {
    expect(filesAllowed({ role: 'owner' })).toBe(true)
    expect(filesAllowed({ role: 'tester' })).toBe(false)
    expect(filesAllowed({ role: 'probe' })).toBe(false)
    expect(filesAllowed({})).toBe(false)
    expect(filesAllowed(null)).toBe(false)
  })

  it('renders the files window only when allowed', () => {
    expect(visiblePanels(['files', 'queue'], { hasPreview: false, terminal: true })).toEqual(['queue'])
    expect(visiblePanels(['files', 'queue'], { hasPreview: false, terminal: true, files: true }))
      .toEqual(['files', 'queue'])
  })
})
