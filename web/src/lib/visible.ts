/** What does not print, turns the writing direction or takes no room: the rule of `_visible` in the server's
 * `agentchat/trust.py`, and the blank signs that Unicode counts as letters or marks. */
const HIDDEN = String.raw`[^\P{Z} ]|[\p{Default_Ignorable_Code_Point}\u2800]`
const IN_TEXT = new RegExp(String.raw`([^\P{C}\n\t]|${HIDDEN})`, 'u')
const ON_ONE_LINE = new RegExp(String.raw`(\p{C}|${HIDDEN})`, 'u')
/** After a sign it only asks for its picture. */
const PICTURE = '\ufe0f'
const ENDS_WITH_SIGN = /\p{Extended_Pictographic}$/u

/** `code`: written out here, not in the text. */
export interface VisiblePart { text: string; code: boolean }

/** `text` with everything in it to be seen: a turn of the writing direction as \u202e. Line breaks and tabs stay,
 * unless it has to be on `oneLine`. */
export function visibleParts(text: string, oneLine = false): VisiblePart[] {
  const parts: VisiblePart[] = []
  // Split by a group, so every second piece is a hidden character.
  text.split(oneLine ? ON_ONE_LINE : IN_TEXT).forEach((piece, i, pieces) => {
    const code = i % 2 === 1 && !(piece === PICTURE && ENDS_WITH_SIGN.test(pieces[i - 1]))
    const last = parts.at(-1)
    if (last?.code === code) last.text += code ? codeOf(piece) : piece
    else if (piece) parts.push({ text: code ? codeOf(piece) : piece, code })
  })
  return parts
}

export function visible(text: string, oneLine = false): string {
  return visibleParts(text, oneLine).map(part => part.text).join('')
}

/** What joins one picture of several, as a woman and a computer, and the key signs such as 1 in a box. */
const JOINED = /(\p{Extended_Pictographic}[\u{1f3fb}-\u{1f3ff}]?\ufe0f?)\u200d(?=\p{Extended_Pictographic})/gu
const DRESSED = /(\p{Extended_Pictographic}|[0-9#*](?=\ufe0f\u20e3))\ufe0f/gu
/** Spaces that do not break: French has them in every sentence, but a shell takes them for letters. */
const FIXED_SPACES = /[\u00a0\u202f]/g
const EACH = new RegExp(IN_TEXT.source, 'gu')

/** Each character of a long text that is not seen, written as in `visible`: for text that is shown as it is. What
 * only makes a picture, or in words a space, is passed over. */
export function hiddenIn(text: string, inCode = false): string[] {
  const rest = text.replace(/\r\n/g, '\n').replace(JOINED, '$1').replace(DRESSED, '$1')
  return ((inCode ? rest : rest.replace(FIXED_SPACES, ' ')).match(EACH) ?? []).map(codeOf)
}

const SHORT = new Map([['\n', '\\n'], ['\r', '\\r'], ['\t', '\\t']])

/** As Python writes it. */
function codeOf(character: string): string {
  const number = character.codePointAt(0)!
  const hex = (digits: number) => number.toString(16).padStart(digits, '0')
  return SHORT.get(character) ?? (number < 0x100 ? `\\x${hex(2)}` : number < 0x10000 ? `\\u${hex(4)}` : `\\U${hex(8)}`)
}
