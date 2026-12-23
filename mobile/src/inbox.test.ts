import * as Speech from 'expo-speech';
import { createElement } from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { InboxItem, Reply } from './api';
import { ageOf, groupInbox, itemRoute, kindLabel, unreachableNames } from './inbox';
import { setRecording } from './micState';
import type { Server } from './servers';
import { useReplyPlayer } from './useReplyPlayer';

jest.mock('expo-speech', () => ({
  speak: jest.fn(),
  stop: jest.fn(async () => {}),
  getAvailableVoicesAsync: jest.fn(async () => []),
  maxSpeechInputLength: 4000,
}));
jest.mock('expo-audio', () => ({ setAudioModeAsync: jest.fn(async () => {}) }));

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const server = (id: string): Server => ({ id, project: id, conn: { ...conn, host: id } });
const item = (id: string, kind: 'reply' | 'permission', created_at: string): InboxItem => ({
  id, kind, session_id: 's1', created_at, first_line: id, message: kind === 'permission' ? 'allow?' : null,
  path: null, checkout: null, reason: null, is_dir: false,
});

const fileItem = (id: string, created_at: string, over: Partial<InboxItem> = {}): InboxItem => ({
  ...item(id, 'reply', created_at), kind: 'file', session_id: null, path: 'a/b.py', checkout: '/r', reason: 'look', is_dir: false, ...over,
});

describe('file rows', () => {
  it('sort among replies by time, after permission prompts', () => {
    const [group] = groupInbox([{
      server: server('a'),
      items: [
        item('r-old', 'reply', '2026-10-16T09:00:00+00:00'),
        fileItem('f', '2026-10-16T10:00:00+00:00'),
        item('p', 'permission', '2026-10-16T08:00:00+00:00'),
        item('r-new', 'reply', '2026-10-16T11:00:00+00:00'),
      ],
    }]);
    expect(group.items.map((i) => i.id)).toEqual(['p', 'r-new', 'f', 'r-old']);
  });

  it('open the file, or the tree for a directory; replies and prompts open nothing', () => {
    expect(itemRoute('k', fileItem('f1', '2026-10-16T10:00:00+00:00'))).toBe('/file?server=k&item=f1');
    expect(itemRoute('k', fileItem('f2', '2026-10-16T10:00:00+00:00', { path: 'src/x', is_dir: true }))).toBe('/server/k/files?prefix=src%2Fx');
    expect(itemRoute('k', item('r', 'reply', '2026-10-16T10:00:00+00:00'))).toBeNull();
  });

  it('are labelled file', () => {
    expect(kindLabel(fileItem('f', '2026-10-16T10:00:00+00:00'))).toBe('file');
    expect(kindLabel(item('r', 'reply', '2026-10-16T10:00:00+00:00'))).toBe('reply');
    expect(kindLabel(item('p', 'permission', '2026-10-16T10:00:00+00:00'))).toBe('needs permission');
  });
});

describe('groupInbox', () => {
  it('drops servers with nothing to catch up on', () => {
    const a = server('a');
    const b = server('b');
    const groups = groupInbox([{ server: a, items: [] }, { server: b, items: [item('r1', 'reply', '2026-10-16T10:00:00+00:00')] }]);
    expect(groups.map((g) => g.server)).toEqual([b]);
  });

  it('puts permission prompts first, then replies newest first', () => {
    const a = server('a');
    const [group] = groupInbox([{
      server: a,
      items: [
        item('r-old', 'reply', '2026-10-16T09:00:00+00:00'),
        item('p-old', 'permission', '2026-10-16T08:00:00+00:00'),
        item('r-new', 'reply', '2026-10-16T11:00:00+00:00'),
        item('p-new', 'permission', '2026-10-16T10:00:00+00:00'),
      ],
    }]);
    expect(group.items.map((i) => i.id)).toEqual(['p-new', 'p-old', 'r-new', 'r-old']);
  });

  it('orders the groups by their newest item', () => {
    const a = server('a');
    const b = server('b');
    const c = server('c');
    const groups = groupInbox([
      { server: a, items: [item('a1', 'reply', '2026-10-16T09:00:00+00:00')] },
      { server: b, items: [item('b1', 'permission', '2026-10-16T08:00:00+00:00'), item('b2', 'reply', '2026-10-16T12:00:00+00:00')] },
      { server: c, items: [item('c1', 'reply', '2026-10-16T10:00:00+00:00')] },
    ]);
    expect(groups.map((g) => g.server.id)).toEqual(['b', 'c', 'a']);
  });
});

describe('ageOf', () => {
  const now = Date.parse('2026-10-16T12:00:00Z');
  it('says how long an item has waited, in its largest unit', () => {
    expect(ageOf('2026-10-16T11:59:30+00:00', now)).toBe('now');
    expect(ageOf('2026-10-16T11:55:00+00:00', now)).toBe('5m');
    expect(ageOf('2026-10-16T09:00:00+00:00', now)).toBe('3h');
    expect(ageOf('2026-10-14T12:00:00+00:00', now)).toBe('2d');
    expect(ageOf('garbage', now)).toBe('now');
  });
});

const reply = (id: string, kinds: ('speak' | 'code')[]): Reply => ({
  id, created_at: '', markdown: '',
  segments: kinds.map((k, i) => (k === 'speak' ? { kind: 'speak', text: `s${i}` } : { kind: 'code', n: i, lang: '', text: `c${i}` })),
});

type Player = ReturnType<typeof useReplyPlayer>;

describe('useReplyPlayer', () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const speak = Speech.speak as jest.Mock;
  let player: Player;
  let renderer: ReactTestRenderer | null = null;
  const onFinished = jest.fn();

  function Probe({ speakerOn }: { speakerOn: boolean }) {
    player = useReplyPlayer(speakerOn, onFinished);
    return null;
  }

  const mount = async (speakerOn = true) => {
    await act(async () => { renderer = create(createElement(Probe, { speakerOn })); });
  };
  /** Each utterance ends as soon as it is spoken. */
  const speakInstantly = () => speak.mockImplementation((_t: string, o: { onDone: () => void }) => { setTimeout(o.onDone, 0); });
  const settle = async (ms = 0) => { await act(async () => { await jest.advanceTimersByTimeAsync(ms); }); };

  beforeEach(() => {
    jest.useFakeTimers();
    speak.mockReset();
    onFinished.mockReset();
    setRecording(false);
  });
  afterEach(async () => {
    await act(async () => { renderer?.unmount(); });
    renderer = null;
    jest.useRealTimers();
  });

  it('reports the reply as finished once its last segment has been spoken', async () => {
    speakInstantly();
    await mount();
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('a', ['speak', 'speak']), autoplay: true }); });
    await settle();
    await settle();
    expect(speak).toHaveBeenCalledTimes(2);
    expect(onFinished).toHaveBeenCalledTimes(1);
    expect(onFinished).toHaveBeenCalledWith('a');
    expect(player.state.phase).toBe('idle');
  });

  it('a reply ending in a code block finishes when Continue passes it', async () => {
    speakInstantly();
    await mount();
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('b', ['speak', 'code']), autoplay: true }); });
    for (let i = 0; i < 5; i++) await settle(700);   // speak, cue pause, cue, pause
    expect(player.state.phase).toBe('waiting');
    expect(onFinished).not.toHaveBeenCalled();
    await act(async () => { player.dispatch({ type: 'continue' }); });
    expect(onFinished).toHaveBeenCalledWith('b');
  });

  it('a reply cut short by the mic, the background or Close is not finished', async () => {
    await mount();   // speech never ends by itself here
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('c', ['speak']), autoplay: true }); });
    await settle();
    await act(async () => { setRecording(true); });
    expect(player.state.phase).toBe('idle');
    await act(async () => { setRecording(false); });
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('d', ['speak']), autoplay: true }); });
    await act(async () => { player.dispatch({ type: 'close' }); });
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('e', ['speak']), autoplay: true }); });
    await act(async () => { player.dispatch({ type: 'background' }); });
    expect(onFinished).not.toHaveBeenCalled();
  });

  it('speech that fails on the last segment still moves on but is not heard', async () => {
    speak.mockImplementation((t: string, o: { onDone: () => void; onError: () => void }) => {
      setTimeout(t === 's1' ? o.onError : o.onDone, 0);
    });
    await mount();
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('g', ['speak', 'speak']), autoplay: true }); });
    await settle();
    await settle();
    expect(speak).toHaveBeenCalledTimes(2);
    expect(player.state.phase).toBe('idle');
    expect(onFinished).not.toHaveBeenCalled();
  });

  it('Close (as when the screen loses focus) stops speech at once', async () => {
    await mount();
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('h', ['speak']), autoplay: true }); });
    await settle();
    expect(speak).toHaveBeenCalledTimes(1);
    (Speech.stop as jest.Mock).mockClear();
    await act(async () => { player.dispatch({ type: 'close' }); });
    expect(Speech.stop).toHaveBeenCalled();
    expect(player.state.phase).toBe('idle');
    expect(onFinished).not.toHaveBeenCalled();
  });

  it('mute stops speech and holds the reply as ready', async () => {
    await mount();
    await act(async () => { player.dispatch({ type: 'arrived', reply: reply('f', ['speak']), autoplay: true }); });
    await settle();
    await act(async () => { renderer!.update(createElement(Probe, { speakerOn: false })); });
    expect(player.state.phase).toBe('ready');
    expect(Speech.stop).toHaveBeenCalled();
    expect(onFinished).not.toHaveBeenCalled();
  });
});

describe('unreachableNames', () => {
  const a = server('alpha');
  const b = server('beta');
  const ok = { status: 'ok' as const, pending: 0, inbox: 0, room: 0 };
  const off = { status: 'offline' as const, pending: 0, inbox: 0, room: 0 };
  it('is null while some server has not answered its first poll', () => {
    expect(unreachableNames([a, b], {}, { alpha: off })).toBeNull();
  });
  it('is null once any server is up', () => {
    expect(unreachableNames([a, b], {}, { alpha: off, beta: ok })).toBeNull();
  });
  it('names every server when none is up and no role is known', () => {
    expect(unreachableNames([a, b], {}, { alpha: off, beta: off })).toEqual(['alpha', 'beta']);
  });
  it('names only the owner servers once roles are known', () => {
    expect(unreachableNames([a, b], { alpha: 'owner', beta: 'tester' }, { alpha: off, beta: ok })).toEqual(['alpha']);
  });
  it('leaves out the repos that do not run', () => {
    expect(unreachableNames([a, { ...b, off: true }], {}, { alpha: off })).toEqual(['alpha']);
  });
  it('is null with no servers at all', () => {
    expect(unreachableNames([], {}, {})).toBeNull();
  });
});
