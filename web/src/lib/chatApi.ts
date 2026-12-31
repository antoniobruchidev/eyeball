import { DASHBOARD_HEADERS, gatedJson } from './api'
import { wsUrl } from './terminal'
import { unlockHeaders } from './terminalLock'

/** The chats with an agent: what the server's `agentchat/model.py` and
 * `chats.py` send, and one function for each of its routes. */

/** Whom a chat is with. `name` is for people. */
export interface ChatAgent { id: 'claude' | 'codex'; name: string }
export const CLAUDE: ChatAgent = { id: 'claude', name: 'Claude' }
export const CODEX: ChatAgent = { id: 'codex', name: 'Codex' }

export interface ChatAnswer {
  answer: 'allow' | 'always' | 'deny'
  reason: string | null
  /** For a choice: the text of each question, and what was answered. */
  answers: Record<string, string> | null
}

export interface ChatQuestion {
  id: string
  kind: 'permission' | 'choice' | 'plan'
  tool: string
  title: string
  input: Record<string, unknown>
  why: string | null
  /** For a command that is known to run in another folder than the chat's. */
  folder?: string
  always: { rules: string[]; saved: string } | null
  /** For a plan: the mode that its approval sets. */
  mode_after: string | null
  state: 'open' | 'answered' | 'gone'
  answer: ChatAnswer | null
}

/** A file that was uploaded for a message. */
export interface SentFile { id: string; name: string; size: number }

export interface UserItem { id: string; t: 'user'; text: string; from: 'owner' | 'eyeball'; files?: { name: string }[] }
export interface ReplyItem {
  id: string
  t: 'reply'
  text: string
  done: boolean
  /** The session's own file has it not, or at another place: what came before cannot be asked for by it. */
  unplaced?: boolean
}
export interface ActionItem {
  id: string
  t: 'action'
  tool: string
  input: Record<string, unknown>
  result: string | null
  failed: boolean
  /** It was not allowed, so it did not run. `failed` is true then too. */
  denied?: boolean
  /** As a reply's. */
  unplaced?: boolean
  done: boolean
}
export interface QuestionItem { id: string; t: 'question'; question: ChatQuestion }
export interface NoteItem { id: string; t: 'note'; text: string; offer: 'sign_in' | 'resume' | 'terminal' | null }
export type ChatItem = UserItem | ReplyItem | ActionItem | QuestionItem | NoteItem

export interface ChatState {
  id: string
  agent: string
  session_id: string | null
  /** Empty until the first message. */
  title: string
  branch: string | null
  status: 'starting' | 'idle' | 'working' | 'asking' | 'ended'
  mode: string | null
  /** Those the owner can pick; empty until it has started. `about`: what one means, if its name does not say it. */
  modes: { value: string; name: string; about: string | null }[]
  model: string | null
  models: { value: string; name: string }[]
  commands: { name: string; description: string }[]
  /** Messages that wait to be sent. `held`: until the owner sends another. */
  queue: { id: string; text: string; held: boolean; files?: SentFile[] }[]
  background: { id: string; text: string }[]
  /** The commands the agent handed to the owner and does not know the end of. */
  handoffs: { id: string; text: string }[]
  /** Why it ended, if not on purpose. */
  reason: string | null
}

/** A chat in the list. On a locked device the title and the reason are null, and `models`, `background` and `handoffs`
 * empty. */
export type ChatRow = Omit<ChatState, 'queue' | 'commands' | 'title'> & { title: string | null }

export type ChatFrame =
  | { f: 'snapshot'; state: ChatState; items: ChatItem[]; earlier: boolean }
  | { f: 'state'; state: ChatState }
  | { f: 'item'; item: ChatItem }
  | { f: 'piece'; id: string; text: string }

export interface ChatPage { items: ChatItem[]; earlier: boolean }

export interface SessionRow {
  session_id: string
  title: string
  branch: string | null
  cwd: string
  /** Seconds since 1970. */
  changed: number
  open:
    | { where: 'chat'; chat_id: string }
    | { where: 'terminal'; terminal_id: string }
    | { where: 'elsewhere' | 'unknown' }
    | null
}

export type Needs = 'trust' | 'terminal' | 'anyway' | 'chat' | 'end_background' | 'files'

/** Not done: the owner has to say something first, or go elsewhere. */
export class NeedsError extends Error {
  readonly needs: Needs
  /** The rest of the answer, such as `starts` or `terminal_id`. */
  readonly details: Record<string, unknown>
  constructor(message: string, needs: Needs, details: Record<string, unknown>) {
    super(message)
    this.needs = needs
    this.details = details
  }
}

/** The chat, or what was asked for in it, is not there any more. */
export class GoneError extends Error {}

/** The server may or may not have done what was asked: the request, or the
 * answer to it, was lost on the way. */
export class NoAnswerError extends Error {
  constructor() {
    super('Eyeball did not answer.')
  }
}

async function call<T>(method: string, path: string, body?: object): Promise<T> {
  return answered<T>(fetch(`/api/chats${path}`, {
    method,
    headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
    body: body && JSON.stringify(body),
  }))
}

async function answered<T>(request: Promise<Response>): Promise<T> {
  let response: Response | null = null
  let body
  try {
    response = await request
    body = await response.clone().json()  // all that the chats' routes answer is JSON
  } catch {
    // In front of them the server itself refuses in plain text, as when the login has ended.
    if (response === null || response.status < 400 || response.status >= 500) throw new NoAnswerError()
    return gatedJson<T>(Promise.resolve(response))
  }
  if (response.ok) return body as T
  const { detail, needs, ...details } = body
  if (typeof needs === 'string') throw new NeedsError(detail, needs as Needs, details)
  if (response.status === 404) throw new GoneError(detail)
  return gatedJson<T>(Promise.resolve(response))
}

const at = (id: string, rest = '') => `/${encodeURIComponent(id)}${rest}`

/** The chats with that agent. The server lists those of all. */
export async function listChats(agent: ChatAgent['id']): Promise<ChatRow[]> {
  return (await call<{ chats: ChatRow[] }>('GET', '')).chats.filter(chat => chat.agent === agent)
}

export async function listChatSessions(agent: ChatAgent['id']): Promise<SessionRow[]> {
  return (await call<{ sessions: SessionRow[] }>('GET', `/sessions?agent=${agent}`)).sessions
}

/** A new chat, or the one of a session. `trust` and `anyway` are the owner's
 * yes to what a NeedsError asked, the first with the digest of the list. */
export function openChat(
  agent: ChatAgent['id'], how: { session_id?: string; trust?: string; anyway?: true } = {},
): Promise<ChatState> {
  return call('POST', '', { agent, ...how })
}

export async function closeChat(id: string): Promise<void> {
  await call('DELETE', at(id))
}

/** For one socket, within seconds: fetch it right before opening that. */
export async function chatTicket(id: string): Promise<string> {
  return (await call<{ ticket: string }>('POST', at(id, '/ticket'))).ticket
}

export function openChatSocket(ticket: string): WebSocket {
  return new WebSocket(wsUrl(ticket, undefined, '/api/chats/ws'))
}

/** The items before the reply or action `before`. */
export function earlier(id: string, before: string): Promise<ChatPage> {
  return call('GET', at(id, `/earlier?before=${encodeURIComponent(before)}`))
}

/** Sends it, or lets it wait its turn. `files`: the ids of files uploaded to this chat. Its id. */
export async function sendMessage(id: string, text: string, files: string[] = []): Promise<string> {
  return (await call<{ id: string }>('POST', at(id, '/messages'), files.length > 0 ? { text, files } : { text })).id
}

/** What was in a message that was still waiting, and now is not. */
export function takeBack(id: string, messageId: string): Promise<{ text: string; files: SentFile[] }> {
  return call('DELETE', at(id, `/messages${at(messageId)}`))
}

/** Uploads a file for a later message. `onProgress` is told how many bytes are on their way. By XMLHttpRequest, since
 * fetch does not say that. */
export function uploadFile(id: string, file: File, onProgress: (bytes: number) => void, signal: AbortSignal): Promise<SentFile> {
  return answered(new Promise<Response>((resolve, reject) => {
    const request = new XMLHttpRequest()
    request.open('POST', `/api/chats${at(id, `/attachments?name=${encodeURIComponent(file.name)}`)}`)
    const headers = { ...DASHBOARD_HEADERS, ...unlockHeaders(), 'content-type': 'application/octet-stream' }
    for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value)
    request.upload.onprogress = event => onProgress(event.loaded)
    request.onload = () => resolve(new Response(request.responseText, { status: request.status }))
    request.onerror = request.onabort = () => reject(new TypeError('The upload was cut off.'))
    signal.addEventListener('abort', () => request.abort(), { once: true })
    request.send(file)
  }))
}

/** Takes away an uploaded file that was not sent. */
export async function removeFile(id: string, fileId: string): Promise<void> {
  await call('DELETE', at(id, `/attachments${at(fileId)}`))
}

export async function stopChat(id: string): Promise<void> {
  await call('POST', at(id, '/stop'))
}

export async function stopTask(id: string, taskId: string): Promise<void> {
  await call('POST', at(id, `/tasks${at(taskId)}/stop`))
}

export async function answerQuestion(id: string, questionId: string, answer: ChatAnswer): Promise<void> {
  await call('POST', at(id, `/questions${at(questionId)}/answer`), answer)
}

export async function changeSettings(id: string, settings: { mode?: string; model?: string }): Promise<void> {
  await call('PUT', at(id, '/settings'), settings)
}

/** Ends the chat and opens its session in a terminal tab, whose id it gives. */
export async function toTerminal(id: string, how: { end_background?: true; anyway?: true } = {}): Promise<string> {
  return (await call<{ terminal_id: string }>('POST', at(id, '/terminal'), how)).terminal_id
}

/** The words of a clip. Nothing is sent to the agent. */
export async function speak(id: string, clip: Blob): Promise<string> {
  return (await answered<{ text: string }>(fetch(`/api/chats${at(id, '/voice')}`, {
    method: 'POST',
    headers: { ...DASHBOARD_HEADERS, ...unlockHeaders(), 'content-type': clip.type || 'application/octet-stream' },
    body: clip,
  }))).text
}
