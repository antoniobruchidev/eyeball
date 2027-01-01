import { AppState, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { AgentChatPage } from './AgentChatPage';
import { ApiError } from './api';
import { forgetDrafts } from './drafts';
import type { OpenRepo } from './RepoScreen';

/** The page with its real hooks: of the chat, the voice and the reading aloud. Only the phone and the computer are
 * stand-ins. */

const mockTicket = jest.fn(async () => 'tick');
const mockSpoken = jest.fn();
const mockHear = jest.fn();
const mockSend = jest.fn();
jest.mock('./agentChatApi', () => ({
  ...jest.requireActual('./agentChatApi'), chatTicket: () => mockTicket(), spokenReply: () => mockSpoken(), hearClip: () => mockHear(), sendMessage: () => mockSend(),
}));
jest.mock('./api', () => ({ ...jest.requireActual('./api'), getConfig: async () => ({ terminal: true, voice: true }) }));
const mockLock = { token: 'U' as string | undefined, tokenFor: () => mockLock.token, forget: jest.fn() };
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ state: mockLock, needsUnlock: () => mockLock.token === undefined }) }));
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ask: async () => false, sheet: null }) }));
jest.mock('./ServersContext', () => ({ useServers: () => ({ dismiss: jest.fn() }) }));
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { router: { push: jest.fn() }, useFocusEffect: (f: () => void) => useEffect(f, [f]), useNavigation: () => ({ dispatch: jest.fn() }) };
});
jest.mock('expo-router/react-navigation', () => ({ usePreventRemove: () => {}, HeaderHeightContext: jest.requireActual('react').createContext(0) }));
jest.mock('expo-keep-awake', () => ({ activateKeepAwakeAsync: async () => {}, deactivateKeepAwake: async () => {} }));
const mockRecorder = { prepareToRecordAsync: async () => {}, record: jest.fn(), stop: jest.fn(async () => {}), uri: 'file:///a.m4a' };
const mockPlayer = { playing: false, pause: () => {}, play: () => {}, replace: () => {} };
jest.mock('expo-audio', () => ({
  AudioModule: { requestRecordingPermissionsAsync: async () => ({ granted: true }) }, RecordingPresets: {}, setAudioModeAsync: async () => {},
  useAudioPlayer: () => mockPlayer, useAudioPlayerStatus: () => mockPlayer, useAudioRecorder: () => mockRecorder,
}));
jest.mock('expo-speech', () => ({ speak: jest.fn(), stop: async () => {}, getAvailableVoicesAsync: async () => [], maxSpeechInputLength: 4000 }));

class Wire {
  static last: Wire;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() { Wire.last = this; }
  close() {}
}

const state = (status: string) => ({
  id: 'c_1', agent: 'codex', agent_name: 'Codex', session_id: 'x', title: 't', branch: null, status, mode: null, modes: [], model: null, models: [],
  commands: [], queue: [], background: [], handoffs: [], reason: null,
});
const frame = (f: object) => act(async () => { Wire.last.onmessage?.({ data: JSON.stringify(f) }); });
const repo = { key: 'r', name: 'shop', conn: { host: 'h', port: 1, token: 't' }, computer: null, row: null, status: { key: 'r', status: 'ok', items: [], sessions: [], chats: [] } } as unknown as OpenRepo;
const real = global.WebSocket;
let tree: ReactTestRenderer;
const el = () => <AgentChatPage key="c_1" repo={repo} id="c_1" />;
const redraw = () => act(async () => { tree.update(el()); });
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const words = () => {
  const out: string[] = [];
  const walk = (x: unknown): void => { if (typeof x === 'string') out.push(x); else if (Array.isArray(x)) x.forEach(walk); else if (x) walk((x as { children: unknown }).children); };
  walk(tree.toJSON());
  return out.join('\n');
};
const button = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress && typeof x.type !== 'string')[0];
const press = (label: string) => act(async () => { button(label).props.onPressIn?.(); button(label).props.onPress(); });
const record = async () => {
  await press('Speak to Codex');
  await pass(2000);
  expect(mockRecorder.record).toHaveBeenCalled();
  mockRecorder.stop.mockClear();
};

beforeEach(async () => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  mockLock.token = 'U';
  mockHear.mockResolvedValue('fix the queue');
  (global as { WebSocket: unknown }).WebSocket = Wire;
  Object.defineProperty(AppState, 'currentState', { value: 'active', configurable: true });
  await act(async () => { tree = create(el()); });
  await frame({ f: 'snapshot', state: state('idle'), items: [{ id: 'r1', t: 'reply', text: 'hello', done: true }], earlier: false });
});
afterEach(async () => {
  await act(async () => tree.unmount());
  global.WebSocket = real;
  forgetDrafts('r');
  jest.useRealTimers();
});

it('the unlock ends while it records: the recording stops, and the take is there after the unlock', async () => {
  await record();
  mockLock.token = undefined;
  await redraw();
  await pass(100);
  expect(mockRecorder.stop).toHaveBeenCalled();
  expect(words()).not.toContain('hello');
  mockLock.token = 'U';
  await redraw();
  await pass(100);
  await frame({ f: 'snapshot', state: state('idle'), items: [], earlier: false });
  expect(button('Send your message to Codex')).toBeDefined();
  expect(mockSend).not.toHaveBeenCalled();
});

it('the chat ends while it records: the recording stops, and the take can be thrown away', async () => {
  await record();
  await frame({ f: 'state', state: state('ended') });
  await pass(100);
  expect(mockRecorder.stop).toHaveBeenCalled();
  expect(words()).toContain('This chat has ended.');
  expect(button('Send your message to Codex').props.disabled).toBe(true);
  await press('Discard your message');
  expect(button('Discard your message')).toBeUndefined();
  expect(tree.root.findAllByType(TextInput)).toHaveLength(0);
});

it('the chat ends while the words are on their way: they are shown, with a way to discard', async () => {
  let refuse!: (e: unknown) => void;
  mockSend.mockReturnValue(new Promise((_r, reject) => { refuse = reject; }));
  jest.spyOn(globalThis, 'fetch').mockResolvedValue({ blob: async () => ({ size: 1 }) } as unknown as Response);
  await record();
  await press('Stop recording');
  await pass(100);
  await press('Send your message to Codex');
  await frame({ f: 'state', state: state('ended') });
  await act(async () => refuse(new ApiError('server', 'This chat has ended.')));
  expect(words()).toContain('Not sent: This chat has ended. — you said: fix the queue');
  await press('Discard your message');
  expect(words()).not.toContain('fix the queue');
});

it('a Play that fails in an ended chat says why', async () => {
  mockSpoken.mockRejectedValue(new ApiError('server', 'There is no such reply.'));
  await frame({ f: 'state', state: state('ended') });
  await press('Play');
  await pass(100);
  expect(words()).toContain('There is no such reply.');
});
