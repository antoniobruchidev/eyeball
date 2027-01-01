import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { chatSocketUrl, chatTicket, earlierItems } from './agentChatApi';
import { isApiError, terminalSocketHeaders } from './api';
import { ChatLink, type ChatPhase } from './chatSocket';
import { addEarlier, EMPTY_VIEW, oldest, reduce, type ChatViewState } from './chatView';
import type { OpenRepo } from './RepoScreen';
import type { WebSocketCtor } from './shellSocket';
import { useTerminalLock } from './TerminalLockContext';

interface Got { key: string; view: ChatViewState; phase: ChatPhase }

/** One chat, followed live while the app is in front. With the unlock what it showed goes. `again` connects at once. */
export function useAgentChat({ conn }: Pick<OpenRepo, 'conn'>, id: string): {
  view: ChatViewState;
  phase: ChatPhase;
  loadEarlier(): Promise<void>;
  again(): void;
} {
  const { state: lock } = useTerminalLock();
  const key = `${conn.host}:${conn.port} ${conn.token} ${id}`;
  const empty: Got = { key, view: EMPTY_VIEW, phase: 'connecting' };
  const [got, setGot] = useState(empty);
  const mine = got.key === key ? got : empty;
  const latest = useRef({ conn, view: mine.view });
  latest.current = { conn, view: mine.view };
  const link = useRef<ChatLink | null>(null);
  /** Bumped when the view is left or emptied: what was asked for before that is not added. */
  const era = useRef(0);

  const put = useCallback((change: (prev: Got) => Partial<Got>) => setGot((prev) => {
    const own: Got = prev.key === key ? prev : { key, view: EMPTY_VIEW, phase: 'connecting' };
    return { ...own, ...change(own) };
  }), [key]);

  useEffect(() => {
    // The unlock that the latest ticket was asked for with: a refusal forgets that one only, never a fresher one.
    let used: string | undefined;
    const l = new ChatLink({
      ticket: () => {
        const c = latest.current.conn;
        used = lock.tokenFor(c);
        return chatTicket(c, id, used);
      },
      socket: (ticket, events) => {
        const c = latest.current.conn;
        const ws = new (WebSocket as unknown as WebSocketCtor)(chatSocketUrl(c, ticket), undefined, { headers: terminalSocketHeaders(c) });
        ws.onmessage = (e) => events.onMessage(e.data);
        ws.onclose = (e) => events.onClose(e.code);
        ws.onerror = () => {}; // a close always follows
        return { close: () => ws.close() };
      },
      later: (ms, run) => {
        const timer = setTimeout(run, ms);
        return () => clearTimeout(timer);
      },
      onFrame: (frame) => put((prev) => ({ view: reduce(prev.view, frame) })),
      onPhase: (phase) => {
        if (phase !== 'locked') {
          put(() => ({ phase }));
          return;
        }
        era.current += 1;
        put(() => ({ phase, view: EMPTY_VIEW }));
        if (used !== undefined) lock.forget(latest.current.conn, used);
      },
    }, lock.tokenFor(latest.current.conn));
    link.current = l;
    const app = AppState.addEventListener('change', (state) => {
      if (state === 'background') l.pause();
      else if (state === 'active') l.resume();
    });
    if (AppState.currentState === 'background') l.pause();
    else l.start();
    return () => {
      era.current += 1;
      app.remove();
      l.dispose();
    };
  }, [id, lock, put]);

  // Before the paint, so that what a lost unlock hides is not drawn once more.
  const token = lock.tokenFor(conn);
  useLayoutEffect(() => { link.current?.unlockChanged(token); }, [token]);

  const loadEarlier = useCallback(async () => {
    const before = oldest(latest.current.view);
    if (before === null) return;
    const c = latest.current.conn;
    const unlock = lock.tokenFor(c);
    const asked = era.current;
    const stale = () => era.current !== asked || lock.tokenFor(c) !== unlock;
    try {
      const page = await earlierItems(c, id, before, unlock);
      if (!stale()) put((prev) => ({ view: addEarlier(prev.view, before, page) }));
    } catch (e) {
      if (stale()) return;
      if (unlock !== undefined && isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(c, unlock);
      throw e;
    }
  }, [id, lock, put]);

  const again = useCallback(() => link.current?.start(), []);

  return { view: mine.view, phase: mine.phase, loadEarlier, again };
}
