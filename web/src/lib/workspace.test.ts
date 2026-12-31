import { describe, expect, it, vi } from 'vitest'
import { applyNoteIntent, filesAllowed, visiblePanels } from './workspace'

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

describe('the Claude window', () => {
  it('renders only where chats exist', () => {
    const ctx = { hasPreview: false, terminal: true }
    expect(visiblePanels(['claude', 'queue'], ctx)).toEqual(['queue'])
    expect(visiblePanels(['claude', 'queue'], { ...ctx, claude: true })).toEqual(['claude', 'queue'])
  })

  it('and that of Codex go each by its own agent', () => {
    const ctx = { hasPreview: false, terminal: true }
    expect(visiblePanels(['claude', 'codex'], { ...ctx, codex: true })).toEqual(['codex'])
    expect(visiblePanels(['claude', 'codex'], { ...ctx, claude: true })).toEqual(['claude'])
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
