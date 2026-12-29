import { describe, expect, it } from 'vitest'
import { commandsFor, unknownCommand } from './chatCommands'

const commands = ['compact', 'context', 'plugin:do-it'].map(name => ({ name, description: '' }))
const names = (text: string) => commandsFor(text, commands).map(command => command.name)

describe('commandsFor', () => {
  it('lists what the first word can still become', () => {
    expect(names('/')).toEqual(['compact', 'context', 'plugin:do-it'])
    expect(names('/CO')).toEqual(['compact', 'context'])
    expect(names('/compact')).toEqual(['compact'])
  })

  it.each(['', 'co', ' /co', 'see /co', '/compact ', '/co mpact', '/co\n', '/x', '/etc/hosts'])('lists nothing for %j', text => {
    expect(names(text)).toEqual([])
  })
})

describe('unknownCommand', () => {
  it.each([
    ['/login', '/login'], ['/login now', '/login'], ['/tmp is full', '/tmp'], ['/a:b-c_1\nmore', '/a:b-c_1'], [' /login', '/login'],
    ['/compact', null], ['/compact keep the names', null], ['/plugin:do-it', null],
    ['/etc/hosts is wrong', null], ['/', null], ['/ is full', null], ['/what?', null], ['see /login', null],
  ])('%j: %j', (text, word) => {
    expect(unknownCommand(text, commands)).toBe(word)
  })
})
