import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  answerQuestion, changeSettings, chatTicket, closeChat, earlier, GoneError, listChats, listChatSessions, NeedsError, NoAnswerError,
  openChat, openChatSocket, sendMessage, speak, stopChat, stopTask, takeBack, toTerminal, removeFile, uploadFile,
} from './chatApi'
import { LockedError } from './terminalLock'

const answers = (status: number, body: unknown) => {
  const fetch = vi.fn().mockImplementation(async () => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}
const failure = (promise: Promise<unknown>) => promise.then(() => null, (error: unknown) => error)

afterEach(() => { vi.unstubAllGlobals() })

describe('chatApi', () => {
  it('calls each route as the server has it', async () => {
    const fetch = answers(200, { chats: [], sessions: [], ticket: 't', text: 'x', id: 'm', terminal_id: 's', items: [] })
    const said = async (call: Promise<unknown>) => {
      await call
      const [url, init] = fetch.mock.lastCall as [string, RequestInit]
      expect(new Headers(init.headers).get('x-eyeball-dashboard')).toBe('1')
      return [init.method, url, init.body === undefined ? undefined : JSON.parse(init.body as string)]
    }
    expect(await said(listChats('claude'))).toEqual(['GET', '/api/chats', undefined])
    expect(await said(listChatSessions('codex'))).toEqual(['GET', '/api/chats/sessions?agent=codex', undefined])
    expect(await said(openChat('claude'))).toEqual(['POST', '/api/chats', { agent: 'claude' }])
    expect(await said(openChat('claude', { session_id: 'u', trust: 'd1', anyway: true }))).toEqual(
      ['POST', '/api/chats', { agent: 'claude', session_id: 'u', trust: 'd1', anyway: true }])
    expect(await said(closeChat('c_1'))).toEqual(['DELETE', '/api/chats/c_1', undefined])
    expect(await said(chatTicket('c_1'))).toEqual(['POST', '/api/chats/c_1/ticket', undefined])
    expect(await said(earlier('c_1', 'msg_1:0'))).toEqual(['GET', '/api/chats/c_1/earlier?before=msg_1%3A0', undefined])
    expect(await said(sendMessage('c_1', 'hi'))).toEqual(['POST', '/api/chats/c_1/messages', { text: 'hi' }])
    expect(await said(sendMessage('c_1', '', ['f1']))).toEqual(['POST', '/api/chats/c_1/messages', { text: '', files: ['f1'] }])
    expect(await said(removeFile('c_1', 'f1'))).toEqual(['DELETE', '/api/chats/c_1/attachments/f1', undefined])
    expect(await said(takeBack('c_1', 'm_1'))).toEqual(['DELETE', '/api/chats/c_1/messages/m_1', undefined])
    expect(await said(stopChat('c_1'))).toEqual(['POST', '/api/chats/c_1/stop', undefined])
    expect(await said(stopTask('c_1', 't/1'))).toEqual(['POST', '/api/chats/c_1/tasks/t%2F1/stop', undefined])
    expect(await said(answerQuestion('c_1', 'q', { answer: 'deny', reason: 'no', answers: null }))).toEqual(
      ['POST', '/api/chats/c_1/questions/q/answer', { answer: 'deny', reason: 'no', answers: null }])
    expect(await said(changeSettings('c_1', { mode: 'plan' }))).toEqual(
      ['PUT', '/api/chats/c_1/settings', { mode: 'plan' }])
    expect(await said(toTerminal('c_1', { end_background: true }))).toEqual(
      ['POST', '/api/chats/c_1/terminal', { end_background: true }])
  })

  it('lists the chats of one agent only', async () => {
    answers(200, { chats: [{ id: 'a', agent: 'claude' }, { id: 'b', agent: 'codex' }, { id: 'c', agent: 'claude' }] })
    expect((await listChats('claude')).map(chat => chat.id)).toEqual(['a', 'c'])
    expect((await listChats('codex')).map(chat => chat.id)).toEqual(['b'])
  })

  it('sends a clip as it is and gives its words', async () => {
    const fetch = answers(200, { text: 'hello' })
    const clip = new Blob(['x'], { type: 'audio/webm' })
    expect(await speak('c_1', clip)).toBe('hello')
    const [url, init] = fetch.mock.lastCall as [string, RequestInit]
    expect([url, init.body, new Headers(init.headers).get('content-type')])
      .toEqual(['/api/chats/c_1/voice', clip, 'audio/webm'])
  })

  it('uploads a file as it is, and says how far it is', async () => {
    const made: FakeXhr[] = []
    class FakeXhr {
      upload: { onprogress?: (event: { loaded: number }) => void } = {}
      headers: Record<string, string> = {}
      status = 0
      responseText = ''
      opened: unknown[] = []
      body: unknown
      onload?: () => void
      onerror?: () => void
      onabort?: () => void
      constructor() { made.push(this) }
      open(...args: unknown[]) { this.opened = args }
      setRequestHeader(name: string, value: string) { this.headers[name.toLowerCase()] = value }
      send(body: unknown) { this.body = body }
      abort() { this.onabort?.() }
    }
    vi.stubGlobal('XMLHttpRequest', FakeXhr)
    const file = new File(['hello'], 'a & b.txt')
    const heard = vi.fn()
    let xhr!: FakeXhr
    const begin = (signal = new AbortController().signal) => {
      const done = uploadFile('c_1', file, heard, signal)
      xhr = made.at(-1)!
      return done
    }
    const ends = (status: number, body: unknown) => { xhr.status = status; xhr.responseText = JSON.stringify(body); xhr.onload?.() }

    const done = begin()
    expect(xhr.opened).toEqual(['POST', '/api/chats/c_1/attachments?name=a%20%26%20b.txt'])
    expect([xhr.body, xhr.headers['x-eyeball-dashboard']]).toEqual([file, '1'])
    xhr.upload.onprogress?.({ loaded: 3 })
    expect(heard).toHaveBeenCalledWith(3)
    ends(201, { id: 'f1', name: 'a.txt', size: 5 })
    expect(await done).toEqual({ id: 'f1', name: 'a.txt', size: 5 })

    const locked = failure(begin())
    ends(403, { detail: 'the terminal is locked', locked: true })
    expect(await locked).toBeInstanceOf(LockedError)
    const large = failure(begin())
    ends(413, { detail: 'Too large.' })
    expect(await large).toMatchObject({ message: 'Too large.' })
    const broken = failure(begin())
    xhr.onerror?.()
    expect(await broken).toBeInstanceOf(NoAnswerError)
    const stop = new AbortController()
    const stopped = failure(begin(stop.signal))
    stop.abort()
    expect(await stopped).toBeInstanceOf(NoAnswerError)
  })

  it('a refusal that needs something says what, with the rest of the answer', async () => {
    answers(409, { detail: 'Do you trust it?', needs: 'trust', starts: { hooks: ['x'], servers: [] } })
    const error = await failure(openChat('claude'))
    expect(error).toBeInstanceOf(NeedsError)
    expect(error).toMatchObject({
      message: 'Do you trust it?', needs: 'trust', details: { starts: { hooks: ['x'], servers: [] } },
    })
  })

  it('tells a locked device, a chat that is gone and any other refusal apart', async () => {
    answers(403, { detail: 'locked', locked: true })
    expect(await failure(chatTicket('c_1'))).toBeInstanceOf(LockedError)
    answers(404, { detail: 'There is no such chat.' })
    const gone = await failure(chatTicket('c_1'))
    expect(gone).toBeInstanceOf(GoneError)
    expect(gone).toMatchObject({ message: 'There is no such chat.' })
    answers(409, { detail: 'That message has been sent.' })
    const other = await failure(takeBack('c_1', 'm_1'))
    expect(other).not.toBeInstanceOf(NeedsError)
    expect(other).toMatchObject({ message: 'That message has been sent.' })
  })

  it('knows when the server gave no answer, so what was asked may have been done', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    expect(await failure(sendMessage('c_1', 'hi'))).toBeInstanceOf(NoAnswerError)
    // Something in between answered instead, or the answer broke off.
    for (const status of [200, 502]) {
      vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>', { status })))
      expect(await failure(takeBack('c_1', 'm_1'))).toBeInstanceOf(NoAnswerError)
    }
    answers(409, { detail: 'This chat has ended.' })
    expect(await failure(sendMessage('c_1', 'hi'))).not.toBeInstanceOf(NoAnswerError)
  })

  it('takes a refusal that is not JSON, as when the login has ended, for a refusal', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('login required', { status: 401, statusText: 'Unauthorized' })))
    const error = await failure(answerQuestion('c_1', 'q', { answer: 'allow', reason: null, answers: null }))
    expect(error).not.toBeInstanceOf(NoAnswerError)
    expect(error).toMatchObject({ message: 'Unauthorized' })
  })

  it('opens the socket of the chats with the ticket', () => {
    const opened: string[] = []
    vi.stubGlobal('WebSocket', class { constructor(url: string) { opened.push(url) } })
    openChatSocket('a b')
    expect(opened).toEqual([`ws://${window.location.host}/api/chats/ws?ticket=a%20b`])
  })
})
