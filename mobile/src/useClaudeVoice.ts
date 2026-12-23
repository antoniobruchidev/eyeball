import { useFocusEffect } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { getConfig, isApiError, sendVoiceClip, terminalFlagsOf, type TerminalFlags } from './api';
import { startPolling } from './polling';
import type { OpenRepo } from './RepoScreen';
import { useTerminalLock } from './TerminalLockContext';
import { useUnlockPrompt } from './UnlockSheet';
import { useVoiceMessage } from './useVoiceMessage';
import type { VoiceTarget } from './voiceState';

const RETRY_MS = 10_000;

/** Whether a repo has the terminal and voice on: read each time the page comes to the front, and again until it answers. */
export function useTerminalFlags({ conn }: OpenRepo): TerminalFlags | null {
  const [flags, setFlags] = useState<TerminalFlags | null>(null);
  useFocusEffect(useCallback(() => {
    let done = false;
    const stop = startPolling(() => {
      if (!done) getConfig(conn).then((c) => { if (!done) { done = true; setFlags(terminalFlagsOf(c)); } }, () => {});
    }, RETRY_MS, AppState);
    return () => { done = true; stop(); };
  }, [conn]));
  return flags;
}

/** Spoken messages to the Claude sessions of a repo, with the terminal's unlock. Render `sheet`. */
export function useClaudeVoice({ conn }: OpenRepo) {
  const lock = useTerminalLock();
  const { ask, sheet } = useUnlockPrompt();
  const now = useRef({ conn, lock });
  now.current = { conn, lock };
  const voiceRef = useRef<ReturnType<typeof useVoiceMessage> | null>(null);
  const voice = useVoiceMessage(useCallback(async (target: VoiceTarget, clip: Blob) => {
    const { conn: c, lock: { state } } = now.current;
    try {
      return await sendVoiceClip(c, target.session, clip, state.tokenFor(c));
    } catch (e) {
      // The computer ended the unlock: forget it, so that the card asks again.
      if (isApiError(e, 'locked')) state.forget(c);
      throw e;
    }
  }, []), useCallback(() => {
    // The take stays in review; once unlocked it is sent again, once.
    void ask(now.current.conn).then((unlocked) => { if (unlocked) voiceRef.current?.send(); });
  }, [ask]));
  voiceRef.current = voice;
  return { voice, sheet, locked: lock.needsUnlock(conn), unlock: () => ask(conn) };
}
