import { AppState } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { leaveThen } from './unsent';
import { useVoiceNote } from './useVoiceNote';

const mockRecorder = { stop: jest.fn(async () => {}), pause: jest.fn(), uri: 'file://note' };
jest.mock('expo-audio', () => ({
  RecordingPresets: {}, AudioModule: {}, setAudioModeAsync: async () => {}, useAudioRecorder: () => mockRecorder, useAudioPlayer: () => ({}), useAudioPlayerStatus: () => ({}),
}));
jest.mock('expo-keep-awake', () => ({}));
jest.mock('./startRecording', () => ({ startRecording: async () => 'recording' }));
jest.mock('expo-router', () => ({ useNavigation: () => ({ dispatch: jest.fn() }) }));
jest.mock('expo-router/react-navigation', () => ({ usePreventRemove: () => {} }));
let mockSettle: (yes: boolean) => void = () => {};
jest.mock('./askPerson', () => ({ askPerson: () => new Promise((r) => { mockSettle = r; }) }));

const send = jest.fn(async () => {});
let voice: ReturnType<typeof useVoiceNote>;
function Probe() { voice = useVoiceNote(send); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const go = jest.fn();

beforeEach(async () => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  jest.spyOn(AppState, 'addEventListener').mockReturnValue({ remove: () => {} } as never);
  (globalThis as { fetch: unknown }).fetch = async () => ({ blob: async () => ({}) });
  await act(async () => { tree = create(<Probe />); });
  await act(async () => voice.start(false));
  expect(voice.state).toBe('recording');
});
afterEach(async () => { await act(async () => tree.unmount()); jest.useRealTimers(); });

it('sends itself at the limit', async () => {
  await pass(121_000);
  expect(send).toHaveBeenCalledTimes(1);
});

it('sends nothing while the person is asked whether to throw it away, nor after a yes', async () => {
  await pass(119_000);
  act(() => leaveThen(go));
  await pass(10_000);
  expect(send).not.toHaveBeenCalled();
  // No longer than what may be sent.
  expect(mockRecorder.pause).toHaveBeenCalledTimes(1);
  await act(async () => mockSettle(true));
  expect(go).toHaveBeenCalledTimes(1);
  expect(voice.state).toBe('idle');
  await pass(10_000);
  expect(send).not.toHaveBeenCalled();
});

it('goes on after a no: at the limit it is sent', async () => {
  await pass(119_000);
  act(() => leaveThen(go));
  await pass(10_000);
  await act(async () => mockSettle(false));
  await pass(500);
  expect(go).not.toHaveBeenCalled();
  expect(send).toHaveBeenCalledTimes(1);
  expect((send.mock.calls[0] as unknown[])[1]).toBe(120_000);
});
