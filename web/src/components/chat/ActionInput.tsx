import { Fragment } from 'react'
import { changedLines, patchLines, patchOf } from '../../lib/chatActions'
import type { ChangedLine, FileChange } from '../../lib/chatActions'
import type { ChatAgent } from '../../lib/chatApi'
import { Visible } from './Visible'

/** All of what a tool was given, as text: a command, a change, or its input. */
export function ActionInput({ agent, tool, input }: { agent: ChatAgent; tool: string; input: Record<string, unknown> }) {
  // For Codex, all that stands beside a command or a change is put there by Eyeball, and so are the rights it asks for.
  const isCodex = agent.id === 'codex'
  const Others = isCodex ? Named : Rest
  if (tool.startsWith('mcp__')) return <Given input={input} />
  if (tool === 'Bash' && typeof input.command === 'string') {
    const { command, description, ...rest } = input
    const folder = isCodex && typeof rest.folder === 'string' ? rest.folder : null
    if (folder !== null) delete rest.folder
    return (
      <>
        {folder !== null && <OtherFolder folder={folder} />}
        {description !== undefined && <p className="chat-about">{agent.name}'s description: <Visible text={asText(description)} /></p>}
        <TextBox text={command as string} />
        <Others input={rest} />
      </>
    )
  }
  const patch = tool === 'Patch' ? patchOf(input) : null
  if (patch) {
    const { changes: _, ...rest } = input
    return (
      <>
        {patch.map((change, i) => <PatchedFile key={i} change={change} />)}
        <Others input={rest} />
      </>
    )
  }
  if (isCodex && tool === 'Permissions') return <Named input={input} />
  const change = changeOf(tool, input)
  if (!change) return <Rest input={input} />
  return (
    <>
      <p className="chat-about chat-path"><Visible text={change.path} oneLine /></p>
      <Lines lines={changedLines(change.before, change.after)} characters={change.before.length + change.after.length}
        none="An empty file." />
      <Rest input={change.rest} />
    </>
  )
}

/** One file of a Patch, with all of its change. */
function PatchedFile({ change }: { change: FileChange }) {
  const { path, kind, moved_to: movedTo, diff, ...rest } = change
  const become = kind === 'add' ? 'new file' : kind === 'delete' ? 'deleted' : kind === 'update' ? null : kind
  return (
    <>
      <p className="chat-about chat-path"><Visible text={path} oneLine /></p>
      {become !== null && <p className="chat-about"><Visible text={become} oneLine /></p>}
      {movedTo !== undefined && (
        <p className="chat-about">moved to <span className="chat-path"><Visible text={movedTo} oneLine /></span></p>
      )}
      <Lines lines={patchLines(change)} characters={diff.length}
        none={kind === 'add' || kind === 'delete' ? 'An empty file.' : 'No line is changed.'} />
      <Rest input={rest} />
    </>
  )
}

/** The lines of a change. `none`: what is said if there are none. */
function Lines({ lines, characters, none }: { lines: ChangedLine[]; characters: number; none: string }) {
  if (lines.length === 0) return <p className="chat-about">{none}</p>
  return (
    <>
      <Size lines={lines.length} characters={characters} />
      <div className="chat-box chat-change">
        {lines.map((line, i) => (
          <div key={i} className={'chat-line' + (line.sign === '-' ? ' is-removed' : line.sign === '+' ? ' is-added' : '')}>
            {line.sign && `${line.sign} `}<Visible text={line.text} />
          </div>
        ))}
      </div>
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

export function OtherFolder({ folder }: { folder: string }) {
  return <p className="chat-about">Runs in another folder than the chat: <span><Visible text={folder} oneLine /></span></p>
}

/** Fields whose names are words for people. */
function Named({ input }: { input: Record<string, unknown> }) {
  return Object.entries(input).map(([name, value]) => {
    if (['string', 'number', 'boolean'].includes(typeof value)) {
      const said = typeof value === 'boolean' ? (value ? 'yes' : 'no') : String(value)
      return <p key={name} className="chat-right">{name}: <span><Visible text={said} oneLine /></span></p>
    }
    const isList = Array.isArray(value) && value.every(each => typeof each === 'string')
    if (!isList && (typeof value !== 'object' || value === null || Array.isArray(value))) {
      return <Rest key={name} input={{ [name]: value }} />
    }
    return (
      <Fragment key={name}>
        <p className="chat-right">{name}:</p>
        {isList
          ? <ul className="chat-named">{value.map((each, i) => <li key={i}><Visible text={each} oneLine /></li>)}</ul>
          : <div className="chat-named"><Named input={value as Record<string, unknown>} /></div>}
      </Fragment>
    )
  })
}

/** What the tool of a server was given: each name with its value, in a place of its own, so that none passes for a line of
 * Eyeball. */
function Given({ input }: { input: Record<string, unknown> }) {
  if (Object.keys(input).length === 0) return null
  return (
    <>
      <p className="chat-about">What the tool is given:</p>
      <div className="chat-given">
        {Object.entries(input).map(([name, value]) => (
          <Fragment key={name}>
            <p className="chat-given-name"><Visible text={name} oneLine /></p>
            <TextBox text={asText(value)} />
          </Fragment>
        ))}
      </div>
    </>
  )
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
