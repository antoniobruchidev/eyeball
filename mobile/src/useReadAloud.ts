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
export function useReadAloud(repo: OpenRepo): { state: PlayerState; dispatch: Dispatch<PlayerEvent>; play: (item: InboxItem) => Promise<void> } {
  const { dismiss } = useServers();
  const { key, conn } = repo;
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  // Tapping is the only way anything plays here, so the speaker pref does not apply.
  const { state, dispatch } = useReplyPlayer(true, useCallback((id: string) => dismiss(key, id), [dismiss, key]));
  // Another screen on top ends it here: speech is for this screen only.
  const front = useRef(false);
  useFocusEffect(useCallback(() => {
    front.current = true;
    return () => { front.current = false; dispatch({ type: 'close' }); };
  }, [dispatch]));

  const play = useCallback(async (item: InboxItem) => {
    if (AppState.currentState !== 'active') return;
    const detail = await getInboxItem(conn, item.id);
    if (!alive.current || !front.current) return;
    const reply: Reply = { id: detail.id, created_at: detail.created_at, markdown: detail.markdown ?? '', segments: detail.segments ?? [] };
    // Decided when the reply lands: the mic may have opened or the app gone to the background since the tap.
    const autoplay = !isRecording() && AppState.currentState === 'active';
    // A tap plays now: whatever was playing gives way.
    dispatch({ type: 'close' });
    dispatch({ type: 'arrived', reply, autoplay });
  }, [conn, dispatch]);

  return { state, dispatch, play };
}
