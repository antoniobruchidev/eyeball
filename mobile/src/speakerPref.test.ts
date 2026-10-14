import * as SecureStore from 'expo-secure-store';
import { loadSpeaker, saveSpeaker } from './speakerPref';

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    getItemAsync: jest.fn(async (k: string) => store[k] ?? null),
    setItemAsync: jest.fn(async (k: string, v: string) => { store[k] = v; }),
  };
});

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };

describe('speaker preference', () => {
  it('defaults to on and remembers off', async () => {
    expect(await loadSpeaker(conn)).toBe(true);
    await saveSpeaker(conn, false);
    expect(await loadSpeaker(conn)).toBe(false);
  });
  it('treats unreadable storage as on', async () => {
    (SecureStore.getItemAsync as jest.Mock).mockRejectedValueOnce(new Error('locked'));
    expect(await loadSpeaker({ ...conn, port: 1 })).toBe(true);
  });
});
