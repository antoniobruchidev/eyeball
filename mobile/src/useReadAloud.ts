import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef, type Dispatch } from 'react';
import { AppState } from 'react-native';
import { getInboxItem, type InboxItem, type Reply } from './api';
import { isRecording } from './micState';
import type { OpenRepo } from './RepoScreen';
import type { PlayerEvent, PlayerState } from './replyPlayer';
import { useServers } from './ServersContext';
import { useReplyPlayer } from './useReplyPlayer';

/** Reads a repo's replies aloud, one at a time and only after a tap. One heard to its end leaves the list. */
export function useReadAloud(repo: OpenRepo): { state: PlayerState; dispatch: Dispatch<PlayerEvent>; play: (item: InboxItem) => Promise<void>; read: (reply: Reply) => void; readFrom: (load: () => Promise<Reply>) => Promise<void> } {
  const { dismiss } = useServers();
  const { key, conn, status } = repo;
  const items = useRef(status.items);
  items.current = status.items;
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  // Tapping is the only way anything plays here, so the speaker pref does not apply.
  const { state, dispatch } = useReplyPlayer(true, useCallback((id: string) => {
    if (items.current.some((i) => i.id === id)) dismiss(key, id);
  }, [dismiss, key]));
  // Another screen on top ends it here: speech is for this screen only.
  const front = useRef(false);
  useFocusEffect(useCallback(() => {
    front.current = true;
    return () => { front.current = false; dispatch({ type: 'close' }); };
  }, [dispatch]));

  const read = useCallback((reply: Reply) => {
    // Decided when the reply lands: the mic may have opened or the app gone to the background since the tap.
    const autoplay = !isRecording() && AppState.currentState === 'active';
    // A tap plays now: whatever was playing gives way.
    dispatch({ type: 'close' });
    dispatch({ type: 'arrived', reply, autoplay });
  }, [dispatch]);

  /** Reads what `load` brings, if this screen is still the one in front when it comes. */
  const readFrom = useCallback(async (load: () => Promise<Reply>) => {
    if (AppState.currentState !== 'active') return;
    const reply = await load();
    if (!alive.current || !front.current) return;
    read(reply);
  }, [read]);

  const play = useCallback((item: InboxItem) => readFrom(async () => {
    const detail = await getInboxItem(conn, item.id);
    return { id: detail.id, created_at: detail.created_at, markdown: detail.markdown ?? '', segments: detail.segments ?? [] };
  }), [conn, readFrom]);

  return { state, dispatch, play, read, readFrom };
}
