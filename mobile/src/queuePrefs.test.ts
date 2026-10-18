import * as SecureStore from 'expo-secure-store';
import { loadCollapsed, loadRoutes, saveCollapsed, saveRoutes } from './queuePrefs';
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

beforeEach(() => {
  for (const k of Object.keys(store)) delete store[k];
});

describe('collapsed groups per server', () => {
  it('is stored under the server id as a JSON list', async () => {
    expect((await loadCollapsed(ID)).size).toBe(0);
    await saveCollapsed(ID, new Set(['who:tier:*|*', 'who:tier:pro|admin']));
    expect(store[`${prefKey(ID)}.collapsed`]).toBe('["who:tier:*|*","who:tier:pro|admin"]');
    expect([...(await loadCollapsed(ID))]).toEqual(['who:tier:*|*', 'who:tier:pro|admin']);
    expect((await loadCollapsed('bbbbbbbbbbbbbbbb')).size).toBe(0);
  });
  it('ignores garbage', async () => {
    store[`${prefKey(ID)}.collapsed`] = '{"a":1}';
    expect((await loadCollapsed(ID)).size).toBe(0);
    store[`${prefKey(ID)}.collapsed`] = 'not json';
    expect((await loadCollapsed(ID)).size).toBe(0);
  });
});

describe('route chips per server', () => {
  it('is stored under the server id', async () => {
    await saveRoutes(ID, new Set(['path:/billing', 'preview']));
    expect(store[`${prefKey(ID)}.routes`]).toBe('["path:/billing","preview"]');
    expect([...(await loadRoutes(ID))]).toEqual(['path:/billing', 'preview']);
    expect((await loadRoutes('bbbbbbbbbbbbbbbb')).size).toBe(0);
  });
});
