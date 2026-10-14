import * as SecureStore from 'expo-secure-store';
import { pickKey } from './roles';
import type { Connection } from './types';

const key = (conn: Connection) => `${pickKey(conn)}.speaker`;

/** Whether replies play by themselves; on unless the owner turned it off. */
export async function loadSpeaker(conn: Connection): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(key(conn))) !== 'off';
  } catch {
    return true;
  }
}

export async function saveSpeaker(conn: Connection, on: boolean): Promise<void> {
  try {
    await SecureStore.setItemAsync(key(conn), on ? 'on' : 'off');
  } catch {
    // Not remembered; the toggle still works for this visit.
  }
}
