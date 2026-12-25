import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { AppState } from 'react-native';
import {
  ApiError, dismissInboxItem, getConfig, identityOf, listDevices, listInbox, listTasks, roomUnread, registerPush, roleOf, setDeviceListener, setSchemeListener,
  unregisterPush, type Device,
} from './api';
import {
  addWaiting, changedKeys, keepDevice, keepSecure, keyHolders, listServers, mergeComputer, moveProven, nextAccess, removeComputer as withoutComputer,
  repoOwner, sameLogin, scanPlan, scannedComputer, singleKey,
  type Access, type ComputerView, type KeyHolders, type RepoList, type ScanPlan, type State,
} from './computers';
import { MAX_COMPUTERS, StateStore } from './computerStore';
import { ComputerSync } from './computerSync';
import { asking } from './devices';
import { forgetDrafts, keepChecks } from './drafts';
import * as managerApi from './managerApi';
import { lanesTo } from './lanes';
import { startPolling } from './polling';
import { getPushToken, knownPushToken, shouldRegister } from './push';
import {
  adoptIdentity, forgetPrefs, migratePrefs, removeServer, sameAddress, serverKey, upsertPending, upsertServer, type Server,
} from './servers';
import { isCurrent, needsConfig, pollFailure, pollSuccess, summarize, withInbox, withRoom, type PollResult, type ServerSummary } from './serverStatus';
import type { Connection, Role } from './types';

/** Every map here, `select` and `remove` go by `serverKey`, which is unique; a server id may not be. */
interface ServersState {
  ready: boolean;
  /** Every repo with an address: the single ones, then each computer's. Those marked `off` are not to be contacted. */
  servers: Server[];
  /** The paired computers with all their repos, also those without an address. */
  computers: ComputerView[];
  selected: Server | null;
  summaries: Record<string, ServerSummary>;
  /** Each identified server's token role, once its config has been read. */
  roles: Record<string, Role>;
  /** Servers whose config was read and names no role: too old to say who they are, or another repo by now. */
  noRole: Record<string, true>;
  /** The devices that need the owner, as each owner server with remote access lists them. */
  devices: Record<string, Device[]>;
  select(key: string): void;
  /** Returns the entry's key, which is not its id if another entry goes by that. */
  add(s: Server & { id: string }): Promise<string>;
  /** A server that has not approved this phone yet: kept as a host:port tab until it can say who it is. Returns the tab's key. */
  addPending(conn: Connection): Promise<string>;
  /** A scanned computer the person said yes to; `asked` is what they were asked. Throws when that no longer holds, or it could not be saved. */
  addComputer(conn: Connection, list: RepoList, asked: ScanPlan): Promise<void>;
  /** A computer that has yet to let this phone in, which cannot say who it is before that. */
  addWaitingComputer(conn: Connection): Promise<void>;
  removeComputer(id: string): Promise<void>;
  /** Removes a single repo. One of a computer stays, as the computer's list would bring it back. */
  remove(key: string): Promise<void>;
  /** Asks every computer and repo now; settles when the computers have answered. */
  refresh(): Promise<void>;
  /** The selected server's own poll, from QueueProvider; dropped unless `conn` is still a listed server's. */
  report(conn: Connection, result: PollResult): void;
  /** A config read for `conn`: a migrated (id-less) entry takes the server's identity from it, and a single owner server is asked to buzz this device. */
  identify(conn: Connection, config: unknown): void;
  /** Takes an item off a repo's inbox at once. It comes back if its server could not be told. */
  dismiss(key: string, id: string): void;
  /** Sets one tab's unread room count now (the room screen has just read it), rather than at the next poll. */
  setRoom(key: string, n: number): void;
}

const POLL_MS = 5000;
const NO_ROOM = 'Remove a computer first: there is no room for another one.';

const ServersContext = createContext<ServersState | null>(null);

/** Best effort: a server out of reach keeps the token until Expo reports it dead. */
async function stopBuzzes(conn: Connection): Promise<void> {
  const token = await knownPushToken();
  if (token) await unregisterPush(conn, token).catch(() => {});
}

/** Two entries can share an id, and with it the choices: they go with the last one. */
async function forgetChoices(ids: (string | null)[], left: State): Promise<void> {
  const kept = new Set([...left.singles.map((s) => s.id), ...left.computers.flatMap((c) => c.repos.map((r) => r.server_id))]);
  for (const id of new Set(ids)) if (id !== null && !kept.has(id)) await forgetPrefs(id);
}

function without<T>(record: Record<string, T>, ...keys: string[]): Record<string, T> {
  if (!keys.some((k) => k in record)) return record;
  return Object.fromEntries(Object.entries(record).filter(([k]) => !keys.includes(k)));
}

interface Held { state: State; access: Record<string, Access>; servers: Server[] }

export function ServersProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [held, setHeld] = useState<Held>({ state: { singles: [], computers: [] }, access: {}, servers: [] });
  const { servers } = held;
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [summaries, setSummaries] = useState<Record<string, ServerSummary>>({});
  const [roles, setRoles] = useState<Record<string, Role>>({});
  const rolesRef = useRef<Record<string, Role>>({});
  const [devices, setDevices] = useState<Record<string, Device[]>>({});
  const [noRole, setNoRole] = useState<Record<string, true>>({});
  const devicePolling = useRef(new Set<string>());
  // Servers that answered the device list with a 404 (no remote access): not asked again this run.
  const noDevices = useRef(new Set<string>());
  // Refs mirror the state for async callbacks, which must see the list as it is now.
  const heldRef = useRef<Held>(held);
  const selectedRef = useRef<Server | null>(null);
  const holders = useRef<KeyHolders>(new Map());
  // Bumped on every add and remove, so a poll begun before either is dropped.
  const generation = useRef(0);
  const [store] = useState(() => new StateStore());
  // Whether everything up to the last change is stored.
  const saving = useRef<Promise<boolean>>(Promise.resolve(true));
  const polling = useRef(new Set<string>());
  // Repos whose questions of a round are waiting or under way.
  const rounds = useRef(new Set<string>());
  const inboxPolling = useRef(new Set<string>());
  const roomPolling = useRef(new Set<string>());
  // Items taken off here, by server key and id: a list asked for before that would bring them back.
  const dismissed = useRef(new Set<string>());
  // Per launch: servers whose config has been read, and single owner servers asked to buzz this device.
  const configRead = useRef(new Set<string>());
  // Servers whose config read failed: not read again until they answer a poll, so an offline tab costs one request.
  const configFailed = useRef(new Set<string>());
  const pushRegistered = useRef(new Set<string>());
  const pollServers = useRef(() => {});
  /** Reads what only the owner may: at once when a role is just known, or a question would show up a poll too late. */
  const pollOwner = useRef((_key: string) => {});

  const setRole = useCallback((key: string, role: Role | null) => {
    if ((rolesRef.current[key] ?? null) === role) return;
    rolesRef.current = role === null ? without(rolesRef.current, key) : { ...rolesRef.current, [key]: role };
    setRoles(rolesRef.current);
    if (role !== null) setNoRole((prev) => without(prev, key));
    if (role === 'owner') pollOwner.current(key);
  }, []);

  /** Whatever was learned under these keys is about another server now, or about none. */
  const forgetKeys = useCallback((keys: string[]) => {
    if (keys.length === 0) return;
    generation.current += 1;
    for (const key of keys) {
      for (const known of [configRead, configFailed, pushRegistered, noDevices]) known.current.delete(key);
      setRole(key, null);
    }
    setSummaries((prev) => without(prev, ...keys));
    setDevices((prev) => without(prev, ...keys));
    setNoRole((prev) => without(prev, ...keys));
  }, [setRole]);

  const apply = useCallback((state: State, access: Record<string, Access>) => {
    const before = heldRef.current.servers;
    const free = keyHolders(holders.current, state.computers, []);
    const next = { state, access, servers: listServers(state, access, before, free) };
    // A key that is free again may go to another repo, which nobody selected.
    const freed = [...holders.current.keys()].filter((k) => !free.has(k));
    if (freed.length > 0) setSelectedKey((k) => (k !== null && freed.includes(k) ? null : k));
    holders.current = keyHolders(free, state.computers, next.servers);
    heldRef.current = next;
    setHeld(next);
    const { gone, off } = changedKeys(before, next.servers);
    forgetKeys(gone);
    // What was typed stays for a repo that only moved to its computer.
    const left = (s: Server) => !next.servers.some((x) => x.id === s.id && serverKey(x) === serverKey(s));
    for (const s of before.filter(left)) forgetDrafts(serverKey(s));
    if (off.length > 0) setSummaries((prev) => without(prev, ...off));
  }, [forgetKeys]);

  /** Takes the new state, and resolves true once it is stored. */
  const commit = useCallback((next: State): Promise<boolean> => {
    apply(next, heldRef.current.access);
    saving.current = saving.current
      .then(() => store.save(next))
      .then(() => true, (e) => {
        console.warn('eyeball: could not save the server list', e);
        return false;
      });
    return saving.current;
  }, [apply, store]);

  const setAccess = useCallback((id: string, change: (prev: Access | undefined) => Access) => {
    const { state, access } = heldRef.current;
    const prev = access[id];
    const next = change(prev);
    if (!state.computers.some((c) => c.id === id)) return;
    if (prev && prev.status === next.status && prev.open === next.open && prev.lock === next.lock && prev.missed === next.missed) return;
    apply(state, { ...access, [id]: next });
    // Its repos have waited for this.
    if (next.open && !prev?.open) pollServers.current();
  }, [apply]);

  const [sync] = useState(() => new ComputerSync({
    state: () => heldRef.current.state,
    servers: () => heldRef.current.servers,
    commit: (next) => { void commit(next); },
    stored: () => saving.current,
    setAccess,
    renamed: (from) => apply(heldRef.current.state, without(heldRef.current.access, from)),
    now: Date.now,
    pushToken: getPushToken,
    listRepos: managerApi.listRepos,
    replaceDevices: managerApi.replaceDevices,
    registerPush: managerApi.registerPush,
    unregisterPush: managerApi.unregisterPush,
  }));

  useEffect(() => {
    store.load().then((state) => {
      apply(state, {});
      setReady(true);
    });
  }, [store, apply]);

  // A server mints this phone's device secret on first contact. It is saved the
  // moment any response carries it, before the next poll reads the list again.
  useEffect(() => {
    setDeviceListener((conn, secret) => {
      const { state, servers: now } = heldRef.current;
      const next = keepDevice(state, now, conn, secret);
      if (next) { void commit(next); return; }
      // A repo that does not know the computer's device: this phone may have been forgotten. No other repo is
      // asked, as each would make a device of its own, until the manager has said what holds.
      const computer = repoOwner(state, now, conn);
      if (computer) setAccess(computer.id, (prev) => ({ status: undefined, open: false, lock: prev?.lock ?? null }));
    });
    return () => setDeviceListener(null);
  }, [commit, setAccess]);

  // A server restarted in TLS mode answers only https: save the upgrade so the next launch starts there.
  useEffect(() => {
    setSchemeListener((conn) => {
      const next = keepSecure(heldRef.current.state, heldRef.current.servers, conn);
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
    setSummaries((prev) => ({ ...prev, [key]: summarize(prev[key], result, Date.now()) }));
  }, []);

  const registerForBuzzes = useCallback((conn: Connection, key: string) => {
    if (pushRegistered.current.has(key)) return;
    pushRegistered.current.add(key);
    void (async () => {
      const token = await getPushToken();
      if (token) await registerPush(conn, token);
    })().catch(() => pushRegistered.current.delete(key));
  }, []);

  const identify = useCallback((conn: Connection, config: unknown) => {
    const identity = identityOf(config);
    const entry = heldRef.current.servers.find((s) => s.conn === conn);
    if (!entry) return;
    const none = () => setNoRole((prev) => ({ ...prev, [serverKey(entry)]: true }));
    if (!identity) { none(); return; }
    // Another repo at that address by now: it speaks for itself only.
    if (entry.id !== null && entry.id !== identity.id) { none(); return; }
    const role = roleOf(config);
    if (entry.computer) {
      // The computer buzzes for its repos.
      setRole(serverKey(entry), role);
      const next = moveProven(heldRef.current.state, entry.computer, identity.id);
      if (next !== heldRef.current.state) void commit(next);
      return;
    }
    const known = (key: string) => {
      setRole(key, role);
      if (shouldRegister(role)) registerForBuzzes(conn, key);
    };
    if (entry.id !== null) { known(serverKey(entry)); return; }
    void (async () => {
      // Prefs move first, so the screens that key on the new id find them there. Those of another entry stay as they are.
      const keyNow = () => singleKey(heldRef.current.state, holders.current, conn, identity.id);
      if (keyNow() === undefined) await migratePrefs(conn, identity.id).catch(() => {});
      const { state } = heldRef.current;
      const twin = state.singles.some((s) => s.id === identity.id);
      const singles = adoptIdentity(state.singles, conn, identity.id, identity.project, keyNow());
      if (singles === state.singles) return;
      const key = serverKey(singles.find((s) => s.id === identity.id)!);
      setSelectedKey((k) => (k === serverKey(entry) ? key : k));
      const saved = commit({ ...state, singles });
      // The entry that had this id already speaks for itself.
      if (!twin) known(key);
      await saved;
    })();
  }, [commit, registerForBuzzes, setRole]);

  const report = useCallback((conn: Connection, result: PollResult) => {
    const entry = heldRef.current.servers.find((s) => s.conn === conn);
    if (entry && !entry.off) setSummary(serverKey(entry), result);
  }, [setSummary]);

  // The other tabs: their task count, and their identity while a migrated entry has none.
  useEffect(() => {
    if (!ready) return;
    /** Whether an answer to a request begun at `started` still speaks for the entry it was sent for. */
    const still = (s: Server, started: number) => {
      const now = heldRef.current.servers;
      return isCurrent(started, now, serverKey(s), generation.current)
        && now.some((x) => serverKey(x) === serverKey(s) && !x.off && sameLogin(x.conn, s.conn));
    };
    /** Resolves false when it does not answer. */
    const pollOne = async (s: Server): Promise<boolean> => {
      const key = serverKey(s);
      if (polling.current.has(key)) return true;
      polling.current.add(key);
      const started = generation.current;
      try {
        if (needsConfig(key, configRead.current, configFailed.current)) {
          // A server too old to say who it is stays a host:port tab; the others
          // are read once a launch, so an owner server registers for buzzes.
          await getConfig(s.conn).then((c) => {
            if (!still(s, started)) return;
            configRead.current.add(key);
            identify(s.conn, c);
          }, () => { if (still(s, started)) configFailed.current.add(key); });
        }
        let result: PollResult;
        try {
          const list = await listTasks(s.conn);
          if (still(s, started)) keepChecks(key, list.tasks);
          result = pollSuccess(list);
          configFailed.current.delete(key);
        } catch (e) {
          result = pollFailure(e);
        }
        if (still(s, started)) setSummary(key, result);
        return result.ok || result.kind !== 'unreachable';
      } finally {
        polling.current.delete(key);
      }
    };
    /** One count of `s`, unless that is still on its way. A refusal or failure keeps the last one, and never marks the
     * tab offline (the task poll decides that). */
    const pollCount = async <T,>(busy: Set<string>, s: Server, read: (conn: Connection) => Promise<T>, take: (key: string, value: T) => void) => {
      const key = serverKey(s);
      if (busy.has(key)) return;
      busy.add(key);
      const started = generation.current;
      try {
        const value = await read(s.conn);
        if (still(s, started)) take(key, value);
      } catch {
        // Nothing new is known.
      } finally {
        busy.delete(key);
      }
    };
    const isOwner = (s: Server) => s.id !== null && rolesRef.current[serverKey(s)] === 'owner';
    // Only an owner token may read the inbox.
    const pollInbox = async (s: Server) => isOwner(s) && pollCount(inboxPolling.current, s, listInbox, (key, items) => {
      setSummaries((prev) => ({ ...prev, [key]: withInbox(prev[key], items.filter((i) => !dismissed.current.has(`${key} ${i.id}`))) }));
    });
    // The unread room count, for every role: testers and probes chat too. An older server has no room.
    const pollRoom = (s: Server) => pollCount(roomPolling.current, s, roomUnread, (key, count) => {
      setSummaries((prev) => (prev[key]?.room === count ? prev : { ...prev, [key]: withRoom(prev[key], count) }));
    });
    // The devices that need the owner, for owner servers that have remote access.
    const pollDevices = async (s: Server) => isOwner(s) && !noDevices.current.has(serverKey(s)) && pollCount(devicePolling.current, s, listDevices, (key, list) => {
      if (list === null) noDevices.current.add(key);
      const now = asking(list?.devices ?? []);
      setDevices((prev) => (now.length === 0 && prev[key]?.length === 0 ? prev : { ...prev, [key]: now }));
    });
    /** All that is asked of one repo, one after the other: so they share a connection, and one that is away costs one wait. */
    const pollAll = async (key: string) => {
      const s = heldRef.current.servers.find((x) => serverKey(x) === key);
      if (!s || s.off) return;
      // The selected tab is QueueProvider's: it polls, reports and identifies it.
      if (s !== selectedRef.current && !(await pollOne(s))) return;
      // Its inbox is counted here, with everyone else's.
      await pollInbox(s);
      await pollRoom(s);
      await pollDevices(s);
    };
    pollServers.current = () => {
      for (const s of heldRef.current.servers) {
        const key = serverKey(s);
        if (s.off || rounds.current.has(key)) continue;
        rounds.current.add(key);
        void lanesTo(s.conn.host)(() => pollAll(key)).finally(() => rounds.current.delete(key));
      }
    };
    pollOwner.current = (key) => {
      const s = heldRef.current.servers.find((x) => serverKey(x) === key);
      if (!s || s.off) return;
      // Its round asks for these next.
      if (polling.current.has(key)) return;
      void pollInbox(s);
      void pollDevices(s);
    };
    const stop = startPolling(() => { pollServers.current(); void sync.poll(); }, POLL_MS, AppState);
    return () => { stop(); pollServers.current = () => {}; pollOwner.current = () => {}; };
  }, [ready, identify, setSummary, sync]);

  const refresh = useCallback(async () => {
    pollServers.current();
    await sync.poll();
  }, [sync]);

  const dismiss = useCallback((key: string, id: string) => {
    const server = heldRef.current.servers.find((s) => serverKey(s) === key);
    if (!server) return;
    dismissed.current.add(`${key} ${id}`);
    setSummaries((prev) => (prev[key] ? { ...prev, [key]: withInbox(prev[key], prev[key].items.filter((i) => i.id !== id)) } : prev));
    dismissInboxItem(server.conn, id).catch(() => { dismissed.current.delete(`${key} ${id}`); });
  }, []);

  const setRoom = useCallback((key: string, n: number) => {
    setSummaries((prev) => (prev[key] && prev[key].room !== n ? { ...prev, [key]: withRoom(prev[key], n) } : prev));
  }, []);

  const select = useCallback((key: string) => setSelectedKey(key), []);

  const add = useCallback(async (s: Server & { id: string }) => {
    generation.current += 1;
    // The migrated entry this one replaces, if any, hands over its prefs.
    const replaced = heldRef.current.state.singles.find((e) => e.id === null && sameAddress(e.conn, s.conn));
    const keyNow = () => singleKey(heldRef.current.state, holders.current, s.conn, s.id);
    if (replaced && keyNow() === undefined) await migratePrefs(replaced.conn, s.id).catch(() => {});
    const { state } = heldRef.current;
    const singles = upsertServer(state.singles, s, keyNow());
    const key = serverKey(singles.find((e) => e.id === s.id)!);
    // A new token may hold another role: learn it again from a fresh config read.
    forgetKeys([key]);
    await commit({ ...state, singles });
    return key;
  }, [commit, forgetKeys]);

  const addPending = useCallback(async (conn: Connection) => {
    const { state } = heldRef.current;
    const singles = upsertPending(state.singles, conn);
    const key = serverKey(singles.find((e) => sameAddress(e.conn, conn))!);
    forgetKeys([key]);
    await commit({ ...state, singles });
    return key;
  }, [commit, forgetKeys]);

  /** Puts a computer in. Its repos wait until it is stored: with its secret lost, each would make a device of its own. */
  const enter = useCallback(async (next: State, id: string, access: Access) => {
    generation.current += 1;
    // This launch's registration may have been another device's.
    sync.forget(id);
    heldRef.current = { ...heldRef.current, access: without(heldRef.current.access, id) };
    const saved = await commit(next);
    // Unless a poll knows better by now.
    setAccess(id, (prev) => prev ?? access);
    void sync.poll();
    if (!saved) throw new ApiError('server', 'It could not be saved on this phone, so it is only here until you close the app. Scan the code again later.');
  }, [commit, setAccess, sync]);

  const addComputer = useCallback(async (conn: Connection, list: RepoList, asked: ScanPlan) => {
    const { state } = heldRef.current;
    const id = list.machine.id;
    const { kind, replaces } = scanPlan(state.computers, id, conn);
    if (kind !== asked.kind || replaces !== asked.replaces || kind === 'downgrade') {
      throw new ApiError('server', 'Something changed meanwhile. Scan the code again.');
    }
    const former = state.computers.find((c) => c.id === replaces);
    const next = mergeComputer(former ? withoutComputer(state, former.id) : state, scannedComputer(conn, list, Date.now()));
    if (next.computers.length > MAX_COMPUTERS) throw new ApiError('server', NO_ROOM);
    if (former) sync.forget(former.id);
    await enter(next, id, nextAccess(undefined, 'ok', list.machine.terminal_lock));
    if (former) await forgetChoices(former.repos.map((r) => r.server_id), heldRef.current.state).catch(() => {});
  }, [enter, sync]);

  const addWaitingComputer = useCallback(async (conn: Connection) => {
    const { state } = heldRef.current;
    const next = addWaiting(state, conn);
    if (next.computers.length > MAX_COMPUTERS) throw new ApiError('server', NO_ROOM);
    await enter(next, next.computers.find((c) => c.conn === conn)!.id, nextAccess(undefined, 'pending'));
  }, [enter]);

  const removeComputer = useCallback(async (id: string) => {
    const { state, access } = heldRef.current;
    const removed = state.computers.find((c) => c.id === id);
    if (!removed) return;
    generation.current += 1;
    sync.forget(id);
    const next = withoutComputer(state, id);
    heldRef.current = { ...heldRef.current, access: without(access, id) };
    await commit(next);
    await forgetChoices(removed.repos.map((r) => r.server_id), heldRef.current.state).catch(() => {});
    await stopBuzzes(removed.conn).catch(() => {});
  }, [commit, sync]);

  const remove = useCallback(async (key: string) => {
    const { state } = heldRef.current;
    const removed = state.singles.find((s) => serverKey(s) === key);
    if (!removed) return;
    setSelectedKey((k) => (k === key ? null : k));
    await commit({ ...state, singles: removeServer(state.singles, key) });
    if (removed.id === null) return;
    await forgetChoices([removed.id], heldRef.current.state).catch(() => {});
    await stopBuzzes(removed.conn).catch(() => {});
  }, [commit]);

  const computers = useMemo(
    () => held.state.computers.map((c): ComputerView => ({ ...c, status: held.access[c.id]?.status, terminalLock: held.access[c.id]?.lock ?? null })),
    [held.state.computers, held.access],
  );

  const value = useMemo(
    () => ({ ready, servers, computers, selected, summaries, roles, noRole, devices, select, add, addPending, addComputer, addWaitingComputer, removeComputer, remove, refresh, report, identify, dismiss, setRoom }),
    [ready, servers, computers, selected, summaries, roles, noRole, devices, select, add, addPending, addComputer, addWaitingComputer, removeComputer, remove, refresh, report, identify, dismiss, setRoom],
  );

  return <ServersContext.Provider value={value}>{children}</ServersContext.Provider>;
}

export function useServers(): ServersState {
  const state = useContext(ServersContext);
  if (!state) throw new Error('useServers must be used inside ServersProvider');
  return state;
}
