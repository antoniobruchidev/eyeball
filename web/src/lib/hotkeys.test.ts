import { describe, expect, it } from 'vitest'
import { CHAT_CLASS, TERMINAL_CLASS, isTypingTarget } from './hotkeys'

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

  it('is true for anything inside the terminal panel, tabs included', () => {
    expect(TERMINAL_CLASS).toBe('terminal-panel')
    expect(isTypingTarget(element('button', TERMINAL_CLASS))).toBe(true)
  })

  it('is true for anything inside the Claude window', () => {
    expect(isTypingTarget(element('button', CHAT_CLASS))).toBe(true)
  })

  it('is false for the page at large', () => {
    expect(isTypingTarget(element('div'))).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})
