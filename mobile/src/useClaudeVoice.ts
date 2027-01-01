import { useFocusEffect } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { hearClip, sendMessage } from './agentChatApi';
import { isChatId, notSent } from './agentChats';
import { getConfig, isApiError, sendVoiceClip, terminalFlagsOf, VoiceUploadError, type TerminalFlags } from './api';
import { readyText } from './chat';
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

/** A clip for a chat: heard on the computer, and its words sent as a message, never as an answer. */
async function sayToChat(conn: OpenRepo['conn'], id: string, clip: Blob, token: string | undefined) {
  const text = await hearClip(conn, id, clip, token).catch((e) => {
    if (isApiError(e, 'locked')) throw e;
    throw new Error(isApiError(e, 'unreachable') ? 'Not sent: the computer does not answer.' : notSent(e));
  });
  if (text.trim() === '') return { text, injected: false };
  await sendMessage(conn, id, text, token).catch((e) => {
    if (isApiError(e, 'locked')) throw e;
    // With the words, so that they are not lost with the take.
    throw new VoiceUploadError(notSent(e), text, null);
  });
  return { text, injected: true };
}

/** Spoken messages to the Claude sessions and the chats of a repo, with the terminal's unlock. Render `sheet`. */
export function useClaudeVoice({ conn, computer }: OpenRepo) {
  const lock = useTerminalLock();
  const { ask, sheet } = useUnlockPrompt();
  const now = useRef({ conn, lock });
  now.current = { conn, lock };
  const voice = useVoiceMessage(useCallback(async (target: VoiceTarget, clip: Blob) => {
    const { conn: c, lock: { state } } = now.current;
    const token = state.tokenFor(c);
    try {
      if (isChatId(target.session)) return await sayToChat(c, target.session, clip, token);
      return await sendVoiceClip(c, target.session, clip, token);
    } catch (e) {
      // The computer ended the unlock: forget it, so that the card asks again. A chat's says which refusal it is, and
      // forgets only the one that was refused.
      if (isApiError(e, 'locked') && !isChatId(target.session)) state.forget(c);
      else if (isApiError(e, 'locked') && e.lockReason === 'locked') state.forget(c, token);
      throw e;
    }
  }, []), useCallback(() => {
    // The take stays in review. It was meant for that moment, so it is not sent by the unlock.
    void ask(now.current.conn);
  }, [ask]), readyText(computer?.name ?? null));
  return { voice, sheet, locked: lock.needsUnlock(conn), unlock: () => ask(conn), ask };
}
