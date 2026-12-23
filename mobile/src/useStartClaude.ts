import { useCallback, useEffect, useRef, useState } from 'react';
import { describeError, isApiError, listTerminalSessions, openTerminalSession, terminalSocketHeaders, terminalSocketUrl, terminalTicket } from './api';
import { START_CLAUDE } from './claudeButton';
import { sizeOf, typeOnce } from './quietTyping';
import type { OpenRepo } from './RepoScreen';
import { runGated } from './services';
import { ShellSocket, type ShellEvents, type WebSocketCtor } from './shellSocket';
import { markStarted, startClaude } from './startClaude';
import { useTerminalLock } from './TerminalLockContext';
import type { Connection } from './types';

/** Starts Claude in a new terminal of a repo, or in the one picked, without opening its page. `ask` shows the unlock. */
export function useStartClaude({ key, conn }: OpenRepo, ask: (conn: Connection) => Promise<boolean>, onStarted: (session: string) => void) {
  const { state: lock } = useTerminalLock();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const running = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);

  const start = useCallback(async (picked?: string) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError(null);
    const gate = { token: () => lock.tokenFor(conn), forget: () => lock.forget(conn), ask: () => ask(conn) };
    try {
      const id = await startClaude(key, {
        list: () => listTerminalSessions(conn),
        open: () => runGated((unlock) => openTerminalSession(conn, unlock), gate),
        type: async (session, may, others) => {
          const ticket = () => runGated((unlock) => terminalTicket(conn, session, unlock), gate);
          const socket = (t: string, watching: boolean) => (events: ShellEvents) => new ShellSocket({
            url: terminalSocketUrl(conn, t, watching), headers: terminalSocketHeaders(conn), WebSocketImpl: WebSocket as unknown as WebSocketCtor, ...events,
          });
          // The smallest screen sets the size for all: joining with another one would redraw it for whoever looks at it.
          const look = others ? await ticket() : null;
          if (others && look === null) return null;
          const size = look === null ? null : await sizeOf(socket(look, true));
          const t = await ticket();
          if (t === null) return null;
          return typeOnce((events) => {
            const s = socket(t, false)(events);
            if (size) s.resize(size.cols, size.rows);
            return s;
          }, START_CLAUDE, may);
        },
      }, picked);
      if (id === null) return;
      markStarted(id);
      if (alive.current) onStarted(id);
    } catch (e) {
      if (alive.current) setError(isApiError(e) || !(e instanceof Error) ? describeError(e) : e.message);
    } finally {
      running.current = false;
      if (alive.current) setBusy(false);
    }
  }, [key, conn, lock, ask, onStarted]);
  return { start, busy, error };
}
