import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ClaudeBeforeChat } from './ClaudeBeforeChat';
import type { OpenRepo } from './RepoScreen';
import RepoHome from '../app/repo/[key]/index';

const mockRun = jest.fn();
jest.mock('./RepoPowerContext', () => ({ useRepoPower: () => ({ of: () => null, run: (...a: unknown[]) => mockRun(...a), dismiss: () => {} }) }));
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => ({ ask: jest.fn(), close: jest.fn(), sheet: null }) }));
jest.mock('expo-router', () => {
  const { useEffect } = jest.requireActual('react');
  return { router: { push: () => {} }, useRouter: () => ({ push: () => {} }), useFocusEffect: (f: () => void) => useEffect(f, [f]) };
});
jest.mock('./ServersContext', () => ({ useServers: () => ({ devices: {}, dismiss: () => {}, remove: () => {} }) }));
jest.mock('./useWatch', () => ({ useWatch: () => {} }));
jest.mock('./useClaudeVoice', () => ({
  useTerminalFlags: () => ({ terminal: true, voice: false }), useClaudeVoice: () => ({ voice: { state: { kind: 'idle' } }, sheet: null, locked: false, unlock: () => {} }),
}));
jest.mock('./useReadAloud', () => ({ useReadAloud: () => ({ state: { phase: 'idle', reply: null }, dispatch: () => {}, play: async () => {} }) }));
jest.mock('./PlayerPanel', () => ({ PlayerPanel: () => null, useStayAwake: () => {} }));
jest.mock('./RepoScreen', () => ({ repoScreen: (_page: unknown, Page: unknown) => Page }));

const LINE = 'This repo still runs the Eyeball from before the update. Restart it for the chat and its buzzes.';
const repo = (over: object | null = {}) => ({
  key: 'r', name: 'shop', role: 'owner', conn: { host: 'h', port: 1, token: 't' },
  computer: over && { id: 'c', name: 'studio', status: 'ok', terminalLock: 'locked' },
  row: over && { slug: 'shop', name: 'shop', state: 'running', outdated: true, ...over },
  status: { key: 'r', status: 'ok', pending: 0, room: 0, items: [], sessions: [] },
}) as unknown as OpenRepo;

let tree: ReactTestRenderer;
afterEach(() => { act(() => tree.unmount()); mockRun.mockClear(); });
const buttons = (label: string) => tree.root.findAll((x) => x.props.accessibilityLabel === label && x.props.onPress && typeof x.type !== 'string' && x.props.accessibilityRole === 'button' && !x.props.title);
const words = () => tree.root.findAll((x) => typeof x.props.children === 'string').map((x) => x.props.children).join(' | ');

describe.each([['the page of the repo', RepoHome as unknown as (p: { repo: OpenRepo }) => React.ReactNode], ['the old replies page', ClaudeBeforeChat]])('%s', (name, Page) => {
  const show = (r: OpenRepo) => act(() => { tree = create(<Page repo={r} />); });
  it('says that the repo runs the Eyeball from before the update, with one Restart', () => {
    show(repo());
    expect(words()).toContain(LINE);
    const seen = new Set(buttons('Restart shop').map((b) => b.props.onPress));
    expect(seen.size).toBe(1);
    act(() => buttons('Restart shop')[0].props.onPress());
    expect(mockRun.mock.calls[0].slice(1, 3)).toEqual([expect.objectContaining({ slug: 'shop' }), 'restart']);
  });
  it('says so too where it can not be restarted from here, and why', () => {
    show(repo({ state: 'running_elsewhere' }));
    expect(words()).toContain(LINE);
    expect(words()).toContain('outside the repo manager');
  });
  it('says nothing of a current repo or a single one', () => {
    show(repo({ outdated: false }));
    expect(words()).not.toContain('before the update');
    expect(buttons('Restart shop').length > 0).toBe(name === 'the page of the repo');
    act(() => tree.unmount());
    show(repo(null));
    expect(words()).not.toContain('before the update');
  });
});
