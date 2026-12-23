import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError } from './api';
import { ComputerScan } from './ComputerScan';
import type { Computer, RepoList } from './computers';
import * as managerApi from './managerApi';

const mockServers = { ready: true, computers: [] as Computer[], servers: [], addComputer: jest.fn(async () => {}), addWaitingComputer: jest.fn(async () => {}) };
const mockAsk = jest.fn(async () => true);
jest.mock('./ServersContext', () => ({ useServers: () => mockServers }));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => ({ needsUnlock: () => true }) }));
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ask: mockAsk, sheet: null }) }));
jest.mock('./managerApi', () => ({ openComputer: jest.fn() }));
jest.mock('expo-router', () => ({ router: { canGoBack: () => true, back: jest.fn(), replace: jest.fn() } }));

const openComputer = managerApi.openComputer as jest.Mock;
const HOST = 'my-box.example.ts.net';
const M = 'abcdef0123456789';
const saved = { host: HOST, port: 7307, token: 'owner', secure: true, device: 'dev' };
const known: Computer = { id: M, name: 'my-box', conn: saved, repos: [], seenAt: 1, old: [], buzzes: [] };
const list = (id = M): RepoList => ({ machine: { id, name: 'claimed', terminal_lock: 'required' }, repos: [] });
const params = (host = HOST, secure = true) => ({
  host, manager: Buffer.from(JSON.stringify({ port: 7307, secure, token: 'owner', pair: 'code' })).toString('base64url'),
});

let tree: ReactTestRenderer;
async function show(p: { host?: string; manager?: string }) {
  await act(async () => { tree = create(<ComputerScan params={p} />); });
  return JSON.stringify(tree.toJSON());
}
const press = (label: string) => act(async () => {
  tree.root.find((n) => typeof n.props.onPress === 'function' && n.findAll((c) => c.props.children === label).length > 0).props.onPress();
});

beforeEach(() => {
  jest.clearAllMocks();
  Object.assign(mockServers, { ready: true, computers: [] });
  openComputer.mockResolvedValue({ conn: saved, list: list() });
});
afterEach(() => act(async () => tree.unmount()));

it('asks, adds, and then asks for the terminal password once', async () => {
  const text = await show(params());
  expect(text).toContain('Add claimed?');
  expect(text).toContain(`${HOST}:7307`);
  expect(text).toContain('No repos yet');
  expect(mockServers.addComputer).not.toHaveBeenCalled();
  await press('Add');
  expect(mockServers.addComputer).toHaveBeenCalledWith(saved, list(), { kind: 'new', replaces: null });
  expect(mockAsk).toHaveBeenCalledWith(saved);
});
it('shows a known computer its device, and names the old and the new address of one that moved', async () => {
  mockServers.computers = [known];
  await show(params());
  expect(openComputer.mock.calls[0][0].device).toBe('dev');
  await act(async () => tree.unmount());
  openComputer.mockResolvedValue({ conn: { ...saved, host: 'evil.example', device: 'x' }, list: list() });
  expect(await show(params('evil.example'))).toContain(`my-box, so far at ${HOST}, will be reached at evil.example.`);
  expect(openComputer.mock.calls[1][0]).not.toHaveProperty('device');
});
it('says that a new identity at a known address replaces the old one', async () => {
  mockServers.computers = [known];
  openComputer.mockResolvedValue({ conn: saved, list: list('fresh') });
  expect(await show(params())).toContain('my-box at this address has a new identity');
  await press('Add');
  expect(mockServers.addComputer).toHaveBeenCalledWith(saved, list('fresh'), { kind: 'new', replaces: M });
});
it('sends nothing over http to a computer known by https', async () => {
  mockServers.computers = [known];
  expect(await show(params(HOST, false))).toContain('reached over https so far');
  expect(openComputer).not.toHaveBeenCalled();
});
it('waits until the phone knows its computers', async () => {
  mockServers.ready = false;
  await show(params());
  expect(openComputer).not.toHaveBeenCalled();
});
it('a phone not let in yet can be added to wait', async () => {
  const e = new ApiError('pending', 'Waiting for approval');
  e.conn = saved;
  openComputer.mockRejectedValue(e);
  expect(await show(params())).toContain('has not let this phone in yet');
  await press('Add and wait');
  expect(mockServers.addWaitingComputer).toHaveBeenCalledWith(saved);
});
it('says plainly what is wrong with a code', async () => {
  expect(await show({ host: HOST, manager: 'broken' })).toContain('This code is not complete');
  await act(async () => tree.unmount());
  openComputer.mockRejectedValue(new ApiError('unauthorized', 'Token rejected'));
  expect(await show(params())).toContain('This code is no longer valid');
});
