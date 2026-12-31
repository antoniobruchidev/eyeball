import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../lib/chatApi'
import type { ChatAgent, ChatItem, ChatQuestion, ChatRow, ChatState } from '../../lib/chatApi'
import * as terminal from '../../lib/terminal'
import { Dock } from '../Dock'
import { ChatMenu } from './ChatMenu'
import { ChatPanel } from './ChatPanel'

/** Every state of a chat's window and menu, for each agent. Claude's are kept as they were before there was another. */

vi.mock('../../lib/chatApi', async original => ({
  ...(await original<typeof api>()), listChats: vi.fn(), listChatSessions: vi.fn(), closeChat: vi.fn(),
  chatTicket: vi.fn(), openChatSocket: vi.fn(), toTerminal: vi.fn(), openChat: vi.fn(),
}))
vi.mock('../../lib/terminal', async original => ({ ...(await original<typeof terminal>()), openSessionWith: vi.fn() }))

const { CLAUDE, CODEX } = api
const MODES = {
  claude: [
    { value: 'default', name: 'Asks first', about: null }, { value: 'acceptEdits', name: 'Accepts edits', about: null },
    { value: 'plan', name: 'Plans', about: null },
    { value: 'auto', name: 'Automatic', about: 'Claude decides by itself what needs asking.' },
  ],
  codex: [
    { value: 'workspace', name: 'Works in this repo', about: 'Changes files here.' },
    { value: 'read-only', name: 'Reads only', about: 'Asks before each change.' },
    { value: 'plan', name: 'Plans', about: null },
  ],
}

const chat = (agent: ChatAgent, over: Partial<ChatState> = {}): ChatState => ({
  id: 'c', agent: agent.id, session_id: 's', title: 'A title', branch: 'main', status: 'idle', mode: MODES[agent.id][0].value,
  modes: MODES[agent.id], model: null, models: [{ value: 'm', name: 'Model M' }], commands: [], queue: [], background: [],
  handoffs: [], reason: null, ...over,
})
const ask = (over: Partial<ChatQuestion>): ChatItem => ({ id: 'q', t: 'question', question: {
  id: 'q', kind: 'permission', tool: 'Bash', title: 'A question', input: {}, why: null, always: null, mode_after: null,
  state: 'open', answer: null, ...over,
} })
const note = (offer: 'sign_in' | 'resume'): ChatItem => ({ id: 'n', t: 'note', text: 'A note.', offer })
const TASKS = [{ id: 't', text: 'npm run dev' }]
const COMMANDS = [{ id: 'h', text: 'sudo true' }]

let socket: { onmessage?: (event: { data: string }) => void; close(): void }
const settle = () => act(async () => {})
const click = (name: string | RegExp) => act(async () => { fireEvent.click(screen.getByRole('button', { name })) })
const openPanel = async (agent: ChatAgent, over: Partial<ChatState> = {}, items: ChatItem[] = [], lock: 'none' | 'required' = 'none') => {
  const state = chat(agent, over)
  vi.mocked(api.listChats).mockResolvedValue([state as ChatRow])
  const view = render(<ChatPanel agent={agent} voice terminalLock={lock} />)
  await settle()
  if (lock === 'none') act(() => socket.onmessage?.({ data: JSON.stringify({ f: 'snapshot', state, items, earlier: false }) }))
  return view
}
function Menu({ agent, lock }: { agent: ChatAgent; lock?: 'required' }) {
  const [open, setOpen] = useState(false)
  return (
    <Dock open={[]} onActivate={() => setOpen(now => !now)} items={[{
      id: agent.id, title: agent.name, menuOpen: open, menu: (
        <ChatMenu
          agent={agent} open={open} onOpenChange={setOpen} terminalLock={lock} onChat={() => {}} onTerminal={() => {}}
          onWindow={() => {}}
        />
      ),
    }]} />
  )
}
const openMenu = async (agent: ChatAgent, lock?: 'required') => {
  render(<Menu agent={agent} lock={lock} />)
  await click(agent.name)
}
const newChat = () => act(async () => { fireEvent.click(screen.getByRole('menuitem', { name: 'New chat' })) })
const starts = (detail: string) => new api.NeedsError(detail, 'trust', { starts: {
  hooks: ['command: echo hook'], servers: [], allows: [], changes: [], brings: [], missed: [], digest: 'd',
} })

const confirm = vi.fn()
beforeEach(() => {
  confirm.mockReset().mockReturnValue(false)
  vi.stubGlobal('confirm', confirm)
  vi.mocked(api.chatTicket).mockReset().mockResolvedValue('t')
  vi.mocked(api.openChatSocket).mockReset().mockImplementation(() => {
    socket = { close() {} }
    return socket as unknown as WebSocket
  })
  vi.mocked(api.listChatSessions).mockReset().mockResolvedValue([
    { session_id: 's', title: 'Last one', branch: 'main', cwd: '/repo', changed: Date.now() / 1000 - 7200, open: null },
  ])
  vi.mocked(api.openChat).mockReset()
  vi.mocked(api.toTerminal).mockReset()
  vi.mocked(terminal.openSessionWith).mockReset()
})
afterEach(() => { vi.unstubAllGlobals() })

const STATES: Record<string, (agent: ChatAgent) => Promise<unknown>> = {
  starting: agent => openPanel(agent, { status: 'starting', session_id: null, mode: null, models: [], title: '' }),
  'starting, with a command': async agent => {
    await openPanel(agent, { status: 'starting', session_id: null, mode: null, models: [] })
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '/what' } })
    await click('Send')
  },
  idle: agent => openPanel(agent, {}, [{ id: 'u', t: 'user', text: 'hello', from: 'owner' }, { id: 'r', t: 'reply', text: '**hi**', done: true }]),
  'in its last mode': agent => openPanel(agent, { mode: MODES[agent.id].at(-1)!.value }),
  'an unknown command': async agent => {
    await openPanel(agent, { session_id: null })
    fireEvent.change(screen.getByRole('textbox'), { target: { value: '/what' } })
    await click('Send')
  },
  working: agent => openPanel(agent, {
    status: 'working', background: TASKS, handoffs: COMMANDS, queue: [{ id: 'm', text: 'later', held: false }],
  }, [{ id: 'a', t: 'action', tool: 'Bash', input: { command: 'ls' }, result: null, failed: false, done: false }]),
  'an action': async agent => {
    await openPanel(agent, {}, [{ id: 'a', t: 'action', tool: 'Bash', input: { command: 'ls', description: 'Lists' }, result: 'x', failed: false, done: true }])
    await click(/Ran 1 command/)
  },
  'asking for permission': async agent => {
    await openPanel(agent, { status: 'asking' }, [ask({
      title: `${agent.name} wants to run a command`, input: { command: 'ls', description: 'Lists' }, why: 'A reason.',
      always: { rules: ['ls'], saved: 'for this repo' },
    })])
    await click('Always allow...')
  },
  'asking what cannot be answered': agent => openPanel(agent, { status: 'asking' }, [ask({ kind: 'choice', tool: 'question', input: { odd: 1 } })]),
  'asking about a plan': agent => openPanel(agent, { status: 'asking' }, [ask({
    kind: 'plan', tool: 'plan', input: { plan: '# Do it' }, mode_after: MODES[agent.id][0].value,
  })]),
  ended: agent => openPanel(agent, { status: 'ended', reason: 'It ended.' }, [note('resume')]),
  'signed out, and no terminal took the command': async agent => {
    vi.mocked(terminal.openSessionWith).mockResolvedValue({ id: 't', typed: false })
    await openPanel(agent, {}, [note('sign_in')])
    await click('Sign in from a terminal')
  },
  'could not resume': async agent => {
    vi.mocked(api.openChat).mockRejectedValue('odd')
    await openPanel(agent, { status: 'ended' }, [note('resume')])
    await click('Resume')
  },
  'to a terminal, with something lost': async agent => {
    vi.mocked(api.toTerminal).mockRejectedValue(new api.NeedsError('x', 'end_background', { background: TASKS, handoffs: COMMANDS }))
    await openPanel(agent)
    await click('Open in terminal')
  },
  locked: agent => openPanel(agent, {}, [], 'required'),
  'the menu': agent => openMenu(agent),
  'the menu, locked': async agent => {
    await openMenu(agent, 'required')
    await newChat()
  },
  'the menu, starting': async agent => {
    vi.mocked(api.openChat).mockReturnValue(new Promise(() => {}))
    await openMenu(agent)
    await newChat()
  },
  'the menu, with the question of trust': async agent => {
    vi.mocked(api.openChat).mockRejectedValue(starts(`${agent.name} will start in this repo and can run what the repo sets up.`))
    await openMenu(agent)
    await newChat()
  },
  'the menu, after a start that failed': async agent => {
    vi.mocked(api.openChat).mockRejectedValue('odd')
    await openMenu(agent)
    await newChat()
  },
}
const page = () => document.body.innerHTML.replace(/_r_[0-9a-z]+_/g, 'ID').replaceAll('><', '>\n<')

describe('what each state says', () => {
  it.each(Object.keys(STATES))('is as it was for Claude: %s', async name => {
    await STATES[name](CLAUDE)
    expect(page()).toMatchSnapshot()
  })

  it.each(Object.keys(STATES))('speaks of Codex in its window: %s', async name => {
    await STATES[name](CODEX)
    expect(page()).not.toMatch(/claude/i)
    expect(page()).toContain('Codex')
  })

  it.each([
    [{ status: 'working' }, 'is still working.'], [{ status: 'asking' }, 'is waiting for your answer.'],
    [{ handoffs: COMMANDS }, 'would not hear how these commands end: sudo true.'],
  ] as [Partial<ChatState>, string][])('names the agent as a tab is closed: %j', async (over, what) => {
    for (const agent of [CLAUDE, CODEX]) {
      const { unmount } = await openPanel(agent, over)
      await click('Close A title')
      expect(confirm).toHaveBeenLastCalledWith(`${agent.name} ${what} End it?`)
      unmount()
    }
  })

  it('leaves the focus in the window that has it, when both are open', async () => {
    vi.mocked(api.listChats).mockImplementation(async agent => [chat(agent === 'claude' ? CLAUDE : CODEX, { id: agent }) as ChatRow])
    const sockets: { onmessage?: (event: { data: string }) => void; close(): void }[] = []
    vi.mocked(api.openChatSocket).mockImplementation(() => {
      sockets.push({ close() {} })
      return sockets.at(-1) as unknown as WebSocket
    })
    const { container } = render(<><ChatPanel agent={CLAUDE} /><ChatPanel agent={CODEX} /></>)
    await settle()
    const [claudes] = container.querySelectorAll<HTMLElement>('.chat-panel')
    claudes.focus()
    const show = (at: number, agent: ChatAgent) => act(() => sockets[at].onmessage?.({
      data: JSON.stringify({ f: 'snapshot', state: chat(agent, { id: agent.id }), items: [], earlier: false }),
    }))
    show(1, CODEX)
    expect(document.activeElement).toBe(claudes)
    show(0, CLAUDE)
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Write to Claude' }))
  })

  it.each([[CLAUDE, 'claude'], [CODEX, 'codex login --device-auth']] as const)('signs %j in with its own command', async (agent, command) => {
    vi.mocked(terminal.openSessionWith).mockResolvedValue({ id: 't', typed: true })
    await openPanel(agent, {}, [note('sign_in')])
    await click('Sign in from a terminal')
    expect(vi.mocked(terminal.openSessionWith).mock.calls).toEqual([[command]])
  })
})
