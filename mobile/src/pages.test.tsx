import { Linking, Switch, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, type Device } from './api';
import { DeviceAsk } from './DeviceAsk';
import { checkField, forgetDrafts, readDraft } from './drafts';
import CheckScreen from '../app/repo/[key]/check/[id]';
import RoomScreen from '../app/repo/[key]/room';

const mockNav = { front: true, back: jest.fn() };
const mockState: { servers: Record<string, unknown>; queue: Record<string, unknown> } = { servers: {}, queue: {} };
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return {
    router: { back: () => mockNav.back(), canDismiss: () => true, dismissAll: () => {}, replace: () => {}, push: () => {} }, Stack: { Screen: () => null },
    useLocalSearchParams: () => ({ key: 'a', id: '5' }), useFocusEffect: (f: () => void) => useEffect(f, [f]),
    useNavigation: () => ({ isFocused: () => mockNav.front }),
  };
});
jest.mock('./ServersContext', () => ({ useServers: () => mockState.servers }));
jest.mock('./QueueContext', () => ({ useQueue: () => mockState.queue }));
jest.mock('./RepoStatusContext', () => ({ useRepoStatus: () => ({ statuses: [{ key: 'a', status: 'ok' }] }) }));
jest.mock('./RepoState', () => ({ RepoOff: () => 'off' }));
jest.mock('./Markdown', () => ({ Markdown: () => null }));
jest.mock('./TaskFiles', () => ({ TaskFiles: () => null }));
jest.mock('./useVoiceNote', () => ({ useVoiceNote: () => mockVoice, useNotePlayer: () => ({}) }));
const mockVoice = { state: 'idle', start: jest.fn(), send: jest.fn(), discard: jest.fn() };
const mockVerdict = jest.fn();
const mockSend = jest.fn();
jest.mock('./api', () => ({
  ...jest.requireActual('./api'), setVerdict: (...a: unknown[]) => mockVerdict(...a), sendRoomMessage: (...a: unknown[]) => mockSend(...a),
  getRoom: async () => ({ messages: [], unread: 0, cleared_through: 0 }), markRoomRead: async () => {},
}));

const conn = { host: 'h', port: 1, token: 't', secure: true };
const queue = (c: object, ids: number[]) => {
  mockState.queue = { conn: c, appUrl: '', refresh: jest.fn(), markRejected: jest.fn(), list: { counts: {}, tasks: ids.map((id) => ({ id, title: 'x', what_to_check: '1. y', path: '/p', priority: 'normal', status: 'pending' })) } };
};
const repo = (off = false) => {
  const server = { id: 'a', key: 'a', project: 'my-app', computer: 'm', slug: 's', conn, ...(off ? { off } : {}) };
  mockState.servers = { ready: true, servers: [server], computers: [], selected: server, roles: { a: 'owner' }, noRole: {}, select: jest.fn(), refresh: jest.fn(), setRoom: jest.fn() };
};
let tree: ReactTestRenderer;
let Page: () => React.ReactNode;
const show = async (P: () => React.ReactNode) => { Page = P; await act(async () => { tree = create(<P />); }); };
const redraw = () => act(async () => { tree.update(<Page />); });
const field = () => tree.root.findByType(TextInput).props;
const type = (text: string) => act(() => field().onChangeText(text));
const press = (words: string) => act(async () => { tree.root.findAll((n) => n.props.onPress && n.findAll((c) => c.props.children === words).length > 0).at(-1)!.props.onPress(); });
async function blink() { repo(true); await redraw(); expect(tree.root.findAllByType(TextInput)).toEqual([]); repo(); await redraw(); }

beforeEach(() => { jest.clearAllMocks(); mockNav.front = true; mockVerdict.mockResolvedValue({}); mockSend.mockResolvedValue({}); repo(); queue(conn, [5]); });
afterEach(() => { act(() => tree.unmount()); forgetDrafts('a'); });

it('a half-written note is there again after the repo stopped for a moment, and goes with the verdict', async () => {
  await show(CheckScreen);
  type('half a note');
  await blink();
  expect(field().value).toBe('half a note');
  await press('Fail');
  expect(mockVerdict.mock.calls[0].slice(1)).toEqual([5, 'fail', 'half a note']);
  expect(readDraft('a', checkField({ id: 5 }), '')).toBe('');
  expect(mockNav.back).toHaveBeenCalledTimes(1);
});

it('a verdict that did not arrive keeps the note', async () => {
  mockVerdict.mockRejectedValue(new ApiError('unreachable', 'no'));
  await show(CheckScreen);
  type('half a note');
  await press('Fail');
  expect(field().value).toBe('half a note');
  expect(mockNav.back).not.toHaveBeenCalled();
});

it('a verdict goes back only from its own check, not from what was opened meanwhile', async () => {
  await show(CheckScreen);
  mockNav.front = false;
  await press('Pass');
  expect(mockVerdict).toHaveBeenCalled();
  expect(mockNav.back).not.toHaveBeenCalled();
});

it('the list of another repo leaves the note alone, and a new round starts without it', async () => {
  await show(CheckScreen);
  type('half a note');
  queue({ ...conn, host: 'other' }, []);
  await redraw();
  queue(conn, [5]);
  await redraw();
  expect(field().value).toBe('half a note');
  (mockState.queue.list as { tasks: object[] }).tasks[0] = { ...(mockState.queue.list as { tasks: object[] }).tasks[0], note: 'reopened: fixed' };
  await redraw();
  expect(field().value).toBe('');
});

it('a verdict on its way is not given twice from the page as it comes back', async () => {
  let ok!: (v: unknown) => void;
  mockVerdict.mockReturnValue(new Promise((r) => { ok = r; }));
  await show(CheckScreen);
  type('half a note');
  await press('Fail');
  await blink();
  await press('Fail');
  await press('Fail');
  expect(mockVerdict).toHaveBeenCalledTimes(1);
  await act(async () => ok({}));
  expect(mockNav.back).toHaveBeenCalledTimes(1);
});

it('a message on its way is not sent twice from the Room opened again, which shows why it failed', async () => {
  let no!: (e: Error) => void;
  mockSend.mockReturnValue(new Promise((_r, j) => { no = j; }));
  await show(RoomScreen);
  type('hello');
  await press('Send');
  await act(async () => tree.unmount());
  await show(RoomScreen);
  expect(field().value).toBe('hello');
  await press('Send');
  expect(mockSend).toHaveBeenCalledTimes(1);
  await act(async () => no(new ApiError('server', 'the disk is full')));
  expect(JSON.stringify(tree.toJSON())).toContain('the disk is full');
  mockSend.mockResolvedValue({});
  await press('Send');
  expect(mockSend).toHaveBeenCalledTimes(2);
  expect(field().value).toBe('');
});

it('a message for the room stays as it was, secret too, until it is sent', async () => {
  await show(RoomScreen);
  type('the key is 7');
  act(() => tree.root.findByType(Switch).props.onValueChange(true));
  await blink();
  expect(field().value).toBe('the key is 7');
  expect(tree.root.findByType(Switch).props.value).toBe(true);
  await press('Send');
  expect(mockSend.mock.calls[0].slice(1)).toEqual(['the key is 7', true]);
  expect(field().value).toBe('');
  expect(tree.root.findByType(Switch).props.value).toBe(false);
});

it('says so when the browser can not be opened', async () => {
  jest.spyOn(Linking, 'openURL').mockRejectedValue(new Error('no'));
  await show(() => <DeviceAsk device={{ id: '1', name: 'Pixel 8', kind: 'owner', state: 'pending', created_at: '' } as Device} repo={conn} manager={conn} />);
  await press('Open in the browser');
  expect(JSON.stringify(tree.toJSON())).toContain('The browser could not be opened');
});

it('a recording that waits has its own Send and Discard', async () => {
  mockVoice.state = 'review';
  await show(RoomScreen);
  act(() => tree.root.findByType(Switch).props.onValueChange(true));
  const button = (label: string) => tree.root.findAll((n) => n.props.accessibilityLabel === label && n.props.onPress)[0];
  act(() => button('Send your recording').props.onPress());
  expect(mockVoice.send).toHaveBeenCalledWith(true);
  act(() => button('Discard your recording').props.onPress());
  expect(mockVoice.discard).toHaveBeenCalledTimes(1);
  mockVoice.state = 'idle';
});
