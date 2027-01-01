import * as Speech from 'expo-speech';
import { createElement } from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { InboxItem, Reply } from './api';
import { ageOf, itemRoute, kindLabel, sortInbox } from './inbox';
import { setRecording } from './micState';
import { useReplyPlayer } from './useReplyPlayer';

jest.mock('expo-speech', () => ({
  speak: jest.fn(),
  stop: jest.fn(async () => {}),
  getAvailableVoicesAsync: jest.fn(async () => []),
  maxSpeechInputLength: 4000,
}));
jest.mock('expo-audio', () => ({ setAudioModeAsync: jest.fn(async () => {}) }));

const item = (id: string, kind: 'reply' | 'permission', created_at: string): InboxItem => ({
  id, kind, session_id: 's1', created_at, first_line: id, message: kind === 'permission' ? 'allow?' : null,
  path: null, checkout: null, reason: null, is_dir: false,
});

const fileItem = (id: string, created_at: string, over: Partial<InboxItem> = {}): InboxItem => ({
  ...item(id, 'reply', created_at), kind: 'file', session_id: null, path: 'a/b.py', checkout: '/r', reason: 'look', is_dir: false, ...over,
});

describe('sortInbox', () => {
  it('puts questions first, then replies and files by time, the newest first', () => {
    expect(sortInbox([
      item('r-old', 'reply', '2026-10-16T09:00:00+00:00'),
      item('p-old', 'permission', '2026-10-16T07:00:00+00:00'),
      fileItem('f', '2026-10-16T10:00:00+00:00'),
      item('p-new', 'permission', '2026-10-16T08:00:00+00:00'),
      item('r-new', 'reply', '2026-10-16T11:00:00+00:00'),
    ]).map((i) => i.id)).toEqual(['p-new', 'p-old', 'r-new', 'f', 'r-old']);
  });
});

describe('a row', () => {
  it('opens the file, the tree under a folder, or the terminal that asks; a reply plays instead', () => {
    expect(itemRoute('k', fileItem('f1', ''))).toBe('/repo/k/file?item=f1');
    expect(itemRoute('k', fileItem('f2', '', { path: 'src/x', is_dir: true }))).toBe('/repo/k/files?prefix=src%2Fx&checkout=%2Fr');
    expect(itemRoute('k', item('p', 'permission', ''))).toBe('/repo/k/terminal?session=s1');
    expect(itemRoute('k', item('r', 'reply', ''))).toBeNull();
  });

  it('are labelled file', () => {
    expect(kindLabel(fileItem('f', '2026-10-16T10:00:00+00:00'))).toBe('file');
    expect(kindLabel(item('r', 'reply', '2026-10-16T10:00:00+00:00'))).toBe('reply');
    expect(kindLabel(item('p', 'permission', '2026-10-16T10:00:00+00:00'))).toBe('needs permission');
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

it('a chat\u2019s question leads to the chat', () => {
  expect(itemRoute('a', { ...item('p', 'permission', '2027-01-01T10:00:00+00:00'), session_id: 'c_1a2b3c4d' })).toBe('/repo/a/chat/c_1a2b3c4d');
});
