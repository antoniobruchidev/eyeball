import { changedLines } from '../../lib/chatActions'

/** All of what a tool was given, as text: a command, a change, or its input. */
export function ActionInput({ tool, input }: { tool: string; input: Record<string, unknown> }) {
  if (tool === 'Bash' && typeof input.command === 'string') {
    const { command, description, ...rest } = input
    return (
      <>
        {description !== undefined && <p className="chat-about">{asText(description)}</p>}
        <pre className="chat-box">{command as string}</pre>
        <Rest input={rest} />
      </>
    )
  }
  const change = changeOf(tool, input)
  if (!change) return <Rest input={input} />
  return (
    <>
      <p className="chat-about">{change.path}</p>
      <div className="chat-box chat-change">
        {changedLines(change.before, change.after).map((line, i) => (
          <div key={i} className={'chat-line' + (line.sign === '-' ? ' is-removed' : line.sign === '+' ? ' is-added' : '')}>
            {line.sign} {line.text}
          </div>
        ))}
      </div>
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
    return typeof before === 'string' && typeof after === 'string' ? { path, before, after, rest } : null
  }
  const { content: after, ...rest } = others
  return tool === 'Write' && typeof after === 'string' ? { path, before: '', after, rest } : null
}

function Rest({ input }: { input: Record<string, unknown> }) {
  return Object.keys(input).length > 0 ? <pre className="chat-box">{asText(input)}</pre> : null
}

const asText = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value, null, 2))
