import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { describeError, getChat } from './api';
import { mergeChat, type Chat } from './chat';
import { startPolling } from './polling';
import type { OpenRepo } from './RepoScreen';
import { useTerminalLock } from './TerminalLockContext';

const POLL_MS = 1000;
const AFTER_FAILURE_MS = 5000;

interface Got { session: string; chat: Chat | null; end: 'gone' | 'old' | null; error: string | null }
const NOTHING = { chat: null, end: null, error: null };

/** The chat with Claude in one terminal, read every second while its page is in front. `end`: there is no more to
 * read, as the terminal has gone or its Eyeball has no chat. `again` reads at once, after something was done. */
export function useChat({ conn }: Pick<OpenRepo, 'conn'>, session: string): Omit<Got, 'session'> & { again(): void } {
  const { state: lock } = useTerminalLock();
  const [got, setGot] = useState<Got>({ session, ...NOTHING });
  const mine = got.session === session ? got : { session, ...NOTHING };
  const latest = useRef({ conn, chat: mine.chat, end: mine.end });
  latest.current = { conn, chat: mine.chat, end: mine.end };
  const run = useRef({ n: 0, busy: '', notBefore: 0, queued: false });

  const tick = useCallback(() => {
    const r = run.current;
    if (r.busy === session || latest.current.end !== null || Date.now() < r.notBefore) return;
    const { conn: c, chat } = latest.current;
    const token = lock.tokenFor(c);
    const read = { n: (r.n += 1), at: Date.now(), after: chat?.after ?? 0 };
    r.busy = session;
    r.queued = false;
    const put = (change: (prev: Got) => Partial<Got>) => setGot((prev) => {
      const own = prev.session === session ? prev : { session, ...NOTHING };
      return { ...own, ...change(own) };
    });
    getChat(c, session, read.after, token).then((page) => {
      if (r.busy !== session) return;
      r.notBefore = 0;
      if (page === 'old' || page === 'gone') { put(() => ({ end: page, error: null })); return; }
      // It shows the input to an unlock that holds, so this one ended.
      if (token !== undefined && page.questions.some((q) => q.input === null)) lock.forget(c, token);
      put((prev) => ({ chat: mergeChat(prev.chat, page, read), error: null }));
    }, (e) => {
      if (r.busy !== session) return;
      r.notBefore = Date.now() + AFTER_FAILURE_MS;
      put(() => ({ error: describeError(e) }));
    }).finally(() => {
      if (r.busy !== session) return;
      r.busy = '';
      if (r.queued) tick();
    });
  }, [session, lock]);

  const again = useCallback(() => {
    run.current.notBefore = 0;
    run.current.queued = true;
    if (AppState.currentState === 'active') tick();
  }, [tick]);

  useFocusEffect(useCallback(() => {
    run.current.busy = '';
    run.current.notBefore = 0;
    return startPolling(tick, POLL_MS, AppState);
  }, [tick]));

  const token = lock.tokenFor(conn);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (token !== undefined) again();
  }, [token, again]);

  return { chat: mine.chat, end: mine.end, error: mine.error, again };
}
