import {
  answerChat, chatSocketUrl, chatTicket, earlierItems, hearClip, listChats, openQuestions, sendMessage, spokenReply, stopChat, takeBack,
} from './agentChatApi';
import { resetDeviceGate } from './api';

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', device: 'dev', secure: false };
const respond = (status: number, body: unknown) => ({
  status, ok: status >= 200 && status < 300, url: '', headers: { get: () => null }, clone() { return this; }, json: async () => body,
}) as unknown as Response;
const fetchMock = jest.fn();
beforeEach(() => {
  fetchMock.mockReset();
  resetDeviceGate();
  global.fetch = fetchMock as unknown as typeof fetch;
});
const call = (n = 0) => {
  const [url, init] = fetchMock.mock.calls[n];
  return { url: url.replace('http://10.0.0.2:7317/api/chats', ''), method: init.method ?? 'GET', body: init.body, headers: init.headers };
};

describe('the list of chats', () => {
  it('goes with the unlock only where there is one', async () => {
    fetchMock.mockResolvedValue(respond(200, { chats: [{ id: 'c_1' }] }));
    await expect(listChats(conn)).resolves.toEqual([{ id: 'c_1' }]);
    expect(call().url).toBe('');
    expect(call().headers).not.toHaveProperty('x-eyeball-terminal-unlock');
    await listChats(conn, 'U');
    expect(call(1).headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U', 'x-eyeball-dashboard': '1' });
  });
  it('is empty on an older server, and fails where the server fails', async () => {
    fetchMock.mockResolvedValueOnce(respond(404, { detail: 'Not Found' }));
    await expect(listChats(conn)).resolves.toEqual([]);
    fetchMock.mockResolvedValueOnce(respond(500, {}));
    await expect(listChats(conn)).rejects.toMatchObject({ kind: 'server' });
  });
});

describe('one chat', () => {
  it('each route has its method, address and body', async () => {
    fetchMock.mockResolvedValue(respond(200, { ticket: 'T', id: 'm_1', text: 'words', items: [], earlier: false, questions: [{ question: { id: 'q' }, item: 'p_1' }] }));
    await expect(chatTicket(conn, 'c_1', 'U')).resolves.toBe('T');
    await expect(earlierItems(conn, 'c_1', 'r 1', 'U')).resolves.toMatchObject({ items: [], earlier: false });
    await expect(sendMessage(conn, 'c_1', 'hello', 'U')).resolves.toBe('m_1');
    await expect(takeBack(conn, 'c_1', 'm_1', 'U')).resolves.toBe('words');
    await stopChat(conn, 'c_1', 'U');
    await answerChat(conn, 'c_1', 'q_1', { answer: 'deny', reason: 'no', answers: null }, 'U');
    await expect(openQuestions(conn, 'c_1', 'U')).resolves.toEqual([{ question: { id: 'q' }, item: 'p_1' }]);
    expect(fetchMock.mock.calls.map((_, n) => [call(n).method, call(n).url, call(n).body])).toEqual([
      ['POST', '/c_1/ticket', undefined],
      ['GET', '/c_1/earlier?before=r%201', undefined],
      ['POST', '/c_1/messages', '{"text":"hello"}'],
      ['DELETE', '/c_1/messages/m_1', undefined],
      ['POST', '/c_1/stop', undefined],
      ['POST', '/c_1/questions/q_1/answer', '{"answer":"deny","reason":"no","answers":null}'],
      ['GET', '/c_1/questions', undefined],
    ]);
    for (const n of fetchMock.mock.calls.keys()) expect(call(n).headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });
  it('a reply in spoken parts is a Reply, made now', async () => {
    jest.useFakeTimers({ now: new Date('2027-01-01T10:00:00Z') });
    fetchMock.mockResolvedValue(respond(200, { id: 'r1', markdown: 'Hi', segments: [{ kind: 'speak', text: 'Hi' }] }));
    await expect(spokenReply(conn, 'c_1', 'r1', 'U')).resolves.toEqual(
      { id: 'r1', markdown: 'Hi', segments: [{ kind: 'speak', text: 'Hi' }], created_at: '2027-01-01T10:00:00.000Z' });
    expect(call().url).toBe('/c_1/replies/r1/spoken');
    jest.useRealTimers();
  });
  it('a clip goes raw and comes back as words', async () => {
    fetchMock.mockResolvedValue(respond(200, { text: 'run the tests' }));
    const clip = {} as Blob;
    await expect(hearClip(conn, 'c_1', clip, 'U')).resolves.toBe('run the tests');
    expect([call().method, call().url, call().body]).toEqual(['POST', '/c_1/voice', clip]);
    expect(call().headers).toMatchObject({ 'content-type': 'application/octet-stream' });
  });
  it('what is not there is gone, and a locked terminal is locked', async () => {
    fetchMock.mockResolvedValue(respond(404, { detail: 'There is no such chat.' }));
    const all = [
      chatTicket(conn, 'c_1'), earlierItems(conn, 'c_1', 'r'), sendMessage(conn, 'c_1', 'x'), takeBack(conn, 'c_1', 'm'), stopChat(conn, 'c_1'),
      answerChat(conn, 'c_1', 'q', { answer: 'allow', reason: null, answers: null }), openQuestions(conn, 'c_1'), spokenReply(conn, 'c_1', 'r'),
      hearClip(conn, 'c_1', {} as Blob),
    ];
    for (const one of all) await expect(one).rejects.toMatchObject({ kind: 'gone', message: 'There is no such chat.' });
    fetchMock.mockResolvedValue(respond(403, { detail: 'terminal locked', locked: true }));
    await expect(openQuestions(conn, 'c_1', 'U')).rejects.toMatchObject({ kind: 'locked', lockReason: 'locked' });
  });
  it('the socket has its ticket in the address', () => {
    expect(chatSocketUrl(conn, 'a b')).toBe('ws://10.0.0.2:7317/api/chats/ws?ticket=a%20b');
    expect(chatSocketUrl({ ...conn, secure: true }, 'T')).toBe('wss://10.0.0.2:7317/api/chats/ws?ticket=T');
  });
});

it('what came before is waited for as long as the computer reads it', async () => {
  jest.useFakeTimers();
  fetchMock.mockImplementation((_url, init) => new Promise((_resolve, reject) => init.signal.addEventListener('abort', () => reject(new Error('aborted')))));
  let failed: unknown = null;
  earlierItems(conn, 'c_1', 'r', 'U').catch((e) => { failed = e; });
  await jest.advanceTimersByTimeAsync(61_000);
  expect(failed).toBeNull();
  await jest.advanceTimersByTimeAsync(10_000);
  expect(failed).toMatchObject({ kind: 'unreachable', timedOut: true });
  jest.useRealTimers();
});

it('a reply to speak may have to be read out of the session, and is waited for as long', async () => {
  jest.useFakeTimers();
  fetchMock.mockImplementation((_url, init) => new Promise((_resolve, reject) => init.signal.addEventListener('abort', () => reject(new Error('aborted')))));
  let failed: unknown = null;
  spokenReply(conn, 'c_1', 'r', 'U').catch((e) => { failed = e; });
  await jest.advanceTimersByTimeAsync(61_000);
  expect(failed).toBeNull();
  await jest.advanceTimersByTimeAsync(10_000);
  expect(failed).toMatchObject({ kind: 'unreachable', timedOut: true });
  jest.useRealTimers();
});

it.each([
  ['the list', () => listChats(conn), { chats: {} }],
  ['the list, empty', () => listChats(conn), null],
  ['the questions', () => openQuestions(conn, 'c_1'), {}],
  ['earlier items', () => earlierItems(conn, 'c_1', 'r'), { earlier: true }],
  ['a sent message', () => sendMessage(conn, 'c_1', 'x'), {}],
  ['a message taken back', () => takeBack(conn, 'c_1', 'm'), { text: 7 }],
  ['a reply', () => spokenReply(conn, 'c_1', 'r'), { id: 'r', markdown: 'x' }],
  ['a clip', () => hearClip(conn, 'c_1', {} as Blob), {}],
] as const)('an answer of an unknown shape is an error: %s', async (_name, call_, body) => {
  fetchMock.mockResolvedValue(respond(200, body));
  await expect(call_()).rejects.toMatchObject({ kind: 'server' });
});
