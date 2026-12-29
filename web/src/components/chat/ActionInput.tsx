import { changedLines } from '../../lib/chatActions'
import { Visible } from './Visible'

/** All of what a tool was given, as text: a command, a change, or its input. */
export function ActionInput({ tool, input }: { tool: string; input: Record<string, unknown> }) {
  if (tool === 'Bash' && typeof input.command === 'string') {
    const { command, description, ...rest } = input
    return (
      <>
        {description !== undefined && <p className="chat-about">Claude's description: <Visible text={asText(description)} /></p>}
        <TextBox text={command as string} />
        <Rest input={rest} />
      </>
    )
  }
  const change = changeOf(tool, input)
  if (!change) return <Rest input={input} />
  const lines = changedLines(change.before, change.after)
  return (
    <>
      <p className="chat-about chat-path"><Visible text={change.path} oneLine /></p>
      {lines.length === 0 ? <p className="chat-about">An empty file.</p> : (
        <>
          <Size lines={lines.length} characters={change.before.length + change.after.length} />
          <div className="chat-box chat-change">
            {lines.map((line, i) => (
              <div key={i} className={'chat-line' + (line.sign === '-' ? ' is-removed' : line.sign === '+' ? ' is-added' : '')}>
                {line.sign} <Visible text={line.text} />
              </div>
            ))}
          </div>
        </>
      )}
      <Rest input={change.rest} />
    </>
  )
}

/** The change an Edit or a Write makes; null for any other input. */
function changeOf(tool: string, input: Record<string, unknown>) {
  const { file_path: path, ...others } = input
  if (typeof path !== 'string') return null
  if (tool === 'Edit') {
    const { old_string: before, new_string: after, ...rest } = others
    if (rest.replace_all === false) delete rest.replace_all  // as if it were not there
    return typeof before === 'string' && typeof after === 'string' ? { path, before, after, rest } : null
  }
  const { content: after, ...rest } = others
  return tool === 'Write' && typeof after === 'string' ? { path, before: '', after, rest } : null
}

/** The fields that have no place of their own. */
export function Rest({ input }: { input: Record<string, unknown> }) {
  return Object.keys(input).length > 0 ? <TextBox text={asText(input)} /> : null
}

/** Text in a box that scrolls, and says so when there may be more than is seen. */
export function TextBox({ text, oneLine }: { text: string; oneLine?: boolean }) {
  return (
    <>
      <Size lines={text.replace(/\n$/, '').split('\n').length} characters={text.length} />
      <pre className="chat-box"><Visible text={text} oneLine={oneLine} /></pre>
    </>
  )
}

/** What may not fit the box, also in a narrow window. */
const MANY_LINES = 10
const MANY_CHARACTERS = 300

function Size({ lines, characters }: { lines: number; characters: number }) {
  if (lines > MANY_LINES) return <p className="chat-about">{lines} lines</p>
  return characters > MANY_CHARACTERS ? <p className="chat-about">{characters} characters</p> : null
}

const asText = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value, null, 2))
