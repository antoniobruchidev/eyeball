import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { getConfig, identityOf, listDevices, listInbox, listTasks, roomUnread, registerPush, roleOf, setDeviceListener, setSchemeListener, unregisterPush } from './api';
import { startPolling } from './polling';
import { waitingCount } from './devices';
import { getPushToken, knownPushToken, shouldRegister } from './push';
import { isCurrent, needsConfig, pollFailure, summarize, withInbox, withRoom, type PollResult, type ServerSummary } from './serverStatus';
import {
  adoptIdentity, forgetPrefs, loadServers, migratePrefs, removeServer, sameAddress, saveServers, serverKey, upsertPending, upsertServer, saveDevice, saveSecure, saveToken,
  type Server,
} from './servers';
import type { Connection, Role } from './types';

/** Tabs, summaries, `select` and `remove` go by `serverKey`: the id, or host:port while a migrated entry has none. */
interface ServersState {
  ready: boolean;
  servers: Server[];
  selected: Server | null;
  summaries: Record<string, ServerSummary>;
  /** Each identified server's token role, by server id, once its config has been read. */
  roles: Record<string, Role>;
  /** Devices waiting for the owner's answer, by server id; owner servers with remote access only. */
  waitingDevices: Record<string, number>;
  select(key: string): void;
  add(s: Server & { id: string }): Promise<void>;
  /** A server that has not approved this phone yet: kept as a host:port tab until it can say who it is. Returns the tab's key. */
  addPending(conn: Connection): Promise<string>;
  remove(key: string): Promise<void>;
  /** The selected server's own poll, from QueueProvider; dropped unless `conn` is still a listed server's. */
  report(conn: Connection, result: PollResult): void;
  /** A config read for `conn`: a migrated (id-less) entry takes the server's identity from it, and an owner server is asked to buzz this device. */
  identify(conn: Connection, config: unknown): void;
  /** A rotated owner token for the server holding `conn`; the device secret stays. */
  updateToken(conn: Connection, token: string): Promise<void>;
  /** Re-reads one server's waiting devices now, rather than at the next poll. */
  setWaiting(id: string, n: number): void;
  /** Sets one tab's unread room count now (the room screen has just read it), rather than at the next poll. */
  setRoom(key: string, n: number): void;
}

const POLL_MS = 5000;

const ServersContext = createContext<ServersState | null>(null);

/** Cleanup owed to a server once it leaves the list. */
async function afterRemoval(removed: Server): Promise<void> {
  if (removed.id === null) return;
  await forgetPrefs(removed.id);
  // Best effort: a server out of reach keeps the token until Expo reports it dead.
  const token = await knownPushToken();
  if (token) await unregisterPush(removed.conn, token).catch(() => {});
}

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const { [key]: _dropped, ...rest } = record;
  return rest;
}

export function ServersProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [servers, setServers] = useState<Server[]>([]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [summaries, setSummaries] = useState<Record<string, ServerSummary>>({});
  const [roles, setRoles] = useState<Record<string, Role>>({});
  const rolesRef = useRef<Record<string, Role>>({});
  const [waitingDevices, setWaitingDevices] = useState<Record<string, number>>({});
  const devicePolling = useRef(new Set<string>());
  // Servers that answered the device list with a 404 (no remote access): not asked again this run.
  const noDevices = useRef(new Set<string>());
  // Refs mirror the state for async callbacks, which must see the list as it is now.
  const listRef = useRef<Server[]>([]);
  const selectedRef = useRef<Server | null>(null);
  // Bumped on every add and remove, so a poll begun before either is dropped.
  const generation = useRef(0);
  const saving = useRef<Promise<void>>(Promise.resolve());
  const polling = useRef(new Set<string>());
  const inboxPolling = useRef(new Set<string>());
  const roomPolling = useRef(new Set<string>());
  // Per launch: servers whose config has been read, and owner servers asked to buzz this device.
  const configRead = useRef(new Set<string>());
  // Servers whose config read failed: not read again until they answer a poll, so an offline tab costs one request.
  const configFailed = useRef(new Set<string>());
  const pushRegistered = useRef(new Set<string>());

  const commit = useCallback((next: Server[]) => {
    listRef.current = next;
    setServers(next);
    const write = saving.current
      .then(() => saveServers(next))
      .catch((e) => console.warn('eyeball: could not save the server list', e));
    saving.current = write;
    return write;
  }, []);

  useEffect(() => {
    loadServers().then((list) => {
      listRef.current = list;
      setServers(list);
      setReady(true);
    });
  }, []);

  // A server mints this phone's device secret on first contact. It is saved the
  // moment any response carries it, before the next poll reads the list again.
  useEffect(() => {
    setDeviceListener((conn, secret) => {
      const next = saveDevice(listRef.current, conn, secret);
      if (next) void commit(next);
    });
    return () => setDeviceListener(null);
  }, [commit]);

  // A server restarted in TLS mode answers only https: save the upgrade so the next launch starts there.
  useEffect(() => {
    setSchemeListener((conn) => {
      const next = saveSecure(listRef.current, conn);
      if (next) void commit(next);
    });
    return () => setSchemeListener(null);
  }, [commit]);

  const selected = useMemo(
    () => servers.find((s) => serverKey(s) === selectedKey) ?? servers[0] ?? null,
    [servers, selectedKey],
  );
  selectedRef.current = selected;

  const setSummary = useCallback((key: string, result: PollResult) => {
    setSummaries((prev) => ({ ...prev, [key]: summarize(prev[key], result) }));
  }, []);

  const registerForBuzzes = useCallback((conn: Connection, id: string) => {
    if (pushRegistered.current.has(id)) return;
    pushRegistered.current.add(id);
    void (async () => {
      const token = await getPushToken();
      if (token) await registerPush(conn, token);
    })().catch(() => pushRegistered.current.delete(id));
  }, []);

  const setRole = useCallback((id: string, role: Role | null) => {
    if ((rolesRef.current[id] ?? null) === role) return;
    rolesRef.current = role === null ? without(rolesRef.current, id) : { ...rolesRef.current, [id]: role };
    setRoles(rolesRef.current);
  }, []);

  const identify = useCallback((conn: Connection, config: unknown) => {
    const identity = identityOf(config);
    if (!identity) return;
    if (listRef.current.some((s) => s.conn === conn)) setRole(identity.id, roleOf(config));
    if (shouldRegister(roleOf(config)) && listRef.current.some((s) => s.conn === conn)) {
      registerForBuzzes(conn, identity.id);
    }
    const entry = listRef.current.find((s) => s.id === null && s.conn === conn);
    if (!entry) return;
    void (async () => {
      // Prefs move first, so the screens that key on the new id find them there.
      await migratePrefs(conn, identity.id).catch(() => {});
      const next = adoptIdentity(listRef.current, conn, identity.id, identity.project);
      if (next === listRef.current) return;
      if (selectedRef.current === entry) setSelectedKey(identity.id);
      setSummaries((prev) => without(prev, serverKey(entry)));
      await commit(next);
    })();
  }, [commit, registerForBuzzes, setRole]);

  const report = useCallback((conn: Connection, result: PollResult) => {
    const entry = listRef.current.find((s) => s.conn === conn);
    if (entry) setSummary(serverKey(entry), result);
  }, [setSummary]);

  // The other tabs: their task count, and their identity while a migrated entry has none.
  useEffect(() => {
    if (!ready) return;
    const pollOne = async (s: Server) => {
      const key = serverKey(s);
      if (polling.current.has(key)) return;
      polling.current.add(key);
      const started = generation.current;
      try {
        if (needsConfig(key, configRead.current, configFailed.current)) {
          // A server too old to say who it is stays a host:port tab; the others
          // are read once a launch, so an owner server registers for buzzes.
          await getConfig(s.conn).then((c) => {
            configRead.current.add(key);
            identify(s.conn, c);
          }, () => { configFailed.current.add(key); });
        }
        let result: PollResult;
        try {
          result = { ok: true, pending: (await listTasks(s.conn)).tasks.length };
          configFailed.current.delete(key);
        } catch (e) {
          result = pollFailure(e);
        }
        if (isCurrent(started, listRef.current, key, generation.current)) setSummary(key, result);
      } finally {
        polling.current.delete(key);
      }
    };
    // Only an owner token may read the inbox; a refusal or failure keeps the
    // last count and never marks the tab offline (the task poll decides that).
    const pollInbox = async (s: Server) => {
      if (s.id === null || rolesRef.current[s.id] !== 'owner') return;
      const key = serverKey(s);
      if (inboxPolling.current.has(key)) return;
      inboxPolling.current.add(key);
      const started = generation.current;
      try {
        const count = (await listInbox(s.conn)).length;
        if (isCurrent(started, listRef.current, key, generation.current)) {
          setSummaries((prev) => ({ ...prev, [key]: withInbox(prev[key], count) }));
        }
      } catch {
        // Nothing new is known.
      } finally {
        inboxPolling.current.delete(key);
      }
    };
    // The unread room count, for every role: testers and probes chat too. A
    // refusal or failure keeps the last count (an older server has no room).
    const pollRoom = async (s: Server) => {
      const key = serverKey(s);
      if (roomPolling.current.has(key)) return;
      roomPolling.current.add(key);
      const started = generation.current;
      try {
        const count = await roomUnread(s.conn);
        if (isCurrent(started, listRef.current, key, generation.current)) {
          setSummaries((prev) => (prev[key]?.room === count ? prev : { ...prev, [key]: withRoom(prev[key], count) }));
        }
      } catch {
        // Nothing new is known.
      } finally {
        roomPolling.current.delete(key);
      }
    };
    // The owner's waiting devices, for owner servers that have remote access.
    const pollDevices = async (s: Server) => {
      if (s.id === null || rolesRef.current[s.id] !== 'owner' || noDevices.current.has(s.id)) return;
      const id = s.id;
      if (devicePolling.current.has(id)) return;
      devicePolling.current.add(id);
      const started = generation.current;
      try {
        const list = await listDevices(s.conn);
        if (list === null) { noDevices.current.add(id); return; }
        if (isCurrent(started, listRef.current, serverKey(s), generation.current)) {
          const n = waitingCount(list.devices);
          setWaitingDevices((prev) => (prev[id] === n ? prev : { ...prev, [id]: n }));
        }
      } catch {
        // Nothing new is known.
      } finally {
        devicePolling.current.delete(id);
      }
    };
    const tick = () => {
      // The selected tab is QueueProvider's: it polls, reports and identifies it.
      for (const s of listRef.current) if (s !== selectedRef.current) void pollOne(s);
      // Its inbox is counted here, with everyone else's.
      for (const s of listRef.current) void pollInbox(s);
      for (const s of listRef.current) void pollRoom(s);
      for (const s of listRef.current) void pollDevices(s);
    };
    return startPolling(tick, POLL_MS, AppState);
  }, [ready, identify, setSummary]);

  const updateToken = useCallback(async (conn: Connection, token: string) => {
    const next = saveToken(listRef.current, conn, token);
    if (next) await commit(next);
  }, [commit]);

  const setWaiting = useCallback((id: string, n: number) => {
    setWaitingDevices((prev) => (prev[id] === n ? prev : { ...prev, [id]: n }));
  }, []);

  const setRoom = useCallback((key: string, n: number) => {
    setSummaries((prev) => (prev[key] && prev[key].room !== n ? { ...prev, [key]: withRoom(prev[key], n) } : prev));
  }, []);

  const select = useCallback((key: string) => setSelectedKey(key), []);

  const add = useCallback(async (s: Server & { id: string }) => {
    generation.current += 1;
    // The migrated entry this one replaces, if any, hands over its prefs.
    const replaced = listRef.current.find((e) => e.id === null && sameAddress(e.conn, s.conn));
    if (replaced) {
      await migratePrefs(replaced.conn, s.id).catch(() => {});
      setSummaries((prev) => without(prev, serverKey(replaced)));
    }
    setSummaries((prev) => without(prev, s.id));
    // A new token may hold another role: learn it again from a fresh config read.
    setRole(s.id, null);
    configRead.current.delete(s.id);
    await commit(upsertServer(listRef.current, s));
  }, [commit, setRole]);

  const addPending = useCallback(async (conn: Connection) => {
    generation.current += 1;
    const next = upsertPending(listRef.current, conn);
    const entry = next.find((e) => sameAddress(e.conn, conn))!;
    setSummaries((prev) => without(prev, serverKey(entry)));
    configRead.current.delete(serverKey(entry));
    await commit(next);
    return serverKey(entry);
  }, [commit]);

  const remove = useCallback(async (key: string) => {
    const removed = listRef.current.find((s) => serverKey(s) === key);
    if (!removed) return;
    generation.current += 1;
    setSummaries((prev) => without(prev, key));
    setSelectedKey((k) => (k === key ? null : k));
    configRead.current.delete(key);
    configFailed.current.delete(key);
    if (removed.id !== null) {
      pushRegistered.current.delete(removed.id);
      noDevices.current.delete(removed.id);
      setWaitingDevices((prev) => without(prev, removed.id!));
      setRole(removed.id, null);
    }
    await commit(removeServer(listRef.current, key));
    await afterRemoval(removed).catch(() => {});
  }, [commit, setRole]);

  const value = useMemo(
    () => ({ ready, servers, selected, summaries, roles, waitingDevices, select, add, addPending, remove, report, identify, updateToken, setWaiting, setRoom }),
    [ready, servers, selected, summaries, roles, waitingDevices, select, add, addPending, remove, report, identify, updateToken, setWaiting, setRoom],
  );

  return <ServersContext.Provider value={value}>{children}</ServersContext.Provider>;
}

export function useServers(): ServersState {
  const state = useContext(ServersContext);
  if (!state) throw new Error('useServers must be used inside ServersProvider');
  return state;
}
