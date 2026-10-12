import * as SecureStore from 'expo-secure-store';
import { pickKey, type Tier } from './roles';
import type { Connection } from './types';

export async function loadPick(conn: Connection): Promise<string | null> {
  try {
    const raw = await SecureStore.getItemAsync(pickKey(conn));
    const value = raw === null ? null : JSON.parse(raw);
    return typeof value === 'string' ? value : null;
  } catch {
    return null;
  }
}

export async function savePick(conn: Connection, pick: string | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(pickKey(conn), JSON.stringify(pick));
  } catch {
    // Not remembered; the picker still works for this session.
  }
}

export async function loadTier(conn: Connection): Promise<Tier | null> {
  try {
    const raw = await SecureStore.getItemAsync(`${pickKey(conn)}.tier`);
    const value = raw === null ? null : JSON.parse(raw);
    return value === 'free' || value === 'paid' ? value : null;
  } catch {
    return null;
  }
}

export async function saveTier(conn: Connection, tier: Tier | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(`${pickKey(conn)}.tier`, JSON.stringify(tier));
  } catch {
    // Not remembered; the filter still works for this session.
  }
}
