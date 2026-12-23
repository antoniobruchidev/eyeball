import * as LocalAuthentication from 'expo-local-authentication';
import * as SecureStore from 'expo-secure-store';
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { AppState } from 'react-native';
import { lockTerminal, unlockTerminal } from './api';
import type { UnlockGroup } from './computers';
import { TerminalLockState, type LockDeps, type UnlockResult } from './terminalLock';
import type { Connection } from './types';

const realDeps: LockDeps = {
  authenticate: async () => (await LocalAuthentication.authenticateAsync({ promptMessage: 'Unlock the terminal' })).success,
  hasScreenLock: async () => (await LocalAuthentication.getEnrolledLevelAsync()) !== LocalAuthentication.SecurityLevel.NONE,
  secure: {
    get: (k) => SecureStore.getItemAsync(k, { requireAuthentication: true }),
    set: (k, v) => SecureStore.setItemAsync(k, v, { requireAuthentication: true }),
    del: (k) => SecureStore.deleteItemAsync(k),
  },
  unlockServer: unlockTerminal,
  lockServer: lockTerminal,
};

interface TerminalLock {
  state: TerminalLockState;
  unlock(group: UnlockGroup, wanted: Connection, password: string | null, remember: boolean): Promise<UnlockResult>;
  /** True while this server has no unlock token. */
  needsUnlock(conn: Connection): boolean;
}

const Ctx = createContext<TerminalLock | null>(null);

export function TerminalLockProvider({ children }: { children: ReactNode }) {
  const state = useMemo(() => new TerminalLockState(realDeps), []);
  const [version, bump] = useState(0);
  useEffect(() => state.subscribe(() => bump((n) => n + 1)), [state]);
  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => state.onAppState(s));
    return () => sub.remove();
  }, [state]);
  const unlock = useCallback(
    (group: UnlockGroup, wanted: Connection, password: string | null, remember: boolean) => (group.manager
      ? state.unlockComputer(group.manager, group.conns, wanted, password, remember, group.away)
      : state.unlockHost(group.host, group.conns, password, remember)),
    [state],
  );
  // A new value each time a token changes, so consumers re-read `needsUnlock`.
  const value = useMemo<TerminalLock>(
    () => ({ state, unlock, needsUnlock: (conn) => state.tokenFor(conn) === undefined }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [state, unlock, version],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useTerminalLock(): TerminalLock {
  const v = useContext(Ctx);
  if (!v) throw new Error('useTerminalLock outside TerminalLockProvider');
  return v;
}
