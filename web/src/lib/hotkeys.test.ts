import { describe, expect, it } from 'vitest'
import { isTypingTarget } from './hotkeys'

function element(tag: string, parentClass?: string): HTMLElement {
  const node = document.createElement(tag)
  if (parentClass) {
    const parent = document.createElement('div')
    parent.className = parentClass
    parent.appendChild(node)
  }
  return node
}

describe('isTypingTarget', () => {
  it('is true for form fields', () => {
    expect(isTypingTarget(element('input'))).toBe(true)
    expect(isTypingTarget(element('textarea'))).toBe(true)
  })

  it('is true for anything inside the terminal drawer', () => {
    expect(isTypingTarget(element('div', 'terminal-drawer'))).toBe(true)
  })

  it('is false for the page at large', () => {
    expect(isTypingTarget(element('div'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})
