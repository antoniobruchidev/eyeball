import * as SecureStore from 'expo-secure-store';
import type { Tier } from './roles';
import { prefKey } from './servers';

export async function loadPick(serverId: string): Promise<string | null> {
  try {
    const raw = await SecureStore.getItemAsync(`${prefKey(serverId)}.rolePick`);
    const value = raw === null ? null : JSON.parse(raw);
    return typeof value === 'string' ? value : null;
  } catch {
    return null;
  }
}

export async function savePick(serverId: string, pick: string | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(`${prefKey(serverId)}.rolePick`, JSON.stringify(pick));
  } catch {
    // Not remembered; the picker still works for this session.
  }
}

export async function loadTier(serverId: string): Promise<Tier | null> {
  try {
    const raw = await SecureStore.getItemAsync(`${prefKey(serverId)}.tier`);
    const value = raw === null ? null : JSON.parse(raw);
    return value === 'free' || value === 'paid' ? value : null;
  } catch {
    return null;
  }
}

export async function saveTier(serverId: string, tier: Tier | null): Promise<void> {
  try {
    await SecureStore.setItemAsync(`${prefKey(serverId)}.tier`, JSON.stringify(tier));
  } catch {
    // Not remembered; the filter still works for this session.
  }
}
