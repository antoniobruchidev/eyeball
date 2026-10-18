import * as SecureStore from 'expo-secure-store';
import { prefKey } from './servers';

async function loadList(serverId: string, suffix: string): Promise<string[]> {
  try {
    const raw = await SecureStore.getItemAsync(`${prefKey(serverId)}.${suffix}`);
    const value = raw === null ? null : JSON.parse(raw);
    return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : [];
  } catch {
    return [];
  }
}

async function saveList(serverId: string, suffix: string, keys: Iterable<string>): Promise<void> {
  try {
    await SecureStore.setItemAsync(`${prefKey(serverId)}.${suffix}`, JSON.stringify([...keys]));
  } catch {
    // Not remembered; the choice still holds for this session.
  }
}

/** The who-group keys the human folded, remembered per server. */
export const loadCollapsed = async (serverId: string) => new Set(await loadList(serverId, 'collapsed'));
export const saveCollapsed = (serverId: string, keys: Set<string>) => saveList(serverId, 'collapsed', keys);

/** The route chips switched on, remembered per server. */
export const loadRoutes = async (serverId: string) => new Set(await loadList(serverId, 'routes'));
export const saveRoutes = (serverId: string, keys: Set<string>) => saveList(serverId, 'routes', keys);
