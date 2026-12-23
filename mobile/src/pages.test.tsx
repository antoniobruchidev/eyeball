import { Linking, Switch, TextInput } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, type Device } from './api';
import { DeviceAsk } from './DeviceAsk';
import { forgetDrafts, readDraft } from './drafts';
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
jest.mock('./useVoiceNote', () => ({ useVoiceNote: () => ({ state: 'idle', start: jest.fn() }), useNotePlayer: () => ({}) }));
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
  expect(readDraft('a', 'check 5', '')).toBe('');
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

it('a verdict given elsewhere takes the note away, the list of another repo does not', async () => {
  await show(CheckScreen);
  type('half a note');
  queue({ ...conn, host: 'other' }, []);
  await redraw();
  expect(readDraft('a', 'check 5', '')).toBe('half a note');
  queue(conn, []);
  await redraw();
  expect(readDraft('a', 'check 5', '')).toBe('');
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
