import * as SecureStore from 'expo-secure-store';
import { loadPick, loadTier, savePick, saveTier } from './rolePick';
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

describe('role pick per server', () => {
  it('is stored under the server id', async () => {
    expect(await loadPick(ID)).toBeNull();
    await savePick(ID, 'qa');
    expect(store[`${prefKey(ID)}.rolePick`]).toBe('"qa"');
    expect(await loadPick(ID)).toBe('qa');
    expect(await loadPick('bbbbbbbbbbbbbbbb')).toBeNull();
  });
  it('remembers "All" as null', async () => {
    await savePick(ID, null);
    expect(await loadPick(ID)).toBeNull();
  });
});

describe('tier per server', () => {
  it('is stored under the server id and ignores unknown values', async () => {
    await saveTier(ID, 'paid');
    expect(store[`${prefKey(ID)}.tier`]).toBe('"paid"');
    expect(await loadTier(ID)).toBe('paid');
    store[`${prefKey(ID)}.tier`] = '"gold"';
    expect(await loadTier(ID)).toBeNull();
  });
});
