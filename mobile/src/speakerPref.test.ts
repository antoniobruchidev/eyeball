import * as SecureStore from 'expo-secure-store';
import { loadSpeaker, saveSpeaker } from './speakerPref';
import { prefKey } from './servers';

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    __store: store,
    getItemAsync: jest.fn(async (k: string) => store[k] ?? null),
    setItemAsync: jest.fn(async (k: string, v: string) => { store[k] = v; }),
    deleteItemAsync: jest.fn(async (k: string) => { delete store[k]; }),
  };
});

const store = (SecureStore as unknown as { __store: Record<string, string> }).__store;
const ID = 'aaaaaaaaaaaaaaaa';

describe('speaker preference', () => {
  it('defaults to on and remembers off under the server id', async () => {
    expect(await loadSpeaker(ID)).toBe(true);
    await saveSpeaker(ID, false);
    expect(store[`${prefKey(ID)}.speaker`]).toBe('off');
    expect(await loadSpeaker(ID)).toBe(false);
  });
  it('treats unreadable storage as on', async () => {
    (SecureStore.getItemAsync as jest.Mock).mockRejectedValueOnce(new Error('locked'));
    expect(await loadSpeaker('bbbbbbbbbbbbbbbb')).toBe(true);
  });
});
