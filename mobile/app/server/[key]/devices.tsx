import { useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AppState, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { allowDevice, denyDevice, describeError, forgetDevice, isApiError, listDevices, type Device, type DeviceList, type TokenKind } from '@/api';
import { relativeTime, rotate, rotateConfirm, waitingCount } from '@/devices';
import { startPolling } from '@/polling';
import { serverKey } from '@/servers';
import type { Connection } from '@/types';
import { useServers } from '@/ServersContext';
import { useTerminalLock } from '@/TerminalLockContext';
import { useUnlockPrompt } from '@/UnlockSheet';
import { useColors } from '@/theme';

const KINDS: TokenKind[] = ['owner', 'tester', 'probe'];
const POLL_MS = 5000;

/** The owner's view of who has been let in: waiting devices to answer first, then everything known, then token rotation. */
export default function DevicesScreen() {
  const colors = useColors();
  const { server: focus } = useLocalSearchParams<{ server?: string }>();
  const { servers, selected, updateToken, setWaiting } = useServers();
  const server = servers.find((s) => serverKey(s) === focus) ?? selected;
  const serverRef = useRef(server);
  serverRef.current = server;
  const id = server ? serverKey(server) : null;
  const [list, setList] = useState<DeviceList | null>(null);
  const [none, setNone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const lock = useTerminalLock();
  const { ask, sheet } = useUnlockPrompt();
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  const load = useCallback(async () => {
    const s = serverRef.current;
    if (!s) return;
    try {
      const next = await listDevices(s.conn);
      if (!alive.current) return;
      if (next === null) { setNone(true); return; }
      setList(next);
      if (s.id) setWaiting(serverKey(s), waitingCount(next.devices));
    } catch (e) {
      if (alive.current) setError(describeError(e));
    }
  }, [setWaiting]);

  useEffect(() => startPolling(() => { void load(); }, POLL_MS, AppState), [id, load]);

  const act = async (call: () => Promise<unknown>) => {
    setError(null);
    setBusy(true);
    try {
      await call();
      await load();
    } catch (e) {
      if (alive.current) setError(describeError(e));
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  /** Runs a gated call with this server's unlock token. A locked refusal opens the sheet and retries once;
   * a refused unlock (locked out, no password, cancelled) shows its text in the sheet and does not retry. */
  const gated = async <T,>(conn: Connection, call: (unlock?: string) => Promise<T>): Promise<T> => {
    try {
      return await call(lock.state.tokenFor(conn));
    } catch (e) {
      if (!isApiError(e, 'locked')) throw e;
      // The server ended the token, so the phone must not keep it, even if the owner cancels the sheet.
      lock.state.forget(conn);
      if (!(await ask(conn))) throw e;
      return call(lock.state.tokenFor(conn));
    }
  };

  const askRotate = (kind: TokenKind) => {
    const s = serverRef.current;
    if (!s) return;
    Alert.alert(`Rotate ${kind} token`, rotateConfirm(kind), [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Rotate',
        style: 'destructive',
        onPress: () => void act(() => gated(s.conn, (unlock) => rotate(s.conn, kind, (token) => updateToken(s.conn, token), unlock))),
      },
    ]);
  };

  const button = (label: string, onPress: () => void, tone: string, disabled = false) => (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      style={[styles.button, { backgroundColor: tone }, disabled && { opacity: 0.5 }]}
      accessibilityRole="button"
    >
      <Text style={{ color: colors.onAccent, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );

  if (none) {
    return <Text style={[styles.empty, { color: colors.muted }]}>This server has no remote access, so there are no devices to manage.</Text>;
  }
  if (!list) {
    return <Text style={[styles.empty, { color: error ? colors.error : colors.muted }]}>{error ?? 'Loading…'}</Text>;
  }

  const pending = list.devices.filter((d) => d.state === 'pending');
  const prompt = (d: Device) => {
    const name = names[d.id] ?? d.name;
    return (
      <View key={d.id} style={[styles.card, { borderColor: colors.border, backgroundColor: colors.card }]}>
        <Text style={{ color: colors.text, fontSize: 15 }}>
          A new device wants in with the {d.kind} token: {d.name}, from {d.last_ip}, {relativeTime(d.created_at)}.
        </Text>
        <TextInput
          value={name}
          onChangeText={(t) => setNames((prev) => ({ ...prev, [d.id]: t }))}
          accessibilityLabel="Name"
          style={[styles.input, { color: colors.text, borderColor: colors.border }]}
        />
        <View style={styles.row}>
          {button('Allow', () => void act(() => gated(server!.conn, (unlock) => allowDevice(server!.conn, d.id, name.trim(), unlock))), colors.pass, busy || !name.trim())}
          {button('Deny', () => void act(() => denyDevice(server!.conn, d.id)), colors.fail, busy)}
        </View>
      </View>
    );
  };

  return (
    <>
    <ScrollView contentContainerStyle={styles.body}>
      {error && <Text style={[styles.error, { color: colors.error, borderColor: colors.error }]}>{error}</Text>}
      {pending.map(prompt)}
      {list.devices.length === 0 ? (
        <Text style={[styles.empty, { color: colors.muted }]}>No devices yet.</Text>
      ) : (
        list.devices.map((d) => (
          <View key={d.id} style={[styles.device, { borderColor: colors.border }]}>
            <View style={{ flex: 1 }}>
              <Text style={{ color: colors.text, fontSize: 16 }}>{d.name}</Text>
              <Text style={{ color: colors.muted, fontSize: 12 }}>
                {d.kind} · {d.state} · {relativeTime(d.last_seen)} · {d.last_ip}
              </Text>
            </View>
            {button('Forget', () => void act(() => forgetDevice(server!.conn, d.id)), colors.fail, busy)}
          </View>
        ))
      )}
      <View style={styles.rotate}>
        {KINDS.filter((k) => list.tokens[k]).map((k) => (
          <View key={k}>{button(`Rotate ${k} token`, () => askRotate(k), colors.muted, busy)}</View>
        ))}
      </View>
    </ScrollView>
    {sheet}
    </>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 12 },
  empty: { padding: 32, textAlign: 'center', fontSize: 15 },
  error: { padding: 10, borderWidth: 1, borderRadius: 8, fontSize: 14 },
  card: { padding: 12, borderWidth: 1, borderRadius: 10, gap: 10 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8, fontSize: 16 },
  row: { flexDirection: 'row', gap: 10 },
  button: { borderRadius: 8, paddingVertical: 10, paddingHorizontal: 16, alignItems: 'center' },
  device: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 10, borderBottomWidth: StyleSheet.hairlineWidth },
  rotate: { gap: 10, marginTop: 12 },
});
