import type { ChatState } from './chatApi'

type Command = ChatState['commands'][number]

/** The commands that the first word of a draft can still become; none once it is followed by anything. */
export function commandsFor(text: string, commands: Command[]): Command[] {
  if (!/^\/\S*$/.test(text)) return []
  const begun = text.slice(1).toLowerCase()
  return commands.filter(({ name }) => name.toLowerCase().startsWith(begun))
}

/** The first word of a message, if it looks like a command and is not among `commands`. A path has another slash. */
export function unknownCommand(text: string, commands: Command[]): string | null {
  const word = text.trimStart().split(/\s/, 1)[0]
  if (!/^\/[\p{L}\p{N}_:-]+$/u.test(word)) return null
  return commands.some(({ name }) => `/${name}` === word) ? null : word
}
