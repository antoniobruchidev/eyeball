import { visibleParts } from '../../lib/visible'

/** Text from outside, as it is, with what hides in it written out. */
export function Visible({ text, oneLine }: { text: string; oneLine?: boolean }) {
  return visibleParts(text, oneLine).map((part, i) => (
    part.code ? <span key={i} className="chat-code">{part.text}</span> : part.text
  ))
}
