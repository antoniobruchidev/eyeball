// A trial of the app's chat code against a real `eyeball serve`, with the tests' fake agent in Claude's place.
// Needs `uv sync` in the repo's root and `npm install` in mobile/ done once. Run: node mobile/scripts/chats-check.mts
// All it makes is in a folder of its own under TMPDIR, which it removes. It exits 1 if a point fails.
//
// The app's modules run as they are. Stand-ins: react-native (Platform, AppState), expo-constants and the React
// context that hands out the terminal lock. The lock itself is the app's, with a phone that always lets its owner in.
import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const here = dirname(fileURLToPath(import.meta.url));
const mobile = resolve(here, '..');
const source = resolve(mobile, '..');
const python = process.env.PYTHON ?? join(source, '.venv/bin/python');

const PASSWORD = 'correct horse';
const LONG_SESSION = '11111111-2222-4333-8444-555555555555'; // as the server's script writes it
const LONG_MESSAGES = 500;

const box = mkdtempSync(join(tmpdir(), 'chats-check-'));
const repo = join(box, 'repo');
const home = join(box, 'home');
const buzzFile = join(box, 'buzzes');
const serverLog: string[] = [];
let server: ChildProcess | null = null;

// --- the app's modules ---------------------------------------------------------------------------------------------

const STAND_INS: Record<string, string> = {
  'react-native': `
    const listeners = new Set();
    export const Platform = { OS: 'android' };
    export const AppState = {
      currentState: 'active',
      addEventListener: (_, run) => { listeners.add(run); return { remove: () => listeners.delete(run) }; },
      to(state) { this.currentState = state; for (const run of [...listeners]) run(state); },
    };`,
  'expo-constants': `export default { deviceName: 'Trial phone' };`,
  './TerminalLockContext': `export const useTerminalLock = () => ({ state: globalThis.trialLock });`,
};

async function appModules(): Promise<any> {
  const out = join(box, 'app.cjs');
  await build({
    stdin: {
      resolveDir: join(mobile, 'src'),
      loader: 'ts',
      contents: `
        export * as api from './api';
        export * as chats from './agentChatApi';
        export { ChatLink } from './chatSocket';
        export { useAgentChat } from './useAgentChat';
        export { agentOf, runningChats, isChatId } from './agentChats';
        export { noticesOf } from './chatItems';
        export { chatCardOf, chatDrawing } from './chatAsk';
        export { textOf } from './drawing';
        export { itemRoute } from './inbox';
        export { TerminalLockState } from './terminalLock';
        export { AppState } from 'react-native';
        export { createElement } from 'react';
        export { create } from 'react-test-renderer';`,
    },
    bundle: true, platform: 'node', format: 'cjs', outfile: out, logLevel: 'error',
    nodePaths: [join(mobile, 'node_modules')],
    // As Metro looks; esbuild would take ./markdown for Markdown.tsx.
    resolveExtensions: ['.ts', '.tsx', '.js', '.json'],
    define: { 'process.env.NODE_ENV': '"development"', __DEV__: 'true' },
    plugins: [{
      name: 'stand-ins',
      setup(b) {
        b.onResolve({ filter: /^(react-native|expo-constants|\.\/TerminalLockContext)$/ }, (a) => ({ path: a.path, namespace: 'stand-in' }));
        b.onLoad({ filter: /.*/, namespace: 'stand-in' }, (a) => ({ contents: STAND_INS[a.path], loader: 'js' }));
      },
    }],
  });
  return (await import(pathToFileURL(out).href)).default;
}

/** React Native's socket takes the headers third; Node's second. */
const NodeSocket = globalThis.WebSocket;
(globalThis as any).WebSocket = function (url: string, _protocols: undefined, options: { headers: Record<string, string> }) {
  return new NodeSocket(url, { headers: options.headers } as any);
};

const complain = console.error;
console.error = (...args: unknown[]) => { if (!String(args[0]).includes('react-test-renderer is deprecated')) complain(...args); };

// --- the server ----------------------------------------------------------------------------------------------------

const freePort = () => new Promise<number>((done, fail) => {
  const s = createServer();
  s.once('error', fail);
  s.listen(0, '127.0.0.1', () => {
    const { port } = s.address() as { port: number };
    s.close(() => done(port));
  });
});

/** Nothing of this computer's: its own HOME, and no variable that could point at another. */
const serverEnv = () => ({
  PATH: `${join(box, 'bin')}:/usr/bin:/bin`,
  HOME: home,
  TMPDIR: box,
  LANG: 'C.UTF-8',
  CLAUDE_CONFIG_DIR: join(box, 'claude-home'),
  CODEX_HOME: join(box, 'codex-home'),
  PYTHONPATH: join(source, 'src'),
});

async function startServer(port: number, previewPort: number): Promise<void> {
  const child = spawn(python, [join(here, 'chats-check-server.py'), String(port), String(previewPort), buzzFile],
    { cwd: repo, env: serverEnv(), stdio: ['pipe', 'pipe', 'pipe'] });
  server = child;
  for (const stream of [child.stdout!, child.stderr!]) stream.on('data', (d) => serverLog.push(String(d)));
  await until(async () => {
    if (child.exitCode !== null) throw new Error(`the server ended:\n${serverLog.join('')}`);
    return (await fetch(`http://localhost:${port}/api/config`).catch(() => null))?.ok;
  }, 'the server answers', 30_000);
}

async function stopServer(): Promise<void> {
  const child = server;
  server = null;
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  const gone = new Promise((done) => child.once('exit', done));
  child.kill('SIGTERM');
  const force = setTimeout(() => child.kill('SIGKILL'), 15_000);
  await gone;
  clearTimeout(force);
}

// Also what a signal ends, which skips the `finally` below.
process.on('exit', () => {
  server?.kill('SIGKILL');
  rmSync(box, { recursive: true, force: true, maxRetries: 3 });
});
for (const signal of ['SIGINT', 'SIGTERM'] as const) process.on(signal, () => process.exit(1));

// --- points --------------------------------------------------------------------------------------------------------

const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

async function until<T>(check: () => T | Promise<T>, what: string, ms = 10_000): Promise<NonNullable<T>> {
  const end = Date.now() + ms;
  for (;;) {
    const got = await check();
    if (got) return got as NonNullable<T>;
    if (Date.now() > end) throw new Error(`not within ${ms / 1000} s: ${what}`);
    await wait(20);
  }
}

function check(ok: unknown, what: string): asserts ok {
  if (!ok) throw new Error(what);
}

const same = (a: unknown, b: unknown, what: string) => check(JSON.stringify(a) === JSON.stringify(b), `${what}: ${JSON.stringify(a)?.slice(0, 300)} is not ${JSON.stringify(b)?.slice(0, 300)}`);

/** The refusal of `work`, which has to be one. */
async function refused(work: Promise<unknown>): Promise<{ kind?: string; lockReason?: string; message: string }> {
  try {
    await work;
  } catch (e) {
    return e as Error;
  }
  throw new Error('it was not refused');
}

let failed = 0;
let points = 0;
async function point(name: string, run: () => Promise<void>): Promise<void> {
  points += 1;
  try {
    await run();
    console.log(`ok      ${name}`);
  } catch (e) {
    failed += 1;
    console.log(`FAILED  ${name}: ${(e as Error).message}`);
  }
}

// --- the trial -----------------------------------------------------------------------------------------------------

async function trial(): Promise<void> {
  mkdirSync(join(repo, '.eyeball'), { recursive: true });
  writeFileSync(join(repo, '.eyeball/config.json'), '{}');
  mkdirSync(home);
  mkdirSync(join(box, 'bin'));
  // Never run: the fake agent stands in. The server only has to find it.
  writeFileSync(join(box, 'bin/claude'), '#!/bin/sh\nexit 1\n', { mode: 0o755 });
  execFileSync('git', ['init', '-q', '-b', 'main'], { cwd: repo, env: serverEnv() });

  const app = await appModules();
  const { api, chats, AppState } = app;
  const port = await freePort();
  let previewPort = await freePort();
  while (previewPort === port) previewPort = await freePort();
  await startServer(port, previewPort);

  /** The phone, from another device, and what a browser on the computer does. */
  const conn: any = { host: '127.0.0.1', port, secure: false, token: readFileSync(join(home, '.config/eyeball/remote_token'), 'utf8').trim() };
  api.setDeviceListener((_: unknown, secret: string) => { conn.device = secret; });

  async function computer(method: string, path: string, body?: object): Promise<any> {
    const res = await fetch(`http://localhost:${port}${path}`, {
      method,
      headers: { 'x-eyeball-dashboard': '1', 'content-type': 'application/json' },
      body: body && JSON.stringify(body),
    });
    const answer = await res.json().catch(() => null);
    if (!res.ok) throw new Error(`computer ${method} ${path}: HTTP ${res.status} ${JSON.stringify(answer)}`);
    return answer;
  }
  const newChat = async () => (await computer('POST', '/api/chats', { agent: 'claude' })).id as string;
  const viewers = async (id: string) => (await computer('GET', '/trial/viewers'))[id] as number | undefined;
  /** Of chats; the new phone buzzed once too. */
  const buzzes = () => (existsSync(buzzFile) ? readFileSync(buzzFile, 'utf8').split('\n').filter((k) => k && k !== 'device') : []);
  const notices = async (id: string) => (await api.listInbox(conn)).filter((i: any) => i.session_id === id);

  const lock = new app.TerminalLockState({
    authenticate: async () => true,
    hasScreenLock: async () => true,
    secure: { get: async () => null, set: async () => {}, del: async () => {} },
    unlockServer: api.unlockTerminal,
    lockServer: api.lockTerminal,
  });
  (globalThis as any).trialLock = lock;
  const token = () => lock.tokenFor(conn) as string | undefined;
  const unlock = async () => same((await lock.unlockHost(conn.host, [conn], PASSWORD, false)).kind, 'ok', 'the unlock');

  /** One open page of a chat: the app's hook, which holds the link, the reducer and the socket. */
  function open(id: string) {
    /** What the hook gave last; nothing before its first render. */
    const page: any = { got: { view: { state: null, items: [] } } };
    function Page(_: { version: number }) {
      page.got = app.useAgentChat({ conn }, id);
      return null;
    }
    let version = 0;
    const tree = app.create(app.createElement(Page, { version }));
    const off = lock.subscribe(() => tree.update(app.createElement(Page, { version: ++version })));
    page.view = () => page.got.view;
    page.items = () => page.got.view.items;
    page.close = () => { off(); tree.unmount(); };
    page.phase = (wanted: string, ms?: number) => until(() => page.got.phase === wanted, `the page is ${wanted}, not ${page.got.phase}`, ms);
    page.status = (wanted: string) => until(() => page.got.view.state?.status === wanted, `the chat is ${wanted}, not ${page.got.view.state?.status}`);
    page.question = (qid: string) => until(() => page.got.view.items.find((i: any) => i.id === qid)?.question, `question ${qid} is on the page`);
    page.reply = (start: string) => until(() => page.got.view.items.find((i: any) => i.t === 'reply' && i.done && i.text.startsWith(start)), `a reply "${start}..."`);
    return page;
  }

  await point('a new phone has to be let in on the computer', async () => {
    same((await refused(chats.listChats(conn))).kind, 'pending', 'the first request');
    const { devices } = await computer('GET', '/api/devices');
    const mine = devices.filter((d: any) => d.state === 'pending');
    same(mine.length, 1, 'phones that wait');
    await computer('POST', `/api/devices/${mine[0].id}/allow`, { name: 'Trial phone' });
    same(await chats.listChats(conn), [], 'the chats');
  });

  const id = await newChat();

  await point('without a terminal password: listed without its title, no_password for everything else', async () => {
    const [row] = await chats.listChats(conn);
    same([row.id, row.title, row.status], [id, null, 'idle'], 'the row');
    same((await refused(chats.chatTicket(conn, id))).lockReason, 'no_password', 'the ticket');
    same((await refused(chats.openQuestions(conn, id))).lockReason, 'no_password', 'the questions');
    same((await refused(chats.sendMessage(conn, id, 'say no'))).lockReason, 'no_password', 'a message');
    const page = open(id);
    try {
      await page.phase('locked');
      same([page.got.refusal, page.items().length], ['no_password', 0], 'what the page knows');
      same(await viewers(id), 0, 'viewers');
    } finally {
      page.close();
    }
  });

  execFileSync(python, ['-c', 'import sys\nfrom eyeball import termlock\ntermlock.PasswordFile(termlock.config_dir() / "terminal_password").set(sys.argv[1])', PASSWORD],
    { env: serverEnv() });

  await point('with a password it is locked until the phone unlocks', async () => {
    same((await refused(chats.chatTicket(conn, id))).lockReason, 'locked', 'the ticket');
    await unlock();
    check(token(), 'no token');
  });

  const page = open(id);

  await point('the chat is followed: a snapshot, then live', async () => {
    await page.phase('live');
    same([page.view().state.id, page.view().state.agent_name, page.items().length, page.view().earlier], [id, 'Claude', 0, false], 'the view');
    same(await viewers(id), 1, 'viewers');
  });

  await point('a message from the phone, and its reply as it is written', async () => {
    await chats.sendMessage(conn, id, 'say hello from the phone', token());
    await until(() => page.items().some((i: any) => i.t === 'reply' && !i.done && i.text), 'a piece of the reply');
    await page.reply('You said hello from the phone');
    await page.status('idle');
    same(page.items().map((i: any) => [i.t, i.text.trim()]), [['user', 'say hello from the phone'], ['reply', 'You said hello from the phone']], 'the items');
    same((await chats.listChats(conn, token()))[0].title, 'say hello from the phone', 'the title');
  });

  await point('the reply leaves one notice that pairs with the reply on the page, and buzzes', async () => {
    const found = await notices(id);
    same(found.map((n: any) => n.kind), ['reply'], 'the notices');
    const reply = await page.reply('You said hello');
    same([...app.noticesOf(page.items(), found)], [[reply.id, found[0].id]], 'the pairing');
    same((await api.getInboxItem(conn, found[0].id)).markdown, reply.text, 'its text');
    same(app.agentOf(await chats.listChats(conn, token()), found[0]), 'Claude', 'whose it is');
    same(buzzes(), ['reply'], 'the buzzes');
    const spoken = await chats.spokenReply(conn, id, reply.id, token());
    check(spoken.segments.length > 0 && spoken.markdown === reply.text, 'the spoken reply');
  });

  await point('a question answered by the phone: notice without the command, card, answer', async () => {
    await chats.sendMessage(conn, id, 'ask one', token());
    const question = await page.question('q-one');
    await page.status('asking');
    same((await notices(id)).filter((n: any) => n.kind === 'reply').length, 0, 'reply notices after the phone wrote');
    const [asked] = await chats.openQuestions(conn, id, token());
    const notice = (await notices(id)).find((n: any) => n.id === asked.item);
    check(notice, `no notice has the id ${asked.item}`);
    same([asked.question.id, notice.kind, notice.message], ['q-one', 'permission', 'Claude wants to use Bash'], 'question and notice');
    check(!JSON.stringify(await api.listInbox(conn)).includes('secret-one'), 'the command is in the inbox');
    same(app.itemRoute('repo', notice).includes(id), true, 'the notice leads to the chat');
    same(buzzes(), ['reply', 'permission'], 'the buzzes');
    const drawing = app.chatDrawing(question, 'Claude');
    const card = app.chatCardOf(question, { unlocked: true, given: undefined, readAt: Date.now(), drawing, agentName: 'Claude' });
    check(card.kind === 'open' && drawing.ask.allow && drawing.whole, `the card: ${JSON.stringify(card)}`);
    const drawn = drawing.blocks.map((b: any) => app.textOf(b.text)).join('\n');
    check(drawn.includes('echo secret-one'), `the command is not on the card: ${drawn}`);
    await chats.answerChat(conn, id, 'q-one', { answer: 'allow', reason: null, answers: null }, token());
    await page.reply('The answer for one was allow');
    await until(() => page.items().find((i: any) => i.id === 'q-one').question.state === 'answered', 'the question is answered');
    await page.status('idle');
    check(!(await notices(id)).some((n: any) => n.kind === 'permission'), 'the notice is still there');
  });

  await point('a question answered on the computer a moment before the phone', async () => {
    await chats.sendMessage(conn, id, 'ask two', token());
    await page.question('q-two');
    await computer('POST', `/api/chats/${id}/questions/q-two/answer`, { answer: 'deny', reason: 'not now' });
    await page.reply('The answer for two was deny not now');
    const late = await refused(chats.answerChat(conn, id, 'q-two', { answer: 'allow', reason: null, answers: null }, token()));
    same(late.message, 'Already answered.', 'the late yes');
    same(page.items().find((i: any) => i.id === 'q-two').question.answer.answer, 'deny', 'the answer shown');
    check(!(await notices(id)).some((n: any) => n.kind === 'permission'), 'the notice is still there');
  });

  await point('two open questions: a notice each, and answering one leaves the other', async () => {
    await chats.sendMessage(conn, id, 'two pair', token());
    await page.question('q-pair-a');
    await page.question('q-pair-b');
    const both = await chats.openQuestions(conn, id, token());
    same(both.map((q: any) => q.question.id), ['q-pair-a', 'q-pair-b'], 'the open questions');
    const ids = (await notices(id)).filter((n: any) => n.kind === 'permission').map((n: any) => n.id);
    same([...ids].sort(), both.map((q: any) => q.item).sort(), 'their notices');
    await chats.answerChat(conn, id, 'q-pair-a', { answer: 'allow', reason: null, answers: null }, token());
    await page.reply('The answer for pair-a was allow');
    same(await chats.openQuestions(conn, id, token()), [both[1]], 'what is left');
    same((await notices(id)).filter((n: any) => n.kind === 'permission').map((n: any) => n.id), [both[1].item], 'the notice left');
    same(page.items().find((i: any) => i.id === 'q-pair-b').question.state, 'open', 'the other question');
    await chats.answerChat(conn, id, 'q-pair-b', { answer: 'deny', reason: null, answers: null }, token());
    await page.reply('The answer for pair-b was deny');
    await page.status('idle');
  });

  await point('a message that waits is taken back, and Stop ends the turn with no reply notice', async () => {
    await chats.sendMessage(conn, id, 'long work', token());
    await page.reply('Still at it');
    await page.status('working');
    const waiting = await chats.sendMessage(conn, id, 'say later', token());
    await until(() => page.view().state.queue.some((m: any) => m.id === waiting), 'it waits');
    same(await chats.takeBack(conn, id, waiting, token()), 'say later', 'the words that came back');
    await until(() => page.view().state.queue.length === 0, 'the queue is empty');
    const before = buzzes().length;
    await chats.stopChat(conn, id, token());
    await page.status('idle');
    await wait(200);
    same(buzzes().length, before, 'buzzes');
    check(!(await notices(id)).some((n: any) => n.kind === 'reply'), 'a reply notice after Stop');
  });

  await point('away and back: the server loses the viewer, and nothing is missing or twice after', async () => {
    AppState.to('background');
    await page.phase('away');
    await until(async () => (await viewers(id)) === 0, 'no viewer is left');
    await computer('POST', `/api/chats/${id}/messages`, { text: 'say while you were away' });
    await until(async () => (await computer('GET', '/api/chats')).chats[0].status === 'idle', 'the turn is over');
    AppState.to('active');
    await page.phase('live');
    await page.reply('You said while you were away');
    const ids = page.items().map((i: any) => i.id);
    same(ids.length, new Set(ids).size, 'doubled items');
    const other = open(id);
    await other.phase('live');
    same(page.items(), other.items(), 'what the page has, against a fresh one');
    other.close();
    await until(async () => (await viewers(id)) === 1, 'one viewer');
  });

  await point('a chat left right after it was opened: the server has no viewer left', async () => {
    const left = await newChat();
    const first = open(left);
    await until(async () => (await viewers(left)) === 1, 'an opened chat has its viewer');
    first.close();
    await until(async () => (await viewers(left)) === 0, 'and loses it');
    // So that it is known that each of them did begin to connect.
    const plain = globalThis.fetch;
    let tickets = 0;
    globalThis.fetch = ((url: any, init: any) => {
      if (String(url).endsWith(`/api/chats/${left}/ticket`)) tickets += 1;
      return plain(url, init);
    }) as typeof fetch;
    const pages = [0, 0, 1, 2, 3, 5, 8, 12, 20, 40];
    const links = [0, 5, 15];
    for (const ms of pages) {
      const brief = open(left);
      if (ms) await wait(ms);
      brief.close();
    }
    // The link by itself, closed in the same tick, and between its ticket and its socket.
    for (const ms of links) {
      const link = new app.ChatLink({
        ticket: () => chats.chatTicket(conn, left, token()),
        socket: (ticket: string) => {
          const ws = new NodeSocket(chats.chatSocketUrl(conn, ticket), { headers: api.terminalSocketHeaders(conn) } as any);
          return { close: () => ws.close() };
        },
        later: () => () => {}, onFrame: () => {}, onPhase: () => {},
      });
      link.start();
      if (ms) await wait(ms);
      link.dispose();
    }
    await wait(1000);
    globalThis.fetch = plain;
    // One left in the same tick need not have asked for its ticket; each of the others has.
    const waited = [...pages, ...links].filter((ms) => ms > 0).length;
    check(tickets >= waited, `only ${tickets} tickets were asked for, of at least ${waited}`);
    same(await viewers(left), 0, 'viewers');
    await computer('DELETE', `/api/chats/${left}`);
  });

  await point('earlier messages of a long chat join without a hole or a double', async () => {
    const long = (await computer('POST', '/api/chats', { agent: 'claude', session_id: LONG_SESSION, anyway: true })).id;
    const wanted = Array.from({ length: LONG_MESSAGES }, (_, n) => `message ${n}`);
    const reading = open(long);
    try {
      await reading.phase('live');
      check(reading.view().earlier && reading.items().length < LONG_MESSAGES, `the first page has ${reading.items().length}`);
      let pages = 0;
      while (reading.view().earlier) {
        const before = reading.items().length;
        await reading.got.loadEarlier();
        await until(() => reading.items().length > before || !reading.view().earlier, 'a page is added');
        check(++pages < 10, 'it never ends');
      }
      same(reading.items().map((i: any) => i.text), wanted, `all ${LONG_MESSAGES} after ${pages} pages`);
      // Far older than what the server's chat lists: it is read out of the session.
      const old = reading.items().find((i: any) => i.t === 'reply');
      same((await chats.spokenReply(conn, long, old.id, token())).markdown, 'message 1', 'an old reply to speak');
      AppState.to('background');
      await reading.phase('away');
      await computer('POST', `/api/chats/${long}/messages`, { text: 'say one more' });
      await until(async () => (await computer('GET', '/api/chats')).chats.find((c: any) => c.id === long).status === 'idle', 'the turn is over');
      AppState.to('active');
      await reading.phase('live');
      await reading.reply('You said one more');
      same(reading.items().map((i: any) => i.text.trim()), [...wanted, 'say one more', 'You said one more'], 'after being away');
    } finally {
      reading.close();
    }
    await computer('DELETE', `/api/chats/${long}`);
  });

  await point('a chat that ended says why; once closed on the computer it is gone', async () => {
    const dying = await newChat();
    const watching = open(dying);
    try {
      await watching.phase('live');
      await chats.sendMessage(conn, dying, 'ask last', token());
      await watching.question('q-last');
      // Its helpers still ask while the program ends.
      await computer('POST', `/api/chats/${dying}/messages`, { text: 'die' });
      same((await chats.openQuestions(conn, dying, token())).length, 1, 'a message waits behind the question');
      await chats.answerChat(conn, dying, 'q-last', { answer: 'deny', reason: null, answers: null }, token());
      await watching.status('ended');
      same(watching.view().state.reason, 'The program stopped by itself.', 'why');
      const rows = await chats.listChats(conn, token());
      check(!app.runningChats(rows).some((r: any) => r.id === dying), 'it still counts as running');
      same((await refused(chats.sendMessage(conn, dying, 'say more', token()))).message, 'This chat has ended.', 'a message');
      await computer('DELETE', `/api/chats/${dying}`);
      await watching.phase('gone');
      same((await refused(chats.sendMessage(conn, dying, 'say more', token()))).kind, 'gone', 'a message to a gone chat');
      same((await refused(chats.openQuestions(conn, dying, token()))).kind, 'gone', 'its questions');
      same(await notices(dying), [], 'its notices');
    } finally {
      watching.close();
    }
  });

  await point('a chat that ends with a question open takes its notice with it', async () => {
    const closing = await newChat();
    await chats.sendMessage(conn, closing, 'ask open', token());
    await until(async () => (await notices(closing)).length === 1, 'the notice');
    await computer('DELETE', `/api/chats/${closing}`);
    same(await notices(closing), [], 'its notices');
  });

  await point('the unlock ends: the text goes from the page, and comes back after the next unlock', async () => {
    await page.phase('live');
    const had = page.items().length;
    check(had > 0, 'nothing on the page');
    await api.lockTerminal(conn, token()); // ended on the computer's side; the phone is not told but by the socket
    await page.phase('locked');
    same([page.items().length, page.view().state, token()], [0, null, undefined], 'what stays');
    await until(async () => (await viewers(id)) === 0, 'no viewer is left');
    same((await chats.listChats(conn))[0].title, null, 'the title without the unlock');
    await unlock();
    await page.phase('live');
    same(page.items().length, had, 'items after the unlock');
  });

  await point('the server goes and comes back: away, then locked, then the chat is gone', async () => {
    await chats.sendMessage(conn, id, 'ask across', token());
    await page.question('q-across');
    await stopServer();
    await page.phase('away', 15_000);
    same((await refused(chats.listChats(conn, token()))).kind, 'unreachable', 'the list');
    await startServer(port, previewPort);
    // The server knows no unlock from before.
    await page.phase('locked', 15_000);
    same(page.items().length, 0, 'items');
    await unlock();
    await page.phase('gone');
    same(await chats.listChats(conn, token()), [], 'the chats');
    check(!(await api.listInbox(conn)).some((i: any) => i.kind === 'permission'), 'a question of the old server is still noticed');
    const next = await newChat();
    const fresh = open(next);
    await fresh.phase('live');
    fresh.close();
  });

  page.close();
}

try {
  await trial();
  console.log(`\n${points - failed} of ${points} points ok`);
} catch (e) {
  failed += 1;
  console.log(`FAILED  the trial could not go on: ${(e as Error).stack}`);
} finally {
  await stopServer();
  if (failed) console.log(`\n--- the server said ---\n${serverLog.join('').slice(-4000)}`);
}
process.exit(failed ? 1 : 0);
