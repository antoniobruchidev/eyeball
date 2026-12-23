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

const send = jest.fn(async (..._a: unknown[]) => {});
let app = (_: string) => {};
let voice: ReturnType<typeof useVoiceNote>;
function Probe() { voice = useVoiceNote(send); return null; }
let tree: ReactTestRenderer;
const pass = (ms: number) => act(async () => { await jest.advanceTimersByTimeAsync(ms); });
const go = jest.fn();

beforeEach(async () => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  jest.spyOn(AppState, 'addEventListener').mockImplementation((_t, f) => { app = f as never; return { remove: () => {} } as never; });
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

const ask = async (answer: boolean) => {
  await pass(119_000);
  await act(async () => leaveThen(go, 'page'));
  await pass(500_000);
  expect(send).not.toHaveBeenCalled();
  await act(async () => mockSettle(answer));
};

it('once asked about it is never sent by itself, and a yes throws it away however late', async () => {
  await ask(true);
  expect(go).toHaveBeenCalledTimes(1);
  expect(voice.state).toBe('idle');
  await pass(500_000);
  expect(send).not.toHaveBeenCalled();
});

it('after a no it waits, with the microphone off, until the person sends it', async () => {
  await ask(false);
  expect(go).not.toHaveBeenCalled();
  expect(voice.state).toBe('review');
  expect(mockRecorder.stop).toHaveBeenCalledTimes(1);
  await act(async () => app('background'));
  await act(async () => app('active'));
  await pass(500_000);
  expect(voice.state).toBe('review');
  expect(send).not.toHaveBeenCalled();
  await act(async () => voice.send(true));
  expect(send.mock.calls).toEqual([[expect.anything(), expect.any(Number), true]]);
  expect(Math.round((send.mock.calls[0] as unknown as number[])[1] / 1000)).toBe(119);
  expect(voice.state).toBe('idle');
});

it('one that could not be sent waits too, and can be thrown away', async () => {
  await ask(false);
  send.mockRejectedValueOnce(new Error('no answer'));
  await act(async () => voice.send(false));
  expect([voice.state, voice.error]).toEqual(['review', 'no answer']);
  act(() => voice.discard());
  expect(voice.state).toBe('idle');
});
