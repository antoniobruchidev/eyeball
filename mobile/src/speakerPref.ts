import * as SecureStore from 'expo-secure-store';
import { prefKey } from './servers';

const key = (serverId: string) => `${prefKey(serverId)}.speaker`;

/** Whether replies play by themselves; on unless the owner turned it off. */
export async function loadSpeaker(serverId: string): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(key(serverId))) !== 'off';
  } catch {
    return true;
  }
}

export async function saveSpeaker(serverId: string, on: boolean): Promise<void> {
  try {
    await SecureStore.setItemAsync(key(serverId), on ? 'on' : 'off');
  } catch {
    // Not remembered; the toggle still works for this visit.
  }
}
