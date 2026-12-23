import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { VoiceUploadError } from './api';
import type { OpenRepo } from './RepoScreen';
import { useClaudeVoice } from './useClaudeVoice';

const mockSend = jest.fn();
jest.mock('./api', () => ({ ...jest.requireActual('./api'), sendVoiceClip: (...a: unknown[]) => mockSend(...a) }));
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
