import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { ApiError, VoiceUploadError } from './api';
import type { OpenRepo } from './RepoScreen';
import { useClaudeVoice } from './useClaudeVoice';

const mockSend = jest.fn();
jest.mock('./api', () => ({ ...jest.requireActual('./api'), sendVoiceClip: (...a: unknown[]) => mockSend(...a) }));
const mockHear = jest.fn();
const mockMessage = jest.fn();
jest.mock('./agentChatApi', () => ({ ...jest.requireActual('./agentChatApi'), hearClip: (_c: unknown, ...a: unknown[]) => mockHear(...a), sendMessage: (_c: unknown, ...a: unknown[]) => mockMessage(...a) }));
jest.mock('./TerminalLockContext', () => ({ useTerminalLock: () => mockLock }));
jest.mock('./UnlockSheet', () => ({ useUnlockPrompt: () => mockPrompt }));
jest.mock('./unsent', () => ({ useUnsent: () => {} }));
jest.mock('expo-router', () => ({ useFocusEffect: () => {} }));
jest.mock('expo-audio', () => ({
  AudioModule: { requestRecordingPermissionsAsync: async () => ({ granted: true }) }, RecordingPresets: {}, setAudioModeAsync: async () => {},
  useAudioPlayer: () => mockPlayer, useAudioPlayerStatus: () => mockPlayer, useAudioRecorder: () => mockRecorder,
}));
// The same ones at every render, as the real hooks give.
const mockPlayer = { playing: false, pause: () => {} };
const mockRecorder = { prepareToRecordAsync: async () => {}, record: () => {}, stop: async () => {}, uri: 'file:///a.m4a' };

const mockLock = { state: { tokenFor: () => 'U', forget: () => {} }, needsUnlock: () => false };
const mockPrompt = { ask: async () => false, sheet: null };

let tree: ReactTestRenderer;
let voice: ReturnType<typeof useClaudeVoice>['voice'];
function Probe({ repo }: { repo: OpenRepo }) { voice = useClaudeVoice(repo).voice; return null; }
afterEach(() => { act(() => tree.unmount()); jest.restoreAllMocks(); });

it.each([
  [{ name: 'studio' }, 'On the repo manager’s page of studio press Update for the phone chat'],
  [null, 'On the computer, run eyeball init in this repo'],
])('a spoken message to a Claude without the hooks: what to do, and the words back', async (computer, what) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValue({ blob: async () => ({ size: 1 }) } as unknown as Response);
  mockSend.mockRejectedValue(new VoiceUploadError('x', 'run it', 'hooks_old'));
  const repo = { conn: { host: 'h' }, computer } as unknown as OpenRepo;
  await act(async () => { tree = create(<Probe repo={repo} />); });
  await act(async () => voice.record({ server: 'r', session: 's' }));
  await act(async () => { jest.spyOn(Date, 'now').mockReturnValue(Date.now() + 5000); voice.stop(); });
  await act(async () => voice.send());
  expect(voice.state).toMatchObject({ kind: 'review' });
  const { error } = voice.state as { error: string };
  expect(error).toContain('Not sent: this Claude was started before the repo was made ready for the phone chat.');
  expect(error).toContain(what);
  expect(error).toContain('you said: run it');
});

describe('a chat', () => {
  const repo = { conn: { host: 'h' }, computer: null } as unknown as OpenRepo;
  /** Records, and sends the take. */
  const say = async () => {
    jest.spyOn(globalThis, 'fetch').mockResolvedValue({ blob: async () => ({ size: 1 }) } as unknown as Response);
    await act(async () => { tree = create(<Probe repo={repo} />); });
    await act(async () => voice.record({ server: 'r', session: 'c_1' }));
    await act(async () => { jest.spyOn(Date, 'now').mockReturnValue(Date.now() + 5000); voice.stop(); });
    await act(async () => voice.send());
  };
  beforeEach(() => { jest.clearAllMocks(); mockHear.mockResolvedValue('fix it'); mockMessage.mockResolvedValue('m1'); });

  it('the words are heard and go as a message, and nowhere near a terminal or an answer', async () => {
    await say();
    expect(mockHear.mock.calls).toEqual([['c_1', { size: 1 }, 'U']]);
    expect(mockMessage.mock.calls).toEqual([['c_1', 'fix it', 'U']]);
    expect(mockSend).not.toHaveBeenCalled();
    expect(voice.state).toMatchObject({ kind: 'done', message: 'sent: fix it' });
  });
  it('nothing heard: nothing is sent', async () => {
    mockHear.mockResolvedValue('');
    await say();
    expect(mockMessage).not.toHaveBeenCalled();
    expect(voice.state).toMatchObject({ kind: 'done', message: 'nothing heard' });
  });
  it.each<[string, () => ApiError, string]>([
    ['the send was not answered', () => new ApiError('unreachable', 'x'), 'It is not known whether your message arrived. Look at the chat before you send it again. — you said: fix it'],
    ['the send was refused', () => new ApiError('server', 'This chat has ended.'), 'Not sent: This chat has ended. — you said: fix it'],
  ])('%s: the take stays, with the words', async (_what, error, says) => {
    mockMessage.mockRejectedValue(error());
    await say();
    expect(voice.state).toMatchObject({ kind: 'review', error: says });
    expect(mockMessage).toHaveBeenCalledTimes(1);
  });
  it('a computer that does not hear has had nothing sent to it', async () => {
    mockHear.mockRejectedValue(new ApiError('unreachable', 'x'));
    await say();
    expect(voice.state).toMatchObject({ kind: 'review', error: 'Not sent: the computer does not answer.' });
    expect(mockMessage).not.toHaveBeenCalled();
  });
  it('a lock that ended is forgotten, and asked about', async () => {
    mockHear.mockRejectedValue(new ApiError('locked', 'x', 'locked'));
    const forget = jest.spyOn(mockLock.state, 'forget');
    const ask = jest.spyOn(mockPrompt, 'ask');
    await say();
    expect(forget).toHaveBeenCalledWith(repo.conn, 'U');
    expect(ask).toHaveBeenCalled();
  });
});
