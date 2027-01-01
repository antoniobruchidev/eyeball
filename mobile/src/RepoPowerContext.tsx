import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';
import { listChats } from './agentChatApi';
import { runningChats } from './agentChats';
import { getConfig, listTerminalSessions, terminalFlagsOf } from './api';
import { askPerson } from './askPerson';
import type { ComputerView, RepoRow } from './computers';
import { restartRepo, startRepo, stopRepo } from './managerApi';
import { endsText, failureText, leftText, runPower, type Open, type PowerAction } from './repoPower';
import { runGated } from './services';
import { useServers } from './ServersContext';
import { useTerminalLock } from './TerminalLockContext';
import type { Connection } from './types';

/** The last action on a repo: under way, or failed. */
export interface Power { action: PowerAction; busy: boolean; error: string | null }

/** The place where the button was pressed. */
export interface Here {
  /** Whether the person still looks at it: only then may something be asked. */
  inFront(): boolean;
  unlock(conn: Connection): Promise<boolean>;
}

interface RepoPowerState {
  of(computer: string, slug: string): Power | null;
  run(computer: ComputerView, row: RepoRow, action: PowerAction, here: Here): Promise<void>;
  dismiss(computer: string, slug: string): void;
}

const SOON_MS = 10_000;

const Context = createContext<RepoPowerState | null>(null);
const idOf = (computer: string, slug: string) => `${computer} ${slug}`;

/** What is open in a repo: its terminals and running chats; null when it can't tell. */
async function openThere(conn: Connection): Promise<Open | null> {
  try {
    const [sessions, chats] = await Promise.all([listTerminalSessions(conn), listChats(conn)]);
    return { terminals: sessions.filter((s) => !s.exited).length, chats: runningChats(chats).length };
  } catch {
    // One whose terminal is off lists none.
    return getConfig(conn).then((c) => (terminalFlagsOf(c).terminal ? null : { terminals: 0, chats: 0 }), () => null);
  }
}

/** Starting, stopping and restarting, kept apart from the pages: a repo that restarts takes its page away meanwhile. */
export function RepoPowerProvider({ children }: { children: ReactNode }) {
  const { servers, computers, refresh } = useServers();
  const { state: lock } = useTerminalLock();
  const [all, setAll] = useState<Record<string, Power>>({});
  // For what runs meanwhile, which must see it as it is now.
  const latest = useRef(all);
  const put = useCallback((id: string, power: Power | null) => {
    const { [id]: _, ...rest } = latest.current;
    latest.current = power ? { ...rest, [id]: power } : rest;
    setAll(latest.current);
  }, []);

  // A repo that left the phone, and may come back as another.
  useEffect(() => {
    const listed = new Set(computers.flatMap((c) => c.repos.map((r) => idOf(c.id, r.slug))));
    for (const id of Object.keys(latest.current)) if (!listed.has(id)) put(id, null);
  }, [computers, put]);

  const run = useCallback(async (computer: ComputerView, row: RepoRow, action: PowerAction, here: Here) => {
    const id = idOf(computer.id, row.slug);
    if (latest.current[id]?.busy) return;
    const { conn } = computer;
    const repo = servers.find((s) => s.computer === computer.id && s.slug === row.slug);
    const mine: Power = { action, busy: true, error: null };
    put(id, mine);
    const still = () => latest.current[id] === mine;
    const end = (error: string | null) => { if (still()) put(id, error === null ? null : { action, busy: false, error }); };
    let left = false;
    // One who switched to another app meanwhile is not asked minutes later about a button long forgotten.
    const tapped = Date.now();
    let away = false;
    const app = AppState.addEventListener('change', (s) => { if (s === 'background') away = true; });
    const soon = () => !away || Date.now() - tapped < SOON_MS;
    const gated = <T,>(call: (unlock?: string) => Promise<T>) => runGated(call, {
      token: () => lock.tokenFor(conn),
      forget: () => lock.forget(conn),
      ask: async () => {
        const open = here.inFront() && await here.unlock(conn);
        if (!open) left = !here.inFront();
        return open && still();
      },
    });
    try {
      await runPower(action, {
        count: async () => (repo ? openThere(repo.conn) : null),
        ask: async (open) => await askPerson(
          endsText(action === 'stop' ? 'stop' : 'restart', row.name, open), { still: () => here.inFront() && still() && soon() },
        ) && still(),
        start: () => gated((u) => startRepo(conn, row.slug, u)),
        stop: (confirm) => gated((u) => stopRepo(conn, row.slug, confirm, u)),
        restart: (confirm) => gated((u) => restartRepo(conn, row.slug, confirm, u)),
      });
      // What is shown is what the computer lists, never a guess.
      await refresh();
      end(left ? leftText(action) : null);
    } catch (e) {
      end(failureText(e));
    } finally {
      app.remove();
    }
  }, [servers, refresh, lock, put]);

  const value = useMemo<RepoPowerState>(() => ({
    of: (computer, slug) => all[idOf(computer, slug)] ?? null,
    run,
    dismiss: (computer, slug) => { if (!latest.current[idOf(computer, slug)]?.busy) put(idOf(computer, slug), null); },
  }), [all, run, put]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useRepoPower(): RepoPowerState {
  const state = useContext(Context);
  if (!state) throw new Error('useRepoPower must be used inside RepoPowerProvider');
  return state;
}
