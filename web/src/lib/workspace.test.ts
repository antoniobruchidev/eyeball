import { describe, expect, it, vi } from 'vitest'
import { applyNoteIntent, visiblePanels } from './workspace'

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
